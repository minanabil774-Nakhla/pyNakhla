# -*- coding: utf-8 -*-
"""Pivot tools: hinge at a bend, rotate a selected part, roll a straight run.

All three share one engine:
1. a *target*: the set of tray elements that turns, plus its *boundaries*
   (where it is joined to the rest of the network);
2. *apply*: delete the boundary fittings, rotate the set, then rebuild every
   boundary joint (bend / union) and check it is really connected.

If a joint cannot be rebuilt the whole action is undone, unless the user
ticked "keep result" - then the joint is left as a reported gap.
Nothing here changes the model until apply().
"""
from __future__ import division
import math

from Autodesk.Revit import DB
from Autodesk.Revit.DB import ElementId, ElementTransformUtils
from Autodesk.Revit.UI.Selection import ISelectionFilter
from System.Collections.Generic import List

from nakhla_tray import geometry as geo
from nakhla_tray import revit_ops as ro
from nakhla_tray.errors import Report, TrayError

HINGE, PART, ROLL = "Hinge", "Rotate part", "Roll"
MAX_ELEMENTS = 5000
Z = (0.0, 0.0, 1.0)


def _cat_value(element):
    try:
        return ro.id_value(element.Category.Id)
    except Exception:
        return None


TRAY_CAT = int(DB.BuiltInCategory.OST_CableTray)
FIT_CAT = int(DB.BuiltInCategory.OST_CableTrayFitting)


def is_tray(e):
    return e is not None and _cat_value(e) == TRAY_CAT


def is_fitting(e):
    return e is not None and _cat_value(e) == FIT_CAT


def is_tray_part(e):
    return is_tray(e) or is_fitting(e)


def ends(e):
    manager = ro._connector_manager(e)
    if manager is None:
        return []
    return [c for c in manager.Connectors if c.ConnectorType == DB.ConnectorType.End]


def links(conn):
    """Connectors physically joined to conn (other elements only)."""
    out = []
    if not conn.IsConnected:
        return out
    for ref in conn.AllRefs:
        try:
            if ref.Owner.Id == conn.Owner.Id:
                continue
            if ref.ConnectorType not in (DB.ConnectorType.End, DB.ConnectorType.Curve, DB.ConnectorType.Physical):
                continue
            out.append(ref)
        except Exception:
            continue
    return out


def out_dir(conn):
    z = conn.CoordinateSystem.BasisZ
    return (z.X, z.Y, z.Z)


def key(element_id):
    return ro.id_value(element_id)


class TrayPartFilter(ISelectionFilter):
    def __init__(self, fittings_only=False):
        self.fittings_only = fittings_only

    def AllowElement(self, element):
        return is_fitting(element) if self.fittings_only else is_tray_part(element)

    def AllowReference(self, reference, point):
        return False


# -- the set that turns and where it is joined --------------------------------------

class Boundary(object):
    """A joint between the turning set and the rest.

    kind: 'rebuild' (fitting deleted, then rebuilt between two tray ends),
          'direct'  (tray joined straight to tray, disconnected then rejoined),
          'cut'     (tee / equipment / other: disconnected, cannot be rebuilt).
    outside / inside: (element id, point mm, out direction) of the two free
    ends that will be joined again. inside moves with the rotation.
    """

    def __init__(self, kind, delete_id=None, outside=None, inside=None, cut_pair=None, note=u""):
        self.kind = kind
        self.delete_id = delete_id
        self.outside = outside
        self.inside = inside
        self.cut_pair = cut_pair            # (connector, connector) to disconnect
        self.note = note

    def corner(self):
        if self.outside is None or self.inside is None:
            return None
        return geo.closest_meeting_point(self.outside[1], self.outside[2], self.inside[1], self.inside[2])


