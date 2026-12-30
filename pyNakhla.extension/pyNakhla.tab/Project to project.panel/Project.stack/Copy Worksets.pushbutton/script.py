# -*- coding: utf-8 -*-
__title__ = "Copy Worksets\nfrom Project"
__doc__ = """Version = 1.0
Date    = 01.06.2026
________________________________________________________________

Description:

Copies selected user worksets from another open Revit project into
the active project.

________________________________________________________________
How-To:

1. Open both the source project and the target project in Revit.
2. Make the TARGET project the active document (which must be workshared).
3. Click this button.
4. Select the SOURCE project.
5. Select the worksets you want to copy.
6. Done!

________________________________________________________________
Author: Mina Nabil Nakhla"""

# ╦╔╦╗╔═╗╔═╗╦═╗╔╦╗╔═╗
# ║║║║╠═╝║ ║╠╦╝ ║ ╚═╗
# ╩╩ ╩╩  ╚═╝╩╚═ ╩ ╚═╝
#==================================================
from Autodesk.Revit.DB import (
    FilteredWorksetCollector, WorksetKind, Workset, Transaction
)

import sys
from pyrevit import forms

# ╦  ╦╔═╗╦═╗╦╔═╗╔╗ ╦  ╔═╗╔═╗
# ╚╗╔╝╠═╣╠╦╝║╠═╣╠╩╗║  ║╣ ╚═╗
#  ╚╝ ╩ ╩╩╚═╩╩ ╩╚═╝╩═╝╚═╝╚═╝
#==================================================
app   = __revit__.Application
uidoc = __revit__.ActiveUIDocument
doc   = __revit__.ActiveUIDocument.Document  # type: Document

# ══════════════════════════════════════════════════
#  GUARDS: must be project, and workshared
# ══════════════════════════════════════════════════
if doc.IsFamilyDocument:
    forms.alert(
        "This tool must be run from a project document, not a family.",
        title="Copy Worksets",
        warn_icon=True
    )
    sys.exit()

if not doc.IsWorkshared:
    forms.alert(
        "The active project is not workshared.\n"
        "Please enable worksharing in the active project first.",
        title="Copy Worksets",
        warn_icon=True
    )
    sys.exit()

# ══════════════════════════════════════════════════
#  MAIN LOGIC
# ══════════════════════════════════════════════════

# 1. Find other open project documents
try:
    all_docs = list(app.Documents)
except Exception as e:
    forms.alert("Could not read open documents.\nReason: {}".format(e),
                title="Copy Worksets", warn_icon=True)
    sys.exit()

source_candidates = [d for d in all_docs
                     if not d.IsFamilyDocument
                     and not d.IsLinked
                     and d.PathName != doc.PathName]

if not source_candidates:
    forms.alert(
        "No other open Revit projects found.\n\n"
        "Please open the source project in Revit first, then run this tool.",
        title="Copy Worksets",
        warn_icon=True
    )
else:
    # 2. Let user pick the source document
    doc_options = {d.Title: d for d in source_candidates}
    selected_title = forms.SelectFromList.show(
        sorted(doc_options.keys()),
        title="Select Source Project",
        multiselect=False,
        button_name="Select"
    )

    if not selected_title:
        print("Cancelled by user.")
    else:
        src_doc = doc_options[selected_title]

        # 3. Check if source is workshared
        if not src_doc.IsWorkshared:
            forms.alert(
                "The selected source project '{}' is not workshared.\n"
                "Only workshared projects contain copyable worksets.".format(src_doc.Title),
                title="Copy Worksets",
                warn_icon=True
            )
            sys.exit()

        # 4. Collect user worksets from source
        try:
            src_worksets = FilteredWorksetCollector(src_doc).OfKind(WorksetKind.UserWorkset)
        except Exception as e:
            forms.alert("Could not read worksets from '{}'.\nReason: {}".format(selected_title, e),
                        title="Copy Worksets", warn_icon=True)
            sys.exit()

        workset_map = {w.Name: w for w in src_worksets}
        
        if not workset_map:
            forms.alert("No user-created worksets found in '{}'.".format(selected_title),
                        title="Copy Worksets", warn_icon=True)
        else:
            # 5. Let user select worksets to copy
            selected_names = forms.SelectFromList.show(
                sorted(workset_map.keys()),
                title="Select Worksets from '{}'".format(src_doc.Title),
                multiselect=True,
                button_name="Copy Selected Worksets"
            )

            if not selected_names:
                print("Cancelled by user.")
            else:
                # Get target workset names to prevent duplication
                target_workset_names = {w.Name.lower() for w in FilteredWorksetCollector(doc).OfKind(WorksetKind.UserWorkset)}

                copied_count = 0
                skipped_count = 0

                # 6. Transaction to create selected worksets
                t = Transaction(doc, "Copy Worksets")
                t.Start()

                for ws_name in selected_names:
                    if ws_name.lower() in target_workset_names:
                        print("Workset '{}' already exists in the target project. Skipped.".format(ws_name))
                        skipped_count += 1
                        continue
                    try:
                        Workset.Create(doc, ws_name)
                        print("✓ Created Workset '{}'.".format(ws_name))
                        copied_count += 1
                    except Exception as ex:
                        print("Warning: Failed to create Workset '{}'. Reason: {}".format(ws_name, ex))

                t.Commit()

                print("\nFinished! {} workset(s) copied, {} skipped.".format(copied_count, skipped_count))
