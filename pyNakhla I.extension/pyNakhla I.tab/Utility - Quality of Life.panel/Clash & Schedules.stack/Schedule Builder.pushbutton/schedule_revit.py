# -*- coding: utf-8 -*-
"""Revit API adapter for the Schedule Builder command."""

from __future__ import print_function

import clr

from System import Double, Int64
from System.Collections.Generic import List

from Autodesk.Revit import DB
from Autodesk.Revit.DB.Electrical import PanelScheduleView

from schedule_core import (
    AppearanceDraft,
    DefinitionDraft,
    FieldDraft,
    FilterDraft,
    ScheduleDraft,
    SortDraft,
    enum_text,
    normalized_name,
    parse_filter_value,
    portable_name_key,
    safe_text,
    stable_field_key,
)


KIND_CHOICES = (
    ("Regular Schedule", "regular"),
    ("Material Takeoff", "material_takeoff"),
    ("Key Schedule", "key_schedule"),
    ("Sheet List", "sheet_list"),
    ("View List", "view_list"),
    ("Note Block", "note_block"),
    ("Keynote Legend", "keynote_legend"),
    ("Area Schedule", "area_schedule"),
)

TEMPLATE_POLICY_CHOICES = (
    ("Keep template — unlocked settings only", "keep"),
    ("Detach template", "detach"),
    ("Edit shared template", "edit_template"),
)

FILTER_OPERATOR_NAMES = (
    "Equal",
    "NotEqual",
    "GreaterThan",
    "GreaterThanOrEqual",
    "LessThan",
    "LessThanOrEqual",
    "Contains",
    "NotContains",
    "BeginsWith",
    "NotBeginsWith",
    "EndsWith",
    "NotEndsWith",
    "HasValue",
    "HasNoValue",
    "HasParameter",
)

SECTION_PARAMETER_MAP = {
    "fields": DB.BuiltInParameter.SCHEDULE_FIELDS_PARAM,
    "filters": DB.BuiltInParameter.SCHEDULE_FILTER_PARAM,
    "grouping": DB.BuiltInParameter.SCHEDULE_GROUP_PARAM,
    "formatting": DB.BuiltInParameter.SCHEDULE_FORMAT_PARAM,
    "appearance": DB.BuiltInParameter.SCHEDULE_SHEET_APPEARANCE_PARAM,
    "embedded": DB.BuiltInParameter.SCHEDULE_EMBEDDED_PARAM,
}


class _ScheduleFailuresPreprocessor(DB.IFailuresPreprocessor):
    """Resolve warnings and force a clean rollback for transaction errors."""

    def PreprocessFailures(self, failures_accessor):
        has_error = False
        try:
            messages = failures_accessor.GetFailureMessages()
        except Exception:
            return DB.FailureProcessingResult.ProceedWithRollBack
        for failure in messages:
            try:
                if failure.GetSeverity() == DB.FailureSeverity.Warning:
                    failures_accessor.DeleteWarning(failure)
                else:
                    has_error = True
            except Exception:
                has_error = True
        if has_error:
            return DB.FailureProcessingResult.ProceedWithRollBack
        return DB.FailureProcessingResult.Continue


def _start_transaction(transaction):
    status = transaction.Start()
    if status != DB.TransactionStatus.Started:
        raise ValueError(
            "Revit could not start the transaction (status '{}')".format(status)
        )
    preprocessor = _ScheduleFailuresPreprocessor()
    options = transaction.GetFailureHandlingOptions()
    options = options.SetFailuresPreprocessor(preprocessor)
    options = options.SetClearAfterRollback(True)
    options = options.SetDelayedMiniWarnings(False)
    options = options.SetForcedModalHandling(False)
    transaction.SetFailureHandlingOptions(options)
    # The caller retains this object through Commit so IronPython cannot
    # collect the managed callback while Revit still references it.
    return preprocessor


def _rollback_transaction(transaction):
    status = transaction.GetStatus()
    if status == DB.TransactionStatus.Started:
        result = transaction.RollBack()
        if result != DB.TransactionStatus.RolledBack:
            raise ValueError(
                "Revit could not roll back the transaction (status '{}')".format(
                    result
                )
            )
    elif status == DB.TransactionStatus.Pending:
        raise ValueError(
            "Revit transaction failure handling is still pending; rollback is unsafe"
        )


def _commit_transaction(transaction):
    status = transaction.Commit()
    if status == DB.TransactionStatus.Pending:
        status = transaction.GetStatus()
    if status != DB.TransactionStatus.Committed:
        raise ValueError(
            "Revit returned transaction status '{}'".format(status)
        )


def _dispose_transaction(transaction):
    try:
        if transaction.GetStatus() != DB.TransactionStatus.Pending:
            transaction.Dispose()
    except Exception:
        pass


class Choice(object):
    def __init__(self, label, key, value=None, data=None):
        self.label = safe_text(label)
        self.key = safe_text(key)
        self.value = value
        self.data = data

    @property
    def DisplayName(self):
        return self.label

    def __str__(self):
        return self.label

    def ToString(self):
        return self.label


class ScheduleTarget(object):
    def __init__(self, schedule, supported=True, reason=""):
        self.schedule = schedule
        self.supported = bool(supported)
        self.reason = safe_text(reason)
        suffix = "" if self.supported else " — Unsupported: {}".format(self.reason)
        self.label = "{}{}".format(safe_text(schedule.Name), suffix)

    @property
    def DisplayName(self):
        return self.label

    def __str__(self):
        return self.label

    def ToString(self):
        return self.label


class ProbeResult(object):
    def __init__(self):
        self.primary_fields = []
        self.embedded_fields = []
        self.embedded_choices = []
        self.can_filter_primary = True
        self.can_filter_embedded = True
        self.warnings = []


class ScheduleApplyError(Exception):
    """Stage-aware exception surfaced to the Schedule Builder diagnostics."""

    def __init__(self, stage, draft, original):
        self.stage = safe_text(stage)
        self.schedule_name = safe_text(getattr(draft, "name", ""))
        self.kind = safe_text(getattr(draft, "kind", ""))
        self.category = safe_text(
            getattr(draft, "category_name", "")
            or getattr(draft, "category_key", "")
        )
        self.original = original
        message = "{} | schedule='{}' | type='{}' | category='{}' | {}".format(
            self.stage,
            self.schedule_name,
            self.kind,
            self.category,
            safe_text(original),
        )
        Exception.__init__(self, message)


def _apply_error(stage, draft, error):
    if isinstance(error, ScheduleApplyError):
        return error
    return ScheduleApplyError(stage, draft, error)


def id_value(element_id):
    try:
        return int(element_id.Value)
    except Exception:
        return int(element_id.IntegerValue)


def element_id(value):
    if isinstance(value, DB.ElementId):
        return value
    try:
        return DB.ElementId(value)              # BuiltInCategory / BuiltInParameter
    except Exception:
        pass
    try:
        return DB.ElementId(Int64(int(value)))  # Revit 2026 rejects a plain Python int
    except Exception:
        return DB.ElementId(int(value))         # Revit 2023: 32-bit ids only


def invalid_id_value():
    return id_value(DB.ElementId.InvalidElementId)


def same_id(left, right):
    try:
        return id_value(left) == id_value(right)
    except Exception:
        return False


def enum_member(enum_type, name, fallback=None):
    try:
        return getattr(enum_type, enum_text(name))
    except Exception:
        return fallback


def category_name(doc, category_id):
    """Return Revit's localized category name for an ElementId.

    ``Categories.get_Item`` has different overload resolution behavior between
    pyRevit engines when it receives an ElementId.  Category.GetCategory is the
    API intended for IDs returned by ViewSchedule.GetValidCategories*.
    """
    try:
        category = DB.Category.GetCategory(doc, category_id)
        if category is not None and category.Name:
            return safe_text(category.Name)
    except Exception:
        pass
    try:
        category = doc.Settings.Categories.get_Item(category_id)
        if category is not None and category.Name:
            return safe_text(category.Name)
    except Exception:
        pass
    return "Category {}".format(id_value(category_id))


