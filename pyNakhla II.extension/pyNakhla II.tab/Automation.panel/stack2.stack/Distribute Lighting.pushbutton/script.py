# -*- coding: utf-8 -*-
"""Distribute lighting fixtures as a rectangle array (x - 2x).

pyRevit / IronPython 2.7 & CPython 3, Revit 2023-2027.
"""

__title__ = "Distribute\nLighting"
__author__ = "Mina Nabil Nakhla"
__doc__ = """Place lighting fixtures and devices (electrical, fire alarm, data,
security, communication, ...) as a rectangle array using the x - 2x rule:
x from each edge, 2x between them.

Select one existing fixture / device to copy (type, offset, parameters),
or pick a type from the list when nothing is selected.

Pick two opposite corners, then type the angle from the X axis and the
counts. A preview of the result is drawn before anything is placed.

Face-based families are hosted on the ceiling found straight above each
point (this model or linked models). Shift+Click for settings.
Esc cancels; one Undo reverts everything.
"""

from Autodesk.Revit.DB import ElementId, Transaction, TransactionGroup
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.UI.Selection import ObjectSnapTypes
from System.Collections.Generic import List
from pyrevit import forms

import light_core as core


TITLE = core.TITLE
CANVAS_W = 440
CANVAS_H = 300


class Cancelled(Exception):
    """The options dialog was closed without placing."""


OPTIONS_XAML = """
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="Distribute Lighting"
        Width="490" SizeToContent="Height" ResizeMode="NoResize"
        WindowStartupLocation="CenterScreen" ShowInTaskbar="False">
    <StackPanel Margin="14">
        <TextBlock x:Name="fixture_tb" TextWrapping="Wrap" FontWeight="SemiBold" Margin="0,0,0,8"/>
        <Grid>
            <Grid.ColumnDefinitions>
                <ColumnDefinition Width="210"/><ColumnDefinition Width="*"/>
            </Grid.ColumnDefinitions>
            <Grid.RowDefinitions>
                <RowDefinition/><RowDefinition/><RowDefinition/><RowDefinition/>
            </Grid.RowDefinitions>
            <TextBlock Grid.Row="0" Text="Angle from X axis (degrees):" VerticalAlignment="Center"/>
            <TextBox x:Name="angle_tb" Grid.Row="0" Grid.Column="1" Margin="0,2"
                     ToolTip="Rotation of the rectangle and the fixtures, counter-clockwise from X."/>
            <TextBlock Grid.Row="1" Text="Fixtures along (angle direction):" VerticalAlignment="Center"/>
            <TextBox x:Name="n_tb" Grid.Row="1" Grid.Column="1" Margin="0,2"/>
            <TextBlock Grid.Row="2" Text="Fixtures across:" VerticalAlignment="Center"/>
            <TextBox x:Name="m_tb" Grid.Row="2" Grid.Column="1" Margin="0,2"/>
            <CheckBox x:Name="spacing_cb" Grid.Row="3" Content="Use max spacing 2x (mm):"
                      VerticalAlignment="Center"/>
            <TextBox x:Name="spacing_tb" Grid.Row="3" Grid.Column="1" Margin="0,2"/>
        </Grid>
        <TextBlock Text="Preview" FontWeight="SemiBold" Margin="0,10,0,4"/>
        <Border BorderBrush="#FF9AA5B1" BorderThickness="1" Background="#FFFBFCFD">
            <Canvas x:Name="sketch" Width="440" Height="300" ClipToBounds="True"/>
        </Border>
        <TextBlock x:Name="preview_tb" TextWrapping="Wrap" Margin="0,6,0,0"/>
        <StackPanel Orientation="Horizontal" HorizontalAlignment="Right" Margin="0,12,0,0">
            <Button x:Name="cancel_btn" Content="Cancel" Width="84" Margin="0,0,8,0" IsCancel="True"/>
            <Button x:Name="ok_btn" Content="Place" Width="84" IsDefault="True"/>
        </StackPanel>
    </StackPanel>
</Window>
"""