class Target(object):
    def __init__(self, mode):
        self.mode = mode
        self.ids = set()                 # element id values that rotate
        self.boundaries = []
        self.segments = []               # snapshot for previews: (p0, p1, w, h) mm
        self.fittings = []               # (centre mm, size mm)
        self.axes = []                   # [(name, origin mm, direction)]
        self.pivots = []                 # [(name, origin mm)] - Rotate part only
        self.description = u""
        self.hinge_id = None
        self.picked = None               # picked pivot point (mm)
        self.level_roll = False          # Roll of level trays: slope, roll, level again

    def axis(self, name, pivot_name=None):
        """(origin, direction) for the chosen axis / pivot."""
        for n, origin, direction in self.axes:
            if n == name:
                if self.mode == PART and pivot_name:
                    origin = self.pivot(pivot_name) or origin
                return origin, direction
        raise TrayError(u"Choose an axis.", "axis")

    def pivot(self, name):
        if name == u"Picked point":
            if self.picked is None:
                raise TrayError(u"Click 'Pick point' first, or choose another pivot.", "pivot")
            return self.picked
        for n, origin in self.pivots:
            if n == name:
                return origin
        return None

    def blockers(self, direction, angle):
        """Reasons Revit will refuse this turn - checked before anything changes."""
        out = []
        if self.mode == ROLL and self.level_roll:
            if not geo.is_quarter_turn(angle):
                out.append(u"A level tray can only be rolled in 90 deg steps (90, 180, -90): Revit lays it "
                           u"flat again at other angles. Risers and sloped trays can roll at any angle.")
            return out
        rolled = [s for s in self.segments
                  if geo.rolls_level_tray(geo.sub(s[1], s[0]), direction, angle)]
        if rolled:
            out.append(u"{} level tray(s) would be rolled by this turn, which Revit does not allow. "
                       u"Use Roll (90 deg steps) for those trays, or turn about a vertical axis / tilt instead."
                       .format(len(rolled)))
        return out

    def predict(self, origin, direction, angle):
        """[(boundary, ok, kind, reason)] after turning by angle (deg)."""
        out = []
        for b in self.boundaries:
            if b.kind == "cut":
                out.append((b, False, u"cut", b.note))
                continue
            in_p = geo.rotate_point(b.inside[1], origin, direction, angle)
            in_d = geo.rotate_vec(b.inside[2], direction, angle)
            ok, kind, why = geo.predict_join(b.outside[1], b.outside[2], in_p, in_d)
            out.append((b, ok, kind, why))
        return out


def _snapshot(doc, target):
    target.segments, target.fittings = [], []
    for v in target.ids:
        e = doc.GetElement(_eid(v))
        if e is None:
            continue
        if is_tray(e):
            curve = e.Location.Curve
            w = e.get_Parameter(DB.BuiltInParameter.RBS_CABLETRAY_WIDTH_PARAM).AsDouble()
            h = e.get_Parameter(DB.BuiltInParameter.RBS_CABLETRAY_HEIGHT_PARAM).AsDouble()
            target.segments.append((ro.to_mm(curve.GetEndPoint(0)), ro.to_mm(curve.GetEndPoint(1)),
                                    geo.ft_to_mm(w), geo.ft_to_mm(h)))
        else:
            cs = [c.Origin for c in ends(e)]
            if cs:
                centre = ro.to_mm(DB.XYZ(sum(p.X for p in cs) / len(cs), sum(p.Y for p in cs) / len(cs),
                                         sum(p.Z for p in cs) / len(cs)))
                size = max([geo.ft_to_mm(c.Width) for c in ends(e) if c.Shape == DB.ConnectorProfileType.Rectangular] or [200.0])
                target.fittings.append((centre, size))


def _eid(value):
    try:
        return ElementId(System_Int64(value))
    except Exception:
        return ElementId(int(value))


def System_Int64(value):
    from System import Int64
    return Int64(value)


def _side(doc, start, blocked, limit=MAX_ELEMENTS):
    """All tray parts reachable from start without passing blocked ids."""
    seen = set()
    stack = [start]
    while stack:
        e = stack.pop()
        k = key(e.Id)
        if k in seen or k in blocked:
            continue
        seen.add(k)
        if len(seen) > limit:
            raise TrayError(u"More than {} connected elements - select a smaller part.".format(limit))
        for c in ends(e):
            for ref in links(c):
                o = ref.Owner
                if is_tray_part(o) and key(o.Id) not in seen and key(o.Id) not in blocked:
                    stack.append(o)
    return seen


