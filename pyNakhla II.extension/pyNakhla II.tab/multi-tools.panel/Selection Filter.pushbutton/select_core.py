# -*- coding: utf-8 -*-
"""Collection and rule matching for Selection Filter.

pyRevit / IronPython 2.7 & CPython 3, Revit 2023-2027.
"""

import re

from Autodesk.Revit.DB import (
    BuiltInParameter, CategoryType, ElementId, ElementMulticategoryFilter,
    FilteredElementCollector, StorageType, View,
)
from System.Collections.Generic import List
from pyrevit import script

try:  # Revit 2022+: parse / format values the way Revit's own fields do
    from Autodesk.Revit.DB import UnitFormatUtils, UnitUtils
except Exception:
    UnitFormatUtils = UnitUtils = None

TITLE = "Selection Filter"
TOL = 1e-6
SAMPLE_PER_TYPE = 20      # elements read per family/type when listing parameter names
MAX_VALUES = 500          # distinct values offered in a rule's value list

# Scopes ("Look in")
SCOPE_SELECTION = "Current selection"
SCOPE_VIEW = "Everything in the active view"
SCOPE_MODEL = "Everything in the model"
SCOPE_LIKE_VIEW = "Like the selection - in the active view"
SCOPE_LIKE_MODEL = "Like the selection - in the model"
SCOPES = [SCOPE_SELECTION, SCOPE_VIEW, SCOPE_MODEL, SCOPE_LIKE_VIEW, SCOPE_LIKE_MODEL]
SELECTION_SCOPES = (SCOPE_SELECTION, SCOPE_LIKE_VIEW, SCOPE_LIKE_MODEL)

LOGIC_ALL = "All rules (AND)"
LOGIC_ANY = "Any rule (OR)"
LOGIC_CHOICES = [LOGIC_ALL, LOGIC_ANY]

# Rule operators
EQUALS = "equals"
NOT_EQUALS = "does not equal"
CONTAINS = "contains"
NOT_CONTAINS = "does not contain"
BEGINS = "begins with"
ENDS = "ends with"
GREATER = "greater than"
GREATER_EQ = "greater or equal"
LESS = "less than"
LESS_EQ = "less or equal"
HAS_VALUE = "has a value"
NO_VALUE = "has no value"
OPERATORS = [EQUALS, NOT_EQUALS, CONTAINS, NOT_CONTAINS, BEGINS, ENDS,
             GREATER, GREATER_EQ, LESS, LESS_EQ, HAS_VALUE, NO_VALUE]
NO_VALUE_OPS = (HAS_VALUE, NO_VALUE)
NUMERIC_OPS = (GREATER, GREATER_EQ, LESS, LESS_EQ)

DEFAULTS = {
    "scope": SCOPE_VIEW,
    "logic": LOGIC_ALL,
    "follow": True,            # reload when the Revit selection changes
    "dynamic": False,          # select the matches after every change
    "categories": "",          # category names ticked last time, "|" separated
    "geometry": "",            # window left,top,width,height
}
BOOL_KEYS = ("follow", "dynamic")
TEXT_KEYS = ("scope", "logic", "categories", "geometry")

NUMBER_IN_TEXT = re.compile(r"[-+]?[\d.,]*\d")
NUMBER_ONLY = re.compile(u"^\\s*[-+]?[\\d.,]*\\d\\s*[^\\d\\s]*\\s*$", re.UNICODE)
DIGITS = re.compile(r"(\d+)")
THOUSANDS = re.compile(r"^[-+]?\d{1,3}(,\d{3})+$")


# --------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------

def _to_bool(value, default):
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    text = str(value).strip().lower()
    if text in ("true", "1", "yes"):
        return True
    if text in ("false", "0", "no"):
        return False
    return default


def load_settings():
    settings = dict(DEFAULTS)
    try:
        config = script.get_config()
    except Exception:
        return settings

    def raw(name):
        try:
            return config.get_option(name, None)
        except Exception:
            return None

    for name in BOOL_KEYS:
        settings[name] = _to_bool(raw(name), DEFAULTS[name])
    for name in TEXT_KEYS:
        value = raw(name)
        if value is not None:
            settings[name] = u"{}".format(value)
    if settings["scope"] not in SCOPES:
        settings["scope"] = DEFAULTS["scope"]
    if settings["logic"] not in LOGIC_CHOICES:
        settings["logic"] = DEFAULTS["logic"]
    return settings


