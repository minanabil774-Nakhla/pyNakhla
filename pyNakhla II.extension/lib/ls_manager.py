# -*- coding: utf-8 -*-
"""Load Schedule Manager - the steps behind the WPF window (IronPython 2.7, Revit 2024+).

setup      parameters, R/Y/B, templates of the chosen set (pyNakhla or IMP) and a view per board
arrange    RCD group per circuit, spares per RCD section (ls_spares), RCD blocks (ls_arrange)
balance    phase rebalancing preview / apply (ls_balance)
calculate  load source (Revit / Points / Both), diversity, totals, cables, VD, blocks, snapshot
checks     regulation and company rules (ls_checks)
export     runs the hidden 'Load Schedule Export' command (CPython) - from the window's ExternalEvent
Every Revit change happens in the caller's Transaction unless noted.
"""
import json
import os

from Autodesk.Revit.DB import FilteredElementCollector, BuiltInParameter
from Autodesk.Revit.DB.Electrical import PanelScheduleTemplate, PanelScheduleView

import ls_arrange as A
import ls_balance as BAL
import ls_blocks as BL
import ls_calc as C
import ls_checks as CK
import ls_engine as E
import ls_layouts_imp as IMP
import ls_params as PRM
import ls_points as PTS
import ls_settings as S
import ls_spares as SPR
import ls_setup as SETUP
import ls_templates as L
from revit_ids import id_value

PH = ("R", "Y", "B")
IMP_KIND = {"FDB-3PH": "IMP_FDB", "SMDB": "IMP_SMDB", "BUSBAR": "IMP_SMDB", "MDB": "IMP_MDB"}


# ------------------------------------------------------------------ boards list
def boards_info(doc, st):
    boards, roots = C.topology(doc)
    rows = []
    for b in sorted(boards, key=lambda x: x.name):
        if not b.circuits:
            continue
        mp = C.bip(b.el, BuiltInParameter.RBS_ELEC_MAX_POLE_BREAKERS)
        if mp is None:                      # Switchboard part type: ways = Max Number of Circuits
            mp = C.bip(b.el, BuiltInParameter.RBS_ELEC_NUMBER_OF_CIRCUITS)
        mp = mp.AsInteger() if mp and mp.AsInteger() else 0
        used = sum(max(c.poles, 1) for c in b.circuits if not (c.is_spare or c.is_space))
        rows.append({"id": id_value(b.el.Id), "name": b.name, "kind": C._board_kind(b),
                     "premises": C.gp(b.el, "Premises_Type") or "",
                     "panel_type": C.gp(b.el, "LS_Template") or "", "ways": mp, "used": used,
                     "incomer": C.gp(b.el, "Incomer_Rating"), "inc_lock": C.incomer_locked(b.el),
                     "spare_pct": ((mp - used) * 100.0 / mp) if mp else None, "final": b.is_final})
    return rows


def _pick(boards, ids):
    return [b for b in boards if not ids or id_value(b.el.Id) in ids]


# ------------------------------------------------------------------ calculation (no writing)
def compute(doc, st):
    T = E.load_tables()
    boards, roots = C.topology(doc)
    report = PTS.apply(boards, T, st, C.gp)
    for r in roots:
        C.calc_board(r, T, st)
        C.calc_feeders(r, T, st, 0.0)
        if r.children:
            C.hv_breakdown(r, T)
    return boards, roots, T, report


def _write_extra(boards):
    missing = set()
    for b in boards:
        if b.res:
            d, _ = CK.imbalance(b.res["tcl"])
            C.sp(b.el, "Phase_Imbalance", C.to_w(d), missing)
            # schedules show Number parameters unrounded (Revit refuses a 0.01 format on them)
            C.sp(b.el, "Overall_Diversity", round(b.res.get("diversity", 0.0), 2), missing)
        for c in b.circuits:
            df = (c.res or {}).get("diversity_factor")
            if df is not None:
                C.sp(c.el, "Diversity_Factor", round(df, 2), missing)
            conn = (c.res or {}).get("conn")
            if conn:
                for ph in PH:
                    C.sp(c.el, "Circuit_Load_" + ph, C.to_w(conn.get(ph, 0.0)), missing)
            pts = getattr(c, "points", None)
            if pts:
                for i, l in enumerate(pts["loads"]):
                    C.sp(c.el, "Conn_Load_%d" % (i + 1), C.to_w(l or 0.0), missing)
                if pts["has"]:
                    C.sp(c.el, "Load_Per_Point", pts["lpp"], missing)
    return missing


def redraw_blocks(doc, boards, st):
    """Incomer / RCD blocks on every FDB schedule (pyNakhla FDB-3PH and IMP_Final)."""
    by_board = dict((id_value(b.el.Id), b) for b in boards)
    n = 0
    for v in FilteredElementCollector(doc).OfClass(PanelScheduleView):
        if v.IsPanelScheduleTemplate():
            continue
        try:
            tpl = doc.GetElement(v.GetTemplate())
            if tpl is None or not (tpl.Name.startswith("FDB") or tpl.Name.startswith("IMP_Final")):
                continue
            b = by_board.get(id_value(v.GetPanel()))
            if b is None:
                continue
            merge = not (tpl.Name.startswith("IMP_Final") and not st.get("imp_merge_rcd", False))
            BL.apply_blocks(doc, v, b.el, st["rcd_groups"], merge_rcd=merge)
            n += 1
        except Exception:
            continue
    return n