# --------------------------------------------------------------------------
# Picking
# --------------------------------------------------------------------------

def snap_types():
    try:
        return (ObjectSnapTypes.Endpoints | ObjectSnapTypes.Midpoints
                | ObjectSnapTypes.Intersections | ObjectSnapTypes.Perpendicular
                | ObjectSnapTypes.Nearest | ObjectSnapTypes.Points)
    except Exception:
        return None


SNAPS = snap_types()


def pick(uidoc, prompt):
    if SNAPS is not None:
        try:
            return uidoc.Selection.PickPoint(SNAPS, prompt)
        except OperationCanceledException:
            raise
        except Exception:
            pass
    return uidoc.Selection.PickPoint(prompt)


class Guides(object):
    """Temporary dashed detail lines, removed before placing."""

    def __init__(self, doc, uidoc, view):
        self.doc, self.uidoc, self.view = doc, uidoc, view
        self.ids = []
        self.style = core.find_dashed_style(doc)

    def show(self, guides):
        transaction = Transaction(self.doc, "Lighting guides")
        transaction.Start()
        try:
            core.delete_ids(self.doc, self.ids)
            self.ids = core.draw_guides(self.doc, self.view, guides, self.style)
            transaction.Commit()
        except Exception:
            if transaction.HasStarted() and not transaction.HasEnded():
                transaction.RollBack()
            self.ids = []
        try:
            self.uidoc.RefreshActiveView()
        except Exception:
            pass


def pick_corners(uidoc, guides, angle_deg):
    first = pick(uidoc, "Distribute Lighting: pick the first corner")
    u = core.direction(angle_deg)
    guides.show([(first, u), (first, core.XYZ(-u.Y, u.X, 0.0))])
    second = pick(uidoc, "Distribute Lighting: pick the opposite corner")
    return first, second


# --------------------------------------------------------------------------
# Preview drawing
# --------------------------------------------------------------------------

def _mm(feet):
    return u"{:,.0f}".format(abs(feet) * core.FT_TO_MM)


