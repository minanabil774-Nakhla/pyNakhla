# -*- coding: utf-8 -*-
"""Selection Filter - narrow a set of elements by category, family/type and
parameter rules, then select, isolate or hide the result.

Modeless: the window stays open beside Revit; every Revit call runs through
an ExternalEvent. pyRevit / IronPython 2.7 (persistent engine), Revit 2023-2027.
"""

__title__ = "Selection\nFilter"
__author__ = "Mina Nabil Nakhla"
__doc__ = """Filter elements by category, family / type and parameter rules.

Look in: the current selection, the active view, the whole model, or
"like the selection" (same categories, the selected types start ticked).

Tick categories, then families / types, then add parameter rules
(equals, contains, greater than, has no value ...) joined by AND or OR.
The match count updates live.

The window stays open while you work in Revit. "Follow Revit selection"
reloads the list when you select other elements; "Dynamic selection"
selects the matches after every change.

Select, Add to selection, Deselect checked (remove the matches from the
current selection), Isolate or Hide (temporary) the result.
Look in, AND / OR, the two options and ticked categories are remembered.
"""

__persistentengine__ = True

import traceback

import clr
for _assembly in ("PresentationCore", "PresentationFramework", "WindowsBase"):
    try:
        clr.AddReference(_assembly)
    except Exception:
        pass

from Autodesk.Revit.DB import ElementId, TemporaryViewMode, Transaction
from Autodesk.Revit.UI import ExternalEvent, IExternalEventHandler
from System import AppDomain, EventHandler
from System.Collections.Generic import List
from System.Windows import (
    CornerRadius, FontWeights, GridLength, GridUnitType, SystemParameters, TextTrimming,
    Thickness, VerticalAlignment, Visibility, WindowStartupLocation, WindowState,
)
from System.Windows.Controls import (
    Border, Button, CheckBox, ColumnDefinition, ComboBox, Control, Dock, DockPanel, Grid,
    Orientation, RowDefinition, StackPanel, TextBlock, TextChangedEventHandler, TreeViewItem,
)
from System.Windows.Controls.Primitives import TextBoxBase
from System.Windows.Media import Brushes
from pyrevit import forms

import select_core as core
try:                                  # the persistent engine keeps old modules:
    reload(core)                      # always run the newest select_core.py
except NameError:
    import importlib
    importlib.reload(core)


TITLE = core.TITLE

