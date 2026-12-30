# -*- coding: utf-8 -*-
"""Geometry and Revit helpers for Distribute Lighting.

pyRevit / IronPython 2.7 & CPython 3, Revit 2023-2027.

Spacing rule (x - 2x): a run of length L with n fixtures has spacing 2x = L / n,
and the first / last fixture sits x = L / (2n) from each end.
"""

import math

from Autodesk.Revit.DB import (
    BoundingBoxIntersectsFilter, BuiltInCategory, BuiltInParameter, ElementId,
    ElementMulticategoryFilter, ElementTransformUtils, FamilyInstance,
    FamilyPlacementType, FamilySymbol, FilteredElementCollector, GeometryInstance,
    GraphicsStyleType, IntersectionResultArray, Level, Line, LinePatternElement, Options,
    Outline, Plane, RevitLinkInstance, SetComparisonResult, SketchPlane, Solid,
    StorageType, Transform, UV, ViewType, XYZ,
)
from Autodesk.Revit.DB.Structure import StructuralType
from System.Collections.Generic import List
from pyrevit import script

TITLE = "Distribute Lighting"
TOL = 1e-6
FT_TO_MM = 304.8
MIN_LENGTH = 0.01          # feet (~3 mm)
LEVEL_GAP = 1.0            # feet: levels closer than this above the base are ignored
DASHED_STYLE_NAMES = ["<Hidden>", "<Overhead>", "<Centerline>", "<Dashed>"]

PLAN_TYPES = (ViewType.FloorPlan, ViewType.CeilingPlan, ViewType.EngineeringPlan)

# Placement kinds
FACE = "face"          # face / work-plane based -> hosted on the face above
HOSTED = "hosted"      # legacy ceiling-hosted -> host element in this model
LEVEL = "level"        # unhosted, level based

LINEAR = "Linear"
RECTANGLE = "Rectangle array"

# (BuiltInCategory name, label, on by default)
CATEGORY_CHOICES = [
    ("OST_LightingFixtures", "Lighting Fixtures", True),
    ("OST_LightingDevices", "Lighting Devices", True),
    ("OST_ElectricalFixtures", "Electrical Fixtures", True),
    ("OST_ElectricalEquipment", "Electrical Equipment", False),
    ("OST_FireAlarmDevices", "Fire Alarm Devices", True),
    ("OST_SecurityDevices", "Security Devices", True),
    ("OST_CommunicationDevices", "Communication Devices", True),
    ("OST_DataDevices", "Data Devices", True),
    ("OST_TelephoneDevices", "Telephone Devices", True),
    ("OST_NurseCallDevices", "Nurse Call Devices", True),
    ("OST_AudioVisualDevices", "Audio Visual Devices", True),
    ("OST_MechanicalControlDevices", "Mechanical Control Devices", True),
    ("OST_DuctTerminal", "Air Terminals", False),
    ("OST_Sprinklers", "Sprinklers", False),
    ("OST_PlumbingFixtures", "Plumbing Fixtures", False),
    ("OST_MechanicalEquipment", "Mechanical Equipment", False),
    ("OST_SpecialityEquipment", "Specialty Equipment", False),
    ("OST_GenericModel", "Generic Models", False),
]


def available_categories():
    """CATEGORY_CHOICES that exist in this Revit version."""
    return [choice for choice in CATEGORY_CHOICES if hasattr(BuiltInCategory, choice[0])]


DEFAULTS = {
    # Saved under a new key so the old lighting-only list doesn't carry over.
    "category_list": ",".join(name for name, _, on in CATEGORY_CHOICES if on),
    "host_floors": True,
    "copy_params": True,
    "use_spacing": False,
    "spacing_mm": 2400.0,
    "count_n": 3.0,
    "count_m": 2.0,
    "angle": 0.0,
    "mode": LINEAR,
}
BOOL_KEYS = ("host_floors", "copy_params", "use_spacing")
NUMBER_KEYS = ("spacing_mm", "count_n", "count_m")
SIGNED_KEYS = ("angle",)
TEXT_KEYS = ("category_list", "mode")

