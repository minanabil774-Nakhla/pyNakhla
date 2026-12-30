# -*- coding: utf-8 -*-
"""IMP load distribution schedule templates (pyNakhla Load Schedule). IronPython 2.7, Revit 2024+.

Abu Dhabi "Load distribution schedule" format - DoE Electricity Wiring Regulations 2020,
Appendix A20(e) (printed p.168-173) - laid out like the company LOAD_SCHEDULE.xlsm:

  IMP_Final Distribution Board     (Branch)      = DB sheet columns A..AB (28)
  IMP_Sub Main Distribution Board  (Switchboard) = SMDB sheet columns A..U (21)
  IMP_Main Distribution Board      (Switchboard) = MDB sheet columns A..U (21) + TAQA HV breakdown

Layouts use the same format as ls_templates (T = text cell, P = parameter cell) and are
built with ls_templates.build(). Body column 1 (Incomer), 2 (RCD) and 3 (CKT) of the FDB
layout match ls_blocks, so Calculate draws the merged Incomer / RCD blocks on the views.
"""
import ls_templates as L
from ls_templates import T, P
from revit_ids import id_value, make_id

DEG = u"°"

# ------------------------------------------------------------------ A. final distribution board
# A3 landscape: 420 x 297 mm; the schedule is laid out in 400 x 280 mm.
# Column widths in mm, each sized to its content at 2.5 mm Arial Narrow (Excel DB sheet order
# A..AB); group headings ("Cable Size (mm2)", "Connected Load (kW)") fit their columns.
_FDB_MM = [18, 18, 13, 11, 14, 14, 18,          # Incomer RCD CCT MCB P&N Earth Rating
           42, 28,                              # Description, Location
           9, 11, 9, 11, 9, 11,                 # points No./Type x3
           11, 11, 13,                          # Cable type, Circuit type, Load/point
           12, 12, 12, 12, 12, 12,              # Conn. load 1-3, Circuit load R/Y/B
           11, 12, 13, 21]                      # Div. type, factor, load, Remarks  (= 400 mm)
# Arial Narrow: drafting-style sans serif that keeps 2.5 mm text inside the narrow columns
STYLE = {"font": "Arial Narrow", "body_pt": 7.1, "head_pt": 9.9,      # 2.5 mm and 3.5 mm text
         "row_mm": 4.0, "title_row_mm": 6.5, "titles_mm": 9.0}


def _band(n_cols, groups):
    """Group-heading row at the foot of the header (Excel DB sheet rows 9-10):
    groups = [(first_col, span, text)]; other columns get their own empty cell."""
    row, c = [], 0
    starts = dict((g[0], g) for g in groups)
    while c < n_cols:
        if c in starts:
            _, span, text = starts[c]
            row.append(T(text, span=span, bold=True, center=True))
            c += span
        else:
            row.append(T(""))
            c += 1
    return row


def _w(mm_list):
    """mm -> the 'Excel character' units ls_templates.build expects."""
    return [round(w / L.CHAR_MM, 3) for w in mm_list]

