# -*- coding: utf-8 -*-
__title__   = "Linked Selection Box"
__doc__     = """Version = 1.4
Date    = 30.07.2026
______________________
Description:

Creates a 3D Selection Box around the selected elements,
supporting elements inside linked Revit models. Applies a
default 600 mm offset in all directions (or custom offset via Shift-Click).
Remembers your custom offset for future uses.

If the current view is NOT a 3D view, the tool automatically
finds and opens the user's default {3D} view.

Requires Revit 2023 or newer (for pre-selection of linked
elements via tab-select + click).

______________________
How-To:

Option A - Pre-select then click:
  1. Tab-select one or more elements inside a linked model
     (or select host elements normally).
  2. Click the button. The section box is applied instantly.

Option B - Click then select:
  1. Click the button with nothing selected.
  2. Pick one or more linked elements when prompted.
  3. Click Finish on the Options Bar.

Shift + Click:
  Hold Shift while clicking the button to enter and save a custom
  offset distance. A plain number is millimetres; cm and m
  suffixes are also accepted (e.g. 600, 60cm, 0.6m).

In both options, if no 3D view is currently open, the tool
will automatically open your default {3D} view.

______________________
Last Updates:
- [30.07.2026] v1.4 Remembers custom offset size across sessions
- [30.07.2026] v1.3 Added Shift+Click support for custom offset size
- [25.05.2026] v1.2 Auto-opens default 3D view if needed
- [25.05.2026] v1.1 Added Revit 2023 compatibility fixes
- [25.05.2026] v1.0 Initial Release
______________________
Author: Mina Nabil"""

# ╦╔╦╗╔═╗╔═╗╦═╗╔╦╗╔═╗
# ║║║║╠═╝║ ║╠╦╝ ║ ╚═╗
# ╩╩ ╩╩  ╚═╝╩╚═ ╩ ╚═╝
#==================================================
from Autodesk.Revit.DB import *
from Autodesk.Revit.Exceptions import OperationCanceledException

# ObjectType lives in UI.Selection, NOT in DB — must be imported explicitly
from Autodesk.Revit.UI.Selection import ObjectType

# .NET Imports
import clr
clr.AddReference('System')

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
import traceback
from pyrevit import forms, EXEC_PARAMS, script


def get_target_3d_view():
    """Return a View3D to apply the section box to.

    Priority:
      1. The currently active view if it is already a View3D.
      2. The user's personal default {3D - <username>} view.
      3. Any non-template View3D in the document.

    Returns None if no usable 3D view is found.
    """
    # 1. Active view is already a 3D view → use it directly
    active_view = doc.ActiveView
    if isinstance(active_view, View3D) and not active_view.IsTemplate:
        return active_view, False  # (view, needs_activation)

    # 2. Look for the user's personal default {3D} view
    #    Revit names it "{3D - <username>}" for non-default users,
    #    or simply "{3D}" for the first/owner user.
    username = app.Username
    preferred_names = [
        "{{3D - {}}}".format(username),   # e.g. {3D - user.name}
        "{3D}",
    ]

    all_3d_views = (
        FilteredElementCollector(doc)
        .OfClass(View3D)
        .ToElements()
    )

    # Filter out templates
    non_template_views = [v for v in all_3d_views if not v.IsTemplate]

    # Try preferred names first (exact match)
    for name in preferred_names:
        for v in non_template_views:
            if v.Name == name:
                return v, True  # found a default view, needs activation

    # 3. Fall back to the first available non-template 3D view
    if non_template_views:
        return non_template_views[0], True

    return None, False


