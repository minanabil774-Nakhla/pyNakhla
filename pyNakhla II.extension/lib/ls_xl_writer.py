# -*- coding: utf-8 -*-
"""Write the load schedule workbook from a Revit snapshot (CPython 3 + openpyxl).

Excel is display only: every value comes from Revit (ls_calc.snapshot); no formulas.
One sheet per board, copied from the template sheet of its kind (MDB / BUSBAR / SMDB /
FDB-3PH), plus the VOLTAGE DROP sheet. Template sheets are removed at the end.
"""
import copy
import json
import re

import openpyxl
from openpyxl.utils import column_index_from_string as ci, get_column_letter as cl
from openpyxl.worksheet.cell_range import CellRange

BAD = re.compile(r"[\[\]\:\*\?\/\\]")


# ------------------------------------------------------------------ helpers
def num(v):
    """'16' -> 16.0 so unit-formatted cells (e.g. 'General" mm2"') show correctly."""
    if isinstance(v, str):
        s = v.strip()
        try:
            f = float(s)
            return int(f) if f == int(f) else f
        except ValueError:
            return v
    return v


def resolve(key, project, board, settings, cell_text=""):
    if key.startswith("prefix:"):
        return (cell_text or "") + str(resolve(key[7:], project, board, settings) or "")
    src, _, field = key.partition(".")
    d = {"project": project, "board": board or {}, "settings": settings}.get(src, {})
    return num(d.get(field))


def copy_style(src, dst):
    if src.has_style:
        dst.font = copy.copy(src.font)
        dst.border = copy.copy(src.border)
        dst.fill = copy.copy(src.fill)
        dst.number_format = src.number_format
        dst.alignment = copy.copy(src.alignment)
        dst.protection = copy.copy(src.protection)


def copy_sheet_setup(src, dst):
    dst.page_setup.orientation = src.page_setup.orientation
    dst.page_setup.paperSize = src.page_setup.paperSize
    dst.page_setup.fitToWidth = src.page_setup.fitToWidth
    dst.page_setup.fitToHeight = src.page_setup.fitToHeight
    dst.page_setup.scale = src.page_setup.scale
    dst.sheet_properties.pageSetUpPr = copy.copy(src.sheet_properties.pageSetUpPr)
    dst.page_margins = copy.copy(src.page_margins)
    dst.print_options = copy.copy(src.print_options)
    dst.oddHeader.left.text = src.oddHeader.left.text
    dst.oddHeader.center.text = src.oddHeader.center.text
    dst.oddHeader.right.text = src.oddHeader.right.text
    dst.oddFooter.left.text = src.oddFooter.left.text
    dst.oddFooter.center.text = src.oddFooter.center.text
    dst.oddFooter.right.text = src.oddFooter.right.text
    dst.sheet_view.showGridLines = src.sheet_view.showGridLines
    dst.sheet_view.zoomScale = src.sheet_view.zoomScale


def safe_title(wb, name):
    t = BAD.sub("-", name)[:31] or "Board"
    base, i = t, 2
    while t in wb.sheetnames:
        suffix = "(%d)" % i
        t = base[:31 - len(suffix)] + suffix
        i += 1
    return t


def grow(ws, at_row, extra, last_col, style_row):
    """Insert `extra` rows before `at_row`, moving cells, merges and heights below it."""
    if extra <= 0:
        return
    max_row = ws.max_row
    ws.move_range("A%d:%s%d" % (at_row, cl(last_col), max_row), rows=extra)
    moved = []
    for m in list(ws.merged_cells.ranges):
        if m.min_row >= at_row:
            moved.append(CellRange(min_col=m.min_col, min_row=m.min_row + extra,
                                   max_col=m.max_col, max_row=m.max_row + extra))
            ws.merged_cells.remove(m)
    for m in moved:
        ws.merge_cells(m.coord)
    for r in range(max_row, at_row - 1, -1):
        h = ws.row_dimensions[r].height
        ws.row_dimensions[r + extra].height = h
    for r in range(at_row, at_row + extra):
        ws.row_dimensions[r].height = ws.row_dimensions[style_row].height
        for c in range(1, last_col + 1):
            copy_style(ws.cell(style_row, c), ws.cell(r, c))


def unmerge_in(ws, first_row, last_row, cols):
    for m in list(ws.merged_cells.ranges):
        if m.min_row >= first_row and m.max_row <= last_row and m.min_col in cols:
            ws.unmerge_cells(m.coord)


def merge_runs(ws, col, first_row, values):
    """Vertical merged blocks of equal consecutive values (blank rows join the block above)."""
    filled, cur = [], None
    for v in values:
        cur = v if v else cur
        filled.append(cur)
    lead = next((v for v in filled if v), None)
    filled = [v or lead for v in filled]
    start = 0
    for i in range(1, len(filled) + 1):
        if i == len(filled) or filled[i] != filled[start]:
            top, bottom = first_row + start, first_row + i - 1
            if bottom > top:
                ws.merge_cells(start_row=top, start_column=col, end_row=bottom, end_column=col)
            ws.cell(top, col).value = filled[start]
            start = i


