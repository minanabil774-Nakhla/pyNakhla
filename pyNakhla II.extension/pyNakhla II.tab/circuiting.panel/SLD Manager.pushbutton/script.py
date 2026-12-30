# -*- coding: utf-8 -*-
"""SLD Manager - see how the panels are connected and reconnect them by dragging.

Modeless: the window stays open beside Revit; every Revit call runs through an
ExternalEvent. pyRevit / IronPython 2.7 (persistent engine), Revit 2023+.
"""

__title__ = "SLD\nManager"
__author__ = "Mina Nabil Nakhla"
__doc__ = """Version: 1.4
Date: 29.12.2026

Single line diagram of the electrical panels in the model.
Shows what feeds what, with loads, ratings, cables and free ways,
and lets you reconnect panels.

Workflow:
1. Click the tool: sources are at the top, final panels at the bottom,
   panels without a source in the NOT CONNECTED group.
2. Drag a panel onto its new source (green = suitable, faded = not),
   or pick the source in the list on the right.
   Several at once: drag a box on empty space (left to right: panels
   inside, right to left: also touched) or Ctrl+click, then drag one of
   them or use Disconnect. Wheel button: move the diagram.
3. Check the dashed lines and the list of changes, then Apply.
   One Ctrl+Z undoes the whole Apply.
4. Remove panels you do not want in the SLD: Delete key, right-click or
   the Remove button. The panels below go with them and the model is not
   changed. Restore brings them back.
5. Style (optional): standard tree, classic busbar, left to right,
   riser by level or compact. It applies here and in the drawing.
6. Draw in Revit: makes or updates a drafting view with your symbols.

7. PDF: exports what the window shows, the drafting view, or a sheet
   with title block, on A4 to A0 or at actual size.

Panels in linked models are shown read-only.

Shift-Click: settings (one PDF page per main source) and the self-test.

Author: Mina Nabil Nakhla"""

__persistentengine__ = True

# IMPORTS
import os
import re
import traceback

from Autodesk.Revit.DB import ElementId, Reference, RevitLinkInstance
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.UI import ExternalEvent, ExternalEventRequest, IExternalEventHandler
from System import AppDomain, EventHandler
from System.Collections.Generic import List
from Autodesk.Revit.UI.Events import SelectionChangedEventArgs
from pyrevit import forms, script

import sld_core
import sld_draw
import sld_pdf
import sld_plan
import sld_window

# VARIABLES
TITLE = sld_core.TITLE
SLOT = "pyNakhla.SldManager.window"


# FUNCTIONS
def message_of(error):
    return u"{}".format(getattr(error, "Message", None) or error).strip()


class Scheduler(IExternalEventHandler):
    """Runs one job at a time in Revit's API context."""
    def __init__(self):
        self.event = None
        self.window = None
        self.pending = None

    def run(self, name, job, quiet=False):
        if self.pending is not None or self.window.working:
            if not quiet:
                self.window.say(u"Still working on the previous action.", "warn")
            return
        self.pending = (name, job)
        if self.event.Raise() != ExternalEventRequest.Accepted:
            self.pending = None
            if not quiet:
                self.window.say(u"Revit is busy. Finish the current command (Esc) and try again.", "warn")
            return
        if not quiet:
            self.window.set_working(True)
            self.window.say(u"{}...".format(name))

    def Execute(self, uiapp):
        if self.pending is None:
            return
        name, job = self.pending
        self.pending = None
        try:
            job(uiapp)
        except OperationCanceledException:
            self.window.say(u"Cancelled.")
        except Exception as error:
            traceback.print_exc()
            self.window.say(u"{} failed: {}".format(name, message_of(error)), "bad")
        finally:
            try:
                self.window.set_working(False)
            except Exception:
                traceback.print_exc()   # the window was closed meanwhile

    def GetName(self):
        return TITLE