class Sketch(object):
    """Draws the layout on a WPF Canvas, fitted to its size (plan: Y up)."""

    MARGIN = 26.0

    def __init__(self, canvas):
        from System.Windows.Media import BrushConverter
        self.canvas = canvas
        convert = BrushConverter()

        def brush(code):
            return convert.ConvertFromString(code)

        self.room_fill = brush("#FFEEF2F6")
        self.room_line = brush("#FF5B6B7C")
        self.light_fill = brush("#FFFFC83C")
        self.light_line = brush("#FF8A6100")
        self.dim = brush("#FF1D8FB3")
        self.axis = brush("#FFB0B8C1")
        self.text = brush("#FF2B3440")
        self.warn = brush("#FFB03A2E")

    # -- primitives -------------------------------------------------------
    def _point(self, p):
        from System.Windows import Point
        return Point(self.ox + (p.X - self.min_x) * self.scale,
                     self.oy + (self.max_y - p.Y) * self.scale)

    def _line(self, a, b, brush, width=1.0, dashed=False):
        from System.Windows.Shapes import Line
        line = Line()
        line.X1, line.Y1, line.X2, line.Y2 = a.X, a.Y, b.X, b.Y
        line.Stroke = brush
        line.StrokeThickness = width
        if dashed:
            from System.Windows.Media import DoubleCollection
            dashes = DoubleCollection()
            dashes.Add(4.0)
            dashes.Add(3.0)
            line.StrokeDashArray = dashes
        self.canvas.Children.Add(line)

    def _text(self, at, text, brush, size=10.0, center=True):
        from System.Windows.Controls import Canvas, TextBlock
        block = TextBlock()
        block.Text = text
        block.FontSize = size
        block.Foreground = brush
        width = len(text) * size * 0.55
        Canvas.SetLeft(block, at.X - (width / 2.0 if center else 0.0))
        Canvas.SetTop(block, at.Y - size * 0.7)
        self.canvas.Children.Add(block)

    def _polygon(self, points, fill, stroke):
        from System.Windows.Shapes import Polygon
        from System.Windows.Media import PointCollection
        polygon = Polygon()
        collection = PointCollection()
        for p in points:
            collection.Add(self._point(p))
        polygon.Points = collection
        polygon.Fill = fill
        polygon.Stroke = stroke
        polygon.StrokeThickness = 1.5
        self.canvas.Children.Add(polygon)

    def _fixture(self, p, direction):
        from System.Windows.Controls import Canvas
        from System.Windows.Shapes import Ellipse
        from System.Windows import Point
        center = self._point(p)
        radius = 5.0
        dot = Ellipse()
        dot.Width = dot.Height = radius * 2
        dot.Fill = self.light_fill
        dot.Stroke = self.light_line
        dot.StrokeThickness = 1.0
        Canvas.SetLeft(dot, center.X - radius)
        Canvas.SetTop(dot, center.Y - radius)
        self.canvas.Children.Add(dot)
        # fixture X direction (screen Y points down)
        tip = Point(center.X + direction.X * 10.0, center.Y - direction.Y * 10.0)
        tail = Point(center.X - direction.X * 10.0, center.Y + direction.Y * 10.0)
        self._line(tail, tip, self.light_line, 1.2)

    # -- chain dimension --------------------------------------------------
    def _chain(self, start, axis, length, count, outward, offset):
        """Ticks at 0, each fixture and the far edge, offset outside the rectangle."""
        ticks = [0.0] + core.distribute(length, count) + [length]
        shift = outward.Multiply(offset)
        world = [start.Add(axis.Multiply(t)).Add(shift) for t in ticks]
        screen = [self._point(p) for p in world]
        self._line(screen[0], screen[-1], self.dim, 1.0)
        from System.Windows import Point
        out_x, out_y = outward.X, -outward.Y
        for s, w in zip(screen, world):
            self._line(Point(s.X - out_x * 4, s.Y - out_y * 4),
                       Point(s.X + out_x * 4, s.Y + out_y * 4), self.dim, 1.0)
        step = abs(length) / count
        labels = []
        for index in range(len(screen) - 1):
            edge = index == 0 or index == len(screen) - 2
            labels.append(u"x" if edge else u"2x")
        # label every segment when there is room, else only the first two
        room = abs(screen[1].X - screen[0].X) + abs(screen[1].Y - screen[0].Y)
        show = range(len(labels)) if room > 26 else range(min(2, len(labels)))
        for index in show:
            a, b = screen[index], screen[index + 1]
            mid = Point((a.X + b.X) / 2.0 + out_x * 9, (a.Y + b.Y) / 2.0 + out_y * 9)
            self._text(mid, labels[index], self.dim, 10.0)
        return step

    # -- whole drawing ----------------------------------------------------
    def draw(self, layout, first, second):
        self.canvas.Children.Clear()
        u, v = layout["u"], layout["v"]
        length, width = layout["length"], layout["width"]
        origin = layout["origin"]
        corners = [origin, origin.Add(u.Multiply(length)),
                   origin.Add(u.Multiply(length)).Add(v.Multiply(width)),
                   origin.Add(v.Multiply(width))]
        size = max(abs(length), abs(width))
        offset = size * 0.10
        out_a = v.Multiply(-1.0 if width > 0 else 1.0)    # away from the rectangle
        out_b = u.Multiply(-1.0 if length > 0 else 1.0)

        extent = list(corners)
        for corner in corners:
            extent.append(corner.Add(out_a.Multiply(offset * 1.8)))
            extent.append(corner.Add(out_b.Multiply(offset * 1.8)))
        self.min_x = min(p.X for p in extent)
        self.max_x = max(p.X for p in extent)
        self.min_y = min(p.Y for p in extent)
        self.max_y = max(p.Y for p in extent)
        span_x = max(self.max_x - self.min_x, 1e-6)
        span_y = max(self.max_y - self.min_y, 1e-6)
        usable_w = CANVAS_W - 2 * self.MARGIN
        usable_h = CANVAS_H - 2 * self.MARGIN
        self.scale = min(usable_w / span_x, usable_h / span_y)
        self.ox = self.MARGIN + (usable_w - span_x * self.scale) / 2.0
        self.oy = self.MARGIN + (usable_h - span_y * self.scale) / 2.0

        self._polygon(corners, self.room_fill, self.room_line)

        # centre lines of each row / column of fixtures (dashed)
        for b in core.distribute(width, layout["m"]):
            a0 = self._point(origin.Add(v.Multiply(b)))
            a1 = self._point(origin.Add(v.Multiply(b)).Add(u.Multiply(length)))
            self._line(a0, a1, self.axis, 0.8, dashed=True)
        for a in core.distribute(length, layout["n"]):
            b0 = self._point(origin.Add(u.Multiply(a)))
            b1 = self._point(origin.Add(u.Multiply(a)).Add(v.Multiply(width)))
            self._line(b0, b1, self.axis, 0.8, dashed=True)

        self._chain(origin, u, length, layout["n"], out_a, offset)
        self._chain(origin, v, width, layout["m"], out_b, offset)

        fixture_dir = core.direction(layout["angle"])
        points = layout["points"]
        if len(points) <= 2500:
            for p in points:
                self._fixture(p, fixture_dir)
        else:
            self._text(self._point(origin.Add(u.Multiply(length / 2)).Add(v.Multiply(width / 2))),
                       u"{} fixtures - too many to draw".format(len(points)), self.warn, 12.0)

        # picked corners
        from System.Windows import Point
        for p, name in ((first, u"1"), (second, u"2")):
            s = self._point(core.flat(p))
            self._text(Point(s.X + 7, s.Y - 7), name, self.text, 10.0, center=False)

        # X axis reference
        from System.Windows import Point as P
        base = P(10, CANVAS_H - 12)
        self._line(base, P(42, CANVAS_H - 12), self.text, 1.2)
        self._line(P(42, CANVAS_H - 12), P(37, CANVAS_H - 15), self.text, 1.2)
        self._line(P(42, CANVAS_H - 12), P(37, CANVAS_H - 9), self.text, 1.2)
        self._text(P(46, CANVAS_H - 12), u"X", self.text, 10.0, center=False)


