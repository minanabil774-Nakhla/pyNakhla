# -*- coding: utf-8 -*-
"""Crop helpers and saved settings shared by script.py and config.py
(Copy Dependent Crops). pyRevit / IronPython 2.7 & CPython 3, Revit 2023-2027.
"""

import math

from Autodesk.Revit.DB import (
    BoundingBoxXYZ, BuiltInCategory, BuiltInParameter, CurveLoop, ElementCategoryFilter,
    ElementId, ElementTransformUtils, FilteredElementCollector, Line, SubTransaction,
    Transform, TransactionStatus, View, ViewType, XYZ,
)
from pyrevit import script

TITLE = "Copy Dependent Crops"
TOLERANCE = 1e-6  # feet / unit-vector tolerance

EXISTING_OPTIONS = ("update", "skip", "new")
DEFAULTS = {
    "copy_parent": True,      # also copy the source parent's crop to the active view
    "copy_annotation": True,  # annotation crop on/off and its four offsets
    "use_scope_box": True,    # assign the source's scope box instead of copying geometry
    "existing": "update",     # matching dependent already exists: update / skip / new
    "rename": True,           # name new dependents after the source dependents
}

CROP_VIEW_TYPES = (
    ViewType.FloorPlan, ViewType.CeilingPlan, ViewType.EngineeringPlan,
    ViewType.AreaPlan, ViewType.Section, ViewType.Elevation, ViewType.Detail,
)
SEPARATORS = u" -_–—:."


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

    for name in ("copy_parent", "copy_annotation", "use_scope_box", "rename"):
        settings[name] = _to_bool(raw(name), DEFAULTS[name])
    existing = raw("existing")
    if existing is not None and str(existing) in EXISTING_OPTIONS:
        settings["existing"] = str(existing)
    return settings


def save_settings(settings):
    config = script.get_config()
    for name in ("copy_parent", "copy_annotation", "use_scope_box", "rename"):
        config.set_option(name, bool(settings[name]))
    config.set_option("existing", settings["existing"])
    script.save_config()


# --------------------------------------------------------------------------
# Ids, vectors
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


def is_parallel(first, second):
    return abs(first.Normalize().DotProduct(second.Normalize()) - 1.0) < TOLERANCE


def same_rotation(first, second):
    return is_parallel(first.BasisX, second.BasisX) and is_parallel(first.BasisY, second.BasisY)


# --------------------------------------------------------------------------
# Views
# --------------------------------------------------------------------------

def view_problem(view):
    if view.IsTemplate:
        return "The active view is a view template."
    if view.ViewType not in CROP_VIEW_TYPES:
        return ("This kind of view ({}) isn't supported. Open a plan, ceiling plan, "
                "area plan, section, elevation or detail view.".format(view.ViewType))
    return None


def resolve_target(doc, view):
    """(target view, note). A dependent active view is replaced by its parent."""
    try:
        primary = view.GetPrimaryViewId()
    except Exception:
        primary = None
    if is_valid_id(primary):
        parent = doc.GetElement(primary)
        return parent, u"The active view is a dependent, so its parent '{}' was used.".format(
            parent.Name)
    return view, None


def candidate_sources(doc, target):
    """Views with dependents, same type and direction as the target."""
    direction = target.ViewDirection
    result = []
    for view in FilteredElementCollector(doc).OfClass(View):
        try:
            if view.IsTemplate or view.ViewType != target.ViewType:
                continue
            if id_value(view.Id) == id_value(target.Id):
                continue
            if view.GetDependentViewIds().Count == 0:
                continue
            if not is_parallel(view.ViewDirection, direction):
                continue
        except Exception:
            continue
        result.append(view)
    return sorted(result, key=lambda item: item.Name.lower())


def dependents(doc, view):
    views = [doc.GetElement(element_id) for element_id in view.GetDependentViewIds()]
    return sorted([item for item in views if item is not None], key=lambda item: item.Name.lower())


def view_names(doc):
    names = set()
    for view in FilteredElementCollector(doc).OfClass(View):
        try:
            names.add(view.Name.lower())
        except Exception:
            pass
    return names


# --------------------------------------------------------------------------
# Naming / matching
# --------------------------------------------------------------------------

def _suffix(name, parent_name):
    """What follows the parent's name, or None if the name doesn't start with it."""
    if parent_name and len(name) > len(parent_name) and name.lower().startswith(parent_name.lower()):
        return name[len(parent_name):]
    return None


