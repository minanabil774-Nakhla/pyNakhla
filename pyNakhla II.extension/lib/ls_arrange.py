# -*- coding: utf-8 -*-
"""Prepare final DBs before calculating (IronPython, Revit 2024+).

1. assign_groups: RCD_Group of every final circuit from its load classification
   (settings: rcd_map per load classification, else by diversity type: LTG/AC -> first
   group, everything else -> second group). Exception: circuits with RCD_Manual = Yes
   keep the group typed on them.
2. arrange: re-order circuits in the board so each RCD group is one contiguous block,
   in the order of the RCD groups in the settings; spares/spaces of a group stay at the
   end of its block, unassigned spares go last. Exception: circuits whose slot is
   locked in the panel schedule (Revit 'Lock') are not moved; others go around them.
   Revit can only move a circuit into empty slots, so occupants are parked first.
"""
from Autodesk.Revit.DB import (FilteredElementCollector, BuiltInParameter, SectionType, StorageType)
from Autodesk.Revit.DB.Electrical import (ElectricalSystemType, PanelScheduleView, PanelScheduleTemplate,
                                          PanelScheduleType)

import re

import ls_settings as S
from revit_ids import id_value, make_id

_EQ_CAT = -2001040   # OST_ElectricalEquipment


def _is_manual(c):
    p = c.LookupParameter("RCD_Manual")
    return bool(p and p.StorageType == StorageType.Integer and p.AsInteger() == 1)


def _get(el, name):
    p = el.LookupParameter(name)
    return (p.AsString() or None) if p and p.StorageType == StorageType.String else None


def _set(el, name, value):
    p = el.LookupParameter(name)
    if p and not p.IsReadOnly:
        p.Set(value or "")


def power_circuits(panel):
    try:
        return [s for s in panel.MEPModel.GetAssignedElectricalSystems()
                if s.SystemType == ElectricalSystemType.PowerCircuit]
    except Exception:
        return []


def is_feeder(c):
    try:
        return any(x.Category and id_value(x.Category.Id) == _EQ_CAT for x in c.Elements)
    except Exception:
        return False


def _kind(c):
    try:
        return str(c.CircuitType)          # Circuit / Spare / Space
    except Exception:
        return "Circuit"


def load_class(c):
    p = c.get_Parameter(BuiltInParameter.CIRCUIT_LOAD_CLASSIFICATION_PARAM)
    return (p.AsString() if p else "") or ""


def is_final_board(panel):
    return not any(is_feeder(c) for c in power_circuits(panel))


# ------------------------------------------------------------------ 1. RCD groups
def assign_groups(panel, st):
    """Returns list of (circuit number, load class, old, new) changes."""
    changes = []
    for c in power_circuits(panel):
        if is_feeder(c) or _kind(c) != "Circuit" or _is_manual(c):
            continue
        new = S.rcd_group_for(st, load_class(c))
        old = _get(c, "RCD_Group")
        if new != old:
            _set(c, "RCD_Group", new)
            changes.append((c.CircuitNumber, load_class(c), old or "-", new or "-"))
    return changes


# ------------------------------------------------------------------ 2. arrange
def _view_for(doc, panel, kind=None):
    """An existing schedule view of the panel, or a temporary one (deleted afterwards).
    kind: PanelScheduleType of the temporary view (Branch for panelboards, Switchboard)."""
    for v in FilteredElementCollector(doc).OfClass(PanelScheduleView):
        try:
            if not v.IsPanelScheduleTemplate() and v.GetPanel() == panel.Id:
                return v, False
        except Exception:
            continue
    tpl = None
    for t in FilteredElementCollector(doc).OfClass(PanelScheduleTemplate):
        if t.GetPanelScheduleType() == (kind or PanelScheduleType.Branch):
            tpl = t
            if t.Name.startswith("FDB") or t.Name.startswith("IMP_Main"):
                break
    return PanelScheduleView.CreateInstanceView(doc, tpl.Id, panel.Id), True


