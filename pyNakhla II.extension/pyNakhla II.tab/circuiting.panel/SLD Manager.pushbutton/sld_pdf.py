# -*- coding: utf-8 -*-
"""SLD Manager - exports the SLD to PDF with Revit's own PDF export (Revit 2022+). No UI."""

import os

from Autodesk.Revit.DB import (
    BuiltInCategory, ElementId, ExportPaperFormat, FilteredElementCollector, PageOrientationType,
    PaperPlacementType, PDFExportOptions, TransactionGroup, Viewport, ViewSheet, XYZ, ZoomType,
)
from System.Collections.Generic import List

import power_core as core
import sld_draw
import sld_plan as sp
from sld_draw import DrawError

WINDOW, VIEW, SHEET = u"window", u"view", u"sheet"
CONTENTS = [(WINDOW, u"SLD shown in the window"), (VIEW, u"SLD drafting view, as it is in Revit"),
            (SHEET, u"On a sheet with title block")]
ACTUAL = u"actual"
PAPERS = [(u"ISO_A{}".format(n), u"A{}, fit to page".format(n)) for n in (4, 3, 2, 1, 0)] + [
    (ACTUAL, u"Actual size (page as large as the SLD)")]
ORIENTATIONS = [(u"Auto", u"Automatic"), (u"Landscape", u"Landscape"), (u"Portrait", u"Portrait")]
NO_TITLE_BLOCK = u"(no title block)"
SHORT_SIDE = {u"ISO_A4": 210.0, u"ISO_A3": 297.0, u"ISO_A2": 420.0, u"ISO_A1": 594.0, u"ISO_A0": 841.0}
MM = 304.8
LONGEST = 5080.0                    # mm: larger PDF pages do not open correctly in most viewers
SMALL = 0.6                         # below this scale the texts are worth a remark


def title_blocks(doc):
    """{"Family : Type": title block type}"""
    kinds = (FilteredElementCollector(doc).OfCategory(BuiltInCategory.OST_TitleBlocks)
             .WhereElementIsElementType())
    return dict((u"{} : {}".format(core.name_of(kind.Family), core.name_of(kind)), kind) for kind in kinds)


def find_sheet(doc):
    """(sheet, viewport) that holds the SLD drafting view, or (None, None)."""
    view = sld_draw.find_view(doc)
    if view is not None:
        for port in FilteredElementCollector(doc).OfClass(Viewport):
            if port.ViewId == view.Id:
                return doc.GetElement(port.SheetId), port
    return None, None


def _size(outline):
    """(width, height) in mm of a view or sheet on paper."""
    return (outline.Max.U - outline.Min.U) * MM, (outline.Max.V - outline.Min.V) * MM


def _size_notes(views, settings):
    """Remarks on pages that will be hard to read or to open."""
    sizes = [_size(view.Outline) for view in views]
    if settings["pdf_paper"] == ACTUAL:
        longest = max(max(size) for size in sizes)
        if longest > LONGEST:
            return [u"The page is {:.1f} m long, more than PDF viewers show: choose a paper size, or one page "
                    u"per main source (Shift-Click the tool)".format(longest / 1000.0)]
        return []
    short = SHORT_SIDE[settings["pdf_paper"]]
    scales = []
    for width, height in sizes:
        across, up = max(short, short * 2 ** 0.5), short
        if settings["pdf_orientation"] == u"Portrait" or (
                settings["pdf_orientation"] == u"Auto" and height > width):
            across, up = up, across
        scales.append(min(across / max(width, 1.0), up / max(height, 1.0)))
    if min(scales) < SMALL:
        return [u"Texts are printed at {:.0f}% of their size. Larger: bigger paper, Actual size, the Compact "
                u"style or one page per main source (Shift-Click the tool)".format(min(scales) * 100)]
    return []


def check_file(path):
    """Raise when an existing PDF cannot be replaced, before anything is drawn."""
    if os.path.isfile(path):
        try:
            with open(path, "r+b"):
                pass
        except (IOError, OSError):
            raise DrawError(u"{} is open in another program or read-only. Close it, or choose another "
                            u"name".format(os.path.basename(path)))


