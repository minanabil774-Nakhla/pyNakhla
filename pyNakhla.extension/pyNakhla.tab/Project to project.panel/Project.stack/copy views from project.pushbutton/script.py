# -*- coding: utf-8 -*-
__title__ = "Copy Views\nfrom Project"
__doc__ = """Version = 1.0
Date    = 01.06.2026
________________________________________________________________

Description:

Copies selected views from another open Revit project into
the active project.

Supported View Types:
  - Model Views (Floor Plans, Ceiling Plans, Structural Plans, Sections, Elevations, 3D Views)
  - Drafting Views (copies all detail elements, lines, text)
  - Legend Views (matches existing by name, copies detail components/lines)
  - Schedules (copies schedule view with columns, formatting, filters)

Also transfers/assigns:
  - View Range (for plans)
  - View Templates (assigned by name match)
  - View Filters (and graphic overrides)
  - 2D detailing annotations (dimensions, text, detail items)

________________________________________________________________
How-To:

1. Open both the source project and the target project in Revit.
2. Make the TARGET project the active document.
3. Click this button.
4. Select the SOURCE project.
5. Select the views you want to copy.
6. Done!

________________________________________________________________
Author: Mina Nabil Nakhla"""

# ╦╔╦╗╔═╗╔═╗╦═╗╔╦╗╔═╗
# ║║║║╠═╝║ ║╠╦╝ ║ ╚═╗
# ╩╩ ╩╩  ╚═╝╩╚═ ╩ ╚═╝
#==================================================
from Autodesk.Revit.DB import (
    FilteredElementCollector, ViewFamilyType, ViewDrafting, ViewSchedule,
    View, ViewType, ViewFamily, ElementTransformUtils, CopyPasteOptions,
    Transaction, TransactionGroup, ElementId, BuiltInCategory,
    Level, ViewPlan, ViewSection, View3D, Transform, PlanViewRange,
    PlanViewPlane, ParameterFilterElement, ViewDuplicateOption, StartingViewSettings
)

import clr
clr.AddReference('System')
from System.Collections.Generic import List

# ╦  ╦╔═╗╦═╗╦╔═╗╔╗ ╦  ╔═╗╔═╗
# ╚╗╔╝╠═╣╠╦╝║╠═╣╠╩╗║  ║╣ ╚═╗
#  ╚╝ ╩ ╩╩╚═╩╩ ╩╚═╝╩═╝╚═╝╚═╝
#==================================================
app   = __revit__.Application
uidoc = __revit__.ActiveUIDocument
doc   = __revit__.ActiveUIDocument.Document  # type: Document

# ╔╦╗╔═╗╦╔╗╔
# ║║║╠═╣║║║║
# ╩ ╩╩ ╩╩╝╚╝
#==================================================
import os
import traceback
import sys
from pyrevit import forms


# ══════════════════════════════════════════════════
#  GUARD: must be a project document, not a family
# ══════════════════════════════════════════════════
if doc.IsFamilyDocument:
    forms.alert(
        "This tool must be run from a project document, not a family.",
        title="Copy Views",
        warn_icon=True
    )
    sys.exit()


# ══════════════════════════════════════════════════
#  HELPER FUNCTIONS
# ══════════════════════════════════════════════════

def get_id_value(element_id):
    """Integer of an ElementId: .Value (Revit 2024+) or .IntegerValue (removed in Revit 2026)."""
    if hasattr(element_id, "Value"):
        return int(element_id.Value)
    return int(element_id.IntegerValue)


def safe_get(doc_ref, element_id, label="element"):
    """Safe wrapper around doc.GetElement — returns None and logs on failure."""
    try:
        if element_id is None or element_id == ElementId.InvalidElementId:
            return None
        el = doc_ref.GetElement(element_id)
        return el
    except Exception as e:
        print("  Warning: Could not retrieve {} (id={}). Reason: {}".format(label, element_id, e))
        return None


