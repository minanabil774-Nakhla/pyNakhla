# -*- coding: utf-8 -*-
"""Shift-Click on Power to Panel: choose the panels to hide. Changes nothing in the model."""

import traceback

from pyrevit import forms

import power_plan as plan
import hide_panels
import power_core as core
for _module in (plan, hide_panels, core):       # a cached engine keeps old modules
    reload(_module)


def main():
    uidoc = __revit__.ActiveUIDocument
    if uidoc is None or uidoc.Document.IsFamilyDocument:
        forms.alert("Open a project first.", title=core.TITLE)
        return
    doc = uidoc.Document
    panels = core.Model(doc).panels
    if not panels:
        forms.alert("No electrical panel with a distribution system was found in this model.",
                    title=core.TITLE)
        return
    settings, problem = core.load_settings()
    if problem:
        forms.alert(problem, title=core.TITLE)
    chosen = hide_panels.ask(panels, core.get_hidden(settings, doc))
    if chosen is None:
        return
    core.set_hidden(settings, doc, chosen)
    problem = core.save_settings(settings)
    if problem:
        forms.alert(problem, title=core.TITLE, warn_icon=True)
    else:
        forms.toast("{} panel(s) hidden".format(len(chosen)), title=core.TITLE, appid="pyNakhla")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        detail = traceback.format_exc()
        print(detail)
        forms.alert("Could not open the panel list.", title=core.TITLE,
                    expanded=detail[-3000:], warn_icon=True)
