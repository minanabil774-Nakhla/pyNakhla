# -*- coding: utf-8 -*-
__title__   = "Multi-Trim"
__doc__     = """Version = 1.0
Date    = 18.11.2026
______________________
Description:

Trims / extends two sets of conduits (or cable trays) to their intersections
and places elbow fittings - a multi-run version of Revit's Trim/Extend to Corner.
Runs are paired automatically from the inside of the bend outwards, so
parallel bundles turn the corner as neatly nested elbows.

______________________
How-To:

1. Select the FIRST set of conduits (or pre-select them before clicking).
2. Click Multi-Trim (if nothing was pre-selected, pick Set A and click Finish).
3. Pick the SECOND set of conduits and click Finish.
4. Each pair is trimmed/extended to its corner and an elbow is placed.
5. One Ctrl+Z undoes the whole operation.

Notes:
- Both sets need the same number of runs; extras are left untouched.
- Paired runs must lie in the same plane (same elevation for plan bends,
  same vertical plane for risers) and have matching sizes.
- The elbow family comes from the conduit / cable tray type routing
  (Type Properties > Bend / Horizontal Bend).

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
    XYZ, Line, LocationCurve, BuiltInCategory, ElementId,
    Transaction, TransactionGroup, SubTransaction,
    WorksharingUtils, CheckoutStatus,
    IFailuresPreprocessor, FailureProcessingResult, FailureSeverity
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

TOOL_NAME     = "Multi-Trim"
FT_TO_MM      = 304.8
MIN_LEN       = 0.01    # ft  - minimum remaining run length
COPLANAR_TOL  = 0.01    # ft  (~3 mm) - max gap between paired centerlines
CONN_TOL      = 0.02    # ft  (~6 mm) - connector match tolerance
MIN_SIN_ANGLE = 0.035   # ~2 deg - below this runs are treated as parallel

RACEWAY_CAT_IDS = set([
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
class PairError(Exception):
    """Raised when a single pair cannot be trimmed; reported to the user."""
    pass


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
            if WorksharingUtils.GetCheckoutStatus(doc, elem.Id) == CheckoutStatus.OwnedByOtherUser:
                return False
        except Exception:
            pass
    return True


def get_line(elem):
    """Straight centerline of a conduit / cable tray, or None."""
    loc = elem.Location
    if not isinstance(loc, LocationCurve):
        return None
    crv = loc.Curve
    if not isinstance(crv, Line):
        return None
    return crv


def midpoint(elem):
    crv = get_line(elem)
    return (crv.GetEndPoint(0) + crv.GetEndPoint(1)) * 0.5


def direction(elem):
    crv = get_line(elem)
    return (crv.GetEndPoint(1) - crv.GetEndPoint(0)).Normalize()


def closest_points(p, u, q, v):
    """
    Closest points between infinite lines p + s*u and q + t*v (u, v unit).
    Returns (point_on_first, point_on_second) or None if parallel.
    """
    w0 = p - q
    a = u.DotProduct(u)
    b = u.DotProduct(v)
    c = v.DotProduct(v)
    d = u.DotProduct(w0)
    e = v.DotProduct(w0)
    denom = a * c - b * b
    if abs(denom) < MIN_SIN_ANGLE * MIN_SIN_ANGLE:
        return None
    s = (b * e - c * d) / denom
    t = (a * e - b * d) / denom
    return p + u * s, q + v * t


def get_connector_at_point(elem, pt, tol=CONN_TOL):
    """Connector on elem closest to pt within tolerance."""
    cm = get_connector_manager(elem)
    if cm is None:
        return None
    best, best_d = None, tol
    for c in cm.Connectors:
        try:
            d = c.Origin.DistanceTo(pt)
        except Exception:
            continue
        if d <= best_d:
            best, best_d = c, d
    return best


def disconnect_end(elem, pt, fitting_ids):
    """Disconnects everything attached to elem at pt; remembers detached fittings."""
    conn = get_connector_at_point(elem, pt)
    if conn is None or not conn.IsConnected:
        return
    own_id = get_id_value(elem)
    for ref in list(conn.AllRefs):
        try:
            owner = ref.Owner
            if owner is None or get_id_value(owner) == own_id:
                continue
            conn.DisconnectFrom(ref)
            if get_cat_id_value(owner) in FITTING_CAT_IDS:
                fitting_ids[get_id_value(owner)] = owner.Id
        except Exception:
            pass


def delete_orphan_fittings(fitting_ids):
    """Deletes previously attached fittings that are now completely unconnected."""
    deleted = 0
    for fid in fitting_ids.values():
        f = doc.GetElement(fid)
        if f is None or not f.IsValidObject or not is_editable(f):
            continue
        cm = get_connector_manager(f)
        if cm is None or any(c.IsConnected for c in cm.Connectors):
            continue
        try:
            doc.Delete(f.Id)
            deleted += 1
        except Exception:
            pass
    return deleted


def outward_dir(elems, corner):
    """
    Unit vector along the set's direction pointing from the corner towards
    the bodies of the runs (the side that is kept).
    """
    d = direction(elems[0])
    total = 0.0
    for e in elems:
        total += (midpoint(e) - corner).DotProduct(d)
    return d if total >= 0 else d.Negate()


def pair_sets(set_a, set_b):
    """
    Pairs runs from the inside of the bend outwards so elbows nest.
    Inner run of A = furthest towards B's kept side, and vice versa.
    """
    res = closest_points(midpoint(set_a[0]), direction(set_a[0]),
                         midpoint(set_b[0]), direction(set_b[0]))
    if res is None:
        raise PairError("Set A and Set B are parallel - nothing to trim to.")
    corner = (res[0] + res[1]) * 0.5

    out_a = outward_dir(set_a, corner)
    out_b = outward_dir(set_b, corner)

    sorted_a = sorted(set_a, key=lambda e: midpoint(e).DotProduct(out_b), reverse=True)
    sorted_b = sorted(set_b, key=lambda e: midpoint(e).DotProduct(out_a), reverse=True)
    return list(zip(sorted_a, sorted_b))


def retarget_run(elem, corner, fitting_ids):
    """Keeps the end of elem farthest from corner and moves the other end to corner."""
    crv = get_line(elem)
    e0, e1 = crv.GetEndPoint(0), crv.GetEndPoint(1)
    if e0.DistanceTo(corner) >= e1.DistanceTo(corner):
        far, near = e0, e1
        new_line = (far, corner)
    else:
        far, near = e1, e0
        new_line = (corner, far)

    if far.DistanceTo(corner) < MIN_LEN:
        raise PairError("run {} would be too short".format(get_id_value(elem)))

    # The kept end must stay on the same side of the corner
    if (far - corner).DotProduct(far - near) <= 0:
        raise PairError("run {} lies past the corner".format(get_id_value(elem)))

    disconnect_end(elem, near, fitting_ids)
    elem.Location.Curve = Line.CreateBound(new_line[0], new_line[1])


def trim_pair(a, b, fitting_ids):
    """Trims/extends a and b to their intersection and adds an elbow."""
    if get_cat_id_value(a) != get_cat_id_value(b):
        raise PairError("cannot join a conduit to a cable tray")

    la, lb = get_line(a), get_line(b)
    if la is None or lb is None:
        raise PairError("only straight runs are supported")

    res = closest_points(la.GetEndPoint(0), direction(a), lb.GetEndPoint(0), direction(b))
    if res is None:
        raise PairError("runs are parallel")

    gap = res[0].DistanceTo(res[1])
    if gap > COPLANAR_TOL:
        raise PairError("runs are not in the same plane (offset {:.0f} mm)".format(gap * FT_TO_MM))

    corner = (res[0] + res[1]) * 0.5

    retarget_run(a, corner, fitting_ids)
    retarget_run(b, corner, fitting_ids)

    # Connector origins only update after regeneration
    doc.Regenerate()

    ca = get_connector_at_point(a, corner)
    cb = get_connector_at_point(b, corner)
    if ca is None or cb is None:
        raise PairError("could not find end connectors at the corner")

    try:
        doc.Create.NewElbowFitting(ca, cb)
    except Exception as ex:
        raise PairError("elbow failed - check sizes and the type's Bend fitting ({})".format(ex))


# ╔═╗╦  ╔═╗╔═╗╔═╗╔═╗╔═╗
# ║  ║  ╠═╣╚═╗╚═╗║╣ ╚═╗
# ╚═╝╩═╝╩ ╩╚═╝╚═╝╚═╝╚═╝
#==================================================
class RacewaySelectionFilter(ISelectionFilter):
    """Conduits / cable trays, optionally excluding already chosen ids."""
    def __init__(self, exclude_ids=None):
        self.exclude = exclude_ids or set()

    def AllowElement(self, elem):
        if get_cat_id_value(elem) not in RACEWAY_CAT_IDS:
            return False
        return get_id_value(elem) not in self.exclude

    def AllowReference(self, ref, pt):
        return False


class WarningSwallower(IFailuresPreprocessor):
    """Suppresses warning dialogs (e.g. short segments) during the transaction."""
    def PreprocessFailures(self, failures_accessor):
        for f in failures_accessor.GetFailureMessages():
            if f.GetSeverity() == FailureSeverity.Warning:
                failures_accessor.DeleteWarning(f)
        return FailureProcessingResult.Continue


# ╔╦╗╔═╗╦╔╗╔
# ║║║╠═╣║║║║
# ╩ ╩╩ ╩╩╝╚╝
#==================================================
def filter_valid(elems):
    return [e for e in elems
            if isinstance(e, (Conduit, CableTray)) and get_line(e) is not None]


def pick_set(prompt, exclude_ids=None):
    try:
        refs = uidoc.Selection.PickObjects(
            ObjectType.Element, RacewaySelectionFilter(exclude_ids), prompt
        )
    except OperationCanceledException:
        return None
    return filter_valid([doc.GetElement(r.ElementId) for r in refs])


def main():
    if doc.IsFamilyDocument:
        forms.alert("Multi-Trim works in project documents only.", exitscript=True)

    # 1. Set A (pre-selection or pick)
    set_a = filter_valid([doc.GetElement(i) for i in uidoc.Selection.GetElementIds()])
    if not set_a:
        set_a = pick_set("Multi-Trim: Select FIRST set of conduits / trays, then Finish")
        if set_a is None:
            return
    if not set_a:
        forms.alert("No straight conduits or cable trays in the first set.", exitscript=True)

    # 2. Set B
    exclude = set(get_id_value(e) for e in set_a)
    set_b = pick_set("Multi-Trim: Select SECOND set of conduits / trays, then Finish", exclude)
    if set_b is None:
        return
    if not set_b:
        forms.alert("No straight conduits or cable trays in the second set.", exitscript=True)

    # 3. Editability
    locked = [e for e in set_a + set_b if not is_editable(e)]
    if locked:
        forms.alert(
            "{} selected run(s) are pinned, in a group or owned by another user.\n"
            "Unlock them and try again.".format(len(locked)),
            exitscript=True
        )

    # 4. Pairing
    try:
        pairs = pair_sets(set_a, set_b)
    except PairError as ex:
        forms.alert(str(ex), exitscript=True)

    unpaired = abs(len(set_a) - len(set_b))

    # 5. Trim + elbows (single undo)
    done, failures, fittings_removed = 0, [], 0
    fitting_ids = {}

    tg = TransactionGroup(doc, "Multi-Trim Conduits / Trays")
    tg.Start()
    try:
        t = Transaction(doc, "Multi-Trim")
        opts = t.GetFailureHandlingOptions()
        opts.SetFailuresPreprocessor(WarningSwallower())
        t.SetFailureHandlingOptions(opts)
        t.Start()
        try:
            for idx, (a, b) in enumerate(pairs, 1):
                st = SubTransaction(doc)
                st.Start()
                try:
                    trim_pair(a, b, fitting_ids)
                    st.Commit()
                    done += 1
                except Exception as ex:
                    st.RollBack()
                    failures.append("Pair {} ({} / {}): {}".format(
                        idx, get_id_value(a), get_id_value(b), ex))

            if fitting_ids:
                doc.Regenerate()
                fittings_removed = delete_orphan_fittings(fitting_ids)
            t.Commit()
        except Exception:
            if t.HasStarted() and not t.HasEnded():
                t.RollBack()
            raise
        tg.Assimilate()
    except Exception as ex:
        if tg.HasStarted() and not tg.HasEnded():
            tg.RollBack()
        forms.alert("Multi-Trim failed, nothing was changed.\nDetails: {}".format(ex))
        return

    uidoc.Selection.SetElementIds(List[ElementId]())

    msg = "Joined {} of {} pair(s) with elbows.".format(done, len(pairs))
    if fittings_removed:
        msg += " Removed {} old fitting(s).".format(fittings_removed)
    if unpaired:
        msg += " {} run(s) left unpaired.".format(unpaired)
    forms.toast(msg, title=TOOL_NAME, appid="pyNakhla")

    if failures:
        forms.alert("Some pairs were skipped:\n\n" + "\n".join(failures),
                    title=TOOL_NAME)


if __name__ == '__main__':
    main()
