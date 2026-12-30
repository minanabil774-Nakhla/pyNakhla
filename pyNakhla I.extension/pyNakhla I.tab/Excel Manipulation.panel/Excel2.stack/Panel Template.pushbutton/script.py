# -*- coding: utf-8 -*-
__title__ = "Panel\nTemplate"
__doc__ = """Version = 1.0
Date    = 10.09.2026
Author  = "Mina Nabil Nakhla"
________________________________________________________________

Description:

Assign or batch-apply a selected Panel Schedule Template to selected
Panel Schedule Views or Electrical Equipment.

Compatible with Revit 2023, 2024, 2025, and 2026.
________________________________________________________________

How-To:

1. (Optional) Pre-select Panel Schedules in the Project Browser,
   or select Electrical Equipment in model views, or open a Panel Schedule.
2. Click this button to open the Panel Schedule Template Manager.
3. Choose the target Panel Schedule Template.
4. Filter/search and select the schedules to update.
5. Click "Apply Template to Selected".

________________________________________________________________
Author: Mina Nabil Nakhla"""

import os
import sys
import re
import clr

# ── Revit API Imports ──
from Autodesk.Revit.DB import (
    FilteredElementCollector, Transaction, ElementId,
    BuiltInParameter, BuiltInCategory, FamilyInstance, View
)
from Autodesk.Revit.DB.Electrical import (
    PanelScheduleView, PanelScheduleTemplate, PanelScheduleType
)

# ── pyRevit Imports ──
from pyrevit import revit, forms, script

# ── WPF / Presentation Assemblies ──
clr.AddReference("PresentationFramework")
clr.AddReference("PresentationCore")
clr.AddReference("WindowsBase")

import System
import System.Windows as SW
import System.Windows.Controls as SWC
import System.Windows.Media as SWM
from System.Windows import (
    Thickness, HorizontalAlignment, VerticalAlignment,
    FontWeights, TextWrapping, CornerRadius, Visibility
)
from System.Windows.Controls import (
    TextBlock, Border, StackPanel, CheckBox, ListBoxItem, ComboBoxItem
)

doc   = revit.doc
uidoc = revit.uidoc


# ══════════════════════════════════════════════════════════════
# HELPERS
# ══════════════════════════════════════════════════════════════
def get_id_val(item):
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
    except Exception:
        return None


def brush_from_hex(hex_str):
    """Convert hex string (#RRGGBB or #AARRGGBB) to SolidColorBrush."""
    clean = hex_str.strip().lstrip('#')
    if len(clean) == 6:
        a = 255
        r = int(clean[0:2], 16)
        g = int(clean[2:4], 16)
        b = int(clean[4:6], 16)
    elif len(clean) == 8:
        a = int(clean[0:2], 16)
        r = int(clean[2:4], 16)
        g = int(clean[4:6], 16)
        b = int(clean[6:8], 16)
    else:
        return SWM.Brushes.Gray
    return SWM.SolidColorBrush(SWM.Color.FromArgb(
        System.Convert.ToByte(a),
        System.Convert.ToByte(r),
        System.Convert.ToByte(g),
        System.Convert.ToByte(b)
    ))


def get_schedule_type_string(sched_type):
    """Convert Revit PanelScheduleType enum to readable string."""
    try:
        if sched_type == PanelScheduleType.Branch:
            return "Branch"
        elif sched_type == PanelScheduleType.Switchboard:
            return "Switchboard"
        elif sched_type == PanelScheduleType.Data:
            return "Data"
    except Exception:
        pass
    s = str(sched_type)
    if "." in s:
        s = s.split(".")[-1]
    return s


