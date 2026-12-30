# -*- coding: utf-8 -*-
"""Pure schedule-builder models, presets, and validation helpers.

This module deliberately has no Revit or pyRevit imports so its behavior can be
unit-tested with a normal Python interpreter.  Keep syntax compatible with both
IronPython and CPython engines used by pyRevit.
"""

from __future__ import print_function

import copy
import json
import os
import re
import unicodedata


SCHEMA_VERSION = 3
MAX_FILTERS = 8
MAX_SORTS = 4

BUILTIN_PRESET_NAMES = (
    "Quick Count",
    "Detailed Inventory",
    "QA Review",
)

SCHEDULE_KIND_LABELS = {
    "regular": "Regular Schedule",
    "material_takeoff": "Material Takeoff",
    "key_schedule": "Key Schedule",
    "sheet_list": "Sheet List",
    "view_list": "View List",
    "note_block": "Note Block",
    "keynote_legend": "Keynote Legend",
    "area_schedule": "Area Schedule",
}

FILTER_OPERATORS = set(("Equal", "NotEqual", "GreaterThan", "GreaterThanOrEqual",
                        "LessThan", "LessThanOrEqual", "Contains", "NotContains",
                        "BeginsWith", "NotBeginsWith", "EndsWith", "NotEndsWith",
                        "HasValue", "HasNoValue", "HasParameter"))

VALUELESS_FILTERS = set(("HasValue", "HasNoValue", "HasParameter"))


try:
    text_type = unicode
except NameError:
    text_type = str


def safe_text(value):
    if value is None:
        return ""
    try:
        return text_type(value)
    except Exception:
        return str(value)


def enum_text(value):
    """Return a stable final enum token from strings such as Namespace.Value."""
    value = safe_text(value)
    return value.rsplit(".", 1)[-1] if value else ""


def normalized_name(value):
    """Return a punctuation-insensitive key without discarding Unicode text."""
    result = []
    pending_separator = False
    for character in safe_text(value).lower():
        try:
            is_word = bool(character.isalnum()) or unicodedata.category(
                character
            ).startswith("M")
        except Exception:
            is_word = bool(character.isalnum())
        if is_word:
            if pending_separator and result:
                result.append(" ")
            result.append(character)
            pending_separator = False
        else:
            pending_separator = True
    return "".join(result).strip()


def portable_name_key(value):
    """Return an exact Unicode name identity with case-insensitive casing."""
    value = safe_text(value).strip().lower()
    try:
        return unicodedata.normalize("NFC", value)
    except Exception:
        return value


def stable_field_key(field_type, parameter_kind, parameter_value, name, data_type=""):
    """Create a portable field key.

    ``parameter_kind`` is normally ``builtin``, ``shared``, ``project``,
    ``special``, or ``existing``. Project parameters use their exact
    case-insensitive Unicode name and data type because their ElementIds are
    document-local.
    """
    field_type = enum_text(field_type).lower() or "instance"
    parameter_kind = safe_text(parameter_kind).lower() or "project"
    parameter_value = safe_text(parameter_value).lower()
    name_value = (
        portable_name_key(name)
        if parameter_kind == "project"
        else normalized_name(name)
    )
    data_value = safe_text(data_type).lower()

    if parameter_kind in ("builtin", "shared", "special", "existing"):
        identity = parameter_value or name_value
    else:
        identity = "{}|{}".format(name_value, data_value)
    return "{}:{}:{}".format(field_type, parameter_kind, identity)


