# -*- coding: utf-8 -*-
"""Count welds in a connected Revit piping network."""

from __future__ import division, print_function

import os
import sys
from collections import defaultdict, deque

from System import Guid
from System.Collections.Generic import List
from System.IO import StreamWriter
from System.Text import UTF8Encoding

from Autodesk.Revit.DB import (
    BuiltInCategory,
    BuiltInParameter,
    ElementId,
    FabricationPart,
    FamilyInstance,
    FilteredElementCollector,
    GroupTypeId,
    InstanceBinding,
    SharedParameterElement,
    SpecTypeId,
    StorageType,
    Transaction,
    TransactionStatus,
    UnitFormatUtils,
    UnitTypeId,
    UnitUtils,
)
from Autodesk.Revit.DB.Plumbing import PipeInsulation
from pyrevit import forms, revit, script


SCRIPT_DIR = os.path.dirname(__file__)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from weld_math import connector_pair_key, stock_weld_count


__title__ = "Weld\nCounter"
__author__ = "MyTools"
__doc__ = (
    "Discovers the full connected piping network from selected seed pipes, "
    "counts connection and stock-length welds, updates Joint Weld Count, "
    "and produces a pyRevit/CSV report."
)


PARAM_NAME = "Joint Weld Count"
PARAM_GUID = Guid("b3f29b50-5442-4f46-8f3e-d78cc2b75bb5")
SHARED_PARAMETER_GROUP = "MyTools"
SHARED_PARAMETER_FILE = os.path.join(SCRIPT_DIR, "shared_parameters.txt")

NON_WELDED_KEYWORDS = (
    "thread",
    "screw",
    "groov",
    "victaulic",
)


try:
    text_type = unicode
except NameError:
    text_type = str


uidoc = revit.uidoc
doc = revit.doc
app = doc.Application
output = script.get_output()


def id_value(element_id):
    """Return an ElementId as a Python integer in Revit 2024-2026."""
    try:
        return int(element_id.Value)
    except Exception:
        return int(element_id.IntegerValue)


def builtin_category_value(bic):
    try:
        return int(bic)
    except Exception:
        return id_value(ElementId(bic))


CATEGORY_PIPE = builtin_category_value(BuiltInCategory.OST_PipeCurves)
CATEGORY_FITTING = builtin_category_value(BuiltInCategory.OST_PipeFitting)
CATEGORY_ACCESSORY = builtin_category_value(BuiltInCategory.OST_PipeAccessory)
CATEGORY_FABRICATION = builtin_category_value(BuiltInCategory.OST_FabricationPipework)

TRAVERSABLE_CATEGORIES = set(
    [CATEGORY_PIPE, CATEGORY_FITTING, CATEGORY_ACCESSORY, CATEGORY_FABRICATION]
)

BINDING_CATEGORIES = (
    BuiltInCategory.OST_PipeCurves,
    BuiltInCategory.OST_PipeFitting,
    BuiltInCategory.OST_PipeAccessory,
    BuiltInCategory.OST_FabricationPipework,
)


def safe_text(value):
    if value is None:
        return ""
    try:
        return text_type(value)
    except Exception:
        return str(value)


def category_value(element):
    try:
        if element.Category is None:
            return None
        return id_value(element.Category.Id)
    except Exception:
        return None


def category_name(element):
    try:
        return safe_text(element.Category.Name)
    except Exception:
        return "Unknown"


def is_fabrication_part(element):
    return isinstance(element, FabricationPart)


def is_straight_pipe(element):
    category = category_value(element)
    if category == CATEGORY_PIPE:
        return True
    if category == CATEGORY_FABRICATION and is_fabrication_part(element):
        try:
            return bool(element.IsAStraight())
        except Exception:
            return False
    return False


def component_kind(element):
    if is_straight_pipe(element):
        return "pipe"
    category = category_value(element)
    if category == CATEGORY_FITTING:
        return "fitting"
    if category == CATEGORY_ACCESSORY:
        return "accessory"
    if category == CATEGORY_FABRICATION:
        return "fabrication component"
    return "unsupported"


