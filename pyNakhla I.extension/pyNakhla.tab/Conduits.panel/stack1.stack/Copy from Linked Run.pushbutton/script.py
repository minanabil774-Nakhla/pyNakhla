# -*- coding: utf-8 -*-
__title__   = "Copy from Linked Run"
__doc__     = """Version = 1.0
Date    = 25.05.2026
______________________
Description:

Copies all text parameters from a source conduit in a Linked Model
and pastes them to target conduits and their runs in the Host Model.

______________________
How-To:

1. Click the button.
2. Select the source conduit inside the Linked Model.
3. Select one or more target conduits in the Host Model.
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

def get_id_value(element_id):
    """Integer of an ElementId: .Value (Revit 2024+) or .IntegerValue (removed in Revit 2026)."""
    if hasattr(element_id, "Value"):
        return int(element_id.Value)
    return int(element_id.IntegerValue)


class LinkedConduitFilter(UI.Selection.ISelectionFilter):
    """
    Allows selection of conduits inside link instances.
    """
    def AllowElement(self, element):
        # Allow link instances so the user can hover over and click elements inside them
        if isinstance(element, DB.RevitLinkInstance):
            return True
        return False
        
    def AllowReference(self, reference, position):
        try:
            linked_id = reference.LinkedElementId
            if linked_id != ElementId.InvalidElementId:
                link_inst = doc.GetElement(reference.ElementId)
                link_doc = link_inst.GetLinkDocument()
                linked_el = link_doc.GetElement(linked_id)
                return isinstance(linked_el, DB.Electrical.Conduit)
        except Exception:
            pass
        return False

class HostConduitFilter(UI.Selection.ISelectionFilter):
    """
    Limits target selection strictly to host conduits.
    """
    def AllowElement(self, element):
        return isinstance(element, DB.Electrical.Conduit)
        
    def AllowReference(self, reference, position):
        return True

def is_conduit_or_fitting(elem):
    """
    Checks if the element is a Conduit or Conduit Fitting.
    """
    if not elem:
        return False
    try:
        category = elem.Category
        if not category:
            return False
        return category.BuiltInCategory in [
            DB.BuiltInCategory.OST_Conduit,
            DB.BuiltInCategory.OST_ConduitFitting
        ]
    except Exception:
        return False

def get_connected_elements(start_elem):
    """
    Traverses the Revit ConnectorManager to find all elements physically 
    connected to the starting conduit, ignoring non-conduit/fitting elements.
    """
    connected_elements = {}      # id value -> element
    elements_to_check = [start_elem]
    
    while elements_to_check:
        current_elem = elements_to_check.pop(0)
        
        # Skip if we have already evaluated this element
        if get_id_value(current_elem.Id) in connected_elements:
            continue
            
        connected_elements[get_id_value(current_elem.Id)] = current_elem
        
        try:
            # Try getting connectors for system families (Conduits)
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
                if owner.Id == current_elem.Id:
                    continue
                # Only traverse and collect conduits and conduit fittings
                if not is_conduit_or_fitting(owner):
                    continue
                # Add unvisited connected elements to the queue
                if get_id_value(owner.Id) not in connected_elements:
                    elements_to_check.append(owner)
                    
    # Return all elements, including the starting target element
    return list(connected_elements.values())

def copy_parameters(source_elem, target_elems):
    """
    Reads all text parameters from the source element and writes them 
    to all target elements, skipping read-only targets and bypassing workset.
    """
    # 1. Read all text parameters from source
    text_values = {}
    for param in source_elem.Parameters:
        if param.StorageType == DB.StorageType.String and param.HasValue:
            text_values[param.Definition.Name] = param.AsString()
            
    count = 0
    copied_params = {}
    # 2. Write values to target elements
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
        count += 1
        
    return count, copied_params

def main():
    linked_filter = LinkedConduitFilter()
    host_filter = HostConduitFilter()

    # 1. Ask user to pick the source conduit in a linked model
    try:
        source_ref = uidoc.Selection.PickObject(
            UI.Selection.ObjectType.LinkedElement,
            linked_filter,
            "Select the SOURCE conduit inside the Linked Model."
        )
    except Exception:
        forms.alert("Source selection cancelled.", exitscript=True)

    if not source_ref:
        forms.alert("No source conduit selected.", exitscript=True)

    # Resolve linked element
    source_elem = None
    try:
        linked_id = source_ref.LinkedElementId
        link_inst = doc.GetElement(source_ref.ElementId)
        link_doc = link_inst.GetLinkDocument()
        source_elem = link_doc.GetElement(linked_id)
    except Exception as e:
        forms.alert("Failed to retrieve linked element: {}".format(e), exitscript=True)

    if not source_elem:
        forms.alert("Could not retrieve source conduit element from link.", exitscript=True)

    # 2. Ask user to pick target conduit(s) in host model
    try:
        target_refs = uidoc.Selection.PickObjects(
            UI.Selection.ObjectType.Element,
            host_filter,
            "Select TARGET conduit(s) in host model to paste parameters into. Click 'Finish' when done."
        )
        target_elems = [doc.GetElement(ref) for ref in target_refs]
    except Exception:
        forms.alert("Target selection cancelled.", exitscript=True)

    if not target_elems:
        forms.alert("No target conduits selected.", exitscript=True)

    total_updated = 0
    all_copied_params = {}
    
    # 3. Open a transaction and execute the logic
    with revit.Transaction("Copy Parameters from Linked Run"):
        for target in target_elems:
            # Find the target run
            target_run = get_connected_elements(target)
            if target_run:
                # Copy from the single linked source conduit to the target run
                updated, copied_params = copy_parameters(source_elem, target_run)
                total_updated += updated
                all_copied_params.update(copied_params)
                
    # 4. Display result toast notification
    summary_msg = "Updated {} host elements across {} target run(s).".format(total_updated, len(target_elems))
    forms.toast(
        summary_msg,
        title="Copy from Linked Run",
        appid="pyNakhla"
    )

    # Clear selection afterward
    empty_selection = List[DB.ElementId]()
    uidoc.Selection.SetElementIds(empty_selection)

if __name__ == '__main__':
    main()
