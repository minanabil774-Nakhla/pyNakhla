# -*- coding: utf-8 -*-
"""Reconcile the selected elements with the nearest linked wall / ceiling.

pyRevit / IronPython 2.7 & CPython 3, Revit 2023-2027.
"""

__title__ = "Reconcile\nto Link"
__author__ = "Mina Nabil Nakhla"
__doc__ = """Snap the selected elements to the nearest wall face or ceiling
soffit in the linked models.

Face-based families are re-created on the linked face (same type,
parameters, rotation and flips) - the original is deleted, so tags and
circuits on it are lost. Other elements are moved so their insertion
point sits on the face.

Select elements first, or pick them after clicking.
Esc cancels; one Undo reverts everything.
"""

from Autodesk.Revit.DB import ElementId, Transaction
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.UI.Selection import ObjectType
from System.Collections.Generic import List
from pyrevit import forms

import reconcile_core as core

TITLE = core.TITLE
SEARCH_RADIUS_MM = 3000.0   # only faces closer than this are used

TARGETS = [
    ("Nearest wall / column", core.WALL),
    ("Nearest ceiling / slab soffit", core.CEILING),
    ("Nearest of either", core.BOTH),
]


def selected_elements(doc, uidoc):
    ids = list(uidoc.Selection.GetElementIds())
    if not ids:
        refs = uidoc.Selection.PickObjects(
            ObjectType.Element, "Reconcile to Link: select elements, then Finish")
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
    if report.rehosted:
        lines.append(u"{} re-hosted on the linked face.".format(len(report.rehosted)))
    if report.moved:
        lines.append(u"{} moved onto the linked face.".format(len(report.moved)))
    if report.already:
        lines.append(u"{} already on the nearest face.".format(report.already))
    if report.no_face:
        lines.append(u"{} had no linked wall/ceiling within {:g} mm.".format(
            report.no_face, SEARCH_RADIUS_MM))
    if report.skipped:
        lines.append(u"{} skipped:".format(len(report.skipped)))
        lines.extend(u"  " + text for text in report.skipped[:8])
    if report.errors:
        lines.append(u"{} failed:".format(len(report.errors)))
        lines.extend(u"  " + text for text in report.errors[:8])
    return u"\n".join(lines) or u"Nothing to do."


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
        forms.alert("Select the elements to reconcile first.", title=TITLE)
        return

    choice = forms.CommandSwitchWindow.show(
        [label for label, _ in TARGETS],
        message=u"Reconcile {} element(s) with:".format(len(elements)))
    if not choice:
        return
    target = dict(TARGETS)[choice]

    finder = core.LinkFaceFinder(doc, target, SEARCH_RADIUS_MM / core.FT_TO_MM)
    if not finder.links:
        forms.alert("No loaded linked models found.", title=TITLE)
        return

    rehost = True
    if any(core.is_face_based(e) for e in elements):
        rehost_label = "Re-host on linked face (new elements)"
        move_label = "Only move onto the face"
        answer = forms.CommandSwitchWindow.show(
            [rehost_label, move_label],
            message="Face-based families: re-hosting creates new elements, so tags / "
                    "circuits on the old ones are lost.")
        if not answer:
            return
        rehost = answer == rehost_label

    transaction = Transaction(doc, TITLE)
    transaction.Start()
    try:
        report = core.reconcile_all(doc, elements, finder, rehost)
        if report.touched_ids():
            transaction.Commit()
        else:
            transaction.RollBack()
    except Exception as error:
        if transaction.HasStarted() and not transaction.HasEnded():
            transaction.RollBack()
        forms.alert(u"Could not reconcile:\n\n{}".format(error), title=TITLE, warn_icon=True)
        return

    try:
        ids = List[ElementId]()
        for element_id in report.touched_ids():
            ids.Add(element_id)
        uidoc.Selection.SetElementIds(ids)
        uidoc.RefreshActiveView()
    except Exception:
        pass
    forms.alert(summary(report), title=TITLE)


if __name__ == "__main__":
    main()
