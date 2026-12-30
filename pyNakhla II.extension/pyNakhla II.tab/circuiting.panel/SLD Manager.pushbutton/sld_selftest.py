# -*- coding: utf-8 -*-
"""SLD Manager self-test, started from the Shift-Click settings. It really reconnects a panel,
draws and exports the SLD, then rolls everything back and checks that the model is as it was."""

import os
import shutil
import tempfile
import traceback

from Autodesk.Revit.DB import TransactionGroup
from pyrevit import forms, script

import sld_core
import sld_draw
import sld_pdf
import sld_plan as sp

TITLE = "SLD Manager self-test"
PASS, FAIL, SKIP = u"Pass", u"FAIL", u"Not tested"


def connections(diagram):
    return dict(((key, feed.slot), (feed.parent, feed.circuit_id, feed.rating, feed.cable))
                for key in diagram.order for feed in diagram.nodes[key].feeds)


def find_change(diagram, wanted):
    """First (panel, slot, new source) without remarks whose feed is as wanted."""
    feeds = diagram.feeds_map()
    for key in diagram.order:
        for feed in diagram.nodes[key].feeds:
            if not wanted(feed):
                continue
            for target in diagram.order:
                if target != feed.parent and diagram.check(key, feed.slot, target, feeds) == (sp.OK, u""):
                    return key, feed.slot, target
    return None


def change(doc, diagram, key, slot, target):
    """Apply one change the way the window does. (made?, message, new diagram)"""
    diagram.set(key, slot, target)
    moves, steps = diagram.moves(), diagram.steps()
    results = sld_core.Reconnector(doc, steps).run()
    new = sld_core.read(doc, False)
    return not new.unmet(moves), u"; ".join(result.message for result in results), new


def forced(doc, diagram, key, slot, target):
    """Send a change past the window's checks: the writer itself must refuse it."""
    node = diagram.nodes[key]
    result = sld_core.Reconnector(doc, [sp.Step([sp.Move(node, node.feed(slot), target)])]).run()[0]
    same = connections(sld_core.read(doc, False)) == connections(diagram)
    return (FAIL if result.ok or not same else PASS), result.message


def test_move(doc):
    diagram = sld_core.read(doc, False)
    found = find_change(diagram, lambda feed: feed.alone and feed.parent)
    if found is None:
        return SKIP, u"No fed panel has another suitable source"
    key, slot, target = found
    old = diagram.nodes[key].feed(slot)
    made, text, new = change(doc, diagram, key, slot, target)
    now = new.nodes[key].feed(slot)
    kept = (now.circuit_id, now.rating, now.cable) == (old.circuit_id, old.rating, old.cable)
    return (PASS if made and kept else FAIL), text + (u"" if kept else u" - circuit data changed")


def test_disconnect_and_new(doc):
    diagram = sld_core.read(doc, False)
    found = find_change(diagram, lambda feed: feed.circuit_id is None and feed.connector is not None)
    if found is None:
        return SKIP, u"No unconnected panel has a suitable source"
    key, slot, target = found
    made, text, new = change(doc, diagram, key, slot, target)
    if not made:
        return FAIL, text
    off, more, _ = change(doc, new, key, slot, None)
    return (PASS if off else FAIL), u"{}; {}".format(text, more)


def test_second_feed(doc):
    diagram = sld_core.read(doc, False)
    found = find_change(diagram, lambda feed: feed.slot > 0 and feed.parent)
    if found is None:
        return SKIP, u"No panel with a connected second feed and another suitable source"
    key, slot, target = found
    first = diagram.nodes[key].feed(0).parent
    made, text, new = change(doc, diagram, key, slot, target)
    return (PASS if made and new.nodes[key].feed(0).parent == first else FAIL), text


def test_loop(doc):
    diagram = sld_core.read(doc, False)
    feeds = diagram.feeds_map()
    for key in diagram.order:
        if feeds.get(key) and diagram.nodes[key].feeds:
            return forced(doc, diagram, key, diagram.nodes[key].feeds[0].slot, feeds[key][0])
    return SKIP, u"No panel both has a power connector and feeds another panel"


def test_outdated(doc):
    diagram = sld_core.read(doc, False)
    found = find_change(diagram, lambda feed: feed.parent)
    if found is None:
        return SKIP, u"No fed panel has another suitable source"
    key, slot, target = found
    feed = diagram.nodes[key].feed(slot)
    real, feed.circuit_id = feed.circuit_id, -5
    node = diagram.nodes[key]
    result = sld_core.Reconnector(doc, [sp.Step([sp.Move(node, feed, target)])]).run()[0]
    feed.circuit_id = real
    return (FAIL if result.ok else PASS), result.message


