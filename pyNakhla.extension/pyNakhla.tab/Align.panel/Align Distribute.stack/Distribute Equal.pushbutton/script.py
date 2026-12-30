# -*- coding: utf-8 -*-
__title__ = "Distribute\nEqual"
__doc__ = """Version = 1.1
Date    = 08.12.2026
________________________________________________________________

Description:

Spaces the selected elements equally between two picked reference points.

Two options:
  1. Ends on Points  : the first element goes on the start point, the last
                       element on the end point, the rest equally between.
                       Spacing = L / (n - 1)
  2. X - 2X          : gap X at both ends, gap 2X between elements
                       (e.g. light fittings centred in a room).
                       Spacing = L / n, first element at L / (2n)

Elements move only along the line Start -> End; their offset across
the line is kept (use Align Center X / Y / XY for that).
________________________________________________________________
How-To:

1. Select the elements to distribute (or select them when asked).
2. Click this button and choose an option.
3. Pick the START point. Temporary snapping lines (horizontal and
   vertical in the view) appear through it.
4. Pick the END point - snap onto a guide line for a straight run.
5. Done! The guide lines are removed; one Ctrl+Z undoes everything.
________________________________________________________________
Last Updates:
- [08.12.2026] v1.1 Snapping guide lines through the start point,
                    full object snaps on both picks, single undo.
________________________________________________________________
Author: Mina Nabil Nakhla"""

from Autodesk.Revit.DB import *
from Autodesk.Revit.UI.Selection import ObjectType, ObjectSnapTypes
import sys
from pyrevit import forms

TITLE = "Distribute Equal"
OPT_ENDS = "Ends on Points  (first & last element on the points)"
OPT_X2X  = "X - 2X  (half gap at both ends)"

uidoc = __revit__.ActiveUIDocument
doc   = uidoc.Document
view  = doc.ActiveView

if doc.IsFamilyDocument:
    forms.alert("This tool must be run from a project document, not a family.", title=TITLE, warn_icon=True)
    sys.exit()


def get_element_center(element):
    """Retrieves the physical center coordinate of a Revit element."""
    try:
        loc = element.Location
        if loc is not None:
            if hasattr(loc, "Point") and loc.Point is not None:
                return loc.Point
            elif hasattr(loc, "Curve") and loc.Curve is not None:
                return loc.Curve.Evaluate(0.5, True)
        bbox = element.get_BoundingBox(None) or element.get_BoundingBox(view)
        if bbox is not None:
            return (bbox.Min + bbox.Max) / 2.0
    except Exception:
        pass
    return None


def ensure_work_plane():
    """PickPoint needs a work plane in the active view."""
    if view.SketchPlane is not None:
        return
    t = Transaction(doc, "Set Work Plane")
    t.Start()
    try:
        plane = Plane.CreateByNormalAndOrigin(view.ViewDirection, view.Origin)
        view.SketchPlane = SketchPlane.Create(doc, plane)
        t.Commit()
    except Exception:
        t.RollBack()


# ---------------- SNAPPING ----------------
def _snap_types():
    """All useful object snaps (None if the enum flags can't be combined)."""
    names = ("Endpoints", "Midpoints", "Nearest", "Intersections", "Centers",
             "Perpendicular", "Quadrants", "Points", "Tangents", "WorkPlaneGrid")
    snaps = None
    try:
        for nm in names:
            val = getattr(ObjectSnapTypes, nm, None)
            if val is None:
                continue
            snaps = val if snaps is None else (snaps | val)
    except Exception:
        return None
    return snaps


SNAPS = _snap_types()


def pick_point(prompt):
    if SNAPS is not None:
        try:
            return uidoc.Selection.PickPoint(SNAPS, prompt)
        except Exception as ex:
            # User cancel -> propagate; enum/overload problem -> plain pick
            if "Cancel" in type(ex).__name__ or "cancel" in str(ex).lower():
                raise
    return uidoc.Selection.PickPoint(prompt)


def _new_curve(line):
    """Detail line where the view allows it, otherwise a model line on the work plane."""
    try:
        if view.ViewType != ViewType.ThreeD:
            return doc.Create.NewDetailCurve(view, line)
    except Exception:
        pass
    return doc.Create.NewModelCurve(line, view.SketchPlane)


def draw_guides(origin, half_len):
    """Horizontal + vertical guide lines (view axes) through origin, on the work plane."""
    ids = []
    sp = view.SketchPlane
    if sp is not None:  # put origin on the work plane so lines are snappable there
        pl = sp.GetPlane()
        origin = origin - pl.Normal.Multiply((origin - pl.Origin).DotProduct(pl.Normal))
    for axis in (view.RightDirection, view.UpDirection):
        a = origin - axis.Multiply(half_len)
        b = origin + axis.Multiply(half_len)
        try:
            crv = _new_curve(Line.CreateBound(a, b))
            ids.append(crv.Id)
        except Exception:
            pass
    return ids


