# -*- coding: utf-8 -*-
"""Settings, reference and geometry helpers for Auto Dimension (MEP families).
Shared by script.py and config.py. pyRevit / IronPython 2.7 & CPython 3, Revit 2023-2027.

Coordinates: each family is dimensioned along its own two in-view axes ("h" = the
one closest to view right, "v" = perpendicular, closest to view up), so families on
rotated walls work. A position is a distance along such an axis, measured from a
point on the view plane, in feet.
"""

import math

from Autodesk.Revit.DB import (
    BoundingBoxIntersectsFilter, BuiltInCategory, BuiltInParameter, DimensionStyleType,
    DimensionType, ElementId, FamilyInstance, FamilyInstanceReferenceType,
    FilteredElementCollector, HostObjectUtils, Line, Outline, PlanarFace, ReferenceArray,
    RevitLinkInstance, ShellLayerType, SubTransaction, Transform, ViewType, Wall, XYZ,
)
from pyrevit import script

TITLE = "Auto Dimension"
TOL = 1e-6
SAME_LINE = 0.01          # feet (~3 mm): families on one line for a chain
PROBE_DISTANCE = 60.137   # feet: temporary helper lines either side while measuring a reference
SEARCH_RADIUS = 100.0     # feet: how far around the selection walls are looked for
Z_TOLERANCE = 1.0         # feet: a wall must reach the family's height within this

PLAN_TYPES = (ViewType.FloorPlan, ViewType.CeilingPlan, ViewType.EngineeringPlan,
              ViewType.AreaPlan)
SECTION_TYPES = (ViewType.Section, ViewType.Elevation, ViewType.Detail)

# (BuiltInCategory name, label)
CATEGORY_CHOICES = [
    ("OST_ElectricalFixtures", "Electrical Fixtures"),
    ("OST_ElectricalEquipment", "Electrical Equipment"),
    ("OST_LightingFixtures", "Lighting Fixtures"),
    ("OST_LightingDevices", "Lighting Devices"),
    ("OST_CommunicationDevices", "Communication Devices"),
    ("OST_DataDevices", "Data Devices"),
    ("OST_FireAlarmDevices", "Fire Alarm Devices"),
    ("OST_SecurityDevices", "Security Devices"),
    ("OST_NurseCallDevices", "Nurse Call Devices"),
    ("OST_TelephoneDevices", "Telephone Devices"),
    ("OST_MechanicalEquipment", "Mechanical Equipment"),
    ("OST_DuctTerminal", "Air Terminals"),
    ("OST_PlumbingFixtures", "Plumbing Fixtures"),
    ("OST_Sprinklers", "Sprinklers"),
    ("OST_GenericModel", "Generic Models"),
]

REF_TYPES = [
    ("CenterLeftRight", "Center (Left/Right)"),
    ("CenterFrontBack", "Center (Front/Back)"),
    ("CenterElevation", "Center (Elevation)"),
    ("Left", "Left"), ("Right", "Right"),
    ("Front", "Front"), ("Back", "Back"),
    ("Bottom", "Bottom"), ("Top", "Top"),
    ("StrongReference", "Strong Reference"),
    ("WeakReference", "Weak Reference"),
]
FALLBACK_TYPES = ("CenterLeftRight", "CenterFrontBack", "CenterElevation")

DEFAULTS = {
    "categories": ",".join(name for name, _ in CATEGORY_CHOICES if name != "OST_GenericModel"),
    "ref_x": "Center (Left/Right)",
    "ref_y": "Center (Front/Back)",
    "ref_z": "Center (Elevation)",
    "ask_reference": True,
    "to_walls": True,
    "include_links": True,
    "chain": True,
    "sec_height": True,
    "offset_mm": 8.0,
    "tier_mm": 7.0,
    "min_gap_mm": 100.0,
    "dim_type": "",
}
BOOL_KEYS = ("ask_reference", "to_walls", "include_links", "chain", "sec_height")
NUMBER_KEYS = ("offset_mm", "tier_mm", "min_gap_mm")
TEXT_KEYS = ("categories", "ref_x", "ref_y", "ref_z", "dim_type")