def is_traversable(element):
    return category_value(element) in TRAVERSABLE_CATEGORIES


def get_connectors(element):
    """Return physical MEP connectors for native and fabrication elements."""
    manager = None
    try:
        manager = element.ConnectorManager
    except Exception:
        manager = None

    if manager is None and isinstance(element, FamilyInstance):
        try:
            if element.MEPModel is not None:
                manager = element.MEPModel.ConnectorManager
        except Exception:
            manager = None

    if manager is None:
        return []

    try:
        return [connector for connector in manager.Connectors]
    except Exception:
        return []


def connector_references(connector):
    try:
        if not connector.IsConnected:
            return []
        return [reference for reference in connector.AllRefs]
    except Exception:
        return []


def connected_pairs(element):
    """Yield (connector, other connector, other owner) for external refs."""
    owner_id = id_value(element.Id)
    for connector in get_connectors(element):
        for other_connector in connector_references(connector):
            try:
                other = other_connector.Owner
                if other is None or id_value(other.Id) == owner_id:
                    continue
                if not other.Document.Equals(doc):
                    continue
                yield connector, other_connector, other
            except Exception:
                continue


def hosted_parent(element):
    """Return a traversable host for face-hosted pipe accessories/fittings."""
    if not isinstance(element, FamilyInstance):
        return None
    try:
        host = element.Host
        if host is not None and host.Document.Equals(doc) and is_traversable(host):
            return host
    except Exception:
        pass
    return None


def all_traversable_elements():
    """Collect piping elements once so reverse-only connections are discoverable."""
    elements = {}
    for builtin_category in BINDING_CATEGORIES:
        try:
            collector = (
                FilteredElementCollector(doc)
                .OfCategory(builtin_category)
                .WhereElementIsNotElementType()
            )
            for element in collector:
                if is_traversable(element):
                    elements[id_value(element.Id)] = element
        except Exception:
            continue
    return elements


def discover_network(seed_elements):
    """Discover an undirected connector/host graph from the selected seeds.

    Revit normally exposes a connection from both elements. Some face-hosted
    Pipe Accessories, however, expose it only from the accessory side (or only
    as FamilyInstance.Host). Building the graph from all piping candidates
    makes those relationships reachable from a selected pipe.
    """
    candidates = all_traversable_elements()
    adjacency = defaultdict(set)

    for seed in seed_elements:
        candidates[id_value(seed.Id)] = seed

    for element_id, element in list(candidates.items()):
        for _, _, other in connected_pairs(element):
            if not is_traversable(other):
                continue
            other_id = id_value(other.Id)
            candidates[other_id] = other
            adjacency[element_id].add(other_id)
            adjacency[other_id].add(element_id)

        host = hosted_parent(element)
        if host is not None:
            host_id = id_value(host.Id)
            candidates[host_id] = host
            adjacency[element_id].add(host_id)
            adjacency[host_id].add(element_id)

    network = {}
    pending = deque(id_value(seed.Id) for seed in seed_elements)

    while pending:
        element_id = pending.popleft()
        if element_id in network:
            continue
        element = candidates.get(element_id)
        if element is None or not is_traversable(element):
            continue

        network[element_id] = element
        for other_id in adjacency.get(element_id, []):
            if other_id not in network:
                pending.append(other_id)

    return network


def net_element_ids(elements):
    element_ids = List[ElementId]()
    for element in elements:
        element_ids.Add(element.Id)
    return element_ids


def parameter_text(element, builtin_parameter):
    try:
        parameter = element.get_Parameter(builtin_parameter)
        if parameter is None:
            return ""
        value = parameter.AsValueString()
        if value:
            return safe_text(value)
        value = parameter.AsString()
        if value:
            return safe_text(value)
    except Exception:
        pass
    return ""


def lookup_parameter_text(element, parameter_name):
    try:
        parameters = element.GetParameters(parameter_name)
        for parameter in parameters:
            value = parameter.AsValueString() or parameter.AsString()
            if value:
                return safe_text(value)
    except Exception:
        pass
    return ""


