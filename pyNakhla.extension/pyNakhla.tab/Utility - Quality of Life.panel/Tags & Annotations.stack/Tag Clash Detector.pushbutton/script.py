# -*- coding: utf-8 -*-
"""Tag Clash Detector 2.0 -- single-file pyRevit command.
Python 2.7/IronPython compatible; targets Revit 2023-2026.
Native text notes; rollback-measured tag/spot heads; estimated dimension text.
Only ProjectionLineColor is changed. Recovery state lives on the view and
participates in the same Revit transaction, including native Undo/Redo.
"""
from __future__ import division
import math
import json
import time
from collections import Counter

__title__ = "Tag Clash\nDetector"
__author__ = "Mina Nabil"
__version__ = "2.0.0"
__doc__ = """Detect annotation overlaps in the active 2D view.
RED: tag/spot/text against tag/spot/text.
MAGENTA: annotation against dimension text (highest priority).
BLUE: dimension text against dimension text, including same-chain segments.
Shift-click: settings, report-only mode, or restore this detector's colors.
Dimension text remains an estimate, not an exact Revit-rendered glyph boundary.
"""
try:
    text_type = unicode
except NameError:
    text_type = str

EPS = 1e-9
STATE_GUID = "c70b0f07-452a-4fa0-8f49-e6fa71c75fa9"
STATE_VERSION = 1
COLORS = {"Red": (255, 0, 0), "Magenta": (255, 0, 255),
          "Blue": (0, 100, 255)}
DEFAULTS = {"dimension_scale": 1.0, "padding_mm": 0.0,
            "touch_is_clash": False, "dimension_orientation": "Auto",
            "highlight": True}
MAX_REPORT_PAIRS = 2000
SUPPORTED_VIEWS = {"FloorPlan", "CeilingPlan", "EngineeringPlan", "AreaPlan",
                   "Section", "Elevation", "Detail", "DraftingView", "Legend",
                   "DrawingSheet"}


def finite(value):
    try:
        value = float(value)
        return not math.isnan(value) and not math.isinf(value)
    except (TypeError, ValueError, OverflowError):
        return False


def validated_number(value, minimum, maximum, label):
    if not finite(value):
        raise ValueError(label + " must be a finite number.")
    value = float(value)
    if not minimum <= value <= maximum:
        raise ValueError("{} must be between {} and {}.".format(label, minimum, maximum))
    return value


def unit2(vector):
    x, y = vector
    length = math.hypot(x, y)
    if not finite(length) or length <= EPS:
        raise ValueError("Invalid projected direction.")
    return x / length, y / length


def rect(center, width, height, axis=(1.0, 0.0), padding=0.0):
    """Four oriented corners. All lengths are in model feet/view coordinates."""
    if not all(finite(v) for v in (center[0], center[1], width, height, padding)):
        raise ValueError("Non-finite annotation bounds.")
    if width <= EPS or height <= EPS or padding < 0:
        raise ValueError("Empty annotation bounds.")
    ux, uy = unit2(axis)
    vx, vy = -uy, ux
    hw, hh = width / 2.0 + padding, height / 2.0 + padding
    return tuple((center[0] + sx * hw * ux + sy * hh * vx,
                  center[1] + sx * hw * uy + sy * hh * vy)
                 for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1)))


def bounds(points):
    if not points or not all(finite(v) for p in points for v in p):
        raise ValueError("Invalid polygon.")
    return (min(p[0] for p in points), min(p[1] for p in points),
            max(p[0] for p in points), max(p[1] for p in points))


def aabb_overlap(a, b, touch=False):
    if touch:
        return not (a[2] < b[0] - EPS or b[2] < a[0] - EPS or
                    a[3] < b[1] - EPS or b[3] < a[1] - EPS)
    return not (a[2] <= b[0] + EPS or b[2] <= a[0] + EPS or
                a[3] <= b[1] + EPS or b[3] <= a[1] + EPS)


def polygons_overlap(a, b, touch=False):
    """Separating-axis test: filters false positives from rotated AABBs."""
    if not aabb_overlap(bounds(a), bounds(b), touch):
        return False
    for poly in (a, b):
        for i in range(len(poly)):
            p, q = poly[i], poly[(i + 1) % len(poly)]
            dx, dy = q[0] - p[0], q[1] - p[1]
            if math.hypot(dx, dy) <= EPS:
                continue
            nx, ny = unit2((-dy, dx))
            pa = [x * nx + y * ny for x, y in a]
            pb = [x * nx + y * ny for x, y in b]
            gap = max(min(pb) - max(pa), min(pa) - max(pb))
            if (touch and gap > EPS) or (not touch and gap >= -EPS):
                return False
    return True


class Record(object):
    def __init__(self, uid, eid, kind, segment, part, polygon, method, label=""):
        self.uid, self.eid, self.kind = uid, eid, kind
        self.segment, self.part = segment, part
        self.polygon, self.box = polygon, bounds(polygon)
        self.method, self.label = method, label

    @property
    def logical_key(self):
        return self.uid, self.segment


def pair_color(a, b):
    da, db = a.kind == "Dimension", b.kind == "Dimension"
    return "Blue" if da and db else ("Magenta" if da or db else "Red")


