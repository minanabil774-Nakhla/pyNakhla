# -*- coding: utf-8 -*-
"""Load Schedule calculation in Revit (IronPython 2.7, Revit 2024+).

1. topology: every power board, its circuits, which circuits feed other boards
2. bottom-up: final circuits -> board totals -> feeder rows -> parent totals
3. top-down: feeder cables, voltage drop (cumulative), incomer/feeder data on boards
4. write LoadSchedule parameters, redraw Incomer/RCD blocks on panel schedule views
5. snapshot(): plain dict of everything the Excel export needs (json-serialisable)
"""
from Autodesk.Revit.DB import (FilteredElementCollector, BuiltInCategory, BuiltInParameter,
                               UnitUtils, UnitTypeId, StorageType)
from Autodesk.Revit.DB.Electrical import ElectricalSystemType, PanelScheduleView

import math
import re
import ls_engine as E
import ls_settings as S
from revit_ids import id_value

PH = ("R", "Y", "B")
_EQ = int(BuiltInCategory.OST_ElectricalEquipment)


# ------------------------------------------------------------------ small helpers
def kw(v_internal):
    return UnitUtils.ConvertFromInternalUnits(v_internal, UnitTypeId.Watts) / 1000.0


def to_w(v_kw):
    return UnitUtils.ConvertToInternalUnits((v_kw or 0.0) * 1000.0, UnitTypeId.Watts)


def amps(v):
    return UnitUtils.ConvertFromInternalUnits(v, UnitTypeId.Amperes)


def meters(v):
    return UnitUtils.ConvertFromInternalUnits(v, UnitTypeId.Meters)


def bip(el, b):
    try:
        return el.get_Parameter(b)
    except Exception:
        return None


def gp(el, name, default=None):
    """Read a parameter by name -> python value (doubles in internal units)."""
    p = el.LookupParameter(name)
    if p is None or not p.HasValue:
        return default
    st = p.StorageType
    if st == StorageType.String:
        v = p.AsString()
        return v if v not in (None, "") else default
    if st == StorageType.Integer:
        return p.AsInteger()
    if st == StorageType.Double:
        return p.AsDouble()
    return default


def sp(el, name, value, log=None):
    """Write a parameter by name; doubles must already be in internal units."""
    p = el.LookupParameter(name)
    if p is None or p.IsReadOnly:
        if log is not None and p is None:
            log.add(name)
        return
    try:
        st = p.StorageType
        if value is None:
            if st == StorageType.String:
                p.Set("")
            return
        if st == StorageType.String:
            p.Set(str(value))
        elif st == StorageType.Integer:
            p.Set(int(round(float(value))))
        elif st == StorageType.Double:
            p.Set(float(value))
    except Exception:
        pass


def fmt_num(v):
    if v is None or v == "":                     # IronPython: float(None) is a SystemError
        return ""
    try:
        f = float(v)
        return str(int(f)) if f == int(f) else ("%g" % f)
    except Exception:
        return str(v)


def board_name(el):
    p = bip(el, BuiltInParameter.RBS_ELEC_PANEL_NAME)
    return (p.AsString() if p else None) or el.Name


# ------------------------------------------------------------------ model
class Circ(object):
    def __init__(self, el):
        self.el = el
        self.number = el.CircuitNumber or ""
        self.slot = el.StartSlot
        self.poles = el.PolesNumber
        p = bip(el, BuiltInParameter.RBS_ELEC_CIRCUIT_RATING_PARAM)
        self.rating = amps(p.AsDouble()) if p and p.HasValue else 0.0
        p = bip(el, BuiltInParameter.RBS_ELEC_CIRCUIT_NAME)
        self.name = (p.AsString() if p else "") or ""
        p = bip(el, BuiltInParameter.CIRCUIT_LOAD_CLASSIFICATION_PARAM)
        self.load_class = (p.AsString() if p else "") or ""
        p = bip(el, BuiltInParameter.CIRCUIT_LOAD_CLASSIFICATION_ABBREVIATION_PARAM)
        self.load_abbr = (p.AsString() if p else "") or self.load_class
        p = bip(el, BuiltInParameter.RBS_ELEC_CIRCUIT_NUMBER_OF_ELEMENTS_PARAM)
        self.n_el = p.AsInteger() if p else 0
        self.conn = {}
        for ph, b in zip(PH, (BuiltInParameter.RBS_ELEC_TRUE_LOAD_PHASEA,
                              BuiltInParameter.RBS_ELEC_TRUE_LOAD_PHASEB,
                              BuiltInParameter.RBS_ELEC_TRUE_LOAD_PHASEC)):
            q = bip(el, b)
            self.conn[ph] = kw(q.AsDouble()) if q and q.HasValue else 0.0
        p = bip(el, BuiltInParameter.RBS_ELEC_CIRCUIT_LENGTH_PARAM)
        self.length_m = meters(p.AsDouble()) if p and p.HasValue else 0.0
        lo = gp(el, "Length_Override")
        if lo:
            self.length_m = meters(lo)
        try:
            ctype = str(el.CircuitType)
        except Exception:
            ctype = "Circuit"
        self.is_spare = ctype == "Spare"
        self.is_space = ctype == "Space"
        self.sub = None            # Board fed by this circuit
        self.res = {}              # results
        self.rooms = []
        try:
            for x in el.Elements:
                if x.Category and id_value(x.Category.Id) == _EQ:
                    self.sub_el = x
                else:
                    r = getattr(x, "Room", None)
                    rn = bip(r, BuiltInParameter.ROOM_NAME) if r is not None else None
                    rn = rn.AsString() if rn else None
                    if rn and rn not in self.rooms:
                        self.rooms.append(rn)
        except Exception:
            pass

    @property
    def total(self):
        return sum(self.conn.values())


