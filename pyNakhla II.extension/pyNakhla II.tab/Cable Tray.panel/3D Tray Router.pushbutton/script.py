# -*- coding: utf-8 -*-
"""3D Tray Router - route cable trays in 3D from picked points and typed
segments, with bends created automatically.

Modeless: the panel stays open beside Revit; every Revit call runs through
an ExternalEvent. pyRevit / IronPython 2.7 (persistent engine), Revit 2023-2027.
Engine code: pyNakhla II.extension/lib/nakhla_tray
"""

__title__ = "3D Tray\nRouter"
__author__ = "Mina Nabil Nakhla"
__doc__ = """Route cable trays in 3D.

Pick points in a 3D view or plan, or type segments as
length + plan angle + rise. Bends are added automatically
from the tray type's fittings.

Every action is one Undo. A bend Revit cannot build is left
as a clean gap and listed in the report.
"""

__persistentengine__ = True

import os
import traceback

import clr
for _assembly in ("PresentationCore", "PresentationFramework", "WindowsBase"):
    try:
        clr.AddReference(_assembly)
    except Exception:
        pass

from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.UI import ExternalEvent, ExternalEventRequest, IExternalEventHandler
from Autodesk.Revit.UI.Selection import ObjectType
from System import AppDomain, TimeSpan
from System.Windows import UIElement, Visibility, WindowStartupLocation, WindowState
from System.Windows.Input import Key, Keyboard, ModifierKeys
NO_MODIFIER = getattr(ModifierKeys, "None")
from System.Windows.Controls import Canvas, TextBlock
from System.Windows.Media import Brushes, Color, DoubleCollection, PenLineCap, SolidColorBrush
from System.Windows.Shapes import Ellipse, Line
from System.Windows.Threading import DispatcherTimer
from pyrevit import forms

from nakhla_tray import geometry as geo
from nakhla_tray import ghost as ghost_mod
from nakhla_tray import pivot as pivot_mod
from nakhla_tray import preview as pv
from nakhla_tray import revit_ops as ro
from nakhla_tray import storage
from nakhla_tray.errors import InputError, TrayError, clean_exception

TOOL = "TrayRouter"
TITLE = "3D Tray Router"
SLOT = "pyNakhla.TrayRouter.window"
XAML_FILE = os.path.join(os.path.dirname(__file__), "ui.xaml")
JUSTIFY = ["Bottom", "Center", "Top"]

DEFAULTS = {
    "type": u"",
    "width": 300.0,
    "height": 100.0,
    "level": u"",
    "offset": 3000.0,
    "justify": u"Bottom",
    "length": 1000.0,
    "angle": 0.0,
    "rise": 0.0,
    "geometry": u"",
    "ghost": True,
    "snap": True,
    "snap_radius": 300.0,
    "pivot_mode": u"Hinge",
    "pangle": 15.0,
    "keep": False,
    "tab": u"Route",
    "yaw": -45.0,
    "pitch": 35.264,
}

# Panel sketch colours (ARGB)
SKETCH = {
    pv.OK: (255, 47, 155, 255),
    pv.WARN: (255, 255, 165, 40),
    pv.NEXT: (255, 63, 210, 110),
    "point": (255, 231, 236, 242),
    "start": (255, 63, 210, 110),
    "label": (255, 140, 153, 171),
    "snap": (255, 200, 120, 255),
    "bad": (255, 229, 83, 75),
}


def argb(key):
    a, r, g, b = SKETCH[key]
    return SolidColorBrush(Color.FromArgb(a, r, g, b))


class ViewRefresher(IExternalEventHandler):
    """Repaints the active view so the ghost follows the panel."""

    def Execute(self, uiapp):
        try:
            if uiapp.ActiveUIDocument is not None:
                uiapp.ActiveUIDocument.RefreshActiveView()
        except Exception:
            pass

    def GetName(self):
        return TITLE + " - refresh"


def fmt_num(value):
    return u"{:g}".format(round(float(value), 2))


class Scheduler(IExternalEventHandler):
    """Runs one job at a time in Revit API context, with full error handling."""

    def __init__(self, window):
        self.window = window
        self.event = None
        self.pending = None
        self.running = False

    def run(self, name, job):
        if self.running or self.pending is not None:
            self.window.set_status(u"Still working on the previous action - wait for it to finish.", "warn")
            return
        self.pending = (name, job)
        try:
            result = self.event.Raise()
        except Exception as error:
            result = None
            storage.log(TOOL, u"Raise failed: {}".format(error))
        if result != ExternalEventRequest.Accepted:
            self.pending = None
            self.window.set_status(u"Revit is busy. Finish the current command (Esc) and try again.", "error")
            return
        self.window.set_busy(True)

    def Execute(self, uiapp):
        if self.pending is None:
            return
        name, job = self.pending
        self.pending = None
        self.running = True
        try:
            job(uiapp)
        except TrayError as error:
            storage.log(TOOL, u"{}: {}".format(name, error.message))
            self.window.show_error(error)
        except Exception as error:
            storage.log(TOOL, u"{} crashed".format(name), exc=True)
            self.window.set_status(
                u"Unexpected error in '{}': {}\nNothing half-finished was kept. "
                u"Details are in the log (Open log).".format(name, clean_exception(error)), "error")
        finally:
            self.running = False
            self.window.set_busy(False)

    def GetName(self):
        return TITLE


