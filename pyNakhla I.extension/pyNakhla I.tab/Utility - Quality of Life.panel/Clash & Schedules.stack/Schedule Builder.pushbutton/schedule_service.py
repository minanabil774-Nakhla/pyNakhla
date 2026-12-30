# -*- coding: utf-8 -*-
"""Prepare portable Schedule Builder presets for creation in another document.

This module contains the non-UI preset resolution used by batch and
multi-project workflows.  It deliberately prepares drafts only; callers remain
responsible for applying the returned draft inside the appropriate Revit
transaction.
"""

from __future__ import print_function

from schedule_core import (
    DefinitionDraft,
    ScheduleDraft,
    VALUELESS_FILTERS,
    apply_custom_preset,
    build_builtin_preset,
    safe_text,
    validate_schedule_draft,
)
from schedule_revit import (
    default_key_parameter_name,
    get_category_choices,
    get_text_type_choices,
    id_value,
    probe_create,
    resolve_filter_reference,
)


def _definition_copy(value):
    """Return a detached DefinitionDraft for a draft or serialized dictionary."""
    if value is None:
        return DefinitionDraft()
    if isinstance(value, dict):
        return DefinitionDraft.from_dict(value)
    to_dict = getattr(value, "to_dict", None)
    if to_dict is None:
        raise TypeError("Saved definition must be a DefinitionDraft or dictionary")
    return DefinitionDraft.from_dict(to_dict())


def _field_label(field):
    return safe_text(getattr(field, "name", "") or getattr(field, "key", ""))


def _filter_label(item):
    field_name = safe_text(getattr(item, "field_name", ""))
    operator = safe_text(getattr(item, "operator", ""))
    if field_name and operator:
        return "{} ({})".format(field_name, operator)
    return field_name or safe_text(getattr(item, "field_key", "")) or "Unnamed filter"


def _schedule_name_key(value):
    """Return a Unicode-friendly, case-insensitive schedule-name key."""
    return safe_text(value).strip().lower()


def _unique_schedule_name(requested, existing_names):
    requested = safe_text(requested).strip() or "Schedule"
    existing = set(_schedule_name_key(name) for name in existing_names or [])
    if _schedule_name_key(requested) not in existing:
        return requested
    index = 2
    while _schedule_name_key("{} ({})".format(requested, index)) in existing:
        index += 1
    return "{} ({})".format(requested, index)