def category_key(category_id):
    if same_id(category_id, DB.ElementId.InvalidElementId):
        return "multi-category"
    return "category:{}".format(id_value(category_id))


def _sorted_category_choices(doc, ids, include_multi=False, exclude_areas=False):
    choices = []
    areas_value = id_value(element_id(DB.BuiltInCategory.OST_Areas))
    for category_id in ids:
        try:
            if exclude_areas and id_value(category_id) == areas_value:
                continue
            choices.append(
                Choice(category_name(doc, category_id), category_key(category_id), category_id)
            )
        except Exception:
            continue
    choices.sort(key=lambda item: item.label.lower())
    if include_multi:
        choices.insert(
            0,
            Choice(
                "<Multi-Category>",
                "multi-category",
                DB.ElementId.InvalidElementId,
            ),
        )
    return choices


def get_category_choices(doc, kind):
    if kind == "regular":
        return _sorted_category_choices(
            doc,
            DB.ViewSchedule.GetValidCategoriesForSchedule(),
            include_multi=True,
            exclude_areas=True,
        )
    if kind == "material_takeoff":
        return _sorted_category_choices(
            doc,
            DB.ViewSchedule.GetValidCategoriesForMaterialTakeoff(),
            include_multi=True,
        )
    if kind == "key_schedule":
        return _sorted_category_choices(
            doc,
            DB.ViewSchedule.GetValidCategoriesForKeySchedule(),
        )
    if kind == "note_block":
        result = []
        try:
            family_ids = DB.ViewSchedule.GetValidFamiliesForNoteBlock(doc)
        except Exception:
            family_ids = []
        for family_id in family_ids:
            family = doc.GetElement(family_id)
            if family is not None:
                key = "family:{}".format(portable_name_key(family.Name))
                result.append(Choice(family.Name, key, family.Id, family))
        return sorted(result, key=lambda item: item.label.lower())
    if kind == "area_schedule":
        schemes = DB.FilteredElementCollector(doc).OfClass(DB.AreaScheme).ToElements()
        return sorted(
            [
                Choice(
                    scheme.Name,
                    "area-scheme:{}".format(portable_name_key(scheme.Name)),
                    scheme.Id,
                    scheme,
                )
                for scheme in schemes
            ],
            key=lambda item: item.label.lower(),
        )
    return [Choice("Not required", "not-required", DB.ElementId.InvalidElementId)]


def get_text_type_choices(doc):
    result = []
    for text_type in DB.FilteredElementCollector(doc).OfClass(DB.TextNoteType):
        label = _element_display_name(text_type) or "Text Type"
        result.append(Choice(label, "text:{}".format(id_value(text_type.Id)), text_type.Id))
    return sorted(result, key=lambda item: item.label.lower())


def _runtime_class_name(value):
    try:
        return safe_text(value.GetType().FullName)
    except Exception:
        try:
            return safe_text(type(value).__name__)
        except Exception:
            return ""


def _element_display_name(element):
    """Read an element/type name without assuming a language or engine."""
    if element is None:
        return ""
    try:
        value = safe_text(element.Name).strip()
        if value:
            return value
    except Exception:
        pass
    for parameter_name in ("SYMBOL_NAME_PARAM", "ALL_MODEL_TYPE_NAME"):
        try:
            builtin = getattr(DB.BuiltInParameter, parameter_name)
            parameter = element.get_Parameter(builtin)
            if parameter is not None:
                value = safe_text(parameter.AsString()).strip()
                if value:
                    return value
        except Exception:
            continue
    return ""


def _element_family_name(element):
    """Return a portable family label for types and family-backed elements."""
    if element is None:
        return ""
    try:
        value = safe_text(element.FamilyName).strip()
        if value:
            return value
    except Exception:
        pass
    try:
        family = element.Family
        value = _element_display_name(family)
        if value:
            return value
    except Exception:
        pass
    try:
        symbol = element.Symbol
        value = safe_text(symbol.FamilyName).strip()
        if value:
            return value
        value = _element_display_name(symbol.Family)
        if value:
            return value
    except Exception:
        pass
    return ""


def _element_category_parts(element):
    try:
        category = element.Category
        if category is None:
            return None, ""
        return id_value(category.Id), safe_text(category.Name).strip()
    except Exception:
        return None, ""


def _design_option_set_name(doc, option):
    """Return the option-set name used to disambiguate duplicate option names."""
    try:
        builtin = getattr(DB.BuiltInParameter, "OPTION_SET_ID")
        parameter = option.get_Parameter(builtin)
        if parameter is not None:
            option_set = doc.GetElement(parameter.AsElementId())
            return _element_display_name(option_set)
    except Exception:
        pass
    try:
        option_set = doc.GetElement(option.OptionSetId)
        return _element_display_name(option_set)
    except Exception:
        return ""


def _workset_from_raw_id(doc, raw_value):
    try:
        workset_id = DB.WorksetId(int(raw_value))
        return doc.GetWorksetTable().GetWorkset(workset_id)
    except Exception:
        return None


def _field_uses_builtin(field, builtin):
    try:
        token = ":builtin:{}".format(id_value(element_id(builtin)))
        return token in safe_text(getattr(field, "key", ""))
    except Exception:
        return False


def _filter_value_reference(doc, filter_element_id, field=None):
    """Describe an ElementId filter value without retaining document identity."""
    raw_value = id_value(filter_element_id)
    # WorksetId and ElementId occupy separate API domains and may share the
    # same integer.  Use the stable built-in field identity before asking the
    # document for an Element with that number.
    try:
        workset_builtin = DB.BuiltInParameter.ELEM_PARTITION_PARAM
    except Exception:
        workset_builtin = None
    if workset_builtin is not None and _field_uses_builtin(
        field, workset_builtin
    ):
        workset = _workset_from_raw_id(doc, raw_value)
        if workset is not None:
            return {
                "kind": "workset",
                "name": safe_text(workset.Name).strip(),
                "class_name": "Autodesk.Revit.DB.Workset",
                "category_id": None,
                "category_name": "",
                "family_name": "",
                "group_name": "",
                "source_id": raw_value,
            }

    element = None
    try:
        element = doc.GetElement(filter_element_id)
    except Exception:
        pass

    if element is None:
        workset = _workset_from_raw_id(doc, raw_value)
        if workset is not None:
            return {
                "kind": "workset",
                "name": safe_text(workset.Name).strip(),
                "class_name": "Autodesk.Revit.DB.Workset",
                "category_id": None,
                "category_name": "",
                "family_name": "",
                "group_name": "",
                "source_id": raw_value,
            }
        # InvalidElementId and other negative API sentinels are stable across
        # documents and can therefore be carried explicitly.
        if raw_value <= 0:
            return {
                "kind": "special_id",
                "name": "",
                "class_name": "",
                "category_id": None,
                "category_name": "",
                "family_name": "",
                "group_name": "",
                "source_id": raw_value,
            }
        return {
            "kind": "unresolved",
            "name": "",
            "class_name": "",
            "category_id": None,
            "category_name": "",
            "family_name": "",
            "group_name": "",
            "source_id": raw_value,
        }

    if isinstance(element, DB.Level):
        kind = "level"
    elif isinstance(element, DB.Phase):
        kind = "phase"
    elif isinstance(element, DB.Material):
        kind = "material"
    elif isinstance(element, DB.DesignOption):
        kind = "design_option"
    elif isinstance(element, DB.ElementType):
        kind = "element_type"
    else:
        kind = "element"

    category_id_value, category_label = _element_category_parts(element)
    return {
        "kind": kind,
        "name": _element_display_name(element),
        "class_name": _runtime_class_name(element),
        "category_id": category_id_value,
        "category_name": category_label,
        "family_name": _element_family_name(element),
        "group_name": (
            _design_option_set_name(doc, element)
            if kind == "design_option"
            else ""
        ),
        "source_id": raw_value,
    }


