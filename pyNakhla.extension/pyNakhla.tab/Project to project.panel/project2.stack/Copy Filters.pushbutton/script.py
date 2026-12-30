# -*- coding: utf-8 -*-
__title__ = "Copy Filters\nfrom Project"
__doc__ = """Version = 1.0
Date    = 08.09.2026
________________________________________________________________

Description:

Copies selected view filters (rule-based and selection filters)
from another open Revit project into the active project.

________________________________________________________________
How-To:

1. Open both the source project and the target project in Revit.
2. Make the TARGET project the active document.
3. Click this button.
4. Select the SOURCE project.
5. Select the filters you want to copy.
6. If any selected filters already exist in the target project,
   choose how to handle conflicts (Overwrite, Skip, or Duplicate).
7. Done!

________________________________________________________________
Author: Mina Nabil Nakhla"""

# ╦╔╦╗╔═╗╔═╗╦═╗╔╦╗╔═╗
# ║║║║╠═╝║ ║╠╦╝ ║ ╚═╗
# ╩╩ ╩╩  ╚═╝╩╚═ ╩ ╚═╝
#==================================================
import sys
import traceback

import clr
clr.AddReference('System')
from System.Collections.Generic import List

from Autodesk.Revit.DB import (
    FilteredElementCollector, ParameterFilterElement, SelectionFilterElement,
    FilterElement, ElementTransformUtils, CopyPasteOptions, Transform,
    Transaction, TransactionGroup, ElementId, IDuplicateTypeNamesHandler,
    DuplicateTypeAction
)

from pyrevit import forms


# ╦  ╦╔═╗╦═╗╦╔═╗╔╗ ╦  ╔═╗╔═╗
# ╚╗╔╝╠═╣╠╦╝║╠═╣╠╩╗║  ║╣ ╚═╗
#  ╚╝ ╩ ╩╩╚═╩╩ ╩╚═╝╩═╝╚═╝╚═╝
#==================================================
app   = __revit__.Application
uidoc = __revit__.ActiveUIDocument
doc   = __revit__.ActiveUIDocument.Document  # type: Document


# ══════════════════════════════════════════════════
#  DUPLICATE TYPE HANDLER
# ══════════════════════════════════════════════════
def get_id_value(element_id):
    """Integer of an ElementId: .Value (Revit 2024+) or .IntegerValue (removed in Revit 2026)."""
    if hasattr(element_id, "Value"):
        return int(element_id.Value)
    return int(element_id.IntegerValue)


class IgnoreDuplicateTypeNames(IDuplicateTypeNamesHandler):
    def OnDuplicateTypeNamesFound(self, args):
        return DuplicateTypeAction.UseDestinationTypes


# ══════════════════════════════════════════════════
#  GUARDS: must be project document
# ══════════════════════════════════════════════════
if doc.IsFamilyDocument:
    forms.alert(
        "This tool must be run from a project document, not a family.",
        title="Copy Filters",
        warn_icon=True
    )
    sys.exit()


# ══════════════════════════════════════════════════
#  MAIN WORKFLOW
# ══════════════════════════════════════════════════

# 1. Find other open project documents
try:
    all_docs = list(app.Documents)
except Exception as e:
    forms.alert("Could not read open documents.\nReason: {}".format(e),
                title="Copy Filters", warn_icon=True)
    sys.exit()

source_candidates = [
    d for d in all_docs
    if not d.IsFamilyDocument
    and not d.IsLinked
    and d.Title != doc.Title
]

if not source_candidates:
    forms.alert(
        "No other open Revit projects found.\n\n"
        "Please open the source project in Revit first, then run this tool.",
        title="Copy Filters",
        warn_icon=True
    )
    sys.exit()

# 2. Select source document
doc_options = {d.Title: d for d in source_candidates}
selected_title = forms.SelectFromList.show(
    sorted(doc_options.keys()),
    title="Select Source Project",
    multiselect=False,
    button_name="Select"
)

if not selected_title:
    print("Operation cancelled by user.")
    sys.exit()

src_doc = doc_options[selected_title]

# 3. Collect filters from source document
try:
    src_filters = (
        FilteredElementCollector(src_doc)
        .OfClass(FilterElement)
        .ToElements()
    )
except Exception as e:
    forms.alert("Could not read filters from '{}'.\nReason: {}".format(selected_title, e),
                title="Copy Filters", warn_icon=True)
    sys.exit()

if not src_filters:
    forms.alert("No view filters found in source project '{}'.".format(selected_title),
                title="Copy Filters", warn_icon=True)
    sys.exit()

# 4. Map existing target filters to detect conflicts
target_filters = (
    FilteredElementCollector(doc)
    .OfClass(FilterElement)
    .ToElements()
)
target_filters_map = {f.Name.lower(): f for f in target_filters}

