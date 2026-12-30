# -*- coding: utf-8 -*-
__title__ = "Text\nManipulator"
__doc__ = """Version = 1.1
Date    = 16.09.2026
Author: "Mina Nabil Zakaria"
________________________________________________________________

Description:

Search Text Notes by view, locate them visually in Revit, and batch manipulate
or delete selected Text Notes.
Compatible with Revit 2023, 2024, and 2026.

________________________________________________________________
Workflow:

1. Choose the views to search.
2. Search/filter Text Notes and select the notes you want.
3. Use Show in View / Previous / Next to locate notes in Revit.
4. Choose a text operation and preview the proposed changes.
5. Apply the operation to checked Text Notes.

________________________________________________________________
Author: Mina Nabil Nakhla"""

from Autodesk.Revit.DB import FilteredElementCollector, TextNote, View, ElementId, StorageType, TextRange, FormatStatus, Transaction, TransactionStatus, SubTransaction
from Autodesk.Revit.DB import Element as AutodeskElement
import sys
import re
import difflib
import time
import clr
from pyrevit import revit, forms, script

clr.AddReference("PresentationFramework")
clr.AddReference("PresentationCore")
clr.AddReference("WindowsBase")

clr.AddReference("System.Data")
import System
from System.Data import DataTable
from System.Windows.Threading import DispatcherTimer
import System.Windows as SW
import System.Windows.Controls as SWC
import System.Windows.Media as SWM
from System.Windows import Visibility
from System.Collections.Generic import List


doc = revit.doc
uidoc = revit.uidoc


# ══════════════════════════════════════════════════════════════
# HELPERS
# ══════════════════════════════════════════════════════════════
def get_id_value(item):
    """Return an integer ElementId value across Revit 2023-2026."""
    if item is None:
        return None
    if hasattr(item, "Id"):
        item = item.Id
    if hasattr(item, "Value"):
        return int(item.Value)
    if hasattr(item, "IntegerValue"):
        return int(item.IntegerValue)
    try:
        return int(item)
    except (TypeError, ValueError):
        return None


def safe_text(note):
    try:
        return note.Text or ""
    except Exception:
        return ""


def one_line(text, limit=90):
    text = (text or "").replace("\r", " ").replace("\n", " ↵ ")
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > limit:
        return text[:limit - 3] + "..."
    return text


def ci_replace(value, find_text, replace_text):
    return re.sub(re.escape(find_text), lambda m: replace_text, value, flags=re.IGNORECASE)


def ci_remove(value, find_text):
    return re.sub(re.escape(find_text), "", value, flags=re.IGNORECASE)


# ══════════════════════════════════════════════════════════════
# MAIN WINDOW
# ══════════════════════════════════════════════════════════════
def normalize_breaks(value):
    return (value or "").replace("\r\n", "\r").replace("\n", "\r")


def logical_text(value):
    value = normalize_breaks(value)
    return value[:-1] if value.endswith("\r") else value


def utf16_length(value):
    return len(value.encode("utf-16-le")) // 2


def write_formatted_text(note, new, case_operation=None):
    """Edit ranges, retaining unchanged formatting and mapped replacement styles.

    Inserted characters inherit the adjacent source style. Replacements map
    character styles positionally, extending the last source style if longer.
    """
    formatted = note.GetFormattedText()
    try:
        old = logical_text(formatted.GetPlainText())
        new = normalize_breaks(new)
        if utf16_length(new) > 30000:
            raise ValueError("Result exceeds Revit's 30,000-character limit.")
        positions = [0]
        for char in old:
            positions.append(positions[-1] + utf16_length(char))
        flags = ("Bold", "Italic", "Underline", "AllCaps", "Superscript", "Subscript")
        if case_operation in ("UPPERCASE", "lowercase"):
            edits = []
            offset = 0
            for i, char in enumerate(old):
                converted = char.upper() if case_operation == "UPPERCASE" else char.lower()
                edits.append(("equal" if char == converted else "replace", i, i + 1, offset, offset + len(converted)))
                offset += len(converted)
            # Context-sensitive Unicode casing may differ from per-character casing.
            if "".join(c.upper() if case_operation == "UPPERCASE" else c.lower() for c in old) != new:
                edits = difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes()
        elif case_operation == "Title Case" and len(old) == len(new):
            edits = [("equal" if a == b else "replace", i, i + 1, i, i + 1)
                     for i, (a, b) in enumerate(zip(old, new))]
        else:
            edits = difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes()
        for tag, i, j, a, b in reversed(edits):
            if tag == "equal":
                continue
            replacement = new[a:b]
            styles = []
            for offset, char in enumerate(replacement):
                source = min(i + offset, j - 1) if j > i else min(i, max(0, len(old) - 1))
                source_char = old[source:source + 1] or "\r"
                rng = TextRange(positions[source], utf16_length(source_char))
                styles.append(tuple(getattr(formatted, "Get" + flag + "Status")(rng) == FormatStatus.All for flag in flags))
            start = positions[i]
            formatted.SetPlainText(TextRange(start, positions[j] - positions[i]), replacement)
            offset = start
            for char, style in zip(replacement, styles):
                rng = TextRange(offset, utf16_length(char))
                for flag, enabled in zip(flags, style):
                    getattr(formatted, "Set" + flag + "Status")(rng, enabled)
                offset += utf16_length(char)
        if logical_text(formatted.GetPlainText()) != new:
            raise ValueError("Formatted edit verification failed; note was not changed.")
        note.SetFormattedText(formatted)
    finally:
        formatted.Dispose()


