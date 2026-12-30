# -*- coding: utf-8 -*-
"""Shift+Click settings for Auto Dimension (saved per user by pyRevit)."""

from pyrevit import forms

import dim_core as core


XAML = """
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="Auto Dimension - Settings"
        Width="500" SizeToContent="Height" ResizeMode="NoResize"
        WindowStartupLocation="CenterScreen" ShowInTaskbar="False">
    <StackPanel Margin="14">
        <GroupBox Header="Families to dimension (categories)" Padding="6">
            <WrapPanel x:Name="cat_panel"/>
        </GroupBox>
        <GroupBox Header="Family references" Margin="0,8,0,0" Padding="6">
            <Grid>
                <Grid.ColumnDefinitions>
                    <ColumnDefinition Width="190"/><ColumnDefinition Width="*"/>
                </Grid.ColumnDefinitions>
                <Grid.RowDefinitions>
                    <RowDefinition/><RowDefinition/><RowDefinition/><RowDefinition/>
                </Grid.RowDefinitions>
                <TextBlock Grid.Row="0" Text="Left/right and horizontal:" VerticalAlignment="Center"/>
                <TextBox x:Name="ref_x_tb" Grid.Row="0" Grid.Column="1" Margin="0,2"/>
                <TextBlock Grid.Row="1" Text="Up/down in plans:" VerticalAlignment="Center"/>
                <TextBox x:Name="ref_y_tb" Grid.Row="1" Grid.Column="1" Margin="0,2"/>
                <TextBlock Grid.Row="2" Text="Height in sections:" VerticalAlignment="Center"/>
                <TextBox x:Name="ref_z_tb" Grid.Row="2" Grid.Column="1" Margin="0,2"/>
                <CheckBox x:Name="ask_cb" Grid.Row="3" Grid.ColumnSpan="2" Margin="0,6,0,0"
                          Content="Ask which reference to use every run (lists the names in the selection)"/>
            </Grid>
        </GroupBox>
        <GroupBox Header="What to dimension" Margin="0,8,0,0" Padding="6">
            <StackPanel>
                <CheckBox x:Name="walls_cb" Margin="0,2" Content="Each family to the nearest wall face"/>
                <CheckBox x:Name="links_cb" Margin="20,2,0,2" Content="Include walls in linked models"/>
                <CheckBox x:Name="chain_cb" Margin="0,2" Content="Chain through families on one line (closed by walls)"/>
                <CheckBox x:Name="height_cb" Margin="0,2" Content="Sections / elevations: height above the family's level"/>
            </StackPanel>
        </GroupBox>
        <GroupBox Header="Placement" Margin="0,8,0,0" Padding="6">
            <Grid>
                <Grid.ColumnDefinitions>
                    <ColumnDefinition Width="260"/><ColumnDefinition Width="*"/>
                </Grid.ColumnDefinitions>
                <Grid.RowDefinitions>
                    <RowDefinition/><RowDefinition/><RowDefinition/><RowDefinition/>
                </Grid.RowDefinitions>
                <TextBlock Grid.Row="0" Text="Offset from family (paper mm):" VerticalAlignment="Center"/>
                <TextBox x:Name="offset_tb" Grid.Row="0" Grid.Column="1" Margin="0,2"/>
                <TextBlock Grid.Row="1" Text="Extra offset for chains (paper mm):" VerticalAlignment="Center"/>
                <TextBox x:Name="tier_tb" Grid.Row="1" Grid.Column="1" Margin="0,2"/>
                <TextBlock Grid.Row="2" Text="Skip wall closer than (model mm):" VerticalAlignment="Center"/>
                <TextBox x:Name="gap_tb" Grid.Row="2" Grid.Column="1" Margin="0,2"/>
                <TextBlock Grid.Row="3" Text="Dimension type:" VerticalAlignment="Center"/>
                <ComboBox x:Name="type_cb" Grid.Row="3" Grid.Column="1" Margin="0,2"/>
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

DEFAULT_TYPE = "<Project default>"


class SettingsWindow(forms.WPFWindow):
    def __init__(self, settings, type_names):
        forms.WPFWindow.__init__(self, XAML, literal_string=True)
        from System.Windows.Controls import CheckBox
        from System.Windows import Thickness
        self.cat_boxes = []
        for name, label in core.CATEGORY_CHOICES:
            box = CheckBox()
            box.Content = label
            box.Width = 150
            box.Margin = Thickness(0, 2, 0, 2)
            self.cat_panel.Children.Add(box)
            self.cat_boxes.append((name, box))
        self.type_names = [DEFAULT_TYPE] + list(type_names)
        for name in self.type_names:
            self.type_cb.Items.Add(name)
        self._show(settings)
        self.save_btn.Click += self.on_save
        self.cancel_btn.Click += self.on_cancel
        self.reset_btn.Click += self.on_reset

    def _show(self, settings):
        wanted = core.category_set(settings)
        for name, box in self.cat_boxes:
            box.IsChecked = name in wanted
        self.ref_x_tb.Text = settings["ref_x"]
        self.ref_y_tb.Text = settings["ref_y"]
        self.ref_z_tb.Text = settings["ref_z"]
        self.ask_cb.IsChecked = bool(settings["ask_reference"])
        self.walls_cb.IsChecked = bool(settings["to_walls"])
        self.links_cb.IsChecked = bool(settings["include_links"])
        self.chain_cb.IsChecked = bool(settings["chain"])
        self.height_cb.IsChecked = bool(settings["sec_height"])
        self.offset_tb.Text = "{:g}".format(settings["offset_mm"])
        self.tier_tb.Text = "{:g}".format(settings["tier_mm"])
        self.gap_tb.Text = "{:g}".format(settings["min_gap_mm"])
        name = settings["dim_type"]
        self.type_cb.SelectedIndex = self.type_names.index(name) if name in self.type_names else 0

    def on_reset(self, sender, args):
        self._show(dict(core.DEFAULTS))

    def on_cancel(self, sender, args):
        self.Close()

    def _number(self, box, label):
        try:
            value = float(box.Text.strip())
            if value < 0:
                raise ValueError()
            return value
        except Exception:
            raise ValueError(u"{} must be a positive number.".format(label))

    def on_save(self, sender, args):
        try:
            numbers = {
                "offset_mm": self._number(self.offset_tb, "Offset"),
                "tier_mm": self._number(self.tier_tb, "Chain offset"),
                "min_gap_mm": self._number(self.gap_tb, "Skip distance"),
            }
        except ValueError as error:
            forms.alert(str(error), title=core.TITLE)
            return
        dim_type = self.type_names[max(0, self.type_cb.SelectedIndex)]
        settings = {
            "categories": ",".join(name for name, box in self.cat_boxes if box.IsChecked),
            "ref_x": self.ref_x_tb.Text.strip() or core.DEFAULTS["ref_x"],
            "ref_y": self.ref_y_tb.Text.strip() or core.DEFAULTS["ref_y"],
            "ref_z": self.ref_z_tb.Text.strip() or core.DEFAULTS["ref_z"],
            "ask_reference": bool(self.ask_cb.IsChecked),
            "to_walls": bool(self.walls_cb.IsChecked),
            "include_links": bool(self.links_cb.IsChecked),
            "chain": bool(self.chain_cb.IsChecked),
            "sec_height": bool(self.height_cb.IsChecked),
            "dim_type": "" if dim_type == DEFAULT_TYPE else dim_type,
        }
        settings.update(numbers)
        core.save_settings(settings)
        self.Close()


def main():
    import traceback
    try:
        type_names = []
        try:
            doc = __revit__.ActiveUIDocument.Document
            type_names = [core.element_name(t) for t in core.linear_dimension_types(doc)]
        except Exception:
            pass
        window = SettingsWindow(core.load_settings(), type_names)
        window.Topmost = True
        window.ShowInTaskbar = True
        window.ShowDialog()
    except BaseException:
        detail = traceback.format_exc()
        print("Auto Dimension settings failed:\n{}".format(detail))
        forms.alert("Settings window failed.\n\n{}".format(detail[-1500:]),
                    title=core.TITLE, warn_icon=True)


main()