def find_matching_level(src_doc, src_level_id, target_doc):
    """
    Map a source level ElementId to the corresponding level ElementId in target_doc.
    Handles special PlanViewRange constants (Unlimited, Current, LevelAbove, LevelBelow).
    Falls back to closest elevation, then any level, or InvalidElementId.
    """
    if src_level_id == ElementId.InvalidElementId:
        return ElementId.InvalidElementId
    
    # Check for special PlanViewRange level constants
    val = get_id_value(src_level_id)
    if val in [get_id_value(PlanViewRange.Unlimited),
               get_id_value(PlanViewRange.Current),
               get_id_value(PlanViewRange.LevelAbove),
               get_id_value(PlanViewRange.LevelBelow)]:
        return src_level_id
        
    src_level = safe_get(src_doc, src_level_id, "source level")
    if not src_level:
        return ElementId.InvalidElementId
        
    src_name = src_level.Name
    src_elev = src_level.Elevation
    
    target_levels = (FilteredElementCollector(target_doc)
                     .OfClass(Level)
                     .ToElements())
                     
    # 1. Match by exact name
    for lv in target_levels:
        if lv.Name == src_name:
            return lv.Id
            
    # 2. Match by closest elevation
    closest, min_diff = None, float('inf')
    for lv in target_levels:
        diff = abs(lv.Elevation - src_elev)
        if diff < min_diff:
            min_diff, closest = diff, lv
    if closest:
        return closest.Id
        
    # 3. Fallback to first available
    for lv in target_levels:
        return lv.Id
        
    return ElementId.InvalidElementId


def copy_view_range(src_doc, src_view, target_doc, target_view):
    """
    Copies the view range from src_view to target_view if both are ViewPlan.
    """
    if not (isinstance(src_view, ViewPlan) and isinstance(target_view, ViewPlan)):
        return
    try:
        src_range = src_view.GetViewRange()
        if not src_range:
            return
            
        target_range = target_view.GetViewRange()
        if not target_range:
            return
            
        planes = [
            PlanViewPlane.TopClipPlane,
            PlanViewPlane.CutPlane,
            PlanViewPlane.BottomClipPlane,
            PlanViewPlane.ViewDepthPlane
        ]
        
        for plane in planes:
            try:
                src_level_id = src_range.GetLevelId(plane)
                src_offset = src_range.GetOffset(plane)
                
                target_level_id = find_matching_level(src_doc, src_level_id, target_doc)
                
                target_range.SetLevelId(plane, target_level_id)
                target_range.SetOffset(plane, src_offset)
            except Exception as pe:
                print("  Warning: Could not copy view range plane {}. Reason: {}".format(plane, pe))
                
        target_view.SetViewRange(target_range)
        print("  ✓ View range copied.")
    except Exception as e:
        print("  Warning: Failed to copy view range. (Could be controlled by View Template). Reason: {}".format(e))


def copy_view_filters(src_doc, src_view, target_doc, target_view):
    """
    Copy all view filters and their graphic overrides from src_view to
    target_view by name-matching filters in the target project.
    Silent-skips filters that don't exist in the target; never raises.
    """
    try:
        src_filter_ids = src_view.GetFilters()
        if not src_filter_ids or src_filter_ids.Count == 0:
            return

        # Build a name→id map of filters available in target_doc
        target_filters_map = {}
        for f in (FilteredElementCollector(target_doc)
                  .OfClass(ParameterFilterElement)
                  .ToElements()):
            target_filters_map[f.Name] = f.Id

        for src_fid in src_filter_ids:
            try:
                src_filter_elem = safe_get(src_doc, src_fid, "source filter")
                if src_filter_elem is None:
                    continue
                filter_name = src_filter_elem.Name

                target_fid = target_filters_map.get(filter_name)
                if target_fid is None:
                    print("  Filter '{}': not in target project — skipped.".format(filter_name))
                    continue

                overrides   = src_view.GetFilterOverrides(src_fid)
                is_visible  = src_view.GetFilterVisibility(src_fid)

                # AddFilter throws if already present; guard it
                existing = target_view.GetFilters()
                if target_fid not in existing:
                    target_view.AddFilter(target_fid)

                target_view.SetFilterOverrides(target_fid, overrides)
                target_view.SetFilterVisibility(target_fid, is_visible)
                print("  Filter '{}' applied.".format(filter_name))

            except Exception as fe:
                print("  Warning: Could not apply filter '{}'. Reason: {}".format(
                    getattr(src_filter_elem, "Name", str(src_fid)), fe))

    except Exception as e:
        print("  Warning: copy_view_filters failed. Reason: {}".format(e))


