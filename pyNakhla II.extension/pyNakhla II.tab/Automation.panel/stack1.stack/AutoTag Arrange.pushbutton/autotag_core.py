# -*- coding: utf-8 -*-
"""Revit helpers and saved settings shared by script.py and config.py
(Auto Tag + Arrange). pyRevit / IronPython 2.7, Revit 2023-2027.
"""

import json

from Autodesk.Revit.DB import (
    BuiltInCategory, Element, ElementId, FamilySymbol,
    FilteredElementCollector, GraphicsStyleType, Line, LinePatternElement,
    Plane, SketchPlane, Transaction, View3D, ViewType, XYZ,
)
from pyrevit import script

TITLE = "Auto Tag + Arrange"
TOLERANCE = 1e-6  # feet
MM_PER_FOOT = 304.8

ALIGN_OPTIONS = ("beyond", "inside")
STYLE_OPTIONS = ("straight", "orthogonal", "angled")
DEFAULTS = {
    "leader_style": "straight",  # straight, orthogonal (90 deg), or angled (dial + shoulder)
    "angle": 90,           # degrees, 15-degree steps, 0 = view right, anticlockwise
    "align": "beyond",     # tags beyond the line, or on the element side of it
    "offset_mm": 2.0,      # paper mm between the line and the tags
    "gap_mm": 1.5,         # paper mm minimum gap between neighbouring tags
    "pitch_mm": 0.0,       # paper mm between tag centres; 0 = from tag size + gap
    "shoulder_mm": 3.0,    # paper mm minimum horizontal shoulder (angled style)
    "fill_line": False,    # spread the tags over the whole drawn line
    "create_tags": True,   # tag selected elements that have no tag in the view
    "tag_types": {},       # {"<tag category id>": ["Family", "Type"]}
}
DASHED_STYLE_NAMES = ["<Hidden>", "<Overhead>", "<Centerline>", "<Dashed>"]


# --------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------

def snap_angle(value):
    return int(round(float(value) / 15.0)) * 15 % 360


def _to_float(value, default):
    try:
        return float(str(value).replace(",", "."))
    except Exception:
        return default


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


def _to_type_map(value):
    if value is None:
        return {}
    if not isinstance(value, dict):
        try:
            value = json.loads(str(value))
        except Exception:
            return {}
    result = {}
    for key, pair in value.items():
        try:
            family, type_name = pair[0], pair[1]
            result[str(key)] = [str(family), str(type_name)]
        except Exception:
            pass
    return result


def load_settings():
    settings = dict(DEFAULTS)
    settings["tag_types"] = {}
    try:
        config = script.get_config()
    except Exception:
        return settings

    def raw(name):
        try:
            return config.get_option(name, None)
        except Exception:
            return None

    angle = _to_float(raw("angle"), None)
    if angle is not None:
        settings["angle"] = snap_angle(angle)
    align = raw("align")
    if align is not None and str(align) in ALIGN_OPTIONS:
        settings["align"] = str(align)
    style = raw("leader_style")
    if style is not None and str(style) in STYLE_OPTIONS:
        settings["leader_style"] = str(style)
    for name in ("offset_mm", "shoulder_mm", "gap_mm", "pitch_mm"):
        value = _to_float(raw(name), None)
        if value is not None and value >= 0:
            settings[name] = value
    settings["create_tags"] = _to_bool(raw("create_tags"), DEFAULTS["create_tags"])
    settings["fill_line"] = _to_bool(raw("fill_line"), DEFAULTS["fill_line"])
    settings["tag_types"] = _to_type_map(raw("tag_types"))
    return settings


