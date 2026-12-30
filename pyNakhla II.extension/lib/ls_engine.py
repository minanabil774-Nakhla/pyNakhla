# -*- coding: utf-8 -*-
"""Load schedule calculation engine (pyNakhla).

Pure Python: no Revit API, runs in IronPython 2.7 and CPython 3.
Ports the LOAD_SCHEDULE.xlsm logic (REF tables, DB/SMDB/MDB sheets and the
VOLTAGE DROP sheet). Revit-side code reads circuit/board values, calls these
functions and writes the results back to the LoadSchedule parameters.
"""
import json
import math
import os

PHASES = ("R", "Y", "B")
_HERE = os.path.dirname(os.path.abspath(__file__))


def load_tables(path=None):
    """Lookup tables. <pyNakhla>/Data/LoadSchedule_Tables.xlsx (one sheet per table, every
    value with its reference) is the master; ls_tables.json fills anything it lacks."""
    with open(os.path.join(_HERE, "ls_tables.json")) as f:
        T = json.load(f)
    if path and path.lower().endswith(".json"):
        with open(path) as f:
            T.update(json.load(f))
        return T
    try:
        if not path:
            import ls_paths
            path = ls_paths.data("LoadSchedule_Tables.xlsx", os.path.join(_HERE, "LoadSchedule_Tables.xlsx"))
        if os.path.isfile(path):
            T.update(tables_from_xlsx(path))
    except Exception as ex:                       # a broken workbook must not stop Calculate
        T["_xlsx_error"] = "%s: %s" % (path, ex)
    return T


def _rows(sheet):
    """Rows under the key row (row 3) as dicts, until the first row with an empty first cell."""
    if len(sheet) < 5:
        return []
    keys = [str(k).strip() if k not in (None, "") else None for k in sheet[2]]
    out = []
    for r in sheet[4:]:
        if not r or r[0] in (None, ""):
            break
        out.append(dict((k, (None if v in ("", "-") else v)) for k, v in zip(keys, r) if k))
    return out


def _cols(rows, keys):
    return dict((k, [r.get(k) for r in rows]) for k in keys)


def tables_from_xlsx(path):
    import ls_xlsx
    wb = ls_xlsx.read(path)
    T = {}
    rows = _rows(wb.get("FinalCircuit", []))
    if rows:
        base = [r for r in rows if not r.get("cct")]
        fc = _cols(base, ["mcb", "cable_pn", "cable_e", "rating_30", "rating_40"])
        fc["cable_pn"] = [fmt_cable(v) for v in fc["cable_pn"]]
        for r in rows:
            if str(r.get("cct") or "").upper() == "RAD":
                fc["radial_%d" % int(r["mcb"])] = {"cable_pn": fmt_cable(r.get("cable_pn")), "cable_e": r.get("cable_e"),
                                                   "rating_30": r.get("rating_30"), "rating_40": r.get("rating_40")}
        T["final_circuit"] = fc
    rows = _rows(wb.get("MCBByUse", []))
    if rows:
        T["mcb_by_use"] = [{"use": r.get("use"), "mcb": r.get("mcb"), "cct": str(r.get("cct_type") or "RAD").upper(),
                            "div_types": _list(r.get("div_types"), upper=True), "keywords": _list(r.get("keywords"))}
                           for r in rows]
    rows = _rows(wb.get("Diversity", []))
    if rows:
        T["diversity"] = {"types": [r["type"] for r in rows],
                          "columns": dict((p, [r.get(p) for r in rows]) for p in ("Residential", "Commercial", "Hotel"))}
    rows = _rows(wb.get("LoadTypes", []))
    if rows:
        T["load_types"] = [{"desc": r.get("desc"), "code": r.get("code"), "watts": r.get("watts"), "div": r.get("div")} for r in rows]
    for name, key, cols in (("Cable", "cable", ["size", "cap_2c_1ph", "cap_4c_3ph", "mv_1ph", "mv_3ph", "ecc"]),
                            ("Impedance", "impedance", ["size", "r", "x"]),
                            ("Grouping", "grouping", ["n", "Conduit", "Clipped", "Cable_Tray", "Cable_Ladder"]),
                            ("Electrodes", "electrodes", ["incomer", "number", "size"]),
                            ("FeederCable", "feeder_cable", ["cb", "sets", "size"])):
        rows = _rows(wb.get(name, []))
        if rows:
            T[key] = _cols(rows, cols)
    rows = _rows(wb.get("Constants", []))
    if rows:
        T["constants"] = dict((r["key"], r.get("value")) for r in rows)
    rows = _rows(wb.get("HVBreakdown", []))
    if rows:
        T["hv_breakdown"] = dict((r["type"], r.get("factor") or 0.0) for r in rows)
    return T


def _list(v, upper=False):
    out = [x.strip() for x in str(v or "").split(",") if x.strip()]
    return [x.upper() for x in out] if upper else [x.lower() for x in out]


def fmt_cable(v):
    """1.5 -> '1.5', 4 -> '4.0', '2 x 4.0' stays."""
    if isinstance(v, (int, float)):
        return ("%.1f" % v) if float(v) < 10 else ("%g" % v)
    return v