class Board(object):
    def __init__(self, el):
        self.el = el
        self.name = board_name(el)
        self.circuits = []
        self.parent = None         # Circ feeding this board
        self.res = {}

    @property
    def children(self):
        return [c.sub for c in self.circuits if c.sub is not None]

    @property
    def is_final(self):
        return not self.children


def topology(doc):
    boards = {}
    for el in FilteredElementCollector(doc).OfCategory(BuiltInCategory.OST_ElectricalEquipment).WhereElementIsNotElementType():
        if el.MEPModel is None:
            continue
        boards[id_value(el.Id)] = Board(el)
    for b in boards.values():
        try:
            systems = list(b.el.MEPModel.GetAssignedElectricalSystems())
        except Exception:
            systems = []
        for s in systems:
            if s.SystemType != ElectricalSystemType.PowerCircuit:
                continue
            c = Circ(s)
            sub = getattr(c, "sub_el", None)
            if sub is not None and id_value(sub.Id) in boards:
                c.sub = boards[id_value(sub.Id)]
                c.sub.parent = c
            b.circuits.append(c)
        b.circuits.sort(key=lambda x: (x.slot, x.number))
    used = [b for b in boards.values() if b.circuits or b.parent]
    roots = [b for b in used if b.parent is None]
    return used, roots


# ------------------------------------------------------------------ calculation
def _premises(board, st):
    return gp(board.el, "Premises_Type") or st["premises"]


def calc_board(b, T, st):
    """Bottom-up for one board (children first)."""
    for ch in b.children:
        calc_board(ch, T, st)
    prem = _premises(b, st)
    rows, types = [], []
    for c in b.circuits:
        if c.sub is not None:                                   # feeder row
            t = c.sub.res
            r = E.feeder_row(t)
            r["div_type"] = "SMDB" if not c.sub.is_final else "DB"
            r["cable_pn"] = r["cable_e"] = r["cable_rating"] = None
            types.append("")
        elif c.is_space or (c.is_spare and not c.total):
            r = {"conn": dict((p, 0.0) for p in PH), "div": dict((p, 0.0) for p in PH),
                 "div_total": 0.0, "diversity_factor": 0.0, "div_type": ""}
            types.append("")
        else:                                                   # final circuit
            dt = getattr(c, "div_override", None) or S.div_type_for(st, c.load_class)
            if _is_yes(c.el, "Diversity_Type_Lock"):            # keep the Diversity_Type typed on the circuit
                dt = (gp(c.el, "Diversity_Type", "") or "").strip() or dt
            # CCT Type / MCB by use from the MCBByUse table (LoadSchedule_Tables.xlsx)
            rule = use_rule(T, dt, c.load_class)
            c.cct_default = rule["cct"]
            if _is_yes(c.el, "CCT_Type_Manual"):
                cct = (gp(c.el, "Circuit_Type", "") or "").strip().upper()
            else:
                cct = rule["cct"]
            plan_mcb(c, T, rule, cct, st)
            r = E.calc_final_circuit(T, {"rating": c.rating, "poles": c.poles, "load_kw": c.total,
                                         "n_elements": c.n_el, "div_type": dt, "cct_type": cct}, prem)
            # Revit already splits the load by phase: keep it, apply the factor per phase
            r["conn"] = dict(c.conn)
            if _is_yes(c.el, "Diversity_Lock"):                 # keep the Diversity_Factor typed on the circuit
                df = locked_factor(c.el)
                if df is not None:
                    r["diversity_factor"] = df
            r["div"] = dict((p, c.conn[p] * r["diversity_factor"]) for p in PH)
            r["div_total"] = c.total * r["diversity_factor"]
            r["div_type"] = dt
            types.append(dt)
        c.res = r
        rows.append(r)
    tot = E.board_totals(rows, types)
    # feeder rows: their diversified load counts under the sub-board's own types
    for c in b.circuits:
        if c.sub is not None:
            for k, v in c.sub.res.get("tdl_by_type", {}).items():
                tot["tdl_by_type"][k] = tot["tdl_by_type"].get(k, 0.0) + v
            tot["tdl_by_type"].pop("", None)
    tot["load_after_div"] = tot["tdl_total"] * (1.0 if b.is_final else st["smdb_factor"])
    b.res = tot


