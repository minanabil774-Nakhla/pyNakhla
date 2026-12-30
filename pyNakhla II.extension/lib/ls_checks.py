# -*- coding: utf-8 -*-
"""Rule checks on calculated boards (pyNakhla Load Schedule). IronPython 2.7, Revit 2024+.

Every value checked is read from the Revit parameters as they are in the model (the
numbers on the schedules): MCB = circuit Rating, Cable_Rating, RCD_Group / RCD_Rating
(mA), Diversity_Type, board TCL_R / TCL_Y / TCL_B, Max #1 Pole Breakers. Run Calculate
first so they are current; a blank parameter falls back to the calculated value.

Sources: DoE Electricity Wiring Regulations 2020 (DoE/PD/R01/001 v0), printed page numbers.
Each result row: board, rule, status (PASS / FAIL / INFO), detail, kind, reference.
kind tells a reviewer whether a FAIL is mandatory:
    Requirement     - "must" in the regulation
    Recommendation  - "should" / "recommended" in a note
    Guidance        - guidance note or appendix note
    Company rule    - designer / company limit set in the Manager window (not in the regulation)
"""
from Autodesk.Revit.DB import BuiltInParameter

import re

import ls_calc as C

PH = ("R", "Y", "B")
REF = {
    "zones": ("Requirement", "cl. 7.8.6, p.54"),
    "per_rcd": ("Recommendation", "cl. 7.8.6(a) note, p.54"),
    "ways_fdb": ("Recommendation", "cl. 7.8.8 note, p.54"),
    "ways_smdb": ("Recommendation", "cl. 7.8.8 note, p.54"),
    "cable": ("Guidance", "G2 p.183; A6(f) Note 2, p.116"),
    "rcd_ma": ("Requirement", "A5(m) table p.109; Notes 2-3 p.110"),
    "spare": ("Company rule", "Manager > Checks (not in the regulation)"),
    "imbalance": ("Company rule", "Manager > Checks (not in the regulation)"),
    "part_type": ("Company rule", "one row per way in the panel schedule (Excel SMDB / MDB sheets)"),
    "feeder_cb": ("Requirement", "Ib <= In: breaker at least the design current (overload protection, BS 7671 433.1.1)"),
}


def _row(board, key, rule, ok, detail, info=False):
    kind, ref = REF[key]
    return {"board": board.name, "rule": rule, "status": "INFO" if info else ("PASS" if ok else "FAIL"),
            "detail": detail, "kind": kind, "ref": ref}


def phase_loads(b):
    """Connected load per phase in kW from the board's TCL_R / TCL_Y / TCL_B parameters."""
    out = {}
    for p in PH:
        v = C.gp(b.el, "TCL_" + p)
        if v is None:
            return dict((q, (b.res or {}).get("tcl", {}).get(q, 0.0)) for q in PH)
        out[p] = C.kw(v)
    return out


def imbalance(tcl):
    """(max - min) kW and the same as % of the average phase load."""
    v = [tcl[p] for p in PH]
    d = max(v) - min(v)
    avg = sum(v) / 3.0
    return d, (d / avg * 100.0) if avg else 0.0


def _max_poles(b):
    p = C.bip(b.el, BuiltInParameter.RBS_ELEC_MAX_POLE_BREAKERS)
    return p.AsInteger() if p and p.AsInteger() else 0


def _mcb(c):
    """MCB rating (A) from the circuit's Rating parameter."""
    p = C.bip(c.el, BuiltInParameter.RBS_ELEC_CIRCUIT_RATING_PARAM)
    return C.amps(p.AsDouble()) if p and p.HasValue else c.rating


def _rcd_ma(c, groups):
    """mA from the circuit's RCD_Rating text ('40A/30mA'), else EP_mA, else its RCD group."""
    t = C.gp(c.el, "RCD_Rating")
    m = re.search(r"(\d+(?:\.\d+)?)\s*mA", str(t or ""), re.I)
    if m:
        return float(m.group(1))
    v = C.gp(c.el, "EP_mA")
    try:
        if v not in (None, "", 0):
            return float(v)
    except (TypeError, ValueError):
        pass
    g = groups.get(C.gp(c.el, "RCD_Group") or "")
    return float(g["ma"]) if g else None


