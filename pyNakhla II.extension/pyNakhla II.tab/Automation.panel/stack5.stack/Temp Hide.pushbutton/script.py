# -*- coding: utf-8 -*-
"""Temp Hide - list the temporarily hidden (HH) elements of the open view and show or
hide them one by one.

Borderless modeless window; every Revit call runs through an ExternalEvent.
pyRevit / IronPython 2.7 (persistent engine), Revit 2023-2027.
"""

__title__ = "Temp\nHide"
__author__ = "Mina Nabil Nakhla"
__persistentengine__ = True
__doc__ = """Version: 1.0
Date: 23.12.2026

Lists the elements temporarily hidden (HH) in the open view, so you can show them
again one by one instead of resetting everything with HR.

Workflow:
1. Hide elements with HH as usual.
2. Click Temp Hide. The hidden elements are listed by category, unticked.
3. Ticked = visible. Tick what you want back, untick what you want hidden.
4. Press Apply. One Undo reverts it.

Shown elements stay in the list so you can hide them again; Refresh removes them.
The window stays open and follows the active view. Click the button again, the x,
or Esc to close it. Permanently hidden elements are never touched.

Author: Mina Nabil Nakhla
"""

# IMPORTS
import traceback

import clr
# a fresh (persistent) engine has no WPF assemblies loaded yet
clr.AddReference("WindowsBase")
clr.AddReference("PresentationCore")
clr.AddReference("PresentationFramework")

from System import AppDomain, EventHandler, TimeSpan
from System.Windows import (
    PresentationSource, TextTrimming, Thickness, VerticalAlignment, Visibility,
)
from System.Windows.Controls import (
    Button, CheckBox, Dock, DockPanel, StackPanel, TextBlock,
)
from System.Windows.Input import Key
from System.Windows.Interop import WindowInteropHelper
from System.Windows.Threading import DispatcherTimer

from Autodesk.Revit.DB.Events import DocumentChangedEventArgs
from Autodesk.Revit.UI import ExternalEvent, IExternalEventHandler
from pyrevit import forms

import temphide_core as core
try:
    core = reload(core)     # persistent engine: pick up edits without restarting Revit
except NameError:
    pass

# VARIABLES
TITLE = core.TITLE
SLOT = "pyNakhla.TempHide.window"
POLL_SECONDS = 1.0          # how often the active view is checked (cheap, no transaction)
MAX_ROWS = 300              # element rows drawn per category
AUTO_EXPAND = 200           # a search with up to this many matches opens its categories

# Floating (torn-off) view windows cover an owned window, so it is made topmost
# while Revit is the active app and hidden while Revit is minimized.
REVIT_PID = None
try:
    import ctypes
    REVIT_PID = ctypes.windll.kernel32.GetCurrentProcessId()
    _user32 = ctypes.windll.user32
    _user32.GetForegroundWindow.restype = ctypes.c_void_p
    _user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
    _user32.IsIconic.argtypes = [ctypes.c_void_p]
except Exception:
    _user32 = None

