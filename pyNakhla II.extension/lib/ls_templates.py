# -*- coding: utf-8 -*-
"""Panel schedule template builder (pyNakhla Load Schedule). IronPython 2.7, Revit 2024+.

Each layout is a plain dict: header/body/footer rows of cells. A cell is
  ("t", text)                    static text
  ("p", source, param)           parameter; source in {"circ","eq","pi"};
                                 param = BuiltInParameter name or shared parameter name
Optional cell extras via dict: {"span": n, "bold": True, "kw": True, "pct": True}
"""
from Autodesk.Revit.DB import (BuiltInParameter, BuiltInCategory, Category, ElementId,
                               FilteredElementCollector, SharedParameterElement, SectionType,
                               TableMergedCell, FormatOptions, UnitTypeId,
                               TableCellStyleOverrideOptions, HorizontalAlignmentStyle)
from Autodesk.Revit.DB.Electrical import (PanelScheduleTemplate, PanelScheduleType,
                                          PanelConfiguration)
from revit_ids import make_id

MM = 1.0 / 304.8
CHAR_MM = 1.7  # Excel column-width character -> mm

# ------------------------------------------------------------------ helpers
def _cats(doc):
    g = lambda b: Category.GetCategory(doc, b).Id
    return {"circ": g(BuiltInCategory.OST_ElectricalCircuit),
            "eq": g(BuiltInCategory.OST_ElectricalEquipment),
            "pi": g(BuiltInCategory.OST_ProjectInformation)}


def _param_id(doc, name, cache={}):
    if name in cache:
        return cache[name]
    pid = None
    bip = getattr(BuiltInParameter, name, None)
    if bip is not None:
        pid = ElementId(bip)
    else:
        for e in FilteredElementCollector(doc).OfClass(SharedParameterElement):
            if e.Name == name:
                pid = e.Id
                break
    cache[name] = pid
    return pid


def _cell(spec):
    """Normalise ("t", txt[, opts]) / ("p", src, name[, opts])."""
    opts = {}
    if isinstance(spec[-1], dict):
        opts = spec[-1]
        spec = spec[:-1]
    return spec, opts


def _resize(sd, rows, cols):
    while (sd.LastColumnNumber - sd.FirstColumnNumber + 1) < cols:
        sd.InsertColumn(sd.LastColumnNumber)
    while (sd.LastColumnNumber - sd.FirstColumnNumber + 1) > cols and sd.CanRemoveColumn(sd.LastColumnNumber):
        sd.RemoveColumn(sd.LastColumnNumber)
    if rows is not None:
        while (sd.LastRowNumber - sd.FirstRowNumber + 1) < rows:
            sd.InsertRow(sd.LastRowNumber)
        while (sd.LastRowNumber - sd.FirstRowNumber + 1) > rows and sd.CanRemoveRow(sd.LastRowNumber):
            sd.RemoveRow(sd.LastRowNumber)


BORDER_STYLE = -2000042  # line style used by Revit's own panel schedule grid


def _style(sd, r, c, bold=False, center=False, border=False, vmid=False, left=False):
    try:
        st = sd.GetTableCellStyle(r, c)
        o = st.GetCellStyleOverrideOptions()
        if border:
            ls = make_id(BORDER_STYLE)
            st.BorderTopLineStyle = ls; st.BorderBottomLineStyle = ls
            st.BorderLeftLineStyle = ls; st.BorderRightLineStyle = ls
            o.BorderTopLineStyle = True; o.BorderBottomLineStyle = True
            o.BorderLeftLineStyle = True; o.BorderRightLineStyle = True
        if bold:
            st.IsFontBold = True
            o.Bold = True
        if vmid:
            try:
                from Autodesk.Revit.DB import VerticalAlignmentStyle
                st.FontVerticalAlignment = VerticalAlignmentStyle.Middle
                o.VerticalAlignment = True
            except Exception:
                pass
        if center:
            st.FontHorizontalAlignment = HorizontalAlignmentStyle.Center
            o.HorizontalAlignment = True
        elif left:  # NB: HorizontalAlignmentStyle.Left == 0, so never test it for truthiness
            st.FontHorizontalAlignment = HorizontalAlignmentStyle.Left
            o.HorizontalAlignment = True
        st.SetCellStyleOverrideOptions(o)
        sd.SetCellStyle(r, c, st)
    except Exception:
        pass