def _find_boundaries(doc, ids):
    """Work out the joints between the set and everything else.

    May move 2-way fittings that sit on the edge out of the set (they are
    deleted and rebuilt) and pull in fittings that join the set to itself.
    """
    ids = set(ids)
    # pull in fittings whose every joined neighbour is in the set
    changed = True
    while changed:
        changed = False
        for v in list(ids):
            e = doc.GetElement(_eid(v))
            for c in ends(e):
                for ref in links(c):
                    o = ref.Owner
                    if key(o.Id) in ids or not is_fitting(o):
                        continue
                    neighbours = [key(r.Owner.Id) for oc in ends(o) for r in links(oc)]
                    if neighbours and all(n in ids for n in neighbours):
                        ids.add(key(o.Id))
                        changed = True

    boundaries = []
    deleted = set()
    for v in sorted(ids):
        e = doc.GetElement(_eid(v))
        for c in ends(e):
            for ref in links(c):
                o = ref.Owner
                ok_ = key(o.Id)
                if ok_ in ids:
                    continue
                # A: a 2-way fitting outside, between the set and an outside tray
                if is_fitting(o) and len(ends(o)) == 2:
                    if ok_ in deleted:
                        continue
                    other = [oc for oc in ends(o) if oc.Origin.DistanceTo(ref.Origin) > 1e-6]
                    far = links(other[0]) if other else []
                    if far and is_tray_part(far[0].Owner):
                        f = far[0]
                        boundaries.append(Boundary(
                            "rebuild", delete_id=o.Id,
                            outside=(f.Owner.Id, ro.to_mm(f.Origin), out_dir(f)),
                            inside=(e.Id, ro.to_mm(c.Origin), out_dir(c))))
                    else:
                        boundaries.append(Boundary("rebuild", delete_id=o.Id, note=u"free fitting removed"))
                    deleted.add(ok_)
                # B: a 2-way fitting inside the set, joined straight to an outside tray
                elif is_fitting(e) and len(ends(e)) == 2 and is_tray(o):
                    if v in deleted:
                        continue
                    other = [ec for ec in ends(e) if ec.Origin.DistanceTo(c.Origin) > 1e-6]
                    near = links(other[0]) if other else []
                    inside = None
                    if near and key(near[0].Owner.Id) in ids:
                        inside = (near[0].Owner.Id, ro.to_mm(near[0].Origin), out_dir(near[0]))
                    boundaries.append(Boundary(
                        "rebuild", delete_id=e.Id,
                        outside=(o.Id, ro.to_mm(ref.Origin), out_dir(ref)), inside=inside))
                    deleted.add(v)
                # D: tray joined straight to tray
                elif is_tray(e) and is_tray(o):
                    boundaries.append(Boundary(
                        "direct", cut_pair=(c, ref),
                        outside=(o.Id, ro.to_mm(ref.Origin), out_dir(ref)),
                        inside=(e.Id, ro.to_mm(c.Origin), out_dir(c))))
                # C: tee / cross / equipment / anything else
                else:
                    what = u"{} {}".format(o.Category.Name if o.Category else u"element", ok_)
                    boundaries.append(Boundary("cut", cut_pair=(c, ref),
                                               note=u"joined to {} (tee / equipment) - reconnect it by hand".format(what)))
    ids -= deleted
    # a boundary whose inside end was a deleted fitting with nothing behind it
    boundaries = [b for b in boundaries if b.kind != "rebuild" or b.inside is not None or b.outside is None]
    return ids, boundaries


def _check_editable(doc, ids):
    problems = []
    for v in ids:
        e = doc.GetElement(_eid(v))
        why = ro.edit_blocker(doc, e)
        if why:
            problems.append(u"{} {}: {}".format(e.Category.Name if e is not None and e.Category else u"Element", v, why))
    if problems:
        raise TrayError(u"These elements cannot be changed:\n" + u"\n".join(u"- " + p for p in problems[:8]))


