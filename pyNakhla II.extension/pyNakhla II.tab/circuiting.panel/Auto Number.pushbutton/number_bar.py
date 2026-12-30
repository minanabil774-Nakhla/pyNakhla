# -*- coding: utf-8 -*-
"""Auto Number - the floating bar. It never calls Revit: + and - only change the next
number; Undo last and Finish end the current pick, and the run then does the work."""

# IMPORTS
import ctypes
import io
import os
import traceback

import clr
for _assembly in ("PresentationCore", "PresentationFramework", "WindowsBase"):
    clr.AddReference(_assembly)

from System import TimeSpan
from System.Windows import SystemParameters
from System.Windows.Interop import WindowInteropHelper
from System.Windows.Media import Color, SolidColorBrush
from System.Windows.Threading import DispatcherTimer
from pyrevit import forms

# VARIABLES
FOLDER = os.path.dirname(os.path.abspath(__file__))
WM_KEYDOWN, WM_KEYUP, VK_ESCAPE = 0x0100, 0x0101, 0x1B
GWL_EXSTYLE, WS_EX_NOACTIVATE = -20, 0x08000000

WARN = SolidColorBrush(Color.FromRgb(255, 200, 87))

_user32 = ctypes.windll.user32
_user32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
_user32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
_user32.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]


# FUNCTIONS
def read_xaml(name):
    """Window layout with the shared styles put in place."""
    texts = []
    for part in (name, "styles.xaml"):
        with io.open(os.path.join(FOLDER, part), "r", encoding="utf-8") as stream:
            texts.append(stream.read())
    return texts[0].replace(u"<!--STYLES-->", texts[1])


class NumberBar(forms.WPFWindow):
    def __init__(self, run, owner=None):
        forms.WPFWindow.__init__(self, read_xaml("bar.xaml"), literal_string=True, handle_esc=False)
        self.run = run
        self.owner = owner              # Revit's main window handle
        self.request = None             # "undo" or "finish", read when the pick has ended
        self.picking = False
        if owner is not None:
            WindowInteropHelper(self).Owner = owner
        self.place()
        self.plus_btn.Click += self.guarded(run.plus)
        self.minus_btn.Click += self.guarded(run.minus)
        self.undo_btn.Click += lambda s, a: self.ask("undo")
        self.finish_btn.Click += lambda s, a: self.ask("finish")
        self.body.MouseLeftButtonDown += self.on_drag
        self.SourceInitialized += self.on_ready
        self.timer = DispatcherTimer()  # Revit may miss one Esc: repeat until the pick ends
        self.timer.Interval = TimeSpan.FromMilliseconds(400)
        self.timer.Tick += lambda s, a: self.end_pick()

    def guarded(self, action):
        def handler(sender, args):
            try:
                action()
                self.refresh()
            except Exception as error:
                traceback.print_exc()
                self.message_tb.Text = u"Failed: {}".format(error)
        return handler

    # -- position -----------------------------------------------------------

    def place(self):
        """Last position when still on a screen, else top centre."""
        left, top = (SystemParameters.PrimaryScreenWidth - self.Width) / 2.0, 170.0
        try:
            x, y = [float(value) for value in self.run.settings["bar"].split(",")]
            low_x, low_y = SystemParameters.VirtualScreenLeft, SystemParameters.VirtualScreenTop
            if (low_x <= x <= low_x + SystemParameters.VirtualScreenWidth - 200
                    and low_y <= y <= low_y + SystemParameters.VirtualScreenHeight - 80):
                left, top = x, y
        except ValueError:
            pass                        # first run: nothing saved yet
        self.Left, self.Top = left, top

    def on_ready(self, sender, args):
        """Clicking the bar must not take the keyboard from Revit (Esc keeps working)."""
        try:
            handle = WindowInteropHelper(self).Handle.ToInt64()
            _user32.SetWindowLongW(handle, GWL_EXSTYLE, _user32.GetWindowLongW(
                handle, GWL_EXSTYLE) | WS_EX_NOACTIVATE)
        except Exception:
            traceback.print_exc()       # the bar works without it

    def on_drag(self, sender, args):
        try:
            self.DragMove()
            self.run.settings["bar"] = u"{:.0f},{:.0f}".format(self.Left, self.Top)
        except Exception:
            traceback.print_exc()

    # -- ending the pick ----------------------------------------------------

    def ask(self, request):
        """The run handles the request as soon as Revit returns from the pick."""
        if self.picking and self.request is None:
            self.request = request
            self.end_pick()
            self.timer.Start()

    def end_pick(self):
        if self.request is None or not self.picking:
            self.timer.Stop()
            return
        if self.owner is not None:
            handle = self.owner.ToInt64()
            _user32.PostMessageW(handle, WM_KEYDOWN, VK_ESCAPE, 0)
            _user32.PostMessageW(handle, WM_KEYUP, VK_ESCAPE, 0)

    def begin_pick(self):
        self.request, self.picking = None, True

    def take_request(self):
        """What ended the pick: "undo", "finish", or None for the user's own Esc."""
        self.timer.Stop()
        self.picking = False
        request, self.request = self.request, None
        return request

    # -- look ---------------------------------------------------------------

    def refresh(self):
        run, counter = self.run, self.run.counter
        self.next_tb.Text = counter.name() or u"No numbers left"
        self.number_tb.Text = u"-" if counter.number is None else u"{}".format(counter.number)
        text, warning = run.message, run.warning
        if counter.clash and not warning:
            text, warning = u"{} is already used by another element".format(counter.name()), True
        self.message_tb.Text = text or u"Click the next element"
        self.message_tb.Foreground = WARN if warning else self.FindResource("Text")
        count = len(run.steps)
        self.target_tb.Text = u"The first element sets the family and type" \
            if run.target.first is None else u"{}   |   {}   |   {} numbered".format(
                run.target.label, run.target.param[1], count)
        self.undo_btn.IsEnabled = count > 0
