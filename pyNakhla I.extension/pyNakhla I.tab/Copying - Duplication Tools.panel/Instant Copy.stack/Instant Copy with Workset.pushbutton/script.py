# -*- coding: utf-8 -*-
__title__ = "Instant Copy\nwith Workset"
__doc__ = """Version = 4.2
Date = 24.11.2026
________________________________________________________________
Description:

Launches Revit's NATIVE Copy command with full native UI:
  • Ghost preview / wireframe of copied elements
  • Interactive Temporary Dimensions (type exact distance + Enter)
  • Options Bar (Constrain & Multiple checkboxes)
  • Works in both 2D and 3D views

Automatically preserves each copied element's original workset
assignment using a Dynamic Model Updater (DMU) that runs inside
the same transaction as Revit's Copy — instant, reliable, and
appears as one Undo step.
________________________________________________________________
How-To:

1. Select elements in Revit.
2. Click this button.
3. Use Revit's native Copy tool exactly as you normally would.
4. Copied elements will automatically retain their original worksets!
5. The workset watcher switches itself off as soon as the Copy
   command finishes (or is cancelled). Elements you create
   afterwards are never touched.
________________________________________________________________
Author: Mina Nabil"""

# ╦╔╦╗╔═╗╔═╗╦═╗╔╦╗╔═╗
# ║║║║╠═╝║ ║╠╦╝ ║ ╚═╗
# ╩╩ ╩╩  ╚═╝╩╚═ ╩ ╚═╝
#==================================================
from Autodesk.Revit.DB import *
from Autodesk.Revit.UI import PostableCommand, RevitCommandId

#.NET Imports
import clr
clr.AddReference('System')
import System
from System.Collections.Generic import List

import sys
import time
import traceback

# ╦  ╦╔═╗╦═╗╦╔═╗╔╗ ╦  ╔═╗╔═╗
# ╚╗╔╝╠═╣╠╦╝║╠═╣╠╩╗║  ║╣ ╚═╗
#  ╚╝ ╩ ╩╩╚═╩╩ ╩╚═╝╩═╝╚═╝╚═╝
#==================================================
uiapp = __revit__
app   = __revit__.Application
uidoc = __revit__.ActiveUIDocument
doc   = __revit__.ActiveUIDocument.Document  # type: Document

# ╔╦╗╔═╗╦╔╗╔
# ║║║╠═╣║║║║
# ╩ ╩╩ ╩╩╝╚╝
#==================================================
from pyrevit import forms


# Fixed GUIDs for AddIn and DMU Updater — consistent across all sessions
ADDIN_GUID   = System.Guid("E1B8C5D3-3F2A-4B6E-9C7D-8A1E4B5C6D7E")
UPDATER_GUID = System.Guid("8A4F2D3E-7B5C-4E9A-B1D6-F0C3E2A5D8B7")

# Max distance (feet) between a copy's translation and the batch's
# common translation for the copy to be matched to an original.
MATCH_TOLERANCE = 0.01

# Idling ticks earlier than this (seconds) after posting Copy are
# ignored — they can happen before the posted command has started.
COMMAND_START_GRACE = 1.5

# Hard safety limit for the watcher (seconds).
WATCHER_TIMEOUT = 300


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


def make_id(value):
    """ElementId from its number (Revit 2026 rejects a plain Python int)."""
    try:
        return ElementId(System.Int64(value))
    except Exception:
        return ElementId(int(value))    # Revit 2023: 32-bit ids only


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


# ==================================================
# TEMPORARY WORK PLANE (3D views)
# ==================================================
# Only one temporary plane per document is kept. It is remembered in
# sys._pynakhla_planes = {doc_key: (plane_id_val, view_id_val, old_plane_id_val)}
# and removed on the next run if nothing depends on it.

def _doc_key(doc):
    return doc.PathName or doc.Title


def _pop_plane_record(doc):
    store = getattr(sys, "_pynakhla_planes", None)
    if not isinstance(store, dict):
        store = {}
        sys._pynakhla_planes = store
    return store.pop(_doc_key(doc), None)


def _store_plane_record(doc, record):
    store = getattr(sys, "_pynakhla_planes", None)
    if not isinstance(store, dict):
        store = {}
        sys._pynakhla_planes = store
    store[_doc_key(doc)] = record


