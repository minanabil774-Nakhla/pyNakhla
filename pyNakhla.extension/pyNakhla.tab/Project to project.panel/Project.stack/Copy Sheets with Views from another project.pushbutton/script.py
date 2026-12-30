# -*- coding: utf-8 -*-
__title__ = "Copy Sheets\nwith Views"
__doc__ = """Version = 1.1
Date    = 01.06.2026
________________________________________________________________

Description:

Copies selected sheets from another open Revit project into
the active project, including all placed views (model views,
drafting views, legends, schedules) at their original positions.

Also transfers:
  - View Filters (and their overrides) applied to each view
  - View Templates (assigned by name match)
  - Sheet parameters
  - Title block (matched by family+type name, with fallback)

Compatible with Revit 2023+.

________________________________________________________________
How-To:

1. Open both the source project and the target project in Revit.
2. Make the TARGET project the active document.
3. Click this button.
4. Select the SOURCE project from the list.
5. Select the sheets you want to copy.
6. Done!

________________________________________________________________
Author: Mina Nabil Nakhla"""

# ╦╔╦╗╔═╗╔═╗╦═╗╔╦╗╔═╗
# ║║║║╠═╝║ ║╠╦╝ ║ ╚═╗
# ╩╩ ╩╩  ╚═╝╩╚═ ╩ ╚═╝
#==================================================
from Autodesk.Revit.DB import (
    FilteredElementCollector, ViewSheet, Viewport, ViewFamilyType,
    ViewDrafting, ViewSchedule, ScheduleSheetInstance, View, ViewType,
    ViewFamily, FamilyInstance, FamilySymbol, ParameterFilterElement,
    ElementTransformUtils, CopyPasteOptions, Transaction, TransactionGroup,
    ElementId, BuiltInCategory, BuiltInParameter, StorageType,
    Level, ViewPlan, ViewSection, View3D, BoundingBoxXYZ,
    SaveAsOptions, IFamilyLoadOptions, FamilySource, StartingViewSettings, Transform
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
import tempfile
import traceback
from pyrevit import forms


# ══════════════════════════════════════════════════
#  GUARD: must be a project document, not a family
# ══════════════════════════════════════════════════
if doc.IsFamilyDocument:
    forms.alert(
        "This tool must be run from a project document, not a family.",
        title="Copy Sheets with Views",
        warn_icon=True
    )
    import sys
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


def get_titleblock_type_id(src_doc, sheet):
    """Return the TypeId of the title block on a source sheet, or InvalidElementId."""
    try:
        collector = FilteredElementCollector(src_doc, sheet.Id)
        tb = (collector
              .OfCategory(BuiltInCategory.OST_TitleBlocks)
              .OfClass(FamilyInstance)
              .FirstElement())
        if tb:
            return tb.GetTypeId()
    except Exception as e:
        print("  Warning: Could not read title block from sheet '{}'. Reason: {}".format(
            sheet.SheetNumber, e))
    return ElementId.InvalidElementId


def find_matching_titleblock(target_doc, src_doc, src_tb_type_id):
    """
    Find a title block type in target_doc matching the one in src_doc.
    Matching priority: exact family+type → family only → any available.
    Returns ElementId.InvalidElementId if target has no title blocks at all.
    """
    try:
        if src_tb_type_id == ElementId.InvalidElementId:
            return ElementId.InvalidElementId

        src_tb_type = safe_get(src_doc, src_tb_type_id, "source title block type")
        if src_tb_type is None:
            return ElementId.InvalidElementId

        src_family_name = getattr(src_tb_type, "FamilyName", "")
        src_type_name   = getattr(src_tb_type, "Name", "")

        target_tbs = (FilteredElementCollector(target_doc)
                      .OfCategory(BuiltInCategory.OST_TitleBlocks)
                      .OfClass(FamilySymbol)
                      .ToElements())

        fallback_family = ElementId.InvalidElementId
        fallback_any    = ElementId.InvalidElementId

        for tb in target_tbs:
            if fallback_any == ElementId.InvalidElementId:
                fallback_any = tb.Id
            if tb.FamilyName == src_family_name:
                if fallback_family == ElementId.InvalidElementId:
                    fallback_family = tb.Id
                if tb.Name == src_type_name:
                    return tb.Id  # exact match

        if fallback_family != ElementId.InvalidElementId:
            print("  Title block: exact type '{}' not found; using same family.".format(src_type_name))
            return fallback_family

        if fallback_any != ElementId.InvalidElementId:
            print("  Title block: family '{}' not found; using first available.".format(src_family_name))
            return fallback_any

    except Exception as e:
        print("  Warning: find_matching_titleblock failed. Reason: {}".format(e))

    print("  Warning: No title blocks found in target project.")
    return ElementId.InvalidElementId


# ──────────────────────────────────────────────────
#  Title block family auto-loader
# ──────────────────────────────────────────────────

class _FamilyLoadOptions(IFamilyLoadOptions):
    """Silently overwrite family and parameters on load."""
    def OnFamilyFound(self, familyInUse, overwriteParameterValues):
        overwriteParameterValues.Value = True
        return True
    def OnSharedFamilyFound(self, sharedFamily, familyInUse, source,
                            overwriteParameterValues):
        source.Value = FamilySource.Family
        overwriteParameterValues.Value = True
        return True


def ensure_titleblocks_loaded(src_doc, sheets_to_copy, target_doc):
    """
    For every unique title block family used by sheets_to_copy in src_doc,
    check whether the family exists in target_doc.
    If not, export it from src_doc via EditFamily → SaveAs temp file →
    LoadFamily into target_doc.

    Must be called inside an active Transaction on target_doc.
    Logs results but never raises.
    """
    # Collect unique (family_name, family_element_id) pairs from source
    unique_families = {}   # family_name → Family element from src_doc
    for sheet in sheets_to_copy:
        try:
            tb_type_id = get_titleblock_type_id(src_doc, sheet)
            if tb_type_id == ElementId.InvalidElementId:
                continue
            tb_type = safe_get(src_doc, tb_type_id, "TB type")
            if tb_type is None:
                continue
            family_name = getattr(tb_type, "FamilyName", "")
            if family_name and family_name not in unique_families:
                family_elem = getattr(tb_type, "Family", None)
                if family_elem is not None:
                    unique_families[family_name] = family_elem
        except Exception as e:
            print("Warning: Could not inspect TB on sheet '{}'. Reason: {}".format(
                getattr(sheet, "SheetNumber", "?"), e))

    if not unique_families:
        return

    # Which families already exist in target?
    existing_family_names = set()
    for tb in (FilteredElementCollector(target_doc)
               .OfCategory(BuiltInCategory.OST_TitleBlocks)
               .OfClass(FamilySymbol)
               .ToElements()):
        try:
            existing_family_names.add(tb.FamilyName)
        except Exception:
            pass

    # Load each missing family
    load_opts  = _FamilyLoadOptions()
    temp_files = []   # clean up after loading

    for family_name, family_elem in unique_families.items():
        if family_name in existing_family_names:
            print("  Title block '{}': already in target — skipped.".format(family_name))
            continue

        family_doc = None
        temp_path  = None
        try:
            # Open the family for reading
            family_doc = src_doc.EditFamily(family_elem)

            # Save to a temp .rfa file
            temp_path = os.path.join(
                tempfile.gettempdir(),
                family_name + "_pynakhla_tmp.rfa"
            )
            save_opts = SaveAsOptions()
            save_opts.OverwriteExistingFile = True
            family_doc.SaveAs(temp_path, save_opts)
            family_doc.Close(False)
            family_doc = None
            temp_files.append(temp_path)

            # Load into target document
            target_doc.LoadFamily(temp_path, load_opts)
            print("  ✓ Title block family '{}' loaded into target.".format(family_name))

        except Exception as load_err:
            print("  Warning: Could not load TB family '{}'. Reason: {}".format(
                family_name, load_err))
        finally:
            # Always close the family doc if it was opened
            if family_doc is not None:
                try:
                    family_doc.Close(False)
                except Exception:
                    pass

    # Deferred temp-file cleanup
    for tp in temp_files:
        try:
            if os.path.exists(tp):
                os.remove(tp)
        except Exception:
            pass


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


def copy_drafting_elements(src_doc, src_view, target_doc, target_view):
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
            print("  Drafting view '{}': no detail elements to copy.".format(src_view.Name))
            return

        ElementTransformUtils.CopyElements(
            src_view,
            ids_to_copy,
            target_view,
            None,
            CopyPasteOptions()
        )
        print("  {} detail element(s) copied into drafting view.".format(ids_to_copy.Count))

    except Exception as e:
        print("  Warning: copy_drafting_elements failed for '{}'. Reason: {}".format(
            getattr(src_view, "Name", "?"), e))


def copy_sheet_parameters(src_sheet, new_sheet):
    """
    Copy all writable, non-identity parameters from src_sheet to new_sheet.
    Never raises — skips individual parameters that fail silently.
    """
    SKIP_PARAMS = {
        int(BuiltInParameter.SHEET_NUMBER),
        int(BuiltInParameter.SHEET_NAME),
    }
    copied = 0
    for param in src_sheet.Parameters:
        try:
            if param.IsReadOnly:
                continue
            if get_id_value(param.Id) in SKIP_PARAMS:
                continue
            tgt = new_sheet.get_Parameter(param.Definition)
            if tgt is None or tgt.IsReadOnly:
                continue
            st = param.StorageType
            if st == StorageType.String:
                val = param.AsString()
                if val:
                    tgt.Set(val)
            elif st == StorageType.Integer:
                tgt.Set(param.AsInteger())
            elif st == StorageType.Double:
                tgt.Set(param.AsDouble())
            elif st == StorageType.ElementId:
                tgt.Set(param.AsElementId())
            copied += 1
        except Exception:
            pass    # silently skip unwritable parameters
    if copied:
        print("  {} sheet parameter(s) copied.".format(copied))


def copy_sheet_detail_elements(src_doc, src_sheet, target_doc, target_sheet):
    """
    Copy any 2D detail/annotation elements drawn directly on the source sheet
    to the target sheet.
    """
    try:
        src_element_ids = FilteredElementCollector(src_doc, src_sheet.Id).ToElementIds()
        ids_to_copy = List[ElementId]()
        
        for eid in src_element_ids:
            if eid == src_sheet.Id:
                continue
            elem = src_doc.GetElement(eid)
            if elem is None:
                continue
            
            # Skip viewports
            if elem.Category and get_id_value(elem.Category.Id) == int(BuiltInCategory.OST_Viewports):
                continue
            # Skip schedules placed on sheet
            if elem.Category and get_id_value(elem.Category.Id) == int(BuiltInCategory.OST_ScheduleGraphics):
                continue
            # Skip title blocks
            if elem.Category and get_id_value(elem.Category.Id) == int(BuiltInCategory.OST_TitleBlocks):
                continue
            # Skip guide grids (OST_GuideGrid)
            if elem.Category and get_id_value(elem.Category.Id) == -2000590:
                continue
                
            cls_name = elem.GetType().Name
            if cls_name in ["Viewport", "ScheduleSheetInstance", "ViewSheet"]:
                continue
                
            ids_to_copy.Add(eid)
            
        if ids_to_copy.Count > 0:
            ElementTransformUtils.CopyElements(
                src_sheet,
                ids_to_copy,
                target_sheet,
                None,
                CopyPasteOptions()
            )
            print("  ✓ {} detail/annotation elements directly on the sheet copied.".format(ids_to_copy.Count))
    except Exception as e:
        print("  Warning: Could not copy detail/annotation elements on the sheet. Reason: {}".format(e))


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
                    copy_drafting_elements(src_doc, src_legend, target_doc, new_el)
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
    """Return {ViewType enum value: ViewFamily enum value} for every
    supported pair that actually exists in the current Revit API."""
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

# Cached per-family sets used in create_missing_view —
# built from the map so they're safe even if an enum is missing.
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
                title="Copy Sheets with Views", warn_icon=True)
    import sys
    sys.exit()