def match_key(name, parent_name):
    """'L1 - Power - Zone A' under 'L1 - Power' -> 'zone a'."""
    suffix = _suffix(name, parent_name)
    return (suffix if suffix is not None else name).strip(SEPARATORS).lower()


def new_dependent_name(source_name, source_parent_name, target_parent_name):
    suffix = _suffix(source_name, source_parent_name)
    if suffix is None:
        suffix = u" - " + source_name
    return target_parent_name + suffix


def unique_name(name, taken):
    if name.lower() not in taken:
        return name
    index = 2
    while u"{} ({})".format(name, index).lower() in taken:
        index += 1
    return u"{} ({})".format(name, index)


# --------------------------------------------------------------------------
# Crop data
# --------------------------------------------------------------------------

def scope_box_param(view):
    return view.get_Parameter(BuiltInParameter.VIEWER_VOLUME_OF_INTEREST_CROP)


def scope_box_id(view):
    param = scope_box_param(view)
    if param is None:
        return None
    element_id = param.AsElementId()
    return element_id if is_valid_id(element_id) else None


class CropData(object):
    """Everything needed to reproduce one view's crop."""

    def __init__(self, view):
        self.name = view.Name
        self.active = bool(view.CropBoxActive)
        self.visible = bool(view.CropBoxVisible)
        self.scope_box = scope_box_id(view)
        self.box = view.CropBox
        manager = view.GetCropRegionShapeManager()
        self.shape_set = bool(getattr(manager, "ShapeSet", False))
        self.loops = []
        try:
            self.loops = list(manager.GetCropShape())
        except Exception:
            pass
        self.split = bool(getattr(manager, "Split", False)) or len(self.loops) > 1
        self.annotation = None
        if manager.CanHaveAnnotationCrop:
            param = view.get_Parameter(BuiltInParameter.VIEWER_ANNOTATION_CROP_ACTIVE)
            self.annotation = {
                "active": bool(param.AsInteger()) if param is not None else False,
                "left": manager.LeftAnnotationCropOffset,
                "right": manager.RightAnnotationCropOffset,
                "top": manager.TopAnnotationCropOffset,
                "bottom": manager.BottomAnnotationCropOffset,
            }


# --------------------------------------------------------------------------
# Geometry
# --------------------------------------------------------------------------

def _box_corners(box):
    """Crop box rectangle corners in model coordinates."""
    low, high, transform = box.Min, box.Max, box.Transform
    local = [XYZ(low.X, low.Y, low.Z), XYZ(high.X, low.Y, low.Z),
             XYZ(high.X, high.Y, low.Z), XYZ(low.X, high.Y, low.Z)]
    return [transform.OfPoint(point) for point in local]


def _rectangle_loop(box):
    corners = _box_corners(box)
    loop = CurveLoop()
    for index in range(4):
        loop.Append(Line.CreateBound(corners[index], corners[(index + 1) % 4]))
    return loop


def _first_point(loop):
    for curve in loop:
        return curve.GetEndPoint(0)
    return None


def _move_to_view_plane(loop, view):
    """Translate a loop along the view direction onto the view's crop plane
    (e.g. a Level 1 crop shape onto a Level 2 plan)."""
    target_point = None
    try:
        for current in view.GetCropRegionShapeManager().GetCropShape():
            target_point = _first_point(current)
            break
    except Exception:
        pass
    if target_point is None:
        target_point = view.CropBox.Transform.Origin
    source_point = _first_point(loop)
    direction = view.ViewDirection.Normalize()
    distance = target_point.Subtract(source_point).DotProduct(direction)
    if abs(distance) < TOLERANCE:
        return loop
    return CurveLoop.CreateViaTransform(loop, Transform.CreateTranslation(direction.Multiply(distance)))


CROP_CATEGORIES = [id_value(ElementId(category)) for category in (
    getattr(BuiltInCategory, "OST_Viewers", None),
    getattr(BuiltInCategory, "OST_CropBoundary", None),
) if category is not None]
MAX_OTHER_CANDIDATES = 15


def _ids_in(view):
    collector = FilteredElementCollector(view.Document, view.Id)
    return set(id_value(element_id) for element_id in collector.ToElementIds())


def _is_crop_category(element):
    category = getattr(element, "Category", None)
    return category is not None and id_value(category.Id) in CROP_CATEGORIES


