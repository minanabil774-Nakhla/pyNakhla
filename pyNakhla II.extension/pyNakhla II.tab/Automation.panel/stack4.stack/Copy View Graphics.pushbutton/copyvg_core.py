# -*- coding: utf-8 -*-
"""Core logic for the Copy View Graphics button.

Copies Visibility/Graphics settings from one source view (or view template)
to target views: categories, filters, worksets, Revit links and the view
display settings (detail level, visual style, discipline, parts).

pyRevit / IronPython 2.7 & CPython 3, Revit 2023-2027.
"""

from Autodesk.Revit.DB import (
    ElementId, FilteredElementCollector, FilteredWorksetCollector,
    RevitLinkInstance, RevitLinkType, WorksetKind,
)
from System.Collections.Generic import List

TITLE = "Copy View Graphics"

# Keys of the parts that can be copied.
PART_CATEGORIES = "categories"
PART_FILTERS = "filters"
PART_FILTERS_REPLACE = "filters_replace"
PART_WORKSETS = "worksets"
PART_LINKS = "links"
PART_DISPLAY = "display"

# "Show ... categories in this view" check boxes on each V/G tab.
CATEGORY_TAB_SWITCHES = [
    "AreModelCategoriesHidden",
    "AreAnnotationCategoriesHidden",
    "AreAnalyticalModelCategoriesHidden",
    "AreImportCategoriesHidden",
    "ArePointCloudsHidden",
]

DISPLAY_PROPERTIES = ["DetailLevel", "DisplayStyle", "Discipline", "PartsVisibility"]


class ViewReport(object):
    """What happened in one target view."""

    def __init__(self, name):
        self.name = name
        self.counts = {}        # part -> number of settings written
        self.failed = {}        # part -> number of settings that could not be written
        self.notes = []

    def ok(self, part, count=1):
        self.counts[part] = self.counts.get(part, 0) + count

    def fail(self, part, count=1):
        self.failed[part] = self.failed.get(part, 0) + count


# --------------------------------------------------------------------------
# Collected once per run
# --------------------------------------------------------------------------

def all_categories(doc):
    """Every category and subcategory in the document."""
    result = []
    for category in doc.Settings.Categories:
        result.append(category)
        try:
            for sub in category.SubCategories:
                result.append(sub)
        except Exception:
            pass
    return result


def user_worksets(doc):
    if not doc.IsWorkshared:
        return []
    return list(FilteredWorksetCollector(doc).OfKind(WorksetKind.UserWorkset))


def link_elements(doc):
    """(link types, link instances) in the host document."""
    types = list(FilteredElementCollector(doc).OfClass(RevitLinkType))
    instances = list(FilteredElementCollector(doc).OfClass(RevitLinkInstance))
    return types, instances


class SourceData(object):
    """Everything read from the document once, reused for every target."""

    def __init__(self, doc):
        self.categories = all_categories(doc)
        self.worksets = user_worksets(doc)
        self.link_types, self.link_instances = link_elements(doc)


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

def ordered_filters(view):
    try:
        return list(view.GetOrderedFilters())
    except Exception:
        return list(view.GetFilters())


def id_key(element_id):
    """Integer value of an ElementId (Value in 2024+, IntegerValue before)."""
    try:
        return element_id.Value
    except AttributeError:
        return element_id.IntegerValue


# --------------------------------------------------------------------------
# Copy parts
# --------------------------------------------------------------------------

def copy_categories(source, target, data, report):
    for name in CATEGORY_TAB_SWITCHES:
        try:
            value = getattr(source, name)
            if getattr(target, name) != value:
                setattr(target, name, value)
                report.ok(PART_CATEGORIES)
        except Exception:
            pass   # property missing in this Revit version or not valid for the view

    for category in data.categories:
        cid = category.Id
        # Visibility check box
        try:
            if source.CanCategoryBeHidden(cid) and target.CanCategoryBeHidden(cid):
                hidden = source.GetCategoryHidden(cid)
                if target.GetCategoryHidden(cid) != hidden:
                    target.SetCategoryHidden(cid, hidden)
                    report.ok(PART_CATEGORIES)
        except Exception:
            report.fail(PART_CATEGORIES)
        # Projection / cut / halftone / transparency / detail level overrides
        try:
            if source.IsCategoryOverridable(cid) and target.IsCategoryOverridable(cid):
                target.SetCategoryOverrides(cid, source.GetCategoryOverrides(cid))
                report.ok(PART_CATEGORIES)
        except Exception:
            report.fail(PART_CATEGORIES)


