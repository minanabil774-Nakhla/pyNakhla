# -*- coding: utf-8 -*-
"""Live section-box numbers floating over the 3D view.

pyRevit / IronPython 2.7, Revit 2023-2027. Needs the persistent engine
(modeless panel + ExternalEvent), set here and in bundle.yaml.
"""

__title__ = "3D Level\nBox"
__author__ = "Mina Nabil Nakhla"
__persistentengine__ = True
__doc__ = """Cut the active 3D view between a lower and a higher level, live.

Click: the 3D view's section box jumps to the saved levels and a small
borderless panel floats over the view. Type the offset from each level, or
the cut elevation - the box follows as you type (Enter applies at once,
Up/Down = 100 mm, Shift+Up/Down = 10 mm).
The - / + buttons make the box smaller / bigger in plan: every side moves
in / out by the typed amount; top and bottom stay. Drag the box or Undo and
the numbers follow. Click the button again, the x, or Esc to close it.

Shift+Click to choose the levels and default offsets; an open panel picks
them up straight away.
"""

import json
import traceback

import clr
# a fresh (persistent) engine has no WPF assemblies loaded yet
clr.AddReference("WindowsBase")
clr.AddReference("PresentationCore")
clr.AddReference("PresentationFramework")

from System import AppDomain, TimeSpan
from System.Windows import PresentationSource, Visibility
from System.Windows.Input import Key, Keyboard, ModifierKeys
from System.Windows.Interop import WindowInteropHelper
from System.Windows.Threading import DispatcherTimer

from Autodesk.Revit.DB import Transaction
from Autodesk.Revit.UI import ExternalEvent, IExternalEventHandler
from pyrevit import forms

import levelbox_core as core
try:
    core = reload(core)     # persistent engine: pick up edits to the core without restarting Revit
except Exception:
    pass


TITLE = core.TITLE
POLL_SECONDS = 0.7        # how often the numbers re-read the box
TYPE_DELAY_SECONDS = 0.45 # pause after typing before the box moves

# Floating (torn-off) view windows cover an owned panel, so the panel is made
# topmost while Revit is the active app and hidden while Revit is minimized.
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