def family_and_type(element):
    if is_fabrication_part(element):
        family = safe_text(getattr(element, "ServiceName", "")) or "Fabrication"
        type_name = (
            safe_text(getattr(element, "ProductName", ""))
            or safe_text(getattr(element, "Alias", ""))
            or safe_text(getattr(element, "Name", ""))
            or "Fabrication Part"
        )
        return family, type_name

    try:
        element_type = doc.GetElement(element.GetTypeId())
        if element_type is not None:
            family = safe_text(getattr(element_type, "FamilyName", ""))
            type_name = safe_text(getattr(element_type, "Name", ""))
            if family or type_name:
                return family or category_name(element), type_name or safe_text(element.Name)
    except Exception:
        pass

    return category_name(element), safe_text(getattr(element, "Name", ""))


def connection_signature(element, connector):
    values = [
        category_name(element),
        safe_text(getattr(element, "Name", "")),
        safe_text(getattr(connector, "Description", "")),
        parameter_text(element, BuiltInParameter.PIPING_CONNECTION_TYPE),
        lookup_parameter_text(element, "Connection Type"),
        lookup_parameter_text(element, "Connector Type"),
        lookup_parameter_text(element, "Joint Type"),
    ]
    family, type_name = family_and_type(element)
    values.extend([family, type_name])
    if is_fabrication_part(element):
        values.extend(
            [
                safe_text(getattr(element, "Alias", "")),
                safe_text(getattr(element, "ProductName", "")),
                safe_text(getattr(element, "ProductShortDescription", "")),
                safe_text(getattr(element, "ProductLongDescription", "")),
            ]
        )
    return " ".join(values).lower()


def is_explicitly_non_welded(element_a, connector_a, element_b, connector_b):
    signature = "{} {}".format(
        connection_signature(element_a, connector_a),
        connection_signature(element_b, connector_b),
    )
    return any(keyword in signature for keyword in NON_WELDED_KEYWORDS)


def pipe_length(element):
    if is_fabrication_part(element):
        try:
            return float(element.CenterlineLength)
        except Exception:
            return None
    try:
        if element.Location is not None and element.Location.Curve is not None:
            return float(element.Location.Curve.Length)
    except Exception:
        pass
    try:
        parameter = element.get_Parameter(BuiltInParameter.CURVE_ELEM_LENGTH)
        if parameter is not None:
            return float(parameter.AsDouble())
    except Exception:
        pass
    return None


def pipe_diameter(element):
    try:
        parameter = element.get_Parameter(BuiltInParameter.RBS_PIPE_DIAMETER_PARAM)
        if parameter is not None and parameter.StorageType == StorageType.Double:
            diameter = float(parameter.AsDouble())
            if diameter > 0.0:
                return diameter, safe_text(parameter.AsValueString())
    except Exception:
        pass

    round_diameters = []
    for connector in get_connectors(element):
        try:
            diameter = float(connector.Radius) * 2.0
            if diameter > 0.0:
                round_diameters.append(diameter)
        except Exception:
            continue
    if round_diameters:
        diameter = max(round_diameters)
        return diameter, format_length(diameter)
    return None, "Unknown"


def insulation_thickness(element):
    if is_fabrication_part(element):
        try:
            if element.HasInsulation:
                return float(element.InsulationThickness)
        except Exception:
            pass
        return 0.0

    values = []
    try:
        insulation_ids = PipeInsulation.GetInsulationIds(doc, element.Id)
        for insulation_id in insulation_ids:
            insulation = doc.GetElement(insulation_id)
            if insulation is not None:
                values.append(float(insulation.Thickness))
    except Exception:
        pass
    return max(values) if values else 0.0


def format_length(value):
    if value is None:
        return "Unknown"
    try:
        return safe_text(UnitFormatUtils.Format(doc.GetUnits(), SpecTypeId.Length, value, False))
    except Exception:
        return "{:.1f} mm".format(float(value) * 304.8)