def guide_half_length(origin, pts):
    """Long enough to pass every selected element, at least ~3 m."""
    far = max([(p - origin).GetLength() for p in pts] + [0.0])
    return max(far * 1.5, 10.0)


# ---------------- SELECTION ----------------
selected_ids = list(uidoc.Selection.GetElementIds())
if not selected_ids:
    try:
        refs = uidoc.Selection.PickObjects(ObjectType.Element, "Select the elements to distribute, then click Finish")
        selected_ids = [r.ElementId for r in refs]
    except Exception:
        sys.exit()

items = []          # (element_id, center)
skipped_pinned = 0
no_location = 0
for eid in selected_ids:
    el = doc.GetElement(eid)
    if el is None:
        continue
    if el.Pinned:
        skipped_pinned += 1
        continue
    c = get_element_center(el)
    if c is None:
        no_location += 1
        continue
    items.append((eid, c))

if not items:
    forms.alert("None of the selected elements can be moved (pinned or no location).", title=TITLE)
    sys.exit()

# ---------------- OPTION ----------------
mode = forms.CommandSwitchWindow.show([OPT_ENDS, OPT_X2X], message="Distribution type:")
if not mode:
    sys.exit()

n = len(items)
if mode == OPT_ENDS and n < 2:
    forms.alert("'Ends on Points' needs at least 2 elements.", title=TITLE)
    sys.exit()

# ---------------- REFERENCE POINTS ----------------
ensure_work_plane()
try:
    p_start = pick_point("Pick the START reference point")
except Exception:
    sys.exit()

tg = TransactionGroup(doc, "Distribute Equal")
tg.Start()

# Temporary snapping lines through the start point
guide_ids = []
tg_guides = Transaction(doc, "Distribute Equal - Guides")
tg_guides.Start()
try:
    guide_ids = draw_guides(p_start, guide_half_length(p_start, [c for _, c in items]))
    tg_guides.Commit()
except Exception:
    tg_guides.RollBack()
uidoc.RefreshActiveView()

try:
    p_end = pick_point("Pick the END reference point (snap to a guide line for a straight run)")
except Exception:
    tg.RollBack()
    sys.exit()


def remove_guides():
    if not guide_ids:
        return
    for gid in guide_ids:
        try:
            if doc.GetElement(gid) is not None:
                doc.Delete(gid)
        except Exception:
            pass

# Work in the view plane: drop the component along the view direction
vdir = view.ViewDirection.Normalize()
line_vec = p_end - p_start
line_vec = line_vec - vdir.Multiply(line_vec.DotProduct(vdir))
length = line_vec.GetLength()
if length < 1e-6:
    tg.RollBack()
    forms.alert("Start and end points are the same. Nothing to do.", title=TITLE)
    sys.exit()
direction = line_vec.Normalize()

# Order elements along the line by their projected position
items.sort(key=lambda it: (it[1] - p_start).DotProduct(direction))

if mode == OPT_ENDS:
    step = length / (n - 1)
    targets = [step * i for i in range(n)]
else:
    step = length / n
    targets = [step / 2.0 + step * i for i in range(n)]

# ---------------- MOVE ----------------
t = Transaction(doc, "Distribute Equal")
t.Start()
remove_guides()
moved_count = 0
failed_count = 0
for (eid, c), target in zip(items, targets):
    current = (c - p_start).DotProduct(direction)
    shift = direction.Multiply(target - current)
    if shift.IsZeroLength():
        moved_count += 1
        continue
    try:
        ElementTransformUtils.MoveElement(doc, eid, shift)
        moved_count += 1
    except Exception:
        failed_count += 1
t.Commit()
tg.Assimilate()

# ---------------- REPORT ----------------
try:
    step_txt = UnitFormatUtils.Format(doc.GetUnits(), SpecTypeId.Length, step, False)
except Exception:
    step_txt = "{:.0f} mm".format(step * 304.8)
msg = "Distributed {} element(s) | Spacing: {}".format(moved_count, step_txt)
if skipped_pinned:
    msg += " | Skipped Pinned: {}".format(skipped_pinned)
if no_location:
    msg += " | No Location: {}".format(no_location)
if failed_count:
    msg += " | Failed: {}".format(failed_count)

forms.toast(msg, title=TITLE, appid="pyNakhla")
