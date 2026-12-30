# -*- coding: utf-8 -*-
"""Spare ways in every RCD section of a final DB (pyNakhla Load Schedule). IronPython 2.7, Revit 2024+.

Run after ls_arrange.assign_groups and before ls_arrange.arrange, so each busbar section
ends with its spares, as in the company Excel.

Settings "spares":
    enabled  add spares at all
    pct      spare share of each section, spares / (circuits + spares) x 100   (default 10)
    min      at least this many spares in every section that has circuits    (default 1)
    rating   "auto" = the most common MCB rating of the section, or a number in A
    A section with 3-phase circuits also gets one 3-phase spare (unless it has one).
fill_gaps (after arrange): every empty way / space up to the end of the last used R/Y/B
row becomes a spare.
    section_multiple  ways of every RCD section (circuit poles + spares) rounded up to a
             multiple of this with extra spares (default 3: each section is whole R/Y/B rows)
Spare circuits cannot carry RCD_Group (Revit spares have no shared parameters): a spare
belongs to the section of the nearest circuit above it, as on the schedule. Only the
shortfall of each section is added, in the highest free single-pole ways; the returned
map goes to arrange(extra_groups=...), which moves them to the end of their section.
"""
import math

from Autodesk.Revit.DB import BuiltInParameter, UnitUtils, UnitTypeId

import ls_arrange as A
from revit_ids import id_value


def needed(n_circuits, n_spares, st):
    sp = st.get("spares", {})
    pct = float(sp.get("pct", 10.0) or 0.0)
    mn = int(sp.get("min", 1) or 0)
    if not n_circuits:
        return 0
    want = int(math.ceil(n_circuits * pct / max(100.0 - pct, 1e-9) - 1e-9)) if pct > 0 else 0
    return max(0, max(want, mn) - n_spares)


def _rating(c):
    p = c.get_Parameter(BuiltInParameter.RBS_ELEC_CIRCUIT_RATING_PARAM)
    try:
        return round(UnitUtils.ConvertFromInternalUnits(p.AsDouble(), UnitTypeId.Amperes), 1) if p and p.HasValue else None
    except Exception:
        return None


def _set_rating(c, amps):
    p = c.get_Parameter(BuiltInParameter.RBS_ELEC_CIRCUIT_RATING_PARAM)
    if p and not p.IsReadOnly and amps:
        p.Set(UnitUtils.ConvertToInternalUnits(float(amps), UnitTypeId.Amperes))


def _common(values):
    vals = [v for v in values if v]
    if not vals:
        return None
    return max(sorted(set(vals)), key=vals.count)


def clear_spares(doc, panel):
    """Remove every spare of the board (Spaces stay). Spare allocation is rebuilt from
    scratch on each Arrange, so spares never pile up in one RCD section on re-runs.
    Call inside a Transaction. Returns the number removed."""
    spares = [c for c in A.power_circuits(panel) if A._kind(c) == "Spare"]
    if not spares:
        return 0
    view, temp = A._view_for(doc, panel)
    doc.Regenerate()
    grid = A._Grid(view)
    n = 0
    for c in sorted(spares, key=lambda x: -x.StartSlot):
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
            n += 1
        except Exception:
            continue
    if temp:
        doc.Delete(view.Id)
    return n