def _crop_candidates(view):
    """Possible ids of the view's own crop region element, most likely first.
    Each one is tried and checked, so a wrong guess is harmless (rolled back)."""
    doc = view.Document
    result = []

    def add(element_id):
        if element_id is None:
            return
        number = id_value(element_id)
        if number == id_value(view.Id) or number in [id_value(item) for item in result]:
            return
        element = doc.GetElement(element_id)
        if element is None or isinstance(element, View):
            return
        result.append(element_id)

    # 1. Elements that are visible only while this view's crop is shown.
    visible = view.CropBoxVisible
    try:
        view.CropBoxVisible = False
        doc.Regenerate()
        hidden_ids = _ids_in(view)
        view.CropBoxVisible = True
        doc.Regenerate()
        for number in sorted(_ids_in(view) - hidden_ids):
            add(_make_id(number))
    except Exception:
        pass
    finally:
        try:
            view.CropBoxVisible = visible
            doc.Regenerate()
        except Exception:
            pass

    # 2. Crop-category elements owned by the view (deleted with it).
    owned = []
    try:
        owned = list(view.GetDependentElements(None))
    except Exception:
        pass
    owned_crop = [i for i in owned if _is_crop_category(doc.GetElement(i))]
    for element_id in owned_crop:
        element = doc.GetElement(element_id)
        if getattr(element, "Name", None) == view.Name:
            add(element_id)
    for element_id in owned_crop:
        add(element_id)

    # 3. Revit usually creates the crop element right next to its view.
    for offset in (-1, 1, -2, 2):
        try:
            add(_make_id(id_value(view.Id) + offset))
        except Exception:
            pass

    # 4. Crop-category elements anywhere named like the view.
    for category in CROP_CATEGORIES:
        try:
            for element in FilteredElementCollector(doc).OfCategoryId(_make_id(category)) \
                    .WhereElementIsNotElementType():
                if getattr(element, "Name", None) == view.Name:
                    add(element.Id)
        except Exception:
            pass

    # 5. A few other elements owned by the view.
    for element_id in owned[:MAX_OTHER_CANDIDATES]:
        add(element_id)
    return result


def _rotate_by_crop_box(view, source_box):
    """Last resort: assign a crop box whose transform has the source's rotation."""
    current = view.CropBox
    transform = Transform.Identity
    transform.Origin = current.Transform.Origin
    transform.BasisX = source_box.Transform.BasisX
    transform.BasisY = source_box.Transform.BasisY
    transform.BasisZ = source_box.Transform.BasisZ
    inverse = transform.Inverse
    xs, ys = [], []
    for corner in _box_corners(current):
        local = inverse.OfPoint(corner)
        xs.append(local.X)
        ys.append(local.Y)
    box = BoundingBoxXYZ()
    box.Transform = transform
    box.Min = XYZ(min(xs), min(ys), current.Min.Z)
    box.Max = XYZ(max(xs), max(ys), current.Max.Z)
    view.CropBox = box


def _make_id(value):
    try:
        return ElementId(value)
    except Exception:
        from System import Int64
        return ElementId(Int64(value))


def _rotate_crop_like(view, source_box):
    """Rotate the view's crop region (and with it the annotation crop) so its
    axes match source_box. Returns None on success, otherwise the reason."""
    doc = view.Document
    direction = view.ViewDirection.Normalize()
    angle = view.CropBox.Transform.BasisX.AngleOnPlaneTo(source_box.Transform.BasisX, direction)
    if abs(angle) < TOLERANCE or abs(angle - 2 * math.pi) < TOLERANCE:
        return None
    view.CropBoxVisible = True
    doc.Regenerate()
    candidates = _crop_candidates(view)

    box = view.CropBox
    center = box.Transform.OfPoint(box.Min.Add(box.Max).Multiply(0.5))
    axis = Line.CreateBound(center, center.Add(direction))
    errors = []

    def attempt(action):
        """Run action in a SubTransaction; keep it only if the angle now matches."""
        sub = SubTransaction(doc)
        sub.Start()
        try:
            action()
            doc.Regenerate()
            if same_rotation(view.CropBox.Transform, source_box.Transform):
                sub.Commit()
                return True
        except Exception as error:
            message = str(error) or error.__class__.__name__
            if message not in errors:
                errors.append(message)
        finally:
            if sub.GetStatus() == TransactionStatus.Started:
                sub.RollBack()
            sub.Dispose()
        return False

    # Rotate each candidate element, in both directions; keep the first attempt
    # that leaves the crop box at the source angle, roll back the others.
    for crop_id in candidates:
        for turn in (angle, -angle):
            def rotate(crop_id=crop_id, turn=turn):
                element = doc.GetElement(crop_id)
                if getattr(element, "Pinned", False):
                    element.Pinned = False
                ElementTransformUtils.RotateElement(doc, crop_id, axis, turn)
            if attempt(rotate):
                return None

    if attempt(lambda: _rotate_by_crop_box(view, source_box)):
        return None

    if not candidates:
        return "its crop region element could not be found"
    return "tried {} element(s){}".format(
        len(candidates), (": " + "; ".join(errors[:2])) if errors else "")


