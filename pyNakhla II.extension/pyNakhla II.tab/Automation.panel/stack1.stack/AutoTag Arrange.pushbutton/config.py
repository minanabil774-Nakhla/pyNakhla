# -*- coding: utf-8 -*-
"""Shift+Click settings for Auto Tag + Arrange (saved per user by pyRevit)."""

import math

import clr
clr.AddReference("WindowsBase")
clr.AddReference("PresentationCore")
clr.AddReference("PresentationFramework")

from pyrevit import forms  # noqa: E402  (also loads the WPF assemblies)

from System.Windows import (
    FontWeights, GridLength, Point, Size, TextAlignment, Thickness,
    VerticalAlignment,
)
from System.Windows.Controls import (
    Canvas, ColumnDefinition, ComboBox, Grid, TextBlock,
)
from System.Windows.Input import Cursors
from System.Windows.Media import (
    ArcSegment, BrushConverter, LineSegment, PathFigure, PathGeometry,
    PenLineCap, SweepDirection,
)
from System.Windows.Shapes import Ellipse, Line as WpfLine, Path as WpfPath

import autotag_core as core


XAML = """
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="Auto Tag + Arrange - Settings"
        Width="660" SizeToContent="Height" ResizeMode="NoResize"
        WindowStartupLocation="CenterScreen" ShowInTaskbar="False">
    <Grid Margin="14">
        <Grid.ColumnDefinitions>
            <ColumnDefinition Width="285"/>
            <ColumnDefinition Width="*"/>
        </Grid.ColumnDefinitions>
        <Grid.RowDefinitions>
            <RowDefinition Height="Auto"/>
            <RowDefinition Height="Auto"/>
            <RowDefinition Height="Auto"/>
        </Grid.RowDefinitions>

        <GroupBox Grid.Row="0" Grid.Column="0" Header="Leader angle" Margin="0,0,10,0" Padding="6">
            <StackPanel>
                <Canvas x:Name="dial_canvas" Width="250" Height="250" HorizontalAlignment="Center"/>
                <TextBlock Margin="0,6,0,0" TextWrapping="Wrap" FontSize="11" Foreground="#666"
                           Text="Used by the 'Angle + shoulder' style. Click a segment (15&#176; steps). Leaders are mirrored as needed to reach their tag."/>
            </StackPanel>
        </GroupBox>

        <StackPanel Grid.Row="0" Grid.Column="1">
            <GroupBox Header="Leader style" Padding="6">
                <StackPanel>
                    <RadioButton x:Name="style_straight" GroupName="style" Margin="0,2"
                                 Content="Straight (element to tag in one line)"/>
                    <RadioButton x:Name="style_ortho" GroupName="style" Margin="0,2"
                                 Content="Orthogonal 90&#176; (up/down, then across into the tag)"/>
                    <RadioButton x:Name="style_angled" GroupName="style" Margin="0,2"
                                 Content="Angle + shoulder (uses the dial)"/>
                </StackPanel>
            </GroupBox>
            <GroupBox Header="Text position" Margin="0,8,0,0" Padding="6">
                <StackPanel>
                    <RadioButton x:Name="align_beyond" GroupName="align" Margin="0,2"
                                 Content="Beyond the line (away from the elements)"/>
                    <RadioButton x:Name="align_inside" GroupName="align" Margin="0,2"
                                 Content="Element side of the line"/>
                    <TextBlock Margin="0,6,0,0" TextWrapping="Wrap" FontSize="11" Foreground="#666"
                               Text="Draw the line from where the first tag goes to where the last goes. Vertical = column, horizontal = row."/>
                </StackPanel>
            </GroupBox>
            <GroupBox Header="Spacing (mm on paper)" Margin="0,8,0,0" Padding="6">
                <Grid>
                    <Grid.ColumnDefinitions>
                        <ColumnDefinition Width="*"/>
                        <ColumnDefinition Width="70"/>
                    </Grid.ColumnDefinitions>
                    <Grid.RowDefinitions>
                        <RowDefinition Height="Auto"/>
                        <RowDefinition Height="Auto"/>
                        <RowDefinition Height="Auto"/>
                        <RowDefinition Height="Auto"/>
                        <RowDefinition Height="Auto"/>
                        <RowDefinition Height="Auto"/>
                    </Grid.RowDefinitions>
                    <TextBlock Grid.Row="0" Text="Distance from the line to the tags"
                               VerticalAlignment="Center"/>
                    <TextBox x:Name="offset_tb" Grid.Row="0" Grid.Column="1" Margin="0,2"/>
                    <TextBlock Grid.Row="1" Text="Minimum gap between tags" VerticalAlignment="Center"/>
                    <TextBox x:Name="gap_tb" Grid.Row="1" Grid.Column="1" Margin="0,2"/>
                    <TextBlock Grid.Row="2" Text="Minimum shoulder (angle style)" VerticalAlignment="Center"/>
                    <TextBox x:Name="shoulder_tb" Grid.Row="2" Grid.Column="1" Margin="0,2"/>
                    <TextBlock Grid.Row="3" Text="Fixed spacing between tag centres (0 = auto)"
                               VerticalAlignment="Center"/>
                    <TextBox x:Name="pitch_tb" Grid.Row="3" Grid.Column="1" Margin="0,2"/>
                    <TextBlock Grid.Row="4" Grid.ColumnSpan="2" TextWrapping="Wrap" FontSize="11"
                               Foreground="#666" Margin="0,2,0,0"
                               Text="Auto uses Revit's tag box, which can be taller than the visible text. Set a fixed spacing to pack tags tighter."/>
                    <CheckBox x:Name="fill_cb" Grid.Row="5" Grid.ColumnSpan="2" Margin="0,6,0,0"
                              Content="Spread tags evenly over the whole drawn line"/>
                </Grid>
            </GroupBox>
            <GroupBox Header="Options" Margin="0,8,0,0" Padding="6">
                <CheckBox x:Name="create_cb"
                          Content="Tag selected elements that have no tag in the view"/>
            </GroupBox>
        </StackPanel>

        <GroupBox Grid.Row="1" Grid.ColumnSpan="2" Margin="0,10,0,0" Padding="6"
                  Header="Tag type for new tags, per tag category">
            <ScrollViewer MaxHeight="200" VerticalScrollBarVisibility="Auto">
                <StackPanel x:Name="types_panel"/>
            </ScrollViewer>
        </GroupBox>

        <StackPanel Grid.Row="2" Grid.ColumnSpan="2" Orientation="Horizontal"
                    HorizontalAlignment="Right" Margin="0,12,0,0">
            <Button x:Name="reset_btn" Content="Defaults" Width="84" Margin="0,0,8,0"/>
            <Button x:Name="cancel_btn" Content="Cancel" Width="84" Margin="0,0,8,0" IsCancel="True"/>
            <Button x:Name="save_btn" Content="Save" Width="84" IsDefault="True"/>
        </StackPanel>
    </Grid>
</Window>
"""

