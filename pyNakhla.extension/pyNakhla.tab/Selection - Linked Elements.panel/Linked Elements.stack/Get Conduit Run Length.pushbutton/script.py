# -*- coding: utf-8 -*-
__title__   = "Get Conduit Run Length"
__doc__     = """Version = 1.0
Date    = 13.09.2026
______________________
Description:

Calculates the total conduit run length for selected conduits or fittings
and copies the length to the clipboard.
Supports both Host Model elements and Linked Model elements.

______________________
How-To:

Option A - Pre-select then click:
  1. Tab-select one or more conduits/fittings in a linked model
     (or select host conduits normally).
  2. Click this button. The run length is calculated, copied to the clipboard,
     and displayed in a summary dialog.

Option B - Click then select:
  1. Click this button with nothing selected.
  2. Follow the prompt to select a conduit in the Host or Linked model.
  3. The run length is calculated and copied to the clipboard.

Shift + Click:
  Hold Shift while clicking to choose and save your preferred clipboard format
  (Project Units, Meters, Millimeters, etc.).

______________________
Author: Mina Nabil"""

# ╦╔╦╗╔═╗╔═╗╦═╗╔╦╗╔═╗
# ║║║║╠═╝║ ║╠╦╝ ║ ╚═╗
# ╩╩ ╩╩  ╚═╝╩╚═ ╩ ╚═╝
#==================================================
import math
from Autodesk.Revit.DB import *
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.UI import (
    TaskDialog,
    TaskDialogIcon,
    TaskDialogCommonButtons,
)
from Autodesk.Revit.UI.Selection import ObjectType, ISelectionFilter

import clr
clr.AddReference('System')
clr.AddReference('System.Windows.Forms')
import System
import System.Windows.Forms as Forms

import pyrevit
from pyrevit import revit, DB, UI, forms, script, EXEC_PARAMS

# ╦  ╦╔═╗╦═╗╦╔═╗╔╗ ╦  ╔═╗╔═╗
# ╚╗╔╝╠═╣╠╦╝║╠═╣╠╩╗║  ║╣ ╚═╗
#  ╚╝ ╩ ╩╩╚═╩╩ ╩╚═╝╩═╝╚═╝╚═╝
#==================================================
uidoc = __revit__.ActiveUIDocument
doc   = uidoc.Document

# ╔╦╗╔═╗╦╔╗╔
# ║║║╠═╣║║║║
# ╩ ╩╩ ╩╩╝╚╝
#==================================================

def get_id_value(elem_or_id):
    """Retrieve integer ID value compatibly across Revit versions (2020 to 2026+)."""
    if elem_or_id is None:
        return None
    if hasattr(elem_or_id, "Id"):
        elem_or_id = elem_or_id.Id
    if hasattr(elem_or_id, "Value"):
        return elem_or_id.Value
    if hasattr(elem_or_id, "IntegerValue"):
        return elem_or_id.IntegerValue
    return int(elem_or_id)


def is_conduit(elem):
    """Check if element is a Conduit."""
    if not elem:
        return False
    try:
        cat = elem.Category
        return cat and cat.BuiltInCategory == DB.BuiltInCategory.OST_Conduit
    except Exception:
        return False


def is_conduit_fitting(elem):
    """Check if element is a Conduit Fitting."""
    if not elem:
        return False
    try:
        cat = elem.Category
        return cat and cat.BuiltInCategory == DB.BuiltInCategory.OST_ConduitFitting
    except Exception:
        return False


def is_valid_conduit_element(elem):
    """Check if element is either a Conduit or a Conduit Fitting."""
    return is_conduit(elem) or is_conduit_fitting(elem)


class ConduitOrFittingHostFilter(ISelectionFilter):
    """Filter to allow picking only Conduits and Conduit Fittings in the host model."""
    def AllowElement(self, element):
        return is_valid_conduit_element(element)

    def AllowReference(self, reference, position):
        return True


