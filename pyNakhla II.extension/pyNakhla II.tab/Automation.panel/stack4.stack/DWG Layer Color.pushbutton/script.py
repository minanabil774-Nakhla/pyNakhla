# -*- coding: utf-8 -*-
"""Set every layer of the chosen DWG / DXF / DGN files to one colour.

pyRevit / IronPython 2.7 and CPython 3.
"""

__title__ = "DWG Layer\nColor"
__author__ = "Mina Nabil Nakhla"
__doc__ = """Give all layers of the selected CAD links/imports one colour.

1. Pre-select CAD instances, or pick them / choose them from a list.
2. Pick a colour.
3. Choose where it applies:
   - Object Styles: changes the layer colours in the model (every view).
   - Active view only: Visibility/Graphics override in the current view
     (or its view template, if one controls V/G).

Shift+Click: reuse the last colour and scope without asking.
"""

import clr
clr.AddReference("System.Windows.Forms")
clr.AddReference("System.Drawing")

from System.Windows.Forms import ColorDialog, DialogResult
from System.Drawing import Color as WinColor

from Autodesk.Revit.DB import (
    Color, ElementId, FilteredElementCollector, ImportInstance,
    OverrideGraphicSettings, Transaction,
)
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.UI.Selection import ISelectionFilter, ObjectType
from pyrevit import EXEC_PARAMS, forms, script


TITLE = "DWG Layer Color"
SCOPE_STYLES = "Object Styles (all views)"
SCOPE_VIEW = "Active view only (V/G override)"
PICK = "Pick in view"
LIST = "Choose from list"

doc = __revit__.ActiveUIDocument.Document
uidoc = __revit__.ActiveUIDocument
config = script.get_config()


# ----------------------------------------------------------------- helpers
def id_value(eid):
    if hasattr(eid, "Value"):
        return int(eid.Value)
    return int(eid.IntegerValue)


def cad_name(instance):
    try:
        return instance.Category.Name
    except Exception:
        return "CAD {}".format(id_value(instance.Id))


class CadFilter(ISelectionFilter):
    def AllowElement(self, element):
        return isinstance(element, ImportInstance)

    def AllowReference(self, reference, position):
        return False


def unique_by_category(instances):
    """One entry per CAD file: instances of the same file share layers."""
    result, seen = [], set()
    for inst in instances:
        if inst is None or inst.Category is None:
            continue
        key = id_value(inst.Category.Id)
        if key not in seen:
            seen.add(key)
            result.append(inst)
    return result


def get_cad_instances():
    pre = [doc.GetElement(i) for i in uidoc.Selection.GetElementIds()]
    pre = [e for e in pre if isinstance(e, ImportInstance)]
    if pre:
        return unique_by_category(pre)

    all_cad = unique_by_category(
        FilteredElementCollector(doc).OfClass(ImportInstance).ToElements())
    if not all_cad:
        forms.alert("No DWG / DXF / DGN links or imports in this model.", title=TITLE)
        return []

    how = forms.CommandSwitchWindow.show(
        [PICK, LIST], message="How do you want to choose the CAD files?")
    if how == PICK:
        refs = uidoc.Selection.PickObjects(
            ObjectType.Element, CadFilter(), "Select DWG links/imports, then Finish")
        return unique_by_category([doc.GetElement(r.ElementId) for r in refs])
    if how == LIST:
        by_name = {}
        for inst in all_cad:
            label = cad_name(inst)
            if inst.IsLinked:
                label += "  [link]"
            else:
                label += "  [import]"
            by_name[label] = inst
        chosen = forms.SelectFromList.show(
            sorted(by_name.keys()), title=TITLE, multiselect=True,
            button_name="Use these files")
        return [by_name[c] for c in (chosen or [])]
    return []


def read_last_color():
    try:
        r, g, b = [int(v) for v in config.last_color.split(",")]
        return r, g, b
    except Exception:
        return 0, 0, 0