IMP_FDB = {
    "name": "IMP_Final Distribution Board", "type": "Branch", "config": "OneColumn",
    "slots": 42, "slots_from_device": True, "keep_summary": True, "clean_merges": True, "header_divider": 14,
    "widths": _w(_FDB_MM), "style": STYLE,
    "header": [
        [T("LOAD DISTRIBUTION SCHEDULE - FINAL DISTRIBUTION BOARD", span=20, bold=True), T("Date :", span=3, bold=True),
         P("pi", "Load_Sched_Date", span=5, bold=True)],
        [T("Project/Building :", span=4, bold=True), P("pi", "PROJECT_NAME", span=10, bold=True),
         T("Main Contractor :", span=4, bold=True), P("pi", "Main_Contractor", span=10)],
        [T("Address/Location :", span=4, bold=True), P("pi", "PROJECT_ADDRESS", span=10),
         T("Electrical Contractor :", span=4, bold=True), P("pi", "Electrical_Contractor", span=10)],
        [T("DB No./Ref :", span=4, bold=True), P("eq", "RBS_ELEC_PANEL_NAME", span=4, bold=True),
         T("No. of Ways (SP) :", span=3, bold=True), P("eq", "RBS_ELEC_MAX_POLE_BREAKERS", span=3),
         T("Main Consultant :", span=4, bold=True), P("pi", "Main_Consultant", span=10)],
        [T("Fed From :", span=4, bold=True), P("eq", "RBS_ELEC_PANEL_SUPPLY_FROM_PARAM", span=4),
         T("DB Location :", span=3, bold=True), P("eq", "DB_Location", span=3),
         T("MEP Consultant :", span=4, bold=True), P("pi", "MEP_Consultant", span=10)],
        [T("Incoming Cable No. / Size / Type :", span=4, bold=True), P("eq", "Feeder_Cable_Qty"), P("eq", "Feeder_Cable_Size"),
         P("eq", "Feeder_Cable_Type", span=2), T("", span=6), T("Document No. :", span=4, bold=True), P("pi", "Document_No", span=10)],
        [T("Main Breaker Type & Rating :", span=4, bold=True), P("eq", "Incomer_Type", span=2), P("eq", "Incomer_Rating", span=8),
         T("Premises :", span=4, bold=True), P("eq", "Premises_Type", span=10)],
        [T("ECC Size (mm2) :", span=4, bold=True), P("eq", "Feeder_ECC_Size", span=10),
         T("RCD :", span=4, bold=True), P("eq", "RCD_Summary", span=10)],
        _band(28, [(4, 2, u"Cable Size (mm\u00b2)"), (9, 6, "No. of Points"), (18, 3, "Connected Load (kW)"),
                   (21, 3, "Circuit Load (kW)"), (24, 3, "Diversity")]),
    ],
    "band": True,
    "titles": ["Incomer", "RCD", "CCT Ref", "MCB (A)", "P&N", "Earth",
               "Cable Rating A (kW)", "Point Reference / Circuit Description", "Location",
               "No.", "Type", "No.", "Type", "No.", "Type",
               "Cable Type", "CCT Type", "Load / Point (W)",
               "1", "2", "3", "R", "Y", "B",
               "Type", "Factor", "Load (kW)", "Remarks"],
    "body": [T("", center=True, vmid=True), P("circ", "RCD_Rating", center=True, vmid=True),
             P("circ", "RBS_ELEC_CIRCUIT_NUMBER", center=True), P("circ", "RBS_ELEC_CIRCUIT_RATING_PARAM", center=True),
             P("circ", "Cable_Size", center=True), P("circ", "ECC_Size", center=True), P("circ", "Cable_Rating", center=True),
             P("circ", "RBS_ELEC_CIRCUIT_NAME"), P("circ", "Point_Location"),
             P("circ", "Points_No_1", center=True), P("circ", "Points_Type_1", center=True),
             P("circ", "Points_No_2", center=True), P("circ", "Points_Type_2", center=True),
             P("circ", "Points_No_3", center=True), P("circ", "Points_Type_3", center=True),
             P("circ", "Cable_Type", center=True), P("circ", "Circuit_Type", center=True), P("circ", "Load_Per_Point", center=True),
             P("circ", "Conn_Load_1", kw=True), P("circ", "Conn_Load_2", kw=True), P("circ", "Conn_Load_3", kw=True),
             P("circ", "Circuit_Load_R", kw=True), P("circ", "Circuit_Load_Y", kw=True),
             P("circ", "Circuit_Load_B", kw=True),
             P("circ", "Diversity_Type", center=True), P("circ", "Diversity_Factor", pct=True),
             P("circ", "Div_Load_Total", kw=True), P("circ", "Remarks")],
    "footer": [
        [T("Gross Area (sqm) :", span=4, bold=True), P("eq", "Gross_Area", span=3), T("", span=10),
         T("TOTAL CONNECTED LOAD (kW) =", span=4, bold=True),
         P("eq", "TCL_R", kw=True, bold=True), P("eq", "TCL_Y", kw=True, bold=True), P("eq", "TCL_B", kw=True, bold=True),
         T("", span=2), T("TCL (kW)", bold=True), P("eq", "TCL_Total", kw=True, bold=True)],
        [T("Floor Area Diversified Load (W/sqm) :", span=6, bold=True), P("eq", "W_per_sqm", span=3),
         T("Div. Load Type", span=3, bold=True), T("PWR", bold=True, center=True), T("LTG", bold=True, center=True),
         T("WH", bold=True, center=True), T("MO", bold=True, center=True), T("AC", bold=True, center=True),
         T("TOTAL DIVERSIFIED LOAD (kW) =", span=4, bold=True),
         P("eq", "TDL_R", kw=True, bold=True), P("eq", "TDL_Y", kw=True, bold=True), P("eq", "TDL_B", kw=True, bold=True),
         T("", span=2), T("TDL (kW)", bold=True), P("eq", "TDL_Total", kw=True, bold=True)],
        [T("", span=9), T("DB Load (kW) :", span=3, bold=True),
         P("eq", "TDL_PWR", kw=True), P("eq", "TDL_LTG", kw=True), P("eq", "TDL_WH", kw=True), P("eq", "TDL_MO", kw=True),
         P("eq", "TDL_AC", kw=True), T("Phase Imbalance (kW) =", span=4, bold=True),
         P("eq", "Phase_Imbalance", span=3, kw=True, bold=True), T("Overall Diversity :", span=3, bold=True),
         P("eq", "Overall_Diversity", pct=True, bold=True)],
        [T(u"Note 1: cable ratings taken at 40 %sC and 0.85 power factor, installed as single circuits in conduit." % DEG, span=28)],
        [T("Note 2: cable rating must be above the circuit connected load and at least 1.15 times the MCB nominal rating.", span=28)],
        [T("Note 3: where RCBOs are used, the busbar section column shows the mA rating.", span=28)],
        [T("Note 4: diversified load types - PWR power, LTG lighting, WH water heating, MO motor loads, AC air-conditioning.", span=28)],
    ],
}


# ------------------------------------------------------------------ B / C. SMDB and MDB
# Way Name SP/TP MCCB RCD CableType Cables Cores Size Earth  Conn R Y B Total  DivType DF  Div R Y B Total  Remarks
_SW_MM = [12, 66, 12, 17, 13, 34, 11, 11, 13, 12, 15, 15, 15, 17, 14, 14, 15, 15, 15, 17, 47]