def _remove_temp_plane(doc, record):
    """Deletes a previously created temporary plane (inside an open
    transaction). Restores the view's original plane first. Skips the
    delete if any element is hosted on / depends on the plane."""
    if not record:
        return
    plane_id_val, view_id_val, old_plane_id_val = record
    plane = doc.GetElement(make_id(plane_id_val))
    if plane is None or not isinstance(plane, SketchPlane):
        return
    try:
        deps = [d for d in plane.GetDependentElements(None)
                if get_id_val(d) != plane_id_val]
    except Exception:
        return
    if deps:
        return  # something is hosted on it — leave it alone

    view = doc.GetElement(make_id(view_id_val))
    try:
        if view is not None and view.SketchPlane is not None \
                and get_id_val(view.SketchPlane.Id) == plane_id_val \
                and old_plane_id_val != -1:
            old_plane = doc.GetElement(make_id(old_plane_id_val))
            if old_plane is not None:
                view.SketchPlane = old_plane
    except Exception:
        pass
    doc.Delete(plane.Id)


def ensure_sketch_plane(doc, uidoc, selected_ids):
    """Ensures the active view has a valid SketchPlane aligned with the
    view direction so native Copy works seamlessly in 3D views.
    Removes the plane created by the previous run so they don't pile up."""
    active_view = doc.ActiveView
    prev_record = _pop_plane_record(doc)
    needs_plane = False

    if isinstance(active_view, View3D) or active_view.ViewType == ViewType.ThreeD:
        if active_view.SketchPlane is None:
            needs_plane = True
        else:
            try:
                plane = active_view.SketchPlane.GetPlane()
                normal = plane.Normal
                view_dir = active_view.ViewDirection
                if abs(normal.DotProduct(view_dir)) < 0.2:
                    needs_plane = True
            except Exception:
                needs_plane = True

    current_plane_val = -1
    if active_view.SketchPlane is not None:
        current_plane_val = get_id_val(active_view.SketchPlane.Id)

    # The view is already using last run's temporary plane and it still
    # fits — keep it (and keep remembering it).
    if not needs_plane and prev_record and prev_record[0] == current_plane_val:
        _store_plane_record(doc, prev_record)
        return

    if not needs_plane and not prev_record:
        return

    t_plane = Transaction(doc, "Set Work Plane for Copy" if needs_plane
                          else "Clean Up Copy Work Plane")
    t_plane.Start()
    try:
        # The view's "real" plane to restore later: if it currently uses
        # our previous temp plane, carry over that plane's original.
        if prev_record and prev_record[0] == current_plane_val:
            old_plane_val = prev_record[2]
        else:
            old_plane_val = current_plane_val

        new_plane_val = None
        if needs_plane:
            origin = XYZ.Zero
            try:
                centers = []
                for eid in selected_ids:
                    el = doc.GetElement(eid)
                    if el:
                        c = get_element_center(el)
                        if c:
                            centers.append(c)
                if centers:
                    avg_x = sum(c.X for c in centers) / float(len(centers))
                    avg_y = sum(c.Y for c in centers) / float(len(centers))
                    avg_z = sum(c.Z for c in centers) / float(len(centers))
                    origin = XYZ(avg_x, avg_y, avg_z)
                elif hasattr(active_view, "Origin"):
                    origin = active_view.Origin
            except Exception:
                origin = XYZ.Zero

            view_dir = active_view.ViewDirection
            if view_dir.IsZeroLength() or view_dir.GetLength() < 1e-4:
                view_dir = XYZ.BasisZ
            plane = Plane.CreateByNormalAndOrigin(view_dir.Normalize(), origin)
            sp = SketchPlane.Create(doc, plane)
            active_view.SketchPlane = sp
            new_plane_val = get_id_val(sp.Id)

        # Remove the previous run's temporary plane (now unused)
        try:
            _remove_temp_plane(doc, prev_record)
        except Exception:
            pass

        t_plane.Commit()

        if new_plane_val is not None:
            _store_plane_record(doc, (new_plane_val,
                                      get_id_val(active_view.Id),
                                      old_plane_val))

        # Re-apply selection because modifying sketchplane can clear it in Revit UI
        elem_id_list = List[ElementId](selected_ids)
        uidoc.Selection.SetElementIds(elem_id_list)
    except Exception:
        if t_plane.HasStarted() and not t_plane.HasEnded():
            t_plane.RollBack()


