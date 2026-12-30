# -*- coding: utf-8 -*-
"""SLD Manager - the window. It never touches Revit itself: every model action is a job
handed to `run(name, job)`, which script.py executes in Revit's API context."""

import io
import os
import traceback

import clr
for _assembly in ("PresentationCore", "PresentationFramework", "WindowsBase"):
    clr.AddReference(_assembly)

from System import Object
from System.Collections.Generic import List
from System.Windows import (
    FontWeights, Point, SystemParameters, TextTrimming, Thickness, Visibility, WindowStartupLocation,
    WindowState,
)
from System.Windows.Controls import (
    Border, Canvas, CheckBox, ComboBox, ContextMenu, DockPanel, ListBoxItem, MenuItem, Separator, StackPanel,
    TextBlock, TextBox,
)
from System.Windows.Input import Key, Keyboard, ModifierKeys, MouseButton, MouseButtonState
from System.Windows.Media import BrushConverter, DoubleCollection, Matrix, MatrixTransform, PointCollection
from System.Windows.Shapes import Polyline
from pyrevit import forms

import sld_plan as sp

FOLDER = os.path.dirname(os.path.abspath(__file__))
BOX_WIDTH, LINE, HEAD = 230.0, 17.0, 26.0
SHAPES = {                      # style -> (box width, gap between brothers, gap between rows)
    sp.TREE: (BOX_WIDTH, 26.0, 104.0), sp.BUSBAR: (BOX_WIDTH, 26.0, 104.0),
    sp.LEFT: (BOX_WIDTH, 26.0, 175.0), sp.RISER: (BOX_WIDTH, 26.0, 120.0),
    sp.COMPACT: (170.0, 20.0, 76.0)}
NOTE_LINE = 14.5                # height of one line of feeder text
LEVEL_ROOM = 150.0              # riser: room for the level names
MAX_CIRCUITS = 60               # circuits listed in one box
PAN, BOX, PANEL = "pan", "box", "panel"       # what the pressed mouse button does
LARGE = 250                     # panels: start with the main ones only
ALL_LEVELS = u"All levels"
PLAIN = u"(plain box)"
PLAIN_BREAKER = u"(none)"

COLORS = {
    "text": "#FFE7ECF2", "muted": "#FF9AA7B8", "accent": "#FF32C5FF", "line": "#FF5B6B80",
    "box": "#FF232B36", "box_line": "#FF46566B", "link": "#FF20262E", "bad": "#FFE5534B",
    "ok": "#FF3FBF7F", "warn": "#FFFFC857", "old": "#FF6B4A4A", "source": "#FF1D4254",
    "none": "#00000000", "band": "#FF323D4C",
}
_BRUSHES = {}


def brush(name):
    if name not in _BRUSHES:
        item = BrushConverter().ConvertFromString(COLORS[name])
        item.Freeze()
        _BRUSHES[name] = item
    return _BRUSHES[name]


def read_xaml(name):
    texts = []
    for part in (name, "styles.xaml"):
        with io.open(os.path.join(FOLDER, part), "r", encoding="utf-8") as stream:
            texts.append(stream.read())
    return texts[0].replace(u"<!--STYLES-->", texts[1])


def net_list(items):
    result = List[Object]()
    for item in items:
        result.Add(item)
    return result


def text_block(text, color="text", bold=False, size=None):
    block = TextBlock()
    block.Text = text
    block.Foreground = brush(color)
    block.TextTrimming = TextTrimming.CharacterEllipsis
    if bold:
        block.FontWeight = FontWeights.SemiBold
    if size:
        block.FontSize = size
    return block


def list_item(text, tag, color="text", tip=None):
    item = ListBoxItem()
    item.Content = text_block(text, color)
    item.Tag = tag
    item.ToolTip = tip or text
    return item