def _fmt(sd, r, c, kind):
    try:
        if kind == "kw":
            fo = FormatOptions(UnitTypeId.Kilowatts)
            fo.Accuracy = 0.01
        elif kind == "pct":
            fo = FormatOptions(UnitTypeId.General)
            fo.Accuracy = 0.01
        else:
            return
        fo.UseDefault = False
        sd.SetCellFormatOptions(r, c, fo)
    except Exception:
        pass


def _clear_merges(sd):
    """Split every merged region of a section (Revit's default header/footer carry some)."""
    for r in range(sd.FirstRowNumber, sd.LastRowNumber + 1):
        for c in range(sd.FirstColumnNumber, sd.LastColumnNumber + 1):
            try:
                m = sd.GetMergedCell(r, c)
                if m.Top != m.Bottom or m.Left != m.Right:
                    sd.SetMergedCell(r, c, TableMergedCell(r, c, r, c))
            except Exception:
                pass


def _write_row(doc, sd, r, cells, cats, missing, merge=True, border=False):
    c = sd.FirstColumnNumber
    for spec in cells:
        spec, o = _cell(spec)
        span = o.get("span", 1)
        if spec[0] == "t":
            sd.SetCellText(r, c, spec[1])
        elif spec[0] == "p":
            pid = _param_id(doc, spec[2])
            if pid is None:
                missing.append(spec[2])
                sd.SetCellText(r, c, "-")
            else:
                sd.SetCellParamIdAndCategoryId(r, c, pid, cats[spec[1]])
                if o.get("kw"):
                    _fmt(sd, r, c, "kw")
                if o.get("pct"):
                    _fmt(sd, r, c, "pct")
        if span > 1 and merge:
            try:
                sd.MergeCells(TableMergedCell(r, c, r, c + span - 1))
            except Exception:
                pass
        # header/footer values sit next to their labels
        left = spec[0] == "p" and not border and not o.get("center", False)
        _style(sd, r, c, bold=o.get("bold", False), center=o.get("center", False), border=border,
               vmid=o.get("vmid", False), left=left)
        c += span


def _ensure_tcl_params(doc):
    """TCL_R/Y/B/Total on Electrical Equipment (connected kW per phase, Excel footer)."""
    import os
    from Autodesk.Revit.DB import ExternalDefinitionCreationOptions, SpecTypeId, InstanceBinding, GroupTypeId
    names = ["TCL_R", "TCL_Y", "TCL_B", "TCL_Total"]
    if all(_param_id(doc, n) for n in names):
        return []
    app = doc.Application
    from ls_params import SP_FILE as spf
    orig = app.SharedParametersFilename
    added = []
    try:
        app.SharedParametersFilename = spf
        grp = app.OpenSharedParameterFile().Groups.get_Item("LoadSchedule")
        spec = getattr(SpecTypeId, "ElectricalPower", SpecTypeId.Number)
        cs = app.Create.NewCategorySet()
        cs.Insert(Category.GetCategory(doc, BuiltInCategory.OST_ElectricalEquipment))
        for n in names:
            if _param_id(doc, n):
                continue
            d = grp.Definitions.get_Item(n) or grp.Definitions.Create(ExternalDefinitionCreationOptions(n, spec))
            if doc.ParameterBindings.Insert(d, InstanceBinding(cs), GroupTypeId.ElectricalLoads):
                added.append(n)
    finally:
        app.SharedParametersFilename = orig
    _param_id.__defaults__[0].clear()
    return added