def search_clashes(records, touch=False, check_cancel=None):
    """Spatial grid over logical elements/segments; exact SAT narrow phase.
    Multiple Above/Below/main boxes form one logical group. Each group pair
    is visited once, so a dense view does not require a global pair cache.
    Oversized groups use an exhaustive fallback. Dense fully overlapping
    views still have unavoidable quadratic comparison time.
    """
    result = {"pairs": [], "pair_count": 0, "colors": {}, "counts": Counter(),
              "comparisons": 0, "record_count": len(records)}
    groups, group_index = [], {}
    for r in records:
        key = r.logical_key
        if key not in group_index:
            group_index[key] = len(groups)
            groups.append([r])
        else:
            groups[group_index[key]].append(r)
    if len(groups) < 2:
        return result
    boxes = [bounds([p for r in group for p in r.polygon]) for group in groups]
    sizes = sorted(max(bb[2] - bb[0], bb[3] - bb[1]) for bb in boxes)
    cell = max(sizes[len(sizes) // 2], 1e-5)
    grid, large = {}, []
    priorities = {"Red": 1, "Blue": 1, "Magenta": 2}
    for i, group in enumerate(groups):
        if check_cancel and i % 25 == 0:
            check_cancel(i, len(groups))
        x0, y0, x1, y1 = boxes[i]
        ix0, iy0 = int(math.floor((x0 - EPS) / cell)), int(math.floor((y0 - EPS) / cell))
        ix1, iy1 = int(math.floor((x1 + EPS) / cell)), int(math.floor((y1 + EPS) / cell))
        oversized = (ix1 - ix0 + 1) * (iy1 - iy0 + 1) > 256
        cells = [] if oversized else [(x, y) for x in range(ix0, ix1 + 1)
                                      for y in range(iy0, iy1 + 1)]
        candidates = set(range(i)) if oversized else set(large)
        if not oversized:
            for key in cells:
                candidates.update(grid.get(key, ()))
        for j in sorted(candidates):
            if not aabb_overlap(boxes[i], boxes[j], touch):
                continue
            result["comparisons"] += 1
            if check_cancel and result["comparisons"] % 10000 == 0:
                check_cancel(i, len(groups))
            hit = None
            for current in group:
                for other in groups[j]:
                    if polygons_overlap(current.polygon, other.polygon, touch):
                        hit = other, current
                        break
                if hit:
                    break
            if hit is None:
                continue
            other, current = hit
            color = pair_color(current, other)
            result["pair_count"] += 1
            result["counts"][tuple(sorted((current.kind, other.kind)))] += 1
            if len(result["pairs"]) < MAX_REPORT_PAIRS:
                result["pairs"].append((other, current, color))
            for r in (current, other):
                old = result["colors"].get(r.uid)
                if old is None or priorities[color] > priorities[old]:
                    result["colors"][r.uid] = color
        if oversized:
            large.append(i)
        else:
            for key in cells:
                grid.setdefault(key, []).append(i)
    if check_cancel:
        check_cancel(len(groups), len(groups))
    return result


def dimension_strings(part, dtype):
    """Displayed replacement takes priority; preserve additional text lines.
    Type prefixes/suffixes are additive. Alternate-unit content is handled
    separately because it is not fully described by ValueString.
    """
    override = read_text(part, "ValueOverride")
    value = override if override else read_text(part, "ValueString")
    if not value:
        raise ValueError("Dimension value/equality text is unavailable.")
    prefix = read_text(dtype, "Prefix") + read_text(part, "Prefix")
    suffix = read_text(part, "Suffix") + read_text(dtype, "Suffix")
    return {"main": prefix + value + suffix,
            "above": read_text(part, "Above"), "below": read_text(part, "Below")}


def read_text(obj, name):
    try:
        return text_type(getattr(obj, name) or "")
    except Exception:
        return ""


def color_action(current, previous, wanted):
    """Pure restore/apply decision; preserves externally changed colors.
    Only restore when the current color matches our last applied color.
    Other override properties are never involved in this decision.
    """
    baseline = current
    external = False
    if previous:
        if current == previous["applied"]:
            baseline = previous["original"]
        else:
            external = True
    if wanted is None:
        return baseline, None, external
    return wanted, {"original": baseline, "applied": wanted}, external


class Cancelled(Exception):
    pass


class Diagnostics(object):
    def __init__(self):
        self.items = []
        self.skipped = set()
        self.partial = set()
        self._seen = set()

    def add(self, uid, message, skipped=False, partial=False):
        key = uid, message
        if key not in self._seen:
            self.items.append(key)
            self._seen.add(key)
        if skipped:
            self.skipped.add(uid)
        if partial:
            self.partial.add(uid)


# Revit-only imports are deliberately lazy so the geometry/state logic can
# be imported and regression-tested on ordinary Python without Autodesk DLLs.
def load_runtime():
    global DB, forms, script, EXEC_PARAMS, List, String, Guid
    import clr
    clr.AddReference("System")
    from Autodesk.Revit import DB
    from pyrevit import forms, script, EXEC_PARAMS
    from System.Collections.Generic import List
    from System import String, Guid


def id_number(eid):
    try:
        return int(eid.Value)  # Revit 2024+: 64-bit IDs
    except AttributeError:
        return int(eid.IntegerValue)


def parameter(element, name, default=None, method="AsDouble"):
    try:
        enum = getattr(DB.BuiltInParameter, name)
        p = element.get_Parameter(enum)
        if p is not None and p.HasValue:
            return getattr(p, method)()
    except Exception:
        return default
    return default


def settings_load(diag):
    cfg = script.get_config()
    values = dict(DEFAULTS)
    # pyRevit re-raises "Parameter does not exist" when default_value is None,
    # so a non-None default is required for first-run (no saved settings).
    stored = cfg.get_option("clash_detector_v2", "")
    if stored:
        try:
            data = json.loads(text_type(stored))
            if not isinstance(data, dict):
                raise ValueError("Settings must be an object.")
            values.update(dict((k, data[k]) for k in DEFAULTS if k in data))
        except Exception as exc:
            diag.add("Settings", "Invalid saved settings; using defaults: " + text_type(exc))
    else:
        # Preserve intentional 0.20-0.30 settings; no destructive migration.
        legacy = cfg.get_option("tag_clash_text_scale", 1.0)
        values["dimension_scale"] = legacy
    for key, lo, hi in (("dimension_scale", 0.1, 3.0), ("padding_mm", 0.0, 10.0)):
        try:
            values[key] = validated_number(values[key], lo, hi, key)
        except ValueError as exc:
            values[key] = DEFAULTS[key]
            diag.add("Settings", text_type(exc) + " Using default.")
    if values["dimension_orientation"] not in ("Auto", "Horizontal", "Aligned"):
        values["dimension_orientation"] = "Auto"
    for key in ("touch_is_clash", "highlight"):
        if not isinstance(values[key], bool):
            values[key] = DEFAULTS[key]
    return values


def shift_click():
    try:
        if EXEC_PARAMS.config_mode:
            return True
    except Exception:
        pass
    return bool(globals().get("__shiftclick__", False))


def settings_edit(settings):
    options = ["Edit settings and run", "Run report only", "Restore detector colors"]
    choice = forms.CommandSwitchWindow.show(options, message="Tag Clash Detector")
    if choice is None:
        return "cancel"
    if choice == options[2]:
        return "restore"
    if choice == options[1]:
        settings["highlight"] = False
        return "run"  # One-time report mode does not overwrite saved settings.
    staged = dict(settings)
    for key, label, lo, hi in (("dimension_scale", "Dimension text scale (estimate; 0.1-3.0)", 0.1, 3.0),
                               ("padding_mm", "Extra clearance in paper mm (0-10)", 0.0, 10.0)):
        value = forms.ask_for_string(default=text_type(staged[key]), prompt=label,
                                     title="Detector settings")
        if value is None:
            return "cancel"
        try:
            staged[key] = validated_number(value.strip(), lo, hi, label)
        except ValueError as exc:
            forms.alert(text_type(exc), title="Invalid setting")
            return "cancel"
    ori = forms.CommandSwitchWindow.show(["Auto", "Horizontal", "Aligned"],
        message="Dimension text orientation. Auto uses the dimension curve tangent.\n"
                "Choose Horizontal for styles whose text stays horizontal.")
    if ori is None:
        return "cancel"
    staged["dimension_orientation"] = ori
    edge = forms.CommandSwitchWindow.show(["Ignore edge touching", "Count edge touching"],
                                          message="Should touching borders count as a clash?")
    if edge is None:
        return "cancel"
    staged["touch_is_clash"] = edge == "Count edge touching"
    mode = forms.CommandSwitchWindow.show(["Highlight and select", "Report and select only"],
                                          message="Result display")
    if mode is None:
        return "cancel"
    staged["highlight"] = mode == "Highlight and select"
    cfg = script.get_config()
    cfg.clash_detector_v2 = json.dumps(staged, allow_nan=False)
    script.save_config()  # Failure is surfaced, not silently ignored.
    settings.update(staged)
    return "run"


class ViewPlane(object):
    def __init__(self, view):
        if view.IsTemplate or text_type(view.ViewType) not in SUPPORTED_VIEWS:
            raise ValueError("Open a supported 2D plan, section, elevation, detail, drafting, legend or sheet view.")
        if not DB.FilteredElementCollector.IsViewValidForElementIteration(view.Document, view.Id):
            raise ValueError("The active view cannot be used for annotation collection.")
        sheet = text_type(view.ViewType) == "DrawingSheet"
        self.scale = 1.0 if sheet else validated_number(view.Scale, 1, 100000, "View scale")
        self.right = DB.XYZ.BasisX if sheet else view.RightDirection.Normalize()
        self.up = DB.XYZ.BasisY if sheet else view.UpDirection.Normalize()
        if abs(self.right.DotProduct(self.up)) > 1e-6:
            raise ValueError("The view axes are not orthogonal.")
        # A common zero origin is intentional: plan View.Origin is not meaningful.
        # Translation does not affect intersections when applied consistently.

    def point(self, pt):
        if pt is None:
            raise ValueError("Annotation position is unavailable.")
        return pt.DotProduct(self.right), pt.DotProduct(self.up)

    def direction(self, vector):
        return unit2((vector.DotProduct(self.right), vector.DotProduct(self.up)))

    def native_box(self, element, view, padding):
        bb = element.get_BoundingBox(view)
        if bb is None:
            raise ValueError("Revit returned no visible bounds.")
        tr = bb.Transform
        pts = [self.point(tr.OfPoint(DB.XYZ(x, y, z)))
               for x in (bb.Min.X, bb.Max.X) for y in (bb.Min.Y, bb.Max.Y)
               for z in (bb.Min.Z, bb.Max.Z)]
        x0, y0, x1, y1 = bounds(pts)
        return rect(((x0 + x1) / 2.0, (y0 + y1) / 2.0), x1 - x0, y1 - y0,
                    padding=padding)


def collect_annotations(doc, view, diag):
    collected = {}
    def add(elements, kind):
        for el in elements:
            try:
                if el.IsHidden(view):
                    continue
                collected[el.UniqueId] = (el, kind)
            except Exception as exc:
                diag.add(text_type(el.Id), "Visibility could not be checked: " + text_type(exc), skipped=True)
    add(DB.FilteredElementCollector(doc, view.Id).OfClass(DB.IndependentTag)
        .WhereElementIsNotElementType().ToElements(), "Tag")
    for category in ("OST_RoomTags", "OST_AreaTags", "OST_MEPSpaceTags"):
        enum = getattr(DB.BuiltInCategory, category, None)
        if enum is not None:
            add(DB.FilteredElementCollector(doc, view.Id).OfCategory(enum)
                .WhereElementIsNotElementType().ToElements(), "Tag")
    add(DB.FilteredElementCollector(doc, view.Id).OfClass(DB.TextNote)
        .WhereElementIsNotElementType().ToElements(), "Text note")
    for dim in DB.FilteredElementCollector(doc, view.Id).OfClass(DB.Dimension).WhereElementIsNotElementType():
        if isinstance(dim, DB.SpotDimension):
            cat = id_number(dim.Category.Id) if dim.Category else None
            if cat == int(DB.BuiltInCategory.OST_SpotElevations):
                add([dim], "Spot elevation")
            elif cat == int(DB.BuiltInCategory.OST_SpotCoordinates):
                add([dim], "Spot coordinate")
        else:
            add([dim], "Dimension")
    return list(collected.values())


def text_note_record(note, plane, padding):
    w = validated_number(note.Width, EPS, 1e6, "Text note width") * plane.scale
    h = validated_number(note.Height, EPS, 1e6, "Text note height") * plane.scale
    ux, uy = plane.direction(note.BaseDirection)
    vx, vy = plane.direction(note.UpDirection)
    if abs(ux * vx + uy * vy) > 1e-6:
        raise ValueError("Text-note axes are not orthogonal.")
    anchor = plane.point(note.Coord)
    alignment = text_type(note.HorizontalAlignment).lower()
    offset = -w / 2.0 if "right" in alignment else (0.0 if "center" in alignment else w / 2.0)
    # Autodesk specifies Coord at the TOP edge for all horizontal alignments.
    center = (anchor[0] + ux * offset - vx * h / 2.0,
              anchor[1] + uy * offset - vy * h / 2.0)
    return Record(note.UniqueId, note.Id, "Text note", -1, "body",
                  rect(center, w, h, (ux, uy), padding), "Native text-body dimensions")


def native_head_records(doc, view, entries, plane, padding, diag, tick):
    """Hide leaders in ONE rolled-back transaction; never commit geometry edits.
    Preserve the head/text anchor before measurement. If leader removal cannot
    preserve a spot anchor, skip it rather than measuring the referenced point.
    """
    records, pending = [], []
    for element, kind in entries:
        uid = element.UniqueId
        try:
            if not element.HasLeader:
                records.append(Record(uid, element.Id, kind, -1, "head",
                    plane.native_box(element, view, padding), "Native head bounds"))
            else:
                anchor_name = "TextPosition" if isinstance(element, DB.SpotDimension) else "TagHeadPosition"
                anchor = getattr(element, anchor_name)
                if anchor is None:
                    raise ValueError("The text/head anchor is unavailable.")
                pending.append((uid, element.Id, kind, anchor_name, anchor))
        except Exception as exc:
            diag.add(uid, "Head not measured: " + text_type(exc), skipped=True)
    if not pending:
        return records
    if doc.IsReadOnly or doc.IsModifiable:
        for uid, eid, kind, name, anchor in pending:
            diag.add(uid, "Leader removal needs an editable document with no open transaction.", skipped=True)
        return records
    tx = DB.Transaction(doc, "Tag Clash Detector - temporary head measurement")
    try:
        if tx.Start() != DB.TransactionStatus.Started:
            raise RuntimeError("Temporary measurement transaction did not start.")
        valid = []
        for i, item in enumerate(pending):
            tick(i, len(pending))
            uid, eid, kind, anchor_name, anchor = item
            el = doc.GetElement(eid)
            # Isolate a failed leader/anchor edit: never leave a half-edited item
            # in the measurement batch, even though the outer tx is rolled back.
            sub = DB.SubTransaction(doc)
            try:
                sub.Start()
                if el.Pinned:
                    el.Pinned = False  # rolled back together with leader changes
                el.HasLeader = False
                setattr(el, anchor_name, anchor)
                if sub.Commit() != DB.TransactionStatus.Committed:
                    raise RuntimeError("Leader/anchor edit failed.")
                valid.append(item)
            except Exception as exc:
                if sub.GetStatus() == DB.TransactionStatus.Started:
                    sub.RollBack()
                diag.add(uid, "Could not isolate the head: " + text_type(exc), skipped=True)
            finally:
                sub.Dispose()
        if valid:
            doc.Regenerate()
            for i, item in enumerate(valid):
                tick(i, len(valid))
                uid, eid, kind, name, anchor = item
                try:
                    el = doc.GetElement(eid)
                    actual = getattr(el, name)
                    if actual is None or actual.DistanceTo(anchor) > 1e-7:
                        raise ValueError("Hiding the leader displaced the text/head.")
                    records.append(Record(uid, eid, kind, -1, "head",
                        plane.native_box(el, view, padding), "Native head bounds (leaders excluded)"))
                except Exception as exc:
                    diag.add(uid, "Head bounds unavailable: " + text_type(exc), skipped=True)
    except Cancelled:
        raise
    except Exception as exc:
        # Transaction-wide regeneration failures invalidate ALL temporary boxes.
        pending_uids = set(item[0] for item in pending)
        records = [r for r in records if r.uid not in pending_uids]
        for uid in pending_uids:
            diag.add(uid, "Temporary measurement failed: " + text_type(exc), skipped=True)
    finally:
        if tx.GetStatus() == DB.TransactionStatus.Started:
            if tx.RollBack() != DB.TransactionStatus.RolledBack:
                raise RuntimeError("Temporary measurement rollback did not complete.")
        tx.Dispose()
    return records


class FontMeasurer(object):
    """Cached Windows text measurement, with explicitly reported fallback.
    System.Drawing font metrics improve on a fixed per-character width, but
    Revit's glyph placement, stacked fractions and alternate units can differ.
    """
    def __init__(self):
        self.cache, self.fonts = {}, {}
        self.graphics = self.bitmap = self.fmt = None
        try:
            import clr
            clr.AddReference("System.Drawing")
            from System import Drawing
            self.Drawing = Drawing
            self.bitmap = Drawing.Bitmap(1, 1)
            self.graphics = Drawing.Graphics.FromImage(self.bitmap)
            self.graphics.TextRenderingHint = Drawing.Text.TextRenderingHint.AntiAlias
            self.fmt = Drawing.StringFormat(Drawing.StringFormat.GenericTypographic)
            self.fmt.FormatFlags = self.fmt.FormatFlags | Drawing.StringFormatFlags.MeasureTrailingSpaces
        except Exception:
            self.close()

    def measure(self, text, font_name, bold, italic, width_factor):
        key = (text, font_name, bold, italic, width_factor)
        if key in self.cache:
            return self.cache[key]
        lines = text.replace("\r", "").split("\n")
        measured = False
        if self.graphics is not None:
            try:
                fk = font_name, bold, italic
                if fk not in self.fonts:
                    style = self.Drawing.FontStyle.Regular
                    if bold:
                        style = style | self.Drawing.FontStyle.Bold
                    if italic:
                        style = style | self.Drawing.FontStyle.Italic
                    self.fonts[fk] = self.Drawing.Font(font_name, 256.0, style, self.Drawing.GraphicsUnit.Pixel)
                font = self.fonts[fk]
                # Normalize to capital-letter height; Revit text height denotes
                # visible lettering, not the font's full line-spacing height.
                path = self.Drawing.Drawing2D.GraphicsPath()
                try:
                    path.AddString("H", font.FontFamily, int(font.Style), 256.0,
                                   self.Drawing.PointF(0, 0), self.fmt)
                    cap = float(path.GetBounds().Height)
                finally:
                    path.Dispose()
                if cap <= 0:
                    raise ValueError("Font cap height is unavailable.")
                widths = [float(self.graphics.MeasureString(line or " ", font,
                          self.Drawing.PointF(0, 0), self.fmt).Width) / cap for line in lines]
                w = max(widths) * width_factor
                h = 1.05 + max(len(lines) - 1, 0) * float(font.GetHeight(self.graphics)) / cap
                measured = True
                if font.FontFamily.Name.lower() != font_name.lower():
                    measured = False  # substitution gets a diagnostic
            except Exception:
                measured = False
                w = max(sum(0.30 if ch in "il1.,' " else (0.9 if ch in "MW@" else 0.60)
                            for ch in line) for line in lines) * width_factor
                h = 1.05 + (len(lines) - 1) * 1.35
        else:
            w = max(sum(0.30 if ch in "il1.,' " else (0.9 if ch in "MW@" else 0.60)
                        for ch in line) for line in lines) * width_factor
            h = 1.05 + (len(lines) - 1) * 1.35
        answer = max(w, 0.1), max(h, 1.05), measured
        self.cache[key] = answer
        return answer

    def close(self):
        for obj in list(self.fonts.values()) + [self.fmt, self.graphics, self.bitmap]:
            if obj is not None:
                obj.Dispose()
        self.fonts = {}
        self.fmt = self.graphics = self.bitmap = None


def dimension_axis(dim, text_pos, plane, mode, dtype=None):
    convention = parameter(dtype, "DIM_STYLE_READ_CONVENTION", "", "AsValueString") or ""
    if mode == "Horizontal" or (mode == "Auto" and text_type(convention).strip().lower() == "horizontal"):
        return 1.0, 0.0
    curve = dim.Curve
    if curve is None:
        raise ValueError("Dimension curve is unavailable; choose Horizontal if appropriate.")
    try:
        direction = curve.Direction
    except AttributeError:
        projection = curve.Project(text_pos)
        if projection is None:
            raise ValueError("Cannot locate the dimension text on its curve.")
        direction = curve.ComputeDerivatives(projection.Parameter, False).BasisX
    ux, uy = plane.direction(direction)
    # Up/left and up/right read conventions differ by 180 degrees for main
    # text bounds. Keep the baseline readable; Above/Below offsets follow it.
    if ux < -EPS or (abs(ux) <= EPS and uy < 0):
        ux, uy = -ux, -uy
    return ux, uy


def add_alternate_units(doc, dtype, part, strings, diag, uid):
    """Format actual alternate values through Revit's unit API; never guess units."""
    try:
        mode = text_type(dtype.AlternateUnits)
    except Exception as exc:
        diag.add(uid, "Alternate-unit mode unavailable: " + text_type(exc), partial=True)
        return strings
    if mode.lower() == "none":
        return strings
    if read_text(part, "ValueOverride"):
        diag.add(uid, "Alternate units with a value override need visual review; primary override was measured.", partial=True)
        return strings
    try:
        value = part.Value
        if not finite(value):
            raise ValueError("A numeric alternate-unit value is unavailable.")
        options = DB.FormatValueOptions()
        options.SetFormatOptions(dtype.GetAlternateUnitsFormatOptions())
        options.AppendUnitSymbol = True
        alternate = DB.UnitFormatUtils.Format(doc.GetUnits(), dtype.GetSpecTypeId(),
                                             float(value), False, options)
        alternate = read_text(dtype, "AlternateUnitsPrefix") + text_type(alternate) + read_text(dtype, "AlternateUnitsSuffix")
        answer = dict(strings)
        if mode == "Right":
            answer["main"] += " " + alternate
        elif mode == "Below":
            answer["below"] = alternate + ("\n" + answer["below"] if answer["below"] else "")
        else:
            raise ValueError("Unsupported alternate-unit placement: " + mode)
        return answer
    except Exception as exc:
        diag.add(uid, "Alternate units not measured: " + text_type(exc), partial=True)
        return strings


def dimension_records(doc, dim, plane, settings, padding, measure, diag):
    uid = dim.UniqueId
    result = []
    dtype = doc.GetElement(dim.GetTypeId())
    text_h = parameter(dtype, "TEXT_SIZE", None)
    if not finite(text_h) or float(text_h) <= 0:
        diag.add(uid, "Dimension text size unavailable; using 2.5 mm estimate.", partial=True)
        text_h = 2.5 / 304.8
    text_h = float(text_h) * plane.scale
    font = parameter(dtype, "TEXT_FONT", "Arial", "AsString") or "Arial"
    bold = bool(parameter(dtype, "TEXT_STYLE_BOLD", 0, "AsInteger"))
    italic = bool(parameter(dtype, "TEXT_STYLE_ITALIC", 0, "AsInteger"))
    wf = parameter(dtype, "TEXT_WIDTH_SCALE", 1.0)
    if not finite(wf) or wf <= 0:
        wf = 1.0
    try:
        segments = dim.Segments
        parts = list(segments) if segments is not None and segments.Size > 0 else [dim]
    except Exception as exc:
        diag.add(uid, "Dimension segments unavailable: " + text_type(exc), skipped=True)
        return []
    # Read-convention location, alternate units and equality layout are not
    # exposed as exact rendered text rectangles by the API. Report that limit.
    for index, part in enumerate(parts):
        segment = index if len(parts) > 1 else 0
        try:
            pos = part.TextPosition
            if pos is None:
                raise ValueError("Text position unavailable (equality/ordinate or unsupported style).")
            center = plane.point(pos)
            axis = dimension_axis(dim, pos, plane, settings["dimension_orientation"], dtype)
            strings = add_alternate_units(doc, dtype, part, dimension_strings(part, dtype), diag, uid)
            if strings["above"] or strings["below"]:
                diag.add(uid, "Supplemental text line offsets are estimated; verify the type's read convention and spacing.", partial=True)
            pieces = {}
            for name, text in strings.items():
                if text:
                    rw, rh, measured = measure.measure(text, font, bold, italic, wf)
                    pieces[name] = (text, rw * text_h, rh * text_h)
                    if not measured:
                        diag.add(uid, "Font metrics unavailable/substituted; character-width fallback used.", partial=True)
            main_h = pieces["main"][2]
            for name in ("main", "above", "below"):
                if name not in pieces:
                    continue
                text, w, h = pieces[name]
                # Supplemental lines are separate polygons, not a single large
                # rectangle that would count the whitespace between lines.
                off = 0.0 if name == "main" else (main_h / 2.0 + h / 2.0 + text_h * 0.15)
                if name == "below":
                    off = -off
                location = (center[0] - axis[1] * off, center[1] + axis[0] * off)
                poly = rect(location, w * settings["dimension_scale"],
                            h * settings["dimension_scale"], axis, padding)
                result.append(Record(uid, dim.Id, "Dimension", segment, name, poly,
                                     "Estimated dimension text", text))
        except Exception as exc:
            diag.add(uid, "Segment {} not measured: {}".format(segment + 1, text_type(exc)), partial=True)
    if not result:
        diag.skipped.add(uid)
    return result


def color_tuple(color):
    return [int(color.Red), int(color.Green), int(color.Blue)] if color.IsValid else None


def state_schema(create=False):
    from Autodesk.Revit.DB.ExtensibleStorage import Schema, SchemaBuilder, AccessLevel
    schema = Schema.Lookup(Guid(STATE_GUID))
    if schema is None and create:
        builder = SchemaBuilder(Guid(STATE_GUID))
        builder.SetSchemaName("TagClashDetectorColorRecoveryV1")
        builder.SetReadAccessLevel(AccessLevel.Public)
        builder.SetWriteAccessLevel(AccessLevel.Public)
        builder.AddSimpleField("StateJson", String)
        schema = builder.Finish()
    if schema is not None and schema.GetField("StateJson") is None:
        raise ValueError("Detector recovery schema is incompatible.")
    return schema


def state_read(view):
    schema = state_schema()
    if schema is None:
        return {}
    entity = view.GetEntity(schema)
    if not entity.IsValid():
        return {}
    data = json.loads(text_type(entity.Get[String](schema.GetField("StateJson"))))
    if not isinstance(data, dict) or data.get("version") != STATE_VERSION:
        raise ValueError("Detector recovery state is invalid; colors were not changed.")
    items = data.get("items")
    if not isinstance(items, dict):
        raise ValueError("Detector recovery items are invalid.")
    for uid, item in items.items():
        if not isinstance(uid, text_type) or not uid:
            raise ValueError("Invalid saved annotation identity.")
        if not isinstance(item, dict) or "original" not in item or "applied" not in item:
            raise ValueError("Invalid detector color recovery entry.")
        for key in ("original", "applied"):
            value = item[key]
            if value is not None and (not isinstance(value, list) or len(value) != 3 or
                                     any(type(v) is not int or v < 0 or v > 255 for v in value)):
                raise ValueError("Invalid saved RGB color.")
        if item["applied"] is None:
            raise ValueError("Invalid applied detector color.")
    return items


def state_write(view, items):
    from Autodesk.Revit.DB.ExtensibleStorage import Entity
    if not items:
        schema = state_schema()
        if schema is not None:
            view.DeleteEntity(schema)
        return
    schema = state_schema(create=True)
    entity = Entity(schema)
    entity.Set[String](schema.GetField("StateJson"),
                       json.dumps({"version": STATE_VERSION, "items": items}, allow_nan=False))
    view.SetEntity(entity)


def configure_color_transaction(tx, diag):
    class DetectorFailures(DB.IFailuresPreprocessor):
        def PreprocessFailures(self, accessor):
            messages = list(accessor.GetFailureMessages())
            errors = False
            for failure in messages:
                severity = failure.GetSeverity()
                diag.add("Settings", "Revit transaction: " + text_type(failure.GetDescriptionText()))
                if severity == DB.FailureSeverity.Warning:
                    accessor.DeleteWarning(failure)
                else:
                    errors = True
            return (DB.FailureProcessingResult.ProceedWithRollBack if errors
                    else DB.FailureProcessingResult.Continue)
    preprocessor = DetectorFailures()
    options = tx.GetFailureHandlingOptions()
    options.SetFailuresPreprocessor(preprocessor)
    options.SetClearAfterRollback(True)
    options.SetForcedModalHandling(True)
    tx.SetFailureHandlingOptions(options)
    return preprocessor  # Keep the managed callback alive until commit.


def apply_colors(doc, view, wanted, diag):
    """Atomic override + state transaction; native Undo/Redo remains consistent.
    Restores old colors even for elements no longer collected/visible.
    Current external edits to line color become the new baseline.
    """
    if doc.IsReadOnly or doc.IsModifiable:
        raise ValueError("Highlighting/restoration needs an editable document with no open transaction.")
    if not view.AreGraphicsOverridesAllowed():
        raise ValueError("This view does not allow element graphic overrides.")
    previous = state_read(view)  # Fail closed on corrupt recovery information.
    uids = sorted(set(previous) | set(wanted))
    if not uids:
        return {"changed": 0, "external": 0}
    tx = DB.Transaction(doc, "Tag Clash Detector - update colors")
    changed, external = 0, 0
    next_state = {}
    try:
        if tx.Start() != DB.TransactionStatus.Started:
            raise RuntimeError("Color transaction could not start.")
        failure_handler = configure_color_transaction(tx, diag)
        for uid in uids:
            element = doc.GetElement(uid)
            if element is None:
                continue  # deleted element: safely discard its old recovery entry
            current = view.GetElementOverrides(element.Id)
            current_rgb = color_tuple(current.ProjectionLineColor)
            target = list(COLORS[wanted[uid]]) if uid in wanted else None
            final, state, user_edit = color_action(current_rgb, previous.get(uid), target)
            if user_edit:
                external += 1
                diag.add(uid, "An externally changed line color was preserved as the baseline.")
            if final != current_rgb:
                override = DB.OverrideGraphicSettings(current)
                override.SetProjectionLineColor(DB.Color(*final) if final is not None else DB.Color.InvalidColorValue)
                view.SetElementOverrides(element.Id, override)
                changed += 1
            if state is not None:
                next_state[uid] = state
        state_write(view, next_state)
        if tx.Commit() != DB.TransactionStatus.Committed:
            raise RuntimeError("Color transaction did not commit; no successful update is claimed.")
    except Exception:
        if tx.GetStatus() == DB.TransactionStatus.Started:
            tx.RollBack()
        raise
    finally:
        tx.Dispose()
    return {"changed": changed, "external": external}


def select_results(uidoc, doc, colors):
    ids = List[DB.ElementId]()
    for uid in sorted(colors):
        element = doc.GetElement(uid)
        if element is not None:
            ids.Add(element.Id)
    uidoc.Selection.SetElementIds(ids)  # Empty results explicitly clear selection.


def report_text(value):
    return (text_type(value).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace("|", "&#124;")
            .replace("\r", "").replace("\n", "<br>"))


def report(doc, view, collected, records, result, diag, elapsed, display_status):
    output = script.get_output()
    output.print_md("## Tag Clash Detector {}".format(__version__))
    output.print_table([[report_text(view.Name), len(collected), len(set(r.uid for r in records)), len(records),
                         result["pair_count"], len(result["colors"]), "{:.2f} s".format(elapsed)]],
                       columns=["View", "Collected", "Measured elements", "Text/head boxes", "Clash pairs",
                                "Clashing elements", "Elapsed"])
    output.print_md(display_status)
    output.print_md("Dimension rectangles are font-based estimates. Native tag/spot boxes can include "
                    "symbols and conservatively enclose rotated heads. Leaders, model objects, "
                    "witness lines and dimension lines are outside the detection scope.")
    methods = Counter()
    for uid, method in set((r.uid, r.method) for r in records):
        methods[method] += 1
    if methods:
        output.print_table([[method, count] for method, count in sorted(methods.items())],
                           columns=["Measurement method", "Elements"])
    if result["counts"]:
        output.print_table([[a, b, count] for (a, b), count in sorted(result["counts"].items())],
                           columns=["Type A", "Type B", "Clash pairs"])
    if result["pairs"]:
        rows = []
        for a, b, color in result["pairs"]:
            def describe(r):
                seg = " / segment {} ({})".format(r.segment + 1, r.part) if r.kind == "Dimension" else ""
                return r.kind + seg
            rows.append([output.linkify(a.eid), describe(a), output.linkify(b.eid), describe(b), color])
        output.print_table(rows, columns=["Element A", "Annotation A", "Element B", "Annotation B", "Color"])
        if result["pair_count"] > len(rows):
            output.print_md("Showing the first {} pairs; totals include every detected pair.".format(len(rows)))
    if diag.items:
        rows = []
        for uid, message in diag.items:
            try:
                element = doc.GetElement(uid) if uid != "Settings" else None
            except Exception:
                element = None
            rows.append([output.linkify(element.Id) if element is not None else report_text(uid), report_text(message)])
        output.print_table(rows, columns=["Element / context", "Warning / limitation"])
    incomplete = bool(diag.skipped or diag.partial)
    if result["pair_count"]:
        message = "{} clash pair(s), {} element(s).\n{}".format(
            result["pair_count"], len(result["colors"]), display_status)
    elif incomplete:
        message = "No clashes found among the measured bounds. The scan is incomplete; review the report."
    else:
        message = "No overlaps found in the measured annotation bounds."
    if incomplete:
        message += "\n{} skipped element(s); {} element(s) with warnings/partial coverage.".format(
            len(diag.skipped), len(diag.partial))
    forms.alert(message + "\nSee the output window for clash pairs and measurement limitations.",
                title="Tag Clash Detector")


def run():
    load_runtime()
    logger = script.get_logger()
    uidoc = __revit__.ActiveUIDocument
    if uidoc is None:
        forms.alert("Open a Revit project first.", title="Tag Clash Detector")
        return
    doc, view = uidoc.Document, uidoc.ActiveView
    diag = Diagnostics()
    started = time.time()
    try:
        plane = ViewPlane(view)
        settings = settings_load(diag)
        action = settings_edit(settings) if shift_click() else "run"
        if action == "cancel":
            return
        if action == "restore":
            restored = apply_colors(doc, view, {}, diag)
            forms.alert("Detector colors restored in this view.\n{} color(s) changed; {} external edit(s) retained.".format(
                        restored["changed"], restored["external"]), title="Tag Clash Detector")
            return
        collected = collect_annotations(doc, view, diag)
        records = []
        padding = settings["padding_mm"] / 304.8 * plane.scale
        with forms.ProgressBar(title="Tag Clash Detector: {value}/{max_value}", cancellable=True, step=10) as pb:
            def tick(i, total):
                if pb.cancelled:
                    raise Cancelled()
                pb.update_progress(i, max(total, 1))
            native = [(el, kind) for el, kind in collected if kind not in ("Dimension", "Text note")]
            records.extend(native_head_records(doc, view, native, plane, padding, diag, tick))
            measurer = FontMeasurer()
            try:
                for i, (element, kind) in enumerate(collected):
                    tick(i, len(collected))
                    if kind == "Text note":
                        try:
                            records.append(text_note_record(element, plane, padding))
                        except Exception as exc:
                            diag.add(element.UniqueId, "Text note not measured: " + text_type(exc), skipped=True)
                    elif kind == "Dimension":
                        records.extend(dimension_records(doc, element, plane, settings, padding, measurer, diag))
                result = search_clashes(records, settings["touch_is_clash"], tick)
            finally:
                measurer.close()
        display_status = "Report only; existing view colors retained."
        if settings["highlight"]:
            try:
                stats = apply_colors(doc, view, result["colors"], diag)
                display_status = "Highlights updated; {} color(s) changed. Existing override settings preserved.".format(stats["changed"])
            except Exception as exc:
                logger.exception("Highlighting failed")
                display_status = "Highlighting failed; detection report is still available."
                diag.add("Settings", "Highlight/restoration failed: " + text_type(exc))
        try:
            select_results(uidoc, doc, result["colors"])
            uidoc.RefreshActiveView()
        except Exception as exc:
            diag.add("Settings", "Selection/refresh failed: " + text_type(exc))
        report(doc, view, collected, records, result, diag, time.time() - started, display_status)
    except Cancelled:
        forms.alert("Scan cancelled. No detector color changes were applied.", title="Tag Clash Detector")
    except Exception as exc:
        logger.exception("Tag Clash Detector failed")
        forms.alert("Detector stopped: {}\nSee the output/log for details.".format(text_type(exc)),
                    title="Tag Clash Detector")


if __name__ == "__main__":
    run()