# Never copied from the sample instance.
# Height / offset ones are handled by copy_offset for the family's kind.
SKIP_PARAMS = ("ALL_MODEL_MARK", "IFC_GUID", "INSTANCE_ELEVATION_PARAM",
               "INSTANCE_FREE_HOST_OFFSET_PARAM", "FAMILY_BASE_LEVEL_OFFSET_PARAM",
               "FAMILY_TOP_LEVEL_OFFSET_PARAM", "INSTANCE_SCHEDULE_ONLY_LEVEL_PARAM")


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


def _to_number(value, default, signed=False):
    try:
        number = float(value)
    except Exception:
        return default
    if not signed and number < 0:
        return default
    return number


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
    for name in SIGNED_KEYS:
        settings[name] = _to_number(raw(name), DEFAULTS[name], signed=True)
    for name in TEXT_KEYS:
        value = raw(name)
        if value is not None:
            settings[name] = u"{}".format(value)
    return settings


def save_settings(settings):
    config = script.get_config()
    for name in BOOL_KEYS:
        config.set_option(name, bool(settings[name]))
    for name in NUMBER_KEYS + SIGNED_KEYS:
        config.set_option(name, float(settings[name]))
    for name in TEXT_KEYS:
        config.set_option(name, u"{}".format(settings[name]))
    script.save_config()


def category_names(settings):
    return [part.strip() for part in settings["category_list"].split(",") if part.strip()]


def category_ids(doc, settings):
    ids = set()
    for name in category_names(settings):
        try:
            category = doc.Settings.Categories.get_Item(getattr(BuiltInCategory, name))
            ids.add(id_value(category.Id))
        except Exception:
            pass
    return ids


# --------------------------------------------------------------------------
# Ids, names, views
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
    for bip in (BuiltInParameter.SYMBOL_NAME_PARAM, BuiltInParameter.ALL_MODEL_TYPE_NAME):
        try:
            param = element.get_Parameter(bip)
            if param is not None and param.AsString():
                return param.AsString()
        except Exception:
            pass
    try:
        return element.Name
    except Exception:
        return ""


def symbol_label(symbol):
    try:
        family = symbol.FamilyName
    except Exception:
        family = ""
    try:
        category = symbol.Category.Name
    except Exception:
        category = ""
    return u"{} | {} : {}".format(category, family, element_name(symbol))


def view_problem(view):
    if view.IsTemplate:
        return "The active view is a view template."
    if view.ViewType not in PLAN_TYPES:
        return ("Open a floor plan or reflected ceiling plan first "
                "(the active view is {}).".format(view.ViewType))
    if getattr(view, "GenLevel", None) is None:
        return "The active plan has no associated level."
    return None


def lighting_symbols(doc, settings):
    """{label: FamilySymbol} of placeable fixture / device types in the
    categories chosen in the settings."""
    wanted = category_ids(doc, settings)
    result = {}
    for symbol in FilteredElementCollector(doc).OfClass(FamilySymbol):
        try:
            if symbol.Category is None or id_value(symbol.Category.Id) not in wanted:
                continue
        except Exception:
            continue
        if placement_kind(symbol) is None:
            continue  # e.g. line-based or two-level families
        result[symbol_label(symbol)] = symbol
    return result


def sample_from_selection(doc, uidoc, settings):
    """The selected fixture / device to copy. One in the chosen categories wins;
    otherwise any selected family instance that can be placed is used."""
    wanted = category_ids(doc, settings)
    fallback = None
    for element_id in uidoc.Selection.GetElementIds():
        element = doc.GetElement(element_id)
        if not isinstance(element, FamilyInstance):
            continue
        try:
            if placement_kind(element.Symbol) is None:
                continue
            if element.Category is not None and id_value(element.Category.Id) in wanted:
                return element
            if fallback is None:
                fallback = element
        except Exception:
            pass
    return fallback


def placement_kind(symbol):
    """FACE, HOSTED, LEVEL or None (unsupported)."""
    try:
        placement = symbol.Family.FamilyPlacementType
    except Exception:
        return None
    if placement == FamilyPlacementType.WorkPlaneBased:
        return FACE
    if placement == FamilyPlacementType.OneLevelBasedHosted:
        return HOSTED
    if placement == FamilyPlacementType.OneLevelBased:
        return LEVEL
    return None


