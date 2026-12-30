# -*- coding: utf-8 -*-
"""Geometry and Revit helpers for Crop by Points.

pyRevit / IronPython 2.7 & CPython 3, Revit 2023-2027.
"""

import math

from Autodesk.Revit.DB import (
    BoundingBoxXYZ, BuiltInCategory, BuiltInParameter, ElementId,
    ElementTransformUtils, FilteredElementCollector, GraphicsStyleType, Line,
    LinePatternElement, Plane, SketchPlane, SubTransaction, ViewType, XYZ,
)

TITLE = "Crop by Points"
TOLERANCE = 1e-6           # feet / unit-vector tolerance
MIN_SIZE = 0.01            # feet (~3 mm): smallest accepted crop side
ANGLE_TOLERANCE = math.radians(0.01)
DASHED_STYLE_NAMES = ["<Hidden>", "<Overhead>", "<Centerline>", "<Dashed>"]

CROP_VIEW_TYPES = (
    ViewType.FloorPlan, ViewType.CeilingPlan, ViewType.EngineeringPlan,
    ViewType.AreaPlan, ViewType.Section, ViewType.Elevation, ViewType.Detail,
)


# --------------------------------------------------------------------------
# Ids, views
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


def view_problem(view):
    if view.IsTemplate:
        return "The active view is a view template."
    if view.ViewType not in CROP_VIEW_TYPES:
        return ("This kind of view ({}) isn't supported. Open a plan, ceiling plan, "
                "area plan, section, elevation or detail view.".format(view.ViewType))
    return None


def can_rotate_crop(view):
    """Revit only rotates the crop box of views that look straight down/up."""
    return abs(abs(view.ViewDirection.Normalize().Z) - 1.0) < TOLERANCE


def scope_box_param(view):
    return view.get_Parameter(BuiltInParameter.VIEWER_VOLUME_OF_INTEREST_CROP)


def scope_box_id(view):
    param = scope_box_param(view)
    if param is None:
        return None
    element_id = param.AsElementId()
    return element_id if is_valid_id(element_id) else None


# --------------------------------------------------------------------------
# Work plane and guide lines
# --------------------------------------------------------------------------

def view_plane_origin(view):
    """A point on the plane the user picks in."""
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
    """GraphicsStyle of a dashed line style, or None."""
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
    """Draw temporary detail lines. guides: [(point, direction)], each line runs
    both ways through point. Call inside a Transaction. Returns created ids."""
    length = guide_length(view)
    normal = view.ViewDirection
    planes = [view_plane_origin(view)]
    try:
        if view.SketchPlane is not None:
            planes.append(view.SketchPlane.GetPlane().Origin)
    except Exception:
        pass

    created = []
    for point, direction in guides:
        direction = direction.Normalize()
        candidates = [point] + [project_to_plane(point, origin, normal) for origin in planes]
        for candidate in candidates:
            try:
                line = Line.CreateBound(candidate.Subtract(direction.Multiply(length)),
                                        candidate.Add(direction.Multiply(length)))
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
# Rectangle math
# --------------------------------------------------------------------------

def in_plane(vector, normal):
    """vector with its component along normal removed."""
    normal = normal.Normalize()
    return vector.Subtract(normal.Multiply(vector.DotProduct(normal)))


def edge_axes(view, first, second):
    """(u, v): unit axes of the rectangle, u along first->second, in the view plane."""
    normal = view.ViewDirection.Normalize()
    u = in_plane(second.Subtract(first), normal)
    if u.GetLength() < MIN_SIZE:
        raise ValueError("Points 1 and 2 are at the same place.")
    u = u.Normalize()
    return u, normal.CrossProduct(u).Normalize()


def crop_turn_angle(view, u):
    """Smallest signed angle (radians, in-plane) that turns the crop's X axis
    onto u or a perpendicular of u. Range (-45, 45] degrees."""
    transform = view.CropBox.Transform
    angle = math.atan2(u.DotProduct(transform.BasisY), u.DotProduct(transform.BasisX))
    quarter = math.pi / 2.0
    while angle > quarter / 2.0:
        angle -= quarter
    while angle <= -quarter / 2.0:
        angle += quarter
    return angle


def rectangle_corners(points, u, v):
    """Smallest rectangle along u/v holding all points (model coordinates)."""
    origin = points[0]
    us = [point.Subtract(origin).DotProduct(u) for point in points]
    vs = [point.Subtract(origin).DotProduct(v) for point in points]
    low_u, high_u, low_v, high_v = min(us), max(us), min(vs), max(vs)
    if high_u - low_u < MIN_SIZE or high_v - low_v < MIN_SIZE:
        raise ValueError("The picked points don't make a rectangle (it has no width or height).")

    def corner(a, b):
        return origin.Add(u.Multiply(a)).Add(v.Multiply(b))
    return [corner(low_u, low_v), corner(high_u, low_v),
            corner(high_u, high_v), corner(low_u, high_v)]


