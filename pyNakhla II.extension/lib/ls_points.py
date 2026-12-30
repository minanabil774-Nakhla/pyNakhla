# -*- coding: utf-8 -*-
"""Points-based connected load (company LOAD_SCHEDULE.xlsm method), pyNakhla Load Schedule.

Each final circuit can carry up to three point groups:
    Points_No_1 / Points_Type_1, Points_No_2 / Points_Type_2, Points_No_3 / Points_Type_3
Types are load codes (LTG1, TSSO, WH ...) from the REF sheet library (ls_tables.json
"load_types", plus any rows the designer adds in the Manager window).

    Conn_Load_n   = Points_No_n x watts(Points_Type_n) / 1000     (Excel DB cols S, T, U)
    circuit load  = Conn_Load_1 + Conn_Load_2 + Conn_Load_3       (Excel DB col V/W/X)
    Load_Per_Point= watts of each type joined with "/"            (Excel DB col R)
    diversity type= DIV of Points_Type_1                          (Excel DB col Y)

Load source (settings "load_source"):
    "Revit"  - Revit True Load from the connected families (pyNakhla default)
    "Points" - the points above replace the Revit load wherever a circuit has points
    "Both"   - Revit load is used; circuits whose points total differs by more than
               "both_tolerance_pct" are listed
Pure Python apart from the gp() reader passed in.
"""
PH = ("R", "Y", "B")


def library(T, st):
    """code (upper case) -> {"watts", "div", "desc"}. Designer rows override the REF table."""
    lib = {}
    rows = list(T.get("load_types", [])) + list(st.get("load_types", []) or [])
    for r in rows:
        try:
            code = str(r["code"]).strip().upper()
            if code:
                lib[code] = {"watts": float(r["watts"]), "div": str(r.get("div") or "PWR").strip().upper(),
                             "desc": r.get("desc", "")}
        except (KeyError, TypeError, ValueError):
            continue
    return lib


def _g(v):
    return ("%g" % v) if v is not None else ""


def circuit_points(el, lib, gp):
    """Read the three point groups of a circuit element. Returns a dict."""
    groups, loads, unknown = [], [], []
    for i in (1, 2, 3):
        n = gp(el, "Points_No_%d" % i)
        t = gp(el, "Points_Type_%d" % i)
        try:
            n = int(n or 0)
        except (TypeError, ValueError):
            n = 0
        t = (t or "").strip()
        groups.append((n, t))
        if n and t:
            e = lib.get(t.upper())
            if e is None:
                unknown.append(t)
                loads.append(None)
            else:
                loads.append(n * e["watts"] / 1000.0)
        else:
            loads.append(None)
    first = groups[0][1].upper()
    div = lib[first]["div"] if first in lib else None
    lpp = "/".join(_g(lib[t.upper()]["watts"]) for n, t in groups if t and t.upper() in lib)
    has = any(x for x in loads)
    return {"groups": groups, "loads": loads, "total": sum(x for x in loads if x), "div": div,
            "lpp": lpp, "unknown": unknown, "has": has}


def phase_split(total, slot, poles):
    """Excel / pyNakhla rule: single pole on its own phase, multi-pole split equally."""
    out = dict((p, 0.0) for p in PH)
    poles = max(int(poles or 1), 1)
    phases = [PH[(s - 1) % 3] for s in range(slot, slot + min(poles, 3))]
    for p in phases:
        out[p] += total / float(len(phases))
    return out


def apply(boards, T, st, gp):
    """Attach points data to every final circuit; in Points mode replace its load.
    Returns rows for the report: (board, circuit, revit kW, points kW, diff %, note)."""
    mode = st.get("load_source", "Revit")
    tol = float(st.get("both_tolerance_pct", 10.0) or 0.0)
    lib = library(T, st)
    report = []
    for b in boards:
        for c in b.circuits:
            if c.sub is not None or c.is_space:
                continue
            pts = circuit_points(c.el, lib, gp)
            c.points = pts
            if pts["unknown"]:
                report.append((b.name, c.number, c.total, pts["total"], None,
                               "unknown load code: %s" % ", ".join(pts["unknown"])))
            if not pts["has"]:
                continue
            revit = c.total
            if mode == "Points":
                c.conn = phase_split(pts["total"], c.slot, c.poles)
                if pts["div"]:
                    c.div_override = pts["div"]
            elif mode == "Both":
                base = max(abs(revit), abs(pts["total"]), 1e-9)
                diff = abs(revit - pts["total"]) / base * 100.0
                if diff > tol:
                    report.append((b.name, c.number, revit, pts["total"], diff, "differs by more than %g%%" % tol))
    return report