# --------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------

def _to_bool(value, default):
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    text = str(value).strip().lower()
    if text in ("true", "1", "yes"):
        return True
    if text in ("false", "0", "no"):
        return False
    return default


def _to_number(value, default):
    try:
        number = float(value)
    except Exception:
        return default
    return number if number >= 0 else default


def load_settings():
    settings = dict(DEFAULTS)
    try:
        config = script.get_config()
    except Exception:
        return settings

    def raw(name):
        try:
            return config.get_option(name, None)
        except Exception:
            return None

    for name in BOOL_KEYS:
        settings[name] = _to_bool(raw(name), DEFAULTS[name])
    for name in NUMBER_KEYS:
        settings[name] = _to_number(raw(name), DEFAULTS[name])
    for name in TEXT_KEYS:
        value = raw(name)
        if value is not None:
            settings[name] = u"{}".format(value)
    return settings


def save_settings(settings):
    config = script.get_config()
    for name in BOOL_KEYS:
        config.set_option(name, bool(settings[name]))
    for name in NUMBER_KEYS:
        config.set_option(name, float(settings[name]))
    for name in TEXT_KEYS:
        config.set_option(name, u"{}".format(settings[name]))
    script.save_config()


def category_set(settings):
    return set(part.strip() for part in settings["categories"].split(",") if part.strip())


def paper_to_model(view, millimetres):
    scale = view.Scale if view.Scale > 0 else 100
    return float(millimetres) / 304.8 * scale


# --------------------------------------------------------------------------
# Ids, names
# --------------------------------------------------------------------------

def id_value(value):
    if hasattr(value, "Id"):
        value = value.Id
    if hasattr(value, "Value"):
        return int(value.Value)
    return int(value.IntegerValue)


def is_valid_id(element_id):
    return (element_id is not None
            and id_value(element_id) != id_value(ElementId.InvalidElementId))


def element_name(element):
    try:
        return element.Name
    except Exception:
        pass
    for bip in (BuiltInParameter.SYMBOL_NAME_PARAM, BuiltInParameter.ALL_MODEL_TYPE_NAME):
        try:
            param = element.get_Parameter(bip)
            if param is not None and param.AsString():
                return param.AsString()
        except Exception:
            pass
    return ""


def category_key(element):
    category = getattr(element, "Category", None)
    if category is None:
        return None
    try:
        return str(category.BuiltInCategory)
    except Exception:
        pass
    value = id_value(category.Id)
    for name, _ in CATEGORY_CHOICES:
        try:
            if id_value(category.Document.Settings.Categories.get_Item(
                    getattr(BuiltInCategory, name)).Id) == value:
                return name
        except Exception:
            pass
    return None


def linear_dimension_types(doc):
    found = []
    for dim_type in FilteredElementCollector(doc).OfClass(DimensionType):
        try:
            if dim_type.StyleType == DimensionStyleType.Linear:
                found.append(dim_type)
        except Exception:
            pass
    return sorted(found, key=element_name)


def find_dimension_type(doc, name):
    if not name:
        return None
    for dim_type in linear_dimension_types(doc):
        if element_name(dim_type) == name:
            return dim_type
    return None


# --------------------------------------------------------------------------
# Views
# --------------------------------------------------------------------------

def view_kind(view):
    if view.IsTemplate:
        return None
    if view.ViewType in PLAN_TYPES:
        return "plan"
    if view.ViewType in SECTION_TYPES:
        return "section"
    return None


