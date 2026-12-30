# -*- coding: utf-8 -*-
"""Set the reference level and Schedule Level of the selected elements
to the nearest level below each one, without moving them.

pyRevit / IronPython 2.7 & CPython 3, Revit 2023-2027.
"""

__title__ = "Schedule\nLevel"
__author__ = "Mina Nabil Nakhla"
__doc__ = """Assign each selected element to the nearest level at or below
its own elevation.

Both the reference / hosting level and the Schedule Level are set.
The offset is recalculated so nothing moves; an element that would
move is left unchanged and listed.

Works on any model element: MEP runs and fittings, families,
walls, floors, ceilings, roofs, columns.
Select elements first, or pick them after clicking.
Shift-click to choose levels to skip (never assigned).
Esc cancels; one Undo reverts everything.
"""

from Autodesk.Revit.DB import ElementId, Transaction
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.UI.Selection import ObjectType
from System.Collections.Generic import List
from pyrevit import forms

import schedlevel_core as core

TITLE = core.TITLE


def selected_elements(doc, uidoc):
    ids = list(uidoc.Selection.GetElementIds())
    if not ids:
        refs = uidoc.Selection.PickObjects(
            ObjectType.Element, "Schedule Level: select elements, then Finish")
        ids = [r.ElementId for r in refs]
    elements = []
    for element_id in ids:
        element = doc.GetElement(element_id)
        if element is None or element.Category is None:
            continue
        if element.GetType().Name == "RevitLinkInstance":
            continue
        elements.append(element)
    return elements


def summary(report):
    lines = []
    if report.changed:
        lines.append(u"{} element(s) set to the level below them:".format(len(report.changed)))
        for name in sorted(report.per_level):
            lines.append(u"  {}: {}".format(name, report.per_level[name]))
    if report.below_lowest:
        lines.append(u"{} were below the lowest level - set to the lowest.".format(
            report.below_lowest))
    if report.already:
        lines.append(u"{} already on the correct level.".format(report.already))
    if report.not_model:
        lines.append(u"{} annotation / non-model element(s) ignored.".format(report.not_model))
    if report.skipped:
        lines.append(u"{} skipped:".format(len(report.skipped)))
        lines.extend(u"  " + text for text in report.skipped[:8])
        if len(report.skipped) > 8:
            lines.append(u"  ...")
    if report.errors:
        lines.append(u"{} failed:".format(len(report.errors)))
        lines.extend(u"  " + text for text in report.errors[:8])
        if len(report.errors) > 8:
            lines.append(u"  ...")
    if report.skipped_levels:
        lines.append(u"")
        lines.append(u"Levels skipped (Shift-click to change): {}".format(
            u", ".join(report.skipped_levels)))
    return u"\n".join(lines).strip() or u"Nothing to do."


def main():
    uidoc = __revit__.ActiveUIDocument
    if uidoc is None:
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

    transaction = Transaction(doc, TITLE)
    transaction.Start()
    try:
        report = core.apply_all(doc, elements, core.load_skipped())
        if report.touched_ids():
            transaction.Commit()
        else:
            transaction.RollBack()
    except Exception as error:
        if transaction.HasStarted() and not transaction.HasEnded():
            transaction.RollBack()
        forms.alert(u"Could not set the levels:\n\n{}".format(error), title=TITLE, warn_icon=True)
        return

    try:
        ids = List[ElementId]()
        for element_id in report.touched_ids():
            ids.Add(element_id)
        if ids.Count:
            uidoc.Selection.SetElementIds(ids)
        uidoc.RefreshActiveView()
    except Exception:
        pass
    forms.alert(summary(report), title=TITLE)


if __name__ == "__main__":
    main()
