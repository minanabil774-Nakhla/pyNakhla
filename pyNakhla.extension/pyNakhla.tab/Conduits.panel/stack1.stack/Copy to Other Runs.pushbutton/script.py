# -*- coding: utf-8 -*-
__title__   = "Copy to Other Runs"
__doc__     = """Version = 1.2
Date    = 05.08.2026
______________________
Description:

Copies all text parameters and the workset from a picked source conduit or cable tray
and pastes them to target elements and their entire runs.
Supported in Revit 2020 to 2026+.

______________________
How-To:

1. Click the button.
2. Select the source conduit or cable tray containing the parameter values to copy.
3. Select one or more target elements representing the runs you want to paste into.
4. Click 'Finish' in the Options Bar to complete the action.

______________________
Author: Mina Nabil"""

# ╦╔╦╗╔═╗╔═╗╦═╗╔╦╗╔═╗
# ║║║║╠═╝║ ║╠╦╝ ║ ╚═╗
# ╩╩ ╩╩  ╚═╝╩╚═ ╩ ╚═╝
#==================================================
from Autodesk.Revit.DB import *
import clr
clr.AddReference('System')
import System
from System.Collections.Generic import List

import pyrevit
from pyrevit import revit, DB, UI, forms

# ╦  ╦╔═╗╦═╗╦╔═╗╔╗ ╦  ╔═╗╔═╗
# ╚╗╔╝╠═╣╠╦╝║╠═╣╠╩╗║  ║╣ ╚═╗
#  ╚╝ ╩ ╩╩╚═╩╩ ╩╚═╝╩═╝╚═╝╚═╝
#==================================================
doc   = revit.doc
uidoc = revit.uidoc

# ╔╦╗╔═╗╦╔╗╔
# ║║║╠═╣║║║║
# ╩ ╩╩ ╩╩╝╚╝
#==================================================

def get_id_value(elem_or_id):
    """Retrieve integer ID value compatibly across Revit versions (Revit 2020 to 2026+)."""
    if elem_or_id is None:
        return None
    if hasattr(elem_or_id, "Id"):
        elem_or_id = elem_or_id.Id
    if hasattr(elem_or_id, "Value"):
        return elem_or_id.Value
    if hasattr(elem_or_id, "IntegerValue"):
        return elem_or_id.IntegerValue
    return int(elem_or_id)

def get_element_by_id_val(id_val):
    """Retrieves element by integer ID value across Revit versions."""
    try:
        return doc.GetElement(DB.ElementId(id_val))
    except Exception:
        try:
            return doc.GetElement(DB.ElementId(System.Int64(id_val)))
        except Exception:
            return doc.GetElement(DB.ElementId(int(id_val)))

class ConduitOrCableTraySelectionFilter(UI.Selection.ISelectionFilter):
    """
    Limits user selection to Electrical Conduits and Cable Trays,
    optionally matching the type of a source element if provided.
    """
    def __init__(self, target_class=None):
        self.target_class = target_class

    def AllowElement(self, element):
        if self.target_class:
            return isinstance(element, self.target_class)
        return isinstance(element, (DB.Electrical.Conduit, DB.Electrical.CableTray))
        
    def AllowReference(self, reference, position):
        return True

def is_valid_run_element(elem, allowed_categories):
    """
    Checks if the element belongs to one of the allowed BuiltInCategories.
    """
    if not elem:
        return False
    try:
        category = elem.Category
        if not category:
            return False
        return category.BuiltInCategory in allowed_categories
    except Exception:
        return False

def get_connected_elements(start_elem):
    """
    Traverses the Revit ConnectorManager to find all elements physically 
    connected to the starting element, matching its category system (Conduit or Cable Tray).
    """
    try:
        start_cat = start_elem.Category.BuiltInCategory
    except Exception:
        return []

    # Determine allowed categories based on the source element type
    if start_cat in [DB.BuiltInCategory.OST_Conduit, DB.BuiltInCategory.OST_ConduitFitting]:
        allowed_categories = [DB.BuiltInCategory.OST_Conduit, DB.BuiltInCategory.OST_ConduitFitting]
    elif start_cat in [DB.BuiltInCategory.OST_CableTray, DB.BuiltInCategory.OST_CableTrayFitting]:
        allowed_categories = [DB.BuiltInCategory.OST_CableTray, DB.BuiltInCategory.OST_CableTrayFitting]
    else:
        return []

    connected_elements = set()
    elements_to_check = [start_elem]
    
    while elements_to_check:
        current_elem = elements_to_check.pop(0)
        curr_id_val = get_id_value(current_elem)
        
        # Skip if we have already evaluated this element
        if curr_id_val in connected_elements:
            continue
            
        connected_elements.add(curr_id_val)
        
        try:
            # Try getting connectors for system families
            connectors = current_elem.ConnectorManager.Connectors
        except AttributeError:
            try:
                # Fallback for loadable families (Fittings)
                connectors = current_elem.MEPModel.ConnectorManager.Connectors
            except AttributeError:
                continue
                
        for conn in connectors:
            if not conn:
                continue
            for ref in conn.AllRefs:
                owner = ref.Owner
                if not owner:
                    continue
                # Skip the connector's own host element
                if get_id_value(owner) == curr_id_val:
                    continue
                # Only traverse and collect matching elements
                if not is_valid_run_element(owner, allowed_categories):
                    continue
                # Add unvisited connected elements to the queue
                if get_id_value(owner) not in connected_elements:
                    elements_to_check.append(owner)
                    
    # Return all elements, including the starting target element
    return [get_element_by_id_val(eid) for eid in connected_elements]