XAML = """
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="Selection Filter"
        Width="1180" Height="720" MinWidth="900" MinHeight="500"
        WindowStartupLocation="CenterScreen" ShowInTaskbar="False"
        WindowStyle="None" ResizeMode="CanResize"
        Background="#FF1B2129" Foreground="#FFE7ECF2"
        FontFamily="Segoe UI" FontSize="12.5" UseLayoutRounding="True"
        TextOptions.TextFormattingMode="Display">
    <WindowChrome.WindowChrome>
        <WindowChrome CaptionHeight="46" ResizeBorderThickness="6" GlassFrameThickness="0" CornerRadius="0"/>
    </WindowChrome.WindowChrome>

    <Window.Resources>
        <SolidColorBrush x:Key="Bg" Color="#FF1B2129"/>
        <SolidColorBrush x:Key="Panel" Color="#FF232B36"/>
        <SolidColorBrush x:Key="Panel2" Color="#FF2B3542"/>
        <SolidColorBrush x:Key="Line" Color="#FF374354"/>
        <SolidColorBrush x:Key="Hover" Color="#FF334052"/>
        <SolidColorBrush x:Key="Text" Color="#FFE7ECF2"/>
        <SolidColorBrush x:Key="Muted" Color="#FF8C99AB"/>
        <SolidColorBrush x:Key="Accent" Color="#FF2F9BFF"/>
        <SolidColorBrush x:Key="AccentHover" Color="#FF52ADFF"/>
        <SolidColorBrush x:Key="AccentSoft" Color="#FF1E3A58"/>
        <SolidColorBrush x:Key="Danger" Color="#FFE5534B"/>
        <FontFamily x:Key="Icons">Segoe MDL2 Assets</FontFamily>

        <!-- Buttons -->
        <Style TargetType="Button">
            <Setter Property="Foreground" Value="{StaticResource Text}"/>
            <Setter Property="Background" Value="{StaticResource Panel2}"/>
            <Setter Property="BorderBrush" Value="{StaticResource Line}"/>
            <Setter Property="Padding" Value="12,6"/>
            <Setter Property="Cursor" Value="Hand"/>
            <Setter Property="FocusVisualStyle" Value="{x:Null}"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="Button">
                        <Border x:Name="bd" CornerRadius="6" Background="{TemplateBinding Background}"
                                BorderBrush="{TemplateBinding BorderBrush}" BorderThickness="1">
                            <ContentPresenter Margin="{TemplateBinding Padding}" HorizontalAlignment="Center" VerticalAlignment="Center"/>
                        </Border>
                        <ControlTemplate.Triggers>
                            <Trigger Property="IsMouseOver" Value="True">
                                <Setter TargetName="bd" Property="Background" Value="{StaticResource Hover}"/>
                            </Trigger>
                            <Trigger Property="IsPressed" Value="True">
                                <Setter TargetName="bd" Property="Background" Value="{StaticResource Line}"/>
                            </Trigger>
                            <Trigger Property="IsEnabled" Value="False">
                                <Setter Property="Opacity" Value="0.4"/>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>
        <Style x:Key="Primary" TargetType="Button" BasedOn="{StaticResource {x:Type Button}}">
            <Setter Property="Foreground" Value="White"/>
            <Setter Property="FontWeight" Value="SemiBold"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="Button">
                        <Border x:Name="bd" CornerRadius="6" Background="{StaticResource Accent}">
                            <ContentPresenter Margin="{TemplateBinding Padding}" HorizontalAlignment="Center" VerticalAlignment="Center"/>
                        </Border>
                        <ControlTemplate.Triggers>
                            <Trigger Property="IsMouseOver" Value="True">
                                <Setter TargetName="bd" Property="Background" Value="{StaticResource AccentHover}"/>
                            </Trigger>
                            <Trigger Property="IsEnabled" Value="False">
                                <Setter Property="Opacity" Value="0.4"/>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>
        <Style x:Key="Ghost" TargetType="Button" BasedOn="{StaticResource {x:Type Button}}">
            <Setter Property="Foreground" Value="{StaticResource Muted}"/>
            <Setter Property="Background" Value="Transparent"/>
            <Setter Property="BorderBrush" Value="Transparent"/>
            <Setter Property="Padding" Value="8,3"/>
        </Style>
        <Style x:Key="Chrome" TargetType="Button" BasedOn="{StaticResource Ghost}">
            <Setter Property="WindowChrome.IsHitTestVisibleInChrome" Value="True"/>
            <Setter Property="FontFamily" Value="{StaticResource Icons}"/>
            <Setter Property="FontSize" Value="10"/>
            <Setter Property="Width" Value="40"/>
            <Setter Property="Height" Value="30"/>
            <Setter Property="Padding" Value="0"/>
        </Style>

        <!-- Check box -->
        <Style TargetType="CheckBox">
            <Setter Property="Foreground" Value="{StaticResource Text}"/>
            <Setter Property="HorizontalContentAlignment" Value="Stretch"/>
            <Setter Property="Cursor" Value="Hand"/>
            <Setter Property="FocusVisualStyle" Value="{x:Null}"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="CheckBox">
                        <Border x:Name="row" Background="Transparent" CornerRadius="4" Padding="4,3">
                            <Grid>
                                <Grid.ColumnDefinitions>
                                    <ColumnDefinition Width="Auto"/>
                                    <ColumnDefinition Width="*"/>
                                </Grid.ColumnDefinitions>
                                <Border x:Name="box" Width="15" Height="15" CornerRadius="3" BorderThickness="1.5"
                                        BorderBrush="{StaticResource Muted}" Background="Transparent" VerticalAlignment="Center">
                                    <Grid>
                                        <Path x:Name="tick" Data="M2.5,7 L6,10.5 L11.5,3.5" Stroke="White" StrokeThickness="2"
                                              Visibility="Collapsed" Margin="-1,-1,0,0"/>
                                        <Rectangle x:Name="dash" Width="7" Height="2" Fill="White" Visibility="Collapsed"
                                                   HorizontalAlignment="Center" VerticalAlignment="Center"/>
                                    </Grid>
                                </Border>
                                <ContentPresenter Grid.Column="1" Margin="8,0,0,0" VerticalAlignment="Center"
                                                  HorizontalAlignment="{TemplateBinding HorizontalContentAlignment}"/>
                            </Grid>
                        </Border>
                        <ControlTemplate.Triggers>
                            <Trigger Property="IsMouseOver" Value="True">
                                <Setter TargetName="row" Property="Background" Value="{StaticResource Hover}"/>
                                <Setter TargetName="box" Property="BorderBrush" Value="{StaticResource Accent}"/>
                            </Trigger>
                            <Trigger Property="IsChecked" Value="True">
                                <Setter TargetName="box" Property="Background" Value="{StaticResource Accent}"/>
                                <Setter TargetName="box" Property="BorderBrush" Value="{StaticResource Accent}"/>
                                <Setter TargetName="tick" Property="Visibility" Value="Visible"/>
                            </Trigger>
                            <Trigger Property="IsChecked" Value="{x:Null}">
                                <Setter TargetName="box" Property="Background" Value="{StaticResource Accent}"/>
                                <Setter TargetName="box" Property="BorderBrush" Value="{StaticResource Accent}"/>
                                <Setter TargetName="dash" Property="Visibility" Value="Visible"/>
                            </Trigger>
                            <Trigger Property="IsEnabled" Value="False">
                                <Setter Property="Opacity" Value="0.4"/>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>
        <Style x:Key="Switch" TargetType="CheckBox">
            <Setter Property="Foreground" Value="{StaticResource Text}"/>
            <Setter Property="Cursor" Value="Hand"/>
            <Setter Property="FocusVisualStyle" Value="{x:Null}"/>
            <Setter Property="WindowChrome.IsHitTestVisibleInChrome" Value="True"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="CheckBox">
                        <StackPanel Orientation="Horizontal" Background="Transparent">
                            <Border x:Name="track" Width="32" Height="18" CornerRadius="9" Background="{StaticResource Line}" VerticalAlignment="Center">
                                <Ellipse x:Name="knob" Width="12" Height="12" Fill="{StaticResource Muted}" HorizontalAlignment="Left" Margin="3,0"/>
                            </Border>
                            <ContentPresenter Margin="8,0,0,0" VerticalAlignment="Center"/>
                        </StackPanel>
                        <ControlTemplate.Triggers>
                            <Trigger Property="IsChecked" Value="True">
                                <Setter TargetName="track" Property="Background" Value="{StaticResource Accent}"/>
                                <Setter TargetName="knob" Property="Fill" Value="White"/>
                                <Setter TargetName="knob" Property="HorizontalAlignment" Value="Right"/>
                            </Trigger>
                            <Trigger Property="IsEnabled" Value="False">
                                <Setter Property="Opacity" Value="0.4"/>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>

        <!-- Text box with placeholder (Tag) -->
        <Style TargetType="TextBox">
            <Setter Property="Foreground" Value="{StaticResource Text}"/>
            <Setter Property="Background" Value="{StaticResource Panel2}"/>
            <Setter Property="BorderBrush" Value="{StaticResource Line}"/>
            <Setter Property="CaretBrush" Value="{StaticResource Text}"/>
            <Setter Property="SelectionBrush" Value="{StaticResource Accent}"/>
            <Setter Property="Padding" Value="8,5"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="TextBox">
                        <Border x:Name="bd" CornerRadius="6" Background="{TemplateBinding Background}"
                                BorderBrush="{TemplateBinding BorderBrush}" BorderThickness="1">
                            <Grid>
                                <TextBlock x:Name="ph" Text="{TemplateBinding Tag}" Foreground="{StaticResource Muted}"
                                           Margin="10,0,0,0" VerticalAlignment="Center" Visibility="Collapsed" IsHitTestVisible="False"/>
                                <ScrollViewer x:Name="PART_ContentHost" Margin="{TemplateBinding Padding}" VerticalAlignment="Center"/>
                            </Grid>
                        </Border>
                        <ControlTemplate.Triggers>
                            <Trigger Property="Text" Value="">
                                <Setter TargetName="ph" Property="Visibility" Value="Visible"/>
                            </Trigger>
                            <Trigger Property="IsKeyboardFocused" Value="True">
                                <Setter TargetName="bd" Property="BorderBrush" Value="{StaticResource Accent}"/>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>

        <!-- Combo box -->
        <Style TargetType="ComboBoxItem">
            <Setter Property="Foreground" Value="{StaticResource Text}"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="ComboBoxItem">
                        <Border x:Name="bd" Padding="9,5" CornerRadius="4" Background="Transparent">
                            <ContentPresenter/>
                        </Border>
                        <ControlTemplate.Triggers>
                            <Trigger Property="IsSelected" Value="True">
                                <Setter TargetName="bd" Property="Background" Value="{StaticResource AccentSoft}"/>
                            </Trigger>
                            <Trigger Property="IsHighlighted" Value="True">
                                <Setter TargetName="bd" Property="Background" Value="{StaticResource Hover}"/>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>
        <Style TargetType="ComboBox">
            <Setter Property="Foreground" Value="{StaticResource Text}"/>
            <Setter Property="MinHeight" Value="30"/>
            <Setter Property="MaxDropDownHeight" Value="360"/>
            <Setter Property="FocusVisualStyle" Value="{x:Null}"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="ComboBox">
                        <Grid>
                            <ToggleButton x:Name="toggle" Focusable="False" ClickMode="Press" Cursor="Hand"
                                          IsChecked="{Binding IsDropDownOpen, Mode=TwoWay, RelativeSource={RelativeSource TemplatedParent}}">
                                <ToggleButton.Template>
                                    <ControlTemplate TargetType="ToggleButton">
                                        <Border x:Name="bd" Background="{StaticResource Panel2}" BorderBrush="{StaticResource Line}"
                                                BorderThickness="1" CornerRadius="6">
                                            <Path HorizontalAlignment="Right" VerticalAlignment="Center" Margin="0,0,11,0"
                                                  Data="M0,0 L4.5,4.5 L9,0" Stroke="{StaticResource Muted}" StrokeThickness="1.5"/>
                                        </Border>
                                        <ControlTemplate.Triggers>
                                            <Trigger Property="IsMouseOver" Value="True">
                                                <Setter TargetName="bd" Property="BorderBrush" Value="{StaticResource Accent}"/>
                                            </Trigger>
                                        </ControlTemplate.Triggers>
                                    </ControlTemplate>
                                </ToggleButton.Template>
                            </ToggleButton>
                            <ContentPresenter x:Name="content" IsHitTestVisible="False" Margin="10,5,30,5" VerticalAlignment="Center"
                                              Content="{TemplateBinding SelectionBoxItem}"
                                              ContentTemplate="{TemplateBinding SelectionBoxItemTemplate}"/>
                            <TextBox x:Name="PART_EditableTextBox" Style="{x:Null}" Visibility="Hidden" Margin="8,4,30,4"
                                     Background="Transparent" BorderThickness="0" VerticalAlignment="Center"
                                     Foreground="{StaticResource Text}" CaretBrush="{StaticResource Text}"
                                     IsReadOnly="{TemplateBinding IsReadOnly}"/>
                            <Popup x:Name="PART_Popup" Placement="Bottom" AllowsTransparency="True" Focusable="False"
                                   IsOpen="{TemplateBinding IsDropDownOpen}" PopupAnimation="Fade">
                                <Border Background="{StaticResource Panel2}" BorderBrush="{StaticResource Line}" BorderThickness="1"
                                        CornerRadius="6" Margin="0,3,0,0" Padding="3"
                                        MinWidth="{Binding ActualWidth, RelativeSource={RelativeSource TemplatedParent}}"
                                        MaxHeight="{TemplateBinding MaxDropDownHeight}">
                                    <ScrollViewer>
                                        <ItemsPresenter KeyboardNavigation.DirectionalNavigation="Contained"/>
                                    </ScrollViewer>
                                </Border>
                            </Popup>
                        </Grid>
                        <ControlTemplate.Triggers>
                            <Trigger Property="IsEditable" Value="True">
                                <Setter TargetName="PART_EditableTextBox" Property="Visibility" Value="Visible"/>
                                <Setter TargetName="content" Property="Visibility" Value="Hidden"/>
                            </Trigger>
                            <Trigger Property="IsEnabled" Value="False">
                                <Setter Property="Opacity" Value="0.4"/>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>

        <!-- Tabs -->
        <Style TargetType="TabControl">
            <Setter Property="Background" Value="Transparent"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="TabControl">
                        <DockPanel>
                            <Border DockPanel.Dock="Top" BorderBrush="{StaticResource Line}" BorderThickness="0,0,0,1" Margin="0,0,0,8">
                                <TabPanel IsItemsHost="True"/>
                            </Border>
                            <ContentPresenter ContentSource="SelectedContent"/>
                        </DockPanel>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>
        <Style TargetType="TabItem">
            <Setter Property="Foreground" Value="{StaticResource Muted}"/>
            <Setter Property="Cursor" Value="Hand"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="TabItem">
                        <Border x:Name="bd" Padding="4,6,14,7" BorderThickness="0,0,0,2" BorderBrush="Transparent" Background="Transparent">
                            <ContentPresenter ContentSource="Header" TextElement.FontWeight="SemiBold"/>
                        </Border>
                        <ControlTemplate.Triggers>
                            <Trigger Property="IsSelected" Value="True">
                                <Setter TargetName="bd" Property="BorderBrush" Value="{StaticResource Accent}"/>
                                <Setter Property="Foreground" Value="{StaticResource Text}"/>
                            </Trigger>
                            <Trigger Property="IsMouseOver" Value="True">
                                <Setter Property="Foreground" Value="{StaticResource Text}"/>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>

        <!-- Tree -->
        <Style TargetType="TreeView">
            <Setter Property="Background" Value="Transparent"/>
            <Setter Property="BorderThickness" Value="0"/>
            <Setter Property="Foreground" Value="{StaticResource Text}"/>
        </Style>
        <Style TargetType="TreeViewItem">
            <Setter Property="Foreground" Value="{StaticResource Text}"/>
            <Setter Property="FocusVisualStyle" Value="{x:Null}"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="TreeViewItem">
                        <StackPanel>
                            <Border x:Name="bd" CornerRadius="4" Padding="0,2" Background="Transparent">
                                <Grid>
                                    <Grid.ColumnDefinitions>
                                        <ColumnDefinition Width="20"/>
                                        <ColumnDefinition Width="*"/>
                                    </Grid.ColumnDefinitions>
                                    <ToggleButton x:Name="expander" Focusable="False" ClickMode="Press" Cursor="Hand"
                                                  IsChecked="{Binding IsExpanded, Mode=TwoWay, RelativeSource={RelativeSource TemplatedParent}}">
                                        <ToggleButton.Template>
                                            <ControlTemplate TargetType="ToggleButton">
                                                <Border Background="Transparent" Width="20" Height="20">
                                                    <Path x:Name="arrow" Data="M0,0 L4,4 L0,8" Stroke="{StaticResource Muted}" StrokeThickness="1.5"
                                                          HorizontalAlignment="Center" VerticalAlignment="Center"/>
                                                </Border>
                                                <ControlTemplate.Triggers>
                                                    <Trigger Property="IsChecked" Value="True">
                                                        <Setter TargetName="arrow" Property="Data" Value="M0,0 L4,4 L8,0"/>
                                                        <Setter TargetName="arrow" Property="Stroke" Value="{StaticResource Accent}"/>
                                                    </Trigger>
                                                </ControlTemplate.Triggers>
                                            </ControlTemplate>
                                        </ToggleButton.Template>
                                    </ToggleButton>
                                    <ContentPresenter Grid.Column="1" ContentSource="Header" VerticalAlignment="Center"/>
                                </Grid>
                            </Border>
                            <ItemsPresenter x:Name="items" Margin="20,0,0,0" Visibility="Collapsed"/>
                        </StackPanel>
                        <ControlTemplate.Triggers>
                            <Trigger Property="IsExpanded" Value="True">
                                <Setter TargetName="items" Property="Visibility" Value="Visible"/>
                            </Trigger>
                            <Trigger Property="HasItems" Value="False">
                                <Setter TargetName="expander" Property="Visibility" Value="Hidden"/>
                            </Trigger>
                            <Trigger SourceName="bd" Property="IsMouseOver" Value="True">
                                <Setter TargetName="bd" Property="Background" Value="{StaticResource Hover}"/>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>

        <!-- Thin scroll bars -->
        <ControlTemplate x:Key="VBar" TargetType="ScrollBar">
            <Track x:Name="PART_Track" IsDirectionReversed="True" Width="8">
                <Track.Thumb>
                    <Thumb>
                        <Thumb.Template>
                            <ControlTemplate TargetType="Thumb">
                                <Border CornerRadius="4" Background="#55FFFFFF" Margin="1,0"/>
                            </ControlTemplate>
                        </Thumb.Template>
                    </Thumb>
                </Track.Thumb>
            </Track>
        </ControlTemplate>
        <ControlTemplate x:Key="HBar" TargetType="ScrollBar">
            <Track x:Name="PART_Track" Height="8">
                <Track.Thumb>
                    <Thumb>
                        <Thumb.Template>
                            <ControlTemplate TargetType="Thumb">
                                <Border CornerRadius="4" Background="#55FFFFFF" Margin="0,1"/>
                            </ControlTemplate>
                        </Thumb.Template>
                    </Thumb>
                </Track.Thumb>
            </Track>
        </ControlTemplate>
        <Style TargetType="ScrollBar">
            <Setter Property="Template" Value="{StaticResource VBar}"/>
            <Setter Property="Width" Value="8"/>
            <Setter Property="MinWidth" Value="8"/>
            <Style.Triggers>
                <Trigger Property="Orientation" Value="Horizontal">
                    <Setter Property="Template" Value="{StaticResource HBar}"/>
                    <Setter Property="Width" Value="Auto"/>
                    <Setter Property="MinWidth" Value="0"/>
                    <Setter Property="Height" Value="8"/>
                </Trigger>
            </Style.Triggers>
        </Style>

        <Style x:Key="Card" TargetType="Border">
            <Setter Property="Background" Value="{StaticResource Panel}"/>
            <Setter Property="BorderBrush" Value="{StaticResource Line}"/>
            <Setter Property="BorderThickness" Value="1"/>
            <Setter Property="CornerRadius" Value="8"/>
            <Setter Property="Padding" Value="12,10"/>
        </Style>
        <Style x:Key="Caption" TargetType="TextBlock">
            <Setter Property="FontWeight" Value="SemiBold"/>
            <Setter Property="FontSize" Value="13"/>
            <Setter Property="VerticalAlignment" Value="Center"/>
        </Style>
        <Style x:Key="Badge" TargetType="Border">
            <Setter Property="Background" Value="{StaticResource AccentSoft}"/>
            <Setter Property="CornerRadius" Value="9"/>
            <Setter Property="Padding" Value="8,1"/>
            <Setter Property="VerticalAlignment" Value="Center"/>
        </Style>
        <Style x:Key="Hint" TargetType="TextBlock">
            <Setter Property="Foreground" Value="{StaticResource Muted}"/>
            <Setter Property="FontSize" Value="11.5"/>
            <Setter Property="TextWrapping" Value="Wrap"/>
        </Style>
        <Style TargetType="ToolTip">
            <Setter Property="Background" Value="{StaticResource Panel2}"/>
            <Setter Property="Foreground" Value="{StaticResource Text}"/>
            <Setter Property="BorderBrush" Value="{StaticResource Line}"/>
        </Style>
    </Window.Resources>

    <Border BorderBrush="{StaticResource Line}" BorderThickness="1">
        <Grid>
            <Grid.RowDefinitions>
                <RowDefinition Height="46"/>
                <RowDefinition Height="Auto"/>
                <RowDefinition Height="*"/>
                <RowDefinition Height="Auto"/>
            </Grid.RowDefinitions>

            <!-- Title bar -->
            <DockPanel Grid.Row="0" Margin="14,0,4,0">
                <StackPanel DockPanel.Dock="Right" Orientation="Horizontal" VerticalAlignment="Center">
                    <Button x:Name="min_btn" Style="{StaticResource Chrome}" Content="&#xE921;" ToolTip="Minimize"/>
                    <Button x:Name="close_btn" Style="{StaticResource Chrome}" Content="&#xE8BB;" ToolTip="Close (Esc)" IsCancel="True"/>
                </StackPanel>
                <Border Width="28" Height="28" CornerRadius="7" Background="{StaticResource Accent}" VerticalAlignment="Center">
                    <TextBlock Text="&#xE71C;" FontFamily="{StaticResource Icons}" FontSize="14" Foreground="White"
                               HorizontalAlignment="Center" VerticalAlignment="Center"/>
                </Border>
                <TextBlock Text="Selection Filter" FontSize="15" FontWeight="SemiBold" VerticalAlignment="Center" Margin="10,0,0,0"/>
                <TextBlock x:Name="title_tb" Foreground="{StaticResource Muted}" VerticalAlignment="Center" Margin="12,1,0,0"
                           TextTrimming="CharacterEllipsis"/>
            </DockPanel>

            <!-- Toolbar -->
            <Border Grid.Row="1" Style="{StaticResource Card}" Margin="12,0,12,10" Padding="12,8">
                <DockPanel>
                    <TextBlock Text="Look in" Foreground="{StaticResource Muted}" VerticalAlignment="Center" Margin="0,0,10,0"/>
                    <ComboBox x:Name="scope_cb" Width="300"/>
                    <Button x:Name="reload_btn" Margin="8,0,0,0" Padding="10,6" ToolTip="Read the selection / view / model again">
                        <StackPanel Orientation="Horizontal">
                            <TextBlock Text="&#xE72C;" FontFamily="{StaticResource Icons}" VerticalAlignment="Center" Margin="0,0,6,0"/>
                            <TextBlock Text="Reload" VerticalAlignment="Center"/>
                        </StackPanel>
                    </Button>
                    <CheckBox x:Name="follow_cb" Style="{StaticResource Switch}" Content="Follow Revit selection" Margin="18,0,0,0"
                              VerticalAlignment="Center"
                              ToolTip="Reload the list whenever you select other elements in Revit (selection scopes only)"/>
                    <TextBlock x:Name="scope_tb" Foreground="{StaticResource Muted}" VerticalAlignment="Center"
                               HorizontalAlignment="Right" TextTrimming="CharacterEllipsis" Margin="12,0,0,0"/>
                </DockPanel>
            </Border>

            <!-- Cards -->
            <Grid Grid.Row="2" Margin="12,0,12,0">
                <Grid.ColumnDefinitions>
                    <ColumnDefinition Width="1*" MinWidth="190"/>
                    <ColumnDefinition Width="10"/>
                    <ColumnDefinition Width="1.25*" MinWidth="220"/>
                    <ColumnDefinition Width="10"/>
                    <ColumnDefinition Width="1.6*" MinWidth="300"/>
                </Grid.ColumnDefinitions>

                <Border Grid.Column="0" Style="{StaticResource Card}">
                    <DockPanel>
                        <DockPanel DockPanel.Dock="Top" Margin="0,0,0,8">
                            <Border DockPanel.Dock="Right" Style="{StaticResource Badge}">
                                <TextBlock x:Name="cat_count_tb" FontSize="11.5" Foreground="{StaticResource AccentHover}"/>
                            </Border>
                            <TextBlock Text="Categories" Style="{StaticResource Caption}"/>
                        </DockPanel>
                        <TextBox x:Name="cat_search" DockPanel.Dock="Top" Tag="Search categories" Margin="0,0,0,8"/>
                        <StackPanel DockPanel.Dock="Bottom" Orientation="Horizontal" Margin="0,6,0,0">
                            <Button x:Name="cat_all_btn" Style="{StaticResource Ghost}" Content="Select all" ToolTip="Tick every category shown"/>
                            <Button x:Name="cat_none_btn" Style="{StaticResource Ghost}" Content="Clear" ToolTip="Untick every category shown"/>
                        </StackPanel>
                        <ScrollViewer VerticalScrollBarVisibility="Auto" HorizontalScrollBarVisibility="Disabled">
                            <StackPanel x:Name="cat_panel"/>
                        </ScrollViewer>
                    </DockPanel>
                </Border>
                <GridSplitter Grid.Column="1" Width="10" HorizontalAlignment="Stretch" Background="Transparent"
                              ResizeBehavior="PreviousAndNext" Cursor="SizeWE"/>

                <Border Grid.Column="2" Style="{StaticResource Card}">
                    <DockPanel>
                        <DockPanel DockPanel.Dock="Top" Margin="0,0,0,8">
                            <Border DockPanel.Dock="Right" Style="{StaticResource Badge}">
                                <TextBlock x:Name="fam_count_tb" FontSize="11.5" Foreground="{StaticResource AccentHover}"/>
                            </Border>
                            <TextBlock Text="Families and types" Style="{StaticResource Caption}"/>
                        </DockPanel>
                        <TextBox x:Name="fam_search" DockPanel.Dock="Top" Tag="Search families and types" Margin="0,0,0,8"/>
                        <StackPanel DockPanel.Dock="Bottom" Orientation="Horizontal" Margin="0,6,0,0">
                            <Button x:Name="fam_all_btn" Style="{StaticResource Ghost}" Content="Select all" ToolTip="Tick every family / type shown"/>
                            <Button x:Name="fam_none_btn" Style="{StaticResource Ghost}" Content="Clear" ToolTip="Untick every family / type shown"/>
                        </StackPanel>
                        <ScrollViewer VerticalScrollBarVisibility="Auto" HorizontalScrollBarVisibility="Disabled">
                            <StackPanel x:Name="fam_panel"/>
                        </ScrollViewer>
                    </DockPanel>
                </Border>
                <GridSplitter Grid.Column="3" Width="10" HorizontalAlignment="Stretch" Background="Transparent"
                              ResizeBehavior="PreviousAndNext" Cursor="SizeWE"/>

                <Border Grid.Column="4" Style="{StaticResource Card}" Padding="12,4,12,10">
                    <TabControl>
                        <TabItem Header="Parameter values">
                            <DockPanel>
                                <DockPanel DockPanel.Dock="Top" Margin="0,0,0,8">
                                    <CheckBox x:Name="values_cb" DockPanel.Dock="Right" Style="{StaticResource Switch}"
                                              Content="Search values" VerticalAlignment="Center" Margin="10,0,0,0"
                                              ToolTip="Also search inside every parameter's values (reads all values once - slower on big sets)"/>
                                    <TextBox x:Name="param_search" Tag="Search parameters"/>
                                </DockPanel>
                                <DockPanel DockPanel.Dock="Bottom" Margin="0,6,0,0">
                                    <Button x:Name="clear_ticks_btn" DockPanel.Dock="Left" Style="{StaticResource Ghost}" Content="Clear ticks"/>
                                    <TextBlock x:Name="picks_tb" Margin="6,0,0,0" VerticalAlignment="Center"
                                               Foreground="{StaticResource AccentHover}" TextTrimming="CharacterEllipsis"/>
                                </DockPanel>
                                <TextBlock DockPanel.Dock="Bottom" Style="{StaticResource Hint}" Margin="0,6,0,0"
                                           Text="Expand a parameter to see its values. Ticks in one parameter = OR, between parameters = AND.  t = type   s = shared"/>
                                <TreeView x:Name="param_tree"/>
                            </DockPanel>
                        </TabItem>
                        <TabItem Header="Rules">
                            <DockPanel>
                                <StackPanel DockPanel.Dock="Top" Orientation="Horizontal" Margin="0,0,0,8">
                                    <TextBlock Text="Match" Foreground="{StaticResource Muted}" VerticalAlignment="Center" Margin="0,0,8,0"/>
                                    <ComboBox x:Name="logic_cb" Width="170"/>
                                </StackPanel>
                                <StackPanel DockPanel.Dock="Bottom" Orientation="Horizontal" Margin="0,6,0,0">
                                    <Button x:Name="add_rule_btn" Padding="10,5" Margin="0,0,6,0">
                                        <StackPanel Orientation="Horizontal">
                                            <TextBlock Text="&#xE710;" FontFamily="{StaticResource Icons}" FontSize="11" VerticalAlignment="Center" Margin="0,0,6,0"/>
                                            <TextBlock Text="Add rule" VerticalAlignment="Center"/>
                                        </StackPanel>
                                    </Button>
                                    <Button x:Name="clear_rules_btn" Style="{StaticResource Ghost}" Content="Clear rules"/>
                                </StackPanel>
                                <TextBlock x:Name="units_tb" DockPanel.Dock="Bottom" Style="{StaticResource Hint}" Margin="0,6,0,0"/>
                                <ScrollViewer VerticalScrollBarVisibility="Auto" HorizontalScrollBarVisibility="Disabled">
                                    <StackPanel x:Name="rules_panel"/>
                                </ScrollViewer>
                            </DockPanel>
                        </TabItem>
                    </TabControl>
                </Border>
            </Grid>

            <!-- Action bar -->
            <Border Grid.Row="3" Background="{StaticResource Panel}" BorderBrush="{StaticResource Line}"
                    BorderThickness="0,1,0,0" Margin="0,12,0,0" Padding="16,10">
                <DockPanel LastChildFill="False">
                    <StackPanel Orientation="Horizontal" VerticalAlignment="Center">
                        <TextBlock x:Name="result_count_tb" Text="0" FontSize="22" FontWeight="SemiBold"
                                   Foreground="{StaticResource Accent}" VerticalAlignment="Center"/>
                        <TextBlock x:Name="result_tb" Foreground="{StaticResource Muted}" VerticalAlignment="Center" Margin="10,3,0,0"/>
                    </StackPanel>
                    <StackPanel DockPanel.Dock="Right" Orientation="Horizontal" VerticalAlignment="Center">
                        <CheckBox x:Name="dynamic_cb" Style="{StaticResource Switch}" Content="Dynamic selection"
                                  VerticalAlignment="Center" Margin="0,0,18,0"
                                  ToolTip="Select the matching elements in Revit after every change"/>
                        <Button x:Name="isolate_btn" Margin="0,0,6,0" ToolTip="Temporary isolate in the active view">
                            <StackPanel Orientation="Horizontal">
                                <TextBlock Text="&#xE890;" FontFamily="{StaticResource Icons}" VerticalAlignment="Center" Margin="0,0,6,0"/>
                                <TextBlock Text="Isolate" VerticalAlignment="Center"/>
                            </StackPanel>
                        </Button>
                        <Button x:Name="hide_btn" Content="Hide" Margin="0,0,6,0" ToolTip="Temporary hide in the active view"/>
                        <Button x:Name="reset_btn" Style="{StaticResource Ghost}" Content="Reset view" Margin="0,0,14,0"
                                ToolTip="Reset temporary hide / isolate"/>
                        <Button x:Name="deselect_btn" Content="Deselect checked" Margin="0,0,6,0"
                                ToolTip="Remove the matching elements from the current Revit selection; the rest stay selected"/>
                        <Button x:Name="add_btn" Content="Add to selection" Margin="0,0,6,0"/>
                        <Button x:Name="select_btn" Style="{StaticResource Primary}" Padding="22,7">
                            <StackPanel Orientation="Horizontal">
                                <TextBlock Text="&#xE8FB;" FontFamily="{StaticResource Icons}" VerticalAlignment="Center" Margin="0,0,8,0"/>
                                <TextBlock Text="Select" VerticalAlignment="Center"/>
                            </StackPanel>
                        </Button>
                    </StackPanel>
                </DockPanel>
            </Border>
        </Grid>
    </Border>
</Window>
"""