# --------------------------------------------------------------------------
# Options dialog
# --------------------------------------------------------------------------

class OptionsWindow(forms.WPFWindow):
    def __init__(self, first, second, settings, angle_deg, fixture_label):
        forms.WPFWindow.__init__(self, OPTIONS_XAML, literal_string=True)
        self.first, self.second = first, second
        self.result = None
        self.sketch_drawer = Sketch(self.sketch)
        self.fixture_tb.Text = u"Rectangle array  -  {}".format(fixture_label)
        self.angle_tb.Text = u"{:g}".format(round(angle_deg, 2))
        self.n_tb.Text = u"{:g}".format(max(1, int(settings["count_n"])))
        self.m_tb.Text = u"{:g}".format(max(1, int(settings["count_m"])))
        self.spacing_tb.Text = u"{:g}".format(settings["spacing_mm"])
        self.spacing_cb.IsChecked = bool(settings["use_spacing"])
        for box in (self.angle_tb, self.n_tb, self.m_tb, self.spacing_tb):
            box.TextChanged += self.on_change
        self.spacing_cb.Checked += self.on_change
        self.spacing_cb.Unchecked += self.on_change
        self.ok_btn.Click += self.on_ok
        self.cancel_btn.Click += self.on_cancel
        self.on_change(None, None)

    @staticmethod
    def _number(box, label, minimum=None):
        try:
            value = float(box.Text.strip().replace(",", "."))
        except Exception:
            raise ValueError(u"{} must be a number.".format(label))
        if minimum is not None and value < minimum:
            raise ValueError(u"{} must be at least {:g}.".format(label, minimum))
        return value

    def _layout(self):
        angle = self._number(self.angle_tb, "Angle")
        use_spacing = bool(self.spacing_cb.IsChecked)
        origin, u, v, length, width = core.rect_frame(self.first, self.second, angle)
        if abs(length) < core.MIN_LENGTH or abs(width) < core.MIN_LENGTH:
            raise ValueError("At this angle the two corners make no rectangle. "
                             "Check the angle.")
        if use_spacing:
            spacing_ft = self._number(self.spacing_tb, "Max spacing", 1.0) / core.FT_TO_MM
            n, m = core.count_for(length, spacing_ft), core.count_for(width, spacing_ft)
        else:
            n = int(self._number(self.n_tb, "Fixtures along", 1))
            m = int(self._number(self.m_tb, "Fixtures across", 1))
        if n * m > 10000:
            raise ValueError(u"{} x {} = {} fixtures is too many.".format(n, m, n * m))
        points = core.rect_points(origin, u, v, length, width, n, m)
        return dict(angle=angle, n=n, m=m, length=length, width=width, points=points,
                    origin=origin, u=u, v=v, use_spacing=use_spacing)

    @staticmethod
    def _run_text(name, length, count):
        step = abs(length) / count
        return u"{}: {} mm  ->  x = {} mm at the edges, 2x = {} mm between".format(
            name, _mm(length), _mm(step / 2.0), _mm(step))

    def on_change(self, sender, args):
        use_spacing = bool(self.spacing_cb.IsChecked)
        self.n_tb.IsEnabled = not use_spacing
        self.m_tb.IsEnabled = not use_spacing
        self.spacing_tb.IsEnabled = use_spacing
        try:
            layout = self._layout()
        except ValueError as error:
            self.sketch.Children.Clear()
            self.preview_tb.Text = u"{}".format(error)
            self.ok_btn.IsEnabled = False
            return
        try:
            self.sketch_drawer.draw(layout, self.first, self.second)
        except Exception as error:
            self.sketch.Children.Clear()
            print(u"Preview drawing failed: {}".format(error))
        self.preview_tb.Text = u"\n".join([
            u"{} x {} = {} fixtures".format(layout["n"], layout["m"], layout["n"] * layout["m"]),
            self._run_text("Along", layout["length"], layout["n"]),
            self._run_text("Across", layout["width"], layout["m"]),
        ])
        self.ok_btn.IsEnabled = True

    def on_ok(self, sender, args):
        try:
            self.result = self._layout()
        except ValueError as error:
            forms.alert(u"{}".format(error), title=TITLE)
            return
        try:
            self.result["spacing_mm"] = self._number(self.spacing_tb, "Max spacing", 1.0)
        except ValueError:
            pass
        self.Close()

    def on_cancel(self, sender, args):
        self.result = None
        self.Close()


