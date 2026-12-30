# -*- coding: utf-8 -*-
"""Copy Visibility/Graphics settings from one view to the views you choose.

pyRevit / IronPython 2.7 & CPython 3, Revit 2023-2027.
"""

__title__ = "Copy\nView V/G"
__author__ = "Mina Nabil Nakhla"
__doc__ = """Copy Visibility/Graphics from the ACTIVE view to other views.

1. Open the view to copy from (it is the source).
2. Tick what to copy: categories, filters, worksets,
   Revit links, view display.
3. Tick the target views and/or view templates.

Target views that use a view template can have the template
removed, or be skipped. One Undo reverts everything.
"""

from Autodesk.Revit.DB import FilteredElementCollector, Transaction, View
from pyrevit import forms

import copyvg_core as core

TITLE = core.TITLE

# View types that have a Visibility/Graphics dialog.
ALLOWED_VIEW_TYPES = set([
    "FloorPlan", "CeilingPlan", "EngineeringPlan", "AreaPlan",
    "Elevation", "Section", "Detail", "ThreeD", "DraftingView", "Legend",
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
    "DraftingView": "Drafting",
    "Legend": "Legend",
}

PART_LABELS = [
    (core.PART_CATEGORIES, "Categories - Model / Annotation / Analytical / Imported (visibility + overrides)", True),
    (core.PART_FILTERS, "Filters (visibility, overrides, enabled, order)", True),
    (core.PART_FILTERS_REPLACE, "    ...and REMOVE target filters that are not in the source", False),
    (core.PART_WORKSETS, "Worksets visibility", True),
    (core.PART_LINKS, "Revit Links (display settings, visibility, halftone)", True),
    (core.PART_DISPLAY, "View display - Detail Level, Visual Style, Discipline, Parts", False),
]

PART_NAMES = {
    core.PART_CATEGORIES: "categories",
    core.PART_FILTERS: "filters",
    core.PART_WORKSETS: "worksets",
    core.PART_LINKS: "links",
    core.PART_DISPLAY: "display",
}


def view_label(view):
    label = VIEW_TYPE_LABELS.get(str(view.ViewType), str(view.ViewType))
    if view.IsTemplate:
        return u"[Template] {}: {}".format(label, view.Name)
    return u"{}: {}".format(label, view.Name)


class ViewItem(forms.TemplateListItem):
    @property
    def name(self):
        return view_label(self.item)


class PartItem(forms.TemplateListItem):
    @property
    def name(self):
        return self.item[1]


def candidate_views(doc):
    views = []
    for view in FilteredElementCollector(doc).OfClass(View):
        try:
            if str(view.ViewType) not in ALLOWED_VIEW_TYPES:
                continue
            if not view.AreGraphicsOverridesAllowed():
                continue
        except Exception:
            continue
        views.append(view)
    # Views first, then templates; each sorted by type then name.
    views.sort(key=lambda v: (v.IsTemplate,
                              VIEW_TYPE_LABELS.get(str(v.ViewType), ""), v.Name))
    return views


def is_valid_source(view):
    try:
        return (view is not None
                and str(view.ViewType) in ALLOWED_VIEW_TYPES
                and view.AreGraphicsOverridesAllowed())
    except Exception:
        return False


def pick_parts(doc):
    items = []
    for key, label, checked in PART_LABELS:
        if key == core.PART_WORKSETS and not doc.IsWorkshared:
            continue
        items.append(PartItem((key, label), checked=checked))
    chosen = forms.SelectFromList.show(
        items,
        title=TITLE + " - 1/2 what to copy",
        button_name="Next",
        multiselect=True,
        width=600,
        height=360,
    )
    return set(item[0] for item in (chosen or []))


def pick_targets(views, source):
    source_key = core.id_key(source.Id)
    items = [ViewItem(v) for v in views if core.id_key(v.Id) != source_key]
    chosen = forms.SelectFromList.show(
        items,
        title=TITLE + u" - 2/2 copy from '{}' to...".format(source.Name),
        button_name="Copy",
        multiselect=True,
        width=550,
        height=600,
    )
    return chosen or []


def resolve_templates(targets):
    """Ask what to do with target views that use a view template.
    Returns (targets, remove_template) or (None, None) on cancel."""
    with_template = [v for v in targets if core.has_template(v)]
    if not with_template:
        return targets, False
    choice = forms.CommandSwitchWindow.show(
        ["Remove their template", "Skip those views", "Try anyway"],
        message=(u"{} of the target views use a view template, which locks "
                 u"their V/G settings.".format(len(with_template))),
    )
    if not choice:
        return None, None
    if choice == "Skip those views":
        return [v for v in targets if not core.has_template(v)], False
    return targets, choice == "Remove their template"


def summary(source, reports, errors, removed):
    lines = [u"Copied from '{}' to {} view(s):".format(source.Name, len(reports))]
    for report in reports:
        parts = []
        for key in (core.PART_DISPLAY, core.PART_CATEGORIES, core.PART_FILTERS,
                    core.PART_WORKSETS, core.PART_LINKS):
            ok = report.counts.get(key, 0)
            bad = report.failed.get(key, 0)
            if ok or bad:
                text = u"{} {}".format(PART_NAMES[key], ok)
                if bad:
                    text += u" ({} failed)".format(bad)
                parts.append(text)
        line = u"  {}: {}".format(report.name, u", ".join(parts) or u"already matching")
        if report.notes:
            line += u" - " + u"; ".join(report.notes)
        lines.append(line)
    if removed:
        lines.append(u"View template removed from {} view(s).".format(removed))
    if any(r.failed for r in reports):
        lines.append(u"Failed settings are usually locked by a view template.")
    if errors:
        lines.append(u"{} view(s) failed:".format(len(errors)))
        lines.extend(u"  " + text for text in errors[:8])
    return u"\n".join(lines)


def main():
    uidoc = __revit__.ActiveUIDocument
    if uidoc is None:
        return
    doc = uidoc.Document
    if doc.IsReadOnly:
        forms.alert("The document is read-only.", title=TITLE)
        return

    source = doc.ActiveView
    if not is_valid_source(source):
        forms.alert("Open the view to copy from (plan, section, elevation, 3D, "
                    "drafting or legend) and run the tool again.", title=TITLE)
        return

    views = candidate_views(doc)
    if len(views) < 2:
        forms.alert("There are not enough views to copy between.", title=TITLE)
        return

    parts = pick_parts(doc)
    parts = set(p for p in parts
                if p != core.PART_FILTERS_REPLACE or core.PART_FILTERS in parts)
    if not parts:
        return
    targets = pick_targets(views, source)
    if not targets:
        return
    targets, remove_template = resolve_templates(targets)
    if not targets:
        return

    data = core.SourceData(doc)
    reports = []
    errors = []
    removed = 0
    transaction = Transaction(doc, TITLE)
    transaction.Start()
    try:
        for target in targets:
            try:
                if remove_template and core.has_template(target):
                    core.remove_template(target)
                    removed += 1
                reports.append(core.copy_to_view(source, target, parts, data))
            except Exception as error:
                errors.append(u"{}: {}".format(target.Name, error))
        transaction.Commit()
    except Exception as error:
        if transaction.HasStarted() and not transaction.HasEnded():
            transaction.RollBack()
        forms.alert(u"Could not copy the view graphics:\n\n{}".format(error),
                    title=TITLE, warn_icon=True)
        return

    try:
        uidoc.RefreshActiveView()
    except Exception:
        pass
    forms.alert(summary(source, reports, errors, removed), title=TITLE)


if __name__ == "__main__":
    main()