# Build display choices
filter_map = {}
for f in src_filters:
    fname = f.Name
    exists = fname.lower() in target_filters_map

    if isinstance(f, ParameterFilterElement):
        try:
            cats = f.GetCategories()
            cat_count = cats.Count if cats else 0
            type_tag = "[Rule-Based | {} cat(s)]".format(cat_count)
        except Exception:
            type_tag = "[Rule-Based]"
    elif isinstance(f, SelectionFilterElement):
        try:
            elem_ids = f.GetElementIds()
            elem_count = elem_ids.Count if elem_ids else 0
            type_tag = "[Selection | {} elem(s)]".format(elem_count)
        except Exception:
            type_tag = "[Selection]"
    else:
        type_tag = "[Filter]"

    status_tag = " [Exists in Target]" if exists else ""
    display_str = "{} {}{}".format(type_tag, fname, status_tag)

    if display_str in filter_map:
        display_str = "{} {} (Id: {}){}".format(
            type_tag, fname, get_id_value(f.Id), status_tag
        )

    filter_map[display_str] = f

# 5. Let user select filters to copy
selected_displays = forms.SelectFromList.show(
    sorted(filter_map.keys()),
    title="Select Filters from '{}'".format(src_doc.Title),
    multiselect=True,
    button_name="Copy Selected Filters"
)

if not selected_displays:
    print("Operation cancelled by user.")
    sys.exit()

selected_filters = [filter_map[d] for d in selected_displays]

# 6. Conflict handling
conflicts = [f for f in selected_filters if f.Name.lower() in target_filters_map]
conflict_action = "Overwrite Existing"

if conflicts:
    conflict_action = forms.CommandSwitchWindow.show(
        ["Overwrite Existing", "Skip Existing", "Duplicate (Keep Both)"],
        message="{} of the selected filter(s) already exist in the target project.\nHow would you like to handle existing filters?".format(len(conflicts))
    )
    if not conflict_action:
        print("Operation cancelled by user.")
        sys.exit()

# 7. Execute copy
copy_options = CopyPasteOptions()
copy_options.SetDuplicateTypeNamesHandler(IgnoreDuplicateTypeNames())

tg = TransactionGroup(doc, "Copy Filters from Project")
tg.Start()

copied_count = 0
overwritten_count = 0
skipped_count = 0
failed_count = 0

print("=" * 65)
print("Copy Filters from: {}".format(src_doc.Title))
print("Conflict Action  : {}".format(conflict_action if conflicts else "None (No conflicts)"))
print("=" * 65)

for src_filter in selected_filters:
    fname = src_filter.Name
    existing_filter = target_filters_map.get(fname.lower())

    if existing_filter is not None and conflict_action == "Skip Existing":
        print("- Filter '{}': already exists in target — Skipped.".format(fname))
        skipped_count += 1
        continue

    t = Transaction(doc, "Copy filter: {}".format(fname))
    t.Start()
    try:
        ids_to_copy = List[ElementId]()
        ids_to_copy.Add(src_filter.Id)

        new_ids = ElementTransformUtils.CopyElements(
            src_doc,
            ids_to_copy,
            doc,
            Transform.Identity,
            copy_options
        )

        if not new_ids or new_ids.Count == 0:
            raise Exception("CopyElements returned no elements.")

        new_filter_id = list(new_ids)[0]
        new_filter = doc.GetElement(new_filter_id)

        if existing_filter is not None and conflict_action == "Overwrite Existing":
            overwritten = False
            if isinstance(existing_filter, ParameterFilterElement) and isinstance(new_filter, ParameterFilterElement):
                try:
                    existing_filter.SetCategories(new_filter.GetCategories())
                    elem_filter = new_filter.GetElementFilter()
                    if elem_filter is not None:
                        existing_filter.SetElementFilter(elem_filter)
                    doc.Delete(new_filter.Id)
                    overwritten = True
                except Exception as ex:
                    print("  Note: In-place update failed ({}), replacing element...".format(ex))

            if not overwritten:
                # Fallback: delete old filter and rename new filter to exact name
                doc.Delete(existing_filter.Id)
                try:
                    new_filter.Name = fname
                except Exception:
                    pass

            target_filters_map[fname.lower()] = existing_filter if overwritten else new_filter
            print("✓ Overwrote filter '{}' (in-place update).".format(fname))
            overwritten_count += 1

        elif existing_filter is not None and conflict_action == "Duplicate (Keep Both)":
            print("✓ Copied filter '{}' as duplicate ('{}').".format(fname, new_filter.Name))
            target_filters_map[new_filter.Name.lower()] = new_filter
            copied_count += 1

        else:
            if new_filter.Name != fname:
                try:
                    new_filter.Name = fname
                except Exception:
                    pass
            target_filters_map[fname.lower()] = new_filter
            print("✓ Copied filter '{}'.".format(fname))
            copied_count += 1

        t.Commit()

    except Exception as err:
        try:
            if t.HasStarted() and not t.HasEnded():
                t.RollBack()
        except Exception:
            pass
        failed_count += 1
        print("✗ Failed to copy filter '{}'. Reason: {}".format(fname, err))

if copied_count > 0 or overwritten_count > 0:
    tg.Assimilate()
else:
    tg.RollBack()

print("=" * 65)
print("Finished: {} copied, {} overwritten, {} skipped, {} failed.".format(
    copied_count, overwritten_count, skipped_count, failed_count
))
print("=" * 65)
