# -*- coding: utf-8 -*-
__title__ = "Find & Replace in Views"
__doc__ = """Version = 2.0
Date    = 03.06.2026
________________________________________________________________

Description:

Find & Replace parameter values across elements visible in any
selected view(s) — Sections, Elevations, Floor Plans, Schedules,
3D Views, etc.

________________________________________________________________
How-To:

1. In the Project Browser, select one or more views.
   (Hold Ctrl to multi-select Sections, Plans, Elevations, etc.)
2. Click this button — the dialog opens immediately.
3. Choose a Parameter Name from the dropdown (populated from the
   selected views) or leave it as "All Parameters".
4. Type the text to Find and the Replacement text.
5. Click Preview to review matches, then Replace All to apply.

________________________________________________________________
Author: Mina Nabil Nakhla"""

# ╦╔╦╗╔═╗╔═╗╦═╗╔╦╗╔═╗
# ║║║║╠═╝║ ║╠╦╝ ║ ╚═╗
# ╩╩ ╩╩  ╚═╝╩╚═ ╩ ╚═╝
#==================================================
from Autodesk.Revit.DB import (
    FilteredElementCollector, Transaction, SubTransaction, ElementId,
    StorageType, View, BuiltInParameter, ViewSheet
)
import sys
import clr
from pyrevit import forms, revit

# ── WPF Assemblies ──
clr.AddReference("PresentationFramework")
clr.AddReference("PresentationCore")
clr.AddReference("WindowsBase")

import System
import System.Windows as SW
import System.Windows.Controls as SWC
import System.Windows.Media as SWM
from System.Windows import (
    Window, Thickness, HorizontalAlignment, VerticalAlignment,
    FontWeights, TextWrapping
)
from System.Windows.Controls import (
    TextBox, ComboBox, ComboBoxItem, CheckBox, Button,
    StackPanel, Separator, ScrollViewer, TextBlock
)

# ╦  ╦╔═╗╦═╗╦╔═╗╔╗ ╦  ╔═╗╔═╗
# ╚╗╔╝╠═╣╠╦╝║╠═╣╠╩╗║  ║╣ ╚═╗
#  ╚╝ ╩ ╩╩╚═╩╩ ╩╚═╝╩═╝╚═╝╚═╝
#==================================================
app   = __revit__.Application
uidoc = __revit__.ActiveUIDocument
doc   = __revit__.ActiveUIDocument.Document

# ══════════════════════════════════════════════════
#  GUARDS
# ══════════════════════════════════════════════════
if doc.IsFamilyDocument:
    forms.alert(
        "This tool must be run from a project document, not a family.",
        title="Find & Replace in Views", warn_icon=True
    )
    sys.exit()

# ══════════════════════════════════════════════════
#  READ SELECTED VIEWS FROM PROJECT BROWSER
# ══════════════════════════════════════════════════
raw_ids = list(uidoc.Selection.GetElementIds())

selected_views = []
for eid in raw_ids:
    el = doc.GetElement(eid)
    if el is not None and isinstance(el, View) and not el.IsTemplate:
        selected_views.append(el)

if not selected_views:
    forms.alert(
        "No views are selected in the Project Browser.\n\n"
        "How to select views:\n"
        "  1. Open the Project Browser panel.\n"
        "  2. Click any view (Section, Elevation, Plan, Schedule, etc.).\n"
        "  3. Hold Ctrl and click to add more views.\n"
        "  4. Then click this button again.",
        title="Find & Replace in Views",
        warn_icon=True
    )
    sys.exit()

selected_views = sorted(selected_views, key=lambda v: v.Name)

# ══════════════════════════════════════════════════
#  SAVE DOCUMENT BEFORE RUNNING
# ══════════════════════════════════════════════════
if doc.PathName:
    try:
        doc.Save()
        forms.toast("Project saved automatically.", title="Excel Manipulation", appid="pyNakhla")
    except Exception:
        pass

