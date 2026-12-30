# -*- coding: utf-8 -*-
"""Phase rebalancing of final distribution boards (pyNakhla Load Schedule). IronPython 2.7, Revit 2024+.

Only single-pole final circuits move. Multi-pole circuits, spares, spaces, feeders and
circuits whose slot is locked in the panel schedule stay where they are.

Designer inputs (settings "balance"):
    cross_rcd  False: circuits move only inside their own RCD block (keeps Arrange's blocks)
               True : circuits may move anywhere among the board's single-pole positions
    limit/unit target for (max - min) phase load, in kW or % of the average phase load;
               boards already inside the target are left alone

Method: the movable circuits keep the slots they already occupy as a set of positions.
Largest load first goes to the least-loaded phase that still has a free position (in its
block), then pairwise swaps between phases are tried while they reduce (max - min).
Inside each phase the circuits keep their original order. Moves are made with the panel
schedule's MoveSlotTo, parking circuits in empty slots like Arrange does.
"""
from Autodesk.Revit.DB import BuiltInParameter, ElementId

import ls_arrange as A
import ls_calc as C
from revit_ids import id_value, make_id

PH = ("R", "Y", "B")


def _phase(slot):
    return PH[(slot - 1) % 3]


def _spread(tot):
    return max(tot.values()) - min(tot.values())


def _within(tot, st):
    b = st.get("balance", {})
    lim = float(b.get("limit", 10.0))
    d = _spread(tot)
    if b.get("unit", "%") == "%":
        avg = sum(tot.values()) / 3.0
        return (d / avg * 100.0 if avg else 0.0) <= lim
    return d <= lim


def _splits(n, cap, limit=60000):
    """Every way to give n circuits a phase with exactly cap[p] of them on phase p
    (a list, not a generator: IronPython 2.7 mis-compiles this one as a generator)."""
    from itertools import combinations
    idx = list(range(n))
    out = []
    for r in combinations(idx, cap["R"]):
        rest = [i for i in idx if i not in r]
        for y in combinations(rest, cap["Y"]):
            ph = ["B"] * n
            for i in r:
                ph[i] = "R"
            for i in y:
                ph[i] = "Y"
            out.append(ph)
            if len(out) >= limit:
                return out
    return out