def add_spares(doc, panel, st):
    """Call inside a Transaction. Returns (log lines, {spare element id: RCD group}).
    Existing spares are removed first and the right number is added to every section."""
    removed = clear_spares(doc, panel)
    doc.Regenerate()
    sp = st.get("spares", {})
    names = [g["name"] for g in st.get("rcd_groups", [])]
    sec = dict((n, {"circ": [], "spare": []}) for n in names)
    smap = {}
    # spares cannot hold shared parameters: a spare belongs to the section of the nearest
    # circuit above it (the same rule ls_blocks uses to draw the RCD cell)
    ordered = sorted(A.power_circuits(panel), key=lambda c: c.StartSlot)
    first = next((A._get(c, "RCD_Group") for c in ordered
                  if A._kind(c) == "Circuit" and A._get(c, "RCD_Group") in sec), None)
    current = None
    for c in ordered:
        kind, g = A._kind(c), A._get(c, "RCD_Group")
        if kind == "Circuit" and not A.is_feeder(c) and g in sec:
            sec[g]["circ"].append(c)
            current = g
        elif kind == "Spare":
            owner = current or first
            if owner:
                sec[owner]["spare"].append(c)
                smap[id_value(c.Id)] = owner
    mult = int(sp.get("section_multiple", 3) or 1)

    def ways(cs):
        return sum(max(c.PolesNumber, 1) for c in cs)

    todo, three = [], {}
    for n in names:
        if not sec[n]["circ"]:
            todo.append((n, 0))
            continue
        # the 3-phase spare is made later (three_phase_spares) from a full R/Y/B row of
        # single spares: a section with 3-phase circuits gets at least 3 spare ways
        three[n] = False
        has3 = any(c.PolesNumber >= 3 for c in sec[n]["circ"]) and \
            not any(c.PolesNumber >= 3 for c in sec[n]["spare"])
        n_sp = len(sec[n]["spare"])
        k = needed(len(sec[n]["circ"]), n_sp, st) if sp.get("enabled", True) else 0
        if has3 and sp.get("three_phase_spare", True) and n_sp + k < 3:
            k = 3 - n_sp
        total = ways(sec[n]["circ"]) + ways(sec[n]["spare"]) + k
        if mult > 1 and total % mult:
            k += mult - total % mult            # round the section up to whole R/Y/B rows
        todo.append((n, k))
    if not any(k for n, k in todo) and not any(three.values()):
        return ([("%d old spare(s) removed" % removed)] if removed else []), smap

    # board too small for circuits + spares: grow it to the next standard size first
    # (fit_ways trims it again after arranging)
    mp = panel.get_Parameter(BuiltInParameter.RBS_ELEC_MAX_POLE_BREAKERS)
    need = sum(ways(sec[n]["circ"]) + ways(sec[n]["spare"]) for n in names) + sum(k for n, k in todo)
    for c in A.power_circuits(panel):
        if A._kind(c) == "Circuit" and (A.is_feeder(c) or A._get(c, "RCD_Group") not in sec):
            need += max(c.PolesNumber, 1)
    if mp is not None and not mp.IsReadOnly and mp.AsInteger() and need > mp.AsInteger():
        sizes = sorted(st.get("way_sizes") or WAY_SIZES)
        try:
            mp.Set(next((w for w in sizes if w >= need), need + (3 - need % 3) % 3))
            doc.Regenerate()
        except Exception:
            pass

    view, temp = A._view_for(doc, panel)
    doc.Regenerate()
    grid = A._Grid(view)
    max_slot = min(mp.AsInteger() if mp and mp.AsInteger() else 9999, max(grid.cell) if grid.cell else 0)

    def free_slot():
        occ = set()
        for c in A.power_circuits(panel):
            occ.update(range(c.StartSlot, c.StartSlot + c.PolesNumber))
        for s in range(max_slot, 0, -1):
            if s not in occ and s in grid.cell:
                return s
        return None

    def free_row():
        """First way of the highest fully free R/Y/B row (for a 3-phase spare)."""
        occ = set()
        for c in A.power_circuits(panel):
            occ.update(range(c.StartSlot, c.StartSlot + c.PolesNumber))
        top = max_slot - (max_slot % 3) if max_slot % 3 else max_slot
        for s in range(top - 2, 0, -3):
            if all(x not in occ and x in grid.cell for x in (s, s + 1, s + 2)):
                return s
        return None

    log = []
    for name, k in todo:
        if three.get(name):
            s = free_row()
            ok = False
            if s is not None:
                r, col = grid.cell[s]
                view.AddSpare(r, col)
                doc.Regenerate()
                try:
                    view.SetLockSlot(r, col, False)
                except Exception:
                    pass
                c = view.GetCircuitByCell(r, col)
                pp = c.get_Parameter(BuiltInParameter.RBS_ELEC_NUMBER_OF_POLES) if c is not None else None
                if pp is not None and not pp.IsReadOnly:
                    pp.Set(3)
                    doc.Regenerate()
                    ok = True
                    smap[id_value(c.Id)] = name
                    _set_rating(c, _common([_rating(x) for x in sec[name]["circ"] if x.PolesNumber >= 3]))
                elif c is not None:
                    smap[id_value(c.Id)] = name      # stays a single-pole spare
                grid.refresh()
            log.append("%s: %s" % (name, "3-phase spare added" if ok else "no room for a 3-phase spare"))
        if k <= 0:
            continue
        fixed = sp.get("rating", "auto")
        try:
            rating = float(fixed)
        except (TypeError, ValueError):
            rating = _common([_rating(c) for c in sec[name]["circ"] if c.PolesNumber == 1]) or \
                _common([_rating(c) for c in sec[name]["circ"]])
        added = 0
        while k > 0:
            s = free_slot()
            if s is None:
                log.append("%s: no free way for %d more spare(s)" % (name, k))
                break
            r, col = grid.cell[s]
            view.AddSpare(r, col)
            doc.Regenerate()
            try:                                   # Revit locks new spares; ours must be movable
                view.SetLockSlot(r, col, False)
            except Exception:
                pass
            grid.refresh()
            c = view.GetCircuitByCell(r, col)
            if c is not None:
                smap[id_value(c.Id)] = name
                _set_rating(c, rating)
            added += 1
            k -= 1
        log.append("%s: %d spare(s) added%s" % (name, added, (" at %g A" % rating) if (added and rating) else ""))
    if temp:
        doc.Delete(view.Id)
    if removed:
        log.insert(0, "%d old spare(s) removed" % removed)
    return log, smap