def project_stock_length():
    """Return (internal length, label): metric 6 m stock pipe length."""
    return UnitUtils.ConvertToInternalUnits(6.0, UnitTypeId.Meters), "6 m"


def system_type_and_name(element):
    system_type = parameter_text(element, BuiltInParameter.RBS_PIPING_SYSTEM_TYPE_PARAM)
    system_name = parameter_text(element, BuiltInParameter.RBS_SYSTEM_NAME_PARAM)
    if is_fabrication_part(element):
        if not system_type:
            system_type = safe_text(getattr(element, "ServiceName", ""))
        if not system_name:
            system_name = safe_text(getattr(element, "ServiceAbbreviation", ""))
    return system_type or "Unassigned", system_name or "Unassigned"


def build_pipe_rows(network, stock_length, stock_label):
    rows = {}
    for element_id, element in network.items():
        if not is_straight_pipe(element):
            continue
        length = pipe_length(element)
        diameter, diameter_display = pipe_diameter(element)
        insulation = insulation_thickness(element)
        family, type_name = family_and_type(element)
        system_type, system_name = system_type_and_name(element)
        row = {
            "element": element,
            "element_id": element_id,
            "category": category_name(element),
            "family": family,
            "type": type_name,
            "system_type": system_type,
            "system_name": system_name,
            "diameter": diameter,
            "diameter_display": diameter_display or (format_length(diameter) if diameter else "Unknown"),
            "insulation": insulation,
            "insulation_display": format_length(insulation) if insulation > 0.0 else "None",
            "length": length,
            "length_display": format_length(length),
            "stock_label": stock_label,
            "joint_count": 0,
            "stock_count": stock_weld_count(length, stock_length),
            "diameter_mm": 0.0,
            "warnings": [],
        }
        if length is None:
            row["warnings"].append("Pipe length unavailable; stock welds omitted")
        rows[element_id] = row
    return rows


def qualifying_joint(element_a, element_b):
    kind_a = component_kind(element_a)
    kind_b = component_kind(element_b)
    if kind_a == "pipe" and kind_b == "pipe":
        return True
    if kind_a == "pipe" and kind_b in ("fitting", "accessory", "fabrication component"):
        return True
    if kind_b == "pipe" and kind_a in ("fitting", "accessory", "fabrication component"):
        return True
    return False


def owning_pipe_id(element_a, element_b):
    a_is_pipe = is_straight_pipe(element_a)
    b_is_pipe = is_straight_pipe(element_b)
    if a_is_pipe and b_is_pipe:
        return min(id_value(element_a.Id), id_value(element_b.Id))
    if a_is_pipe:
        return id_value(element_a.Id)
    if b_is_pipe:
        return id_value(element_b.Id)
    return None


def count_connection_welds(network, rows):
    seen = set()
    observed_element_pairs = set()
    component_counts = defaultdict(int)
    excluded = []
    inferred_hosted = []

    for element_id, element in network.items():
        for connector, other_connector, other in connected_pairs(element):
            other_id = id_value(other.Id)
            if other_id not in network:
                continue
            try:
                key = connector_pair_key(
                    element_id, connector.Id, other_id, other_connector.Id
                )
            except Exception:
                continue
            if key in seen:
                continue
            seen.add(key)

            if not qualifying_joint(element, other):
                continue
            element_pair = tuple(sorted((element_id, other_id)))
            observed_element_pairs.add(element_pair)
            if is_explicitly_non_welded(element, connector, other, other_connector):
                excluded.append((element.Id, other.Id))
                continue

            owner_id = owning_pipe_id(element, other)
            if owner_id is not None and owner_id in rows:
                rows[owner_id]["joint_count"] += 1
            if not is_straight_pipe(element):
                component_counts[element_id] += 1
            if not is_straight_pipe(other):
                component_counts[other_id] += 1

    # "Attaches To" accessories can be hosted on a pipe without Revit exposing
    # a physical connector pair on the pipe. Count one host weld only when no
    # connector relationship between the same two elements was already seen.
    for element_id, element in network.items():
        if component_kind(element) not in ("fitting", "accessory"):
            continue
        host = hosted_parent(element)
        if host is None or not is_straight_pipe(host):
            continue
        host_id = id_value(host.Id)
        if host_id not in rows:
            continue
        element_pair = tuple(sorted((element_id, host_id)))
        if element_pair in observed_element_pairs:
            continue
        observed_element_pairs.add(element_pair)
        rows[host_id]["joint_count"] += 1
        component_counts[element_id] += 1
        inferred_hosted.append((host.Id, element.Id))

    return excluded, inferred_hosted, dict(component_counts)


