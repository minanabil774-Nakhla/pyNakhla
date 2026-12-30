# -*- coding: utf-8 -*-
"""Move the same drag point on multiple Spot Coordinates."""

__title__ = "Multi Drag\nCoordinates"
__doc__ = """Moves the End, Start, Corner, or Text grip of Spot Coordinates.

Select Spot Coordinates before starting the command, or select them when
prompted. Choose a grip, then pick a base point and a destination point. The
same displacement is applied to every selected coordinate.
"""
__author__ = "Mina Nabil Nakhla"

import sys

from Autodesk.Revit.DB import (
    BuiltInParameter,
    BuiltInCategory,
    ElementId,
    SpotDimension,
    StorageType,
    SubTransaction,
    Transaction,
)
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.UI.Selection import ISelectionFilter, ObjectType
from System.Collections.Generic import List

from pyrevit import forms


uidoc = __revit__.ActiveUIDocument
if not uidoc:
    sys.exit()

doc = uidoc.Document
view = doc.ActiveView
if not view:
    sys.exit()

SPOT_COORDINATE_CAT_INT = int(BuiltInCategory.OST_SpotCoordinates)


def get_id_value(item):
    """Extract integer / int64 ID value across Revit 2023 (IntegerValue) and 2024-2026 (Value)."""
    if item is None:
        return None
    if hasattr(item, "Id"):
        item = item.Id
    if hasattr(item, "Value"):
        return int(item.Value)
    if hasattr(item, "IntegerValue"):
        return int(item.IntegerValue)
    try:
        return int(item)
    except (TypeError, ValueError):
        return None


def to_element_id_collection(element_ids):
    """Create a .NET List[ElementId] compatible with IronPython and PythonNet (CPython)."""
    collection = List[ElementId]()
    for elem_id in element_ids:
        if elem_id is not None:
            collection.Add(elem_id)
    return collection


class SpotCoordinateSelectionFilter(ISelectionFilter):
    """Allow only Spot Coordinate annotations."""

    def AllowElement(self, element):
        return bool(is_spot_coordinate(element))

    def AllowReference(self, reference, position):
        return False


def is_spot_coordinate(element):
    """Return True for Spot Coordinates owned by the active view."""
    if not element or not isinstance(element, SpotDimension):
        return False
    category = element.Category
    if category is None:
        return False

    cat_id_val = get_id_value(category.Id)
    if cat_id_val != SPOT_COORDINATE_CAT_INT:
        return False

    owner_view_val = get_id_value(element.OwnerViewId)
    active_view_val = get_id_value(view.Id)
    return owner_view_val == active_view_val


def get_selected_spots():
    """Use valid preselection, otherwise prompt for multiple elements."""
    spots = []
    selected_ids = uidoc.Selection.GetElementIds()
    for element_id in selected_ids:
        element = doc.GetElement(element_id)
        if is_spot_coordinate(element):
            spots.append(element)

    if spots:
        return spots

    try:
        references = uidoc.Selection.PickObjects(
            ObjectType.Element,
            SpotCoordinateSelectionFilter(),
            "Select Spot Coordinates, then click Finish",
        )
    except OperationCanceledException:
        return []

    if not references:
        return []

    result = []
    for reference in references:
        if reference is not None:
            elem = doc.GetElement(reference.ElementId)
            if elem and is_spot_coordinate(elem):
                result.append(elem)
    return result


def move_end(spot, displacement):
    """Move the leader end grip."""
    if not getattr(spot, "HasLeader", True):
        raise ValueError("The Spot Coordinate does not have a leader.")
    try:
        current = spot.LeaderEndPosition
    except Exception as ex:
        raise ValueError("Cannot read leader end position: {}".format(ex))
    if current is None:
        raise ValueError("The Spot Coordinate has no movable leader end.")
    try:
        spot.LeaderEndPosition = current.Add(displacement)
    except Exception as ex:
        raise ValueError("Cannot set leader end position: {}".format(ex))
    return spot