def calc_feeders(b, T, st, parent_cum=0.0):
    """Top-down: feeder cable + voltage drop for every circuit that feeds a board."""
    b.res["vd_cum_in"] = parent_cum
    for c in b.circuits:
        if c.sub is None:
            continue
        sub = c.sub
        load = sub.res["tcl_total"] if sub.is_final else sub.res["load_after_div"]
        size_set = gp(c.el, "Cable_Size")
        size = None
        if size_set and (not st["overwrite_cables"] or _is_yes(c.el, "PN_E_Lock")):
            try:
                size = float(str(size_set).split("x")[-1])
            except ValueError:
                size = None
        n = int(gp(c.el, "Cable_Qty") or 1)
        pf = gp(c.el, "PF") or st["pf"]
        method = gp(c.el, "Install_Method") or st["install_method"]
        plan_feeder_cb(c, T, load, pf)          # breaker from the load, unless MCB_Lock is ticked
        vd = E.voltage_drop(T, load, c.rating, c.length_m, poles=c.poles, pf=pf, n_cables=n,
                            method=method, cable_size=size, parent_cum_pct=parent_cum)
        vd.update({"load_kw": load, "n": n, "pf": pf, "method": method, "length": c.length_m})
        c.res["vd"] = vd
        calc_feeders(sub, T, st, vd["vd_cum_pct"])


FEEDER_CB = [40, 63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630, 800, 1000, 1250, 1600, 2000, 2500, 3200, 4000]


def feeder_design_current(T, load_kw, poles, pf):
    """Ib of a feeder: kW / (sqrt3 x 400 V x pf) for 3-phase, kW / (230 V x pf) for 1-phase."""
    c = T.get("constants") or {}
    three = int(poles or 3) >= 3
    v = (c.get("v_ll") or 400.0) if three else (c.get("v_ln") or 230.0)
    pf = pf or c.get("pf") or 0.85
    return (load_kw or 0.0) * 1000.0 / ((math.sqrt(3.0) if three else 1.0) * v * pf)


def feeder_cb(T, current):
    """Smallest standard breaker >= the design current, never below 40A (the FeederCable
    sheet's first row, LOAD SCHEDULE.xlsm VOLTAGE DROP column N); the cable then follows
    the breaker through FeederCable."""
    steps = sorted(set([int(x) for x in ((T.get("feeder_cable") or {}).get("cb") or []) if x] + FEEDER_CB))
    for cb in steps:
        if cb >= 40 and cb >= current:
            return cb
    return steps[-1]


def plan_feeder_cb(c, T, load_kw, pf):
    """Feeder breaker (circuit Rating) from the load it carries: diversified load for SMDB /
    MDB-level boards, connected load for final DBs (Wiring Regs 7.5.10 note, as in the
    Excel VOLTAGE DROP sheet). MCB_Lock ticked, or a rating typed since the last default
    (MCB_Default), keeps the typed rating; write_mcb writes it in the transaction."""
    c.mcb_auto = None
    c.mcb_userlock = False
    c.res["ib"] = feeder_design_current(T, load_kw, c.poles, pf)
    if _is_yes(c.el, "MCB_Lock"):
        return
    last = gp(c.el, "MCB_Default", "")
    try:
        if last and abs(float(last) - c.rating) > 0.01:
            c.mcb_userlock = True
            return
    except ValueError:
        pass
    cb = feeder_cb(T, c.res["ib"])
    c.rating = float(cb)
    c.mcb_auto = cb


def hv_breakdown(root, T):
    """MDB TAQA breakdown: connected load of circuits tagged HV_Load_Type anywhere below."""
    tagged = {}

    def walk(b):
        for c in b.circuits:
            t = gp(c.el, "HV_Load_Type")
            if t and t != "Other":
                tagged[t] = tagged.get(t, 0.0) + (c.sub.res["tcl_total"] if c.sub else c.total)
            elif c.sub is not None:
                walk(c.sub)
    walk(root)
    rows, tdl = E.hv_breakdown(T, tagged, root.res["tcl_total"])
    root.res["hv"] = rows
    root.res["hv_tdl"] = tdl


def run(doc, T=None, st=None):
    T = T or E.load_tables()
    st = st or S.load()
    boards, roots = topology(doc)
    for r in roots:
        calc_board(r, T, st)
        calc_feeders(r, T, st, 0.0)
        if r.children:
            hv_breakdown(r, T)
    return boards, roots, T, st


# ------------------------------------------------------------------ write to Revit
def rcd_summary(b, st):
    names = []
    for c in b.circuits:
        g = gp(c.el, "RCD_Group")
        if g and g != "None" and g not in names:
            names.append(g)
    by = dict((g["name"], g) for g in st["rcd_groups"])
    return " + ".join("%sA/%smA" % (fmt_num(by[n]["rating"]), fmt_num(by[n]["ma"])) for n in names if n in by)