def flat_angle(vector):
    """Angle of the vector's XY projection from the X axis (degrees)."""
    return math.degrees(math.atan2(vector.Y, vector.X))


def direction(angle_deg):
    radians = math.radians(angle_deg)
    return XYZ(math.cos(radians), math.sin(radians), 0.0)


# --------------------------------------------------------------------------
# Work plane and guide lines (as in Crop by Points)
# --------------------------------------------------------------------------

def view_plane_origin(view):
    level = getattr(view, "GenLevel", None)
    if level is not None:
        origin = view.Origin
        return XYZ(origin.X, origin.Y, level.ProjectElevation)
    return view.Origin


def ensure_sketch_plane(doc, view):
    """Give the view a work plane so PickPoint works. Call inside a Transaction.
    Returns the new SketchPlane id, or None if the view already had one."""
    try:
        if view.SketchPlane is not None:
            return None
    except Exception:
        return None
    plane = Plane.CreateByNormalAndOrigin(view.ViewDirection.Normalize(), view_plane_origin(view))
    sketch_plane = SketchPlane.Create(doc, plane)
    view.SketchPlane = sketch_plane
    return sketch_plane.Id


def project_to_plane(point, origin, normal):
    normal = normal.Normalize()
    return point.Subtract(normal.Multiply(point.Subtract(origin).DotProduct(normal)))


def guide_length(view):
    try:
        box = view.CropBox
        diagonal = box.Min.DistanceTo(box.Max)
        if diagonal > 1.0:
            return min(5000.0, max(300.0, diagonal * 2.0))
    except Exception:
        pass
    return 1000.0


def find_dashed_style(doc):
    try:
        subcats = doc.Settings.Categories.get_Item(BuiltInCategory.OST_Lines).SubCategories
    except Exception:
        return None
    for name in DASHED_STYLE_NAMES:
        try:
            if subcats.Contains(name):
                style = subcats.get_Item(name).GetGraphicsStyle(GraphicsStyleType.Projection)
                if style is not None:
                    return style
        except Exception:
            pass
    try:
        solid_id = id_value(LinePatternElement.GetSolidPatternId())
    except Exception:
        solid_id = None
    for subcat in subcats:
        try:
            pattern_id = subcat.GetLinePatternId(GraphicsStyleType.Projection)
            if pattern_id is None or id_value(pattern_id) in (solid_id, -1):
                continue
            style = subcat.GetGraphicsStyle(GraphicsStyleType.Projection)
            if style is not None:
                return style
        except Exception:
            pass
    return None


def draw_guides(doc, view, guides, style):
    """Temporary detail lines through each (point, direction). Inside a Transaction."""
    length = guide_length(view)
    normal = view.ViewDirection
    planes = [view_plane_origin(view)]
    try:
        if view.SketchPlane is not None:
            planes.append(view.SketchPlane.GetPlane().Origin)
    except Exception:
        pass
    created = []
    for point, vector in guides:
        vector = vector.Normalize()
        candidates = [point] + [project_to_plane(point, origin, normal) for origin in planes]
        for candidate in candidates:
            try:
                line = Line.CreateBound(candidate.Subtract(vector.Multiply(length)),
                                        candidate.Add(vector.Multiply(length)))
                curve = doc.Create.NewDetailCurve(view, line)
            except Exception:
                continue
            if style is not None:
                try:
                    curve.LineStyle = style
                except Exception:
                    pass
            created.append(curve.Id)
            break
    return created


def delete_ids(doc, ids):
    for element_id in ids:
        try:
            doc.Delete(element_id)
        except Exception:
            pass


# --------------------------------------------------------------------------
# Layout math (x - 2x)
# --------------------------------------------------------------------------

def flat(point):
    return XYZ(point.X, point.Y, 0.0)


def distribute(length, count):
    """Offsets along a run: edge x, between 2x (spacing = length / count)."""
    count = max(1, int(count))
    step = float(length) / count
    return [(index + 0.5) * step for index in range(count)]