XAML = u"""
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="3D Level Box"
        WindowStyle="None" AllowsTransparency="True" Background="Transparent"
        ResizeMode="NoResize" SizeToContent="WidthAndHeight"
        ShowInTaskbar="False" ShowActivated="False" Topmost="False"
        WindowStartupLocation="Manual" FontSize="12">
    <Window.Resources>
        <Style TargetType="TextBox">
            <Setter Property="Width" Value="72"/>
            <Setter Property="Margin" Value="4,2,0,2"/>
            <Setter Property="Padding" Value="3,1"/>
            <Setter Property="TextAlignment" Value="Right"/>
            <Setter Property="Background" Value="#FF141A22"/>
            <Setter Property="Foreground" Value="White"/>
            <Setter Property="CaretBrush" Value="White"/>
            <Setter Property="BorderBrush" Value="#FF3C4A5C"/>
        </Style>
        <Style TargetType="TextBlock">
            <Setter Property="Foreground" Value="#FFDDE6F0"/>
            <Setter Property="VerticalAlignment" Value="Center"/>
        </Style>
        <Style x:Key="StepButton" TargetType="Button">
            <Setter Property="Width" Value="22"/>
            <Setter Property="Height" Value="21"/>
            <Setter Property="Margin" Value="3,2,0,2"/>
            <Setter Property="Padding" Value="0"/>
            <Setter Property="FontWeight" Value="Bold"/>
            <Setter Property="Focusable" Value="False"/>
            <Setter Property="Cursor" Value="Hand"/>
            <Setter Property="Background" Value="#FF2A3546"/>
            <Setter Property="Foreground" Value="White"/>
            <Setter Property="BorderBrush" Value="#FF3C4A5C"/>
        </Style>
    </Window.Resources>
    <Border CornerRadius="6" Background="#E6202833" BorderBrush="#FF4A7FBF"
            BorderThickness="1" Padding="8,4,8,6">
        <StackPanel>
            <DockPanel x:Name="header" Background="Transparent" Cursor="SizeAll" Margin="0,0,0,2">
                <Button x:Name="close_btn" DockPanel.Dock="Right" Content="&#x2715;" Cursor="Hand"
                        Background="Transparent" BorderThickness="0" Foreground="#FF9FB3C8"
                        Padding="4,0" ToolTip="Close (Esc)"/>
                <TextBlock x:Name="view_tb" Foreground="#FF9FB3C8" FontSize="11"
                           Text="3D Level Box" TextTrimming="CharacterEllipsis" MaxWidth="330"/>
            </DockPanel>
            <Grid>
                <Grid.ColumnDefinitions>
                    <ColumnDefinition Width="Auto"/>
                    <ColumnDefinition Width="Auto" MinWidth="150"/>
                    <ColumnDefinition Width="Auto"/>
                    <ColumnDefinition Width="Auto"/>
                    <ColumnDefinition Width="Auto"/>
                    <ColumnDefinition Width="Auto"/>
                </Grid.ColumnDefinitions>
                <Grid.RowDefinitions>
                    <RowDefinition/><RowDefinition/>
                </Grid.RowDefinitions>

                <TextBlock Grid.Row="0" Text="&#x25B2;" Foreground="#FF32D2F0" Margin="0,0,6,0"/>
                <TextBlock x:Name="top_level_tb" Grid.Row="0" Grid.Column="1" FontWeight="SemiBold"
                           TextTrimming="CharacterEllipsis" MaxWidth="190"/>
                <TextBlock Grid.Row="0" Grid.Column="2" Text="off" Foreground="#FF9FB3C8" Margin="8,0,0,0"/>
                <TextBox x:Name="top_offset_tb" Grid.Row="0" Grid.Column="3"
                         ToolTip="Offset above the level (mm). Up/Down = 100 mm, Shift = 10 mm"/>
                <TextBlock Grid.Row="0" Grid.Column="4" Text="el" Foreground="#FF9FB3C8" Margin="8,0,0,0"/>
                <TextBox x:Name="top_elev_tb" Grid.Row="0" Grid.Column="5"
                         ToolTip="Cut elevation as on the level heads (mm)"/>

                <TextBlock Grid.Row="1" Text="&#x25BC;" Foreground="#FFFFCD3C" Margin="0,0,6,0"/>
                <TextBlock x:Name="bot_level_tb" Grid.Row="1" Grid.Column="1" FontWeight="SemiBold"
                           TextTrimming="CharacterEllipsis" MaxWidth="190"/>
                <TextBlock Grid.Row="1" Grid.Column="2" Text="off" Foreground="#FF9FB3C8" Margin="8,0,0,0"/>
                <TextBox x:Name="bot_offset_tb" Grid.Row="1" Grid.Column="3"
                         ToolTip="Offset above the level (mm). Up/Down = 100 mm, Shift = 10 mm"/>
                <TextBlock Grid.Row="1" Grid.Column="4" Text="el" Foreground="#FF9FB3C8" Margin="8,0,0,0"/>
                <TextBox x:Name="bot_elev_tb" Grid.Row="1" Grid.Column="5"
                         ToolTip="Cut elevation as on the level heads (mm)"/>
            </Grid>
            <StackPanel Orientation="Horizontal" Margin="0,4,0,0">
                <TextBlock Text="&#x25A1;" Foreground="#FF7FD99A" Margin="0,0,6,0"/>
                <TextBlock x:Name="plan_tb" Text="plan -" MinWidth="150"/>
                <TextBlock Text="grow / shrink" Foreground="#FF9FB3C8" Margin="8,0,0,0"/>
                <TextBox x:Name="grow_tb" Width="60"
                         ToolTip="How far each click moves every side of the box in plan (mm). Top and bottom stay."/>
                <TextBlock Text="mm" Foreground="#FF9FB3C8" Margin="4,0,2,0"/>
                <Button x:Name="shrink_btn" Style="{StaticResource StepButton}"
                        Content="&#x2212;" ToolTip="Make the box smaller in plan (all four sides move in)"/>
                <Button x:Name="grow_btn" Style="{StaticResource StepButton}"
                        Content="+" ToolTip="Make the box bigger in plan (all four sides move out)"/>
            </StackPanel>
            <DockPanel Margin="0,3,0,0">
                <TextBlock x:Name="height_tb" DockPanel.Dock="Right" Foreground="#FF9FB3C8" FontSize="11"/>
                <TextBlock x:Name="status_tb" Foreground="#FFFFB060" FontSize="11"
                           TextTrimming="CharacterEllipsis" MaxWidth="330"/>
            </DockPanel>
        </StackPanel>
    </Border>
</Window>
"""