def describe_filter_reference(doc, value, field=None):
    """Return a portable descriptor for an ElementId entered in the builder."""
    descriptor = _filter_value_reference(doc, element_id(value), field)
    if safe_text(descriptor.get("kind", "")) == "unresolved":
        raise ValueError(
            "ElementId '{}' does not resolve to an element or workset in this "
            "project".format(safe_text(value))
        )
    return descriptor


def _reference_elements(doc, kind):
    try:
        if kind == "level":
            return list(DB.FilteredElementCollector(doc).OfClass(DB.Level))
        if kind == "phase":
            return list(doc.Phases)
        if kind == "material":
            return list(DB.FilteredElementCollector(doc).OfClass(DB.Material))
        if kind == "design_option":
            return list(DB.FilteredElementCollector(doc).OfClass(DB.DesignOption))
        if kind == "element_type":
            return list(
                DB.FilteredElementCollector(doc).WhereElementIsElementType()
            )
        return list(
            DB.FilteredElementCollector(doc).WhereElementIsNotElementType()
        )
    except Exception:
        return []


def _exact_text(left, right):
    """Compare names exactly while tolerating API whitespace at their edges."""
    return safe_text(left).strip() == safe_text(right).strip()


def _reference_matches(doc, element, descriptor):
    saved_name = safe_text(descriptor.get("name", "")).strip()
    if not saved_name or not _exact_text(_element_display_name(element), saved_name):
        return False

    saved_class = safe_text(descriptor.get("class_name", "")).strip()
    if saved_class and _runtime_class_name(element) != saved_class:
        return False

    saved_category_id = descriptor.get("category_id")
    saved_category_name = safe_text(descriptor.get("category_name", "")).strip()
    candidate_category_id, candidate_category_name = _element_category_parts(element)
    try:
        saved_category_id = int(saved_category_id)
    except Exception:
        saved_category_id = None
    # Built-in category ids are stable across projects and Revit languages.
    # Document-local subcategories are matched by their exact Unicode name.
    if saved_category_id is not None and saved_category_id < 0:
        if candidate_category_id != saved_category_id:
            return False
    elif saved_category_name and not _exact_text(
        candidate_category_name, saved_category_name
    ):
        return False

    saved_family = safe_text(descriptor.get("family_name", "")).strip()
    if saved_family and not _exact_text(
        _element_family_name(element), saved_family
    ):
        return False

    saved_group = safe_text(descriptor.get("group_name", "")).strip()
    if saved_group and not _exact_text(
        _design_option_set_name(doc, element), saved_group
    ):
        return False
    return True


def resolve_filter_reference(doc, descriptor):
    """Resolve one schema-v3 filter reference to a target-document ElementId.

    Resolution deliberately requires one exact semantic match.  Guessing among
    duplicate type/material/option names could silently change schedule data.
    """
    if not isinstance(descriptor, dict):
        raise ValueError(
            "This ElementId filter has no portable reference descriptor"
        )
    kind = safe_text(descriptor.get("kind", "")).strip()
    if kind == "special_id":
        try:
            return element_id(int(descriptor.get("source_id")))
        except Exception:
            raise ValueError("The saved special ElementId is invalid")
    if kind == "workset":
        saved_name = safe_text(descriptor.get("name", "")).strip()
        if not saved_name:
            raise ValueError("The saved workset reference has no name")
        try:
            candidates = list(DB.FilteredWorksetCollector(doc).ToWorksets())
        except Exception:
            candidates = []
        matches = [
            item for item in candidates
            if _exact_text(getattr(item, "Name", ""), saved_name)
        ]
        if len(matches) == 1:
            return element_id(id_value(matches[0].Id))
        if not matches:
            raise ValueError(
                "No workset named '{}' exists in the target project".format(
                    saved_name
                )
            )
        raise ValueError(
            "More than one workset named '{}' exists in the target project".format(
                saved_name
            )
        )
    if kind == "unresolved":
        raise ValueError(
            "The source filter value could not be described semantically"
        )
    if kind not in (
        "level",
        "phase",
        "material",
        "design_option",
        "element_type",
        "element",
    ):
        raise ValueError(
            "Unsupported portable ElementId reference kind '{}'".format(
                kind or "<empty>"
            )
        )

    matches = [
        item for item in _reference_elements(doc, kind)
        if _reference_matches(doc, item, descriptor)
    ]
    label = safe_text(descriptor.get("name", "")).strip() or "<unnamed>"
    if len(matches) == 1:
        return matches[0].Id
    if not matches:
        raise ValueError(
            "No exact {} match for '{}' exists in the target project".format(
                kind.replace("_", " "), label
            )
        )
    raise ValueError(
        "{} exact {} matches for '{}' exist in the target project".format(
            len(matches), kind.replace("_", " "), label
        )
    )


def _view_family(schedule):
    try:
        view_family_type = schedule.Document.GetElement(schedule.GetTypeId())
        return view_family_type.ViewFamily
    except Exception:
        return None


def schedule_unsupported_reason(schedule):
    try:
        if schedule.IsTitleblockRevisionSchedule:
            return "title-block revision schedules are outside this tool"
    except Exception:
        pass
    try:
        if schedule.IsInternalKeynoteSchedule:
            return "internal keynote schedules cannot be edited"
    except Exception:
        pass
    try:
        if _view_family(schedule) == DB.ViewFamily.GraphicalColumnSchedule:
            return "graphical column schedules use a different Revit editor"
    except Exception:
        pass
    try:
        if schedule.IsTemplate:
            return "select a schedule that uses this template"
    except Exception:
        pass
    return ""


def get_schedule_targets(doc):
    result = []
    for schedule in DB.FilteredElementCollector(doc).OfClass(DB.ViewSchedule):
        reason = schedule_unsupported_reason(schedule)
        result.append(ScheduleTarget(schedule, not bool(reason), reason))
    try:
        for panel_schedule in DB.FilteredElementCollector(doc).OfClass(
            PanelScheduleView
        ):
            result.append(
                ScheduleTarget(
                    panel_schedule,
                    False,
                    "electrical panel schedules use a different Revit editor",
                )
            )
    except Exception:
        pass
    return sorted(result, key=lambda item: item.schedule.Name.lower())


def existing_schedule_names(doc):
    return [
        safe_text(view.Name)
        for view in DB.FilteredElementCollector(doc).OfClass(DB.ViewSchedule)
        if not getattr(view, "IsTemplate", False)
    ]


def _create_schedule(doc, kind, selector):
    selector_id = selector.value if selector is not None else DB.ElementId.InvalidElementId
    if kind == "regular":
        return DB.ViewSchedule.CreateSchedule(doc, selector_id)
    if kind == "material_takeoff":
        return DB.ViewSchedule.CreateMaterialTakeoff(doc, selector_id)
    if kind == "key_schedule":
        return DB.ViewSchedule.CreateKeySchedule(doc, selector_id)
    if kind == "sheet_list":
        return DB.ViewSchedule.CreateSheetList(doc)
    if kind == "view_list":
        return DB.ViewSchedule.CreateViewList(doc)
    if kind == "note_block":
        return DB.ViewSchedule.CreateNoteBlock(doc, selector_id)
    if kind == "keynote_legend":
        return DB.ViewSchedule.CreateKeynoteLegend(doc)
    if kind == "area_schedule":
        return DB.ViewSchedule.CreateSchedule(
            doc,
            element_id(DB.BuiltInCategory.OST_Areas),
            selector_id,
        )
    raise ValueError("Unsupported schedule type: {}".format(kind))