class TextManipulatorWindow(forms.WPFWindow):
    def __init__(self, xaml_file):
        forms.WPFWindow.__init__(self, xaml_file)

        self._updating_views = False
        self._updating_notes = False
        self._updating_note_checkboxes = False
        self._updating_param_filter = False

        # Revit data
        self.notes = []
        self.note_by_id = {}
        self.view_by_id = {}
        self.notes_by_view_id = {}
        self.selected_in_revit_ids = set()

        # UI tracking
        self.view_checkboxes = []          # [(view_id_int, checkbox)]
        self.note_checkbox_by_id = {}      # {note_id_int: checkbox}
        self.note_item_by_id = {}          # {note_id_int: ListBoxItem}
        self.visible_note_ids = []
        self.checked_note_ids = set()
        self.known_result_note_ids = set()  # remembers manual unchecks across search refreshes
        self.preview_changes = []

        self.type_cache = {}
        self.text_cache = {}
        self.view_name_cache = {}
        self.view_type_cache = {}
        self.param_values = {}
        self.parameters_loaded = False
        self._model_stale = False
        self._brushes = {}
        self._initializing = True
        self._filter_timer = DispatcherTimer()
        self._filter_timer.Interval = System.TimeSpan.FromMilliseconds(250)
        self._filter_timer.Tick += self.on_filter_tick
        self.Closed += self.on_window_closed
        started = time.time()
        self.collect_project_text_notes()
        self.collect_revit_selection()
        self.populate_parameter_names(load=False)
        self.populate_views()
        self.hook_events()
        self.set_initial_scope()
        self.update_operation_inputs()
        self._initializing = False
        self.refresh_notes_list(reset_new_checks=True)
        script.get_logger().debug("Text Manipulator startup: %.3fs", time.time() - started)

    # ──────────────────────────────────────────────────────────
    # Styling helpers
    # ──────────────────────────────────────────────────────────
    def _brush(self, hex_color):
        if hex_color in self._brushes:
            return self._brushes[hex_color]
        r = System.Convert.ToByte(int(hex_color[1:3], 16))
        g = System.Convert.ToByte(int(hex_color[3:5], 16))
        b = System.Convert.ToByte(int(hex_color[5:7], 16))
        brush = SWM.SolidColorBrush(SWM.Color.FromRgb(r, g, b))
        brush.Freeze()
        self._brushes[hex_color] = brush
        return brush

    # ──────────────────────────────────────────────────────────
    # Revit data collection
    # ──────────────────────────────────────────────────────────
    def collect_project_text_notes(self):
        """Collect TextNotes once, then group them by OwnerViewId."""
        try:
            all_notes = list(FilteredElementCollector(doc).OfClass(TextNote).WhereElementIsNotElementType())
        except Exception:
            all_notes = []

        for note in all_notes:
            try:
                nid = get_id_value(note.Id)
                vid = get_id_value(note.OwnerViewId)
                if nid is None or vid is None:
                    continue

                view = self.view_by_id.get(vid) or doc.GetElement(note.OwnerViewId)
                if not view or not isinstance(view, View) or view.IsTemplate:
                    continue

                self.view_name_cache[vid] = view.Name
                self.text_cache[nid] = safe_text(note)
                self.get_note_type_name(note)
                self.notes.append(note)
                self.note_by_id[nid] = note
                self.view_by_id[vid] = view
                self.notes_by_view_id.setdefault(vid, []).append(note)
            except Exception:
                continue

        self.TxtProjectSummary.Text = "{0} Text Note(s) found in {1} view(s)".format(
            len(self.notes), len(self.notes_by_view_id)
        )

    def collect_revit_selection(self):
        """Collect and count Text Notes selected in the active Revit document."""
        self.selected_in_revit_ids = set()
        try:
            sel_ids = uidoc.Selection.GetElementIds()
            for eid in sel_ids:
                val = get_id_value(eid)
                if val is not None and val in self.note_by_id:
                    self.selected_in_revit_ids.add(val)
        except Exception:
            pass

        sel_count = len(self.selected_in_revit_ids)
        if sel_count > 0:
            self.ChkSelectionOnly.Content = "Selected only ({0})".format(sel_count)
        else:
            self.ChkSelectionOnly.Content = "Selected elements only"

    # ──────────────────────────────────────────────────────────
    # Parameter extraction & Filtering
    # ──────────────────────────────────────────────────────────
    def populate_parameter_names(self, load=True):
        previous = self.get_combo_text(self.CmbParamName)
        names = set()
        if load:
            type_values = {}
            for tid, (elem, name) in self.type_cache.items():
                type_values[tid] = self.parameter_map(elem, "Type")
                names.update(type_values[tid])
            self.param_values = {}
            for nid, note in self.note_by_id.items():
                values = self.parameter_map(note, "Instance")
                values.update(type_values.get(get_id_value(note.GetTypeId()), {}))
                self.param_values[nid] = values
                names.update(values)
            self.parameters_loaded = True
        self._updating_param_filter = True
        try:
            self.CmbParamName.Items.Clear()
            labels = ["<All Parameters>", "Type Name"] + sorted(names)
            for label in labels:
                item = SWC.ComboBoxItem()
                item.Content = label
                self.CmbParamName.Items.Add(item)
            self.CmbParamName.SelectedIndex = labels.index(previous) if previous in labels else 1
        finally:
            self._updating_param_filter = False

    def parameter_map(self, element, scope):
        result = {}
        if element is not None:
            for param in element.Parameters:
                if param.Definition:
                    label = "{0}: {1} [ID {2}]".format(scope, param.Definition.Name, get_id_value(param.Id))
                    result[label] = self._extract_param_value(param)
        return result

    def get_note_type_name(self, note):
        tid = get_id_value(note.GetTypeId())
        if tid not in self.type_cache:
            elem = doc.GetElement(note.GetTypeId())
            name = ""
            if elem:
                try:
                    name = AutodeskElement.Name.GetValue(elem)
                except Exception:
                    name = elem.Name
            self.type_cache[tid] = (elem, name or "")
        return self.type_cache[tid][1]

    def _extract_param_value(self, param):
        try:
            if not param:
                return ""
            st = param.StorageType, TextRange, FormatStatus, Transaction, TransactionStatus, SubTransaction
            if st == StorageType.String:
                return param.AsString() or ""
            val_str = param.AsValueString()
            if val_str is not None:
                return val_str
            if st == StorageType.Integer:
                return str(param.AsInteger())
            if st == StorageType.Double:
                return str(round(param.AsDouble(), 4))
            if st == StorageType.ElementId:
                eid = param.AsElementId()
                if eid and get_id_value(eid) not in (None, -1):
                    elem = doc.GetElement(eid)
                    if elem:
                        return elem.Name or ""
                return ""
        except Exception:
            try:
                return param.AsString() or param.AsValueString() or ""
            except Exception:
                return ""
        return ""

    def get_note_parameter_value(self, note, param_name):
        if param_name == "Type Name":
            return self.get_note_type_name(note)
        return self.param_values.get(get_id_value(note.Id), {}).get(param_name, "")

    def get_all_parameter_values(self, note):
        return [self.get_note_type_name(note)] + list(self.param_values.get(get_id_value(note.Id), {}).values())

    def param_matches(self, note):
        if self.ChkParamFilter.IsChecked != True:
            return True

        param_name = self.get_combo_text(self.CmbParamName) or "<All Parameters>"
        rule = self.get_combo_text(self.CmbParamRule) or "Contains"
        query = (self.TxtParamValue.Text or "").lower()

        if param_name == "<All Parameters>":
            values = self.get_all_parameter_values(note)
            if rule == "Is Empty":
                return all(not v for v in values)
            if rule == "Is Not Empty":
                return any(bool(v) for v in values)
            if rule == "Does Not Contain":
                return not any(query in v.lower() for v in values)
            for v in values:
                vl = v.lower()
                if rule == "Contains" and query in vl:
                    return True
                if rule == "Equals" and query == vl:
                    return True
                if rule == "Starts With" and vl.startswith(query):
                    return True
                if rule == "Ends With" and vl.endswith(query):
                    return True
            return False
        else:
            val = self.get_note_parameter_value(note, param_name)
            vl = (val or "").lower()
            if rule == "Is Empty":
                return not vl
            if rule == "Is Not Empty":
                return bool(vl)
            if rule == "Contains":
                return query in vl
            if rule == "Does Not Contain":
                return query not in vl
            if rule == "Equals":
                return query == vl
            if rule == "Starts With":
                return vl.startswith(query)
            if rule == "Ends With":
                return vl.endswith(query)
            return True

    def populate_views(self):
        self.ViewsPanel.Children.Clear()
        self.view_checkboxes = []

        sortable = []
        type_counts = {}
        for vid, view in self.view_by_id.items():
            try:
                view_name = view.Name
            except Exception:
                view_name = "Unnamed View"
            try:
                view_type = str(view.ViewType)
            except Exception:
                view_type = "View"
            self.view_name_cache[vid] = view_name
            self.view_type_cache[vid] = view_type
            sortable.append((view_name.lower(), view_type.lower(), vid, view, view_name, view_type))
            type_counts[view_type] = type_counts.get(view_type, 0) + 1

        if hasattr(self, "CmbViewType"):
            prev_selected = self.get_combo_text(self.CmbViewType)
            prev_type = prev_selected.rsplit(" (", 1)[0].strip() if (" (" in prev_selected and not prev_selected.startswith("<All")) else ""
            self.CmbViewType.Items.Clear()

            all_item = SWC.ComboBoxItem()
            all_item.Content = "<All View Types> ({0})".format(len(self.view_by_id))
            self.CmbViewType.Items.Add(all_item)

            select_idx = 0
            idx = 1
            for vt in sorted(type_counts.keys()):
                item = SWC.ComboBoxItem()
                item.Content = "{0} ({1})".format(vt, type_counts[vt])
                self.CmbViewType.Items.Add(item)
                if prev_type and vt == prev_type:
                    select_idx = idx
                idx += 1
            self.CmbViewType.SelectedIndex = select_idx

        for _, _, vid, view, view_name, view_type in sorted(sortable):
            count = len(self.notes_by_view_id.get(vid, []))
            chk = SWC.CheckBox()
            chk.Tag = vid
            chk.FontSize = 11
            chk.Foreground = self._brush("#CDD6F4")
            chk.Margin = SW.Thickness(2, 3, 2, 3)
            chk.Cursor = SW.Input.Cursors.Hand
            chk.ToolTip = "{0}\nType: {1}\nNotes: {2}\n\nTip: double-click to select only this view".format(
                view_name, view_type, count
            )
            chk.IsChecked = False
            chk.Checked += self.on_view_checked_changed
            chk.Unchecked += self.on_view_checked_changed
            chk.MouseDoubleClick += self.on_view_double_click

            grid = SWC.Grid()
            grid.ColumnDefinitions.Add(SWC.ColumnDefinition())
            col_type = SWC.ColumnDefinition()
            col_type.Width = SW.GridLength(1, SW.GridUnitType.Auto)
            grid.ColumnDefinitions.Add(col_type)
            col_count = SWC.ColumnDefinition()
            col_count.Width = SW.GridLength(1, SW.GridUnitType.Auto)
            grid.ColumnDefinitions.Add(col_count)

            txt_name = SWC.TextBlock()
            txt_name.Text = view_name
            txt_name.FontSize = 11
            txt_name.Foreground = self._brush("#CDD6F4")
            txt_name.TextTrimming = SW.TextTrimming.CharacterEllipsis
            SWC.Grid.SetColumn(txt_name, 0)
            grid.Children.Add(txt_name)

            txt_type = SWC.TextBlock()
            txt_type.Text = " " + view_type
            txt_type.FontSize = 9.5
            txt_type.Foreground = self._brush("#89B4FA")
            txt_type.Margin = SW.Thickness(5, 1, 4, 0)
            txt_type.VerticalAlignment = SW.VerticalAlignment.Center
            SWC.Grid.SetColumn(txt_type, 1)
            grid.Children.Add(txt_type)

            txt_count = SWC.TextBlock()
            txt_count.Text = "({0})".format(count)
            txt_count.FontSize = 9.5
            txt_count.FontWeight = SW.FontWeights.SemiBold
            txt_count.Foreground = self._brush("#A6E3A1")
            txt_count.Margin = SW.Thickness(2, 1, 2, 0)
            txt_count.VerticalAlignment = SW.VerticalAlignment.Center
            SWC.Grid.SetColumn(txt_count, 2)
            grid.Children.Add(txt_count)

            chk.Content = grid
            self.ViewsPanel.Children.Add(chk)
            self.view_checkboxes.append((vid, chk))

    def set_initial_scope(self):
        """Default to Revit selection if available; otherwise active view or first available view."""
        self._updating_views = True
        if self.selected_in_revit_ids:
            sel_views = set()
            for nid in self.selected_in_revit_ids:
                note = self.note_by_id.get(nid)
                if note:
                    vid = get_id_value(note.OwnerViewId)
                    if vid:
                        sel_views.add(vid)

            for vid, chk in self.view_checkboxes:
                chk.IsChecked = (vid in sel_views)

            self.ChkSelectionOnly.IsChecked = True
            self.TxtStatus.Text = "Loaded {0} pre-selected Text Note(s) from Revit.".format(len(self.selected_in_revit_ids))
            self.TxtStatus.Foreground = self._brush("#A6E3A1")
        else:
            active_vid = None
            try:
                active_vid = get_id_value(uidoc.ActiveView.Id)
            except Exception:
                pass

            found_active = False
            for vid, chk in self.view_checkboxes:
                if vid == active_vid:
                    chk.IsChecked = True
                    found_active = True
            if not found_active and self.view_checkboxes:
                self.view_checkboxes[0][1].IsChecked = True
            self.ChkSelectionOnly.IsChecked = False

        self._updating_views = False
        self.update_all_views_checkbox_state()

    # ──────────────────────────────────────────────────────────
    # Events
    # ──────────────────────────────────────────────────────────
    def hook_events(self):
        # Views
        self.TxtViewSearch.TextChanged += self.on_view_search_changed
        if hasattr(self, "BtnClearViewSearch"):
            self.BtnClearViewSearch.Click += self.on_clear_view_search_click
        if hasattr(self, "CmbViewType"):
            self.CmbViewType.SelectionChanged += self.on_view_type_changed
        if hasattr(self, "BtnCheckFiltered"):
            self.BtnCheckFiltered.Click += self.on_check_filtered_views_click
        if hasattr(self, "BtnInvertViews"):
            self.BtnInvertViews.Click += self.on_invert_views_click
        self.ChkAllViews.Checked += self.on_all_views_toggled
        self.ChkAllViews.Unchecked += self.on_all_views_toggled
        self.BtnCurrentView.Click += self.on_current_view_click
        self.BtnRevitSelection.Click += self.on_revit_selection_click
        self.BtnClearViews.Click += self.on_clear_views_click

        # Text search / result selection
        self.TxtTextSearch.TextChanged += self.on_text_filter_changed
        self.CmbSearchMode.SelectionChanged += self.on_text_filter_changed
        self.ChkSearchCase.Checked += self.on_text_filter_changed
        self.ChkSearchCase.Unchecked += self.on_text_filter_changed
        self.ChkSelectionOnly.Checked += self.on_selection_only_toggled
        self.ChkSelectionOnly.Unchecked += self.on_selection_only_toggled
        self.BtnSelectAllNotes.Click += self.on_select_all_notes_click
        self.BtnClearNotes.Click += self.on_clear_notes_click
        self.LstNotes.SelectionChanged += self.on_note_selection_changed
        self.LstNotes.MouseDoubleClick += self.on_notes_double_click

        # Parameter filter
        self.ChkParamFilter.Checked += self.on_param_filter_toggled
        self.ChkParamFilter.Unchecked += self.on_param_filter_toggled
        self.CmbParamName.SelectionChanged += self.on_param_filter_changed
        self.CmbParamRule.SelectionChanged += self.on_param_filter_rule_changed
        self.TxtParamValue.TextChanged += self.on_param_filter_changed

        # Locate
        self.BtnPrevious.Click += self.on_previous_click
        self.BtnShowInView.Click += self.on_show_in_view_click
        self.BtnNext.Click += self.on_next_click

        # Operations
        self.CmbOperation.SelectionChanged += self.on_operation_changed
        self.TxtOpFind.TextChanged += self.on_operation_input_changed
        self.TxtOpReplace.TextChanged += self.on_operation_input_changed
        self.ChkOpCase.Checked += self.on_operation_input_changed
        self.ChkOpCase.Unchecked += self.on_operation_input_changed
        self.ChkOpWhole.Checked += self.on_operation_input_changed
        self.ChkOpWhole.Unchecked += self.on_operation_input_changed
        self.BtnPreview.Click += self.on_preview_click
        self.BtnApply.Click += self.on_apply_click
        self.BtnClose.Click += self.on_close_click

    # ──────────────────────────────────────────────────────────
    # Parameter filter event handlers
    # ──────────────────────────────────────────────────────────
    def on_param_filter_toggled(self, sender, args):
        enabled = (self.ChkParamFilter.IsChecked == True)
        if enabled and not self.parameters_loaded:
            self.populate_parameter_names()
        self.CmbParamName.IsEnabled = enabled
        self.CmbParamRule.IsEnabled = enabled
        rule = self.get_combo_text(self.CmbParamRule)
        self.TxtParamValue.IsEnabled = enabled and (rule not in ("Is Empty", "Is Not Empty"))
        self.refresh_notes_list(reset_new_checks=True)

    def on_param_filter_rule_changed(self, sender, args):
        if self._updating_param_filter:
            return
        rule = self.get_combo_text(self.CmbParamRule)
        enabled = (self.ChkParamFilter.IsChecked == True)
        self.TxtParamValue.IsEnabled = enabled and (rule not in ("Is Empty", "Is Not Empty"))
        self.refresh_notes_list(reset_new_checks=True)

    def on_param_filter_changed(self, sender, args):
        if not self._updating_param_filter:
            self.schedule_filter()

    # ──────────────────────────────────────────────────────────
    # View scope
    # ──────────────────────────────────────────────────────────
    def filter_views(self):
        query = (self.TxtViewSearch.Text or "").strip().lower()
        selected_type = ""
        if hasattr(self, "CmbViewType"):
            item_text = self.get_combo_text(self.CmbViewType)
            if item_text and not item_text.startswith("<All"):
                selected_type = item_text.rsplit(" (", 1)[0].strip()

        if hasattr(self, "BtnClearViewSearch"):
            self.BtnClearViewSearch.Visibility = Visibility.Visible if query else Visibility.Collapsed

        for vid, chk in self.view_checkboxes:
            vname = (self.view_name_cache.get(vid) or "").lower()
            vtype = self.view_type_cache.get(vid) or ""
            matches_search = (not query) or (query in vname) or (query in vtype.lower())
            matches_type = (not selected_type) or (vtype == selected_type)
            chk.Visibility = Visibility.Visible if (matches_search and matches_type) else Visibility.Collapsed

        self.update_all_views_checkbox_state()

    def on_view_search_changed(self, sender, args):
        self.filter_views()

    def on_view_type_changed(self, sender, args):
        if self._updating_views:
            return
        self.filter_views()

    def on_clear_view_search_click(self, sender, args):
        self.TxtViewSearch.Text = ""

    def on_check_filtered_views_click(self, sender, args):
        self._updating_views = True
        for vid, chk in self.view_checkboxes:
            if chk.Visibility == Visibility.Visible:
                chk.IsChecked = True
        self._updating_views = False
        self.update_all_views_checkbox_state()
        self.refresh_notes_list(reset_new_checks=True)

    def on_invert_views_click(self, sender, args):
        self._updating_views = True
        for vid, chk in self.view_checkboxes:
            if chk.Visibility == Visibility.Visible:
                chk.IsChecked = not (chk.IsChecked == True)
        self._updating_views = False
        self.update_all_views_checkbox_state()
        self.refresh_notes_list(reset_new_checks=True)

    def on_view_double_click(self, sender, args):
        args.Handled = True
        target_vid = sender.Tag
        self._updating_views = True
        for vid, chk in self.view_checkboxes:
            chk.IsChecked = (vid == target_vid)
        self._updating_views = False
        self.update_all_views_checkbox_state()
        self.refresh_notes_list(reset_new_checks=True)

    def on_view_checked_changed(self, sender, args):
        if self._updating_views:
            return
        self.update_all_views_checkbox_state()
        self.refresh_notes_list(reset_new_checks=True)

    def update_all_views_checkbox_state(self):
        if not self.view_checkboxes:
            return
        checked = sum(1 for _, chk in self.view_checkboxes if chk.IsChecked == True)
        self._updating_views = True
        if checked == len(self.view_checkboxes):
            self.ChkAllViews.IsChecked = True
        elif checked == 0:
            self.ChkAllViews.IsChecked = False
        else:
            self.ChkAllViews.IsChecked = None
        self._updating_views = False

        if hasattr(self, "TxtViewsSummary"):
            notes_count = sum(len(self.notes_by_view_id.get(vid, [])) for vid, chk in self.view_checkboxes if chk.IsChecked == True)
            self.TxtViewsSummary.Text = "{0}/{1} ({2} notes)".format(checked, len(self.view_checkboxes), notes_count)

    def on_all_views_toggled(self, sender, args):
        if self._updating_views:
            return
        self._updating_views = True
        state = self.ChkAllViews.IsChecked == True
        for vid, chk in self.view_checkboxes:
            # "All" means all views, not only currently search-visible views.
            chk.IsChecked = state
        self._updating_views = False
        self.update_all_views_checkbox_state()
        self.refresh_notes_list(reset_new_checks=True)

    def on_current_view_click(self, sender, args):
        self.ChkSelectionOnly.IsChecked = False
        try:
            active_vid = get_id_value(uidoc.ActiveView.Id)
        except Exception:
            active_vid = None

        self._updating_views = True
        found = False
        for vid, chk in self.view_checkboxes:
            state = (vid == active_vid)
            chk.IsChecked = state
            if state:
                found = True
        self._updating_views = False
        self.update_all_views_checkbox_state()

        if not found:
            self.TxtStatus.Text = "Active view contains no Text Notes in the project scan."
            self.TxtStatus.Foreground = self._brush("#FAB387")
        self.refresh_notes_list(reset_new_checks=True)

    def on_revit_selection_click(self, sender, args):
        self.collect_revit_selection()
        if not self.selected_in_revit_ids:
            self.TxtStatus.Text = "No Text Notes were selected in Revit before opening the tool."
            self.TxtStatus.Foreground = self._brush("#FAB387")
            forms.alert(
                "No Text Notes were selected in Revit before opening the tool.\n\n"
                "To use this feature, select Text Notes in your Revit model first, then launch the tool.",
                title="Revit Selection"
            )
            return

        sel_views = set()
        for nid in self.selected_in_revit_ids:
            note = self.note_by_id.get(nid)
            if note:
                vid = get_id_value(note.OwnerViewId)
                if vid:
                    sel_views.add(vid)

        self._updating_views = True
        for vid, chk in self.view_checkboxes:
            chk.IsChecked = (vid in sel_views)
        self._updating_views = False
        self.update_all_views_checkbox_state()

        self.ChkSelectionOnly.IsChecked = True
        self.TxtStatus.Text = "Scoped to {0} selected Text Note(s) across {1} view(s).".format(
            len(self.selected_in_revit_ids), len(sel_views)
        )
        self.TxtStatus.Foreground = self._brush("#A6E3A1")
        self.refresh_notes_list(reset_new_checks=True)

    def on_clear_views_click(self, sender, args):
        self._updating_views = True
        for vid, chk in self.view_checkboxes:
            chk.IsChecked = False
        self._updating_views = False
        self.update_all_views_checkbox_state()
        self.refresh_notes_list(reset_new_checks=False)

    def get_checked_view_ids(self):
        return set(vid for vid, chk in self.view_checkboxes if chk.IsChecked == True)

    # ──────────────────────────────────────────────────────────
    # Search and results
    # ──────────────────────────────────────────────────────────
    def get_combo_text(self, combo):
        try:
            item = combo.SelectedItem
            if isinstance(item, SWC.ComboBoxItem):
                return str(item.Content)
            return str(item)
        except Exception:
            return ""

    def text_matches_search(self, value):
        search = self.TxtTextSearch.Text or ""
        if not search:
            return True

        case_sensitive = self.ChkSearchCase.IsChecked == True
        mode = self.get_combo_text(self.CmbSearchMode) or "Contains"

        left = logical_text(value)
        right = normalize_breaks(search)
        if not case_sensitive:
            left = left.lower()
            right = right.lower()

        if mode == "Whole Text":
            return left == right
        if mode == "Starts With":
            return left.startswith(right)
        if mode == "Ends With":
            return left.endswith(right)
        return right in left

    def on_text_filter_changed(self, sender, args):
        self.schedule_filter()

    def schedule_filter(self):
        self.clear_preview("Filter changed. Waiting for results...")
        self.BtnApply.IsEnabled = False
        self._filter_timer.Stop()
        self._filter_timer.Start()

    def on_filter_tick(self, sender, args):
        self._filter_timer.Stop()
        self.refresh_notes_list(reset_new_checks=True)

    def on_window_closed(self, sender, args):
        self._filter_timer.Stop()

    def on_selection_only_toggled(self, sender, args):
        if self.ChkSelectionOnly.IsChecked == True:
            if not self.selected_in_revit_ids:
                self.TxtStatus.Text = "No Text Notes were selected in Revit before opening the tool."
                self.TxtStatus.Foreground = self._brush("#FAB387")
            else:
                self.TxtStatus.Text = "Filtering by Revit selection ({0} note(s)).".format(len(self.selected_in_revit_ids))
                self.TxtStatus.Foreground = self._brush("#A6E3A1")
        self.refresh_notes_list(reset_new_checks=True)

    def refresh_notes_list(self, reset_new_checks=False):
        if self._updating_notes or self._initializing:
            return
        self._filter_timer.Stop()
        self._updating_notes = True
        try:
            old_selected = self.selected_result_note_id()
            matching = []
            selection_only = self.ChkSelectionOnly.IsChecked == True
            for vid in self.get_checked_view_ids():
                for note in self.notes_by_view_id.get(vid, []):
                    nid = get_id_value(note.Id)
                    if selection_only and nid not in self.selected_in_revit_ids:
                        continue
                    value = self.text_cache[nid]
                    if self.text_matches_search(value) and self.param_matches(note):
                        matching.append((vid, nid, note, value))
            matching.sort(key=lambda row: (self.view_name_cache[row[0]].lower(), row[1]))
            table = DataTable()
            table.Columns.Add("NoteId", System.Int64)
            table.Columns.Add("Checked", System.Boolean)
            table.Columns.Add("Header", System.String)
            table.Columns.Add("Body", System.String)
            self.visible_note_ids = []
            self.note_checkbox_by_id = {}
            self.note_item_by_id = {}
            for vid, nid, note, value in matching:
                if reset_new_checks and nid not in self.known_result_note_ids:
                    self.checked_note_ids.add(nid)
                self.known_result_note_ids.add(nid)
                row = table.NewRow()
                row["NoteId"] = System.Int64(nid)
                row["Checked"] = nid in self.checked_note_ids
                row["Header"] = "{0} | {1} | ID {2}".format(self.view_name_cache[vid], self.get_note_type_name(note), nid)
                row["Body"] = one_line(value, 115) if logical_text(value) else "[Empty Text Note]"
                table.Rows.Add(row)
                self.note_checkbox_by_id[nid] = row
                self.visible_note_ids.append(nid)
            for row_view in table.DefaultView:
                self.note_item_by_id[int(row_view["NoteId"])] = row_view
            self._results_table = table
            table.RowChanged += self.on_result_row_changed
            self.LstNotes.ItemsSource = table.DefaultView
            if old_selected in self.note_item_by_id:
                self.LstNotes.SelectedItem = self.note_item_by_id[old_selected]
            live_ids = set(self.note_by_id)
            self.checked_note_ids.intersection_update(live_ids)
            self.known_result_note_ids.intersection_update(live_ids)
            self.update_notes_summary()
            self.clear_preview("Ready. Select Text Notes, choose an operation, then Preview.")
        except Exception as ex:
            self.LstNotes.ItemsSource = None
            self.visible_note_ids = []
            self.TxtStatus.Text = "Could not refresh results: {0}".format(ex)
            script.get_logger().exception("Result refresh failed")
            return False
        finally:
            self._updating_notes = False
            self.BtnApply.IsEnabled = not self._model_stale
        return True

    def on_result_row_changed(self, sender, args):
        if self._updating_notes or self._updating_note_checkboxes:
            return
        nid = int(args.Row["NoteId"])
        if bool(args.Row["Checked"]):
            self.checked_note_ids.add(nid)
        else:
            self.checked_note_ids.discard(nid)
        self.update_notes_summary()
        self.clear_preview("Selection changed. Preview again before applying.")

    def on_note_checkbox_changed(self, sender, args):
        if self._updating_note_checkboxes:
            return
        nid = int(sender.Tag)
        if sender.IsChecked == True:
            self.checked_note_ids.add(nid)
        else:
            self.checked_note_ids.discard(nid)
        self.update_notes_summary()
        self.clear_preview("Selection changed. Preview again before applying.")

    def on_select_all_notes_click(self, sender, args):
        self._updating_note_checkboxes = True
        for nid in self.visible_note_ids:
            self.checked_note_ids.add(nid)
            chk = self.note_checkbox_by_id.get(nid)
            if chk:
                chk["Checked"] = True
        self._updating_note_checkboxes = False
        self.update_notes_summary()
        self.clear_preview("Visible matching Text Notes selected.")

    def on_clear_notes_click(self, sender, args):
        self._updating_note_checkboxes = True
        for nid in self.visible_note_ids:
            self.checked_note_ids.discard(nid)
            chk = self.note_checkbox_by_id.get(nid)
            if chk:
                chk["Checked"] = False
        self._updating_note_checkboxes = False
        self.update_notes_summary()
        self.clear_preview("Visible matching Text Notes cleared.")

    def update_notes_summary(self):
        checked_visible = sum(1 for nid in self.visible_note_ids if nid in self.checked_note_ids)
        suffixes = []
        if self.ChkSelectionOnly.IsChecked == True:
            suffixes.append("Selection only")
        if self.ChkParamFilter.IsChecked == True:
            pname = self.get_combo_text(self.CmbParamName) or "Param"
            suffixes.append("Filter: {0}".format(pname))
        suffix_str = " ({0})".format(", ".join(suffixes)) if suffixes else ""
        self.TxtNotesSummary.Text = "{0} match(es)   |   {1} checked{2}".format(
            len(self.visible_note_ids), checked_visible, suffix_str
        )

    def on_note_selection_changed(self, sender, args):
        try:
            item = self.LstNotes.SelectedItem
            if item is None:
                self.TxtSelectedNote.Text = "No result selected"
                return
            nid = int(item["NoteId"])
            note = self.note_by_id.get(nid)
            if not note:
                return
            vid = get_id_value(note.OwnerViewId)
            view = self.view_by_id.get(vid)
            vname = view.Name if view else "Unknown View"
            self.TxtSelectedNote.Text = "Selected: {0} | ID {1}".format(vname, nid)
        except Exception:
            pass

    def on_notes_double_click(self, sender, args):
        self.show_selected_note_in_view()

    # ──────────────────────────────────────────────────────────
    # Revit locate / preview in view
    # ──────────────────────────────────────────────────────────
    def selected_result_note_id(self):
        item = self.LstNotes.SelectedItem
        if item is None:
            return None
        try:
            return int(item["NoteId"])
        except Exception:
            return None

    def select_result_index(self, index, locate=True):
        count = self.LstNotes.Items.Count
        if count == 0:
            return
        index = max(0, min(index, count - 1))
        self.LstNotes.SelectedIndex = index
        try:
            self.LstNotes.ScrollIntoView(self.LstNotes.SelectedItem)
        except Exception:
            pass
        if locate:
            self.show_selected_note_in_view()

    def show_selected_note_in_view(self):
        nid = self.selected_result_note_id()
        if nid is None:
            forms.alert("Select a Text Note result first.", title="Text Manipulator")
            return

        note = self.note_by_id.get(nid)
        if not note:
            forms.alert("This Text Note is no longer available.", title="Text Manipulator", warn_icon=True)
            return

        try:
            view = doc.GetElement(note.OwnerViewId)
            if not view or view.IsTemplate:
                raise Exception("Owning view is unavailable.")

            # No open transaction is required to activate a view / change UI selection.
            uidoc.ActiveView = view

            ids = List[ElementId]()
            ids.Add(note.Id)
            uidoc.Selection.SetElementIds(ids)
            uidoc.ShowElements(note.Id)
            try:
                uidoc.RefreshActiveView()
            except Exception:
                pass

            self.TxtStatus.Text = "Located Text Note ID {0} in view: {1}".format(nid, view.Name)
            self.TxtStatus.Foreground = self._brush("#A6E3A1")
        except Exception as ex:
            self.TxtStatus.Text = "Could not show Text Note in view: {0}".format(str(ex))
            self.TxtStatus.Foreground = self._brush("#F38BA8")

    def on_show_in_view_click(self, sender, args):
        self.show_selected_note_in_view()

    def on_previous_click(self, sender, args):
        if self.LstNotes.Items.Count == 0:
            return
        idx = self.LstNotes.SelectedIndex
        if idx <= 0:
            idx = self.LstNotes.Items.Count - 1
        else:
            idx -= 1
        self.select_result_index(idx, locate=True)

    def on_next_click(self, sender, args):
        if self.LstNotes.Items.Count == 0:
            return
        idx = self.LstNotes.SelectedIndex
        if idx < 0 or idx >= self.LstNotes.Items.Count - 1:
            idx = 0
        else:
            idx += 1
        self.select_result_index(idx, locate=True)

    # ──────────────────────────────────────────────────────────
    # Operations / Preview
    # ──────────────────────────────────────────────────────────
    def get_operation(self):
        return self.get_combo_text(self.CmbOperation) or "Find & Replace"

    def on_operation_changed(self, sender, args):
        self.update_operation_inputs()
        self.clear_preview("Operation changed. Preview before applying.")

    def on_operation_input_changed(self, sender, args):
        self.clear_preview("Operation settings changed. Preview before applying.")

    def update_operation_inputs(self):
        op = self.get_operation()

        # Defaults
        self.LblOpFind.Visibility = Visibility.Collapsed
        self.TxtOpFind.Visibility = Visibility.Collapsed
        self.LblOpReplace.Visibility = Visibility.Collapsed
        self.TxtOpReplace.Visibility = Visibility.Collapsed
        self.OpOptionsPanel.Visibility = Visibility.Collapsed

        if op == "Find & Replace":
            self.LblOpFind.Text = "Find"
            self.LblOpFind.Visibility = Visibility.Visible
            self.TxtOpFind.Visibility = Visibility.Visible
            self.LblOpReplace.Text = "Replace with"
            self.LblOpReplace.Visibility = Visibility.Visible
            self.TxtOpReplace.Visibility = Visibility.Visible
            self.OpOptionsPanel.Visibility = Visibility.Visible
        elif op == "Remove Text":
            self.LblOpFind.Text = "Text to remove"
            self.LblOpFind.Visibility = Visibility.Visible
            self.TxtOpFind.Visibility = Visibility.Visible
            self.OpOptionsPanel.Visibility = Visibility.Visible
        elif op == "Add Prefix":
            self.LblOpFind.Text = "Prefix"
            self.LblOpFind.Visibility = Visibility.Visible
            self.TxtOpFind.Visibility = Visibility.Visible
        elif op == "Add Suffix":
            self.LblOpFind.Text = "Suffix"
            self.LblOpFind.Visibility = Visibility.Visible
            self.TxtOpFind.Visibility = Visibility.Visible

        # Whole text has meaning only for Find/Replace and Remove.
        self.ChkOpWhole.Visibility = Visibility.Visible if op in ("Find & Replace", "Remove Text") else Visibility.Collapsed
        self.ChkOpCase.Visibility = Visibility.Visible if op in ("Find & Replace", "Remove Text") else Visibility.Collapsed

        if op == "Delete Text Note":
            self.TxtOperationHint.Text = "Deletes the checked Revit TextNote elements. A confirmation is required."
            self.TxtOperationHint.Foreground = self._brush("#F38BA8")
        elif op in ("UPPERCASE", "lowercase", "Title Case", "Trim Spaces", "Clean Multiple Spaces"):
            self.TxtOperationHint.Text = "No text input is required for this operation."
            self.TxtOperationHint.Foreground = self._brush("#6C7086")
        else:
            self.TxtOperationHint.Text = "Operation applies only to checked matching Text Notes."
            self.TxtOperationHint.Foreground = self._brush("#6C7086")

    def validate_operation(self):
        op = self.get_operation()
        arg1 = self.TxtOpFind.Text or ""
        if op in ("Find & Replace", "Remove Text") and not arg1:
            return False, "Enter text to find/remove."
        if op in ("Add Prefix", "Add Suffix") and not arg1:
            return False, "Enter the prefix/suffix text."
        return True, ""

    def transform_text(self, value):
        value = logical_text(value)
        op = self.get_operation()
        find_text = normalize_breaks(self.TxtOpFind.Text or "")
        replace_text = normalize_breaks(self.TxtOpReplace.Text or "")
        case_sensitive = self.ChkOpCase.IsChecked == True
        whole = self.ChkOpWhole.IsChecked == True

        if op == "Delete Text Note":
            return None
        if op == "UPPERCASE":
            return value.upper()
        if op == "lowercase":
            return value.lower()
        if op == "Title Case":
            return value.title()
        if op == "Trim Spaces":
            return value.strip(" \t")
        if op == "Clean Multiple Spaces":
            # Preserve line breaks; collapse repeated spaces/tabs inside each line.
            return "".join(part if part in ("\r", "\v") else re.sub(r"[ \t]+", " ", part).strip(" \t") for part in re.split(r"([\r\v])", value))
        if op == "Add Prefix":
            return find_text + value
        if op == "Add Suffix":
            return value + find_text

        if op == "Find & Replace":
            if whole:
                if case_sensitive:
                    return replace_text if value == find_text else value
                return replace_text if value.lower() == find_text.lower() else value
            if case_sensitive:
                return value.replace(find_text, replace_text)
            return ci_replace(value, find_text, replace_text)

        if op == "Remove Text":
            if whole:
                if case_sensitive:
                    return "" if value == find_text else value
                return "" if value.lower() == find_text.lower() else value
            if case_sensitive:
                return value.replace(find_text, "")
            return ci_remove(value, find_text)

        return value

    def get_checked_visible_notes(self):
        result = []
        visible = set(self.visible_note_ids)
        for nid in self.checked_note_ids:
            if nid in visible:
                note = self.note_by_id.get(nid)
                if note:
                    result.append(note)
        result.sort(key=lambda n: get_id_value(n.Id) or 0)
        return result

    def build_preview(self):
        valid, msg = self.validate_operation()
        if not valid:
            return False, msg, []

        notes = self.get_checked_visible_notes()
        if not notes:
            return False, "Select at least one matching Text Note.", []

        op = self.get_operation()
        changes = []
        for note in notes:
            nid = get_id_value(note.Id)
            vid = get_id_value(note.OwnerViewId)
            view = self.view_by_id.get(vid)
            try:
                vname = view.Name
            except Exception:
                vname = "Unknown View"
            old = logical_text(safe_text(note))
            new = self.transform_text(safe_text(note))

            if op == "Delete Text Note":
                changes.append((nid, vid, vname, note, old, None))
            elif new != old:
                changes.append((nid, vid, vname, note, old, new))

        if not changes:
            return False, "The selected operation would not change any checked Text Notes.", []
        return True, "", changes

    def on_preview_click(self, sender, args):
        ok, msg, changes = self.build_preview()
        if not ok:
            self.TxtPreview.Text = "⚠ " + msg
            self.TxtPreview.Foreground = self._brush("#FAB387")
            self.preview_changes = []
            return

        self.preview_changes = changes
        op = self.get_operation()
        lines = []
        limit = 40
        for nid, vid, vname, note, old, new in changes[:limit]:
            if op == "Delete Text Note":
                lines.append("{0} | ID {1}\n  {2}\n  → [DELETE TEXT NOTE]".format(
                    vname, nid, one_line(old, 100)
                ))
            else:
                lines.append("{0} | ID {1}\n  {2}\n  → {3}".format(
                    vname, nid, one_line(old, 100), one_line(new, 100)
                ))

        if len(changes) > limit:
            lines.append("... and {0} more change(s)".format(len(changes) - limit))

        self.TxtPreview.Text = "Preview: {0} change(s)\n\n".format(len(changes)) + "\n\n".join(lines)
        self.TxtPreview.Foreground = self._brush("#89DCEB")
        self.TxtStatus.Text = "Preview generated. No Revit changes have been made yet."
        self.TxtStatus.Foreground = self._brush("#89DCEB")

    def clear_preview(self, status_text=None):
        self.preview_changes = []
        self.TxtPreview.Text = status_text or "Ready."
        self.TxtPreview.Foreground = self._brush("#A6ADC8")

    # ──────────────────────────────────────────────────────────
    # Apply
    # ──────────────────────────────────────────────────────────
    def on_apply_click(self, sender, args):
        if self._model_stale:
            forms.alert("Close and reopen the tool to reload the committed model changes.")
            return
        if self._filter_timer.IsEnabled:
            self.refresh_notes_list(reset_new_checks=True)
        # Always rebuild preview from live/current settings so Apply cannot use stale state.
        ok, msg, changes = self.build_preview()
        if not ok:
            self.TxtPreview.Text = "⚠ " + msg
            self.TxtPreview.Foreground = self._brush("#FAB387")
            return

        op = self.get_operation()
        view_ids = set(row[1] for row in changes)
        if op == "Delete Text Note":
            confirm_msg = (
                "You are about to permanently delete {0} Text Note(s) from {1} view(s).\n\n"
                "This action will be performed inside one Revit transaction.\n\n"
                "Delete these Text Notes?"
            ).format(len(changes), len(view_ids))
            confirmed = forms.alert(confirm_msg, title="Delete Text Notes", yes=True, no=True, warn_icon=True)
        else:
            confirm_msg = (
                "Operation: {0}\n"
                "Text Notes to modify: {1}\n"
                "Views affected: {2}\n\n"
                "Apply these changes?"
            ).format(op, len(changes), len(view_ids))
            confirmed = forms.alert(confirm_msg, title="Apply Text Manipulation", yes=True, no=True)

        if not confirmed:
            return

        changed_ids = set()
        deleted_ids = set()
        failures = []
        transaction = Transaction(doc, "Text Manipulator - {0}".format(op))
        committed = False
        try:
            if transaction.Start() != TransactionStatus.Started:
                raise Exception("Could not start transaction.")
            for nid, vid, vname, note, old, new in changes:
                sub = SubTransaction(doc)
                try:
                    sub.Start()
                    if op == "Delete Text Note":
                        removed = [get_id_value(eid) for eid in doc.Delete(note.Id)]
                    else:
                        write_formatted_text(note, new, op)
                    if sub.Commit() != TransactionStatus.Committed:
                        raise Exception("Element changes were not committed.")
                    changed_ids.add(nid)
                    if op == "Delete Text Note":
                        deleted_ids.update(removed)
                except Exception as ex:
                    if sub.GetStatus() == TransactionStatus.Started:
                        sub.RollBack()
                    failures.append("ID {0}: {1}".format(nid, ex))
                finally:
                    sub.Dispose()
            options = transaction.GetFailureHandlingOptions()
            options.SetForcedModalHandling(True)
            options.SetClearAfterRollback(True)
            transaction.SetFailureHandlingOptions(options)
            status = transaction.Commit()
            committed = status == TransactionStatus.Committed
            if not committed:
                raise Exception("Transaction status: {0}. Changes were not confirmed.".format(status))
        except Exception as ex:
            if transaction.GetStatus() == TransactionStatus.Started:
                transaction.RollBack()
            self.TxtStatus.Text = "Changes not committed: {0}".format(ex)
            self.TxtStatus.Foreground = self._brush("#F38BA8")
            self.TxtPreview.Text = self.TxtStatus.Text
            return
        finally:
            transaction.Dispose()

        # Transaction has committed. UI failures must never claim a rollback.
        try:
            if deleted_ids:
                selected_views = self.get_checked_view_ids()
                old_groups = {}
                for nid, item in self.note_by_id.items():
                    if nid not in deleted_ids:
                        old_groups.setdefault(get_id_value(item.OwnerViewId), []).append(nid)
                for nid in deleted_ids:
                    self.note_by_id.pop(nid, None)
                    self.text_cache.pop(nid, None)
                    self.param_values.pop(nid, None)
                self.notes = list(self.note_by_id.values())
                self.notes_by_view_id = dict((vid, [self.note_by_id[nid] for nid in ids])
                                             for vid, ids in old_groups.items() if ids)
                self.view_by_id = dict((vid, view) for vid, view in self.view_by_id.items()
                                       if vid in self.notes_by_view_id)
                self.selected_in_revit_ids.difference_update(deleted_ids)
                self.checked_note_ids.difference_update(deleted_ids)
                self.known_result_note_ids.difference_update(deleted_ids)
                self._updating_views = True
                try:
                    self.populate_views()
                    for vid, chk in self.view_checkboxes:
                        chk.IsChecked = vid in selected_views
                finally:
                    self._updating_views = False
                self.update_all_views_checkbox_state()
                self.ChkSelectionOnly.Content = "Selected only ({0})".format(len(self.selected_in_revit_ids))
            else:
                for nid in changed_ids:
                    self.text_cache[nid] = safe_text(self.note_by_id[nid])
                if self.parameters_loaded:
                    self.populate_parameter_names()
            self.TxtProjectSummary.Text = "{0} Text Note(s) found in {1} view(s)".format(len(self.note_by_id), len(self.view_by_id))
            if self.refresh_notes_list(reset_new_checks=False) is False:
                raise Exception("Result list refresh failed.")
            message = "{0} Text Note(s) affected; {1} failed.".format(len(changed_ids), len(failures))
            self.TxtStatus.Text = message
            self.TxtStatus.Foreground = self._brush("#FAB387" if failures else "#A6E3A1")
            self.TxtPreview.Text = message + ("\n\n" + "\n".join(failures) if failures else "")
            for failure in failures:
                script.get_logger().warning(failure)
        except Exception as ex:
            self._model_stale = True
            self.TxtStatus.Text = "Changes committed, but display refresh failed. Close and reopen the tool."
            self.TxtPreview.Text = "{0} note(s) affected. Refresh error: {1}".format(len(changed_ids), ex)
            self.BtnApply.IsEnabled = False
            script.get_logger().exception("Post-commit refresh failed")

    def on_close_click(self, sender, args):
        self.Close()


# ══════════════════════════════════════════════════════════════
# ENTRY POINT
# ══════════════════════════════════════════════════════════════
def main():
    if not doc or not uidoc:
        forms.alert("No active Revit document found.", title="Text Manipulator", warn_icon=True)
        sys.exit()

    if doc.IsFamilyDocument:
        forms.alert(
            "This tool must be run from a project document, not a family document.",
            title="Text Manipulator",
            warn_icon=True
        )
        sys.exit()

    xaml_file = script.get_bundle_file("ui.xaml")
    window = TextManipulatorWindow(xaml_file)

    if not window.notes:
        forms.alert("No Text Notes were found in this project.", title="Text Manipulator")
        sys.exit()

    window.ShowDialog()


if __name__ == "__main__":
    main()