def count_for(length, spacing_ft):
    """Fewest fixtures so the gap between them is at most spacing_ft."""
    if spacing_ft <= TOL:
        return 1
    return max(1, int(math.ceil(abs(length) / spacing_ft - 1e-9)))


def line_frame(first, second):
    """(origin, u, length) of the run first -> second, in plan."""
    vector = flat(second).Subtract(flat(first))
    length = vector.GetLength()
    if length < MIN_LENGTH:
        raise ValueError("The two points are at the same place.")
    return flat(first), vector.Normalize(), length


def rect_frame(first, second, angle_deg):
    """(origin, u, v, length, width) of the rectangle at angle_deg holding both
    corners. length/width keep their sign so the origin stays at the first corner."""
    u = direction(angle_deg)
    v = XYZ(-u.Y, u.X, 0.0)
    diagonal = flat(second).Subtract(flat(first))
    return flat(first), u, v, diagonal.DotProduct(u), diagonal.DotProduct(v)


def linear_points(origin, u, length, count):
    return [origin.Add(u.Multiply(offset)) for offset in distribute(length, count)]


def rect_points(origin, u, v, length, width, count_u, count_v):
    points = []
    for b in distribute(width, count_v):
        for a in distribute(length, count_u):
            points.append(origin.Add(u.Multiply(a)).Add(v.Multiply(b)))
    return points


# --------------------------------------------------------------------------
# Hosts
# --------------------------------------------------------------------------

def _intersect(face, line):
    """First point where line crosses face, or None (IronPython and CPython)."""
    try:
        import clr
        holder = clr.Reference[IntersectionResultArray]()
        result = face.Intersect(line, holder)
        results = holder.Value
    except Exception:
        try:
            result, results = face.Intersect(line, None)
        except Exception:
            return None
    if result != SetComparisonResult.Overlap or results is None or results.Size == 0:
        return None
    return results.get_Item(0).XYZPoint


def _solids(geometry):
    for item in geometry:
        if isinstance(item, Solid):
            if item.Faces.Size:
                yield item
        elif isinstance(item, GeometryInstance):
            for solid in _solids(item.GetInstanceGeometry()):
                yield solid


class _Face(object):
    """A downward-facing host face in its own document's coordinates."""

    def __init__(self, face, link, transform, element_box, is_ceiling):
        self.face, self.link, self.transform = face, link, transform
        self.box = element_box  # (min_x, min_y, max_x, max_y) in world
        self.is_ceiling = is_ceiling


def next_level_height(doc, base_z):
    """Height from base_z up to the next level of this model (feet), or None."""
    above = []
    for level in FilteredElementCollector(doc).OfClass(Level):
        try:
            elevation = level.ProjectElevation
        except Exception:
            continue
        if elevation > base_z + LEVEL_GAP:
            above.append(elevation - base_z)
    return min(above) if above else None