class ConduitOrFittingLinkedFilter(ISelectionFilter):
    """Filter to allow picking Conduits and Conduit Fittings inside a linked model."""
    def AllowElement(self, element):
        return isinstance(element, DB.RevitLinkInstance)

    def AllowReference(self, reference, position):
        try:
            linked_id = reference.LinkedElementId
            if linked_id != DB.ElementId.InvalidElementId:
                link_inst = doc.GetElement(reference.ElementId)
                link_doc = link_inst.GetLinkDocument()
                if link_doc:
                    linked_el = link_doc.GetElement(linked_id)
                    return is_valid_conduit_element(linked_el)
        except Exception:
            pass
        return False


def get_preselected_refs():
    """Return the active selection as a list of Reference objects."""
    selection = uidoc.Selection
    if hasattr(selection, "GetReferences"):
        try:
            refs = list(selection.GetReferences())
            if refs:
                return refs
        except Exception:
            pass

    # Fallback for older Revit or element ID selection
    try:
        elem_ids = list(selection.GetElementIds())
        refs = []
        for eid in elem_ids:
            el = doc.GetElement(eid)
            if el and is_valid_conduit_element(el):
                refs.append(DB.Reference(el))
        return refs
    except Exception:
        return []


def format_length_by_units(target_doc, val_feet):
    """Format length in feet according to document unit settings, with robust fallbacks."""
    # 1. Revit 2021+ ForgeTypeId (SpecTypeId.Length)
    try:
        from Autodesk.Revit.DB import UnitFormatUtils, SpecTypeId
        units = target_doc.GetUnits()
        return UnitFormatUtils.Format(units, SpecTypeId.Length, val_feet, False)
    except Exception:
        pass

    # 2. Revit 2020 and older (UnitType.UT_Length)
    try:
        from Autodesk.Revit.DB import UnitFormatUtils, UnitType
        units = target_doc.GetUnits()
        return UnitFormatUtils.Format(units, UnitType.UT_Length, val_feet, False, False)
    except Exception:
        pass

    # 3. Native fallback to millimetres: e.g. 38012 mm
    return "{:.0f} mm".format(val_feet * 304.8)


def get_fitting_approx_length(fitting):
    """Estimate the center-line length of a conduit fitting (bend/elbow)."""
    # 1. Check if fitting has a built-in or shared length parameter
    for param_name in ["Center Line Length", "Length", "Takeoff Length", "TakeoffLength"]:
        p = fitting.LookupParameter(param_name)
        if p and p.HasValue and p.StorageType == DB.StorageType.Double:
            val = p.AsDouble()
            if val > 0:
                return val

    # 2. Check for Bend Radius and Angle (Standard Elbow)
    try:
        p_radius = fitting.LookupParameter("Bend Radius") or fitting.LookupParameter("Radius")
        p_angle = fitting.LookupParameter("Angle")
        if p_radius and p_radius.HasValue and p_angle and p_angle.HasValue:
            radius = p_radius.AsDouble()
            angle_rad = p_angle.AsDouble()
            if radius > 0 and angle_rad > 0:
                return radius * angle_rad
    except Exception:
        pass

    # 3. Check connector distances
    try:
        connectors = list(fitting.MEPModel.ConnectorManager.Connectors)
        if len(connectors) >= 2:
            c1 = connectors[0].Origin
            c2 = connectors[1].Origin
            chord_len = c1.DistanceTo(c2)
            # For a 90-degree bend, arc length is chord * (pi / (2 * sqrt(2))) ≈ 1.11 * chord
            return chord_len * 1.11
    except Exception:
        pass

    return 0.0


def get_connected_run(start_elem, target_doc):
    """
    Traverse MEP connectors starting from start_elem to collect
    all connected Conduits and Conduit Fittings in the physical run.
    Returns: (conduits_list, fittings_list, visited_ids_set)
    """
    visited_ids = set()
    queue = [start_elem]
    conduits = []
    fittings = []

    while queue:
        curr = queue.pop(0)
        curr_id = get_id_value(curr)
        if curr_id in visited_ids:
            continue
        visited_ids.add(curr_id)

        if is_conduit(curr):
            conduits.append(curr)
        elif is_conduit_fitting(curr):
            fittings.append(curr)

        # Retrieve connectors
        connectors = None
        try:
            connectors = curr.ConnectorManager.Connectors
        except AttributeError:
            try:
                connectors = curr.MEPModel.ConnectorManager.Connectors
            except AttributeError:
                continue

        if not connectors:
            continue

        for conn in connectors:
            if not conn:
                continue
            for ref in conn.AllRefs:
                owner = ref.Owner
                if not owner:
                    continue
                if get_id_value(owner) == curr_id:
                    continue
                if not is_valid_conduit_element(owner):
                    continue
                if get_id_value(owner) not in visited_ids:
                    queue.append(owner)

    return conduits, fittings, visited_ids