# -- building targets ---------------------------------------------------------------

def hinge_target(doc, fitting, swing_element=None):
    if not is_fitting(fitting):
        raise TrayError(u"Pick a cable tray bend (fitting).")
    cs = ends(fitting)
    if len(cs) != 2:
        raise TrayError(u"That fitting has {} ends - pick a bend with 2 ends (not a tee or cross).".format(len(cs)))
    sides = []
    for c in cs:
        ref = links(c)
        if not ref or not is_tray_part(ref[0].Owner):
            raise TrayError(u"One end of this bend is not joined to a tray - nothing to swing there.")
        sides.append((c, ref[0]))
    blocked = {key(fitting.Id)}
    side_sets = [_side(doc, r.Owner, blocked) for _, r in sides]
    if side_sets[0] & side_sets[1]:
        raise TrayError(u"Both sides of this bend are joined again further on (a loop). "
                        u"Use 'Rotate part' instead.")
    lengths = []
    for s in side_sets:
        total = 0.0
        for v in s:
            e = doc.GetElement(_eid(v))
            if is_tray(e):
                total += e.Location.Curve.Length
        lengths.append(total)
    if swing_element is not None:
        k = key(swing_element.Id)
        if k in side_sets[0]:
            swing = 0
        elif k in side_sets[1]:
            swing = 1
        else:
            raise TrayError(u"The element you clicked is not on either side of this bend.")
    else:
        swing = 0 if lengths[0] <= lengths[1] else 1
    fixed = 1 - swing

    target = Target(HINGE)
    target.hinge_id = fitting.Id
    target.ids, target.boundaries = _find_boundaries(doc, side_sets[swing] | set())
    target.ids.discard(key(fitting.Id))
    # the hinge bend itself must be the one rebuilt joint (other cuts = side joined elsewhere)
    f_ref, s_ref = sides[fixed][1], sides[swing][1]
    corner = geo.closest_meeting_point(ro.to_mm(f_ref.Origin), out_dir(f_ref),
                                       ro.to_mm(s_ref.Origin), out_dir(s_ref))
    swing_dir = geo.scale3(out_dir(s_ref), -1.0)          # along the swinging leg, away from the bend
    fixed_dir = geo.scale3(out_dir(f_ref), -1.0)
    tilt = geo.cross3(swing_dir, Z)
    if geo.length(tilt) < 1e-6:
        tilt = geo.cross3(fixed_dir, Z)
    if geo.length(tilt) < 1e-6:
        tilt = (1.0, 0.0, 0.0)
    target.axes = [(u"Vertical (Z)", corner, Z),
                   (u"Tilt up / down", corner, geo.unit(tilt)),
                   (u"Around fixed leg", corner, geo.unit(fixed_dir))]
    n_swing = len(target.ids)
    target.description = u"Hinge at bend {}: {} element(s) swing ({:.1f} m of tray), the other side stays.".format(
        key(fitting.Id), n_swing, geo.ft_to_mm(lengths[swing]) / 1000.0)
    _snapshot(doc, target)
    return target


