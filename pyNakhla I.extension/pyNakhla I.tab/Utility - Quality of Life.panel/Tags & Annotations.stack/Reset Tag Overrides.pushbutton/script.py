# -*- coding: utf-8 -*-
__title__   = "Reset Tag\nOverrides"
__doc__     = """Version = 1.2
Date    = 05.10.2026
________________________________________________________________

Clears ALL graphic overrides (colour, line weight, pattern, etc.)
from every IndependentTag, SpotElevation, SpotCoordinate, TextNote,
and Dimension in the active view, restoring them to their default appearance.

Typical use: run this after "Tag Clash Detector" to remove the
RED / MAGENTA / BLUE highlights.

________________________________________________________________
Author: Mina Nabil"""

# ╦╔╦╗╔═╗╔═╗╦═╗╔╦╗╔═╗
# ║║║║╠═╝║ ║╠╦╝ ║ ╚═╗
# ╩╩ ╩╩  ╚═╝╩╚═ ╩ ╚═╝
#==================================================
from Autodesk.Revit.DB import (
    FilteredElementCollector,
    IndependentTag,
    SpotDimension,
    Dimension,
    TextNote,
    BuiltInCategory,
    Transaction,
    OverrideGraphicSettings,
)

# .NET Imports
import clr
clr.AddReference('System')
from System.Collections.Generic import List
from Autodesk.Revit.DB import ElementId

# pyRevit
from pyrevit import forms


# ╦  ╦╔═╗╦═╗╦╔═╗╔╗ ╦  ╔═╗╔═╗
# ╚╗╔╝╠═╣╠╦╝║╠═╣╠╩╗║  ║╣ ╚═╗
#  ╚╝ ╩ ╩╩╚═╩╩ ╩╚═╝╩═╝╚═╝╚═╝
#==================================================
app    = __revit__.Application
uidoc  = __revit__.ActiveUIDocument
doc    = __revit__.ActiveUIDocument.Document  # type: Document


# ╔╦╗╔═╗╦╔╗╔
# ║║║╠═╣║║║║
# ╩ ╩╩ ╩╩╝╚╝
#==================================================

def collect_spot_dimensions(view):
    """Collect all SpotDimension (Spot Elevation & Spot Coordinate) instances visible in *view*."""
    spots = (
        FilteredElementCollector(doc, view.Id)
        .OfClass(SpotDimension)
        .WhereElementIsNotElementType()
        .ToElements()
    )
    filtered_spots = []
    for s in spots:
        cat = s.Category
        if cat and (cat.Id == ElementId(BuiltInCategory.OST_SpotElevations) or cat.Id == ElementId(BuiltInCategory.OST_SpotCoordinates)):
            filtered_spots.append(s)
    return filtered_spots


def collect_dimensions(view):
    """Collect all Dimension instances visible in *view*, excluding SpotDimensions."""
    dims = (
        FilteredElementCollector(doc, view.Id)
        .OfClass(Dimension)
        .WhereElementIsNotElementType()
        .ToElements()
    )
    return [d for d in dims if not isinstance(d, SpotDimension)]


def main():
    active_view = doc.ActiveView

    # Collect all IndependentTags, SpotDimensions, TextNotes, and Dimensions visible in this view
    tags = (
        FilteredElementCollector(doc, active_view.Id)
        .OfClass(IndependentTag)
        .WhereElementIsNotElementType()
        .ToElements()
    )
    spots = collect_spot_dimensions(active_view)
    text_notes = (
        FilteredElementCollector(doc, active_view.Id)
        .OfClass(TextNote)
        .WhereElementIsNotElementType()
        .ToElements()
    )
    dims = collect_dimensions(active_view)

    all_elements = list(tags) + list(spots) + list(text_notes) + list(dims)

    if not all_elements:
        forms.alert("No Tags, Spot Dimensions, Text Notes, or Dimensions found in the active view.",
                     title="Reset Tag Overrides")
        return

    # A default (empty) OverrideGraphicSettings removes ALL overrides
    default_ogs = OverrideGraphicSettings()

    t = Transaction(doc, "Reset Tag Graphic Overrides")
    t.Start()
    try:
        for el in all_elements:
            active_view.SetElementOverrides(el.Id, default_ogs)
        t.Commit()
    except Exception as e:
        t.RollBack()
        forms.alert("Error resetting overrides:\n{}".format(e),
                     title="Reset Tag Overrides")
        return

    forms.alert(
        "Done! Overrides cleared on {} element(s) (tags, spots, text notes, and dimensions).".format(len(all_elements)),
        title="Reset Tag Overrides"
    )


if __name__ == '__main__':
    main()