def fill_gaps(doc, panel):
    """After arrange: every empty way (or Revit 'Space') up to the end of the last used
    R/Y/B row becomes a spare, rated like the nearest single-pole circuit above it.
    Locked slots are left alone. Call inside a Transaction. Returns the number added."""
    view, temp = A._view_for(doc, panel)
    doc.Regenerate()
    grid = A._Grid(view)
    occ = {}
    for c in A.power_circuits(panel):
        for x in range(c.StartSlot, c.StartSlot + c.PolesNumber):
            occ[x] = c
    used = [x for x, c in occ.items() if A._kind(c) != "Space"]
    if not used:
        if temp:
            doc.Delete(view.Id)
        return 0
    end = max(used)
    end += (3 - end % 3) % 3                       # complete the last R/Y/B row
    n = 0
    rating = None
    for slot in range(1, end + 1):
        c = occ.get(slot)
        if c is not None and A._kind(c) == "Circuit" and c.PolesNumber == 1:
            rating = _rating(c) or rating
        if (c is not None and A._kind(c) != "Space") or slot not in grid.cell or grid.locked(slot):
            continue
        r, col = grid.cell[slot]
        try:
            if c is not None:                      # a Revit 'Space': make it a spare
                view.RemoveSpace(r, col)
                doc.Regenerate()
            view.AddSpare(r, col)
            doc.Regenerate()
            try:
                view.SetLockSlot(r, col, False)
            except Exception:
                pass
            sp = view.GetCircuitByCell(r, col)
            if sp is not None and rating:
                _set_rating(sp, rating)
            n += 1
        except Exception:
            continue
    if temp:
        doc.Delete(view.Id)
    return n


# ------------------------------------------------------------------ 3-phase spare
from Autodesk.Revit.DB import Transaction, IFailuresPreprocessor, FailureProcessingResult, FailureSeverity


class _RollbackOnError(IFailuresPreprocessor):
    """Drop warnings; on an error roll back this transaction only (no Revit dialog)."""
    def __init__(self):
        self.errors = []

    def PreprocessFailures(self, fa):
        err = False
        for f in fa.GetFailureMessages():
            if f.GetSeverity() == FailureSeverity.Warning:
                fa.DeleteWarning(f)
            else:
                err = True
                self.errors.append(f.GetDescriptionText())
        return FailureProcessingResult.ProceedWithRollBack if err else FailureProcessingResult.Continue