def save_settings(settings):
    try:
        config = script.get_config()
        for name in BOOL_KEYS:
            config.set_option(name, bool(settings[name]))
        for name in TEXT_KEYS:
            config.set_option(name, u"{}".format(settings[name]))
        script.save_config()
    except Exception:
        pass


def split_names(text):
    return [part.strip() for part in (text or u"").split("|") if part.strip()]


# --------------------------------------------------------------------------
# Ids and names
# --------------------------------------------------------------------------

def id_value(value):
    if hasattr(value, "Id"):
        value = value.Id
    if hasattr(value, "Value"):
        return int(value.Value)
    return int(value.IntegerValue)


def is_valid_id(element_id):
    return (element_id is not None
            and id_value(element_id) != id_value(ElementId.InvalidElementId))


def element_name(element):
    for bip in (BuiltInParameter.SYMBOL_NAME_PARAM, BuiltInParameter.ALL_MODEL_TYPE_NAME):
        try:
            param = element.get_Parameter(bip)
            if param is not None and param.AsString():
                return param.AsString()
        except Exception:
            pass
    try:
        return element.Name or u""
    except Exception:
        return u""


def natural_key(text):
    parts = DIGITS.split(u"{}".format(text).lower())
    return [(0, int(part), u"") if part.isdigit() else (1, 0, part) for part in parts]


# --------------------------------------------------------------------------
# Collecting
# --------------------------------------------------------------------------

class Item(object):
    """One candidate element with its category and family/type labels."""

    __slots__ = ("element", "cat_key", "cat_name", "fam_key", "fam_label", "type_el")

    def __init__(self, element, cat_key, cat_name, fam_label, type_el):
        self.element = element
        self.cat_key = cat_key
        self.cat_name = cat_name
        self.fam_label = fam_label
        self.fam_key = (cat_key, fam_label)
        self.type_el = type_el


def describe(doc, element, type_cache):
    category = element.Category
    if category is not None:
        cat_key, cat_name = id_value(category.Id), category.Name
    else:
        cat_key, cat_name = -1, u"(no category)"

    type_el, family, type_name = None, u"", u""
    try:
        type_id = element.GetTypeId()
    except Exception:
        type_id = None
    if type_id is not None and is_valid_id(type_id):
        key = id_value(type_id)
        if key not in type_cache:
            found = doc.GetElement(type_id)
            fam = u""
            if found is not None:
                try:
                    fam = found.FamilyName or u""
                except Exception:
                    fam = u""
            type_cache[key] = (found, fam, element_name(found) if found is not None else u"")
        type_el, family, type_name = type_cache[key]

    if family or type_name:
        label = u"{} : {}".format(family or u"-", type_name or u"-")
    else:
        label = element_name(element) or u"({})".format(element.GetType().Name)
    return Item(element, cat_key, cat_name, label, type_el)


def keep(element):
    """Real, user-facing elements only (no views, internal or untyped junk)."""
    if isinstance(element, View):
        return False
    category = element.Category
    if category is None:
        return False
    try:
        return category.CategoryType in (CategoryType.Model, CategoryType.Annotation)
    except Exception:
        return False


def selected_elements(doc, uidoc):
    elements = []
    for element_id in uidoc.Selection.GetElementIds():
        element = doc.GetElement(element_id)
        if element is not None:
            elements.append(element)
    return elements