def apply_box(doc, view, bottom, bottom_offset, top, top_offset):
    """Set the section box in one transaction. Raises ValueError with a readable message."""
    t = Transaction(doc, "3D Level Box")
    t.Start()
    try:
        core.set_box_z(doc, view, core.internal_z(bottom, bottom_offset), core.internal_z(top, top_offset))
        t.Commit()
    except ValueError:
        t.RollBack()
        raise
    except Exception as error:
        t.RollBack()
        raise ValueError(u"Revit refused the section box: {}".format(error))


class LiveHandler(IExternalEventHandler):
    """Runs the overlay's Revit work in API context (raised by the overlay's timers)."""

    def __init__(self, overlay):
        self.overlay = overlay

    def Execute(self, uiapp):
        try:
            self.overlay.on_revit(uiapp)
        except Exception:
            detail = traceback.format_exc()
            print(u"3D Level Box live update failed:\n{}".format(detail))
            try:
                self.overlay.set_status(u"Error - see the pyRevit output window.")
            except Exception:
                pass

    def GetName(self):
        return "3D Level Box live"


class LiveOverlay(forms.WPFWindow):
    def __init__(self, settings):
        forms.WPFWindow.__init__(self, XAML, literal_string=True)
        self.settings = dict(settings)
        self.settings_raw = AppDomain.CurrentDomain.GetData(core.SETTINGS_KEY)
        self.doc_key = None
        self.levels = []
        self.bottom = None
        self.top = None
        self.view_id = None
        self.pending = (settings["bottom_offset_mm"], settings["top_offset_mm"])   # cut on open
        self.dirty = False
        self._syncing = False
        self.placed = False
        self.notes = u""

        self.rows = {
            "bottom": (self.bot_offset_tb, self.bot_elev_tb),
            "top": (self.top_offset_tb, self.top_elev_tb),
        }
        for which, (offset_tb, elev_tb) in self.rows.items():
            offset_tb.TextChanged += self._typed_handler(which, True)
            elev_tb.TextChanged += self._typed_handler(which, False)
            for box in (offset_tb, elev_tb):
                box.PreviewKeyDown += self._key_handler(which, box is offset_tb)
                box.GotKeyboardFocus += self._select_all

        # -/+ make the box smaller/bigger in plan by the typed amount (top/bottom untouched)
        self.grow_pending = 0.0       # mm per side, summed over quick clicks
        self.grow_tb.Text = core.fmt_mm(settings.get("grow_mm", 500.0))
        self.grow_tb.GotKeyboardFocus += self._select_all
        self.grow_btn.Click += lambda s, a: self.grow(1)
        self.shrink_btn.Click += lambda s, a: self.grow(-1)
        self.step_buttons = [self.grow_btn, self.shrink_btn]

        self.handler = LiveHandler(self)
        self.event = ExternalEvent.Create(self.handler)

        self.poll = DispatcherTimer()
        self.poll.Interval = TimeSpan.FromSeconds(POLL_SECONDS)
        self.poll.Tick += self._on_poll
        self.typing = DispatcherTimer()
        self.typing.Interval = TimeSpan.FromSeconds(TYPE_DELAY_SECONDS)
        self.typing.Tick += self._on_typing_pause

        self.header.MouseLeftButtonDown += self._drag
        self.close_btn.Click += lambda s, a: self.Close()
        self.PreviewKeyDown += self._window_key
        self.Closed += self._on_closed

    # ------------------------------------------------------------ start / stop

    def start(self):
        self.revit_hwnd = None
        try:
            self.revit_hwnd = __revit__.MainWindowHandle.ToInt64()
            WindowInteropHelper(self).Owner = __revit__.MainWindowHandle
        except Exception:
            pass
        self.Topmost = True
        self.Show()
        self.poll.Start()
        self.event.Raise()

    def _on_closed(self, sender, args):
        self.poll.Stop()
        self.typing.Stop()
        try:
            self.event.Dispose()
        except Exception:
            pass
        if AppDomain.CurrentDomain.GetData(core.OVERLAY_KEY) is self:
            AppDomain.CurrentDomain.SetData(core.OVERLAY_KEY, None)

    def _drag(self, sender, args):
        try:
            self.DragMove()
        except Exception:
            pass

    def _window_key(self, sender, args):
        if args.Key == Key.Escape:
            args.Handled = True
            self.Close()

    def _on_poll(self, sender, args):
        self._keep_in_front()
        self.event.Raise()

    def _keep_in_front(self):
        """Stay above Revit's (floating) view windows, but not above other programs."""
        state = revit_window_state(self.revit_hwnd)
        revit_active, minimized = state if state is not None else (True, False)
        wanted = Visibility.Hidden if minimized else Visibility.Visible
        if self.Visibility != wanted:
            self.Visibility = wanted
        if self.Topmost != revit_active:
            self.Topmost = revit_active

    def set_status(self, text):
        self.status_tb.Text = text or u""
        self.status_tb.ToolTip = text or None

    # ------------------------------------------------------------ typing (UI thread)

    def _select_all(self, sender, args):
        sender.SelectAll()

    def _level(self, which):
        return self.bottom if which == "bottom" else self.top

    def _typed_handler(self, which, is_offset):
        def handler(sender, args):
            if self._syncing:
                return
            level = self._level(which)
            if level is None:
                return
            offset_tb, elev_tb = self.rows[which]
            try:
                if is_offset:
                    value = core.parse_mm(offset_tb.Text, u"Offset")
                    partner, text = elev_tb, core.fmt_mm(core.shown_elevation_mm(level, value), signed=True)
                else:
                    value = core.parse_mm(elev_tb.Text, u"Elevation")
                    partner, text = offset_tb, core.fmt_mm(core.offset_from_shown_elevation(level, value))
            except ValueError:
                return
            self._syncing = True
            try:
                partner.Text = text
            finally:
                self._syncing = False
            self.dirty = True
            self._update_height()
            self.typing.Stop()
            self.typing.Start()
        return handler

    def _key_handler(self, which, is_offset):
        def handler(sender, args):
            if args.Key in (Key.Enter, Key.Return):
                args.Handled = True
                self._queue_apply()
            elif args.Key in (Key.Up, Key.Down):
                args.Handled = True
                fine = (Keyboard.Modifiers & ModifierKeys.Shift) == ModifierKeys.Shift
                step = 10.0 if fine else 100.0
                if args.Key == Key.Down:
                    step = -step
                try:
                    value = core.parse_mm(sender.Text, u"Value")
                except ValueError:
                    return
                sender.Text = core.fmt_mm(value + step, signed=not is_offset)
                sender.CaretIndex = len(sender.Text)
        return handler

    def grow(self, sign):
        """+1 = bigger, -1 = smaller in plan: every side moves out/in by the typed amount."""
        try:
            amount = core.parse_mm(self.grow_tb.Text, u"Grow / shrink")
            if amount <= 0:
                raise ValueError(u"Grow / shrink must be more than 0 mm.")
        except ValueError as error:
            self.set_status(u"{}".format(error))
            return
        self.grow_pending += sign * amount     # quick clicks add up into one change
        self.event.Raise()

    def _on_typing_pause(self, sender, args):
        self._queue_apply()

    def _offsets(self):
        return (core.parse_mm(self.bot_offset_tb.Text, u"Bottom offset"),
                core.parse_mm(self.top_offset_tb.Text, u"Top offset"))

    def _queue_apply(self):
        self.typing.Stop()
        try:
            self.pending = self._offsets()
        except ValueError as error:
            self.set_status(u"{}".format(error))
            return
        self.dirty = False
        self.event.Raise()

    def _update_height(self):
        if self.bottom is None or self.top is None:
            self.height_tb.Text = u""
            return
        try:
            bottom, top = self._offsets()
        except ValueError:
            self.height_tb.Text = u"h -"
            return
        height = core.to_mm(core.internal_z(self.top, top) - core.internal_z(self.bottom, bottom))
        self.height_tb.Text = u"h {} mm".format(core.fmt_mm(height))

    def _show_offsets(self, bottom_offset, top_offset):
        """Write numbers read from Revit, leaving alone the box the user is typing in."""
        if self.dirty:
            return
        values = {"bottom": bottom_offset, "top": top_offset}
        self._syncing = True
        try:
            for which, (offset_tb, elev_tb) in self.rows.items():
                level = self._level(which)
                offset = values[which]
                if not offset_tb.IsKeyboardFocused:
                    text = core.fmt_mm(offset)
                    if offset_tb.Text != text:
                        offset_tb.Text = text
                if not elev_tb.IsKeyboardFocused:
                    text = core.fmt_mm(core.shown_elevation_mm(level, offset), signed=True)
                    if elev_tb.Text != text:
                        elev_tb.Text = text
        finally:
            self._syncing = False
        self._update_height()

    def _set_enabled(self, enabled):
        for offset_tb, elev_tb in self.rows.values():
            offset_tb.IsEnabled = enabled
            elev_tb.IsEnabled = enabled
        for button in self.step_buttons:
            button.IsEnabled = enabled

    # ------------------------------------------------------------ Revit side (API context)

    def _check_settings(self):
        """Pick up levels/offsets saved by Shift+Click while the panel is open."""
        raw = AppDomain.CurrentDomain.GetData(core.SETTINGS_KEY)
        if raw is None or raw == self.settings_raw:
            return False
        self.settings_raw = raw
        try:
            self.settings.update(json.loads(u"{}".format(raw)))
        except Exception:
            return False
        self.pending = (self.settings["bottom_offset_mm"], self.settings["top_offset_mm"])
        self.dirty = False
        self.grow_tb.Text = core.fmt_mm(self.settings.get("grow_mm", 500.0))
        return True

    def _resolve(self, doc):
        self.levels = core.sorted_levels(doc)
        self.bottom, self.top, notes = core.resolve_levels(self.levels, self.settings)
        if self.bottom is not None:
            self.bot_level_tb.Text = core.level_label(self.bottom)
            self.top_level_tb.Text = core.level_label(self.top)
        self.notes = u" ".join(notes)
        self.set_status(self.notes)

    def _place(self, uidoc, view):
        """Put the panel in the top-left corner of the 3D view, once."""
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
            pass

    def on_revit(self, uiapp):
        uidoc = uiapp.ActiveUIDocument
        if uidoc is None:
            self.set_status(u"No project open.")
            self._set_enabled(False)
            return
        doc = uidoc.Document
        view = doc.ActiveView

        settings_changed = self._check_settings()
        doc_key = u"{}|{}".format(doc.Title, doc.PathName)
        if doc_key != self.doc_key or settings_changed:
            self.doc_key = doc_key
            self._resolve(doc)
        if self.bottom is None:
            self.set_status(u"The model has no levels.")
            self._set_enabled(False)
            return

        problem = core.check_view(view)
        if problem:
            self.view_tb.Text = u"3D Level Box"
            self.set_status(problem)
            self._set_enabled(False)
            return
        self._set_enabled(True)
        self._place(uidoc, view)
        if self.view_id != view.Id:
            self.view_id = view.Id
            self.view_tb.Text = u"3D Level Box  ·  {}".format(core.element_name(view))
            self.set_status(self.notes)

        if self.pending is not None:
            bottom_offset, top_offset = self.pending
            self.pending = None
            try:
                apply_box(doc, view, self.bottom, bottom_offset, self.top, top_offset)
                self.set_status(self.notes)
            except ValueError as error:
                self.set_status(u"{}".format(error))
            try:
                uidoc.RefreshActiveView()
            except Exception:
                pass

        if self.grow_pending:
            amount, self.grow_pending = self.grow_pending, 0.0
            t = Transaction(doc, "3D Level Box - plan size")
            t.Start()
            try:
                core.grow_box_xy(view, amount)
                t.Commit()
                self.set_status(self.notes)
            except Exception as error:
                t.RollBack()
                self.set_status(u"{}".format(error))
            try:
                uidoc.RefreshActiveView()
            except Exception:
                pass

        size = core.plan_size_mm(view)
        self.plan_tb.Text = (u"plan {:.2f} × {:.2f} m".format(size[0] / 1000.0, size[1] / 1000.0)
                             if size else u"plan -")

        current = core.current_box_z(view)
        if current is None:
            if view.IsSectionBoxActive:
                self.set_status(u"Section box is tilted - turn it off and on.")
            else:
                self.set_status(u"Section box is off - press Enter in a box to turn it on.")
            return
        self._show_offsets(core.to_mm(current[0] - self.bottom.ProjectElevation),
                           core.to_mm(current[1] - self.top.ProjectElevation))