class SldWindow(forms.WPFWindow):
    def __init__(self, diagram, settings, actions, info=u"", removed=()):
        """actions: object with refresh, select, apply, draw and remember (see script.py).
        removed: Node.mark of the panels the user took out of the SLD."""
        forms.WPFWindow.__init__(self, read_xaml("ui.xaml"), literal_string=True, handle_esc=False)
        self.settings = settings
        self.actions = actions
        self.diagram = diagram
        self.collapsed = set()
        self.expanded = set()           # panels that list their circuits
        self.selected = None
        self.marked = set()             # all selected panels (box or Ctrl+click), selected included
        self.removed = set(removed)
        self.gone = set()               # removed panels and what is fed only through them
        self.only = None                # panels to show, None = all
        self.matches = []
        self.working = False
        self.filling = False
        self.press = None               # (x, y, panel under it) while the button is down
        self.mode = PANEL
        self.dragging = False
        self.movers = set()             # panels being dragged
        self.verdicts = {}              # while dragging: panel -> (verdict, reason)
        self.boxes = {}                 # panel -> Border on the canvas
        self.view = Matrix.Identity
        self.place_window()
        self.links_cb.IsChecked = bool(settings["links"])
        self.style_cb.ItemsSource = net_list([title for _, title in sp.STYLES])
        self.style_cb.SelectedItem = dict(sp.STYLES)[settings["style"]]
        self.wire()
        self.load(diagram, first=True)
        if info:
            self.say(info, "warn")

    def wire(self):
        safe = self.safe
        self.find_tb.TextChanged += safe(lambda s, a: self.find(True))
        self.find_tb.KeyDown += safe(self.on_find_key)
        self.level_cb.SelectionChanged += safe(self.on_level)
        self.style_cb.SelectionChanged += safe(self.on_style)
        self.links_cb.Click += safe(self.on_links)
        self.fit_btn.Click += safe(lambda s, a: self.fit())
        self.expand_btn.Click += safe(lambda s, a: self.set_collapsed(set()))
        self.collapse_btn.Click += safe(lambda s, a: self.set_collapsed(sp.deep_keys(self.diagram, 1)))
        self.refresh_btn.Click += safe(lambda s, a: self.actions.refresh())
        self.remove_btn.Click += safe(self.on_remove)
        self.restore_btn.Click += safe(self.on_restore)
        self.draw_btn.Click += safe(self.on_draw)
        self.pdf_btn.Click += safe(self.on_pdf)
        self.apply_btn.Click += safe(self.on_apply)
        self.clear_btn.Click += safe(self.on_clear)
        self.feed_cb.SelectionChanged += safe(self.on_feed)
        self.source_tb.TextChanged += safe(lambda s, a: self.fill_sources())
        self.source_lb.MouseDoubleClick += safe(lambda s, a: self.feed_from_list())
        self.feed_btn.Click += safe(lambda s, a: self.feed_from_list())
        self.cut_btn.Click += safe(lambda s, a: self.cut())
        self.pending_lb.MouseDoubleClick += safe(self.on_undo_pending)
        self.stage.MouseWheel += safe(self.on_wheel)
        self.stage.MouseDown += safe(self.on_down)
        self.stage.MouseMove += safe(self.on_move)
        self.stage.MouseUp += safe(self.on_up)
        self.stage.LostMouseCapture += safe(lambda s, a: self.stop_drag())
        self.PreviewKeyDown += safe(self.on_key)
        self.ContentRendered += safe(lambda s, a: self.fit())
        self.Closing += self.on_closing

    def safe(self, handler):
        """An error in a handler goes to the status line. In a modeless window it would
        otherwise stop Revit."""
        def wrapped(sender, args):
            try:
                handler(sender, args)
            except Exception as error:
                traceback.print_exc()
                self.say(u"Failed: {}".format(error), "bad")
        return wrapped

    def say(self, text, color="muted"):
        self.status_tb.Text = text
        self.status_tb.Foreground = brush(color)

    def set_working(self, state):
        self.working = state
        for control in (self.refresh_btn, self.draw_btn, self.pdf_btn, self.links_cb):
            control.IsEnabled = not state
        self.show_pending()

    # -- window position ------------------------------------------------------

    def place_window(self):
        try:
            left, top, width, height = [float(v) for v in self.settings["geometry"].split(",")]
        except Exception:
            return                      # first run
        screen_l, screen_t = SystemParameters.VirtualScreenLeft, SystemParameters.VirtualScreenTop
        screen_r = screen_l + SystemParameters.VirtualScreenWidth
        screen_b = screen_t + SystemParameters.VirtualScreenHeight
        if (width >= self.MinWidth and height >= self.MinHeight and left >= screen_l - 20
                and top >= screen_t - 20 and left + 200 <= screen_r and top + 100 <= screen_b):
            self.WindowStartupLocation = WindowStartupLocation.Manual
            self.Left, self.Top, self.Width, self.Height = left, top, width, height

    def on_closing(self, sender, args):
        try:
            if self.diagram.pending and not self.working:
                if not forms.alert(u"{} change(s) are not applied. Close without them?".format(
                        len(self.diagram.pending)), title="SLD Manager", yes=True, no=True):
                    args.Cancel = True
                    return
            if self.WindowState == WindowState.Normal:
                self.settings["geometry"] = u"{:.0f},{:.0f},{:.0f},{:.0f}".format(
                    self.Left, self.Top, self.ActualWidth, self.ActualHeight)
        except Exception:
            traceback.print_exc()       # never keep the window open because of this

    # -- data -------------------------------------------------------------------

    def load(self, diagram, first=False, removed=None):
        """Show a freshly read diagram. removed: given when it is another model."""
        self.diagram = diagram
        known = diagram.nodes
        if removed is not None:
            self.removed = set(removed)
        self.collapsed = set(key for key in self.collapsed if key in known)
        self.expanded = set(key for key in self.expanded if key in known)
        if first:
            self.collapsed = sp.deep_keys(diagram, 1) if len(known) > LARGE else set()
        if self.selected not in known:
            self.selected = None
        chosen = self.level()
        heights = sp.level_heights(diagram)
        levels = [ALL_LEVELS] + sorted((name for name in heights if name), key=lambda name: heights[name])
        self.filling = True
        try:
            self.level_cb.ItemsSource = net_list(levels)
            self.level_cb.SelectedItem = chosen if chosen in levels else ALL_LEVELS
        finally:
            self.filling = False
        self.find(False)
        self.redraw()
        text = u"{} panel(s)".format(len(known))
        lost = sum(1 for key in known if not known[key].link and known[key].system is None)
        if lost:
            text += u", {} without a distribution system (red outline)".format(lost)
        if self.gone:
            text += u", {} removed from the SLD".format(len(self.gone))
        if first and self.collapsed:
            text += u". Large model: only the main panels are open"
        self.say(u". ".join([text] + diagram.notes))

    def level(self):
        value = self.level_cb.SelectedItem
        return None if value in (None, ALL_LEVELS) else u"{}".format(value)

    # -- drawing ----------------------------------------------------------------

    def box_lines(self, key):
        """[(text, colour)] under the name."""
        node = self.diagram.nodes[key]
        compact = self.settings["style"] == sp.COMPACT
        lines = [] if compact else [(text, "muted") for text in node.lines()]
        count = len(node.finals)
        if key in self.expanded:
            lines += [(final.text(), "muted" if final.spare else "text") for final in node.finals[:MAX_CIRCUITS]]
            if count > MAX_CIRCUITS:
                lines.append((u"... and {} more".format(count - MAX_CIRCUITS), "muted"))
        elif count and not compact:
            lines.append((u"{} circuit(s)  \u25BE".format(count), "accent"))
        return lines

    def redraw(self):
        removed = self.removed_keys()
        self.gone = sp.with_branch(self.diagram, removed)
        self.only = sp.visible_for_level(self.diagram, self.level(), self.gone)
        self.marked = set(key for key in self.marked if key in self.diagram.nodes) - self.gone
        if self.selected in self.gone:
            self.selected = None
        self.restore_btn.Content = u"Restore ({})...".format(len(removed)) if removed else u"Restore..."
        self.restore_btn.IsEnabled = bool(removed)
        style = self.settings["style"]
        wide, gap_x, gap_y = SHAPES[style]
        self.plan = sp.layout(
            self.diagram, lambda key: (wide, HEAD + LINE * len(self.box_lines(key)) + 10),
            gap_x, gap_y, self.collapsed, self.only, style=style, note=NOTE_LINE * 4, margin=LEVEL_ROOM)
        if len(self.marked) > 1:                # never change panels the user cannot see
            self.marked &= set(self.plan.boxes)
            if self.selected not in self.marked:
                self.selected = next(iter(self.marked), None)
        children = self.canvas.Children
        children.Clear()
        self.boxes = {}
        for level, y in self.plan.bands:
            self.draw_line([(0, y), (self.plan.width, y)], "band", 1.0)
            title = text_block(level, "muted", True, 13)
            title.MaxWidth = LEVEL_ROOM - 10
            Canvas.SetLeft(title, 0)
            Canvas.SetTop(title, y - 21)
            children.Add(title)
        for edge in sorted(self.plan.edges, key=lambda e: e.pending):
            self.draw_edge(edge)
        for key, bar in self.plan.bars.items():
            self.draw_bar(key, bar)
        for key, place in self.plan.boxes.items():
            self.draw_box(key, place)
        if self.plan.loose:
            title = text_block(u"NOT CONNECTED", "bad", True, 13)
            Canvas.SetLeft(title, 0)
            Canvas.SetTop(title, self.plan.loose_top + 14)
            children.Add(title)
        self.empty_tb.Text = (u"No electrical panels in this model." if not self.diagram.nodes
                              else u"All panels are removed from the SLD. Use Restore to bring them back."
                              if len(self.gone) == len(self.diagram.nodes)
                              else u"No panels to show for this level.")
        self.empty_tb.Visibility = Visibility.Collapsed if self.plan.boxes else Visibility.Visible
        self.paint()
        self.show_details()
        self.show_pending()

    def draw_line(self, points, color, thick, dashes=None):
        shape = Polyline()
        line = PointCollection()
        for x, y in points:
            line.Add(Point(x, y))
        shape.Points = line
        shape.Stroke = brush(color)
        shape.StrokeThickness = thick
        if dashes:
            pattern = DoubleCollection()
            for value in dashes:
                pattern.Add(value)
            shape.StrokeDashArray = pattern
        self.canvas.Children.Add(shape)

    def draw_breaker(self, x, y, color):
        for sign in (1, -1):
            self.draw_line([(x - 4, y - 4 * sign), (x + 4, y + 4 * sign)], color, 1.5)

    def draw_bar(self, key, bar):
        """Busbar style: the busbar at the bottom of a panel and its incoming feeders."""
        x1, x2, y = bar
        self.draw_line([(x1, y), (x2, y)], "text", 4.0)
        for x, edge in self.plan.stems.get(key, ()):
            color = "accent" if edge.pending else "line"
            self.draw_line([(x, self.plan.boxes[key][1]), (x, y)], color, 1.5,
                           (5, 3) if edge.pending or edge.kind == sp.SECOND else None)
            self.draw_breaker(x, y - 14, color)

    def draw_edge(self, edge):
        color = "old" if edge.kind == sp.OLD else "accent" if edge.pending else "line"
        dashes = None
        if edge.pending or edge.kind == sp.SECOND:
            dashes = (2, 3) if edge.kind == sp.OLD else (5, 3)
        self.draw_line(edge.points, color, 2.5 if edge.pending and edge.kind != sp.OLD else 1.5, dashes)
        if edge.kind == sp.OLD:
            return
        style = self.settings["style"]
        node = self.diagram.nodes[edge.child]
        feed = node.feed(edge.slot)
        lines = [u"new feed"] if edge.pending else feed.lines(style == sp.COMPACT)
        if feed.label:
            lines = [feed.label] + lines
        (x1, y1), (x, y) = edge.points[-2:]
        if style == sp.BUSBAR:
            self.draw_breaker(x, y1 + 14, color)
        if not lines:
            return
        block = text_block(u"\n".join(lines), "accent" if edge.pending else "muted", size=10.5)
        high, side = NOTE_LINE * len(lines), edge.side
        left, top = x + 5, y - high - 3
        if side == "right":                     # on the line, second feeds below it
            left = x1 + 5
            block.MaxWidth = max(20.0, x - left - 4)
            top = y + 2 if edge.kind == sp.SECOND else y - high - 2
        else:
            wide, gap_x, _ = SHAPES[style]
            block.MaxWidth = wide / 2.0 + gap_x - 8 if len(node.feeds) == 1 else wide / 4.0
            if side == "up":
                top = y + 3
        Canvas.SetLeft(block, left)
        Canvas.SetTop(block, top)
        self.canvas.Children.Add(block)

    def draw_box(self, key, place):
        x, y, width, height = place
        stack = StackPanel()
        name = self.diagram.label(key)
        if key in self.plan.hidden:
            name += u"   [+{}]".format(self.plan.hidden[key])
        stack.Children.Add(text_block(name, "text", True, 14))
        for text, color in self.box_lines(key):
            block = text_block(text, color, size=11.5)
            block.Height = LINE
            stack.Children.Add(block)
        box = Border()
        box.Child = stack
        box.Width, box.Height = width, height
        box.Padding = Thickness(9 + (width / 2.0 if key in self.plan.bars else 0), 4, 9, 4)
        Canvas.SetLeft(box, x)
        Canvas.SetTop(box, y)
        self.canvas.Children.Add(box)
        self.boxes[key] = box

    def paint(self):
        """Outlines and fading: selection, search, drag verdicts."""
        for key, box in self.boxes.items():
            node = self.diagram.nodes[key]
            open_box = key in self.plan.bars            # drawn as a busbar, no outline of its own
            color, thick, fade = "none" if open_box else "box_line", 1.0, 1.0
            if node.system is None and not node.link:
                color = "bad"
            if key in self.matches:
                color, thick = "warn", 2.0
            if key == self.selected or key in self.marked:
                color, thick = "accent", 2.5
            if self.dragging:
                verdict = self.verdicts.get(key, (sp.NO, u""))[0]
                if key not in self.movers:
                    color, thick, fade = {sp.OK: ("ok", 2.5, 1.0), sp.WARN: ("warn", 2.5, 1.0),
                                          sp.NO: ("box_line", 1.0, 0.35)}[verdict]
            box.Background = brush("none" if open_box else "link" if node.link else "source" if not node.feeds else "box")
            box.BorderBrush = brush(color)
            box.BorderThickness = Thickness(thick)
            box.Opacity = fade

    # -- zoom and pan -------------------------------------------------------------

    def set_view(self, matrix):
        self.view = matrix
        self.canvas.RenderTransform = MatrixTransform(matrix)

    def to_plan(self, point):
        inverse = Matrix(self.view.M11, 0, 0, self.view.M22, self.view.OffsetX, self.view.OffsetY)
        inverse.Invert()
        return inverse.Transform(point)

    def fit(self):
        wide, high = self.stage.ActualWidth - 40, self.stage.ActualHeight - 60
        if wide <= 0 or high <= 0 or not self.plan.boxes:
            return
        scale = max(0.04, min(1.2, wide / max(1.0, self.plan.width), high / max(1.0, self.plan.height)))
        self.set_view(Matrix(scale, 0, 0, scale, 20 + (wide - self.plan.width * scale) / 2.0, 20))

    def center_on(self, key):
        if key not in self.plan.boxes:
            return
        x, y, width, height = self.plan.boxes[key]
        scale = max(self.view.M11, 0.7)
        self.set_view(Matrix(scale, 0, 0, scale, self.stage.ActualWidth / 2.0 - (x + width / 2.0) * scale,
                             self.stage.ActualHeight / 2.0 - (y + height / 2.0) * scale))

    def on_wheel(self, sender, args):
        factor = 1.15 if args.Delta > 0 else 1 / 1.15
        scale = self.view.M11 * factor
        if 0.04 <= scale <= 4.0:
            self.zoom_at(args.GetPosition(self.stage), factor)
        args.Handled = True

    def zoom_at(self, at, factor):
        self.set_view(Matrix(self.view.M11 * factor, 0, 0, self.view.M22 * factor,
                             at.X - (at.X - self.view.OffsetX) * factor,
                             at.Y - (at.Y - self.view.OffsetY) * factor))

    # -- mouse ----------------------------------------------------------------------

    def key_at(self, point):
        spot = self.to_plan(point)
        return self.plan.at(spot.X, spot.Y)

    def on_down(self, sender, args):
        self.stage.Focus()
        at = args.GetPosition(self.stage)
        key = self.key_at(at)
        if args.ChangedButton == MouseButton.Right:
            if key is not None:
                if key not in self.marked:
                    self.pick(key)
                self.open_menu(key)
            args.Handled = True
            return
        if args.ChangedButton == MouseButton.Left and args.ClickCount == 2 and key is not None:
            self.toggle_circuits(key)
            return
        if self.press is not None or args.ChangedButton not in (MouseButton.Left, MouseButton.Middle):
            return                              # another button while one is down
        self.mode = PAN if args.ChangedButton == MouseButton.Middle else PANEL if key is not None else BOX
        self.press = (at.X, at.Y, key if self.mode == PANEL else None)
        self.stage.CaptureMouse()

    def on_move(self, sender, args):
        if self.press is None:
            return
        button = args.MiddleButton if self.mode == PAN else args.LeftButton
        if button != MouseButtonState.Pressed:
            self.stop_drag()
            return
        at = args.GetPosition(self.stage)
        x, y, key = self.press
        if self.mode == PAN:
            self.set_view(Matrix(self.view.M11, 0, 0, self.view.M22,
                                 self.view.OffsetX + at.X - x, self.view.OffsetY + at.Y - y))
            self.press = (at.X, at.Y, None)
        elif self.mode == BOX:
            self.show_band(at)
        else:
            if not self.dragging and abs(at.X - x) + abs(at.Y - y) > 8:
                self.start_drag(key)
            if self.dragging:
                self.show_ghost(at)

    def on_up(self, sender, args):
        if self.press is None or args.ChangedButton != (
                MouseButton.Middle if self.mode == PAN else MouseButton.Left):
            return
        (x, y, key), dragging, movers = self.press, self.dragging, self.movers
        at = args.GetPosition(self.stage)
        target, control = self.key_at(at), bool(Keyboard.Modifiers & ModifierKeys.Control)
        self.stop_drag()
        if self.mode == PAN:
            return
        if self.mode == BOX:
            if abs(at.X - x) + abs(at.Y - y) > 8:
                self.select_box(x, y, at, control)
            elif not control:                   # a click on empty space
                self.pick(None)
        elif not dragging and control:
            self.toggle_mark(key)
        elif not dragging:
            self.pick(key)
            self.actions.select(self.diagram.nodes[key])
        elif target is not None and target not in movers:
            if len(movers) > 1:
                self.feed_many(movers, target)
            else:
                self.drop(key, target)

    def show_band(self, at):
        """Selection box. Dashed from right to left: it also takes the panels it only touches."""
        x, y, _ = self.press
        Canvas.SetLeft(self.band_rc, min(x, at.X))
        Canvas.SetTop(self.band_rc, min(y, at.Y))
        self.band_rc.Width, self.band_rc.Height = abs(at.X - x), abs(at.Y - y)
        dashes = DoubleCollection()
        if at.X < x:
            dashes.Add(4)
            dashes.Add(3)
        self.band_rc.StrokeDashArray = dashes
        self.band_rc.Visibility = Visibility.Visible

    def select_box(self, x, y, at, add):
        one, two = self.to_plan(Point(x, y)), self.to_plan(at)
        found = self.plan.within(one.X, one.Y, two.X, two.Y, at.X < x)
        self.mark(found | self.marked if add else found)

    def start_drag(self, key):
        """Drag one panel, or all selected ones when it is one of them."""
        diagram = self.diagram
        if key not in self.marked or len(self.marked) < 2:
            self.pick(key)
        self.movers = set(self.marked)
        self.verdicts = {}
        if len(self.movers) > 1:
            groups = diagram.together(self.movers)[0]
            below = diagram.below([one for one, _ in groups])
            for other in self.boxes:
                self.verdicts[other] = (
                    (sp.NO, u"It is one of the selected panels") if other in self.movers
                    else self.verdict_many(groups, other, below))
        else:
            feeds = diagram.feeds_map()
            rank = {sp.OK: 0, sp.WARN: 1, sp.NO: 2}
            for other in self.boxes:
                found = [diagram.check(key, feed.slot, other, feeds) for feed in diagram.nodes[key].feeds]
                self.verdicts[other] = (min(found, key=lambda v: rank[v[0]]) if found
                                        else (sp.NO, u"It has no power connector"))
        self.dragging = True
        self.paint()

    def show_ghost(self, at):
        key = self.press[2]
        target = self.key_at(at)
        many = len(self.movers) > 1
        text = u"{} panels".format(len(self.movers)) if many else self.diagram.label(key)
        if target is not None and target != key:
            verdict, reason = self.verdicts.get(target, (sp.NO, u""))
            text += u"  \u2192  {}".format(self.diagram.label(target))
            if reason:
                text += u"\n{}{}".format(u"Not possible: " if verdict == sp.NO else u"Check: ", reason)
        self.ghost_tb.Text = text
        Canvas.SetLeft(self.ghost, at.X + 14)
        Canvas.SetTop(self.ghost, at.Y + 14)
        self.ghost.Visibility = Visibility.Visible

    def stop_drag(self):
        was, self.press = self.dragging, None
        self.dragging, self.verdicts, self.movers = False, {}, set()
        self.ghost.Visibility = self.band_rc.Visibility = Visibility.Collapsed
        if self.stage.IsMouseCaptured:
            self.stage.ReleaseMouseCapture()
        if was:
            self.paint()

    def drop(self, key, target):
        feeds = self.diagram.nodes[key].feeds
        if len(feeds) < 2:
            self.change(key, feeds[0].slot if feeds else 0, target)
            return
        menu = ContextMenu()                    # two feeds: ask which one
        for feed in feeds:
            verdict, reason = self.diagram.check(key, feed.slot, target)
            item = self.menu_item(u"{}: now from {}".format(
                feed.label, self.diagram.label(self.diagram.parent(key, feed.slot))),
                lambda slot=feed.slot: self.change(key, slot, target))
            item.IsEnabled = verdict != sp.NO
            item.ToolTip = reason or None
            menu.Items.Add(item)
        self.show_menu(menu)

    # -- menu -------------------------------------------------------------------------

    def menu_item(self, text, action):
        item = MenuItem()
        item.Header = text.replace(u"_", u"__")    # a single _ would underline the next letter
        item.Click += self.safe(lambda s, a: action())
        return item

    def show_menu(self, menu):
        menu.PlacementTarget = self.stage
        menu.IsOpen = True

    def open_menu(self, key):
        node = self.diagram.nodes[key]
        menu = ContextMenu()
        add = menu.Items.Add
        if key in self.marked and len(self.marked) > 1:
            count = len(self.marked)
            add(self.menu_item(u"Feed {} panels from...".format(count), self.source_tb.Focus))
            cut = self.menu_item(u"Disconnect {} panels".format(count), self.cut)
            cut.IsEnabled = bool(self.connected())
            add(cut)
            add(Separator())
        elif node.feeds and not node.link:
            add(self.menu_item(u"Feed from...", self.source_tb.Focus))
            for feed in node.feeds:
                name = u" {}".format(feed.label.lower()) if feed.label else u""
                if (key, feed.slot) in self.diagram.pending:
                    add(self.menu_item(u"Undo the change of the{} feed".format(name),
                                       lambda slot=feed.slot: self.undo(key, slot)))
                if self.diagram.parent(key, feed.slot) is not None:
                    add(self.menu_item(u"Disconnect{} from {}".format(
                        name, self.diagram.label(self.diagram.parent(key, feed.slot))),
                        lambda slot=feed.slot: self.change(key, slot, None)))
            add(Separator())
        if node.finals:
            add(self.menu_item(u"Hide circuits" if key in self.expanded else u"List circuits",
                               lambda: self.toggle_circuits(key)))
        if self.diagram.feeds_map().get(key):
            add(self.menu_item(u"Expand the panels below" if key in self.collapsed
                               else u"Collapse the panels below", lambda: self.toggle_branch(key)))
        add(self.menu_item(u"Select and show in Revit", lambda: self.actions.select(node, True)))
        add(Separator())
        many = self.marked if key in self.marked else set([key])
        add(self.menu_item(u"Remove from the SLD" if len(many) == 1
                           else u"Remove {} panels from the SLD".format(len(many)),
                           lambda: self.remove(many)))
        self.show_menu(menu)

    def toggle_circuits(self, key):
        if self.diagram.nodes[key].finals:
            self.expanded ^= set([key])
            self.redraw()

    def toggle_branch(self, key):
        self.set_collapsed(self.collapsed ^ set([key]), False)

    def set_collapsed(self, keys, fit=True):
        self.collapsed = keys
        self.redraw()
        if fit:
            self.fit()

    # -- selected panel -----------------------------------------------------------------

    def pick(self, key, center=False):
        self.selected = key
        self.marked = set() if key is None else set([key])
        self.paint()
        self.show_details()
        if center:
            self.center_on(key)

    def toggle_mark(self, key):
        """Ctrl+click: add a panel to the selection or take it out."""
        self.mark(self.marked ^ set([key]), key)

    def mark(self, keys, first=None):
        """Select these panels. first: the one to show when it is among them."""
        self.marked = set(keys)
        if first in self.marked:
            self.selected = first
        elif self.selected not in self.marked:
            self.selected = next((key for key in self.diagram.order if key in self.marked), None)
        self.paint()
        self.show_details()
        self.say(u"{} panel(s) selected.".format(len(self.marked)))

    def pick_from_revit(self, key):
        """The user selected this panel in Revit."""
        if key in self.diagram.nodes and key != self.selected and not self.dragging:
            self.pick(key, key in self.plan.boxes)

    def slot(self):
        node = self.diagram.nodes.get(self.selected)
        index = self.feed_cb.SelectedIndex
        return node.feeds[index].slot if node and 0 <= index < len(node.feeds) else None

    def show_details(self):
        node = self.diagram.nodes.get(self.selected)
        index = max(0, self.feed_cb.SelectedIndex)
        labels = []
        if node is None:
            self.name_tb.Text = u"No panel selected"
            self.detail_tb.Text = u"Click a panel, or drag a box around several. Drag them onto another panel to " \
                                  u"change their source."
        elif len(self.marked) > 1:
            names = [self.diagram.label(key) for key in self.diagram.order if key in self.marked]
            self.name_tb.Text = u"{} panels selected".format(len(names))
            self.detail_tb.Text = u", ".join(names[:8]) + (
                u" and {} more".format(len(names) - 8) if len(names) > 8 else u"")
            labels.append(u"All selected panels")
        else:
            self.name_tb.Text = self.diagram.label(node.key)
            lines = node.lines()
            if node.link:
                lines.append(u"Read-only: open the linked model to change it.")
            elif not node.feeds:
                lines.append(u"No power connector: it can feed panels but cannot be fed.")
            self.detail_tb.Text = u"\n".join(lines)
            for feed in node.feeds:
                source = self.diagram.label(self.diagram.parent(node.key, feed.slot))
                labels.append(u"{}{}".format(feed.label + u": " if feed.label else u"", source))
        self.filling = True
        try:
            self.feed_cb.ItemsSource = net_list(labels)
            self.feed_cb.SelectedIndex = min(index, len(labels) - 1)
        finally:
            self.filling = False
        self.fill_sources()

    def on_feed(self, sender, args):
        if not self.filling:
            self.fill_sources()

    def fill_sources(self):
        """Possible sources of the selected feed, the ones without a remark first."""
        self.source_lb.Items.Clear()
        if len(self.marked) > 1:
            self.fill_sources_many()
            return
        slot, key = self.slot(), self.selected
        editable = slot is not None and not self.diagram.nodes[key].link
        for control in (self.feed_btn, self.source_tb, self.feed_cb):
            control.IsEnabled = editable
        self.cut_btn.IsEnabled = editable and self.diagram.parent(key, slot) is not None
        if not editable:
            return
        text = (self.source_tb.Text or u"").strip().lower()
        feeds, current = self.diagram.feeds_map(), self.diagram.parent(key, slot)
        rows = []
        for other in self.diagram.order:
            if other in (key, current) or other in self.gone or text not in self.diagram.nodes[other].name.lower():
                continue
            verdict, reason = self.diagram.check(key, slot, other, feeds)
            if verdict != sp.NO:
                rows.append((verdict == sp.WARN, other, reason))
        self.show_sources(rows)

    def fill_sources_many(self):
        groups = self.diagram.together(self.marked)[0]
        self.feed_cb.IsEnabled = False
        self.feed_btn.IsEnabled = self.source_tb.IsEnabled = bool(groups)
        self.cut_btn.IsEnabled = bool(self.connected())
        if not groups:
            return
        text = (self.source_tb.Text or u"").strip().lower()
        below, rows = self.diagram.below([key for key, _ in groups]), []
        for other in self.diagram.order:
            if other in self.marked or other in self.gone or text not in self.diagram.nodes[other].name.lower():
                continue
            verdict, reason = self.verdict_many(groups, other, below)
            if verdict != sp.NO:
                rows.append((verdict == sp.WARN, other, reason))
        self.show_sources(rows)

    def show_sources(self, rows):
        """rows: [(has a remark, panel, remark)]"""
        for warn, other, reason in sorted(rows, key=lambda row: row[0]):
            node = self.diagram.nodes[other]
            label = u"{}   {}".format(self.diagram.label(other), node.level)
            self.source_lb.Items.Add(list_item(label, other, "warn" if warn else "text", reason or None))
        if not rows:
            item = list_item(u"No suitable source", None, "muted")
            item.IsEnabled = False
            self.source_lb.Items.Add(item)

    def feed_from_list(self):
        item = self.source_lb.SelectedItem
        if item is None or item.Tag is None:
            self.say(u"Pick a source in the list first.", "warn")
            return
        if len(self.marked) > 1:
            self.feed_many(self.marked, item.Tag)
        else:
            self.change(self.selected, self.slot(), item.Tag)

    # -- panels removed from the SLD (the model is not touched) -------------------------

    def removed_keys(self):
        """Panels the user removed, without the ones that only went along with them."""
        return [key for key in self.diagram.order if self.diagram.nodes[key].mark in self.removed]

    def on_remove(self, sender, args):
        """Menu of what can be removed at once. Only panels of the shown level count."""
        text = (self.find_tb.Text or u"").strip()
        shown = [key for key in self.matches
                 if key not in self.gone and (self.only is None or key in self.only)]
        menu = ContextMenu()
        for title, keys in ((u"Selected panels ({})", set(self.marked)),
                            (u"All panels matching '{}' ({{}})".format(
                                text.replace(u"{", u"{{").replace(u"}", u"}}")) if text
                             else u"All panels matching the Find box ({})", set(shown)),
                            (u"All panels under NOT CONNECTED ({})", set(self.plan.loose))):
            item = self.menu_item(title.format(len(keys)), lambda keys=keys: self.remove(keys))
            item.IsEnabled = bool(keys)
            menu.Items.Add(item)
        self.show_menu(menu)

    def remove(self, keys):
        keys = [key for key in keys if key in self.diagram.nodes and key not in self.gone]
        if not keys:
            self.say(u"Select a panel first.", "warn")
            return
        name, before = self.diagram.label(keys[0]), len(self.gone)
        self.removed |= set(self.diagram.nodes[key].mark for key in keys)
        problem = self.actions.remember(set(self.removed))
        self.redraw()
        below = len(self.gone) - before - len(keys)
        text = (name if len(keys) == 1 else u"{} panels".format(len(keys))) + u" removed from the SLD"
        if below > 0:
            text += u", with {} panel(s) fed only from there".format(below)
        text += u". The model is not changed; use Restore to bring them back."
        waiting = sum(1 for key, _ in self.diagram.pending if key in self.gone)
        if waiting:
            text += u" {} change(s) of removed panels are still in the list to apply.".format(waiting)
        self.say(problem or text, "bad" if problem else "warn" if waiting else "ok")

    def on_restore(self, sender, args):
        rows = []
        for key in self.removed_keys():
            node = self.diagram.nodes[key]
            below = len(sp.with_branch(self.diagram, [key])) - 1
            text = u"   ".join(part for part in (self.diagram.label(key), node.level, node.link) if part)
            rows.append((text + (u"   +{} below".format(below) if below else u""), key))
        dialog = RestoreWindow(rows)
        dialog.Owner = self
        dialog.ShowDialog()
        if dialog.chosen:
            self.restore(dialog.chosen)

    def restore(self, keys):
        self.removed -= set(self.diagram.nodes[key].mark for key in keys)
        problem = self.actions.remember(set(self.removed))
        self.redraw()
        hidden = sum(1 for key in keys if key in self.gone)
        text = u"{} panel(s) back in the SLD.".format(len(keys) - hidden)
        if hidden:
            text += u" {} stay hidden: the panel that feeds them is still removed.".format(hidden)
        self.say(problem or text, "bad" if problem else "warn" if hidden else "ok")

    # -- changes --------------------------------------------------------------------------

    def change(self, key, slot, target):
        if self.working or key is None:
            return
        verdict, reason = self.diagram.set(key, slot, target)
        name = self.diagram.label(key)
        if verdict == sp.NO:
            self.say(u"{}: {}".format(name, reason), "bad")
            return
        self.redraw()
        text = u"{} \u2192 {}. Not in Revit yet: click Apply.".format(name, self.diagram.label(target))
        self.say(text + (u" Check: {}".format(reason) if reason else u""), "warn" if reason else "accent")

    # -- changes of several panels ----------------------------------------------------------

    def refused(self, bad):
        """Text for [(key, reason)]."""
        return u"{} not possible ({}: {})".format(len(bad), self.diagram.label(bad[0][0]), bad[0][1])

    def verdict_many(self, groups, target, below):
        """(verdict, reason) for feeding the selected panels from target."""
        good, bad, remarks = self.diagram.check_many(groups, target, below)
        if not good:
            return sp.NO, bad[0][1] if bad else u"None of the selected panels can get another source"
        reasons = remarks + ([self.refused(bad)] if bad else [])
        return (sp.WARN, u"; ".join(reasons)) if reasons else (sp.OK, u"")

    def connected(self):
        """[(key, [slots])] of the selected panels that have a source."""
        found = []
        for key in self.diagram.order:
            node = self.diagram.nodes[key]
            slots = [] if key not in self.marked or node.link else [
                feed.slot for feed in node.feeds if self.diagram.parent(key, feed.slot) is not None]
            if slots:
                found.append((key, slots))
        return found

    def cut(self):
        """Disconnect button: the shown feed of one panel, or all selected panels."""
        if len(self.marked) < 2:
            self.change(self.selected, self.slot(), None)
        else:
            self.choose_feeds(self.connected(), lambda items: self.change_many(items, None), True)

    def feed_many(self, keys, target):
        groups, along, fixed = self.diagram.together(keys)
        notes = []
        if along:
            notes.append(u"{} stay under their selected source".format(len(along)))
        if fixed:
            notes.append(u"{} cannot be fed (no power connector, or in a link)".format(len(fixed)))
        self.choose_feeds(groups, lambda items: self.change_many(items, target, notes), False)

    def choose_feeds(self, groups, action, everything):
        """Run action([(key, slot)]). Asks which feed when a panel has several.
        everything: offer all feeds at once."""
        several = [(key, slots) for key, slots in groups if len(slots) > 1]
        if not several:
            action([(key, slots[0]) for key, slots in groups])
            return
        menu = ContextMenu()
        title = self.menu_item(u"{} selected panel(s) have more than one feed. Change:".format(len(several)), None)
        title.IsEnabled = False
        menu.Items.Add(title)
        if everything:
            menu.Items.Add(self.menu_item(u"All feeds", lambda: action(
                [(key, slot) for key, slots in groups for slot in slots])))
        for at in range(max(len(slots) for _, slots in several)):
            names = []
            for key, slots in several:
                name = self.diagram.nodes[key].feed(slots[at]).label if at < len(slots) else u""
                if name and name not in names:
                    names.append(name)
            items = [(key, slot) for key, slots in groups
                     for slot in (slots[at:at + 1] if len(slots) > 1 else slots)]
            menu.Items.Add(self.menu_item(u"Only: {}".format(u" / ".join(names) or u"feed {}".format(at + 1)),
                                          lambda items=items: action(items)))
        self.show_menu(menu)

    def change_many(self, items, target, notes=()):
        """Plan one change per feed [(key, slot)]. What is not possible is left as it is and told."""
        if self.working:
            return
        good, bad, remarks = self.diagram.check_many([(key, [slot]) for key, slot in items], target)
        done = 0
        for key, slot in good:
            before = self.diagram.parent(key, slot)
            verdict, reason = self.diagram.set(key, slot, target)
            if verdict == sp.NO:
                bad.append((key, reason))
            elif before != target:
                done += 1
        self.redraw()
        warnings = remarks + ([self.refused(bad)] if bad else [])
        text = u"{} feed(s) \u2192 {}. Not in Revit yet: click Apply.".format(
            done, self.diagram.label(target)) if done else u"Nothing to change."
        if warnings:
            text += u" Check: {}.".format(u"; ".join(warnings))
        if notes:
            text += u" {}.".format(u"; ".join(notes))
        self.say(text, "warn" if warnings or not done else "accent")

    def undo(self, key, slot):
        if self.diagram.clear(key, slot):
            self.redraw()
            self.say(u"Change undone.")
        else:
            self.say(u"Undo the changes that depend on this one first: it would make a loop.", "bad")

    def on_undo_pending(self, sender, args):
        item = self.pending_lb.SelectedItem
        if item is not None and not self.working:
            self.undo(*item.Tag)

    def on_clear(self, sender, args):
        self.diagram.clear_all()
        self.redraw()
        self.say(u"All changes cleared.")

    def show_pending(self):
        self.pending_lb.Items.Clear()
        for move in self.diagram.moves():
            name = self.diagram.label(move.key)
            if move.feed.label:
                name += u" ({})".format(move.feed.label)
            old = move.feed.parent if move.feed.parent in self.diagram.nodes else None
            self.pending_lb.Items.Add(list_item(u"{}: {} \u2192 {}".format(
                name, self.diagram.label(old), self.diagram.label(move.target)), (move.key, move.slot)))
        count = len(self.diagram.pending)
        self.pending_tb.Text = u"Changes to apply: {}".format(count)
        self.apply_btn.IsEnabled = self.clear_btn.IsEnabled = bool(count) and not self.working

    def on_apply(self, sender, args):
        self.actions.apply()

    # -- toolbar -----------------------------------------------------------------------------

    def find(self, move):
        text = (self.find_tb.Text or u"").strip().lower()
        self.matches = [key for key in self.diagram.order
                        if text and text in self.diagram.nodes[key].name.lower()]
        if move:
            self.paint()
            shown = [key for key in self.matches if key in self.plan.boxes]
            if shown:
                self.center_on(shown[0])
            if text:
                hidden = len(self.matches) - len(shown)
                self.say(u"{} match(es){}".format(len(self.matches), u", {} removed, in collapsed branches or "
                         u"on other levels".format(hidden) if hidden else u""))

    def on_find_key(self, sender, args):
        if args.Key != Key.Enter:
            return
        shown = [key for key in self.matches if key in self.plan.boxes]
        if shown:
            at = shown.index(self.selected) + 1 if self.selected in shown else 0
            self.pick(shown[at % len(shown)], True)
        args.Handled = True

    def on_level(self, sender, args):
        if not self.filling:
            self.redraw()
            self.fit()

    def on_style(self, sender, args):
        self.settings["style"] = sp.STYLES[self.style_cb.SelectedIndex][0]
        self.redraw()
        self.fit()

    def on_links(self, sender, args):
        self.settings["links"] = bool(self.links_cb.IsChecked)
        self.actions.refresh()

    def can_draw(self):
        if self.diagram.pending:
            self.say(u"Apply or clear the changes first: the drawing shows what is in Revit.", "warn")
            return False
        if not self.plan.boxes:
            self.say(u"There is nothing to draw.", "warn")
            return False
        return True

    def on_draw(self, sender, args):
        if self.can_draw():
            self.actions.draw(self.only, set(self.plan.hidden))

    def on_pdf(self, sender, args):
        if self.can_draw():
            self.actions.pdf(self.only, set(self.plan.hidden))

    def on_key(self, sender, args):
        if args.Key == Key.Escape and self.press is not None and self.mode != PAN:
            self.stop_drag()
            args.Handled = True
        elif args.Key == Key.Delete and self.stage.IsKeyboardFocusWithin and self.press is None:
            args.Handled = True             # only in the diagram: text boxes keep their own Delete
            self.remove(self.marked)