class Frame(object):
    """View plane axes and a point on the view plane."""

    def __init__(self, view):
        self.view = view
        self.h = view.RightDirection.Normalize()
        self.v = view.UpDirection.Normalize()
        self.n = view.ViewDirection.Normalize()
        origin = view.Origin
        level = getattr(view, "GenLevel", None)
        if level is not None:
            origin = XYZ(origin.X, origin.Y, level.ProjectElevation)
        self.origin = origin
        self.plane_origins = [origin]
        try:
            if view.SketchPlane is not None:
                self.plane_origins.append(view.SketchPlane.GetPlane().Origin)
        except Exception:
            pass

    def pos(self, point, axis):
        return point.Subtract(self.origin).DotProduct(axis)

    def line(self, axis, along_from, along_to, across_axis, across):
        """Bound line along axis, at position `across` on across_axis (both in the view plane)."""
        if abs(along_to - along_from) < 0.01:
            along_to = along_from + 0.5
        base = self.origin.Add(across_axis.Multiply(across))
        return Line.CreateBound(base.Add(axis.Multiply(along_from)),
                                base.Add(axis.Multiply(along_to)))

    def family_axes(self, instance, kind):
        """(h, v) unit axes in the view plane following the family's orientation.
        Sections keep the view's axes (heights must stay vertical)."""
        if kind == "section":
            return self.h, self.v
        best = None
        try:
            transform = instance.GetTransform()
            bases = [transform.BasisX, transform.BasisY, transform.BasisZ]
        except Exception:
            bases = []
        for basis in bases:
            flat = basis.Subtract(self.n.Multiply(basis.DotProduct(self.n)))
            if best is None or flat.GetLength() > best.GetLength():
                best = flat
        if best is None or best.GetLength() < 1e-3:
            return self.h, self.v
        u = best.Normalize()
        w = self.n.CrossProduct(u).Normalize()
        # The candidate closest to view right becomes "h"; v = n x h (closest to view up).
        h = max([u, w, u.Negate(), w.Negate()], key=lambda a: a.DotProduct(self.h))
        return h, self.n.CrossProduct(h).Normalize()

    def angle_key(self, axis):
        """Rounded angle of axis in the view plane (for grouping parallel families)."""
        angle = math.degrees(math.atan2(axis.DotProduct(self.v), axis.DotProduct(self.h)))
        return int(round(angle * 10.0))


# --------------------------------------------------------------------------
# Selection and family references
# --------------------------------------------------------------------------

def selected_families(doc, uidoc, settings):
    wanted = category_set(settings)
    found = []
    for element_id in uidoc.Selection.GetElementIds():
        element = doc.GetElement(element_id)
        if isinstance(element, FamilyInstance) and category_key(element) in wanted:
            found.append(element)
    return found


def _ref_type(name):
    return getattr(FamilyInstanceReferenceType, name)


def named_references(instance):
    """[(name, Reference)] for every named/standard reference the instance exposes."""
    result, seen = [], set()
    for type_name, label in REF_TYPES:
        try:
            refs = instance.GetReferences(_ref_type(type_name))
        except Exception:
            continue
        for ref in refs:
            try:
                key = ref.ConvertToStableRepresentation(instance.Document)
            except Exception:
                key = None
            if key in seen:
                continue
            seen.add(key)
            name = ""
            try:
                name = instance.GetReferenceName(ref) or ""
            except Exception:
                pass
            result.append((name or label, ref))
    return result


def reference_name_counts(instances):
    """{name: number of instances having it}"""
    counts = {}
    for instance in instances:
        for name in set(name for name, _ in named_references(instance)):
            counts[name] = counts.get(name, 0) + 1
    return counts


def candidate_references(instance, name):
    """References to try for one axis: those named `name`, then the center ones."""
    refs = [ref for ref_name, ref in named_references(instance) if ref_name == name]
    for type_name in FALLBACK_TYPES:
        try:
            refs.extend(instance.GetReferences(_ref_type(type_name)))
        except Exception:
            pass
    return refs