# ------------------------------------------------------------------ build
def build(doc, layout):
    """Create (or replace) one template from a layout dict. Call inside a Transaction."""
    log = []
    added = _ensure_tcl_params(doc)
    if added:
        log.append("added params: %s" % ", ".join(added))
    name = layout["name"]
    for t in list(FilteredElementCollector(doc).OfClass(PanelScheduleTemplate)):
        if t.Name == name:
            try:
                doc.Delete(t.Id)
                log.append("replaced existing template '%s'" % name)
            except Exception:
                t.Name = name + "_old"
                log.append("existing '%s' in use - renamed to %s_old" % (name, name))
    ptype = getattr(PanelScheduleType, layout["type"])
    cfg = getattr(PanelConfiguration, layout.get("config", "OneColumn"))
    tpl = PanelScheduleTemplate.Create(doc, ptype, cfg, name)
    td = tpl.GetTableData()
    # optional layout keys: "slots" (circuit rows in the template), "slots_from_device"
    # (each board shows its own number of ways), "keep_summary" (Revit load summary),
    # "clean_merges" (split Revit's default merged cells in header / footer first)
    if layout.get("slots"):
        try:
            td.UpdateCircuitTableForTemplate(td.PhaseLoadType, int(layout["slots"]), td.PhasesAsCurrents)
        except Exception:
            pass
    if layout.get("slots_from_device"):
        try:
            td.ShowSlotFromDeviceInsteadOfTemplate = True
        except Exception:
            pass
    cats = _cats(doc)
    missing = []
    widths = [w * CHAR_MM * MM for w in layout["widths"]]
    ncol = len(widths)

    # header
    h = td.GetSectionData(SectionType.Header)
    _resize(h, len(layout["header"]), ncol)
    if layout.get("clean_merges"):
        _clear_merges(h)
    for i, row in enumerate(layout["header"]):
        _write_row(doc, h, h.FirstRowNumber + i, row, cats, missing)
    # body: row 1 = titles, row 2 = circuit row (applies to all circuits)
    # body: row 1 = titles; every circuit row is written (branch panels keep one
    # row pattern per phase, so writing only the first row leaves Y/B rows at defaults)
    b = td.GetSectionData(SectionType.Body)
    # Revit's own load columns (branch: A / B / C, switchboard: Load) only show Revit loads and hide any
    # parameter put in them - remove them before laying out our columns
    for c in range(b.LastColumnNumber, b.FirstColumnNumber - 1, -1):
        try:
            # 'A'/'B'/'C' = branch panel phase loads, 'Load' = switchboard load column
            if b.GetCellText(b.FirstRowNumber, c).strip() in ("A", "B", "C", "Load") and b.CanRemoveColumn(c):
                b.RemoveColumn(c)
        except Exception:
            pass
    _resize(b, None, ncol)
    titles = [T(x, bold=True, center=True) for x in layout["titles"]]
    _write_row(doc, b, b.FirstRowNumber, titles, cats, missing, merge=False, border=True)
    last_circ = b.FirstRowNumber + td.GetNumberOfCircuitRows() - 1
    for r in range(b.FirstRowNumber + 1, last_circ + 1):
        _write_row(doc, b, r, layout["body"], cats, missing, merge=False, border=True)
    # drop Revit's VA "this section / total load / grand total / legend" rows
    while b.LastRowNumber > last_circ and b.CanRemoveRow(b.LastRowNumber):
        b.RemoveRow(b.LastRowNumber)
    # footer
    f = td.GetSectionData(SectionType.Footer)
    _resize(f, len(layout["footer"]), ncol)
    if layout.get("clean_merges"):
        _clear_merges(f)
    for i, row in enumerate(layout["footer"]):
        _write_row(doc, f, f.FirstRowNumber + i, row, cats, missing)
    # widths (same in every section so the columns line up)
    for sd in (h, b, f):
        for i, w in enumerate(widths):
            try:
                sd.SetColumnWidth(sd.FirstColumnNumber + i, w)
            except Exception:
                pass
    hide_summary = not layout.get("keep_summary", False)
    try:
        td.UpdateIsSectionHidden(SectionType.Summary, hide_summary)
    except Exception:
        try:
            td.IsSummarySectionHidden = hide_summary
        except Exception:
            pass
    tpl.SetTableData(td)
    if missing:
        log.append("parameters not found (shown as '-'): %s" % ", ".join(sorted(set(missing))))
    log.append("built '%s': %d columns" % (name, ncol))
    return tpl, log