def part_target(doc, elements):
    ids = set(key(e.Id) for e in elements if is_tray_part(e))
    skipped = len(elements) - len(ids)
    if not ids:
        raise TrayError(u"Select cable trays and / or their fittings first.")
    if len(ids) > MAX_ELEMENTS:
        raise TrayError(u"More than {} elements selected.".format(MAX_ELEMENTS))
    target = Target(PART)
    target.ids, target.boundaries = _find_boundaries(doc, ids)
    if not target.ids:
        raise TrayError(u"Nothing left to rotate - the selection was only edge fittings.")
    _snapshot(doc, target)
    pts = [p for s in target.segments for p in s[:2]] + [f[0] for f in target.fittings]
    centre = tuple(sum(p[i] for p in pts) / len(pts) for i in range(3)) if pts else (0.0, 0.0, 0.0)
    joints = [b for b in target.boundaries if b.corner() is not None]
    if joints:
        target.pivots.append((u"Edge joint", joints[0].corner()))
    target.pivots.append((u"Selection centre", centre))
    target.pivots.append((u"Picked point", None))
    first = target.segments[0] if target.segments else None
    along = geo.unit(geo.sub(first[1], first[0])) if first else (1.0, 0.0, 0.0)
    target.axes = [(u"Vertical (Z)", centre, Z), (u"Global X", centre, (1.0, 0.0, 0.0)),
                   (u"Global Y", centre, (0.0, 1.0, 0.0)), (u"Along first tray", centre, along)]
    target.description = u"{} element(s) turn, {} joint(s) at the edge.{}".format(
        len(target.ids), len(target.boundaries),
        u" {} non-tray element(s) ignored.".format(skipped) if skipped else u"")
    return target


def roll_target(doc, elements):
    trays = [e for e in elements if is_tray(e)]
    if not trays:
        raise TrayError(u"Select the straight tray(s) to roll.")
    lines = []
    for t in trays:
        c = t.Location.Curve
        if not isinstance(c, DB.Line):
            raise TrayError(u"Tray {} is curved - roll works on straight trays.".format(key(t.Id)))
        lines.append((ro.to_mm(c.GetEndPoint(0)), ro.to_mm(c.GetEndPoint(1))))
    p0, p1 = lines[0]
    d = geo.unit(geo.sub(p1, p0))
    level = geo.is_level(d)
    for a, b in lines[1:]:
        ang = geo.angle_between(d, geo.sub(b, a))
        parallel = ang < 0.5 or ang > 179.5
        if not parallel or geo.line_gap(p0, d, a, geo.sub(b, a)) > geo.MEET_MM:
            raise TrayError(u"Roll needs trays in one straight line. Select one straight run.")
    target = Target(ROLL)
    if level:
        # each level tray is rolled on its own (slope, roll, level again), so
        # fittings between them are rebuilt like any edge joint
        target.level_roll = True
        target.ids, seen = set(), set()
        for t in trays:
            ids, bounds = _find_boundaries(doc, {key(t.Id)})
            target.ids |= set(i for i in ids if is_tray(doc.GetElement(_eid(i))))
            for b in bounds:
                tag = key(b.delete_id) if b.delete_id is not None else id(b)
                if tag not in seen:
                    seen.add(tag)
                    target.boundaries.append(b)
    else:
        target.ids, target.boundaries = _find_boundaries(doc, set(key(t.Id) for t in trays))
    _snapshot(doc, target)
    all_pts = [p for s in lines for p in s]
    mid = tuple(sum(p[i] for p in all_pts) / len(all_pts) for i in range(3))
    target.axes = [(u"Along the tray", mid, d)]
    target.description = u"Roll {} {}tray(s) about their own length; {} joint(s) at the ends are rebuilt.{}".format(
        len(trays), u"level " if level else u"", len(target.boundaries),
        u" Level trays roll in 90 deg steps." if level else u"")
    return target


# -- apply ---------------------------------------------------------------------------