def finish_quantities(rows):
    for row in rows.values():
        row["total_count"] = row["joint_count"] + row["stock_count"]
        if row["diameter"] is None:
            if row["total_count"]:
                row["warnings"].append(
                    "Nominal diameter unavailable; diameter-mm omitted"
                )
            row["diameter_mm"] = 0.0
        else:
            diameter_mm_each = UnitUtils.ConvertFromInternalUnits(
                row["diameter"], UnitTypeId.Millimeters
            )
            row["diameter_mm"] = diameter_mm_each * row["total_count"]


def find_bound_definition_by_name(name):
    iterator = doc.ParameterBindings.ForwardIterator()
    iterator.Reset()
    while iterator.MoveNext():
        definition = iterator.Key
        if safe_text(definition.Name) == name:
            return definition, iterator.Current
    return None, None


def definition_is_integer(definition):
    try:
        return definition.GetDataType() == SpecTypeId.Int.Integer
    except Exception:
        return False


def bundled_external_definition():
    if not os.path.isfile(SHARED_PARAMETER_FILE):
        raise IOError("Bundled shared parameter file is missing")

    original_file = ""
    try:
        original_file = safe_text(app.SharedParametersFilename)
    except Exception:
        original_file = ""

    try:
        app.SharedParametersFilename = SHARED_PARAMETER_FILE
        definition_file = app.OpenSharedParameterFile()
        if definition_file is None:
            raise IOError("Revit could not open the bundled shared parameter file")
        group = definition_file.Groups.get_Item(SHARED_PARAMETER_GROUP)
        if group is None:
            raise IOError("Shared parameter group '{}' is missing".format(SHARED_PARAMETER_GROUP))
        definition = group.Definitions.get_Item(PARAM_NAME)
        if definition is None:
            raise IOError("Shared parameter '{}' is missing".format(PARAM_NAME))
        return definition
    finally:
        try:
            app.SharedParametersFilename = original_file
        except Exception:
            pass


def desired_category_set(existing_binding=None):
    category_set = app.Create.NewCategorySet()
    included = set()

    if isinstance(existing_binding, InstanceBinding):
        for category in existing_binding.Categories:
            try:
                key = id_value(category.Id)
                if key not in included:
                    category_set.Insert(category)
                    included.add(key)
            except Exception:
                continue

    for builtin_category in BINDING_CATEGORIES:
        try:
            category = doc.Settings.Categories.get_Item(builtin_category)
            key = id_value(category.Id)
            if category.AllowsBoundParameters and key not in included:
                category_set.Insert(category)
                included.add(key)
        except Exception:
            continue
    return category_set


def prepare_parameter_definition():
    """Return definition, existing binding, needs insert/reinsert, or conflict."""
    existing_shared = SharedParameterElement.Lookup(doc, PARAM_GUID)
    name_definition, _ = find_bound_definition_by_name(PARAM_NAME)

    if existing_shared is not None:
        definition = existing_shared.GetDefinition()
        if safe_text(definition.Name) != PARAM_NAME:
            return None, None, None, "The configured GUID belongs to another parameter"
        if not definition_is_integer(definition):
            return None, None, None, "Existing Joint Weld Count is not an integer parameter"
        binding = doc.ParameterBindings.get_Item(definition)
        if binding is not None and not isinstance(binding, InstanceBinding):
            return None, None, None, "Existing Joint Weld Count is a type parameter"
        return definition, binding, "reinsert" if binding is not None else "insert", None

    if name_definition is not None:
        return (
            None,
            None,
            None,
            "A different project/shared parameter named Joint Weld Count already exists",
        )

    try:
        definition = bundled_external_definition()
    except Exception as error:
        return None, None, None, safe_text(error)
    if not definition_is_integer(definition):
        return None, None, None, "Bundled Joint Weld Count definition is not integer"
    return definition, None, "insert", None


