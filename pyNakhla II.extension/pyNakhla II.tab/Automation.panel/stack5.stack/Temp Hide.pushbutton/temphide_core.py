# -*- coding: utf-8 -*-
"""Revit logic for Temp Hide (no UI): list, show and re-hide the elements that are
temporarily hidden (HH / HI) in a view.

pyRevit / IronPython 2.7, Revit 2023-2027.
"""

# IMPORTS
import traceback

from Autodesk.Revit.DB import (
    BuiltInParameter, Element, ElementId, ElementType, FilteredElementCollector,
    SubTransaction, TemporaryViewMode, Transaction,
)
from System.Collections.Generic import List

# VARIABLES
TITLE = "Temp Hide"
MODE = TemporaryViewMode.TemporaryHideIsolate
BROWSER_VIEWS = ("ProjectBrowser", "SystemBrowser", "Internal", "Undefined")


# FUNCTIONS
def id_value(value):
    """Integer of an ElementId (64-bit .Value from 2024, .IntegerValue before)."""
    if hasattr(value, "Value"):
        return int(value.Value)
    return int(value.IntegerValue)


def element_name(element):
    try:
        return element.Name or u""
    except Exception:
        try:
            return Element.Name.GetValue(element) or u""
        except Exception:
            return u""


def roll_back(transaction):
    if transaction.HasStarted() and not transaction.HasEnded():
        transaction.RollBack()


def is_browser(view):
    """True for the Project / System Browser: not a view the user is looking at."""
    return view is not None and str(view.ViewType) in BROWSER_VIEWS


def check_view(doc, view):
    """Readable reason why the tool cannot work here, or None."""
    if doc is None or view is None:
        return u"No view is open."
    if doc.IsFamilyDocument:
        return u"Not available in the Family Editor."
    if doc.IsReadOnly:
        return u"The document is read-only."
    if view.IsTemplate:
        return u"View templates cannot hide elements."
    try:
        usable = view.CanUseTemporaryVisibilityModes()
    except Exception:
        usable = False
    if not usable:
        return u"This view has no temporary hide. Open a plan, section or 3D view."
    return None


def is_active(view):
    return view.IsTemporaryHideIsolateActive()


def hidden_ids(doc, view):
    """{id value: ElementId} of the temporarily hidden elements.

    Revit has no call for this. The temporary mode is switched off in a transaction
    that is always rolled back, only to collect everything the view would show.
    """
    if not is_active(view):
        return {}
    transaction = Transaction(doc, "Temp Hide - read view")
    transaction.Start()
    try:
        view.DisableTemporaryViewMode(MODE)
        doc.Regenerate()
        candidates = list(FilteredElementCollector(doc, view.Id)
                          .WhereElementIsNotElementType().ToElementIds())
    finally:
        roll_back(transaction)

    result = {}
    for element_id in candidates:
        if view.IsElementVisibleInTemporaryViewMode(MODE, element_id):
            continue
        element = doc.GetElement(element_id)
        if element is None or element.Category is None or not element.CanBeHidden(view):
            continue
        result[id_value(element_id)] = element_id
    return result


def describe(doc, element_id, type_labels):
    """(category, label) for a list row. type_labels caches the names of types."""
    element = doc.GetElement(element_id)
    category = element.Category.Name if element.Category is not None else u"(no category)"
    type_id = element.GetTypeId()
    label = u""
    if type_id is not None and type_id != ElementId.InvalidElementId:
        key = id_value(type_id)
        if key not in type_labels:
            type_labels[key] = _type_label(doc.GetElement(type_id))
        label = type_labels[key]
    return category, label or element_name(element) or category


def _type_label(element_type):
    if not isinstance(element_type, ElementType):
        return u""
    name = element_name(element_type)
    if not name:
        parameter = element_type.get_Parameter(BuiltInParameter.SYMBOL_NAME_PARAM)
        name = (parameter.AsString() if parameter is not None else u"") or u""
    family = element_type.FamilyName or u""
    if family and family != name:
        return u"{} : {}".format(family, name)
    return name


def to_id_list(element_ids):
    ids = List[ElementId]()
    for element_id in element_ids:
        ids.Add(element_id)
    return ids


def _hide_one_by_one(doc, view, element_ids):
    """Fallback when Revit refuses the whole set. Returns the ids it could not hide."""
    failed = []
    for element_id in element_ids:
        sub = SubTransaction(doc)
        sub.Start()
        try:
            view.HideElementsTemporary(to_id_list([element_id]))
            sub.Commit()
        except Exception as error:
            roll_back(sub)
            failed.append(element_id)
            print(u"{}: element {} could not be hidden: {}".format(
                TITLE, id_value(element_id), error))
    return failed


def apply_changes(doc, view, show_ids, hide_ids):
    """Show and hide in one Undo step. Returns the ids Revit refused to hide.

    Elements hidden since the caller's last read stay hidden. Any other error rolls
    back and is raised, leaving the view as it was.
    """
    target = hidden_ids(doc, view)
    for element_id in show_ids:
        target.pop(id_value(element_id), None)
    failed = []
    for element_id in hide_ids:
        element = doc.GetElement(element_id)
        if element is None:
            continue
        if element.CanBeHidden(view):
            target[id_value(element_id)] = element_id
        else:
            failed.append(element_id)

    transaction = Transaction(doc, "Temp Hide - apply")
    transaction.Start()
    try:
        if is_active(view):
            view.DisableTemporaryViewMode(MODE)
        if target:
            try:
                view.HideElementsTemporary(to_id_list(target.values()))
            except Exception:
                print(u"{}: hiding one by one because:\n{}".format(TITLE, traceback.format_exc()))
                failed += _hide_one_by_one(doc, view, target.values())
        transaction.Commit()
    finally:
        roll_back(transaction)
    return failed


def show_all(doc, view):
    """Same as Reset Temporary Hide/Isolate (HR)."""
    if not is_active(view):
        return
    transaction = Transaction(doc, "Temp Hide - show all")
    transaction.Start()
    try:
        view.DisableTemporaryViewMode(MODE)
        transaction.Commit()
    finally:
        roll_back(transaction)


class Row(object):
    """One listed element. visible = now in Revit, wanted = its checkbox."""

    def __init__(self, element_id, category, label):
        self.key = id_value(element_id)
        self.element_id = element_id
        self.category = category
        self.label = label
        self.visible = False
        self.wanted = False
        self.search = u"{} {} {}".format(category, label, self.key).lower()

    @property
    def pending(self):
        return self.visible != self.wanted


def merge_rows(doc, rows, hidden):
    """Bring {key: Row} up to date with hidden_ids(). Ticks not applied yet are kept."""
    for key in list(rows):
        row = rows[key]
        if doc.GetElement(row.element_id) is None:
            del rows[key]
            continue
        was_pending = row.pending
        row.visible = key not in hidden
        if not was_pending:
            row.wanted = row.visible
    type_labels = {}
    for key, element_id in hidden.items():
        if key not in rows:
            category, label = describe(doc, element_id, type_labels)
            rows[key] = Row(element_id, category, label)
    return rows
