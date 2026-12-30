# -*- coding: utf-8 -*-
from __future__ import print_function, division

__title__ = "Copy with Sheet + Shifting"
__doc__ = """Version = 2.1 (Revit 2023, 2024, 2025 & 2026 Compatible)
Date = 09.08.2026
________________________________________________________________

Duplicates the active view with detailing, along with
all its dependent views and their crop regions.
Also duplicates the sheets where these views are placed
and puts the new views on the new sheets at the same positions.
Allows creating multiple copies at once.

________________________________________________________________
Author: Mina Nabil Nakhla
Updates: Full compatibility with Revit 2023, 2024, 2025 & 2026
(64-bit ElementIds, Python 3 / IronPython support, robust transaction safety)"""

# ╦╔╦╗╔═╗╔═╗╦═╗╔╦╗╔═╗
# ║║║║╠═╝║ ║╠╦╝ ║ ╚═╗
# ╩╩ ╩╩ ╚═╝╩╚═ ╩ ╚═╝
#==================================================
from Autodesk.Revit.DB import *

#.NET Imports
import clr
clr.AddReference('System')
from System.Collections.Generic import List


# ╦ ╦╔═╗╦═╗╦╔═╗╔╗ ╦ ╔═╗╔═╗
# ╚╗╔╝╠═╣╠╦╝║╠═╣╠╩╗║ ║╣ ╚═╗
# ╚╝ ╩ ╩╩╚═╩╩ ╩╚═╝╩═╝╚═╝╚═╝
#==================================================
app = __revit__.Application
uidoc = __revit__.ActiveUIDocument
doc = __revit__.ActiveUIDocument.Document #type:Document


# ╔╦╗╔═╗╦╔╗╔
# ║║║╠═╣║║║║
# ╩ ╩╩ ╩╩╝╚╝
#==================================================

import traceback
from pyrevit import forms


def get_id_value(elem_or_id):
    """Return integer / int64 value of an ElementId or Element across Revit 2020-2026+."""
    if elem_or_id is None:
        return None
    if hasattr(elem_or_id, "Id"):
        elem_or_id = elem_or_id.Id
    if hasattr(elem_or_id, "Value"):
        return elem_or_id.Value
    if hasattr(elem_or_id, "IntegerValue"):
        return elem_or_id.IntegerValue
    try:
        return int(elem_or_id)
    except Exception:
        return elem_or_id


def same_id(id1, id2):
    """Compare two ElementIds or elements across Revit 2020-2026+."""
    if id1 is None and id2 is None:
        return True
    if id1 is None or id2 is None:
        return False
    return get_id_value(id1) == get_id_value(id2)


def get_viewport_info(doc, view_id):
    """Find the viewport and sheet for a given view ID.
    Returns (viewport, sheet) or (None, None)."""
    all_viewports = FilteredElementCollector(doc).OfClass(Viewport).ToElements()
    for vp in all_viewports:
        if same_id(vp.ViewId, view_id):
            sheet = doc.GetElement(vp.SheetId)
            return vp, sheet
    return None, None


def get_titleblock_type_id(doc, sheet):
    """Get the title block type ID from a sheet."""
    collector = FilteredElementCollector(doc, sheet.Id)
    tb = collector.OfCategory(BuiltInCategory.OST_TitleBlocks).OfClass(FamilyInstance).FirstElement()
    if tb:
        return tb.GetTypeId()
    return ElementId.InvalidElementId


