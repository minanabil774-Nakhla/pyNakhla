# -*- coding: utf-8 -*-
"""Core logic for the Schedule Level button.

For every element: find the nearest level at or below the element's own
elevation, set its reference / hosting level AND its Schedule Level to it,
then make sure the element did not move (offset is recalculated).

pyRevit / IronPython 2.7 & CPython 3, Revit 2023-2027.
"""

from Autodesk.Revit.DB import (
    BuiltInParameter, CategoryType, ElementId, ElementTransformUtils,
    FilteredElementCollector, Level, LocationCurve, LocationPoint,
    StorageType, SubTransaction, XYZ,
)

try:
    from Autodesk.Revit.DB import MEPCurve
except ImportError:          # pragma: no cover
    MEPCurve = None

TITLE = "Schedule Level"
FT_TO_MM = 304.8
LEVEL_TOL_FT = 1.0 / FT_TO_MM      # an element 1 mm under a level still counts as on it
POS_TOL_FT = 0.5 / FT_TO_MM        # allowed position drift after the change


def _bip(name):
    return getattr(BuiltInParameter, name, None)


# (level parameter, [offset parameters that hold the height above that level])
# The first level parameter found on an element is its reference level.
LEVEL_PAIRS = [
    ("RBS_START_LEVEL_PARAM", ["RBS_OFFSET_PARAM"]),                     # pipes, ducts, conduits, trays
    ("FAMILY_LEVEL_PARAM", ["INSTANCE_ELEVATION_PARAM",
                            "INSTANCE_FREE_HOST_OFFSET_PARAM"]),          # families
    ("FAMILY_BASE_LEVEL_PARAM", ["FAMILY_BASE_LEVEL_OFFSET_PARAM"]),      # columns
    ("WALL_BASE_CONSTRAINT", ["WALL_BASE_OFFSET"]),                      # walls
    ("ROOF_BASE_LEVEL_PARAM", ["ROOF_LEVEL_OFFSET_PARAM"]),              # roofs
    ("LEVEL_PARAM", ["FLOOR_HEIGHTABOVELEVEL_PARAM",
                     "CEILING_HEIGHTABOVELEVEL_PARAM"]),                  # floors, ceilings
]

SCHEDULE_LEVEL_PARAMS = ["INSTANCE_SCHEDULE_ONLY_LEVEL_PARAM", "SCHEDULE_LEVEL_PARAM"]


# --------------------------------------------------------------------------- settings
# Shift-click (config.py) stores the names of levels the button must never
# assign. Stored by name so the same list works across projects.
SKIP_OPTION = "skipped_levels"


def load_skipped():
    """-> set of level names to skip (empty if none saved)."""
    try:
        from pyrevit import script
        cfg = script.get_config()
        names = cfg.get_option(SKIP_OPTION, [])
        return set(n for n in (names or []) if n)
    except Exception:
        return set()


def save_skipped(names):
    from pyrevit import script
    cfg = script.get_config()
    cfg.set_option(SKIP_OPTION, sorted(names))
    script.save_config()


def all_levels(doc):
    levels = list(FilteredElementCollector(doc).OfClass(Level))
    return sorted(levels, key=lambda lv: lv.ProjectElevation)


# --------------------------------------------------------------------------- levels
class LevelTable(object):
    """Host-model levels sorted by elevation (internal coordinates),
    without the levels the user chose to skip."""

    def __init__(self, doc, skip_names=None):
        skip = skip_names or set()
        levels = all_levels(doc)
        self.skipped = [lv for lv in levels if lv.Name in skip]
        self.levels = [lv for lv in levels if lv.Name not in skip]

    def level_below(self, z):
        """Nearest level at or below z. Below the lowest level -> lowest, flagged."""
        chosen = None
        for level in self.levels:
            if level.ProjectElevation <= z + LEVEL_TOL_FT:
                chosen = level
            else:
                break
        if chosen is None and self.levels:
            return self.levels[0], True
        return chosen, False


# --------------------------------------------------------------------------- helpers
def _param(element, name):
    bip = _bip(name)
    if bip is None:
        return None
    try:
        return element.get_Parameter(bip)
    except Exception:
        return None


def _is_level_param(param):
    return param is not None and param.StorageType == StorageType.ElementId


def _writable(param):
    return param is not None and not param.IsReadOnly


def _same_id(a, b):
    return a is not None and b is not None and a.Equals(b)


def measure_z(element):
    """A Z value that moves exactly with the element."""
    location = element.Location
    if isinstance(location, LocationPoint):
        return location.Point.Z
    if isinstance(location, LocationCurve):
        curve = location.Curve
        return min(curve.GetEndPoint(0).Z, curve.GetEndPoint(1).Z)
    box = element.get_BoundingBox(None)
    if box is not None:
        return box.Min.Z
    return None


def datum_z(doc, element, level_param, offset_param):
    """The elevation used to pick the level below the element."""
    location = element.Location
    if isinstance(location, (LocationPoint, LocationCurve)):
        return measure_z(element)
    # Floors, ceilings, roofs: level + offset is the real working elevation
    if level_param is not None and offset_param is not None:
        level = doc.GetElement(level_param.AsElementId())
        if isinstance(level, Level):
            return level.ProjectElevation + offset_param.AsDouble()
    return measure_z(element)