def resolve_definition(saved, available, current=None, strict=True, doc=None):
    """Resolve a saved definition against fields available in a target project.

    Saved field formatting is copied onto fresh target-project descriptors so
    that the returned draft contains valid source identifiers and capability
    information.  ElementId-valued filters are resolved from their schema-v3
    semantic descriptors.  In strict mode an unavailable field, dangling
    filter/sort field, or unresolved reference makes the preset incompatible.
    In non-strict mode incompatible entries are skipped and described in
    ``warnings``.
    """
    result = _definition_copy(saved)
    current_definition = _definition_copy(current)
    available_fields = list(available or [])
    available_by_key = {}
    for field in available_fields:
        available_by_key.setdefault(field.key, []).append(field)
    warnings = []
    resolved = []
    missing = []
    field_key_map = {}
    field_keys_by_saved_key = {}

    for saved_field in result.fields:
        is_project_field = ":project:" in safe_text(
            saved_field.key
        ).lower()
        candidates = available_by_key.get(saved_field.key, [])
        source = candidates[0] if len(candidates) == 1 else None
        if len(candidates) > 1:
            exact_candidates = [
                field
                for field in candidates
                if _schedule_name_key(getattr(field, "name", ""))
                == _schedule_name_key(getattr(saved_field, "name", ""))
                and safe_text(getattr(field, "field_type", ""))
                == safe_text(getattr(saved_field, "field_type", ""))
                and safe_text(getattr(field, "value_kind", ""))
                == safe_text(getattr(saved_field, "value_kind", ""))
            ]
            if len(exact_candidates) == 1:
                source = exact_candidates[0]
        if source is not None and is_project_field:
            if not (
                _schedule_name_key(getattr(source, "name", ""))
                == _schedule_name_key(getattr(saved_field, "name", ""))
                and safe_text(getattr(source, "field_type", ""))
                == safe_text(getattr(saved_field, "field_type", ""))
                and safe_text(getattr(source, "value_kind", ""))
                == safe_text(getattr(saved_field, "value_kind", ""))
            ):
                source = None
        # Schema v1/v2 used an ASCII-only project-parameter name key. For a
        # non-Latin name that key lost the name completely. Migrate only when
        # one exact Unicode name/type match exists; never guess among matches.
        if (
            source is None
            and is_project_field
        ):
            candidates = [
                field
                for field in available_fields
                if _schedule_name_key(getattr(field, "name", ""))
                == _schedule_name_key(getattr(saved_field, "name", ""))
                and safe_text(getattr(field, "field_type", ""))
                == safe_text(getattr(saved_field, "field_type", ""))
                and safe_text(getattr(field, "value_kind", ""))
                == safe_text(getattr(saved_field, "value_kind", ""))
            ]
            if len(candidates) == 1:
                source = candidates[0]
        if source is None:
            missing.append(_field_label(saved_field))
            continue
        field = source.clone()
        field.heading = saved_field.heading
        field.hidden = saved_field.hidden
        field.width = saved_field.width
        field.alignment = saved_field.alignment
        field.orientation = saved_field.orientation
        field.display = saved_field.display
        field.label = field.display_name
        resolved.append(field)
        identity = (
            saved_field.key,
            _schedule_name_key(getattr(saved_field, "name", "")),
        )
        field_key_map[identity] = field.key
        field_keys_by_saved_key.setdefault(saved_field.key, set()).add(
            field.key
        )

    def _resolved_field_key(saved_key, saved_name):
        mapped = field_key_map.get(
            (saved_key, _schedule_name_key(saved_name))
        )
        if mapped:
            return mapped
        choices = field_keys_by_saved_key.get(saved_key, set())
        if len(choices) == 1:
            return next(iter(choices))
        return saved_key if saved_key in set(field.key for field in resolved) else None

    resolved_keys = set(field.key for field in resolved)
    locked = []
    for field in current_definition.fields:
        if field.locked and field.key not in resolved_keys:
            locked.append(field.clone())
            resolved_keys.add(field.key)
    if locked:
        resolved.extend(locked)
        warnings.append(
            "Preserved {} calculated/combined field(s)".format(len(locked))
        )

    missing_filters = []
    legacy_reference_filters = []
    unresolved_reference_filters = []
    resolved_filters = []
    for item in result.filters:
        target_field_key = _resolved_field_key(
            item.field_key, item.field_name
        )
        if target_field_key not in resolved_keys:
            missing_filters.append(_filter_label(item))
            continue
        item.field_key = target_field_key
        if (
            safe_text(item.value_kind).lower() == "element_id"
            and safe_text(item.operator) not in VALUELESS_FILTERS
        ):
            reference = getattr(item, "value_reference", None)
            if not isinstance(reference, dict):
                legacy_reference_filters.append(_filter_label(item))
                continue
            try:
                if doc is None:
                    raise ValueError(
                        "A target Revit document is required for this filter"
                    )
                target_id = resolve_filter_reference(doc, reference)
                item.value = safe_text(id_value(target_id))
            except Exception as error:
                unresolved_reference_filters.append(
                    "{}: {}".format(_filter_label(item), safe_text(error))
                )
                continue
        resolved_filters.append(item)

    missing_sorts = []
    resolved_sorts = []
    for item in result.sorts:
        target_field_key = _resolved_field_key(
            item.field_key, item.field_name
        )
        if target_field_key not in resolved_keys:
            missing_sorts.append(
                safe_text(item.field_name or item.field_key) or "Unnamed sort field"
            )
            continue
        item.field_key = target_field_key
        resolved_sorts.append(item)

    incompatibilities = []
    if missing:
        incompatibilities.append(
            "Unavailable saved fields: {}".format(", ".join(missing))
        )
    if missing_filters:
        incompatibilities.append(
            "Unavailable saved filter fields: {}".format(
                ", ".join(missing_filters)
            )
        )
    if missing_sorts:
        incompatibilities.append(
            "Unavailable saved sort fields: {}".format(", ".join(missing_sorts))
        )
    if legacy_reference_filters:
        incompatibilities.append(
            "These ElementId filters were saved without portable references: "
            "{}. Open each source schedule in Schedule Builder and resave its "
            "preset".format(", ".join(legacy_reference_filters))
        )
    if unresolved_reference_filters:
        incompatibilities.append(
            "Portable ElementId filters could not be resolved: {}".format(
                "; ".join(unresolved_reference_filters)
            )
        )
    if strict and incompatibilities:
        raise ValueError("; ".join(incompatibilities))

    if missing:
        warnings.append("Skipped unavailable fields: {}".format(", ".join(missing)))
    if missing_filters:
        warnings.append(
            "Skipped filters whose fields are unavailable: {}".format(
                ", ".join(missing_filters)
            )
        )
    if missing_sorts:
        warnings.append(
            "Skipped sorting/grouping whose fields are unavailable: {}".format(
                ", ".join(missing_sorts)
            )
        )
    if legacy_reference_filters:
        warnings.append(
            "Skipped legacy ElementId filters; open the source schedules in "
            "Schedule Builder and resave their presets: {}".format(
                ", ".join(legacy_reference_filters)
            )
        )
    if unresolved_reference_filters:
        warnings.append(
            "Skipped ElementId filters that had no unique target-project "
            "match: {}".format(
                "; ".join(unresolved_reference_filters)
            )
        )

    result.fields = resolved
    result.filters = resolved_filters
    result.sorts = resolved_sorts
    return result, warnings


