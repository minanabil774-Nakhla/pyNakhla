# -*- coding: utf-8 -*-
"""Load Schedule Manager window (IronPython + pyRevit forms, Revit 2024+).
Tabs: Boards, Run, Checks, Rebalance | Settings, Load source, RCD. Logic lives in ls_manager.
The bottom bar (Live update, Follow selection, Select in Revit, Open schedule, Export) is on every tab.
Window size, position and last tab are kept in <pyNakhla>/Data/ls_manager_window.json.

Modeless: Revit stays usable while the window is open. Every Revit read/write of the window
goes through one ExternalEvent (Revit runs it when idle, in a valid API context).
- Follow Revit selection: picking boards / circuits in Revit ticks their boards here.
- Select in Revit / Open schedule: the other way round.
- Live update: after you edit circuits, boards or loads in Revit, Calculate (and Checks, if
  shown) re-run by themselves a moment later. Undo / Redo do not trigger it."""
import os
import json
import time
import traceback

import clr
clr.AddReference("System.Data")
from System import String, Double, Boolean, Int32, EventHandler
from System.ComponentModel import DependencyPropertyDescriptor
from System.Windows import WindowState, WindowStartupLocation, SystemParameters, Visibility, FontWeights
from System.Windows.Controls import TextBlock
from System.Windows.Documents import Paragraph, Run, LineBreak
from System.Windows.Media import BrushConverter
from System.Collections.Generic import List
from System.Data import DataTable
from pyrevit import forms
from Autodesk.Revit.DB import (FilteredElementCollector, Transaction, TransactionGroup, ElementId,
                               BuiltInCategory)
from Autodesk.Revit.DB.Events import UndoOperation
from Autodesk.Revit.DB.Electrical import ElectricalLoadClassification, ElectricalSystem, PanelScheduleView
from Autodesk.Revit.UI import IExternalEventHandler, ExternalEvent

import ls_engine as E
import ls_manager as M
import ls_points as PTS
import ls_settings as S
import ls_params as PRM

XAML = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ls_manager_window.xaml")
METHODS = ["Cable_Tray", "Cable_Ladder", "Conduit", "Clipped"]
# Panel Type (LS_Template on the board): blank = from the board name, then the circuit tree
PANEL_TYPES = ["", "MDB", "SMDB", "BUSBAR", "FDB-3PH"]
SETS = [("pyNakhla", "pyNakhla  (FDB-3PH / SMDB / MDB / BUSBAR)"),
        ("IMP", "IMP  (IMP_Final / IMP_Sub Main / IMP_Main Distribution Board)")]
UNITS = [("%", "% of average phase load"), ("kW", "kW")]
ALL_BOARDS = "(all boards)"
import ls_paths
from revit_ids import id_value, make_id
UI_STATE = ls_paths.data("ls_manager_window.json", os.path.join(ls_paths.OLD_APPDATA, "ls_manager_window.json"))
_BRUSHES = {}


def _brush(hex_color):
    b = _BRUSHES.get(hex_color)
    if b is None:
        b = BrushConverter().ConvertFromString(hex_color)
        b.Freeze()
        _BRUSHES[hex_color] = b
    return b


# status strip colours: (strip background, dot, text)
STATUS_COLORS = {
    "working": ("#E8F1FD", "#1F6FD1", "#1F5FBF"),
    "ok": ("#EAF6EE", "#2E9E55", "#1E7A3C"),
    "error": ("#FDECEC", "#D92D20", "#B42318"),
    "warn": ("#FFF6E0", "#D99A00", "#7A5200"),
    "info": ("#F1F3F6", "#9AA5B1", "#4A5563"),
}
_ERR_WORDS = ("failed", "could not", "not found", "error")
_WARN_WORDS = ("first", "switch revit", "no premises", "skipped", "no panel schedule")
_OK_WORDS = ("finished", "saved", "written", "selected", "opened", "ticked", "recalculated",
             "rebalanced", "started", "live update")


def _status_kind(text):
    t = (text or "").lower()
    if t.startswith("working"):
        return "working"
    if any(w in t for w in _ERR_WORDS):
        return "error"
    if any(w in t for w in _WARN_WORDS):
        return "warn"
    if any(w in t for w in _OK_WORDS):
        return "ok"
    return "info"


def _v(x):
    """DataTable cell -> python value (DBNull -> None)."""
    if x is None or str(type(x)) == "<type 'DBNull'>" or type(x).__name__ == "DBNull":
        return None
    return x


def _f(text, default):
    try:
        return float(str(text).strip())
    except (TypeError, ValueError):
        return default


def _label(pairs, key):
    return dict(pairs).get(key, pairs[0][1])


def _key(pairs, label):
    for k, l in pairs:
        if l == label:
            return k
    return pairs[0][0]


# categories whose edits trigger a live update
LIVE_CATS = set(int(c) for c in (
    BuiltInCategory.OST_ElectricalEquipment, BuiltInCategory.OST_ElectricalCircuit,
    BuiltInCategory.OST_ElectricalFixtures, BuiltInCategory.OST_LightingFixtures,
    BuiltInCategory.OST_LightingDevices, BuiltInCategory.OST_MechanicalEquipment,
    BuiltInCategory.OST_DataDevices, BuiltInCategory.OST_CommunicationDevices,
    BuiltInCategory.OST_FireAlarmDevices, BuiltInCategory.OST_SecurityDevices,
    BuiltInCategory.OST_NurseCallDevices, BuiltInCategory.OST_TelephoneDevices,
    BuiltInCategory.OST_PlumbingFixtures))
OWN_TRANSACTIONS = set(["Setup", "Arrange", "Rebalance", "Calculate", "preview"])