def collect(doc, uidoc, scope):
    """Candidates for a scope.

    Returns (items, seed_family_keys). seed_family_keys is None, or - for the
    "like the selection" scopes - the family/type keys of the selection, which
    start ticked while every other family/type starts unticked.
    """
    view = uidoc.ActiveView
    cache = {}
    selected = selected_elements(doc, uidoc)

    if scope == SCOPE_SELECTION:
        return [describe(doc, element, cache) for element in selected], None

    if scope in (SCOPE_LIKE_VIEW, SCOPE_LIKE_MODEL):
        seeds = [describe(doc, element, cache) for element in selected]
        cat_ids = List[ElementId]()
        seen = set()
        for element in selected:
            if element.Category is not None:
                key = id_value(element.Category.Id)
                if key not in seen:
                    seen.add(key)
                    cat_ids.Add(element.Category.Id)
        if not cat_ids.Count:
            return [], set()
        if scope == SCOPE_LIKE_VIEW:
            collector = FilteredElementCollector(doc, view.Id)
        else:
            collector = FilteredElementCollector(doc)
        collector = collector.WhereElementIsNotElementType().WherePasses(
            ElementMulticategoryFilter(cat_ids))
        items = [describe(doc, element, cache) for element in collector if keep(element)]
        return items, set(seed.fam_key for seed in seeds)

    if scope == SCOPE_VIEW:
        collector = FilteredElementCollector(doc, view.Id)
    else:
        collector = FilteredElementCollector(doc)
    collector = collector.WhereElementIsNotElementType()
    return [describe(doc, element, cache) for element in collector if keep(element)], None


# --------------------------------------------------------------------------
# Parameters
# --------------------------------------------------------------------------

def _add_names(element, names):
    try:
        for param in element.Parameters:
            try:
                name = param.Definition.Name
            except Exception:
                name = None
            if name:
                names.add(name)
    except Exception:
        pass


def param_names(items):
    """Instance and type parameter names found on a sample of each family/type."""
    names = set()
    per_type = {}
    seen_types = set()
    for item in items:
        count = per_type.get(item.fam_key, 0)
        if count >= SAMPLE_PER_TYPE:
            continue
        per_type[item.fam_key] = count + 1
        _add_names(item.element, names)
        if item.type_el is not None:
            key = id_value(item.type_el.Id)
            if key not in seen_types:
                seen_types.add(key)
                _add_names(item.type_el, names)
    return sorted(names, key=lambda name: name.lower())


NOT_SET = u"[Not set]"


def param_catalog(items):
    """{name: (is_type, is_shared)} for a sample of each family/type.
    is_type: found only on the type, not on the instances."""
    inst, typ, shared = set(), set(), set()
    per_type = {}
    seen_types = set()

    def scan(element, target):
        try:
            for param in element.Parameters:
                try:
                    name = param.Definition.Name
                except Exception:
                    continue
                if not name:
                    continue
                target.add(name)
                try:
                    if param.IsShared:
                        shared.add(name)
                except Exception:
                    pass
        except Exception:
            pass

    for item in items:
        count = per_type.get(item.fam_key, 0)
        if count >= SAMPLE_PER_TYPE:
            continue
        per_type[item.fam_key] = count + 1
        scan(item.element, inst)
        if item.type_el is not None:
            key = id_value(item.type_el.Id)
            if key not in seen_types:
                seen_types.add(key)
                scan(item.type_el, typ)
    return dict((name, (name not in inst, name in shared)) for name in inst | typ)


def value_text(item, name):
    """Displayed value, or NOT_SET when missing / empty."""
    param = get_param(item, name)
    text = param_text(param).strip() if param is not None else u""
    return text or NOT_SET


def _sorted_counts(counts):
    values = sorted((v for v in counts if v != NOT_SET), key=natural_key)
    if NOT_SET in counts:
        values.append(NOT_SET)
    return [(value, counts[value]) for value in values]


def value_counts(items, name):
    """[(value, count)] of one parameter, [Not set] last."""
    counts = {}
    for item in items:
        value = value_text(item, name)
        counts[value] = counts.get(value, 0) + 1
    return _sorted_counts(counts)


def value_index(items):
    """{name: [(value, count)]} for every parameter in one pass (for value search)."""
    counts = {}
    type_cache = {}

    def read(element):
        pairs = {}
        try:
            for param in element.Parameters:
                try:
                    name = param.Definition.Name
                except Exception:
                    continue
                if name and name not in pairs:
                    pairs[name] = param_text(param).strip() or NOT_SET
        except Exception:
            pass
        return pairs

    for item in items:
        values = read(item.element)
        if item.type_el is not None:
            key = id_value(item.type_el.Id)
            if key not in type_cache:
                type_cache[key] = read(item.type_el)
            for name, value in type_cache[key].items():
                if name not in values:
                    values[name] = value
        for name, value in values.items():
            bucket = counts.setdefault(name, {})
            bucket[value] = bucket.get(value, 0) + 1
    total = len(items)
    result = {}
    for name, bucket in counts.items():
        missing = total - sum(bucket.values())
        if missing > 0:
            bucket[NOT_SET] = bucket.get(NOT_SET, 0) + missing
        result[name] = _sorted_counts(bucket)
    return result