class HostFinder(object):
    """Finds the ceiling face straight above each point, in this model or in
    linked models - only between this level and the next level up. Floor / roof
    soffits are used only where no ceiling is found (when include_floors).

    The faces near the layout are collected once, then each point is a vertical
    line test - much faster than ReferenceIntersector on models with many links.
    """

    MAX_HEIGHT = 40.0      # feet: search height when there is no level above
    START_LIFT = 0.1       # feet: the ray starts this far above the level
    MARGIN = 3.0           # feet around the layout

    def __init__(self, doc, points, base_z, include_floors):
        self.doc = doc
        self.base_z = base_z + self.START_LIFT
        # Stop just below the next level so the next floor's ceilings are never used.
        self.height = (next_level_height(doc, base_z) or self.MAX_HEIGHT) - self.START_LIFT
        self.faces = []
        self.ceiling_id = id_value(ElementId(BuiltInCategory.OST_Ceilings))
        categories = List[BuiltInCategory]()
        categories.Add(BuiltInCategory.OST_Ceilings)
        if include_floors:
            categories.Add(BuiltInCategory.OST_Floors)
            categories.Add(BuiltInCategory.OST_Roofs)
        self.category_filter = ElementMulticategoryFilter(categories)

        xs = [p.X for p in points]
        ys = [p.Y for p in points]
        self.world_min = XYZ(min(xs) - self.MARGIN, min(ys) - self.MARGIN, self.base_z)
        self.world_max = XYZ(max(xs) + self.MARGIN, max(ys) + self.MARGIN,
                             self.base_z + self.height)

        self._collect(doc, None, Transform.Identity)
        for link in FilteredElementCollector(doc).OfClass(RevitLinkInstance):
            try:
                link_doc = link.GetLinkDocument()
            except Exception:
                link_doc = None
            if link_doc is None:
                continue
            self._collect(link_doc, link, link.GetTotalTransform())

    def _local_outline(self, transform):
        inverse = transform.Inverse
        lo, hi = self.world_min, self.world_max
        corners = [inverse.OfPoint(XYZ(x, y, z))
                   for x in (lo.X, hi.X) for y in (lo.Y, hi.Y) for z in (lo.Z, hi.Z)]
        return Outline(XYZ(min(c.X for c in corners), min(c.Y for c in corners),
                           min(c.Z for c in corners)),
                       XYZ(max(c.X for c in corners), max(c.Y for c in corners),
                           max(c.Z for c in corners)))

    def _collect(self, source_doc, link, transform):
        options = Options()
        options.ComputeReferences = True
        try:
            elements = (FilteredElementCollector(source_doc)
                        .WherePasses(self.category_filter)
                        .WherePasses(BoundingBoxIntersectsFilter(self._local_outline(transform)))
                        .WhereElementIsNotElementType())
        except Exception:
            return
        for element in elements:
            try:
                is_ceiling = id_value(element.Category.Id) == self.ceiling_id
                box = element.get_BoundingBox(None)
                corners = [transform.OfPoint(XYZ(x, y, box.Min.Z))
                           for x in (box.Min.X, box.Max.X) for y in (box.Min.Y, box.Max.Y)]
                world_box = (min(c.X for c in corners), min(c.Y for c in corners),
                             max(c.X for c in corners), max(c.Y for c in corners))
                for solid in _solids(element.get_Geometry(options)):
                    for face in solid.Faces:
                        if face.Reference is None:
                            continue
                        box_uv = face.GetBoundingBox()
                        middle = UV((box_uv.Min.U + box_uv.Max.U) / 2.0,
                                    (box_uv.Min.V + box_uv.Max.V) / 2.0)
                        normal = transform.OfVector(face.ComputeNormal(middle))
                        if normal.Z < -0.3:  # faces looking down
                            self.faces.append(_Face(face, link, transform, world_box, is_ceiling))
            except Exception:
                continue

    def find(self, point):
        """(reference, world point, world normal) of the lowest ceiling face above
        (else the lowest floor/roof soffit), or None."""
        best, best_key = None, None
        for item in self.faces:
            min_x, min_y, max_x, max_y = item.box
            if not (min_x - TOL <= point.X <= max_x + TOL and min_y - TOL <= point.Y <= max_y + TOL):
                continue
            inverse = item.transform.Inverse
            start = inverse.OfPoint(XYZ(point.X, point.Y, self.base_z))
            end = inverse.OfPoint(XYZ(point.X, point.Y, self.base_z + self.height))
            try:
                hit = _intersect(item.face, Line.CreateBound(start, end))
            except Exception:
                hit = None
            if hit is None:
                continue
            world = item.transform.OfPoint(hit)
            key = (0 if item.is_ceiling else 1, world.Z)
            if best_key is None or key < best_key:
                best, best_key = (item, world, hit), key
        if best is None:
            return None
        item, world, local = best
        reference = item.face.Reference
        if item.link is not None:
            reference = reference.CreateLinkReference(item.link)
        try:
            normal = item.transform.OfVector(
                item.face.ComputeNormal(item.face.Project(local).UVPoint)).Normalize()
        except Exception:
            normal = None
        return reference, world, normal


def is_linked_reference(reference):
    try:
        return is_valid_id(reference.LinkedElementId)
    except Exception:
        return False


def on_face(vector, normal):
    if normal is None:
        return vector
    projected = vector.Subtract(normal.Multiply(vector.DotProduct(normal)))
    if projected.GetLength() < TOL:
        return vector
    return projected.Normalize()