def get_bbox_corners_in_host(bbox, link_transform=None):
    """Return the 8 world corners of a BoundingBoxXYZ in host coordinates.

    BoundingBoxXYZ stores its extent in a local frame given by bbox.Transform.
    We first expand the bbox to 8 corners in that local frame, then push them
    through the bbox.Transform (local → link/host space) and optionally through
    the RevitLinkInstance total transform (link → host space).
    """
    local_pts = [
        XYZ(bbox.Min.X, bbox.Min.Y, bbox.Min.Z),
        XYZ(bbox.Max.X, bbox.Min.Y, bbox.Min.Z),
        XYZ(bbox.Min.X, bbox.Max.Y, bbox.Min.Z),
        XYZ(bbox.Max.X, bbox.Max.Y, bbox.Min.Z),
        XYZ(bbox.Min.X, bbox.Min.Y, bbox.Max.Z),
        XYZ(bbox.Max.X, bbox.Min.Y, bbox.Max.Z),
        XYZ(bbox.Min.X, bbox.Max.Y, bbox.Max.Z),
        XYZ(bbox.Max.X, bbox.Max.Y, bbox.Max.Z),
    ]

    # Apply the BoundingBox's own local transform (local → document space)
    doc_pts = [bbox.Transform.OfPoint(p) for p in local_pts]

    # If a link transform is supplied, push from link doc space → host doc space
    if link_transform is not None:
        return [link_transform.OfPoint(p) for p in doc_pts]
    return doc_pts


def get_preselected_refs():
    """Return the active selection as a list of Reference objects.

    Selection.GetReferences() was added in Revit 2023.
    We use hasattr() so the script degrades gracefully on older builds
    (it will fall through to the pick-prompt workflow).
    """
    selection = uidoc.Selection
    if hasattr(selection, "GetReferences"):
        refs = list(selection.GetReferences())
        return refs
    return []


DEFAULT_OFFSET_MM = "600"


def parse_offset_input(val_str):
    """Parse user input to internal feet. A plain number is mm; 'mm', 'cm', 'm'
    suffixes are accepted ('in'/'ft' still parse if typed explicitly)."""
    default_ft = float(DEFAULT_OFFSET_MM) / 304.8
    if not val_str:
        return default_ft
    s = str(val_str).strip().lower()
    try:
        if s.endswith("mm"):
            return float(s[:-2].strip()) / 304.8
        elif s.endswith("cm"):
            return float(s[:-2].strip()) / 30.48
        elif s.endswith("m"):
            return float(s[:-1].strip()) / 0.3048
        elif s.endswith("in") or s.endswith('"'):
            raw = s[:-2] if s.endswith("in") else s[:-1]
            return float(raw.strip()) / 12.0
        elif s.endswith("ft") or s.endswith("'"):
            raw = s[:-2] if s.endswith("ft") else s[:-1]
            return float(raw.strip())
        else:
            return float(s) / 304.8
    except Exception:
        return default_ft


def get_saved_offset():
    """Retrieve saved custom offset string from pyRevit config, default 600 mm.

    Uses the key 'custom_offset_mm': the old 'custom_offset' key held plain
    numbers in feet and is deliberately ignored so 2.0 is not read as 2 mm."""
    try:
        cfg = script.get_config()
        val = cfg.get_option("custom_offset_mm", DEFAULT_OFFSET_MM)
        if val is not None:
            return str(val)
    except Exception:
        pass
    return DEFAULT_OFFSET_MM


def save_custom_offset(val_str):
    """Save custom offset string to pyRevit config."""
    try:
        cfg = script.get_config()
        cfg.custom_offset_mm = str(val_str)
        script.save_config()
    except Exception:
        pass