def passes_picks(item, picks):
    """Ticked values: OR inside one parameter, AND between parameters."""
    for name, wanted in picks:
        if value_text(item, name) not in wanted:
            return False
    return True


def get_param(item, name):
    param = None
    try:
        param = item.element.LookupParameter(name)
    except Exception:
        param = None
    if param is None and item.type_el is not None:
        try:
            param = item.type_el.LookupParameter(name)
        except Exception:
            param = None
    return param


def param_text(param):
    """The value as Revit shows it."""
    try:
        storage = param.StorageType
        if storage == StorageType.String:
            return param.AsString() or u""
        text = param.AsValueString()
        if text:
            return text
        if not param.HasValue:
            return u""
        if storage == StorageType.Integer:
            return u"{}".format(param.AsInteger())
        if storage == StorageType.Double:
            return u"{:g}".format(param.AsDouble())
        if storage == StorageType.ElementId:
            element_id = param.AsElementId()
            return u"{}".format(id_value(element_id)) if is_valid_id(element_id) else u""
    except Exception:
        pass
    return u""


def parse_number(text):
    """First number in a text: '2,400 mm' -> 2400.0, '1,5 m' -> 1.5."""
    if text is None:
        return None
    match = NUMBER_IN_TEXT.search(u"{}".format(text))
    if not match:
        return None
    raw = match.group(0)
    if "," in raw and "." in raw:
        raw = raw.replace(",", "")
    elif "," in raw:
        raw = raw.replace(",", "") if THOUSANDS.match(raw) else raw.replace(",", ".")
    try:
        return float(raw)
    except Exception:
        return None


def param_number(param):
    """Numeric value in the units Revit displays, or None."""
    try:
        storage = param.StorageType
        if storage == StorageType.ElementId:
            return None
        number = parse_number(param.AsValueString() if storage != StorageType.String
                              else param.AsString())
        if number is not None:
            return number
        if not param.HasValue:
            return None
        if storage == StorageType.Integer:
            return float(param.AsInteger())
        if storage == StorageType.Double:
            return param.AsDouble()
    except Exception:
        pass
    return None


def param_values(items, name):
    """Distinct displayed values of a parameter, naturally sorted."""
    values = set()
    for item in items:
        param = get_param(item, name)
        if param is None:
            continue
        text = param_text(param).strip()
        if text:
            values.add(text)
            if len(values) >= MAX_VALUES:
                break
    return sorted(values, key=natural_key)


# --------------------------------------------------------------------------
# Rules
# --------------------------------------------------------------------------

METRIC_UNITS = ("millimeters", "centimeters", "decimeters", "meters", "metersCentimeters")
IMPERIAL_UNITS = ("feet", "inches", "feetFractionalInches", "fractionalInches", "usSurveyFeet")


def units_info(doc):
    """(system, length unit label, hint) for the model's length units."""
    unit_id = u""
    label = u""
    try:
        from Autodesk.Revit.DB import LabelUtils, SpecTypeId
        unit = doc.GetUnits().GetFormatOptions(SpecTypeId.Length).GetUnitTypeId()
        unit_id = unit.TypeId or u""
        label = LabelUtils.GetLabelForUnit(unit)
    except Exception:
        pass
    name = unit_id.split(":")[-1].split("-")[0] if unit_id else u""
    if name in IMPERIAL_UNITS:
        if name in ("feetFractionalInches", "feet", "usSurveyFeet"):
            example = u"8' 6\", 96\" or 8.5 (a plain number is feet)"
        else:
            example = u"96\", 8' 6\" or 96 (a plain number is inches)"
        return u"Imperial", label or name, example
    if name in METRIC_UNITS:
        if name == "millimeters":
            example = u"2400, 2400 mm or 2.4 m (a plain number is mm)"
        elif name == "centimeters":
            example = u"240, 240 cm or 2.4 m (a plain number is cm)"
        else:
            example = u"2.4, 2.4 m or 2400 mm (a plain number is {})".format(label or name)
        return u"Metric", label or name, example
    return u"Units", label or u"project units", u"a plain number is in the project's units"


