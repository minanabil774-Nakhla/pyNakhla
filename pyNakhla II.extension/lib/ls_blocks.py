# -*- coding: utf-8 -*-
"""Excel-style vertical blocks in a board's panel schedule view (IronPython, Revit 2024+).

Column 1 (Incomer): one block over all circuit rows, e.g. "63A TP ISOLATOR".
Column 2 (RCD):     one block per run of circuits sharing the same RCD_Group,
                    e.g. "RCD 40A/100mA". Rows with no group (spares/spaces) join
                    the block above; group "None" leaves the cells blank.
Blocks are cleared and redrawn on every run, so they follow circuit moves.
The RCD cells of circuit rows stay RCD_Rating parameter cells (a merged block shows the
parameter of its first circuit); only rows without a circuit parameter get plain text.
"""
from Autodesk.Revit.DB import (SectionType, TableMergedCell, BuiltInParameter, BuiltInCategory, ElementId,
                               FilteredElementCollector, SharedParameterElement)

INCOMER_COL_OFFSET = 0   # first body column
RCD_COL_OFFSET = 1       # second body column
CKT_COL_OFFSET = 2       # circuit number column (used to find the circuit on a row)


def rcd_text(group):
    """group: {"name":..., "rating": 40, "ma": 100} -> 'RCD 40A/100mA'"""
    return "RCD %sA/%smA" % (_n(group.get("rating")), _n(group.get("ma")))


def _n(v):
    try:
        f = float(v)
        return str(int(f)) if f == int(f) else str(f)
    except (TypeError, ValueError):
        return str(v or "")


def incomer_text(panel):
    """'63A TP ISOLATOR' from Incomer_Rating / Incomer_Type and the panel's phases."""
    p = panel.LookupParameter("Incomer_Rating")
    rating = p.AsDouble() if p and p.HasValue else None   # Current: internal unit = A
    if not rating:                                         # fall back to the board's Mains rating
        m = panel.get_Parameter(BuiltInParameter.RBS_ELEC_MAINS)
        rating = m.AsDouble() if m and m.HasValue and m.AsDouble() else None
    p = panel.LookupParameter("Incomer_Type")
    kind = (p.AsString() if p else None) or "ISOLATOR"
    poles = "TP"                       # LOAD SCHEDULE.xlsm NOTES: tag as "40A TP W/P ISOLATOR"
    try:
        n = panel.get_Parameter(BuiltInParameter.RBS_ELEC_NUMBER_OF_PHASES)  # may not exist on all families
        if n and n.AsInteger() == 1:
            poles = "DP"
    except Exception:
        pass
    return ("%sA %s %s" % (_n(rating), poles, kind.upper())) if rating else "%s %s" % (poles, kind.upper())


def _unmerge(sd, r, c):
    try:
        m = sd.GetMergedCell(r, c)
        if m.Top != m.Bottom or m.Left != m.Right:
            sd.SetMergedCell(r, c, TableMergedCell(r, c, r, c))
    except Exception:
        pass


def _rcd_param_id(doc):
    for e in FilteredElementCollector(doc).OfClass(SharedParameterElement):
        if e.Name == "RCD_Rating":
            return e.Id
    return None


def _ensure_param_cell(sd, r, c, pid, cat):
    """Turn a cell back into an RCD_Rating parameter cell (older runs wrote plain text)."""
    try:
        if sd.GetCellParamId(r, c) != pid:
            sd.SetCellParamIdAndCategoryId(r, c, pid, cat)
    except Exception:
        pass


def _text_cells(sd, top, bottom, col):
    """Make cells plain text cells (an Incomer column built as a parameter column shows the
    circuit number, e.g. 'R1', and ignores SetCellText)."""
    from Autodesk.Revit.DB import CellType
    for r in range(top, bottom + 1):
        try:
            if sd.GetCellType(r, col) != CellType.Text:
                sd.ClearCell(r, col)
                sd.SetCellType(r, col, CellType.Text)
        except Exception:
            pass


def _merge(sd, top, bottom, col, text):
    if bottom > top:
        sd.MergeCells(TableMergedCell(top, col, bottom, col))
    sd.SetCellText(top, col, text)


