# -*- coding: utf-8 -*-
__title__   = "Get Element ID"
__doc__     = """Version = 1.0
Date    = 25.05.2026
______________________
Description:

Retrieves and copies the Element ID of selected elements to the clipboard.
Works for both Host Model elements and Linked Model elements.

______________________
How-To:

1. Tab-select one or more elements inside a linked model (or select host elements normally).
2. Click this button. IDs will be displayed and copied to clipboard.
"""

from Autodesk.Revit.DB import *
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.UI import TaskDialog, TaskDialogIcon, TaskDialogResult, TaskDialogCommandLinkId
from Autodesk.Revit.UI.Selection import ObjectType

import clr
clr.AddReference('System')
clr.AddReference('System.Windows.Forms')
import System.Windows.Forms as Forms

uidoc = __revit__.ActiveUIDocument
doc   = uidoc.Document

def get_id_value(element_id):
    """Retrieve integer ID value compatibly across Revit versions (2023 to 2025+)."""
    if hasattr(element_id, "Value"):
        return element_id.Value # Revit 2025+ (Int64)
    return element_id.IntegerValue # Revit 2023/2024 and older (Int32)

def get_preselected_refs():
    selection = uidoc.Selection
    if hasattr(selection, "GetReferences"):
        return list(selection.GetReferences())
    return []

def run():
    # 1. Check pre-selection
    selected_refs = get_preselected_refs()
    
    # 2. If nothing is selected, do nothing
    if not selected_refs:
        return
        
    # 3. Process Selection
    ids_info = []
    ids_to_copy = []
    
    for ref in selected_refs:
        # Check if reference contains a Linked Element
        try:
            linked_id = ref.LinkedElementId
        except Exception:
            linked_id = ElementId.InvalidElementId
            
        if linked_id != ElementId.InvalidElementId:
            # ── Linked element ──────────────────────────────────────────────
            link_inst = doc.GetElement(ref.ElementId)
            link_name = link_inst.Name if link_inst else "Unknown Link Instance"
            
            link_doc = link_inst.GetLinkDocument()
            if link_doc:
                linked_el = link_doc.GetElement(linked_id)
                el_name = linked_el.Name if linked_el else "Unknown Element"
                category = linked_el.Category.Name if (linked_el and linked_el.Category) else "No Category"
            else:
                el_name = "Unknown Element"
                category = "No Category"
                
            val_str = str(get_id_value(linked_id))
            ids_info.append(
                "Linked Element ID: {}\n"
                "  Category: {}\n"
                "  Name: {}\n"
                "  Link Instance (Host ID): {} ({})".format(
                    val_str, category, el_name, str(get_id_value(ref.ElementId)), link_name
                )
            )
            ids_to_copy.append(val_str)
            
        else:
            # ── Host element ────────────────────────────────────────────────
            el = doc.GetElement(ref.ElementId)
            if not el:
                continue
            el_name = el.Name
            category = el.Category.Name if el.Category else "No Category"
            
            val_str = str(get_id_value(ref.ElementId))
            ids_info.append(
                "Host Element ID: {}\n"
                "  Category: {}\n"
                "  Name: {}".format(val_str, category, el_name)
            )
            ids_to_copy.append(val_str)
            
    if not ids_info:
        return
        
    # 4. Copy to Clipboard
    clipboard_text = ", ".join(ids_to_copy)
    try:
        Forms.Clipboard.SetText(clipboard_text)
        clipboard_status = "Copied to clipboard: {}".format(clipboard_text)
    except Exception as e:
        clipboard_status = "Failed to copy to clipboard ({}). Please copy manually: {}".format(e, clipboard_text)
        
    # 5. Display Dialog
    result_dialog = TaskDialog("Get Element ID")
    result_dialog.MainIcon = TaskDialogIcon.TaskDialogIconInformation
    result_dialog.Title = "Element ID Results"
    
    if len(ids_info) == 1:
        result_dialog.MainInstruction = "Element ID retrieved successfully!"
        result_dialog.MainContent = "{}\n\n{}".format(ids_info[0], clipboard_status)
    else:
        result_dialog.MainInstruction = "{} Element IDs retrieved successfully!".format(len(ids_info))
        result_dialog.MainContent = "{}\n\n{}".format("\n\n".join(ids_info), clipboard_status)
        
    result_dialog.Show()

if __name__ == "__main__":
    run()
