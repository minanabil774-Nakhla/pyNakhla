# -*- coding: utf-8 -*-
__title__ = "Copy to Levels\nwith Workset"
__doc__ = """Version = 1.0
Date = 24.11.2026
________________________________________________________________
Description:

Copies the selected elements to other levels / views — like
Revit's "Paste Aligned > Selected Levels / Selected Views" —
while keeping each copy on its ORIGINAL workset instead of the
active workset.

  • Selected Levels: model elements are copied to a plan view of
    each chosen level (same view type as the active view) and are
    associated with that level, keeping their offsets.
  • Selected Views: all selected elements (model + annotations)
    are copied into each chosen plan view.

Everything happens in one transaction = one Undo step.
________________________________________________________________
How-To:

1. Open a plan view and select elements.
2. Click this button.
3. Choose "Selected Levels" or "Selected Views".
4. Tick the target levels / views.
5. Copies are created on the targets with their original worksets.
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

import sys
import traceback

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
from pyrevit import forms


MODE_LEVELS = "Selected Levels"
MODE_VIEWS  = "Selected Views"

# Max distance (feet) between a copy's translation and the batch's
# common translation for the copy to be matched to an original.
MATCH_TOLERANCE = 0.01

PLAN_TYPES = (ViewType.FloorPlan, ViewType.CeilingPlan,
              ViewType.EngineeringPlan, ViewType.AreaPlan)


def get_id_val(obj):
    """Safely extracts integer value from ElementId or WorksetId across all Revit versions."""
    if obj is None:
        return -1
    if hasattr(obj, "Value"):        # Revit 2024+ (Int64)
        return int(obj.Value)
    elif hasattr(obj, "IntegerValue"): # Revit 2023 and older (Int32)
        return int(obj.IntegerValue)
    try:
        return int(obj)
    except Exception:
        return -1


def get_element_center(element):
    """Retrieves the physical center coordinate of a Revit element."""
    try:
        loc = element.Location
        if loc is not None:
            if hasattr(loc, "Point") and loc.Point is not None:
                return loc.Point
            elif hasattr(loc, "Curve") and loc.Curve is not None:
                return loc.Curve.Evaluate(0.5, True)
        bbox = element.get_BoundingBox(None)
        if bbox is not None:
            mid_x = (bbox.Min.X + bbox.Max.X) / 2.0
            mid_y = (bbox.Min.Y + bbox.Max.Y) / 2.0
            mid_z = (bbox.Min.Z + bbox.Max.Z) / 2.0
            return XYZ(mid_x, mid_y, mid_z)
    except Exception:
        pass
    return None


def get_match_key(element):
    """Category + type identity used to pair a copy with its original."""
    cat_val = -1
    try:
        if element.Category is not None:
            cat_val = get_id_val(element.Category.Id)
    except Exception:
        pass
    type_val = -1
    try:
        type_val = get_id_val(element.GetTypeId())
    except Exception:
        pass
    return (cat_val, type_val)


def is_view_specific(element):
    try:
        return element.ViewSpecific
    except Exception:
        return get_id_val(element.OwnerViewId) != -1


def build_originals(doc, ids):
    """{(cat, type): [(center or None, ws_id_val), ...]} for the originals."""
    originals = {}
    for eid in ids:
        el = doc.GetElement(eid)
        if el is None:
            continue
        ws_val = get_id_val(el.WorksetId)
        if ws_val == -1:
            continue
        originals.setdefault(get_match_key(el), []).append(
            (get_element_center(el), ws_val)
        )
    return originals


def restore_worksets(doc, copied_ids, originals):
    """Puts every copy back on its original's workset.

    A copy is only touched when its category + type matches a selected
    original. If several originals of that type are on different
    worksets, the copy is paired with the original whose translation
    matches the common translation of this copy batch."""
    copies = []
    for eid in copied_ids:
        el = doc.GetElement(eid)
        if el is None:
            continue
        candidates = originals.get(get_match_key(el))
        if not candidates:
            continue
        param = el.get_Parameter(BuiltInParameter.ELEM_PARTITION_PARAM)
        if param is None or param.IsReadOnly:
            continue
        copies.append((el, param, get_element_center(el), candidates))

    if not copies:
        return 0

    # Common translation of the batch (each copy votes once per distinct delta)
    votes = {}
    for el, param, c, candidates in copies:
        if c is None:
            continue
        voted = set()
        for oc, ws_val in candidates:
            if oc is None:
                continue
            d = c.Subtract(oc)
            k = (round(d.X, 3), round(d.Y, 3), round(d.Z, 3))
            if k in voted:
                continue
            voted.add(k)
            votes[k] = votes.get(k, 0) + 1
    dominant = None
    if votes:
        best_k = max(votes, key=lambda k: votes[k])
        dominant = XYZ(best_k[0], best_k[1], best_k[2])

    fixed = 0
    for el, param, c, candidates in copies:
        ws_vals = set(ws_val for _, ws_val in candidates)
        target = None

        if len(ws_vals) == 1:
            target = next(iter(ws_vals))  # unambiguous
        elif dominant is not None and c is not None:
            best_dist = float('inf')
            for oc, ws_val in candidates:
                if oc is None:
                    continue
                dist = c.Subtract(oc).DistanceTo(dominant)
                if dist < best_dist:
                    best_dist = dist
                    target = ws_val
            if best_dist > MATCH_TOLERANCE:
                target = None  # ambiguous — leave it on the active workset

        if target is None or target == -1:
            continue
        if get_id_val(el.WorksetId) != target:
            try:
                param.Set(int(target))
            except Exception:
                continue
        fixed += 1
    return fixed


def get_plan_views(doc, view_type):
    """All non-template plan views of the given type that have a level."""
    views = []
    for v in FilteredElementCollector(doc).OfClass(ViewPlan):
        try:
            if v.IsTemplate or v.ViewType != view_type or v.GenLevel is None:
                continue
        except Exception:
            continue
        views.append(v)
    return views


def find_view_for_level(plan_views, level, preferred_type_val):
    """Best plan view on a level: same view family type as the active view first."""
    on_level = [v for v in plan_views
                if get_id_val(v.GenLevel.Id) == get_id_val(level.Id)]
    if not on_level:
        return None
    same_type = [v for v in on_level if get_id_val(v.GetTypeId()) == preferred_type_val]
    pool = same_type or on_level
    return sorted(pool, key=lambda v: v.Name)[0]


# ==================================================
# MAIN
# ==================================================

active_view = doc.ActiveView

# 1. Active view must be a plan view with a level
if not isinstance(active_view, ViewPlan) or active_view.ViewType not in PLAN_TYPES \
        or active_view.GenLevel is None:
    forms.alert(
        "Please run this tool from a plan view (floor, ceiling, structural or area plan).",
        title="Plan View Required"
    )
    sys.exit()

# 2. Selection
selected_ids_collection = uidoc.Selection.GetElementIds()
if selected_ids_collection.Count == 0:
    forms.alert(
        "Please select elements before running this tool.",
        title="Selection Required"
    )
    sys.exit()
selected_ids = list(selected_ids_collection)

# 3. Mode
mode = forms.CommandSwitchWindow.show(
    [MODE_LEVELS, MODE_VIEWS],
    message="Copy the selected elements to:"
)
if not mode:
    sys.exit()

active_level_val = get_id_val(active_view.GenLevel.Id)
plan_views = get_plan_views(doc, active_view.ViewType)
targets = []        # [(label, ViewPlan)]
skipped_levels = []
ids_to_copy = list(selected_ids)

if mode == MODE_LEVELS:
    # Model elements only — annotations belong to a view, not a level
    ids_to_copy = [eid for eid in selected_ids
                   if doc.GetElement(eid) is not None
                   and not is_view_specific(doc.GetElement(eid))]
    n_skipped_annot = len(selected_ids) - len(ids_to_copy)
    if not ids_to_copy:
        forms.alert(
            "The selection only contains view-specific elements (annotations).\n"
            "Use \"Selected Views\" to copy those.",
            title="No Model Elements"
        )
        sys.exit()

    levels = [l for l in FilteredElementCollector(doc).OfClass(Level)
              if get_id_val(l.Id) != active_level_val]
    levels = sorted(levels, key=lambda l: l.Elevation)
    if not levels:
        forms.alert("There are no other levels in this model.", title="No Levels")
        sys.exit()

    level_by_name = {}
    for l in levels:
        level_by_name[l.Name] = l
    chosen = forms.SelectFromList.show(
        [l.Name for l in levels],
        title="Copy to Levels with Workset",
        prompt="Select target levels:",
        multiselect=True
    )
    if not chosen:
        sys.exit()

    preferred_type_val = get_id_val(active_view.GetTypeId())
    for name in chosen:
        level = level_by_name[name]
        view = find_view_for_level(plan_views, level, preferred_type_val)
        if view is None:
            skipped_levels.append(name)
        else:
            targets.append((name, view))

    if n_skipped_annot:
        print("Note: {} view-specific element(s) skipped (use \"Selected Views\" for annotations).".format(n_skipped_annot))

else:
    candidates = [v for v in plan_views if get_id_val(v.Id) != get_id_val(active_view.Id)]
    if not candidates:
        forms.alert("There are no other plan views of this type.", title="No Views")
        sys.exit()

    def view_label(v):
        return "{}  [{}]".format(v.Name, v.GenLevel.Name)

    candidates = sorted(candidates, key=lambda v: (v.GenLevel.Elevation, v.Name))
    view_by_label = {}
    for v in candidates:
        view_by_label[view_label(v)] = v
    chosen = forms.SelectFromList.show(
        [view_label(v) for v in candidates],
        title="Copy to Views with Workset",
        prompt="Select target views:",
        multiselect=True
    )
    if not chosen:
        sys.exit()
    targets = [(label, view_by_label[label]) for label in chosen]

if not targets:
    forms.alert(
        "None of the chosen levels has a {} view to copy into:\n{}".format(
            active_view.ViewType, "\n".join(skipped_levels)),
        title="No Target Views"
    )
    sys.exit()

# 4. Copy
is_workshared = doc.IsWorkshared
originals = build_originals(doc, ids_to_copy) if is_workshared else {}
id_list = List[ElementId](ids_to_copy)
options = CopyPasteOptions()

results = []   # (label, copied_count, fixed_count, error)
t = Transaction(doc, "Copy to {} with Workset".format(
    "Levels" if mode == MODE_LEVELS else "Views"))
t.Start()
try:
    for label, dest_view in targets:
        try:
            copied = list(ElementTransformUtils.CopyElements(
                active_view, id_list, dest_view, Transform.Identity, options))
            fixed = restore_worksets(doc, copied, originals) if is_workshared else 0
            results.append((label, len(copied), fixed, None))
        except Exception as e:
            results.append((label, 0, 0, str(e)))

    if any(r[1] > 0 for r in results):
        t.Commit()
    else:
        t.RollBack()
except Exception as e:
    if t.HasStarted() and not t.HasEnded():
        t.RollBack()
    forms.alert("An error occurred during execution:\n{}".format(e), title="Execution Failed")
    traceback.print_exc()
    sys.exit()

# 5. Report
for label, n_copied, n_fixed, err in results:
    if err:
        print("FAILED  {}: {}".format(label, err))
    elif is_workshared:
        print("{}: copied {} element(s), {} kept their original workset.".format(
            label, n_copied, n_fixed))
    else:
        print("{}: copied {} element(s).".format(label, n_copied))
for name in skipped_levels:
    print("SKIPPED {}: no {} view on this level.".format(name, active_view.ViewType))