# ==================================================
# DMU UPDATER — fixes worksets INSIDE the Copy transaction
# ==================================================

class WorksetPreserveUpdater(IUpdater):
    """A Dynamic Model Updater that intercepts newly created elements
    and restores the workset from the original source elements.
    Runs INSIDE the same transaction as the native Copy command.

    Only elements with the same category AND type as one of the
    originals are touched. When several originals of that type sit on
    different worksets, the copy is paired with the original whose
    translation matches the batch's common Copy translation."""

    def __init__(self, updater_id, original_worksets):
        self._updater_id = updater_id
        self.original_worksets = original_worksets  # {ElementId: WorksetId}
        # {(cat, type): [(orig_center or None, ws_id_val), ...]}
        self.originals_by_key = {}
        self.fixed_count = 0
        self.batch_seen = False

    def precompute(self, doc):
        """Group originals by category/type and cache their centers."""
        for eid, ws_id in self.original_worksets.items():
            el = doc.GetElement(eid)
            if el is None:
                continue
            key = get_match_key(el)
            self.originals_by_key.setdefault(key, []).append(
                (get_element_center(el), get_id_val(ws_id))
            )

    def category_ids(self):
        """Category ids of the originals (for the trigger filter)."""
        return sorted(set(k[0] for k in self.originals_by_key if k[0] != -1))

    def Execute(self, data):
        """Called by Revit DMU framework INSIDE the Copy transaction."""
        try:
            doc = data.GetDocument()
            if doc is None or not doc.IsWorkshared:
                return

            added_ids = data.GetAddedElementIds()
            if added_ids is None or added_ids.Count == 0:
                return

            # Keep only elements that correspond to a selected original
            copies = []
            for eid in added_ids:
                el = doc.GetElement(eid)
                if el is None:
                    continue
                candidates = self.originals_by_key.get(get_match_key(el))
                if not candidates:
                    continue
                param = el.get_Parameter(BuiltInParameter.ELEM_PARTITION_PARAM)
                if param is None or param.IsReadOnly:
                    continue
                copies.append((el, param, get_element_center(el), candidates))

            if not copies:
                return

            self.batch_seen = True

            # Find the common translation of this Copy batch (vote per copy)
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

            for el, param, c, candidates in copies:
                ws_vals = set(ws_val for _, ws_val in candidates)
                target = None

                if len(ws_vals) == 1:
                    # All originals of this type share one workset — unambiguous
                    target = next(iter(ws_vals))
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
                        target = None  # ambiguous — leave Revit's default

                if target is None or target == -1:
                    continue
                if get_id_val(el.WorksetId) == target:
                    continue
                try:
                    param.Set(int(target))
                    self.fixed_count += 1
                except Exception:
                    pass
        except Exception:
            # Silently catch all errors — must NEVER crash Revit host command
            pass

    def GetAdditionalInformation(self):
        return "pyNakhla: Preserves original worksets on copied elements"

    def GetChangePriority(self):
        return ChangePriority.FreeStandingComponents

    def GetUpdaterId(self):
        return self._updater_id

    def GetUpdaterName(self):
        return "pyNakhla_InstantCopyWorksetPreserver"


# ==================================================
# CLEANUP HELPER — unregisters the updater when Copy ends
# ==================================================

class CleanupWatcher(object):
    """Listens on Idling and unregisters the DMU updater as soon as the
    native Copy command is over.

    Revit does not raise Idling while a tool (like Copy) is active, so
    the first Idling tick after the command has started means it has
    finished or been cancelled. Ticks within COMMAND_START_GRACE seconds
    of posting are ignored, as they may come before Copy has started."""

    def __init__(self, uiapp, updater_id, updater, timeout_seconds=WATCHER_TIMEOUT):
        self.uiapp = uiapp
        self.updater_id = updater_id
        self.updater = updater
        self.start_time = time.time()
        self.timeout = timeout_seconds
        self.active = True

        # Store strong references globally
        sys._pynakhla_cleanup = self

        # Hook into Idling
        try:
            self.uiapp.Idling += self.on_idle
        except Exception:
            pass

    def on_idle(self, sender, args):
        try:
            elapsed = time.time() - self.start_time
            if self.updater.batch_seen \
                    or elapsed >= COMMAND_START_GRACE \
                    or elapsed > self.timeout:
                self.cleanup()
        except Exception:
            self.cleanup()

    def cleanup(self):
        if not self.active:
            return
        self.active = False

        count = 0
        try:
            if self.updater is not None:
                count = self.updater.fixed_count
        except Exception:
            pass

        try:
            if UpdaterRegistry.IsUpdaterRegistered(self.updater_id):
                UpdaterRegistry.UnregisterUpdater(self.updater_id)
        except Exception:
            pass

        try:
            self.uiapp.Idling -= self.on_idle
        except Exception:
            pass

        sys._pynakhla_updater = None
        sys._pynakhla_cleanup = None

        if count > 0:
            print("Instant Copy: {} copied element(s) kept their original workset.".format(count))