def default_schedule_name(doc, kind, selector):
    selector_id = selector.value if selector is not None else DB.ElementId.InvalidElementId
    try:
        if kind == "regular":
            return safe_text(DB.ViewSchedule.GetDefaultNameForSchedule(doc, selector_id))
        if kind == "material_takeoff":
            return safe_text(DB.ViewSchedule.GetDefaultNameForMaterialTakeoff(doc, selector_id))
        if kind == "key_schedule":
            return safe_text(DB.ViewSchedule.GetDefaultNameForKeySchedule(doc, selector_id))
        if kind == "sheet_list":
            return safe_text(DB.ViewSchedule.GetDefaultNameForSheetList(doc))
        if kind == "view_list":
            return safe_text(DB.ViewSchedule.GetDefaultNameForViewList(doc))
        if kind == "note_block":
            return safe_text(DB.ViewSchedule.GetDefaultNameForNoteBlock(doc))
        if kind == "keynote_legend":
            return safe_text(DB.ViewSchedule.GetDefaultNameForKeynoteLegend(doc))
        if kind == "area_schedule":
            return "{} Schedule".format(selector.label)
    except Exception:
        pass
    return "New Schedule"


def default_key_parameter_name(doc, selector):
    try:
        return safe_text(DB.ViewSchedule.GetDefaultParameterNameForKeySchedule(doc, selector.value))
    except Exception:
        return "Schedule Key"


def _parameter_identity(doc, schedulable, name, data_type):
    parameter_id = schedulable.ParameterId
    parameter_value = id_value(parameter_id)
    if parameter_value == invalid_id_value():
        return "special", enum_text(schedulable.FieldType)
    if parameter_value < 0:
        return "builtin", parameter_value
    parameter_element = doc.GetElement(parameter_id)
    if isinstance(parameter_element, DB.SharedParameterElement):
        try:
            return "shared", safe_text(parameter_element.GuidValue)
        except Exception:
            pass
    return "project", "{}|{}".format(portable_name_key(name), safe_text(data_type))


def _data_type_from_schedulable(doc, schedulable):
    try:
        parameter_element = doc.GetElement(schedulable.ParameterId)
        if parameter_element is not None:
            definition = parameter_element.GetDefinition()
            return safe_text(definition.GetDataType().TypeId)
    except Exception:
        pass
    return ""


def _value_kind(data_type, field_type):
    """Classify exact spec identifiers; never guess numeric from arbitrary text."""
    if enum_text(field_type) == "Count":
        return "integer"
    # Prefer Revit's identifiers: their textual spelling is not an API contract.
    for group, members, kind in (
        ("Boolean", ("YesNo",), "boolean"),
        ("Int", ("Integer",), "integer"),
        ("String", ("Text", "Url", "MultilineText"), "string"),
        ("Reference", ("Material", "Image", "LoadClassification"), "element_id"),
    ):
        for member in members:
            try:
                spec = getattr(getattr(DB.SpecTypeId, group), member)
                if DB.ForgeTypeId(data_type) == spec:
                    return kind
            except Exception:
                pass
    token = safe_text(data_type).lower()
    name = token.rsplit(":", 1)[-1].split("-", 1)[0]
    if name in ("yesno", "boolean", "spec.bool"):
        return "boolean"
    if name in ("int", "integer", "numberofpoles", "spec.int64", "spec.int"):
        return "integer"
    if name in ("string", "text", "url", "multilinetext", "spec.string", "spec.url", "spec.multilinetext"):
        return "string"
    if name in ("material", "image", "loadclassification", "elementid") or token.startswith("autodesk.revit.category:"):
        return "element_id"
    if token:
        try:
            if DB.UnitUtils.IsMeasurableSpec(DB.ForgeTypeId(data_type)):
                return "double_with_units"
        except Exception:
            pass
    return "unknown"


def _field_value_kind(doc, schedulable, data_type):
    kind = _value_kind(data_type, schedulable.FieldType)
    if enum_text(schedulable.FieldType) == "Count":
        return "integer"
    try:
        raw_id = id_value(schedulable.ParameterId)
        if raw_id < 0 and raw_id != invalid_id_value():
            storage = enum_text(doc.GetTypeOfStorage(DB.BuiltInParameter(raw_id)))
            if storage == "Integer":
                return "boolean" if kind == "boolean" else "integer"
            if storage == "Double":
                return "double_with_units"
            if storage == "String":
                return "string"
            if storage == "ElementId":
                return "element_id"
    except Exception:
        pass
    return kind


def _allowed_operators(definition, field_id, value_kind):
    result = []
    try:
        if not definition.CanFilter():
            return result
    except Exception:
        return result
    try:
        if value_kind != "unknown" and definition.CanFilterByValue(field_id):
            result.extend(("Equal", "NotEqual"))
            if value_kind not in ("string", "element_id", "boolean"):
                result.extend(
                    (
                        "GreaterThan",
                        "GreaterThanOrEqual",
                        "LessThan",
                        "LessThanOrEqual",
                    )
                )
    except Exception:
        pass
    try:
        if definition.CanFilterBySubstring(field_id):
            result.extend(
                (
                    "Contains",
                    "NotContains",
                    "BeginsWith",
                    "NotBeginsWith",
                    "EndsWith",
                    "NotEndsWith",
                )
            )
    except Exception:
        pass
    try:
        if definition.CanFilterByValuePresence(field_id):
            result.extend(("HasValue", "HasNoValue"))
    except Exception:
        pass
    try:
        if definition.CanFilterByParameterExistence(field_id):
            result.append("HasParameter")
    except Exception:
        pass
    seen = set()
    return [item for item in result if not (item in seen or seen.add(item))]


def _field_from_schedulable(doc, schedulable, schedule_field=None, definition=None):
    try:
        name = safe_text(schedulable.GetName(doc))
    except Exception:
        name = "Field"
    data_type = _data_type_from_schedulable(doc, schedulable)
    if schedule_field is not None:
        try:
            data_type = safe_text(schedule_field.GetSpecTypeId().TypeId) or data_type
        except Exception:
            pass
    parameter_kind, parameter_value = _parameter_identity(
        doc, schedulable, name, data_type
    )
    key = stable_field_key(
        schedulable.FieldType,
        parameter_kind,
        parameter_value,
        name,
        data_type,
    )
    allowed = []
    can_total = False
    source_id = None
    heading = name
    width = 0.0
    hidden = False
    alignment = "Left"
    orientation = "Horizontal"
    display = "Standard"
    value_kind = _field_value_kind(doc, schedulable, data_type)
    if schedule_field is not None:
        source_id = id_value(schedule_field.FieldId)
        heading = safe_text(schedule_field.ColumnHeading)
        width = float(schedule_field.GridColumnWidth)
        hidden = bool(schedule_field.IsHidden)
        alignment = enum_text(schedule_field.HorizontalAlignment)
        orientation = enum_text(schedule_field.HeadingOrientation)
        display = enum_text(schedule_field.DisplayType)
        try:
            can_total = bool(schedule_field.CanTotal()) or bool(schedule_field.CanDisplayMinMax())
        except Exception:
            can_total = False
        if definition is not None:
            allowed = _allowed_operators(
                definition, schedule_field.FieldId, value_kind
            )
    return FieldDraft(
        key,
        name,
        enum_text(schedulable.FieldType),
        heading=heading,
        hidden=hidden,
        width=width,
        alignment=alignment,
        orientation=orientation,
        display=display,
        locked=False,
        source_id=source_id,
        value_kind=value_kind,
        allowed_operators=allowed,
        can_total=can_total,
    )