class Actions(object):
    """What the window can ask of Revit."""
    def __init__(self, uiapp, doc, settings):
        self.uiapp = uiapp
        self.doc = doc
        self.settings = settings
        self.model = sld_core.core.model_key(doc)
        self.scheduler = Scheduler()
        self.scheduler.event = ExternalEvent.Create(self.scheduler)
        self.window = None
        self.own_selection = False
        self.handler = EventHandler[SelectionChangedEventArgs](self.on_selection)

    def attach(self, window):
        self.window = self.scheduler.window = window
        self.uiapp.SelectionChanged += self.handler
        window.Closed += self.on_closed

    def active(self, uiapp):
        """UIDocument of the model in the window, or None with a message."""
        uidoc = uiapp.ActiveUIDocument
        if uidoc is not None and self.doc.IsValidObject and uidoc.Document.Equals(self.doc):
            return uidoc
        self.window.say(u"This diagram belongs to another model. Switch back to it, or Refresh to read "
                        u"the active one.", "warn")
        return None

    # -- read ----------------------------------------------------------------

    def refresh(self):
        self.scheduler.run(u"Reading the panels", self._refresh)

    def _refresh(self, uiapp):
        uidoc = uiapp.ActiveUIDocument
        problem = check_document(uidoc)
        if problem:
            self.window.say(problem, "warn")
            return
        same = self.doc.IsValidObject and uidoc.Document.Equals(self.doc)
        diagram = sld_core.read(uidoc.Document, self.settings["links"])
        dropped = diagram.take_pending(self.window.diagram) if same else len(self.window.diagram.pending)
        self.doc = uidoc.Document
        removed = problem = None
        if not same:
            self.model = sld_core.core.model_key(self.doc)
            removed, problem = sld_core.load_removed(self.model)
        self.window.load(diagram, first=not same, removed=removed)
        if problem:
            self.window.say(problem, "warn")
        elif dropped:
            self.window.say(u"Refreshed. {} change(s) no longer apply and were dropped.".format(dropped), "warn")

    def remember(self, removed):
        """Save the panels removed from the SLD. None, or why it failed."""
        return sld_core.save_removed(self.model, removed)

    # -- selection --------------------------------------------------------------

    def select(self, node, show=False):
        self.scheduler.run(u"Selecting", lambda uiapp: self._select(uiapp, node, show), quiet=not show)

    def _select(self, uiapp, node, show):
        uidoc = self.active(uiapp)
        if uidoc is None:
            return
        self.own_selection = True
        try:
            if node.link:
                link = self.doc.GetElement(sld_core.to_id(int(node.key.split(u":")[1])))
                linked = link.GetLinkDocument() if isinstance(link, RevitLinkInstance) else None
                board = linked.GetElement(sld_core.to_id(node.eid)) if linked is not None else None
                if board is None:
                    self.window.say(u"{} is no longer in the link: use Refresh.".format(node.name), "warn")
                    return
                references = List[Reference]()
                references.Add(Reference(board).CreateLinkReference(link))
                uidoc.Selection.SetReferences(references)
                return
            key = sld_core.to_id(node.eid)
            if self.doc.GetElement(key) is None:
                self.window.say(u"{} was deleted: use Refresh.".format(node.name), "warn")
                return
            ids = List[ElementId]()
            ids.Add(key)
            uidoc.Selection.SetElementIds(ids)
            if show:
                uidoc.ShowElements(ids)
                self.window.say(u"{} selected in Revit.".format(node.name))
        finally:
            self.own_selection = False
            if not show:                        # keep the keyboard here: Delete in Revit deletes the panel
                self.window.Activate()

    def on_selection(self, sender, args):
        """Revit's selection changed: highlight that panel. Runs inside Revit, so it must not raise."""
        try:
            if self.own_selection or self.window is None or self.window.working:
                return
            if not self.doc.IsValidObject or not args.GetDocument().Equals(self.doc):
                return
            ids = list(args.GetSelectedElements())
            if len(ids) == 1:
                self.window.pick_from_revit(u"H:{}".format(sld_core.core.id_value(ids[0])))
        except Exception:
            traceback.print_exc()

    # -- write --------------------------------------------------------------------

    def apply(self):
        steps, moves = self.window.diagram.steps(), self.window.diagram.moves()
        self.scheduler.run(u"Applying {} change(s)".format(len(moves)),
                           lambda uiapp: self._apply(uiapp, steps, moves))

    def _apply(self, uiapp, steps, moves):
        if self.active(uiapp) is None:
            return
        if self.doc.IsReadOnly or self.doc.IsModifiable:
            self.window.say(u"The model cannot be changed right now.", "warn")
            return
        results = sld_core.Reconnector(self.doc, steps).run()
        diagram = sld_core.read(self.doc, self.settings["links"])
        unmet = diagram.unmet(moves)            # what Revit really has now
        self.window.load(diagram)
        report(results, unmet)
        done = len(moves) - len(unmet)
        text = u"{} change(s) made".format(done)
        if unmet:
            text += u", {} not made: see the report".format(len(unmet))
        self.window.say(text + u". One Ctrl+Z undoes them; use Refresh after it." if done else text,
                        "warn" if unmet else "ok")
        forms.toast(text, title=TITLE, appid="pyNakhla")

    # -- drafting view ----------------------------------------------------------------

    def draw(self, only, collapsed):
        self.scheduler.run(u"Drawing the SLD", lambda uiapp: self._draw(uiapp, only, collapsed))

    def _draw(self, uiapp, only, collapsed):
        uidoc = self.active(uiapp)
        if uidoc is None:
            return
        old = sld_draw.find_view(self.doc)
        dialog = sld_window.DrawWindow(
            self.settings, sld_draw.ROLES, sorted(sld_draw.symbols(self.doc)),
            sorted(sld_draw.text_types(self.doc)), sld_draw.default_text(self.doc),
            sld_core.core.name_of(old) if old is not None else None)
        dialog.Owner = self.window
        dialog.ShowDialog()
        if not dialog.accepted:
            self.window.say(u"Nothing was drawn.")
            return
        diagram = sld_core.read(self.doc, self.settings["links"])   # the model may have changed
        view, count, notes = sld_draw.draw(self.doc, diagram, self.settings, only, collapsed)
        notes = [note for note in (self.save(),) if note] + notes
        uidoc.ActiveView = view
        self.window.load(diagram)
        self.window.say(u". ".join([u"{} panel(s) drawn in '{}'".format(
            count, sld_core.core.name_of(view))] + notes), "warn" if notes else "ok")

    # -- PDF ----------------------------------------------------------------------------

    def pdf(self, only, collapsed):
        self.scheduler.run(u"Exporting the PDF", lambda uiapp: self._pdf(uiapp, only, collapsed))

    def _pdf(self, uiapp, only, collapsed):
        if self.active(uiapp) is None:
            return
        if self.doc.IsReadOnly or self.doc.IsModifiable:
            self.window.say(u"Revit cannot export this model right now.", "warn")
            return
        self.settings["pdf_per_source"] = sld_core.load_settings()[0]["pdf_per_source"]
        sheet = sld_pdf.find_sheet(self.doc)[0]
        dialog = sld_window.PdfWindow(
            self.settings, sld_pdf.CONTENTS, sld_pdf.PAPERS, sld_pdf.ORIENTATIONS,
            [sld_pdf.NO_TITLE_BLOCK] + sorted(sld_pdf.title_blocks(self.doc)),
            sheet.SheetNumber if sheet is not None else None, sld_draw.find_view(self.doc) is not None)
        dialog.Owner = self.window
        dialog.ShowDialog()
        folder = self.settings["pdf_folder"]
        path = forms.save_file(
            files_filter="PDF (*.pdf)|*.pdf", title="Export the SLD to PDF",
            init_dir=folder if os.path.isdir(folder) else "",
            default_name=re.sub(u'[<>:"/\\\\|?*]', u"_", self.doc.Title) + u" - SLD.pdf") if dialog.accepted else None
        if not path:
            self.window.say(u"No PDF was made.")
            return
        if not path.lower().endswith(u".pdf"):
            path += u".pdf"
        self.settings["pdf_folder"] = os.path.dirname(path)
        problem = self.save()
        diagram = sld_core.read(self.doc, self.settings["links"])       # the model may have changed
        count, notes = sld_pdf.export(self.doc, diagram, self.settings, path, only, collapsed)
        notes = ([problem] if problem else []) + notes
        self.window.load(diagram)
        self.window.say(u". ".join([u"{} page(s) saved in {}".format(count, path)] + notes),
                        "warn" if notes else "ok")
        forms.toast(u"PDF saved: {}".format(os.path.basename(path)), title=TITLE, appid="pyNakhla")
        if self.settings["pdf_open"]:
            try:
                os.startfile(path)
            except Exception:
                traceback.print_exc()
                self.window.say(u"PDF saved in {}, but Windows has no program to open it.".format(path), "warn")

    def save(self):
        """Save the settings. The PDF pages belong to the Shift-Click window: keep what it saved."""
        self.settings["pdf_per_source"] = sld_core.load_settings()[0]["pdf_per_source"]
        return sld_core.save_settings(self.settings)

    # -- end -----------------------------------------------------------------------------

    def on_closed(self, sender, args):
        problem = self.save()
        if problem:
            print(problem)
        AppDomain.CurrentDomain.SetData(SLOT, None)
        self.window = None

        def detach(uiapp):                      # Revit only allows this in its API context
            uiapp.SelectionChanged -= self.handler
        self.scheduler.pending = ("Closing", detach)
        self.scheduler.event.Raise()