class FieldDraft(object):
    def __init__(
        self,
        key,
        name,
        field_type="Instance",
        heading=None,
        hidden=False,
        width=0.0,
        alignment="Left",
        orientation="Horizontal",
        display="Standard",
        locked=False,
        source_id=None,
        value_kind="string",
        allowed_operators=None,
        can_total=False,
    ):
        self.key = safe_text(key)
        self.name = safe_text(name)
        self.field_type = enum_text(field_type) or "Instance"
        self.heading = self.name if heading is None else safe_text(heading)
        self.hidden = bool(hidden)
        self.width = float(width or 0.0)
        self.alignment = enum_text(alignment) or "Left"
        self.orientation = enum_text(orientation) or "Horizontal"
        self.display = enum_text(display) or "Standard"
        self.locked = bool(locked)
        self.source_id = source_id
        self.value_kind = safe_text(value_kind) or "string"
        self.allowed_operators = list(allowed_operators or [])
        self.can_total = bool(can_total)
        self.label = self.display_name

    @property
    def display_name(self):
        suffix = " [calculated/combined]" if self.locked else ""
        return "{}{}".format(self.heading or self.name, suffix)

    @property
    def DisplayName(self):
        """WPF-friendly display property for the IronPython engine."""
        return self.display_name

    def clone(self):
        return FieldDraft.from_dict(self.to_dict())

    def to_dict(self):
        return {
            "key": self.key,
            "name": self.name,
            "field_type": self.field_type,
            "heading": self.heading,
            "hidden": self.hidden,
            "width": self.width,
            "alignment": self.alignment,
            "orientation": self.orientation,
            "display": self.display,
            "locked": self.locked,
            "source_id": self.source_id,
            "value_kind": self.value_kind,
            "allowed_operators": list(self.allowed_operators),
            "can_total": self.can_total,
        }

    @classmethod
    def from_dict(cls, value):
        value = value or {}
        return cls(
            value.get("key", ""),
            value.get("name", ""),
            field_type=value.get("field_type", "Instance"),
            heading=value.get("heading"),
            hidden=value.get("hidden", False),
            width=value.get("width", 0.0),
            alignment=value.get("alignment", "Left"),
            orientation=value.get("orientation", "Horizontal"),
            display=value.get("display", "Standard"),
            locked=value.get("locked", False),
            source_id=value.get("source_id"),
            value_kind=value.get("value_kind", "string"),
            allowed_operators=value.get("allowed_operators", []),
            can_total=value.get("can_total", False),
        )

    def __str__(self):
        return self.display_name

    def ToString(self):
        return self.display_name


class FilterDraft(object):
    def __init__(
        self,
        field_key,
        field_name,
        operator="Equal",
        value="",
        value_kind="string",
        value_reference=None,
        internal_value=None,
        internal_value_text=None,
    ):
        self.field_key = safe_text(field_key)
        self.field_name = safe_text(field_name)
        self.operator = enum_text(operator) or "Equal"
        self.value = safe_text(value)
        self.internal_value = internal_value
        self.internal_value_text = internal_value_text
        self.value_kind = safe_text(value_kind) or "string"
        # ElementIds are local to one Revit document.  Schema v3 retains a
        # semantic descriptor (name/class/category/family) alongside the raw
        # value so another document can resolve the equivalent element.
        self.value_reference = (
            copy.deepcopy(value_reference)
            if isinstance(value_reference, dict)
            else None
        )
        self.label = self.display_name

    @property
    def display_name(self):
        if self.operator in VALUELESS_FILTERS:
            return "{} — {}".format(self.field_name, self.operator)
        return "{} — {} — {}".format(self.field_name, self.operator, self.value)

    @property
    def DisplayName(self):
        return self.display_name

    def to_dict(self):
        return {
            "field_key": self.field_key,
            "field_name": self.field_name,
            "operator": self.operator,
            "value": self.value,
            "value_kind": self.value_kind,
            "value_reference": copy.deepcopy(self.value_reference),
            "internal_value": self.internal_value,
            "internal_value_text": self.internal_value_text,
        }

    @classmethod
    def from_dict(cls, value):
        value = value or {}
        return cls(
            value.get("field_key", ""),
            value.get("field_name", ""),
            value.get("operator", "Equal"),
            value.get("value", ""),
            value.get("value_kind", "string"),
            value.get("value_reference", value.get("reference")),
            value.get("internal_value"),
            value.get("internal_value_text"),
        )

    def __str__(self):
        return self.display_name

    def ToString(self):
        return self.display_name


