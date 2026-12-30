# -*- coding: utf-8 -*-
__title__ = "Find &\nReplace in Schedule"
__doc__ = """Version = 2.0
Date    = 03.06.2026
________________________________________________________________

Description:

Opens an enhanced Find & Replace dialog to batch-edit schedule parameter
values directly in Revit — no Excel required.

________________________________________________________________
How-To:

1. Open a Revit Schedule View.
2. (Optional) Pre-select elements in the schedule.
3. Click this button.
4. Fill in Find / Replace text, choose column scope(s),
   and choose whether to limit to selected elements only.
5. Click Preview to check matches, then Replace All to apply.

________________________________________________________________
Author: Mina Nabil Nakhla"""

# ╦╔╦╗╔═╗╔═╗╦═╗╔╦╗╔═╗
# ║║║║╠═╝║ ║╠╦╝ ║ ╚═╗
# ╩╩ ╩╩  ╚═╝╩╚═ ╩ ╚═╝
#==================================================
from Autodesk.Revit.DB import (
    FilteredElementCollector, Transaction, SubTransaction, ElementId, StorageType, ViewSchedule,
    BuiltInParameter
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
    FontWeights, TextWrapping, CornerRadius
)
from System.Windows.Controls import (
    TextBox, ComboBox, ComboBoxItem, CheckBox, Button,
    StackPanel, Separator, ScrollViewer, TextBlock, Border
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
        title="Find & Replace", warn_icon=True
    )
    sys.exit()

schedule = doc.ActiveView
if not isinstance(schedule, ViewSchedule):
    forms.alert(
        "Please open a Schedule view first.\n"
        "Active view must be a schedule.",
        title="Find & Replace", warn_icon=True
    )
    sys.exit()

# ══════════════════════════════════════════════════
#  HELPER FUNCTIONS
# ══════════════════════════════════════════════════
def get_id_value(eid):
    """Extract integer/int64 ID value across Revit 2023 (IntegerValue) and 2024-2026 (Value)."""
    if eid is None:
        return None
    if hasattr(eid, "Id"):
        eid = eid.Id
    if hasattr(eid, "Value"):
        return int(eid.Value)
    if hasattr(eid, "IntegerValue"):
        return int(eid.IntegerValue)
    try:
        return int(eid)
    except (TypeError, ValueError):
        return None

def _get_param_from_element(element, param_id):
    """Safely retrieve a parameter from an element using its ElementId."""
    if element is None or param_id is None or param_id == ElementId.InvalidElementId:
        return None
    pid_val = get_id_value(param_id)
    if pid_val is None:
        return None

    if pid_val < 0:
        # Built-in parameter — cast to BuiltInParameter enum
        try:
            bip = System.Enum.ToObject(BuiltInParameter, int(pid_val))
            param = element.get_Parameter(bip)
            if param is not None:
                return param
        except Exception:
            pass
    else:
        # Shared / project parameter — iterate the collection
        try:
            for p in element.Parameters:
                if get_id_value(p.Id) == pid_val:
                    return p
        except Exception:
            pass
    return None

def get_element_parameter(doc, element, param_id):
    if element is None or param_id is None or param_id == ElementId.InvalidElementId:
        return None

    # Try instance parameter first
    param = _get_param_from_element(element, param_id)
    if param is not None:
        return param

    # Fall back to type parameter
    try:
        type_id = element.GetTypeId()
        if get_id_value(type_id) not in (None, -1, get_id_value(ElementId.InvalidElementId)):
            elem_type = doc.GetElement(type_id)
            if elem_type:
                param = _get_param_from_element(elem_type, param_id)
                if param is not None:
                    return param
    except Exception:
        pass
    return None