def write(doc, boards, T, st):
    """Write results to parameters. Call inside a Transaction. Returns missing param names."""
    missing = set()
    for b in boards:
        r = b.res
        if not r:
            continue
        for ph in PH:
            sp(b.el, "TCL_" + ph, to_w(r["tcl"][ph]), missing)
            sp(b.el, "TDL_" + ph, to_w(r["tdl"][ph]), missing)
        sp(b.el, "TCL_Total", to_w(r["tcl_total"]), missing)
        sp(b.el, "TDL_Total", to_w(r["tdl_total"]), missing)
        sp(b.el, "Overall_Diversity", r["diversity"], missing)
        for t in ("PWR", "LTG", "WH", "MO", "AC"):
            sp(b.el, "TDL_" + t, to_w(r["tdl_by_type"].get(t, 0.0)), missing)
        sp(b.el, "Load_After_Diversity", to_w(r["load_after_div"]))
        sp(b.el, "RCD_Summary", rcd_summary(b, st), missing)
        area = gp(b.el, "Gross_Area")
        if area:
            m2 = UnitUtils.ConvertFromInternalUnits(area, UnitTypeId.SquareMeters)
            sp(b.el, "W_per_sqm", r["tdl_total"] * 1000.0 / m2 if m2 else 0.0, missing)
        if b.parent is not None:                                  # data from the feeding circuit
            vd = b.parent.res.get("vd", {})
            # Incomer follows the feeding breaker unless the board's Incomer_Lock is ticked
            if not incomer_locked(b.el) or not gp(b.el, "Incomer_Rating"):
                sp(b.el, "Incomer_Rating", UnitUtils.ConvertToInternalUnits(b.parent.rating, UnitTypeId.Amperes))
            sp(b.el, "Feeder_Cable_Qty", vd.get("n", 1), missing)
            if _is_yes(b.parent.el, "PN_E_Lock"):             # locked P&N / E on the feeder
                sp(b.el, "Feeder_Cable_Size", gp(b.parent.el, "Cable_Size", ""), missing)
                sp(b.el, "Feeder_ECC_Size", gp(b.parent.el, "ECC_Size", ""), missing)
            else:
                sp(b.el, "Feeder_Cable_Size", fmt_num(vd.get("cable_size")), missing)
                sp(b.el, "Feeder_ECC_Size", fmt_num(vd.get("ecc")), missing)
            sp(b.el, "Feeder_Cable_Type", gp(b.parent.el, "Cable_Type") or st["feeder_cable_type"], missing)
        elif not incomer_locked(b.el) or not gp(b.el, "Incomer_Rating"):
            # no feeding circuit in the model: the board's own Mains rating, else sized from
            # the load (smallest breaker in FeederCable >= highest phase current, min 40A)
            m = bip(b.el, BuiltInParameter.RBS_ELEC_MAINS)
            if m is not None and m.HasValue and m.AsDouble():
                sp(b.el, "Incomer_Rating", m.AsDouble(), missing)
            else:
                a = incomer_from_load(T, r, st)
                if a:
                    sp(b.el, "Incomer_Rating", UnitUtils.ConvertToInternalUnits(float(a), UnitTypeId.Amperes), missing)
        if not gp(b.el, "Incomer_Type"):
            sp(b.el, "Incomer_Type", "ISOLATOR", missing)
        if b.parent is None:
            inc = gp(b.el, "Incomer_Rating")
            if inc:
                n, s = E.earth_electrodes(T, amps(inc))
                sp(b.el, "Earth_Electrodes", "%s x %s mm2" % (fmt_num(n), fmt_num(s)), missing)
        if "hv" in r:
            for k, (tcl, tdl) in r["hv"].items():
                sp(b.el, "HV_%s_TCL" % k, to_w(tcl), missing)
                sp(b.el, "HV_%s_TDL" % k, to_w(tdl), missing)
            sp(b.el, "HV_TCL_Total", to_w(sum(x[0] for x in r["hv"].values())))   # MDB template TOTAL row
            sp(b.el, "HV_TDL_Total", to_w(r.get("hv_tdl", 0.0)))
        _default_no(b.el, "Incomer_Lock")                 # Yes/No boxes start unticked, not blank
        for c in b.circuits:
            _default_no(c.el, "RCD_Manual")
            _default_no(c.el, "CCT_Type_Manual")
            _default_no(c.el, "Description_Lock")
            _default_no(c.el, "PN_E_Lock")
            _default_no(c.el, "MCB_Lock")
            _default_no(c.el, "Diversity_Lock")
            _default_no(c.el, "Diversity_Type_Lock")
            write_mcb(c)
            set_description(c)
            sp(c.el, "SP_TP", "TP" if c.poles >= 3 else ("DP" if c.poles == 2 else "SP"), missing)
            cr = c.res
            if not cr:
                continue
            sp(c.el, "Diversity_Type", cr.get("div_type"), missing)
            sp(c.el, "Diversity_Factor", cr.get("diversity_factor"), missing)
            for ph in PH:
                sp(c.el, "Div_Load_" + ph, to_w(cr["div"][ph]), missing)
            sp(c.el, "Div_Load_Total", to_w(cr["div_total"]), missing)
            keep = not st["overwrite_cables"]
            pne_lock = _is_yes(c.el, "PN_E_Lock")     # ticked: P&N and E sizes stay as typed
            if c.sub is not None:
                vd = cr.get("vd", {})
                if not pne_lock:
                    if not (keep and gp(c.el, "Cable_Size")):
                        sp(c.el, "Cable_Size", fmt_num(vd.get("cable_size")), missing)
                    sp(c.el, "ECC_Size", fmt_num(vd.get("ecc")), missing)
                if not gp(c.el, "Cable_Type"):
                    sp(c.el, "Cable_Type", st["feeder_cable_type"], missing)
                if not gp(c.el, "Cable_Qty"):
                    sp(c.el, "Cable_Qty", vd.get("n", 1), missing)
                sp(c.el, "Cable_Cores", "4C" if c.poles >= 3 else "2C", missing)
                sp(c.el, "VD_Percent", vd.get("vd_pct"), missing)
                sp(c.el, "VD_Cumulative", vd.get("vd_cum_pct"), missing)
                sp(c.el, "Cable_Check", vd.get("check"), missing)
            elif c.total:
                if not pne_lock and not (keep and gp(c.el, "Cable_Size")):
                    sp(c.el, "Cable_Size", cr.get("cable_pn"), missing)
                    sp(c.el, "ECC_Size", fmt_num(cr.get("cable_e")), missing)
                sp(c.el, "Cable_Rating", cr.get("cable_rating"), missing)
                # CCT Type: lighting RAD, sockets (PWR) RING, others RAD; a circuit with
                # CCT_Type_Manual ticked keeps the type typed on it
                if not _is_yes(c.el, "CCT_Type_Manual"):
                    sp(c.el, "Circuit_Type", getattr(c, "cct_default", None) or "RAD", missing)
                sp(c.el, "Load_Per_Point", "%g" % round(cr.get("load_per_point_w", 0.0), 1) if c.n_el else "", missing)
                if not gp(c.el, "Cable_Type"):
                    sp(c.el, "Cable_Type", st["final_cable_type"], missing)
    return sorted(missing)