def choice_by_key(choices, key, label=""):
    choices = list(choices or [])
    key_matches = [choice for choice in choices if choice.key == key]
    label_key = _schedule_name_key(label)
    label_matches = []
    if label_key:
        label_matches = [
            choice
            for choice in choices
            if _schedule_name_key(getattr(choice, "label", "")) == label_key
        ]
    name_derived_key = safe_text(key).startswith(
        ("family:", "area-scheme:")
    )
    if name_derived_key and label_key:
        combined = [
            choice for choice in key_matches if choice in label_matches
        ]
        if len(combined) == 1:
            return combined[0]
        # Legacy normalized keys may collide or not match the new Unicode key.
        # An exact label is the only safe migration identity.
        if len(label_matches) == 1:
            return label_matches[0]
        return None
    if len(key_matches) == 1:
        return key_matches[0]
    if len(key_matches) > 1:
        combined = [
            choice for choice in key_matches if choice in label_matches
        ]
        return combined[0] if len(combined) == 1 else None
    if len(label_matches) == 1:
        return label_matches[0]
    return None


def _choice_id_value(choice):
    """Read a Revit ElementId while remaining friendly to lightweight tests."""
    try:
        return id_value(choice.value)
    except Exception:
        return int(choice.value)


def _resolve_appearance_text_types(doc, draft):
    """Replace document-local appearance IDs using portable saved type names."""
    choices = list(get_text_type_choices(doc) or [])
    by_name = {}
    for choice in choices:
        label = safe_text(getattr(choice, "label", "")).strip()
        if label and label.lower() not in by_name:
            by_name[label.lower()] = choice

    warnings = []
    for role, id_name, text_name in (
        ("title", "title_text_type_id", "title_text_type_name"),
        ("header", "header_text_type_id", "header_text_type_name"),
        ("body", "body_text_type_id", "body_text_type_name"),
    ):
        saved_name = safe_text(getattr(draft.appearance, text_name, "")).strip()
        # Never retain a serialized ElementId: it belongs to the source model.
        setattr(draft.appearance, id_name, None)
        if not saved_name:
            continue
        choice = by_name.get(saved_name.lower())
        if choice is None:
            warnings.append(
                "{} text type '{}' is unavailable; the target project's "
                "default will be used".format(role.capitalize(), saved_name)
            )
            continue
        try:
            setattr(draft.appearance, id_name, _choice_id_value(choice))
            setattr(draft.appearance, text_name, safe_text(choice.label))
        except Exception as error:
            warnings.append(
                "{} text type '{}' could not be resolved: {}".format(
                    role.capitalize(), saved_name, safe_text(error)
                )
            )
    return warnings


def _probe_or_raise(doc, kind, selector, embedded_selector=None):
    probe = probe_create(doc, kind, selector, embedded_selector)
    if probe.warnings:
        raise ValueError(
            "Could not inspect fields in the target project: {}".format(
                "; ".join(safe_text(item) for item in probe.warnings)
            )
        )
    return probe