def get_corner_property(spot, require_corner=True):
    """Return the version-compatible leader corner/elbow property and its value."""
    variants = (
        ("LeaderHasElbow", "LeaderElbowPosition"),
        ("LeaderHasShoulder", "LeaderShoulderPosition"),
    )
    for has_name, position_name in variants:
        if not hasattr(spot, has_name):
            continue
        try:
            has_corner = bool(getattr(spot, has_name))
        except Exception:
            continue

        if has_corner:
            try:
                pos = getattr(spot, position_name)
                if pos is not None:
                    return position_name, pos
            except Exception:
                pass
        elif require_corner:
            raise ValueError("The Spot Coordinate leader does not have a bend/elbow.")

    if require_corner:
        raise ValueError("The Spot Coordinate has no movable leader bend/elbow.")
    return None, None


def move_corner(spot, displacement):
    """Move the leader shoulder/elbow grip."""
    property_name, current = get_corner_property(spot, require_corner=True)
    if not property_name or current is None:
        raise ValueError("The Spot Coordinate has no movable leader bend/elbow.")
    try:
        setattr(spot, property_name, current.Add(displacement))
    except Exception as ex:
        raise ValueError("Cannot set leader bend/elbow position: {}".format(ex))
    return spot


def first_reference(spot):
    """Return the geometric reference used by a Spot Coordinate."""
    refs = getattr(spot, "References", None)
    if refs is not None:
        try:
            if hasattr(refs, "Size") and refs.Size > 0:
                return refs.get_Item(0)
        except Exception:
            pass
        for reference in refs:
            if reference is not None:
                return reference
    raise ValueError("The Spot Coordinate reference is unavailable.")


def copy_annotation_text(source_values, target):
    """Restore editable dimension text fields on a recreated coordinate."""
    for property_name, value in source_values.items():
        if value is not None and hasattr(target, property_name):
            try:
                setattr(target, property_name, value)
            except Exception:
                pass


def copy_instance_parameters(source, target):
    """Copy writable instance parameters from source to target spot coordinate."""
    try:
        for param in source.Parameters:
            try:
                if param.IsReadOnly:
                    continue
                target_param = target.get_Parameter(param.Definition)
                if target_param and not target_param.IsReadOnly:
                    storage_type = param.StorageType
                    if storage_type == StorageType.String:
                        val = param.AsString()
                        if val is not None:
                            target_param.Set(val)
                    elif storage_type == StorageType.Integer:
                        target_param.Set(param.AsInteger())
                    elif storage_type == StorageType.Double:
                        target_param.Set(param.AsDouble())
                    elif storage_type == StorageType.ElementId:
                        val = param.AsElementId()
                        if val is not None:
                            target_param.Set(val)
            except Exception:
                pass
    except Exception:
        pass


def move_start(spot, displacement):
    """Recreate the coordinate at a shifted evaluated/reference point.

    SpotDimension.Origin is read-only. Recreating against the same reference is
    the reliable Revit API equivalent of dragging the Start grip.
    """
    if spot.Pinned:
        raise ValueError("Unpin the Spot Coordinate before moving its Start.")

    reference = first_reference(spot)
    old_id = spot.Id
    type_id = spot.GetTypeId()
    new_origin = spot.Origin.Add(displacement)
    has_leader = bool(spot.HasLeader)

    try:
        graphic_overrides = view.GetElementOverrides(old_id)
    except Exception:
        graphic_overrides = None

    text_values = {}
    for property_name in ("Above", "Below", "Prefix", "Suffix", "ValueOverride"):
        try:
            text_values[property_name] = getattr(spot, property_name)
        except Exception:
            pass

    text_position = None
    try:
        if spot.IsTextPositionAdjustable():
            text_position = spot.TextPosition
    except Exception:
        pass

    end_position = new_origin
    if has_leader:
        try:
            lep = spot.LeaderEndPosition
            if lep is not None:
                end_position = lep
        except Exception:
            pass

    corner_property, corner_position = get_corner_property(
        spot, require_corner=False
    )
    bend_position = (
        corner_position if corner_position is not None else end_position
    )

    workset_id = None
    try:
        workset_parameter = spot.get_Parameter(
            BuiltInParameter.ELEM_PARTITION_PARAM
        )
        if workset_parameter and workset_parameter.HasValue:
            workset_id = workset_parameter.AsInteger()
    except Exception:
        pass

    replacement = doc.Create.NewSpotCoordinate(
        view,
        reference,
        new_origin,
        bend_position,
        end_position,
        new_origin,
        has_leader,
    )
    if replacement is None:
        raise ValueError("Revit could not create the shifted Start point.")

    changed_id = replacement.ChangeTypeId(type_id)
    if get_id_value(changed_id) != get_id_value(ElementId.InvalidElementId):
        replacement = doc.GetElement(changed_id)
    doc.Regenerate()

    copy_annotation_text(text_values, replacement)
    copy_instance_parameters(spot, replacement)

    if workset_id is not None:
        try:
            target_workset = replacement.get_Parameter(
                BuiltInParameter.ELEM_PARTITION_PARAM
            )
            if target_workset and not target_workset.IsReadOnly:
                target_workset.Set(workset_id)
        except Exception:
            pass

    if has_leader:
        try:
            replacement.LeaderEndPosition = end_position
        except Exception:
            pass
    if corner_property and corner_position is not None:
        try:
            setattr(replacement, corner_property, corner_position)
        except Exception:
            pass
    if text_position is not None:
        try:
            replacement.TextPosition = text_position
        except Exception:
            pass
    if graphic_overrides is not None:
        try:
            view.SetElementOverrides(replacement.Id, graphic_overrides)
        except Exception:
            pass

    doc.Delete(old_id)
    return replacement


