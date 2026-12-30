# -*- coding: utf-8 -*-
__title__   = "Multi-Slice"
__doc__     = """Version = 1.2
Date    = 18.11.2026
______________________
Description:

Splits pre-selected electrical conduits or cable trays between two picked points
(Start and End) and removes the segment between them. Fittings left fully
disconnected inside the gap are cleaned up automatically.

______________________
How-To:

1. Pre-select one or more conduits or cable trays in the model
   (or run the tool with nothing selected and pick them).
2. Click the Multi-Slice button.
3. Pick the Start point and End point along the run(s).
4. The conduits/cable trays are sliced at both points and the middle section
   is deleted. Orphaned elbows/couplings inside the gap are deleted too.
5. One Ctrl+Z undoes the whole operation.

______________________
Last Updates:
- [18.11.2026] v1.2 Re-attach far-end fitting after split (regenerate fix),
                    orphan fitting cleanup, TransactionGroup single undo,
                    workshared / group / family-doc checks.

______________________
Author: Mina Nabil Nakhla"""

# ╦╔╦╗╔═╗╔═╗╦═╗╔╦╗╔═╗
# ║║║║╠═╝║ ║╠╦╝ ║ ╚═╗
# ╩╩ ╩╩  ╚═╝╩╚═ ╩ ╚═╝
#==================================================
import clr
clr.AddReference('System')
from System.Collections.Generic import List

from Autodesk.Revit.DB import (
    XYZ, Line, Plane, SketchPlane, LocationCurve,
    BuiltInCategory, BuiltInParameter, ElementId,
    ElementTransformUtils, Transaction, TransactionGroup,
    WorksharingUtils, CheckoutStatus
)
from Autodesk.Revit.DB.Electrical import Conduit, CableTray
from Autodesk.Revit.UI.Selection import ISelectionFilter, ObjectType
from Autodesk.Revit.Exceptions import OperationCanceledException

from pyrevit import revit, forms

# ╦  ╦╔═╗╦═╗╦╔═╗╔╗ ╦  ╔═╗╔═╗
# ╚╗╔╝╠═╣╠╦╝║╠═╣╠╩╗║  ║╣ ╚═╗
#  ╚╝ ╩ ╩╩╚═╩╩ ╩╚═╝╩═╝╚═╝╚═╝
#==================================================
doc   = revit.doc
uidoc = revit.uidoc

TOOL_NAME       = "Multi-Slice"
MIN_SEGMENT_LEN = 0.005   # ft (~1.5 mm) - below this a remaining piece is dropped
CONN_TOL        = 0.02    # ft (~6 mm)   - connector match tolerance

ALLOWED_CAT_IDS = set([
    int(BuiltInCategory.OST_Conduit),
    int(BuiltInCategory.OST_CableTray)
])

FITTING_CAT_IDS = set([
    int(BuiltInCategory.OST_ConduitFitting),
    int(BuiltInCategory.OST_CableTrayFitting)
])


# ╔═╗╦ ╦╔╗╔╔═╗╔╦╗╦╔═╗╔╗╔╔═╗
# ╠╣ ║ ║║║║║   ║ ║║ ║║║║╚═╗
# ╚  ╚═╝╝╚╝╚═╝ ╩ ╩╚═╝╝╚╝╚═╝
#==================================================
def get_id_value(elem_or_id):
    """Integer ID value, compatible with Revit 2023 (IntegerValue) and 2024+ (Value)."""
    if elem_or_id is None:
        return None
    if hasattr(elem_or_id, "Id"):
        elem_or_id = elem_or_id.Id
    if hasattr(elem_or_id, "Value"):
        return int(elem_or_id.Value)
    if hasattr(elem_or_id, "IntegerValue"):
        return int(elem_or_id.IntegerValue)
    return int(elem_or_id)


def get_cat_id_value(elem):
    """Category ID as a plain int, or None."""
    try:
        if elem is None or elem.Category is None:
            return None
        return get_id_value(elem.Category.Id)
    except Exception:
        return None


