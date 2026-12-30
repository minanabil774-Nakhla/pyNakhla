# -*- coding: utf-8 -*-
"""Shift+Click settings for Distribute Lighting (saved per user by pyRevit)."""

from pyrevit import forms

import light_core as core


XAML = """
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="Distribute Lighting - Settings"
        Width="460" SizeToContent="Height" ResizeMode="NoResize"
        WindowStartupLocation="CenterScreen" ShowInTaskbar="False">
    <StackPanel Margin="14">
        <GroupBox Header="Fixture / device types offered in the list (categories)" Padding="6">
            <WrapPanel x:Name="cat_panel"/>
        </GroupBox>
        <GroupBox Header="Hosting" Margin="0,8,0,0" Padding="6">
            <StackPanel>
                <TextBlock TextWrapping="Wrap" Margin="0,0,0,4"
                           Text="Face-based families are hosted on the ceiling found straight above each point (this model and linked models)."/>
                <CheckBox x:Name="floors_cb" Margin="0,2" Content="Also host on floor / roof faces when there is no ceiling"/>
            </StackPanel>
        </GroupBox>
        <GroupBox Header="Sample fixture" Margin="0,8,0,0" Padding="6">
            <CheckBox x:Name="params_cb" Margin="0,2"
                      Content="Copy instance parameters from the selected fixture (not Mark)"/>
        </GroupBox>
        <GroupBox Header="Default spacing" Margin="0,8,0,0" Padding="6">
            <Grid>
                <Grid.ColumnDefinitions>
                    <ColumnDefinition Width="210"/><ColumnDefinition Width="*"/>
                </Grid.ColumnDefinitions>
                <TextBlock Text="Max spacing 2x (mm):" VerticalAlignment="Center"/>
                <TextBox x:Name="spacing_tb" Grid.Column="1" Margin="0,2"/>
            </Grid>
        </GroupBox>
        <StackPanel Orientation="Horizontal" HorizontalAlignment="Right" Margin="0,12,0,0">
            <Button x:Name="reset_btn" Content="Defaults" Width="84" Margin="0,0,8,0"/>
            <Button x:Name="cancel_btn" Content="Cancel" Width="84" Margin="0,0,8,0" IsCancel="True"/>
            <Button x:Name="save_btn" Content="Save" Width="84" IsDefault="True"/>
        </StackPanel>
    </StackPanel>
</Window>
"""


class SettingsWindow(forms.WPFWindow):
    def __init__(self, settings):
        forms.WPFWindow.__init__(self, XAML, literal_string=True)
        from System.Windows.Controls import CheckBox
        from System.Windows import Thickness
        self.settings = settings
        self.cat_boxes = []
        for name, label, _ in core.available_categories():
            box = CheckBox()
            box.Content = label
            box.Width = 200
            box.Margin = Thickness(0, 2, 0, 2)
            self.cat_panel.Children.Add(box)
            self.cat_boxes.append((name, box))
        self._show(settings)
        self.save_btn.Click += self.on_save
        self.cancel_btn.Click += self.on_cancel
        self.reset_btn.Click += self.on_reset

    def _show(self, settings):
        wanted = set(core.category_names(settings))
        for name, box in self.cat_boxes:
            box.IsChecked = name in wanted
        self.floors_cb.IsChecked = bool(settings["host_floors"])
        self.params_cb.IsChecked = bool(settings["copy_params"])
        self.spacing_tb.Text = "{:g}".format(settings["spacing_mm"])

    def on_reset(self, sender, args):
        self._show(dict(core.DEFAULTS))

    def on_cancel(self, sender, args):
        self.Close()

    def on_save(self, sender, args):
        try:
            spacing = float(self.spacing_tb.Text.strip().replace(",", "."))
            if spacing < 1:
                raise ValueError()
        except Exception:
            forms.alert("Max spacing must be a positive number (mm).", title=core.TITLE)
            return
        categories = [name for name, box in self.cat_boxes if box.IsChecked]
        if not categories:
            forms.alert("Tick at least one category.", title=core.TITLE)
            return
        settings = dict(self.settings)
        settings.update({
            "category_list": ",".join(categories),
            "host_floors": bool(self.floors_cb.IsChecked),
            "copy_params": bool(self.params_cb.IsChecked),
            "spacing_mm": spacing,
        })
        core.save_settings(settings)
        self.Close()


def main():
    import traceback
    try:
        window = SettingsWindow(core.load_settings())
        window.Topmost = True
        window.ShowInTaskbar = True
        window.ShowDialog()
    except BaseException:
        detail = traceback.format_exc()
        print("Distribute Lighting settings failed:\n{}".format(detail))
        forms.alert("Settings window failed.\n\n{}".format(detail[-1500:]),
                    title=core.TITLE, warn_icon=True)


main()