def move_text(spot, displacement):
    """Move the text drag grip."""
    try:
        is_adjustable = spot.IsTextPositionAdjustable()
    except Exception:
        is_adjustable = False

    if not is_adjustable:
        raise ValueError("The Spot Coordinate text position is not adjustable.")

    current = None
    try:
        current = spot.TextPosition
    except Exception as ex:
        raise ValueError("Cannot read text position: {}".format(ex))

    if current is None:
        raise ValueError("The Spot Coordinate has no movable text point.")

    try:
        spot.TextPosition = current.Add(displacement)
    except Exception as ex:
        raise ValueError("Cannot set text position: {}".format(ex))
    return spot


spots = get_selected_spots()
if not spots:
    sys.exit()

grip = forms.CommandSwitchWindow.show(
    ["End", "Start", "Corner", "Text"],
    message=(
        "Choose the Spot Coordinate grip to move.\n\n"
        "End: leader end\n"
        "Start: referenced coordinate point\n"
        "Corner: leader shoulder / bend\n"
        "Text: text drag point"
    ),
)
if not grip:
    sys.exit()

try:
    base_point = uidoc.Selection.PickPoint(
        "Pick the base point for the multi-drag"
    )
    destination_point = uidoc.Selection.PickPoint(
        "Pick the destination point for the multi-drag"
    )
except OperationCanceledException:
    sys.exit()

displacement = destination_point.Subtract(base_point)
if displacement.IsZeroLength() or displacement.GetLength() < 1e-9:
    forms.alert(
        "The picked points are identical, so nothing was moved.",
        title="Multi Drag Coordinates",
    )
    sys.exit()

movers = {
    "End": move_end,
    "Start": move_start,
    "Corner": move_corner,
    "Text": move_text,
}

moved_ids = []
failures = []
transaction = Transaction(doc, "Multi Drag Spot Coordinate {}".format(grip))
transaction.Start()

for spot in spots:
    item_transaction = SubTransaction(doc)
    item_transaction.Start()
    try:
        moved_spot = movers[grip](spot, displacement)
        item_transaction.Commit()
        moved_ids.append(moved_spot.Id)
    except Exception as error:
        item_transaction.RollBack()
        failures.append((spot.Id, str(error)))

if moved_ids:
    transaction.Commit()
    uidoc.Selection.SetElementIds(to_element_id_collection(moved_ids))
else:
    transaction.RollBack()

if failures:
    details = "\n".join(
        "ID {}: {}".format(get_id_value(element_id), message)
        for element_id, message in failures[:8]
    )
    if len(failures) > 8:
        details += "\n...and {} more.".format(len(failures) - 8)
    forms.alert(
        "Moved {} of {} Spot Coordinates.\n\n{}".format(
            len(moved_ids), len(spots), details
        ),
        title="Multi Drag Coordinates",
        warn_icon=True,
    )