def _switchboard(kind):
    smdb = kind == "SMDB"
    title = "SUB MAIN DISTRIBUTION BOARD" if smdb else "MAIN DISTRIBUTION BOARD"
    cable_label = "Incoming Cable No. / Size / Type :" if smdb else "No. & Size of Incoming Cables :"
    breaker_label = "Main Breaker Type & Rating :" if smdb else "Main Incomer Type & Rating :"
    row7 = ([T("ECC Size (mm2) :", span=3, bold=True), P("eq", "Feeder_ECC_Size", span=7)] if smdb else
            [T("Earth Electrodes & Size :", span=3, bold=True), P("eq", "Earth_Electrodes", span=7)])
    header = [
        [T("LOAD DISTRIBUTION SCHEDULE - " + title, span=15, bold=True), T("Date :", span=2, bold=True),
         P("pi", "Load_Sched_Date", span=4, bold=True)],
        [T("Project/Building :", span=3, bold=True), P("pi", "PROJECT_NAME", span=7, bold=True),
         T("Main Contractor :", span=4, bold=True), P("pi", "Main_Contractor", span=7)],
        [T("Address/Location :", span=3, bold=True), P("pi", "PROJECT_ADDRESS", span=7),
         T("Electrical Contractor :", span=4, bold=True), P("pi", "Electrical_Contractor", span=7)],
        [T("DB No./Ref :", span=3, bold=True), P("eq", "RBS_ELEC_PANEL_NAME", span=3, bold=True),
         T("Ways (SP) :", span=2, bold=True), P("eq", "RBS_ELEC_MAX_POLE_BREAKERS", span=2),
         T("Main Consultant :", span=4, bold=True), P("pi", "Main_Consultant", span=7)],
        [T("Fed From :", span=3, bold=True), P("eq", "RBS_ELEC_PANEL_SUPPLY_FROM_PARAM", span=3),
         T("DB Location :", span=2, bold=True), P("eq", "DB_Location", span=2),
         T("MEP Consultant :", span=4, bold=True), P("pi", "MEP_Consultant", span=7)],
        [T(cable_label, span=3, bold=True), P("eq", "Feeder_Cable_Qty"), P("eq", "Feeder_Cable_Size"),
         P("eq", "Feeder_Cable_Type", span=3), T("", span=2), T("Document No. :", span=4, bold=True), P("pi", "Document_No", span=7)],
        [T(breaker_label, span=3, bold=True), P("eq", "Incomer_Type", span=2), P("eq", "Incomer_Rating", span=5),
         T("Premises :", span=4, bold=True), P("eq", "Premises_Type", span=7)],
        row7 + [T("RCD :", span=4, bold=True), P("eq", "RCD_Summary", span=7)],
        _band(21, [(5, 5, "Cable"), (10, 4, "Connected Load (kW)"), (14, 2, "Diversity"),
                   (16, 4, "Diversified Load (kW)")]),
    ]
    load_label = "SMDB Load (kW) :" if smdb else "MDB Load (kW) :"
    footer = [
        [T("TOTAL CONNECTED / DIVERSIFIED PHASE LOADS (kW)", span=10, bold=True),
         P("eq", "TCL_R", kw=True, bold=True), P("eq", "TCL_Y", kw=True, bold=True), P("eq", "TCL_B", kw=True, bold=True),
         P("eq", "TCL_Total", kw=True, bold=True), T(""), P("eq", "Overall_Diversity", pct=True, bold=True),
         P("eq", "TDL_R", kw=True, bold=True), P("eq", "TDL_Y", kw=True, bold=True), P("eq", "TDL_B", kw=True, bold=True),
         P("eq", "TDL_Total", kw=True, bold=True), T("")],
        [T("Gross Area (sqm) :", span=3, bold=True), P("eq", "Gross_Area", span=2),
         T("Div. Load Type", span=3, bold=True), T("PWR", bold=True, center=True), T("LTG", bold=True, center=True),
         T("WH", bold=True, center=True), T("MO", bold=True, center=True), T("AC", bold=True, center=True),
         T("Total Connected Load (kW) :", span=4, bold=True), P("eq", "TCL_Total", span=4, kw=True, bold=True)],
        [T("Floor Area Diversified Load (W/sqm) :", span=4, bold=True), P("eq", "W_per_sqm"),
         T(load_label, span=3, bold=True), P("eq", "TDL_PWR", kw=True), P("eq", "TDL_LTG", kw=True), P("eq", "TDL_WH", kw=True),
         P("eq", "TDL_MO", kw=True), P("eq", "TDL_AC", kw=True),
         T("Load After Diversity (kW) :", span=4, bold=True), P("eq", "Load_After_Diversity", span=4, kw=True, bold=True)],
        [T("", span=13), T("Overall Diversity :", span=4, bold=True), P("eq", "Overall_Diversity", span=4, pct=True, bold=True)],
    ]
    if smdb:
        footer.append([T("Note: SMDB outgoing ways must be sized in accordance with the Connected Load and SMDB incomer "
                         "will typically be sized in accordance with the diversified load.", span=21)])
    else:
        footer.append([T("Note: MDB outgoing ways and incomer will typically be sized in accordance with the diversified load.", span=21)])
        # TAQA HV breakdown, as in the MDB sheet (values centred under their headings)
        footer.append([T("MDB SUMMARY OF LOADS (ELECTRICAL LOAD BREAKDOWN) - STANDARD (TAQA) HV DIVERSITY FACTORS", span=21, bold=True)])
        footer.append([T("TYPE OF LOAD", span=6, bold=True), T("TCL (kW)", span=5, bold=True, center=True),
                       T("DEMAND FACTOR", span=5, bold=True, center=True), T("TDL (kW)", span=5, bold=True, center=True)])
        for k, label, df in (("Other", "OTHER LOADS", "0.3"), ("AC", "AC LOADS", "0.8"), ("Motor", "MOTOR LOADS", "0.6"),
                             ("EVSE", "EVSE", "1.0"), ("Retail", "RETAIL/SHOPS", "0.4"), ("Future", "FUTURE LOAD", "0.8"),
                             ("Dead", "DEAD LOADS", "0.0")):
            footer.append([T(label, span=6), P("eq", "HV_%s_TCL" % k, span=5, kw=True, center=True), T(df, span=5, center=True),
                           P("eq", "HV_%s_TDL" % k, span=5, kw=True, center=True)])
    titles = ["Way", "Name", "SP/TP", "MCCB (A)" if smdb else "Switchgear (A)", "RCD (mA)" if smdb else "EP (mA)",
              "Type", "No.", "Cores", u"Size (mm\u00b2)", u"Earth (mm\u00b2)",
              "R", "Y", "B", "Total", "Type", "Factor",
              "R", "Y", "B", "Total", "Remarks"]
    return {
        "name": "IMP_Sub Main Distribution Board" if smdb else "IMP_Main Distribution Board",
        "type": "Switchboard", "config": "OneColumn", "slots_from_device": True, "keep_summary": True,
        "one_row_per_way": True, "clean_merges": True, "header_divider": 10, "band": True,
        "widths": _w(_SW_MM), "style": STYLE,
        "header": header, "titles": titles, "body": list(L.SMDB["body"]), "footer": footer,
    }