# --------------------------------------------------------------------------
# Applying the crop
# --------------------------------------------------------------------------

def prepare_view(doc, view):
    """Clear scope box and crop shape and switch the crop on. Inside a Transaction."""
    if scope_box_id(view) is not None:
        param = scope_box_param(view)
        if param.IsReadOnly:
            raise ValueError("The view's scope box is set by its view template, "
                             "so the crop can't be changed.")
        param.Set(ElementId.InvalidElementId)
    manager = view.GetCropRegionShapeManager()
    if getattr(manager, "ShapeSet", False):
        manager.RemoveCropRegionShape()
    view.CropBoxActive = True
    try:
        view.CropBoxVisible = True
    except Exception:
        pass
    doc.Regenerate()


def _visible_ids(doc, view):
    return dict((id_value(item), item)
                for item in FilteredElementCollector(doc, view.Id).ToElementIds())


def _is_crop_boundary(element):
    category = getattr(element, "Category", None)
    if category is None:
        return False
    try:
        return category.BuiltInCategory == BuiltInCategory.OST_CropBoundary
    except Exception:
        crop_category = element.Document.Settings.Categories.get_Item(
            BuiltInCategory.OST_CropBoundary)
        return id_value(category.Id) == id_value(crop_category.Id)


def find_crop_element(doc, view):
    """Id of the view's crop boundary element (its crop must be visible)."""
    shown = _visible_ids(doc, view)
    sub = SubTransaction(doc)
    sub.Start()
    try:
        view.CropBoxVisible = False
        doc.Regenerate()
        hidden = _visible_ids(doc, view)
    finally:
        sub.RollBack()
    candidates = [item for value, item in shown.items() if value not in hidden]
    for item in candidates:
        element = doc.GetElement(item)
        if _is_crop_boundary(element):
            return element.Id
    if len(candidates) == 1:
        return candidates[0]
    raise ValueError("Could not find the view's crop region to rotate it.")


def _aligned(transform, u, v):
    basis = transform.BasisX.Normalize()
    return (abs(abs(basis.DotProduct(u)) - 1.0) < 1e-4
            or abs(abs(basis.DotProduct(v)) - 1.0) < 1e-4)


def rotate_crop(doc, view, angle, u, v):
    """Turn the view's crop box by angle (radians) about the view direction."""
    crop_id = find_crop_element(doc, view)
    box = view.CropBox
    centre = box.Transform.OfPoint(box.Min.Add(box.Max).Multiply(0.5))
    axis = Line.CreateBound(centre, centre.Add(view.ViewDirection.Normalize()))
    ElementTransformUtils.RotateElement(doc, crop_id, axis, angle)
    doc.Regenerate()
    if not _aligned(view.CropBox.Transform, u, v):
        # Revit turned it the other way round: undo and go the other way.
        ElementTransformUtils.RotateElement(doc, crop_id, axis, -2.0 * angle)
        doc.Regenerate()
    if not _aligned(view.CropBox.Transform, u, v):
        raise ValueError("Revit did not rotate the crop region to the picked angle.")


def fit_crop(view, corners):
    """Set the crop box (in its current orientation) to hold all corners."""
    current = view.CropBox
    inverse = current.Transform.Inverse
    xs, ys = [], []
    for point in corners:
        local = inverse.OfPoint(point)
        xs.append(local.X)
        ys.append(local.Y)
    if max(xs) - min(xs) < MIN_SIZE or max(ys) - min(ys) < MIN_SIZE:
        raise ValueError("The picked points don't make a rectangle (it has no width or height).")
    box = BoundingBoxXYZ()
    box.Transform = current.Transform
    box.Min = XYZ(min(xs), min(ys), current.Min.Z)
    box.Max = XYZ(max(xs), max(ys), current.Max.Z)
    view.CropBox = box


def apply_two_point(doc, view, first, second):
    prepare_view(doc, view)
    fit_crop(view, [first, second])
    return "rectangle"


def apply_four_point(doc, view, points):
    """Returns a description of what was done."""
    u, v = edge_axes(view, points[0], points[1])
    corners = rectangle_corners(points, u, v)
    angle = crop_turn_angle(view, u)
    rotate = abs(angle) > ANGLE_TOLERANCE
    if rotate and not can_rotate_crop(view):
        raise ValueError("Revit can only rotate the crop of plan views. In this view use "
                         "the 2-point option, or pick points 1 and 2 level with the view.")
    prepare_view(doc, view)
    if rotate:
        rotate_crop(doc, view, angle, u, v)
    fit_crop(view, corners)
    if rotate:
        return u"rectangle rotated {:.2f}°".format(math.degrees(angle))
    return "rectangle (no rotation needed)"
