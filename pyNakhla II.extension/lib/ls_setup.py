# -*- coding: utf-8 -*-
"""One-time / every-run project setup for the Load Schedule tools (IronPython, Revit 2024+).
Works on a model with nothing prepared:

1. bind all LoadSchedule shared parameters (from the file shipped with pyNakhla)
2. phase labels R / Y / B
3. Load_Sched_Date on Project Information (today, if empty)
4. panel schedule templates MDB / BUSBAR / SMDB / FDB-3PH (built if missing, or rebuilt)
5. a load schedule view for every board, using the template of its kind
"""
import datetime

from Autodesk.Revit.DB import FilteredElementCollector
from Autodesk.Revit.DB.Electrical import (ElectricalSetting, PanelScheduleTemplate, PanelScheduleView,
                                          PanelScheduleSheetInstance)

import ls_calc as C
import ls_params as PRM
import ls_templates as L
from revit_ids import id_value, make_id

VIEW_SUFFIX = " - Load Schedule"


def phase_labels(doc):
    es = ElectricalSetting.GetElectricalSettings(doc)
    if (es.CircuitNamePhaseA, es.CircuitNamePhaseB, es.CircuitNamePhaseC) != ("R", "Y", "B"):
        es.CircuitNamePhaseA, es.CircuitNamePhaseB, es.CircuitNamePhaseC = "R", "Y", "B"
        return True
    return False


BY_PHASE = -7000013   # Revit's built-in "By Phase" circuit naming scheme


def circuit_naming(doc):
    """Circuit numbers R1 Y1 B1 R2 ... (3-phase: RYB1): set Circuit Naming = By Phase on every
    board (Excel load schedule style). With R/Y/B phase labels from phase_labels().
    Returns the number of boards changed."""
    from Autodesk.Revit.DB import BuiltInCategory, BuiltInParameter, ElementId, StorageType
    want = make_id(BY_PHASE)
    n = 0
    for e in FilteredElementCollector(doc).OfCategory(BuiltInCategory.OST_ElectricalEquipment).WhereElementIsNotElementType():
        q = None
        bip = getattr(BuiltInParameter, "RBS_ELEC_CIRCUIT_NAMING", None)
        if bip is not None:
            q = e.get_Parameter(bip)
        q = q or e.LookupParameter("Circuit Naming")
        if q is None or q.IsReadOnly or q.StorageType != StorageType.ElementId or q.AsElementId() == want:
            continue
        try:
            q.Set(want)
            n += 1
        except Exception:
            pass
    return n


def schedule_date(doc):
    p = doc.ProjectInformation.LookupParameter("Load_Sched_Date")
    if p and not p.AsString():
        p.Set(datetime.date.today().strftime("%B %Y"))
        return True
    return False


def templates(doc, kinds, rebuild=False):
    """Build the templates that are missing (or all, with rebuild). Returns {kind: template}."""
    have = dict((t.Name, t) for t in FilteredElementCollector(doc).OfClass(PanelScheduleTemplate))
    out, log = {}, []
    for kind in kinds:
        lay = L.LAYOUTS[kind]
        if lay["name"] in have and not rebuild:
            out[kind] = have[lay["name"]]
            continue
        tpl, lg = L.build(doc, lay)
        out[kind] = tpl
        log += lg
    return out, log


def views(doc, boards, tpls, rebuild=False):
    """One '<board> - Load Schedule' view per board with the template of its kind.
    Existing views are kept unless their template changed or rebuild is set (sheet placement kept)."""
    log = []
    existing = {}
    for v in FilteredElementCollector(doc).OfClass(PanelScheduleView):
        if not v.IsPanelScheduleTemplate():
            existing.setdefault(id_value(v.GetPanel()), []).append(v)
    for b in boards:
        kind = C._board_kind(b)
        tpl = tpls.get(kind)
        if tpl is None:
            continue
        name = b.name + VIEW_SUFFIX
        mine = [v for v in existing.get(id_value(b.el.Id), []) if v.Name == name]
        if mine and not rebuild and mine[0].GetTemplate() == tpl.Id:
            continue
        placements = []
        for v in mine:
            for i in list(FilteredElementCollector(doc).OfClass(PanelScheduleSheetInstance)):
                if i.ScheduleId == v.Id:
                    placements.append((i.OwnerViewId, i.Origin))
                    doc.Delete(i.Id)
            try:
                doc.Delete(v.Id)
            except Exception:                    # open in the UI: keep it aside
                v.Name = name + " (old)"
        nv = PanelScheduleView.CreateInstanceView(doc, tpl.Id, b.el.Id)
        try:
            nv.Name = name
        except Exception:
            pass
        for sheet_id, origin in placements:
            PanelScheduleSheetInstance.Create(doc, nv.Id, doc.GetElement(sheet_id)).Origin = origin
        log.append("%s view: %s" % ("re-created" if mine else "created", name))
    return log


def run(doc, st, rebuild=False):
    """Call inside a Transaction. Returns log lines."""
    log = []
    added = PRM.ensure(doc)
    if added:
        log.append("parameters bound: %d" % len(added))
    if phase_labels(doc):
        log.append("phase labels set to R / Y / B")
    n = circuit_naming(doc)
    if n:
        log.append("circuit naming By Phase (R1 Y1 B1) on %d board(s)" % n)
    if schedule_date(doc):
        log.append("Load_Sched_Date set to this month")
    kinds = [k for k in ("MDB", "BUSBAR", "SMDB", "FDB-3PH") if st["templates"].get(k, True)]
    tpls, lg = templates(doc, kinds, rebuild)
    log += lg
    doc.Regenerate()
    boards, roots = C.topology(doc)
    log += views(doc, boards, tpls, rebuild)
    return log