class _Runner(IExternalEventHandler):
    """Runs queued calls of the window inside Revit's API context."""
    def __init__(self, owner):
        self.owner = owner
        self.queue = []
        self.busy = False

    def Execute(self, uiapp):
        self.busy = True
        try:
            while self.queue:
                name, fn = self.queue.pop(0)
                try:
                    fn(uiapp)
                except Exception:
                    try:
                        self.owner._log("%s failed:\n%s" % (name, traceback.format_exc()))
                        self.owner.status.Text = "%s failed - see the Run tab log." % name
                    except Exception:
                        pass
        finally:
            self.busy = False

    def GetName(self):
        return "Load Schedule Manager"


def _safe(fn):
    """Decorator for WPF handlers: an error goes to the status bar, never up to Revit
    (an exception escaping a modeless window's handler stops Revit with a fatal error)."""
    def wrapper(self, *args):
        try:
            return fn(self, *args)
        except Exception:
            try:
                self.status.Text = "%s failed: %s" % (fn.__name__, traceback.format_exc().strip().splitlines()[-1])
            except Exception:
                pass
    wrapper.__name__ = fn.__name__
    return wrapper


def _in_revit(fn):
    """Decorator for click handlers that touch the model: run them through the ExternalEvent.
    The handler finds the UIApplication of the call in self._uiapp_now."""
    def wrapper(self, sender, args):
        def call(uiapp):
            self._uiapp_now = uiapp
            fn(self, sender, args)
        try:
            self._queue(fn.__name__, call)
        except Exception:
            self.status.Text = "Could not start %s: %s" % (fn.__name__, traceback.format_exc().strip().splitlines()[-1])
    wrapper.__name__ = fn.__name__
    return wrapper