def save_settings(settings):
    config = script.get_config()
    config.set_option("leader_style", settings["leader_style"])
    config.set_option("angle", snap_angle(settings["angle"]))
    config.set_option("align", settings["align"])
    config.set_option("offset_mm", float(settings["offset_mm"]))
    config.set_option("fill_line", bool(settings["fill_line"]))
    config.set_option("shoulder_mm", float(settings["shoulder_mm"]))
    config.set_option("gap_mm", float(settings["gap_mm"]))
    config.set_option("pitch_mm", float(settings["pitch_mm"]))
    config.set_option("create_tags", bool(settings["create_tags"]))
    config.set_option("tag_types", json.dumps(settings["tag_types"]))
    script.save_config()


def paper_mm_to_feet(mm, view_scale):
    return float(mm) / MM_PER_FOOT * float(view_scale)


# --------------------------------------------------------------------------
# Elements
# --------------------------------------------------------------------------

def id_value(value):
    if hasattr(value, "Id"):
        value = value.Id
    if hasattr(value, "Value"):
        return int(value.Value)
    return int(value.IntegerValue)


def is_valid_id(element_id):
    return element_id is not None and id_value(element_id) != id_value(ElementId.InvalidElementId)


def owner_view_ids(view):
    """The active view, plus its primary view when it is a dependent view."""
    ids = set([id_value(view.Id)])
    try:
        primary = view.GetPrimaryViewId()
        if is_valid_id(primary):
            ids.add(id_value(primary))
    except Exception:
        pass
    return ids


def element_label(element):
    try:
        category = element.Category.Name if element.Category else "-"
    except Exception:
        category = "-"
    return "{} ({})".format(id_value(element.Id), category)


def check_editable(tag):
    if tag.Pinned:
        raise ValueError("Pinned. Unpin the tag first.")
    if is_valid_id(tag.GroupId):
        raise ValueError("In a group. Edit the group separately.")
    if getattr(tag, "IsOrphaned", False):
        raise ValueError("The tag is orphaned; restore its reference first.")
    if is_valid_id(tag.MultiReferenceAnnotationId):
        raise ValueError("Controlled by a multi-reference annotation.")


def collect_tag_types(doc):
    """{"<tag category id>": {"name": category name, "types": [(family, type, id)]}}"""
    result = {}
    for symbol in FilteredElementCollector(doc).OfClass(FamilySymbol):
        category = symbol.Category
        if category is None:
            continue
        try:
            if not str(category.BuiltInCategory).endswith("Tags"):
                continue
            key = str(id_value(category.Id))
            entry = result.setdefault(key, {"name": category.Name, "types": []})
            entry["types"].append(
                (symbol.FamilyName, Element.Name.GetValue(symbol), symbol.Id))
        except Exception:
            continue
    for entry in result.values():
        entry["types"].sort(key=lambda item: (item[0].lower(), item[1].lower()))
    return result


def resolve_tag_types(doc, saved):
    """Map tag category id (int) -> ElementId of the saved tag type, if loaded."""
    result = {}
    if not saved:
        return result
    available = collect_tag_types(doc)
    for key, pair in saved.items():
        entry = available.get(str(key))
        if not entry:
            continue
        for family, type_name, type_id in entry["types"]:
            if family == pair[0] and type_name == pair[1]:
                result[int(key)] = type_id
                break
    return result


# --------------------------------------------------------------------------
# Geometry
# --------------------------------------------------------------------------

def flatten(vector, view):
    normal = view.ViewDirection.Normalize()
    return vector.Subtract(normal.Multiply(vector.DotProduct(normal)))


def box_corners(box):
    transform = box.Transform
    for x in (box.Min.X, box.Max.X):
        for y in (box.Min.Y, box.Max.Y):
            for z in (box.Min.Z, box.Max.Z):
                yield transform.OfPoint(XYZ(x, y, z))


def in_crop(view, point):
    """True when the point is inside the active crop region (ignoring depth)."""
    try:
        if not view.CropBoxActive:
            return True
        crop = view.CropBox
        local = crop.Transform.Inverse.OfPoint(point)
        return (crop.Min.X - TOLERANCE <= local.X <= crop.Max.X + TOLERANCE
                and crop.Min.Y - TOLERANCE <= local.Y <= crop.Max.Y + TOLERANCE)
    except Exception:
        return True


