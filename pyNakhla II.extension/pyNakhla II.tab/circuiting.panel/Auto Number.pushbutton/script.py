# -*- coding: utf-8 -*-
"""Auto Number - click elements one by one; each click writes the next number.

pyRevit / IronPython 2.7, Revit 2023+. Shift-Click: settings (config.py).
"""

__title__ = "Auto\nNumber"
__author__ = "Mina Nabil Nakhla"
__doc__ = """Version: 3.0
Date: 24.12.2026

Number elements by clicking them: DB-GF1 B, DB-GF2 B, DB-GF3 B.

Workflow:
1. Click the button. A small floating bar shows the next number.
2. Click the first element: it gets the first number and sets the
   family and type.
3. Click the other elements in the order you want.
   + skips a number, - goes back, Undo last takes back a click.
4. Press Esc or Finish. One Ctrl+Z undoes the whole run.

Shift-Click: settings (prefix, start, step, suffix, parameter...).

Author: Mina Nabil Nakhla"""

# IMPORTS
import traceback

from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.UI.Selection import ISelectionFilter, ObjectType
from pyrevit import forms

import number_plan as plan
import number_core as core
import number_bar
for _module in (plan, core, number_bar):        # a cached engine keeps old modules
    reload(_module)

# VARIABLES
TITLE = core.TITLE


# FUNCTIONS
class TargetFilter(ISelectionFilter):
    def __init__(self, target):
        self.target = target

    def AllowElement(self, element):
        try:
            return self.target.allows(element)
        except Exception:
            return False            # an unreadable element is simply not selectable

    def AllowReference(self, reference, point):
        return False


def make_pick(uidoc, bar):
    def pick(target):
        """The clicked element, "undo", or None to finish."""
        bar.begin_pick()
        try:
            reference = uidoc.Selection.PickObject(
                ObjectType.Element, TargetFilter(target),
                "Auto Number: click the next element. Esc to finish.")
        except OperationCanceledException:
            return "undo" if bar.take_request() == "undo" else None
        bar.take_request()
        return uidoc.Document.GetElement(reference)
    return pick


# MAIN
def main():
    uidoc = __revit__.ActiveUIDocument
    if uidoc is None:
        forms.alert("Open a project first.", title=TITLE)
        return
    doc = uidoc.Document
    if doc.IsFamilyDocument:
        forms.alert("This tool works in projects, not in the family editor.", title=TITLE)
        return
    if doc.IsReadOnly:
        forms.alert("This model is read-only.", title=TITLE)
        return

    settings, problem = core.load_settings()
    try:
        run = core.Run(doc, settings)
    except plan.EntryError as error:
        forms.alert(u"{}\n\nShift-Click the button to correct the settings.".format(error),
                    title=TITLE)
        return
    if problem:
        run.say(problem, True)

    bar = number_bar.NumberBar(run, __revit__.MainWindowHandle)
    try:
        bar.Show()
        count = run.go(make_pick(uidoc, bar), bar.refresh)
    finally:
        bar.timer.Stop()
        bar.Close()
        problem = core.save_settings(settings)
    if problem:
        print(problem)
    if count:
        forms.toast("{} element(s) numbered".format(count), title=TITLE, appid="pyNakhla")
    double = run.duplicates()
    if double:
        forms.alert(u"These names are used by more than one element:\n\n{}".format(
            u"\n".join(double[:20])), title=TITLE)


if __name__ == "__main__":
    try:
        main()
    except OperationCanceledException:
        pass                        # cancelled by the user: nothing to do
    except Exception:
        detail = traceback.format_exc()
        print(detail)
        forms.alert("Auto Number failed. Nothing from this run was kept.",
                    title=TITLE, expanded=detail[-3000:], warn_icon=True)