class SortDraft(object):
    def __init__(
        self,
        field_key,
        field_name,
        order="Ascending",
        show_header=False,
        show_footer=False,
        show_footer_title=False,
        show_footer_count=False,
        show_blank=False,
    ):
        self.field_key = safe_text(field_key)
        self.field_name = safe_text(field_name)
        self.order = enum_text(order) or "Ascending"
        self.show_header = bool(show_header)
        self.show_footer = bool(show_footer)
        self.show_footer_title = bool(show_footer_title)
        self.show_footer_count = bool(show_footer_count)
        self.show_blank = bool(show_blank)
        self.label = self.display_name

    @property
    def display_name(self):
        details = []
        if self.show_header:
            details.append("header")
        if self.show_footer:
            details.append("footer")
        if self.show_blank:
            details.append("blank line")
        suffix = " ({})".format(", ".join(details)) if details else ""
        return "{} — {}{}".format(self.field_name, self.order, suffix)

    @property
    def DisplayName(self):
        return self.display_name

    def to_dict(self):
        return {
            "field_key": self.field_key,
            "field_name": self.field_name,
            "order": self.order,
            "show_header": self.show_header,
            "show_footer": self.show_footer,
            "show_footer_title": self.show_footer_title,
            "show_footer_count": self.show_footer_count,
            "show_blank": self.show_blank,
        }

    @classmethod
    def from_dict(cls, value):
        value = value or {}
        return cls(
            value.get("field_key", ""),
            value.get("field_name", ""),
            value.get("order", "Ascending"),
            value.get("show_header", False),
            value.get("show_footer", False),
            value.get("show_footer_title", False),
            value.get("show_footer_count", False),
            value.get("show_blank", False),
        )

    def __str__(self):
        return self.display_name

    def ToString(self):
        return self.display_name


class DefinitionDraft(object):
    def __init__(self):
        self.fields = []
        self.filters = []
        self.sorts = []
        self.itemized = True
        self.show_title = True
        self.show_headers = True
        self.show_grid_lines = True
        self.show_grand_total = False
        self.show_grand_total_title = False
        self.show_grand_total_count = False
        self.grand_total_title = "Grand total"

    def clone(self):
        return DefinitionDraft.from_dict(self.to_dict())

    def to_dict(self):
        return {
            "fields": [field.to_dict() for field in self.fields],
            "filters": [item.to_dict() for item in self.filters],
            "sorts": [item.to_dict() for item in self.sorts],
            "itemized": self.itemized,
            "show_title": self.show_title,
            "show_headers": self.show_headers,
            "show_grid_lines": self.show_grid_lines,
            "show_grand_total": self.show_grand_total,
            "show_grand_total_title": self.show_grand_total_title,
            "show_grand_total_count": self.show_grand_total_count,
            "grand_total_title": self.grand_total_title,
        }

    @classmethod
    def from_dict(cls, value):
        value = value or {}
        result = cls()
        result.fields = [FieldDraft.from_dict(item) for item in value.get("fields", [])]
        result.filters = [FilterDraft.from_dict(item) for item in value.get("filters", [])]
        result.sorts = [SortDraft.from_dict(item) for item in value.get("sorts", [])]
        for name in (
            "itemized",
            "show_title",
            "show_headers",
            "show_grid_lines",
            "show_grand_total",
            "show_grand_total_title",
            "show_grand_total_count",
        ):
            if name in value:
                setattr(result, name, bool(value[name]))
        result.grand_total_title = safe_text(value.get("grand_total_title", "Grand total"))
        return result


class AppearanceDraft(object):
    def __init__(self):
        self.striped_rows = False
        self.striped_rows_on_sheets = False
        self.title_text_type_id = None
        self.header_text_type_id = None
        self.body_text_type_id = None
        self.title_text_type_name = ""
        self.header_text_type_name = ""
        self.body_text_type_name = ""

    def to_dict(self):
        return {
            "striped_rows": self.striped_rows,
            "striped_rows_on_sheets": self.striped_rows_on_sheets,
            "title_text_type_id": self.title_text_type_id,
            "header_text_type_id": self.header_text_type_id,
            "body_text_type_id": self.body_text_type_id,
            "title_text_type_name": self.title_text_type_name,
            "header_text_type_name": self.header_text_type_name,
            "body_text_type_name": self.body_text_type_name,
        }

    @classmethod
    def from_dict(cls, value):
        value = value or {}
        result = cls()
        result.striped_rows = bool(value.get("striped_rows", False))
        result.striped_rows_on_sheets = bool(value.get("striped_rows_on_sheets", False))
        result.title_text_type_id = value.get("title_text_type_id")
        result.header_text_type_id = value.get("header_text_type_id")
        result.body_text_type_id = value.get("body_text_type_id")
        result.title_text_type_name = safe_text(value.get("title_text_type_name", ""))
        result.header_text_type_name = safe_text(value.get("header_text_type_name", ""))
        result.body_text_type_name = safe_text(value.get("body_text_type_name", ""))
        return result


