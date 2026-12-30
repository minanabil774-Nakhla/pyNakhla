# -*- coding: utf-8 -*-
"""Auto Number, Shift-Click: settings. Changes nothing in the model."""

# IMPORTS
import traceback

from Autodesk.Revit.DB import BuiltInCategory, FamilyInstance, FilteredElementCollector
from pyrevit import forms

import number_plan as plan
import number_core as core
import number_bar
import number_settings
for _module in (plan, core, number_bar, number_settings):   # a cached engine keeps old modules
    reload(_module)


# FUNCTIONS
def offered_params(uidoc):
    """Text parameters of the selected elements, else of one board per type."""
    if uidoc is None or uidoc.Document.IsFamilyDocument:
        return []
    doc = uidoc.Document
    elements = [doc.GetElement(i) for i in list(uidoc.Selection.GetElementIds())[:50]]
    if not elements:
        elements = (FilteredElementCollector(doc).OfClass(FamilyInstance)
                    .OfCategory(BuiltInCategory.OST_ElectricalEquipment))
    found, types = {}, set()
    for element in elements:
        if element is None or core.id_value(element.GetTypeId()) in types:
            continue
        types.add(core.id_value(element.GetTypeId()))
        for name, key in core.text_params(element):
            found[key] = name
    return [(name, key) for key, name in found.items()]


# MAIN
def main():
    settings, problem = core.load_settings()
    params = []
    try:
        params = offered_params(__revit__.ActiveUIDocument)
    except Exception:
        traceback.print_exc()       # Automatic is still available
    window = number_settings.SettingsWindow(settings, params)
    if problem:
        window.message_tb.Text = problem
    window.ShowDialog()
    if window.saved is not None:
        problem = core.save_settings(window.saved)
        if problem:
            forms.alert(problem, title=core.TITLE)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        detail = traceback.format_exc()
        print(detail)
        forms.alert("The settings could not be opened.", title=core.TITLE,
                    expanded=detail[-3000:], warn_icon=True)
