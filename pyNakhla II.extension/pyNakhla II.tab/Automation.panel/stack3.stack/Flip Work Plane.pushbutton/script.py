# -*- coding: utf-8 -*-
"""Flip the work plane of the selected family instances without moving them.

pyRevit / IronPython 2.7, Revit 2023-2027.
"""

__title__ = "Flip Work\nPlane"
__author__ = "Mina Nabil Nakhla"
__doc__ = """Version 1.0 - 2026-12-25

Flip the work plane of the selected elements.

Workflow:
1. Select elements first, or pick them after clicking.
2. Choose: Toggle each, Set all flipped, or Set all unflipped.
3. Read the summary.

Works on any family Revit allows to flip (work-plane-based and
face-based). The insertion point stays where it was.
Pinned, grouped and nested elements are skipped and listed.
Esc cancels; one Undo reverts everything.
"""

# IMPORTS
import traceback

from Autodesk.Revit.DB import ElementId, Transaction, TransactionStatus
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.UI.Selection import ISelectionFilter, ObjectType
from System.Collections.Generic import List
from pyrevit import forms

import flipwp_core as core

# VARIABLES
TITLE = core.TITLE
MAX_LINES = 8


# FUNCTIONS
class FlippableFilter(ISelectionFilter):
    def AllowElement(self, element):
        try:
            return core.can_flip(element)
        except Exception:      # an exception here would break the pick
            return False

    def AllowReference(self, reference, point):
        return False


def selected_elements(doc, uidoc):
    ids = list(uidoc.Selection.GetElementIds())
    if not ids:
        refs = uidoc.Selection.PickObjects(
            ObjectType.Element, FlippableFilter(),
            "Flip Work Plane: select elements, then Finish")
        ids = [r.ElementId for r in refs]
    elements = [doc.GetElement(element_id) for element_id in ids]
    return [element for element in elements if element is not None]


def add_list(lines, heading, items):
    if not items:
        return
    lines.append(u"{} {}:".format(len(items), heading))
    lines.extend(u"  " + text for text in items[:MAX_LINES])
    if len(items) > MAX_LINES:
        lines.append(u"  ... and {} more".format(len(items) - MAX_LINES))


def summary(report):
    lines = []
    if report.changed:
        lines.append(u"{} element(s) flipped.".format(len(report.changed)))
    if report.moved_back:
        lines.append(u"{} moved back to the original position.".format(report.moved_back))
    if report.already:
        lines.append(u"{} already in the chosen state.".format(report.already))
    if report.not_flippable:
        lines.append(u"{} cannot be flipped, ignored.".format(report.not_flippable))
    add_list(lines, u"lost a conduit / MEP connection - check", report.disconnected)
    add_list(lines, u"skipped", report.skipped)
    add_list(lines, u"failed", report.errors)
    return u"\n".join(lines) or u"Nothing to do."


def run(doc, elements, mode):
    """Flip in one transaction. Returns the report, or None on failure."""
    transaction = Transaction(doc, TITLE)
    try:
        transaction.Start()
        report = core.flip_all(doc, elements, mode)
        if not report.changed:
            transaction.RollBack()
        elif transaction.Commit() != TransactionStatus.Committed:
            forms.alert("Revit rejected the change. Nothing was flipped.",
                        title=TITLE, warn_icon=True)
            return None
        return report
    except Exception as error:
        if transaction.HasStarted() and not transaction.HasEnded():
            transaction.RollBack()
        traceback.print_exc()
        forms.alert(u"Could not flip the elements:\n\n{}".format(error),
                    title=TITLE, warn_icon=True)
        return None


# MAIN
def main():
    uidoc = __revit__.ActiveUIDocument
    if uidoc is None:
        forms.alert("Open a model first.", title=TITLE)
        return
    doc = uidoc.Document
    if doc.IsReadOnly:
        forms.alert("The document is read-only.", title=TITLE)
        return

    try:
        elements = selected_elements(doc, uidoc)
    except OperationCanceledException:
        return
    if not elements:
        forms.alert("Select the elements first.", title=TITLE)
        return
    flippable = len([e for e in elements if core.can_flip(e)])
    if not flippable:
        forms.alert("None of the selected elements has a work plane that can be flipped.",
                    title=TITLE)
        return

    mode = forms.CommandSwitchWindow.show(
        core.MODES, message="Flip work plane of {} element(s):".format(flippable))
    if not mode:
        return

    report = run(doc, elements, mode)
    if report is None:
        return
    for trace in report.traces:
        print(trace)

    if report.changed:
        try:
            uidoc.Selection.SetElementIds(List[ElementId](report.changed))
            uidoc.RefreshActiveView()
        except Exception:      # the flip is already committed; only the highlight failed
            traceback.print_exc()
    forms.alert(summary(report), title=TITLE, warn_icon=bool(report.errors))


if __name__ == "__main__":
    main()