class RestoreWindow(forms.WPFWindow):
    """List of the removed panels. `chosen` holds the ones to bring back."""
    def __init__(self, rows):
        forms.WPFWindow.__init__(self, read_xaml("ui_restore.xaml"), literal_string=True)
        self.chosen = []
        for text, key in rows:
            self.panels_lb.Items.Add(list_item(text, key))
        self.panels_lb.MouseDoubleClick += lambda s, a: self.finish(self.panels_lb.SelectedItems)
        self.restore_btn.Click += lambda s, a: self.finish(self.panels_lb.SelectedItems)
        self.all_btn.Click += lambda s, a: self.finish(self.panels_lb.Items)

    def finish(self, items):
        self.chosen = [item.Tag for item in items]
        if self.chosen:
            self.Close()
        else:
            self.error_tb.Text = u"Select panels in the list first."


class RowsWindow(forms.WPFWindow):
    """Dialog with rows of a title and a control."""
    def add_row(self, title, control):
        row = DockPanel()
        row.Margin = Thickness(0, 0, 0, 6)
        label = text_block(title, "muted")
        label.Width = 215
        row.Children.Add(label)
        row.Children.Add(control)
        self.rows.Children.Add(row)

    def add_combo(self, title, items, chosen, default):
        box = ComboBox()
        box.ItemsSource = net_list(items)
        box.SelectedItem = chosen if chosen in items else default
        self.add_row(title, box)
        return box

    def add_check(self, title, text, state):
        box = CheckBox()
        box.Content = text
        box.IsChecked = bool(state)
        self.add_row(title, box)
        return box


