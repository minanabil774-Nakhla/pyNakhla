# -*- coding: utf-8 -*-
"""Create and modify native Revit schedules through one reviewed workflow."""

from __future__ import print_function

import os
import sys
import datetime
import traceback

from Autodesk.Revit import DB
from pyrevit import forms, revit, script
from System.Windows import Thickness
from System.Windows.Controls import CheckBox
from System.Windows.Media import BrushConverter


SCRIPT_DIR = os.path.dirname(__file__)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from schedule_core import (
    BUILTIN_PRESET_NAMES,
    MAX_FILTERS,
    MAX_SORTS,
    VALUELESS_FILTERS,
    DefinitionDraft,
    FilterDraft,
    Preset,
    ScheduleDraft,
    SortDraft,
    apply_custom_preset,
    build_builtin_preset,
    change_summary,
    delete_preset_file,
    deserialize_presets,
    get_presets_directory,
    load_presets_from_directory,
    make_custom_preset,
    safe_text,
    save_preset_to_file,
    serialize_presets,
    unique_schedule_name,
    validate_schedule_draft,
    validate_definition,
)
from schedule_revit import (
    KIND_CHOICES,
    TEMPLATE_POLICY_CHOICES,
    Choice,
    apply_schedule_draft,
    apply_schedule_drafts,
    default_key_parameter_name,
    default_schedule_name,
    describe_filter_reference,
    existing_schedule_names,
    format_internal_length,
    get_category_choices,
    get_schedule_targets,
    get_text_type_choices,
    id_value,
    parse_internal_length,
    probe_create,
    probe_embedded_existing,
    read_schedule,
    template_info,
)
from schedule_service import choice_by_key, resolve_definition


__title__ = "Schedule\nBuilder"
__author__ = "MyTools"
__doc__ = (
    "Create and modify native Revit schedules with searchable fields, filters, "
    "sorting/grouping, formatting, appearance controls, and reusable presets."
)


doc = revit.doc
uidoc = revit.uidoc
logger = script.get_logger()

DEBUG_LOG_DIR = os.path.join(
    os.environ.get("LOCALAPPDATA", SCRIPT_DIR), "pyRevit", "ScheduleBuilder"
)
DEBUG_LOG_PATH = os.path.join(DEBUG_LOG_DIR, "schedule_builder_debug.log")


def _write_debug_log(action, error, context=None):
    """Append a bounded diagnostic record and return the log path."""
    try:
        if not os.path.isdir(DEBUG_LOG_DIR):
            os.makedirs(DEBUG_LOG_DIR)
        if os.path.isfile(DEBUG_LOG_PATH) and os.path.getsize(DEBUG_LOG_PATH) > 1048576:
            previous = DEBUG_LOG_PATH + ".1"
            if os.path.isfile(previous):
                os.remove(previous)
            os.rename(DEBUG_LOG_PATH, previous)
        lines = [
            "=" * 78,
            "UTC: {}Z".format(datetime.datetime.utcnow().isoformat()),
            "Action: {}".format(safe_text(action)),
            "Error type: {}".format(type(error).__name__),
            "Error: {}".format(safe_text(error)),
        ]
        for key, value in sorted((context or {}).items()):
            lines.append("{}: {}".format(key, safe_text(value)))
        lines.extend(("Traceback:", traceback.format_exc(), ""))
        payload = "\n".join(lines)
        with open(DEBUG_LOG_PATH, "ab") as stream:
            stream.write(payload.encode("utf-8", "replace"))
        return DEBUG_LOG_PATH
    except Exception:
        return ""


def _error_context(draft=None, preset=None, extra=None):
    application = getattr(doc, "Application", None)
    context = {
        "Revit version": safe_text(getattr(application, "VersionNumber", "Unknown")),
        "Document": safe_text(getattr(doc, "Title", "Unknown")),
    }
    if draft is not None:
        context.update(
            {
                "Schedule": draft.name,
                "Mode": draft.mode,
                "Schedule type": draft.kind,
                "Category": draft.category_name or draft.category_key,
            }
        )
    if preset is not None:
        context.update(
            {
                "Preset": preset.name,
                "Preset type": preset.kind,
                "Preset category": preset.category_name or preset.category_key,
            }
        )
    context.update(extra or {})
    return context


def _report_exception(action, error, draft=None, preset=None, extra=None):
    logger.exception(action)
    context = _error_context(draft=draft, preset=preset, extra=extra)
    for label, attribute in (
        ("Failed schedule", "schedule_name"),
        ("Failed schedule type", "kind"),
        ("Failed category", "category"),
        ("Failure stage", "stage"),
    ):
        value = getattr(error, attribute, None)
        if value:
            context[label] = value
    log_path = _write_debug_log(action, error, context)
    stage = safe_text(getattr(error, "stage", ""))
    message = ["{} failed.".format(action)]
    if stage:
        message.append("Stage: {}".format(stage))
    message.append("Details: {}".format(safe_text(error)))
    if log_path:
        message.append("Debug log: {}".format(log_path))
    return "\n\n".join(message)