def get_connector_manager(elem):
    """ConnectorManager for MEP curves and MEP family instances (fittings)."""
    try:
        cm = getattr(elem, "ConnectorManager", None)
        if cm is not None:
            return cm
    except Exception:
        pass
    try:
        mep = getattr(elem, "MEPModel", None)
        if mep is not None:
            return mep.ConnectorManager
    except Exception:
        pass
    return None


def is_editable(elem):
    """False if the element is pinned, in a group or owned by another user."""
    if elem.Pinned:
        return False
    if elem.GroupId is not None and elem.GroupId != ElementId.InvalidElementId:
        return False
    if doc.IsWorkshared:
        try:
            status = WorksharingUtils.GetCheckoutStatus(doc, elem.Id)
            if status == CheckoutStatus.OwnedByOtherUser:
                return False
        except Exception:
            pass
    return True


def ensure_active_workplane(view):
    """Gives the active view a SketchPlane so PickPoint() works. Needs an open transaction."""
    if view.SketchPlane is not None:
        return True
    try:
        origin = view.Origin
        normal = view.ViewDirection
        if normal.GetLength() < 1e-6:
            normal = XYZ.BasisZ
        plane = Plane.CreateByNormalAndOrigin(normal.Normalize(), origin)
        view.SketchPlane = SketchPlane.Create(doc, plane)
        return True
    except Exception:
        return False


def get_connector_at_point(elem, pt, tol=CONN_TOL):
    """Connector on elem closest to pt within tolerance."""
    cm = get_connector_manager(elem)
    if cm is None:
        return None
    best_conn = None
    best_dist = tol
    for c in cm.Connectors:
        try:
            d = c.Origin.DistanceTo(pt)
        except Exception:
            continue
        if d <= best_dist:
            best_dist = d
            best_conn = c
    return best_conn


def external_refs_of(conn, owner_id_val):
    """Connectors attached to conn that belong to other elements."""
    refs = []
    if conn is None or not conn.IsConnected:
        return refs
    for ref in list(conn.AllRefs):
        try:
            if ref.Owner and get_id_value(ref.Owner) != owner_id_val:
                refs.append(ref)
        except Exception:
            pass
    return refs


def remember_fittings(refs, fitting_ids):
    """Adds fitting owners of the given connectors to fitting_ids {int: ElementId}."""
    for ref in refs:
        try:
            owner = ref.Owner
            if owner is not None and get_cat_id_value(owner) in FITTING_CAT_IDS:
                fitting_ids[get_id_value(owner)] = owner.Id
        except Exception:
            pass


def disconnect_end_at_point(elem, pt, fitting_ids):
    """Disconnects everything attached to elem at pt. Returns the detached connectors."""
    conn = get_connector_at_point(elem, pt)
    refs = external_refs_of(conn, get_id_value(elem))
    for ref in refs:
        try:
            conn.DisconnectFrom(ref)
        except Exception:
            pass
    remember_fittings(refs, fitting_ids)
    return refs


def connect_end_to_refs(elem, pt, external_refs):
    """Connects elem's connector at pt to the given connectors. Call after Regenerate()."""
    if not external_refs:
        return
    conn = get_connector_at_point(elem, pt)
    if conn is None:
        return
    for ref in external_refs:
        try:
            if ref and ref.Owner and ref.Owner.IsValidObject and not ref.IsConnectedTo(conn):
                conn.ConnectTo(ref)
        except Exception:
            pass


def closest_param_on_line(ray_origin, ray_dir, line_p0, line_dir):
    """
    Parameter t on the infinite line (line_p0 + t*line_dir) closest to the
    view ray (ray_origin + s*ray_dir). line_dir and ray_dir are unit vectors.
    """
    w0 = line_p0 - ray_origin
    a = line_dir.DotProduct(line_dir)
    b = line_dir.DotProduct(ray_dir)
    c = ray_dir.DotProduct(ray_dir)
    d = line_dir.DotProduct(w0)
    e = ray_dir.DotProduct(w0)

    denom = a * c - b * b
    if abs(denom) < 1e-9:
        # Element runs parallel to the view direction - plain projection
        return line_dir.DotProduct(ray_origin - line_p0)
    return (b * e - c * d) / denom