def _set_rectangle(view, source_box):
    """Same rectangle, expressed in the target crop box's own coordinates."""
    target_box = view.CropBox
    inverse = target_box.Transform.Inverse
    xs, ys = [], []
    for corner in _box_corners(source_box):
        local = inverse.OfPoint(corner)
        xs.append(local.X)
        ys.append(local.Y)
    box = BoundingBoxXYZ()
    box.Transform = target_box.Transform
    box.Min = XYZ(min(xs), min(ys), target_box.Min.Z)
    box.Max = XYZ(max(xs), max(ys), target_box.Max.Z)
    view.CropBox = box


# --------------------------------------------------------------------------
# Apply
# --------------------------------------------------------------------------

def apply_crop(view, data, settings):
    """Give view the crop described by data. Returns (method, [warnings]).

    Raises ValueError with a readable reason when it can't be done.
    """
    doc = view.Document
    manager = view.GetCropRegionShapeManager()
    warnings = []
    if data.split:
        raise ValueError("The source crop is split into several regions; "
                         "Revit's API can't copy split crops.")

    param = scope_box_param(view)
    if settings["use_scope_box"] and data.scope_box is not None:
        if param is None or param.IsReadOnly:
            raise ValueError("Can't assign the scope box (its view template controls it).")
        if not is_valid_id(param.AsElementId()) or \
                id_value(param.AsElementId()) != id_value(data.scope_box):
            param.Set(data.scope_box)
        method = "scope box"
    else:
        if scope_box_id(view) is not None:
            if param.IsReadOnly:
                raise ValueError("Its scope box is set by its view template, "
                                 "so the crop can't be changed.")
            param.Set(ElementId.InvalidElementId)
        view.CropBoxActive = True
        doc.Regenerate()
        rotated = False
        if not same_rotation(view.CropBox.Transform, data.box.Transform):
            # Rotate the crop region itself (like Revit's Rotate tool) so the crop
            # box, its handles and the annotation crop follow the source's angle.
            try:
                reason = _rotate_crop_like(view, data.box)
            except Exception as error:
                reason = str(error) or error.__class__.__name__
            if reason is not None:
                raise ValueError(u"Could not rotate the crop to the source angle "
                                 u"({}).".format(reason))
            rotated = True
        if data.shape_set:
            if not data.loops:
                raise ValueError("Could not read the source crop shape.")
            if not manager.CanHaveShape:
                raise ValueError("This view can't have a non-rectangular crop.")
            manager.SetCropShape(_move_to_view_plane(data.loops[0], view))
            method = "rotated shape" if rotated else "shape"
        else:
            if getattr(manager, "ShapeSet", False):
                manager.RemoveCropRegionShape()
                doc.Regenerate()
            if same_rotation(view.CropBox.Transform, data.box.Transform):
                _set_rectangle(view, data.box)
                method = "rotated rectangle" if rotated else "rectangle"
            else:
                if not manager.CanHaveShape:
                    raise ValueError("The source crop is rotated differently and this view "
                                     "can't take a crop shape.")
                manager.SetCropShape(_move_to_view_plane(_rectangle_loop(data.box), view))
                method = "tilted crop shape (view not rotated)"
    doc.Regenerate()

    if settings["copy_annotation"] and data.annotation is not None and manager.CanHaveAnnotationCrop:
        annotation_param = view.get_Parameter(BuiltInParameter.VIEWER_ANNOTATION_CROP_ACTIVE)
        if annotation_param is not None and not annotation_param.IsReadOnly:
            annotation_param.Set(1 if data.annotation["active"] else 0)
        if data.annotation["active"]:
            doc.Regenerate()
            for side in ("left", "right", "top", "bottom"):
                attribute = side.capitalize() + "AnnotationCropOffset"
                try:
                    setattr(manager, attribute, data.annotation[side])
                except Exception:
                    warnings.append("annotation crop {} offset not accepted".format(side))

    view.CropBoxActive = data.active
    view.CropBoxVisible = data.visible
    return method, warnings
