# -*- coding: utf-8 -*-
__title__   = "Elegant  Grids"
__doc__     = """Version = 1.0
Date    = 22.04.2026
________________________________________________________________

Shows all grid bubbles in the active view and adjusts
grid extend lines so bubbles sit at a 25 mm offset
from the crop region boundary.

________________________________________________________________
Author: Mina Nabil"""

# ╦╔╦╗╔═╗╔═╗╦═╗╔╦╗╔═╗
# ║║║║╠═╝║ ║╠╦╝ ║ ╚═╗
# ╩╩ ╩╩  ╚═╝╩╚═ ╩ ╚═╝
#==================================================
from Autodesk.Revit.DB import *

#.NET Imports
import clr
clr.AddReference('System')
from System.Collections.Generic import List


# ╦  ╦╔═╗╦═╗╦╔═╗╔╗ ╦  ╔═╗╔═╗
# ╚╗╔╝╠═╣╠╦╝║╠═╣╠╩╗║  ║╣ ╚═╗
#  ╚╝ ╩ ╩╩╚═╩╩ ╩╚═╝╩═╝╚═╝╚═╝
#==================================================
app    = __revit__.Application
uidoc  = __revit__.ActiveUIDocument
doc    = __revit__.ActiveUIDocument.Document #type:Document


# ╔╦╗╔═╗╦╔╗╔
# ║║║╠═╣║║║║
# ╩ ╩╩ ╩╩╝╚╝
#==================================================

import traceback
from pyrevit import forms

# Ask user for offset in millimetres
offset_input = forms.ask_for_string(
    prompt="Enter grid bubble offset from crop (in mm):",
    default="25",
    title="Elegant Grids"
)

if not offset_input:
    print("Cancelled by user.")
else:
    try:
        GRID_OFFSET = float(offset_input) / 304.8  # Convert mm to internal feet
    except ValueError:
        print("Error: Please enter a valid number.")
        GRID_OFFSET = None

    if GRID_OFFSET is not None and GRID_OFFSET < 0:
        print("Error: Offset must be a positive number.")
        GRID_OFFSET = None

    if GRID_OFFSET is not None:
        active_view = doc.ActiveView

        # Check that the view has a crop region
        if not active_view.CropBoxActive:
            print("Warning: Crop region is not active. Enabling it now.")

        # Collect all grids visible in the active view
        grids = FilteredElementCollector(doc, active_view.Id).OfClass(Grid).ToElements()

        if not grids:
            print("No grids found in the active view.")
        else:
            crop_box = active_view.CropBox
            crop_transform = crop_box.Transform
            
            # Convert crop box corners to world coordinates
            crop_corners_world = [
                crop_transform.OfPoint(XYZ(crop_box.Min.X, crop_box.Min.Y, crop_box.Min.Z)),
                crop_transform.OfPoint(XYZ(crop_box.Max.X, crop_box.Min.Y, crop_box.Min.Z)),
                crop_transform.OfPoint(XYZ(crop_box.Min.X, crop_box.Max.Y, crop_box.Min.Z)),
                crop_transform.OfPoint(XYZ(crop_box.Max.X, crop_box.Max.Y, crop_box.Min.Z)),
            ]
            
            t = Transaction(doc, "Elegant Grids - Align to Crop")
            t.Start()
            try:
                # Ensure crop is active
                active_view.CropBoxActive = True
                
                aligned_count = 0
                skipped_count = 0
                
                for grid in grids:
                    try:
                        # Show both bubble ends
                        grid.ShowBubbleInView(DatumEnds.End0, active_view)
                        grid.ShowBubbleInView(DatumEnds.End1, active_view)
                        
                        # Get the grid's 3D curve
                        grid_curve = grid.Curve
                        if grid_curve is None:
                            skipped_count += 1
                            continue
                        
                        # Get the grid's ACTUAL curve as it appears in this view
                        # This guarantees coincidence with the datum plane
                        curves = grid.GetCurvesInView(DatumExtentType.ViewSpecific, active_view)
                        if not curves or curves.Count == 0:
                            curves = grid.GetCurvesInView(DatumExtentType.Model, active_view)
                        
                        if not curves or curves.Count == 0:
                            skipped_count += 1
                            print("  Grid '{}': No curves found in view.".format(grid.Name))
                            continue
                        
                        orig_curve = curves[0]
                        p0 = orig_curve.GetEndPoint(0)
                        p1 = orig_curve.GetEndPoint(1)
                        direction = (p1 - p0).Normalize()
                        
                        # Project each crop corner onto the grid line direction
                        params = []
                        for corner in crop_corners_world:
                            vec = corner - p0
                            param = vec.DotProduct(direction)
                            params.append(param)
                        
                        min_param = min(params) - GRID_OFFSET
                        max_param = max(params) + GRID_OFFSET
                        
                        # Create new endpoints ON the existing grid line (guarantees coincidence)
                        new_start = p0 + direction * min_param
                        new_end   = p0 + direction * max_param
                        
                        new_line = Line.CreateBound(new_start, new_end)
                        
                        # Apply new curve as view-specific
                        grid.SetCurveInView(DatumExtentType.ViewSpecific, active_view, new_line)
                        
                        aligned_count += 1
                        print("  Grid '{}': Aligned with {}\" offset.".format(grid.Name, offset_input))
                    except Exception as e:
                        skipped_count += 1
                        print("  Grid '{}': Skipped. Reason: {}".format(grid.Name, e))
                
                t.Commit()
                print("\nDone! Aligned: {} | Skipped: {} | Total: {}".format(
                    aligned_count, skipped_count, len(grids)))
            except Exception as e:
                t.RollBack()
                print("Critical Error: {}".format(e))
                traceback.print_exc()