class PdfWindow(RowsWindow):
    """What the PDF shows and its page."""
    def __init__(self, settings, contents, papers, orientations, blocks, sheet, has_view):
        """sheet: number of the sheet that already holds the SLD, or None."""
        forms.WPFWindow.__init__(self, read_xaml("ui_pdf.xaml"), literal_string=True)
        self.settings = settings
        self.accepted = False
        self.contents, self.papers, self.orientations = contents, papers, orientations
        self.has_view, self.sheet = has_view, sheet
        self.content_cb = self.choice(u"Content", contents, settings["pdf_content"])
        self.paper_cb = self.choice(u"Page", papers, settings["pdf_paper"])
        self.side_cb = self.choice(u"Orientation", orientations, settings["pdf_orientation"])
        self.block_cb = self.add_combo(u"Title block", blocks, settings["pdf_title_block"],
                                       blocks[1] if len(blocks) > 1 else blocks[0])
        self.open_cb = self.add_check(u"Afterwards", u"Open the PDF", settings["pdf_open"])
        for box in (self.content_cb, self.paper_cb):
            box.SelectionChanged += lambda s, a: self.update()
        self.export_btn.Click += lambda s, a: self.finish()
        self.cancel_btn.Click += lambda s, a: self.Close()
        self.update()

    def choice(self, title, pairs, key):
        names = dict(pairs)
        return self.add_combo(title, [name for _, name in pairs], names.get(key), pairs[0][1])

    def content(self):
        return self.contents[self.content_cb.SelectedIndex][0]

    def update(self):
        content = self.content()
        self.block_cb.IsEnabled = content == "sheet" and self.sheet is None
        self.side_cb.IsEnabled = self.papers[self.paper_cb.SelectedIndex][0] != "actual"
        self.export_btn.IsEnabled = content != "view" or self.has_view
        if content == "window":
            text = (u"One page per main source." if self.settings["pdf_per_source"] else
                    u"One page.") + u" Shift-Click the tool to change that. The Revit model is not changed."
        elif content == "view":
            text = (u"The drafting view with anything you added to it, on one page." if self.has_view else
                    u"There is no SLD drafting view yet: use Draw in Revit first.")
        elif self.sheet:
            text = u"Redraws the SLD view and exports sheet {}, where it is placed.".format(self.sheet)
        else:
            text = u"Draws the SLD view, places it on a new sheet and exports that. The sheet stays in the model."
        self.info_tb.Text = text

    def finish(self):
        self.settings["pdf_content"] = self.content()
        self.settings["pdf_paper"] = self.papers[self.paper_cb.SelectedIndex][0]
        self.settings["pdf_orientation"] = self.orientations[self.side_cb.SelectedIndex][0]
        self.settings["pdf_title_block"] = u"{}".format(self.block_cb.SelectedItem)
        self.settings["pdf_open"] = bool(self.open_cb.IsChecked)
        self.accepted = True
        self.Close()


