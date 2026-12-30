#! python3
# -*- coding: utf-8 -*-
"""Export the load schedules to Excel in the company format (display only: no formulas).
No button on the ribbon (.nobutton): the Load Schedule Manager starts it when its window
closes with '6. Export Excel' ticked. Uses the data saved by the Manager's Calculate step.

Windowless: no dialogs. The workbook is saved to the export folder of the Manager's
Settings tab (empty = the Revit model's folder, else Documents); messages go to the
pyRevit output panel."""
__title__ = "Load Schedule\nExport"
__author__ = "Mina Nabil Nakhla"

# CPython engine (needed for openpyxl).
import datetime
import json
import os

import ls_settings as S
import ls_xl_writer as W

LIB = os.path.dirname(os.path.abspath(S.__file__))


def say(msg):
    print(msg)


def target_folder(doc, st):
    for d in (st.get("export_folder") or "",
              os.path.dirname(doc.PathName or ""),
              os.path.join(os.path.expanduser("~"), "Documents"),
              os.path.expanduser("~")):
        if d and os.path.isdir(d):
            return d
    return os.getcwd()


def main():
    doc = __revit__.ActiveUIDocument.Document  # noqa: F821 (pyRevit global)
    snap = S.snapshot_path(doc.Title)
    if not os.path.exists(snap):
        say("Export Excel: no calculated data for this model yet. "
            "Tick '4. Calculate' in the Load Schedule Manager and run it first.")
        return

    age = datetime.datetime.now() - datetime.datetime.fromtimestamp(os.path.getmtime(snap))
    if doc.IsModified and age.total_seconds() > 60:
        say("Note: the model has changed since the last Calculate (%d min ago); "
            "exporting the last calculated values." % (age.total_seconds() // 60))

    with open(snap) as f:
        data = json.load(f)
    st = S.load()
    kinds = set(k for k, v in st["templates"].items() if v)
    template = st.get("excel_template") or os.path.join(LIB, "LoadSchedule_Template.xlsx")
    if not os.path.exists(template):
        say("Export Excel: template not found: %s" % template)
        return

    folder = target_folder(doc, st)
    base = "%s - Load Schedule %s" % (doc.Title, datetime.date.today().strftime("%Y-%m-%d"))
    xl_map = os.path.join(LIB, "ls_xl_map.json")
    target = os.path.join(folder, base + ".xlsx")
    try:
        made = W.write_workbook(template, xl_map, data, target, kinds)
    except (IOError, OSError):
        # today's file is open in Excel: save next to it with the time added
        target = os.path.join(folder, "%s %s.xlsx" % (base, datetime.datetime.now().strftime("%H%M%S")))
        try:
            made = W.write_workbook(template, xl_map, data, target, kinds)
        except (IOError, OSError) as ex:
            say("Export Excel: could not write to %s (%s)" % (folder, ex))
            return

    say("Exported %d board sheet(s) + VOLTAGE DROP:" % len(made))
    say(", ".join(made))
    say("Saved: %s" % target)


main()