class RouterWindow(forms.WPFWindow):
    def __init__(self, uiapp, settings, note):
        forms.WPFWindow.__init__(self, XAML_FILE)
        self.uiapp = uiapp
        self.doc = uiapp.ActiveUIDocument.Document
        self.settings = settings
        self.points = []            # [((x, y, z) mm, source, SnapTarget or None)]
        self.types = []             # [(label, ElementId, fittings_ok, fitting text)]
        self.levels = []            # [(name, ElementId, elevation mm)]
        self.marked = []

        self.scheduler = Scheduler(self)
        self.scheduler.event = ExternalEvent.Create(self.scheduler)

        # previews
        self.yaw = float(settings["yaw"])
        self.pitch = max(-89.0, min(90.0, float(settings["pitch"])))
        self.drag_from = None
        self.size_mm = (300.0, 100.0)          # last valid width / height
        self.refresher = ExternalEvent.Create(ViewRefresher())
        self.ghost = ghost_mod.Ghost(uiapp.ActiveUIDocument, TOOL)
        self.timer = DispatcherTimer()
        self.timer.Interval = TimeSpan.FromMilliseconds(120)
        self.timer.Tick += self.on_timer

        for item in JUSTIFY:
            self.just_cb.Items.Add(item)
        self.reload_lists(self.doc)          # we are in API context while the script runs
        self.width_tb.Text = fmt_num(settings["width"])
        self.height_tb.Text = fmt_num(settings["height"])
        self.offset_tb.Text = fmt_num(settings["offset"])
        self.length_tb.Text = fmt_num(settings["length"])
        self.angle_tb.Text = fmt_num(settings["angle"])
        self.rise_tb.Text = fmt_num(settings["rise"])
        self.snap_cb.IsChecked = bool(settings["snap"])
        self.snap_tb.Text = fmt_num(settings["snap_radius"])
        self.snap_cb.Checked += self.safe(lambda s, a: self.snap_tb.SetValue(UIElement.IsEnabledProperty, True))
        self.snap_cb.Unchecked += self.safe(lambda s, a: self.snap_tb.SetValue(UIElement.IsEnabledProperty, False))
        self.snap_tb.IsEnabled = bool(settings["snap"])
        self.just_cb.SelectedItem = settings["justify"] if settings["justify"] in JUSTIFY else "Bottom"
        self.place_window()

        self.type_cb.SelectionChanged += self.safe(self.on_type)
        self.pick_btn.Click += self.safe(self.on_pick)
        self.add_btn.Click += self.safe(self.on_add_segment)
        self.a0_btn.Click += self.safe(lambda s, a: self.set_angle(0))
        self.a90_btn.Click += self.safe(lambda s, a: self.set_angle(90))
        self.a180_btn.Click += self.safe(lambda s, a: self.set_angle(180))
        self.a270_btn.Click += self.safe(lambda s, a: self.set_angle(270))
        self.undo_btn.Click += self.safe(self.on_undo)
        self.clear_btn.Click += self.safe(self.on_clear)
        self.create_btn.Click += self.safe(self.on_create)
        self.log_btn.Click += self.safe(self.on_log)
        self.Closed += self.on_closed

        # live preview wiring
        self.ghost_cb.IsChecked = bool(settings["ghost"]) and self.ghost.ok
        self.ghost_cb.IsEnabled = self.ghost.ok
        self.ghost_cb.Checked += self.safe(lambda s, a: self.schedule_preview(True))
        self.ghost_cb.Unchecked += self.safe(lambda s, a: self.schedule_preview(True))
        for box in (self.width_tb, self.height_tb, self.length_tb, self.angle_tb, self.rise_tb):
            box.TextChanged += self.safe(lambda s, a: self.schedule_preview())
        self.plan_btn.Click += self.safe(lambda s, a: self.set_view("Plan"))
        self.iso_btn.Click += self.safe(lambda s, a: self.set_view("Iso"))
        self.front_btn.Click += self.safe(lambda s, a: self.set_view("Front"))
        self.preview_cv.MouseLeftButtonDown += self.safe(self.on_drag_start)
        self.preview_cv.MouseMove += self.safe(self.on_drag)
        self.preview_cv.MouseLeftButtonUp += self.safe(self.on_drag_end)
        self.preview_cv.SizeChanged += self.safe(lambda s, a: self.draw_sketch())

        # pivot wiring
        self.target = None
        self.target_rebuild = None
        self.pangle_tb.Text = fmt_num(settings["pangle"])
        self.keep_cb.IsChecked = bool(settings["keep"])
        {pivot_mod.PART: self.mode_part_rb, pivot_mod.ROLL: self.mode_roll_rb}.get(
            settings["pivot_mode"], self.mode_hinge_rb).IsChecked = True
        for rb in (self.mode_hinge_rb, self.mode_part_rb, self.mode_roll_rb):
            rb.Checked += self.safe(self.on_pivot_mode)
        self.target_btn.Click += self.safe(self.on_target)
        self.clear_target_btn.Click += self.safe(lambda s, a: self.clear_target(u"Pivot cleared."))
        self.pick_pivot_btn.Click += self.safe(self.on_pick_pivot)
        self.apply_btn.Click += self.safe(self.on_apply)
        self.pangle_tb.TextChanged += self.safe(lambda s, a: self.schedule_preview())
        self.axis_cb.SelectionChanged += self.safe(lambda s, a: self.schedule_preview(True))
        self.pivot_cb.SelectionChanged += self.safe(lambda s, a: self.schedule_preview(True))
        for btn, delta in ((self.m90_btn, -90), (self.m45_btn, -45), (self.m15_btn, -15),
                           (self.p15_btn, 15), (self.p45_btn, 45), (self.p90_btn, 90)):
            btn.Click += self.safe(lambda s, a, delta=delta: self.nudge_angle(delta))
        self.on_pivot_mode(None, None)

        # window chrome, tabs, keyboard
        self.doc_tb.Text = self.doc.Title
        self.min_btn.Click += self.safe(lambda s, a: setattr(self, "WindowState", WindowState.Minimized))
        self.close_btn.Click += self.safe(lambda s, a: self.Close())
        self.main_tabs.SelectionChanged += self.safe(self.on_tab)
        start_tab = {u"Pivot": self.pivot_tab, u"Report": self.report_tab}.get(settings["tab"], self.route_tab)
        start_tab.IsSelected = True
        self.on_tab(self.main_tabs, None)
        for box in (self.length_tb, self.angle_tb, self.rise_tb):
            box.KeyDown += self.safe(self.on_segment_key)
        self.PreviewKeyDown += self.safe(self.on_window_key)

        self.on_type(None, None)
        self.refresh_route()
        if note:
            self.set_status(note, "warn")
        elif self.ghost.error:
            self.set_status(self.ghost.error, "warn")
        else:
            self.set_status(u"Pick a start point, or pick several points, to begin.")

    # -- safety wrapper for every UI handler -------------------------------------

    def safe(self, handler):
        def wrapped(sender, args):
            try:
                self.clear_marks()
                handler(sender, args)
            except TrayError as error:
                self.show_error(error)
            except Exception as error:
                storage.log(TOOL, u"UI handler failed", exc=True)
                self.set_status(u"Unexpected error: {} (details in the log).".format(
                    clean_exception(error)), "error")
        return wrapped

    # -- status and field marking ---------------------------------------------------

    def brush(self, key):
        try:
            return self.FindResource(key)
        except Exception:
            return Brushes.Gray

    STATUS_LOOK = {
        # kind: (text colour, background, icon colour, Segoe MDL2 glyph)
        "info": ("Text", "Panel2", "Muted", u"\uE946"),
        "ok": ("Text", "GoodSoft", "Good", u"\uE73E"),
        "warn": ("Text", "WarnSoft", "Warn", u"\uE7BA"),
        "error": ("Text", "DangerSoft", "Danger", u"\uEA39"),
    }

    def set_status(self, text, kind="info"):
        fg, bg, icon_fg, glyph = self.STATUS_LOOK.get(kind, self.STATUS_LOOK["info"])
        self.status_tb.Text = text
        self.status_tb.ToolTip = text
        self.status_tb.Foreground = self.brush(fg)
        self.status_bd.Background = self.brush(bg)
        self.status_icon.Text = glyph
        self.status_icon.Foreground = self.brush(icon_fg)

    def set_report(self, text):
        self.report_tb.Text = text
        if not self.report_tab.IsSelected:
            self.report_hdr.Text = u"Report \u25CF"          # dot = new report to read

    def field_control(self, field):
        return {
            "type": self.type_cb, "width": self.width_tb, "height": self.height_tb,
            "level": self.level_cb, "offset": self.offset_tb, "length": self.length_tb,
            "angle": self.angle_tb, "rise": self.rise_tb, "snap": self.snap_tb,
            "pangle": self.pangle_tb, "axis": self.axis_cb, "pivot": self.pivot_cb,
        }.get(field)

    def show_error(self, error):
        self.set_status(error.message, "error")
        control = self.field_control(getattr(error, "field", None))
        if control is not None:
            try:
                control.BorderBrush = self.brush("Danger")
                control.BorderThickness = System_Thickness(2)
                control.Focus()
                self.marked.append(control)
            except Exception:
                pass

    def clear_marks(self):
        for control in self.marked:
            try:
                control.BorderBrush = self.brush("Line")
                control.BorderThickness = System_Thickness(1)
            except Exception:
                pass
        self.marked = []

    def set_busy(self, busy):
        for button in (self.pick_btn, self.add_btn, self.undo_btn, self.clear_btn, self.create_btn,
                       self.target_btn, self.apply_btn, self.pick_pivot_btn):
            button.IsEnabled = not busy
        if not busy:
            # Create is only for routes: off until there are two points
            self.create_btn.IsEnabled = len(self.points) >= 2
            self.pick_pivot_btn.IsEnabled = self.pivot_mode() == pivot_mod.PART

    # -- lists ---------------------------------------------------------------------

    def reload_lists(self, doc):
        """Read tray types and levels. Must run in Revit API context."""
        self.types = []
        for t in ro.tray_types(doc):
            status = ro.fitting_status(doc, t)
            ok = all(name for _, name in status)
            text = u"\n".join(u"{}: {}".format(label, name or u"NOT ASSIGNED") for label, name in status)
            self.types.append((ro.type_label(t), t.Id, ok, text))
        self.levels = [(l.Name, l.Id, ro.level_elevation_mm(l)) for l in ro.levels(doc)]

        self.type_cb.Items.Clear()
        for label, _, ok, _ in self.types:
            self.type_cb.Items.Add(label if ok else label + u"   (no bends)")
        self.level_cb.Items.Clear()
        for name, _, elev in self.levels:
            self.level_cb.Items.Add(u"{}   ({} mm)".format(name, fmt_num(elev)))

        labels = [t[0] for t in self.types]
        if self.settings["type"] in labels:
            self.type_cb.SelectedIndex = labels.index(self.settings["type"])
        else:
            good = [i for i, t in enumerate(self.types) if t[2]]
            self.type_cb.SelectedIndex = good[0] if good else (0 if self.types else -1)
        names = [l[0] for l in self.levels]
        if self.settings["level"] in names:
            self.level_cb.SelectedIndex = names.index(self.settings["level"])
        elif self.levels:
            self.level_cb.SelectedIndex = 0

    def on_type(self, sender, args):
        i = self.type_cb.SelectedIndex
        if i < 0 or i >= len(self.types):
            self.fit_tb.Text = u"No cable tray types in this model." if not self.types else u""
            return
        _, _, ok, text = self.types[i]
        self.fit_tb.Text = text
        self.fit_tb.Foreground = self.brush("Muted" if ok else "Warn")

    # -- reading inputs -------------------------------------------------------------

    def read_tray(self):
        i = self.type_cb.SelectedIndex
        if i < 0 or i >= len(self.types):
            raise InputError(u"Choose a cable tray type.", "type")
        j = self.level_cb.SelectedIndex
        if j < 0 or j >= len(self.levels):
            raise InputError(u"Choose a reference level.", "level")
        width = geo.parse_number(self.width_tb.Text, u"Width", "width", minimum=25, maximum=3000)
        height = geo.parse_number(self.height_tb.Text, u"Height", "height", minimum=10, maximum=1000)
        offset = geo.parse_number(self.offset_tb.Text, u"Offset", "offset", minimum=-100000, maximum=1000000)
        justify = u"{}".format(self.just_cb.SelectedItem or "Bottom")
        return {
            "type_label": self.types[i][0], "type_id": self.types[i][1],
            "level_name": self.levels[j][0], "level_id": self.levels[j][1],
            "level_elev": self.levels[j][2],
            "width": width, "height": height, "offset": offset, "justify": justify,
        }

    def start_z(self, tray):
        """Centre-line height for new picks: the last point's, else Level + Offset."""
        if self.points:
            return self.points[-1][0][2]
        return geo.justified_center_z(tray["level_elev"], tray["offset"], tray["justify"], tray["height"])

    # -- active model guard --------------------------------------------------------

    def active(self, uiapp):
        """(uidoc, doc) for the active model, checked. Runs in API context."""
        uidoc = uiapp.ActiveUIDocument
        doc = ro.check_document(uidoc)
        if not doc.Equals(self.doc):
            self.doc = doc
            self.ghost.set_document(uidoc)
            self.doc_tb.Text = doc.Title
            self.clear_target(None)
            had_route = bool(self.points)
            self.points = []
            self.reload_lists(doc)
            self.on_type(None, None)
            self.refresh_route()
            raise TrayError(
                u"The active model changed to '{}'. Types and levels were reloaded{}. "
                u"Check the settings and try again.".format(
                    doc.Title, u" and the route was cleared" if had_route else u""))
        return uidoc, doc

    # -- route list ----------------------------------------------------------------

    def refresh_route(self):
        self.route_lb.Items.Clear()
        for i, (p, source, snap) in enumerate(self.points):
            line = u"P{:<3} {:<5} X {:>9.0f}  Y {:>9.0f}  Z {:>8.0f}".format(i + 1, source, p[0], p[1], p[2])
            if snap is not None:
                line += u"  @ " + snap.describe()
            self.route_lb.Items.Add(line)
            if i + 1 < len(self.points):
                true_len, plan, ang, rise = geo.describe_segment(p, self.points[i + 1][0])
                self.route_lb.Items.Add(u"   S{}: {:.0f} mm  plan {:.1f} deg  rise {:+.0f}".format(
                    i + 1, true_len, ang, rise))
        if self.points:
            self.route_lb.ScrollIntoView(self.route_lb.Items[self.route_lb.Items.Count - 1])
        n = len(self.points)
        self.count_tb.Text = u"{} point{}".format(n, u"" if n == 1 else u"s")
        self.create_btn.Content = u"Create trays ({} segment{})".format(max(n - 1, 0), u"" if n == 2 else u"s") \
            if n >= 2 else u"Create trays (route needs 2 points)"
        if not self.scheduler.running:
            self.create_btn.IsEnabled = n >= 2
        self.schedule_preview(True)

    # -- live previews -------------------------------------------------------------

    def schedule_preview(self, now=False):
        """Redraw soon (typing) or now (route changed). Typing is debounced."""
        self.timer.Stop()
        if now:
            self.update_previews()
        else:
            self.timer.Start()

    def on_timer(self, sender, args):
        self.timer.Stop()
        try:
            self.update_previews()
        except Exception:
            storage.log(TOOL, u"Preview update failed", exc=True)

    def current_size(self):
        """Width / height for the previews; keeps the last valid values while typing."""
        try:
            w = geo.parse_number(self.width_tb.Text, u"Width", minimum=25, maximum=3000)
            h = geo.parse_number(self.height_tb.Text, u"Height", minimum=10, maximum=1000)
            self.size_mm = (w, h)
        except InputError:
            pass
        return self.size_mm

    def next_point(self):
        """End of the typed segment, or None while the fields are incomplete."""
        if not self.points:
            return None
        try:
            length = geo.parse_number(self.length_tb.Text, u"L", allow_negative=False, maximum=geo.MAX_COORD_MM)
            angle = geo.parse_number(self.angle_tb.Text, u"A", minimum=-360, maximum=360)
            rise = geo.parse_number(self.rise_tb.Text, u"R", minimum=-geo.MAX_COORD_MM, maximum=geo.MAX_COORD_MM)
            return geo.add(self.points[-1][0], geo.segment_delta(length, angle, rise))
        except InputError:
            return None

    def update_previews(self):
        points = [e[0] for e in self.points]
        width, height = self.current_size()
        nxt = self.next_point()
        piv = self.pivot_view()
        self.draw_sketch(points, nxt, width, height, piv)
        if self.ghost.ok:
            boxes = []
            if self.ghost_cb.IsChecked:
                if points:
                    snapped = [i for i, e in enumerate(self.points) if e[2] is not None]
                    boxes.extend(pv.ghost_boxes(points, width, height, nxt, snapped))
                if piv is not None:
                    boxes.extend(pv.pivot_boxes(self.target.segments, self.target.fittings,
                                                piv["origin"], piv["axis"], piv["angle"], piv["bad"]))
            if boxes:
                self.ghost.show_boxes(boxes)
            else:
                self.ghost.clear()
            try:
                self.refresher.Raise()
            except Exception:
                pass

    def set_view(self, name):
        self.yaw, self.pitch = pv.VIEWS[name]
        self.draw_sketch()

    def on_drag_start(self, sender, args):
        if args.ClickCount == 2:
            self.set_view("Iso")
            return
        self.drag_from = args.GetPosition(self.preview_cv)
        self.preview_cv.CaptureMouse()

    def on_drag(self, sender, args):
        if self.drag_from is None:
            return
        pos = args.GetPosition(self.preview_cv)
        self.yaw -= (pos.X - self.drag_from.X) * 0.6
        self.pitch = max(-89.0, min(90.0, self.pitch + (pos.Y - self.drag_from.Y) * 0.6))
        self.drag_from = pos
        self.draw_sketch()

    def on_drag_end(self, sender, args):
        self.drag_from = None
        self.preview_cv.ReleaseMouseCapture()

    def draw_sketch(self, points=None, nxt=None, width=None, height=None, piv="auto"):
        """Draw the route and / or the pivot preview in the panel.

        Route: segments coloured by status, the next typed segment dashed green,
        point numbers, snapped points ringed purple.
        Pivot: the part as it is (grey, dashed), turned (green), the axis
        (orange, dashed) and each edge joint (green = will rejoin, red = will not).
        """
        if points is None:
            points = [e[0] for e in self.points]
            nxt = self.next_point()
            width, height = self.current_size()
        if piv == "auto":
            piv = self.pivot_view()
        cv = self.preview_cv
        cv.Children.Clear()
        w_px, h_px = cv.ActualWidth, cv.ActualHeight
        if w_px < 20 or h_px < 20:
            return
        seg, joint, messages = pv.analyse(points, width, height)
        self.preview_tb.Text = u"\n".join(messages[:4]) if messages else (
            u"{} point(s). Drag to spin.".format(len(points)) if points else u"")
        self.preview_tb.Foreground = self.brush("Warn" if messages else "Muted")

        lines, dots, labels = [], [], []        # 3D primitives, projected below
        for i in range(len(points) - 1):
            lines.append((points[i], points[i + 1], argb(seg[i]), 4.0, False))
        if nxt is not None and points:
            lines.append((points[-1], nxt, argb(pv.NEXT), 2.5, True))
        for j, p in enumerate(points):
            dots.append((p, 4.5 if j in (0, len(points) - 1) else 3.5,
                         argb("start") if j == 0 else argb("point"), None))
            if joint[j] == pv.WARN:
                dots.append((p, 9, None, argb(pv.WARN)))
            if j < len(self.points) and self.points[j][2] is not None:
                dots.append((p, 7, None, argb("snap")))
            if len(points) <= 30:
                labels.append((p, u"P{}".format(j + 1)))
        if piv is not None:
            for a, b, _, _ in self.target.segments:
                lines.append((a, b, argb("label"), 2.0, True))
            for a, b, _, _ in piv["turned"]:
                lines.append((a, b, argb(pv.NEXT), 4.0, False))
            lines.append((piv["axis_a"], piv["axis_b"], argb(pv.WARN), 1.5, True))
            dots.append((piv["origin"], 4.5, argb(pv.WARN), None))
            for p, ok in piv["joints"]:
                dots.append((p, 6, argb(pv.NEXT) if ok else argb("bad"), None))

        if not lines and not dots:
            self._text(u"No route yet - pick a start point, or pick something to pivot.",
                       12, h_px / 2 - 8, argb("label"))
            self._triad(h_px)
            return
        pts3 = [l[0] for l in lines] + [l[1] for l in lines] + [d[0] for d in dots]
        proj = [pv.project(p, self.yaw, self.pitch) for p in pts3]
        to_px = pv.fit([(x, y) for x, y, _ in proj], w_px, h_px, margin=28)

        def px(p):
            x, y, _ = pv.project(p, self.yaw, self.pitch)
            return to_px(x, y)
        for a, b, brush, thick, dashed in lines:
            self._line(px(a), px(b), brush, thick, dashed)
        for p, r, fill, stroke in dots:
            self._dot(px(p), r, fill, stroke)
        placed = []                       # labels on the same spot are joined: "P3/P4"
        for p, text in labels:
            q = px(p)
            for item in placed:
                if abs(item[0][0] - q[0]) < 8 and abs(item[0][1] - q[1]) < 8:
                    item[1].append(text)
                    break
            else:
                placed.append((q, [text]))
        for q, texts in placed:
            self._text(u"/".join(texts), q[0] + 6, q[1] - 16, argb("label"))
        self._triad(h_px)

    def _line(self, a, b, brush, thickness, dashed=False):
        ln = Line()
        ln.X1, ln.Y1, ln.X2, ln.Y2 = a[0], a[1], b[0], b[1]
        ln.Stroke = brush
        ln.StrokeThickness = thickness
        ln.StrokeStartLineCap = PenLineCap.Round
        ln.StrokeEndLineCap = PenLineCap.Round
        if dashed:
            dashes = DoubleCollection()
            dashes.Add(3.0)
            dashes.Add(2.0)
            ln.StrokeDashArray = dashes
        self.preview_cv.Children.Add(ln)

    def _dot(self, c, r, fill, stroke=None):
        el = Ellipse()
        el.Width = el.Height = 2 * r
        if fill is not None:
            el.Fill = fill
        if stroke is not None:
            el.Stroke = stroke
            el.StrokeThickness = 2
        Canvas.SetLeft(el, c[0] - r)
        Canvas.SetTop(el, c[1] - r)
        self.preview_cv.Children.Add(el)

    def _text(self, text, x, y, brush):
        tb = TextBlock()
        tb.Text = text
        tb.FontSize = 10.5
        tb.Foreground = brush
        Canvas.SetLeft(tb, x)
        Canvas.SetTop(tb, y)
        self.preview_cv.Children.Add(tb)

    def _triad(self, h_px):
        origin = (26.0, h_px - 22.0)
        for vec, name, rgb in (((1, 0, 0), u"X", (229, 83, 75)), ((0, 1, 0), u"Y", (63, 210, 110)),
                               ((0, 0, 1), u"Z", (47, 155, 255))):
            x, y, _ = pv.project(vec, self.yaw, self.pitch)
            end = (origin[0] + x * 16, origin[1] - y * 16)
            brush = SolidColorBrush(Color.FromArgb(255, rgb[0], rgb[1], rgb[2]))
            self._line(origin, end, brush, 2)
            self._text(name, end[0] + 2, end[1] - 7, brush)

    def add_point(self, p, source, snap=None):
        p = geo.check_point(p)
        if self.points:
            last = self.points[-1][0]
            seg = geo.length(geo.sub(p, last))
            if seg < geo.SAME_POINT_MM:
                raise TrayError(u"That point is the same as the last point.")
            if seg < geo.MIN_SEGMENT_MM:
                raise TrayError(u"That segment is only {:.1f} mm; the minimum is {:.0f} mm.".format(
                    seg, geo.MIN_SEGMENT_MM), "length")
            if len(self.points) >= 2:
                prev = self.points[-2][0]
                if geo.bend_angle(prev, last, p) > geo.REVERSE_DEG:
                    raise TrayError(u"That segment goes straight back along the previous one. "
                                    u"Change the angle or remove the last point.", "angle")
        self.points.append((tuple(p), source, snap))

    # -- handlers ----------------------------------------------------------------

    def set_angle(self, value):
        self.angle_tb.Text = fmt_num(value)

    def on_pick(self, sender, args):
        tray = self.read_tray()
        z = self.start_z(tray)
        use_snap = bool(self.snap_cb.IsChecked)
        radius = geo.parse_number(self.snap_tb.Text, u"Snap radius", "snap", minimum=10, maximum=5000) \
            if use_snap else 0.0
        self.settings.update({"snap": use_snap, "snap_radius": radius or self.settings["snap_radius"]})

        def job(uiapp):
            uidoc, doc = self.active(uiapp)
            view = ro.check_pick_view(uidoc.ActiveView)
            targets, note = ([], None)
            if use_snap:
                targets, note = ro.collect_snap_targets(doc, view)
            self.set_status(u"Picking in Revit at Z {:.0f} mm{} - press Esc to finish.".format(
                z, u", snapping to {} free MEP end(s) within {:.0f} mm".format(len(targets), radius)
                if use_snap else u""), "warn" if note else "info")
            snapped = []

            def grow(p, snap):
                # every pick shows at once in the panel and as a ghost in the view
                first = not self.points
                self.add_point(p, u"snap" if snap is not None else u"pick", snap)
                if snap is not None:
                    snapped.append(snap)
                    if first and snap.is_tray:
                        self.adopt_size(snap)
                self.refresh_route()
                try:
                    uidoc.RefreshActiveView()
                except Exception:
                    pass

            picked, skipped = ro.pick_points(uidoc, view, z, u"3D Tray Router: pick route points", grow,
                                             targets=targets, radius_mm=radius)
            added = len(picked)
            self.refresh_route()
            snap_text = u" ({} snapped: {})".format(len(snapped), u", ".join(t.describe() for t in snapped[:3])) \
                if snapped else u""
            if skipped:
                self.set_status(u"Added {} point(s){}; skipped {}: {}".format(
                    added, snap_text, len(skipped), skipped[0]), "warn")
            elif note:
                self.set_status(u"Added {} point(s). {}".format(added, note), "warn")
            elif added:
                self.set_status(u"Added {} point(s){}. Pick more, type segments, or Create.".format(
                    added, snap_text), "ok")
            else:
                self.set_status(u"No points picked.")

        self.scheduler.run(u"Pick points", job)

    def adopt_size(self, snap):
        """Starting on an existing tray: use its width, height and type."""
        if snap.width and snap.height:
            self.width_tb.Text = fmt_num(snap.width)
            self.height_tb.Text = fmt_num(snap.height)
        if snap.type_id is not None:
            for i, entry in enumerate(self.types):
                if entry[1] == snap.type_id:
                    self.type_cb.SelectedIndex = i
                    break

    def on_add_segment(self, sender, args):
        if not self.points:
            raise TrayError(u"Pick a start point first - typed segments start from the last point.")
        length = geo.parse_number(self.length_tb.Text, u"Length", "length",
                                  allow_negative=False, maximum=geo.MAX_COORD_MM)
        angle = geo.parse_number(self.angle_tb.Text, u"Plan angle", "angle", minimum=-360, maximum=360)
        rise = geo.parse_number(self.rise_tb.Text, u"Rise", "rise",
                                minimum=-geo.MAX_COORD_MM, maximum=geo.MAX_COORD_MM)
        delta = geo.segment_delta(length, angle, rise)
        p = geo.add(self.points[-1][0], delta)
        self.add_point(p, u"typed")
        self.refresh_route()
        self.settings.update({"length": length, "angle": angle, "rise": rise})
        self.set_status(u"Segment added. {} point(s) in the route.".format(len(self.points)), "ok")

    def on_undo(self, sender, args):
        if not self.points:
            self.set_status(u"The route is already empty.")
            return
        self.points.pop()
        self.refresh_route()
        self.set_status(u"Last point removed.")

    def on_clear(self, sender, args):
        self.points = []
        self.refresh_route()
        self.set_status(u"Route cleared.")

    def on_create(self, sender, args):
        if len(self.points) < 2:
            raise TrayError(u"The route needs at least two points.")
        tray = self.read_tray()
        points = [e[0] for e in self.points]
        start_snap, end_snap = self.points[0][2], self.points[-1][2]
        for i, entry in enumerate(self.points[1:-1]):
            if entry[2] is not None:
                self.set_status(u"Note: P{} is snapped mid-route - it sets the position only.".format(i + 2), "warn")
        self.settings.update({
            "type": tray["type_label"], "level": tray["level_name"], "width": tray["width"],
            "height": tray["height"], "offset": tray["offset"], "justify": tray["justify"],
        })
        storage.save_settings(TOOL, self.settings)

        def job(uiapp):
            uidoc, doc = self.active(uiapp)
            tray_type = doc.GetElement(tray["type_id"])
            level = doc.GetElement(tray["level_id"])
            if tray_type is None:
                raise TrayError(u"The selected tray type no longer exists.", "type")
            report = ro.build_route(doc, points, tray_type, tray["width"], tray["height"], level,
                                    start_snap=start_snap, end_snap=end_snap)
            self.set_report(report.as_text())
            storage.log(TOOL, report.summary())
            if report.count("Failed"):
                ro.select_ids(uidoc, report.problem_ids)
                self.set_status(u"{}. The trays next to each failed bend are selected in Revit. "
                                u"Use Undo to remove the whole route.".format(report.summary()), "warn")
            else:
                ro.select_ids(uidoc, report.created_ids)
                self.set_status(report.summary() + u". One Undo removes it all.",
                                "warn" if report.has_problems else "ok")
            self.points = []
            self.refresh_route()

        self.scheduler.run(u"Create trays", job)

    def on_log(self, sender, args):
        path = storage.log_path(TOOL)
        if not os.path.isfile(path):
            self.set_status(u"No log yet - nothing has gone wrong.")
            return
        os.startfile(path)

    # -- tabs and keys ---------------------------------------------------------------

    def on_tab(self, sender, args):
        # combo boxes inside the tabs raise SelectionChanged too: only react to the tabs
        if args is not None and getattr(args, "OriginalSource", None) is not self.main_tabs:
            return
        if self.route_tab.IsSelected:
            self.create_btn.Visibility, self.apply_btn.Visibility = Visibility.Visible, Visibility.Collapsed
        elif self.pivot_tab.IsSelected:
            self.create_btn.Visibility, self.apply_btn.Visibility = Visibility.Collapsed, Visibility.Visible
        else:
            self.report_hdr.Text = u"Report"

    def on_segment_key(self, sender, args):
        if args.Key in (Key.Enter, Key.Return) and Keyboard.Modifiers == NO_MODIFIER:
            args.Handled = True
            self.on_add_segment(sender, args)

    def on_window_key(self, sender, args):
        if args.Key in (Key.Enter, Key.Return) and Keyboard.Modifiers == ModifierKeys.Control:
            args.Handled = True
            if self.pivot_tab.IsSelected:
                if self.apply_btn.IsEnabled:
                    self.on_apply(sender, args)
            elif self.create_btn.IsEnabled:
                self.on_create(sender, args)

    # -- pivot -----------------------------------------------------------------------

    def pivot_mode(self):
        if self.mode_part_rb.IsChecked:
            return pivot_mod.PART
        if self.mode_roll_rb.IsChecked:
            return pivot_mod.ROLL
        return pivot_mod.HINGE

    def on_pivot_mode(self, sender, args):
        mode = self.pivot_mode()
        self.target_btn.Content = u"Pick hinge bend" if mode == pivot_mod.HINGE else u"Use Revit selection"
        part = mode == pivot_mod.PART
        self.pivot_cb.IsEnabled = part
        self.pick_pivot_btn.IsEnabled = part
        # the pivot choice only exists for Rotate part (hinge = the bend, roll = the tray line)
        show = Visibility.Visible if part else Visibility.Collapsed
        self.pivot_lbl.Visibility = show
        self.pivot_row.Visibility = show
        if self.target is not None and self.target.mode != mode:
            self.clear_target(None)
        hints = {
            pivot_mod.HINGE: u"Pick a bend, then click the side that swings (Esc = the shorter side).",
            pivot_mod.PART: u"Select trays / fittings in Revit, then 'Use Revit selection'.",
            pivot_mod.ROLL: u"Select a riser or sloped tray (or a straight run of them), then 'Use Revit selection'.",
        }
        if self.target is None:
            self.target_tb.Text = hints[mode]

    def set_target(self, target, rebuild, keep_axis=True):
        old_axis = u"{}".format(self.axis_cb.SelectedItem or u"")
        old_pivot = u"{}".format(self.pivot_cb.SelectedItem or u"")
        if self.target is not None and target.picked is None:
            target.picked = self.target.picked
        self.target, self.target_rebuild = target, rebuild
        self.axis_cb.Items.Clear()
        names = [a[0] for a in target.axes]
        for name in names:
            self.axis_cb.Items.Add(name)
        self.axis_cb.SelectedIndex = names.index(old_axis) if keep_axis and old_axis in names else 0
        self.pivot_cb.Items.Clear()
        if target.mode == pivot_mod.PART:
            pivots = [p[0] for p in target.pivots]
            for name in pivots:
                self.pivot_cb.Items.Add(name)
            self.pivot_cb.SelectedIndex = pivots.index(old_pivot) if old_pivot in pivots else 0
        self.target_tb.Text = target.description
        self.target_tb.Foreground = self.brush("Text")
        self.schedule_preview(True)

    def clear_target(self, message):
        self.target, self.target_rebuild = None, None
        self.axis_cb.Items.Clear()
        self.pivot_cb.Items.Clear()
        self.predict_tb.Text = u""
        self.target_tb.Foreground = self.brush("Muted")
        self.on_pivot_mode(None, None)
        self.schedule_preview(True)
        if message:
            self.set_status(message)

    def nudge_angle(self, delta):
        try:
            current = geo.parse_number(self.pangle_tb.Text, u"Angle")
        except InputError:
            current = 0.0
        value = current + delta
        while value > 360:
            value -= 360
        while value < -360:
            value += 360
        self.pangle_tb.Text = fmt_num(value)

    def pivot_params(self):
        """(origin, axis, angle, axis name, pivot name) from the panel. Raises InputError."""
        if self.target is None:
            raise InputError(u"Pick something to pivot first.")
        angle = geo.parse_number(self.pangle_tb.Text, u"Angle", "pangle", minimum=-360, maximum=360)
        axis_name = u"{}".format(self.axis_cb.SelectedItem or u"")
        pivot_name = u"{}".format(self.pivot_cb.SelectedItem or u"") if self.target.mode == pivot_mod.PART else None
        origin, direction = self.target.axis(axis_name, pivot_name)
        return origin, direction, angle, axis_name, pivot_name

    def pivot_view(self):
        """Preview data for the current pivot settings, or None. Also writes the
        joint forecast under the controls."""
        if self.target is None:
            return None
        try:
            origin, direction, angle, _, _ = self.pivot_params()
        except TrayError as error:
            self.predict_tb.Text = error.message
            self.predict_tb.Foreground = self.brush("Warn")
            return None
        blocked = self.target.blockers(direction, angle)
        if blocked:
            self.predict_tb.Text = u"\n".join(blocked)
            self.predict_tb.Foreground = self.brush("Danger")
        predicted = self.target.predict(origin, direction, angle)
        joints, bad, lines = [], [], []
        for n, (b, ok, kind, why) in enumerate(predicted):
            where = b.outside[1] if b.outside is not None else None
            if where is not None:
                joints.append((where, ok))
                if not ok:
                    bad.append(where)
            state = u"will rejoin ({})".format(kind) if ok else u"will NOT rejoin - {}".format(why)
            if ok and why:
                state += u" - " + why
            lines.append(u"Joint {}: {}".format(n + 1, state))
        if not predicted:
            lines.append(u"No joints at the edge - the part turns on its own.")
        failing = len(bad) + sum(1 for b, ok, _, _ in predicted if not ok and b.outside is None)
        folds = any(kind == geo.OVERLAP for _, _, kind, _ in predicted)
        if folds:
            blocked = list(blocked) + [u"Apply will refuse this angle: the trays would fold back over each other."]
        elif failing:
            lines.append(u"Apply will change nothing unless 'Keep result' is ticked." if not self.keep_cb.IsChecked
                         else u"Failed joints will be left as gaps.")
        if self.target.level_roll and not blocked:
            lines.insert(0, u"Level tray: rolled with a temporary slope, then made level again.")
        if blocked:
            self.predict_tb.Text = u"\n".join(blocked + [u""] + lines)
            self.predict_tb.Foreground = self.brush("Danger")
        else:
            self.predict_tb.Text = u"\n".join(lines)
            self.predict_tb.Foreground = self.brush("Warn" if failing else "Good")
        pts = [p for seg in self.target.segments for p in seg[:2]] + [f[0] for f in self.target.fittings]
        reach = max([geo.length(geo.sub(p, origin)) for p in pts] + [1000.0]) * 1.1
        u = geo.unit(direction)
        return {
            "origin": origin, "axis": direction, "angle": angle,
            "turned": pv.turn_segments(self.target.segments, origin, direction, angle),
            "axis_a": geo.add(origin, pv.scale(u, -reach)), "axis_b": geo.add(origin, pv.scale(u, reach)),
            "joints": joints, "bad": bad,
        }

    def on_target(self, sender, args):
        mode = self.pivot_mode()

        def job(uiapp):
            uidoc, doc = self.active(uiapp)
            if mode == pivot_mod.HINGE:
                try:
                    ref = uidoc.Selection.PickObject(ObjectType.Element, pivot_mod.TrayPartFilter(True),
                                                     u"3D Tray Router: pick the cable tray bend to hinge at")
                except OperationCanceledException:
                    self.set_status(u"Hinge pick cancelled.")
                    return
                fitting = doc.GetElement(ref.ElementId)
                swing_id = None
                try:
                    ref2 = uidoc.Selection.PickObject(
                        ObjectType.Element, pivot_mod.TrayPartFilter(False),
                        u"3D Tray Router: click a tray on the side that swings (Esc = the shorter side)")
                    swing_id = ref2.ElementId
                except OperationCanceledException:
                    pass
                fid = fitting.Id
                target = pivot_mod.hinge_target(doc, fitting, doc.GetElement(swing_id) if swing_id else None)

                def rebuild(d, fid=fid, swing_id=swing_id):
                    f = d.GetElement(fid)
                    if f is None:
                        raise TrayError(u"The hinge bend no longer exists - pick it again.")
                    return pivot_mod.hinge_target(d, f, d.GetElement(swing_id) if swing_id else None)
            else:
                ids = list(uidoc.Selection.GetElementIds())
                if not ids:
                    try:
                        refs = uidoc.Selection.PickObjects(ObjectType.Element, pivot_mod.TrayPartFilter(False),
                                                           u"3D Tray Router: select the trays / fittings, then Finish")
                        ids = [r.ElementId for r in refs]
                    except OperationCanceledException:
                        self.set_status(u"Selection cancelled.")
                        return
                make = pivot_mod.part_target if mode == pivot_mod.PART else pivot_mod.roll_target

                def rebuild(d, ids=ids, make=make):
                    elements = [d.GetElement(i) for i in ids]
                    elements = [e for e in elements if e is not None]
                    if not elements:
                        raise TrayError(u"The selected elements no longer exist - select again.")
                    return make(d, elements)
                target = rebuild(doc)
            self.set_target(target, rebuild)
            self.set_status(u"Ready to pivot. Set the axis and angle; the previews show the result.", "ok")

        self.scheduler.run(u"Pick pivot target", job)

    def on_pick_pivot(self, sender, args):
        if self.target is None or self.target.mode != pivot_mod.PART:
            raise TrayError(u"Picked pivots are for 'Rotate part'. Pick the part first.")

        def job(uiapp):
            uidoc, doc = self.active(uiapp)
            try:
                ref = uidoc.Selection.PickObject(ObjectType.PointOnElement,
                                                 u"3D Tray Router: click the pivot point on any element")
            except OperationCanceledException:
                self.set_status(u"Pivot pick cancelled.")
                return
            if ref.GlobalPoint is None:
                raise TrayError(u"That pick has no 3D point - click on an element face.")
            self.target.picked = ro.to_mm(ref.GlobalPoint)
            names = [u"{}".format(i) for i in self.pivot_cb.Items]
            if u"Picked point" in names:
                self.pivot_cb.SelectedIndex = names.index(u"Picked point")
            self.schedule_preview(True)
            self.set_status(u"Pivot set at {}.".format(geo.fmt_point(self.target.picked)), "ok")

        self.scheduler.run(u"Pick pivot point", job)

    def on_apply(self, sender, args):
        origin, direction, angle, axis_name, pivot_name = self.pivot_params()
        keep = bool(self.keep_cb.IsChecked)
        mode = self.target.mode
        picked = self.target.picked
        rebuild = self.target_rebuild
        self.settings.update({"pangle": angle, "keep": keep, "pivot_mode": mode})
        storage.save_settings(TOOL, self.settings)

        def job(uiapp):
            uidoc, doc = self.active(uiapp)
            fresh = rebuild(doc)                       # re-read the model: it may have changed
            fresh.picked = picked
            o, d = fresh.axis(axis_name, pivot_name)
            report = pivot_mod.apply(doc, fresh, o, d, angle, keep)
            self.set_report(report.as_text())
            storage.log(TOOL, report.summary())
            if report.count("Failed"):
                ro.select_ids(uidoc, report.problem_ids)
                self.set_status(report.summary() + u". The elements at the gaps are selected. One Undo reverts it.", "warn")
            else:
                self.set_status(report.summary() + u". One Undo reverts it.", "ok")
            if mode == pivot_mod.HINGE:
                self.clear_target(None)
                self.target_tb.Text = u"Done. The bend was rebuilt - pick it again to swing further."
            else:
                try:
                    self.set_target(rebuild(doc), rebuild)
                except TrayError:
                    self.clear_target(None)

        self.scheduler.run(u"Apply " + mode, job)

    # -- window -------------------------------------------------------------------

    def place_window(self):
        try:
            left, top, width, height = [float(v) for v in self.settings["geometry"].split(",")]
            from System.Windows import SystemParameters
            if (0 <= left < SystemParameters.VirtualScreenWidth - 100 and
                    0 <= top < SystemParameters.VirtualScreenHeight - 100):
                self.WindowStartupLocation = WindowStartupLocation.Manual
                self.Left, self.Top = left, top
                self.Width, self.Height = max(width, 400), max(height, 520)
        except Exception:
            pass                                       # first run or bad value: centre

    def on_closed(self, sender, args):
        try:
            normal = self.WindowState == WindowState.Normal
            bounds = self.RestoreBounds
            self.settings["geometry"] = u"{:.0f},{:.0f},{:.0f},{:.0f}".format(
                self.Left if normal else bounds.Left, self.Top if normal else bounds.Top,
                self.ActualWidth, self.ActualHeight)
        except Exception:
            pass
        try:
            self.settings["ghost"] = bool(self.ghost_cb.IsChecked) or not self.ghost.ok
            self.settings["yaw"], self.settings["pitch"] = self.yaw, self.pitch
            self.settings["pivot_mode"] = self.pivot_mode()
            self.settings["keep"] = bool(self.keep_cb.IsChecked)
            self.settings["tab"] = u"Pivot" if self.pivot_tab.IsSelected else (
                u"Report" if self.report_tab.IsSelected else u"Route")
        except Exception:
            pass
        storage.save_settings(TOOL, self.settings)
        try:
            self.timer.Stop()
        except Exception:
            pass
        # the ghost must never stay in the view after the panel closes
        self.ghost.close()
        try:
            self.refresher.Raise()
        except Exception:
            pass
        for event in (self.scheduler.event, self.refresher):
            try:
                event.Dispose()
            except Exception:
                pass
        try:
            if AppDomain.CurrentDomain.GetData(SLOT) is self:
                AppDomain.CurrentDomain.SetData(SLOT, None)
        except Exception:
            pass


def System_Thickness(value):
    from System.Windows import Thickness
    return Thickness(value)


def main():
    uiapp = __revit__
    if uiapp.ActiveUIDocument is None:
        forms.alert(u"Open a project model first.", title=TITLE)
        return
    try:
        existing = AppDomain.CurrentDomain.GetData(SLOT)
        if existing is not None and existing.IsLoaded:
            existing.Activate()
            return
    except Exception:
        pass
    try:
        ro.check_document(uiapp.ActiveUIDocument)
        settings, note = storage.load_settings(TOOL, DEFAULTS)
        window = RouterWindow(uiapp, settings, note)
        try:
            from System.Windows.Interop import WindowInteropHelper
            WindowInteropHelper(window).Owner = uiapp.MainWindowHandle
        except Exception:
            pass
        AppDomain.CurrentDomain.SetData(SLOT, window)
        window.Show()
    except TrayError as error:
        forms.alert(error.message, title=TITLE, warn_icon=True)
    except BaseException:
        detail = traceback.format_exc()
        storage.log(TOOL, u"Could not open the panel", exc=True)
        forms.alert(u"{} could not open.\n\n{}".format(TITLE, detail[-1500:]),
                    title=TITLE, warn_icon=True)


if __name__ == "__main__":
    main()