def make_id(value):
    """ElementId from its number (Revit 2026 rejects a plain Python int)."""
    try:
        return ElementId(System.Int64(value))
    except Exception:
        return ElementId(int(value))    # Revit 2023: 32-bit ids only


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
            return False, "Read-only or not found."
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
            sub_t = SubTransaction(param.Element.Document)
            sub_t.Start()
            if param.SetValueString(new_value_str):
                sub_t.Commit()
                return True, None
            else:
                sub_t.RollBack()
        except Exception:
            pass

        if param.StorageType == StorageType.Double:
            ok = param.Set(float(new_value_str))
            return (True, None) if ok else (False, "Failed to set double value.")
        elif param.StorageType == StorageType.Integer:
            lv = new_value_str.lower()
            val = (1 if lv in ["yes","true","1"] else 0 if lv in ["no","false","0"] else int(float(new_value_str)))
            ok = param.Set(val)
            return (True, None) if ok else (False, "Failed to set integer value.")
        elif param.StorageType == StorageType.ElementId:
            eid_num = int(float(new_value_str))
            ok = param.Set(make_id(eid_num))
            return (True, None) if ok else (False, "Failed to set ElementId value.")
        return False, "Unsupported storage type."
    except Exception as e:
        return False, str(e)

def collect_schedule_elements():
    return [el for el in FilteredElementCollector(doc, schedule.Id)
            if el.Id != ElementId.InvalidElementId
            and not isinstance(el, ViewSchedule)]

def collect_visible_fields():
    defn = schedule.Definition
    return [defn.GetField(i) for i in range(defn.GetFieldCount())
            if not defn.GetField(i).IsHidden]

def get_selected_element_ids():
    return set([get_id_value(eid) for eid in uidoc.Selection.GetElementIds()])