# SMDB = the Excel SMDB sheet (A..U) cell for cell: grey title bar, three header blocks
# (board | incomer & cable | consultants), two-tier column titles, 4 footer rows, no notes.
# Widths are the Excel column widths scaled to 400 mm.
_SMDB_MM = [19, 47, 19, 14, 15, 41, 13, 15, 14, 17, 18, 19, 19, 16, 19, 15, 14, 17, 14, 15, 20]
GREY = (217, 217, 217)      # Excel theme fill 'white, darker 15 %'


def _smdb():
    B = dict(bold=True)
    header = [
        [T("LOAD DISTRIBUTION SCHEDULE", span=21, bold=True)],
        [T("Project/Building Name :", span=3, **B), P("pi", "PROJECT_NAME", span=5, **B), T("", span=5),
         T("Sub-Main Distribution Board", span=4, **B), P("pi", "Load_Sched_Date", span=4, **B)],
        [T("Project Location :", span=3, **B), P("pi", "PROJECT_ADDRESS", span=5, **B),
         T("Main Incomer Isolator Rating", span=3, center=True, **B), P("eq", "Incomer_Rating", span=2, center=True, **B),
         T("Main Consultant :", span=2, **B), P("pi", "Main_Consultant", span=6, **B)],
        [T("Distribution Board No./Ref :", span=3, **B), P("eq", "RBS_ELEC_PANEL_NAME", span=3, **B),
         P("eq", "RBS_ELEC_NUMBER_OF_CIRCUITS", right=True, **B), T("WAY", **B),
         T("No. Of Cables & ECC :", span=2, **B), P("eq", "Feeder_Cable_Qty", right=True, **B),
         T("x 3PH/4POLE + 1C ECC", span=2, **B),
         T("MEP Consultant :", span=2, **B), P("pi", "MEP_Consultant", span=6, **B)],
        [T("D.B Location :", span=3, **B), P("eq", "DB_Location", span=5, **B),
         T("Size of 4C cable :", span=2, center=True, **B), P("eq", "Feeder_Cable_Size", span=3, center=True, **B),
         T("Main Contractor :", span=2, **B), P("pi", "Main_Contractor", span=6, **B)],
        [T("Fed From :", span=3, **B), P("eq", "RBS_ELEC_PANEL_SUPPLY_FROM_PARAM", span=5, **B),
         T("Size of ECC :", span=2, center=True, **B), P("eq", "Feeder_ECC_Size", span=3, center=True, **B),
         T("Electrical Contractor :", span=2, **B), P("pi", "Electrical_Contractor", span=6, **B)],
        _band(21, [(3, 2, "Rating (Amps)"), (5, 5, "CABLE TYPE / SIZE"), (10, 3, "CONNECTED LOAD"),
                   (13, 1, "TOTAL"), (16, 3, "DIVERSIFIED LOAD (KW)")]),
    ]
    kwb = dict(kw=True, bold=True)
    footer = [
        [T("TOTAL CONNECTED LOAD (KW)", span=10, bold=True),
         P("eq", "TCL_R", **kwb), P("eq", "TCL_Y", **kwb), P("eq", "TCL_B", **kwb), P("eq", "TCL_Total", **kwb), T(""),
         P("eq", "Overall_Diversity", pct=True, bold=True),
         P("eq", "TDL_R", **kwb), P("eq", "TDL_Y", **kwb), P("eq", "TDL_B", **kwb), P("eq", "TDL_Total", **kwb), T("")],
        [T("Gross Area :", span=4), P("eq", "Gross_Area"), T("sq m", span=2),
         T("Diversified Load Type", span=3, center=True),
         T("PWR", center=True), T("LTG", center=True), T("WH", center=True), T("MO", center=True), T("AC", center=True),
         T("Total Connected Load (KW)", span=5), P("eq", "TCL_Total", **kwb)],
        [T("Floor Area Diversified Load :", span=4), P("eq", "W_per_sqm"), T("W/sq m", span=2),
         T("SMDB Load :", span=3),
         P("eq", "TDL_PWR", kw=True), P("eq", "TDL_LTG", kw=True), P("eq", "TDL_WH", kw=True),
         P("eq", "TDL_MO", kw=True), P("eq", "TDL_AC", kw=True),
         T("Load After Diversity (KW)", span=5), P("eq", "Load_After_Diversity", **kwb)],
        [T("", span=7, nofill=True), T("W/sqm :", span=3), T(""), T(""), T(""), T(""), T(""),
         T("Overall Diversity", span=5), P("eq", "Overall_Diversity", pct=True, bold=True)],
    ]
    titles = ["CKT.", "NAME", "Single / Three Phase", "MCCB (A)", "RCD (mA)",
              "Cable Type", "No. of Cables", "No. of Cores", u"Size (mm\u00b2)", u"Earth (mm\u00b2)",
              "R", "Y", "B", "(KW)", "DIVERSITY TYPE", "DIVERSITY FACTOR",
              "R", "Y", "B", "TOTAL", "REMARKS"]
    return {
        "name": "IMP_Sub Main Distribution Board",
        "type": "Switchboard", "config": "OneColumn", "slots_from_device": True, "keep_summary": False,
        "one_row_per_way": True, "clean_merges": True, "band": True,
        # Excel look: grey header / footer, thin grid inside, medium outline round each block
        "grid": True, "fill": GREY, "footer_divider": 7,
        "widths": _w(_SMDB_MM), "style": dict(STYLE, title_row_mm=6.0, row_mm=4.5, titles_mm=8.0),
        "header": header, "titles": titles, "body": list(L.SMDB["body"]), "footer": footer,
    }