def element_parameter_name_conflict(network):
    """Detect family/project parameters with the same name but another GUID."""
    for element_id, element in network.items():
        try:
            candidates = element.GetParameters(PARAM_NAME)
        except Exception:
            continue
        for parameter in candidates:
            try:
                if parameter.IsShared and parameter.GUID == PARAM_GUID:
                    continue
            except Exception:
                pass
            return (
                "Element {} already has a different parameter named {}".format(
                    element_id, PARAM_NAME
                )
            )
    return None


def update_shared_parameter(network, rows, component_counts):
    element_conflict = element_parameter_name_conflict(network)
    if element_conflict:
        return "Parameter update skipped", [element_conflict]

    definition, existing_binding, operation, conflict = prepare_parameter_definition()
    if conflict:
        return "Parameter update skipped", [conflict]

    warnings = []
    transaction = Transaction(doc, "Update Joint Weld Count")
    try:
        transaction.Start()
        category_set = desired_category_set(existing_binding)
        binding = app.Create.NewInstanceBinding(category_set)

        if operation == "reinsert":
            success = doc.ParameterBindings.ReInsert(definition, binding, GroupTypeId.Plumbing)
        else:
            success = doc.ParameterBindings.Insert(definition, binding, GroupTypeId.Plumbing)
        if not success:
            raise RuntimeError("Revit rejected the Joint Weld Count category binding")

        doc.Regenerate()
        updated_pipes = 0
        updated_components = 0
        for element_id, element in network.items():
            value = (
                rows[element_id]["total_count"]
                if element_id in rows
                else component_counts.get(element_id, 0)
            )
            try:
                parameter = element.get_Parameter(PARAM_GUID)
                if parameter is None:
                    warnings.append(
                        "Element {} has no bound Joint Weld Count parameter".format(element_id)
                    )
                    continue
                if parameter.StorageType != StorageType.Integer or parameter.IsReadOnly:
                    warnings.append(
                        "Element {} has a non-writable Joint Weld Count parameter".format(element_id)
                    )
                    continue
                parameter.Set(int(value))
                if element_id in rows:
                    updated_pipes += 1
                else:
                    updated_components += 1
            except Exception as error:
                warnings.append(
                    "Element {} could not be updated: {}".format(element_id, safe_text(error))
                )

        commit_status = transaction.Commit()
        if commit_status != TransactionStatus.Committed:
            raise RuntimeError("Revit rolled back the Joint Weld Count transaction")
        return (
            "Updated {} pipes and {} fittings/accessories".format(
                updated_pipes, updated_components
            ),
            warnings,
        )
    except Exception as error:
        try:
            transaction.RollBack()
        except Exception:
            pass
        warnings.append("Parameter transaction failed: {}".format(safe_text(error)))
        return "Parameter update failed", warnings


def grouped_rows(rows):
    groups = defaultdict(
        lambda: {"pipes": 0, "joint": 0, "stock": 0, "total": 0, "dia_mm": 0.0}
    )
    for row in rows.values():
        key = (
            row["category"],
            row["family"],
            row["type"],
            row["system_type"],
            row["system_name"],
            row["diameter_display"],
            row["insulation_display"],
        )
        group = groups[key]
        group["pipes"] += 1
        group["joint"] += row["joint_count"]
        group["stock"] += row["stock_count"]
        group["total"] += row["total_count"]
        group["dia_mm"] += row["diameter_mm"]

    result = []
    for key in sorted(groups.keys()):
        group = groups[key]
        result.append(
            list(key)
            + [
                group["pipes"],
                group["joint"],
                group["stock"],
                group["total"],
                "{:.2f}".format(group["dia_mm"]),
            ]
        )
    return result