def build_create_draft_from_preset(
    doc, preset, reserved_names, strict=True
):
    """Build and validate a create-mode schedule draft for ``doc``.

    Returns ``(draft, category_selector, warnings)`` without creating a
    schedule.  Built-in presets retain their adaptive field-selection behavior;
    custom presets are resolved strictly by portable category and field keys.
    """
    if preset is None:
        raise ValueError("A schedule preset is required")

    preset_name = safe_text(getattr(preset, "name", "")).strip()
    kind = safe_text(getattr(preset, "kind", "")).strip()
    category_key = safe_text(getattr(preset, "category_key", "")).strip()
    category_name = safe_text(getattr(preset, "category_name", "")).strip()
    if not kind:
        raise ValueError("Preset '{}' has no schedule type".format(preset_name))
    if not category_key:
        raise ValueError("Preset '{}' has no category".format(preset_name))

    try:
        choices = get_category_choices(doc, kind)
    except Exception as error:
        raise ValueError(
            "Categories for preset '{}' could not be read: {}".format(
                preset_name, safe_text(error)
            )
        )
    selector = choice_by_key(choices, category_key, category_name)
    if selector is None:
        raise ValueError(
            "Category '{}' is unavailable in the target project".format(
                category_name or category_key
            )
        )

    probe = _probe_or_raise(doc, kind, selector)
    names = list(reserved_names or [])
    requested_name = (
        safe_text(getattr(preset, "schedule_name", "")).strip()
        or preset_name
        or "Schedule"
    )

    draft = ScheduleDraft()
    draft.mode = "create"
    draft.kind = kind
    draft.category_key = selector.key
    draft.category_name = safe_text(selector.label)
    draft.name = _unique_schedule_name(requested_name, names)
    if kind == "key_schedule":
        draft.key_parameter_name = default_key_parameter_name(doc, selector)

    warnings = []
    if bool(getattr(preset, "builtin", False)):
        definition = build_builtin_preset(preset_name, probe.primary_fields)
        if definition is None:
            raise ValueError(
                "Built-in preset '{}' has no useful fields in this project".format(
                    preset_name
                )
            )
        try:
            draft.primary, definition_warnings = resolve_definition(
                definition,
                probe.primary_fields,
                DefinitionDraft(),
                strict=strict,
                doc=doc,
            )
        except ValueError as error:
            raise ValueError(
                "Built-in preset '{}' is incompatible: {}".format(
                    preset_name, safe_text(error)
                )
            )
        warnings.extend(definition_warnings)
    else:
        draft = apply_custom_preset(preset, draft)
        # Presets carry reusable setup, never target-document identity.
        draft.mode = "create"
        draft.kind = kind
        draft.category_key = selector.key
        draft.category_name = safe_text(selector.label)
        draft.name = _unique_schedule_name(requested_name, names)
        if kind == "key_schedule" and not safe_text(draft.key_parameter_name).strip():
            draft.key_parameter_name = default_key_parameter_name(doc, selector)

        try:
            draft.primary, definition_warnings = resolve_definition(
                draft.primary,
                probe.primary_fields,
                DefinitionDraft(),
                strict=strict,
                doc=doc,
            )
        except ValueError as error:
            raise ValueError(
                "Primary definition for preset '{}' is incompatible: {}".format(
                    preset_name, safe_text(error)
                )
            )
        warnings.extend(definition_warnings)

        if draft.embedded_enabled:
            embedded_choice = choice_by_key(
                probe.embedded_choices,
                draft.embedded_category_key,
                draft.embedded_category_name,
            )
            if embedded_choice is None:
                message = "Embedded category '{}' is unavailable in the target project".format(
                    safe_text(
                        draft.embedded_category_name
                        or draft.embedded_category_key
                        or "Unknown"
                    )
                )
                if strict:
                    raise ValueError(message)
                draft.embedded_enabled = False
                draft.embedded = None
                warnings.append("{}; embedded setup was skipped".format(message))
            else:
                embedded_probe = _probe_or_raise(
                    doc, kind, selector, embedded_choice
                )
                try:
                    draft.embedded, embedded_warnings = resolve_definition(
                        draft.embedded or DefinitionDraft(),
                        embedded_probe.embedded_fields,
                        DefinitionDraft(),
                        strict=strict,
                        doc=doc,
                    )
                except ValueError as error:
                    raise ValueError(
                        "Embedded definition for preset '{}' is incompatible: {}".format(
                            preset_name, safe_text(error)
                        )
                    )
                warnings.extend(embedded_warnings)

        warnings.extend(_resolve_appearance_text_types(doc, draft))

    # Name uniqueness was resolved above with a Unicode-friendly exact
    # comparison; the core normalizer intentionally ignores punctuation for
    # portable field lookup and is not appropriate for schedule identity.
    errors, validation_warnings = validate_schedule_draft(draft)
    warnings.extend(validation_warnings)
    if errors:
        raise ValueError(
            "Preset '{}' cannot create a valid schedule: {}".format(
                preset_name or requested_name, "; ".join(errors)
            )
        )
    return draft, selector, warnings