# MDB = the Excel MDB sheet (A..U): same look as the SMDB sheet, Switch Gear (A) / EP (mA)
# columns, incomer isolator + 1C cables + earth electrodes in the header, then the TAQA HV
# load breakdown (Excel L78:O87) under the footer. Widths = Excel widths scaled to 400 mm,
# NAME and EP a little wider (Revit text does not shrink to fit).
_MDB_MM = [17, 33, 13, 23, 11, 35, 19, 13, 24, 17, 18, 17, 21, 22, 16, 17, 14, 20, 14, 15, 21]
HV_ROWS = (("Other", "OTHER LOADS", "0.3"), ("AC", "AC LOADS", "0.8"), ("Motor", "MOTOR LOADS", "0.6"),
           ("EVSE", "EVSE", "1"), ("Retail", "RETAIL/SHOPS", "0.4"), ("Future", "FUTURE LOAD", "0.8"),
           ("Dead", "DEAD LOADS", "0"))


def _mdb():
    B = dict(bold=True)
    lay = _smdb()
    header = [
        [T("LOAD DISTRIBUTION SCHEDULE", span=21, bold=True)],
        [T("Project/Building Name :", span=3, **B), P("pi", "PROJECT_NAME", span=5, **B), T("", span=5),
         T("Main Distribution Board Date :", span=4, **B), P("pi", "Load_Sched_Date", span=4, **B)],
        [T("Project Location :", span=3, **B), P("pi", "PROJECT_ADDRESS", span=5, **B),
         T("Main Incomer Isolator Rating :", span=3, **B), P("eq", "Incomer_Rating", span=2, center=True, **B),
         T("Main Consultant :", span=2, **B), P("pi", "Main_Consultant", span=6, **B)],
        [T("Distribution Board No./Ref :", span=3, **B), P("eq", "RBS_ELEC_PANEL_NAME", span=3, **B),
         P("eq", "RBS_ELEC_NUMBER_OF_CIRCUITS", right=True, **B), T("WAY", **B),
         T("No. Of Cables & ECC :", span=2, **B), P("eq", "Feeder_Cable_Qty", right=True, **B),
         T("x SPH/POLE", span=2, **B),
         T("MEP Consultant :", span=2, **B), P("pi", "MEP_Consultant", span=6, **B)],
        [T("D.B Location :", span=3, **B), P("eq", "DB_Location", span=5, **B),
         T("Size of 1C cable :", span=2, **B), P("eq", "Feeder_Cable_Size", span=3, center=True, **B),
         T("Main Contractor :", span=2, **B), P("pi", "Main_Contractor", span=6, **B)],
        [T("Fed From :", span=3, **B), P("eq", "RBS_ELEC_PANEL_SUPPLY_FROM_PARAM", span=5, **B),
         T("No. of Earth Electrodes & Cable Size :", span=2, **B), P("eq", "Earth_Electrodes", span=3, center=True, **B),
         T("Electrical Contractor :", span=2, **B), P("pi", "Electrical_Contractor", span=6, **B)],
        _band(21, [(3, 2, "Rating (Amps)"), (5, 5, "CABLE TYPE / SIZE"), (10, 3, "CONNECTED LOAD"),
                   (13, 1, "TOTAL"), (16, 3, "DIVERSIFIED LOAD (KW)")]),
    ]
    nf = dict(nofill=True)
    footer = list(lay["footer"])
    main = len(footer)
    footer.append([T("MDB SUMMARY OF LOADS (ELECTRICAL LOAD BREAKDOWN) - STANDARD (TAQA) HV DIVERSITY FACTORS",
                     span=21, bold=True, center=True)])
    footer.append([T("TYPE OF LOAD", span=6, bold=True, center=True, **nf), T("TCL (KW)", span=5, bold=True, center=True, **nf),
                   T("DEMAND FACTOR", span=5, bold=True, center=True, **nf), T("TDL (KW)", span=5, bold=True, center=True, **nf)])
    for k, label, df in HV_ROWS:
        footer.append([T(label, span=6, **nf), P("eq", "HV_%s_TCL" % k, span=5, kw=True, center=True, **nf),
                       T(df, span=5, center=True, **nf), P("eq", "HV_%s_TDL" % k, span=5, kw=True, center=True, **nf)])
    footer.append([T("TOTAL", span=6, bold=True, **nf), P("eq", "HV_TCL_Total", span=5, kw=True, center=True, bold=True, **nf),
                   T("", span=5, **nf), P("eq", "HV_TDL_Total", span=5, kw=True, center=True, bold=True, **nf)])
    titles = list(lay["titles"])
    titles[3], titles[4] = "Switch Gear (A)", "EP (mA)"
    lay.update({
        "name": "IMP_Main Distribution Board", "header": header, "footer": footer, "titles": titles,
        "footer_main": main, "widths": _w(_MDB_MM),
    })
    return lay