class _Grid(object):
    """slot <-> (row, col) of the panel schedule view."""
    def __init__(self, view):
        self.v = view
        self.replaced = {}       # old spare id -> new spare id (see _move_spare)
        self.refresh()

    def refresh(self):
        td = self.v.GetTableData()
        b = td.GetSectionData(SectionType.Body)
        self.cell = {}
        for r in range(b.FirstRowNumber, b.LastRowNumber + 1):
            for c in range(b.FirstColumnNumber, b.LastColumnNumber + 1):
                try:
                    s = self.v.GetSlotNumberByCell(r, c)
                except Exception:
                    continue
                if s and s > 0 and s not in self.cell:
                    self.cell[s] = (r, c)

    def locked(self, slot):
        rc = self.cell.get(slot)
        try:
            return bool(rc and self.v.IsSlotLocked(rc[0], rc[1]))
        except Exception:
            return False

    def move(self, src, dst):
        a, b = self.cell.get(src), self.cell.get(dst)
        if not a or not b:
            return False
        if self.v.CanMoveSlotTo(a[0], a[1], b[0], b[1]):
            self.v.MoveSlotTo(a[0], a[1], b[0], b[1])
            return True
        return self._move_spare(a, b)

    def _move_spare(self, a, b):
        """Revit often refuses MoveSlotTo for a spare (seen on DB-P11-SER-GB, 2026-12-22):
        take the spare off and add a new one, same rating, in the target way.
        Runs in a SubTransaction: if any step fails the spare is put back as it was
        (2026-12-29: RemoveSpare worked, AddSpare failed, the spare was gone and the next
        read of it crashed Arrange). The new spare's id is kept in self.replaced."""
        from Autodesk.Revit.DB import SubTransaction
        doc = self.v.Document
        try:
            c = self.v.GetCircuitByCell(a[0], a[1])
        except Exception:
            return False
        if c is None or _kind(c) != "Spare":
            return False
        try:
            if self.v.GetCircuitByCell(b[0], b[1]) is not None:    # target way taken: nothing to do
                return False
        except Exception:
            pass
        old_id = id_value(c.Id)
        rp = c.get_Parameter(BuiltInParameter.RBS_ELEC_CIRCUIT_RATING_PARAM)
        rating = rp.AsDouble() if rp and rp.HasValue else None
        sub = SubTransaction(doc)
        sub.Start()
        try:
            try:
                self.v.SetLockSlot(a[0], a[1], False)
            except Exception:
                pass
            self.v.RemoveSpare(a[0], a[1])
            doc.Regenerate()
            self.v.AddSpare(b[0], b[1])
            doc.Regenerate()
            n = self.v.GetCircuitByCell(b[0], b[1])
            if n is None:
                raise Exception("no spare at the target way")
            if rating:
                q = n.get_Parameter(BuiltInParameter.RBS_ELEC_CIRCUIT_RATING_PARAM)
                if q and not q.IsReadOnly:
                    q.Set(rating)
            sub.Commit()
            self.replaced[old_id] = id_value(n.Id)
            self.refresh()
            return True
        except Exception:
            try:
                sub.RollBack()
            except Exception:
                pass
            doc.Regenerate()
            self.refresh()
            return False

    def get(self, eid):
        """The circuit for an id, following spares that _move_spare replaced (None if gone)."""
        i = id_value(eid)
        seen = 0
        while i in self.replaced and seen < 50:
            i, seen = self.replaced[i], seen + 1
        return self.v.Document.GetElement(make_id(i))


def desired_order(panel, st, extra_groups=None):
    """Circuits (not locked-in-place) in the wanted order + rank of each group.
    extra_groups: {element id: group} for circuits that cannot hold RCD_Group (spares)."""
    names = [g["name"] for g in st["rcd_groups"]]
    rank = dict((n, i) for i, n in enumerate(names))
    extra = extra_groups or {}
    items = []
    for c in power_circuits(panel):
        g = extra.get(id_value(c.Id)) or _get(c, "RCD_Group")
        kind = _kind(c)
        if g in rank:
            key = (rank[g], 1 if kind != "Circuit" else 0)          # spares/spaces at end of block
        else:
            key = (len(names) + (1 if kind != "Circuit" else 0), 0)  # no group, then loose spares
        # inside a section: 3-phase circuits first (they then start on R), then 2-pole, then single
        pole_rank = 0 if c.PolesNumber >= 3 else (1 if c.PolesNumber == 2 else 2)
        if kind != "Circuit":
            pole_rank = 2 - pole_rank     # spares: single-pole first, the 3-phase spare closes the section on R
        items.append((key + (pole_rank,), c.StartSlot, c))
    items.sort(key=lambda x: (x[0], x[1]))
    return [x[2] for x in items]