def apply_blocks(doc, view, panel, groups, merge_rcd=True):
    """view: PanelScheduleView of `panel`; groups: list of RCD group dicts from settings.
    merge_rcd=False keeps one RCD cell per circuit row (no merged RCD block); spare rows,
    which carry no shared parameters, get their section's RCD text.
    Call inside a Transaction. Returns a list of log strings."""
    log = []
    by_name = dict((g["name"], g) for g in groups)
    td = view.GetTableData()
    b = td.GetSectionData(SectionType.Body)
    first = b.FirstRowNumber + 1                      # row after the column titles
    last = b.FirstRowNumber + td.GetNumberOfCircuitRows() - 1
    c_inc = b.FirstColumnNumber + INCOMER_COL_OFFSET
    c_rcd = b.FirstColumnNumber + RCD_COL_OFFSET
    c_ckt = b.FirstColumnNumber + CKT_COL_OFFSET
    rcd_pid = _rcd_param_id(doc)
    circ_cat = ElementId(BuiltInCategory.OST_ElectricalCircuit)
    param_rows = set()                                # rows whose RCD cell shows RCD_Rating
    # the merged Incomer cell cannot be typed in Revit: it is always drawn from Incomer_Rating /
    # Incomer_Type (edit them in the schedule header, Properties or the Manager's Boards tab)
    inc_locked = False

    # clear previous blocks
    for r in range(first, last + 1):
        if not inc_locked:
            _unmerge(b, r, c_inc)
            b.SetCellText(r, c_inc, "")
        _unmerge(b, r, c_rcd)

    # RCD group per row (spares/spaces inherit the block above)
    row_group = []
    spare_rows = []
    current = None
    for r in range(first, last + 1):
        g = None
        try:
            circ = view.GetCircuitByCell(r, c_ckt)
        except Exception:
            circ = None
        if circ is not None and circ.LookupParameter("RCD_Group") is None:
            spare_rows.append(r)
        if circ is not None:
            p = circ.LookupParameter("RCD_Group")
            g = (p.AsString() if p else None) or None
            # keep the per-circuit RCD_Rating text in step with the settings
            pr = circ.LookupParameter("RCD_Rating")
            if g and g in by_name:
                if pr and not pr.IsReadOnly:
                    pr.Set(rcd_text(by_name[g])[4:])
            if pr is not None and rcd_pid is not None:
                _ensure_param_cell(b, r, c_rcd, rcd_pid, circ_cat)
                param_rows.add(r)
        if g is None:
            g = current
        current = g
        row_group.append(g)
    # rows before the first assigned circuit join the first block
    firstg = next((x for x in row_group if x), None)
    row_group = [x or firstg for x in row_group]

    if not merge_rcd:
        for r in spare_rows:
            g = row_group[r - first]
            if g and g in by_name:
                b.SetCellText(r, c_rcd, rcd_text(by_name[g])[4:])
        log.append("RCD per row (no block), %d spare rows labelled" % len(spare_rows))
        if not inc_locked:
            _text_cells(b, first, last, c_inc)
            _merge(b, first, last, c_inc, incomer_text(panel))
            log.append("Incomer block rows %d-%d" % (first, last))
        return log

    # draw RCD blocks
    start = 0
    for i in range(1, len(row_group) + 1):
        if i == len(row_group) or row_group[i] != row_group[start]:
            g = row_group[start]
            top, bottom = first + start, first + i - 1
            if g and g != "None" and g in by_name:
                if bottom > top:
                    b.MergeCells(TableMergedCell(top, c_rcd, bottom, c_rcd))
                if top not in param_rows:            # block starts on a spare: no parameter to show
                    b.SetCellText(top, c_rcd, rcd_text(by_name[g])[4:])
                log.append("RCD block %s rows %d-%d" % (g, top, bottom))
            else:
                for r in range(top, bottom + 1):
                    if r not in param_rows:
                        b.SetCellText(r, c_rcd, "")
            start = i

    # incomer block over every circuit row (skipped when the board's incomer is locked)
    if not inc_locked:
        _text_cells(b, first, last, c_inc)
        _merge(b, first, last, c_inc, incomer_text(panel))
        log.append("Incomer block rows %d-%d" % (first, last))
    else:
        log.append("Incomer locked - left as typed")
    return log