IMP_SMDB = _smdb()
IMP_MDB = _mdb()

LAYOUTS = {"IMP_FDB": IMP_FDB, "IMP_SMDB": IMP_SMDB, "IMP_MDB": IMP_MDB}


def _span_check():
    """Every header/footer row must cover the same number of columns as the body."""
    bad = []
    for key, lay in LAYOUTS.items():
        n = len(lay["widths"])
        if len(lay["titles"]) != n or len(lay["body"]) != n:
            bad.append("%s: widths %d titles %d body %d" % (key, n, len(lay["titles"]), len(lay["body"])))
        for sec in ("header", "footer"):
            for i, row in enumerate(lay[sec]):
                s = sum((c[-1].get("span", 1) if isinstance(c[-1], dict) else 1) for c in row)
                if s != n:
                    bad.append("%s %s row %d spans %d of %d" % (key, sec, i, s, n))
    return bad


def _factor_ids(doc):
    from Autodesk.Revit.DB import FilteredElementCollector, SharedParameterElement
    names = ("Overall_Diversity", "Diversity_Factor", "W_per_sqm")
    return set(id_value(e.Id) for e in FilteredElementCollector(doc).OfClass(SharedParameterElement) if e.Name in names)


def _two_decimals(sd, r, c):
    """Number parameters: the 'General' unit ignores accuracy, 'Fixed' rounds to 0.01."""
    from Autodesk.Revit.DB import FormatOptions, UnitTypeId
    try:
        fo = FormatOptions(UnitTypeId.Fixed)
        fo.UseDefault = False
        fo.Accuracy = 0.01
        sd.SetCellFormatOptions(r, c, fo)
    except Exception:
        pass


def finish(tpl, style, doc=None, layout=None):
    """A3 footprint: Arial, 2.5 mm body / 3.5 mm title text, fixed row heights, labels and
    values left in the header, footer values centred, factors to 2 decimals, summary 400 mm."""
    from Autodesk.Revit.DB import SectionType, VerticalAlignmentStyle, HorizontalAlignmentStyle, ElementId
    MM = 1.0 / 304.8
    td = tpl.GetTableData()
    if layout and layout.get("one_row_per_way"):
        for prop, val in (("ShowMultipleRowsForMultiphaseCircuits", False),
                          ("ShowCircuitNumberOnOneRowForMultiphaseCircuits", True)):
            try:
                setattr(td, prop, val)
            except Exception:
                pass
    factors = _factor_ids(doc) if doc is not None else set()
    band = bool(layout and layout.get("band"))
    hsec = td.GetSectionData(SectionType.Header)
    band_row = hsec.LastRowNumber if band else None
    group_cols = _group_cols(layout["header"][-1]) if band else set()
    body_w = None
    try:
        b = td.GetSectionData(SectionType.Body)
        body_w = sum(b.GetColumnWidth(c) for c in range(b.FirstColumnNumber, b.LastColumnNumber + 1))
    except Exception:
        pass
    for stype in (SectionType.Header, SectionType.Body, SectionType.Summary, SectionType.Footer):
        sd = td.GetSectionData(stype)
        if sd is None:
            continue
        for r in range(sd.FirstRowNumber, sd.LastRowNumber + 1):
            title = stype == SectionType.Header and r == sd.FirstRowNumber
            titles = stype == SectionType.Body and r == sd.FirstRowNumber
            for c in range(sd.FirstColumnNumber, sd.LastColumnNumber + 1):
                try:
                    st = sd.GetTableCellStyle(r, c)
                    o = st.GetCellStyleOverrideOptions()
                    st.FontName = style["font"]
                    st.TextSize = style["head_pt"] if title else style["body_pt"]
                    o.Font = True
                    o.FontSize = True
                    pid = sd.GetCellParamId(r, c)
                    is_param = pid is not None and pid != ElementId.InvalidElementId
                    if stype == SectionType.Body:
                        st.FontVerticalAlignment = VerticalAlignmentStyle.Middle
                        o.VerticalAlignment = True
                    elif stype == SectionType.Header and r == band_row:
                        st.FontHorizontalAlignment = HorizontalAlignmentStyle.Center
                        st.FontVerticalAlignment = VerticalAlignmentStyle.Middle
                        o.HorizontalAlignment = True
                        o.VerticalAlignment = True
                    elif stype == SectionType.Header:
                        st.FontHorizontalAlignment = HorizontalAlignmentStyle.Left
                        o.HorizontalAlignment = True
                    elif stype == SectionType.Footer and is_param:
                        st.FontHorizontalAlignment = HorizontalAlignmentStyle.Center
                        o.HorizontalAlignment = True
                    st.SetCellStyleOverrideOptions(o)
                    sd.SetCellStyle(r, c, st)
                    if is_param and id_value(pid) in factors:
                        _two_decimals(sd, r, c)
                except Exception:
                    pass
            try:
                h = style["title_row_mm"] if title else (style["titles_mm"] if titles else style["row_mm"])
                sd.SetRowHeight(r, h * MM)
            except Exception:
                pass
        if stype == SectionType.Summary and body_w:            # summary as wide as the schedule
            try:
                cols = range(sd.FirstColumnNumber, sd.LastColumnNumber + 1)
                cur = sum(sd.GetColumnWidth(c) for c in cols)
                if cur:
                    for c in cols:
                        sd.SetColumnWidth(c, sd.GetColumnWidth(c) * body_w / cur)
            except Exception:
                pass
    _frame(hsec, under_first=True, divider=layout.get("header_divider") if layout else None,
           last_row=(band_row - 1) if band else None)
    if band:
        _band_borders(hsec, band_row, td.GetSectionData(SectionType.Body), group_cols)
    fsec = td.GetSectionData(SectionType.Footer)
    _frame(fsec, notes_from=_first_note_row(fsec))
    if layout and layout.get("grid"):
        _excel_look(td, layout)
    tpl.SetTableData(td)