# --------------------------------------------------------------------------
# Placement
# --------------------------------------------------------------------------

class Report(object):
    def __init__(self):
        self.placed = []
        self.no_host = 0
        self.linked_host = 0
        self.failed = 0
        self.errors = []

    def error(self, error):
        self.failed += 1
        text = u"{}".format(error)
        if text not in self.errors:
            self.errors.append(text)


def _set_param_from(target, source_param):
    target_param = None
    try:
        target_param = target.get_Parameter(source_param.Definition)
    except Exception:
        pass
    if target_param is None or target_param.IsReadOnly:
        return
    storage = source_param.StorageType
    if storage == StorageType.Double:
        target_param.Set(source_param.AsDouble())
    elif storage == StorageType.Integer:
        target_param.Set(source_param.AsInteger())
    elif storage == StorageType.String:
        value = source_param.AsString()
        if value is not None:
            target_param.Set(value)


def copy_offset(sample, target, kind):
    """Face / ceiling hosted: only the offset from the host face, so every copy
    sits on its own ceiling. Level based: the elevation from the level."""
    names = ("INSTANCE_ELEVATION_PARAM",) if kind == LEVEL else ("INSTANCE_FREE_HOST_OFFSET_PARAM",)
    for name in names:
        try:
            bip = getattr(BuiltInParameter, name)
            source = sample.get_Parameter(bip)
            dest = target.get_Parameter(bip)
            if source is not None and dest is not None and not dest.IsReadOnly:
                dest.Set(source.AsDouble())
        except Exception:
            pass


def copy_instance_params(sample, target):
    skip = set()
    for name in SKIP_PARAMS:
        try:
            skip.add(id_value(ElementId(getattr(BuiltInParameter, name))))
        except Exception:
            pass
    for param in sample.Parameters:
        try:
            if param.IsReadOnly or not param.HasValue:
                continue
            if param.StorageType == StorageType.ElementId:
                continue  # level, host, phase, ... are set by placement
            if id_value(param.Id) in skip:
                continue
            _set_param_from(target, param)
        except Exception:
            pass


def rotate_to(doc, instance, target_angle_deg):
    """Turn the instance about the vertical through its point so its hand
    (family X) direction points at target_angle_deg."""
    try:
        current = flat_angle(instance.HandOrientation)
        point = instance.Location.Point
    except Exception:
        return
    delta = (target_angle_deg - current + 180.0) % 360.0 - 180.0
    if abs(delta) < 1e-4:
        return
    axis = Line.CreateBound(point, point.Add(XYZ.BasisZ))
    ElementTransformUtils.RotateElement(doc, instance.Id, axis, math.radians(delta))


def place_all(doc, symbol, kind, level, points, angle_deg, finder, sample, copy_params):
    """Place one instance per point. Inside a Transaction. Returns a Report."""
    report = Report()
    target = direction(angle_deg)

    for point in points:
        try:
            if kind == LEVEL:
                location = XYZ(point.X, point.Y, level.ProjectElevation)
                instance = doc.Create.NewFamilyInstance(
                    location, symbol, level, StructuralType.NonStructural)
            else:
                hit = finder.find(point)
                if hit is None:
                    report.no_host += 1
                    continue
                reference, hit_point, normal = hit
                if kind == FACE:
                    instance = doc.Create.NewFamilyInstance(
                        reference, hit_point, on_face(target, normal), symbol)
                else:
                    if is_linked_reference(reference):
                        report.linked_host += 1
                        continue
                    host = doc.GetElement(reference.ElementId)
                    instance = doc.Create.NewFamilyInstance(
                        hit_point, symbol, host, level, StructuralType.NonStructural)
            report.placed.append(instance)
        except Exception as error:
            report.error(error)

    if not report.placed:
        return report

    if sample is not None:
        for instance in report.placed:
            copy_offset(sample, instance, kind)
            if copy_params:
                copy_instance_params(sample, instance)

    doc.Regenerate()
    for instance in report.placed:
        try:
            rotate_to(doc, instance, angle_deg)
        except Exception as error:
            report.errors.append(u"Rotate: {}".format(error))
    return report