# ------------------------------------------------------------------ sheets
def fill_board(wb, tpl, spec, project, settings, board):
    ws = wb.copy_worksheet(tpl)
    ws.title = safe_title(wb, board["name"])
    copy_sheet_setup(tpl, ws)
    body = spec["body"]
    first, cap = body["first_row"], body["rows"]
    rows = board["rows"]
    last_col = max(ci(c) for c in body["cols"]) if not body.get("blocks") else max(
        max(ci(c) for c in body["cols"]), max(ci(c) for c in body["blocks"]))
    last_col = max(last_col, ws.max_column)
    extra = max(0, len(rows) - cap)
    grow(ws, first + cap, extra, last_col, body["style_row"])
    end = first + max(cap, len(rows)) - 1

    # header
    for addr, key in spec["header"].items():
        ws[addr].value = resolve(key, project, board, settings, ws[addr].value if key.startswith("prefix:") else "")
    # body (remember the template's block-cell look: rotated, centred, bold)
    blk_style = dict((ci(c), copy.copy(ws.cell(first, ci(c))._style)) for c in body.get("blocks", {}))
    unmerge_in(ws, first, end, set(blk_style))
    for i, row in enumerate(rows):
        r = first + i
        for col, field in body["cols"].items():
            v = row.get(field)
            if isinstance(v, float) and v == 0 and row.get("spare"):
                v = None
            ws["%s%d" % (col, r)].value = num(v) if field not in ("ckt", "load_name") else v
    blocks = body.get("blocks", {})
    for col, kind in blocks.items():
        c = ci(col)
        if kind == "incomer":
            ws.merge_cells(start_row=first, start_column=c, end_row=end, end_column=c)
            ws.cell(first, c).value = board.get("incomer", "")
        elif kind == "rcd":
            vals = [row.get("rcd", "") for row in rows] + [""] * (end - first + 1 - len(rows))
            merge_runs(ws, c, first, vals)
        for r in range(first, end + 1):                  # every block top gets the template look
            if ws.cell(r, c).value:
                ws.cell(r, c)._style = copy.copy(blk_style[c])
    # footer (row offsets from the first row after the body)
    f0 = end + 1
    for key, field in spec["footer"]["cells"].items():
        col, off = re.match(r"([A-Z]+)(\d+)", key).groups()
        ws["%s%d" % (col, f0 + int(off))].value = resolve(field, project, board, settings)
    for addr, field in spec.get("fixed", {}).items():
        ws[addr].value = resolve(field, project, board, settings)
    # print area follows the grown body
    if tpl.print_area:
        m = re.search(r"\$([A-Z]+)\$(\d+):\$([A-Z]+)\$(\d+)", tpl.print_area)
        if m:
            ws.print_area = "%s%s:%s%d" % (m.group(1), m.group(2), m.group(3), int(m.group(4)) + extra)
    return ws


def fill_voltage_drop(ws, spec, project, settings, vd_rows):
    body = spec["body"]
    first, cap = body["first_row"], body["rows"]
    extra = max(0, len(vd_rows) - cap)
    grow(ws, first + cap, extra, ci("AF"), body["style_row"])
    for addr, key in spec["header"].items():
        r = int(re.match(r"[A-Z]+(\d+)", addr).group(1))
        addr2 = addr if r < first else re.sub(r"\d+", str(r + extra), addr)
        ws[addr2].value = resolve(key, project, None, settings, ws[addr2].value if key.startswith("prefix:") else "")
    for i, row in enumerate(vd_rows):
        r = first + i
        d = dict(row)
        d["sn"] = i + 1
        d["from_l%d" % (min(row.get("depth", 0), 2) + 1)] = row.get("from")
        for k in ("vd_pct", "vd_cum_pct"):
            if d.get(k) is not None:
                d[k] = d[k] / 100.0                       # cells are formatted as %
        d["dv_cum"] = (d["vd_cum_pct"] or 0) * (d.get("voltage") or settings.get("v_ll", 400))
        d["full_length"] = (d.get("ecc_qty") or 1) * (d.get("length") or 0)
        for col, field in body["cols"].items():
            ws["%s%d" % (col, r)].value = num(d.get(field))


def write_workbook(template_path, map_path, data, out_path, kinds=None):
    """kinds: optional set of template kinds to export (Shift+Click template checkboxes)."""
    with open(map_path) as f:
        M = json.load(f)
    wb = openpyxl.load_workbook(template_path)
    templates = dict((k, wb[k]) for k in M["sheets"] if k in wb.sheetnames)
    for k, ws in templates.items():          # free the names MDB / BUSBAR / ... for real boards
        if k != "VOLTAGE DROP":
            ws.title = "__tpl_" + k[:24]
    project, settings = data["project"], data["settings"]
    made = []
    for b in data["boards"]:
        kind = b["kind"] if b["kind"] in templates else "FDB-3PH"
        if kinds and kind not in kinds:
            continue
        ws = fill_board(wb, templates[kind], M["sheets"][kind], project, settings, b)
        made.append(ws.title)
    vd = templates.get("VOLTAGE DROP")
    if vd is not None:
        fill_voltage_drop(vd, M["sheets"]["VOLTAGE DROP"], project, settings, data.get("vd_rows", []))
    for k, ws in templates.items():
        if k != "VOLTAGE DROP":
            wb.remove(ws)
    if vd is not None:                                   # keep VOLTAGE DROP last
        wb.move_sheet(vd, offset=len(wb.sheetnames) - 1 - wb.sheetnames.index(vd.title))
    wb.save(out_path)
    return made