def three_phase_spares(doc, panel, st):
    """After arrange + fill_gaps. In every RCD section that has 3-phase circuits and no
    3-phase spare: the last R/Y/B row of the section whose 3 ways are all single spares
    (or empty) becomes one 3-pole spare starting on R. If no such row exists, the single
    spares stay. Each board runs in its OWN transaction (do not call inside one): if Revit
    refuses, only that change is rolled back. Returns log lines."""
    if not st.get("spares", {}).get("three_phase_spare", True):
        return []
    names = [g["name"] for g in st.get("rcd_groups", [])]
    circs = sorted(A.power_circuits(panel), key=lambda c: c.StartSlot)
    at = {}
    for c in circs:
        for x in range(c.StartSlot, c.StartSlot + c.PolesNumber):
            at[x] = c
    # section of every slot: the group of the nearest circuit above (spares follow it)
    owner, cur, has3, has3sp = {}, None, set(), set()
    last = max(at) if at else 0
    last += (3 - last % 3) % 3
    for slot in range(1, last + 1):
        c = at.get(slot)
        if c is not None and A._kind(c) == "Circuit" and not A.is_feeder(c):
            g = A._get(c, "RCD_Group")
            if g in names:
                cur = g
                if c.PolesNumber >= 3:
                    has3.add(g)
        elif c is not None and A._kind(c) == "Spare" and c.PolesNumber >= 3 and cur:
            has3sp.add(cur)
        owner[slot] = cur
    log = []
    for g in names:
        if g not in has3 or g in has3sp:
            continue
        rows = [s for s in range(1, last + 1, 3)
                if all(owner.get(x) == g for x in (s, s + 1, s + 2))
                and all(at.get(x) is None or (A._kind(at[x]) == "Spare" and at[x].PolesNumber == 1)
                        for x in (s, s + 1, s + 2))]
        if not rows:
            log.append("%s: no free R/Y/B row for a 3-phase spare - single-phase spares kept" % g)
            continue
        s = rows[-1]
        pre = _RollbackOnError()
        t = Transaction(doc, "Load Schedule - 3-phase spare")
        o = t.GetFailureHandlingOptions()
        o.SetFailuresPreprocessor(pre)
        o.SetClearAfterRollback(True)
        t.SetFailureHandlingOptions(o)
        t.Start()
        view, temp = A._view_for(doc, panel)
        doc.Regenerate()
        grid = A._Grid(view)
        try:
            rating = _common([_rating(c) for c in circs if A._kind(c) == "Circuit" and c.PolesNumber >= 3
                              and A._get(c, "RCD_Group") == g])
            for x in (s + 2, s + 1):               # free Y and B
                if at.get(x) is not None:
                    r, col = grid.cell[x]
                    try:
                        view.SetLockSlot(r, col, False)
                    except Exception:
                        pass
                    view.RemoveSpare(r, col)
                    doc.Regenerate()
            grid.refresh()
            r, col = grid.cell[s]
            if at.get(s) is None:
                view.AddSpare(r, col)
                doc.Regenerate()
            try:
                view.SetLockSlot(r, col, False)
            except Exception:
                pass
            c = view.GetCircuitByCell(r, col)
            c.get_Parameter(BuiltInParameter.RBS_ELEC_NUMBER_OF_POLES).Set(3)
            if rating:
                _set_rating(c, rating)
            if temp:
                doc.Delete(view.Id)
            ok = str(t.Commit()) == "Committed"
        except Exception as ex:
            t.RollBack()
            ok = False
            pre.errors.append(str(ex))
        if ok:
            log.append("%s: 3-phase spare at slot %d (R)" % (g, s))
        else:
            log.append("%s: Revit refused the 3-phase spare (%s) - single-phase spares kept"
                       % (g, (pre.errors[0].strip().splitlines()[0] if pre.errors else "unknown")))
    return log


# ------------------------------------------------------------------ board size
WAY_SIZES = [12, 18, 24, 36, 42, 48, 54, 60, 72]       # SP ways of standard TPN boards