def _is_mep_curve(element):
    return MEPCurve is not None and isinstance(element, MEPCurve)


def find_params(element):
    """-> (level_param, offset_param, [schedule level params])."""
    level_param = None
    offset_param = None
    for level_name, offset_names in LEVEL_PAIRS:
        param = _param(element, level_name)
        if _is_level_param(param):
            level_param = param
            for offset_name in offset_names:
                candidate = _param(element, offset_name)
                if candidate is not None and candidate.StorageType == StorageType.Double:
                    offset_param = candidate
                    break
            break
    schedule = []
    for name in SCHEDULE_LEVEL_PARAMS:
        param = _param(element, name)
        if _is_level_param(param) and not any(param.Id.Equals(p.Id) for p in schedule):
            if level_param is None or not param.Id.Equals(level_param.Id):
                schedule.append(param)
    return level_param, offset_param, schedule


def describe(element):
    try:
        name = element.Name
    except Exception:
        name = ""
    category = element.Category.Name if element.Category else "Element"
    label = u"{} {}".format(category, name).strip()
    return u"{} [{}]".format(label, element.Id)


# --------------------------------------------------------------------------- report
class Report(object):
    def __init__(self):
        self.changed = []          # element ids
        self.per_level = {}        # level name -> count
        self.already = 0
        self.below_lowest = 0
        self.not_model = 0
        self.skipped = []          # text
        self.errors = []           # text
        self.skipped_levels = []   # level names ignored (Shift-click setting)

    def touched_ids(self):
        return list(self.changed)

    def add_changed(self, element, level):
        self.changed.append(element.Id)
        self.per_level[level.Name] = self.per_level.get(level.Name, 0) + 1


# --------------------------------------------------------------------------- main work
def _restore_position(doc, element, before_z, offset_param):
    """Undo any vertical drift caused by the level change. Returns residual (ft)."""
    doc.Regenerate()
    after = measure_z(element)
    if before_z is None or after is None:
        return 0.0
    drift = after - before_z
    if abs(drift) <= POS_TOL_FT:
        return 0.0

    # 1) recalculate the offset parameter
    if _writable(offset_param):
        try:
            offset_param.Set(offset_param.AsDouble() - drift)
            doc.Regenerate()
            after = measure_z(element)
            drift = after - before_z
            if abs(drift) <= POS_TOL_FT:
                return 0.0
        except Exception:
            pass

    # 2) last resort: move it back (not for MEP runs - it would drag fittings)
    if not _is_mep_curve(element):
        try:
            ElementTransformUtils.MoveElement(doc, element.Id, XYZ(0, 0, -drift))
            doc.Regenerate()
            after = measure_z(element)
            drift = after - before_z
        except Exception:
            pass
    return drift if abs(drift) > POS_TOL_FT else 0.0


def apply_one(doc, element, table, report):
    if element.Category is None or element.Category.CategoryType != CategoryType.Model:
        report.not_model += 1
        return
    if element.GroupId is not None and not element.GroupId.Equals(ElementId.InvalidElementId):
        report.skipped.append(u"{} - inside a group".format(describe(element)))
        return

    level_param, offset_param, schedule_params = find_params(element)
    writable_level = level_param if _writable(level_param) else None
    writable_schedule = [p for p in schedule_params if _writable(p)]
    if writable_level is None and not writable_schedule:
        report.skipped.append(u"{} - no editable level parameter".format(describe(element)))
        return

    z = datum_z(doc, element, level_param, offset_param)
    if z is None:
        report.skipped.append(u"{} - no location".format(describe(element)))
        return
    target, below_lowest = table.level_below(z)
    if target is None:
        report.skipped.append(u"{} - no usable levels (all skipped?)".format(describe(element)))
        return

    to_set = [p for p in [writable_level] + writable_schedule
              if p is not None and not _same_id(p.AsElementId(), target.Id)]
    if not to_set:
        report.already += 1
        return

    before_z = measure_z(element)
    sub = SubTransaction(doc)
    sub.Start()
    try:
        for param in to_set:
            param.Set(target.Id)
        residual = 0.0
        if writable_level in to_set:
            residual = _restore_position(doc, element, before_z, offset_param)
        if residual:
            sub.RollBack()
            report.errors.append(u"{} - would move {:.0f} mm, left unchanged".format(
                describe(element), residual * FT_TO_MM))
            return
        sub.Commit()
    except Exception as error:
        if sub.HasStarted() and not sub.HasEnded():
            sub.RollBack()
        report.errors.append(u"{} - {}".format(describe(element), error))
        return

    if below_lowest:
        report.below_lowest += 1
    report.add_changed(element, target)


def apply_all(doc, elements, skip_names=None):
    table = LevelTable(doc, skip_names)
    report = Report()
    report.skipped_levels = [lv.Name for lv in table.skipped]
    for element in elements:
        apply_one(doc, element, table, report)
    return report