class ScheduleDraft(object):
    def __init__(self):
        self.mode = "create"
        self.kind = "regular"
        self.category_key = ""
        self.category_name = ""
        self.target_id = None
        self.name = ""
        self.key_parameter_name = ""
        self.template_policy = "keep"
        self.primary = DefinitionDraft()
        self.embedded_enabled = False
        self.embedded_category_key = ""
        self.embedded_category_name = ""
        self.embedded = None
        self.appearance = AppearanceDraft()

    def clone(self):
        return ScheduleDraft.from_dict(self.to_dict())

    def to_dict(self):
        return {
            "mode": self.mode,
            "kind": self.kind,
            "category_key": self.category_key,
            "category_name": self.category_name,
            "target_id": self.target_id,
            "name": self.name,
            "key_parameter_name": self.key_parameter_name,
            "template_policy": self.template_policy,
            "primary": self.primary.to_dict(),
            "embedded_enabled": self.embedded_enabled,
            "embedded_category_key": self.embedded_category_key,
            "embedded_category_name": self.embedded_category_name,
            "embedded": self.embedded.to_dict() if self.embedded is not None else None,
            "appearance": self.appearance.to_dict(),
        }

    @classmethod
    def from_dict(cls, value):
        value = value or {}
        result = cls()
        for name in (
            "mode",
            "kind",
            "category_key",
            "category_name",
            "target_id",
            "name",
            "key_parameter_name",
            "template_policy",
            "embedded_category_key",
            "embedded_category_name",
        ):
            if name in value:
                setattr(result, name, value[name])
        result.primary = DefinitionDraft.from_dict(value.get("primary", {}))
        result.embedded_enabled = bool(value.get("embedded_enabled", False))
        if value.get("embedded") is not None:
            result.embedded = DefinitionDraft.from_dict(value.get("embedded", {}))
        result.appearance = AppearanceDraft.from_dict(value.get("appearance", {}))
        return result


class Preset(object):
    def __init__(
        self,
        name,
        kind,
        category_key,
        draft_data,
        builtin=False,
        category_name="",
        schedule_name="",
        file_path="",
    ):
        self.name = safe_text(name)
        self.kind = safe_text(kind)
        self.category_key = safe_text(category_key)
        self.draft_data = copy.deepcopy(draft_data or {})
        self.builtin = bool(builtin)
        self.category_name = safe_text(
            category_name or self.draft_data.get("category_name", "")
        )
        self.schedule_name = safe_text(schedule_name or self.name)
        self.file_path = safe_text(file_path)

    @property
    def display_name(self):
        kind_label = SCHEDULE_KIND_LABELS.get(self.kind, self.kind or "Schedule")
        category_label = self.category_name or self.category_key or "No category"
        suffix = " (Built-in)" if self.builtin else ""
        return "{}{}  |  {}  |  {}".format(
            self.name, suffix, kind_label, category_label
        )

    @property
    def DisplayName(self):
        return self.display_name

    def to_dict(self):
        return {
            "name": self.name,
            "kind": self.kind,
            "category_key": self.category_key,
            "category_name": self.category_name,
            "schedule_name": self.schedule_name,
            "draft": copy.deepcopy(self.draft_data),
        }

    @classmethod
    def from_dict(cls, value, file_path=""):
        value = value or {}
        return cls(
            value.get("name", ""),
            value.get("kind", ""),
            value.get("category_key", ""),
            value.get("draft", {}),
            builtin=False,
            category_name=value.get("category_name", ""),
            schedule_name=value.get("schedule_name", value.get("name", "")),
            file_path=file_path,
        )

    def __str__(self):
        return self.display_name

    def ToString(self):
        return self.display_name