class ScheduleBuilderWindow(forms.WPFWindow):
    def __init__(self):
        self.loading = True
        self.reviewed = False
        self.result_view = None
        self.draft = None
        self.original = None
        self.available_primary = []
        self.available_embedded = []
        self.embedded_choices = []
        self.probe_warnings = []
        self.preset_warnings = []
        self.preset_checks = []
        self.targets = get_schedule_targets(doc)
        self.text_types = get_text_type_choices(doc)
        self.custom_presets, config_warning = self._load_custom_presets()
        self.config_warning = config_warning

        forms.WPFWindow.__init__(
            self, os.path.join(SCRIPT_DIR, "ScheduleBuilder.xaml")
        )

        self._setup_static_controls()
        self._choose_initial_workflow()
        self.loading = False
        if self.edit_radio.IsChecked:
            self._load_selected_target()
        else:
            self._load_create_kind(reset_name=True)
        if self.config_warning:
            self._set_status(self.config_warning, warning=True)

    # ------------------------------------------------------------------
    # General setup and state helpers

    def _setup_static_controls(self):
        self.kind_combo.ItemsSource = [Choice(label, key) for label, key in KIND_CHOICES]
        self.target_combo.ItemsSource = self.targets
        self.template_policy_combo.ItemsSource = [
            Choice(label, key) for label, key in TEMPLATE_POLICY_CHOICES
        ]
        self.definition_combo.ItemsSource = ["Primary"]
        self.field_alignment_combo.ItemsSource = ["Left", "Center", "Right"]
        self.field_orientation_combo.ItemsSource = ["Horizontal", "Vertical"]
        self.field_display_combo.ItemsSource = ["Standard", "Totals", "Min", "Max", "MinMax"]
        self.sort_order_combo.ItemsSource = ["Ascending", "Descending"]
        self.title_text_combo.ItemsSource = self.text_types
        self.header_text_combo.ItemsSource = self.text_types
        self.body_text_combo.ItemsSource = self.text_types
        self.sort_order_combo.SelectedIndex = 0
        self.field_alignment_combo.SelectedIndex = 0
        self.field_orientation_combo.SelectedIndex = 0
        self.field_display_combo.SelectedIndex = 0
        self.definition_combo.SelectedIndex = 0
        self.template_policy_combo.SelectedIndex = 0

    def _choose_initial_workflow(self):
        active = uidoc.ActiveView
        active_target = None
        for target in self.targets:
            if id_value(target.schedule.Id) == id_value(active.Id):
                active_target = target
                break
        if active_target is not None:
            self.edit_radio.IsChecked = True
            self.target_combo.SelectedItem = active_target
        else:
            self.create_radio.IsChecked = True
            if self.targets:
                first_supported = next((item for item in self.targets if item.supported), None)
                self.target_combo.SelectedItem = first_supported
            self.kind_combo.SelectedIndex = 0

    def _load_custom_presets(self):
        directory = get_presets_directory()
        presets, warning = load_presets_from_directory(directory)
        if not presets:
            # Check legacy pyRevit config for migration
            try:
                config = script.get_config("schedule_builder")
                raw = safe_text(getattr(config, "custom_presets_json", ""))
                legacy_presets, _ = deserialize_presets(raw)
                if legacy_presets:
                    for p in legacy_presets:
                        save_preset_to_file(p, directory)
                    presets, warning = load_presets_from_directory(directory)
            except Exception:
                pass
        return presets, warning

    def _save_custom_presets(self):
        directory = get_presets_directory()
        for preset in self.custom_presets:
            save_preset_to_file(preset, directory)

    def _set_status(self, message, warning=False):
        prefix = "Warning: " if warning else ""
        self.status_text.Text = "{}{}".format(prefix, safe_text(message))
        converter = BrushConverter()
        if warning:
            self.status_border.Background = converter.ConvertFromString("#FFF4E5")
            self.status_border.BorderBrush = converter.ConvertFromString("#E8B25B")
            self.status_text.Foreground = converter.ConvertFromString("#7A4A00")
        else:
            self.status_border.Background = converter.ConvertFromString("#EAF2F8")
            self.status_border.BorderBrush = converter.ConvertFromString("#B8CBDD")
            self.status_text.Foreground = converter.ConvertFromString("#29465B")

    def _mark_dirty(self, message="Changes are not reviewed yet"):
        if self.loading:
            return
        self.reviewed = False
        self.apply_button.IsEnabled = False
        self._set_status(message)

    def _selected_choice_by_key(self, combo, key):
        for item in list(combo.ItemsSource or []):
            if getattr(item, "key", None) == key:
                combo.SelectedItem = item
                return item
        return None

    def _current_definition(self):
        if (
            self.definition_combo.SelectedIndex == 1
            and self.draft is not None
            and self.draft.embedded_enabled
            and self.draft.embedded is not None
        ):
            return self.draft.embedded
        return self.draft.primary if self.draft is not None else None

    def _current_available_fields(self):
        if self.definition_combo.SelectedIndex == 1:
            return self.available_embedded
        return self.available_primary

    def _set_definition_choices(self):
        selected = self.definition_combo.SelectedIndex
        values = ["Primary"]
        if self.draft is not None and self.draft.embedded_enabled:
            values.append("Embedded")
        self.definition_combo.ItemsSource = values
        self.definition_combo.SelectedIndex = min(max(selected, 0), len(values) - 1)

    def _sync_identity_from_controls(self):
        if self.draft is None:
            return
        self.draft.name = safe_text(self.name_box.Text).strip()
        self.draft.key_parameter_name = safe_text(self.key_name_box.Text).strip()
        policy = self.template_policy_combo.SelectedItem
        if policy is not None:
            self.draft.template_policy = policy.key

    def _update_target_context(self):
        if self.draft is None:
            self.target_context_text.Text = "Choose a schedule target to continue."
            self.workflow_summary_text.Text = "1 Target   2 Configure   3 Review"
            return
        mode = "CREATE" if self.draft.mode == "create" else "EDIT"
        kind = next(
            (
                label
                for label, key in KIND_CHOICES
                if key == self.draft.kind
            ),
            self.draft.kind,
        )
        category = self.draft.category_name or self.draft.category_key
        self.target_context_text.Text = "{} | {} | {}".format(
            self.draft.name or "Unnamed schedule", kind, category
        )
        self.workflow_summary_text.Text = "{}   |   {}   |   {}".format(
            mode, kind, category
        )

    # ------------------------------------------------------------------
    # Create/edit workflow

    def workflow_changed(self, sender, args):
        if self.loading or not hasattr(self, "target_combo"):
            return
        self.loading = True
        try:
            if self.edit_radio.IsChecked:
                self._load_selected_target()
            else:
                if self.kind_combo.SelectedItem is None:
                    self.kind_combo.SelectedIndex = 0
                self._load_create_kind(reset_name=True)
        finally:
            self.loading = False
        self._mark_dirty()

    def kind_changed(self, sender, args):
        if self.loading or not self.create_radio.IsChecked:
            return
        self.loading = True
        try:
            self._load_create_kind(reset_name=True)
        finally:
            self.loading = False
        self._mark_dirty("Schedule type changed; review the generated fields")

    def category_changed(self, sender, args):
        if self.loading or not self.create_radio.IsChecked:
            return
        if self.category_combo.SelectedItem is None:
            return
        self.loading = True
        try:
            self._probe_new_schedule(reset_name=True)
        finally:
            self.loading = False
        self._mark_dirty("Category changed; review the generated fields")

    def target_changed(self, sender, args):
        if self.loading or not self.edit_radio.IsChecked:
            return
        self.loading = True
        try:
            self._load_selected_target()
        finally:
            self.loading = False
        self._mark_dirty()

    def name_changed(self, sender, args):
        if self.loading or self.draft is None:
            return
        self.draft.name = safe_text(self.name_box.Text).strip()
        self._update_target_context()
        self._mark_dirty()

    def key_name_changed(self, sender, args):
        if self.loading or self.draft is None:
            return
        self.draft.key_parameter_name = safe_text(self.key_name_box.Text).strip()
        self._mark_dirty()

    def template_policy_changed(self, sender, args):
        if self.loading or self.draft is None:
            return
        selected = self.template_policy_combo.SelectedItem
        if selected is not None:
            self.draft.template_policy = selected.key
        self._apply_template_control_state()
        self._update_template_status()
        self._mark_dirty("View-template policy changed")

    def _load_create_kind(self, reset_name):
        kind_choice = self.kind_combo.SelectedItem
        if kind_choice is None:
            return
        self.target_combo.IsEnabled = False
        self.kind_combo.IsEnabled = True
        self.category_combo.IsEnabled = True
        self.template_policy_combo.IsEnabled = False
        self.template_policy_combo.SelectedIndex = 0
        self.category_combo.ItemsSource = get_category_choices(doc, kind_choice.key)
        self.category_combo.SelectedIndex = 0 if self.category_combo.Items.Count else -1
        self._probe_new_schedule(reset_name=reset_name)

    def _probe_new_schedule(self, reset_name):
        kind_choice = self.kind_combo.SelectedItem
        selector = self.category_combo.SelectedItem
        if kind_choice is None or selector is None:
            self._set_status("This schedule type has no valid category/source", warning=True)
            return

        self.editor_tabs.IsEnabled = True

        old_name = self.name_box.Text if self.draft is not None and not reset_name else ""
        draft = ScheduleDraft()
        draft.mode = "create"
        draft.kind = kind_choice.key
        draft.category_key = selector.key
        draft.category_name = selector.label

        probe = probe_create(doc, draft.kind, selector)
        self.probe_warnings = list(probe.warnings)
        self.available_primary = probe.primary_fields
        self.available_embedded = []
        self.embedded_choices = probe.embedded_choices
        builtin = build_builtin_preset("Quick Count", self.available_primary)
        draft.primary = builtin or DefinitionDraft()

        if old_name:
            draft.name = safe_text(old_name)
        else:
            requested = default_schedule_name(doc, draft.kind, selector)
            draft.name = unique_schedule_name(requested, existing_schedule_names(doc))
        if draft.kind == "key_schedule":
            draft.key_parameter_name = default_key_parameter_name(doc, selector)

        self.draft = draft
        self.original = None
        self.name_box.Text = draft.name
        self.key_name_box.Text = draft.key_parameter_name
        self._set_key_parameter_visibility()
        self._refresh_embedded_controls()
        self._set_definition_choices()
        self._refresh_all_editor_controls()
        self._refresh_presets()
        self._update_target_context()
        self._set_editor_section_access(
            set(("fields", "filters", "grouping", "formatting", "appearance", "embedded"))
        )
        if self.probe_warnings:
            self._set_status("; ".join(self.probe_warnings), warning=True)
        else:
            self._set_status("Choose fields and settings, then review before applying")

    def _load_selected_target(self):
        target = self.target_combo.SelectedItem
        self.target_combo.IsEnabled = True
        self.kind_combo.IsEnabled = False
        self.category_combo.IsEnabled = False
        if target is None:
            self._set_status("No existing schedule is selected", warning=True)
            return
        if not target.supported:
            self.apply_button.IsEnabled = False
            self.editor_tabs.IsEnabled = False
            self._set_status(target.reason, warning=True)
            return
        self.editor_tabs.IsEnabled = True
        draft, available_primary, available_embedded, embedded_choices = read_schedule(
            doc, target.schedule
        )
        self.draft = draft
        self.original = draft.clone()
        self.available_primary = available_primary
        self.available_embedded = available_embedded
        self.embedded_choices = embedded_choices
        self.probe_warnings = []
        self.preset_warnings = []

        self._selected_choice_by_key(self.kind_combo, draft.kind)
        self.category_combo.ItemsSource = [
            Choice(draft.category_name, draft.category_key)
        ]
        self.category_combo.SelectedIndex = 0
        self.name_box.Text = draft.name
        self.key_name_box.Text = draft.key_parameter_name
        self._set_key_parameter_visibility()
        self._refresh_embedded_controls()
        self._set_definition_choices()

        info = template_info(doc, target.schedule)
        self.template_policy_combo.IsEnabled = info is not None
        self.template_policy_combo.SelectedIndex = 0
        draft.template_policy = "keep"
        self._refresh_all_editor_controls()
        self._refresh_presets()
        self._apply_template_control_state()
        self._update_target_context()
        self._update_template_status()

    def _set_key_parameter_visibility(self):
        enabled = self.draft is not None and self.draft.kind == "key_schedule"
        self.key_name_label.IsEnabled = enabled
        self.key_name_box.IsEnabled = enabled

    def _update_template_status(self):
        if self.draft is None or self.draft.mode != "edit":
            return
        target = self.target_combo.SelectedItem
        if target is None or not target.supported:
            return
        info = template_info(doc, target.schedule)
        if info is None:
            self._set_status("This schedule has no view template")
            return
        policy = self.draft.template_policy
        if policy == "keep":
            unlocked = ", ".join(sorted(info["unlocked"])) or "none of the builder sections"
            self._set_status(
                "Template '{}': unlocked sections are {}".format(info["name"], unlocked),
                warning=True,
            )
        elif policy == "detach":
            self._set_status(
                "Template '{}' will be detached from this schedule".format(info["name"]),
                warning=True,
            )
        else:
            self._set_status(
                "Editing template '{}' will affect {} schedule(s)".format(
                    info["name"], len(info["dependent_names"])
                ),
                warning=True,
            )

    def _set_editor_section_access(self, sections):
        sections = set(sections)
        fields_enabled = "fields" in sections
        formatting_enabled = "formatting" in sections
        appearance_enabled = "appearance" in sections
        grouping_enabled = "grouping" in sections
        embedded_enabled = "embedded" in sections

        self.fields_tab.IsEnabled = fields_enabled or formatting_enabled
        self.available_fields_list.IsEnabled = fields_enabled
        self.field_structure_panel.IsEnabled = fields_enabled
        self.field_format_group.IsEnabled = formatting_enabled
        self.filters_tab.IsEnabled = "filters" in sections
        self.sorting_tab.IsEnabled = grouping_enabled
        self.rows_totals_group.IsEnabled = grouping_enabled
        self.presentation_group.IsEnabled = appearance_enabled
        self.text_styles_group.IsEnabled = appearance_enabled
        self.embedded_group.IsEnabled = embedded_enabled
        self.appearance_tab.IsEnabled = (
            grouping_enabled or appearance_enabled or embedded_enabled
        )

    def _apply_template_control_state(self):
        all_sections = set(
            ("fields", "filters", "grouping", "formatting", "appearance", "embedded")
        )
        if self.draft is None or self.draft.mode != "edit":
            self._set_editor_section_access(all_sections)
            return
        target = self.target_combo.SelectedItem
        info = (
            template_info(doc, target.schedule)
            if target is not None and target.supported
            else None
        )
        if info is None or self.draft.template_policy in ("detach", "edit_template"):
            self._set_editor_section_access(all_sections)
        else:
            self._set_editor_section_access(info["unlocked"])

    # ------------------------------------------------------------------
    # Presets

    def _preset_identity(self, preset):
        return (
            bool(preset.builtin),
            safe_text(preset.name).lower(),
            preset.kind,
            preset.category_key,
        )

    def _checked_presets(self):
        return [
            check.Tag
            for check in self.preset_checks
            if bool(check.IsChecked) and check.Tag is not None
        ]

    def _update_preset_selection_ui(self):
        checked = self._checked_presets()
        total = len(self.preset_checks)
        self.preset_count_text.Text = "{} of {} selected".format(len(checked), total)
        self.load_preset_button.IsEnabled = len(checked) == 1
        self.create_checked_button.IsEnabled = bool(checked)
        self.manage_preset_button.IsEnabled = (
            len(checked) == 1 and not checked[0].builtin
        )

    def preset_selection_changed(self, sender, args):
        self._update_preset_selection_ui()

    def select_all_presets_clicked(self, sender, args):
        for check in self.preset_checks:
            check.IsChecked = True
        self._update_preset_selection_ui()

    def clear_presets_clicked(self, sender, args):
        for check in self.preset_checks:
            check.IsChecked = False
        self._update_preset_selection_ui()

    def _refresh_presets(self):
        checked = set(
            self._preset_identity(item) for item in self._checked_presets()
        )
        items = []
        if self.draft is not None:
            for name in BUILTIN_PRESET_NAMES:
                if build_builtin_preset(name, self.available_primary) is not None:
                    items.append(
                        Preset(
                            name,
                            self.draft.kind,
                            self.draft.category_key,
                            {},
                            builtin=True,
                            category_name=self.draft.category_name,
                            schedule_name=self.draft.name,
                        )
                    )
        # Custom presets are intentionally global in this list.  Their type
        # and category travel with them, so they remain available even when a
        # different target is currently open in the editor.
        items.extend(
            sorted(
                self.custom_presets,
                key=lambda item: (
                    safe_text(item.kind),
                    safe_text(item.category_name),
                    safe_text(item.name).lower(),
                ),
            )
        )
        self.preset_check_panel.Children.Clear()
        self.preset_checks = []
        for preset in items:
            check = CheckBox()
            check.Content = preset.display_name
            check.Tag = preset
            check.Margin = Thickness(2)
            check.IsChecked = self._preset_identity(preset) in checked
            check.Click += self.preset_selection_changed
            self.preset_check_panel.Children.Add(check)
            self.preset_checks.append(check)
        self._update_preset_selection_ui()

    def _resolve_preset_definition(self, saved, available, current):
        result, warnings = resolve_definition(
            saved,
            available,
            current,
            strict=False,
            doc=doc,
        )
        self.preset_warnings.extend(warnings)
        return result

    def _select_preset_create_target(self, preset):
        """Switch the editor to the type/category stored by a custom preset."""
        previous_loading = self.loading
        self.loading = True
        try:
            self.create_radio.IsChecked = True
            kind_choice = self._selected_choice_by_key(self.kind_combo, preset.kind)
            if kind_choice is None:
                return None
            self.target_combo.IsEnabled = False
            self.kind_combo.IsEnabled = True
            self.category_combo.IsEnabled = True
            choices = get_category_choices(doc, preset.kind)
            self.category_combo.ItemsSource = choices
            selector = choice_by_key(
                choices,
                preset.category_key,
                preset.category_name,
            )
            if selector is None:
                return None
            self.category_combo.SelectedItem = selector
            self._probe_new_schedule(reset_name=True)
            return selector
        finally:
            self.loading = previous_loading

    def apply_preset_clicked(self, sender, args):
        checked = self._checked_presets()
        if len(checked) != 1:
            self._set_status("Check exactly one preset to load into the editor", warning=True)
            return
        preset = checked[0]
        if self.draft is None:
            return
        if (
            not preset.builtin
            and (
                self.draft.kind != preset.kind
                or self.draft.category_key != preset.category_key
            )
        ):
            selector = self._select_preset_create_target(preset)
            if selector is None:
                self._set_status(
                    "Preset category '{}' is unavailable in this project".format(
                        preset.category_name or preset.category_key
                    ),
                    warning=True,
                )
                return
        self._sync_current_definition_controls()
        self.preset_warnings = []
        if preset.builtin:
            definition = build_builtin_preset(preset.name, self.available_primary)
            if definition is None:
                self._set_status("This preset is not compatible", warning=True)
                return
            self.draft.primary = self._resolve_preset_definition(
                definition, self.available_primary, self.draft.primary
            )
        else:
            applied = apply_custom_preset(preset, self.draft)
            applied.primary = self._resolve_preset_definition(
                applied.primary, self.available_primary, self.draft.primary
            )
            if applied.embedded_enabled:
                embedded_choice = choice_by_key(
                    self.embedded_choices,
                    applied.embedded_category_key,
                    applied.embedded_category_name,
                )
                if embedded_choice is None:
                    applied.embedded_enabled = False
                    applied.embedded = None
                    self.preset_warnings.append(
                        "Embedded category is unavailable in this project; embedded setup was skipped"
                    )
                else:
                    if applied.mode == "create":
                        embedded_probe = probe_create(
                            doc,
                            applied.kind,
                            self.category_combo.SelectedItem,
                            embedded_choice,
                        )
                    else:
                        embedded_probe = probe_embedded_existing(
                            doc,
                            self.target_combo.SelectedItem.schedule,
                            embedded_choice,
                        )
                    self.available_embedded = embedded_probe.embedded_fields
                    self.probe_warnings.extend(embedded_probe.warnings)
                    saved_embedded = applied.embedded or DefinitionDraft()
                    current_embedded = self.draft.embedded or DefinitionDraft()
                    applied.embedded = self._resolve_preset_definition(
                        saved_embedded,
                        self.available_embedded,
                        current_embedded,
                    )
            self.draft = applied
        self._refresh_embedded_controls()
        self._set_definition_choices()
        self._refresh_all_editor_controls()
        self._mark_dirty("Preset '{}' loaded into the draft".format(preset.name))
        if self.preset_warnings:
            self._set_status("; ".join(self.preset_warnings), warning=True)

    def _build_create_draft_from_preset(self, preset, reserved_names):
        choices = get_category_choices(doc, preset.kind)
        selector = choice_by_key(
            choices,
            preset.category_key,
            preset.category_name,
        )
        if selector is None:
            raise ValueError(
                "Category '{}' is unavailable".format(
                    preset.category_name or preset.category_key
                )
            )

        probe = probe_create(doc, preset.kind, selector)
        if probe.warnings:
            raise ValueError("; ".join(probe.warnings))

        draft = ScheduleDraft()
        draft.mode = "create"
        draft.kind = preset.kind
        draft.category_key = selector.key
        draft.category_name = selector.label
        requested_name = preset.schedule_name or preset.name
        draft.name = unique_schedule_name(requested_name, reserved_names)
        if draft.kind == "key_schedule":
            draft.key_parameter_name = default_key_parameter_name(doc, selector)

        self.preset_warnings = []
        if preset.builtin:
            definition = build_builtin_preset(preset.name, probe.primary_fields)
            if definition is None:
                raise ValueError("The built-in preset has no useful fields")
            draft.primary = self._resolve_preset_definition(
                definition, probe.primary_fields, DefinitionDraft()
            )
        else:
            draft = apply_custom_preset(preset, draft)
            draft.mode = "create"
            draft.kind = preset.kind
            draft.category_key = selector.key
            draft.category_name = selector.label
            draft.name = unique_schedule_name(requested_name, reserved_names)
            draft.primary = self._resolve_preset_definition(
                draft.primary, probe.primary_fields, DefinitionDraft()
            )

            if draft.embedded_enabled:
                embedded_choice = choice_by_key(
                    probe.embedded_choices,
                    draft.embedded_category_key,
                    draft.embedded_category_name,
                )
                if embedded_choice is None:
                    raise ValueError("Embedded schedule category is unavailable")
                embedded_probe = probe_create(
                    doc, draft.kind, selector, embedded_choice
                )
                if embedded_probe.warnings:
                    raise ValueError("; ".join(embedded_probe.warnings))
                draft.embedded = self._resolve_preset_definition(
                    draft.embedded or DefinitionDraft(),
                    embedded_probe.embedded_fields,
                    DefinitionDraft(),
                )

        errors, warnings = validate_schedule_draft(
            draft, existing_names=reserved_names
        )
        warnings.extend(self.preset_warnings)
        if errors:
            raise ValueError("; ".join(errors))
        return draft, selector, warnings

    def create_checked_presets_clicked(self, sender, args):
        presets = self._checked_presets()
        if not presets:
            self._set_status("Check one or more presets to create", warning=True)
            return

        reserved_names = list(existing_schedule_names(doc))
        pairs = []
        warnings = []
        failures = []
        for preset in presets:
            try:
                draft, selector, preset_warnings = self._build_create_draft_from_preset(
                    preset, reserved_names
                )
                pairs.append((draft, selector))
                reserved_names.append(draft.name)
                warnings.extend(
                    "{}: {}".format(preset.name, item)
                    for item in preset_warnings
                )
            except Exception as error:
                failures.append("{}: {}".format(preset.name, safe_text(error)))
                logger.exception("Schedule Builder preset preparation failed")
                _write_debug_log(
                    "Prepare checked preset",
                    error,
                    _error_context(preset=preset),
                )

        if failures:
            forms.alert(
                "No schedules were created. Fix these preset issues:\n\n{}\n\nDebug log: {}".format(
                    "\n".join(failures), DEBUG_LOG_PATH
                ),
                title="Schedule Builder",
                warn_icon=True,
            )
            return

        try:
            created = apply_schedule_drafts(doc, pairs)
            self.result_view = created[-1] if created else None
            self.DialogResult = True
        except Exception as error:
            forms.alert(
                "No schedules were saved. Revit rolled back the batch transaction.\n\n{}".format(
                    _report_exception(
                        "Create checked presets",
                        error,
                        extra={"Preset count": len(presets)},
                    )
                ),
                title="Schedule Builder",
                warn_icon=True,
            )

    def save_preset_clicked(self, sender, args):
        if self.draft is None:
            return
        self._sync_current_definition_controls()
        locked = [field for field in self.draft.primary.fields if field.locked]
        if self.draft.embedded is not None:
            locked.extend(field for field in self.draft.embedded.fields if field.locked)
        if locked:
            confirmed = forms.alert(
                "Calculated/combined fields cannot be recreated by the Revit API and "
                "will be omitted from this preset. Save it anyway?",
                title="Save Schedule Preset",
                yes=True,
                no=True,
                ok=False,
                warn_icon=True,
            )
            if not confirmed:
                return
        name = forms.ask_for_string(
            prompt="Preset name:",
            default="My Schedule Preset",
            title="Save Schedule Preset",
        )
        if not name:
            return
        clean_name = safe_text(name).strip()
        existing = next(
            (
                item for item in self.custom_presets
                if item.kind == self.draft.kind
                and item.category_key == self.draft.category_key
                and item.name.lower() == clean_name.lower()
            ),
            None,
        )
        if existing is not None:
            confirmed = forms.alert(
                "Overwrite the custom preset '{}'?".format(existing.name),
                title="Schedule Builder",
                yes=True,
                no=True,
                ok=False,
            )
            if not confirmed:
                return
            delete_preset_file(existing)
            self.custom_presets.remove(existing)
        new_preset = make_custom_preset(clean_name, self.draft)
        save_preset_to_file(new_preset)
        self.custom_presets.append(new_preset)
        self._refresh_presets()
        self._set_status(
            "Preset '{}' saved to Documents\\pyNakhla Schedule Builder".format(clean_name)
        )

    def manage_preset_clicked(self, sender, args):
        checked = self._checked_presets()
        if len(checked) != 1 or checked[0].builtin:
            self._set_status(
                "Check exactly one custom preset to rename or delete", warning=True
            )
            return
        preset = checked[0]
        action = forms.CommandSwitchWindow.show(
            ["Rename", "Delete", "Open Presets Folder"],
            message="Manage '{}'".format(preset.name),
        )
        if action == "Rename":
            name = forms.ask_for_string(
                prompt="New preset name:", default=preset.name, title="Rename Preset"
            )
            if not name:
                return
            clean_name = safe_text(name).strip()
            duplicate = next(
                (
                    item for item in self.custom_presets
                    if item is not preset
                    and item.kind == preset.kind
                    and item.category_key == preset.category_key
                    and item.name.lower() == clean_name.lower()
                ),
                None,
            )
            if duplicate is not None:
                forms.alert("A custom preset with that name already exists.")
                return
            delete_preset_file(preset)
            preset.name = clean_name
            save_preset_to_file(preset)
            self._set_status("Preset renamed to '{}'".format(clean_name))
        elif action == "Delete":
            confirmed = forms.alert(
                "Delete the custom preset '{}'?".format(preset.name),
                title="Schedule Builder",
                yes=True,
                no=True,
                ok=False,
                warn_icon=True,
            )
            if not confirmed:
                return
            delete_preset_file(preset)
            self.custom_presets.remove(preset)
            self._set_status("Preset '{}' deleted".format(preset.name))
        elif action == "Open Presets Folder":
            self.open_presets_folder_clicked(sender, args)
            return
        else:
            return
        self._refresh_presets()

    def open_presets_folder_clicked(self, sender, args):
        directory = get_presets_directory()
        try:
            if not os.path.exists(directory):
                os.makedirs(directory)
            import subprocess
            subprocess.Popen(["explorer", directory])
            self._set_status(
                "Opened presets folder: Documents\\pyNakhla Schedule Builder"
            )
        except Exception:
            try:
                import os
                os.startfile(directory)
                self._set_status(
                    "Opened presets folder: Documents\\pyNakhla Schedule Builder"
                )
            except Exception as error:
                self._set_status(
                    "Could not open presets folder: {}".format(safe_text(error)),
                    warning=True,
                )

    # ------------------------------------------------------------------
    # Fields and definition switching

    def definition_changed(self, sender, args):
        if self.loading or self.draft is None:
            return
        self.loading = True
        try:
            self._refresh_fields()
            self._refresh_filter_controls()
            self._refresh_sort_controls()
            self._load_appearance_controls()
        finally:
            self.loading = False

    def field_search_changed(self, sender, args):
        if self.loading:
            return
        self._refresh_available_fields()

    def _refresh_available_fields(self):
        definition = self._current_definition()
        if definition is None:
            self.available_fields_list.ItemsSource = []
            return
        selected_keys = set(field.key for field in definition.fields)
        search = safe_text(self.field_search_box.Text).strip().lower()
        available = [
            field for field in self._current_available_fields()
            if field.key not in selected_keys
            and (not search or search in field.name.lower())
        ]
        self.available_fields_list.ItemsSource = available

    def _refresh_fields(self):
        definition = self._current_definition()
        if definition is None:
            self.available_fields_list.ItemsSource = []
            self.selected_fields_list.ItemsSource = []
            return
        self._refresh_available_fields()
        self.selected_fields_list.ItemsSource = list(definition.fields)
        self.selected_fields_list.SelectedIndex = 0 if definition.fields else -1

    def add_fields_clicked(self, sender, args):
        definition = self._current_definition()
        if definition is None:
            return
        selected = list(self.available_fields_list.SelectedItems)
        if not selected:
            return
        existing = set(field.key for field in definition.fields)
        for field in selected:
            if field.key not in existing:
                definition.fields.append(field.clone())
                existing.add(field.key)
        self._refresh_fields()
        self._refresh_filter_controls()
        self._refresh_sort_controls()
        self._mark_dirty("Fields added")

    def remove_fields_clicked(self, sender, args):
        definition = self._current_definition()
        selected = list(self.selected_fields_list.SelectedItems)
        if definition is None or not selected:
            return
        locked = [field for field in selected if field.locked]
        if locked:
            confirmed = forms.alert(
                "Remove {} calculated/combined field(s)? They cannot be recreated by "
                "this tool after Apply.".format(len(locked)),
                title="Schedule Builder",
                yes=True,
                no=True,
                ok=False,
                warn_icon=True,
            )
            if not confirmed:
                return
        keys = set(field.key for field in selected)
        affected_filters = [item for item in definition.filters if item.field_key in keys]
        affected_sorts = [item for item in definition.sorts if item.field_key in keys]
        if affected_filters or affected_sorts:
            confirmed = forms.alert(
                "Removing these fields will also remove {} filter(s) and {} "
                "sorting/grouping rule(s). Continue?".format(
                    len(affected_filters), len(affected_sorts)
                ),
                title="Schedule Builder",
                yes=True,
                no=True,
                ok=False,
                warn_icon=True,
            )
            if not confirmed:
                return
        definition.fields = [field for field in definition.fields if field.key not in keys]
        definition.filters = [item for item in definition.filters if item.field_key not in keys]
        definition.sorts = [item for item in definition.sorts if item.field_key not in keys]
        self._refresh_fields()
        self._refresh_filter_controls()
        self._refresh_sort_controls()
        self._mark_dirty("Fields removed")

    def _move_list_item(self, values, index, direction):
        new_index = index + direction
        if index < 0 or new_index < 0 or new_index >= len(values):
            return index
        values[index], values[new_index] = values[new_index], values[index]
        return new_index

    def move_field_up_clicked(self, sender, args):
        self._move_selected_field(-1)

    def move_field_down_clicked(self, sender, args):
        self._move_selected_field(1)

    def _move_selected_field(self, direction):
        definition = self._current_definition()
        index = self.selected_fields_list.SelectedIndex
        if definition is None:
            return
        new_index = self._move_list_item(definition.fields, index, direction)
        self.selected_fields_list.ItemsSource = list(definition.fields)
        self.selected_fields_list.SelectedIndex = new_index
        if new_index != index:
            self._mark_dirty("Field order changed")

    def selected_field_changed(self, sender, args):
        if self.loading:
            return
        self._load_selected_field_format()

    def _load_selected_field_format(self):
        field = self.selected_fields_list.SelectedItem
        self.loading = True
        try:
            if field is None:
                self.field_heading_box.Text = ""
                self.field_width_box.Text = ""
                return
            self.field_heading_box.Text = field.heading
            self.field_width_box.Text = (
                format_internal_length(doc, field.width) if field.width > 0.0 else ""
            )
            self.field_hidden_check.IsChecked = field.hidden
            self.field_alignment_combo.SelectedItem = field.alignment
            self.field_orientation_combo.SelectedItem = field.orientation
            self.field_display_combo.SelectedItem = field.display
            self.field_display_combo.IsEnabled = field.can_total
        finally:
            self.loading = False

    def field_format_changed(self, sender, args):
        if self.loading:
            return
        field = self.selected_fields_list.SelectedItem
        if field is None:
            return
        field.heading = safe_text(self.field_heading_box.Text) or field.name
        width_text = safe_text(self.field_width_box.Text).strip()
        if width_text:
            try:
                field.width = parse_internal_length(doc, width_text)
            except Exception as error:
                self._set_status(safe_text(error), warning=True)
                return
        field.hidden = bool(self.field_hidden_check.IsChecked)
        field.alignment = safe_text(self.field_alignment_combo.SelectedItem or "Left")
        field.orientation = safe_text(
            self.field_orientation_combo.SelectedItem or "Horizontal"
        )
        field.display = safe_text(self.field_display_combo.SelectedItem or "Standard")
        if not field.can_total:
            field.display = "Standard"
        field.label = field.display_name
        self.selected_fields_list.Items.Refresh()
        self._mark_dirty("Column formatting changed")

    # ------------------------------------------------------------------
    # Filters

    def _refresh_filter_controls(self):
        definition = self._current_definition()
        fields = list(definition.fields) if definition is not None else []
        self.filters_list.ItemsSource = list(definition.filters) if definition is not None else []
        self.filter_field_combo.ItemsSource = fields
        self.filter_field_combo.SelectedIndex = 0 if fields else -1
        self._refresh_filter_operators()

    def _refresh_filter_operators(self):
        field = self.filter_field_combo.SelectedItem
        operators = list(field.allowed_operators) if field is not None else []
        self.filter_operator_combo.ItemsSource = operators
        self.filter_operator_combo.SelectedIndex = 0 if operators else -1
        self._refresh_filter_value_state()

    def _refresh_filter_value_state(self):
        operator = safe_text(self.filter_operator_combo.SelectedItem)
        self.filter_value_box.IsEnabled = bool(operator) and operator not in VALUELESS_FILTERS

    def filter_operator_changed(self, sender, args):
        if not self.loading:
            self._refresh_filter_value_state()

    def add_filter_clicked(self, sender, args):
        self.save_filter_clicked(sender, args, add_new=True)

    def filter_field_changed(self, sender, args):
        if self.loading:
            return
        self._refresh_filter_operators()

    def filter_selected(self, sender, args):
        if self.loading:
            return
        item = self.filters_list.SelectedItem
        if item is None:
            return
        self.loading = True
        try:
            self._selected_choice_by_key(self.filter_field_combo, item.field_key)
            # Fields are not Choice instances; select manually.
            for field in list(self.filter_field_combo.ItemsSource or []):
                if field.key == item.field_key:
                    self.filter_field_combo.SelectedItem = field
                    break
            self._refresh_filter_operators()
            self.filter_operator_combo.SelectedItem = item.operator
            self.filter_value_box.Text = item.value
            self._refresh_filter_value_state()
        finally:
            self.loading = False

    def save_filter_clicked(self, sender, args, add_new=False):
        definition = self._current_definition()
        field = self.filter_field_combo.SelectedItem
        operator = self.filter_operator_combo.SelectedItem
        if definition is None or field is None or operator is None:
            self._set_status("Choose a field and supported filter operator", warning=True)
            return
        selected_index = -1 if add_new else self.filters_list.SelectedIndex
        if not add_new and selected_index < 0:
            self._set_status("Select a filter to update, or click Add", warning=True)
            return
        existing_item = definition.filters[selected_index] if selected_index >= 0 else None
        if selected_index < 0 and len(definition.filters) >= MAX_FILTERS:
            self._set_status("Revit schedules support at most eight filters", warning=True)
            return
        value_kind = field.value_kind
        if existing_item is not None and existing_item.field_key == field.key and existing_item.value_kind not in ("none", "null") and existing_item.operator not in ("Contains", "NotContains", "BeginsWith", "NotBeginsWith", "EndsWith", "NotEndsWith"):
            value_kind = existing_item.value_kind
        if safe_text(operator) in (
            "Contains",
            "NotContains",
            "BeginsWith",
            "NotBeginsWith",
            "EndsWith",
            "NotEndsWith",
        ):
            value_kind = "string"
        value_text = safe_text(self.filter_value_box.Text)
        if safe_text(operator) in VALUELESS_FILTERS:
            value_kind = "none"
            value_text = ""
        value_reference = None
        if (
            value_kind == "element_id"
            and safe_text(operator) not in VALUELESS_FILTERS
        ):
            existing_item = (
                definition.filters[selected_index]
                if selected_index >= 0
                else None
            )
            if (
                existing_item is not None
                and existing_item.field_key == field.key
                and safe_text(existing_item.value) == value_text
                and isinstance(
                    getattr(existing_item, "value_reference", None), dict
                )
            ):
                value_reference = existing_item.value_reference
            else:
                try:
                    value_reference = describe_filter_reference(
                        doc, value_text, field
                    )
                except Exception as error:
                    self._set_status(
                        "ElementId filter value is not portable: {}".format(
                            safe_text(error)
                        ),
                        warning=True,
                    )
                    return
        item = FilterDraft(
            field.key,
            field.name,
            safe_text(operator),
            value_text,
            value_kind,
            value_reference,
        )
        if (existing_item is not None and existing_item.field_key == field.key
                and existing_item.value_kind == value_kind and existing_item.value == value_text):
            item.internal_value = existing_item.internal_value
            item.internal_value_text = existing_item.internal_value_text
        candidate = DefinitionDraft()
        candidate.fields = list(definition.fields)
        candidate.filters = [item]
        errors, unused_warnings = validate_definition(candidate)
        if errors:
            self._set_status("; ".join(errors), warning=True)
            return
        if selected_index >= 0:
            definition.filters[selected_index] = item
        else:
            definition.filters.append(item)
            selected_index = len(definition.filters) - 1
        self.filters_list.ItemsSource = list(definition.filters)
        self.filters_list.SelectedIndex = selected_index
        self._mark_dirty("Filter rules changed")

    def remove_filter_clicked(self, sender, args):
        definition = self._current_definition()
        index = self.filters_list.SelectedIndex
        if definition is None or index < 0:
            return
        definition.filters.pop(index)
        self.filters_list.ItemsSource = list(definition.filters)
        self._mark_dirty("Filter removed")

    # ------------------------------------------------------------------
    # Sorting/grouping

    def _refresh_sort_controls(self):
        definition = self._current_definition()
        fields = list(definition.fields) if definition is not None else []
        self.sorts_list.ItemsSource = list(definition.sorts) if definition is not None else []
        self.sort_field_combo.ItemsSource = fields
        self.sort_field_combo.SelectedIndex = 0 if fields else -1
        if self.sort_order_combo.SelectedIndex < 0:
            self.sort_order_combo.SelectedIndex = 0
        self._update_sort_footer_controls()

    def _update_sort_footer_controls(self):
        enabled = bool(self.sort_footer_check.IsChecked)
        self.sort_footer_title_check.IsEnabled = enabled
        self.sort_footer_count_check.IsEnabled = enabled

    def sort_footer_changed(self, sender, args):
        if not self.sort_footer_check.IsChecked:
            self.sort_footer_title_check.IsChecked = False
            self.sort_footer_count_check.IsChecked = False
        self._update_sort_footer_controls()

    def sort_selected(self, sender, args):
        if self.loading:
            return
        item = self.sorts_list.SelectedItem
        if item is None:
            return
        self.loading = True
        try:
            for field in list(self.sort_field_combo.ItemsSource or []):
                if field.key == item.field_key:
                    self.sort_field_combo.SelectedItem = field
                    break
            self.sort_order_combo.SelectedItem = item.order
            self.sort_header_check.IsChecked = item.show_header
            self.sort_footer_check.IsChecked = item.show_footer
            self.sort_footer_title_check.IsChecked = item.show_footer_title
            self.sort_footer_count_check.IsChecked = item.show_footer_count
            self.sort_blank_check.IsChecked = item.show_blank
            self._update_sort_footer_controls()
        finally:
            self.loading = False

    def save_sort_clicked(self, sender, args):
        definition = self._current_definition()
        field = self.sort_field_combo.SelectedItem
        if definition is None or field is None:
            self._set_status("Choose a sorting/grouping field", warning=True)
            return
        selected_index = self.sorts_list.SelectedIndex
        if selected_index < 0 and len(definition.sorts) >= MAX_SORTS:
            self._set_status("Revit schedules support at most four sorting levels", warning=True)
            return
        item = SortDraft(
            field.key,
            field.name,
            safe_text(self.sort_order_combo.SelectedItem or "Ascending"),
            bool(self.sort_header_check.IsChecked),
            bool(self.sort_footer_check.IsChecked),
            bool(self.sort_footer_title_check.IsChecked),
            bool(self.sort_footer_count_check.IsChecked),
            bool(self.sort_blank_check.IsChecked),
        )
        if selected_index >= 0:
            definition.sorts[selected_index] = item
        else:
            if any(existing.field_key == field.key for existing in definition.sorts):
                self._set_status("That field is already used for sorting", warning=True)
                return
            definition.sorts.append(item)
        self.sorts_list.ItemsSource = list(definition.sorts)
        self.sorts_list.SelectedIndex = selected_index
        self._mark_dirty("Sorting/grouping rules changed")

    def remove_sort_clicked(self, sender, args):
        definition = self._current_definition()
        index = self.sorts_list.SelectedIndex
        if definition is None or index < 0:
            return
        definition.sorts.pop(index)
        self.sorts_list.ItemsSource = list(definition.sorts)
        self._mark_dirty("Sorting/grouping rule removed")

    def move_sort_up_clicked(self, sender, args):
        self._move_sort(-1)

    def move_sort_down_clicked(self, sender, args):
        self._move_sort(1)

    def _move_sort(self, direction):
        definition = self._current_definition()
        index = self.sorts_list.SelectedIndex
        if definition is None:
            return
        new_index = self._move_list_item(definition.sorts, index, direction)
        self.sorts_list.ItemsSource = list(definition.sorts)
        self.sorts_list.SelectedIndex = new_index
        if new_index != index:
            self._mark_dirty("Sorting/grouping order changed")

    # ------------------------------------------------------------------
    # Appearance and embedded schedules

    def _select_text_type(self, combo, element_id_value, type_name=""):
        combo.SelectedIndex = -1
        if element_id_value is not None:
            for item in self.text_types:
                if id_value(item.value) == int(element_id_value):
                    combo.SelectedItem = item
                    return
        if type_name:
            for item in self.text_types:
                if item.label.lower() == safe_text(type_name).lower():
                    combo.SelectedItem = item
                    return

    def _load_appearance_controls(self):
        definition = self._current_definition()
        if definition is None:
            return
        self.loading = True
        try:
            self.itemized_check.IsChecked = definition.itemized
            self.show_title_check.IsChecked = definition.show_title
            self.show_headers_check.IsChecked = definition.show_headers
            self.show_grid_check.IsChecked = definition.show_grid_lines
            self.grand_total_check.IsChecked = definition.show_grand_total
            self.grand_title_check.IsChecked = definition.show_grand_total_title
            self.grand_count_check.IsChecked = definition.show_grand_total_count
            self.grand_title_box.Text = definition.grand_total_title
            self.striped_rows_check.IsChecked = self.draft.appearance.striped_rows
            self.stripes_on_sheets_check.IsChecked = (
                self.draft.appearance.striped_rows_on_sheets
            )
            self._select_text_type(
                self.title_text_combo,
                self.draft.appearance.title_text_type_id,
                self.draft.appearance.title_text_type_name,
            )
            self._select_text_type(
                self.header_text_combo,
                self.draft.appearance.header_text_type_id,
                self.draft.appearance.header_text_type_name,
            )
            self._select_text_type(
                self.body_text_combo,
                self.draft.appearance.body_text_type_id,
                self.draft.appearance.body_text_type_name,
            )
            self._update_appearance_dependencies()
        finally:
            self.loading = False

    def _update_appearance_dependencies(self):
        totals_enabled = bool(self.grand_total_check.IsChecked)
        if not totals_enabled:
            self.grand_title_check.IsChecked = False
            self.grand_count_check.IsChecked = False
        self.grand_title_check.IsEnabled = totals_enabled
        self.grand_count_check.IsEnabled = totals_enabled
        title_enabled = totals_enabled and bool(self.grand_title_check.IsChecked)
        self.grand_title_box.IsEnabled = title_enabled

        stripes_enabled = bool(self.striped_rows_check.IsChecked)
        if not stripes_enabled:
            self.stripes_on_sheets_check.IsChecked = False
        self.stripes_on_sheets_check.IsEnabled = stripes_enabled

    def grand_total_changed(self, sender, args):
        self._update_appearance_dependencies()
        self.appearance_changed(sender, args)

    def grand_title_changed(self, sender, args):
        self._update_appearance_dependencies()
        self.appearance_changed(sender, args)

    def striped_rows_changed(self, sender, args):
        self._update_appearance_dependencies()
        self.appearance_changed(sender, args)

    def _sync_current_definition_controls(self):
        definition = self._current_definition()
        if definition is None:
            return
        self._sync_identity_from_controls()
        field = self.selected_fields_list.SelectedItem
        if field is not None:
            self.field_format_changed(None, None)
        definition.itemized = bool(self.itemized_check.IsChecked)
        definition.show_title = bool(self.show_title_check.IsChecked)
        definition.show_headers = bool(self.show_headers_check.IsChecked)
        definition.show_grid_lines = bool(self.show_grid_check.IsChecked)
        definition.show_grand_total = bool(self.grand_total_check.IsChecked)
        definition.show_grand_total_title = bool(self.grand_title_check.IsChecked)
        definition.show_grand_total_count = bool(self.grand_count_check.IsChecked)
        definition.grand_total_title = safe_text(self.grand_title_box.Text) or "Grand total"
        self.draft.appearance.striped_rows = bool(self.striped_rows_check.IsChecked)
        self.draft.appearance.striped_rows_on_sheets = bool(
            self.stripes_on_sheets_check.IsChecked
        )
        for combo, id_name, text_name in (
            (self.title_text_combo, "title_text_type_id", "title_text_type_name"),
            (self.header_text_combo, "header_text_type_id", "header_text_type_name"),
            (self.body_text_combo, "body_text_type_id", "body_text_type_name"),
        ):
            selected = combo.SelectedItem
            if selected is not None:
                setattr(self.draft.appearance, id_name, id_value(selected.value))
                setattr(self.draft.appearance, text_name, selected.label)

    def appearance_changed(self, sender, args):
        if self.loading or self.draft is None:
            return
        self._sync_current_definition_controls()
        self._mark_dirty("Appearance settings changed")

    def _refresh_embedded_controls(self):
        self.embedded_category_combo.ItemsSource = self.embedded_choices
        self.embedded_category_combo.IsEnabled = bool(self.embedded_choices)
        self.embedded_check.IsEnabled = bool(self.embedded_choices)
        self.embedded_check.IsChecked = bool(
            self.draft is not None and self.draft.embedded_enabled
        )
        if self.draft is not None and self.draft.embedded_category_key:
            self._selected_choice_by_key(
                self.embedded_category_combo, self.draft.embedded_category_key
            )
        elif self.embedded_choices:
            self.embedded_category_combo.SelectedIndex = 0

    def embedded_changed(self, sender, args):
        if self.loading or self.draft is None:
            return
        enabled = bool(self.embedded_check.IsChecked)
        self.draft.embedded_enabled = enabled
        if enabled:
            if self.embedded_category_combo.SelectedItem is None and self.embedded_choices:
                self.embedded_category_combo.SelectedIndex = 0
            self._load_embedded_probe()
        else:
            self._set_definition_choices()
            self.definition_combo.SelectedIndex = 0
            self._refresh_all_editor_controls()
        self._mark_dirty("Embedded schedule setting changed")

    def embedded_category_changed(self, sender, args):
        if self.loading or self.draft is None or not self.draft.embedded_enabled:
            return
        self._load_embedded_probe()
        self._mark_dirty("Embedded schedule category changed")

    def _load_embedded_probe(self):
        choice = self.embedded_category_combo.SelectedItem
        if choice is None:
            return
        current_key = self.draft.embedded_category_key
        if (
            self.draft.embedded is not None
            and current_key == choice.key
            and self.available_embedded
        ):
            self._set_definition_choices()
            return
        self.draft.embedded_category_key = choice.key
        self.draft.embedded_category_name = choice.label
        if self.draft.mode == "create":
            selector = self.category_combo.SelectedItem
            probe = probe_create(doc, self.draft.kind, selector, choice)
        else:
            target = self.target_combo.SelectedItem
            probe = probe_embedded_existing(doc, target.schedule, choice)
        self.available_embedded = probe.embedded_fields
        self.probe_warnings.extend(probe.warnings)
        self.draft.embedded = build_builtin_preset(
            "Quick Count", self.available_embedded
        ) or DefinitionDraft()
        self._set_definition_choices()
        self._refresh_all_editor_controls()

    def edit_embedded_clicked(self, sender, args):
        if not self.embedded_check.IsChecked:
            self._set_status("Enable an embedded schedule first", warning=True)
            return
        self.definition_combo.SelectedIndex = 1
        self.editor_tabs.SelectedIndex = 0

    # ------------------------------------------------------------------
    # Review and apply

    def _refresh_all_editor_controls(self):
        self._refresh_fields()
        self._refresh_filter_controls()
        self._refresh_sort_controls()
        self._load_appearance_controls()

    def _review(self):
        self._sync_current_definition_controls()
        ignored_name = self.original.name if self.original is not None else None
        errors, warnings = validate_schedule_draft(
            self.draft,
            existing_names=existing_schedule_names(doc),
            original_name=ignored_name,
        )
        warnings.extend(self.probe_warnings)
        warnings.extend(self.preset_warnings)

        lines = ["SCHEDULE BUILDER REVIEW", "=" * 64, ""]
        lines.extend("• {}".format(item) for item in change_summary(self.original, self.draft))
        if self.draft.mode == "edit":
            target = self.target_combo.SelectedItem
            info = template_info(doc, target.schedule) if target is not None else None
            if info is not None:
                if self.draft.template_policy == "keep":
                    locked = sorted(set(("fields", "filters", "grouping", "formatting", "appearance", "embedded")) - set(info["unlocked"]))
                    if locked:
                        warnings.append(
                            "Template-controlled sections will be left unchanged: {}".format(
                                ", ".join(locked)
                            )
                        )
                elif self.draft.template_policy == "detach":
                    warnings.append("View template '{}' will be detached".format(info["name"]))
                else:
                    warnings.append(
                        "Shared template '{}' will change for {} schedule(s)".format(
                            info["name"], len(info["dependent_names"])
                        )
                    )

        if warnings:
            lines.extend(("", "WARNINGS", "-" * 64))
            lines.extend("• {}".format(item) for item in warnings)
        if errors:
            lines.extend(("", "FIX BEFORE APPLY", "-" * 64))
            lines.extend("• {}".format(item) for item in errors)
        else:
            lines.extend(("", "Ready to apply in one Revit transaction."))

        self.review_text.Text = "\n".join(lines)
        self.editor_tabs.SelectedItem = self.review_tab
        self.reviewed = not bool(errors)
        self.apply_button.IsEnabled = self.reviewed
        self._set_status(
            "Review complete — ready to apply" if self.reviewed else "Resolve the review errors",
            warning=bool(errors),
        )
        return not bool(errors)

    def review_clicked(self, sender, args):
        if self.draft is not None:
            self._review()

    def apply_clicked(self, sender, args):
        if self.draft is None or not self.reviewed:
            self._set_status("Review the changes before applying", warning=True)
            return
        if not self._review():
            return
        source_schedule = None
        selector = self.category_combo.SelectedItem
        if self.draft.mode == "edit":
            target = self.target_combo.SelectedItem
            if target is None or not target.supported:
                self._set_status("The selected schedule is unavailable", warning=True)
                return
            source_schedule = target.schedule
            if self.draft.template_policy == "edit_template":
                info = template_info(doc, source_schedule)
                if info is not None:
                    confirmed = forms.alert(
                        "Edit shared template '{}'?\n\nThis affects {} schedule(s):\n{}".format(
                            info["name"],
                            len(info["dependent_names"]),
                            "\n".join(info["dependent_names"][:12]),
                        ),
                        title="Schedule Builder",
                        yes=True,
                        no=True,
                        ok=False,
                        warn_icon=True,
                    )
                    if not confirmed:
                        return
        try:
            self.result_view = apply_schedule_draft(
                doc,
                self.draft,
                selector,
                source_schedule=source_schedule,
            )
            self.DialogResult = True
        except Exception as error:
            forms.alert(
                "No schedule changes were saved. Revit rolled back the transaction.\n\n{}".format(
                    _report_exception(
                        "Apply schedule",
                        error,
                        draft=self.draft,
                    )
                ),
                title="Schedule Builder",
                warn_icon=True,
            )
            self.reviewed = False
            self.apply_button.IsEnabled = False

    def cancel_clicked(self, sender, args):
        self.DialogResult = False

    def debug_log_clicked(self, sender, args):
        if not os.path.isfile(DEBUG_LOG_PATH):
            forms.alert(
                "No Schedule Builder errors have been logged yet.\n\nLog location:\n{}".format(
                    DEBUG_LOG_PATH
                ),
                title="Schedule Builder Debug Log",
            )
            return
        try:
            os.startfile(DEBUG_LOG_PATH)
        except Exception as error:
            forms.alert(
                "Could not open the debug log.\n\n{}\n\n{}".format(
                    safe_text(error), DEBUG_LOG_PATH
                ),
                title="Schedule Builder Debug Log",
                warn_icon=True,
            )


def main():
    if doc is None:
        forms.alert("Open a Revit project before running Schedule Builder.", exitscript=True)
    if doc.IsFamilyDocument:
        forms.alert(
            "Schedule Builder works in Revit project documents. Title-block revision "
            "schedules are intentionally outside this version.",
            title="Schedule Builder",
            warn_icon=True,
            exitscript=True,
        )
    if doc.IsReadOnly:
        forms.alert(
            "The current project is read-only.",
            title="Schedule Builder",
            warn_icon=True,
            exitscript=True,
        )

    try:
        window = ScheduleBuilderWindow()
        accepted = window.show(modal=True)
    except Exception as error:
        forms.alert(
            _report_exception("Open Schedule Builder", error),
            title="Schedule Builder",
            warn_icon=True,
        )
        return
    if accepted and window.result_view is not None:
        try:
            uidoc.ActiveView = window.result_view
        except Exception as error:
            forms.alert(
                "The schedule was saved, but Revit could not open it.\n\n{}".format(
                    _report_exception("Open resulting schedule", error)
                ),
                title="Schedule Builder",
                warn_icon=True,
            )


if __name__ == "__main__":
    main()