def _locked_field(schedule_field):
    name = safe_text(schedule_field.GetName())
    source_id = id_value(schedule_field.FieldId)
    key = stable_field_key(
        schedule_field.FieldType,
        "existing",
        source_id,
        name,
        "",
    )
    try:
        can_total = bool(schedule_field.CanTotal()) or bool(schedule_field.CanDisplayMinMax())
    except Exception:
        can_total = False
    return FieldDraft(
        key,
        name,
        enum_text(schedule_field.FieldType),
        heading=safe_text(schedule_field.ColumnHeading),
        hidden=bool(schedule_field.IsHidden),
        width=float(schedule_field.GridColumnWidth),
        alignment=enum_text(schedule_field.HorizontalAlignment),
        orientation=enum_text(schedule_field.HeadingOrientation),
        display=enum_text(schedule_field.DisplayType),
        locked=True,
        source_id=source_id,
        value_kind="string",
        allowed_operators=[],
        can_total=can_total,
    )


def _available_fields(doc, definition, probe_capabilities=False):
    result = []
    existing_keys = set()
    existing_schedule_fields = {}
    for index in range(definition.GetFieldCount()):
        current = definition.GetField(index)
        if not current.HasSchedulableField:
            continue
        current_descriptor = _field_from_schedulable(
            doc,
            current.GetSchedulableField(),
            schedule_field=current,
            definition=definition,
        )
        existing_schedule_fields[current_descriptor.key] = current
    for schedulable in definition.GetSchedulableFields():
        base_descriptor = _field_from_schedulable(doc, schedulable)
        schedule_field = existing_schedule_fields.get(base_descriptor.key)
        if probe_capabilities and schedule_field is None:
            try:
                schedule_field = definition.AddField(schedulable)
            except Exception:
                schedule_field = None
        descriptor = _field_from_schedulable(
            doc,
            schedulable,
            schedule_field=schedule_field,
            definition=definition,
        )
        if descriptor.key not in existing_keys:
            result.append(descriptor)
            existing_keys.add(descriptor.key)
    return sorted(result, key=lambda item: item.name.lower())


def _embedded_category_choices(doc, definition):
    try:
        if not definition.CanHaveEmbeddedSchedule():
            return []
        return _sorted_category_choices(
            doc,
            definition.GetValidCategoriesForEmbeddedSchedule(),
        )
    except Exception:
        return []


def probe_create(doc, kind, selector, embedded_selector=None):
    result = ProbeResult()
    transaction = DB.Transaction(doc, "Probe Schedule Builder Fields")
    failure_handler = None
    try:
        failure_handler = _start_transaction(transaction)
        schedule = _create_schedule(doc, kind, selector)
        doc.Regenerate()
        definition = schedule.Definition
        result.embedded_choices = _embedded_category_choices(doc, definition)
        result.can_filter_primary = bool(definition.CanFilter())
        result.primary_fields = _available_fields(doc, definition, probe_capabilities=True)
        if embedded_selector is not None:
            definition.AddEmbeddedSchedule(embedded_selector.value)
            doc.Regenerate()
            embedded = definition.EmbeddedDefinition
            result.can_filter_embedded = bool(embedded.CanFilter())
            result.embedded_fields = _available_fields(
                doc, embedded, probe_capabilities=True
            )
    except Exception as error:
        result.warnings.append("Field probe failed: {}".format(safe_text(error)))
    finally:
        try:
            _rollback_transaction(transaction)
        except Exception as error:
            result.warnings.append(
                "Field probe rollback failed: {}".format(safe_text(error))
            )
        _dispose_transaction(transaction)
    return result


def probe_embedded_existing(doc, schedule, embedded_selector):
    """Read fields for a prospective embedded definition without retaining edits."""
    result = ProbeResult()
    transaction = DB.Transaction(doc, "Probe Embedded Schedule Fields")
    failure_handler = None
    try:
        failure_handler = _start_transaction(transaction)
        definition = schedule.Definition
        if definition.HasEmbeddedSchedule:
            definition.RemoveEmbeddedSchedule()
        definition.AddEmbeddedSchedule(embedded_selector.value)
        doc.Regenerate()
        embedded = definition.EmbeddedDefinition
        result.can_filter_embedded = bool(embedded.CanFilter())
        result.embedded_fields = _available_fields(
            doc, embedded, probe_capabilities=True
        )
    except Exception as error:
        result.warnings.append(
            "Embedded field probe failed: {}".format(safe_text(error))
        )
    finally:
        try:
            _rollback_transaction(transaction)
        except Exception as error:
            result.warnings.append(
                "Embedded field probe rollback failed: {}".format(
                    safe_text(error)
                )
            )
        _dispose_transaction(transaction)
    return result


def _filter_value_text(doc, schedule_filter, field, schedule_field):
    try:
        if schedule_filter.IsNullValue:
            return "", "none", None
        if schedule_filter.IsStringValue:
            return safe_text(schedule_filter.GetStringValue()), "string", None
        if schedule_filter.IsIntegerValue:
            return (
                safe_text(schedule_filter.GetIntegerValue()),
                "boolean" if field.value_kind == "boolean" else "integer",
                None,
            )
        if schedule_filter.IsElementIdValue:
            filter_id = schedule_filter.GetElementIdValue()
            return (
                safe_text(id_value(filter_id)),
                "element_id",
                _filter_value_reference(doc, filter_id, field),
            )
        if schedule_filter.IsDoubleValue:
            value = float(schedule_filter.GetDoubleValue())
            if field.value_kind == "double_with_units":
                return (
                    format_field_value(doc, schedule_field, value),
                    "double_with_units",
                    None,
                )
            return safe_text(value), "double", None
    except Exception as error:
        raise ValueError("Cannot read filter '{}': {}".format(field.name, safe_text(error)))
    raise ValueError("Unsupported stored filter value for '{}'".format(field.name))


def _read_definition(doc, definition):
    result = DefinitionDraft()
    field_by_id = {}
    available = _available_fields(doc, definition, probe_capabilities=False)
    available_by_key = dict((field.key, field) for field in available)

    for index in range(definition.GetFieldCount()):
        schedule_field = definition.GetField(index)
        if schedule_field.HasSchedulableField:
            descriptor = _field_from_schedulable(
                doc,
                schedule_field.GetSchedulableField(),
                schedule_field=schedule_field,
                definition=definition,
            )
            available_by_key[descriptor.key] = descriptor.clone()
        else:
            descriptor = _locked_field(schedule_field)
        result.fields.append(descriptor)
        field_by_id[id_value(schedule_field.FieldId)] = descriptor

    try:
        for schedule_filter in definition.GetFilters():
            descriptor = field_by_id.get(id_value(schedule_filter.FieldId))
            if descriptor is None:
                raise ValueError("A saved filter refers to a missing field")
            value, value_kind, value_reference = _filter_value_text(
                doc, schedule_filter, descriptor, definition.GetField(schedule_filter.FieldId)
            )
            if value_kind in ("none", "null"):
                descriptor.allowed_operators = _allowed_operators(
                    definition, schedule_filter.FieldId, descriptor.value_kind
                )
            if value_kind not in ("none", "null") and enum_text(schedule_filter.FilterType) not in (
                "Contains", "NotContains", "BeginsWith", "NotBeginsWith", "EndsWith", "NotEndsWith"
            ):
                descriptor.value_kind = value_kind
                descriptor.allowed_operators = _allowed_operators(
                    definition, schedule_filter.FieldId, value_kind
                )
            result.filters.append(
                FilterDraft(
                    descriptor.key,
                    descriptor.name,
                    enum_text(schedule_filter.FilterType),
                    value,
                    value_kind,
                    value_reference,
                    float(schedule_filter.GetDoubleValue()) if schedule_filter.IsDoubleValue else None,
                    value if schedule_filter.IsDoubleValue else None,
                )
            )
    except Exception as error:
        raise ValueError("Cannot load schedule filters: {}".format(safe_text(error)))

    try:
        for sort_group in definition.GetSortGroupFields():
            descriptor = field_by_id.get(id_value(sort_group.FieldId))
            if descriptor is None:
                continue
            show_footer = bool(sort_group.ShowFooter)
            result.sorts.append(
                SortDraft(
                    descriptor.key,
                    descriptor.name,
                    enum_text(sort_group.SortOrder),
                    sort_group.ShowHeader,
                    show_footer,
                    sort_group.ShowFooterTitle if show_footer else False,
                    sort_group.ShowFooterCount if show_footer else False,
                    sort_group.ShowBlankLine,
                )
            )
    except Exception:
        pass

    for name in (
        "IsItemized",
        "ShowTitle",
        "ShowHeaders",
        "ShowGridLines",
        "ShowGrandTotal",
    ):
        try:
            target_name = {
                "IsItemized": "itemized",
                "ShowTitle": "show_title",
                "ShowHeaders": "show_headers",
                "ShowGridLines": "show_grid_lines",
                "ShowGrandTotal": "show_grand_total",
            }[name]
            setattr(result, target_name, bool(getattr(definition, name)))
        except Exception:
            pass
    # Revit rejects dependent grand-total getters when the total row is off.
    if result.show_grand_total:
        try:
            result.show_grand_total_title = bool(definition.ShowGrandTotalTitle)
            result.show_grand_total_count = bool(definition.ShowGrandTotalCount)
        except Exception:
            pass
        if result.show_grand_total_title:
            try:
                result.grand_total_title = safe_text(definition.GrandTotalTitle)
            except Exception:
                pass
    return result, list(available_by_key.values())