def _detail_line(doc, frame, start, end):
    """Temporary detail line in the view; tries the view's planes."""
    for origin in [None] + frame.plane_origins:
        try:
            if origin is None:
                a, b = start, end
            else:
                a = start.Subtract(frame.n.Multiply(start.Subtract(origin).DotProduct(frame.n)))
                b = end.Subtract(frame.n.Multiply(end.Subtract(origin).DotProduct(frame.n)))
            return doc.Create.NewDetailCurve(frame.view, Line.CreateBound(a, b))
        except Exception:
            continue
    return None


class Fixture(object):
    """One selected family with its measured references."""

    def __init__(self, instance, frame, kind):
        self.instance = instance
        self.refs = {}       # axis key -> (Reference, position along self.axes[key])
        self.point = instance_point(instance)
        h, v = frame.family_axes(instance, kind)
        self.axes = {"h": h, "v": v}
        self.extent = {}     # axis key -> (min, max) along that axis
        box = None
        try:
            box = instance.get_BoundingBox(frame.view) or instance.get_BoundingBox(None)
        except Exception:
            pass
        corners = [self.point]
        if box is not None:
            low, high = box.Min, box.Max
            corners = [box.Transform.OfPoint(XYZ(x, y, z))
                       for x in (low.X, high.X) for y in (low.Y, high.Y) for z in (low.Z, high.Z)]
        for key in ("h", "v"):
            values = [frame.pos(c, self.axes[key]) for c in corners]
            self.extent[key] = (min(values), max(values))

    def pos(self, frame, point, key):
        return frame.pos(point, self.axes[key])


def other_key(key):
    return "v" if key == "h" else "h"


def instance_point(instance):
    location = getattr(instance, "Location", None)
    point = getattr(location, "Point", None)
    if point is not None:
        return point
    try:
        return instance.GetTransform().Origin
    except Exception:
        box = instance.get_BoundingBox(None)
        return box.Min.Add(box.Max).Multiply(0.5)


def measure_fixtures(doc, frame, instances, names, kind):
    """Find, for each instance and axis, the reference to use and where it is.

    names: {axis key: reference name}. Every candidate is measured by dimensioning it
    between two temporary detail lines (PROBE_DISTANCE either side of the family)
    inside a SubTransaction that is rolled back. Call inside a Transaction.
    Returns [Fixture]."""
    fixtures = [Fixture(instance, frame, kind) for instance in instances]
    sub = SubTransaction(doc)
    sub.Start()
    try:
        probes = []   # (fixture, key, ref, dimension, low anchor position)
        for fixture in fixtures:
            for key, name in names.items():
                axis = fixture.axes[key]
                across = fixture.axes[other_key(key)]
                centre = frame.pos(fixture.point, axis)
                anchors = []
                for sign in (-1.0, 1.0):
                    at = fixture.point.Add(axis.Multiply(sign * PROBE_DISTANCE))
                    curve = _detail_line(doc, frame, at.Subtract(across), at.Add(across))
                    if curve is not None:
                        anchors.append(curve.GeometryCurve.Reference)
                if len(anchors) < 2:
                    continue
                across_pos = frame.pos(fixture.point, across)
                line = frame.line(axis, centre - PROBE_DISTANCE - 1.0,
                                  centre + PROBE_DISTANCE + 1.0, across, across_pos)
                for ref in candidate_references(fixture.instance, name):
                    refs = ReferenceArray()
                    refs.Append(anchors[0])
                    refs.Append(ref)
                    refs.Append(anchors[1])
                    try:
                        dimension = doc.Create.NewDimension(frame.view, line, refs)
                    except Exception:
                        continue
                    if dimension is not None:
                        probes.append((fixture, key, ref, dimension, centre - PROBE_DISTANCE))
        doc.Regenerate()
        for fixture, key, ref, dimension, low in probes:
            if key in fixture.refs:
                continue       # first working candidate wins (chosen name before fallbacks)
            try:
                segments = dimension.Segments
                if segments.Size != 2:
                    continue
                first, second = segments.get_Item(0).Value, segments.get_Item(1).Value
            except Exception:
                continue
            if first is None or second is None:
                continue
            if abs(first + second - 2.0 * PROBE_DISTANCE) > 1e-4:
                continue       # reference outside the probe range: can't place it
            fixture.refs[key] = (ref, low + first)
    finally:
        sub.RollBack()
    return fixtures