def arrange(doc, panel, st, dry_run=False, extra_groups=None):
    """Re-order the panel's circuits. Call inside a Transaction. Returns log lines."""
    log = []
    view, temp = _view_for(doc, panel)
    doc.Regenerate()
    grid = _Grid(view)
    mp = panel.get_Parameter(BuiltInParameter.RBS_ELEC_MAX_POLE_BREAKERS)
    # only slots that exist as rows in the schedule view can be used for moves
    max_slot = min(mp.AsInteger() if mp and mp.AsInteger() else 9999, max(grid.cell) if grid.cell else 0)
    circuits = desired_order(panel, st, extra_groups)
    locked = [c for c in circuits if grid.locked(c.StartSlot)]
    movable = [c for c in circuits if c not in locked]
    locked_slots = set()
    for c in locked:
        locked_slots.update(range(c.StartSlot, c.StartSlot + c.PolesNumber))

    # target slots: pack movable circuits from slot 1, skipping locked slots;
    # each RCD section starts on a new R/Y/B row (slot 1, 4, 7, ...)
    names = [g["name"] for g in st["rcd_groups"]]
    extra = extra_groups or {}
    target, s, prev = {}, 1, "<start>"
    for c in movable:
        p = c.PolesNumber
        g = extra.get(id_value(c.Id)) or _get(c, "RCD_Group")
        g = g if g in names else None
        if g != prev:
            if prev != "<start>" and (s - 1) % 3:
                s += 3 - (s - 1) % 3
            prev = g
        if p >= 3 and (s - 1) % 3:              # a 3-phase circuit always starts on R
            s += 3 - (s - 1) % 3
        while any(x in locked_slots for x in range(s, s + p)):
            s += 3 if p >= 3 else 1               # 3-phase: next row, still starting on R
        target[id_value(c.Id)] = s
        s += p
    if s - 1 > max_slot:
        log.append("%s: not enough slots to arrange" % _name(panel))
        if temp:
            doc.Delete(view.Id)
        return log
    if dry_run:
        for c in movable:
            log.append("%s -> slot %d" % (c.CircuitNumber, target[id_value(c.Id)]))
        if temp:
            doc.Delete(view.Id)
        return log

    def occupied():
        occ = {}
        for c in power_circuits(panel):
            for x in range(c.StartSlot, c.StartSlot + c.PolesNumber):
                occ[x] = c
        return occ

    def free_block(p, avoid):
        occ = occupied()
        for start in range(max_slot - p + 1, 0, -1):          # park high up
            rng = range(start, start + p)
            if all(x not in occ and x not in avoid and x not in locked_slots for x in rng):
                return start
        return None

    all_targets = set()
    for c in movable:
        t0 = target[id_value(c.Id)]
        all_targets.update(range(t0, t0 + c.PolesNumber))

    moved = 0
    for c in movable:
        cid = id_value(c.Id)
        c = grid.get(c.Id)
        if c is None:
            log.append("%s: a circuit (id %d) is no longer in the model - nothing moved for it" % (_name(panel), cid))
            continue
        t, p = target[cid], c.PolesNumber
        if c.StartSlot == t:
            continue
        want = set(range(t, t + p))
        # park whatever sits in the target slots
        for other in set(o for x, o in occupied().items() if x in want and id_value(o.Id) != cid):
            spot = free_block(other.PolesNumber, all_targets | set(range(c.StartSlot, c.StartSlot + p)))
            if spot is None:   # no room outside the packed area: any free slot will do
                spot = free_block(other.PolesNumber, want | set(range(c.StartSlot, c.StartSlot + p)))
            onum = other.CircuitNumber
            if spot is None or not grid.move(other.StartSlot, spot):
                log.append("%s: could not park circuit %s" % (_name(panel), onum))
                continue
            doc.Regenerate()
            grid.refresh()
        c = grid.get(c.Id)
        own = set(range(c.StartSlot, c.StartSlot + p))
        if own & want:
            # target overlaps the circuit's own ways (e.g. a 3-phase shifted to start on R):
            # park it elsewhere first, then move it in
            spot = free_block(p, all_targets | want | own) or free_block(p, want | own)
            if spot is not None and grid.move(c.StartSlot, spot):
                doc.Regenerate()
                grid.refresh()
                c = grid.get(c.Id)
        num = c.CircuitNumber
        if grid.move(c.StartSlot, t):
            moved += 1
        else:
            log.append("%s: could not move circuit %s to slot %d" % (_name(panel), num, t))
        doc.Regenerate()
        grid.refresh()
    # spares re-made by _move_spare get new ids: carry their RCD section over
    for old, new in grid.replaced.items():
        if old in extra:
            extra[new] = extra[old]
    if temp:
        doc.Delete(view.Id)
    for c in locked:
        if c.PolesNumber >= 3 and (c.StartSlot - 1) % 3:
            log.append("%s: 3-phase circuit %s is locked at slot %d (starts on %s) - unlock it so Arrange can start it on R"
                       % (_name(panel), c.CircuitNumber, c.StartSlot, "RYB"[(c.StartSlot - 1) % 3]))
    log.insert(0, "%s: %d circuit(s) moved, %d locked kept in place" % (_name(panel), moved, len(locked)))
    return log