def _amps_of(rating_text):
    try:
        return float(str(rating_text).strip().split()[0])
    except (TypeError, ValueError, IndexError):
        return None


def _wet(c, words):
    names = " ".join(getattr(c, "rooms", []) or []).lower()
    return any(w and w.lower() in names for w in words)


def _switchboard(b):
    """Switchboard family (one row per way): no Max #1 Pole Breakers, has Max Number of Circuits."""
    import ls_arrange as A
    return A.is_switchboard(b.el)


def check_board(b, st):
    rows = []
    ck = st.get("checks", {})
    groups = dict((g["name"], g) for g in st.get("rcd_groups", []))
    finals = [c for c in b.circuits if c.sub is None and not c.is_space]
    loaded = [c for c in finals if not c.is_spare]

    if b.is_final and C._board_kind(b) not in ("SMDB", "BUSBAR", "MDB") and not _switchboard(b):   # SMDB rules
        # 1. two earth-leakage zones
        used = []
        for c in loaded:
            g = C.gp(c.el, "RCD_Group")
            if g and g != "None" and g not in used:
                used.append(g)
        mp = _max_poles(b)
        if len(used) >= 2:
            rows.append(_row(b, "zones", "At least two earth-leakage zones", True, "RCD groups: %s" % ", ".join(used)))
        elif all(c.poles == 1 for c in loaded) and mp and mp <= 12:
            rows.append(_row(b, "zones", "At least two earth-leakage zones", True,
                             "single-phase DB up to 12 ways: one busbar section and one RCD allowed (note to 7.8.6)", info=True))
        else:
            rows.append(_row(b, "zones", "At least two earth-leakage zones", False,
                             "RCD groups found: %s" % (", ".join(used) or "none")))
        # 2. circuits per RCD
        limit = int(ck.get("max_per_rcd", 9))
        count = {}
        for c in loaded:
            g = C.gp(c.el, "RCD_Group")
            if g and g != "None" and c.poles == 1:
                count[g] = count.get(g, 0) + 1
        over = ["%s: %d" % (g, n) for g, n in sorted(count.items()) if n > limit]
        rows.append(_row(b, "per_rcd", "Max %d single-phase circuits per RCD" % limit, not over,
                         "; ".join(over) or ", ".join("%s: %d" % x for x in sorted(count.items())) or "no RCD groups"))
        # 3. ways
        lim = int(ck.get("fdb_max_ways_3ph", 14))
        rows.append(_row(b, "ways_fdb", "FDB max %d ways 3-phase (%d single-phase)" % (lim, lim * 3), (mp or 0) <= lim * 3,
                         "%d single-pole ways" % mp if mp else "number of ways not set on the panel"))
        # 4. spare ways (company rule)
        if mp:
            occupied = sum(max(c.poles, 1) for c in b.circuits if not (c.is_spare or c.is_space))
            spare = mp - occupied
            pct = spare * 100.0 / mp
            need = float(ck.get("min_spare_pct", 10.0))
            rows.append(_row(b, "spare", "Spare ways >= %g%%" % need, pct >= need,
                             "%d of %d single-pole ways spare / space / empty (%.0f%%)" % (spare, mp, pct)))
        # 5. cable rating >= 1.15 x MCB
        bad = []
        for c in loaded:
            a = _amps_of(C.gp(c.el, "Cable_Rating"))
            m = _mcb(c)
            if a is not None and m and a < 1.15 * m:
                bad.append("%s: %g A < 1.15 x %g A" % (c.number, a, m))
        rows.append(_row(b, "cable", "Cable rating >= 1.15 x MCB rating", not bad, "; ".join(bad) or "all circuits with a cable rating pass"))
        # 6. RCD sensitivity by load type (A5(m)), wet rooms 30 mA (Note 2)
        req_by = st.get("rcd_ma_by_divtype", {})
        words = st.get("wet_room_words", [])
        bad = []
        for c in loaded:
            g = C.gp(c.el, "RCD_Group")
            if not g or g == "None":
                continue
            ma = _rcd_ma(c, groups)
            if ma is None:
                continue
            dt = C.gp(c.el, "Diversity_Type") or (c.res or {}).get("div_type") or ""
            need = 30.0 if _wet(c, words) else req_by.get(dt)
            if need is not None and ma > float(need):
                bad.append("%s (%s%s): %g mA > %g mA" % (c.number, dt, ", wet room" if _wet(c, words) else "",
                                                          ma, float(need)))
        rows.append(_row(b, "rcd_ma", "RCD sensitivity per load type", not bad, "; ".join(bad) or "all circuits within A5(m)"))
    elif b.parent is not None or C._board_kind(b) in ("SMDB", "BUSBAR", "MDB") or _switchboard(b):
        kind = "MDB" if C._board_kind(b) == "MDB" else "SMDB"
        n = len([c for c in b.circuits if not c.is_space])
        wp = C.bip(b.el, BuiltInParameter.RBS_ELEC_NUMBER_OF_CIRCUITS)   # Switchboard part type
        ways = wp.AsInteger() if wp and wp.AsInteger() else n
        if kind == "SMDB":                       # 7.8.8 limits SMDBs; an MDB has no way limit
            lim = int(ck.get("smdb_max_ways_3ph", 18))
            rows.append(_row(b, "ways_smdb", "SMDB max %d ways 3-phase (7.8.8)" % lim, ways <= lim,
                             "%d ways, %d outgoing circuits%s" % (ways, n, "" if ways <= lim else " - split into two SMDBs")))
        # Part Type: only a Switchboard family gives one schedule row per way (Panelboard = one row per pole)
        pt = None
        try:
            pt = b.el.Symbol.Family.get_Parameter(BuiltInParameter.FAMILY_CONTENT_PART_TYPE).AsValueString()
        except Exception:
            pass
        if pt is not None:
            rows.append(_row(b, "part_type", "%s family Part Type = Switchboard" % kind, pt == "Switchboard",
                             "family '%s' is %s%s" % (b.el.Symbol.Family.Name, pt, "" if pt == "Switchboard" else
                                                      " - schedule shows one row per pole; use a Switchboard family (e.g. SMDB)")))
        used = len([c for c in b.circuits if not (c.is_spare or c.is_space)])
        if ways:
            need = float(ck.get("min_spare_pct", 10.0))
            pct = (ways - used) * 100.0 / ways
            rows.append(_row(b, "spare", "Spare ways >= %g%% (7.8.18)" % need, pct >= need,
                             "%d of %d ways spare / empty (%.0f%%)" % (ways - used, ways, pct)))

    # feeder breakers: rating >= design current of the board it feeds
    bad, seen = [], 0
    for c in b.circuits:
        if c.sub is None:
            continue
        ib = (c.res or {}).get("ib")
        if ib is None:
            continue
        seen += 1
        m = _mcb(c)
        if m and m < ib:
            bad.append("%s (%s): %g A < %.1f A" % (c.number, c.sub.name, m, ib))
    if seen:
        rows.append(_row(b, "feeder_cb", "Feeder breaker >= design current", not bad,
                         "; ".join(bad) or "%d feeder(s) pass" % seen))

    # 7. phase imbalance (company rule)
    if b.res or C.gp(b.el, "TCL_R") is not None:
        tcl = phase_loads(b)
        d, pct = imbalance(tcl)
        lim = float(ck.get("imbalance_limit", 10.0))
        unit = ck.get("imbalance_unit", "%")
        ok = (pct <= lim) if unit == "%" else (d <= lim)
        rows.append(_row(b, "imbalance", "Phase imbalance <= %g %s" % (lim, unit), ok,
                         "R %.2f / Y %.2f / B %.2f kW: max - min %.2f kW = %.0f%% of average" % (
                             tcl["R"], tcl["Y"], tcl["B"], d, pct)))
    return rows


def run(boards, st):
    rows = []
    for b in boards:
        rows += check_board(b, st)
    return rows
