# -*- coding: utf-8 -*-
__title__ = "Copy-Move Elements with Workset"
__doc__ = """Version = 1.2
Date = 24.05.2026
________________________________________________________________
Description:

Copies or moves the selected elements by a user-specified X, Y, Z shift,
preserving their original workset assignments (rather than placing them
into the active workset). Includes a workset filter to limit the operation
to elements belonging to selected worksets only.
________________________________________________________________
How-To:

1. Select elements in Revit.
2. Click this button.
3. Filter elements by workset (multi-select checklist).
4. Choose "Copy" or "Move".
5. Enter the X, Y, Z shift values individually in millimetres.
________________________________________________________________
Author: Mina Nabil"""

# ╦╔╦╗╔═╗╔═╗╦═╗╔╦╗╔═╗
# ║║║║╠═╝║ ║╠╦╝ ║ ╚═╗
# ╩╩ ╩╩ ╚═╝╩╚═ ╩ ╚═╝
#==================================================
from Autodesk.Revit.DB import *

#.NET Imports
import clr
clr.AddReference('System')
from System.Collections.Generic import List

import sys
import traceback

# ╦ ╦╔═╗╦═╗╦╔═╗╔╗ ╦ ╔═╗╔═╗
# ╚╗╔╝╠═╣╠╦╝║╠═╣╠╩╗║ ║╣ ╚═╗
# ╚╝ ╩ ╩╩╚═╩╩ ╩╚═╝╩═╝╚═╝╚═╝
#==================================================
app   = __revit__.Application
uidoc = __revit__.ActiveUIDocument
doc   = __revit__.ActiveUIDocument.Document  # type: Document

# ╔╦╗╔═╗╦╔╗╔
# ║║║╠═╣║║║║
# ╩ ╩╩ ╩╩╝╚╝
#==================================================
from pyrevit import forms


def get_element_center(element):
    """Retrieves the physical center coordinate of a Revit element."""
    try:
        loc = element.Location
        if loc is not None:
            if hasattr(loc, "Point") and loc.Point is not None:
                return loc.Point
            elif hasattr(loc, "Curve") and loc.Curve is not None:
                return loc.Curve.Evaluate(0.5, True)
        # Fallback to BoundingBox centroid
        bbox = element.get_BoundingBox(None)
        if bbox is not None:
            mid_x = (bbox.Min.X + bbox.Max.X) / 2.0
            mid_y = (bbox.Min.Y + bbox.Max.Y) / 2.0
            mid_z = (bbox.Min.Z + bbox.Max.Z) / 2.0
            return XYZ(mid_x, mid_y, mid_z)
    except Exception:
        pass
    return None


# ==================================================
# MAIN
# ==================================================

# 1. Get current selection — use .Count for safe ICollection check (Revit 2023)
selected_ids_collection = uidoc.Selection.GetElementIds()
if selected_ids_collection.Count == 0:
    forms.alert(
        "Please select elements before running this tool.",
        title="Selection Required"
    )
    sys.exit()

# Convert to Python list for safe iteration and len()
selected_ids = list(selected_ids_collection)

# 2. Workset filter (only available in workshared models)
is_workshared = doc.IsWorkshared

if is_workshared:
    workset_table = doc.GetWorksetTable()

    # Build a dict: workset name -> list of ElementIds in that workset
    workset_map = {}   # { workset_name (str) : [ElementId, ...] }
    workset_id_map = {}  # { workset_name (str) : WorksetId }

    for eid in selected_ids:
        el = doc.GetElement(eid)
        if el is None:
            continue
        ws_id = el.WorksetId
        if ws_id is None or ws_id.IntegerValue == -1:
            continue
        try:
            ws = workset_table.GetWorkset(ws_id)
            ws_name = ws.Name
        except Exception:
            ws_name = "Workset {}".format(ws_id.IntegerValue)
        if ws_name not in workset_map:
            workset_map[ws_name] = []
            workset_id_map[ws_name] = ws_id
        workset_map[ws_name].append(eid)

    if len(workset_map) > 1:
        # Build display list with element counts
        display_options = [
            "{} ({} element(s))".format(name, len(ids))
            for name, ids in sorted(workset_map.items())
        ]
        # Map display string back to workset name
        display_to_name = {
            "{} ({} element(s))".format(name, len(ids)): name
            for name, ids in sorted(workset_map.items())
        }

        selected_display = forms.SelectFromList.show(
            display_options,
            title="Filter by Workset",
            prompt="Select worksets to include in the operation:",
            multiselect=True
        )
        if not selected_display:
            sys.exit()

        # Rebuild selected_ids from chosen worksets only
        chosen_names = [display_to_name[d] for d in selected_display]
        selected_ids = []
        for ws_name in chosen_names:
            selected_ids.extend(workset_map[ws_name])

        print("Workset filter applied: {} workset(s), {} element(s) selected.".format(
            len(chosen_names), len(selected_ids)
        ))
    else:
        print("Only one workset found in selection — filter skipped.")
else:
    print("Note: Model is not workshared — workset filter skipped.")