def _name(panel):
    p = panel.get_Parameter(BuiltInParameter.RBS_ELEC_PANEL_NAME)
    return (p.AsString() if p else None) or panel.Name


# ------------------------------------------------------------------ 3. SMDB / MDB (Switchboard part type)
def is_switchboard(panel):
    """Switchboard part type: one schedule row per circuit, rows = Max Number of Circuits
    (RBS_ELEC_NUMBER_OF_CIRCUITS); it has no Max #1 Pole Breakers."""
    # the family's Part Type decides: Max Number of Circuits can be 0 on a new board
    # (SMDB-B2-EVSE, 2026-12-24: 0, yet the schedule shows 20 rows)
    try:
        pt = panel.Symbol.Family.get_Parameter(BuiltInParameter.FAMILY_CONTENT_PART_TYPE)
        if pt is not None and pt.HasValue:
            return pt.AsInteger() == 16                 # PartType.SwitchBoard
    except Exception:
        pass
    mp = panel.get_Parameter(BuiltInParameter.RBS_ELEC_MAX_POLE_BREAKERS)
    nc = panel.get_Parameter(BuiltInParameter.RBS_ELEC_NUMBER_OF_CIRCUITS)
    return mp is None and nc is not None


def switchboard_order(panel):
    """Loaded circuits first (3-phase before 2-pole before single), then spares, then spaces;
    current way decides inside each group."""
    def key(c):
        k = _kind(c)
        grp = 0 if k == "Circuit" else (1 if k == "Spare" else 2)
        poles = 0 if c.PolesNumber >= 3 else (1 if c.PolesNumber == 2 else 2)
        return (grp, poles if grp == 0 else 0, c.StartSlot)
    return sorted(power_circuits(panel), key=key)


def _recreate(doc, panel, c):
    """Delete a circuit and make it again on the same board with the same loads and
    writable parameters. Revit keeps the phase rotation it gave a circuit when it was made
    (a 3-phase circuit made at way 4 stays Y-B-R and reads YBR2 after a move to way 2);
    a new circuit starts on R (RYB). Seen on MDB-1/TB, 2026-12-24 (rolled-back test).
    Returns the new circuit or None."""
    from System.Collections.Generic import List
    from Autodesk.Revit.DB import ElementId
    from Autodesk.Revit.DB.Electrical import ElectricalSystem
    loads = [x.Id for x in c.Elements]
    if not loads:
        return None
    vals = []
    for p in c.Parameters:
        try:
            if p.IsReadOnly or not p.HasValue:
                continue
            st = p.StorageType
            v = (p.AsString() if st == StorageType.String else p.AsInteger() if st == StorageType.Integer
                 else p.AsDouble() if st == StorageType.Double else p.AsElementId() if st == StorageType.ElementId else None)
            if v is not None:
                vals.append((p.Definition.Name, v))
        except Exception:
            continue
    doc.Delete(c.Id)
    doc.Regenerate()
    new = ElectricalSystem.Create(doc, List[ElementId](loads), ElectricalSystemType.PowerCircuit)
    new.SelectPanel(panel)
    doc.Regenerate()
    for name, v in vals:
        q = new.LookupParameter(name)
        if q is None or q.IsReadOnly:
            continue
        try:
            q.Set(v)
        except Exception:
            pass
    doc.Regenerate()
    return new


