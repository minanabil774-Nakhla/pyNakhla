# -*- coding: utf-8 -*-
"""Shift+Click settings for Copy Dependent Crops (saved per user by pyRevit)."""

from pyrevit import forms

import crop_core as core


XAML = """
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="Copy Dependent Crops - Settings"
        Width="470" SizeToContent="Height" ResizeMode="NoResize"
        WindowStartupLocation="CenterScreen" ShowInTaskbar="False">
    <StackPanel Margin="14">
        <GroupBox Header="What to copy" Padding="6">
            <StackPanel>
                <CheckBox x:Name="parent_cb" Margin="0,2"
                          Content="The source parent's crop onto the active view"/>
                <CheckBox x:Name="annotation_cb" Margin="0,2"
                          Content="Annotation crop (on/off and its offsets)"/>
                <CheckBox x:Name="scope_cb" Margin="0,2"
                          Content="Scope boxes: assign the same scope box when the source uses one"/>
                <TextBlock Margin="20,2,0,0" TextWrapping="Wrap" FontSize="11" Foreground="#666"
                           Text="Off: the scope box's outline is copied as a plain crop and the view is no longer linked to it."/>
            </StackPanel>
        </GroupBox>
        <GroupBox Header="When the active view already has a matching dependent" Margin="0,8,0,0" Padding="6">
            <StackPanel>
                <RadioButton x:Name="existing_update" GroupName="existing" Margin="0,2"
                             Content="Update its crop"/>
                <RadioButton x:Name="existing_skip" GroupName="existing" Margin="0,2"
                             Content="Leave it as it is"/>
                <RadioButton x:Name="existing_new" GroupName="existing" Margin="0,2"
                             Content="Always create a new dependent"/>
                <TextBlock Margin="0,6,0,0" TextWrapping="Wrap" FontSize="11" Foreground="#666"
                           Text="Dependents match by what follows the parent's name: 'L1 - Power - Zone A' matches 'L2 - Power - Zone A'."/>
            </StackPanel>
        </GroupBox>
        <GroupBox Header="Naming" Margin="0,8,0,0" Padding="6">
            <CheckBox x:Name="rename_cb"
                      Content="Name new dependents after the source ones (otherwise Revit's default name)"/>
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
        self._show(settings)
        self.save_btn.Click += self.on_save
        self.cancel_btn.Click += self.on_cancel
        self.reset_btn.Click += self.on_reset

    def _show(self, settings):
        self.parent_cb.IsChecked = bool(settings["copy_parent"])
        self.annotation_cb.IsChecked = bool(settings["copy_annotation"])
        self.scope_cb.IsChecked = bool(settings["use_scope_box"])
        self.rename_cb.IsChecked = bool(settings["rename"])
        existing = settings["existing"]
        self.existing_update.IsChecked = existing not in ("skip", "new")
        self.existing_skip.IsChecked = existing == "skip"
        self.existing_new.IsChecked = existing == "new"

    def on_reset(self, sender, args):
        self._show(dict(core.DEFAULTS))

    def on_cancel(self, sender, args):
        self.Close()

    def on_save(self, sender, args):
        if self.existing_skip.IsChecked:
            existing = "skip"
        elif self.existing_new.IsChecked:
            existing = "new"
        else:
            existing = "update"
        core.save_settings({
            "copy_parent": bool(self.parent_cb.IsChecked),
            "copy_annotation": bool(self.annotation_cb.IsChecked),
            "use_scope_box": bool(self.scope_cb.IsChecked),
            "rename": bool(self.rename_cb.IsChecked),
            "existing": existing,
        })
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
        print("Copy Dependent Crops settings failed:\n{}".format(detail))
        forms.alert("Settings window failed.\n\n{}".format(detail[-1500:]),
                    title=core.TITLE, warn_icon=True)


main()