def calculate(doc, st, blocks=True):
    """Call inside a Transaction. Returns (boards, roots, T, points report, missing params, blocks).
    blocks=False: parameters only, panel schedule cells untouched (live update)."""
    PRM.ensure(doc)
    if blocks:                       # full Calculate (not live update): R1 Y1 B1 numbering on new boards too
        SETUP.circuit_naming(doc)
        try:                         # Revit demand factors = Wiring Regs G2 (Diversity sheet)
            import ls_demand
            ls_demand.sync(doc, st)
        except Exception:
            pass
    boards, roots, T, report = compute(doc, st)
    missing = set(C.write(doc, boards, T, st))
    missing |= _write_extra(boards)
    doc.Regenerate()
    n = redraw_blocks(doc, boards, st) if blocks else 0
    return boards, roots, T, report, sorted(missing), n


def save_snapshot(doc, boards, roots, T, st):
    snap = C.snapshot(doc, boards, roots, T, st)
    p = S.snapshot_path(doc.Title)
    if not os.path.isdir(os.path.dirname(p)):
        os.makedirs(os.path.dirname(p))
    with open(p, "w") as f:
        json.dump(snap, f, indent=1)
    return p


# ------------------------------------------------------------------ setup
def setup(doc, st, rebuild=False):
    """Call inside a Transaction. Returns log lines."""
    if st.get("template_set", "pyNakhla") != "IMP":
        return SETUP.run(doc, st, rebuild)
    log = []
    added = PRM.ensure(doc)
    if added:
        log.append("parameters bound: %d" % len(added))
    if SETUP.phase_labels(doc):
        log.append("phase labels set to R / Y / B")
    n = SETUP.circuit_naming(doc)
    if n:
        log.append("circuit naming By Phase (R1 Y1 B1) on %d board(s)" % n)
    if SETUP.schedule_date(doc):
        log.append("Load_Sched_Date set to this month")
    have = dict((t.Name, t) for t in FilteredElementCollector(doc).OfClass(PanelScheduleTemplate))
    tpls = {}
    todo = []
    for k, lay in IMP.LAYOUTS.items():
        if lay["name"] in have and not rebuild:
            tpls[k] = have[lay["name"]]
        else:
            todo.append(k)
    if todo:
        # views that use a template about to be replaced: regenerate them in place afterwards
        # (deleting a view that is open in Revit fails and leaves an '(old)' copy)
        users = {}
        for v in FilteredElementCollector(doc).OfClass(PanelScheduleView):
            if not v.IsPanelScheduleTemplate():
                t = doc.GetElement(v.GetTemplate())
                if t is not None:
                    users.setdefault(t.Name, []).append(v.Id)
        built, lg = IMP.build_all(doc, tuple(todo))
        tpls.update(built)
        log += lg
        doc.Regenerate()
        for tpl in built.values():
            for vid in users.get(tpl.Name, []):
                try:
                    doc.GetElement(vid).GenerateInstanceFromTemplate(tpl.Id)
                    log.append("view updated: %s" % doc.GetElement(vid).Name)
                except Exception as ex:
                    log.append("view %s not updated: %s" % (id_value(vid), ex))
    doc.Regenerate()
    boards, roots = C.topology(doc)
    kinds = dict((kind, tpls[key]) for kind, key in IMP_KIND.items())
    # existing views were regenerated in place above; only boards without a view get one
    log += SETUP.views(doc, boards, kinds, False)
    return log


# ------------------------------------------------------------------ quiet transactions
from Autodesk.Revit.DB import IFailuresPreprocessor, FailureProcessingResult, FailureSeverity, Transaction


class LoadWarnings(IFailuresPreprocessor):
    """Revit's "Total connected load for Circuit ... is exceeding 80% of the defined rating"
    warning goes to the log, not a dialog: the tool sizes SMDB / MDB feeders on diversified
    load (Wiring Regs 7.5.10 note) and Arrange re-creates circuits (20A for a moment), so
    Revit raises it on purpose-made circuits. Every other warning and all errors are left
    to Revit as before."""
    def __init__(self, doc):
        self.doc = doc
        self.lines = []

    def PreprocessFailures(self, fa):
        try:
            for f in list(fa.GetFailureMessages()):
                if f.GetSeverity() != FailureSeverity.Warning:
                    continue
                text = f.GetDescriptionText() or ""
                if "80%" not in text or "load" not in text.lower():
                    continue
                names = []
                for i in f.GetFailingElementIds():
                    e = self.doc.GetElement(i)
                    if e is not None:
                        names.append(C.board_name(e) if e.MEPModel is not None else e.Name)
                self.lines.append("%s: %s (Revit warning, logged)" % (", ".join(names) or "?", text.strip()))
                fa.DeleteWarning(f)
        except Exception:
            pass
        return FailureProcessingResult.Continue