def arrange_switchboard(doc, panel, st=None, dry_run=False):
    """SMDB / MDB on a Switchboard family: pack the circuits into ways 1, 2, 3 ... with no
    empty ways between them, 3-phase first, spares and spaces last. Ways whose slot is
    locked in the schedule stay. A 3-phase circuit that does not read RYB<n> is made again
    so it does. Call inside a Transaction. Returns log lines (first line = summary)."""
    if not is_switchboard(panel):
        return []
    log = []
    view, temp = _view_for(doc, panel, PanelScheduleType.Switchboard)
    doc.Regenerate()
    grid = _Grid(view)
    ncp = panel.get_Parameter(BuiltInParameter.RBS_ELEC_NUMBER_OF_CIRCUITS)
    nc = ncp.AsInteger() if ncp else 0
    rows = max(grid.cell) if grid.cell else 0
    max_slot = min(nc, rows) if nc else rows       # 0 = not set: the schedule's rows decide
    circuits = switchboard_order(panel)
    locked = [c for c in circuits if grid.locked(c.StartSlot)]
    locked_slots = set(c.StartSlot for c in locked)
    locked_ids = set(id_value(c.Id) for c in locked)
    movable = [c for c in circuits if id_value(c.Id) not in locked_ids]
    target, s = {}, 1
    for c in movable:
        while s in locked_slots:
            s += 1
        target[id_value(c.Id)] = s
        s += 1
    if s - 1 > max_slot:
        log.append("%s: not enough ways to arrange" % _name(panel))
        if temp:
            doc.Delete(view.Id)
        return log
    if dry_run:
        log = ["%s -> way %d" % (c.CircuitNumber, target[id_value(c.Id)]) for c in movable]
        if temp:
            doc.Delete(view.Id)
        return ["%s: plan" % _name(panel)] + log

    def occupied():
        return dict((x.StartSlot, x) for x in power_circuits(panel))

    targets = set(target.values())
    moved = 0
    for c in movable:
        cid = id_value(c.Id)
        c = grid.get(c.Id)
        if c is None:
            log.append("%s: a circuit (id %d) is no longer in the model - nothing moved for it" % (_name(panel), cid))
            continue
        t = target[cid]
        if c.StartSlot == t:
            continue
        other = occupied().get(t)
        if other is not None and id_value(other.Id) != cid:
            occ = occupied()
            free = [x for x in range(max_slot, 0, -1) if x not in occ and x not in locked_slots and x not in targets] or \
                   [x for x in range(max_slot, 0, -1) if x not in occ and x not in locked_slots and x != t]
            onum = other.CircuitNumber
            if not free or not grid.move(other.StartSlot, free[0]):
                log.append("%s: could not park circuit %s" % (_name(panel), onum))
                continue
            doc.Regenerate()
            grid.refresh()
            c = grid.get(c.Id)
        num = c.CircuitNumber
        if grid.move(c.StartSlot, t):
            moved += 1
        else:
            log.append("%s: could not move circuit %s to way %d" % (_name(panel), num, t))
        doc.Regenerate()
        grid.refresh()

    # 3-phase circuits must read RYB<n> (start on R)
    redone = 0
    for c in list(power_circuits(panel)):
        if _kind(c) != "Circuit" or c.PolesNumber < 3 or id_value(c.Id) in locked_ids:
            continue
        num = c.CircuitNumber or ""
        # only By Phase naming shows the rotation (YBR2 / BRY3); any other naming is left alone
        if not re.match(r"^[RYB]{3}\d", num.upper()) or num.upper().startswith("RYB") or c.StartSlot in locked_slots:
            continue
        way = c.StartSlot
        try:
            new = _recreate(doc, panel, c)
        except Exception as ex:
            log.append("%s: could not renew circuit %s (%s)" % (_name(panel), num, ex))
            continue
        if new is None:
            continue
        grid.refresh()
        if new.StartSlot != way and not grid.move(new.StartSlot, way):
            log.append("%s: renewed circuit %s landed at way %d" % (_name(panel), new.CircuitNumber, new.StartSlot))
        doc.Regenerate()
        grid.refresh()
        redone += 1
    if temp:
        doc.Delete(view.Id)
    log.insert(0, "%s: %d circuit(s) moved, %d renewed to start on R, %d locked kept in place"
               % (_name(panel), moved, redone, len(locked)))
    return log