def report(results, unmet):
    """Failures and Revit's remarks. Nothing is printed when everything simply worked."""
    rows = []
    for result in results:
        names = u", ".join(move.node.name for move in result.op.moves)
        remarks = u"; ".join(sorted(set(result.warnings)))
        if not result.ok or remarks or u"not copied" in result.message:
            text = result.message + (u" - Revit: " + remarks if remarks else u"")
            rows.append([u"Done" if result.ok else u"NOT CHANGED", names, text])
    if not rows and not unmet:
        return
    output = script.get_output()
    output.set_title(TITLE)
    output.print_md("## SLD Manager: changes that need a look")
    if rows:
        output.print_table(rows, columns=["Result", "Panels", "Details"])
    if unmet:
        output.print_md(u"Still on the old source: **{}**".format(
            u", ".join(move.node.name for move in unmet)))


def check_document(uidoc):
    """Why the tool cannot work on this document, or None."""
    if uidoc is None:
        return u"Open a project first."
    if uidoc.Document.IsFamilyDocument:
        return u"This tool works in projects, not in the family editor."
    return None


# MAIN
def main():
    uiapp = __revit__
    existing = AppDomain.CurrentDomain.GetData(SLOT)
    if existing is not None:
        try:
            existing.Activate()
            return
        except Exception:
            AppDomain.CurrentDomain.SetData(SLOT, None)     # left over from before a pyRevit reload
    problem = check_document(uiapp.ActiveUIDocument)
    if problem:
        forms.alert(problem, title=TITLE)
        return
    doc = uiapp.ActiveUIDocument.Document
    settings, problem = sld_core.load_settings()
    diagram = sld_core.read(doc, settings["links"])
    if not diagram.nodes:
        forms.alert("No electrical panels were found in this model or its links.", title=TITLE)
        return
    actions = Actions(uiapp, doc, settings)
    removed, trouble = sld_core.load_removed(actions.model)
    info = u". ".join(text for text in (problem, trouble) if text)
    window = sld_window.SldWindow(diagram, settings, actions, info, removed)
    from System.Windows.Interop import WindowInteropHelper
    WindowInteropHelper(window).Owner = uiapp.MainWindowHandle
    actions.attach(window)
    AppDomain.CurrentDomain.SetData(SLOT, window)
    window.Show()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        detail = traceback.format_exc()
        print(detail)
        forms.alert("SLD Manager could not open. Nothing was changed.", title=TITLE,
                    expanded=detail[-3000:], warn_icon=True)