def refresh_views(doc, new_tpl, old_names):
    """Re-create every board schedule view that uses one of `old_names` templates with
    `new_tpl` (Revit views keep a private copy of their template). Keeps sheet placement."""
    from Autodesk.Revit.DB.Electrical import PanelScheduleView, PanelScheduleSheetInstance
    from Autodesk.Revit.DB import XYZ
    done = []
    for v in list(FilteredElementCollector(doc).OfClass(PanelScheduleView)):
        if v.IsPanelScheduleTemplate():
            continue
        t = doc.GetElement(v.GetTemplate())
        if t is None or t.Name not in old_names:
            continue
        placements = [(i.OwnerViewId, i.Origin) for i in FilteredElementCollector(doc).OfClass(PanelScheduleSheetInstance)
                      if i.ScheduleId == v.Id]
        name, panel = v.Name, v.GetPanel()
        try:
            doc.Delete(v.Id)
        except Exception:
            v.Name = name + " (old)"
        nv = PanelScheduleView.CreateInstanceView(doc, new_tpl.Id, panel)
        try:
            nv.Name = name
        except Exception:
            pass
        for sheet_id, origin in placements:
            PanelScheduleSheetInstance.Create(doc, nv.Id, doc.GetElement(sheet_id)).Origin = origin
        done.append(name)
    return done


# ------------------------------------------------------------------ layouts
def T(text, **o):
    return ("t", text, o) if o else ("t", text)


def P(src, name, **o):
    return ("p", src, name, o) if o else ("p", src, name)