# ══════════════════════════════════════════════════
#  HELPER FUNCTIONS
# ══════════════════════════════════════════════════
def get_id_value(eid):
    """Get integer value of ElementId, supporting Revit 2024+ (Value) and older versions (IntegerValue)."""
    if eid is None:
        return None
    if hasattr(eid, "Id"):
        eid = eid.Id
    if hasattr(eid, "Value"):
        return eid.Value
    if hasattr(eid, "IntegerValue"):
        return eid.IntegerValue
    try:
        return int(eid)
    except Exception:
        return str(eid)

def collect_view_elements(view):
    """All model elements visible in this view (only if view is a Sheet) + the view itself."""
    elements = []
    if view is not None:
        elements.append(view)
    if isinstance(view, ViewSheet):
        try:
            visible = [el for el in FilteredElementCollector(doc, view.Id)
                                    .WhereElementIsNotElementType()
                                    .ToElements()
                       if el.Id != ElementId.InvalidElementId
                       and not isinstance(el, View)]
            elements.extend(visible)
        except Exception:
            pass
    return elements

def sample_view_elements(view, limit=60):
    """Fast sampling of view elements (only if view is a Sheet)."""
    elements = []
    if not isinstance(view, ViewSheet):
        return elements
    try:
        collector = FilteredElementCollector(doc, view.Id).WhereElementIsNotElementType()
        count = 0
        for el in collector:
            if el is None:
                continue
            if el.Id == ElementId.InvalidElementId:
                continue
            if isinstance(el, View):
                continue
            elements.append(el)
            count += 1
            if count >= limit:
                break
    except Exception:
        pass
    return elements

def collect_param_names(views, max_per_view=60):
    """Sample elements from all views and collect unique writable parameter names."""
    names = set()
    for view in views:
        # Include view's own parameters first
        for p in view.Parameters:
            if p.Definition is not None and not p.IsReadOnly:
                names.add(p.Definition.Name)
        
        # Fast sample elements
        els = sample_view_elements(view, max_per_view)
        for el in els:
            for p in el.Parameters:
                if p.Definition is not None and not p.IsReadOnly:
                    names.add(p.Definition.Name)
            type_id = el.GetTypeId()
            if type_id != ElementId.InvalidElementId:
                et = doc.GetElement(type_id)
                if et:
                    for p in et.Parameters:
                        if p.Definition is not None and not p.IsReadOnly:
                            names.add(p.Definition.Name)
    return sorted(names)

def get_params_by_name(doc, element, param_name):
    """Return all instance+type parameters matching param_name (list)."""
    found = []
    name_lower = param_name.lower()
    for p in element.Parameters:
        if p.Definition is not None and p.Definition.Name.lower() == name_lower:
            found.append(p)
    type_id = element.GetTypeId()
    if type_id != ElementId.InvalidElementId:
        et = doc.GetElement(type_id)
        if et:
            for p in et.Parameters:
                if p.Definition is not None and p.Definition.Name.lower() == name_lower:
                    found.append(p)
    return found

def get_all_writable_params(doc, element):
    """Return all writable parameters from instance + type."""
    found = []
    for p in element.Parameters:
        if not p.IsReadOnly:
            found.append(p)
    type_id = element.GetTypeId()
    if type_id != ElementId.InvalidElementId:
        et = doc.GetElement(type_id)
        if et:
            for p in et.Parameters:
                if not p.IsReadOnly:
                    found.append(p)
    return found

def get_parameter_value_string(param):
    if param is None:
        return ""
    try:
        if param.StorageType == StorageType.String:
            return param.AsString() or ""
        elif param.StorageType == StorageType.ElementId:
            val_id = param.AsElementId()
            if val_id is None or val_id == ElementId.InvalidElementId:
                return ""
            try:
                val_elem = doc.GetElement(val_id)
                if val_elem is not None:
                    try:
                        name_val = getattr(val_elem, "Name", None)
                        if name_val:
                            return str(name_val)
                    except Exception:
                        pass
            except Exception:
                pass
            id_num = get_id_value(val_id)
            return str(id_num) if id_num is not None else ""
        else:
            try:
                val_str = param.AsValueString()
                if val_str is not None:
                    return str(val_str)
            except Exception:
                pass
            if param.StorageType == StorageType.Double:
                return str(param.AsDouble())
            elif param.StorageType == StorageType.Integer:
                return str(param.AsInteger())
    except Exception:
        pass
    return ""