def _schedule_kind_and_key(doc, schedule):
    definition = schedule.Definition
    if definition.IsMaterialTakeoff:
        return "material_takeoff", category_key(definition.CategoryId), category_name(doc, definition.CategoryId)
    if definition.IsKeySchedule:
        return "key_schedule", category_key(definition.CategoryId), category_name(doc, definition.CategoryId)
    try:
        if id_value(definition.FamilyId) != invalid_id_value():
            family = doc.GetElement(definition.FamilyId)
            label = safe_text(family.Name) if family is not None else "Note Block"
            return "note_block", "family:{}".format(portable_name_key(label)), label
    except Exception:
        pass
    try:
        if id_value(definition.AreaSchemeId) != invalid_id_value():
            scheme = doc.GetElement(definition.AreaSchemeId)
            label = safe_text(scheme.Name) if scheme is not None else "Area Scheme"
            return "area_schedule", "area-scheme:{}".format(portable_name_key(label)), label
    except Exception:
        pass
    category_value = id_value(definition.CategoryId)
    if category_value == id_value(element_id(DB.BuiltInCategory.OST_Sheets)):
        return "sheet_list", "not-required", "Sheets"
    if category_value == id_value(element_id(DB.BuiltInCategory.OST_Views)):
        return "view_list", "not-required", "Views"
    if category_value == id_value(element_id(DB.BuiltInCategory.OST_KeynoteTags)):
        return "keynote_legend", "not-required", "Keynotes"
    return "regular", category_key(definition.CategoryId), category_name(doc, definition.CategoryId)


def schedule_identity(doc, schedule):
    """Return ``(kind, portable_category_key, category_name)`` for a schedule."""
    return _schedule_kind_and_key(doc, schedule)


def _probe_existing_available_fields(doc, schedule):
    primary = []
    embedded = []
    transaction = DB.Transaction(doc, "Probe Existing Schedule Fields")
    failure_handler = None
    try:
        failure_handler = _start_transaction(transaction)
        primary = _available_fields(
            doc, schedule.Definition, probe_capabilities=True
        )
        if schedule.Definition.HasEmbeddedSchedule:
            embedded = _available_fields(
                doc,
                schedule.Definition.EmbeddedDefinition,
                probe_capabilities=True,
            )
    except Exception:
        primary = []
        embedded = []
    finally:
        try:
            _rollback_transaction(transaction)
        except Exception:
            pass
        _dispose_transaction(transaction)
    return primary, embedded


def read_schedule(doc, schedule):
    draft = ScheduleDraft()
    draft.mode = "edit"
    draft.target_id = id_value(schedule.Id)
    draft.name = safe_text(schedule.Name)
    draft.kind, draft.category_key, draft.category_name = _schedule_kind_and_key(
        doc, schedule
    )
    try:
        draft.key_parameter_name = safe_text(schedule.KeyScheduleParameterName)
    except Exception:
        draft.key_parameter_name = ""

    draft.primary, available_primary = _read_definition(doc, schedule.Definition)
    embedded_choices = _embedded_category_choices(doc, schedule.Definition)
    if schedule.Definition.HasEmbeddedSchedule:
        embedded_definition = schedule.Definition.EmbeddedDefinition
        draft.embedded_enabled = True
        draft.embedded_category_key = category_key(embedded_definition.CategoryId)
        draft.embedded_category_name = category_name(doc, embedded_definition.CategoryId)
        draft.embedded, available_embedded = _read_definition(doc, embedded_definition)
    else:
        available_embedded = []

    probed_primary, probed_embedded = _probe_existing_available_fields(doc, schedule)
    if probed_primary:
        available_primary = probed_primary
    if probed_embedded:
        available_embedded = probed_embedded

    appearance = AppearanceDraft()
    try:
        appearance.striped_rows = bool(schedule.HasStripedRows)
        appearance.striped_rows_on_sheets = bool(schedule.UseStripedRowsOnSheets)
    except Exception:
        pass
    for property_name, target_name, target_name_label in (
        ("TitleTextTypeId", "title_text_type_id", "title_text_type_name"),
        ("HeaderTextTypeId", "header_text_type_id", "header_text_type_name"),
        ("BodyTextTypeId", "body_text_type_id", "body_text_type_name"),
    ):
        try:
            text_type_id = getattr(schedule, property_name)
            setattr(appearance, target_name, id_value(text_type_id))
            text_type = doc.GetElement(text_type_id)
            setattr(
                appearance,
                target_name_label,
                _element_display_name(text_type),
            )
        except Exception:
            pass
    draft.appearance = appearance
    return draft, available_primary, available_embedded, embedded_choices


def template_info(doc, schedule):
    try:
        if same_id(schedule.ViewTemplateId, DB.ElementId.InvalidElementId):
            return None
        template = doc.GetElement(schedule.ViewTemplateId)
        if template is None:
            return None
    except Exception:
        return None

    noncontrolled = set()
    try:
        noncontrolled = set(id_value(item) for item in template.GetNonControlledTemplateParameterIds())
    except Exception:
        pass
    unlocked = set()
    for section, builtin in SECTION_PARAMETER_MAP.items():
        if id_value(element_id(builtin)) in noncontrolled:
            unlocked.add(section)

    dependent_names = []
    for view in DB.FilteredElementCollector(doc).OfClass(DB.ViewSchedule):
        try:
            if same_id(view.ViewTemplateId, template.Id):
                dependent_names.append(safe_text(view.Name))
        except Exception:
            continue
    return {
        "template": template,
        "name": safe_text(template.Name),
        "unlocked": unlocked,
        "dependent_names": sorted(dependent_names),
    }


def format_internal_length(doc, value):
    try:
        return safe_text(
            DB.UnitFormatUtils.Format(
                doc.GetUnits(), DB.SpecTypeId.Length, float(value), False
            )
        )
    except Exception:
        return "{:.6g} mm".format(float(value) * 304.8)


def parse_internal_length(doc, text):
    value_ref = clr.Reference[Double](0.0)
    success = DB.UnitFormatUtils.TryParse(
        doc.GetUnits(), DB.SpecTypeId.Length, safe_text(text), value_ref
    )
    if not success:
        raise ValueError("Enter a valid length using the project's units")
    return float(value_ref.Value)


def format_field_value(doc, schedule_field, value):
    """Use project units, matching _parse_double_with_units exactly."""
    return safe_text(DB.UnitFormatUtils.Format(
        doc.GetUnits(), schedule_field.GetSpecTypeId(), float(value), True
    ))


def _schedulable_map(doc, definition):
    result = {}
    for schedulable in definition.GetSchedulableFields():
        descriptor = _field_from_schedulable(doc, schedulable)
        result[descriptor.key] = schedulable
    return result