REPORT_COLUMNS = [
    "Element ID",
    "Category",
    "Family",
    "Type",
    "Pipe System Type",
    "System Name",
    "Diameter",
    "Insulation Thickness",
    "Pipe Length",
    "Joint Welds",
    "Stock Welds",
    "Total Welds",
    "Diameter-mm",
    "Warnings",
]


def detail_table_rows(rows, clickable=True):
    table = []
    for element_id in sorted(rows.keys()):
        row = rows[element_id]
        element_label = safe_text(element_id)
        if clickable:
            element_label = output.linkify(row["element"].Id, title=element_label)
        table.append(
            [
                element_label,
                row["category"],
                row["family"],
                row["type"],
                row["system_type"],
                row["system_name"],
                row["diameter_display"],
                row["insulation_display"],
                row["length_display"],
                row["joint_count"],
                row["stock_count"],
                row["total_count"],
                "{:.2f}".format(row["diameter_mm"]),
                "; ".join(row["warnings"]),
            ]
        )
    return table


def component_table_rows(network, component_counts, clickable=True):
    table = []
    for element_id in sorted(network.keys()):
        element = network[element_id]
        if is_straight_pipe(element):
            continue
        family, type_name = family_and_type(element)
        system_type, system_name = system_type_and_name(element)
        element_label = safe_text(element_id)
        if clickable:
            element_label = output.linkify(element.Id, title=element_label)
        table.append(
            [
                element_label,
                category_name(element),
                family,
                type_name,
                system_type,
                system_name,
                component_counts.get(element_id, 0),
            ]
        )
    return table


def csv_escape(value):
    value = safe_text(value)
    if any(character in value for character in (",", '"', "\r", "\n")):
        return '"{}"'.format(value.replace('"', '""'))
    return value


def export_csv(rows):
    default_name = "{}_Weld_Count.csv".format(doc.Title)
    path = forms.save_file(
        file_ext="csv",
        default_name=default_name,
        title="Export Piping Weld Report",
    )
    if not path:
        return None

    writer = StreamWriter(path, False, UTF8Encoding(True))
    try:
        writer.WriteLine(",".join(csv_escape(column) for column in REPORT_COLUMNS))
        for data_row in detail_table_rows(rows, clickable=False):
            writer.WriteLine(",".join(csv_escape(value) for value in data_row))
    finally:
        writer.Dispose()
    return path