def _save(doc, items, path, settings):
    """Write views or sheets to one PDF, a page each."""
    options = PDFExportOptions()
    folder, name = os.path.split(path)
    options.FileName = os.path.splitext(name)[0]
    options.Combine = True
    options.PaperPlacement = PaperPlacementType.Center
    options.HideCropBoundaries = options.HideScopeBoxes = options.HideReferencePlane = True
    if settings["pdf_paper"] == ACTUAL:
        options.PaperFormat = ExportPaperFormat.Default
        options.ZoomType = ZoomType.Zoom
        options.ZoomPercentage = 100
    else:
        options.PaperFormat = getattr(ExportPaperFormat, settings["pdf_paper"])
        options.ZoomType = ZoomType.FitToPage
        options.PaperOrientation = getattr(PageOrientationType, settings["pdf_orientation"])
    ids = List[ElementId]()
    for item in items:
        ids.Add(item.Id)
    before = os.path.getmtime(path) if os.path.isfile(path) else None
    done = doc.Export(folder, ids, options)
    if not done or not os.path.isfile(path) or os.path.getmtime(path) == before:
        raise DrawError(u"Revit did not write the PDF")


def _place(doc, view, settings):
    """(sheet, notes): the sheet of the SLD view, made when there is none."""
    sheet, port = find_sheet(doc)
    notes = []
    if sheet is None:
        name = settings["pdf_title_block"]
        kind = title_blocks(doc).get(name)
        if kind is None and name not in (u"", NO_TITLE_BLOCK):
            raise DrawError(u"Title block '{}' is not loaded".format(name))

        def job():
            if kind is not None and not kind.IsActive:
                kind.Activate()
                doc.Regenerate()
            new = ViewSheet.Create(doc, kind.Id if kind is not None else ElementId.InvalidElementId)
            taken = set(item.SheetNumber for item in FilteredElementCollector(doc).OfClass(ViewSheet)
                        if item.Id != new.Id)
            number = 1
            while u"SLD-{:02d}".format(number) in taken:
                number += 1
            new.SheetNumber = u"SLD-{:02d}".format(number)
            new.Name = u"SINGLE LINE DIAGRAM"
            doc.Regenerate()
            middle = XYZ.Zero
            if kind is not None:
                area = new.Outline
                middle = XYZ((area.Min.U + area.Max.U) / 2.0, (area.Min.V + area.Max.V) / 2.0, 0)
            if not Viewport.CanAddViewToSheet(doc, new.Id, view.Id):
                raise DrawError(u"Revit does not allow the SLD view on a sheet")
            return new, Viewport.Create(doc, new.Id, view.Id, middle)
        sheet, port = sld_draw.in_transaction(doc, "SLD Manager - sheet", job)
        notes.append(u"Sheet {} created".format(sheet.SheetNumber))
    else:
        notes.append(u"Sheet {} updated".format(sheet.SheetNumber))
    blocks = list(FilteredElementCollector(doc, sheet.Id).OfCategory(BuiltInCategory.OST_TitleBlocks)
                  .WhereElementIsNotElementType())
    if blocks:
        box, area = blocks[0].get_BoundingBox(sheet), port.GetBoxOutline()
        wide, high = (area.MaximumPoint.X - area.MinimumPoint.X) * MM, (area.MaximumPoint.Y - area.MinimumPoint.Y) * MM
        room = ((box.Max.X - box.Min.X) * MM, (box.Max.Y - box.Min.Y) * MM)
        if wide > room[0] or high > room[1]:
            notes.append(u"The SLD ({:.0f} x {:.0f} mm) does not fit the title block ({:.0f} x {:.0f} mm): use the "
                         u"Compact style, a smaller text type or fewer panels".format(wide, high, *room))
    return sheet, notes


def export(doc, diagram, settings, path, only=None, collapsed=()):
    """(number of pages, notes). Only the sheet option leaves something in the model."""
    check_file(path)
    content = settings["pdf_content"]
    if content == VIEW:
        view = sld_draw.find_view(doc)
        if view is None:
            raise DrawError(u"There is no SLD drafting view yet: use Draw in Revit first")
        _save(doc, [view], path, settings)
        return 1, _size_notes([view], settings)

    keep = False
    group = TransactionGroup(doc, "SLD Manager - PDF sheet")
    group.Start()
    try:
        if content == SHEET:
            view, _, notes = sld_draw.draw(doc, diagram, settings, only, collapsed)
            sheet, more = _place(doc, view, settings)
            _save(doc, [sheet], path, settings)
            keep = True
            return 1, notes + more
        pages = sp.by_source(diagram, only) if settings["pdf_per_source"] else [only]
        views, _, notes = sld_draw.draw_pages(doc, diagram, settings, pages, collapsed)
        _save(doc, views, path, settings)
        return len(views), notes + _size_notes(views, settings)
    finally:
        if group.HasStarted() and not group.HasEnded():
            if keep:
                group.Assimilate()
            else:
                group.RollBack()
        group.Dispose()