XAML = u"""
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="Temp Hide" Width="350" Height="460" MinWidth="280" MinHeight="260"
        WindowStyle="None" AllowsTransparency="True" Background="Transparent"
        ResizeMode="CanResizeWithGrip" ShowInTaskbar="False" ShowActivated="False"
        WindowStartupLocation="CenterScreen" FontFamily="Segoe UI" FontSize="12"
        Foreground="#FFE7ECF2" UseLayoutRounding="True">
    <Window.Resources>
        <SolidColorBrush x:Key="Text" Color="#FFE7ECF2"/>
        <SolidColorBrush x:Key="Muted" Color="#FF8C99AB"/>
        <SolidColorBrush x:Key="Accent" Color="#FF32C5FF"/>
        <Style TargetType="Button">
            <Setter Property="Foreground" Value="{StaticResource Text}"/>
            <Setter Property="Background" Value="#FF2B3542"/>
            <Setter Property="BorderBrush" Value="#FF374354"/>
            <Setter Property="BorderThickness" Value="1"/>
            <Setter Property="Padding" Value="10,4"/>
            <Setter Property="Cursor" Value="Hand"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="Button">
                        <Border x:Name="bd" CornerRadius="4" Background="{TemplateBinding Background}"
                                BorderBrush="{TemplateBinding BorderBrush}"
                                BorderThickness="{TemplateBinding BorderThickness}">
                            <ContentPresenter Margin="{TemplateBinding Padding}"
                                              HorizontalAlignment="Center" VerticalAlignment="Center"/>
                        </Border>
                        <ControlTemplate.Triggers>
                            <Trigger Property="IsMouseOver" Value="True">
                                <Setter TargetName="bd" Property="Opacity" Value="0.8"/>
                            </Trigger>
                            <Trigger Property="IsEnabled" Value="False">
                                <Setter Property="Opacity" Value="0.4"/>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>
        <Style x:Key="Flat" TargetType="Button" BasedOn="{StaticResource {x:Type Button}}">
            <Setter Property="Background" Value="Transparent"/>
            <Setter Property="BorderThickness" Value="0"/>
            <Setter Property="Foreground" Value="{StaticResource Muted}"/>
            <Setter Property="Padding" Value="4,0"/>
            <Setter Property="Focusable" Value="False"/>
        </Style>
    </Window.Resources>
    <Border CornerRadius="6" Background="#F51B2129" BorderBrush="{StaticResource Accent}"
            BorderThickness="1" Padding="10,6,10,10">
        <DockPanel>
            <DockPanel x:Name="header" DockPanel.Dock="Top" Background="Transparent"
                       Cursor="SizeAll" Margin="0,0,0,6">
                <Button x:Name="close_btn" DockPanel.Dock="Right" Style="{StaticResource Flat}"
                        Content="&#x2715;" ToolTip="Close (Esc)"/>
                <TextBlock Text="Temp Hide" FontWeight="SemiBold" Foreground="{StaticResource Accent}"/>
                <TextBlock x:Name="view_tb" Foreground="{StaticResource Muted}" Margin="8,0,0,0"
                           TextTrimming="CharacterEllipsis"/>
            </DockPanel>

            <DockPanel DockPanel.Dock="Bottom" Margin="0,8,0,0">
                <Button x:Name="apply_btn" DockPanel.Dock="Right" Content="Apply" MinWidth="80"
                        Background="{StaticResource Accent}" Foreground="#FF10202B" FontWeight="SemiBold"
                        ToolTip="Show the ticked and hide the unticked elements (one Undo step)"/>
                <StackPanel Orientation="Horizontal">
                    <Button x:Name="all_btn" Content="Show all" Margin="0,0,6,0"
                            ToolTip="Reset Temporary Hide/Isolate now, same as HR"/>
                    <Button x:Name="refresh_btn" Content="Refresh"
                            ToolTip="Read the view again, drop unapplied ticks and remove visible elements from the list"/>
                </StackPanel>
            </DockPanel>
            <TextBlock x:Name="status_tb" DockPanel.Dock="Bottom" Foreground="#FFFFB060" FontSize="11"
                       TextWrapping="Wrap"/>
            <TextBlock x:Name="count_tb" DockPanel.Dock="Bottom" Foreground="{StaticResource Muted}"
                       FontSize="11" Margin="0,6,0,0"/>

            <Grid DockPanel.Dock="Top" Margin="0,0,0,6">
                <TextBox x:Name="search_tb" Background="#FF232B36" Foreground="{StaticResource Text}"
                         CaretBrush="White" BorderBrush="#FF374354" Padding="5,3"/>
                <TextBlock x:Name="hint_tb" Text="Search category, type or ID" IsHitTestVisible="False"
                           Foreground="{StaticResource Muted}" Margin="9,4,0,0"/>
            </Grid>
            <Border Background="#FF232B36" CornerRadius="4" Padding="4">
                <ScrollViewer VerticalScrollBarVisibility="Auto" HorizontalScrollBarVisibility="Disabled">
                    <StackPanel x:Name="list_sp"/>
                </ScrollViewer>
            </Border>
        </DockPanel>
    </Border>
</Window>
"""