MEDIUM_STYLE = -2000043     # <Medium Lines> (L.BORDER_STYLE -2000042 is <Thin Lines>)


def _cells(row):
    """[(first column index, span, opts)] of one header / footer row spec."""
    out, c = [], 0
    for cell in row:
        o = cell[-1] if isinstance(cell[-1], dict) else {}
        span = o.get("span", 1)
        out.append((c, span, o))
        c += span
    return out


def _paint(sd, r, c0, span, sides=None, align=None, fill=None):
    """Borders {side: ElementId}, alignment and background on a (merged) cell: written to the
    anchor and to every cell it covers, so the region draws the same whichever Revit reads."""
    from Autodesk.Revit.DB import Color, HorizontalAlignmentStyle
    for c in range(c0, c0 + span):
        try:
            st = sd.GetTableCellStyle(r, c)
            o = st.GetCellStyleOverrideOptions()
            for side, ls in (sides or {}).items():
                if side == "top" or (side == "left" and c == c0) or (side == "right" and c == c0 + span - 1) \
                        or side == "bottom":
                    setattr(st, "Border%sLineStyle" % side.capitalize(), ls)
                    setattr(o, "Border%sLineStyle" % side.capitalize(), True)
            if align is not None and c == c0:
                st.FontHorizontalAlignment = getattr(HorizontalAlignmentStyle, align)
                o.HorizontalAlignment = True
            if fill is not None:
                st.BackgroundColor = Color(fill[0], fill[1], fill[2])
                o.BackgroundColor = True
            st.SetCellStyleOverrideOptions(o)
            sd.SetCellStyle(r, c, st)
        except Exception:
            pass


def _excel_look(td, layout):
    """Excel SMDB sheet look: grey header and footer, thin grid round every label / value,
    medium outline round the title, the header block, the column titles, the body and the
    footer, a medium line under the totals row and before column `footer_divider`."""
    from Autodesk.Revit.DB import SectionType, ElementId
    thin, med = make_id(L.BORDER_STYLE), make_id(MEDIUM_STYLE)
    fill = layout.get("fill")
    h = td.GetSectionData(SectionType.Header)
    b = td.GetSectionData(SectionType.Body)
    f = td.GetSectionData(SectionType.Footer)
    ncol = len(layout["widths"])

    def block(sd, rows, title_rule=False, divider=None, first=0):
        last = len(rows) - 1
        for i, row in enumerate(rows):
            r = sd.FirstRowNumber + first + i
            for col, span, o in _cells(row):
                sides = {"top": thin, "bottom": thin, "left": thin, "right": thin}
                if i == 0:
                    sides["top"] = med
                if i == last or (title_rule and i == 0):
                    sides["bottom"] = med
                if col == 0:
                    sides["left"] = med
                if col + span == ncol:
                    sides["right"] = med
                if divider is not None and i > 0 and col == divider:
                    sides["left"] = med
                align = "Center" if o.get("center") else ("Right" if o.get("right") else "Left")
                _paint(sd, r, sd.FirstColumnNumber + col, span, sides, align,
                       None if o.get("nofill") else fill)
            if divider is not None and i > 0:           # right edge of the cell before the divider
                for col, span, o in _cells(row):
                    if col + span == divider:
                        _paint(sd, r, sd.FirstColumnNumber + col, span, {"right": med})

    # header without the band row; the band row closes the header with a medium top
    block(h, layout["header"][:-1] if layout.get("band") else layout["header"], title_rule=True)
    if layout.get("band"):
        br = h.LastRowNumber
        for c in range(h.FirstColumnNumber, h.LastColumnNumber + 1):
            sides = {"top": med}
            if c == h.FirstColumnNumber:
                sides["left"] = med
            if c == h.LastColumnNumber:
                sides["right"] = med
            _paint(h, br, c, 1, sides)
    # body: titles row closed by a medium line, medium left / right edge on every row
    tr = b.FirstRowNumber
    for c in range(b.FirstColumnNumber, b.LastColumnNumber + 1):
        _paint(b, tr, c, 1, {"bottom": med})
    for r in range(b.FirstRowNumber, b.LastRowNumber + 1):
        _paint(b, r, b.FirstColumnNumber, 1, {"left": med})
        _paint(b, r, b.LastColumnNumber, 1, {"right": med})
    main = layout.get("footer_main") or len(layout["footer"])
    block(f, layout["footer"][:main], title_rule=True, divider=layout.get("footer_divider"))
    if main < len(layout["footer"]):               # MDB: TAQA breakdown as its own block
        block(f, layout["footer"][main:], title_rule=True, first=main)