def redraw_blocks(doc, boards, st, blocks_module):
    """Incomer/RCD merged blocks on every FDB panel schedule view."""
    by_board = dict((id_value(b.el.Id), b) for b in boards)
    n = 0
    for v in FilteredElementCollector(doc).OfClass(PanelScheduleView):
        if v.IsPanelScheduleTemplate():
            continue
        try:
            tpl = doc.GetElement(v.GetTemplate())
            if tpl is None or not tpl.Name.startswith("FDB"):
                continue
            b = by_board.get(id_value(v.GetPanel()))
            if b is None:
                continue
            blocks_module.apply_blocks(doc, v, b.el, st["rcd_groups"])
            n += 1
        except Exception:
            continue
    return n


# ------------------------------------------------------------------ Excel rows (company format)
def _r2(v):
    """Round for display; zero -> None so empty phase cells stay blank like the Excel."""
    if v is None:
        return None
    v = round(v, 4)
    return v if abs(v) > 1e-9 else None


def _circuit_row(c, by, st):
    cr = c.res or {}
    g = gp(c.el, "RCD_Group")
    feeder = c.sub is not None
    return {
        "rating": round(c.rating, 1) if c.rating else None,
        "load_name": board_name(c.sub.el) if feeder else (c.name or c.load_class),
        "rooms": ", ".join(c.rooms), "sp_tp": "TP" if c.poles >= 3 else "SP", "EP_mA": gp(c.el, "EP_mA"),
        "rcd": ("RCD Rating %sA/%smA" % (fmt_num(by[g]["rating"]), fmt_num(by[g]["ma"]))) if g in by else "",
        "Cable_Type": gp(c.el, "Cable_Type", ""), "Cable_Qty": gp(c.el, "Cable_Qty") or cr.get("vd", {}).get("n"),
        "Cable_Cores": gp(c.el, "Cable_Cores", ""), "Cable_Size": gp(c.el, "Cable_Size", ""),
        "ECC_Size": gp(c.el, "ECC_Size", ""), "Cable_Rating": gp(c.el, "Cable_Rating", ""),
        "Circuit_Type": gp(c.el, "Circuit_Type", ""), "Load_Per_Point": gp(c.el, "Load_Per_Point", ""),
        "Diversity_Type": cr.get("div_type", ""), "Diversity_Factor": _r2(cr.get("diversity_factor")),
        "Remarks": gp(c.el, "Remarks", ""), "spare": c.is_spare or c.is_space,
    }


DEFAULT_USE = [                       # used only when LoadSchedule_Tables.xlsx has no MCBByUse sheet
    {"use": "Hand dryer", "div_types": [], "keywords": ["hand dryer"], "mcb": 20, "cct": "RAD"},
    {"use": "Industrial socket", "div_types": [], "keywords": ["industrial", "ind.", "ind socket"], "mcb": 20, "cct": "RAD"},
    {"use": "Isolator", "div_types": [], "keywords": ["isolator"], "mcb": 20, "cct": "RAD"},
    {"use": "Cooker", "div_types": ["CCU"], "keywords": ["cooker", "cook", "ccu"], "mcb": 32, "cct": "RAD"},
    {"use": "Chiller", "div_types": [], "keywords": ["chiller"], "mcb": 40, "cct": "RAD"},
    {"use": "Lighting", "div_types": ["LTG"], "keywords": [], "mcb": 10, "cct": "RAD"},
    {"use": "Ring sockets", "div_types": [], "keywords": ["socket", "flex", "power"], "mcb": 32, "cct": "RING"},
    {"use": "Other", "div_types": [], "keywords": [], "mcb": 20, "cct": "RAD"}]
MCB_STEPS = [6, 10, 16, 20, 32, 40]          # when the FinalCircuit sheet has no MCB list


def use_rule(T, div_type, load_class):
    """First MCBByUse row whose diversity type matches or whose keyword is in the load
    classification (a row with both blank matches anything)."""
    n = (load_class or "").lower()
    rules = T.get("mcb_by_use") or DEFAULT_USE
    for r in rules:
        dts, kws = r.get("div_types") or [], r.get("keywords") or []
        if (not dts and not kws) or (div_type or "").upper() in dts or any(k in n for k in kws):
            return r
    return {"use": "", "mcb": None, "cct": "RAD"}