def parse_filter_value(value, value_kind):
    """Parse non-unit filter values; doubles with units are parsed by Revit."""
    value_kind = safe_text(value_kind).lower()
    if value_kind == "string":
        return safe_text(value)
    text = safe_text(value).strip()
    if value_kind in ("none", "null"):
        return None
    if value_kind in ("integer", "boolean", "element_id"):
        if value_kind == "boolean":
            lowered = text.lower()
            if lowered in ("yes", "true", "1"):
                return 1
            if lowered in ("no", "false", "0"):
                return 0
            raise ValueError("Enter Yes/No, True/False, or 1/0")
        return int(text)
    if value_kind == "double":
        return float(text)
    if value_kind == "double_with_units":
        return text
    raise ValueError("Unsupported filter value type: {}".format(value_kind))


def unique_schedule_name(requested, existing_names, ignored_name=None):
    requested = safe_text(requested).strip() or "Schedule"
    existing = set(
        normalized_name(name)
        for name in existing_names
        if ignored_name is None or normalized_name(name) != normalized_name(ignored_name)
    )
    if normalized_name(requested) not in existing:
        return requested
    index = 2
    while normalized_name("{} ({})".format(requested, index)) in existing:
        index += 1
    return "{} ({})".format(requested, index)


def _field_map(fields):
    return dict((field.key, field) for field in fields)


def validate_definition(definition, label="Primary"):
    errors = []
    warnings = []
    if not definition.fields:
        errors.append("{} schedule needs at least one field".format(label))
        return errors, warnings

    field_map = _field_map(definition.fields)
    if len(field_map) != len(definition.fields):
        errors.append("{} schedule contains a duplicate field".format(label))

    if len(definition.filters) > MAX_FILTERS:
        errors.append("{} schedule supports at most {} filters".format(label, MAX_FILTERS))
    if len(definition.sorts) > MAX_SORTS:
        errors.append("{} schedule supports at most {} sorting/grouping fields".format(label, MAX_SORTS))

    seen_sort_keys = set()
    for item in definition.filters:
        field = field_map.get(item.field_key)
        if field is None:
            errors.append("Filter field '{}' is not in the schedule".format(item.field_name))
            continue
        if item.operator not in FILTER_OPERATORS or item.operator not in field.allowed_operators:
            errors.append("{} cannot use the {} filter".format(item.field_name, item.operator))
        if item.operator not in VALUELESS_FILTERS and item.value_kind != "string" and not safe_text(item.value).strip():
            errors.append("Filter '{}' needs a value".format(item.field_name))
        if item.operator not in VALUELESS_FILTERS:
            try:
                if item.value_kind != "double_with_units":
                    parse_filter_value(item.value, item.value_kind)
            except (TypeError, ValueError) as error:
                errors.append("Filter '{}': {}".format(item.field_name, safe_text(error)))

    for item in definition.sorts:
        if item.field_key not in field_map:
            errors.append("Sort field '{}' is not in the schedule".format(item.field_name))
        if item.field_key in seen_sort_keys:
            errors.append("Sort field '{}' is duplicated".format(item.field_name))
        seen_sort_keys.add(item.field_key)

    for field in definition.fields:
        if field.width < 0.0:
            errors.append("Column '{}' has an invalid width".format(field.name))
        if field.display != "Standard" and not field.can_total:
            errors.append("Column '{}' cannot display totals/min/max".format(field.name))

    if definition.show_grand_total_title and not definition.show_grand_total:
        warnings.append("Grand-total title is ignored until grand totals are enabled")
    if definition.show_grand_total_count and not definition.show_grand_total:
        warnings.append("Grand-total count is ignored until grand totals are enabled")
    return errors, warnings