def plan(board, st, locked_slots):
    """board: ls_calc.Board (loads in c.conn). Returns dict with moves and before/after totals."""
    # RCD sections must stay contiguous (user rule): circuits never move between sections
    cross = False
    before = dict((p, 0.0) for p in PH)
    for c in board.circuits:
        for p in PH:
            before[p] += c.conn.get(p, 0.0)
    res = {"board": board.name, "before": dict(before), "after": dict(before), "moves": [], "note": ""}
    if not board.is_final:
        res["note"] = "not a final DB"
        return res
    if _within(before, st):
        res["note"] = "already within the target"
        return res

    movable = [c for c in board.circuits
               if c.sub is None and c.poles == 1 and not c.is_space and not c.is_spare
               and c.slot not in locked_slots]
    fixed = dict(before)
    for c in movable:
        fixed[_phase(c.slot)] -= c.total

    def key(c):
        if cross:
            return "*"
        return C.gp(c.el, "RCD_Group") or "-"

    blocks = {}
    for c in movable:
        blocks.setdefault(key(c), []).append(c)

    tot = dict(fixed)
    assign = {}                                   # circuit id -> phase
    caps = {}
    for k, cs in blocks.items():
        free = dict((p, sorted(c.slot for c in cs if _phase(c.slot) == p)) for p in PH)
        caps[k] = (free, dict((p, len(free[p])) for p in PH))
        for c in cs:                              # start from where they are
            assign[id_value(c.el.Id)] = _phase(c.slot)
            tot[_phase(c.slot)] += c.total
    # coordinate descent: each RCD block in turn gets its best split over R/Y/B (every
    # split that keeps the block's slot count per phase is tried), the others held fixed
    for _round in range(6):
        changed = False
        for k, cs in blocks.items():
            cap = caps[k][1]
            base = dict(tot)
            for c in cs:
                base[assign[id_value(c.el.Id)]] -= c.total
            best = None
            for split in _splits(len(cs), cap):
                t2 = dict(base)
                moves = 0
                for i, c in enumerate(cs):
                    t2[split[i]] += c.total
                    moves += split[i] != _phase(c.slot)
                score = (round(_spread(t2), 6), moves)
                if best is None or score < best[0]:
                    best = (score, split, t2)
            if best and round(_spread(best[2]), 6) < round(_spread(tot), 6) - 1e-9:
                for i, c in enumerate(cs):
                    assign[id_value(c.el.Id)] = best[1][i]
                tot = best[2]
                changed = True
        if not changed:
            break
    if _spread(tot) >= _spread(before) - 1e-6:    # nothing better: leave the board alone
        res["note"] = "no better arrangement found"
        return res
    for k, cs in blocks.items():
        free = caps[k][0]
        # positions: inside each phase keep the original order
        for p in PH:
            cs_p = sorted([c for c in cs if assign[id_value(c.el.Id)] == p], key=lambda x: x.slot)
            for c, s in zip(cs_p, free[p]):
                if s != c.slot:
                    res["moves"].append({"circuit": c, "number": c.number, "load": c.total,
                                         "from": c.slot, "to": s, "from_ref": "%s%d" % (_phase(c.slot), (c.slot - 1) // 3 + 1),
                                         "to_ref": "%s%d" % (p, (s - 1) // 3 + 1)})
    res["after"] = tot
    if not res["moves"]:
        res["note"] = "no better arrangement found"
    return res


def locked_slots(doc, panel):
    """Slots locked in the panel schedule (needs a Transaction if no view exists)."""
    view, temp = A._view_for(doc, panel)
    doc.Regenerate()
    grid = A._Grid(view)
    out = set()
    for c in A.power_circuits(panel):
        if grid.locked(c.StartSlot):
            out.update(range(c.StartSlot, c.StartSlot + c.PolesNumber))
    if temp:
        doc.Delete(view.Id)
    return out


def apply(doc, panel, moves):
    """Make the moves. Call inside a Transaction. Returns log lines."""
    log = []
    if not moves:
        return log
    view, temp = A._view_for(doc, panel)
    doc.Regenerate()
    grid = A._Grid(view)
    mp = panel.get_Parameter(BuiltInParameter.RBS_ELEC_MAX_POLE_BREAKERS)
    max_slot = min(mp.AsInteger() if mp and mp.AsInteger() else 9999, max(grid.cell) if grid.cell else 0)
    target = dict((id_value(m["circuit"].el.Id), m["to"]) for m in moves)
    wanted = set(target.values())

    def occupied():
        occ = {}
        for c in A.power_circuits(panel):
            for x in range(c.StartSlot, c.StartSlot + c.PolesNumber):
                occ[x] = c
        return occ

    dropped = [0]

    def free_slot(avoid):
        occ = occupied()
        for s in range(max_slot, 0, -1):
            if s not in occ and s not in avoid:
                return s
        return None

    def drop_spare(avoid):
        """Board full (spares fill every way): take one spare off to park in; the empty
        ways are made spares again at the end (ls_spares.fill_gaps)."""
        for c in sorted(A.power_circuits(panel), key=lambda x: -x.StartSlot):
            if A._kind(c) != "Spare" or c.StartSlot in avoid:
                continue
            rc = grid.cell.get(c.StartSlot)
            if not rc:
                continue
            try:
                try:
                    view.SetLockSlot(rc[0], rc[1], False)
                except Exception:
                    pass
                view.RemoveSpare(rc[0], rc[1])
                doc.Regenerate()
                grid.refresh()
                dropped[0] += 1
                return True
            except Exception:
                continue
        return False

    done = 0
    for cid, t in sorted(target.items(), key=lambda x: x[1]):
        el = doc.GetElement(make_id(cid))
        if el.StartSlot == t:
            continue
        occ = occupied()
        other = occ.get(t)
        if other is not None and id_value(other.Id) != cid:
            spot = free_slot(wanted | set([el.StartSlot]))
            if spot is None and drop_spare(wanted | set([el.StartSlot])):
                spot = free_slot(wanted | set([el.StartSlot]))
            if spot is None or not grid.move(other.StartSlot, spot):
                log.append("could not park circuit %s (board full?)" % other.CircuitNumber)
                continue
            doc.Regenerate()
            grid.refresh()
        el = doc.GetElement(el.Id)
        if grid.move(el.StartSlot, t):
            done += 1
        else:
            log.append("could not move circuit %s to slot %d" % (el.CircuitNumber, t))
        doc.Regenerate()
        grid.refresh()
    if dropped[0]:                                 # empty ways back to spares
        try:
            import ls_spares
            ls_spares.fill_gaps(doc, panel)
        except Exception:
            log.append("%d spare(s) removed to make room; run Arrange to add them back" % dropped[0])
    if temp:
        doc.Delete(view.Id)
    log.insert(0, "%d circuit(s) moved" % done)
    return log