# ══════════════════════════════════════════════════════════════
# DATA WRAPPERS
# ══════════════════════════════════════════════════════════════
class TemplateItem(object):
    """Wraps a PanelScheduleTemplate."""
    def __init__(self, template):
        self.template = template
        self.id_val = get_id_val(template.Id)
        self.name = template.Name or "Unnamed Template"
        try:
            self.sched_type_enum = template.GetPanelScheduleType()
            self.sched_type_str = get_schedule_type_string(self.sched_type_enum)
        except Exception:
            self.sched_type_enum = None
            self.sched_type_str = "Unknown"

        try:
            self.is_default = bool(template.IsDefault)
        except Exception:
            self.is_default = False

        self.slots_count = "N/A"
        try:
            t_data = template.GetTableData()
            if t_data and hasattr(t_data, "NumberOfSlots"):
                self.slots_count = str(t_data.NumberOfSlots)
        except Exception:
            pass

        def_tag = " (Default)" if self.is_default else ""
        self.display_text = "[{}] {}{}".format(self.sched_type_str, self.name, def_tag)

    def __str__(self):
        return self.display_text


class ScheduleItem(object):
    """Wraps a PanelScheduleView or Electrical Equipment element."""
    def __init__(self, psv=None, panel_elem=None, preselected=False):
        self.psv = psv
        self.panel_elem = panel_elem
        self.is_missing_view = (psv is None)
        self.is_preselected = preselected
        self.is_checked = preselected

        if psv:
            self.id_val = get_id_val(psv.Id)
            self.name = psv.Name or "Unnamed Schedule"
            try:
                t_data = psv.GetTableData()
                if t_data:
                    self.sched_type_str = get_schedule_type_string(t_data.ScheduleType)
                else:
                    self.sched_type_str = "Branch"
            except Exception:
                self.sched_type_str = "Branch"

            # Associated panel
            if not self.panel_elem:
                try:
                    p_id = psv.GetPanel()
                    if p_id and p_id != ElementId.InvalidElementId:
                        self.panel_elem = doc.GetElement(p_id)
                except Exception:
                    self.panel_elem = None

            # Current template
            self.current_template_name = "(None)"
            try:
                tpl_id = psv.GetTemplate()
                if tpl_id and tpl_id != ElementId.InvalidElementId:
                    tpl_elem = doc.GetElement(tpl_id)
                    if tpl_elem:
                        self.current_template_name = tpl_elem.Name
            except Exception:
                pass
        else:
            # Missing view representation for an Electrical Equipment panel
            self.id_val = get_id_val(panel_elem.Id) if panel_elem else 0
            self.name = "(No Schedule View)"
            self.sched_type_str = "Branch"
            self.current_template_name = "Not Created"

        # Panel Name resolution
        self.panel_name = ""
        if self.panel_elem:
            try:
                p_param = self.panel_elem.get_Parameter(BuiltInParameter.RBS_ELEC_PANEL_NAME)
                if p_param and p_param.AsString():
                    self.panel_name = p_param.AsString()
            except Exception:
                pass
            if not self.panel_name:
                try:
                    p2 = self.panel_elem.LookupParameter("Panel Name")
                    if p2 and p2.AsString():
                        self.panel_name = p2.AsString()
                except Exception:
                    pass
            if not self.panel_name:
                try:
                    self.panel_name = self.panel_elem.Name
                except Exception:
                    self.panel_name = "Panel [Id: {}]".format(get_id_val(self.panel_elem.Id))

        # UI elements references
        self.checkbox = None
        self.list_item = None
        self.is_visible = True