def test_draw(doc):
    diagram = sld_core.read(doc, False)
    if not diagram.nodes:
        return SKIP, u"No panels in the host model"
    settings = sld_core.load_settings()[0]
    view, count, notes = sld_draw.draw(doc, diagram, settings)
    first = len(sld_draw._drawn(view))
    again, _, _ = sld_draw.draw(doc, diagram, settings)
    second = len(sld_draw._drawn(again))
    good = again.Id == view.Id and first == second and first > 0
    return (PASS if good else FAIL), u"; ".join(
        [u"{} panels, {} elements, then {} when drawn again".format(count, first, second)] + notes)


def test_remove(doc):
    diagram = sld_core.read(doc, False)
    feeds, before = diagram.feeds_map(), connections(diagram)
    for key in diagram.order:
        gone = sp.with_branch(diagram, [key])
        if feeds.get(key) and 1 < len(gone) < len(diagram.order):
            break
    else:
        return SKIP, u"No panel feeds other panels"
    only = sp.visible_for_level(diagram, None, gone)
    count = sld_draw.draw(doc, diagram, sld_core.load_settings()[0], only)[1]
    good = count == len(diagram.order) - len(gone) and connections(sld_core.read(doc, False)) == before
    return (PASS if good else FAIL), u"{} removed with {} below it: {} of {} panels drawn".format(
        diagram.label(key), len(gone) - 1, count, len(diagram.order))


def test_styles(doc):
    diagram = sld_core.read(doc, False)
    if not diagram.nodes:
        return SKIP, u"No panels in the host model"
    views, counts, texts = set(), set(), []
    for style, title in sp.STYLES:
        settings = dict(sld_core.load_settings()[0], style=style, colors=True)
        view, count, _ = sld_draw.draw(doc, diagram, settings)
        views.add(sld_core.core.id_value(view))
        counts.add(count)
        texts.append(u"{} {}".format(title, len(sld_draw._drawn(view))))
    good = len(views) == 1 and counts == set([len(diagram.order)])
    return (PASS if good else FAIL), u"Elements drawn in one view: " + u", ".join(texts)


def test_pdf(doc):
    diagram = sld_core.read(doc, False)
    if not diagram.nodes:
        return SKIP, u"No panels in the host model"
    folder, texts = tempfile.mkdtemp(), []
    try:
        blocks = sorted(sld_pdf.title_blocks(doc))
        for content, paper, single in ((sld_pdf.WINDOW, u"ISO_A3", True), (sld_pdf.WINDOW, sld_pdf.ACTUAL, False),
                                       (sld_pdf.SHEET, sld_pdf.ACTUAL, True), (sld_pdf.VIEW, u"ISO_A1", True)):
            settings = dict(sld_core.load_settings()[0], pdf_content=content, pdf_paper=paper, pdf_orientation=u"Auto",
                            pdf_per_source=not single, pdf_title_block=blocks[0] if blocks else u"")
            path = os.path.join(folder, u"{}{}.pdf".format(content, len(texts)))
            count, _ = sld_pdf.export(doc, diagram, settings, path)
            texts.append(u"{} {} page(s) {:.0f} KB".format(content, count, os.path.getsize(path) / 1024.0))
    finally:
        shutil.rmtree(folder, True)
    return PASS, u", ".join(texts)


TESTS = [(u"Move a panel, circuit data kept", test_move),
         (u"Connect an unfed panel, then disconnect it", test_disconnect_and_new),
         (u"Change only the second feed", test_second_feed),
         (u"Refuse a loop", test_loop),
         (u"Refuse an outdated diagram", test_outdated),
         (u"Draw twice in one drafting view", test_draw),
         (u"Remove a panel from the SLD only", test_remove),
         (u"Draw every style, in colour", test_styles),
         (u"Export PDFs", test_pdf)]


def main(uidoc):
    if uidoc is None or uidoc.Document.IsFamilyDocument or uidoc.Document.IsReadOnly:
        forms.alert("Open a project that can be edited first.", title=TITLE)
        return
    doc = uidoc.Document
    if not forms.alert("This reconnects panels and draws an SLD in '{}', then rolls everything back.\n\n"
                       "Use a detached copy, not a live project. Continue?".format(doc.Title),
                       title=TITLE, yes=True, no=True):
        return
    before = connections(sld_core.read(doc, False))
    rows = []
    for name, test in TESTS:
        group = TransactionGroup(doc, TITLE)
        group.Start()
        try:
            state, text = test(doc)
        except Exception as error:
            traceback.print_exc()
            state, text = FAIL, u"{}".format(getattr(error, "Message", None) or error)
        finally:
            if group.HasStarted() and not group.HasEnded():
                group.RollBack()
            group.Dispose()
        rows.append([state, name, text])
    same = connections(sld_core.read(doc, False)) == before
    rows.append([PASS if same else FAIL, u"Model unchanged after the test",
                 u"" if same else u"Close the model without saving"])
    output = script.get_output()
    output.set_title(TITLE)
    output.print_md(u"## {}: {} panel feeds in {}".format(TITLE, len(before), doc.Title))
    output.print_table(rows, columns=["Result", "Test", "Details"])