def copy_view_template(src_doc, src_view, target_doc, target_view):
    """
    Assign a matching view template (by name) from target_doc to target_view.
    Returns True if assigned, False otherwise. Never raises.
    """
    try:
        src_template_id = getattr(src_view, "ViewTemplateId", ElementId.InvalidElementId)
        if src_template_id == ElementId.InvalidElementId:
            return False

        src_template = safe_get(src_doc, src_template_id, "view template")
        if src_template is None:
            return False

        template_name = src_template.Name

        for v in (FilteredElementCollector(target_doc).OfClass(View).ToElements()):
            try:
                if v.IsTemplate and v.Name == template_name:
                    target_view.ViewTemplateId = v.Id
                    print("  View template '{}' assigned.".format(template_name))
                    return True
            except Exception:
                continue

        print("  View template '{}': not in target project — skipped.".format(template_name))
        return False

    except Exception as e:
        print("  Warning: copy_view_template failed. Reason: {}".format(e))
        return False


def duplicate_drafting_view(src_view, target_doc):
    """
    Create a blank drafting view in target_doc with the same name and scale
    as src_view.  Returns the new ViewDrafting, or None on failure.
    """
    try:
        drafting_vft_id = ElementId.InvalidElementId
        for vft in (FilteredElementCollector(target_doc)
                    .OfClass(ViewFamilyType)
                    .ToElements()):
            try:
                if vft.ViewFamily == ViewFamily.Drafting:
                    drafting_vft_id = vft.Id
                    break
            except Exception:
                continue

        if drafting_vft_id == ElementId.InvalidElementId:
            print("  Warning: No Drafting ViewFamilyType in target project.")
            return None

        new_view = ViewDrafting.Create(target_doc, drafting_vft_id)

        # Set name — try original, then with suffix if duplicate
        for candidate in [src_view.Name, src_view.Name + " (imported)"]:
            try:
                new_view.Name = candidate
                break
            except Exception:
                continue

        try:
            new_view.Scale = src_view.Scale
        except Exception as e:
            print("  Warning: Could not set scale on drafting view. Reason: {}".format(e))

        return new_view

    except Exception as e:
        print("  Warning: Could not create drafting view '{}'. Reason: {}".format(
            getattr(src_view, "Name", "?"), e))
        return None


def copy_detail_elements(src_doc, src_view, target_doc, target_view):
    """
    Copy all 2-D detail elements from src_view into target_view via
    ElementTransformUtils.  Never raises.
    """
    try:
        src_element_ids = FilteredElementCollector(src_doc, src_view.Id).ToElementIds()
        ids_to_copy = List[ElementId]()
        for eid in src_element_ids:
            if eid != src_view.Id:          # never copy the view element itself
                ids_to_copy.Add(eid)

        if ids_to_copy.Count == 0:
            return

        ElementTransformUtils.CopyElements(
            src_view,
            ids_to_copy,
            target_view,
            None,
            CopyPasteOptions()
        )
        print("  ✓ Detail elements/annotations copied.")

    except Exception as e:
        print("  Note: Some detail elements/annotations could not be copied. (Detail elements in model views may have references that are missing in the target project).")


def copy_schedule_view(src_doc, src_view, target_doc):
    """
    Copy the schedule view itself between documents.
    """
    try:
        ids = List[ElementId]()
        ids.Add(src_view.Id)
        new_ids = ElementTransformUtils.CopyElements(
            src_doc,
            ids,
            target_doc,
            Transform.Identity,
            CopyPasteOptions()
        )
        if new_ids and new_ids.Count > 0:
            for nid in new_ids:
                new_el = target_doc.GetElement(nid)
                if isinstance(new_el, ViewSchedule):
                    print("  ✓ Schedule '{}' copied successfully.".format(new_el.Name))
                    return new_el
        return None
    except Exception as e:
        print("  Warning: Failed to copy schedule '{}'. Reason: {}".format(src_view.Name, e))
        return None


def copy_legend_view(src_doc, src_legend, target_doc):
    """
    Copies a legend view container and its contents from src_doc to target_doc.
    """
    try:
        ids = List[ElementId]()
        ids.Add(src_legend.Id)
        new_ids = ElementTransformUtils.CopyElements(
            src_doc,
            ids,
            target_doc,
            Transform.Identity,
            CopyPasteOptions()
        )
        if new_ids and new_ids.Count > 0:
            for nid in new_ids:
                new_el = target_doc.GetElement(nid)
                if isinstance(new_el, View) and new_el.ViewType == ViewType.Legend:
                    try:
                        new_el.Name = src_legend.Name
                    except Exception:
                        pass
                    # Copy the detail elements inside the legend
                    copy_detail_elements(src_doc, src_legend, target_doc, new_el)
                    return new_el
        return None
    except Exception as e:
        print("  Warning: Failed to copy Legend '{}'. Reason: {}".format(src_legend.Name, e))
        return None


