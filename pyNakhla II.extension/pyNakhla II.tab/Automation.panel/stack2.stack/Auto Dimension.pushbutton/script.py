# -*- coding: utf-8 -*-
"""Dimension selected electrical / mechanical families automatically.

pyRevit / IronPython 2.7 & CPython 3, Revit 2023-2027.
"""

__title__ = "Auto\nDimension"
__author__ = "Mina Nabil Nakhla"
__doc__ = """Dimension the selected electrical and mechanical families.

Plans: each family to the nearest wall face (host or linked) left/right and
up/down, and a chain through families that sit on one line, closed by the walls
at both ends. A family closer to a wall than the minimum gap (e.g. a socket on
its wall) gets no dimension in that direction.

Sections / elevations: chains and wall dimensions along the view, and each
family's height above its level.

You choose which named reference in the family the dimensions use (e.g.
Center (Left/Right) or any named reference plane). Families without it use
their center references.

Select the families first. Shift+Click for settings. One Undo reverts all.
"""

from Autodesk.Revit.DB import Transaction
from pyrevit import forms

import dim_core as core


TITLE = core.TITLE

PICKER_XAML = """
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="Auto Dimension - Family references"
        Width="430" SizeToContent="Height" ResizeMode="NoResize"
        WindowStartupLocation="CenterScreen" ShowInTaskbar="False">
    <StackPanel Margin="14">
        <TextBlock x:Name="info_tb" TextWrapping="Wrap" Margin="0,0,0,8"/>
        <TextBlock x:Name="h_label" Margin="0,2"/>
        <ComboBox x:Name="h_cb" Margin="0,2,0,8"/>
        <TextBlock x:Name="v_label" Margin="0,2"/>
        <ComboBox x:Name="v_cb" Margin="0,2,0,8"/>
        <TextBlock TextWrapping="Wrap" FontSize="11" Foreground="#666"
                   Text="[n/m] = how many of the selected families have that reference. Families without it, or where it doesn't face that direction, use their center reference."/>
        <CheckBox x:Name="ask_cb" Margin="0,8,0,0" Content="Ask every time (otherwise change it with Shift+Click)"/>
        <StackPanel Orientation="Horizontal" HorizontalAlignment="Right" Margin="0,12,0,0">
            <Button x:Name="cancel_btn" Content="Cancel" Width="84" Margin="0,0,8,0" IsCancel="True"/>
            <Button x:Name="ok_btn" Content="Dimension" Width="84" IsDefault="True"/>
        </StackPanel>
    </StackPanel>
</Window>
"""


class ReferencePicker(forms.WPFWindow):
    def __init__(self, counts, total, labels, current, ask):
        forms.WPFWindow.__init__(self, PICKER_XAML, literal_string=True)
        self.result = None
        self.names = sorted(counts.keys(), key=lambda n: (-counts[n], n.lower()))
        items = [u"{}   [{}/{}]".format(name, counts[name], total) for name in self.names]
        self.info_tb.Text = u"{} families selected. Pick the reference each direction is measured from.".format(total)
        self.h_label.Text = labels["h"]
        self.v_label.Text = labels["v"]
        for combo, key in ((self.h_cb, "h"), (self.v_cb, "v")):
            for item in items:
                combo.Items.Add(item)
            name = current.get(key)
            combo.SelectedIndex = self.names.index(name) if name in self.names else 0
        self.ask_cb.IsChecked = bool(ask)
        self.ok_btn.Click += self.on_ok
        self.cancel_btn.Click += self.on_cancel

    def on_ok(self, sender, args):
        self.result = {
            "h": self.names[max(0, self.h_cb.SelectedIndex)],
            "v": self.names[max(0, self.v_cb.SelectedIndex)],
            "ask": bool(self.ask_cb.IsChecked),
        }
        self.Close()

    def on_cancel(self, sender, args):
        self.Close()


def choose_references(instances, settings, kind):
    """{axis: name} or None if cancelled. Saves the choice."""
    v_setting = "ref_y" if kind == "plan" else "ref_z"
    current = {"h": settings["ref_x"], "v": settings[v_setting]}
    counts = core.reference_name_counts(instances)
    if not counts:
        return current
    missing = any(name not in counts for name in current.values())
    if not settings["ask_reference"] and not missing:
        return current

    if kind == "plan":
        labels = {"h": "Left / right dimensions measure from:",
                  "v": "Up / down dimensions measure from:"}
    else:
        labels = {"h": "Horizontal dimensions measure from:",
                  "v": "Height dimensions measure from:"}
    picker = ReferencePicker(counts, len(instances), labels, current, settings["ask_reference"])
    picker.ShowDialog()
    if picker.result is None:
        return None
    settings["ref_x"] = picker.result["h"]
    settings[v_setting] = picker.result["v"]
    settings["ask_reference"] = picker.result["ask"]
    try:
        core.save_settings(settings)
    except Exception:
        pass
    return {"h": picker.result["h"], "v": picker.result["v"]}


def main():
    uidoc = __revit__.ActiveUIDocument
    if uidoc is None:
        return
    doc, view = uidoc.Document, uidoc.ActiveView
    if doc.IsReadOnly:
        forms.alert("The document is read-only.", title=TITLE)
        return
    kind = core.view_kind(view)
    if kind is None:
        forms.alert("Open a floor / ceiling plan, section or elevation view.", title=TITLE)
        return

    settings = core.load_settings()
    instances = core.selected_families(doc, uidoc, settings)
    if not instances:
        forms.alert("Select the electrical / mechanical families to dimension first.\n\n"
                    "(Accepted categories are set with Shift+Click.)", title=TITLE)
        return

    names = choose_references(instances, settings, kind)
    if names is None:
        return

    frame = core.Frame(view)
    dim_type = core.find_dimension_type(doc, settings["dim_type"])

    transaction = Transaction(doc, "Auto Dimension MEP")
    transaction.Start()
    try:
        fixtures = core.measure_fixtures(doc, frame, instances, names, kind)
        faces = []
        if settings["to_walls"]:
            faces = core.collect_wall_faces(doc, view, [f.point for f in fixtures],
                                            settings["include_links"])
        jobs, notes = core.plan_jobs(doc, frame, fixtures, faces, settings, kind)
        created, failed = core.create_jobs(doc, frame, jobs, dim_type)
        transaction.Commit()
    except Exception as error:
        if transaction.HasStarted() and not transaction.HasEnded():
            transaction.RollBack()
        forms.alert(u"Could not dimension:\n\n{}".format(error), title=TITLE, warn_icon=True)
        return

    no_refs = [f for f in fixtures if not f.refs]
    lines = [u"Created {} dimension(s) for {} family(ies).".format(created, len(instances))]
    if failed:
        lines.append(u"{} dimension(s) Revit refused (reference not visible in this view?).".format(failed))
    if no_refs:
        lines.append(u"{} family(ies) have no usable reference in this view: {}".format(
            len(no_refs), ", ".join(str(core.id_value(f.instance)) for f in no_refs[:10])))
    lines.extend(notes[:5])
    if created == 0 or failed or no_refs or notes:
        forms.alert("\n".join(lines), title=TITLE)


if __name__ == "__main__":
    main()