def transaction(doc, name):
    """A started Transaction whose 80 % load warnings are logged (see LoadWarnings).
    Returns (t, pre); read pre.lines after Commit."""
    t = Transaction(doc, name)
    pre = LoadWarnings(doc)
    o = t.GetFailureHandlingOptions()
    o.SetFailuresPreprocessor(pre)
    t.SetFailureHandlingOptions(o)
    t.Start()
    return t, pre


# ------------------------------------------------------------------ arrange / balance / checks
def arrange(doc, st, ids=None):
    """Call inside a Transaction. Returns (board, changed groups, result) rows and warnings."""
    rows, warn = [], []
    for el in FilteredElementCollector(doc).OfCategory(C.BuiltInCategory.OST_ElectricalEquipment).WhereElementIsNotElementType():
        if el.MEPModel is None or not A.power_circuits(el) or (ids and id_value(el.Id) not in ids):
            continue
        # a Switchboard family (SMDB / MDB, one row per way) is never arranged as a final DB,
        # even when it only feeds loads directly
        if A.is_switchboard(el) or not A.is_final_board(el):
            # SMDB / MDB (Switchboard family): ways 1, 2, 3 ... in order, 3-phase first, spares last
            log = A.arrange_switchboard(doc, el, st)
            if log:
                rows.append((A._name(el), 0, log[0].split(": ", 1)[-1]))
                warn += log[1:]
            continue
        ch = A.assign_groups(el, st)
        sp, smap = SPR.add_spares(doc, el, st)
        doc.Regenerate()
        log = A.arrange(doc, el, st, extra_groups=smap)
        if len(log) > 1:                       # a circuit could not be parked: a second pass finishes the order
            doc.Regenerate()
            log2 = A.arrange(doc, el, st, extra_groups=smap)
            log = [log[0] + " (+ second pass: %s)" % (log2[0].split(": ", 1)[-1] if log2 else "")] + log2[1:]
        doc.Regenerate()
        gaps = SPR.fill_gaps(doc, el)               # empty ways inside the used rows -> spares
        rows.append((A._name(el), len(ch), (log[0].split(": ", 1)[-1] if log else "") +
                     ("; spares - " + "; ".join(sp) if sp else "") +
                     ("; %d empty way(s) made spare" % gaps if gaps else "")))
        warn += log[1:]
    return rows, warn


def three_phase_spares(doc, st, ids=None):
    """After arrange (NOT inside a Transaction: one per board, rolled back alone if Revit
    refuses). Returns log lines."""
    log = []
    for el in FilteredElementCollector(doc).OfCategory(C.BuiltInCategory.OST_ElectricalEquipment).WhereElementIsNotElementType():
        if el.MEPModel is None or not A.power_circuits(el) or (ids and id_value(el.Id) not in ids):
            continue
        if A.is_switchboard(el) or not A.is_final_board(el):
            if st.get("fit_ways", True):            # SMDB: ways = circuits + 10 % spare, min 6
                line = SPR.fit_smdb_ways(doc, el, st)
                if line:
                    log.append("%s: %s" % (A._name(el), line))
            continue
        for line in SPR.three_phase_spares(doc, el, st):
            log.append("%s: %s" % (A._name(el), line))
        if st.get("fit_ways", True):
            line = SPR.fit_ways(doc, el, st)          # board size to its circuits
            if line:
                log.append("%s: %s" % (A._name(el), line))
    return log


def balance_plans(doc, st, ids=None):
    """Needs a Transaction (temporary views); roll it back after a preview."""
    boards, roots, T, report = compute(doc, st)
    plans = []
    for b in _pick(boards, ids):
        if not b.is_final or not b.circuits or A.is_switchboard(b.el):   # one row per way: nothing to rebalance
            continue
        locked = BAL.locked_slots(doc, b.el)
        plans.append(BAL.plan(b, st, locked))
    return plans


def balance_apply(doc, plans):
    """Call inside a Transaction. Returns log lines."""
    log = []
    for p in plans:
        if not p["moves"]:
            continue
        panel = p["moves"][0]["circuit"].el.BaseEquipment
        for line in BAL.apply(doc, panel, p["moves"]):
            log.append("%s: %s" % (p["board"], line))
    return log


def checks(doc, st, ids=None):
    boards, roots, T, report = compute(doc, st)
    return CK.run(_pick(boards, ids), st)


# ------------------------------------------------------------------ export
def export():
    """Run the hidden 'Load Schedule Export.nobutton' command (no ribbon button). Returns True if started."""
    from pyrevit.loader import sessionmgr
    for cmd in sessionmgr.find_all_available_commands():
        sc = (cmd.script or "").replace("\\", "/").lower()
        if sc.endswith("load schedule export.nobutton/script.py"):
            sessionmgr.execute_command_cls(cmd.extcmd_type)
            return True
    return False