# ==================================================
# MAIN
# ==================================================

# 1. Get current selection
selected_ids_collection = uidoc.Selection.GetElementIds()
if selected_ids_collection.Count == 0:
    forms.alert(
        "Please select elements before running this tool.",
        title="Selection Required"
    )
    sys.exit()

selected_ids = list(selected_ids_collection)

# 2. Check if model is workshared
is_workshared = doc.IsWorkshared

# 3. Ensure active view has a valid work plane for 3D views (preserves selection)
ensure_sketch_plane(doc, uidoc, selected_ids)

# 4. Register DMU updater for workset preservation (workshared models only)
if is_workshared:
    addin_id = AddInId(ADDIN_GUID)
    updater_id = UpdaterId(addin_id, UPDATER_GUID)

    # Cleanup previous Idling watcher
    try:
        if hasattr(sys, "_pynakhla_cleanup") and sys._pynakhla_cleanup is not None:
            sys._pynakhla_cleanup.cleanup()
    except Exception:
        pass

    # Unregister previous updater if still active (from a prior run)
    try:
        if UpdaterRegistry.IsUpdaterRegistered(updater_id):
            UpdaterRegistry.UnregisterUpdater(updater_id)
    except Exception:
        pass

    # Build original workset map
    original_worksets = {}
    for eid in selected_ids:
        el = doc.GetElement(eid)
        if el is not None:
            ws_id = el.WorksetId
            if ws_id is not None and get_id_val(ws_id) != -1:
                original_worksets[eid] = ws_id

    if original_worksets:
        updater = WorksetPreserveUpdater(updater_id, original_worksets)
        updater.precompute(doc)

        sys._pynakhla_updater = updater

        try:
            # Register updater as optional
            UpdaterRegistry.RegisterUpdater(updater, True)

            # Trigger only on new instances of the selected categories
            element_filter = ElementIsElementTypeFilter(True)  # inverted = instances
            cat_vals = updater.category_ids()
            if cat_vals:
                cat_ids = List[ElementId]([make_id(v) for v in cat_vals])
                element_filter = LogicalAndFilter(
                    element_filter, ElementMulticategoryFilter(cat_ids)
                )
            UpdaterRegistry.AddTrigger(
                updater_id,
                doc,
                element_filter,
                Element.GetChangeTypeElementAddition()
            )

            # Start cleanup watcher (switches off when Copy ends)
            CleanupWatcher(uiapp, updater_id, updater)
        except Exception as e:
            forms.alert(
                "Could not register workset updater:\n{}".format(e),
                title="Registration Warning"
            )
            traceback.print_exc()

# 5. Launch native Revit Copy command
try:
    copy_cmd_id = RevitCommandId.LookupPostableCommandId(PostableCommand.Copy)
    if uiapp.CanPostCommand(copy_cmd_id):
        uiapp.PostCommand(copy_cmd_id)
    else:
        if getattr(sys, "_pynakhla_cleanup", None) is not None:
            sys._pynakhla_cleanup.cleanup()
        forms.alert(
            "Revit cannot launch the Copy command in the current view/context.\n"
            "Please make sure your selection is valid and you are in a standard model view.",
            title="Cannot Copy"
        )
except Exception as e:
    if getattr(sys, "_pynakhla_cleanup", None) is not None:
        sys._pynakhla_cleanup.cleanup()
    forms.alert(
        "Failed to launch native Copy command:\n{}".format(e),
        title="Instant Copy Error"
    )
    traceback.print_exc()