def fit_ways(doc, panel, st):
    """After arrange: set the board's number of ways (Max #1 Pole Breakers) to the smallest
    standard size that holds every used way (spares included, whole R/Y/B rows).
    Own transaction (do not call inside one); rolled back alone if Revit refuses.
    Returns a log line or None."""
    sizes = sorted(st.get("way_sizes") or WAY_SIZES)
    used = [c.StartSlot + c.PolesNumber - 1 for c in A.power_circuits(panel) if A._kind(c) != "Space"]
    if not used:
        return None
    need = max(used)
    need += (3 - need % 3) % 3
    want = next((w for w in sizes if w >= need), need)
    p = panel.get_Parameter(BuiltInParameter.RBS_ELEC_MAX_POLE_BREAKERS)
    if p is None or p.IsReadOnly or p.AsInteger() == want:
        return None
    old = p.AsInteger()
    pre = _RollbackOnError()
    t = Transaction(doc, "Load Schedule - board size")
    o = t.GetFailureHandlingOptions()
    o.SetFailuresPreprocessor(pre)
    o.SetClearAfterRollback(True)
    t.SetFailureHandlingOptions(o)
    t.Start()
    try:
        p.Set(want)
        ok = str(t.Commit()) == "Committed"
    except Exception as ex:
        t.RollBack()
        ok = False
        pre.errors.append(str(ex))
    if ok:
        return "ways %d -> %d" % (old, want)
    return "ways kept at %d (Revit refused %d: %s)" % (old, want, (pre.errors[0].strip().splitlines()[0] if pre.errors else "unknown"))


def smdb_ways(n_circuits, st):
    """SMDB / switchboard ways: every outgoing circuit one way, at least `min_spare_pct` spare
    (Wiring Regs 7.8.18) and never fewer than `smdb_min_ways` (company rule, 6)."""
    import math
    ck = st.get("checks", {})
    spare = float(ck.get("min_spare_pct", 10.0)) / 100.0
    need = int(math.ceil(n_circuits / (1.0 - spare) - 1e-9)) if n_circuits else 0
    return max(int(st.get("smdb_min_ways", 6)), need)


def fit_smdb_ways(doc, panel, st):
    """Switchboard part type (SMDB family): one schedule row per circuit, rows = 'Max Number of
    Circuits'. Sets it to smdb_ways(), never below the highest way still in use (spaces and
    locked or unmoved circuits included): Revit refuses that with "The number of circuits on
    the switchboard currently exceeds the value you entered" (seen 2026-12-24). Own
    transaction with a failures preprocessor, so a refusal is logged, not shown as a dialog.
    Returns a log line or None."""
    p = panel.get_Parameter(BuiltInParameter.RBS_ELEC_NUMBER_OF_CIRCUITS)
    if p is None or p.IsReadOnly:
        return None
    circs = A.power_circuits(panel)
    n = len([c for c in circs if A._kind(c) != "Space"])
    top = max([c.StartSlot + max(c.PolesNumber if not A.is_switchboard(panel) else 1, 1) - 1 for c in circs] + [0])
    want = max(smdb_ways(n, st), top)
    old = p.AsInteger()
    if old == want:
        return None
    pre = _RollbackOnError()
    t = Transaction(doc, "Load Schedule - SMDB ways")
    o = t.GetFailureHandlingOptions()
    o.SetFailuresPreprocessor(pre)
    o.SetClearAfterRollback(True)
    t.SetFailureHandlingOptions(o)
    t.Start()
    try:
        p.Set(want)
        ok = str(t.Commit()) == "Committed"
    except Exception as ex:
        try:
            t.RollBack()
        except Exception:
            pass
        ok = False
        pre.errors.append(str(ex))
    note = "" if want == smdb_ways(n, st) else " - way %d still in use; run Arrange to close the gaps" % top
    if ok:
        return "ways %d -> %d (%d circuits)%s" % (old, want, n, note)
    return "ways kept at %d (Revit refused %d: %s)" % (old, want, (pre.errors[0].strip().splitlines()[0] if pre.errors else "unknown"))