class SettingsWindow(RowsWindow):
    """Shift-Click. `answer` is None, "save" or "test"."""
    def __init__(self, settings):
        forms.WPFWindow.__init__(self, read_xaml("ui_settings.xaml"), literal_string=True)
        self.answer = None
        self.pages_cb = self.add_check(u"PDF pages", u"One page per main source", settings["pdf_per_source"])
        self.save_btn.Click += lambda s, a: self.finish("save")
        self.test_btn.Click += lambda s, a: self.finish("test")
        self.cancel_btn.Click += lambda s, a: self.Close()

    def finish(self, answer):
        self.answer = answer
        self.Close()


class DrawWindow(RowsWindow):
    """Symbols, text type and scale of the drafting view."""
    def __init__(self, settings, roles, symbols, texts, default_text, old_view):
        forms.WPFWindow.__init__(self, read_xaml("ui_draw.xaml"), literal_string=True)
        self.settings = settings
        self.accepted = False
        self.info_tb.Text = (u"Updates the view '{}'.".format(old_view) if old_view
                             else u"Creates a new drafting view.")
        self.info_tb.Text += u" Style: {}, as chosen in the SLD window.".format(
            dict(sp.STYLES)[settings["style"]])
        self.symbol_cbs = {}
        for key, title in roles:
            none = PLAIN_BREAKER if key == "breaker" else PLAIN
            box = self.add_combo(title, [none] + symbols, settings["symbols"].get(key), none)
            self.symbol_cbs[key] = (box, none)
        self.text_cb = self.add_combo(u"Text type", texts, settings["text_type"], default_text)
        self.color_cb = self.add_check(u"Colours", u"Normal feeders blue, emergency red", settings["colors"])
        self.scale_tb = None
        if not old_view:
            self.scale_tb = TextBox()
            self.scale_tb.Text = u"{}".format(settings["scale"])
            self.add_row(u"View scale  1 :", self.scale_tb)
        self.draw_btn.Click += self.on_draw
        self.cancel_btn.Click += lambda s, a: self.Close()

    def on_draw(self, sender, args):
        if self.scale_tb is not None:
            try:
                scale = int(self.scale_tb.Text)
            except ValueError:
                scale = 0
            if not 1 <= scale <= 24000:
                self.error_tb.Text = u"The scale is a whole number, 1 to 24000."
                return
            self.settings["scale"] = scale
        chosen = {}
        for key, (box, none) in self.symbol_cbs.items():
            if box.SelectedItem not in (None, none):
                chosen[key] = u"{}".format(box.SelectedItem)
        self.settings["symbols"] = chosen
        self.settings["colors"] = bool(self.color_cb.IsChecked)
        self.settings["text_type"] = u"{}".format(self.text_cb.SelectedItem or u"")
        self.accepted = True
        self.Close()