# ──────────────────────────────────────────────────
#  ViewType → ViewFamily mapping (built safely via
#  getattr so missing enum values are skipped)
# ──────────────────────────────────────────────────
def _build_vtype_map():
    _pairs = [
        ('FloorPlan',       'FloorPlan'),
        ('CeilingPlan',     'CeilingPlan'),
        ('AreaPlan',        'AreaPlan'),
        ('EngineeringPlan', 'StructuralPlan'),
        ('Section',         'Section'),
        ('Detail',          'Detail'),
        ('Elevation',       'Elevation'),
        ('ThreeD',          'ThreeD'),
    ]
    mapping = {}
    for vt_name, vf_name in _pairs:
        try:
            vt = getattr(ViewType,   vt_name, None)
            vf = getattr(ViewFamily, vf_name, None)
            if vt is not None and vf is not None:
                mapping[vt] = vf
        except Exception:
            pass
    return mapping

_VTYPE_TO_VFAMILY = _build_vtype_map()

# Cached per-family sets used in create_missing_view
_VF_PLAN      = frozenset(v for v in [getattr(ViewFamily, n, None)
                           for n in ('FloorPlan', 'CeilingPlan',
                                     'AreaPlan',  'StructuralPlan')]
                           if v is not None)
_VF_SECTION   = frozenset(v for v in [getattr(ViewFamily, n, None)
                           for n in ('Section', 'Detail', 'Elevation')]
                           if v is not None)
_VF_3D        = getattr(ViewFamily, 'ThreeD', None)

_PLAN_VTYPES    = frozenset(k for k, v in _VTYPE_TO_VFAMILY.items() if v in _VF_PLAN)
_SECTION_VTYPES = frozenset(k for k, v in _VTYPE_TO_VFAMILY.items() if v in _VF_SECTION)
_3D_VTYPE       = frozenset(k for k, v in _VTYPE_TO_VFAMILY.items() if v == _VF_3D)


def find_matching_vft(src_doc, src_view, target_doc):
    """
    Find a ViewFamilyType in target_doc whose ViewFamily matches src_view.
    Prefers an exact name match; falls back to first of the same family.
    Returns ElementId.InvalidElementId if none found.
    """
    try:
        target_family = _VTYPE_TO_VFAMILY.get(src_view.ViewType)
        if target_family is None:
            return ElementId.InvalidElementId

        # Get source VFT name for a best-effort name match
        src_vft_name = ""
        try:
            src_vft = src_doc.GetElement(src_view.GetTypeId())
            if src_vft:
                src_vft_name = src_vft.Name
        except Exception:
            pass

        fallback_id = ElementId.InvalidElementId
        for vft in (FilteredElementCollector(target_doc)
                    .OfClass(ViewFamilyType)
                    .ToElements()):
            try:
                if vft.ViewFamily != target_family:
                    continue
                if fallback_id == ElementId.InvalidElementId:
                    fallback_id = vft.Id          # first of right family
                if vft.Name == src_vft_name:
                    return vft.Id                 # exact name match
            except Exception:
                continue

        return fallback_id

    except Exception as e:
        print("  Warning: find_matching_vft failed. Reason: {}".format(e))
        return ElementId.InvalidElementId


def _apply_crop_region(src_view, new_view, target_doc):
    """
    Copy the crop box (and custom crop shape if present) from src_view to
    new_view.  Silently skips if the view type doesn't support cropping.
    """
    try:
        if not hasattr(src_view, 'CropBox') or not hasattr(new_view, 'CropBox'):
            return
        src_crop = src_view.CropBox
        new_view.CropBoxActive  = getattr(src_view, 'CropBoxActive', True)
        new_view.CropBoxVisible = getattr(src_view, 'CropBoxVisible', False)
        target_doc.Regenerate()
        new_view.CropBox = src_crop
        target_doc.Regenerate()

        # Custom crop shape
        try:
            src_mgr = src_view.GetCropRegionShapeManager()
            new_mgr = new_view.GetCropRegionShapeManager()
            shapes  = src_mgr.GetCropShape()
            if shapes and shapes.Count > 0:
                for loop in shapes:
                    if new_mgr.IsCropRegionShapeValid(loop):
                        new_mgr.SetCropShape(loop)
                        break
        except Exception:
            pass    # custom crop not supported on every view type
    except Exception as e:
        print("  Warning: Could not apply crop region. Reason: {}".format(e))


