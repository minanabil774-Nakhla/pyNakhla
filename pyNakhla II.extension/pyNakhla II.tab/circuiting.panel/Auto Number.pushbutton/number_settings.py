# -*- coding: utf-8 -*-
"""Auto Number - the settings window (Shift-Click)."""

# IMPORTS
import clr
for _assembly in ("PresentationCore", "PresentationFramework", "WindowsBase"):
    clr.AddReference(_assembly)

from System import Object
from System.Collections.Generic import List
from pyrevit import forms

import number_bar
import number_plan as plan

# VARIABLES
DIGITS = (u"1, 2, 3", u"01, 02, 03", u"001, 002, 003", u"0001, 0002, 0003")
AUTOMATIC_LABEL = u"Automatic (Panel Name, or Mark)"


# FUNCTIONS
def net_list(items):
    result = List[Object]()
    for item in items:
        result.Add(item)
    return result


class SettingsWindow(forms.WPFWindow):
    def __init__(self, settings, params):
        """params: [(name, key)] offered next to Automatic."""
        forms.WPFWindow.__init__(self, number_bar.read_xaml("settings.xaml"), literal_string=True)
        self.settings = settings
        self.saved = None               # new settings after Save
        self.params = {AUTOMATIC_LABEL: (plan.AUTOMATIC, u"")}
        labels = [AUTOMATIC_LABEL]
        known = dict((key, name) for name, key in params)
        if settings["param_key"] != plan.AUTOMATIC:
            known.setdefault(settings["param_key"], settings["param_name"])
        used = list(known.values())
        for key, name in sorted(known.items(), key=lambda pair: (pair[1].lower(), pair[0])):
            label = name if used.count(name) == 1 else u"{}  ({})".format(name, key[:10])
            self.params[label] = (key, name)
            labels.append(label)

        self.param_cb.ItemsSource = net_list(labels)
        self.digits_cb.ItemsSource = net_list(DIGITS)
        self.limit_cb.ItemsSource = net_list(plan.LIMITS)
        self.used_cb.ItemsSource = net_list(plan.USED)
        self.named_cb.ItemsSource = net_list(plan.NAMED)
        self.begin_cb.ItemsSource = net_list(plan.BEGINS)
        self.show(settings)
        for box in (self.prefix_tb, self.start_tb, self.step_tb, self.suffix_tb):
            box.TextChanged += lambda s, a: self.sample()
        self.digits_cb.SelectionChanged += lambda s, a: self.sample()
        self.save_btn.Click += self.on_save
        self.cancel_btn.Click += lambda s, a: self.Close()
        self.reset_btn.Click += lambda s, a: self.show(plan.clean(None))
        self.sample()

    def show(self, settings):
        self.prefix_tb.Text, self.suffix_tb.Text = settings["prefix"], settings["suffix"]
        self.start_tb.Text, self.step_tb.Text = settings["start"], settings["step"]
        self.digits_cb.SelectedIndex = settings["digits"] - 1
        self.limit_cb.SelectedItem, self.used_cb.SelectedItem = settings["limit"], settings["used"]
        self.named_cb.SelectedItem, self.begin_cb.SelectedItem = settings["named"], settings["begin"]
        self.labels_ck.IsChecked = settings["labels"]
        self.param_cb.SelectedItem = next(
            label for label, pair in self.params.items() if pair[0] == settings["param_key"])

    def read(self):
        settings = dict(self.settings)
        key, name = self.params[u"{}".format(self.param_cb.SelectedItem)]
        settings.update({
            "prefix": u"{}".format(self.prefix_tb.Text), "suffix": u"{}".format(self.suffix_tb.Text),
            "start": u"{}".format(self.start_tb.Text).strip(),
            "step": u"{}".format(self.step_tb.Text).strip(),
            "digits": self.digits_cb.SelectedIndex + 1, "param_key": key, "param_name": name,
            "limit": u"{}".format(self.limit_cb.SelectedItem),
            "used": u"{}".format(self.used_cb.SelectedItem),
            "named": u"{}".format(self.named_cb.SelectedItem),
            "begin": u"{}".format(self.begin_cb.SelectedItem),
            "labels": bool(self.labels_ck.IsChecked),
        })
        if any(settings[k] != self.settings[k] for k in ("prefix", "suffix", "start", "step")):
            settings["next"] = -1       # another series: Continue begins at Start again
        return settings

    def sample(self):
        """Show the first names, or what is wrong. True when the entries are valid."""
        try:
            settings = self.read()
            settings["begin"] = plan.BEGIN_START
            counter = plan.Counter(settings, plan.Names())
        except plan.EntryError as error:
            self.sample_tb.Text, self.message_tb.Text = u"", u"{}".format(error)
            return False
        names = []
        while counter.number is not None and len(names) < 3:
            names.append(counter.name())
            counter.forward()
        self.sample_tb.Text, self.message_tb.Text = u",  ".join(names), u""
        return True

    def on_save(self, sender, args):
        if self.sample():
            self.saved = self.read()
            self.Close()