def lookup(x, keys, values):
    """Excel LOOKUP (approximate): value for the largest key <= x."""
    if x is None:
        return None
    best = None
    for k, v in zip(keys, values):
        if k is None:
            continue
        try:
            if float(k) <= float(x):
                best = v
            else:
                break
        except (TypeError, ValueError):
            continue
    return best


def _num(v, default=0.0):
    try:
        if v in (None, "", "-"):
            return default
        return float(v)
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------- final DBs
def final_circuit_cable(T, mcb_rating, cct_type=None):
    """MCB rating -> (P&N size, earth size, cable rating at 40degC). DB cols E,F,G.
    6A 1.5 / 10A 2.5 / 16A 2.5 / 20A 4.0 / 32A ring 2 x 4.0 / 32A radial 6.0 / 40A 10."""
    fc = T["final_circuit"]
    pn = lookup(mcb_rating, fc["mcb"], fc["cable_pn"])
    m = lookup(mcb_rating, fc["mcb"], fc["mcb"])
    alt = fc.get("radial_%d" % int(m)) if m is not None else None
    if alt and cct_type == "RAD":
        return alt["cable_pn"], alt["cable_e"], alt["rating_40"]
    return (pn,
            lookup(mcb_rating, fc["mcb"], fc["cable_e"]),
            lookup(mcb_rating, fc["mcb"], fc["rating_40"]))


def circuit_type(cable_pn):
    """DB col Q: RING for 2 x 4.0 ring circuits, otherwise RAD."""
    if not cable_pn:
        return ""
    return "RING" if str(cable_pn).replace(" ", "").lower() == "2x4.0" else "RAD"


def diversity_factor(T, div_type, premises="Residential"):
    """DB col Z: INDEX(DicFacTable, MATCH(type), MATCH(premises column))."""
    d = T["diversity"]
    col = d["columns"].get(premises) or d["columns"]["Residential"]
    for t, f in zip(d["types"], col):
        if t == div_type:
            return float(f)
    return 1.0


def phase_split(load_kw, poles, phase=None):
    """Connected load per phase. 3-pole: equal split (Excel N/3).
    1-pole: all on the circuit's phase ('R'/'Y'/'B'). 2-pole: half on each of the two phases."""
    out = dict((p, 0.0) for p in PHASES)
    poles = int(poles or 1)
    if poles >= 3:
        for p in PHASES:
            out[p] = load_kw / 3.0
    elif poles == 2 and phase and len(phase) >= 2:
        for p in phase[:2]:
            out[p] = load_kw / 2.0
    else:
        out[(phase or "R")[0]] = load_kw
    return out


def calc_final_circuit(T, c, premises="Residential"):
    """One final-DB circuit.

    c keys: rating, poles, phase ('R','Y','B' or e.g. 'RY'), load_kw (True Load in kW),
            n_elements, div_type.
    """
    pn, e, rating40 = final_circuit_cable(T, c.get("rating"), c.get("cct_type"))
    load = _num(c.get("load_kw"))
    df = diversity_factor(T, c.get("div_type"), premises) if load else 0.0
    conn = phase_split(load, c.get("poles"), c.get("phase"))
    n = int(_num(c.get("n_elements"), 0))
    return {
        "cable_pn": pn, "cable_e": e, "cable_rating": rating40,
        "circuit_type": circuit_type(pn) if load else "",
        "load_per_point_w": (load * 1000.0 / n) if n else 0.0,
        "diversity_factor": df,
        "conn": conn,
        "div": dict((p, conn[p] * df) for p in PHASES),
        "div_total": load * df,
    }


def board_totals(results, div_types):
    """Footer of a DB/SMDB: TCL & TDL per phase, totals, diversity %, TDL by type."""
    tcl = dict((p, 0.0) for p in PHASES)
    tdl = dict((p, 0.0) for p in PHASES)
    by_type = {}
    for r, t in zip(results, div_types):
        for p in PHASES:
            tcl[p] += r["conn"][p]
            tdl[p] += r["div"][p]
        by_type[t] = by_type.get(t, 0.0) + r["div_total"]
    tcl_t = sum(tcl.values())
    tdl_t = sum(tdl.values())
    return {"tcl": tcl, "tcl_total": tcl_t, "tdl": tdl, "tdl_total": tdl_t,
            "diversity": (tdl_t / tcl_t) if tcl_t else 0.0, "tdl_by_type": by_type}


# ---------------------------------------------------------------- feeders / SMDB / MDB
def feeder_row(sub_totals):
    """SMDB/MDB row for a downstream board: connected & diversified per phase come
    straight from the downstream board's footer; DF = TDL / TCL (Excel P = T/N)."""
    t = sub_totals
    return {"conn": dict(t["tcl"]), "div": dict(t["tdl"]), "div_total": t["tdl_total"],
            "diversity_factor": (t["tdl_total"] / t["tcl_total"]) if t["tcl_total"] else 0.0}