def default_mcb(T, rule, cct, kw, poles, st):
    """MCB for the matched use; a typed CCT type that differs takes the first rule with that
    type (e.g. CCT_Type_Manual = RING -> ring MCB). Stepped up while the design current is
    higher than it; None = leave the circuit's rating (load above the steps)."""
    if cct and cct != rule.get("cct"):
        alt = [r for r in (T.get("mcb_by_use") or DEFAULT_USE) if r.get("cct") == cct]
        if alt:
            rule = alt[0] if cct == "RING" else alt[-1]
    m = rule.get("mcb")
    if not m:
        return None
    pf = st.get("pf") or 0.85
    i = (kw or 0.0) * 1000.0 / ((3 ** 0.5) * 400.0 * pf if poles >= 3 else 230.0 * pf)
    steps = sorted(set(int(x) for x in T.get("final_circuit", {}).get("mcb", []) if x)) or MCB_STEPS
    for step in steps:
        if step >= float(m) and step >= i:
            return step
    return None


def plan_mcb(c, T, rule, cct, st):
    """Before sizing: set c.rating to the default MCB unless MCB_Lock is ticked. A rating
    changed by hand since the last default (MCB_Default) counts as locked, and
    write_mcb ticks the box."""
    c.mcb_auto = None
    c.mcb_userlock = False
    if _is_yes(c.el, "MCB_Lock"):
        return
    last = gp(c.el, "MCB_Default", "")
    try:
        if last and abs(float(last) - c.rating) > 0.01:
            c.mcb_userlock = True
            return
    except ValueError:
        pass
    m = default_mcb(T, rule, cct, c.total, c.poles, st)
    if m:
        c.rating = float(m)
        c.mcb_auto = m


def write_mcb(c):
    """Inside the Calculate transaction: write the planned MCB, or lock a typed one."""
    el = c.el
    try:
        if getattr(c, "mcb_userlock", False):
            lk = el.LookupParameter("MCB_Lock")
            if lk is not None and not lk.IsReadOnly:
                lk.Set(1)
            sp(el, "MCB_Default", "%g" % c.rating)   # unticking the lock restores the default
        elif getattr(c, "mcb_auto", None):
            p = bip(el, BuiltInParameter.RBS_ELEC_CIRCUIT_RATING_PARAM)
            if p is not None and not p.IsReadOnly and (not p.HasValue or abs(amps(p.AsDouble()) - c.mcb_auto) > 0.01):
                p.Set(UnitUtils.ConvertToInternalUnits(float(c.mcb_auto), UnitTypeId.Amperes))
            sp(el, "MCB_Default", "%g" % c.mcb_auto)
    except Exception:
        pass


def set_description(c):
    """Circuit Description (Load Name) defaults to the load classification. Ticking
    Description_Lock keeps a typed one; editing the name in Revit also ticks it, because
    the last default written is remembered in Description_Default. Feeders, spares and
    spaces are left alone."""
    if c.sub is not None or c.is_spare or c.is_space or not c.load_class:
        return
    el = c.el
    if _is_yes(el, "Description_Lock"):
        return
    p = bip(el, BuiltInParameter.RBS_ELEC_CIRCUIT_NAME)
    if p is None or p.IsReadOnly:
        return
    cur = p.AsString() or ""
    last = gp(el, "Description_Default", "") or ""
    want = c.load_class
    if last and cur and cur != last and cur != want:      # typed by the user -> lock it
        lk = el.LookupParameter("Description_Lock")
        try:
            if lk is not None and not lk.IsReadOnly:
                lk.Set(1)
            sp(el, "Description_Default", cur)   # so unticking the lock restores the default
        except Exception:
            pass
        return
    try:
        if cur != want:
            p.Set(want)
        c.name = want
        if last != want:
            sp(el, "Description_Default", want)
    except Exception:
        pass


def _is_yes(el, name):
    p = el.LookupParameter(name)
    try:
        return bool(p and p.HasValue and p.AsInteger() == 1)
    except Exception:
        return False


def _default_no(el, name):
    """A Yes/No parameter with no value yet is set to No (an unticked box)."""
    p = el.LookupParameter(name)
    try:
        if p is not None and not p.IsReadOnly and not p.HasValue:
            p.Set(0)
    except Exception:
        pass


def locked_factor(el):
    """Diversity_Factor typed on a circuit as a fraction (0.66); 66 or '66%' read as 66 %."""
    v = gp(el, "Diversity_Factor")
    try:
        f = float(str(v).replace("%", "").strip()) if v not in (None, "") else None
    except ValueError:
        return None
    if f is None or f < 0:
        return None
    return f / 100.0 if f > 1.0 else f


def incomer_from_load(T, r, st):
    """Incomer for a board with no feeding circuit: highest phase current of the connected
    load (kW / (230 V x pf)) -> smallest breaker of the FeederCable sheet at or above it,
    never below 40A (LOAD SCHEDULE.xlsm DB incomers: 40 / 63 / 80A)."""
    pf = st.get("pf") or 0.85
    v = (T.get("constants") or {}).get("v_ln") or 230.0
    i = max([(r.get("tcl") or {}).get(p, 0.0) for p in PH] + [0.0]) * 1000.0 / (v * pf)
    for cb in sorted((T.get("feeder_cable") or {}).get("cb") or [40, 63, 80, 100, 125, 160, 200, 250]):
        if cb >= 40 and cb >= i:
            return cb
    return None


def incomer_locked(el):
    """Incomer_Lock = Yes on the board: Calculate keeps its Incomer rating/type and the
    Incomer cell on its schedule is left as typed."""
    p = el.LookupParameter("Incomer_Lock")
    try:
        return bool(p and p.HasValue and p.AsInteger() == 1)
    except Exception:
        return False