def copy_filters(source, target, replace, report):
    src_filters = ordered_filters(source)
    src_keys = set(id_key(f) for f in src_filters)

    if replace:
        # Remove every filter, then add the source ones back in the source order,
        # so the target ends up exactly like the source (same priority order).
        for fid in ordered_filters(target):
            try:
                target.RemoveFilter(fid)
            except Exception:
                report.fail(PART_FILTERS)

    for fid in src_filters:
        try:
            if not target.IsFilterApplied(fid):
                target.AddFilter(fid)
            target.SetFilterOverrides(fid, source.GetFilterOverrides(fid))
            target.SetFilterVisibility(fid, source.GetFilterVisibility(fid))
            try:
                target.SetIsFilterEnabled(fid, source.GetIsFilterEnabled(fid))
            except AttributeError:
                pass   # "Enable Filter" column does not exist before Revit 2021
            report.ok(PART_FILTERS)
        except Exception:
            report.fail(PART_FILTERS)

    if not replace:
        extra = [f for f in ordered_filters(target)
                 if id_key(f) not in src_keys]
        if extra:
            report.notes.append(u"{} filter(s) not in the source were kept".format(len(extra)))


def copy_worksets(source, target, data, report):
    for workset in data.worksets:
        wid = workset.Id
        try:
            visibility = source.GetWorksetVisibility(wid)
            if target.GetWorksetVisibility(wid) != visibility:
                target.SetWorksetVisibility(wid, visibility)
                report.ok(PART_WORKSETS)
        except Exception:
            report.fail(PART_WORKSETS)


def copy_links(source, target, data, report):
    # Revit Links tab display settings (By Host View / By Linked View / Custom).
    # The API for it only exists from Revit 2024.
    if hasattr(source, "GetLinkOverrides"):
        for link in list(data.link_types) + list(data.link_instances):
            try:
                settings = source.GetLinkOverrides(link.Id)
                if settings is None:
                    try:
                        target.RemoveLinkOverrides(link.Id)
                    except Exception:
                        pass
                else:
                    target.SetLinkOverrides(link.Id, settings)
                report.ok(PART_LINKS)
            except Exception:
                pass   # not every link accepts overrides at both type and instance level
    else:
        report.notes.append(u"link display settings need Revit 2024+")

    # Link instance visibility (check box) and halftone / element overrides.
    to_hide = List[ElementId]()
    to_show = List[ElementId]()
    for instance in data.link_instances:
        try:
            hidden_src = instance.IsHidden(source)
            hidden_dst = instance.IsHidden(target)
            if hidden_src and not hidden_dst and instance.CanBeHidden(target):
                to_hide.Add(instance.Id)
            elif hidden_dst and not hidden_src:
                to_show.Add(instance.Id)
        except Exception:
            report.fail(PART_LINKS)
        try:
            target.SetElementOverrides(instance.Id, source.GetElementOverrides(instance.Id))
        except Exception:
            pass
    try:
        if to_hide.Count:
            target.HideElements(to_hide)
            report.ok(PART_LINKS, to_hide.Count)
        if to_show.Count:
            target.UnhideElements(to_show)
            report.ok(PART_LINKS, to_show.Count)
    except Exception:
        report.fail(PART_LINKS)


def copy_display(source, target, report):
    for name in DISPLAY_PROPERTIES:
        try:
            value = getattr(source, name)
            if getattr(target, name) != value:
                setattr(target, name, value)
                report.ok(PART_DISPLAY)
        except Exception:
            report.fail(PART_DISPLAY)


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------

def copy_to_view(source, target, parts, data):
    """Copy the chosen parts from source to target. Returns a ViewReport."""
    report = ViewReport(target.Name)
    if PART_DISPLAY in parts:
        copy_display(source, target, report)
    if PART_CATEGORIES in parts:
        copy_categories(source, target, data, report)
    if PART_FILTERS in parts:
        copy_filters(source, target, PART_FILTERS_REPLACE in parts, report)
    if PART_WORKSETS in parts:
        copy_worksets(source, target, data, report)
    if PART_LINKS in parts:
        copy_links(source, target, data, report)
    return report


def remove_template(view):
    view.ViewTemplateId = ElementId.InvalidElementId


def has_template(view):
    try:
        return (not view.IsTemplate) and id_key(view.ViewTemplateId) != -1
    except Exception:
        return False