def compute_run_length(conduits, fittings, target_doc):
    """
    Computes run length using Revit's native ConduitRun when available,
    falling back to topological sum of conduit segments + fitting lengths.
    Returns:
      (total_length_feet, conduit_segments_length_feet, fittings_length_feet, is_native_run)
    """
    # 1. Check if any conduit belongs to a valid native ConduitRun
    native_run_elem = None
    native_param_length = None

    for c in conduits:
        run_id = getattr(c, "RunId", DB.ElementId.InvalidElementId)
        if run_id and run_id != DB.ElementId.InvalidElementId:
            try:
                run_el = target_doc.GetElement(run_id)
                if run_el and hasattr(run_el, "Length") and run_el.Length > 0:
                    native_run_elem = run_el
                    break
            except Exception:
                pass

        # Check RBS_CABLETRAYCONDUITRUN_LENGTH_PARAM on conduit
        if native_param_length is None:
            try:
                p = c.get_Parameter(DB.BuiltInParameter.RBS_CABLETRAYCONDUITRUN_LENGTH_PARAM)
                if p and p.HasValue and p.AsDouble() > 0:
                    native_param_length = p.AsDouble()
            except Exception:
                pass

    # 2. Sum conduit segment lengths
    conduit_seg_len = 0.0
    for c in conduits:
        try:
            lp = c.get_Parameter(DB.BuiltInParameter.CURVE_ELEM_LENGTH)
            if lp and lp.HasValue:
                conduit_seg_len += lp.AsDouble()
            elif hasattr(c, "Location") and hasattr(c.Location, "Curve"):
                conduit_seg_len += c.Location.Curve.Length
        except Exception:
            pass

    # 3. Sum fitting lengths
    fittings_len = 0.0
    for f in fittings:
        fittings_len += get_fitting_approx_length(f)

    # 4. Resolve total length
    if native_run_elem and native_run_elem.Length > 0:
        total_len = native_run_elem.Length
        is_native = True
    elif native_param_length and native_param_length > 0:
        total_len = native_param_length
        is_native = True
    else:
        total_len = conduit_seg_len + fittings_len
        is_native = False

    return total_len, conduit_seg_len, fittings_len, is_native


def get_clipboard_format_option():
    """Retrieve user preference for clipboard formatting from pyRevit config."""
    try:
        cfg = script.get_config()
        val = cfg.get_option("conduit_clipboard_format", "project")
        if val:
            return val
    except Exception:
        pass
    return "project"


def save_clipboard_format_option(val):
    """Save user preference for clipboard formatting in pyRevit config."""
    try:
        cfg = script.get_config()
        cfg.conduit_clipboard_format = str(val)
        script.save_config()
    except Exception:
        pass


def prompt_format_selection():
    """Prompt user to choose their preferred clipboard format (Shift+Click)."""
    options = [
        ("Project Units (e.g. 38012 mm) [Default]", "project"),
        ("Meters with Units (e.g. 38.01 m)", "decimal_m_units"),
        ("Meters Number Only (e.g. 38.01)", "decimal_m_num"),
        ("Millimeters with Units (e.g. 38012 mm)", "mm_units"),
        ("Millimeters Number Only (e.g. 38012)", "mm_num"),
        ("Both Project Units and Meters (e.g. 38012 mm (38.01 m))", "both"),
    ]
    labels = [opt[0] for opt in options]
    current = get_clipboard_format_option()
    
    selected_label = forms.SelectFromList.show(
        labels,
        title="Select Clipboard Format for Conduit Run Length",
        button_name="Set Default Format",
        multiselect=False
    )
    if selected_label:
        for lbl, key in options:
            if lbl == selected_label:
                save_clipboard_format_option(key)
                forms.toast("Saved clipboard format: {}".format(lbl), title="Conduit Run Length")
                return key
    return current