def _column(width):
    column = ColumnDefinition()
    column.Width = width
    return column


class RuleRow(object):
    """Parameter / operator / value controls for one rule."""

    def __init__(self, window):
        self.window = window
        self.busy = False

        grid = Grid()
        grid.ColumnDefinitions.Add(_column(GridLength(140)))
        grid.ColumnDefinitions.Add(_column(GridLength(1, GridUnitType.Star)))
        grid.ColumnDefinitions.Add(_column(GridLength(30)))
        grid.RowDefinitions.Add(RowDefinition())
        grid.RowDefinitions.Add(RowDefinition())

        self.param_cb = ComboBox()
        self.param_cb.IsTextSearchEnabled = True
        self.param_cb.Margin = Thickness(0, 0, 4, 4)
        self.param_cb.ToolTip = "Parameter (type its first letters to jump)"
        Grid.SetColumnSpan(self.param_cb, 2)

        self.remove_btn = Button()
        self.remove_btn.Content = u"✕"
        try:
            self.remove_btn.Style = window.FindResource("Ghost")
            self.remove_btn.Padding = Thickness(0)
        except Exception:
            pass
        self.remove_btn.Margin = Thickness(0, 0, 0, 4)
        self.remove_btn.ToolTip = "Remove this rule"
        Grid.SetColumn(self.remove_btn, 2)

        self.op_cb = ComboBox()
        self.op_cb.Margin = Thickness(0, 0, 4, 0)
        for op in core.OPERATORS:
            self.op_cb.Items.Add(op)
        self.op_cb.SelectedIndex = 0
        Grid.SetRow(self.op_cb, 1)

        self.value_cb = ComboBox()
        self.value_cb.IsEditable = True
        self.value_cb.ToolTip = "Type a value or pick one used by the filtered elements"
        Grid.SetRow(self.value_cb, 1)
        Grid.SetColumn(self.value_cb, 1)
        Grid.SetColumnSpan(self.value_cb, 2)

        for control in (self.param_cb, self.remove_btn, self.op_cb, self.value_cb):
            grid.Children.Add(control)

        self.root = Border()
        self.root.BorderBrush = window.brush("Line")
        self.root.Background = window.brush("Bg")
        self.root.BorderThickness = Thickness(1)
        self.root.CornerRadius = CornerRadius(6)
        self.root.Padding = Thickness(8)
        self.root.Margin = Thickness(0, 0, 0, 8)
        self.root.Child = grid

        self.param_cb.SelectionChanged += self.on_param
        self.op_cb.SelectionChanged += self.on_op
        self.value_cb.SelectionChanged += self.on_value_pick
        try:
            self.value_cb.AddHandler(TextBoxBase.TextChangedEvent,
                                     TextChangedEventHandler(self.on_value_text))
        except Exception:
            self.value_cb.KeyUp += self.on_value_text
        self.remove_btn.Click += self.on_remove

    # -- state --------------------------------------------------------------

    def name(self):
        item = self.param_cb.SelectedItem
        return u"{}".format(item) if item is not None else u""

    def rule(self):
        return core.Rule(self.name(), u"{}".format(self.op_cb.SelectedItem),
                         self.value_cb.Text)

    def set_names(self, names):
        current = self.name()
        self.busy = True
        try:
            self.param_cb.Items.Clear()
            for name in names:
                self.param_cb.Items.Add(name)
            if current:
                if current not in names:
                    self.param_cb.Items.Insert(0, current)
                self.param_cb.SelectedItem = current
        finally:
            self.busy = False

    def refresh_values(self, items):
        name = self.name()
        values = core.param_values(items, name) if name else []
        text = self.value_cb.Text
        self.busy = True
        try:
            self.value_cb.Items.Clear()
            for value in values:
                self.value_cb.Items.Add(value)
            self.value_cb.Text = text
        finally:
            self.busy = False

    def mark(self, rule):
        problem = rule.problem()
        if problem:
            self.value_cb.BorderBrush = self.window.brush("Danger")
            self.value_cb.ToolTip = u"Rule ignored: {}".format(problem)
        else:
            self.value_cb.ClearValue(Control.BorderBrushProperty)
            self.value_cb.ToolTip = getattr(self, "unit_tip", None) or "Type a value or pick one used by the filtered elements"

    # -- events -------------------------------------------------------------

    def on_param(self, sender, args):
        if self.busy:
            return
        window = self.window
        window.request(("values", id(self)),
                       lambda: (self.refresh_values(window.base_items()), window.compute()))

    def on_op(self, sender, args):
        self.value_cb.IsEnabled = u"{}".format(self.op_cb.SelectedItem) not in core.NO_VALUE_OPS
        if not self.busy:
            self.window.request_compute()

    def on_value_pick(self, sender, args):
        if not self.busy:
            self.window.request_compute()

    def on_value_text(self, sender, args):
        if not self.busy:
            self.window.request_compute()

    def on_remove(self, sender, args):
        self.window.remove_row(self)