# --------------------------------------------------------------------------
# Temporary work plane and guide lines (same approach as Multi Drag)
# --------------------------------------------------------------------------

def ensure_view_sketch_plane(doc, view, origin):
    """Give the view a work plane for PickPoint. Returns the temporary id or None."""
    try:
        if view.SketchPlane is not None:
            return None
    except Exception:
        return None
    transaction = Transaction(doc, "Temporary Work Plane")
    try:
        transaction.Start()
        normal = view.ViewDirection
        if normal is None or normal.GetLength() < 1e-9:
            normal = XYZ.BasisZ
        plane = Plane.CreateByNormalAndOrigin(normal.Normalize(), origin or view.Origin)
        sketch_plane = SketchPlane.Create(doc, plane)
        view.SketchPlane = sketch_plane
        transaction.Commit()
        return sketch_plane.Id
    except Exception:
        if transaction.HasStarted() and not transaction.HasEnded():
            transaction.RollBack()
        return None


def _guide_length(view):
    try:
        crop = view.CropBox
        if crop:
            diagonal = crop.Min.DistanceTo(crop.Max)
            if diagonal > 1.0:
                return max(500.0, diagonal * 2.0)
    except Exception:
        pass
    return 1000.0


def _find_dashed_style(doc):
    try:
        lines = doc.Settings.Categories.get_Item(BuiltInCategory.OST_Lines)
        subcategories = lines.SubCategories
    except Exception:
        return None
    for name in DASHED_STYLE_NAMES:
        try:
            if subcategories.Contains(name):
                style = subcategories.get_Item(name).GetGraphicsStyle(GraphicsStyleType.Projection)
                if style is not None:
                    return style
        except Exception:
            pass
    try:
        solid_id = id_value(LinePatternElement.GetSolidPatternId())
    except Exception:
        solid_id = None
    for subcategory in subcategories:
        try:
            pattern_id = subcategory.GetLinePatternId(GraphicsStyleType.Projection)
            if pattern_id is None or id_value(pattern_id) in (solid_id, -1):
                continue
            style = subcategory.GetGraphicsStyle(GraphicsStyleType.Projection)
            if style is not None:
                return style
        except Exception:
            pass
    return None


def draw_guides(doc, view, base):
    """Draw dashed horizontal + vertical guide lines through base.

    Returns (created_ids, error_or_None). Runs its own transaction.
    """
    transaction = Transaction(doc, "Temporary Alignment Guides")
    try:
        transaction.Start()
        length = _guide_length(view)
        right = view.RightDirection.Normalize()
        up = view.UpDirection.Normalize()
        is_3d = isinstance(view, View3D) or view.ViewType == ViewType.ThreeD
        sketch_plane = view.SketchPlane
        if sketch_plane is not None:
            plane = sketch_plane.GetPlane()
            normal = plane.Normal.Normalize()
            base = base.Subtract(normal.Multiply(base.Subtract(plane.Origin).DotProduct(normal)))
        ids = []
        for direction in (right, up):
            line = Line.CreateBound(base.Subtract(direction.Multiply(length)),
                                    base.Add(direction.Multiply(length)))
            if is_3d:
                if sketch_plane is None:
                    raise ValueError("The 3D view has no work plane for guide lines.")
                curve = doc.Create.NewModelCurve(line, sketch_plane)
            else:
                curve = doc.Create.NewDetailCurve(view, line)
            ids.append(curve.Id)
        style = _find_dashed_style(doc)
        if style is not None:
            for curve_id in ids:
                try:
                    doc.GetElement(curve_id).LineStyle = style
                except Exception:
                    pass
        transaction.Commit()
        return ids, None
    except Exception as error:
        if transaction.HasStarted() and not transaction.HasEnded():
            transaction.RollBack()
        return [], str(error)