if not selected_ids:
    forms.alert("No elements remaining after workset filter.", title="Empty Selection")
    sys.exit()

# 3. Ask user for Copy or Move — use CommandSwitchWindow (correct pyRevit API)
action = forms.CommandSwitchWindow.show(
    ["Copy", "Move"],
    message="Do you want to Copy or Move the selected elements?"
)
if not action:
    sys.exit()

# 4. Ask user for X shift
x_str = forms.ask_for_string(
    prompt="Enter X shift (in mm):",
    default="0",
    title="X Shift"
)
if x_str is None:
    sys.exit()

# 5. Ask user for Y shift
y_str = forms.ask_for_string(
    prompt="Enter Y shift (in mm):",
    default="0",
    title="Y Shift"
)
if y_str is None:
    sys.exit()

# 6. Ask user for Z shift
z_str = forms.ask_for_string(
    prompt="Enter Z shift (in mm):",
    default="0",
    title="Z Shift"
)
if z_str is None:
    sys.exit()

# 7. Parse shift values
try:
    # User enters mm; Revit's internal length unit is feet.
    x_shift = float(x_str.strip()) / 304.8
    y_shift = float(y_str.strip()) / 304.8
    z_shift = float(z_str.strip()) / 304.8
except Exception as e:
    forms.alert(
        "Invalid input. Please enter numeric values.\nError: {}".format(e),
        title="Parsing Error"
    )
    sys.exit()

shift_vector = XYZ(x_shift, y_shift, z_shift)

# 8. Check if model is workshared (already determined above)
# is_workshared is set earlier in the workset filter section

# Store original workset IDs before the transaction
original_worksets = {}
if is_workshared:
    for eid in selected_ids:
        el = doc.GetElement(eid)
        if el is not None:
            original_worksets[eid] = el.WorksetId

# 9. Execute in a Transaction
t = Transaction(doc, "{} Elements with Workset".format(action))
t.Start()

try:
    if action == "Copy":
        # Build a .NET List[ElementId] for the API call (Revit 2023 requirement)
        ids_to_copy = List[ElementId](selected_ids)

        # CopyElements returns ICollection<ElementId> — convert to Python list
        copied_ids_collection = ElementTransformUtils.CopyElements(
            doc,
            ids_to_copy,
            shift_vector
        )
        copied_ids = list(copied_ids_collection)

        # Re-assign worksets if workshared
        if is_workshared and len(copied_ids) > 0:
            remaining_originals = list(selected_ids)
            matched_count = 0

            for copy_id in copied_ids:
                copy_el = doc.GetElement(copy_id)
                if copy_el is None:
                    continue

                copy_center  = get_element_center(copy_el)
                copy_type_id = copy_el.GetTypeId()

                best_orig_id = None
                best_dist    = float('inf')

                for orig_id in remaining_originals:
                    orig_el = doc.GetElement(orig_id)
                    if orig_el is None:
                        continue

                    # Only match elements of the same type
                    if orig_el.GetTypeId() != copy_type_id:
                        continue

                    orig_center = get_element_center(orig_el)
                    if orig_center is not None and copy_center is not None:
                        # Shift copy center back to compare with original location
                        unshifted = XYZ(
                            copy_center.X - shift_vector.X,
                            copy_center.Y - shift_vector.Y,
                            copy_center.Z - shift_vector.Z
                        )
                        dist = unshifted.DistanceTo(orig_center)
                    else:
                        dist = 0.0  # Fallback: accept any type match

                    if dist < best_dist:
                        best_dist    = dist
                        best_orig_id = orig_id

                if best_orig_id is not None:
                    orig_workset_id = original_worksets.get(best_orig_id)
                    if orig_workset_id is not None:
                        # Use .IntegerValue for safe IronPython comparison (Revit 2023)
                        if orig_workset_id.IntegerValue != -1:
                            workset_param = copy_el.get_Parameter(BuiltInParameter.ELEM_PARTITION_PARAM)
                            if workset_param is not None and not workset_param.IsReadOnly:
                                try:
                                    workset_param.Set(orig_workset_id.IntegerValue)
                                    matched_count += 1
                                except Exception:
                                    pass
                    # 1-to-1 matching: remove matched original from the pool
                    remaining_originals.remove(best_orig_id)

            print("Success: Copied {} element(s). Restored original worksets for {}/{} element(s).".format(
                len(copied_ids), matched_count, len(copied_ids)
            ))
        else:
            print("Success: Copied {} element(s) (non-workshared model).".format(len(copied_ids)))

    elif action == "Move":
        # MoveElements preserves worksets natively — no extra handling needed
        ids_to_move = List[ElementId](selected_ids)
        ElementTransformUtils.MoveElements(doc, ids_to_move, shift_vector)
        print("Success: Moved {} element(s).".format(len(selected_ids)))

    t.Commit()

except Exception as e:
    if t.HasStarted() and not t.HasEnded():
        t.RollBack()
    forms.alert(
        "An error occurred during execution:\n{}".format(e),
        title="Execution Failed"
    )
    traceback.print_exc()
