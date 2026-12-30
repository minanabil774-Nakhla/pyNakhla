# -*- coding: utf-8 -*-
"""Power to Panel - the preview / edit window. Changes nothing in Revit: Apply hands
the plan back to script.py, which writes it after the window closes."""

import traceback

from System.Windows import SystemParameters, WindowStartupLocation, WindowState
from pyrevit import forms

import power_plan as plan
import combo_search
import hide_panels
from hide_panels import Notify, net_list

FEET_TO_M = 0.3048
COLOR_OK = u"#FF8CE0A8"
COLOR_WARN = u"#FFFFC857"
COLOR_MUTED = u"#FF9AA7B8"
LABEL_REMOVE = u"Remove from circuit"
LABEL_DISCONNECT = u"Disconnect circuit from panel"


def meters(feet):
    return u"" if feet is None else u"{:.1f}".format(feet * FEET_TO_M)


class RowItem(Notify):
    """One grid row. Names used by the XAML bindings start with a capital."""
    def __init__(self, row, window):
        Notify.__init__(self)
        self.row = row
        self._window = window
        self.Element = row.name
        self.Category = row.category
        self.Level = row.level
        volts = u"{:.0f} V".format(row.voltage) if row.voltage else u"? V"
        self.Load = u"{} / {}P".format(volts, row.poles or u"?")
        self.Current = u""
        self.Closest = u""
        self.Distance = u""
        self.DistanceSort = 0.0
        self.Circuit = u""
        self.Status = u""
        self.StatusColor = COLOR_MUTED
        self.Choices = net_list([])
        self._meaning = {}
        self.load_choices()

    def load_choices(self):
        """Dropdown of this element. Called again when the hidden list changes."""
        row, hidden = self.row, self._window.hidden_ids
        if row.panel_id is not None:
            mark = u" (hidden)" if row.panel_id in hidden else u""
            self.Current = u"{}{} / {}".format(row.panel_name, mark, row.circuit_name or u"-")
            self._keep = u"Keep: {}{}".format(row.panel_name, mark)
        elif row.circuit_id is not None:
            self.Current = u"(circuit without panel)"
            self._keep = u"Keep as is, no panel"
        else:
            self.Current = u"-"
            self._keep = u"Leave unconnected"
        labels = [self._keep]
        self._meaning = {self._keep: (plan.KEEP, None)}
        self._by_panel = {}
        for opt in row.options:
            if opt.panel.key == row.panel_id:
                continue
            label = u"{}   ({} m, {})".format(self._window.names[opt.panel.key],
                                              meters(opt.distance) or u"?",
                                              opt.panel.level or u"no level")
            labels.append(label)
            self._meaning[label] = (plan.CONNECT, opt.panel.key)
            self._by_panel[opt.panel.key] = label
        if row.circuit_id is not None:
            labels.append(LABEL_REMOVE)
            self._meaning[LABEL_REMOVE] = (plan.REMOVE, None)
        if row.panel_id is not None:
            labels.append(LABEL_DISCONNECT)
            self._meaning[LABEL_DISCONNECT] = (plan.DISCONNECT, None)
        self.Choices = net_list(labels)
        if row.closest is not None:
            self.Closest = self._window.names[row.closest.panel.key]
            self.Distance = meters(row.closest.distance)
            self.DistanceSort = row.closest.distance or 0.0
        else:
            self.Closest, self.Distance, self.DistanceSort = u"-", u"", 0.0

    @property
    def Choice(self):
        row = self.row
        if row.action == plan.REMOVE:
            return LABEL_REMOVE
        if row.action == plan.DISCONNECT:
            return LABEL_DISCONNECT
        if row.action == plan.CONNECT:
            return self._by_panel.get(row.target, self._keep)
        return self._keep

    @Choice.setter
    def Choice(self, value):
        # WPF sends None while it swaps the list: not a choice of the user
        if value is None or self._window.busy or value == self.Choice:
            return
        meaning = self._meaning.get(u"{}".format(value))
        if meaning is None:
            return
        if meaning[0] == plan.CONNECT:
            plan.set_panel(self.row, meaning[1])
        else:
            plan.set_action(self.row, meaning[0])
        self._window.refresh()

    def show(self, status, color, circuit):
        self.Status, self.StatusColor, self.Circuit = status, color, circuit
        self.changed("Choices", "Choice", "Current", "Closest", "Distance", "Circuit",
                     "Status", "StatusColor")