FDB_3PH = {
    "name": "FDB-3PH", "type": "Branch", "config": "OneColumn",
    "widths": [12, 12, 13, 8, 4, 9.9, 9.1, 11.6, 42, 6, 12, 7.7, 8.9, 10.1, 9, 8, 8, 8, 8.4, 8.4, 9.4, 18.3],
    "header": [
        [T("LOAD DISTRIBUTION SCHEDULE", span=14, bold=True), T("Final Distribution Board  Date :", span=4, bold=True), P("pi", "Load_Sched_Date", span=4, bold=True)],
        [T("Project/Building Name :", span=4, bold=True), P("pi", "PROJECT_NAME", span=10, bold=True), T("Main Consultant :", span=4, bold=True), P("pi", "Main_Consultant", span=4)],
        [T("Project Location :", span=4, bold=True), P("pi", "PROJECT_ADDRESS", span=10, bold=True), T("MEP Consultant :", span=4, bold=True), P("pi", "MEP_Consultant", span=4)],
        [T("Distribution Board No./Ref :", span=4, bold=True), P("eq", "RBS_ELEC_PANEL_NAME", span=3, bold=True), T("WAYS :", bold=True), P("eq", "RBS_ELEC_MAX_POLE_BREAKERS"),
         T("Incomer Isolator (A) :", span=3, bold=True), P("eq", "Incomer_Rating", span=2), T("Main Contractor :", span=4, bold=True), P("pi", "Main_Contractor", span=4)],
        [T("D.B Location :", span=4, bold=True), P("eq", "DB_Location", span=5), T("No. Of Cables /ECC :", span=3, bold=True), P("eq", "Feeder_Cable_Qty"), P("eq", "Feeder_Cable_Type"),
         T("Electrical Contractor :", span=4, bold=True), P("pi", "Electrical_Contractor", span=4)],
        [T("Fed From :", span=4, bold=True), P("eq", "RBS_ELEC_PANEL_SUPPLY_FROM_PARAM", span=5), T("Size of 4C cable :", span=3, bold=True), P("eq", "Feeder_Cable_Size", span=2),
         T("RCD :", span=4, bold=True), P("eq", "RCD_Summary", span=4)],
        [T("", span=9), T("Size of ECC :", span=3, bold=True), P("eq", "Feeder_ECC_Size", span=2), T("Premises :", span=4, bold=True), P("eq", "Premises_Type", span=4)],
    ],
    "titles": ["Incomer", "RCD", "CKT", "MCB (A)", "P", "Cable P&N (mm2)", "Earth (mm2)", "Cable Rating A (kW)",
               "Point Reference / Circuit Description", "Pts", "Load Type", "Cable Type", "Circuit Type",
               "Load / Point (W)", "Conn. Total (kW)", "Conn. R (kW)", "Conn. Y (kW)", "Conn. B (kW)",
               "Div. Type", "Div. Factor", "Div. Load (kW)", "REMARKS"],
    "body": [T("", center=True, vmid=True), P("circ", "RCD_Rating", center=True, vmid=True), P("circ", "RBS_ELEC_CIRCUIT_NUMBER", center=True), P("circ", "RBS_ELEC_CIRCUIT_RATING_PARAM", center=True),
             P("circ", "RBS_ELEC_NUMBER_OF_POLES", center=True), P("circ", "Cable_Size", center=True), P("circ", "ECC_Size", center=True),
             P("circ", "Cable_Rating", center=True), P("circ", "RBS_ELEC_CIRCUIT_NAME"), P("circ", "RBS_ELEC_CIRCUIT_NUMBER_OF_ELEMENTS_PARAM", center=True),
             P("circ", "CIRCUIT_LOAD_CLASSIFICATION_PARAM"), P("circ", "Cable_Type", center=True), P("circ", "Circuit_Type", center=True),
             P("circ", "Load_Per_Point", center=True), P("circ", "RBS_ELEC_TRUE_LOAD", kw=True), P("circ", "RBS_ELEC_TRUE_LOAD_PHASEA", kw=True),
             P("circ", "RBS_ELEC_TRUE_LOAD_PHASEB", kw=True), P("circ", "RBS_ELEC_TRUE_LOAD_PHASEC", kw=True), P("circ", "Diversity_Type", center=True),
             P("circ", "Diversity_Factor", pct=True), P("circ", "Div_Load_Total", kw=True), P("circ", "Remarks")],
    "footer": [
        [T("Gross Area (sqm) :", span=4, bold=True), P("eq", "Gross_Area", span=2), T("", span=3), T("TOTAL CONNECTED LOAD IN KW =", span=6, bold=True),
         P("eq", "TCL_R", kw=True, bold=True), P("eq", "TCL_Y", kw=True, bold=True), P("eq", "TCL_B", kw=True, bold=True), T("TCL (kW)", span=2, bold=True), P("eq", "TCL_Total", kw=True, bold=True), T("")],
        [T("Floor Area Diversified Load (W/sqm) :", span=6, bold=True), P("eq", "W_per_sqm"), T("", span=2), T("TOTAL DIVERSITY LOAD IN KW =", span=6, bold=True),
         P("eq", "TDL_R", kw=True, bold=True), P("eq", "TDL_Y", kw=True, bold=True), P("eq", "TDL_B", kw=True, bold=True), T("TDL (kW)", span=2, bold=True), P("eq", "TDL_Total", kw=True, bold=True), P("eq", "Overall_Diversity", pct=True, bold=True)],
        [T("", span=8), T("Diversified Load Type", span=2, bold=True), T("PWR", bold=True, center=True), T("LTG", bold=True, center=True), T("WH", bold=True, center=True),
         T("MO", bold=True, center=True), T("AC", bold=True, center=True), T("", span=7)],
        [T("", span=8), T("DB Load (kW) :", span=2, bold=True), P("eq", "TDL_PWR", kw=True), P("eq", "TDL_LTG", kw=True), P("eq", "TDL_WH", kw=True),
         P("eq", "TDL_MO", kw=True), P("eq", "TDL_AC", kw=True), T("", span=7)],
    ],
}


def remove_column(layout, idx):
    """Drop column `idx` (0-based) from a layout: widths, titles, body, and shrink
    the header/footer cell that covers it (or drop it if it spans one column)."""
    layout["widths"].pop(idx)
    layout["titles"].pop(idx)
    layout["body"].pop(idx)
    for sec in ("header", "footer"):
        for row in layout[sec]:
            c = 0
            for k, cell in enumerate(row):
                o = cell[-1] if isinstance(cell[-1], dict) else {}
                span = o.get("span", 1)
                if c <= idx < c + span:
                    if span > 1:
                        o2 = dict(o); o2["span"] = span - 1
                        row[k] = tuple(cell[:-1]) + (o2,) if o else tuple(cell) + (o2,)
                    else:
                        row.pop(k)
                    break
                c += span
    return layout