DEFAULT_TYPE = "<Revit default for the category>"
DIAL_SIZE = 250.0
OUTER_RADIUS = 118.0
INNER_RADIUS = 66.0

_converter = BrushConverter()


def brush(hex_color):
    return _converter.ConvertFromString(hex_color)


FILL = brush("#E7EAF0")
FILL_MAJOR = brush("#D3D9E3")
FILL_HOVER = brush("#B9CCE6")
FILL_SELECTED = brush("#2B7CD3")
STROKE = brush("#FFFFFF")
TEXT = brush("#3A3F47")
ACCENT = brush("#2B7CD3")


class SettingsWindow(forms.WPFWindow):
    def __init__(self, settings, tag_types):
        forms.WPFWindow.__init__(self, XAML, literal_string=True)
        self.angle = settings["angle"]
        self.tag_types = tag_types
        self.saved_types = dict(settings["tag_types"])
        self.type_rows = []
        self.wedges = []
        self.wedges_labels = {}
        self.hover = None
        self._build_dial()
        self._build_type_rows()
        self._show(settings)
        self.save_btn.Click += self.on_save
        self.cancel_btn.Click += self.on_cancel
        self.reset_btn.Click += self.on_reset

    # ---------------------------------------------------------------- dial

    @staticmethod
    def _point(radius, degrees):
        radians = math.radians(degrees)
        centre = DIAL_SIZE / 2.0
        return Point(centre + radius * math.cos(radians),
                     centre - radius * math.sin(radians))

    def _build_dial(self):
        canvas = self.dial_canvas
        for index in range(24):
            angle = index * 15
            start, finish = angle - 7.5, angle + 7.5
            figure = PathFigure()
            figure.StartPoint = self._point(OUTER_RADIUS, start)
            figure.IsClosed = True
            figure.Segments.Add(ArcSegment(
                self._point(OUTER_RADIUS, finish), Size(OUTER_RADIUS, OUTER_RADIUS),
                0.0, False, SweepDirection.Counterclockwise, True))
            figure.Segments.Add(LineSegment(self._point(INNER_RADIUS, finish), True))
            figure.Segments.Add(ArcSegment(
                self._point(INNER_RADIUS, start), Size(INNER_RADIUS, INNER_RADIUS),
                0.0, False, SweepDirection.Clockwise, True))
            geometry = PathGeometry()
            geometry.Figures.Add(figure)
            wedge = WpfPath()
            wedge.Data = geometry
            wedge.Stroke = STROKE
            wedge.StrokeThickness = 1.5
            wedge.Cursor = Cursors.Hand
            wedge.ToolTip = u"{}°".format(angle)
            wedge.MouseLeftButtonDown += self._click_handler(angle)
            wedge.MouseEnter += self._hover_handler(angle, True)
            wedge.MouseLeave += self._hover_handler(angle, False)
            canvas.Children.Add(wedge)
            self.wedges.append((angle, wedge))

        middle = (OUTER_RADIUS + INNER_RADIUS) / 2.0
        for angle in range(0, 360, 45):
            label = TextBlock()
            label.Text = str(angle)
            label.FontSize = 10
            label.Width = 30
            label.TextAlignment = TextAlignment.Center
            label.IsHitTestVisible = False
            self.wedges_labels[angle] = label
            spot = self._point(middle, angle)
            Canvas.SetLeft(label, spot.X - 15)
            Canvas.SetTop(label, spot.Y - 8)
            canvas.Children.Add(label)

        self.needle = WpfLine()
        self.needle.Stroke = ACCENT
        self.needle.StrokeThickness = 3
        self.needle.StrokeStartLineCap = PenLineCap.Round
        self.needle.StrokeEndLineCap = PenLineCap.Round
        self.needle.IsHitTestVisible = False
        canvas.Children.Add(self.needle)

        self.needle_tip = Ellipse()
        self.needle_tip.Width = self.needle_tip.Height = 9
        self.needle_tip.Fill = ACCENT
        self.needle_tip.IsHitTestVisible = False
        canvas.Children.Add(self.needle_tip)

        self.angle_text = TextBlock()
        self.angle_text.FontSize = 22
        self.angle_text.FontWeight = FontWeights.SemiBold
        self.angle_text.Foreground = TEXT
        self.angle_text.Width = 80
        self.angle_text.TextAlignment = TextAlignment.Center
        self.angle_text.IsHitTestVisible = False
        Canvas.SetLeft(self.angle_text, DIAL_SIZE / 2.0 - 40)
        Canvas.SetTop(self.angle_text, DIAL_SIZE / 2.0 - 15)
        canvas.Children.Add(self.angle_text)

    def _click_handler(self, angle):
        def handler(sender, args):
            self.angle = angle
            self._refresh_dial()
        return handler

    def _hover_handler(self, angle, entering):
        def handler(sender, args):
            self.hover = angle if entering else None
            self._refresh_dial()
        return handler

    def _refresh_dial(self):
        for angle, wedge in self.wedges:
            if angle == self.angle:
                wedge.Fill = FILL_SELECTED
            elif angle == self.hover:
                wedge.Fill = FILL_HOVER
            else:
                wedge.Fill = FILL_MAJOR if angle % 45 == 0 else FILL
        for angle, label in self.wedges_labels.items():
            label.Foreground = STROKE if angle == self.angle else TEXT
        start = self._point(30, self.angle)
        tip = self._point(INNER_RADIUS - 8, self.angle)
        self.needle.X1, self.needle.Y1 = start.X, start.Y
        self.needle.X2, self.needle.Y2 = tip.X, tip.Y
        Canvas.SetLeft(self.needle_tip, tip.X - 4.5)
        Canvas.SetTop(self.needle_tip, tip.Y - 4.5)
        self.angle_text.Text = u"{}°".format(self.angle)

    # ----------------------------------------------------------- tag types

    def _build_type_rows(self):
        panel = self.types_panel
        if not self.tag_types:
            note = TextBlock()
            note.Text = "No tag families found. Open a project with tag families loaded."
            note.Foreground = TEXT
            panel.Children.Add(note)
            return
        rows = sorted(self.tag_types.items(), key=lambda item: item[1]["name"].lower())
        for key, entry in rows:
            row = Grid()
            row.Margin = Thickness(0, 2, 0, 2)
            first, second = ColumnDefinition(), ColumnDefinition()
            first.Width = GridLength(230)
            row.ColumnDefinitions.Add(first)
            row.ColumnDefinitions.Add(second)
            name = TextBlock()
            name.Text = entry["name"]
            name.VerticalAlignment = VerticalAlignment.Center
            combo = ComboBox()
            Grid.SetColumn(combo, 1)
            combo.Items.Add(DEFAULT_TYPE)
            for family, type_name, _ in entry["types"]:
                combo.Items.Add(u"{} : {}".format(family, type_name))
            row.Children.Add(name)
            row.Children.Add(combo)
            panel.Children.Add(row)
            self.type_rows.append((key, combo, entry["types"]))

    def _select_types(self, saved):
        for key, combo, types in self.type_rows:
            index = 0
            pair = saved.get(key)
            if pair:
                for position, (family, type_name, _) in enumerate(types):
                    if family == pair[0] and type_name == pair[1]:
                        index = position + 1
                        break
            combo.SelectedIndex = index

    # ------------------------------------------------------------- values

    def _show(self, settings):
        self.angle = core.snap_angle(settings["angle"])
        self._refresh_dial()
        style = settings["leader_style"]
        self.style_straight.IsChecked = style not in ("angled", "orthogonal")
        self.style_ortho.IsChecked = style == "orthogonal"
        self.style_angled.IsChecked = style == "angled"
        self.align_beyond.IsChecked = settings["align"] != "inside"
        self.align_inside.IsChecked = settings["align"] == "inside"
        self.offset_tb.Text = "{:g}".format(settings["offset_mm"])
        self.pitch_tb.Text = "{:g}".format(settings["pitch_mm"])
        self.fill_cb.IsChecked = bool(settings["fill_line"])
        self.shoulder_tb.Text = "{:g}".format(settings["shoulder_mm"])
        self.gap_tb.Text = "{:g}".format(settings["gap_mm"])
        self.create_cb.IsChecked = bool(settings["create_tags"])
        self._select_types(settings["tag_types"])

    def on_reset(self, sender, args):
        defaults = dict(core.DEFAULTS)
        defaults["tag_types"] = {}
        self._show(defaults)

    def on_cancel(self, sender, args):
        self.Close()

    def on_save(self, sender, args):
        try:
            offset = float(self.offset_tb.Text.strip().replace(",", "."))
            shoulder = float(self.shoulder_tb.Text.strip().replace(",", "."))
            gap = float(self.gap_tb.Text.strip().replace(",", "."))
            pitch = float(self.pitch_tb.Text.strip().replace(",", ".") or "0")
        except ValueError:
            forms.alert("Distance, gap and shoulder must be numbers in mm.", title=core.TITLE)
            return
        if offset < 0 or shoulder < 0 or gap < 0 or pitch < 0:
            forms.alert("Distance, gap and shoulder can't be negative.", title=core.TITLE)
            return
        align = "inside" if self.align_inside.IsChecked else "beyond"
        if self.style_angled.IsChecked:
            style = "angled"
        elif self.style_ortho.IsChecked:
            style = "orthogonal"
        else:
            style = "straight"
        tag_types = dict(self.saved_types)  # keep choices for categories not in this project
        for key, combo, types in self.type_rows:
            index = combo.SelectedIndex
            if index > 0:
                family, type_name, _ = types[index - 1]
                tag_types[key] = [family, type_name]
            else:
                tag_types.pop(key, None)
        core.save_settings({
            "leader_style": style, "offset_mm": offset, "pitch_mm": pitch,
            "fill_line": bool(self.fill_cb.IsChecked),
            "angle": self.angle, "align": align, "shoulder_mm": shoulder,
            "gap_mm": gap, "create_tags": bool(self.create_cb.IsChecked),
            "tag_types": tag_types,
        })
        self.Close()


def main():
    import sys
    import traceback
    step = "loading settings"
    try:
        settings = core.load_settings()
        step = "reading tag families"
        tag_types = {}
        uidoc = __revit__.ActiveUIDocument
        if uidoc is not None:
            try:
                tag_types = core.collect_tag_types(uidoc.Document)
            except Exception:
                tag_types = {}
        step = "building the window"
        window = SettingsWindow(settings, tag_types)
        step = "showing the window"
        window.Topmost = True
        window.ShowInTaskbar = True
        window.ShowDialog()
    except BaseException:
        detail = traceback.format_exc()
        try:
            detail += "\n.NET: {}".format(sys.exc_info()[1])
        except Exception:
            pass
        print("Auto Tag + Arrange settings failed while {}:\n{}".format(step, detail))
        forms.alert("Settings window failed while {}.\n\n{}".format(step, detail[-1500:]),
                    title=core.TITLE, warn_icon=True)


main()