def print_report(
    network,
    rows,
    stock_label,
    excluded,
    inferred_hosted,
    component_counts,
    parameter_status,
    warnings,
):
    total_joint = sum(row["joint_count"] for row in rows.values())
    total_stock = sum(row["stock_count"] for row in rows.values())
    total_welds = sum(row["total_count"] for row in rows.values())
    total_diameter_mm = sum(row["diameter_mm"] for row in rows.values())

    output.set_title("Connected Piping Weld Count")
    output.print_md("# Connected Piping Weld Count")
    output.print_md(
        "**Network:** {} pipes, {} connected components  \n"
        "**Stock length:** {}  \n"
        "**Connection welds:** {}  \n"
        "**Stock-length welds:** {}  \n"
        "**Total welds:** {}  \n"
        "**Diameter-mm:** {:.2f}  \n"
        "**Model parameters:** {}".format(
            len(rows),
            len(network) - len(rows),
            stock_label,
            total_joint,
            total_stock,
            total_welds,
            total_diameter_mm,
            parameter_status,
        )
    )

    output.print_table(
        table_data=grouped_rows(rows),
        title="Grouped Summary",
        columns=[
            "Category",
            "Family",
            "Type",
            "Pipe System Type",
            "System Name",
            "Diameter",
            "Insulation Thickness",
            "Pipes",
            "Joint Welds",
            "Stock Welds",
            "Total Welds",
            "Diameter-mm",
        ],
    )
    output.print_table(
        table_data=detail_table_rows(rows),
        title="Pipe Details",
        columns=REPORT_COLUMNS,
    )
    component_rows = component_table_rows(network, component_counts)
    if component_rows:
        output.print_table(
            table_data=component_rows,
            title="Fitting and Accessory Joint Weld Counts",
            columns=[
                "Element ID",
                "Category",
                "Family",
                "Type",
                "Pipe System Type",
                "System Name",
                "Joint Weld Count",
            ],
        )

    combined_warnings = list(warnings)
    for row in rows.values():
        for warning in row["warnings"]:
            combined_warnings.append("Element {}: {}".format(row["element_id"], warning))
    if excluded:
        combined_warnings.append(
            "{} explicitly threaded/grooved connector pair(s) were excluded".format(
                len(excluded)
            )
        )
    if inferred_hosted:
        combined_warnings.append(
            "{} hosted pipe-accessory/fitting connection(s) were counted from "
            "Revit host relationships because no physical connector pair was exposed".format(
                len(inferred_hosted)
            )
        )
    if combined_warnings:
        output.print_md("## Warnings")
        for warning in combined_warnings:
            output.print_md("- {}".format(warning))


def main():
    if doc.IsFamilyDocument:
        forms.alert(
            "Weld Counter must be run in a Revit project document.",
            title="Weld Counter",
            warn_icon=True,
            exitscript=True,
        )

    original_ids = [element_id for element_id in uidoc.Selection.GetElementIds()]
    selected_elements = [doc.GetElement(element_id) for element_id in original_ids]
    seed_elements = [
        element
        for element in selected_elements
        if element is not None and is_straight_pipe(element)
    ]

    if not seed_elements:
        forms.alert(
            "Select one or more native pipes or straight fabrication pipework, "
            "then run Weld Counter again.",
            title="Weld Counter",
            warn_icon=True,
            exitscript=True,
        )

    network = discover_network(seed_elements)
    network_elements = list(network.values())
    pipe_count = sum(1 for element in network_elements if is_straight_pipe(element))
    component_count = len(network_elements) - pipe_count

    try:
        uidoc.Selection.SetElementIds(net_element_ids(network_elements))
    except Exception:
        pass

    confirmed = forms.alert(
        "Connected network found:\n\n"
        "{} straight pipes\n"
        "{} fittings/accessories\n"
        "{} total elements\n\n"
        "Continue with weld counting and parameter updates?".format(
            pipe_count, component_count, len(network_elements)
        ),
        title="Confirm Connected Piping Network",
        yes=True,
        no=True,
        ok=False,
        warn_icon=False,
    )
    if not confirmed:
        try:
            restored = List[ElementId]()
            for element_id in original_ids:
                restored.Add(element_id)
            uidoc.Selection.SetElementIds(restored)
        except Exception:
            pass
        script.exit()

    stock_length, stock_label = project_stock_length()
    rows = build_pipe_rows(network, stock_length, stock_label)
    excluded, inferred_hosted, component_counts = count_connection_welds(network, rows)
    finish_quantities(rows)
    parameter_status, parameter_warnings = update_shared_parameter(
        network, rows, component_counts
    )

    print_report(
        network,
        rows,
        stock_label,
        excluded,
        inferred_hosted,
        component_counts,
        parameter_status,
        parameter_warnings,
    )

    if forms.alert(
        "Export the pipe detail table to CSV?",
        title="Weld Counter",
        yes=True,
        no=True,
        ok=False,
        warn_icon=False,
    ):
        try:
            exported_path = export_csv(rows)
            if exported_path:
                output.print_md("CSV exported to `{}`".format(exported_path))
        except Exception as error:
            forms.alert(
                "CSV export failed:\n{}".format(safe_text(error)),
                title="Weld Counter",
                warn_icon=True,
            )


if __name__ == "__main__":
    main()