# Number of Poles shows blank in panel schedules and Excel has no poles column
remove_column(FDB_3PH, 4)


# ------------------------------------------------------------------ SMDB / MDB / BUSBAR (Excel columns A-U)
def _switchboard(kind):
    title = {"SMDB": "Sub-Main Distribution Board  Date :", "MDB": "Main Distribution Board  Date :",
             "BUSBAR": "Busbar Trunking  Date :"}[kind]
    right = [(T("Main Consultant :", span=4, bold=True), P("pi", "Main_Consultant", span=4)),
             (T("MEP Consultant :", span=4, bold=True), P("pi", "MEP_Consultant", span=4)),
             (T("Main Contractor :", span=4, bold=True), P("pi", "Main_Contractor", span=4)),
             (T("Electrical Contractor :", span=4, bold=True), P("pi", "Electrical_Contractor", span=4))]
    if kind == "MDB":
        row6 = [T("Earth Electrodes :", span=4, bold=True), P("eq", "Earth_Electrodes", span=3)]
    elif kind == "BUSBAR":
        row6 = [T("Busbar Rating (A) :", span=4, bold=True), P("eq", "Busbar_Rating", span=3)]
    else:
        row6 = [T("ECC Size (mm2) :", span=4, bold=True), P("eq", "Feeder_ECC_Size", span=3)]
    header = [
        [T("LOAD DISTRIBUTION SCHEDULE", span=13, bold=True), T(title, span=4, bold=True), P("pi", "Load_Sched_Date", span=4, bold=True)],
        [T("Project/Building Name :", span=3, bold=True), P("pi", "PROJECT_NAME", span=10, bold=True)] + list(right[0]),
        [T("Project Location :", span=3, bold=True), P("pi", "PROJECT_ADDRESS", span=10, bold=True)] + list(right[1]),
        [T("Distribution Board No./Ref :", span=3, bold=True), P("eq", "RBS_ELEC_PANEL_NAME", span=3, bold=True),
         T("Main Incomer Isolator (A) :", span=4, bold=True), P("eq", "Incomer_Rating", span=3)] + list(right[2]),
        [T("D.B Location :", span=3, bold=True), P("eq", "DB_Location", span=3),
         T("No. Of Cables :", span=4, bold=True), P("eq", "Feeder_Cable_Qty", span=3)] + list(right[3]),
        [T("Fed From :", span=3, bold=True), P("eq", "RBS_ELEC_PANEL_SUPPLY_FROM_PARAM", span=3),
         T("Cable Size (mm2) :", span=4, bold=True), P("eq", "Feeder_Cable_Size", span=3),
         T("Premises :", span=4, bold=True), P("eq", "Premises_Type", span=4)],
        [T("", span=6)] + row6 + [T("RCD :", span=4, bold=True), P("eq", "RCD_Summary", span=4)],
    ]
    footer = [
        [T("TOTAL CONNECTED LOAD (KW)", span=10, bold=True), P("eq", "TCL_R", kw=True, bold=True), P("eq", "TCL_Y", kw=True, bold=True),
         P("eq", "TCL_B", kw=True, bold=True), P("eq", "TCL_Total", kw=True, bold=True), T(""), P("eq", "Overall_Diversity", pct=True, bold=True),
         P("eq", "TDL_R", kw=True, bold=True), P("eq", "TDL_Y", kw=True, bold=True), P("eq", "TDL_B", kw=True, bold=True),
         P("eq", "TDL_Total", kw=True, bold=True), T("")],
        [T("Gross Area (sqm) :", span=3, bold=True), P("eq", "Gross_Area", span=2), T("", span=5),
         T("Total Connected Load (kW) :", span=6, bold=True), P("eq", "TCL_Total", span=5, kw=True, bold=True)],
        [T("Floor Area Diversified Load (W/sqm) :", span=4, bold=True), P("eq", "W_per_sqm"), T("", span=5),
         T("Load After Diversity (kW) :", span=6, bold=True), P("eq", "Load_After_Diversity", span=5, kw=True, bold=True)],
        [T("", span=10), T("Overall Diversity :", span=6, bold=True), P("eq", "Overall_Diversity", span=5, pct=True, bold=True)],
    ]
    if kind == "MDB":   # TAQA HV demand breakdown (Excel MDB L78:O87)
        footer.append([T("MDB SUMMARY OF LOADS (ELECTRICAL LOAD BREAKDOWN) - STANDARD (TAQA) HV DIVERSITY FACTORS", span=21, bold=True)])
        footer.append([T("TYPE OF LOAD", span=6, bold=True), T("TCL (kW)", span=5, bold=True, center=True),
                       T("DEMAND FACTOR", span=5, bold=True, center=True), T("TDL (kW)", span=5, bold=True, center=True)])
        for k, label, df in (("Other", "OTHER LOADS", "0.3"), ("AC", "AC LOADS", "0.8"), ("Motor", "MOTOR LOADS", "0.6"),
                             ("EVSE", "EVSE", "1.0"), ("Retail", "RETAIL/SHOPS", "0.4"), ("Future", "FUTURE LOAD", "0.8"),
                             ("Dead", "DEAD LOADS", "0.0")):
            footer.append([T(label, span=6), P("eq", "HV_%s_TCL" % k, span=5, kw=True), T(df, span=5, center=True),
                           P("eq", "HV_%s_TDL" % k, span=5, kw=True)])
    return {
        "name": kind, "type": "Switchboard", "config": "OneColumn",
        #          A    B     C  D    E     F     G    H    I    J     K     L  M  N     O  P   Q    R   S    T    U
        "widths": [9, 31.6, 7, 9.1, 10.3, 27.4, 8.9, 9.9, 9.1, 11.4, 12.2, 9, 9, 10.8, 9, 10, 9.1, 11, 9.1, 9.9, 11.8],
        "header": header,
        "titles": ["CKT", "NAME", "SP/TP", "Rating (A)", "EP / RCD (mA)", "Cable Type", "No. of Cables", "No. of Cores",
                   "Size (mm2)", "Earth (mm2)", "Conn. R (kW)", "Conn. Y (kW)", "Conn. B (kW)", "Conn. Total (kW)",
                   "Div. Type", "Div. Factor", "Div. R (kW)", "Div. Y (kW)", "Div. B (kW)", "Div. Total (kW)", "REMARKS"],
        "body": [P("circ", "RBS_ELEC_CIRCUIT_NUMBER", center=True), P("circ", "RBS_ELEC_CIRCUIT_NAME"), P("circ", "SP_TP", center=True),
                 P("circ", "RBS_ELEC_CIRCUIT_RATING_PARAM", center=True), P("circ", "EP_mA", center=True),
                 P("circ", "Cable_Type"), P("circ", "Cable_Qty", center=True), P("circ", "Cable_Cores", center=True),
                 P("circ", "Cable_Size", center=True), P("circ", "ECC_Size", center=True),
                 P("circ", "RBS_ELEC_TRUE_LOAD_PHASEA", kw=True), P("circ", "RBS_ELEC_TRUE_LOAD_PHASEB", kw=True),
                 P("circ", "RBS_ELEC_TRUE_LOAD_PHASEC", kw=True), P("circ", "RBS_ELEC_TRUE_LOAD", kw=True),
                 P("circ", "Diversity_Type", center=True), P("circ", "Diversity_Factor", pct=True),
                 P("circ", "Div_Load_R", kw=True), P("circ", "Div_Load_Y", kw=True), P("circ", "Div_Load_B", kw=True),
                 P("circ", "Div_Load_Total", kw=True), P("circ", "Remarks")],
        "footer": footer,
    }


SMDB = _switchboard("SMDB")
MDB = _switchboard("MDB")
BUSBAR = _switchboard("BUSBAR")

LAYOUTS = {"FDB-3PH": FDB_3PH, "SMDB": SMDB, "MDB": MDB, "BUSBAR": BUSBAR}
