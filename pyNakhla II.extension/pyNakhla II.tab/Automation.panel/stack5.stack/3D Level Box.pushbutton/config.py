# -*- coding: utf-8 -*-
"""Shift+Click settings for 3D Level Box (saved per user by pyRevit)."""

import json
import traceback

from System import AppDomain
from pyrevit import forms

import levelbox_core as core


XAML = """
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="3D Level Box - Settings"
        Width="470" SizeToContent="Height" ResizeMode="NoResize"
        WindowStartupLocation="CenterScreen" ShowInTaskbar="False">
    <StackPanel Margin="14">
        <GroupBox Header="Top of box (higher level)" Padding="6">
            <Grid>
                <Grid.ColumnDefinitions>
                    <ColumnDefinition Width="170"/><ColumnDefinition Width="*"/>
                </Grid.ColumnDefinitions>
                <Grid.RowDefinitions>
                    <RowDefinition/><RowDefinition/>
                </Grid.RowDefinitions>
                <TextBlock Grid.Row="0" Text="Level:" VerticalAlignment="Center"/>
                <ComboBox x:Name="top_cb" Grid.Row="0" Grid.Column="1" Margin="0,2"/>
                <TextBlock Grid.Row="1" Text="Default offset (mm):" VerticalAlignment="Center"/>
                <TextBox x:Name="top_offset_tb" Grid.Row="1" Grid.Column="1" Margin="0,2"/>
            </Grid>
        </GroupBox>
        <GroupBox Header="Bottom of box (lower level)" Margin="0,8,0,0" Padding="6">
            <Grid>
                <Grid.ColumnDefinitions>
                    <ColumnDefinition Width="170"/><ColumnDefinition Width="*"/>
                </Grid.ColumnDefinitions>
                <Grid.RowDefinitions>
                    <RowDefinition/><RowDefinition/>
                </Grid.RowDefinitions>
                <TextBlock Grid.Row="0" Text="Level:" VerticalAlignment="Center"/>
                <ComboBox x:Name="bot_cb" Grid.Row="0" Grid.Column="1" Margin="0,2"/>
                <TextBlock Grid.Row="1" Text="Default offset (mm):" VerticalAlignment="Center"/>
                <TextBox x:Name="bot_offset_tb" Grid.Row="1" Grid.Column="1" Margin="0,2"/>
            </Grid>
        </GroupBox>
        <Grid Margin="0,10,0,0">
            <Grid.ColumnDefinitions>
                <ColumnDefinition Width="176"/><ColumnDefinition Width="*"/>
            </Grid.ColumnDefinitions>
            <TextBlock Text="Plan grow / shrink (mm):" VerticalAlignment="Center" Margin="6,0,0,0"
                       ToolTip="How far each - / + click moves every side of the box in plan"/>
            <TextBox x:Name="step_tb" Grid.Column="1" Margin="0,2,6,2"/>
        </Grid>
        <CheckBox x:Name="window_cb" Margin="0,10,0,0"
                  Content="Show the live numbers panel on click (untick to only cut the box)"/>
        <TextBlock TextWrapping="Wrap" FontSize="11" Foreground="#666" Margin="0,6,0,0"
                   Text="Levels are saved by name, so the same names work in other projects. A name that is missing falls back to the lowest level and the one above it."/>
        <StackPanel Orientation="Horizontal" HorizontalAlignment="Right" Margin="0,12,0,0">
            <Button x:Name="reset_btn" Content="Defaults" Width="84" Margin="0,0,8,0"/>
            <Button x:Name="cancel_btn" Content="Cancel" Width="84" Margin="0,0,8,0" IsCancel="True"/>
            <Button x:Name="save_btn" Content="Save" Width="84" IsDefault="True"/>
        </StackPanel>
    </StackPanel>
</Window>
"""


class SettingsWindow(forms.WPFWindow):
    def __init__(self, settings, levels):
        forms.WPFWindow.__init__(self, XAML, literal_string=True)
        self.levels = levels
        # shown highest first, like the levels in a section
        self.ordered = list(reversed(levels))
        for combo in (self.top_cb, self.bot_cb):
            for level in self.ordered:
                combo.Items.Add(core.level_label(level))
            combo.IsEnabled = bool(self.ordered)
        self._show(settings)
        self.save_btn.Click += self.on_save
        self.cancel_btn.Click += self.on_cancel
        self.reset_btn.Click += self.on_reset

    def _select(self, combo, level):
        combo.SelectedIndex = self.ordered.index(level) if level in self.ordered else -1

    def _show(self, settings):
        bottom, top, _ = core.resolve_levels(self.levels, settings)
        self._select(self.bot_cb, bottom)
        self._select(self.top_cb, top)
        self.bot_offset_tb.Text = core.fmt_mm(settings["bottom_offset_mm"])
        self.top_offset_tb.Text = core.fmt_mm(settings["top_offset_mm"])
        self.window_cb.IsChecked = bool(settings["show_window"])
        self.step_tb.Text = core.fmt_mm(settings["grow_mm"])

    def on_reset(self, sender, args):
        self._show(dict(core.DEFAULTS))

    def on_cancel(self, sender, args):
        self.Close()

    def _picked(self, combo):
        index = combo.SelectedIndex
        return self.ordered[index] if 0 <= index < len(self.ordered) else None

    def on_save(self, sender, args):
        try:
            bottom_offset = core.parse_mm(self.bot_offset_tb.Text, u"Bottom offset")
            top_offset = core.parse_mm(self.top_offset_tb.Text, u"Top offset")
            step = core.parse_mm(self.step_tb.Text, u"Grow / shrink")
            if step <= 0:
                raise ValueError(u"Grow / shrink must be more than 0 mm.")
        except ValueError as error:
            forms.alert(u"{}".format(error), title=core.TITLE)
            return
        bottom = self._picked(self.bot_cb)
        top = self._picked(self.top_cb)
        if bottom is not None and top is not None:
            bottom_z = core.internal_z(bottom, bottom_offset)
            top_z = core.internal_z(top, top_offset)
            if top_z <= bottom_z:
                forms.alert(u"The top (level + offset) must be above the bottom.", title=core.TITLE)
                return
        settings = core.load_settings()     # keep the saved names if no model is open
        if bottom is not None:
            settings["bottom_level"] = core.element_name(bottom)
        if top is not None:
            settings["top_level"] = core.element_name(top)
        settings["bottom_offset_mm"] = bottom_offset
        settings["top_offset_mm"] = top_offset
        settings["show_window"] = bool(self.window_cb.IsChecked)
        settings["grow_mm"] = step
        core.save_settings(settings)
        # hand the new values to an open live panel (it re-cuts the box at once)
        AppDomain.CurrentDomain.SetData(core.SETTINGS_KEY, json.dumps(settings))
        self.Close()


def main():
    try:
        levels = []
        try:
            levels = core.sorted_levels(__revit__.ActiveUIDocument.Document)
        except Exception:
            pass
        window = SettingsWindow(core.load_settings(), levels)
        window.Topmost = True
        window.ShowInTaskbar = True
        window.ShowDialog()
    except BaseException:
        detail = traceback.format_exc()
        print(u"3D Level Box settings failed:\n{}".format(detail))
        forms.alert(u"Settings window failed.\n\n{}".format(detail[-1500:]),
                    title=core.TITLE, warn_icon=True)


main()