def create_missing_view(src_doc, src_view, target_doc):
    """
    Create a new model view in target_doc that reproduces the type, scale,
    crop region, detail level, and display style of src_view.
    Supported types: FloorPlan, CeilingPlan, AreaPlan, StructuralPlan,
                     Section, Detail, Elevation (as detail), ThreeD.
    Returns the new view element, or None on failure.
    """
    try:
        view_type = src_view.ViewType
        vft_id    = find_matching_vft(src_doc, src_view, target_doc)

        if vft_id == ElementId.InvalidElementId:
            print("  No matching ViewFamilyType for '{}' ({}) — cannot create.".format(
                src_view.Name, view_type))
            return None

        new_view = None

        # ── Plan views (FloorPlan, CeilingPlan, AreaPlan, EngineeringPlan) ─
        if view_type in _PLAN_VTYPES:
            # Find a matching Level in target by name, then by closest elevation
            src_level = None
            try:
                src_level = src_doc.GetElement(src_view.GenLevel.Id)
            except Exception:
                pass

            target_level_id = ElementId.InvalidElementId
            target_levels   = (FilteredElementCollector(target_doc)
                               .OfClass(Level)
                               .ToElements())

            if src_level:
                src_lv_name  = src_level.Name
                src_lv_elev  = src_level.Elevation

                # 1st pass — exact name
                for lv in target_levels:
                    if lv.Name == src_lv_name:
                        target_level_id = lv.Id
                        break

                # 2nd pass — closest elevation
                if target_level_id == ElementId.InvalidElementId:
                    closest, min_diff = None, float('inf')
                    for lv in target_levels:
                        diff = abs(lv.Elevation - src_lv_elev)
                        if diff < min_diff:
                            min_diff, closest = diff, lv
                    if closest:
                        target_level_id = closest.Id
                        print("  Level '{}' not found; closest used: '{}'.".format(
                            src_lv_name, closest.Name))

            # Last resort — use any level
            if target_level_id == ElementId.InvalidElementId:
                for lv in target_levels:
                    target_level_id = lv.Id
                    print("  No level matched; using first available level.")
                    break

            if target_level_id == ElementId.InvalidElementId:
                print("  No levels in target project — cannot create plan view.")
                return None

            new_view = ViewPlan.Create(target_doc, vft_id, target_level_id)

        # ── Section / Detail / Elevation ────────────────────────────────
        elif view_type in _SECTION_VTYPES:
            try:
                # The crop box transform defines the section plane orientation
                transform = src_view.CropBox.Transform
                new_view  = ViewSection.CreateDetail(target_doc, vft_id, transform)
            except Exception as e:
                print("  Warning: CreateDetail failed for '{}'. Reason: {}".format(
                    src_view.Name, e))
                return None

        # ── 3D view ───────────────────────────────────────────────────
        elif view_type in _3D_VTYPE:
            try:
                new_view = View3D.CreateIsometric(target_doc, vft_id)
                # For 3D views use SetSectionBox instead of CropBox
                try:
                    src_box = src_view.GetSectionBox()
                    if src_box and src_box.Enabled:
                        new_view.SetSectionBox(src_box)
                except Exception:
                    pass
            except Exception as e:
                print("  Warning: Could not create 3D view. Reason: {}".format(e))
                return None

        else:
            print("  View type '{}' auto-creation not supported — skipped.".format(view_type))
            return None

        if new_view is None:
            return None

        # ── Common properties ─────────────────────────────────────────────
        # Name
        src_name = getattr(src_view, 'Name', 'Imported View')
        for candidate in [src_name, src_name + " (from project)",
                          src_name + " (imported)"]:
            try:
                new_view.Name = candidate
                break
            except Exception:
                continue

        # Scale
        try:
            new_view.Scale = src_view.Scale
        except Exception:
            pass

        # Detail level
        try:
            new_view.DetailLevel = src_view.DetailLevel
        except Exception:
            pass

        # Display style
        try:
            new_view.DisplayStyle = src_view.DisplayStyle
        except Exception:
            pass

        # Crop region (not applied to 3D — done above via SetSectionBox)
        if view_type not in _3D_VTYPE:
            _apply_crop_region(src_view, new_view, target_doc)

        print("  ✓ Created new view '{}' ({}).".format(new_view.Name, view_type))
        return new_view

    except Exception as e:
        print("  Warning: create_missing_view failed for '{}'. Reason: {}".format(
            getattr(src_view, 'Name', '?'), e))
        traceback.print_exc()
        return None