def align_grids_to_crop(doc, view, offset):
    """Align grid extents to crop boundary + offset in a view."""
    try:
        if not view.CropBoxActive:
            return
        
        crop_box = view.CropBox
        crop_transform = crop_box.Transform
        
        crop_corners_world = [
            crop_transform.OfPoint(XYZ(crop_box.Min.X, crop_box.Min.Y, crop_box.Min.Z)),
            crop_transform.OfPoint(XYZ(crop_box.Max.X, crop_box.Min.Y, crop_box.Min.Z)),
            crop_transform.OfPoint(XYZ(crop_box.Min.X, crop_box.Max.Y, crop_box.Min.Z)),
            crop_transform.OfPoint(XYZ(crop_box.Max.X, crop_box.Max.Y, crop_box.Min.Z)),
        ]
        
        grids = FilteredElementCollector(doc, view.Id).OfClass(Grid).ToElements()
        
        for grid in grids:
            try:
                try:
                    grid.ShowBubbleInView(DatumEnds.End0, view)
                    grid.ShowBubbleInView(DatumEnds.End1, view)
                except Exception:
                    pass
                
                curves = grid.GetCurvesInView(DatumExtentType.ViewSpecific, view)
                if not curves or len(curves) == 0:
                    curves = grid.GetCurvesInView(DatumExtentType.Model, view)
                
                if not curves or len(curves) == 0:
                    continue
                
                orig_curve = curves[0]
                if not isinstance(orig_curve, Line):
                    continue
                    
                p0 = orig_curve.GetEndPoint(0)
                p1 = orig_curve.GetEndPoint(1)
                if p0.DistanceTo(p1) < 1e-4:
                    continue
                direction = (p1 - p0).Normalize()
                
                inv_transform = crop_transform.Inverse
                local_p0 = inv_transform.OfPoint(p0)
                local_dir = inv_transform.OfVector(direction)
                
                local_corners = [
                    XYZ(crop_box.Min.X, crop_box.Min.Y, 0),
                    XYZ(crop_box.Max.X, crop_box.Min.Y, 0),
                    XYZ(crop_box.Min.X, crop_box.Max.Y, 0),
                    XYZ(crop_box.Max.X, crop_box.Max.Y, 0)
                ]
                
                all_pos = True
                all_neg = True
                for corner in local_corners:
                    cross = local_dir.X * (corner.Y - local_p0.Y) - local_dir.Y * (corner.X - local_p0.X)
                    if cross > 1e-6:
                        all_neg = False
                    if cross < -1e-6:
                        all_pos = False
                
                if all_pos or all_neg:
                    continue
                
                params = []
                for corner in crop_corners_world:
                    vec = corner - p0
                    param = vec.DotProduct(direction)
                    params.append(param)
                
                min_param = min(params) - offset
                max_param = max(params) + offset
                
                new_start = p0 + direction * min_param
                new_end = p0 + direction * max_param
                
                if new_start.DistanceTo(new_end) < 0.005:
                    continue
                
                model_curves = grid.GetCurvesInView(DatumExtentType.Model, view)
                if model_curves and len(model_curves) > 0:
                    m_curve = model_curves[0]
                    if isinstance(m_curve, Line):
                        m_p0 = m_curve.GetEndPoint(0)
                        m_p1 = m_curve.GetEndPoint(1)
                        if m_p0.DistanceTo(m_p1) > 1e-4:
                            m_dir = (m_p1 - m_p0).Normalize()
                            
                            t1 = (new_start - m_p0).DotProduct(m_dir)
                            t2 = (new_end - m_p0).DotProduct(m_dir)
                            
                            t_min_req = min(t1, t2)
                            t_max_req = max(t1, t2)
                            
                            m_t0 = 0.0
                            m_t1 = m_curve.Length
                            
                            extend_model = False
                            if t_min_req < m_t0:
                                m_t0 = t_min_req
                                extend_model = True
                            if t_max_req > m_t1:
                                m_t1 = t_max_req
                                extend_model = True
                                
                            if extend_model:
                                new_m_start = m_p0 + m_dir * m_t0
                                new_m_end = m_p0 + m_dir * m_t1
                                if new_m_start.DistanceTo(new_m_end) >= 0.005:
                                    new_m_line = Line.CreateBound(new_m_start, new_m_end)
                                    try:
                                        grid.SetCurveInView(DatumExtentType.Model, view, new_m_line)
                                    except Exception:
                                        pass
                
                new_line = Line.CreateBound(new_start, new_end)
                grid.SetCurveInView(DatumExtentType.ViewSpecific, view, new_line)
            except Exception:
                pass
    except Exception as e:
        print("Warning: Grid alignment failed for '{}'. Reason: {}".format(view.Name, e))