def validate_schedule_draft(draft, existing_names=None, original_name=None):
    errors = []
    warnings = []
    if not safe_text(draft.name).strip():
        errors.append("Schedule name is required")
    if draft.mode == "create" and not draft.kind:
        errors.append("Schedule type is required")
    if draft.mode == "create" and draft.kind in (
        "regular",
        "material_takeoff",
        "key_schedule",
        "note_block",
        "area_schedule",
    ) and not draft.category_key:
        errors.append("A category, family, or area scheme is required")
    if existing_names is not None:
        suggested = unique_schedule_name(draft.name, existing_names, original_name)
        if normalized_name(suggested) != normalized_name(draft.name):
            errors.append("A schedule named '{}' already exists".format(draft.name))

    definition_errors, definition_warnings = validate_definition(draft.primary, "Primary")
    errors.extend(definition_errors)
    warnings.extend(definition_warnings)

    if draft.embedded_enabled:
        if not draft.embedded_category_key:
            errors.append("Embedded schedule category is required")
        if draft.embedded is None:
            errors.append("Embedded schedule fields have not been loaded")
        else:
            embedded_errors, embedded_warnings = validate_definition(draft.embedded, "Embedded")
            errors.extend(embedded_errors)
            warnings.extend(embedded_warnings)
    return errors, warnings


def get_presets_directory():
    """Return the 'pyNakhla Schedule Builder' directory in the user's Documents folder."""
    docs_dir = ""
    try:
        from System import Environment
        docs_dir = Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments)
    except Exception:
        pass
    if not docs_dir or not os.path.exists(docs_dir):
        docs_dir = os.path.join(os.path.expanduser("~"), "Documents")
    if not os.path.exists(docs_dir):
        userprofile = os.environ.get("USERPROFILE", "")
        if userprofile and os.path.exists(os.path.join(userprofile, "Documents")):
            docs_dir = os.path.join(userprofile, "Documents")
        elif userprofile and os.path.exists(userprofile):
            docs_dir = userprofile
        else:
            docs_dir = os.path.expanduser("~")
    target_dir = os.path.join(docs_dir, "pyNakhla Schedule Builder")
    try:
        if not os.path.exists(target_dir):
            os.makedirs(target_dir)
    except Exception:
        pass
    return target_dir


def sanitize_filename(name, fallback="preset"):
    """Sanitize string for use as a Windows file name."""
    raw = safe_text(name).strip()
    sanitized = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", raw)
    sanitized = sanitized.rstrip(". ")
    if not sanitized:
        sanitized = fallback
    return sanitized


def serialize_single_preset(preset):
    """Serialize a single Preset into pretty JSON string."""
    payload = {
        "schema_version": SCHEMA_VERSION,
        "preset": preset.to_dict(),
    }
    return json.dumps(payload, indent=2, sort_keys=True)


def deserialize_single_preset(raw, file_path=""):
    """Deserialize a single Preset from JSON string."""
    if not safe_text(raw).strip():
        return None, "Preset file is empty"
    try:
        payload = json.loads(raw)
        if int(payload.get("schema_version", 0)) not in (1, 2, SCHEMA_VERSION):
            return None, "Preset uses an unsupported schema version"
        data = payload.get("preset")
        if data is None and "name" in payload and "kind" in payload:
            data = payload
        if not isinstance(data, dict):
            return None, "Invalid preset data structure"
        preset = Preset.from_dict(data, file_path=file_path)
        if preset.name and preset.kind and preset.category_key:
            return preset, None
        return None, "Preset is missing required properties (name, kind, or category)"
    except Exception as error:
        return None, "Preset could not be read: {}".format(safe_text(error))


def get_preset_file_path(directory, preset_name):
    """Compute .json file path for a preset in the given directory."""
    filename = "{}.json".format(sanitize_filename(preset_name))
    return os.path.join(directory, filename)


def save_preset_to_file(preset, directory=None):
    """Save a single Preset to its own JSON file in directory."""
    if directory is None:
        directory = get_presets_directory()
    if not os.path.exists(directory):
        os.makedirs(directory)
    file_path = get_preset_file_path(directory, preset.name)
    payload = serialize_single_preset(preset)
    with open(file_path, "wb") as stream:
        stream.write(payload.encode("utf-8"))
    preset.file_path = file_path
    return file_path


