# -*- coding: utf-8 -*-
"""Hide or unhide the selected elements in the views you choose.

pyRevit / IronPython 2.7 & CPython 3, Revit 2023-2027.
"""

__title__ = "Hide /\nUnhide"
__author__ = "Mina Nabil Nakhla"
__doc__ = """Hide or unhide the selected elements in several views at once.

1. Select elements (or pick them after clicking).
2. Choose Hide or Unhide.
3. Tick the views (the active view is ticked by default).

Uses permanent "Hide in View > Elements", so it shows in
Reveal Hidden Elements. One Undo reverts everything.
"""

from Autodesk.Revit.DB import (ElementId, FilteredElementCollector,
                               Transaction, View, ViewType)
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.UI.Selection import ObjectType
from System.Collections.Generic import List
from pyrevit import forms

TITLE = "Hide / Unhide in Views"

# View types that can hold and hide model elements.
ALLOWED_VIEW_TYPES = set([
    "FloorPlan", "CeilingPlan", "EngineeringPlan", "AreaPlan",
    "Elevation", "Section", "Detail", "ThreeD",
])

VIEW_TYPE_LABELS = {
    "FloorPlan": "Floor Plan",
    "CeilingPlan": "Ceiling Plan",
    "EngineeringPlan": "Structural Plan",
    "AreaPlan": "Area Plan",
    "Elevation": "Elevation",
    "Section": "Section",
    "Detail": "Detail",
    "ThreeD": "3D View",
}


class ViewItem(forms.TemplateListItem):
    """List entry showing 'Type: View Name'."""

    @property
    def name(self):
        view = self.item
        label = VIEW_TYPE_LABELS.get(str(view.ViewType), str(view.ViewType))
        return u"{}: {}".format(label, view.Name)


def selected_elements(doc, uidoc):
    ids = list(uidoc.Selection.GetElementIds())
    if not ids:
        refs = uidoc.Selection.PickObjects(
            ObjectType.Element, "Hide / Unhide: select elements, then Finish")
        ids = [r.ElementId for r in refs]
    elements = []
    for element_id in ids:
        element = doc.GetElement(element_id)
        if element is not None:
            elements.append(element)
    return elements


def candidate_views(doc):
    views = []
    for view in FilteredElementCollector(doc).OfClass(View):
        try:
            if view.IsTemplate:
                continue
            if str(view.ViewType) not in ALLOWED_VIEW_TYPES:
                continue
        except Exception:
            continue
        views.append(view)
    views.sort(key=lambda v: (VIEW_TYPE_LABELS.get(str(v.ViewType), ""), v.Name))
    return views


def pick_views(doc, active_view):
    views = candidate_views(doc)
    if not views:
        return []
    active_id = active_view.Id if active_view is not None else None
    items = [ViewItem(v, checked=(active_id is not None and v.Id == active_id))
             for v in views]
    # Put the active view at the top of the list.
    items.sort(key=lambda i: 0 if i.checked else 1)
    chosen = forms.SelectFromList.show(
        items,
        title=TITLE + " - choose views",
        button_name="Apply",
        multiselect=True,
        width=500,
        height=600,
    )
    return chosen or []


def to_id_list(elements):
    ids = List[ElementId]()
    for element in elements:
        ids.Add(element.Id)
    return ids


def is_hidden(element, view):
    try:
        return element.IsHidden(view)
    except Exception:
        return False


def can_be_hidden(element, view):
    try:
        return element.CanBeHidden(view)
    except Exception:
        return False


def apply_to_view(view, elements, hide):
    """Hide/unhide in one view. Returns (changed, unchanged)."""
    if hide:
        targets = [e for e in elements
                   if not is_hidden(e, view) and can_be_hidden(e, view)]
    else:
        targets = [e for e in elements if is_hidden(e, view)]
    if targets:
        ids = to_id_list(targets)
        if hide:
            view.HideElements(ids)
        else:
            view.UnhideElements(ids)
    return len(targets), len(elements) - len(targets)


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

    mode = forms.CommandSwitchWindow.show(
        ["Hide", "Unhide"],
        message="{} element(s) selected. Hide or unhide them?".format(len(elements)),
    )
    if not mode:
        return
    hide = mode == "Hide"

    views = pick_views(doc, doc.ActiveView)
    if not views:
        return

    results = []
    errors = []
    transaction = Transaction(doc, "{} Elements in Views".format(mode))
    transaction.Start()
    try:
        for view in views:
            try:
                changed, unchanged = apply_to_view(view, elements, hide)
                results.append((view.Name, changed, unchanged))
            except Exception as error:
                errors.append(u"{}: {}".format(view.Name, error))
        transaction.Commit()
    except Exception as error:
        if transaction.HasStarted() and not transaction.HasEnded():
            transaction.RollBack()
        forms.alert(u"Could not {} the elements:\n\n{}".format(mode.lower(), error),
                    title=TITLE, warn_icon=True)
        return

    try:
        uidoc.RefreshActiveView()
    except Exception:
        pass

    verb = "hidden" if hide else "unhidden"
    skip_reason = ("already hidden / cannot be hidden" if hide
                   else "were not hidden")
    lines = [u"{} element(s) {} in {} view(s):".format(len(elements), verb, len(views))]
    for name, changed, unchanged in results:
        line = u"  {}: {} {}".format(name, changed, verb)
        if unchanged:
            line += u" ({} {})".format(unchanged, skip_reason)
        lines.append(line)
    if errors:
        lines.append(u"{} view(s) failed:".format(len(errors)))
        lines.extend(u"  " + text for text in errors[:8])
    forms.alert(u"\n".join(lines), title=TITLE)


if __name__ == "__main__":
    main()