def run():
    # 0. Determine offset distance (default 600 mm, or prompt if Shift-Clicked)
    offset_str = get_saved_offset()

    if EXEC_PARAMS.config_mode:
        user_input = forms.ask_for_string(
            default=offset_str,
            prompt="Enter custom section box offset in mm (e.g. 600, 60cm, 0.6m):",
            title="Custom Section Box Offset",
        )
        if user_input is None:
            return  # User clicked Cancel
        if user_input.strip():
            offset_str = user_input.strip()
            save_custom_offset(offset_str)

    offset = parse_offset_input(offset_str)
    # 1. Resolve which 3D view to target
    target_view, needs_activation = get_target_3d_view()

    if target_view is None:
        forms.alert(
            "No 3D view found in this document.\n"
            "Please create a 3D view first.",
            title="Linked Selection Box",
            warn_icon=True,
        )
        return

    # 2. Try to use whatever is already selected (Revit 2023+ only)
    selected_refs = get_preselected_refs()

    # 3. Nothing pre-selected → prompt the user to pick linked elements
    if not selected_refs:
        try:
            picked = uidoc.Selection.PickObjects(
                ObjectType.LinkedElement,
                "Select linked elements, then click Finish.",
            )
            selected_refs = list(picked)
        except OperationCanceledException:
            return  # user pressed Esc — silent exit
        except Exception as e:
            forms.alert(
                "Selection failed: {}".format(e),
                title="Linked Selection Box",
                warn_icon=True,
            )
            return

    if not selected_refs:
        return

    # 4. Collect all 8 corners of every selected element in host coordinates
    all_corners = []

    for ref in selected_refs:
        try:
            linked_id = ref.LinkedElementId
        except Exception:
            linked_id = ElementId.InvalidElementId

        if linked_id != ElementId.InvalidElementId:
            # ── Linked element ──────────────────────────────────────────────
            link_inst = doc.GetElement(ref.ElementId)
            if not isinstance(link_inst, RevitLinkInstance):
                continue
            link_doc = link_inst.GetLinkDocument()
            if link_doc is None:
                continue
            linked_el = link_doc.GetElement(linked_id)
            if linked_el is None:
                continue
            bbox = linked_el.get_BoundingBox(None)
            if bbox is None:
                continue
            transform = link_inst.GetTotalTransform()
            all_corners.extend(get_bbox_corners_in_host(bbox, transform))

        else:
            # ── Host element ────────────────────────────────────────────────
            el = doc.GetElement(ref.ElementId)
            if el is None:
                continue
            bbox = el.get_BoundingBox(None)
            if bbox is None:
                continue
            all_corners.extend(get_bbox_corners_in_host(bbox))

    if not all_corners:
        forms.alert(
            "Could not retrieve geometry for any of the selected elements.\n"
            "Make sure the linked model is loaded and the elements have geometry.",
            title="Linked Selection Box",
            warn_icon=True,
        )
        return

    # 5. Compute the combined axis-aligned bounding box in host coordinates
    xs = [p.X for p in all_corners]
    ys = [p.Y for p in all_corners]
    zs = [p.Z for p in all_corners]

    # 6. Expand by offset in all directions (Revit internal units are always feet)
    final_bbox = BoundingBoxXYZ()
    final_bbox.Min = XYZ(min(xs) - offset, min(ys) - offset, min(zs) - offset)
    final_bbox.Max = XYZ(max(xs) + offset, max(ys) + offset, max(zs) + offset)

    # 7. Apply the section box to the target view inside a transaction.
    #    The view does NOT need to be the currently active/open view —
    #    we can write to any view element in the document via a transaction.
    t = Transaction(doc, "Linked Selection Box ({:.0f} mm offset)".format(offset * 304.8))
    t.Start()
    try:
        target_view.IsSectionBoxActive = True
        target_view.SetSectionBox(final_bbox)
        t.Commit()
    except Exception as e:
        t.RollBack()
        forms.alert(
            "Failed to apply Section Box: {}".format(e),
            title="Linked Selection Box",
            warn_icon=True,
        )
        traceback.print_exc()
        return

    # 8. If the target view was not already active, request Revit to open it.
    #    RequestViewChange() queues the view switch — Revit executes it as
    #    soon as the current external command finishes, so the user will see
    #    the 3D view open with the section box already in place.
    if needs_activation:
        try:
            uidoc.RequestViewChange(target_view)
        except Exception:
            # RequestViewChange can fail if the view is read-only or a sheet;
            # in that case just show a helpful message.
            forms.alert(
                "Section box was applied to '{}', but the view could not be "
                "opened automatically. Please open it manually.".format(target_view.Name),
                title="Linked Selection Box",
            )


if __name__ == "__main__":
    run()