def delete_preset_file(preset, directory=None):
    """Delete the JSON file corresponding to the preset."""
    if directory is None:
        directory = get_presets_directory()
    file_path = getattr(preset, "file_path", None)
    if not file_path or not os.path.isfile(file_path):
        file_path = get_preset_file_path(directory, preset.name)
    if file_path and os.path.isfile(file_path):
        try:
            os.remove(file_path)
            return True
        except Exception:
            return False
    return False


def load_presets_from_directory(directory=None):
    """Scan directory and load all *.json presets."""
    if directory is None:
        directory = get_presets_directory()
    presets = []
    warnings = []
    if not os.path.exists(directory):
        try:
            os.makedirs(directory)
        except Exception as err:
            return [], "Could not create presets directory: {}".format(safe_text(err))
        return [], None

    try:
        filenames = os.listdir(directory)
    except Exception as err:
        return [], "Could not read presets directory: {}".format(safe_text(err))

    for fname in filenames:
        if not fname.lower().endswith(".json"):
            continue
        fpath = os.path.join(directory, fname)
        try:
            with open(fpath, "rb") as stream:
                raw = stream.read().decode("utf-8", "replace")
            preset, err = deserialize_single_preset(raw, file_path=fpath)
            if preset is not None:
                presets.append(preset)
            elif err:
                warnings.append("{}: {}".format(fname, err))
        except Exception as err:
            warnings.append("{}: {}".format(fname, safe_text(err)))

    presets.sort(
        key=lambda p: (safe_text(p.name).lower(), safe_text(p.category_name).lower())
    )
    warning_msg = "; ".join(warnings) if warnings else None
    return presets, warning_msg


