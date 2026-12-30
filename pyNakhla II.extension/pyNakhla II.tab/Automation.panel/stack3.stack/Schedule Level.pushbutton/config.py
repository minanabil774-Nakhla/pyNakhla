# -*- coding: utf-8 -*-
"""Shift-click settings for Schedule Level: choose levels to skip.

Skipped levels are never assigned; an element that sits on or above a
skipped level goes to the nearest non-skipped level below it instead.
The choice is saved by level name in the pyRevit config, so it applies
to every project that has levels with those names.

pyRevit / IronPython 2.7 & CPython 3, Revit 2023-2027.
"""

from pyrevit import forms

import schedlevel_core as core

TITLE = core.TITLE + " - levels to skip"


class LevelItem(forms.TemplateListItem):
    """Shows the level name with its elevation, sorted bottom-up."""

    @property
    def name(self):
        level = self.item
        return u"{}    ({:+,.0f} mm)".format(level.Name, level.Elevation * core.FT_TO_MM)


def main():
    uidoc = __revit__.ActiveUIDocument
    if uidoc is None:
        forms.alert("Open a project first.", title=TITLE)
        return
    doc = uidoc.Document

    levels = core.all_levels(doc)
    if not levels:
        forms.alert("This model has no levels.", title=TITLE)
        return

    saved = core.load_skipped()
    items = [LevelItem(level, checked=level.Name in saved) for level in levels]

    chosen = forms.SelectFromList.show(
        items,
        title=TITLE,
        button_name="Save",
        multiselect=True,
        width=450,
        height=550,
    )

    if chosen is None:
        # Cancelled, or Save with nothing ticked
        if saved and forms.alert(
                u"No levels ticked.\n\nClear the skip list?\nCurrently skipped:\n  "
                + u"\n  ".join(sorted(saved)),
                title=TITLE, yes=True, no=True):
            core.save_skipped([])
            forms.alert("Skip list cleared - all levels will be used.", title=TITLE)
        return

    names = set(level.Name for level in chosen)
    # keep names saved from other projects that this model does not have
    here = set(level.Name for level in levels)
    names |= set(n for n in saved if n not in here)
    core.save_skipped(names)

    if len(chosen) == len(levels):
        forms.alert("All levels in this model are skipped - the button will "
                    "change nothing here.", title=TITLE, warn_icon=True)
    else:
        forms.alert(u"Saved. Skipped levels:\n  " + u"\n  ".join(
            sorted(level.Name for level in chosen)), title=TITLE)


if __name__ == "__main__":
    main()