def apply(doc, target, origin, direction, angle, keep_gaps=False):
    """Turn the target. One Undo. Returns a Report; raises TrayError (nothing
    changed) when a joint cannot be rebuilt and keep_gaps is False."""
    if abs(angle) < 1e-6 or abs(abs(angle) % 360.0) < 1e-6:
        raise TrayError(u"The angle is zero - nothing to turn.", "pangle")
    for v in list(target.ids) + [key(b.delete_id) for b in target.boundaries if b.delete_id is not None]:
        if doc.GetElement(_eid(v)) is None:
            raise TrayError(u"Element {} no longer exists - pick the target again.".format(v))
    blocked = target.blockers(direction, angle)
    if blocked:
        raise TrayError(u"\n".join(blocked), "pangle")
    predicted = target.predict(origin, direction, angle)
    folds = [b for b, ok, kind, why in predicted if kind == geo.OVERLAP]
    if folds:
        raise TrayError(u"At {:+.0f} deg the trays would fold back over each other at a joint. "
                        u"Use a smaller angle or the other direction.".format(float(angle)), "pangle")
    deletes = [b.delete_id for b in target.boundaries if b.delete_id is not None]
    _check_editable(doc, list(target.ids) + [key(i) for i in deletes] +
                    [key(b.outside[0]) for b in target.boundaries if b.outside is not None])

    report = Report(u"{} {:+.1f} deg".format(target.mode, float(angle)))
    axis_line = DB.Line.CreateBound(ro.to_xyz(origin), ro.to_xyz(geo.add(origin, geo.scale3(direction, 1000.0))))
    rotate_ids = List[ElementId]([_eid(v) for v in target.ids])

    with ro.ActionGroup(doc, u"Tray Router - " + target.mode) as group:
        def turn():
            if deletes:
                doc.Delete(List[ElementId](deletes))
            for b in target.boundaries:
                if b.cut_pair is not None:
                    a, c = b.cut_pair
                    try:
                        if a.IsConnectedTo(c):
                            a.DisconnectFrom(c)
                    except Exception:
                        pass
            if target.level_roll:
                for i in rotate_ids:
                    _roll_level_tray(doc, doc.GetElement(i), angle)
            elif rotate_ids.Count:
                ElementTransformUtils.RotateElements(doc, rotate_ids, axis_line, math.radians(angle))
            return True

        ok, _, errors, warnings = ro.run_tx(doc, u"Tray Router - turn", turn)
        if not ok:
            group.cancel()
            raise TrayError(u"Revit could not turn the elements, so nothing was changed.\n" +
                            u"\n".join(u"- " + e for e in errors))
        report.add(u"Turn", "OK", u"{} element(s) turned about {} by {:+.1f} deg".format(
            rotate_ids.Count, geo.fmt_point(origin), float(angle)))
        for w in warnings:
            report.add(u"Turn", "Warning", w)

        failed = []
        for n, (b, ok_pred, kind, why) in enumerate(predicted):
            label = u"Joint {}".format(n + 1)
            if b.kind == "cut":
                report.add(label, "Failed", b.note)
                failed.append(label)
                continue
            if b.outside is None or b.inside is None:
                report.add(label, "OK", b.note or u"edge fitting removed")
                continue
            in_p = geo.rotate_point(b.inside[1], origin, direction, angle)
            good, detail = _rejoin(doc, b.outside, (b.inside[0], in_p), kind)
            if good:
                report.add(label, "Created", detail)
            else:
                report.add(label, "Failed", u"{} at {} - {}".format(
                    kind, geo.fmt_point(b.outside[1]), detail if detail else why))
                report.problem_ids.extend([b.outside[0], b.inside[0]])
                failed.append(label)

        if failed and not keep_gaps:
            group.cancel()
            raise TrayError(u"Nothing was changed: {} could not be rebuilt.\n{}\n\n"
                            u"Tick 'Keep result if a joint fails' to apply anyway and fix the gap by hand."
                            .format(u", ".join(failed), u"\n".join(
                                u"- {} {}".format(r[0], r[2]) for r in report.rows if r[1] == "Failed")))
    return report


def _roll_level_tray(doc, tray, angle):
    """Revit will not roll a level tray, but it will roll a sloped one and keep
    a 90 deg roll when the tray is made level again. So: lift one end a little,
    roll about the tray's own line, then put the end back."""
    curve = tray.Location.Curve
    a, b = curve.GetEndPoint(0), curve.GetEndPoint(1)
    lift = max(geo.mm_to_ft(20.0), curve.Length * 0.007)          # about 0.4 deg
    tray.Location.Curve = DB.Line.CreateBound(a, b + DB.XYZ(0, 0, lift))
    doc.Regenerate()
    sloped = tray.Location.Curve
    ElementTransformUtils.RotateElement(
        doc, tray.Id, DB.Line.CreateBound(sloped.GetEndPoint(0), sloped.GetEndPoint(1)), math.radians(angle))
    doc.Regenerate()
    tray.Location.Curve = DB.Line.CreateBound(a, b)
    doc.Regenerate()