def ask_color():
    r, g, b = read_last_color()
    dialog = ColorDialog()
    dialog.FullOpen = True
    dialog.AnyColor = True
    dialog.Color = WinColor.FromArgb(r, g, b)
    if dialog.ShowDialog() != DialogResult.OK:
        return None
    c = dialog.Color
    return int(c.R), int(c.G), int(c.B)


def ask_scope():
    last = getattr(config, "last_scope", SCOPE_STYLES)
    options = [SCOPE_STYLES, SCOPE_VIEW]
    if last in options:
        options.remove(last)
        options.insert(0, last)
    return forms.CommandSwitchWindow.show(
        options, message="Where should the colour apply?")


def layer_categories(instance):
    """The CAD file's category plus every layer subcategory."""
    parent = instance.Category
    cats = [parent]
    for sub in parent.SubCategories:
        cats.append(sub)
    return cats


# ------------------------------------------------------------------ actions
def apply_object_styles(instances, rgb):
    color = Color(rgb[0], rgb[1], rgb[2])
    done, failed = 0, []
    for inst in instances:
        for cat in layer_categories(inst):
            try:
                cat.LineColor = color
                done += 1
            except Exception as error:
                failed.append((cad_name(inst), cat.Name, str(error)))
    return done, failed


def target_view(view):
    """V/G overrides go on the view template when it controls V/G."""
    template_id = view.ViewTemplateId
    if template_id is not None and id_value(template_id) != -1:
        return doc.GetElement(template_id)
    return view


def apply_view_override(instances, rgb, view):
    color = Color(rgb[0], rgb[1], rgb[2])
    ogs = OverrideGraphicSettings()
    ogs.SetProjectionLineColor(color)
    ogs.SetCutLineColor(color)
    done, failed = 0, []
    for inst in instances:
        for cat in layer_categories(inst):
            try:
                if not view.IsCategoryOverridable(cat.Id):
                    failed.append((cad_name(inst), cat.Name, "Not overridable in this view."))
                    continue
                view.SetCategoryOverrides(cat.Id, ogs)
                done += 1
            except Exception as error:
                failed.append((cad_name(inst), cat.Name, str(error)))
    return done, failed


# --------------------------------------------------------------------- main
def main():
    if doc.IsReadOnly:
        forms.alert("The document is read-only.", title=TITLE)
        return

    try:
        instances = get_cad_instances()
    except OperationCanceledException:
        return
    if not instances:
        return

    if EXEC_PARAMS.config_mode and getattr(config, "last_color", None):
        rgb = read_last_color()
        scope = getattr(config, "last_scope", SCOPE_STYLES)
    else:
        rgb = ask_color()
        if rgb is None:
            return
        scope = ask_scope()
        if not scope:
            return

    config.last_color = "{},{},{}".format(*rgb)
    config.last_scope = scope
    script.save_config()

    view = None
    if scope == SCOPE_VIEW:
        view = target_view(uidoc.ActiveView)

    t = Transaction(doc, "DWG Layer Color")
    t.Start()
    try:
        if scope == SCOPE_STYLES:
            done, failed = apply_object_styles(instances, rgb)
        else:
            done, failed = apply_view_override(instances, rgb, view)
        if done:
            t.Commit()
        else:
            t.RollBack()
    except Exception as error:
        if t.HasStarted() and not t.HasEnded():
            t.RollBack()
        forms.alert("Could not change the layer colours:\n\n{}".format(error),
                    title=TITLE, warn_icon=True)
        return

    uidoc.RefreshActiveView()

    where = "Object Styles"
    if view is not None:
        where = "view template '{}'".format(view.Name) if view.IsTemplate \
            else "view '{}'".format(view.Name)

    if failed:
        output = script.get_output()
        output.print_table(
            table_data=[list(row) for row in failed],
            columns=["CAD file", "Layer", "Reason"], title=TITLE)

    forms.alert(
        "Set {} layer(s) in {} file(s) to RGB {} in {}.{}".format(
            done, len(instances), "{}-{}-{}".format(*rgb), where,
            "\n{} skipped - see the output window.".format(len(failed)) if failed else ""),
        title=TITLE)


if __name__ == "__main__":
    main()