def _set_border(sd, r, c, top=False, bottom=False, left=False, right=False):
    from Autodesk.Revit.DB import ElementId
    try:
        st = sd.GetTableCellStyle(r, c)
        o = st.GetCellStyleOverrideOptions()
        ls = make_id(L.BORDER_STYLE)
        if top:
            st.BorderTopLineStyle = ls; o.BorderTopLineStyle = True
        if bottom:
            st.BorderBottomLineStyle = ls; o.BorderBottomLineStyle = True
        if left:
            st.BorderLeftLineStyle = ls; o.BorderLeftLineStyle = True
        if right:
            st.BorderRightLineStyle = ls; o.BorderRightLineStyle = True
        st.SetCellStyleOverrideOptions(o)
        sd.SetCellStyle(r, c, st)
    except Exception:
        pass


def _first_note_row(sd):
    for r in range(sd.FirstRowNumber, sd.LastRowNumber + 1):
        try:
            if sd.GetCellText(r, sd.FirstColumnNumber).startswith("Note"):
                return r
        except Exception:
            pass
    return None


def _group_cols(band_spec):
    """Column indexes covered by a non-empty group heading in the band row spec."""
    cols, c = set(), 0
    for cell in band_spec:
        o = cell[-1] if isinstance(cell[-1], dict) else {}
        span = o.get("span", 1)
        if cell[0] == "t" and cell[1]:
            cols.update(range(c, c + span))
        c += span
    return cols


def _band_borders(h, r, body, group_cols):
    """Group headings boxed; empty band cells open at the bottom so they read as the top half of
    the column title below them (Excel merges those title cells over two rows)."""
    from Autodesk.Revit.DB import ElementId
    c0 = h.FirstColumnNumber
    for c in range(c0, h.LastColumnNumber + 1):
        grouped = (c - c0) in group_cols
        _set_border(h, r, c, top=True, bottom=grouped, left=True, right=True)
        if not grouped:                       # remove the title cell's top line under an empty band cell
            try:
                tr = body.FirstRowNumber
                st = body.GetTableCellStyle(tr, c)
                o = st.GetCellStyleOverrideOptions()
                st.BorderTopLineStyle = ElementId.InvalidElementId
                o.BorderTopLineStyle = True
                st.SetCellStyleOverrideOptions(o)
                body.SetCellStyle(tr, c, st)
            except Exception:
                pass


def _frame(sd, under_first=False, divider=None, notes_from=None, last_row=None):
    """Thin outline round a header / footer section, a line under the title row, an optional
    vertical divider before column `divider`, and a line above the notes."""
    if sd is None:
        return
    r0 = sd.FirstRowNumber
    r1 = sd.LastRowNumber if last_row is None else last_row
    c0, c1 = sd.FirstColumnNumber, sd.LastColumnNumber
    for r in range(r0, r1 + 1):
        for c in range(c0, c1 + 1):
            top = r == r0 or (notes_from is not None and r == notes_from)
            bottom = r == r1 or (under_first and r == r0)
            left = c == c0 or (divider is not None and r > r0 and c == c0 + divider)
            right = c == c1
            if top or bottom or left or right:
                _set_border(sd, r, c, top, bottom, left, right)


def footprint_mm(tpl):
    """(width, height) of the template's sections in mm."""
    from Autodesk.Revit.DB import SectionType
    td = tpl.GetTableData()
    w = h = 0.0
    for stype in (SectionType.Header, SectionType.Body, SectionType.Summary, SectionType.Footer):
        sd = td.GetSectionData(stype)
        if sd is None:
            continue
        try:
            if td.IsSummarySectionHidden and stype == SectionType.Summary:
                continue
        except Exception:
            pass
        h += sum(sd.GetRowHeight(r) for r in range(sd.FirstRowNumber, sd.LastRowNumber + 1)) * 304.8
        w = max(w, sum(sd.GetColumnWidth(c) for c in range(sd.FirstColumnNumber, sd.LastColumnNumber + 1)) * 304.8)
    return round(w, 1), round(h, 1)


def build_all(doc, keys=("IMP_FDB", "IMP_SMDB", "IMP_MDB")):
    """Build (or replace) the IMP templates. Call inside a Transaction. Returns {key: template}, log.
    Views of the replaced templates are re-created by ls_setup.views() (sheet placement kept)."""
    bad = _span_check()
    if bad:
        raise ValueError("layout error: " + "; ".join(bad))
    out, log = {}, []
    for k in keys:
        lay = LAYOUTS[k]
        tpl, lg = L.build(doc, lay)
        if lay.get("style"):
            finish(tpl, lay["style"], doc, lay)
        out[k] = tpl
        log += lg
        log.append("%s: %.0f x %.0f mm (A3 sheet 420 x 297)" % ((lay["name"],) + footprint_mm(tpl)))
    return out, log