def _current_field_map(doc, definition):
    result = {}
    for index in range(definition.GetFieldCount()):
        field = definition.GetField(index)
        if field.HasSchedulableField:
            descriptor = _field_from_schedulable(
                doc, field.GetSchedulableField(), field, definition
            )
        else:
            descriptor = _locked_field(field)
        result[descriptor.key] = (field, descriptor)
    return result


def _matching_current_field(current, field_draft):
    pair = current.get(field_draft.key)
    if pair is not None:
        return pair
    if field_draft.locked:
        for unused_key, candidate in current.items():
            descriptor = candidate[1]
            if (
                descriptor.locked
                and normalized_name(descriptor.name) == normalized_name(field_draft.name)
                and descriptor.field_type == field_draft.field_type
            ):
                return candidate
    return (None, None)


def _reconcile_fields(doc, definition, field_drafts):
    current = _current_field_map(doc, definition)

    for key, pair in list(current.items()):
        if not any(
            _matching_current_field(current, field_draft)[0] is not None
            and id_value(_matching_current_field(current, field_draft)[0].FieldId)
            == id_value(pair[0].FieldId)
            for field_draft in field_drafts
        ):
            definition.RemoveField(pair[0].FieldId)

    current = _current_field_map(doc, definition)
    schedulable = _schedulable_map(doc, definition)
    for field_draft in field_drafts:
        if _matching_current_field(current, field_draft)[0] is not None:
            continue
        if field_draft.locked:
            raise ValueError(
                "Calculated/combined field '{}' cannot be recreated".format(
                    field_draft.name
                )
            )
        source = schedulable.get(field_draft.key)
        if source is None:
            raise ValueError("Field '{}' is unavailable".format(field_draft.name))
        definition.AddField(source)
        current = _current_field_map(doc, definition)

    order = List[DB.ScheduleFieldId]()
    for field_draft in field_drafts:
        field = _matching_current_field(current, field_draft)[0]
        if field is None:
            raise ValueError("Field '{}' could not be added".format(field_draft.name))
        order.Add(field.FieldId)
    definition.SetFieldOrder(order)
    return _current_field_map(doc, definition)


def _apply_field_formatting(doc, definition, field_drafts):
    current = _current_field_map(doc, definition)
    for field_draft in field_drafts:
        schedule_field = _matching_current_field(current, field_draft)[0]
        if schedule_field is None:
            continue
        schedule_field.ColumnHeading = field_draft.heading or field_draft.name
        schedule_field.IsHidden = bool(field_draft.hidden)
        if field_draft.width > 0.0:
            schedule_field.GridColumnWidth = float(field_draft.width)
            schedule_field.SheetColumnWidth = float(field_draft.width)
        alignment = enum_member(
            DB.ScheduleHorizontalAlignment,
            field_draft.alignment,
            DB.ScheduleHorizontalAlignment.Left,
        )
        orientation = enum_member(
            DB.ScheduleHeadingOrientation,
            field_draft.orientation,
            DB.ScheduleHeadingOrientation.Horizontal,
        )
        schedule_field.HorizontalAlignment = alignment
        schedule_field.HeadingOrientation = orientation
        display = enum_member(
            DB.ScheduleFieldDisplayType,
            field_draft.display,
            DB.ScheduleFieldDisplayType.Standard,
        )
        if display == DB.ScheduleFieldDisplayType.Standard:
            try:
                schedule_field.DisplayType = display
            except Exception:
                # Display mode is optional formatting.  A field may retain a
                # Revit-controlled mode that cannot be changed through the API.
                pass
        else:
            # Revit exposes CanTotal/CanDisplayMinMax independently.  Some
            # fields report CanTotal while still rejecting the min/max enum
            # (and vice versa), so never let an optional display preference
            # abort creation of the whole schedule.
            allowed = False
            try:
                if display == DB.ScheduleFieldDisplayType.Totals:
                    allowed = bool(schedule_field.CanTotal())
                elif display in (
                    DB.ScheduleFieldDisplayType.MinMax,
                    DB.ScheduleFieldDisplayType.Min,
                    DB.ScheduleFieldDisplayType.Max,
                ):
                    allowed = bool(schedule_field.CanDisplayMinMax())
            except Exception:
                allowed = False
            if allowed:
                try:
                    schedule_field.DisplayType = display
                except Exception:
                    # Revit 2024 can return True from CanDisplayMinMax and
                    # still reject the setter for a newly-created field.  Do
                    # not retry another DisplayType setter: the field already
                    # defaults to Standard and schedule creation can proceed.
                    pass


def _parse_double_with_units(doc, schedule_field, text):
    spec_id = schedule_field.GetSpecTypeId()
    value_ref = clr.Reference[Double](0.0)
    success = DB.UnitFormatUtils.TryParse(doc.GetUnits(), spec_id, safe_text(text), value_ref)
    if not success:
        raise ValueError("'{}' is not valid in the project's units".format(text))
    return float(value_ref.Value)


def _make_filter(doc, field, item):
    filter_type = enum_member(DB.ScheduleFilterType, item.operator)
    if filter_type is None:
        raise ValueError("Unknown filter operator '{}'".format(item.operator))
    if item.operator in ("HasValue", "HasNoValue", "HasParameter"):
        return DB.ScheduleFilter(field.FieldId, filter_type)
    if item.value_kind == "double_with_units":
        if item.internal_value is not None and item.internal_value_text == item.value:
            value = float(item.internal_value)
        else:
            value = _parse_double_with_units(doc, field, item.value)
        return DB.ScheduleFilter(field.FieldId, filter_type, value)
    if item.value_kind == "element_id":
        reference = getattr(item, "value_reference", None)
        if reference is not None:
            value = resolve_filter_reference(doc, reference)
        else:
            value = element_id(
                parse_filter_value(item.value, item.value_kind)
            )
    else:
        value = parse_filter_value(item.value, item.value_kind)
    return DB.ScheduleFilter(field.FieldId, filter_type, value)


def _apply_filters(doc, definition, filter_drafts):
    if not definition.CanFilter():
        if filter_drafts:
            raise ValueError("This schedule type does not support filters")
        return
    fields = _current_field_map(doc, definition)
    filters = List[DB.ScheduleFilter]()
    for item in filter_drafts:
        field = fields.get(item.field_key, (None, None))[0]
        if field is None:
            raise ValueError("Filter field '{}' is missing".format(item.field_name))
        if item.operator not in _allowed_operators(definition, field.FieldId, item.value_kind):
            raise ValueError("{} cannot use the {} filter".format(item.field_name, item.operator))
        filters.Add(_make_filter(doc, field, item))
    definition.SetFilters(filters)


def _apply_sorting(doc, definition, sort_drafts):
    fields = _current_field_map(doc, definition)
    sorts = List[DB.ScheduleSortGroupField]()
    for item in sort_drafts:
        field = fields.get(item.field_key, (None, None))[0]
        if field is None:
            raise ValueError("Sort field '{}' is missing".format(item.field_name))
        order = enum_member(
            DB.ScheduleSortOrder, item.order, DB.ScheduleSortOrder.Ascending
        )
        sort_group = DB.ScheduleSortGroupField(field.FieldId, order)
        sort_group.ShowHeader = bool(item.show_header)
        sort_group.ShowFooter = bool(item.show_footer)
        # Revit throws when these dependent properties are touched while
        # footer rows are disabled, even when assigning False.
        if item.show_footer:
            sort_group.ShowFooterTitle = bool(item.show_footer_title)
            sort_group.ShowFooterCount = bool(item.show_footer_count)
        sort_group.ShowBlankLine = bool(item.show_blank)
        sorts.Add(sort_group)
    definition.SetSortGroupFields(sorts)