class Scheduler(IExternalEventHandler):
    """Runs queued jobs in Revit API context. Jobs with the same key merge."""

    def __init__(self):
        self.jobs = []
        self.keys = set()
        self.event = None

    def add(self, key, job):
        if key in self.keys:
            return
        self.keys.add(key)
        self.jobs.append(job)
        try:
            self.event.Raise()
        except Exception:
            pass

    def Execute(self, uiapp):
        jobs, self.jobs, self.keys = self.jobs, [], set()
        for job in jobs:
            try:
                job()
            except Exception:
                print(u"{} job failed:\n{}".format(TITLE, traceback.format_exc()))

    def GetName(self):
        return TITLE


class FilterWindow(forms.WPFWindow):
    def __init__(self, uiapp, settings):
        forms.WPFWindow.__init__(self, XAML, literal_string=True)
        self.uiapp = uiapp
        self.uidoc = uiapp.ActiveUIDocument
        self.doc = self.uidoc.Document
        self.view = self.uidoc.ActiveView
        self.settings = settings
        self.items = []
        self.result = []
        self.cat_boxes = []          # (cat_key, cat_name, box)
        self.fam_boxes = []          # (fam_key, label_lower, box, header)
        self.fam_headers = []
        self.fam_unticked = set()
        self.cat_names = set(core.split_names(settings["categories"]))
        self.rows = []
        self.param_names = []
        self.param_info = {}         # name -> (is_type, is_shared)
        self.picks = {}              # name -> set of ticked values
        self.nodes = {}              # name -> tree node dict
        self.expanded = set()
        self.index_loaded = False
        self.applied = None          # id set this window last put in the Revit selection
        self._busy = False
        self._setting_values = False   # True only while the code itself ticks value boxes
        self._closed = False

        self.place_window()

        self.scheduler = Scheduler()
        self.scheduler.event = ExternalEvent.Create(self.scheduler)

        for scope in core.SCOPES:
            self.scope_cb.Items.Add(scope)
        for label in core.LOGIC_CHOICES:
            self.logic_cb.Items.Add(label)
        self.scope_cb.SelectedItem = self.start_scope()
        self.logic_cb.SelectedItem = settings["logic"]
        self.follow_cb.IsChecked = bool(settings["follow"])
        self.dynamic_cb.IsChecked = bool(settings["dynamic"])

        self.scope_cb.SelectionChanged += self.on_scope
        self.reload_btn.Click += self.on_scope
        self.follow_cb.Checked += self.on_scope
        self.dynamic_cb.Checked += self.on_dynamic
        self.cat_search.TextChanged += self.on_cat_search
        self.fam_search.TextChanged += self.on_fam_search
        self.cat_all_btn.Click += self.on_cat_all
        self.cat_none_btn.Click += self.on_cat_none
        self.fam_all_btn.Click += self.on_fam_all
        self.fam_none_btn.Click += self.on_fam_none
        self.logic_cb.SelectionChanged += self.on_logic
        self.param_search.TextChanged += self.on_param_search
        self.values_cb.Checked += self.on_param_search
        self.values_cb.Unchecked += self.on_param_search
        self.clear_ticks_btn.Click += self.on_clear_ticks
        self.add_rule_btn.Click += self.on_add_rule
        self.clear_rules_btn.Click += self.on_clear_rules
        self.select_btn.Click += self.on_select
        self.add_btn.Click += self.on_add_selection
        self.deselect_btn.Click += self.on_deselect
        self.isolate_btn.Click += self.on_isolate
        self.hide_btn.Click += self.on_hide
        self.reset_btn.Click += self.on_reset
        self.close_btn.Click += self.on_close
        self.min_btn.Click += self.on_minimize
        self.Closed += self.on_closed

        self.add_row()
        self.hook_revit()
        self.load_scope()          # first load runs now: the command is in API context

    # -- look -----------------------------------------------------------------

    def brush(self, key):
        try:
            return self.FindResource(key)
        except Exception:
            return Brushes.Gray

    def row_content(self, text, count):
        """List row: name on the left, count on the right."""
        row = DockPanel()
        number = TextBlock()
        number.Text = u"{:,}".format(count)
        number.Foreground = self.brush("Muted")
        number.FontSize = 11.5
        number.Margin = Thickness(8, 0, 4, 0)
        number.VerticalAlignment = VerticalAlignment.Center
        DockPanel.SetDock(number, Dock.Right)
        name = TextBlock()
        name.Text = text
        name.TextTrimming = TextTrimming.CharacterEllipsis
        name.VerticalAlignment = VerticalAlignment.Center
        row.Children.Add(number)
        row.Children.Add(name)
        return row

    def show_counts(self):
        ticked = sum(1 for _, _, box in self.cat_boxes if box.IsChecked)
        self.cat_count_tb.Text = u"{} / {}".format(ticked, len(self.cat_boxes))
        on = sum(1 for _, _, box, _ in self.fam_boxes if box.IsChecked)
        self.fam_count_tb.Text = u"{} / {}".format(on, len(self.fam_boxes))

    def place_window(self):
        """Restore the last size / position when it is still on screen."""
        try:
            left, top, width, height = [float(v) for v in self.settings["geometry"].split(",")]
            screen_l = SystemParameters.VirtualScreenLeft
            screen_t = SystemParameters.VirtualScreenTop
            screen_r = screen_l + SystemParameters.VirtualScreenWidth
            screen_b = screen_t + SystemParameters.VirtualScreenHeight
            if (width >= self.MinWidth and height >= self.MinHeight
                    and left >= screen_l - 20 and top >= screen_t - 20
                    and left + 200 <= screen_r and top + 100 <= screen_b):
                self.WindowStartupLocation = WindowStartupLocation.Manual
                self.Left, self.Top, self.Width, self.Height = left, top, width, height
        except Exception:
            pass

    def on_minimize(self, sender, args):
        self.WindowState = WindowState.Minimized

    # -- Revit events -------------------------------------------------------

    def hook_revit(self):
        self.selection_handler = None
        self.view_handler = None
        try:
            from Autodesk.Revit.UI.Events import SelectionChangedEventArgs
            self.selection_handler = EventHandler[SelectionChangedEventArgs](self.on_revit_selection)
            self.uiapp.SelectionChanged += self.selection_handler
        except Exception:
            self.selection_handler = None
            self.follow_cb.IsEnabled = False
            self.follow_cb.ToolTip = "This Revit version has no selection-changed event - use Reload."
        try:
            from Autodesk.Revit.UI.Events import ViewActivatedEventArgs
            self.view_handler = EventHandler[ViewActivatedEventArgs](self.on_revit_view)
            self.uiapp.ViewActivated += self.view_handler
        except Exception:
            self.view_handler = None

    def unhook_revit(self):
        try:
            if self.selection_handler is not None:
                self.uiapp.SelectionChanged -= self.selection_handler
        except Exception:
            pass
        try:
            if self.view_handler is not None:
                self.uiapp.ViewActivated -= self.view_handler
        except Exception:
            pass

    def current_ids(self):
        try:
            return set(core.id_value(i) for i in self.uidoc.Selection.GetElementIds())
        except Exception:
            return set()

    def on_revit_selection(self, sender, args):
        """Revit event (API context)."""
        if self._closed or not self.follow_cb.IsChecked:
            return
        if self.scope() not in core.SELECTION_SCOPES:
            return
        try:
            if not args.GetDocument().Equals(self.doc):
                return
        except Exception:
            pass
        if self.applied is not None and self.current_ids() == self.applied:
            return                  # our own Select / Dynamic selection
        self.applied = None
        self.load_scope()

    def on_revit_view(self, sender, args):
        """Revit event (API context): follow the active view and document."""
        if self._closed:
            return
        try:
            uidoc = self.uiapp.ActiveUIDocument
            if uidoc is None:
                return
            new_doc = not uidoc.Document.Equals(self.doc)
            self.uidoc, self.doc, self.view = uidoc, uidoc.Document, uidoc.ActiveView
        except Exception:
            return
        if new_doc or self.scope() in (core.SCOPE_VIEW, core.SCOPE_LIKE_VIEW):
            self.load_scope()
        self.Title = u"{} - {}".format(TITLE, self.view.Name)
        self.title_tb.Text = u"{}  |  {}".format(self.doc.Title, self.view.Name)

    # -- scheduling ---------------------------------------------------------

    def request(self, key, job):
        if not self._closed:
            self.scheduler.add(key, job)

    def request_compute(self):
        if not self._busy:
            self.request("compute", self.compute)

    def request_params(self):
        if not self._busy:
            self.request("params", self.refresh_and_compute)

    # -- units --------------------------------------------------------------

    def show_units(self):
        system, unit, example = core.units_info(self.doc)
        self.units_tb.Text = (u"Model units: {} ({}). Type lengths like {}. "
                              u"Areas, flows, etc. also follow the model's units. "
                              u"Text compares ignore case; instance parameters are read "
                              u"first, then type parameters.").format(system, unit, example)
        for row in self.rows:
            row.unit_tip = u"Value - lengths in {} (e.g. {})".format(unit, example)
            row.value_cb.ToolTip = row.unit_tip

    # -- scope --------------------------------------------------------------

    def start_scope(self):
        if self.uidoc.Selection.GetElementIds().Count:
            return core.SCOPE_SELECTION
        scope = self.settings["scope"]
        return core.SCOPE_VIEW if scope in core.SELECTION_SCOPES else scope

    def scope(self):
        return u"{}".format(self.scope_cb.SelectedItem)

    def on_scope(self, sender, args):
        self.request("scope", self.load_scope)

    def load_scope(self):
        """API context."""
        scope = self.scope()
        try:
            self.items, seeds = core.collect(self.doc, self.uidoc, scope)
        except Exception as error:
            self.items, seeds = [], None
            print(u"{}: could not read the elements: {}".format(TITLE, error))
        self.fam_unticked = set()
        if seeds is not None:
            self.fam_unticked = set(item.fam_key for item in self.items) - seeds

        self.build_categories(tick_all=scope in core.SELECTION_SCOPES)
        self.build_families()
        self.refresh_and_compute()

        self.Title = u"{} - {}".format(TITLE, self.view.Name)
        self.title_tb.Text = u"{}  |  {}".format(self.doc.Title, self.view.Name)
        self.show_units()
        if not self.items and scope in core.SELECTION_SCOPES:
            self.scope_tb.Text = "Nothing selected - select elements in Revit."
        else:
            categories = len(set(item.cat_key for item in self.items))
            self.scope_tb.Text = u"{:,} elements in {:,} categories".format(len(self.items), categories)

    # -- categories (UI only) -----------------------------------------------

    def build_categories(self, tick_all):
        counts, names = {}, {}
        for item in self.items:
            counts[item.cat_key] = counts.get(item.cat_key, 0) + 1
            names[item.cat_key] = item.cat_name
        self._busy = True
        try:
            self.cat_panel.Children.Clear()
            self.cat_boxes = []
            for key in sorted(counts, key=lambda k: names[k].lower()):
                box = CheckBox()
                box.Content = self.row_content(names[key], counts[key])
                box.Margin = Thickness(0)
                box.IsChecked = tick_all or names[key] in self.cat_names
                box.Checked += self.on_cat_tick
                box.Unchecked += self.on_cat_tick
                self.cat_panel.Children.Add(box)
                self.cat_boxes.append((key, names[key], box))
        finally:
            self._busy = False
        self.on_cat_search(None, None)
        self.show_counts()

    def ticked_cats(self):
        return set(key for key, _, box in self.cat_boxes if box.IsChecked)

    def on_cat_tick(self, sender, args):
        if self._busy:
            return
        for _, name, box in self.cat_boxes:
            if box.IsChecked:
                self.cat_names.add(name)
            else:
                self.cat_names.discard(name)
        self.build_families()
        self.request_params()

    def on_cat_search(self, sender, args):
        text = (self.cat_search.Text or u"").strip().lower()
        for _, name, box in self.cat_boxes:
            box.Visibility = Visibility.Visible if text in name.lower() else Visibility.Collapsed

    def _tick_cats(self, state):
        self._busy = True
        try:
            for _, _, box in self.cat_boxes:
                if box.Visibility == Visibility.Visible:
                    box.IsChecked = state
        finally:
            self._busy = False
        self.on_cat_tick(None, None)

    def on_cat_all(self, sender, args):
        self._tick_cats(True)

    def on_cat_none(self, sender, args):
        self._tick_cats(False)

    # -- families / types (UI only) -----------------------------------------

    def build_families(self):
        ticked = self.ticked_cats()
        counts, cat_names, by_cat = {}, {}, {}
        for item in self.items:
            if item.cat_key not in ticked:
                continue
            if item.fam_key not in counts:
                counts[item.fam_key] = 0
                by_cat.setdefault(item.cat_key, []).append(item.fam_key)
            counts[item.fam_key] += 1
            cat_names[item.cat_key] = item.cat_name

        self._busy = True
        try:
            self.fam_panel.Children.Clear()
            self.fam_boxes = []
            self.fam_headers = []
            for cat_key in sorted(by_cat, key=lambda k: cat_names[k].lower()):
                header = TextBlock()
                header.Text = cat_names[cat_key]
                header.FontWeight = FontWeights.SemiBold
                header.Foreground = self.brush("Muted")
                header.FontSize = 11.5
                header.Margin = Thickness(4, 10, 2, 3)
                self.fam_panel.Children.Add(header)
                self.fam_headers.append(header)
                for key in sorted(by_cat[cat_key], key=lambda k: core.natural_key(k[1])):
                    box = CheckBox()
                    box.Content = self.row_content(key[1], counts[key])
                    box.ToolTip = key[1]
                    box.Margin = Thickness(4, 0, 0, 0)
                    box.IsChecked = key not in self.fam_unticked
                    box.Checked += self.on_fam_tick
                    box.Unchecked += self.on_fam_tick
                    self.fam_panel.Children.Add(box)
                    self.fam_boxes.append((key, key[1].lower(), box, header))
        finally:
            self._busy = False
        self.on_fam_search(None, None)
        self.show_counts()

    def on_fam_tick(self, sender, args):
        if self._busy:
            return
        self.show_counts()
        for key, _, box, _ in self.fam_boxes:
            if box.IsChecked:
                self.fam_unticked.discard(key)
            else:
                self.fam_unticked.add(key)
        self.request_params()

    def on_fam_search(self, sender, args):
        text = (self.fam_search.Text or u"").strip().lower()
        shown = set()
        for _, label, box, header in self.fam_boxes:
            visible = text in label or text in header.Text.lower()
            box.Visibility = Visibility.Visible if visible else Visibility.Collapsed
            if visible:
                shown.add(id(header))
        for header in self.fam_headers:
            header.Visibility = Visibility.Visible if id(header) in shown else Visibility.Collapsed

    def _tick_fams(self, state):
        self._busy = True
        try:
            for _, _, box, _ in self.fam_boxes:
                if box.Visibility == Visibility.Visible:
                    box.IsChecked = state
        finally:
            self._busy = False
        self.on_fam_tick(None, None)

    def on_fam_all(self, sender, args):
        self._tick_fams(True)

    def on_fam_none(self, sender, args):
        self._tick_fams(False)

    # -- rules --------------------------------------------------------------

    def base_items(self):
        ticked = self.ticked_cats()
        unticked = self.fam_unticked
        alive = []
        for item in self.items:
            if item.cat_key in ticked and item.fam_key not in unticked:
                try:
                    if item.element.IsValidObject:
                        alive.append(item)
                except Exception:
                    pass
        return alive

    def refresh_and_compute(self):
        """API context: parameter names / values, then the result."""
        base = self.base_items()
        self.param_info = core.param_catalog(base)
        self.param_names = sorted(self.param_info, key=lambda name: name.lower())
        for row in self.rows:
            row.set_names(self.param_names)
            row.refresh_values(base)
        self.build_tree()
        self.compute()

    # -- parameter values tree ----------------------------------------------

    def build_tree(self):
        self._busy = True
        try:
            self.param_tree.Items.Clear()
            self.nodes = {}
            self.index_loaded = False
            for name in self.param_names:
                is_type, is_shared = self.param_info.get(name, (False, False))
                mark = TextBlock()
                mark.Text = (u"s " if is_shared else u"  ") + (u"t" if is_type else u" ")
                mark.Width = 26
                mark.FontWeight = FontWeights.Bold
                mark.Foreground = self.brush("Muted")
                mark.FontSize = 11
                mark.VerticalAlignment = VerticalAlignment.Center
                label = TextBlock()
                label.Text = name
                ticks = TextBlock()
                ticks.Margin = Thickness(6, 0, 0, 0)
                ticks.Foreground = self.brush("AccentHover")
                head_box = CheckBox()
                head_box.ToolTip = u"Tick all values of this parameter (click again to clear)"
                head_box.Margin = Thickness(0, 0, 2, 0)
                head_box.Padding = Thickness(0)
                head_box.VerticalAlignment = VerticalAlignment.Center
                head_box.Click += lambda s, a, n=name: self.on_head_click(n)
                header = StackPanel()
                header.Orientation = Orientation.Horizontal
                for part in (mark, head_box, label, ticks):
                    header.Children.Add(part)
                label.VerticalAlignment = VerticalAlignment.Center
                ticks.VerticalAlignment = VerticalAlignment.Center
                node = TreeViewItem()
                node.Header = header
                placeholder = TextBlock()
                placeholder.Text = u"loading..."
                placeholder.Foreground = self.brush("Muted")
                node.Items.Add(placeholder)
                node.Expanded += lambda s, a, n=name: self.on_expand(n, a)
                node.Collapsed += lambda s, a, n=name: self.on_collapse(n, a)
                self.param_tree.Items.Add(node)
                self.nodes[name] = {"item": node, "ticks": ticks, "head": head_box,
                                    "loaded": False, "values": []}
                self._show_ticks(name)
        finally:
            self._busy = False
        for name in list(self.expanded):
            if name in self.nodes:
                self.nodes[name]["item"].IsExpanded = True
        self.on_param_search(None, None)
        self._show_picks()

    def on_expand(self, name, args):
        node = self.nodes.get(name)
        if node is None or not node["item"].Equals(args.OriginalSource):
            return
        self.expanded.add(name)
        if not node["loaded"]:
            self.request(("load", name), lambda: self.load_values(name))

    def on_collapse(self, name, args):
        node = self.nodes.get(name)
        if node is not None and node["item"].Equals(args.OriginalSource):
            self.expanded.discard(name)

    def load_values(self, name, counts=None):
        """API context when counts is None."""
        node = self.nodes.get(name)
        if node is None:
            return
        if counts is None:
            counts = core.value_counts(self.base_items(), name)
        wanted = self.picks.get(name, set())
        self._setting_values = True
        try:
            node["item"].Items.Clear()
            node["values"] = []
            for value, count in counts:
                box = CheckBox()
                box.Content = self.row_content(value, count)
                box.IsChecked = value in wanted
                box.Checked += lambda s, a, n=name, v=value: self.on_value_tick(n, v, True)
                box.Unchecked += lambda s, a, n=name, v=value: self.on_value_tick(n, v, False)
                child = TreeViewItem()
                child.Header = box
                node["item"].Items.Add(child)
                node["values"].append((value.lower(), child, value))
            node["loaded"] = True
        finally:
            self._setting_values = False
        self._sync_head(name)
        self.on_param_search(None, None)

    def load_all_values(self):
        """API context: read every value once so the search can look inside them."""
        self.picks_tb.Text = u"Reading values..."
        index = core.value_index(self.base_items())
        for name in self.nodes:
            self.load_values(name, index.get(name, []))
        self.index_loaded = True
        self._show_picks()
        self.on_param_search(None, None)

    def on_tick_param(self, name, state):
        """All / None on one parameter: loads its values first when needed."""
        def job():
            node = self.nodes.get(name)
            if node is None:
                return
            if not node["loaded"]:
                self.load_values(name)
            wanted = self.picks.get(name, set())
            self._setting_values = True
            try:
                for _, child, value in node["values"]:
                    if child.Visibility != Visibility.Visible:
                        continue            # respect the value search
                    child.Header.IsChecked = state
                    if state:
                        wanted.add(value)
                    else:
                        wanted.discard(value)
            finally:
                self._setting_values = False
            if wanted:
                self.picks[name] = wanted
            else:
                self.picks.pop(name, None)
            self._show_ticks(name)
            self._show_picks()
            self.compute()
        self.request(("tick", name, state), job)

    def on_value_tick(self, name, value, state):
        """A value box was clicked. The boxes are the truth: re-read them all for
        this parameter so the ticks and the filter can never disagree."""
        if self._setting_values:
            return
        node = self.nodes.get(name)
        if node is not None and node["loaded"]:
            wanted = set(v for _, child, v in node["values"] if child.Header.IsChecked)
        else:
            wanted = set(self.picks.get(name, set()))
            if state:
                wanted.add(value)
            else:
                wanted.discard(value)
        if wanted:
            self.picks[name] = wanted
        else:
            self.picks.pop(name, None)
        self._show_ticks(name)
        self._show_picks()
        self.request("compute", self.compute)

    def on_head_click(self, name):
        """Box on a parameter row: tick all its values, or clear them when all are ticked."""
        node = self.nodes.get(name)
        if node is None:
            return
        wanted = self.picks.get(name, set())
        everything = (node["loaded"] and node["values"]
                      and all(v in wanted for _, _, v in node["values"]))
        self.on_tick_param(name, not everything)

    def _sync_head(self, name):
        node = self.nodes.get(name)
        if node is None:
            return
        wanted = self.picks.get(name, set())
        if not wanted:
            state = False
        elif node["loaded"] and node["values"] and all(v in wanted for _, _, v in node["values"]):
            state = True
        else:
            state = None                       # some values ticked: show a dash
        self._setting_values = True
        try:
            node["head"].IsChecked = state
        finally:
            self._setting_values = False

    def _show_ticks(self, name):
        node = self.nodes.get(name)
        if node is not None:
            count = len(self.picks.get(name, ()))
            node["ticks"].Text = u"({} ticked)".format(count) if count else u""
            self._sync_head(name)

    def _show_picks(self):
        parts = [u"{} ({})".format(name, len(values)) for name, values in sorted(self.picks.items())]
        self.picks_tb.Text = (u"Ticked: " + u", ".join(parts)) if parts else u""

    def on_param_search(self, sender, args):
        text = (self.param_search.Text or u"").strip().lower()
        in_values = bool(self.values_cb.IsChecked)
        if text and in_values and not self.index_loaded:
            self.request("index", self.load_all_values)
        for name, node in self.nodes.items():
            name_hit = not text or text in name.lower()
            value_hit = False
            for value, child, _ in node["values"]:
                show = name_hit or not in_values or text in value
                child.Visibility = Visibility.Visible if show else Visibility.Collapsed
                if text and in_values and text in value:
                    value_hit = True
            visible = name_hit or value_hit
            node["item"].Visibility = Visibility.Visible if visible else Visibility.Collapsed
            if value_hit and not name_hit and not node["item"].IsExpanded:
                self._busy = True
                try:
                    node["item"].IsExpanded = True
                finally:
                    self._busy = False

    def on_clear_ticks(self, sender, args):
        self.picks = {}
        self._setting_values = True
        try:
            for name, node in self.nodes.items():
                for _, child, _ in node["values"]:
                    child.Header.IsChecked = False
                self._show_ticks(name)
        finally:
            self._setting_values = False
        self._show_picks()
        self.request("compute", self.compute)

    def add_row(self):
        row = RuleRow(self)
        row.set_names(self.param_names)
        try:
            system, unit, example = core.units_info(self.doc)
            row.unit_tip = u"Value - lengths in {} (e.g. {})".format(unit, example)
            row.value_cb.ToolTip = row.unit_tip
        except Exception:
            pass
        self.rows.append(row)
        self.rules_panel.Children.Add(row.root)
        return row

    def remove_row(self, row):
        if row in self.rows:
            self.rows.remove(row)
            self.rules_panel.Children.Remove(row.root)
        if not self.rows:
            self.add_row()
        self.request_compute()

    def on_add_rule(self, sender, args):
        self.add_row()

    def on_clear_rules(self, sender, args):
        for row in list(self.rows):
            self.rules_panel.Children.Remove(row.root)
        self.rows = []
        self.add_row()
        self.request_compute()

    def on_logic(self, sender, args):
        self.request_compute()

    # -- result (API context) -----------------------------------------------

    def compute(self):
        base = self.base_items()
        rules = []
        for row in self.rows:
            rule = row.rule()
            row.mark(rule)
            if rule.usable():
                rules.append(rule)
        any_rule = u"{}".format(self.logic_cb.SelectedItem) == core.LOGIC_ANY
        picks = [(name, values) for name, values in self.picks.items() if values]
        try:
            self.result = [item for item in base
                           if core.passes_picks(item, picks) and core.passes(item, rules, any_rule)]
        except Exception:
            self.result = []
        self.result_count_tb.Text = u"{:,}".format(len(self.result))
        text = u"of {:,} elements match".format(len(base))
        if picks:
            text += u"  -  {} parameter{} ticked".format(len(picks), "" if len(picks) == 1 else "s")
        if rules:
            text += u"  -  {} rule{} active".format(len(rules), "" if len(rules) == 1 else "s")
        self.result_tb.Text = text
        enabled = bool(self.result)
        for button in (self.select_btn, self.add_btn, self.deselect_btn, self.isolate_btn, self.hide_btn):
            button.IsEnabled = enabled
        if self.dynamic_cb.IsChecked:
            self.set_selection(self.result_ids())

    def result_ids(self, hideable=False):
        ids = List[ElementId]()
        for item in self.result:
            try:
                if not item.element.IsValidObject:
                    continue
                if hideable and not item.element.CanBeHidden(self.view):
                    continue
            except Exception:
                continue
            ids.Add(item.element.Id)
        return ids

    def set_selection(self, ids):
        self.applied = set(core.id_value(i) for i in ids)
        self.uidoc.Selection.SetElementIds(ids)
        try:
            self.uidoc.RefreshActiveView()
        except Exception:
            pass

    # -- actions ------------------------------------------------------------

    def on_dynamic(self, sender, args):
        self.request_compute()

    def on_select(self, sender, args):
        self.request("select", lambda: self.set_selection(self.result_ids()))

    def on_add_selection(self, sender, args):
        def add():
            ids = List[ElementId]()
            seen = set()
            for element_id in list(self.uidoc.Selection.GetElementIds()) + list(self.result_ids()):
                key = core.id_value(element_id)
                if key not in seen:
                    seen.add(key)
                    ids.Add(element_id)
            self.set_selection(ids)
        self.request("add", add)

    def on_deselect(self, sender, args):
        def deselect():
            remove = set(core.id_value(i) for i in self.result_ids())
            ids = List[ElementId]()
            for element_id in self.uidoc.Selection.GetElementIds():
                if core.id_value(element_id) not in remove:
                    ids.Add(element_id)
            self.set_selection(ids)
        self.request("deselect", deselect)

    def _view_change(self, label, change):
        transaction = Transaction(self.doc, u"{} - {}".format(TITLE, label))
        transaction.Start()
        try:
            change()
            transaction.Commit()
        except Exception as error:
            if transaction.HasStarted() and not transaction.HasEnded():
                transaction.RollBack()
            forms.alert(u"{} failed in this view:\n\n{}".format(label, error), title=TITLE)
        try:
            self.uidoc.RefreshActiveView()
        except Exception:
            pass

    def _hide_job(self, label, isolate):
        def job():
            ids = self.result_ids(hideable=True)
            if not ids.Count:
                forms.alert("None of the matching elements can be hidden or isolated "
                            "in the active view.", title=TITLE)
                return
            if isolate:
                self._view_change(label, lambda: self.view.IsolateElementsTemporary(ids))
            else:
                self._view_change(label, lambda: self.view.HideElementsTemporary(ids))
        return job

    def on_isolate(self, sender, args):
        self.request("isolate", self._hide_job("Isolate", True))

    def on_hide(self, sender, args):
        self.request("hide", self._hide_job("Hide", False))

    def on_reset(self, sender, args):
        self.request("reset", lambda: self._view_change(
            "Reset view", lambda: self.view.DisableTemporaryViewMode(
                TemporaryViewMode.TemporaryHideIsolate)))

    def on_close(self, sender, args):
        self.Close()

    def on_closed(self, sender, args):
        self._closed = True
        self.unhook_revit()
        settings = dict(self.settings)
        settings.update({
            "scope": self.scope(),
            "logic": u"{}".format(self.logic_cb.SelectedItem),
            "follow": bool(self.follow_cb.IsChecked),
            "dynamic": bool(self.dynamic_cb.IsChecked),
            "categories": u"|".join(sorted(self.cat_names)),
            "geometry": u"{:.0f},{:.0f},{:.0f},{:.0f}".format(
                self.RestoreBounds.Left if self.WindowState != WindowState.Normal else self.Left,
                self.RestoreBounds.Top if self.WindowState != WindowState.Normal else self.Top,
                self.ActualWidth, self.ActualHeight),
        })
        core.save_settings(settings)
        try:
            self.scheduler.event.Dispose()
        except Exception:
            pass
        try:
            if AppDomain.CurrentDomain.GetData(SLOT) is self:
                AppDomain.CurrentDomain.SetData(SLOT, None)
        except Exception:
            pass


