# -*- coding: utf-8 -*-
"""Power to Panel - the "Panels to hide" window, and helpers shared by both windows."""

import io
import os

import clr
for _assembly in ("PresentationCore", "PresentationFramework", "WindowsBase", "System"):
    clr.AddReference(_assembly)

from System import Object
from System.Collections.Generic import List
from System.ComponentModel import INotifyPropertyChanged, PropertyChangedEventArgs
from pyrevit import forms

FOLDER = os.path.dirname(os.path.abspath(__file__))


def read_xaml(name):
    """Window layout with the shared styles put in place."""
    texts = []
    for part in (name, "styles.xaml"):
        with io.open(os.path.join(FOLDER, part), "r", encoding="utf-8") as stream:
            texts.append(stream.read())
    return texts[0].replace(u"<!--STYLES-->", texts[1])


def net_list(items):
    result = List[Object]()
    for item in items:
        result.Add(item)
    return result


def display_names(panels):
    """{panel key: name}. Boards sharing a name also show their element id."""
    counts = {}
    for panel in panels:
        counts[panel.name] = counts.get(panel.name, 0) + 1
    return dict((panel.key, panel.name if counts[panel.name] == 1
                 else u"{} [{}]".format(panel.name, panel.key)) for panel in panels)


class Notify(INotifyPropertyChanged):
    """Row of a grid: tells WPF when a value changed."""
    def __init__(self):
        self._handlers = []

    def add_PropertyChanged(self, handler):
        self._handlers.append(handler)

    def remove_PropertyChanged(self, handler):
        if handler in self._handlers:
            self._handlers.remove(handler)

    def changed(self, *names):
        for name in names:
            args = PropertyChangedEventArgs(name)
            for handler in list(self._handlers):
                handler(self, args)


class PanelItem(Notify):
    def __init__(self, panel, name, hidden, on_change):
        Notify.__init__(self)
        self.panel = panel
        self._hidden = hidden
        self._on_change = on_change
        self.Name = name
        self.Level = panel.level
        self.System = panel.system_name

    @property
    def Hidden(self):
        return self._hidden

    @Hidden.setter
    def Hidden(self, value):
        if bool(value) != self._hidden:
            self._hidden = bool(value)
            self.changed("Hidden")
            self._on_change()


class HideWindow(forms.WPFWindow):
    def __init__(self, panels, hidden):
        forms.WPFWindow.__init__(self, read_xaml("ui_hide.xaml"), literal_string=True)
        self.saved = None               # set of UniqueIds after Save
        names = display_names(panels)
        self.items = [PanelItem(panel, names[panel.key], panel.uid in hidden, self.show_count)
                      for panel in panels]
        self.search_tb.TextChanged += self.on_search
        self.hide_btn.Click += lambda s, a: self.mark(True)
        self.show_btn.Click += lambda s, a: self.mark(False)
        self.show_all_btn.Click += self.on_show_all
        self.save_btn.Click += self.on_save
        self.cancel_btn.Click += lambda s, a: self.Close()
        self.on_search(None, None)
        self.show_count()

    def show_count(self):
        self.count_tb.Text = u"{} of {} panels hidden".format(
            sum(1 for item in self.items if item.Hidden), len(self.items))

    def on_search(self, sender, args):
        text = (self.search_tb.Text or u"").strip().lower()
        self.grid.ItemsSource = net_list(
            item for item in self.items
            if text in u"{} {} {}".format(item.Name, item.Level, item.System).lower())

    def mark(self, state):
        chosen = list(self.grid.SelectedItems)
        if not chosen:
            self.count_tb.Text = u"Highlight one or more panels first"
            return
        for item in chosen:
            item.Hidden = state
        self.show_count()

    def on_show_all(self, sender, args):
        for item in self.items:
            item.Hidden = False
        self.show_count()

    def on_save(self, sender, args):
        self.saved = set(item.panel.uid for item in self.items if item.Hidden)
        self.Close()


def ask(panels, hidden, owner=None):
    """The new set of hidden UniqueIds, or None when cancelled."""
    window = HideWindow(panels, hidden)
    if owner is not None:
        window.Owner = owner
    window.ShowDialog()
    return window.saved