class PowerWindow(forms.WPFWindow):
    def __init__(self, rows, panels, settings, hidden, info=u"", save_hidden=None):
        """save_hidden(set of UniqueIds) -> problem text or None."""
        # Esc goes to an open dropdown first; Cancel (IsCancel) closes the window on Esc
        forms.WPFWindow.__init__(self, hide_panels.read_xaml("ui.xaml"), literal_string=True,
                                 handle_esc=False)
        self.search = combo_search.ComboSearch(self)
        self.rows = rows
        self.panels = panels
        self.names = hide_panels.display_names(panels)
        self.settings = settings
        self.hidden = set(hidden)
        self.save_hidden = save_hidden
        self.approved = None            # Plan after Apply
        self.busy = True
        self.find_hidden_ids()
        self.place_window()

        self.items = [RowItem(row, self) for row in rows]
        self.grid.ItemsSource = net_list(self.items)
        self.mode_cb.ItemsSource = net_list(plan.MODES)
        self.mode_cb.SelectedItem = settings["mode"]
        self.info_tb.Text = info
        self.fill_panels()

        self.mode_cb.SelectionChanged += self.on_mode
        for button, action in (
                (self.set_btn, self.on_set), (self.all_btn, self.on_all),
                (self.closest_btn, self.on_closest), (self.group_btn, self.on_group),
                (self.split_btn, self.on_split), (self.remove_btn, self.on_remove),
                (self.disconnect_btn, self.on_disconnect), (self.reset_btn, self.on_reset),
                (self.hidden_btn, self.on_hidden), (self.apply_btn, self.on_apply)):
            button.Click += self.guarded(action)
        self.cancel_btn.Click += lambda s, a: self.Close()
        self.Closing += self.on_closing
        self.busy = False
        self.refresh()

    def guarded(self, action):
        """Button handler: an error shows in the window, never reaches Revit."""
        def handler(sender, args):
            self.message_tb.Text = u""
            try:
                action()
            except Exception as error:
                traceback.print_exc()
                self.message_tb.Text = u"Failed: {}".format(error)
        return handler

    # -- look ---------------------------------------------------------------

    def place_window(self):
        """Last size and position, when still on a screen."""
        try:
            left, top, width, height = [float(v) for v in self.settings["geometry"].split(",")]
        except Exception:
            return                      # first run
        screen_l, screen_t = SystemParameters.VirtualScreenLeft, SystemParameters.VirtualScreenTop
        screen_r = screen_l + SystemParameters.VirtualScreenWidth
        screen_b = screen_t + SystemParameters.VirtualScreenHeight
        if (width >= self.MinWidth and height >= self.MinHeight and left >= screen_l - 20
                and top >= screen_t - 20 and left + 200 <= screen_r and top + 100 <= screen_b):
            self.WindowStartupLocation = WindowStartupLocation.Manual
            self.Left, self.Top, self.Width, self.Height = left, top, width, height

    def on_closing(self, sender, args):
        self.settings["mode"] = self.mode()
        if self.WindowState == WindowState.Normal:
            self.settings["geometry"] = u"{:.0f},{:.0f},{:.0f},{:.0f}".format(
                self.Left, self.Top, self.ActualWidth, self.ActualHeight)

    def mode(self):
        return u"{}".format(self.mode_cb.SelectedItem or plan.MODE_ELEMENT)

    def find_hidden_ids(self):
        self.hidden_ids = set(p.key for p in self.panels if p.uid in self.hidden)

    def fill_panels(self):
        """Toolbar panel list: every panel that is not hidden."""
        current = u"{}".format(self.panel_cb.SelectedItem or u"")
        self.panel_labels = {}
        labels = []
        for panel in self.panels:
            if panel.key in self.hidden_ids:
                continue
            label = u"{}   ({})".format(self.names[panel.key], panel.level or u"no level")
            self.panel_labels[label] = panel.key
            labels.append(label)
        self.panel_cb.ItemsSource = net_list(labels)
        if current in self.panel_labels:
            self.panel_cb.SelectedItem = current
        self.hidden_btn.Content = u"Hidden panels ({})...".format(len(self.hidden_ids))

    # -- status -------------------------------------------------------------

    def refresh(self):
        """Plan again and update every row."""
        self.plan = plan.build(self.rows, self.mode())
        short = plan.short_panels(self.plan, self.panels)
        self.busy = True
        try:
            for item in self.items:
                item.show(*self.describe(item.row, short))
        finally:
            self.busy = False
        count = self.plan.count
        self.count_tb.Text = (u"New circuits: {}    Circuits moved: {}    Remove from circuit: {} element(s)"
                              u"    Circuits disconnected: {}").format(
            count(plan.OP_CREATE), count(plan.OP_MOVE),
            sum(len(op.rows) for op in self.plan.ops if op.kind == plan.OP_REMOVE),
            count(plan.OP_DISCONNECT))
        self.apply_btn.IsEnabled = bool(self.plan.ops)

    def describe(self, row, short):
        """(status, colour, circuit label) of one row."""
        op = self.plan.by_row.get(row.key)
        warnings = list(self.plan.notes.get(row.key, []))
        if row.flag:
            warnings.insert(0, row.flag)
        if op is None:
            if row.panel_id is not None:
                text = u"No change"
            elif row.only_hidden:
                text = u"Every suitable panel is hidden"
            elif not row.options:
                text = u"No suitable panel for this voltage / poles"
            else:
                text = u"Not connected"
            color = COLOR_MUTED if row.panel_id is not None or row.edited else COLOR_WARN
            if warnings:
                text, color = u"{}. {}".format(text, u". ".join(warnings)), COLOR_WARN
            return text, color, row.group or u""
        if op.kind == plan.OP_REMOVE:
            text = (u"Leaves circuit {}".format(row.circuit_name) if row.panel_id is not None
                    else u"Leaves its circuit")
        elif op.kind == plan.OP_DISCONNECT:
            text = u"Circuit {} loses its panel".format(row.circuit_name)
            others = self.plan.outside(op)
            if others:
                warnings.append(u"Also affects {} other element(s) on the circuit".format(others))
        else:
            option = row.option(op.panel_id)
            if op.kind == plan.OP_MOVE and row.panel_id is None:
                text = u"Connects its existing circuit"
            elif op.kind == plan.OP_MOVE:
                text = u"Moves circuit {} with its data".format(row.circuit_name)
            elif len(op.rows) > 1:
                text = u"New circuit, {} elements".format(len(op.rows))
            else:
                text = u"New circuit"
            if option is not None and not option.same_level:
                warnings.append(u"Panel is on another level")
            if option is not None and not option.verified:
                warnings.append(u"Voltage / poles not verified")
            if op.panel_id in short:
                warnings.append(u"Panel looks full: needs {} way(s), {} free".format(*short[op.panel_id]))
        warnings.extend(row.warnings)
        label = op.label
        if row.group and self.mode() == plan.MODE_MANUAL and label:
            label = u"{} ({})".format(label, row.group)
        if warnings:
            return u"{}. {}".format(text, u". ".join(warnings)), COLOR_WARN, label
        return text, COLOR_OK, label

    # -- actions ------------------------------------------------------------

    def on_mode(self, sender, args):
        if not self.busy:
            self.refresh()

    def chosen(self):
        """Highlighted rows, in grid order."""
        marked = set(item.row.key for item in self.grid.SelectedItems)
        rows = [row for row in self.rows if row.key in marked]
        if not rows:
            self.message_tb.Text = u"Highlight one or more rows first (Shift or Ctrl + click)."
        return rows

    def report(self, left_out, reason):
        if left_out:
            self.message_tb.Text = u"{} row(s) not changed: {}".format(left_out, reason)
        self.refresh()

    def send_to_panel(self, rows):
        key = self.panel_labels.get(u"{}".format(self.panel_cb.SelectedItem or u""))
        if key is None:
            self.message_tb.Text = u"Pick a panel in the list first."
            return
        failed = [row for row in rows if not plan.set_panel(row, key)]
        self.report(len(failed), u"the panel does not suit their voltage / poles, or is fed by them.")

    def on_set(self):
        rows = self.chosen()
        if rows:
            self.send_to_panel(rows)

    def on_all(self):
        self.send_to_panel(self.rows)

    def on_closest(self):
        rows = self.chosen()
        failed = [row for row in rows
                  if row.closest is None or not plan.set_panel(row, row.closest.panel.key)]
        if rows:
            self.report(len(failed), u"no suitable panel.")

    def manual(self):
        self.busy = True
        try:
            self.mode_cb.SelectedItem = plan.MODE_MANUAL
        finally:
            self.busy = False

    def on_group(self):
        rows = self.chosen()
        if rows:
            self.manual()
            self.report(len(plan.group_rows(rows, self.rows)),
                        u"give them a panel first (boards always keep their own circuit).")

    def on_split(self):
        rows = self.chosen()
        if rows:
            self.manual()
            self.report(len(plan.split_rows(rows)), u"give them a panel first.")

    def on_remove(self):
        rows = self.chosen()
        if rows:
            self.report(sum(1 for row in rows if not plan.set_action(row, plan.REMOVE)),
                        u"they are not on a circuit.")

    def on_disconnect(self):
        rows = self.chosen()
        if rows:
            self.report(sum(1 for row in rows if not plan.set_action(row, plan.DISCONNECT)),
                        u"their circuit has no panel.")

    def on_reset(self):
        for row in self.chosen():
            plan.start(row)
        self.refresh()

    def on_hidden(self):
        chosen = hide_panels.ask(self.panels, self.hidden, self)
        if chosen is None:
            return
        self.apply_hidden(chosen)
        if self.save_hidden is not None:
            self.message_tb.Text = self.save_hidden(chosen) or u""

    def apply_hidden(self, chosen):
        self.hidden = set(chosen)
        self.find_hidden_ids()
        plan.rehide(self.rows, self.panels, self.hidden)
        self.busy = True
        try:
            self.fill_panels()
            for item in self.items:
                item.load_choices()
        finally:
            self.busy = False
        self.refresh()

    def on_apply(self):
        others = [(op, self.plan.outside(op)) for op in self.plan.ops
                  if op.kind == plan.OP_DISCONNECT and self.plan.outside(op)]
        if others:
            lines = [u"{} / {}: {} other element(s)".format(
                op.rows[0].panel_name, op.rows[0].circuit_name, count) for op, count in others]
            if not forms.alert(u"Disconnecting these circuits also affects elements you did not "
                               u"mark:\n\n{}\n\nContinue?".format(u"\n".join(lines[:15])),
                               title="Power to Panel", yes=True, no=True):
                return
        self.approved = self.plan
        self.Close()