def expand_grids_in_view(doc, view, expansion):
    """Expand all grid extents in a view by the given expansion amount in both directions."""
    try:
        grids = FilteredElementCollector(doc, view.Id).OfClass(Grid).ToElements()
        for grid in grids:
            try:
                curves = grid.GetCurvesInView(DatumExtentType.ViewSpecific, view)
                if not curves or len(curves) == 0:
                    curves = grid.GetCurvesInView(DatumExtentType.Model, view)
                if not curves or len(curves) == 0:
                    continue
                
                orig_curve = curves[0]
                if not isinstance(orig_curve, Line):
                    continue
                
                p0 = orig_curve.GetEndPoint(0)
                p1 = orig_curve.GetEndPoint(1)
                if p0.DistanceTo(p1) < 1e-4:
                    continue
                direction = (p1 - p0).Normalize()
                
                # Extend both ends by the expansion amount
                new_start = p0 - direction * expansion
                new_end = p1 + direction * expansion
                
                if new_start.DistanceTo(new_end) < 0.005:
                    continue
                
                # Also extend the model curve if needed
                model_curves = grid.GetCurvesInView(DatumExtentType.Model, view)
                if model_curves and len(model_curves) > 0:
                    m_curve = model_curves[0]
                    if isinstance(m_curve, Line):
                        m_p0 = m_curve.GetEndPoint(0)
                        m_p1 = m_curve.GetEndPoint(1)
                        if m_p0.DistanceTo(m_p1) > 1e-4:
                            m_dir = (m_p1 - m_p0).Normalize()
                            
                            t1 = (new_start - m_p0).DotProduct(m_dir)
                            t2 = (new_end - m_p0).DotProduct(m_dir)
                            
                            t_min_req = min(t1, t2)
                            t_max_req = max(t1, t2)
                            
                            m_t0 = 0.0
                            m_t1 = m_curve.Length
                            
                            extend_model = False
                            if t_min_req < m_t0:
                                m_t0 = t_min_req
                                extend_model = True
                            if t_max_req > m_t1:
                                m_t1 = t_max_req
                                extend_model = True
                            
                            if extend_model:
                                new_m_start = m_p0 + m_dir * m_t0
                                new_m_end = m_p0 + m_dir * m_t1
                                if new_m_start.DistanceTo(new_m_end) >= 0.005:
                                    new_m_line = Line.CreateBound(new_m_start, new_m_end)
                                    try:
                                        grid.SetCurveInView(DatumExtentType.Model, view, new_m_line)
                                    except Exception:
                                        pass
                
                new_line = Line.CreateBound(new_start, new_end)
                grid.SetCurveInView(DatumExtentType.ViewSpecific, view, new_line)
            except Exception:
                pass
    except Exception as e:
        print("Warning: Grid expansion failed for '{}'. Reason: {}".format(view.Name, e))


active_view = doc.ActiveView

# Ensure we are working on a primary view, not a dependent view
if not same_id(active_view.GetPrimaryViewId(), ElementId.InvalidElementId):
    print("Error: Please run this tool on a Primary View, not a Dependent View.")