# ══════════════════════════════════════════════════
#  MAIN LOGIC
# ══════════════════════════════════════════════════

# 1. Find other open project documents
try:
    all_docs = list(app.Documents)
except Exception as e:
    forms.alert("Could not read open documents.\nReason: {}".format(e),
                title="Copy Views", warn_icon=True)
    sys.exit()

source_candidates = [d for d in all_docs
                     if not d.IsFamilyDocument
                     and not d.IsLinked
                     and d.PathName != doc.PathName]

if not source_candidates:
    forms.alert(
        "No other open Revit projects found.\n\n"
        "Please open the source project in Revit first, then run this tool.",
        title="Copy Views",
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

        # 3. Collect all copyable views from source document
        try:
            src_views = (FilteredElementCollector(src_doc)
                         .OfClass(View)
                         .ToElements())
        except Exception as e:
            forms.alert("Could not read views from '{}'.\nReason: {}".format(selected_title, e),
                        title="Copy Views", warn_icon=True)
            sys.exit()

        # Build map of display string to view
        starting_view_id = ElementId.InvalidElementId
        try:
            svs = StartingViewSettings.GetStartingViewSettings(src_doc)
            if svs:
                starting_view_id = svs.ViewId
        except Exception:
            pass

        view_map = {}
        for v in src_views:
            try:
                if v.IsTemplate:
                    continue
                # Exclude sheets and undefined/internal views
                if v.ViewType == ViewType.DrawingSheet:
                    continue
                if v.ViewType == ViewType.Undefined:
                    continue
                if getattr(v, "IsInternal", False):
                    continue
                # Exclude starting view
                if starting_view_id != ElementId.InvalidElementId and v.Id == starting_view_id:
                    continue

                supported_types = {
                    ViewType.FloorPlan,
                    ViewType.CeilingPlan,
                    ViewType.AreaPlan,
                    ViewType.EngineeringPlan,
                    ViewType.Section,
                    ViewType.Detail,
                    ViewType.Elevation,
                    ViewType.ThreeD,
                    ViewType.DraftingView,
                    ViewType.Legend,
                    ViewType.Schedule
                }

                if v.ViewType not in supported_types:
                    continue

                display = "[{}] {}".format(v.ViewType, v.Name)
                view_map[display] = v
            except Exception:
                pass

        if not view_map:
            forms.alert("No copyable views found in '{}'.".format(selected_title),
                        title="Copy Views", warn_icon=True)
        else:
            selected_displays = forms.SelectFromList.show(
                sorted(view_map.keys()),
                title="Select Views from '{}'".format(src_doc.Title),
                multiselect=True,
                button_name="Copy Selected Views"
            )

            if not selected_displays:
                print("Cancelled by user.")
            else:
                user_selected_views = [view_map[d] for d in selected_displays]

                # Expand selected views to include parent views and all of their dependents
                views_to_copy_set = set()
                for v in user_selected_views:
                    views_to_copy_set.add(v)
                    try:
                        primary_id = v.GetPrimaryViewId()
                        if primary_id != ElementId.InvalidElementId:
                            parent_view = safe_get(src_doc, primary_id, "parent view")
                            if parent_view:
                                views_to_copy_set.add(parent_view)
                                dep_ids = parent_view.GetDependentViewIds()
                                for dep_id in dep_ids:
                                    dep_view = safe_get(src_doc, dep_id, "dependent view")
                                    if dep_view:
                                        views_to_copy_set.add(dep_view)
                        else:
                            dep_ids = v.GetDependentViewIds()
                            if dep_ids and dep_ids.Count > 0:
                                for dep_id in dep_ids:
                                    dep_view = safe_get(src_doc, dep_id, "dependent view")
                                    if dep_view:
                                        views_to_copy_set.add(dep_view)
                    except Exception as e:
                        print("Warning during dependent view check for '{}': {}".format(v.Name, e))

                views_to_copy = list(views_to_copy_set)

                # Split views into two passes: Pass 1 (Parents/Independents), Pass 2 (Dependents)
                parents_and_independents = []
                dependents_to_copy = []

                for v in views_to_copy:
                    try:
                        primary_id = v.GetPrimaryViewId()
                        if primary_id != ElementId.InvalidElementId:
                            dependents_to_copy.append(v)
                        else:
                            parents_and_independents.append(v)
                    except Exception:
                        parents_and_independents.append(v)

                # ═══════════════════════════════════════════════════════════
                #  TRANSACTION GROUP — one Undo step for the whole operation
                # ═══════════════════════════════════════════════════════════
                tg = TransactionGroup(doc, "Copy Views from another project")
                tg.Start()

                success_count = 0
                fail_count    = 0
                parent_to_target_map = {}

                # ── PASS 1: COPY PARENTS AND INDEPENDENT VIEWS ─────────
                for src_view in parents_and_independents:
                    view_label = "[{}] {}".format(src_view.ViewType, src_view.Name)
                    print("\n═══ {} ═══".format(view_label))

                    t = Transaction(doc, "Copy view: {}".format(src_view.Name))
                    t.Start()
                    try:
                        view_type = src_view.ViewType
                        target_view = None

                        # ── SCHEDULES ──────────────────────────────
                        if view_type == ViewType.Schedule:
                            target_view = copy_schedule_view(src_doc, src_view, doc)
                            if target_view:
                                success_count += 1
                                t.Commit()
                            else:
                                raise Exception("Failed to copy schedule view.")

                        # ── LEGENDS ────────────────────────────────
                        elif view_type == ViewType.Legend:
                            matched_legend = None
                            for lv in (FilteredElementCollector(doc)
                                       .OfClass(View)
                                       .ToElements()):
                                if lv.ViewType == ViewType.Legend and lv.Name == src_view.Name:
                                    matched_legend = lv
                                    break
                            
                            if matched_legend:
                                print("  Legend '{}' matched in target.".format(src_view.Name))
                                copy_detail_elements(src_doc, src_view, doc, matched_legend)
                                target_view = matched_legend
                                success_count += 1
                                t.Commit()
                            else:
                                print("  Legend '{}': not in target — copying new.".format(src_view.Name))
                                copied_legend = copy_legend_view(src_doc, src_view, doc)
                                if copied_legend:
                                    target_view = copied_legend
                                    success_count += 1
                                    t.Commit()
                                else:
                                    raise Exception("Failed to copy legend view.")

                        # ── DRAFTING VIEWS ─────────────────────────
                        elif view_type == ViewType.DraftingView:
                            new_dv = duplicate_drafting_view(src_view, doc)
                            if new_dv:
                                doc.Regenerate()
                                copy_detail_elements(src_doc, src_view, doc, new_dv)
                                doc.Regenerate()
                                copy_view_template(src_doc, src_view, doc, new_dv)
                                copy_view_filters(src_doc, src_view, doc, new_dv)
                                target_view = new_dv
                                success_count += 1
                                t.Commit()
                            else:
                                raise Exception("Failed to create drafting view.")

                        # ── MODEL VIEWS (plans, sections, elevations, 3D) ─
                        else:
                            matched_view = None
                            for tv in (FilteredElementCollector(doc)
                                       .OfClass(View)
                                       .ToElements()):
                                try:
                                    if (not tv.IsTemplate
                                            and tv.ViewType == view_type
                                            and tv.Name == src_view.Name):
                                        matched_view = tv
                                        break
                                except Exception:
                                    continue

                            if matched_view:
                                print("  View '{}' matched in target.".format(src_view.Name))
                                copy_view_range(src_doc, src_view, doc, matched_view)
                                copy_view_template(src_doc, src_view, doc, matched_view)
                                copy_view_filters(src_doc, src_view, doc, matched_view)
                                copy_detail_elements(src_doc, src_view, doc, matched_view)
                                target_view = matched_view
                                success_count += 1
                                t.Commit()
                            else:
                                print("  View '{}' not in target — creating new.".format(src_view.Name))
                                doc.Regenerate()
                                new_created = create_missing_view(src_doc, src_view, doc)
                                if new_created:
                                    doc.Regenerate()
                                    copy_view_range(src_doc, src_view, doc, new_created)
                                    copy_view_template(src_doc, src_view, doc, new_created)
                                    copy_view_filters(src_doc, src_view, doc, new_created)
                                    copy_detail_elements(src_doc, src_view, doc, new_created)
                                    target_view = new_created
                                    success_count += 1
                                    t.Commit()
                                else:
                                    raise Exception("Failed to create model view.")

                        # Register parent mappings if view has dependents
                        if target_view:
                            try:
                                dep_ids = src_view.GetDependentViewIds()
                                if dep_ids and dep_ids.Count > 0:
                                    parent_to_target_map[src_view.Id] = target_view
                            except Exception:
                                pass

                    except Exception as view_err:
                        try:
                            if t.HasStarted() and not t.HasEnded():
                                t.RollBack()
                        except Exception:
                            pass
                        fail_count += 1
                        print("  ✗ View '{}' failed and was rolled back.".format(src_view.Name))
                        print("    Reason: {}".format(view_err))
                        traceback.print_exc()

                # ── PASS 2: COPY DEPENDENT VIEWS ───────────────────────
                for src_view in dependents_to_copy:
                    view_label = "[Dependent] [{}] {}".format(src_view.ViewType, src_view.Name)
                    print("\n═══ {} ═══".format(view_label))

                    t = Transaction(doc, "Copy dependent view: {}".format(src_view.Name))
                    t.Start()
                    try:
                        parent_id = src_view.GetPrimaryViewId()
                        target_parent_view = parent_to_target_map.get(parent_id)

                        if not target_parent_view:
                            # Fallback: look for parent view by name and type in the target doc
                            src_parent = safe_get(src_doc, parent_id, "source parent view")
                            if src_parent:
                                for tv in (FilteredElementCollector(doc)
                                           .OfClass(View)
                                           .ToElements()):
                                    try:
                                        if (not tv.IsTemplate
                                                and tv.ViewType == src_parent.ViewType
                                                and tv.Name == src_parent.Name):
                                            target_parent_view = tv
                                            break
                                    except Exception:
                                        continue

                        if not target_parent_view:
                            raise Exception("Parent view could not be found/created in target document.")

                        # Create the dependent view by duplicating the target parent
                        doc.Regenerate()
                        new_dep_id = target_parent_view.Duplicate(ViewDuplicateOption.AsDependent)
                        new_view = safe_get(doc, new_dep_id, "new dependent view")
                        if not new_view:
                            raise Exception("Failed to duplicate target parent as dependent.")

                        # Set Name
                        src_name = src_view.Name
                        for candidate in [src_name, src_name + " (imported)"]:
                            try:
                                new_view.Name = candidate
                                break
                            except Exception:
                                continue

                        # Detail level
                        try:
                            new_view.DetailLevel = src_view.DetailLevel
                        except Exception:
                            pass

                        # Display style
                        try:
                            new_view.DisplayStyle = src_view.DisplayStyle
                        except Exception:
                            pass

                        # Crop region
                        _apply_crop_region(src_view, new_view, doc)

                        # Templates & Filters
                        copy_view_template(src_doc, src_view, doc, new_view)
                        copy_view_filters(src_doc, src_view, doc, new_view)

                        # 2D detail elements
                        copy_detail_elements(src_doc, src_view, doc, new_view)

                        success_count += 1
                        t.Commit()
                        print("  ✓ Dependent view '{}' created under parent '{}'.".format(new_view.Name, target_parent_view.Name))

                    except Exception as view_err:
                        try:
                            if t.HasStarted() and not t.HasEnded():
                                t.RollBack()
                        except Exception:
                            pass
                        fail_count += 1
                        print("  ✗ Dependent view '{}' failed and was rolled back.".format(src_view.Name))
                        print("    Reason: {}".format(view_err))
                        traceback.print_exc()

                # ── Final summary ──────────────────────────────────────
                if fail_count == 0:
                    tg.Assimilate()
                    print("\n✔ All {} view(s) copied successfully from '{}'.".format(
                        success_count, src_doc.Title))
                elif success_count > 0:
                    tg.Assimilate()
                    print("\n⚠ Completed with errors: {} succeeded, {} failed.".format(
                        success_count, fail_count))
                else:
                    tg.RollBack()
                    print("\n✗ All views failed. Changes rolled back.")
