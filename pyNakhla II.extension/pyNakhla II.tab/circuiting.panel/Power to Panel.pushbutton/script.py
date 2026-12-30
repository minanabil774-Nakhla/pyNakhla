# -*- coding: utf-8 -*-
"""Power to Panel - connect the selected elements to their closest, or a chosen, panel.

pyRevit / IronPython 2.7, Revit 2023+. Shift-Click: choose panels to hide (config.py).
"""

__title__ = "Power to\nPanel"
__author__ = "Mina Nabil Nakhla"
__doc__ = """Version: 1.0
Date: 23.12.2026

Connect fixtures and equipment to electrical panels.
Suggests the closest suitable panel (same level first) for each selected
element and shows a table to check and edit before anything changes.

Workflow:
1. Select fixtures or equipment (or click first, then pick).
2. Check the New panel of each row; edit rows or use the buttons:
   all to one panel, group, split, remove from circuit, disconnect.
3. Apply. One Ctrl+Z undoes the whole run.

Shift-Click: choose panels to hide from the lists and suggestions.

Author: Mina Nabil Nakhla"""

# IMPORTS
import traceback

from Autodesk.Revit.DB import ElementId
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.UI.Selection import ISelectionFilter, ObjectType
from System import Int64
from pyrevit import forms, script

import power_plan as plan
import combo_search
import hide_panels
import power_core as core
import power_window
for _module in (plan, combo_search, hide_panels, core, power_window):   # a cached engine keeps old modules
    reload(_module)

# VARIABLES
TITLE = core.TITLE


# FUNCTIONS
class PowerFilter(ISelectionFilter):
    def AllowElement(self, element):
        try:
            return bool(core.power_connectors(element))
        except Exception:
            return False            # an unreadable element is simply not selectable

    def AllowReference(self, reference, point):
        return False


def get_ids(uidoc):
    """Current selection, else ask. OperationCanceledException when the user presses Esc."""
    ids = list(uidoc.Selection.GetElementIds())
    if ids:
        return ids
    with forms.WarningBar(title="Pick fixtures or equipment to power, then click Finish"):
        picked = uidoc.Selection.PickObjects(ObjectType.Element, PowerFilter(),
                                             "Pick fixtures or equipment to power")
    return [reference.ElementId for reference in picked]


def to_id(key):
    try:
        return ElementId(Int64(key))
    except Exception:
        return ElementId(int(key))  # Revit 2023: 32-bit ids only


def report(results, skipped):
    """Every step and every element left out, with clickable ids."""
    output = script.get_output()
    output.set_title(TITLE)
    failed = [result for result in results if not result.ok]
    output.print_md("## {}: {} done, {} failed, {} skipped".format(
        TITLE, len(results) - len(failed), len(failed), len(skipped)))
    table = []
    for result in failed + [r for r in results if r.ok]:
        links = u" ".join(output.linkify(to_id(row.key)) for row in result.op.rows)
        text = result.message
        if result.warnings:
            text += u" - Revit: " + u"; ".join(sorted(set(result.warnings)))
        table.append([u"Done" if result.ok else u"FAILED", links, text])
    table.extend([u"Skipped", output.linkify(to_id(key)), reason] for key, reason in skipped)
    if table:
        output.print_table(table, columns=["Result", "Elements", "Details"])
    if failed:
        output.print_md("Failed steps changed nothing: those elements are as they were before.")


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

    model = core.Model(doc)
    if not model.panels:
        text = "No electrical panel with a distribution system was found in this model."
        if model.no_system:
            text += ("\n\n{} board(s) have no Distribution System set. Set it in their "
                     "properties, then try again.").format(model.no_system)
        forms.alert(text, title=TITLE)
        return

    ids = get_ids(uidoc)
    settings, problem = core.load_settings()
    hidden = core.get_hidden(settings, doc)
    rows, skipped = core.read_rows(doc, model, ids, hidden)
    if not rows:
        forms.alert("None of the {} selected element(s) has a power connector.".format(len(ids)),
                    title=TITLE)
        return

    info = [u"{} element(s)".format(len(rows))]
    if skipped:
        info.append(u"{} skipped (listed after Apply)".format(len(skipped)))
    if model.no_system:
        info.append(u"{} board(s) without a distribution system not listed".format(model.no_system))
    if problem:
        info.append(problem)

    def save_hidden(uids):
        core.set_hidden(settings, doc, uids)
        return core.save_settings(settings)

    window = power_window.PowerWindow(rows, model.panels, settings, hidden,
                                      u"  |  ".join(info), save_hidden)
    window.ShowDialog()
    problem = core.save_settings(settings)
    if problem:
        print(problem)
    if window.approved is None:
        return

    results = core.Writer(doc, window.approved.ops).run()
    failed = sum(1 for result in results if not result.ok)
    done = len(results) - failed
    try:
        report(results, skipped)
    except Exception:               # the circuits are already saved: only the list is missing
        print("The changes were made, but the report failed:\n" + traceback.format_exc())
    message = "{} change(s) made".format(done)
    if failed:
        message += ", {} failed - see the report".format(failed)
    forms.toast(message, title=TITLE, appid="pyNakhla")


if __name__ == "__main__":
    try:
        main()
    except OperationCanceledException:
        pass                        # Esc while picking: nothing to do
    except Exception:
        detail = traceback.format_exc()
        print(detail)
        forms.alert("Power to Panel failed. Nothing from this run was kept.",
                    title=TITLE, expanded=detail[-3000:], warn_icon=True)