source_candidates = [d for d in all_docs
                     if not d.IsFamilyDocument
                     and not d.IsLinked
                     and d.PathName != doc.PathName]

if not source_candidates:
    forms.alert(
        "No other open Revit projects found.\n\n"
        "Please open the source project in Revit first, then run this tool.",
        title="Copy Sheets with Views",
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

        # 3. Collect all sheets from source document
        try:
            src_sheets = (FilteredElementCollector(src_doc)
                          .OfClass(ViewSheet)
                          .ToElements())
        except Exception as e:
            forms.alert("Could not read sheets from '{}'.\nReason: {}".format(selected_title, e),
                        title="Copy Sheets with Views", warn_icon=True)
            import sys
            sys.exit()

        # Build "A101 - Sheet Name" → sheet element map
        starting_view_id = ElementId.InvalidElementId
        try:
            svs = StartingViewSettings.GetStartingViewSettings(src_doc)
            if svs:
                starting_view_id = svs.ViewId
        except Exception:
            pass

        sheet_map = {}
        for s in src_sheets:
            try:
                if starting_view_id != ElementId.InvalidElementId and s.Id == starting_view_id:
                    continue
                display = "{} - {}".format(s.SheetNumber, s.Name)
                sheet_map[display] = s
            except Exception:
                pass    # skip malformed sheets

        if not sheet_map:
            forms.alert("No sheets found in '{}'.".format(selected_title),
                        title="Copy Sheets with Views", warn_icon=True)
        else:
            selected_displays = forms.SelectFromList.show(
                sorted(sheet_map.keys()),
                title="Select Sheets from '{}'".format(src_doc.Title),
                multiselect=True,
                button_name="Copy Selected Sheets"
            )

            if not selected_displays:
                print("Cancelled by user.")
            else:
                sheets_to_copy = [sheet_map[d] for d in selected_displays]

                # ── Pre-collect viewports for all selected sheets ─────────
                try:
                    all_src_viewports = (FilteredElementCollector(src_doc)
                                         .OfClass(Viewport)
                                         .ToElements())
                except Exception as e:
                    all_src_viewports = []
                    print("Warning: Could not collect viewports from source. Reason: {}".format(e))

                sheet_viewport_data = {s.Id: [] for s in sheets_to_copy}
                for vp in all_src_viewports:
                    try:
                        if vp.SheetId in sheet_viewport_data:
                            sv = safe_get(src_doc, vp.ViewId, "viewport view")
                            if sv is not None:
                                sheet_viewport_data[vp.SheetId].append({
                                    "view":       sv,
                                    "center":     vp.GetBoxCenter(),
                                    "vp_type_id": vp.GetTypeId(),
                                })
                    except Exception as e:
                        print("Warning: Skipping viewport. Reason: {}".format(e))

                # ── Pre-collect schedule instances ────────────────────────
                try:
                    all_src_schedules = (FilteredElementCollector(src_doc)
                                         .OfClass(ScheduleSheetInstance)
                                         .ToElements())
                except Exception as e:
                    all_src_schedules = []
                    print("Warning: Could not collect schedules from source. Reason: {}".format(e))

                # ScheduleSheetInstance.OwnerViewId is the SHEET id
                sheet_schedule_data = {s.Id: [] for s in sheets_to_copy}
                for ssi in all_src_schedules:
                    try:
                        owner_id = ssi.OwnerViewId   # this IS the sheet element id
                        if owner_id in sheet_schedule_data:
                            sv = safe_get(src_doc, ssi.ScheduleId, "schedule view")
                            if sv is not None:
                                sheet_schedule_data[owner_id].append({
                                    "schedule_view": sv,
                                    "point":         ssi.Point,
                                })
                    except Exception as e:
                        print("Warning: Skipping schedule instance. Reason: {}".format(e))

                # ═══════════════════════════════════════════════════════════
                #  TRANSACTION GROUP — one Undo step for the whole operation
                # ═══════════════════════════════════════════════════════════
                tg = TransactionGroup(doc, "Copy Sheets with Views from another project")
                tg.Start()

                success_count = 0
                fail_count    = 0

                try:
                    # ── Pre-step: load any missing title block families ──────
                    t_tb = Transaction(doc, "Load missing title block families")
                    t_tb.Start()
                    try:
                        ensure_titleblocks_loaded(src_doc, sheets_to_copy, doc)
                        t_tb.Commit()
                    except Exception as tb_err:
                        if t_tb.HasStarted() and not t_tb.HasEnded():
                            t_tb.RollBack()
                        print("Warning: Title block pre-load failed. Reason: {}".format(tb_err))

                    for src_sheet in sheets_to_copy:
                        sheet_label = "{} - {}".format(src_sheet.SheetNumber, src_sheet.Name)
                        print("\n═══ {} ═══".format(sheet_label))

                        # Match title block (families were pre-loaded above)
                        src_tb_type_id    = get_titleblock_type_id(src_doc, src_sheet)
                        target_tb_type_id = find_matching_titleblock(doc, src_doc, src_tb_type_id)

                        t = Transaction(doc, "Copy sheet: {}".format(src_sheet.SheetNumber))
                        t.Start()
                        sheet_ok = False
                        try:
                            # ── Create new sheet ──────────────────────────
                            new_sheet = ViewSheet.Create(doc, target_tb_type_id)

                            # Sheet number
                            try:
                                new_sheet.SheetNumber = src_sheet.SheetNumber
                            except Exception:
                                try:
                                    new_sheet.SheetNumber = src_sheet.SheetNumber + "-I"
                                except Exception as e:
                                    print("  Warning: Could not set sheet number. Reason: {}".format(e))

                            # Sheet name
                            try:
                                new_sheet.Name = src_sheet.Name
                            except Exception as e:
                                print("  Warning: Could not set sheet name. Reason: {}".format(e))

                            # Parameters
                            copy_sheet_parameters(src_sheet, new_sheet)

                            # Sheet detail elements
                            copy_sheet_detail_elements(src_doc, src_sheet, doc, new_sheet)

                            print("  Sheet '{}' created.".format(new_sheet.SheetNumber))
                            doc.Regenerate()

                            # ── Viewports ─────────────────────────────────
                            for vp_data in sheet_viewport_data.get(src_sheet.Id, []):
                                src_view   = vp_data["view"]
                                center     = vp_data["center"]
                                vp_type_id = vp_data["vp_type_id"]
                                view_type  = None
                                new_view_id = ElementId.InvalidElementId

                                try:
                                    view_type = src_view.ViewType
                                except Exception as e:
                                    print("  Warning: Cannot read view type. Reason: {}".format(e))
                                    continue

                                # ── LEGEND ────────────────────────────────
                                if view_type == ViewType.Legend:
                                    try:
                                        for lv in (FilteredElementCollector(doc)
                                                   .OfClass(View)
                                                   .ToElements()):
                                            if lv.ViewType == ViewType.Legend and lv.Name == src_view.Name:
                                                new_view_id = lv.Id
                                                break
                                        if new_view_id == ElementId.InvalidElementId:
                                            print("  Legend '{}': not in target — copying new.".format(src_view.Name))
                                            copied_legend = copy_legend_view(src_doc, src_view, doc)
                                            if copied_legend:
                                                new_view_id = copied_legend.Id
                                            else:
                                                print("  Legend '{}': copy failed — skipped.".format(src_view.Name))
                                                continue
                                        else:
                                            print("  Legend '{}': matched.".format(src_view.Name))
                                    except Exception as e:
                                        print("  Warning: Legend lookup/copy failed for '{}'. Reason: {}".format(
                                            src_view.Name, e))
                                        continue

                                # ── DRAFTING VIEW ──────────────────────────
                                elif view_type == ViewType.DraftingView:
                                    try:
                                        new_dv = duplicate_drafting_view(src_view, doc)
                                        if new_dv is None:
                                            continue
                                        doc.Regenerate()
                                        copy_drafting_elements(src_doc, src_view, doc, new_dv)
                                        doc.Regenerate()
                                        copy_view_template(src_doc, src_view, doc, new_dv)
                                        copy_view_filters(src_doc, src_view, doc, new_dv)
                                        new_view_id = new_dv.Id
                                    except Exception as e:
                                        print("  Warning: Drafting view '{}' failed. Reason: {}".format(
                                            src_view.Name, e))
                                        continue

                                # ── MODEL VIEW (plan, section, elevation…) ─
                                else:
                                    try:
                                        # 1. Try to find a view with the same name+type
                                        matched_id = ElementId.InvalidElementId
                                        for tv in (FilteredElementCollector(doc)
                                                   .OfClass(View)
                                                   .ToElements()):
                                            try:
                                                if (not tv.IsTemplate
                                                        and tv.ViewType == view_type
                                                        and tv.Name == src_view.Name):
                                                    matched_id = tv.Id
                                                    break
                                            except Exception:
                                                continue

                                        if matched_id != ElementId.InvalidElementId:
                                            # Found — apply template + filters
                                            new_view_id  = matched_id
                                            matched_view = safe_get(doc, matched_id, "matched view")
                                            if matched_view:
                                                copy_view_template(src_doc, src_view, doc, matched_view)
                                                copy_view_filters(src_doc, src_view, doc, matched_view)
                                            print("  View '{}': matched in target.".format(src_view.Name))
                                        else:
                                            # 2. Not found — create a new view with the same
                                            #    crop region / bounding box
                                            print("  View '{}' ({}): not in target — creating new.".format(
                                                src_view.Name, view_type))
                                            doc.Regenerate()
                                            new_created = create_missing_view(src_doc, src_view, doc)
                                            if new_created is None:
                                                continue
                                            doc.Regenerate()
                                            copy_view_template(src_doc, src_view, doc, new_created)
                                            copy_view_filters(src_doc, src_view, doc, new_created)
                                            new_view_id = new_created.Id

                                    except Exception as e:
                                        print("  Warning: Model view '{}' failed. Reason: {}".format(
                                            src_view.Name, e))
                                        traceback.print_exc()
                                        continue

                                # ── Place viewport on new sheet ────────────
                                if new_view_id != ElementId.InvalidElementId:
                                    try:
                                        if Viewport.CanAddViewToSheet(doc, new_sheet.Id, new_view_id):
                                            new_vp = Viewport.Create(doc, new_sheet.Id, new_view_id, center)
                                            try:
                                                new_vp.ChangeTypeId(vp_type_id)
                                            except Exception:
                                                pass
                                            placed = safe_get(doc, new_view_id, "placed view")
                                            print("  ✓ Placed: '{}'.".format(
                                                placed.Name if placed else new_view_id))
                                        else:
                                            placed = safe_get(doc, new_view_id, "view")
                                            print("  Warning: Cannot add '{}' — already placed elsewhere?".format(
                                                placed.Name if placed else new_view_id))
                                    except Exception as e:
                                        print("  Warning: Could not place viewport. Reason: {}".format(e))

                            # ── Schedules ──────────────────────────────────
                            for sched_data in sheet_schedule_data.get(src_sheet.Id, []):
                                try:
                                    src_sv = sched_data["schedule_view"]
                                    point  = sched_data["point"]

                                    matched_sid = ElementId.InvalidElementId
                                    for ts in (FilteredElementCollector(doc)
                                               .OfClass(ViewSchedule)
                                               .ToElements()):
                                        if ts.Name == src_sv.Name:
                                            matched_sid = ts.Id
                                            break

                                    if matched_sid != ElementId.InvalidElementId:
                                        ScheduleSheetInstance.Create(doc, new_sheet.Id, matched_sid, point)
                                        print("  ✓ Schedule '{}' placed.".format(src_sv.Name))
                                    else:
                                        print("  Schedule '{}': not in target — skipped.".format(src_sv.Name))

                                except Exception as e:
                                    print("  Warning: Could not place schedule '{}'. Reason: {}".format(
                                        getattr(sched_data.get("schedule_view"), "Name", "?"), e))

                            t.Commit()
                            sheet_ok = True
                            success_count += 1

                        except Exception as sheet_err:
                            # Roll back THIS sheet's transaction; continue with others
                            try:
                                if t.HasStarted() and not t.HasEnded():
                                    t.RollBack()
                            except Exception:
                                pass
                            fail_count += 1
                            print("  ✗ Sheet '{}' failed and was rolled back.".format(sheet_label))
                            print("    Reason: {}".format(sheet_err))
                            traceback.print_exc()

                    # ── Final summary ──────────────────────────────────────
                    if fail_count == 0:
                        tg.Assimilate()
                        print("\n✔ All {} sheet(s) copied successfully from '{}'.".format(
                            success_count, src_doc.Title))
                    elif success_count > 0:
                        tg.Assimilate()
                        print("\n⚠ Completed with errors: {} succeeded, {} failed.".format(
                            success_count, fail_count))
                    else:
                        tg.RollBack()
                        print("\n✗ All sheets failed. Changes rolled back.")

                except Exception as global_err:
                    # Catastrophic failure — roll back everything
                    try:
                        tg.RollBack()
                    except Exception:
                        pass
                    print("\n✗ Critical Error — all changes rolled back.")
                    print("  Reason: {}".format(global_err))
                    traceback.print_exc()