def hv_breakdown(T, tcl_by_hv_type, total_tcl):
    """MDB TAQA HV demand breakdown. 'Other' = total minus all named types."""
    f = T["hv_breakdown"]
    named = dict((k, _num(v)) for k, v in tcl_by_hv_type.items() if k != "Other")
    rows = {}
    other = total_tcl - sum(named.values())
    rows["Other"] = (other, other * f["Other"])
    for k in ("AC", "Motor", "EVSE", "Retail", "Future", "Dead"):
        v = named.get(k, 0.0)
        rows[k] = (v, v * f[k])
    return rows, sum(x[1] for x in rows.values())


def earth_electrodes(T, incomer_rating):
    e = T["electrodes"]
    n = lookup(incomer_rating, e["incomer"], e["number"])
    s = lookup(incomer_rating, e["incomer"], e["size"])
    if n is None and e["incomer"]:          # below the first row (e.g. 40A): its minimum applies
        n, s = e["number"][0], e["size"][0]
    return n, s


# ---------------------------------------------------------------- voltage drop
def grouping_factor(T, n_cables, method="Cable_Tray"):
    g = T["grouping"]
    col = g.get(method) or g["Cable_Tray"]
    n = int(n_cables or 1)
    for k, v in zip(g["n"], col):
        if int(k) == n:
            return float(v)
    return float(col[-1])


def feeder_cable(T, cb_rating):
    """Excel R = LOOKUP(CB, FC_CB_CAPACITY, FC_CABLE_SIZE) (+ sets for reference)."""
    fc = T["feeder_cable"]
    size, sets = lookup(cb_rating, fc["cb"], fc["size"]), lookup(cb_rating, fc["cb"], fc["sets"])
    if size is None and cb_rating and fc["cb"]:   # breaker below the first row (e.g. 20A / 32A):
        size, sets = fc["size"][0], fc["sets"][0]  # the table's smallest feeder (10 mm2, 1 set)
    return size, sets


def mv_per_a_m(T, size, poles, pf):
    """mV/A/m for the cable. 3-phase: R*cos + X*sin from the impedance table
    (X = 0 below 25 mm2, as in Excel). 1-phase: 2-core column of the BS 7671 table;
    where REF has no 1-phase value (>= 25 mm2) use 3-phase x 2/sqrt(3)."""
    imp = T["impedance"]
    r = _num(lookup(size, imp["size"], imp["r"]))
    x = _num(lookup(size, imp["size"], imp["x"]))
    sin = math.sqrt(max(0.0, 1.0 - pf * pf))
    three = r * pf + x * sin
    if int(poles or 3) >= 3:
        return three
    cab = T["cable"]
    for s, v in zip(cab["size"], cab["mv_1ph"]):
        if s is not None and float(s) == float(size) and v:
            return float(v)
    return three * 2.0 / math.sqrt(3.0)


def voltage_drop(T, load_kw, cb_rating, length_m, poles=3, pf=None, n_cables=1,
                 method="Cable_Tray", cable_size=None, parent_cum_pct=0.0):
    """One feeder / circuit, phase-aware.

    load_kw: connected load for feeders to final DBs, diversified load for feeders
             to SMDB/MDB-level boards (same rule as the Excel VOLTAGE DROP sheet).
    Returns current, derated current, cable, ECC, capacity check and VD (V, %, cumulative %).
    """
    c = T["constants"]
    pf = pf or c["pf"]
    three = int(poles or 3) >= 3
    v = c["v_ll"] if three else c["v_ln"]
    n = int(n_cables or 1)
    i = load_kw * 1000.0 / ((math.sqrt(3.0) if three else 1.0) * v * pf)
    gf = grouping_factor(T, n, method)
    i_act = i / c["temp_factor"] / gf
    size = cable_size or feeder_cable(T, cb_rating)[0]
    cab = T["cable"]
    ecc = lookup(size, cab["size"], cab["ecc"])
    cap = lookup(size, cab["size"], cab["cap_4c_3ph" if three else "cap_2c_1ph"])
    i_design = _num(cb_rating) * c["oversize"]
    check = "OK" if cap and (i_design / n) < _num(cap) else "RESIZE"
    mv = mv_per_a_m(T, size, poles, pf)
    imp = T["impedance"]
    dv = i_act / n * _num(length_m) * mv / 1000.0
    pct = dv / v * 100.0
    return {"current": i, "i_act": i_act, "grouping": gf, "cable_size": size, "ecc": ecc,
            "capacity": cap, "check": check, "mv_a_m": mv, "dv": dv, "vd_pct": pct,
            "vd_cum_pct": parent_cum_pct + pct, "voltage": v, "i_design": i_design,
            "r": _num(lookup(size, imp["size"], imp["r"])), "x": _num(lookup(size, imp["size"], imp["x"]))}


def lookup_text(key, sorted_keys):
    """Excel LOOKUP on text (approximate): largest key <= key, case-insensitive.
    Only needed to reproduce Excel results; Revit uses load classifications."""
    best = None
    k = str(key).upper()
    for s in sorted_keys:
        if s is not None and str(s).upper() <= k:
            best = s
        elif s is not None:
            break
    return best