def _apply_definition(doc, definition, draft, sections):
    if "fields" in sections:
        try:
            _reconcile_fields(doc, definition, draft.fields)
        except Exception as error:
            raise ValueError("Fields failed: {}".format(safe_text(error)))
    if "filters" in sections:
        try:
            _apply_filters(doc, definition, draft.filters)
        except Exception as error:
            raise ValueError("Filters failed: {}".format(safe_text(error)))
    if "grouping" in sections:
        try:
            _apply_sorting(doc, definition, draft.sorts)
            definition.IsItemized = bool(draft.itemized)
            definition.ShowGrandTotal = bool(draft.show_grand_total)
            # As with footer fields, Revit throws if dependent grand-total
            # properties are touched while the total row is disabled.
            if draft.show_grand_total:
                definition.ShowGrandTotalTitle = bool(draft.show_grand_total_title)
                definition.ShowGrandTotalCount = bool(draft.show_grand_total_count)
                if draft.show_grand_total_title:
                    definition.GrandTotalTitle = draft.grand_total_title or "Grand total"
        except Exception as error:
            raise ValueError("Sorting/grouping failed: {}".format(safe_text(error)))
    # DisplayType Min/Max/MinMax is only accepted after a schedule has been
    # made non-itemized.  Restore grouping first so presets captured from an
    # existing schedule can be reproduced without Revit rejecting the field.
    if "formatting" in sections:
        try:
            # CanDisplayMinMax and the DisplayType setter depend on the updated
            # itemization/grouping state.  Revit 2024 needs regeneration before
            # those capabilities are reliable on newly-added fields.
            doc.Regenerate()
            _apply_field_formatting(doc, definition, draft.fields)
        except Exception as error:
            raise ValueError("Column formatting failed: {}".format(safe_text(error)))
    if "appearance" in sections:
        try:
            definition.ShowTitle = bool(draft.show_title)
            definition.ShowHeaders = bool(draft.show_headers)
            definition.ShowGridLines = bool(draft.show_grid_lines)
        except Exception as error:
            raise ValueError("Definition appearance failed: {}".format(safe_text(error)))


def _apply_view_appearance(schedule, appearance):
    try:
        schedule.HasStripedRows = bool(appearance.striped_rows)
        schedule.UseStripedRowsOnSheets = bool(appearance.striped_rows_on_sheets)
    except Exception:
        pass
    for property_name, value in (
        ("TitleTextTypeId", appearance.title_text_type_id),
        ("HeaderTextTypeId", appearance.header_text_type_id),
        ("BodyTextTypeId", appearance.body_text_type_id),
    ):
        if value is None:
            continue
        type_id = element_id(value)
        if schedule.IsValidTextTypeId(type_id):
            setattr(schedule, property_name, type_id)


def _resolve_embedded_choice(choices, key):
    return next((item for item in choices if item.key == key), None)


def _configure_schedule(doc, target, draft, sections, set_name=True):
    """Apply a reviewed draft to a schedule inside an open transaction."""
    stage = "setting schedule identity"
    try:
        if set_name:
            target.Name = draft.name
        if draft.kind == "key_schedule" and draft.key_parameter_name:
            try:
                target.KeyScheduleParameterName = draft.key_parameter_name
            except Exception:
                pass

        stage = "regenerating the schedule"
        doc.Regenerate()
        stage = "applying primary fields, filters, grouping, and formatting"
        _apply_definition(doc, target.Definition, draft.primary, sections)

        stage = "applying embedded schedule settings"
        if "embedded" in sections:
            if draft.embedded_enabled:
                choices = _embedded_category_choices(doc, target.Definition)
                embedded_choice = _resolve_embedded_choice(
                    choices, draft.embedded_category_key
                )
                if embedded_choice is None:
                    raise ValueError("Embedded schedule category is unavailable")
                recreate = False
                if target.Definition.HasEmbeddedSchedule:
                    current = target.Definition.EmbeddedDefinition
                    recreate = not same_id(current.CategoryId, embedded_choice.value)
                    if recreate:
                        target.Definition.RemoveEmbeddedSchedule()
                if not target.Definition.HasEmbeddedSchedule:
                    target.Definition.AddEmbeddedSchedule(embedded_choice.value)
                doc.Regenerate()
                if draft.embedded is not None:
                    _apply_definition(
                        doc,
                        target.Definition.EmbeddedDefinition,
                        draft.embedded,
                        sections,
                    )
            elif target.Definition.HasEmbeddedSchedule:
                target.Definition.RemoveEmbeddedSchedule()

        stage = "applying schedule appearance"
        if "appearance" in sections:
            _apply_view_appearance(target, draft.appearance)
    except Exception as error:
        raise _apply_error(stage, draft, error)


def apply_schedule_draft(doc, draft, selector, source_schedule=None):
    """Create or modify a schedule atomically and return the view to activate."""
    transaction_name = "Create Schedule" if draft.mode == "create" else "Modify Schedule"
    transaction = DB.Transaction(doc, transaction_name)
    failure_handler = None
    activate_view = source_schedule
    stage = "starting the Revit transaction"
    try:
        failure_handler = _start_transaction(transaction)
        if draft.mode == "create":
            stage = "creating the native Revit schedule"
            target = _create_schedule(doc, draft.kind, selector)
            sections = set(SECTION_PARAMETER_MAP.keys())
        else:
            stage = "resolving the schedule and view template"
            if source_schedule is None:
                raise ValueError("The selected schedule no longer exists")
            target = source_schedule
            info = template_info(doc, source_schedule)
            sections = set(SECTION_PARAMETER_MAP.keys())
            if info is not None and draft.template_policy == "keep":
                sections = set(info["unlocked"])
            elif info is not None and draft.template_policy == "detach":
                source_schedule.ViewTemplateId = DB.ElementId.InvalidElementId
            elif info is not None and draft.template_policy == "edit_template":
                target = info["template"]
                activate_view = source_schedule

        stage = "applying schedule settings"
        _configure_schedule(
            doc,
            target,
            draft,
            sections,
            set_name=(draft.mode == "create" or draft.template_policy != "edit_template"),
        )

        stage = "committing the Revit transaction"
        _commit_transaction(transaction)
        if draft.mode == "create":
            activate_view = target
        return activate_view
    except Exception as error:
        try:
            _rollback_transaction(transaction)
        except Exception as rollback_error:
            error = ValueError(
                "{}; transaction cleanup failed: {}".format(
                    safe_text(error), safe_text(rollback_error)
                )
            )
        raise _apply_error(stage, draft, error)
    finally:
        _dispose_transaction(transaction)


def apply_schedule_drafts(doc, draft_selector_pairs):
    """Create several schedules in one all-or-nothing Revit transaction."""
    transaction = DB.Transaction(doc, "Create Schedules from Presets")
    failure_handler = None
    created = []
    active_draft = None
    stage = "starting the batch Revit transaction"
    try:
        failure_handler = _start_transaction(transaction)
        sections = set(SECTION_PARAMETER_MAP.keys())
        for index, pair in enumerate(draft_selector_pairs):
            draft, selector = pair
            active_draft = draft
            stage = "validating batch schedule {}".format(index + 1)
            if draft.mode != "create":
                raise ValueError("Batch preset creation only supports new schedules")
            stage = "creating batch schedule {} of {}".format(
                index + 1, len(draft_selector_pairs)
            )
            target = _create_schedule(doc, draft.kind, selector)
            stage = "applying batch schedule {} of {}".format(
                index + 1, len(draft_selector_pairs)
            )
            _configure_schedule(doc, target, draft, sections, set_name=True)
            created.append(target)
        stage = "committing the batch Revit transaction"
        _commit_transaction(transaction)
        return created
    except Exception as error:
        try:
            _rollback_transaction(transaction)
        except Exception as rollback_error:
            error = ValueError(
                "{}; transaction cleanup failed: {}".format(
                    safe_text(error), safe_text(rollback_error)
                )
            )
        raise _apply_error(stage, active_draft, error)
    finally:
        _dispose_transaction(transaction)