# ══════════════════════════════════════════════════
#  FIND & REPLACE DIALOG (ENHANCED UI)
# ══════════════════════════════════════════════════
class FindReplaceDialog(Window):

    def __init__(self, fields, elements, selected_ids):
        self.fields       = fields
        self.elements     = elements
        self.selected_ids = selected_ids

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

    def _card(self, margin_bottom=12):
        border = Border()
        border.Background = self._brush("#25263A")
        border.BorderBrush = self._brush("#363852")
        border.BorderThickness = Thickness(1)
        border.CornerRadius = CornerRadius(8)
        border.Margin = Thickness(0, 0, 0, margin_bottom)
        border.Padding = Thickness(12, 10, 12, 10)
        return border

    def _field_label(self, text, icon=""):
        lbl = TextBlock()
        lbl.Text       = (icon + "  " + text) if icon else text
        lbl.FontSize   = 12
        lbl.FontWeight = FontWeights.SemiBold
        lbl.Foreground = self._brush("#BAC2DE")
        lbl.Margin     = Thickness(0, 0, 0, 4)
        return lbl

    def _input_box(self):
        tb = TextBox()
        tb.Height      = 32
        tb.FontSize    = 13
        tb.Background  = self._brush("#181825")
        tb.Foreground  = self._brush("#CDD6F4")
        tb.BorderBrush = self._brush("#45475A")
        tb.BorderThickness = Thickness(1)
        tb.Padding     = Thickness(8, 4, 8, 4)
        return tb

    def _checkbox(self, text, enabled=True):
        chk = CheckBox()
        chk.Content    = u" " + text
        chk.FontSize   = 12
        chk.Foreground = self._brush("#CDD6F4" if enabled else "#6C7086")
        chk.IsEnabled  = enabled
        chk.Margin     = Thickness(0, 0, 16, 0)
        return chk

    def _action_btn(self, label, bg_hex, fg_hex, handler):
        btn = Button()
        btn.Content         = label
        btn.MinWidth        = 120
        btn.Height          = 36
        btn.FontSize        = 13
        btn.FontWeight      = FontWeights.Bold
        btn.Background      = self._brush(bg_hex)
        btn.Foreground      = self._brush(fg_hex)
        btn.BorderThickness = Thickness(0)
        btn.Margin          = Thickness(8, 0, 0, 0)
        btn.Padding         = Thickness(14, 0, 14, 0)
        btn.Click          += handler
        return btn

    def _build_ui(self):
        self.Title       = u"Find & Replace \u2014 {}".format(schedule.Name)
        self.Width       = 640
        self.Height      = 720
        self.ResizeMode  = SW.ResizeMode.NoResize
        self.WindowStartupLocation = SW.WindowStartupLocation.CenterScreen
        self.Background  = self._brush("#1E1E2E")

        root = StackPanel()
        root.Margin = Thickness(18, 16, 18, 16)

        # ── 1. HEADER SECTION ──
        header_panel = StackPanel()
        header_panel.Margin = Thickness(0, 0, 0, 12)

        hdr = TextBlock()
        hdr.Text       = u"\U0001F50D  Find & Replace in Schedule"
        hdr.FontSize   = 18
        hdr.FontWeight = FontWeights.Bold
        hdr.Foreground = self._brush("#CDD6F4")
        hdr.Margin     = Thickness(0, 0, 0, 3)
        header_panel.Children.Add(hdr)

        sub = TextBlock()
        n_sel = len(self.selected_ids)
        sub.Text = u"\U0001F4C5  Schedule: {}  •  {} element(s){}  •  {} column(s)".format(
            schedule.Name,
            len(self.elements),
            u" ({} selected)".format(n_sel) if n_sel else u"",
            len(self.fields)
        )
        sub.FontSize   = 11
        sub.Foreground = self._brush("#89B4FA")
        header_panel.Children.Add(sub)
        root.Children.Add(header_panel)

        # ── 2. FIND & REPLACE CARD ──
        find_rep_card = self._card(margin_bottom=10)
        find_rep_panel = StackPanel()

        # Find input
        find_rep_panel.Children.Add(self._field_label(u"Find Text", icon=u"\U0001F50E"))
        self.txt_find = self._input_box()
        self.txt_find.Margin = Thickness(0, 0, 0, 10)
        find_rep_panel.Children.Add(self.txt_find)

        # Replace input
        find_rep_panel.Children.Add(self._field_label(u"Replace with", icon=u"\u270F"))
        self.txt_replace = self._input_box()
        find_rep_panel.Children.Add(self.txt_replace)

        find_rep_card.Child = find_rep_panel
        root.Children.Add(find_rep_card)

        # ── 3. COLUMNS SELECTION CARD ──
        cols_card = self._card(margin_bottom=10)
        cols_panel = StackPanel()

        # Card Title Row with Counter
        cols_hdr_row = StackPanel()
        cols_hdr_row.Orientation = SWC.Orientation.Horizontal
        cols_hdr_row.Margin = Thickness(0, 0, 0, 6)

        cols_lbl = TextBlock()
        cols_lbl.Text = u"\U0001F4DA  Target Column(s)"
        cols_lbl.FontSize = 12
        cols_lbl.FontWeight = FontWeights.SemiBold
        cols_lbl.Foreground = self._brush("#BAC2DE")
        cols_hdr_row.Children.Add(cols_lbl)

        self.cols_count_badge = TextBlock()
        self.cols_count_badge.Text = u"  ({} of {} selected)".format(len(self.fields), len(self.fields))
        self.cols_count_badge.FontSize = 11
        self.cols_count_badge.Foreground = self._brush("#A6ADC8")
        cols_hdr_row.Children.Add(self.cols_count_badge)
        cols_panel.Children.Add(cols_hdr_row)

        # Search Bar + Select All Toggle
        cols_top_bar = StackPanel()
        cols_top_bar.Orientation = SWC.Orientation.Horizontal
        cols_top_bar.Margin = Thickness(0, 0, 0, 6)

        self.txt_col_search = TextBox()
        self.txt_col_search.Width = 380
        self.txt_col_search.Height = 26
        self.txt_col_search.FontSize = 11
        self.txt_col_search.Background = self._brush("#181825")
        self.txt_col_search.Foreground = self._brush("#CDD6F4")
        self.txt_col_search.BorderBrush = self._brush("#45475A")
        self.txt_col_search.BorderThickness = Thickness(1)
        self.txt_col_search.Padding = Thickness(6, 2, 6, 2)
        self.txt_col_search.TextChanged += self._on_col_search_changed
        cols_top_bar.Children.Add(self.txt_col_search)

        self.chk_all_cols = CheckBox()
        self.chk_all_cols.Content = u" Select All / None"
        self.chk_all_cols.FontSize = 11
        self.chk_all_cols.Foreground = self._brush("#89B4FA")
        self.chk_all_cols.Margin = Thickness(12, 4, 0, 0)
        self.chk_all_cols.IsChecked = True
        self.chk_all_cols.Checked += self._on_select_all_cols_toggled
        self.chk_all_cols.Unchecked += self._on_select_all_cols_toggled
        cols_top_bar.Children.Add(self.chk_all_cols)
        cols_panel.Children.Add(cols_top_bar)

        # Scrollable Checkboxes
        sv_cols = ScrollViewer()
        sv_cols.Height = 96
        sv_cols.VerticalScrollBarVisibility = SWC.ScrollBarVisibility.Auto
        sv_cols.Background = self._brush("#181825")
        sv_cols.Margin = Thickness(0, 0, 0, 0)

        self.col_checkboxes_panel = StackPanel()
        self.col_checkboxes_panel.Margin = Thickness(6, 4, 6, 4)

        self.field_checkboxes = []
        for f in self.fields:
            chk = CheckBox()
            chk.Content = u"  " + (f.ColumnHeading or "[Unnamed Column]")
            chk.FontSize = 12
            chk.Foreground = self._brush("#CDD6F4")
            chk.Margin = Thickness(0, 2, 0, 2)
            chk.IsChecked = True
            chk.Checked += self._on_col_checked_changed
            chk.Unchecked += self._on_col_checked_changed
            self.col_checkboxes_panel.Children.Add(chk)
            self.field_checkboxes.append((f, chk))

        sv_cols.Content = self.col_checkboxes_panel
        cols_panel.Children.Add(sv_cols)

        cols_card.Child = cols_panel
        root.Children.Add(cols_card)

        # ── 4. SCOPE & OPTIONS ROW ──
        opt_card = self._card(margin_bottom=10)
        opt_row = StackPanel()
        opt_row.Orientation = SWC.Orientation.Horizontal

        self.chk_selected = self._checkbox(
            u"\U0001F4CC Selected elements only"
            + (u" ({})".format(n_sel) if n_sel else u""),
            enabled=n_sel > 0
        )
        self.chk_case  = self._checkbox(u"Aa  Case sensitive",  enabled=True)
        self.chk_whole = self._checkbox(u"\u25A1  Whole value",     enabled=True)

        opt_row.Children.Add(self.chk_selected)
        opt_row.Children.Add(self.chk_case)
        opt_row.Children.Add(self.chk_whole)
        opt_card.Child = opt_row
        root.Children.Add(opt_card)

        # ── 5. LOG / OUTPUT AREA ──
        log_card = self._card(margin_bottom=12)
        log_panel = StackPanel()

        log_lbl = TextBlock()
        log_lbl.Text       = u"\U0001F4CA  Output & Status Log"
        log_lbl.FontSize   = 11
        log_lbl.FontWeight = FontWeights.SemiBold
        log_lbl.Foreground = self._brush("#6C7086")
        log_lbl.Margin     = Thickness(0, 0, 0, 4)
        log_panel.Children.Add(log_lbl)

        sv_log = ScrollViewer()
        sv_log.Height = 90
        sv_log.VerticalScrollBarVisibility = SWC.ScrollBarVisibility.Auto
        sv_log.Background = self._brush("#181825")

        self.log_box = TextBlock()
        self.log_box.FontFamily  = SWM.FontFamily("Consolas")
        self.log_box.FontSize    = 11
        self.log_box.Foreground  = self._brush("#A6ADC8")
        self.log_box.TextWrapping = SW.TextWrapping.Wrap
        self.log_box.Padding     = Thickness(8, 6, 8, 6)
        self.log_box.Text        = u"Ready. Enter find text and click Preview or Replace All."

        sv_log.Content = self.log_box
        log_panel.Children.Add(sv_log)
        log_card.Child = log_panel
        root.Children.Add(log_card)

        # ── 6. ACTION BUTTONS ROW ──
        btn_row = StackPanel()
        btn_row.Orientation          = SWC.Orientation.Horizontal
        btn_row.HorizontalAlignment  = HorizontalAlignment.Right

        self.btn_preview = self._action_btn(
            u"\U0001F50E  Preview",  "#89B4FA", "#1E1E2E", self._on_preview
        )
        self.btn_replace = self._action_btn(
            u"\u2705  Replace All", "#A6E3A1", "#1E1E2E", self._on_replace_all
        )
        self.btn_close   = self._action_btn(
            u"\u274C  Close",       "#45475A", "#CDD6F4", self._on_close
        )

        btn_row.Children.Add(self.btn_preview)
        btn_row.Children.Add(self.btn_replace)
        btn_row.Children.Add(self.btn_close)
        root.Children.Add(btn_row)

        self.Content = root

    # ── match / replace logic ──
    def _is_match(self, cur, find):
        cs    = self.chk_case.IsChecked  == True
        whole = self.chk_whole.IsChecked == True
        c, f  = (cur, find) if cs else (cur.lower(), find.lower())
        return c == f if whole else f in c

    def _do_replace(self, cur, find, rep):
        whole = self.chk_whole.IsChecked == True
        cs    = self.chk_case.IsChecked  == True
        if whole:
            return rep
        if cs:
            return cur.replace(find, rep)
        import re
        return re.sub(re.escape(find), rep, cur, flags=re.IGNORECASE)

    def _on_col_search_changed(self, sender, args):
        search_text = self.txt_col_search.Text.strip().lower()
        for f, chk in self.field_checkboxes:
            heading = f.ColumnHeading or ""
            if not search_text or search_text in heading.lower():
                chk.Visibility = SW.Visibility.Visible
            else:
                chk.Visibility = SW.Visibility.Collapsed

    def _on_select_all_cols_toggled(self, sender, args):
        if self._updating_checkboxes:
            return
        self._updating_checkboxes = True
        is_checked = self.chk_all_cols.IsChecked == True
        for f, chk in self.field_checkboxes:
            chk.IsChecked = is_checked
        self._updating_checkboxes = False
        self._update_cols_count_badge()

    def _on_col_checked_changed(self, sender, args):
        if self._updating_checkboxes:
            return
        self._updating_checkboxes = True
        total = len(self.field_checkboxes)
        checked_count = sum(1 for f, chk in self.field_checkboxes if chk.IsChecked == True)
        if checked_count == total:
            self.chk_all_cols.IsChecked = True
        elif checked_count == 0:
            self.chk_all_cols.IsChecked = False
        else:
            self.chk_all_cols.IsChecked = None
        self._updating_checkboxes = False
        self._update_cols_count_badge()

    def _update_cols_count_badge(self):
        total = len(self.field_checkboxes)
        checked_count = sum(1 for f, chk in self.field_checkboxes if chk.IsChecked == True)
        self.cols_count_badge.Text = u"  ({} of {} selected)".format(checked_count, total)

    def _scope_fields(self):
        selected = []
        for f, chk in self.field_checkboxes:
            if chk.IsChecked == True:
                selected.append((f, f.ParameterId))
        return selected

    def _scope_elements(self):
        if self.chk_selected.IsChecked == True and self.selected_ids:
            return [el for el in self.elements
                    if get_id_value(el.Id) in self.selected_ids]
        return self.elements

    def _log(self, text, color="#A6ADC8"):
        self.log_box.Text       = text
        self.log_box.Foreground = self._brush(color)

    # ── button handlers ──
    def _on_preview(self, sender, args):
        find = self.txt_find.Text
        if not find:
            self._log(u"\u26A0  Enter text to find.", "#FAB387")
            return

        scope_f = self._scope_fields()
        if not scope_f:
            self._log(u"\u26A0  Select at least one column to search.", "#FAB387")
            return
        scope_e = self._scope_elements()
        rep     = self.txt_replace.Text
        lines   = []

        for el in scope_e:
            for field, pid in scope_f:
                p = get_element_parameter(doc, el, pid)
                if p is None or p.IsReadOnly:
                    continue
                cur = get_parameter_value_string(p)
                if self._is_match(cur, find):
                    new = self._do_replace(cur, find, rep)
                    lines.append(u"  El {:>8}  |  {:20s}  |  '{}' \u2192 '{}'".format(
                        get_id_value(el.Id),
                        (field.ColumnHeading or "")[:20],
                        cur[:28], new[:28]
                    ))
                    if len(lines) >= 20:
                        break
            if len(lines) >= 20:
                break

        if not lines:
            self._log(u"\u2205  No matches found for '{}'.".format(find), "#FAB387")
        else:
            tail = u"\n  \u2026 (showing first 20)" if len(lines) >= 20 else u""
            self._log(
                u"\U0001F50D  {} match(es) found:\n\n".format(len(lines)) +
                u"\n".join(lines) + tail,
                "#89DCEB"
            )

    def _on_replace_all(self, sender, args):
        find = self.txt_find.Text
        rep  = self.txt_replace.Text
        if not find:
            self._log(u"\u26A0  Enter text to find.", "#FAB387")
            return

        scope_f = self._scope_fields()
        if not scope_f:
            self._log(u"\u26A0  Select at least one column to search.", "#FAB387")
            return
        scope_e = self._scope_elements()

        s_ok = 0; s_fail = 0; s_skip = 0; n_el = 0
        lines = []

        try:
            with revit.Transaction(u"Find & Replace \u2014 Schedule", doc=doc):
                for el in scope_e:
                    changed = False
                    for field, pid in scope_f:
                        try:
                            p = get_element_parameter(doc, el, pid)
                            if p is None or p.IsReadOnly:
                                continue
                            cur = get_parameter_value_string(p)
                            if not self._is_match(cur, find):
                                s_skip += 1
                                continue
                            new = self._do_replace(cur, find, rep)
                            if new == cur:
                                s_skip += 1
                                continue
                            ok, err = set_parameter_value(p, new)
                            if ok:
                                s_ok += 1; changed = True
                                if len(lines) < 30:
                                    lines.append(u"  \u2713 El {}  {}  '{}' \u2192 '{}'".format(
                                        get_id_value(el.Id),
                                        (field.ColumnHeading or "")[:18],
                                        cur[:22], new[:22]
                                    ))
                            else:
                                s_fail += 1
                                if len(lines) < 30:
                                    lines.append(u"  \u2717 El {}  {}  ERROR: {}".format(
                                        get_id_value(el.Id),
                                        (field.ColumnHeading or "")[:18],
                                        (err or "")[:38]
                                    ))
                        except Exception:
                            s_fail += 1
                    if changed:
                        n_el += 1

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
            self.result_elements = n_el

            self._log(
                u"\u2705  Done!\n"
                u"   Elements updated : {}\n"
                u"   Parameters set   : {}\n"
                u"   Unchanged        : {}\n"
                u"   Failed           : {}\n\n".format(n_el, s_ok, s_skip, s_fail)
                + u"\n".join(lines),
                "#A6E3A1"
            )

        except Exception as ex:
            self._log(u"\u274C  Transaction failed:\n{}".format(str(ex)), "#F38BA8")

    def _on_close(self, sender, args):
        self.Close()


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
#  COLLECT DATA & LAUNCH DIALOG
# ══════════════════════════════════════════════════
elements = collect_schedule_elements()
if not elements:
    forms.alert("No elements found in this schedule.",
                title="Find & Replace", warn_icon=True)
    sys.exit()

fields = collect_visible_fields()
if not fields:
    forms.alert("No visible columns found in this schedule.",
                title="Find & Replace", warn_icon=True)
    sys.exit()

selected_ids = get_selected_element_ids()

dlg = FindReplaceDialog(fields, elements, selected_ids)
dlg.ShowDialog()

if dlg.was_applied:
    forms.alert(
        u"Find & Replace completed.\n\n"
        u"Elements updated : {}\n"
        u"Parameters set   : {}\n"
        u"Unchanged        : {}\n"
        u"Failed           : {}".format(
            dlg.result_elements, dlg.result_success,
            dlg.result_skip,     dlg.result_fail
        ),
        title="Find & Replace \u2014 Done"
    )