else:
    # Ask user how many copies
    num_copies = forms.ask_for_string(
        prompt="How many copies do you want to create?",
        default="1",
        title="Number of copies"
    )
    
    # Ask user for grid offset
    grid_offset_input = forms.ask_for_string(
        prompt="Grid bubble offset from crop (mm, 0 to skip):",
        default="25",
        title="dependent views - Grid Offset"
    )

    x_shift_str = forms.ask_for_string(
        prompt="Enter X shift (in mm):",
        default="0",
        title="views shifting"
    )

    y_shift_str = forms.ask_for_string(
        prompt="Enter Y shift (in mm):",
        default="0",
        title="views shifting"
    )

    if not num_copies or not grid_offset_input or not x_shift_str or not y_shift_str:
        print("Cancelled by user.")
    else:
        try:
            num_copies = int(num_copies)
            x_shift = float(x_shift_str) / 304.8  # mm to internal feet
            y_shift = float(y_shift_str) / 304.8
        except ValueError:
            print("Error: Please enter valid numbers.")
            num_copies = 0
        
        try:
            grid_offset = float(grid_offset_input) / 304.8 # mm to internal feet
        except ValueError:
            print("Error: Please enter a valid grid offset number.")
            grid_offset = 0
        
        if num_copies < 1:
            print("Error: Number of copies must be at least 1.")
        else:
            shift_vec_local = XYZ(x_shift, y_shift, 0)
            dependent_view_ids = active_view.GetDependentViewIds()
            
            # Collect all original view IDs (parent + dependents)
            all_orig_view_ids = [active_view.Id] + list(dependent_view_ids)
            
            # Find which sheets contain the original views
            sheet_data = {}
            all_viewports = FilteredElementCollector(doc).OfClass(Viewport).ToElements()
            
            # First pass: find sheets that contain our views
            for vp in all_viewports:
                if any(same_id(vp.ViewId, oid) for oid in all_orig_view_ids):
                    sid = vp.SheetId
                    sid_val = get_id_value(sid)
                    if sid_val not in sheet_data:
                        sheet = doc.GetElement(sid)
                        sheet_data[sid_val] = {
                            "sheet_id": sid,
                            "sheet": sheet,
                            "tb_type_id": get_titleblock_type_id(doc, sheet),
                            "our_viewports": [], # views we're replacing
                            "legend_viewports": [], # legends (reuse same view)
                            "other_viewports": [], # other views (duplicate with detailing)
                            "schedules": [] # schedule instances
                        }
            
            # Second pass: collect ALL viewports on those sheets
            for vp in all_viewports:
                sid = vp.SheetId
                sid_val = get_id_value(sid)
                if sid_val in sheet_data:
                    view = doc.GetElement(vp.ViewId)
                    if view is None:
                        continue
                    vp_data = {
                        "orig_view_id": vp.ViewId,
                        "orig_vp": vp,
                        "center": vp.GetBoxCenter(),
                        "vp_type_id": vp.GetTypeId()
                    }
                    
                    if any(same_id(vp.ViewId, oid) for oid in all_orig_view_ids):
                        sheet_data[sid_val]["our_viewports"].append(vp_data)
                    elif view.ViewType == ViewType.Legend:
                        sheet_data[sid_val]["legend_viewports"].append(vp_data)
                    else:
                        sheet_data[sid_val]["other_viewports"].append(vp_data)
            
            # Collect schedule instances on those sheets
            all_schedule_instances = FilteredElementCollector(doc).OfClass(ScheduleSheetInstance).ToElements()
            for ssi in all_schedule_instances:
                owner_id_val = get_id_value(ssi.OwnerViewId)
                if owner_id_val in sheet_data:
                    sheet_data[owner_id_val]["schedules"].append({
                        "schedule_id": ssi.ScheduleId,
                        "point": ssi.Point
                    })
            
            if sheet_data:
                print("Found {} sheet(s) containing the original views.".format(len(sheet_data)))
            else:
                print("Note: No sheets found for the original views. Only views will be duplicated.")
            
            # Wrap everything in a TransactionGroup for a clean Undo in Revit
            tg = TransactionGroup(doc, "Copy with Sheets + Shifting")
            tg.Start()

            # Expand grids in the active view before starting copies
            # so they are long enough for shifted crop regions
            if grid_offset > 0:
                t_expand = Transaction(doc, "Expand grids in active view")
                t_expand.Start()
                try:
                    expand_grids_in_view(doc, active_view, grid_offset * 12)
                    for dep_id in dependent_view_ids:
                        dep_view = doc.GetElement(dep_id)
                        if dep_view is not None:
                            expand_grids_in_view(doc, dep_view, grid_offset * 12)
                    doc.Regenerate()
                    t_expand.Commit()
                    print("Grids expanded in active view and dependents before copying.")
                except Exception as e:
                    if t_expand.HasStarted() and not t_expand.HasEnded():
                        t_expand.RollBack()
                    print("Warning: Could not expand grids. Reason: {}".format(e))

            t = None
            try:
                sheet_num_param_id = ElementId(BuiltInParameter.SHEET_NUMBER)
                sheet_name_param_id = ElementId(BuiltInParameter.SHEET_NAME)
                titleblock_cat_id = ElementId(BuiltInCategory.OST_TitleBlocks)

                for copy_num in range(1, num_copies + 1):
                    suffix = " - Copy {}".format(copy_num)
                    print("\n--- Creating copy {}/{} ---".format(copy_num, num_copies))
                    
                    # Individual transaction per copy loop
                    t = Transaction(doc, "Duplicate View copy {}".format(copy_num))
                    t.Start()

                    # Map: original view ID (value) -> new view ID (ElementId)
                    view_id_map = {}
                    
                    # 1. Duplicate primary view with detailing
                    new_parent_id = active_view.Duplicate(ViewDuplicateOption.WithDetailing)
                    new_parent_view = doc.GetElement(new_parent_id)
                    view_id_map[get_id_value(active_view.Id)] = new_parent_id
                    
                    try:
                        new_parent_view.Name = active_view.Name + suffix
                    except Exception as e:
                        print("Warning: Could not rename primary view. Reason: {}".format(e))
                        
                    # Shift the parent view's crop region
                    try:
                        scope_box_param = new_parent_view.get_Parameter(BuiltInParameter.VIEWER_VOLUME_OF_INTEREST_CROP)
                        if scope_box_param and not same_id(scope_box_param.AsElementId(), ElementId.InvalidElementId):
                            scope_box_param.Set(ElementId.InvalidElementId)
                            
                        new_parent_view.CropBoxActive = active_view.CropBoxActive
                        new_parent_view.CropBoxVisible = active_view.CropBoxVisible
                        
                        # Force Revit to register the active crop box before modifying it
                        doc.Regenerate()

                        p_orig_bbox = active_view.CropBox
                        p_new_bbox = BoundingBoxXYZ()
                        p_new_bbox.Transform = p_orig_bbox.Transform
                        p_new_bbox.Min = p_orig_bbox.Min + shift_vec_local
                        p_new_bbox.Max = p_orig_bbox.Max + shift_vec_local
                        new_parent_view.CropBox = p_new_bbox
                        
                        p_orig_mgr = active_view.GetCropRegionShapeManager()
                        p_new_mgr = new_parent_view.GetCropRegionShapeManager()
                        p_crop_shapes = p_orig_mgr.GetCropShape()
                        
                        if p_crop_shapes and len(p_crop_shapes) > 0:
                            p_shift_world = p_orig_bbox.Transform.OfVector(shift_vec_local)
                            p_trans = Transform.CreateTranslation(p_shift_world)
                            for loop in p_crop_shapes:
                                shifted_loop = CurveLoop.CreateViaTransform(loop, p_trans)
                                if p_new_mgr.IsCropRegionShapeValid(shifted_loop):
                                    p_new_mgr.SetCropShape(shifted_loop)
                                    break
                    except Exception as e:
                        print("Warning: Failed to shift parent view crop. Reason: {}".format(e))

                    # 2. Recreate dependent views
                    for dep_id in dependent_view_ids:
                        orig_dep = doc.GetElement(dep_id)
                        if orig_dep is None:
                            continue
                        
                        new_dep_id = new_parent_view.Duplicate(ViewDuplicateOption.AsDependent)
                        new_dep = doc.GetElement(new_dep_id)
                        view_id_map[get_id_value(dep_id)] = new_dep_id
                        
                        try:
                            new_dep.Name = orig_dep.Name + suffix
                        except Exception as e:
                            print("Warning: Could not rename dependent view '{}'. Reason: {}".format(orig_dep.Name, e))
                            
                        # 3. Apply shifted crop region
                        try:
                            scope_box_param = new_dep.get_Parameter(BuiltInParameter.VIEWER_VOLUME_OF_INTEREST_CROP)
                            if scope_box_param and not same_id(scope_box_param.AsElementId(), ElementId.InvalidElementId):
                                scope_box_param.Set(ElementId.InvalidElementId)
                                
                            new_dep.CropBoxActive = True
                            new_dep.CropBoxVisible = orig_dep.CropBoxVisible
                            
                            # Force Revit to register the active crop box
                            doc.Regenerate()

                            orig_bbox = orig_dep.CropBox
                            new_bbox = BoundingBoxXYZ()
                            new_bbox.Transform = orig_bbox.Transform
                            new_bbox.Min = orig_bbox.Min + shift_vec_local
                            new_bbox.Max = orig_bbox.Max + shift_vec_local
                            new_dep.CropBox = new_bbox
                            
                            orig_mgr = orig_dep.GetCropRegionShapeManager()
                            new_mgr = new_dep.GetCropRegionShapeManager()
                            
                            crop_shapes = orig_mgr.GetCropShape()
                            if crop_shapes and len(crop_shapes) > 0:
                                shift_vec_world = orig_bbox.Transform.OfVector(shift_vec_local)
                                trans = Transform.CreateTranslation(shift_vec_world)
                                
                                for loop in crop_shapes:
                                    shifted_loop = CurveLoop.CreateViaTransform(loop, trans)
                                    if new_mgr.IsCropRegionShapeValid(shifted_loop):
                                        new_mgr.SetCropShape(shifted_loop)
                                        print(" '{}': Custom crop shape shifted and applied.".format(orig_dep.Name))
                                        break
                            else:
                                print(" '{}': CropBox shifted and applied.".format(orig_dep.Name))
                        except Exception as e:
                            print("Warning: Failed to shift crop for '{}'. Reason: {}".format(orig_dep.Name, e))
                        
                        # 3b. Align grids in the new dependent view
                        doc.Regenerate()
                        if grid_offset > 0:
                            align_grids_to_crop(doc, new_dep, grid_offset)
                            print(" '{}': Grids aligned ({}\" offset).".format(new_dep.Name, grid_offset_input))
                    
                    # 4. Duplicate sheets with ALL content
                    for sid_val, data in sheet_data.items():
                        orig_sheet = data["sheet"]
                        tb_type_id = data["tb_type_id"]
                        
                        try:
                            new_sheet = ViewSheet.Create(doc, tb_type_id)
                            
                            try:
                                new_sheet.SheetNumber = orig_sheet.SheetNumber + suffix
                            except Exception:
                                new_sheet.SheetNumber = orig_sheet.SheetNumber + "-C{}".format(copy_num)
                            
                            try:
                                new_sheet.Name = orig_sheet.Name + suffix
                            except Exception as e:
                                print("Warning: Could not rename sheet. Reason: {}".format(e))
                            
                            for param in orig_sheet.Parameters:
                                if param.IsReadOnly:
                                    continue
                                if same_id(param.Id, sheet_num_param_id) or same_id(param.Id, sheet_name_param_id):
                                    continue
                                try:
                                    new_param = new_sheet.get_Parameter(param.Definition)
                                    if new_param and not new_param.IsReadOnly:
                                        if param.StorageType == StorageType.String:
                                            val = param.AsString()
                                            if val:
                                                new_param.Set(val)
                                        elif param.StorageType == StorageType.Integer:
                                            new_param.Set(param.AsInteger())
                                        elif param.StorageType == StorageType.Double:
                                            new_param.Set(param.AsDouble())
                                        elif param.StorageType == StorageType.ElementId:
                                            new_param.Set(param.AsElementId())
                                except Exception:
                                    pass
                            
                            try:
                                sheet_elements = FilteredElementCollector(doc, orig_sheet.Id).ToElementIds()
                                ids_to_copy = []
                                for eid in sheet_elements:
                                    el = doc.GetElement(eid)
                                    if el is None:
                                        continue
                                    if isinstance(el, Viewport):
                                        continue
                                    if isinstance(el, ScheduleSheetInstance):
                                        continue
                                    if el.Category and same_id(el.Category.Id, titleblock_cat_id):
                                        continue
                                    ids_to_copy.append(eid)
                                
                                if ids_to_copy:
                                    ids_collection = List[ElementId](ids_to_copy)
                                    ElementTransformUtils.CopyElements(
                                        orig_sheet, 
                                        ids_collection, 
                                        new_sheet, 
                                        Transform.Identity, 
                                        CopyPasteOptions()
                                    )
                                    print(" {} annotation(s) copied from original sheet.".format(len(ids_to_copy)))
                            except Exception as e:
                                print(" Warning: Could not copy sheet annotations. Reason: {}".format(e))
                            
                            print(" Sheet '{}' created.".format(new_sheet.SheetNumber))
                            
                            for vp_info in data["our_viewports"]:
                                orig_view_id = vp_info["orig_view_id"]
                                center = vp_info["center"]
                                vp_type_id = vp_info["vp_type_id"]
                                orig_view_id_val = get_id_value(orig_view_id)
                                
                                if orig_view_id_val in view_id_map:
                                    new_view_id = view_id_map[orig_view_id_val]
                                    
                                    if Viewport.CanAddViewToSheet(doc, new_sheet.Id, new_view_id):
                                        new_vp = Viewport.Create(doc, new_sheet.Id, new_view_id, center)
                                        try:
                                            new_vp.ChangeTypeId(vp_type_id)
                                        except Exception:
                                            pass
                                        try:
                                            if "orig_vp" in vp_info and hasattr(vp_info["orig_vp"], "LabelOffset") and hasattr(new_vp, "LabelOffset"):
                                                new_vp.LabelOffset = vp_info["orig_vp"].LabelOffset
                                        except Exception:
                                            pass
                                        new_view = doc.GetElement(new_view_id)
                                        print(" View '{}' placed (replaced).".format(new_view.Name))
                                    else:
                                        print(" Warning: Cannot add view to sheet.")
                            
                            for vp_info in data["legend_viewports"]:
                                legend_id = vp_info["orig_view_id"]
                                center = vp_info["center"]
                                vp_type_id = vp_info["vp_type_id"]
                                
                                try:
                                    if Viewport.CanAddViewToSheet(doc, new_sheet.Id, legend_id):
                                        new_vp = Viewport.Create(doc, new_sheet.Id, legend_id, center)
                                        try:
                                            new_vp.ChangeTypeId(vp_type_id)
                                        except Exception:
                                            pass
                                        try:
                                            if "orig_vp" in vp_info and hasattr(vp_info["orig_vp"], "LabelOffset") and hasattr(new_vp, "LabelOffset"):
                                                new_vp.LabelOffset = vp_info["orig_vp"].LabelOffset
                                        except Exception:
                                            pass
                                        legend_view = doc.GetElement(legend_id)
                                        print(" Legend '{}' placed.".format(legend_view.Name))
                                except Exception as e:
                                    print(" Warning: Could not place legend. Reason: {}".format(e))
                            
                            for vp_info in data["other_viewports"]:
                                other_view_id = vp_info["orig_view_id"]
                                center = vp_info["center"]
                                vp_type_id = vp_info["vp_type_id"]
                                
                                try:
                                    other_view = doc.GetElement(other_view_id)
                                    dup_id = other_view.Duplicate(ViewDuplicateOption.WithDetailing)
                                    dup_view = doc.GetElement(dup_id)
                                    
                                    try:
                                        dup_view.Name = other_view.Name + suffix
                                    except Exception:
                                        pass
                                    
                                    if Viewport.CanAddViewToSheet(doc, new_sheet.Id, dup_id):
                                        new_vp = Viewport.Create(doc, new_sheet.Id, dup_id, center)
                                        try:
                                            new_vp.ChangeTypeId(vp_type_id)
                                        except Exception:
                                            pass
                                        try:
                                            if "orig_vp" in vp_info and hasattr(vp_info["orig_vp"], "LabelOffset") and hasattr(new_vp, "LabelOffset"):
                                                new_vp.LabelOffset = vp_info["orig_vp"].LabelOffset
                                        except Exception:
                                            pass
                                        print(" View '{}' duplicated & placed.".format(dup_view.Name))
                                except Exception as e:
                                    print(" Warning: Could not duplicate other view. Reason: {}".format(e))
                            
                            for sched_info in data["schedules"]:
                                try:
                                    ScheduleSheetInstance.Create(doc, new_sheet.Id, sched_info["schedule_id"], sched_info["point"])
                                    sched = doc.GetElement(sched_info["schedule_id"])
                                    print(" Schedule '{}' placed.".format(sched.Name))
                                except Exception as e:
                                    print(" Warning: Could not place schedule. Reason: {}".format(e))
                                    
                        except Exception as e:
                            print("Warning: Failed to duplicate sheet '{}'. Reason: {}".format(orig_sheet.SheetNumber, e))
                            traceback.print_exc()
                            
                    t.Commit() # Commit each copy transaction
                    t = None

                # Restore grids in the active view to crop-aligned offset
                if grid_offset > 0:
                    t_restore = Transaction(doc, "Restore grids in active view")
                    t_restore.Start()
                    try:
                        align_grids_to_crop(doc, active_view, grid_offset)
                        for dep_id in dependent_view_ids:
                            dep_view = doc.GetElement(dep_id)
                            if dep_view is not None:
                                align_grids_to_crop(doc, dep_view, grid_offset)
                        t_restore.Commit()
                        print("Grids restored in active view and dependents.")
                    except Exception as e:
                        if t_restore.HasStarted() and not t_restore.HasEnded():
                            t_restore.RollBack()
                        print("Warning: Could not restore grids. Reason: {}".format(e))

                tg.Assimilate() # Merge all loops into one Undo step
                print("\nSuccess: Created {} copy/copies of '{}' (with {} dependent(s) and {} sheet(s))!".format(
                    num_copies, active_view.Name, len(dependent_view_ids), len(sheet_data)))

            except Exception as e:
                if t is not None and t.HasStarted() and not t.HasEnded():
                    t.RollBack()
                if tg is not None and tg.HasStarted() and not tg.HasEnded():
                    tg.RollBack()
                print("Critical Error: Transaction failed and rolled back. Details: {}".format(e))
                traceback.print_exc()