# ══════════════════════════════════════════════════════════════
# MAIN WINDOW CLASS
# ══════════════════════════════════════════════════════════════
class PanelTemplateManagerWindow(forms.WPFWindow):
    def __init__(self, xaml_file):
        forms.WPFWindow.__init__(self, xaml_file)

        # Internal state
        self.all_templates = []
        self.filtered_templates = []
        self.all_schedules = []
        self.visible_schedules = []
        self.current_type_filter = "All"  # "All", "Branch", "Switchboard", "Data"

        # Theme Brushes
        self.brush_badge_branch = brush_from_hex("#89B4FA")       # Blue
        self.brush_badge_switchboard = brush_from_hex("#FAB387")  # Peach/Orange
        self.brush_badge_data = brush_from_hex("#CBA6F7")         # Mauve/Purple
        self.brush_badge_unknown = brush_from_hex("#9399B2")      # Gray
        self.brush_badge_noview = brush_from_hex("#F9E2AF")       # Yellow
        self.brush_dark = brush_from_hex("#11111B")
        self.brush_text = brush_from_hex("#CDD6F4")
        self.brush_subtext = brush_from_hex("#A6ADC8")
        self.brush_btn_active = brush_from_hex("#89B4FA")
        self.brush_btn_inactive = brush_from_hex("#313244")

        # Set Document title badge
        try:
            doc_title = doc.Title or "Active Project"
            if len(doc_title) > 28:
                doc_title = doc_title[:25] + "..."
            self.lbl_doc_name.Text = doc_title
        except Exception:
            pass

        # Data collection
        self.collect_templates()
        self.collect_schedules()

        # UI Setup
        self.hook_events()
        self.populate_templates()
        self.refresh_schedules_list()
        self.update_selection_count()
        self.update_target_summary()

    # ──────────────────────────────────────────────────────────
    # DATA COLLECTION
    # ──────────────────────────────────────────────────────────
    def collect_templates(self):
        """Collect all PanelScheduleTemplate elements in the document."""
        self.all_templates = []
        try:
            collector = FilteredElementCollector(doc).OfClass(PanelScheduleTemplate)
            for elem in collector:
                try:
                    tpl_item = TemplateItem(elem)
                    self.all_templates.append(tpl_item)
                except Exception:
                    continue
        except Exception as e:
            forms.alert("Error querying panel schedule templates:\n{}".format(e), warn_icon=True)

        # Sort by type, then name
        self.all_templates.sort(key=lambda x: (x.sched_type_str, x.name.lower()))

    def collect_schedules(self):
        """Collect PanelScheduleViews and selected electrical equipment."""
        self.all_schedules = []

        # 1. Identify pre-selected element IDs
        preselected_ids = {}     # id value -> ElementId
        active_view = uidoc.ActiveView
        if isinstance(active_view, PanelScheduleView):
            preselected_ids[get_id_val(active_view.Id)] = active_view.Id

        try:
            sel = uidoc.Selection.GetElementIds()
            for eid in sel:
                val = get_id_val(eid)
                if val:
                    preselected_ids[val] = eid
        except Exception:
            pass

        # 2. Collect existing PanelScheduleViews
        panels_with_schedule = set()
        try:
            collector = (FilteredElementCollector(doc)
                         .OfClass(PanelScheduleView)
                         .WhereElementIsNotElementType())

            for psv in collector:
                try:
                    # Skip internal template views
                    if hasattr(psv, "IsPanelScheduleTemplate") and psv.IsPanelScheduleTemplate():
                        continue

                    # Check if view or its panel is pre-selected
                    v_id = get_id_val(psv.Id)
                    p_id = get_id_val(psv.GetPanel())
                    if p_id:
                        panels_with_schedule.add(p_id)

                    is_pre = (v_id in preselected_ids or p_id in preselected_ids)
                    sched_item = ScheduleItem(psv=psv, preselected=is_pre)
                    self.all_schedules.append(sched_item)
                except Exception:
                    continue
        except Exception as e:
            forms.alert("Error querying panel schedule views:\n{}".format(e), warn_icon=True)

        # 3. Check if any selected elements are electrical panels without a schedule view
        try:
            for eid_val, eid in preselected_ids.items():
                if eid_val not in panels_with_schedule:
                    elem = doc.GetElement(eid)
                    if isinstance(elem, FamilyInstance):
                        cat = elem.Category
                        if cat and get_id_val(cat.Id) == int(BuiltInCategory.OST_ElectricalEquipment):
                            item = ScheduleItem(psv=None, panel_elem=elem, preselected=True)
                            self.all_schedules.append(item)
        except Exception:
            pass

        # Sort schedules by type then name
        self.all_schedules.sort(key=lambda x: (x.sched_type_str, x.name.lower()))

    # ──────────────────────────────────────────────────────────
    # EVENT HOOKS
    # ──────────────────────────────────────────────────────────
    def hook_events(self):
        # Search & Clear
        self.txt_search.TextChanged += self.on_search_changed
        self.btn_clear_search.Click += self.on_clear_search_click

        # Type Filter Tabs
        self.btn_filter_all.Click += lambda s, e: self.set_type_filter("All")
        self.btn_filter_branch.Click += lambda s, e: self.set_type_filter("Branch")
        self.btn_filter_switchboard.Click += lambda s, e: self.set_type_filter("Switchboard")
        self.btn_filter_data.Click += lambda s, e: self.set_type_filter("Data")

        # Selection Buttons
        self.btn_select_all.Click += self.on_select_all_click
        self.btn_deselect_all.Click += self.on_deselect_all_click
        self.btn_invert.Click += self.on_invert_click

        # Template Selection
        self.cmb_templates.SelectionChanged += self.on_template_selection_changed
        self.chk_filter_compatible.Checked += self.on_filter_compatible_toggled
        self.chk_filter_compatible.Unchecked += self.on_filter_compatible_toggled

        # Actions
        self.btn_apply.Click += self.on_apply_click
        self.btn_close.Click += lambda s, e: self.Close()

    # ──────────────────────────────────────────────────────────
    # TEMPLATE COMBOBOX & DETAILS
    # ──────────────────────────────────────────────────────────
    def populate_templates(self):
        """Populate the templates ComboBox based on compatibility filter."""
        self.cmb_templates.Items.Clear()

        # Determine target types from selected schedules
        checked_types = set()
        for item in self.all_schedules:
            if item.is_checked:
                checked_types.add(item.sched_type_str)

        filter_compat = (self.chk_filter_compatible.IsChecked and len(checked_types) > 0)

        candidates = []
        for tpl in self.all_templates:
            if filter_compat:
                if tpl.sched_type_str in checked_types:
                    candidates.append(tpl)
            else:
                candidates.append(tpl)

        # Fallback if filtered list is empty
        if not candidates and self.all_templates:
            candidates = self.all_templates

        self.filtered_templates = candidates

        selected_idx = 0
        for i, tpl in enumerate(candidates):
            cbi = ComboBoxItem()
            cbi.Content = tpl.display_text
            cbi.Tag = tpl
            self.cmb_templates.Items.Add(cbi)
            # Pre-select default template if found
            if tpl.is_default and selected_idx == 0:
                selected_idx = i

        if self.cmb_templates.Items.Count > 0:
            self.cmb_templates.SelectedIndex = selected_idx
        else:
            self.clear_template_details()

    def on_template_selection_changed(self, sender, args):
        tpl = self.get_selected_template()
        if tpl:
            self.lbl_tpl_name.Text = tpl.name
            self.lbl_tpl_type.Text = tpl.sched_type_str
            self.lbl_tpl_slots.Text = str(tpl.slots_count)
            self.lbl_tpl_default.Text = "Yes" if tpl.is_default else "No"
        else:
            self.clear_template_details()
        self.update_target_summary()

    def clear_template_details(self):
        self.lbl_tpl_name.Text = "-"
        self.lbl_tpl_type.Text = "-"
        self.lbl_tpl_slots.Text = "-"
        self.lbl_tpl_default.Text = "-"

    def get_selected_template(self):
        selected_item = self.cmb_templates.SelectedItem
        if selected_item and hasattr(selected_item, "Tag"):
            return selected_item.Tag
        return None

    def on_filter_compatible_toggled(self, sender, args):
        self.populate_templates()

    # ──────────────────────────────────────────────────────────
    # SCHEDULES LIST RENDERING & FILTERING
    # ──────────────────────────────────────────────────────────
    def set_type_filter(self, filter_name):
        self.current_type_filter = filter_name

        # Update button highlights
        buttons = [
            (self.btn_filter_all, "All"),
            (self.btn_filter_branch, "Branch"),
            (self.btn_filter_switchboard, "Switchboard"),
            (self.btn_filter_data, "Data")
        ]
        for btn, name in buttons:
            if name == filter_name:
                btn.Background = self.brush_btn_active
                btn.Foreground = self.brush_dark
                btn.FontWeight = FontWeights.Bold
            else:
                btn.Background = self.brush_btn_inactive
                btn.Foreground = self.brush_text
                btn.FontWeight = FontWeights.Normal

        self.refresh_schedules_list()

    def on_search_changed(self, sender, args):
        self.refresh_schedules_list()

    def on_clear_search_click(self, sender, args):
        self.txt_search.Text = ""

    def refresh_schedules_list(self):
        """Filter and build WPF UI elements for each schedule."""
        search_query = (self.txt_search.Text or "").strip().lower()
        self.list_schedules.Items.Clear()
        self.visible_schedules = []

        for item in self.all_schedules:
            # 1. Type filter check
            if self.current_type_filter != "All":
                if item.sched_type_str.lower() != self.current_type_filter.lower():
                    item.is_visible = False
                    continue

            # 2. Search query check
            if search_query:
                combined_text = "{} {} {} {}".format(
                    item.name, item.panel_name, item.sched_type_str, item.current_template_name
                ).lower()
                if search_query not in combined_text:
                    item.is_visible = False
                    continue

            item.is_visible = True
            self.visible_schedules.append(item)

            # 3. Create rich UI item
            lbi = self.create_schedule_list_item(item)
            item.list_item = lbi
            self.list_schedules.Items.Add(lbi)

        self.update_selection_count()

    def create_schedule_list_item(self, item):
        """Create a styled ListBoxItem row."""
        lbi = ListBoxItem()
        lbi.Tag = item

        border = Border()
        border.Background = brush_from_hex("#1E1E2E")
        border.CornerRadius = CornerRadius(6)
        border.Padding = Thickness(8, 6, 8, 6)
        border.Margin = Thickness(0, 1, 0, 1)
        border.BorderBrush = brush_from_hex("#313244")
        border.BorderThickness = Thickness(1)

        grid = SWC.Grid()
        col0 = SWC.ColumnDefinition()
        col0.Width = SW.GridLength.Auto
        col1 = SWC.ColumnDefinition()
        col1.Width = SW.GridLength(1.0, SW.GridUnitType.Star)
        col2 = SWC.ColumnDefinition()
        col2.Width = SW.GridLength.Auto

        grid.ColumnDefinitions.Add(col0)
        grid.ColumnDefinitions.Add(col1)
        grid.ColumnDefinitions.Add(col2)

        # Checkbox
        chk = CheckBox()
        chk.IsChecked = item.is_checked
        chk.VerticalAlignment = VerticalAlignment.Center
        chk.Margin = Thickness(0, 0, 10, 0)
        chk.Checked += lambda s, e: self.on_item_check_toggled(item, True)
        chk.Unchecked += lambda s, e: self.on_item_check_toggled(item, False)
        item.checkbox = chk
        SWC.Grid.SetColumn(chk, 0)
        grid.Children.Add(chk)

        # Center Text Stack
        text_stack = StackPanel()
        text_stack.VerticalAlignment = VerticalAlignment.Center

        # Row 1: Schedule View Name
        title_block = TextBlock()
        title_block.Text = item.name
        title_block.FontWeight = FontWeights.SemiBold
        title_block.FontSize = 12
        title_block.Foreground = self.brush_text
        text_stack.Children.Add(title_block)

        # Row 2: Panel Details
        sub_text = TextBlock()
        panel_desc = "Panel: {}".format(item.panel_name) if item.panel_name else "No Panel Associated"
        sub_text.Text = "{} | Current Template: {}".format(panel_desc, item.current_template_name)
        sub_text.FontSize = 10
        sub_text.Foreground = self.brush_subtext
        sub_text.Margin = Thickness(0, 2, 0, 0)
        text_stack.Children.Add(sub_text)

        SWC.Grid.SetColumn(text_stack, 1)
        grid.Children.Add(text_stack)

        # Right Badges Stack
        badge_stack = StackPanel()
        badge_stack.Orientation = SWC.Orientation.Horizontal
        badge_stack.VerticalAlignment = VerticalAlignment.Center

        # Type Badge
        type_badge = Border()
        type_badge.CornerRadius = CornerRadius(4)
        type_badge.Padding = Thickness(6, 2, 6, 2)
        type_badge.Margin = Thickness(4, 0, 0, 0)

        badge_text = TextBlock()
        badge_text.FontSize = 9
        badge_text.FontWeight = FontWeights.Bold
        badge_text.Foreground = self.brush_dark

        if item.sched_type_str == "Branch":
            type_badge.Background = self.brush_badge_branch
            badge_text.Text = "BRANCH"
        elif item.sched_type_str == "Switchboard":
            type_badge.Background = self.brush_badge_switchboard
            badge_text.Text = "SWITCHBOARD"
        elif item.sched_type_str == "Data":
            type_badge.Background = self.brush_badge_data
            badge_text.Text = "DATA"
        else:
            type_badge.Background = self.brush_badge_unknown
            badge_text.Text = item.sched_type_str.upper()

        type_badge.Child = badge_text
        badge_stack.Children.Add(type_badge)

        # Missing View Badge (if applicable)
        if item.is_missing_view:
            noview_badge = Border()
            noview_badge.CornerRadius = CornerRadius(4)
            noview_badge.Padding = Thickness(5, 2, 5, 2)
            noview_badge.Margin = Thickness(4, 0, 0, 0)
            noview_badge.Background = self.brush_badge_noview

            noview_text = TextBlock()
            noview_text.Text = "NEW SCHEDULE"
            noview_text.FontSize = 9
            noview_text.FontWeight = FontWeights.Bold
            noview_text.Foreground = self.brush_dark
            noview_badge.Child = noview_text
            badge_stack.Children.Add(noview_badge)

        SWC.Grid.SetColumn(badge_stack, 2)
        grid.Children.Add(badge_stack)

        border.Child = grid
        lbi.Content = border

        # Clicking row toggles checkbox
        lbi.PreviewMouseLeftButtonDown += lambda s, e: self.on_list_item_clicked(item, e)

        return lbi

    def on_list_item_clicked(self, item, event_args):
        # If clicked directly on the checkbox, let the checkbox handle it
        if isinstance(event_args.OriginalSource, SWC.CheckBox):
            return
        if item.checkbox:
            item.checkbox.IsChecked = not item.checkbox.IsChecked

    def on_item_check_toggled(self, item, is_checked):
        item.is_checked = is_checked
        self.update_selection_count()
        self.update_target_summary()

    # ──────────────────────────────────────────────────────────
    # SELECTION HELPERS
    # ──────────────────────────────────────────────────────────
    def on_select_all_click(self, sender, args):
        for item in self.visible_schedules:
            item.is_checked = True
            if item.checkbox:
                item.checkbox.IsChecked = True
        self.update_selection_count()
        self.update_target_summary()

    def on_deselect_all_click(self, sender, args):
        for item in self.visible_schedules:
            item.is_checked = False
            if item.checkbox:
                item.checkbox.IsChecked = False
        self.update_selection_count()
        self.update_target_summary()

    def on_invert_click(self, sender, args):
        for item in self.visible_schedules:
            item.is_checked = not item.is_checked
            if item.checkbox:
                item.checkbox.IsChecked = item.is_checked
        self.update_selection_count()
        self.update_target_summary()

    def update_selection_count(self):
        checked_count = sum(1 for x in self.all_schedules if x.is_checked)
        vis_count = len(self.visible_schedules)
        total_count = len(self.all_schedules)
        self.lbl_selection_count.Text = "{} selected ({} visible / {} total)".format(
            checked_count, vis_count, total_count
        )

    def update_target_summary(self):
        checked_items = [x for x in self.all_schedules if x.is_checked]
        tpl = self.get_selected_template()
        if not checked_items:
            self.lbl_target_summary.Text = "No schedules selected. Check one or more schedules on the left."
            return

        if not tpl:
            self.lbl_target_summary.Text = "{} schedule(s) selected. Please choose a target template above.".format(
                len(checked_items)
            )
            return

        # Check compatibility counts
        matching = sum(1 for x in checked_items if x.sched_type_str == tpl.sched_type_str)
        mismatched = len(checked_items) - matching

        if mismatched == 0:
            self.lbl_target_summary.Text = "Will apply template '{}' to all {} selected schedule(s).".format(
                tpl.name, len(checked_items)
            )
        else:
            self.lbl_target_summary.Text = (
                "Will apply template '{}' to {} matching schedule(s). "
                "({} mismatched type schedule(s) will be skipped)".format(
                    tpl.name, matching, mismatched
                )
            )

    # ──────────────────────────────────────────────────────────
    # APPLY TRANSACTION
    # ──────────────────────────────────────────────────────────
    def on_apply_click(self, sender, args):
        """Execute template assignment inside a Revit Transaction."""
        checked_items = [x for x in self.all_schedules if x.is_checked]
        if not checked_items:
            forms.alert("Please select at least one panel schedule or electrical panel from the list.",
                        title="Panel Template", warn_icon=True)
            return

        target_tpl = self.get_selected_template()
        if not target_tpl:
            forms.alert("Please select a target Panel Schedule Template.",
                        title="Panel Template", warn_icon=True)
            return

        skip_incompatible = bool(self.chk_skip_incompatible.IsChecked)
        create_missing = bool(self.chk_create_missing.IsChecked)
        refresh_view = bool(self.chk_refresh_view.IsChecked)

        # Pre-check compatibility
        incompatible_items = [x for x in checked_items if x.sched_type_str != target_tpl.sched_type_str]
        if incompatible_items and not skip_incompatible:
            forms.alert(
                "Selected template '{}' ({}) is incompatible with {} selected schedule(s) of different type.\n\n"
                "Enable 'Skip schedules of mismatched type' to proceed with matching items.".format(
                    target_tpl.name, target_tpl.sched_type_str, len(incompatible_items)
                ),
                title="Template Incompatibility", warn_icon=True
            )
            return

        matching_items = [x for x in checked_items if x.sched_type_str == target_tpl.sched_type_str]
        if not matching_items:
            forms.alert(
                "None of the selected schedules match the type of template '{}' ({}).\n\n"
                "Please select compatible schedules or choose a matching template.".format(
                    target_tpl.name, target_tpl.sched_type_str
                ),
                title="No Compatible Schedules", warn_icon=True
            )
            return

        # Confirm if applying to a large set
        if len(matching_items) > 10:
            if not forms.alert(
                "Apply template '{}' to {} panel schedule(s)?".format(
                    target_tpl.name, len(matching_items)
                ),
                title="Confirm Batch Apply", ok=False, yes=True, no=True
            ):
                return

        # ── EXECUTION TRANSACTION ──
        updated_schedules = []
        created_schedules = []
        skipped_items = []
        failed_items = []

        t = Transaction(doc, "Apply Panel Schedule Template")
        t.Start()
        try:
            for item in checked_items:
                # Case 1: Missing view (Electrical Equipment without schedule)
                if item.is_missing_view:
                    if create_missing and item.panel_elem:
                        try:
                            # Create new panel schedule view with template
                            new_view = PanelScheduleView.CreateInstanceView(
                                doc, target_tpl.template.Id, item.panel_elem.Id
                            )
                            if new_view:
                                created_schedules.append(item.panel_name or "Panel")
                        except Exception as ce:
                            failed_items.append((item.panel_name or "Panel", str(ce)))
                    else:
                        skipped_items.append((item.panel_name or "Panel", "No schedule view exists"))
                    continue

                # Case 2: Incompatible schedule type
                if item.sched_type_str != target_tpl.sched_type_str:
                    skipped_items.append((
                        item.name,
                        "Type mismatch (Schedule is {}, Template is {})".format(
                            item.sched_type_str, target_tpl.sched_type_str
                        )
                    ))
                    continue

                # Case 3: Apply template to existing PanelScheduleView
                try:
                    item.psv.GenerateInstanceFromTemplate(target_tpl.template.Id)
                    item.current_template_name = target_tpl.name
                    updated_schedules.append(item.name)
                except Exception as ue:
                    failed_items.append((item.name, str(ue)))

            t.Commit()
        except Exception as te:
            if t.HasStarted():
                t.RollBack()
            forms.alert("Transaction aborted due to an error:\n{}".format(te),
                        title="Transaction Error", warn_icon=True)
            return

        # Refresh active view if requested
        if refresh_view:
            try:
                active_v = uidoc.ActiveView
                if isinstance(active_v, PanelScheduleView):
                    uidoc.RefreshActiveView()
            except Exception:
                pass

        # Update status & feedback
        total_ok = len(updated_schedules) + len(created_schedules)
        self.lbl_status.Text = "Applied '{}': {} updated, {} created, {} skipped, {} failed.".format(
            target_tpl.name, len(updated_schedules), len(created_schedules),
            len(skipped_items), len(failed_items)
        )

        # Refresh UI list to show new templates
        self.refresh_schedules_list()
        self.update_target_summary()

        # Build rich summary message
        msg_lines = [
            "Successfully applied template '{}'".format(target_tpl.name),
            "──────────────────────────────────────────",
            "• Updated Schedules: {}".format(len(updated_schedules)),
        ]
        if created_schedules:
            msg_lines.append("• Created Schedules: {}".format(len(created_schedules)))
        if skipped_items:
            msg_lines.append("• Skipped (Mismatched): {}".format(len(skipped_items)))
        if failed_items:
            msg_lines.append("• Errors: {}".format(len(failed_items)))

        if failed_items:
            msg_lines.append("\nError Details:")
            for fname, ferr in failed_items[:5]:
                msg_lines.append(" - {}: {}".format(fname, ferr))

        forms.alert("\n".join(msg_lines), title="Panel Template Applied", warn_icon=(len(failed_items) > 0))


# ══════════════════════════════════════════════════════════════
# ENTRY POINT
# ══════════════════════════════════════════════════════════════
def main():
    if doc.IsFamilyDocument:
        forms.alert("This tool must be run in a project document, not a family document.",
                    title="Panel Template", warn_icon=True)
        return

    # Check if any PanelScheduleTemplate exists
    tpl_count = FilteredElementCollector(doc).OfClass(PanelScheduleTemplate).GetElementCount()
    if tpl_count == 0:
        forms.alert(
            "No Panel Schedule Templates found in this project.\n\n"
            "Please create or load panel schedule templates via Manage > Panel Schedule Templates first.",
            title="Panel Template", warn_icon=True
        )
        return

    # Locate ui.xaml
    script_dir = os.path.dirname(__file__)
    xaml_path = os.path.join(script_dir, "ui.xaml")
    if not os.path.exists(xaml_path):
        forms.alert("Could not locate ui.xaml at:\n{}".format(xaml_path),
                    title="Panel Template", warn_icon=True)
        return

    # Show window
    window = PanelTemplateManagerWindow(xaml_path)
    window.ShowDialog()


if __name__ == "__main__":
    main()