def copy_parameters(source_elem, target_elems):
    """
    Reads all text parameters and workset from the source element and writes them 
    to all target elements, skipping read-only targets.
    """
    # 1. Read all text parameters from source
    text_values = {}
    for param in source_elem.Parameters:
        if param.StorageType == DB.StorageType.String and param.HasValue:
            text_values[param.Definition.Name] = param.AsString()
            
    # 2. Get workset ID if document is workshared
    source_workset_id = None
    if doc.IsWorkshared:
        source_workset_id = source_elem.WorksetId
        
    count = 0
    # 3. Write values to target elements
    for target in target_elems:
        if not target:
            continue
        # Write text parameters
        for name, val in text_values.items():
            target_param = target.LookupParameter(name)
            if target_param and not target_param.IsReadOnly:
                try:
                    target_param.Set(val)
                except Exception:
                    pass
                    
        # Write workset if applicable
        if source_workset_id is not None:
            workset_param = target.get_Parameter(DB.BuiltInParameter.ELEM_PARTITION_PARAM)
            if workset_param and not workset_param.IsReadOnly:
                try:
                    workset_param.Set(int(get_id_value(source_workset_id)))
                except Exception:
                    pass
        count += 1
        
    return count

def main():
    selection_filter = ConduitOrCableTraySelectionFilter()

    # 1. Ask user to pick the source element
    try:
        source_ref = uidoc.Selection.PickObject(
            UI.Selection.ObjectType.Element,
            selection_filter,
            "Select the SOURCE conduit or cable tray containing the parameters to copy."
        )
        source_elem = doc.GetElement(source_ref)
    except Exception:
        # User canceled selection
        forms.alert("Source selection cancelled.", exitscript=True)

    if not source_elem:
        forms.alert("No source selected.", exitscript=True)

    # Determine type of target to allow matching source
    if isinstance(source_elem, DB.Electrical.Conduit):
        target_class = DB.Electrical.Conduit
        target_type_str = "conduit(s)"
    elif isinstance(source_elem, DB.Electrical.CableTray):
        target_class = DB.Electrical.CableTray
        target_type_str = "cable tray(s)"
    else:
        target_class = type(source_elem)
        target_type_str = "element(s)"

    target_filter = ConduitOrCableTraySelectionFilter(target_class)

    # 2. Ask user to pick target element(s)
    try:
        target_refs = uidoc.Selection.PickObjects(
            UI.Selection.ObjectType.Element,
            target_filter,
            "Select TARGET {} to paste parameters into. Click 'Finish' when done.".format(target_type_str)
        )
        target_elems = [doc.GetElement(ref) for ref in target_refs]
    except Exception:
        # User canceled selection
        forms.alert("Target selection cancelled.", exitscript=True)

    if not target_elems:
        forms.alert("No target elements selected.", exitscript=True)

    total_updated = 0
    
    # 3. Open a transaction and execute the logic
    with revit.Transaction("Copy Parameters to Target Runs"):
        for target in target_elems:
            # Find the target run (including the target element itself)
            target_run = get_connected_elements(target)
            if target_run:
                # Copy from the single source conduit to the target run
                updated = copy_parameters(source_elem, target_run)
                total_updated += updated
                
    # Provide a clean summary to the user
    forms.toast(
        "Updated {} elements across {} target run(s).".format(total_updated, len(target_elems)),
        title="Cross-Run Parameter Copier Complete"
    )

    # Clear selection afterward
    try:
        empty_selection = List[DB.ElementId]()
        uidoc.Selection.SetElementIds(empty_selection)
    except Exception:
        pass

if __name__ == '__main__':
    main()