# --------------------------------------------------------------------------
# Walls (host and linked)
# --------------------------------------------------------------------------

class WallFace(object):
    def __init__(self, reference, origin, normal, wall, transform):
        self.reference = reference
        self.origin = origin
        self.normal = normal
        self.wall = wall
        self.transform = transform
        curve = getattr(wall.Location, "Curve", None)
        self.ends = [transform.OfPoint(curve.GetEndPoint(i)) for i in (0, 1)] if curve else []
        self.half_width = 0.5 * getattr(wall, "Width", 0.0)
        self.z_range = None
        try:
            box = wall.get_BoundingBox(None)
            zs = [transform.OfPoint(XYZ(x, y, z)).Z
                  for x in (box.Min.X, box.Max.X) for y in (box.Min.Y, box.Max.Y)
                  for z in (box.Min.Z, box.Max.Z)]
            self.z_range = (min(zs), max(zs))
        except Exception:
            pass

    def spans(self, point, axis):
        """True if the face is in front of point when looking along axis."""
        if not self.ends:
            return False
        # Horizontal direction across the face.
        across = self.normal.CrossProduct(XYZ.BasisZ)
        if across.GetLength() < TOL:
            return False
        across = across.Normalize()
        values = [end.Subtract(point).DotProduct(across) for end in self.ends]
        margin = self.half_width + 0.05
        if not (min(values) - margin <= 0.0 <= max(values) + margin):
            return False
        if self.z_range is not None:
            low, high = self.z_range
            if not (low - Z_TOLERANCE <= point.Z <= high + Z_TOLERANCE):
                return False
        return True


def _outline(points, transform=None):
    if transform is not None:
        inverse = transform.Inverse
        corners = []
        for point in points:
            corners.append(inverse.OfPoint(point))
        points = corners
    xs = [p.X for p in points]
    ys = [p.Y for p in points]
    zs = [p.Z for p in points]
    r = SEARCH_RADIUS
    return Outline(XYZ(min(xs) - r, min(ys) - r, min(zs) - r),
                   XYZ(max(xs) + r, max(ys) + r, max(zs) + r))


def _box_corners(points):
    xs = [p.X for p in points]
    ys = [p.Y for p in points]
    zs = [p.Z for p in points]
    return [XYZ(x, y, z) for x in (min(xs), max(xs)) for y in (min(ys), max(ys))
            for z in (min(zs), max(zs))]


def _wall_faces(wall, transform, link):
    faces = []
    for side in (ShellLayerType.Exterior, ShellLayerType.Interior):
        try:
            refs = HostObjectUtils.GetSideFaces(wall, side)
        except Exception:
            continue
        for ref in refs:
            try:
                face = wall.GetGeometryObjectFromReference(ref)
            except Exception:
                continue
            if not isinstance(face, PlanarFace):
                continue
            normal = transform.OfVector(face.FaceNormal).Normalize()
            if abs(normal.Z) > 1e-3:
                continue
            reference = ref
            if link is not None:
                try:
                    reference = ref.CreateLinkReference(link)
                except Exception:
                    continue
            faces.append(WallFace(reference, transform.OfPoint(face.Origin), normal,
                                  wall, transform))
    return faces