# --------------------------------------------------------------------------
# Fixture source
# --------------------------------------------------------------------------

def choose_fixture(doc, uidoc, settings):
    """(symbol, sample_instance_or_None), or (None, None) when cancelled."""
    sample = core.sample_from_selection(doc, uidoc, settings)
    if sample is not None:
        return sample.Symbol, sample
    symbols = core.lighting_symbols(doc, settings)
    if not symbols:
        forms.alert("No placeable fixture or device types found in the chosen categories.\n"
                    "Load a family, or Shift+Click to change the categories.",
                    title=TITLE)
        return None, None
    label = forms.SelectFromList.show(
        sorted(symbols.keys()), title="Distribute Lighting - pick a fixture / device type",
        button_name="Use this type", multiselect=False)
    if not label:
        return None, None
    return symbols[label], None


def remember(settings, layout):
    settings = dict(settings)
    settings["use_spacing"] = layout["use_spacing"]
    if not layout["use_spacing"]:
        settings["count_n"] = float(layout["n"])
        settings["count_m"] = float(layout["m"])
    if "spacing_mm" in layout:
        settings["spacing_mm"] = layout["spacing_mm"]
    settings["angle"] = layout["angle"]
    try:
        core.save_settings(settings)
    except Exception:
        pass


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------

def main():
    uidoc = __revit__.ActiveUIDocument
    if uidoc is None:
        return
    doc, view = uidoc.Document, uidoc.ActiveView
    if doc.IsReadOnly:
        forms.alert("The document is read-only.", title=TITLE)
        return
    problem = core.view_problem(view)
    if problem:
        forms.alert(problem, title=TITLE)
        return

    settings = core.load_settings()
    symbol, sample = choose_fixture(doc, uidoc, settings)
    if symbol is None:
        return
    kind = core.placement_kind(symbol)
    if kind is None:
        forms.alert("This family's placement type isn't supported.\n"
                    "Use a face-based, work-plane-based, ceiling-hosted or "
                    "level-based family.", title=TITLE)
        return

    sample_angle = core.flat_angle(sample.HandOrientation) if sample is not None else None
    default_angle = sample_angle if sample_angle is not None else settings["angle"]
    level = view.GenLevel

    group = TransactionGroup(doc, TITLE)
    group.Start()
    temp_ids = []
    try:
        setup = Transaction(doc, "Lighting setup")
        setup.Start()
        try:
            plane_id = core.ensure_sketch_plane(doc, view)
            if plane_id is not None:
                temp_ids.append(plane_id)
            setup.Commit()
        except Exception:
            if setup.HasStarted() and not setup.HasEnded():
                setup.RollBack()
            raise

        guides = Guides(doc, uidoc, view)
        first, second = pick_corners(uidoc, guides, default_angle)

        window = OptionsWindow(first, second, settings, default_angle,
                               core.symbol_label(symbol))
        window.ShowDialog()
        layout = window.result
        if layout is None:
            raise Cancelled()

        final = Transaction(doc, TITLE)
        final.Start()
        try:
            core.delete_ids(doc, guides.ids)
            if not symbol.IsActive:
                symbol.Activate()
            doc.Regenerate()
            finder = None
            if kind != core.LEVEL:
                finder = core.HostFinder(doc, layout["points"], level.ProjectElevation,
                                         settings["host_floors"])
            report = core.place_all(doc, symbol, kind, level, layout["points"],
                                    layout["angle"], finder, sample,
                                    settings["copy_params"])
            core.delete_ids(doc, temp_ids)
            if not report.placed:
                final.RollBack()
            else:
                final.Commit()
        except Exception:
            if final.HasStarted() and not final.HasEnded():
                final.RollBack()
            raise

        if not report.placed:
            group.RollBack()
            forms.alert(summary(report, nothing=True), title=TITLE, warn_icon=True)
            return
        group.Assimilate()
    except (OperationCanceledException, Cancelled):
        if group.HasStarted() and not group.HasEnded():
            group.RollBack()
        return
    except Exception as error:
        if group.HasStarted() and not group.HasEnded():
            group.RollBack()
        forms.alert(u"Could not distribute the fixtures:\n\n{}".format(error),
                    title=TITLE, warn_icon=True)
        return

    remember(settings, layout)
    try:
        ids = List[ElementId]()
        for instance in report.placed:
            ids.Add(instance.Id)
        uidoc.Selection.SetElementIds(ids)
        uidoc.RefreshActiveView()
    except Exception:
        pass
    if report.no_host or report.linked_host or report.failed or report.errors:
        forms.alert(summary(report), title=TITLE)


def summary(report, nothing=False):
    lines = []
    if nothing:
        lines.append("No fixtures were placed.")
    else:
        lines.append(u"{} fixtures placed.".format(len(report.placed)))
    if report.no_host:
        lines.append(u"{} points had no ceiling above them (skipped).".format(report.no_host))
    if report.linked_host:
        lines.append(u"{} points are under a linked ceiling; ceiling-hosted families can't "
                     u"use linked hosts - use a face-based family.".format(report.linked_host))
    if report.failed:
        lines.append(u"{} fixtures failed.".format(report.failed))
    if report.errors:
        lines.append(u"")
        lines.extend(report.errors[:5])
    return u"\n".join(lines)


if __name__ == "__main__":
    main()