def set_parameter_value(param, new_value_str):
    try:
        if param is None or param.IsReadOnly:
            return False, "Read-only."
        new_value_str = str(new_value_str).strip()
        if not new_value_str:
            if param.StorageType == StorageType.String:
                ok = param.Set("")
                return (True, None) if ok else (False, "Failed to set empty string.")
            return False, "Cannot set numeric/ID param to empty."
        if param.StorageType == StorageType.String:
            ok = param.Set(new_value_str)
            return (True, None) if ok else (False, "Revit rejected string value.")
        
        # Try SetValueString first within a SubTransaction to protect the main transaction
        try:
            p_doc = param.Element.Document if (hasattr(param, "Element") and param.Element) else doc
            sub_t = SubTransaction(p_doc)
            sub_t.Start()
            if param.SetValueString(new_value_str):
                sub_t.Commit()
                return True, None
            else:
                sub_t.RollBack()
        except Exception:
            try:
                sub_t.RollBack()
            except Exception:
                pass

        if param.StorageType == StorageType.Double:
            ok = param.Set(float(new_value_str))
            return (True, None) if ok else (False, "Failed to set double value.")
        elif param.StorageType == StorageType.Integer:
            lv = new_value_str.lower()
            val = (1 if lv in ["yes","true","1"]
                   else 0 if lv in ["no","false","0"]
                   else int(float(new_value_str)))
            ok = param.Set(val)
            return (True, None) if ok else (False, "Failed to set integer value.")
        elif param.StorageType == StorageType.ElementId:
            eid_num = int(float(new_value_str))
            try:
                ok = param.Set(ElementId(eid_num))
            except Exception:
                import System
                ok = param.Set(ElementId(System.Int64(eid_num)))
            return (True, None) if ok else (False, "Failed to set ElementId value.")
        return False, "Unsupported storage type."
    except Exception as e:
        return False, str(e)

# ══════════════════════════════════════════════════
#  COLLECT PARAMETER NAMES FOR DROPDOWN
# ══════════════════════════════════════════════════
print("Sampling parameter names from {} view(s)...".format(len(selected_views)))
param_names = collect_param_names(selected_views)