# FUNCTIONS
def revit_window_state(main_hwnd):
    """(Revit is the foreground app, Revit main window minimized), or None if unknown."""
    if _user32 is None:
        return None
    try:
        pid = ctypes.c_ulong(0)
        _user32.GetWindowThreadProcessId(_user32.GetForegroundWindow(), ctypes.byref(pid))
        minimized = bool(_user32.IsIconic(main_hwnd)) if main_hwnd else False
        return pid.value == REVIT_PID, minimized
    except Exception:
        return None


class Scheduler(IExternalEventHandler):
    """Runs queued jobs in Revit API context. Jobs with the same key merge."""

    def __init__(self, on_error):
        self.jobs = []
        self.on_error = on_error
        self.event = None

    def add(self, key, job):
        if key not in [k for k, _ in self.jobs]:
            self.jobs.append((key, job))
        self.event.Raise()

    def Execute(self, uiapp):
        jobs, self.jobs = self.jobs, []
        for key, job in jobs:
            try:
                job(uiapp)
            except Exception as error:
                print(u"{} - {} failed:\n{}".format(TITLE, key, traceback.format_exc()))
                self.on_error(error)

    def GetName(self):
        return TITLE


class Group(object):
    """The widgets of one category."""

    def __init__(self, name, rows):
        self.name = name
        self.rows = rows
        self.box = None
        self.arrow = None
        self.panel = None
        self.row_boxes = []      # (row, checkbox), filled when first expanded