def collect_wall_faces(doc, view, points, include_links):
    faces = []
    identity = Transform.Identity
    try:
        host_walls = FilteredElementCollector(doc, view.Id).OfClass(Wall)
    except Exception:
        host_walls = []
    for wall in host_walls:
        faces.extend(_wall_faces(wall, identity, None))
    if not include_links:
        return faces
    corners = _box_corners(points)
    for link in FilteredElementCollector(doc, view.Id).OfClass(RevitLinkInstance):
        link_doc = link.GetLinkDocument()
        if link_doc is None:
            continue
        transform = link.GetTotalTransform()
        flt = BoundingBoxIntersectsFilter(_outline(corners, transform))
        for wall in FilteredElementCollector(link_doc).OfClass(Wall).WherePasses(flt):
            faces.extend(_wall_faces(wall, transform, link))
    return faces


def nearest_faces(frame, faces, point, axis, position):
    """(face below, distance), (face above, distance) along axis from position."""
    below = above = None
    for face in faces:
        if abs(abs(face.normal.DotProduct(axis)) - 1.0) > 1e-3:
            continue
        if not face.spans(point, axis):
            continue
        distance = frame.pos(face.origin, axis) - position
        if distance < 0:
            if below is None or -distance < below[1]:
                below = (face, -distance)
        else:
            if above is None or distance < above[1]:
                above = (face, distance)
    return below, above


# --------------------------------------------------------------------------
# Levels (section heights)
# --------------------------------------------------------------------------

def instance_level(doc, instance):
    level_id = getattr(instance, "LevelId", None)
    if not is_valid_id(level_id):
        for bip in (BuiltInParameter.FAMILY_LEVEL_PARAM,
                    BuiltInParameter.INSTANCE_REFERENCE_LEVEL_PARAM,
                    BuiltInParameter.INSTANCE_SCHEDULE_ONLY_LEVEL_PARAM,
                    BuiltInParameter.SCHEDULE_LEVEL_PARAM):
            try:
                param = instance.get_Parameter(bip)
                if param is not None and is_valid_id(param.AsElementId()):
                    level_id = param.AsElementId()
                    break
            except Exception:
                pass
    if not is_valid_id(level_id):
        return None
    return doc.GetElement(level_id)


# --------------------------------------------------------------------------
# Building the dimension strings
# --------------------------------------------------------------------------

class Job(object):
    """One dimension string to create."""

    def __init__(self, axis, across_axis, pairs, across, label):
        self.axis = axis                          # direction the dimension measures along
        self.across_axis = across_axis            # perpendicular, in the view plane
        self.refs = [p[0] for p in pairs]         # [Reference]
        self.positions = [p[1] for p in pairs]    # their positions along axis
        self.across = across                      # dimension line position on across_axis
        self.label = label


def _dedupe(pairs):
    """pairs [(ref, position)] sorted, removing references at the same position."""
    pairs = sorted(pairs, key=lambda item: item[1])
    result = []
    for ref, position in pairs:
        if result and abs(result[-1][1] - position) < 1e-4:
            continue
        result.append((ref, position))
    return result


def _group_lines(frame, fixtures, key):
    """Groups of parallel fixtures whose `other axis` reference is on one line
    (for chains along key)."""
    other = other_key(key)
    by_angle = {}
    for fixture in fixtures:
        if key in fixture.refs and other in fixture.refs:
            by_angle.setdefault(frame.angle_key(fixture.axes["h"]), []).append(fixture)
    groups = []
    for usable in by_angle.values():
        usable.sort(key=lambda f: f.refs[other][1])
        current = []
        for fixture in usable:
            if current and abs(fixture.refs[other][1] - current[0].refs[other][1]) > SAME_LINE:
                groups.append(current)
                current = []
            current.append(fixture)
        if current:
            groups.append(current)
    return [group for group in groups if len(group) >= 2]