def serialize_presets(presets):
    payload = {
        "schema_version": SCHEMA_VERSION,
        "presets": [item.to_dict() for item in presets],
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def deserialize_presets(raw):
    if not safe_text(raw).strip():
        return [], None
    try:
        payload = json.loads(raw)
        if int(payload.get("schema_version", 0)) not in (1, 2, SCHEMA_VERSION):
            return [], "Custom presets use an unsupported schema version"
        presets = []
        for item in payload.get("presets", []):
            preset = Preset.from_dict(item)
            if preset.name and preset.kind and preset.category_key:
                presets.append(preset)
        return presets, None
    except Exception as error:
        return [], "Custom preset data could not be read: {}".format(safe_text(error))


def compatible_custom_presets(presets, kind, category_key):
    return [
        item for item in presets
        if item.kind == kind and item.category_key == category_key
    ]


def make_custom_preset(name, draft, file_path=""):
    data = draft.to_dict()
    # Revit ElementIds are document-local.  Text types are restored by name;
    # schema-v3 filter values carry their semantic reference descriptors.
    appearance = data.get("appearance", {})
    appearance["title_text_type_id"] = None
    appearance["header_text_type_id"] = None
    appearance["body_text_type_id"] = None
    data["appearance"] = appearance
    primary = DefinitionDraft.from_dict(data.get("primary", {}))
    primary.fields = [field for field in primary.fields if not field.locked]
    data["primary"] = primary.to_dict()
    if data.get("embedded") is not None:
        embedded = DefinitionDraft.from_dict(data.get("embedded", {}))
        embedded.fields = [field for field in embedded.fields if not field.locked]
        data["embedded"] = embedded.to_dict()
    for transient in ("mode", "target_id", "name", "template_policy"):
        data.pop(transient, None)
    return Preset(
        name,
        draft.kind,
        draft.category_key,
        data,
        builtin=False,
        category_name=draft.category_name,
        schedule_name=draft.name,
        file_path=file_path,
    )


def apply_custom_preset(preset, target_draft):
    """Apply reusable setup while retaining target identity and name."""
    result = target_draft.clone()
    data = copy.deepcopy(preset.draft_data)
    if "primary" in data:
        result.primary = DefinitionDraft.from_dict(data["primary"])
    if "appearance" in data:
        result.appearance = AppearanceDraft.from_dict(data["appearance"])
    result.embedded_enabled = bool(data.get("embedded_enabled", result.embedded_enabled))
    result.embedded_category_key = data.get(
        "embedded_category_key", result.embedded_category_key
    )
    result.embedded_category_name = data.get(
        "embedded_category_name", result.embedded_category_name
    )
    if data.get("embedded") is not None:
        result.embedded = DefinitionDraft.from_dict(data["embedded"])
    return result


def _first_matching(fields, aliases, used):
    alias_names = [normalized_name(alias) for alias in aliases]
    for alias in alias_names:
        for field in fields:
            if field.key in used or field.locked:
                continue
            if normalized_name(field.name) == alias:
                return field
    for alias in alias_names:
        for field in fields:
            if field.key in used or field.locked:
                continue
            if alias and alias in normalized_name(field.name):
                return field
    return None


def _adaptive_fields(available_fields, alias_groups, fallback_count):
    result = []
    used = set()
    for aliases in alias_groups:
        field = _first_matching(available_fields, aliases, used)
        if field is not None:
            result.append(field.clone())
            used.add(field.key)
    for field in available_fields:
        if len(result) >= fallback_count:
            break
        if field.key not in used and not field.locked:
            result.append(field.clone())
            used.add(field.key)
    return result


def build_builtin_preset(name, available_fields):
    """Create one adaptive built-in definition, or return ``None``."""
    definition = DefinitionDraft()
    if name == "Quick Count":
        definition.fields = _adaptive_fields(
            available_fields,
            (
                ("Family and Type", "Type", "Name", "Sheet Name", "View Name", "Keynote Text"),
                ("Count",),
            ),
            2,
        )
        if not definition.fields:
            return None
        sort_field = next(
            (field for field in definition.fields if normalized_name(field.name) != "count"),
            None,
        )
        if sort_field is not None:
            definition.sorts = [SortDraft(sort_field.key, sort_field.name)]
        definition.itemized = False
        definition.show_grand_total = True
        definition.show_grand_total_count = True
        definition.show_grand_total_title = True
    elif name == "Detailed Inventory":
        definition.fields = _adaptive_fields(
            available_fields,
            (
                ("Family and Type", "Type", "Name"),
                ("Type Mark",),
                ("Mark", "Sheet Number", "View Name"),
                ("Level", "Reference Level", "Base Level"),
                ("Count",),
            ),
            5,
        )
        if not definition.fields:
            return None
        for field in definition.fields[:2]:
            if normalized_name(field.name) != "count":
                definition.sorts.append(SortDraft(field.key, field.name))
        definition.itemized = True
    elif name == "QA Review":
        definition.fields = _adaptive_fields(
            available_fields,
            (
                ("Element ID", "Id", "Mark", "Sheet Number"),
                ("Family and Type", "Type", "Name"),
                ("Workset",),
                ("Phase Created", "Phase"),
                ("Design Option",),
                ("Comments", "Sheet Issue Date"),
            ),
            6,
        )
        if not definition.fields:
            return None
        definition.itemized = True
    else:
        return None
    return definition


def change_summary(original, draft):
    if original is None:
        lines = [
            "Create {} schedule '{}'".format(draft.kind.replace("_", " "), draft.name),
            "Primary fields: {}".format(len(draft.primary.fields)),
            "Filters: {} | Sorting/grouping: {}".format(
                len(draft.primary.filters), len(draft.primary.sorts)
            ),
        ]
        if draft.embedded_enabled and draft.embedded is not None:
            lines.append("Embedded fields: {}".format(len(draft.embedded.fields)))
        return lines

    lines = ["Modify schedule '{}'".format(draft.name)]
    if original.name != draft.name:
        lines.append("Rename: '{}' → '{}'".format(original.name, draft.name))
    for label, old_definition, new_definition in (
        ("Primary", original.primary, draft.primary),
        ("Embedded", original.embedded, draft.embedded),
    ):
        if old_definition is None and new_definition is None:
            continue
        old_value = old_definition.to_dict() if old_definition is not None else None
        new_value = new_definition.to_dict() if new_definition is not None else None
        if old_value != new_value:
            lines.append("{} schedule setup will change".format(label))
    if original.appearance.to_dict() != draft.appearance.to_dict():
        lines.append("Schedule appearance will change")
    if len(lines) == 1:
        lines.append("No schedule setup changes detected")
    return lines