class TempHideWindow(forms.WPFWindow):
    def __init__(self, uiapp):
        forms.WPFWindow.__init__(self, XAML, literal_string=True)
        self.app = uiapp.Application
        self.revit_hwnd = None
        self.state = None        # (doc key, view id, temporary mode on) last loaded
        self.view_key = None     # (doc key, view id) on show
        self.view_id = None
        self.memory = {}         # view_key -> {id value: Row}
        self.rows = {}
        self.groups = []
        self.expanded = set()
        self.usable = False
        self.placed = False
        self._closed = False

        self.scheduler = Scheduler(self._on_job_error)
        self.scheduler.event = ExternalEvent.Create(self.scheduler)

        self.poll = DispatcherTimer()
        self.poll.Interval = TimeSpan.FromSeconds(POLL_SECONDS)
        self.poll.Tick += self._on_poll

        self.header.MouseLeftButtonDown += self._drag
        self.close_btn.Click += lambda s, a: self.Close()
        self.PreviewKeyDown += self._window_key
        self.search_tb.TextChanged += self._on_search
        self.apply_btn.Click += lambda s, a: self.request("apply", self.do_apply)
        self.all_btn.Click += lambda s, a: self.request("show all", self.do_show_all)
        self.refresh_btn.Click += lambda s, a: self.request("refresh", self.do_refresh)
        self.Closed += self._on_closed

        self.change_handler = EventHandler[DocumentChangedEventArgs](self._on_document_changed)
        self.app.DocumentChanged += self.change_handler

    # ------------------------------------------------------------ start / stop

    def start(self, uiapp):
        """Called from the ribbon command, so already in API context."""
        try:
            self.revit_hwnd = uiapp.MainWindowHandle.ToInt64()
            WindowInteropHelper(self).Owner = uiapp.MainWindowHandle
        except Exception:
            print(u"{}: no owner window:\n{}".format(TITLE, traceback.format_exc()))
        self.Topmost = True
        self.Show()
        self.load(uiapp)
        self.poll.Start()

    def _on_closed(self, sender, args):
        self._closed = True
        self.poll.Stop()
        if AppDomain.CurrentDomain.GetData(SLOT) is self:
            AppDomain.CurrentDomain.SetData(SLOT, None)
        try:
            self.app.DocumentChanged -= self.change_handler
        except Exception:
            # Revit may only allow this in API context: do it there (event stays alive)
            self.scheduler.add("unhook", self._unhook)
            return
        self.scheduler.event.Dispose()

    def _unhook(self, uiapp):
        uiapp.Application.DocumentChanged -= self.change_handler

    def _drag(self, sender, args):
        try:
            self.DragMove()
        except Exception:
            pass        # mouse button already released

    def _window_key(self, sender, args):
        if args.Key == Key.Escape:
            args.Handled = True
            self.Close()

    def _on_poll(self, sender, args):
        window_state = revit_window_state(self.revit_hwnd)
        revit_active, minimized = window_state if window_state is not None else (True, False)
        wanted = Visibility.Hidden if minimized else Visibility.Visible
        if self.Visibility != wanted:
            self.Visibility = wanted
        if self.Topmost != revit_active:
            self.Topmost = revit_active
        self.request("check", self.do_check)

    def request(self, key, job):
        if not self._closed:
            self.scheduler.add(key, job)

    def _on_job_error(self, error):
        if not self._closed:
            self.set_status(u"Failed: {}".format(error))

    def set_status(self, text):
        self.status_tb.Text = text or u""
        self.status_tb.Visibility = Visibility.Visible if text else Visibility.Collapsed

    # ------------------------------------------------------------ Revit side (API context)

    def _on_document_changed(self, sender, args):
        """HH, HR, Undo and Redo modify the view; deletions empty rows."""
        if self._closed or self.view_key is None:
            return
        try:
            if self._doc_key(args.GetDocument()) != self.view_key[0]:
                return
            changed = [core.id_value(i) for i in args.GetModifiedElementIds()]
            deleted = [core.id_value(i) for i in args.GetDeletedElementIds()]
            if self.view_key[1] in changed or any(key in self.rows for key in deleted):
                self.request("load", self.load)
        except Exception:
            print(u"{}: change event failed:\n{}".format(TITLE, traceback.format_exc()))

    def _doc_key(self, doc):
        return u"{}|{}".format(doc.Title, doc.PathName)

    def _context(self, uiapp):
        uidoc = uiapp.ActiveUIDocument
        if uidoc is None:
            return None, None, None
        return uidoc, uidoc.Document, uidoc.Document.ActiveView

    def _read_state(self, doc, view):
        if doc is None or view is None:
            return None
        return self._doc_key(doc), core.id_value(view.Id), core.is_active(view)

    def do_check(self, uiapp):
        """Timer: reload only when the view or its temporary mode changed."""
        if self._closed:
            return
        uidoc, doc, view = self._context(uiapp)
        if core.is_browser(view):
            return
        if self._read_state(doc, view) != self.state:
            self.load(uiapp)

    def load(self, uiapp):
        if self._closed:
            return
        uidoc, doc, view = self._context(uiapp)
        if core.is_browser(view):
            return
        if doc is not None and doc.IsModifiable:
            return              # another command is mid-transaction; the next check retries
        self.state = self._read_state(doc, view)
        view_key = self.state[:2] if self.state else None
        if view_key != self.view_key:
            for row in self.rows.values():      # unapplied ticks do not follow to another view
                row.wanted = row.visible
            self.view_key = view_key
            self.view_id = view.Id if view is not None else None
            self.set_status(None)
        self.view_tb.Text = core.element_name(view) if view is not None else u""

        problem = core.check_view(doc, view)
        self.usable = problem is None
        if problem:
            self.rows = {}
            self.set_status(problem)
        else:
            self.rows = self.memory.setdefault(view_key, {})
            core.merge_rows(doc, self.rows, core.hidden_ids(doc, view))
            self._place(uidoc, view)
        self.rebuild()

    def _place(self, uidoc, view):
        """Put the window in the top-left corner of the view, once."""
        if self.placed:
            return
        self.placed = True
        try:
            for ui_view in uidoc.GetOpenUIViews():
                if ui_view.ViewId == view.Id:
                    rect = ui_view.GetWindowRectangle()
                    scale_x = scale_y = 1.0
                    source = PresentationSource.FromVisual(self)
                    if source is not None:
                        matrix = source.CompositionTarget.TransformFromDevice
                        scale_x, scale_y = matrix.M11, matrix.M22
                    self.Left = rect.Left * scale_x + 12
                    self.Top = rect.Top * scale_y + 12
                    return
        except Exception:
            print(u"{}: could not place the window:\n{}".format(TITLE, traceback.format_exc()))

    def _listed_view(self, uiapp):
        """(uidoc, doc, view) if the listed view is still the active one, else reload."""
        uidoc, doc, view = self._context(uiapp)
        state = self._read_state(doc, view)
        if state is None or state[:2] != self.view_key:
            self.load(uiapp)
            self.set_status(u"The active view changed - nothing was applied.")
            return None
        return uidoc, doc, view

    def do_apply(self, uiapp):
        context = self._listed_view(uiapp)
        if context is None:
            return
        uidoc, doc, view = context
        pending = [row for row in self.rows.values() if row.pending]
        if not pending:
            return
        failed = core.apply_changes(
            doc, view,
            [row.element_id for row in pending if row.wanted],
            [row.element_id for row in pending if not row.wanted])
        for row in pending:
            row.visible = row.wanted        # no longer pending; load() reads the real state
        self.load(uiapp)
        self.set_status(u"{} element(s) cannot be hidden in this view.".format(len(failed))
                        if failed else None)
        uidoc.RefreshActiveView()

    def do_show_all(self, uiapp):
        context = self._listed_view(uiapp)
        if context is None:
            return
        uidoc, doc, view = context
        core.show_all(doc, view)
        for row in self.rows.values():
            row.visible = row.wanted = True
        self.load(uiapp)
        self.set_status(None)
        uidoc.RefreshActiveView()

    def do_refresh(self, uiapp):
        self.rows.clear()
        self.set_status(None)
        self.load(uiapp)

    # ------------------------------------------------------------ list (UI thread)

    def _on_search(self, sender, args):
        self.hint_tb.Visibility = (Visibility.Collapsed if self.search_tb.Text
                                   else Visibility.Visible)
        self.rebuild()

    def rebuild(self):
        words = (self.search_tb.Text or u"").lower().split()
        matches = [row for row in self.rows.values() if all(w in row.search for w in words)]
        by_category = {}
        for row in matches:
            by_category.setdefault(row.category, []).append(row)
        open_all = bool(words) and len(matches) <= AUTO_EXPAND

        self.list_sp.Children.Clear()
        self.groups = []
        for name in sorted(by_category, key=lambda n: n.lower()):
            rows = sorted(by_category[name], key=lambda r: (r.label.lower(), r.key))
            group = Group(name, rows)
            self.groups.append(group)
            self._add_group(group, open_all or name in self.expanded)
        if self.usable and not matches:
            empty = self._text(u"No match." if self.rows else
                               u"Nothing is temporarily hidden in this view.\n"
                               u"Select elements and press HH.", "Muted")
            empty.Margin = Thickness(6)
            self.list_sp.Children.Add(empty)
        self.search_tb.IsEnabled = self.usable
        self.refresh_btn.IsEnabled = self.usable
        self.update_footer()

    def _text(self, text, brush="Text"):
        block = TextBlock()
        block.Text = text
        block.Foreground = self.FindResource(brush)
        block.TextTrimming = TextTrimming.CharacterEllipsis
        block.VerticalAlignment = VerticalAlignment.Center
        return block

    def _add_group(self, group, is_open):
        line = DockPanel()
        line.Margin = Thickness(0, 2, 0, 2)
        group.arrow = Button()
        group.arrow.Style = self.FindResource("Flat")
        group.arrow.Width = 22
        group.arrow.Click += lambda s, a: self.toggle_group(group)
        count = self._text(u"{:,}".format(len(group.rows)), "Muted")
        count.Margin = Thickness(6, 0, 4, 0)
        DockPanel.SetDock(count, Dock.Right)
        group.box = CheckBox()
        group.box.Content = self._text(group.name)
        group.box.VerticalAlignment = VerticalAlignment.Center
        group.box.ToolTip = u"Show or hide all {} listed here".format(group.name)
        group.box.Click += lambda s, a: self.on_group_click(group)
        for child in (group.arrow, count, group.box):
            line.Children.Add(child)
        group.panel = StackPanel()
        group.panel.Margin = Thickness(40, 0, 0, 4)
        self.list_sp.Children.Add(line)
        self.list_sp.Children.Add(group.panel)
        self.open_group(group, is_open)
        self.update_group_box(group)

    def open_group(self, group, is_open):
        group.arrow.Content = u"\u25BE" if is_open else u"\u25B8"
        group.panel.Visibility = Visibility.Visible if is_open else Visibility.Collapsed
        if is_open and not group.row_boxes:
            for row in group.rows[:MAX_ROWS]:
                self._add_row(group, row)
            extra = len(group.rows) - MAX_ROWS
            if extra > 0:
                group.panel.Children.Add(self._text(
                    u"... and {:,} more - search to find them".format(extra), "Muted"))

    def toggle_group(self, group):
        is_open = group.panel.Visibility != Visibility.Visible
        if is_open:
            self.expanded.add(group.name)
        else:
            self.expanded.discard(group.name)
        self.open_group(group, is_open)

    def _add_row(self, group, row):
        text = u"{}  {}".format(row.key, row.label)
        box = CheckBox()
        box.Content = self._text(text)
        box.ToolTip = text
        box.Margin = Thickness(0, 2, 0, 2)
        box.IsChecked = row.wanted
        box.Click += lambda s, a: self.on_row_click(group, row, box)
        group.row_boxes.append((row, box))
        group.panel.Children.Add(box)

    def on_row_click(self, group, row, box):
        row.wanted = bool(box.IsChecked)
        self.update_group_box(group)
        self.update_footer()

    def on_group_click(self, group):
        wanted = not all(row.wanted for row in group.rows)
        for row in group.rows:
            row.wanted = wanted
        for row, box in group.row_boxes:
            box.IsChecked = wanted
        self.update_group_box(group)
        self.update_footer()

    def update_group_box(self, group):
        ticked = sum(1 for row in group.rows if row.wanted)
        if ticked == 0:
            group.box.IsChecked = False
        elif ticked == len(group.rows):
            group.box.IsChecked = True
        else:
            group.box.IsChecked = None

    def update_footer(self):
        rows = self.rows.values()
        hidden = sum(1 for row in rows if not row.visible)
        pending = sum(1 for row in rows if row.pending)
        text = u"{:,} hidden, {:,} shown".format(hidden, len(rows) - hidden)
        if pending:
            text += u", {:,} to apply".format(pending)
        self.count_tb.Text = text if self.usable else u""
        self.apply_btn.IsEnabled = self.usable and pending > 0
        self.all_btn.IsEnabled = self.usable and bool(self.state and self.state[2])


# MAIN
def main():
    # Second click closes the open window
    existing = AppDomain.CurrentDomain.GetData(SLOT)
    if existing is not None:
        AppDomain.CurrentDomain.SetData(SLOT, None)
        try:
            existing.Close()
            return
        except Exception:
            print(u"{}: old window was already gone:\n{}".format(TITLE, traceback.format_exc()))

    uiapp = __revit__
    if uiapp.ActiveUIDocument is None:
        forms.alert(u"Open a project first.", title=TITLE)
        return
    window = TempHideWindow(uiapp)
    AppDomain.CurrentDomain.SetData(SLOT, window)
    try:
        window.start(uiapp)
    except Exception:
        window.Close()
        raise


if __name__ == "__main__":
    try:
        main()
    except Exception:
        detail = traceback.format_exc()
        print(u"{} failed:\n{}".format(TITLE, detail))
        forms.alert(u"{} failed.\n\n{}".format(TITLE, detail[-1500:]), title=TITLE, warn_icon=True)