def plan_jobs(doc, frame, fixtures, faces, settings, kind):
    """Return ([Job], [skipped message])."""
    view = frame.view
    offset = paper_to_model(view, settings["offset_mm"])
    tier = paper_to_model(view, settings["tier_mm"])
    min_gap = float(settings["min_gap_mm"]) / 304.8
    jobs, notes = [], []

    keys = ["h", "v"] if kind == "plan" else ["h"]
    chained = set()   # (fixture id, key)

    if settings["chain"]:
        for key in keys:
            other = other_key(key)
            for group in _group_lines(frame, fixtures, key):
                group.sort(key=lambda f: f.refs[key][1])
                axis, across_axis = group[0].axes[key], group[0].axes[other]
                pairs = [f.refs[key] for f in group]
                if settings["to_walls"] and faces:
                    first, last = group[0], group[-1]
                    below, _ = nearest_faces(frame, faces, first.point, axis, first.refs[key][1])
                    _, above = nearest_faces(frame, faces, last.point, axis, last.refs[key][1])
                    for found in (below, above):
                        if found is not None and found[1] >= min_gap:
                            face = found[0]
                            pairs.append((face.reference, frame.pos(face.origin, axis)))
                pairs = _dedupe(pairs)
                if len(pairs) < 2:
                    continue
                across = max(f.extent[other][1] for f in group) + offset + tier
                jobs.append(Job(axis, across_axis, pairs, across, "chain"))
                for f in group:
                    chained.add((id_value(f.instance), key))

    if settings["to_walls"]:
        if not faces:
            notes.append("No walls found near the selection (host{}).".format(
                " or linked" if settings["include_links"] else ""))
        else:
            for fixture in fixtures:
                for key in keys:
                    if key not in fixture.refs or (id_value(fixture.instance), key) in chained:
                        continue
                    axis, across_axis = fixture.axes[key], fixture.axes[other_key(key)]
                    ref, position = fixture.refs[key]
                    below, above = nearest_faces(frame, faces, fixture.point, axis, position)
                    options = [item for item in (below, above) if item is not None]
                    if not options:
                        continue
                    face, distance = min(options, key=lambda item: item[1])
                    if distance < min_gap:
                        continue   # the family sits on that wall: no dimension needed
                    pairs = _dedupe([(ref, position),
                                     (face.reference, frame.pos(face.origin, axis))])
                    if len(pairs) < 2:
                        continue
                    across = fixture.extent[other_key(key)][1] + offset
                    jobs.append(Job(axis, across_axis, pairs, across, "wall"))

    if kind == "section" and settings["sec_height"]:
        for fixture in fixtures:
            if "v" not in fixture.refs or abs(fixture.axes["v"].Z) < 0.999:
                continue
            level = instance_level(doc, fixture.instance)
            if level is None:
                notes.append(u"{}: no level for its height.".format(id_value(fixture.instance)))
                continue
            axis = fixture.axes["v"]
            ref, position = fixture.refs["v"]
            level_pos = frame.pos(XYZ(frame.origin.X, frame.origin.Y, level.ProjectElevation),
                                  axis)
            pairs = _dedupe([(level.GetPlaneReference(), level_pos), (ref, position)])
            if len(pairs) < 2:
                continue
            across = fixture.extent["h"][1] + offset
            jobs.append(Job(axis, fixture.axes["h"], pairs, across, "height"))
    return jobs, notes


def create_jobs(doc, frame, jobs, dim_type):
    """Create the dimensions. Call inside a Transaction. Returns (created, failed)."""
    created, failed = 0, 0
    for job in jobs:
        refs = ReferenceArray()
        for ref in job.refs:
            refs.Append(ref)
        line = frame.line(job.axis, min(job.positions), max(job.positions),
                          job.across_axis, job.across)
        sub = SubTransaction(doc)
        sub.Start()
        try:
            if dim_type is not None:
                dimension = doc.Create.NewDimension(frame.view, line, refs, dim_type)
            else:
                dimension = doc.Create.NewDimension(frame.view, line, refs)
            if dimension is None:
                raise ValueError("no dimension")
            sub.Commit()
            created += 1
        except Exception:
            if sub.HasStarted() and not sub.HasEnded():
                sub.RollBack()
            failed += 1
    return created, failed
