# -*- coding: utf-8 -*-
__title__   = "Copy Run Parameters"
__doc__     = """Version = 1.1
Date    = 10.06.2026
______________________
Description:

Copies all text parameters and the workset from a source homerun conduit or cable tray
to all physically connected elements (conduits/cable trays and fittings) in its run.

______________________
How-To:

1. Select one or more source homerun conduits or cable trays in the model.
2. Click this button.
3. All text parameters and workset will be copied to all connected elements in the run.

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
                    
    # Remove the starting source element from the final list
    connected_elements.discard(get_id_value(start_elem))
    
    # Return actual DB.Element objects
    return [doc.GetElement(DB.ElementId(System.Int64(eid))) for eid in connected_elements]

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
    copied_params = {}
    copied_workset = False
    
    # 3. Write values to target elements
    for target in target_elems:
        # Write text parameters
        for name, val in text_values.items():
            target_param = target.LookupParameter(name)
            if target_param and not target_param.IsReadOnly:
                try:
                    target_param.Set(val)
                    copied_params[name] = val
                except Exception:
                    pass
                    
        # Write workset if applicable
        if source_workset_id is not None:
            workset_param = target.get_Parameter(DB.BuiltInParameter.ELEM_PARTITION_PARAM)
            if workset_param and not workset_param.IsReadOnly:
                try:
                    workset_param.Set(int(get_id_value(source_workset_id)))
                    copied_workset = True
                except Exception:
                    pass
        count += 1
        
    return count, copied_params, copied_workset

def main():
    # 1. Check if the user pre-selected elements before clicking the button
    selected_ids = uidoc.Selection.GetElementIds()
    if not selected_ids:
        forms.alert("Please select your source homerun conduit(s) or cable tray(s) before running this tool.", exitscript=True)
        
    # Filter selection to ensure we are only using Conduits/Cable Trays as the source
    source_elements = []
    for eid in selected_ids:
        elem = doc.GetElement(eid)
        if elem and isinstance(elem, (DB.Electrical.Conduit, DB.Electrical.CableTray)):
            source_elements.append(elem)
    
    if not source_elements:
        forms.alert("No valid conduits or cable trays found in your selection.", exitscript=True)

    total_updated = 0
    all_copied_params = {}
    copied_worksets = set()
    
    # 2. Open a transaction and execute the logic
    with revit.Transaction("Copy Run Parameters"):
        for source in source_elements:
            connected_run = get_connected_elements(source)
            if connected_run:
                updated, copied_params, copied_workset = copy_parameters(source, connected_run)
                total_updated += updated
                all_copied_params.update(copied_params)
                if copied_workset and doc.IsWorkshared:
                    try:
                        workset_table = doc.GetWorksetTable()
                        source_workset = workset_table.GetWorkset(source.WorksetId)
                        if source_workset:
                            copied_worksets.add(source_workset.Name)
                    except Exception:
                        copied_worksets.add("Yes")
                
    # 3. Display result toast notification
    summary_msg = "Updated {} connected elements from {} source homerun(s).".format(total_updated, len(source_elements))
    forms.toast(
        summary_msg,
        title="Copy Run Parameters",
        appid="pyNakhla"
    )

    # Clear selection afterward
    empty_selection = List[DB.ElementId]()
    uidoc.Selection.SetElementIds(empty_selection)

if __name__ == '__main__':
    main()