def circuit_ref(c, kind, index):
    """CCT Ref = the Revit circuit number (as shown in the panel schedule).
    Only a circuit without a number falls back to the Excel-style reference:
    FDB phase + way per pole (R1 / B1,R2,Y2); SMDB / MDB / BUSBAR RYB<n> / <phase><n>."""
    if c.number:
        return c.number
    if kind.startswith("FDB"):
        return ",".join("%s%d" % (PH[(s - 1) % 3], (s - 1) // 3 + 1) for s in range(c.slot, c.slot + max(c.poles, 1)))
    ph = PH[(c.slot - 1) % 3]
    return ("RYB%d" % index) if c.poles >= 3 else ("%s%d" % (ph, index))


def _excel_rows(b, kind, by, st):
    """FDB: one row per slot (R1, Y1, B1, R2 ...), multi-pole circuits spread over their
    phase rows, empty slots as 'Space'.  SMDB/MDB/BUSBAR: one row per circuit, RYB1 / R1 ..."""
    rows = []
    if kind.startswith("FDB"):
        mp = bip(b.el, BuiltInParameter.RBS_ELEC_MAX_POLE_BREAKERS)
        last = max([c.slot + c.poles - 1 for c in b.circuits] + [mp.AsInteger() if mp else 0])
        at = {}
        for c in b.circuits:
            for k in range(c.poles):
                at[c.slot + k] = (c, k)
        for s in range(1, last + 1):
            ph = PH[(s - 1) % 3]
            ref = "%s%d" % (ph, (s - 1) // 3 + 1)
            if s not in at:
                rows.append({"ckt": ref, "load_name": "Space", "spare": True})
                continue
            c, k = at[s]
            cr = c.res or {}
            row = _circuit_row(c, by, st)
            row["ckt"] = ref
            if c.is_space:
                row.update({"load_name": "Space", "rating": None})
            elif c.is_spare and not c.total:
                row["load_name"] = "Spare"
            # this row carries only its own phase
            for p in PH:
                row["conn_" + p] = _r2(cr.get("conn", {}).get(p)) if p == ph else None
                row["Div_Load_" + p] = _r2(cr.get("div", {}).get(p)) if p == ph else None
            row["conn_total"] = _r2(cr.get("conn", {}).get(ph))
            row["Div_Load_Total"] = _r2(cr.get("div", {}).get(ph))
            if k == 0 and c.total and c.sub is None:          # points & per-type kW on the first row only
                row["pts1_qty"], row["pts1_type"], row["pts1_kw"] = c.n_el, c.load_abbr, _r2(c.total)
            elif k > 0:
                row["Load_Per_Point"] = ""
            rows.append(row)
        return rows
    for i, c in enumerate(b.circuits):
        cr = c.res or {}
        row = _circuit_row(c, by, st)
        ph = PH[(c.slot - 1) % 3]
        row["ckt"] = circuit_ref(c, kind, i + 1)
        if c.is_spare and not c.total:
            row["load_name"] = "SPARE"
        for p in PH:
            row["conn_" + p] = _r2(cr.get("conn", {}).get(p))
            row["Div_Load_" + p] = _r2(cr.get("div", {}).get(p))
        row["conn_total"] = _r2(sum(cr.get("conn", {}).values())) if cr else None
        row["Div_Load_Total"] = _r2(cr.get("div_total"))
        rows.append(row)
    return rows


# ------------------------------------------------------------------ snapshot for Excel
def _proj(doc):
    pi = doc.ProjectInformation
    g = lambda n: gp(pi, n, "") or ""
    return {"name": pi.Name or "", "address": pi.Address or "", "Load_Sched_Date": g("Load_Sched_Date"),
            "Main_Consultant": g("Main_Consultant"), "MEP_Consultant": g("MEP_Consultant"),
            "Main_Contractor": g("Main_Contractor"), "Electrical_Contractor": g("Electrical_Contractor")}


def _board_kind(b):
    t = gp(b.el, "LS_Template")       # optional override on the board
    if t:
        return t
    # the board name decides first (SMDB-L3 can be the top of its tree when no MDB is modelled,
    # ESMDB-GF can have no sub-boards yet); the circuit tree only decides for other names
    n = (b.name or "").upper()
    if "BUSBAR" in n:
        return "BUSBAR"
    if "SMDB" in n:
        # ESMDB-TA / ESMDB-TB are 1000A boards on an MDB family: the family decides
        try:
            fam = (b.el.Symbol.Family.Name or "").upper()
        except Exception:
            fam = ""
        if re.search(r"(^|[^S])MDB", fam) and "SMDB" not in fam:
            return "MDB"
        return "SMDB"
    if re.search(r"(^|[^S])MDB", n):
        return "MDB"
    if b.parent is None and b.children:
        return "MDB"
    if b.children:
        return "BUSBAR" if "BUSBAR" in b.name.upper() else "SMDB"
    return "FDB-3PH"


def snapshot(doc, boards, roots, T, st):
    """Everything the Excel writer needs, plain python types only."""
    by = dict((g["name"], g) for g in st["rcd_groups"])
    data = {"project": _proj(doc), "settings": {
        "v_ll": T["constants"]["v_ll"], "v_ln": T["constants"]["v_ln"], "ambient": 30,
        "temp_factor": T["constants"]["temp_factor"], "grouping_default": 1, "oversize": T["constants"]["oversize"]},
        "boards": [], "vd_rows": []}

    def amp_val(el, n):
        v = gp(el, n)
        return round(amps(v), 1) if v else None

    def board_dict(b):
        r = b.res
        kind = _board_kind(b)
        if kind.startswith("FDB"):            # Excel: ways = slots / 3
            mp = bip(b.el, BuiltInParameter.RBS_ELEC_MAX_POLE_BREAKERS)
            ways = int(mp.AsInteger() / 3) if mp and mp.AsInteger() else len(b.circuits)
        else:
            ways = len(b.circuits)
        d = {"kind": kind, "name": b.name, "ways": ways,
             "supply_from": b.parent and board_name(b.parent.el.BaseEquipment) or "",
             "DB_Location": gp(b.el, "DB_Location", ""), "Incomer_Rating": amp_val(b.el, "Incomer_Rating"),
             "Incomer_Type": gp(b.el, "Incomer_Type", "ISOLATOR"), "Premises_Type": _premises(b, st),
             "Feeder_Cable_Qty": gp(b.el, "Feeder_Cable_Qty"), "Feeder_Cable_Size": gp(b.el, "Feeder_Cable_Size", ""),
             "Feeder_ECC_Size": gp(b.el, "Feeder_ECC_Size", ""), "Busbar_Rating": amp_val(b.el, "Busbar_Rating"),
             "Busbar_Earth": gp(b.el, "Busbar_Earth", ""), "Gross_Area": None, "W_per_sqm": gp(b.el, "W_per_sqm"),
             "TCL_R": r["tcl"]["R"], "TCL_Y": r["tcl"]["Y"], "TCL_B": r["tcl"]["B"], "TCL_Total": r["tcl_total"],
             "TDL_R": r["tdl"]["R"], "TDL_Y": r["tdl"]["Y"], "TDL_B": r["tdl"]["B"], "TDL_Total": r["tdl_total"],
             "Overall_Diversity": r["diversity"], "Load_After_Diversity": r["load_after_div"], "rows": []}
        for t in ("PWR", "LTG", "WH", "MO", "AC"):
            d["TDL_" + t] = r["tdl_by_type"].get(t, 0.0)
        area = gp(b.el, "Gross_Area")
        if area:
            d["Gross_Area"] = round(UnitUtils.ConvertFromInternalUnits(area, UnitTypeId.SquareMeters), 1)
        if b.parent is None:
            inc = gp(b.el, "Incomer_Rating")
            if inc:
                d["electrode_qty"], d["electrode_size"] = E.earth_electrodes(T, amps(inc))
        if "hv" in r:
            for k, (tcl, tdl) in r["hv"].items():
                d["HV_%s_TCL" % k], d["HV_%s_TDL" % k] = tcl, tdl
            d["HV_TCL_Total"] = sum(x[0] for x in r["hv"].values())
            d["HV_TDL_Total"] = r["hv_tdl"]
        d["incomer"] = ("%sA TP %s" % (fmt_num(d["Incomer_Rating"]), (d["Incomer_Type"] or "ISOLATOR").upper())
                        ) if d["Incomer_Rating"] else ""
        groups = []
        for c in b.circuits:
            g = gp(c.el, "RCD_Group")
            if g and g in by and g not in groups:
                groups.append(g)
        lines = ["RCD Rating %sA/%smA" % (fmt_num(by[g]["rating"]), fmt_num(by[g]["ma"])) for g in groups]
        d["rcd_line_1"] = lines[0] if lines else ""
        d["rcd_line_2"] = " + ".join(lines[1:]) if len(lines) > 1 else ""
        d["rows"] = _excel_rows(b, kind, by, st)
        return d

    def walk(b, depth):
        data["boards"].append(board_dict(b))
        for c in b.circuits:
            if c.sub is None:
                continue
            vd = c.res.get("vd", {})
            row = {"from": b.name, "depth": depth, "to": c.sub.name, "pf": vd.get("pf"),
                   "conn_kw": c.sub.res["tcl_total"], "div_kw": vd.get("load_kw"), "current": vd.get("current"),
                   "i_act": vd.get("i_act"), "install_method": vd.get("method"), "grouping": vd.get("grouping"),
                   "cb_rating": c.rating, "i_design": vd.get("i_design"), "cable_qty": vd.get("n"),
                   "cable_spec": ("4C" if c.poles >= 3 else "2C") + (gp(c.el, "Cable_Type") or st["feeder_cable_type"]),
                   "cable_size": vd.get("cable_size"), "ecc_qty": vd.get("n"), "ecc_spec": "ECC G/Y",
                   "ecc_size": vd.get("ecc"), "capacity": vd.get("capacity"), "check": vd.get("check"),
                   "length": round(vd.get("length", 0.0), 1), "r": vd.get("r"), "x": vd.get("x"),
                   "mv_a_m": vd.get("mv_a_m"), "dv": vd.get("dv"), "vd_pct": vd.get("vd_pct"),
                   "vd_cum_pct": vd.get("vd_cum_pct"), "voltage": vd.get("voltage")}
            data["vd_rows"].append(row)
            walk(c.sub, depth + 1)

    for r in roots:
        walk(r, 0)
    return data
