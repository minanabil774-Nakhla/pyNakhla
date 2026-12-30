# -*- coding: utf-8 -*-
"""Revit demand factors = Wiring Regs 2020 G2 diversity factors (IronPython, Revit 2024).

Every Electrical Load Classification gets a constant demand factor named
"G2 <premises> <type> <pct>%", taken from the Diversity sheet of
LoadSchedule_Tables.xlsx for its diversity type (Settings div_map, else guessed from the
name). Revit's Load Classification table on the panel schedules then shows the same
diversified load as the tool. Call inside a Transaction.
"""
from Autodesk.Revit.DB import FilteredElementCollector
from Autodesk.Revit.DB.Electrical import (ElectricalLoadClassification, ElectricalDemandFactorDefinition,
                                          ElectricalDemandFactorRule, ElectricalDemandFactorValue)
import ls_engine as E
import ls_settings as S


SKIP = ("board", "spare", "transformer", "switchboard")


def _definition(doc, name, factor, defs):
    d = defs.get(name)
    if d is None:
        d = ElectricalDemandFactorDefinition.Create(doc, name)
        defs[name] = d
    if d.RuleType != ElectricalDemandFactorRule.Constant:
        d.RuleType = ElectricalDemandFactorRule.Constant
    vals = list(d.GetValues())
    if len(vals) != 1 or abs(vals[0].Factor - factor) > 1e-6:
        d.ClearValues()
        d.AddValue(ElectricalDemandFactorValue(0.0, 1e30, factor))
    return d


def sync(doc, st, T=None):
    """Returns log lines (classification -> factor)."""
    T = T or E.load_tables()
    prem = st.get("premises") or "Residential"
    defs = dict((d.Name, d) for d in FilteredElementCollector(doc).OfClass(ElectricalDemandFactorDefinition))
    log = []
    for lc in FilteredElementCollector(doc).OfClass(ElectricalLoadClassification):
        n = (lc.Name or "").lower()
        if any(k in n for k in SKIP):                 # boards / spares / transformers: not loads
            continue
        dt = S.div_type_for(st, lc.Name)
        f = E.diversity_factor(T, dt, prem)
        name = "G2 %s %s %d%%" % (prem, dt, int(round(f * 100)))
        try:
            d = _definition(doc, name, f, defs)
            if lc.DemandFactorId != d.Id:
                lc.DemandFactorId = d.Id
            log.append("%s -> %s" % (lc.Name, name))
        except Exception as ex:
            log.append("%s: %s" % (lc.Name, ex))
    return log