# ══════════════════════════════════════════════════
#  WPF DIALOG
# ══════════════════════════════════════════════════
class FindReplaceViewsDialog(Window):

    def __init__(self, views, param_names):
        self.views       = views
        self.param_names = param_names

        self.result_success  = 0
        self.result_fail     = 0
        self.result_skip     = 0
        self.result_elements = 0
        self.was_applied     = False
        self._updating_checkboxes = False

        self._build_ui()

    # ── colour helper ──
    def _brush(self, hex_color):
        return SWM.SolidColorBrush(SWM.Color.FromRgb(
            int(hex_color[1:3], 16),
            int(hex_color[3:5], 16),
            int(hex_color[5:7], 16)
        ))

    def _field_label(self, text):
        lbl = TextBlock()
        lbl.Text       = text
        lbl.FontSize   = 12
        lbl.FontWeight = FontWeights.Bold
        lbl.Foreground = self._brush("#A6ADC8")
        lbl.Margin     = Thickness(0, 0, 0, 4)
        return lbl

    def _input_box(self):
        tb = TextBox()
        tb.Height      = 32
        tb.FontSize    = 13
        tb.Margin      = Thickness(0, 0, 0, 10)
        tb.Background  = self._brush("#313244")
        tb.Foreground  = self._brush("#CDD6F4")
        tb.BorderBrush = self._brush("#585B70")
        tb.Padding     = Thickness(8, 4, 8, 4)
        return tb

    def _checkbox(self, text, enabled=True):
        chk = CheckBox()
        chk.Content    = u"  " + text
        chk.FontSize   = 12
        chk.Foreground = self._brush("#CDD6F4" if enabled else "#585B70")
        chk.IsEnabled  = enabled
        chk.Margin     = Thickness(0, 0, 20, 0)
        return chk

    def _action_btn(self, label, bg_hex, fg_hex, handler):
        btn = Button()
        btn.Content         = label
        btn.MinWidth        = 130
        btn.Height          = 36
        btn.FontSize        = 13
        btn.FontWeight      = FontWeights.Bold
        btn.Background      = self._brush(bg_hex)
        btn.Foreground      = self._brush(fg_hex)
        btn.BorderThickness = Thickness(0)
        btn.Margin          = Thickness(10, 0, 0, 0)
        btn.Padding         = Thickness(14, 0, 14, 0)
        btn.Click          += handler
        return btn

    def _build_ui(self):
        self.Title      = u"Find & Replace in Views"
        self.Width      = 640
        self.Height     = 660
        self.ResizeMode = SW.ResizeMode.NoResize
        self.WindowStartupLocation = SW.WindowStartupLocation.CenterScreen
        self.Background = self._brush("#1E1E2E")

        root = StackPanel()
        root.Margin = Thickness(20, 18, 20, 16)

        # ── Header ──
        hdr = TextBlock()
        hdr.Text       = u"\U0001F50D  Find & Replace in Views"
        hdr.FontSize   = 20
        hdr.FontWeight = FontWeights.Bold
        hdr.Foreground = self._brush("#CDD6F4")
        hdr.Margin     = Thickness(0, 0, 0, 4)
        root.Children.Add(hdr)

        # ── Targeted views badge ──
        view_names = u", ".join(v.Name for v in self.views)
        view_lbl = TextBlock()
        view_lbl.Text = u"\U0001F4CC  {} view(s): {}".format(
            len(self.views),
            view_names if len(view_names) <= 70 else view_names[:67] + u"..."
        )
        view_lbl.FontSize    = 11
        view_lbl.Foreground  = self._brush("#89B4FA")
        view_lbl.TextWrapping = SW.TextWrapping.Wrap
        view_lbl.Margin      = Thickness(0, 0, 0, 12)
        root.Children.Add(view_lbl)

        # ── Find ──
        root.Children.Add(self._field_label(u"Find"))
        self.txt_find = self._input_box()
        root.Children.Add(self.txt_find)

        # ── Replace ──
        root.Children.Add(self._field_label(u"Replace with"))
        self.txt_replace = self._input_box()
        root.Children.Add(self.txt_replace)

        # ── Parameter Search & Checkboxes ──
        root.Children.Add(self._field_label(u"Search in parameter(s)"))
        
        self.txt_param_search = TextBox()
        self.txt_param_search.Height = 26
        self.txt_param_search.FontSize = 12
        self.txt_param_search.Margin = Thickness(0, 0, 0, 4)
        self.txt_param_search.Background = self._brush("#313244")
        self.txt_param_search.Foreground = self._brush("#CDD6F4")
        self.txt_param_search.BorderBrush = self._brush("#585B70")
        self.txt_param_search.Padding = Thickness(6, 2, 6, 2)
        self.txt_param_search.TextChanged += self._on_param_search_changed
        root.Children.Add(self.txt_param_search)
        
        self.chk_all_params = CheckBox()
        self.chk_all_params.Content = u"  Select All / None"
        self.chk_all_params.FontSize = 11
        self.chk_all_params.Foreground = self._brush("#A6ADC8")
        self.chk_all_params.Margin = Thickness(4, 2, 0, 4)
        self.chk_all_params.IsChecked = True
        self.chk_all_params.Checked += self._on_select_all_params_toggled
        self.chk_all_params.Unchecked += self._on_select_all_params_toggled
        root.Children.Add(self.chk_all_params)
        
        sv_params = ScrollViewer()
        sv_params.Height = 90
        sv_params.VerticalScrollBarVisibility = SWC.ScrollBarVisibility.Auto
        sv_params.Background = self._brush("#181825")
        sv_params.Margin = Thickness(0, 0, 0, 10)
        
        self.param_checkboxes_panel = StackPanel()
        self.param_checkboxes_panel.Margin = Thickness(6, 4, 6, 4)
        
        self.param_checkbox_map = {}
        for name in self.param_names:
            chk = CheckBox()
            chk.Content = u"  " + name
            chk.FontSize = 12
            chk.Foreground = self._brush("#CDD6F4")
            chk.Margin = Thickness(0, 2, 0, 2)
            chk.IsChecked = True
            chk.Checked += self._on_param_checked_changed
            chk.Unchecked += self._on_param_checked_changed
            self.param_checkboxes_panel.Children.Add(chk)
            self.param_checkbox_map[name] = chk
            
        sv_params.Content = self.param_checkboxes_panel
        root.Children.Add(sv_params)

        # ── Options row ──
        opt_row = StackPanel()
        opt_row.Orientation = SWC.Orientation.Horizontal
        opt_row.Margin      = Thickness(0, 0, 0, 16)

        self.chk_case  = self._checkbox(u"Aa  Case sensitive")
        self.chk_whole = self._checkbox(u"\u25A1  Whole value")
        opt_row.Children.Add(self.chk_case)
        opt_row.Children.Add(self.chk_whole)
        root.Children.Add(opt_row)

        # ── Divider ──
        sep = Separator()
        sep.Margin     = Thickness(0, 0, 0, 12)
        sep.Background = self._brush("#313244")
        root.Children.Add(sep)

        # ── Output label ──
        out_lbl = TextBlock()
        out_lbl.Text       = u"Output"
        out_lbl.FontSize   = 11
        out_lbl.FontWeight = FontWeights.Bold
        out_lbl.Foreground = self._brush("#6C7086")
        out_lbl.Margin     = Thickness(0, 0, 0, 4)
        root.Children.Add(out_lbl)

        # ── Log area ──
        sv = ScrollViewer()
        sv.Height = 110
        sv.VerticalScrollBarVisibility = SWC.ScrollBarVisibility.Auto
        sv.Background = self._brush("#181825")
        sv.Margin     = Thickness(0, 0, 0, 16)

        self.log_box = TextBlock()
        self.log_box.FontFamily   = SWM.FontFamily("Consolas")
        self.log_box.FontSize     = 11
        self.log_box.Foreground   = self._brush("#A6ADC8")
        self.log_box.TextWrapping = SW.TextWrapping.Wrap
        self.log_box.Padding      = Thickness(8, 6, 8, 6)
        self.log_box.Text         = u"Ready. {} writable parameter type(s) sampled.".format(
            len(self.param_names)
        )
        sv.Content = self.log_box
        root.Children.Add(sv)

        # ── Buttons ──
        btn_row = StackPanel()
        btn_row.Orientation         = SWC.Orientation.Horizontal
        btn_row.HorizontalAlignment = HorizontalAlignment.Right

        self.btn_preview = self._action_btn(
            u"\U0001F50E  Preview",  "#89B4FA", "#1E1E2E", self._on_preview
        )
        self.btn_replace = self._action_btn(
            u"\u2705  Replace All", "#A6E3A1", "#1E1E2E", self._on_replace_all
        )
        self.btn_close = self._action_btn(
            u"\u274C  Close",       "#45475A", "#CDD6F4", self._on_close
        )

        btn_row.Children.Add(self.btn_preview)
        btn_row.Children.Add(self.btn_replace)
        btn_row.Children.Add(self.btn_close)
        root.Children.Add(btn_row)

        self.Content = root

    # ── match / replace helpers ──
    def _is_match(self, cur, find):
        cs    = self.chk_case.IsChecked  == True
        whole = self.chk_whole.IsChecked == True
        c, f  = (cur, find) if cs else (cur.lower(), find.lower())
        return c == f if whole else f in c

    def _do_replace(self, cur, find, rep):
        if self.chk_whole.IsChecked == True:
            return rep
        if self.chk_case.IsChecked == True:
            return cur.replace(find, rep)
        import re
        return re.sub(re.escape(find), rep, cur, flags=re.IGNORECASE)

    def _on_param_search_changed(self, sender, args):
        search_text = self.txt_param_search.Text.strip().lower()
        for name, chk in self.param_checkbox_map.items():
            if not search_text or search_text in name.lower():
                chk.Visibility = SW.Visibility.Visible
            else:
                chk.Visibility = SW.Visibility.Collapsed

    def _on_select_all_params_toggled(self, sender, args):
        if self._updating_checkboxes:
            return
        self._updating_checkboxes = True
        is_checked = self.chk_all_params.IsChecked == True
        for name, chk in self.param_checkbox_map.items():
            chk.IsChecked = is_checked
        self._updating_checkboxes = False

    def _on_param_checked_changed(self, sender, args):
        if self._updating_checkboxes:
            return
        self._updating_checkboxes = True
        total = len(self.param_checkbox_map)
        checked_count = sum(1 for chk in self.param_checkbox_map.values() if chk.IsChecked == True)
        if checked_count == total:
            self.chk_all_params.IsChecked = True
        elif checked_count == 0:
            self.chk_all_params.IsChecked = False
        else:
            self.chk_all_params.IsChecked = None
        self._updating_checkboxes = False

    def _get_target_param_names(self):
        """Returns a set of selected parameter names."""
        return set(name for name, chk in self.param_checkbox_map.items() if chk.IsChecked == True)

    def _collect_params_for_element(self, el, param_names):
        """Get matching params for one element that belong to the set of param_names."""
        found = []
        if el is None:
            return found
        try:
            if len(param_names) < 20:
                for name in param_names:
                    p = el.LookupParameter(name)
                    if p is not None:
                        found.append(p)
                type_id = el.GetTypeId()
                if get_id_value(type_id) not in (None, -1, get_id_value(ElementId.InvalidElementId)):
                    et = doc.GetElement(type_id)
                    if et:
                        for name in param_names:
                            p = et.LookupParameter(name)
                            if p is not None:
                                found.append(p)
            else:
                for p in el.Parameters:
                    if p.Definition is not None and p.Definition.Name in param_names:
                        found.append(p)
                type_id = el.GetTypeId()
                if get_id_value(type_id) not in (None, -1, get_id_value(ElementId.InvalidElementId)):
                    et = doc.GetElement(type_id)
                    if et:
                        for p in et.Parameters:
                            if p.Definition is not None and p.Definition.Name in param_names:
                                found.append(p)
        except Exception:
            pass
        return found

    def _log(self, text, color="#A6ADC8"):
        self.log_box.Text       = text
        self.log_box.Foreground = self._brush(color)

    # ── button handlers ──
    def _on_preview(self, sender, args):
        find = self.txt_find.Text
        if not find:
            self._log(u"\u26A0  Enter text to find.", "#FAB387")
            return

        param_names = self._get_target_param_names()
        if not param_names:
            self._log(u"\u26A0  Select at least one parameter to search.", "#FAB387")
            return

        rep        = self.txt_replace.Text
        seen       = set()   # (el_id, param_definition_name)
        lines      = []

        for view in self.views:
            elements = collect_view_elements(view)
            for el in elements:
                if el is None:
                    continue
                el_id_val = get_id_value(el.Id)
                params = self._collect_params_for_element(el, param_names)
                for p in params:
                    if p is None or p.Definition is None:
                        continue
                    p_name = p.Definition.Name
                    key = (el_id_val, p_name)
                    if key in seen:
                        continue
                    seen.add(key)
                    cur = get_parameter_value_string(p)
                    if not cur or not self._is_match(cur, find):
                        continue
                    new = self._do_replace(cur, find, rep)
                    lines.append(
                        u"  [{:16s}] El {:>8}  {:20s}  '{}' \u2192 '{}'".format(
                            view.Name[:16],
                            el_id_val,
                            p_name[:20],
                            cur[:22], new[:22]
                        )
                    )
                    if len(lines) >= 25:
                        break
                if len(lines) >= 25:
                    break
            if len(lines) >= 25:
                break

        if not lines:
            self._log(u"\u2205  No matches found for '{}'.".format(find), "#FAB387")
        else:
            tail = u"\n  \u2026 (showing first 25)" if len(lines) >= 25 else u""
            self._log(
                u"\U0001F50D  {} match(es):\n\n".format(len(lines)) +
                u"\n".join(lines) + tail,
                "#89DCEB"
            )

    def _on_replace_all(self, sender, args):
        find = self.txt_find.Text
        rep  = self.txt_replace.Text
        if not find:
            self._log(u"\u26A0  Enter text to find.", "#FAB387")
            return

        param_names = self._get_target_param_names()
        if not param_names:
            self._log(u"\u26A0  Select at least one parameter to search.", "#FAB387")
            return

        seen       = set()
        s_ok = 0; s_fail = 0; s_skip = 0; n_el = set()
        lines = []

        try:
            with revit.Transaction(u"Find & Replace in Views", doc=doc):
                for view in self.views:
                    elements = collect_view_elements(view)
                    for el in elements:
                        if el is None:
                            continue
                        el_id_val = get_id_value(el.Id)
                        try:
                            params = self._collect_params_for_element(el, param_names)
                            for p in params:
                                try:
                                    if p is None or p.Definition is None:
                                        continue
                                    p_name = p.Definition.Name
                                    key = (el_id_val, p_name)
                                    if key in seen:
                                        continue
                                    seen.add(key)
                                    if p.IsReadOnly:
                                        continue
                                    cur = get_parameter_value_string(p)
                                    if not cur or not self._is_match(cur, find):
                                        s_skip += 1
                                        continue
                                    new = self._do_replace(cur, find, rep)
                                    if new == cur:
                                        s_skip += 1
                                        continue
                                    ok, err = set_parameter_value(p, new)
                                    if ok:
                                        s_ok += 1
                                        n_el.add(el_id_val)
                                        if len(lines) < 35:
                                            lines.append(
                                                u"  \u2713 [{:14s}] El {}  {:18s}  '{}' \u2192 '{}'".format(
                                                    view.Name[:14],
                                                    el_id_val,
                                                    p_name[:18],
                                                    cur[:16], new[:16]
                                                )
                                            )
                                    else:
                                        s_fail += 1
                                        if len(lines) < 35:
                                            lines.append(
                                                u"  \u2717 [{:14s}] El {}  {:18s}  ERR: {}".format(
                                                    view.Name[:14],
                                                    el_id_val,
                                                    p_name[:18],
                                                    (err or "")[:28]
                                                )
                                            )
                                except Exception:
                                    s_fail += 1
                        except Exception:
                            pass

            if s_ok > 0:
                try:
                    doc.Regenerate()
                    uidoc.RefreshActiveView()
                except Exception:
                    pass

            self.was_applied     = (s_ok > 0)
            self.result_success  = s_ok
            self.result_fail     = s_fail
            self.result_skip     = s_skip
            self.result_elements = len(n_el)

            self._log(
                u"\u2705  Done!\n"
                u"   Views targeted     : {}\n"
                u"   Unique elements    : {}\n"
                u"   Parameters set     : {}\n"
                u"   Unchanged/skipped  : {}\n"
                u"   Failed             : {}\n\n".format(
                    len(self.views), len(n_el), s_ok, s_skip, s_fail
                ) + u"\n".join(lines),
                "#A6E3A1"
            )

        except Exception as ex:
            self._log(u"\u274C  Transaction failed:\n{}".format(str(ex)), "#F38BA8")

    def _on_close(self, sender, args):
        self.Close()


# ══════════════════════════════════════════════════
#  LAUNCH
# ══════════════════════════════════════════════════
dlg = FindReplaceViewsDialog(selected_views, param_names)
dlg.ShowDialog()

if dlg.was_applied:
    forms.alert(
        u"Find & Replace in Views completed.\n\n"
        u"Views targeted    : {}\n"
        u"Unique elements   : {}\n"
        u"Parameters set    : {}\n"
        u"Unchanged/skipped : {}\n"
        u"Failed            : {}".format(
            len(selected_views),
            dlg.result_elements,
            dlg.result_success,
            dlg.result_skip,
            dlg.result_fail
        ),
        title=u"Find & Replace in Views \u2014 Done"
    )
