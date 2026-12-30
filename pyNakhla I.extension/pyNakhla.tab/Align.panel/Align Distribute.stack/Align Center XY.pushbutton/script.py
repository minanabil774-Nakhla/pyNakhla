# -*- coding: utf-8 -*-
__title__ = "Align\nCenter XY"
__doc__ = """Version = 1.0
Date    = 08.12.2026
________________________________________________________________

Description:

Aligns the centers of all selected elements with the center of a selected reference element along both the X and Y axes (Z is not changed).
________________________________________________________________
How-To:

1. Select the elements you want to align.
2. Click this button.
3. Click on a reference model element in the active view.
4. Done!

________________________________________________________________
Author: Mina Nabil Nakhla"""

from Autodesk.Revit.DB import *
from Autodesk.Revit.UI.Selection import ObjectType
import sys
from pyrevit import forms

# Get document and uidoc
app   = __revit__.Application
uidoc = __revit__.ActiveUIDocument
doc   = __revit__.ActiveUIDocument.Document

# Check if family document
if doc.IsFamilyDocument:
    forms.alert("This tool must be run from a project document, not a family.", title="Align Center XY", warn_icon=True)
    sys.exit()

# Get element center function
def get_element_center(element):
    """Retrieves the physical center coordinate of a Revit element."""
    try:
        loc = element.Location
        if loc is not None:
            if hasattr(loc, "Point") and loc.Point is not None:
                return loc.Point
            elif hasattr(loc, "Curve") and loc.Curve is not None:
                return loc.Curve.Evaluate(0.5, True)
        # Fallback to BoundingBox centroid
        bbox = element.get_BoundingBox(None)
        if bbox is not None:
            mid_x = (bbox.Min.X + bbox.Max.X) / 2.0
            mid_y = (bbox.Min.Y + bbox.Max.Y) / 2.0
            mid_z = (bbox.Min.Z + bbox.Max.Z) / 2.0
            return XYZ(mid_x, mid_y, mid_z)
    except Exception:
        pass
    return None

# MAIN LOGIC
selected_ids_collection = uidoc.Selection.GetElementIds()
if selected_ids_collection.Count == 0:
    forms.alert("Please select elements to align before running this tool.", title="Selection Required")
    sys.exit()

selected_ids = list(selected_ids_collection)

# Prompt user to select reference element
try:
    ref_obj = uidoc.Selection.PickObject(ObjectType.Element, "Select the reference element to align to")
    ref_id = ref_obj.ElementId
except Exception:
    # User cancelled (e.g. press ESC)
    sys.exit()

ref_el = doc.GetElement(ref_id)
ref_center = get_element_center(ref_el)
if not ref_center:
    forms.alert("Selected reference element does not have a valid location.", title="Error")
    sys.exit()

target_x = ref_center.X
target_y = ref_center.Y

# Exclude reference element from elements to be moved
ids_to_move = [eid for eid in selected_ids if eid != ref_id]

if not ids_to_move:
    forms.toast("No other elements to align.", title="Align Center XY", appid="pyNakhla")
    sys.exit()

t = Transaction(doc, "Align Center XY")
t.Start()

moved_count = 0
skipped_pinned = 0
failed_count = 0

for eid in ids_to_move:
    el = doc.GetElement(eid)
    if not el:
        continue
    if el.Pinned:
        skipped_pinned += 1
        continue
    
    center = get_element_center(el)
    if not center:
        failed_count += 1
        continue
        
    try:
        # Move on X and Y axes, keep Z
        shift_vector = XYZ(target_x - center.X, target_y - center.Y, 0)
        if shift_vector.IsZeroLength():
            moved_count += 1
            continue
        ElementTransformUtils.MoveElement(doc, eid, shift_vector)
        moved_count += 1
    except Exception:
        failed_count += 1

t.Commit()

# Show result toast notification
msg = "Aligned {} element(s)".format(moved_count)
if skipped_pinned > 0:
    msg += " | Skipped Pinned: {}".format(skipped_pinned)
if failed_count > 0:
    msg += " | Failed: {}".format(failed_count)

forms.toast(msg, title="Align Center XY", appid="pyNakhla")