def _rejoin(doc, outside, inside, kind):
    """Join two free tray ends again. Returns (ok, detail)."""
    out_id, out_p, _ = outside
    in_id, in_p = inside
    out_e, in_e = doc.GetElement(out_id), doc.GetElement(in_id)
    if out_e is None or in_e is None:
        return False, u"an element was removed"

    def find(element, p):
        best, best_d = None, None
        x = ro.to_xyz(p)
        for c in ends(element):
            if c.IsConnected:
                continue
            d = c.Origin.DistanceTo(x)
            if best_d is None or d < best_d:
                best, best_d = c, d
        return best if best_d is not None and best_d < geo.mm_to_ft(5.0) else None

    co, ci = find(out_e, out_p), find(in_e, in_p)
    if co is None or ci is None:
        return False, u"free end not found where expected"

    steps = []
    if kind == geo.STRAIGHT:
        gap = co.Origin.DistanceTo(ci.Origin)
        if gap <= geo.mm_to_ft(1.0):
            # the ends touch: a union, or a plain connection
            steps.append((u"union", lambda: doc.Create.NewUnionFitting(co, ci)))
            steps.append((u"direct", lambda: co.ConnectTo(ci)))
        else:
            # a straight gap: lengthen whichever side is a tray so the ends touch
            if is_tray(out_e):
                grow, grow_end, other, other_p = out_e, co.Origin, in_e, in_p
            elif is_tray(in_e):
                grow, grow_end, other, other_p = in_e, ci.Origin, out_e, out_p
            else:
                return False, u"a {:.0f} mm straight gap between two fittings - rejoin by hand".format(
                    geo.ft_to_mm(gap))
            target_xyz = ci.Origin if grow is out_e else co.Origin

            def extend_and_join(grow=grow, grow_end=grow_end, other=other, other_p=other_p, target_xyz=target_xyz):
                curve = grow.Location.Curve
                a, b = curve.GetEndPoint(0), curve.GetEndPoint(1)
                if a.DistanceTo(grow_end) < b.DistanceTo(grow_end):
                    grow.Location.Curve = DB.Line.CreateBound(target_xyz, b)
                else:
                    grow.Location.Curve = DB.Line.CreateBound(a, target_xyz)
                doc.Regenerate()
                c1 = find(grow, ro.to_mm(target_xyz))
                c2 = find(other, other_p)
                if c1 is None or c2 is None:
                    raise TrayError(u"ends not found after lengthening")
                if c1.Origin.DistanceTo(c2.Origin) > geo.mm_to_ft(1.0):
                    raise TrayError(u"ends still apart after lengthening")
                try:
                    return doc.Create.NewUnionFitting(c1, c2)
                except Exception:
                    c1.ConnectTo(c2)
                    return None
            steps.append((u"tray lengthened {:.0f} mm + union".format(geo.ft_to_mm(gap)), extend_and_join))
    else:
        steps.append((u"bend", lambda: doc.Create.NewElbowFitting(co, ci)))

    reasons = []
    for name, make in steps:
        ok, result, errors, _ = ro.run_tx(doc, u"Tray Router - rejoin", make)
        if ok:
            # trust the model, not the return value
            if result is not None and hasattr(result, "Id") and doc.GetElement(result.Id) is not None:
                joined = all(c.IsConnected for c in ends(doc.GetElement(result.Id)))
                fid = u" {}".format(key(result.Id))
            else:
                joined = any(key(r.Owner.Id) == key(out_e.Id) for c in ends(in_e) for r in links(c))
                fid = u""
            if joined:
                return True, u"{}{} rebuilt".format(name, fid)
            reasons.append(u"{}: not connected afterwards".format(name))
            continue
        reasons.append(u"{}: {}".format(name, u"; ".join(errors)))
    return False, u" | ".join(reasons)