SLOT = "pyNakhla.SelectionFilter.window"


def code_version():
    """Changes whenever script.py or select_core.py is saved."""
    import os
    folder = os.path.dirname(os.path.abspath(__file__))
    stamps = []
    for name in ("script.py", "select_core.py"):
        try:
            stamps.append(str(os.path.getmtime(os.path.join(folder, name))))
        except Exception:
            stamps.append("?")
    return "|".join(stamps)


def main():
    uiapp = __revit__
    if uiapp.ActiveUIDocument is None:
        return

    # One window at a time: bring the open one to the front - unless the tool
    # was updated since it opened; then close it and open the new version.
    try:
        existing = AppDomain.CurrentDomain.GetData(SLOT)
        if existing is not None and existing.IsLoaded:
            if getattr(existing, "code_version", None) == code_version():
                existing.Activate()
                existing.request("scope", existing.load_scope)
                return
            existing.Close()
    except Exception:
        pass

    try:
        window = FilterWindow(uiapp, core.load_settings())
        try:
            from System.Windows.Interop import WindowInteropHelper
            WindowInteropHelper(window).Owner = uiapp.MainWindowHandle
        except Exception:
            pass        # not critical: only keeps the window above Revit
        window.code_version = code_version()
        AppDomain.CurrentDomain.SetData(SLOT, window)
        window.Show()
    except BaseException:
        detail = traceback.format_exc()
        print("Selection Filter failed:\n{}".format(detail))
        forms.alert("Selection Filter failed.\n\n{}".format(detail[-1500:]),
                    title=TITLE, warn_icon=True)


if __name__ == "__main__":
    main()