class ManagerWindow(forms.WPFWindow):
    def __init__(self, doc, uiapp=None):
        forms.WPFWindow.__init__(self, XAML)
        self.doc = doc
        self.uiapp = uiapp
        self.export_after = False
        self._plans = []
        self._checks = []
        self._runner = _Runner(self)
        self._event = ExternalEvent.Create(self._runner)
        self._live_queued = False
        self._syncing = False
        self._uiapp_now = uiapp
        self._status_handler = EventHandler(self._on_status_changed)
        try:
            DependencyPropertyDescriptor.FromProperty(TextBlock.TextProperty, TextBlock).AddValueChanged(
                self.status, self._status_handler)
        except Exception:
            self._status_handler = None
        st = S.load()
        self._fill_settings(st)
        self._fill_boards(st)
        self.live.IsChecked = True
        self.follow_sel.IsChecked = True
        self._restore_ui_state()
        self._hook()
        self.Closing += self._on_closing
        self.Closed += self._on_closed
        if uiapp is not None:
            self._update_open_warning(uiapp)
        self.status.Text = "Settings: %s  -  Revit stays usable while this window is open." % S.path()

    # ================================================================ look and feel
    def _on_status_changed(self, sender, args):
        try:
            bg, dot, fg = STATUS_COLORS[_status_kind(self.status.Text)]
            self.status_bar.Background = _brush(bg)
            self.status_dot.Fill = _brush(dot)
            self.status.Foreground = _brush(fg)
        except Exception:
            pass

    def _restore_ui_state(self):
        try:
            with open(UI_STATE) as f:
                ui = json.load(f)
        except Exception:
            return
        try:
            w, h = float(ui.get("w", 0)), float(ui.get("h", 0))
            x, y = float(ui.get("x", 0)), float(ui.get("y", 0))
            vl, vt = SystemParameters.VirtualScreenLeft, SystemParameters.VirtualScreenTop
            vw, vh = SystemParameters.VirtualScreenWidth, SystemParameters.VirtualScreenHeight
            # only when the saved spot is still on a screen (a monitor may have been removed)
            if w >= self.MinWidth and h >= self.MinHeight and vl <= x < vl + vw - 100 and vt <= y < vt + vh - 60:
                self.WindowStartupLocation = WindowStartupLocation.Manual
                self.Left, self.Top, self.Width, self.Height = x, y, min(w, vw), min(h, vh)
            if ui.get("max"):
                self.WindowState = WindowState.Maximized
            tab = int(ui.get("tab", 0))
            if 0 <= tab < self.tabs.Items.Count:
                self.tabs.SelectedIndex = tab
        except Exception:
            pass

    def _save_ui_state(self):
        try:
            r = self.RestoreBounds if self.WindowState != WindowState.Normal else None
            x, y, w, h = (r.Left, r.Top, r.Width, r.Height) if r is not None and not r.IsEmpty else \
                (self.Left, self.Top, self.ActualWidth, self.ActualHeight)
            ui = {"x": x, "y": y, "w": w, "h": h, "max": self.WindowState == WindowState.Maximized,
                  "tab": self.tabs.SelectedIndex}
            folder = os.path.dirname(UI_STATE)
            if not os.path.isdir(folder):
                os.makedirs(folder)
            with open(UI_STATE, "w") as f:
                json.dump(ui, f)
        except Exception:
            pass

    def _on_closing(self, sender, args):
        self._save_ui_state()

    def _update_open_warning(self, uiapp):
        """Run tab: say which panel schedules are open (Setup is skipped while they are)."""
        try:
            names = self._open_schedules(uiapp)
            if names:
                self.open_warn_text.Text = ("Panel schedules open: %s. Setup is skipped until you close them "
                                            "(rebuilding an open schedule crashes Revit 2024)." % ", ".join(names[:6]) +
                                            (" ..." if len(names) > 6 else ""))
                self.open_warn.Visibility = Visibility.Visible
            else:
                self.open_warn.Visibility = Visibility.Collapsed
        except Exception:
            pass

    def _on_view_activated(self, sender, e):
        try:
            if self.uiapp is not None:
                self._update_open_warning(self.uiapp)
        except Exception:
            pass                # Revit event: never let an error escape

    # ================================================================ Revit link (modeless)
    def _queue(self, name, fn):
        self._runner.queue.append((name, fn))
        self.status.Text = "Working: %s ..." % name.replace("_", " ")
        self._event.Raise()

    def _hook(self):
        app = self.doc.Application
        app.DocumentChanged += self._on_doc_changed
        app.DocumentClosing += self._on_doc_closing
        if self.uiapp is not None:
            try:
                self.uiapp.SelectionChanged += self._on_selection   # Revit 2023+
            except Exception:
                self.follow_sel.IsEnabled = False
            try:
                self.uiapp.ViewActivated += self._on_view_activated
            except Exception:
                pass

    def _on_closed(self, sender, args):
        try:
            self._unhook()
        except Exception:
            pass

    def _unhook(self):
        app = self.doc.Application
        for ev, h in ((app.DocumentChanged, self._on_doc_changed), (app.DocumentClosing, self._on_doc_closing)):
            try:
                ev -= h
            except Exception:
                pass
        if self.uiapp is not None:
            try:
                self.uiapp.SelectionChanged -= self._on_selection
            except Exception:
                pass
            try:
                self.uiapp.ViewActivated -= self._on_view_activated
            except Exception:
                pass
        if self._status_handler is not None:
            try:
                DependencyPropertyDescriptor.FromProperty(TextBlock.TextProperty, TextBlock).RemoveValueChanged(
                    self.status, self._status_handler)
            except Exception:
                pass
        try:
            self._event.Dispose()
        except Exception:
            pass

    def _on_doc_closing(self, sender, e):
        try:
            if e.Document.Equals(self.doc):
                self.Close()
        except Exception:
            pass

    def _on_doc_changed(self, sender, e):
        # Revit event: nothing may escape from here, or Revit stops with a fatal error
        try:
            if self._runner.busy or self._live_queued or not self.live.IsChecked:
                return
            if not e.GetDocument().Equals(self.doc):
                return
            if e.Operation in (UndoOperation.TransactionUndone, UndoOperation.TransactionRedone):
                return
            names = [str(n) for n in e.GetTransactionNames()]
            if any(n in OWN_TRANSACTIONS or n.startswith("Load Schedule") for n in names):
                return              # our own writes (live update must not trigger itself)
            hit = e.GetDeletedElementIds().Count > 0
            if not hit:
                for ids in (e.GetAddedElementIds(), e.GetModifiedElementIds()):
                    for i in ids:
                        el = self.doc.GetElement(i)
                        if el is not None and el.Category is not None and id_value(el.Category.Id) in LIVE_CATS:
                            hit = True
                            break
                    if hit:
                        break
        except Exception:
            return
        if hit:
            try:
                self._live_queued = True        # Revit runs it once the current edit is finished
                self._queue("live update", lambda uiapp: self._live_update())
            except Exception:
                self._live_queued = False

    def _live_update(self):
        self._live_queued = False
        if not self.live.IsChecked:
            return
        st = self._collect()
        t, pre = M.transaction(self.doc, "Load Schedule - live update")
        try:
            # parameters only: panel schedule cells are not touched while you may be editing one
            boards, roots, T, report, missing, n = M.calculate(self.doc, st, blocks=False)
            t.Commit()
            for line in pre.lines:
                self._log("Live update: " + line)
        except Exception:
            t.RollBack()
            raise
        M.save_snapshot(self.doc, boards, roots, T, st)
        if self._checks:
            self._checks = M.checks(self.doc, st, self._ids())
            self._show_checks()
        self._fill_boards(st)
        fails = len([r for r in self._checks if r["status"] == "FAIL"])
        self.status.Text = "Live update %s: %d board(s) recalculated%s." % (
            time.strftime("%H:%M:%S"), len([b for b in boards if b.res]),
            (", %d check(s) failing" % fails) if self._checks else "")

    def _open_schedules(self, uiapp):
        """Names of panel schedule views / templates open in Revit for this model."""
        names = []
        try:
            uidoc = uiapp.ActiveUIDocument
            if uidoc is None or not uidoc.Document.Equals(self.doc):
                return names
            for uv in uidoc.GetOpenUIViews():
                v = self.doc.GetElement(uv.ViewId)
                if isinstance(v, PanelScheduleView):
                    names.append(v.Name)
        except Exception:
            pass
        return names

    def _board_of(self, el):
        if el is None:
            return None
        if isinstance(el, ElectricalSystem):
            return el.BaseEquipment
        cat = el.Category
        if cat is not None and id_value(cat.Id) == int(BuiltInCategory.OST_ElectricalEquipment):
            return el
        try:                                  # a load: the board of its first power circuit
            for c in el.MEPModel.GetElectricalSystems():
                if c.BaseEquipment is not None:
                    return c.BaseEquipment
        except Exception:
            pass
        return None

    def _on_selection(self, sender, e):
        try:
            self._on_selection_safe(e)
        except Exception:
            pass            # Revit event: never let an error escape

    def _on_selection_safe(self, e):
        if self._syncing or not self.follow_sel.IsChecked:
            return
        try:
            if not e.GetDocument().Equals(self.doc):
                return
            ids = set()
            for i in e.GetSelectedElements():
                b = self._board_of(self.doc.GetElement(i))
                if b is not None:
                    ids.add(id_value(b.Id))
        except Exception:
            return
        known = set(int(r["Id"]) for r in self.boards.Rows)
        ids &= known
        if ids:
            self._select(lambda r: int(r["Id"]) in ids)
            self.status.Text = "Ticked from Revit selection: %d board(s)." % len(ids)

    def _picked_ids(self, grid=None):
        """Ticked boards, else the highlighted row of the boards grid."""
        ids = self._ids()
        if ids:
            return ids
        row = self.boards_grid.SelectedItem
        if row is not None:
            return set([int(row["Id"])])
        return None

    def _show_in_revit(self, uiapp, ids):
        uidoc = uiapp.ActiveUIDocument
        if uidoc is None or not uidoc.Document.Equals(self.doc):
            self.status.Text = "Switch Revit back to %s first." % self.doc.Title
            return
        lst = List[ElementId]([make_id(i) for i in ids])
        self._syncing = True
        try:
            uidoc.Selection.SetElementIds(lst)
            uidoc.ShowElements(lst)
        finally:
            self._syncing = False
        self.status.Text = "Selected %d board(s) in Revit." % len(ids)

    @_safe
    def select_in_revit(self, sender, args):
        ids = self._picked_ids()
        if not ids:
            self.status.Text = "Tick or highlight a board first."
            return
        self._queue("select in Revit", lambda uiapp: self._show_in_revit(uiapp, ids))

    @_safe
    def open_schedule(self, sender, args):
        row = self.boards_grid.SelectedItem
        ids = set([int(row["Id"])]) if row is not None else (self._ids() or set())
        if not ids:
            self.status.Text = "Highlight a board first."
            return
        bid = sorted(ids)[0]

        def go(uiapp):
            for v in FilteredElementCollector(self.doc).OfClass(PanelScheduleView):
                if not v.IsPanelScheduleTemplate() and id_value(v.GetPanel()) == bid:
                    uiapp.ActiveUIDocument.ActiveView = v
                    self.status.Text = "Opened %s - edit it; live update recalculates after your changes." % v.Name
                    return
            self.status.Text = "This board has no panel schedule view yet (run Setup)."
        self._queue("open schedule", go)

    @_safe
    def check_double_click(self, sender, args):
        row = self.chk_grid.SelectedItem
        if row is None:
            return
        name = str(row["Board"])
        ids = set(int(r["Id"]) for r in self.boards.Rows if str(r["Name"]) == name)
        if ids:
            self._queue("select in Revit", lambda uiapp: self._show_in_revit(uiapp, ids))

    # ================================================================ fill
    def _fill_settings(self, st):
        self.template_set.ItemsSource = [l for k, l in SETS]
        self.template_set.SelectedItem = _label(SETS, st.get("template_set", "pyNakhla"))
        self.premises.ItemsSource = S.PREMISES
        self.premises.SelectedItem = st["premises"]
        self.pf.Text = str(st["pf"])
        self.smdb_factor.Text = str(st["smdb_factor"])
        self.vd_limit.Text = str(st.get("vd_limit", 4.0))
        self.install_method.ItemsSource = METHODS
        self.install_method.SelectedItem = st["install_method"]
        self.feeder_cable_type.Text = st["feeder_cable_type"]
        self.final_cable_type.Text = st["final_cable_type"]
        self.overwrite_cables.IsChecked = bool(st["overwrite_cables"])
        self.excel_template.Text = st.get("excel_template", "")
        self.export_folder.Text = st.get("export_folder", "")
        # load source
        src = st.get("load_source", "Revit")
        self.src_revit.IsChecked, self.src_points.IsChecked, self.src_both.IsChecked = src == "Revit", src == "Points", src == "Both"
        self.both_tol.Text = str(st.get("both_tolerance_pct", 10.0))
        self.lib = DataTable()
        for n, t in (("Code", String), ("Desc", String), ("Watts", Double), ("Div", String)):
            self.lib.Columns.Add(n, t)
        lib = PTS.library(E.load_tables(), st)
        for code in sorted(lib):
            e = lib[code]
            self.lib.Rows.Add(code, e.get("desc", ""), float(e["watts"]), e["div"])
        self.lib_div_col.ItemsSource = S.DIV_TYPES
        self.lib_grid.ItemsSource = self.lib.DefaultView
        # RCD
        self.rcd = DataTable()
        self.rcd.Columns.Add("Name", String); self.rcd.Columns.Add("Rating", Double); self.rcd.Columns.Add("mA", Double)
        for g in st["rcd_groups"]:
            self.rcd.Rows.Add(g["name"], float(g["rating"]), float(g["ma"]))
        self.rcd_grid.ItemsSource = self.rcd.DefaultView
        self.map = DataTable()
        for n in ("LoadClass", "DivType", "RcdGroup"):
            self.map.Columns.Add(n, String)
        names = sorted(set(lc.Name for lc in FilteredElementCollector(self.doc).OfClass(ElectricalLoadClassification)))
        for n in names:
            self.map.Rows.Add(n, S.div_type_for(st, n), S.rcd_group_for(st, n) or "None")
        self.divtype_col.ItemsSource = S.DIV_TYPES
        self.rcd_col.ItemsSource = [g["name"] for g in st["rcd_groups"]] + ["None"]
        self.map_grid.ItemsSource = self.map.DefaultView
        ck = st.get("checks", {})
        self.max_per_rcd.Text = str(ck.get("max_per_rcd", 9))
        self.wet_words.Text = ", ".join(st.get("wet_room_words", []))
        self.ma = DataTable()
        self.ma.Columns.Add("Type", String); self.ma.Columns.Add("mA", Double)
        mab = st.get("rcd_ma_by_divtype", {})
        for t in S.DIV_TYPES:
            self.ma.Rows.Add(t, float(mab.get(t, 30)))
        self.ma_grid.ItemsSource = self.ma.DefaultView
        spr = st.get("spares", {})
        self.spares_on.IsChecked = bool(spr.get("enabled", True))
        self.spares_pct.Text = str(spr.get("pct", 10.0))
        self.spares_min.Text = str(spr.get("min", 1))
        self.spares_rating.Text = str(spr.get("rating", "auto"))
        # rebalance
        bal = st.get("balance", {})
        self.cross_rcd.IsChecked = False          # sections stay contiguous: option retired
        self.cross_rcd.IsEnabled = False
        self.bal_limit.Text = str(bal.get("limit", 10.0))
        self.bal_unit.ItemsSource = [l for k, l in UNITS]
        self.bal_unit.SelectedItem = _label(UNITS, bal.get("unit", "%"))
        # checks
        self.min_spare.Text = str(ck.get("min_spare_pct", 10.0))
        self.fdb_ways.Text = str(ck.get("fdb_max_ways_3ph", 14))
        self.smdb_ways.Text = str(ck.get("smdb_max_ways_3ph", 18))
        self.imb_limit.Text = str(ck.get("imbalance_limit", 10.0))
        self.imb_unit.ItemsSource = [l for k, l in UNITS]
        self.imb_unit.SelectedItem = _label(UNITS, ck.get("imbalance_unit", "%"))
        # run defaults
        self.do_calc.IsChecked = True
        self.do_checks.IsChecked = True

    def _fill_boards(self, st):
        keep = set()
        if getattr(self, "boards", None) is not None:      # keep the ticks across refreshes
            keep = set(int(r["Id"]) for r in self.boards.Rows if _v(r["Sel"]))
        self.boards = DataTable()
        for n, t in (("Id", Int32), ("Sel", Boolean), ("Name", String), ("Kind", String), ("PanelType", String), ("Premises", String),
                     ("Incomer", String), ("IncLock", Boolean), ("Ways", String), ("Used", String), ("Spare", String),
                     ("SpareLow", Boolean)):
            self.boards.Columns.Add(n, t)
        min_spare = _f((st.get("checks") or {}).get("min_spare_pct"), 10.0)
        self._prem_orig, self._type_orig, self._inc_orig, self._lock_orig = {}, {}, {}, {}
        for r in M.boards_info(self.doc, st):
            self._prem_orig[r["id"]] = r["premises"]
            self._type_orig[r["id"]] = r["panel_type"]
            inc = ("%g" % r["incomer"]) if r.get("incomer") else ""
            self._inc_orig[r["id"]] = inc
            self._lock_orig[r["id"]] = bool(r.get("inc_lock"))
            self.boards.Rows.Add(r["id"], r["id"] in keep, r["name"], r["kind"] if not r["final"] else "%s (final)" % r["kind"],
                                 r["panel_type"], r["premises"], inc, bool(r.get("inc_lock")),
                                 str(r["ways"] or ""), str(r["used"]),
                                 ("%.0f" % r["spare_pct"]) if r["spare_pct"] is not None else "",
                                 r["spare_pct"] is not None and r["spare_pct"] < min_spare)
        self.prem_col.ItemsSource = [""] + S.PREMISES
        self.type_col.ItemsSource = PANEL_TYPES
        self.boards_grid.ItemsSource = self.boards.DefaultView
        self.boards.ColumnChanged += self._on_board_edit
        self._update_apply()

    def _board_changes(self):
        """Edits in the Boards grid not yet written to Revit: [(board id, param, value, orig dict)]."""
        changed = []
        for r in self.boards.Rows:
            bid = int(r["Id"])
            for col, param, orig in (("Premises", "Premises_Type", self._prem_orig),
                                     ("PanelType", "LS_Template", self._type_orig)):
                val = _v(r[col]) or ""
                if val != orig.get(bid, ""):
                    changed.append((bid, param, val, orig))
            inc = (str(_v(r["Incomer"]) or "")).strip()
            if inc != self._inc_orig.get(bid, ""):
                changed.append((bid, "Incomer_Rating", inc, self._inc_orig))
            lock = bool(_v(r["IncLock"]))
            if lock != self._lock_orig.get(bid, False):
                changed.append((bid, "Incomer_Lock", lock, self._lock_orig))
        return changed

    def _update_apply(self):
        try:
            n = len(self._board_changes())
            self.apply_btn.Tag = "dirty" if n else None
            self.apply_btn.Content = ("Apply to Revit (%d)" % n) if n else "Apply to Revit"
        except Exception:
            pass

    def _on_board_edit(self, sender, e):
        try:
            if e.Column.ColumnName in ("Premises", "PanelType", "Incomer", "IncLock"):
                self._update_apply()
        except Exception:
            pass

    # ================================================================ collect
    def _collect(self):
        st = S.load()
        st["template_set"] = _key(SETS, self.template_set.SelectedItem)
        st["premises"] = self.premises.SelectedItem or "Residential"
        st["pf"] = _f(self.pf.Text, 0.85)
        st["smdb_factor"] = _f(self.smdb_factor.Text, 0.9)
        st["vd_limit"] = _f(self.vd_limit.Text, 4.0)
        st["install_method"] = self.install_method.SelectedItem or "Cable_Tray"
        st["feeder_cable_type"] = self.feeder_cable_type.Text.strip()
        st["final_cable_type"] = self.final_cable_type.Text.strip()
        st["overwrite_cables"] = bool(self.overwrite_cables.IsChecked)
        st["excel_template"] = self.excel_template.Text.strip()
        st["export_folder"] = self.export_folder.Text.strip()
        st["load_source"] = "Points" if self.src_points.IsChecked else ("Both" if self.src_both.IsChecked else "Revit")
        st["both_tolerance_pct"] = _f(self.both_tol.Text, 10.0)
        ref = dict((str(r["code"]).upper(), r) for r in E.load_tables().get("load_types", []))
        rows = []
        for row in self.lib.Rows:
            code = _v(row["Code"])
            if not code or not str(code).strip():
                continue
            code = str(code).strip().upper()
            watts, div, desc = _v(row["Watts"]), _v(row["Div"]) or "PWR", _v(row["Desc"]) or ""
            if watts is None:
                continue
            r0 = ref.get(code)
            if r0 is None or float(r0["watts"]) != float(watts) or str(r0["div"]).upper() != str(div).upper():
                rows.append({"code": code, "desc": desc, "watts": float(watts), "div": str(div).upper()})
        st["load_types"] = rows
        groups = []
        for row in self.rcd.Rows:
            name = _v(row["Name"])
            if not name or not str(name).strip():
                continue
            try:
                groups.append({"name": str(name).strip(), "rating": float(_v(row["Rating"])), "ma": float(_v(row["mA"]))})
            except (TypeError, ValueError):
                continue
        st["rcd_groups"] = groups
        st["div_map"] = dict((str(r["LoadClass"]), str(r["DivType"])) for r in self.map.Rows
                             if _v(r["DivType"]) and str(r["DivType"]) in S.DIV_TYPES)
        st["rcd_map"] = {}
        for r in self.map.Rows:
            lc, g = str(r["LoadClass"]), str(_v(r["RcdGroup"]) or "None")
            if g != str(S.rcd_group_for(dict(st, rcd_map={}), lc) or "None"):
                st["rcd_map"][lc] = g
        st["rcd_ma_by_divtype"] = dict((str(r["Type"]), float(_v(r["mA"]) or 30)) for r in self.ma.Rows)
        st["wet_room_words"] = [w.strip() for w in self.wet_words.Text.split(",") if w.strip()]
        rt = self.spares_rating.Text.strip() or "auto"
        st["spares"] = {"enabled": bool(self.spares_on.IsChecked), "pct": _f(self.spares_pct.Text, 10.0),
                        "min": int(_f(self.spares_min.Text, 1)), "rating": rt if rt.lower() == "auto" else _f(rt, "auto")}
        st["balance"] = {"cross_rcd": bool(self.cross_rcd.IsChecked), "limit": _f(self.bal_limit.Text, 10.0),
                         "unit": _key(UNITS, self.bal_unit.SelectedItem)}
        st["checks"] = {"max_per_rcd": int(_f(self.max_per_rcd.Text, 9)), "min_spare_pct": _f(self.min_spare.Text, 10.0),
                        "fdb_max_ways_3ph": int(_f(self.fdb_ways.Text, 14)), "smdb_max_ways_3ph": int(_f(self.smdb_ways.Text, 18)),
                        "imbalance_limit": _f(self.imb_limit.Text, 10.0), "imbalance_unit": _key(UNITS, self.imb_unit.SelectedItem)}
        return st

    def _ids(self):
        ids = [int(r["Id"]) for r in self.boards.Rows if _v(r["Sel"])]
        return set(ids) if ids else None

    def _log(self, line):
        """Run tab log: time stamp, step headers bold blue, warnings amber, failures red."""
        try:
            text = str(line)
            low = text.lower()
            color, bold = "#1F2933", False
            if text.startswith("=="):
                color, bold = "#1F5FBF", True
            if "failed" in low or "traceback" in low or "error" in low:
                color, bold = "#B42318", text.startswith("FAILED") or bold
            elif text.lstrip().startswith("!") or "skipped" in low:
                color = "#9A6700"
            para = Paragraph()
            stamp = Run(time.strftime("%H:%M:%S  "))
            stamp.Foreground = _brush("#9AA5B1")
            para.Inlines.Add(stamp)
            for i, part in enumerate(text.split("\n")):
                if i:
                    para.Inlines.Add(LineBreak())
                    para.Inlines.Add(Run(" " * 10))
                rn = Run(part)
                rn.Foreground = _brush(color)
                if bold:
                    rn.FontWeight = FontWeights.SemiBold
                para.Inlines.Add(rn)
            self.log_box.Document.Blocks.Add(para)
            self.log_box.ScrollToEnd()
        except Exception:
            pass

    def _log_clear(self):
        try:
            self.log_box.Document.Blocks.Clear()
        except Exception:
            pass

    # ================================================================ buttons: general
    @_safe
    def save_click(self, sender, args):
        S.save(self._collect())
        self.status.Text = "Settings saved to %s" % S.path()

    @_safe
    def close_click(self, sender, args):
        self.Close()

    @_safe
    def browse_template(self, sender, args):
        p = forms.pick_file(file_ext="xlsx")
        if p:
            self.excel_template.Text = p

    # ================================================================ Boards tab
    def _select(self, pred):
        for r in self.boards.Rows:
            r["Sel"] = pred(r)

    @_safe
    def select_all(self, sender, args):
        self._select(lambda r: True)

    @_safe
    def select_none(self, sender, args):
        self._select(lambda r: False)

    @_safe
    def select_finals(self, sender, args):
        self._select(lambda r: "(final)" in str(r["Kind"]))

    @_in_revit
    def refresh_boards(self, sender, args):
        self._fill_boards(self._collect())

    @_in_revit
    def save_premises(self, sender, args):
        """Premises (Premises_Type) and Panel Type (LS_Template, blank = detect from name / tree)."""
        try:
            self.boards_grid.CommitEdit()          # a cell still being typed in counts too
            self.boards_grid.CommitEdit()
        except Exception:
            pass
        changed = self._board_changes()
        if not changed:
            self.status.Text = "No premises, panel type or incomer changed."
            return
        t = Transaction(self.doc, "Load Schedule Manager - Premises / Panel Type")
        t.Start()
        try:
            PRM.ensure(self.doc)                       # binds Incomer_Lock on older models
            for bid, param, val, orig in changed:
                p = self.doc.GetElement(make_id(bid)).LookupParameter(param)
                if p and not p.IsReadOnly:
                    if param == "Incomer_Lock":
                        p.Set(1 if val else 0)
                    elif param == "Incomer_Rating":
                        if val:
                            p.Set(float(val))          # Current: internal unit = A
                    else:
                        p.Set(val)
                orig[bid] = val
            t.Commit()
            self.status.Text = "Premises / panel type written (%d change(s)). Run Setup to switch templates." % len(changed)
            self._fill_boards(self._collect())
        except Exception as ex:
            t.RollBack()
            self.status.Text = "Could not write premises: %s" % ex

    # ================================================================ Rebalance tab
    @_in_revit
    def balance_preview(self, sender, args):
        st = self._collect()
        tg = TransactionGroup(self.doc, "preview")
        tg.Start()
        t = Transaction(self.doc, "preview")
        t.Start()
        err = None
        try:
            self._plans = M.balance_plans(self.doc, st, self._ids())
        except Exception:
            self._plans = []
            err = traceback.format_exc()
        finally:
            t.RollBack()
            tg.RollBack()
        tab = DataTable()
        for n in ("Board", "Circuit", "Load", "From", "To"):
            tab.Columns.Add(n, String)
        lines = []
        n_moves = 0
        for p in self._plans:
            b, a = p["before"], p["after"]
            lines.append("%s: R/Y/B %.2f / %.2f / %.2f -> %.2f / %.2f / %.2f kW (spread %.2f -> %.2f)%s" % (
                p["board"], b["R"], b["Y"], b["B"], a["R"], a["Y"], a["B"],
                max(b.values()) - min(b.values()), max(a.values()) - min(a.values()),
                ("  - " + p["note"]) if p["note"] else ""))
            for m in p["moves"]:
                tab.Rows.Add(p["board"], m["number"], "%.2f" % m["load"], m["from_ref"], m["to_ref"])
                n_moves += 1
        self.bal_grid.ItemsSource = tab.DefaultView
        self.bal_summary.Text = ("Preview failed:\n" + err) if err else ("\n".join(lines) or "No final DBs selected.")
        self.bal_apply_btn.IsEnabled = n_moves > 0

    @_in_revit
    def balance_apply(self, sender, args):
        if not self._plans:
            return
        # no confirmation pop-up: the moves are the ones previewed, and one Undo reverts them
        st = self._collect()
        tg = TransactionGroup(self.doc, "Load Schedule Manager - Rebalance")
        tg.Start()
        try:
            t, pre = M.transaction(self.doc, "Rebalance")
            log = M.balance_apply(self.doc, self._plans)
            t.Commit()
            t, pre2 = M.transaction(self.doc, "Calculate")
            boards, roots, T, report, missing, n = M.calculate(self.doc, st)
            t.Commit()
            log = log + pre.lines + pre2.lines
            tg.Assimilate()
            M.save_snapshot(self.doc, boards, roots, T, st)
            for line in log:
                self._log("Rebalance: " + line)
            self.status.Text = "Rebalanced and recalculated (Undo 'Load Schedule Manager - Rebalance' reverts it). " + (log[0] if log else "")
        except Exception:
            tg.RollBack()
            self._log("Rebalance failed, nothing changed:\n" + traceback.format_exc())
            self.status.Text = "Rebalance failed, nothing changed - see the Run tab log."
        self._plans = []
        self.bal_apply_btn.IsEnabled = False
        self._fill_boards(st)

    # ================================================================ Checks tab
    def _fill_check_boards(self):
        """Board filter of the Checks tab: keep the choice when the board is still there."""
        cur = self.chk_board.SelectedItem
        names = [ALL_BOARDS] + sorted(set(str(r["board"]) for r in self._checks))
        self._chk_filling = True
        try:
            self.chk_board.ItemsSource = names
            self.chk_board.SelectedItem = cur if cur in names else ALL_BOARDS
        finally:
            self._chk_filling = False

    def _show_checks(self, refill=True):
        if refill:
            self._fill_check_boards()
        tab = DataTable()
        for n in ("Board", "Rule", "Status", "Detail", "Kind", "Ref"):
            tab.Columns.Add(n, String)
        only = bool(self.only_fail.IsChecked)
        board = self.chk_board.SelectedItem
        rows = [r for r in self._checks if not board or board == ALL_BOARDS or str(r["board"]) == board]
        for r in rows:
            if only and r["status"] != "FAIL":
                continue
            tab.Rows.Add(r["board"], r["rule"], r["status"], r["detail"], r["kind"], r["ref"])
        self.chk_grid.ItemsSource = tab.DefaultView
        fails = [r for r in rows if r["status"] == "FAIL"]
        req = [r for r in fails if r["kind"] == "Requirement"]
        self.chk_n_fail.Text = "%d fail" % len(fails)
        self.chk_n_info.Text = "%d info" % len([r for r in rows if r["status"] == "INFO"])
        self.chk_n_pass.Text = "%d pass" % len([r for r in rows if r["status"] == "PASS"])
        self.chk_summary.Text = ("%d of them requirements" % len(req)) if fails else ""

    @_in_revit
    def run_checks(self, sender, args):
        try:
            self._checks = M.checks(self.doc, self._collect(), self._ids())
        except Exception:
            self.chk_summary.Text = "Checks failed: " + traceback.format_exc().strip().splitlines()[-1]
            self._log("Checks failed:\n" + traceback.format_exc())
            return
        self._show_checks()

    @_safe
    def filter_checks(self, sender, args):
        if getattr(self, "_chk_filling", False):
            return
        self._show_checks(refill=False)

    # ================================================================ Run tab
    def _preset(self, setup, arrange, balance, calc, checks, export):
        self.do_setup.IsChecked, self.do_arrange.IsChecked, self.do_balance.IsChecked = setup, arrange, balance
        self.do_calc.IsChecked, self.do_checks.IsChecked, self.do_export.IsChecked = calc, checks, export
        self.do_rebuild.IsChecked = False
        self.status.Text = "Steps ticked - press Run."

    @_safe
    def preset_quick(self, sender, args):
        self._preset(False, False, False, True, True, False)

    @_safe
    def preset_full(self, sender, args):
        self._preset(True, True, False, True, True, False)

    @_safe
    def preset_export(self, sender, args):
        self._preset(False, False, False, True, False, True)

    @_in_revit
    def run_steps(self, sender, args):
        st = self._collect()
        S.save(st)
        ids = self._ids()
        self._log_clear()
        if PRM.SP_ADDED:
            self._log("Shared parameter file updated: %s" % ", ".join(PRM.SP_ADDED))
        for line in PRM.SP_WARNINGS:
            self._log("  ! " + line)
        tg = TransactionGroup(self.doc, "Load Schedule Manager")
        tg.Start()
        try:
            open_ps = self._open_schedules(self._uiapp_now) if self.do_setup.IsChecked else []
            if open_ps:
                # rebuilding a panel schedule template while its view is open corrupts the
                # view in Revit 2024 ("Unable to retrieve document from CellInterface") and
                # Revit crashes later. Setup waits until those views are closed.
                self._log("== Setup skipped: close these panel schedule views first, then Run again:")
                for n in open_ps:
                    self._log("  - " + n)
            elif self.do_setup.IsChecked:
                t = Transaction(self.doc, "Setup"); t.Start()
                lines = M.setup(self.doc, st, bool(self.do_rebuild.IsChecked))
                t.Commit()
                self._log("== Setup (%s templates)" % st.get("template_set"))
                for line in lines:
                    self._log("  " + line)
            if self.do_arrange.IsChecked:
                t, pre = M.transaction(self.doc, "Arrange")
                rows, warn = M.arrange(self.doc, st, ids)
                t.Commit()
                warn = warn + pre.lines
                self._log("== Arrange")
                for name, n, res in rows:
                    self._log("  %s: %d RCD group(s) changed; %s" % (name, n, res))
                for w in warn:
                    self._log("  ! " + w)
                for line in M.three_phase_spares(self.doc, st, ids):
                    self._log("  " + line)
            if self.do_balance.IsChecked:
                t, pre = M.transaction(self.doc, "Rebalance")
                plans = M.balance_plans(self.doc, st, ids)
                log = M.balance_apply(self.doc, plans)
                t.Commit()
                log = log + pre.lines
                self._log("== Rebalance")
                for p in plans:
                    self._log("  %s: %d move(s)%s" % (p["board"], len(p["moves"]), (" - " + p["note"]) if p["note"] else ""))
                for line in log:
                    self._log("  " + line)
            if self.do_calc.IsChecked:
                t, pre = M.transaction(self.doc, "Calculate")
                boards, roots, T, report, missing, n = M.calculate(self.doc, st)
                t.Commit()
                calc_warn = pre.lines
                M.save_snapshot(self.doc, boards, roots, T, st)
                self._log("== Calculate (load source: %s)" % st["load_source"])
                for b in boards:
                    r = b.res
                    if r:
                        self._log("  %-24s R %7.2f  Y %7.2f  B %7.2f  TCL %8.2f  TDL %8.2f kW" % (
                            b.name, r["tcl"]["R"], r["tcl"]["Y"], r["tcl"]["B"], r["tcl_total"], r["tdl_total"]))
                for row in report:
                    self._log("  points: %s / %s: Revit %.2f kW, points %.2f kW - %s" % (row[0], row[1], row[2] or 0, row[3] or 0, row[5]))
                if missing:
                    self._log("  ! parameters not found: %s" % ", ".join(missing))
                for line in calc_warn:
                    self._log("  ! " + line)
                self._log("  Incomer / RCD blocks redrawn on %d schedule(s)" % n)
            tg.Assimilate()
        except Exception:
            tg.RollBack()
            self._log("FAILED - everything in this run was undone:\n" + traceback.format_exc())
            return
        if self.do_checks.IsChecked:
            self._checks = M.checks(self.doc, st, ids)
            self._show_checks()
            fails = len([r for r in self._checks if r["status"] == "FAIL"])
            self._log("== Checks: %d failed - see the Checks tab" % fails)
        if self.do_export.IsChecked:
            self._log("== Export Excel - saved to %s (see the pyRevit output panel)" %
                      (st.get("export_folder") or "the model's folder"))
            if not M.export():
                self._log("  ! 'Load Schedule Export.nobutton' not found - reload pyRevit")
        self._fill_boards(st)
        self._update_open_warning(self._uiapp_now)
        self.status.Text = "Run finished."

    @_in_revit
    def export_now(self, sender, args):
        S.save(self._collect())
        if M.export():
            self.status.Text = "Export Excel started - see the pyRevit output panel for the file."
        else:
            self.status.Text = "'Load Schedule Export.nobutton' not found - reload pyRevit."


def show(doc, uiapp=None):
    """Open the window modeless and return it (Revit stays usable)."""
    w = ManagerWindow(doc, uiapp)
    w.Show()
    w.Activate()
    return w