def format_for_clipboard(length_feet, target_doc, format_key):
    """Format the given length in feet into clipboard text based on format_key."""
    proj_str = format_length_by_units(target_doc, length_feet)
    dec_m = length_feet * 0.3048
    mm = length_feet * 304.8

    # Old saved keys "decimal_ft_*" map to the metric replacements.
    if format_key in ("decimal_m_units", "decimal_ft_units"):
        return "{:.2f} m".format(dec_m)
    elif format_key in ("decimal_m_num", "decimal_ft_num"):
        return "{:.2f}".format(dec_m)
    elif format_key == "mm_units":
        return "{:.0f} mm".format(mm)
    elif format_key == "mm_num":
        return "{:.0f}".format(mm)
    elif format_key == "both":
        return "{} ({:.2f} m)".format(proj_str, dec_m)
    else:
        # Default: project units
        return proj_str


def run():
    # 0. Check if user launched in config mode (Shift + Click)
    if EXEC_PARAMS.config_mode:
        prompt_format_selection()
        # Continue to execute if elements are selected, or exit cleanly if nothing selected
        if not get_preselected_refs():
            return

    format_key = get_clipboard_format_option()

    # 1. Check pre-selection
    selected_refs = get_preselected_refs()

    # 2. Nothing pre-selected -> interactive pick
    if not selected_refs:
        # Check if links exist in the document
        link_instances = list(
            DB.FilteredElementCollector(doc).OfClass(DB.RevitLinkInstance)
        )
        picked_ref = None

        if link_instances:
            # Offer user choice: Host or Linked
            choice = forms.CommandSwitchWindow.show(
                ["Host Model Conduit", "Linked Model Conduit"],
                message="Choose where to pick the conduit or fitting:"
            )
            if not choice:
                return

            try:
                if choice == "Linked Model Conduit":
                    picked_ref = uidoc.Selection.PickObject(
                        ObjectType.LinkedElement,
                        ConduitOrFittingLinkedFilter(),
                        "Select a conduit or fitting inside the linked model."
                    )
                else:
                    picked_ref = uidoc.Selection.PickObject(
                        ObjectType.Element,
                        ConduitOrFittingHostFilter(),
                        "Select a conduit or fitting in the host model."
                    )
            except OperationCanceledException:
                return
            except Exception as e:
                forms.alert("Selection failed: {}".format(e), title="Conduit Run Length", warn_icon=True)
                return
        else:
            # Only host elements exist
            try:
                picked_ref = uidoc.Selection.PickObject(
                    ObjectType.Element,
                    ConduitOrFittingHostFilter(),
                    "Select a conduit or fitting in the host model."
                )
            except OperationCanceledException:
                return
            except Exception as e:
                forms.alert("Selection failed: {}".format(e), title="Conduit Run Length", warn_icon=True)
                return

        if picked_ref:
            selected_refs = [picked_ref]

    if not selected_refs:
        return

    # 3. Process each selected reference and group by physical run
    processed_global_ids = set()
    run_results = []

    for ref in selected_refs:
        # Check if reference is in a link
        is_linked = False
        target_doc = doc
        target_elem = None
        source_label = "Host Model"

        try:
            linked_id = ref.LinkedElementId
        except Exception:
            linked_id = DB.ElementId.InvalidElementId

        if linked_id != DB.ElementId.InvalidElementId:
            is_linked = True
            link_inst = doc.GetElement(ref.ElementId)
            if not link_inst:
                continue
            link_doc = link_inst.GetLinkDocument()
            if not link_doc:
                continue
            target_doc = link_doc
            target_elem = link_doc.GetElement(linked_id)
            source_label = "Link: {}".format(link_inst.Name)
            global_id_prefix = "link_{}_".format(get_id_value(ref.ElementId))
        else:
            target_elem = doc.GetElement(ref.ElementId)
            global_id_prefix = "host_"

        if not target_elem or not is_valid_conduit_element(target_elem):
            continue

        elem_key = global_id_prefix + str(get_id_value(target_elem))
        if elem_key in processed_global_ids:
            continue

        # Traverse connected elements in this run
        conduits, fittings, visited_ids = get_connected_run(target_elem, target_doc)

        # Mark all visited elements as processed to deduplicate
        for vid in visited_ids:
            processed_global_ids.add(global_id_prefix + str(vid))

        # Compute length for this run
        total_len, cond_len, fit_len, is_native = compute_run_length(conduits, fittings, target_doc)

        run_results.append({
            "source": source_label,
            "target_doc": target_doc,
            "is_linked": is_linked,
            "conduits_count": len(conduits),
            "fittings_count": len(fittings),
            "conduits_length": cond_len,
            "fittings_length": fit_len,
            "total_length": total_len,
            "is_native": is_native,
            "start_id": get_id_value(target_elem),
        })

    if not run_results:
        forms.alert("No valid conduit or fitting was selected.", title="Conduit Run Length", warn_icon=True)
        return

    # 4. Format and Copy to Clipboard
    if len(run_results) == 1:
        run_info = run_results[0]
        total_len = run_info["total_length"]
        primary_str = format_length_by_units(run_info["target_doc"], total_len)
        clipboard_text = format_for_clipboard(total_len, run_info["target_doc"], format_key)
    else:
        total_len = sum(r["total_length"] for r in run_results)
        primary_str = format_length_by_units(doc, total_len)
        clipboard_text = format_for_clipboard(total_len, doc, format_key)

    # Set clipboard
    clipboard_ok = False
    try:
        Forms.Clipboard.SetText(clipboard_text)
        clipboard_ok = True
    except Exception as e:
        pass

    # 5. Build Result Dialog and Notification
    if len(run_results) == 1:
        r = run_results[0]
        dec_m = r["total_length"] * 0.3048
        dec_mm = r["total_length"] * 304.8
        cond_str = format_length_by_units(r["target_doc"], r["conduits_length"])
        fit_str = format_length_by_units(r["target_doc"], r["fittings_length"])

        instruction = "Conduit Run Length: {}".format(primary_str)
        content_lines = [
            "Total Run Length: {} ({:.2f} m / {:,.0f} mm)".format(primary_str, dec_m, dec_mm),
            "  • Conduit Segments: {} ({})".format(r["conduits_count"], cond_str),
            "  • Conduit Fittings: {} ({})".format(r["fittings_count"], fit_str),
            "  • Source: {}".format(r["source"]),
            "  • Calculation: {}".format("Revit Native Run" if r["is_native"] else "Connected Topology Sum"),
            "",
            "Copied to clipboard: {}".format(clipboard_text) if clipboard_ok else "Clipboard Text: {}".format(clipboard_text),
        ]
    else:
        instruction = "Total Run Length: {} (across {} runs)".format(primary_str, len(run_results))
        content_lines = []
        for idx, r in enumerate(run_results, 1):
            r_str = format_length_by_units(r["target_doc"], r["total_length"])
            content_lines.append(
                "Run #{}: {} ({} conduits, {} fittings) - {}".format(
                    idx, r_str, r["conduits_count"], r["fittings_count"], r["source"]
                )
            )
        dec_m = total_len * 0.3048
        dec_mm = total_len * 304.8
        content_lines.append("────────────────────────────────────────")
        content_lines.append("Grand Total: {} ({:.2f} m / {:,.0f} mm)".format(primary_str, dec_m, dec_mm))
        content_lines.append("")
        content_lines.append("Copied to clipboard: {}".format(clipboard_text) if clipboard_ok else "Clipboard Text: {}".format(clipboard_text))

    main_content = "\n".join(content_lines)

    # Show TaskDialog
    td = TaskDialog("Conduit Run Length")
    td.Title = "Conduit Run Length"
    td.MainIcon = TaskDialogIcon.TaskDialogIconInformation
    td.MainInstruction = instruction
    td.MainContent = main_content
    td.CommonButtons = TaskDialogCommonButtons.Close
    td.Show()

    # Also show toast notification
    forms.toast(
        "{} (Copied to clipboard)".format(clipboard_text),
        title="Conduit Run Length",
        appid="DC - Tools"
    )


if __name__ == "__main__":
    run()