def main():
    # Second click closes the open panel
    existing = AppDomain.CurrentDomain.GetData(core.OVERLAY_KEY)
    if existing is not None:
        AppDomain.CurrentDomain.SetData(core.OVERLAY_KEY, None)
        try:
            existing.Close()
        except Exception:
            pass
        return

    uidoc = __revit__.ActiveUIDocument
    if uidoc is None:
        forms.alert(u"Open a project first.", title=TITLE)
        return
    doc = uidoc.Document
    view = doc.ActiveView
    problem = core.check_view(view)
    if problem:
        forms.alert(problem, title=TITLE)
        return

    settings = core.load_settings()
    raw = AppDomain.CurrentDomain.GetData(core.SETTINGS_KEY)
    if raw is not None:            # newer than the engine's cached config
        try:
            settings.update(json.loads(u"{}".format(raw)))
        except Exception:
            pass

    if not settings["show_window"]:
        bottom, top, notes = core.resolve_levels(core.sorted_levels(doc), settings)
        if bottom is None:
            forms.alert(u"\n".join(notes), title=TITLE)
            return
        try:
            apply_box(doc, view, bottom, settings["bottom_offset_mm"], top, settings["top_offset_mm"])
        except ValueError as error:
            forms.alert(u"{}".format(error), title=TITLE)
        return

    overlay = LiveOverlay(settings)
    AppDomain.CurrentDomain.SetData(core.OVERLAY_KEY, overlay)
    overlay.start()


try:
    main()
except Exception:
    detail = traceback.format_exc()
    print(u"3D Level Box failed:\n{}".format(detail))
    forms.alert(u"3D Level Box failed.\n\n{}".format(detail[-1500:]), title=TITLE, warn_icon=True)