def clear_mark(elem):
    """Clears Mark on a cloned piece only, to avoid duplicate-Mark warnings."""
    p = elem.get_Parameter(BuiltInParameter.ALL_MODEL_MARK)
    if p and not p.IsReadOnly:
        try:
            p.Set("")
        except Exception:
            pass


def slice_element(elem, pt1, pt2, view_dir, fitting_ids):
    """
    Removes the part of elem between pt1 and pt2 (projected along view_dir).
    Returns True if the element was modified or deleted.
    """
    loc = elem.Location
    if not isinstance(loc, LocationCurve):
        return False
    curve = loc.Curve
    if not isinstance(curve, Line):
        return False

    p0 = curve.GetEndPoint(0)
    p1 = curve.GetEndPoint(1)
    total_len = p0.DistanceTo(p1)
    if total_len < MIN_SEGMENT_LEN:
        return False

    line_dir = (p1 - p0).Normalize()

    t1 = closest_param_on_line(pt1, view_dir, p0, line_dir)
    t2 = closest_param_on_line(pt2, view_dir, p0, line_dir)
    t_min, t_max = min(t1, t2), max(t1, t2)

    # Cut window misses this element
    if t_max <= 0.0 or t_min >= total_len:
        return False

    cut_start = max(0.0, t_min)
    cut_end   = min(total_len, t_max)

    keep_left  = cut_start > MIN_SEGMENT_LEN
    keep_right = (total_len - cut_end) > MIN_SEGMENT_LEN

    # Case 1: window inside the element -> original = left piece, copy = right piece
    if keep_left and keep_right:
        left_end_pt    = p0 + line_dir * cut_start
        right_start_pt = p0 + line_dir * cut_end

        p1_refs = disconnect_end_at_point(elem, p1, fitting_ids)
        loc.Curve = Line.CreateBound(p0, left_end_pt)

        copied_ids = ElementTransformUtils.CopyElements(
            doc, List[ElementId]([elem.Id]), XYZ.Zero
        )
        if copied_ids is None or copied_ids.Count == 0:
            return True

        right_seg = doc.GetElement(list(copied_ids)[0])
        if right_seg is None or not isinstance(right_seg.Location, LocationCurve):
            return True

        clear_mark(right_seg)
        right_seg.Location.Curve = Line.CreateBound(right_start_pt, p1)

        # Connector origins only move after regeneration; without this the
        # connector at p1 is not found and the far fitting stays detached.
        doc.Regenerate()
        connect_end_to_refs(right_seg, p1, p1_refs)
        return True

    # Case 2: only the left piece remains
    if keep_left:
        disconnect_end_at_point(elem, p1, fitting_ids)
        loc.Curve = Line.CreateBound(p0, p0 + line_dir * cut_start)
        return True

    # Case 3: only the right piece remains
    if keep_right:
        disconnect_end_at_point(elem, p0, fitting_ids)
        loc.Curve = Line.CreateBound(p0 + line_dir * cut_end, p1)
        return True

    # Case 4: whole element inside the window -> delete it
    cm = get_connector_manager(elem)
    if cm is not None:
        elem_id_val = get_id_value(elem)
        for c in cm.Connectors:
            remember_fittings(external_refs_of(c, elem_id_val), fitting_ids)
    doc.Delete(elem.Id)
    return True


def delete_orphan_fittings(fitting_ids):
    """Deletes touched fittings that no longer have any connection."""
    deleted = 0
    for fid in fitting_ids.values():
        f = doc.GetElement(fid)
        if f is None or not f.IsValidObject or not is_editable(f):
            continue
        cm = get_connector_manager(f)
        if cm is None:
            continue
        if any(c.IsConnected for c in cm.Connectors):
            continue
        try:
            doc.Delete(f.Id)
            deleted += 1
        except Exception:
            pass
    return deleted