def measurable_spec(param):
    """The parameter's unit spec when it is a measurable Double (length, area, ...)."""
    if UnitUtils is None:
        return None
    try:
        if param.StorageType != StorageType.Double:
            return None
        spec = param.Definition.GetDataType()
        if spec is not None and UnitUtils.IsMeasurableSpec(spec):
            return spec
    except Exception:
        pass
    return None


class Rule(object):
    def __init__(self, name, op, value):
        self.name = name or u""
        self.op = op
        self.raw = value or u""
        self.text = self.raw.strip().lower()
        self.number = parse_number(self.raw) if NUMBER_ONLY.match(self.raw) else None
        self.parsed = {}        # spec id -> value in internal units (None = can't parse)

    def usable(self):
        if not self.name or self.op not in OPERATORS:
            return False
        if self.op in NO_VALUE_OPS or self.op in (EQUALS, NOT_EQUALS):
            return True
        if self.op in NUMERIC_OPS:
            return self.number is not None or bool(self.text)
        return bool(self.text)

    def problem(self):
        """Why a rule with a parameter is ignored, or None."""
        if not self.name or self.usable():
            return None
        if self.op in NUMERIC_OPS:
            return "Type a number to compare with."
        return "Type a value."

    def internal_value(self, param, spec):
        """The typed value in Revit internal units, read like a Revit field would
        (8' 6", 96", 2400 mm, 2400 in the project's units)."""
        key = spec.TypeId
        if key not in self.parsed:
            value = None
            try:
                units = param.Element.Document.GetUnits()
                result = UnitFormatUtils.TryParse(units, spec, self.raw.strip())
                if isinstance(result, tuple) and result[0]:
                    value = float(result[1])
            except Exception:
                value = None
            self.parsed[key] = value
        return self.parsed[key]

    def _measured(self, param):
        """(param internal value, target internal value, spec) or None."""
        spec = measurable_spec(param)
        if spec is None or not self.text:
            return None
        target = self.internal_value(param, spec)
        if target is None or not param.HasValue:
            return None
        return param.AsDouble(), target, spec

    def test(self, item):
        param = get_param(item, self.name)
        if self.op == NO_VALUE:
            return param is None or not param_text(param).strip()
        if param is None:
            return False
        if self.op == HAS_VALUE:
            return bool(param_text(param).strip())

        if self.op in NUMERIC_OPS:
            measured = self._measured(param)
            if measured is not None:
                number, target, _ = measured
                tol = TOL * max(1.0, abs(target))
            else:
                if self.number is None:
                    return False
                number, target, tol = param_number(param), self.number, TOL
                if number is None:
                    return False
            if self.op == GREATER:
                return number > target + tol
            if self.op == GREATER_EQ:
                return number >= target - tol
            if self.op == LESS:
                return number < target - tol
            return number <= target + tol

        text = param_text(param).strip().lower()
        if self.op in (EQUALS, NOT_EQUALS):
            same = None
            measured = self._measured(param)
            if measured is not None:
                # equal as displayed: both sides formatted with the project's units
                number, target, spec = measured
                try:
                    units = param.Element.Document.GetUnits()
                    same = (UnitFormatUtils.Format(units, spec, number, False)
                            == UnitFormatUtils.Format(units, spec, target, False))
                except Exception:
                    same = None
            if same is None and self.number is not None and param.StorageType in (
                    StorageType.Double, StorageType.Integer):
                number = param_number(param)
                if number is not None:
                    same = abs(number - self.number) <= TOL * max(1.0, abs(self.number))
            if same is None:
                same = text == self.text
            return same if self.op == EQUALS else not same
        if self.op == CONTAINS:
            return self.text in text
        if self.op == NOT_CONTAINS:
            return self.text not in text
        if self.op == BEGINS:
            return text.startswith(self.text)
        return text.endswith(self.text)


def passes(item, rules, any_rule):
    if not rules:
        return True
    if any_rule:
        for rule in rules:
            if rule.test(item):
                return True
        return False
    for rule in rules:
        if not rule.test(item):
            return False
    return True