def collect_targets():
    """Pre-selected conduits/cable trays, or prompt the user to pick them."""
    targets = []
    for eid in uidoc.Selection.GetElementIds():
        elem = doc.GetElement(eid)
        if isinstance(elem, (Conduit, CableTray)):
            targets.append(elem)
    if targets:
        return targets

    try:
        refs = uidoc.Selection.PickObjects(
            ObjectType.Element,
            RacewaySelectionFilter(),
            "Select Conduits or Cable Trays to Multi-Slice, then click Finish"
        )
    except OperationCanceledException:
        return []
    for ref in refs:
        elem = doc.GetElement(ref.ElementId)
        if isinstance(elem, (Conduit, CableTray)):
            targets.append(elem)
    return targets


# ╔═╗╦  ╔═╗╔═╗╔═╗╔═╗╔═╗
# ║  ║  ╠═╣╚═╗╚═╗║╣ ╚═╗
# ╚═╝╩═╝╩ ╩╚═╝╚═╝╚═╝╚═╝
#==================================================
class RacewaySelectionFilter(ISelectionFilter):
    """Allows selecting electrical conduits and cable trays only."""
    def AllowElement(self, elem):
        return get_cat_id_value(elem) in ALLOWED_CAT_IDS

    def AllowReference(self, ref, pt):
        return False


# ╔╦╗╔═╗╦╔╗╔
# ║║║╠═╣║║║║
# ╩ ╩╩ ╩╩╝╚╝
#==================================================
def main():
    if doc.IsFamilyDocument:
        forms.alert("Multi-Slice works in project documents only.", exitscript=True)

    active_view = doc.ActiveView

    # 1. Targets
    target_elements = collect_targets()
    if not target_elements:
        return

    view_dir = active_view.ViewDirection
    view_dir = XYZ.BasisZ if view_dir.GetLength() < 1e-6 else view_dir.Normalize()

    sliced_count   = 0
    skipped_count  = 0
    fittings_count = 0

    # 2. Everything below is one Undo step
    tg = TransactionGroup(doc, "Multi-Slice Conduits / Trays")
    tg.Start()
    try:
        # 2a. Work plane (rolled back with the group if the user cancels)
        if active_view.SketchPlane is None:
            t = Transaction(doc, "Set Work Plane")
            t.Start()
            ensure_active_workplane(active_view)
            t.Commit()

        # 2b. Pick points
        try:
            pt1 = uidoc.Selection.PickPoint("Multi-Slice: Pick START point of cut")
            pt2 = uidoc.Selection.PickPoint("Multi-Slice: Pick END point of cut")
        except OperationCanceledException:
            tg.RollBack()
            return
        except Exception as ex:
            tg.RollBack()
            forms.alert("Could not pick points in this view.\nDetails: {}".format(ex))
            return

        if pt1.DistanceTo(pt2) < MIN_SEGMENT_LEN:
            tg.RollBack()
            forms.alert("Start and End points are too close together.")
            return

        # 2c. Slice
        fitting_ids = {}
        t = Transaction(doc, "Multi-Slice")
        t.Start()
        try:
            for elem in target_elements:
                if not elem.IsValidObject:
                    continue
                if not is_editable(elem):
                    skipped_count += 1
                    continue
                if slice_element(elem, pt1, pt2, view_dir, fitting_ids):
                    sliced_count += 1

            if fitting_ids:
                doc.Regenerate()
                fittings_count = delete_orphan_fittings(fitting_ids)
            t.Commit()
        except Exception:
            if t.HasStarted() and not t.HasEnded():
                t.RollBack()
            raise

        tg.Assimilate()

    except Exception as ex:
        if tg.HasStarted() and not tg.HasEnded():
            tg.RollBack()
        forms.alert("Multi-Slice failed, nothing was changed.\nDetails: {}".format(ex))
        return

    uidoc.Selection.SetElementIds(List[ElementId]())

    msg = "Sliced {} element(s).".format(sliced_count)
    if fittings_count:
        msg += " Removed {} orphan fitting(s).".format(fittings_count)
    if skipped_count:
        msg += " Skipped {} (pinned / in group / owned by others).".format(skipped_count)

    forms.toast(msg, title=TOOL_NAME, appid="pyNakhla")


if __name__ == '__main__':
    main()