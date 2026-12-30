# -*- coding: utf-8 -*-
from __future__ import print_function

__title__ = "Copy Elements\nBetween Projects"
__doc__ = """Version = 1.0
Date = 16.07.2026

Copies model elements between two open Revit projects using two picked
reference points. The first click captures source elements and a source
point. After switching projects, the second click picks the target point
and copies the elements while preserving compatible worksets and instance
parameters.

Designed for Revit 2026 and pyRevit. The syntax remains IronPython-safe.
Detailed diagnostics are printed and written to a rotating per-user log.
"""

import io
import json
import os
import sys
import traceback
import uuid
from datetime import datetime

import clr
clr.AddReference("System")

from System import Convert, Enum, Guid, Int64
from System.Collections.Generic import List

from pyrevit import DB, UI, forms, script


app = __revit__.Application
uidoc = __revit__.ActiveUIDocument
doc = uidoc.Document
output = script.get_output()

TOOL_TITLE = "Copy Elements Between Projects"
STATE_FILE_ID = "copy_elements_between_projects_pending"
LOG_FILE_ID = "copy_elements_between_projects"
LOG_SIZE_LIMIT = 1024 * 1024
LOG_BACKUP_COUNT = 5
MATCH_TOLERANCE_FT = 0.01


# ----------------------------------------------------------------------
# Diagnostics
# ----------------------------------------------------------------------

class DiagnosticLog(object):
    def __init__(self, operation_id):
        self.operation_id = operation_id
        self.stage = "STARTUP"
        self.log_path = self._get_log_path()
        self._rotate_if_needed()

    def _get_log_path(self):
        try:
            return script.get_data_file(LOG_FILE_ID, "log")
        except Exception:
            return None

    def _rotate_if_needed(self):
        if not self.log_path:
            return
        try:
            if not os.path.exists(self.log_path):
                return
            if os.path.getsize(self.log_path) < LOG_SIZE_LIMIT:
                return
            oldest = self.log_path + ".{}".format(LOG_BACKUP_COUNT)
            if os.path.exists(oldest):
                os.remove(oldest)
            index = LOG_BACKUP_COUNT - 1
            while index >= 1:
                source = self.log_path + ".{}".format(index)
                target = self.log_path + ".{}".format(index + 1)
                if os.path.exists(source):
                    os.rename(source, target)
                index -= 1
            os.rename(self.log_path, self.log_path + ".1")
        except Exception:
            # Logging must never prevent the Revit operation.
            pass

    def set_stage(self, stage):
        self.stage = stage
        self.debug("Entered stage: {}".format(stage))

    def _line(self, level, message):
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        return u"{} | {} | {} | {} | {}".format(
            stamp, self.operation_id, level, self.stage, safe_text(message)
        )

    def _write_file(self, line):
        if not self.log_path:
            return
        try:
            with io.open(self.log_path, "a", encoding="utf-8") as log_file:
                log_file.write(line + u"\n")
        except Exception:
            pass

    def write(self, level, message):
        line = self._line(level, message)
        try:
            print(line)
        except Exception:
            print(line.encode("ascii", "replace"))
        self._write_file(line)

    def debug(self, message):
        self.write("DEBUG", message)

    def info(self, message):
        self.write("INFO", message)

    def warning(self, message):
        self.write("WARNING", message)

    def error(self, message, include_traceback=False):
        self.write("ERROR", message)
        if include_traceback:
            self.write("ERROR", traceback.format_exc())


def safe_text(value):
    try:
        return unicode(value)  # noqa: F821 - IronPython 2
    except NameError:
        return str(value)
    except Exception:
        return repr(value)


def new_operation_id():
    return datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + str(uuid.uuid4())[:8]


def show_error(log, message):
    log.error(message, include_traceback=True)
    forms.alert(
        "{}\n\nOperation ID: {}\nSee the pyRevit output and log for details.".format(
            message, log.operation_id
        ),
        title=TOOL_TITLE,
        warn_icon=True
    )


# ----------------------------------------------------------------------
# Revit 2026 compatibility and safe data helpers
# ----------------------------------------------------------------------

def id_value(element_id):
    """Return a full 64-bit value in Revit 2024+ with an older fallback."""
    if element_id is None:
        return -1
    try:
        return int(element_id.Value)
    except Exception:
        try:
            return int(element_id.IntegerValue)
        except Exception:
            return -1


def enum_value(enum_item):
    try:
        return int(Convert.ToInt64(enum_item))
    except Exception:
        try:
            return int(enum_item)
        except Exception:
            return 0


def builtin_parameter_from_value(value):
    return Enum.ToObject(DB.BuiltInParameter, Int64(value))


def document_key(document):
    path = document.PathName or ""
    return {
        "title": document.Title,
        "path": path,
        "is_saved": bool(path)
    }


def same_document_key(document, key):
    current_path = document.PathName or ""
    saved_path = key.get("path") or ""
    if current_path and saved_path:
        return current_path.lower() == saved_path.lower()
    return document.Title == key.get("title")


def find_open_document(key):
    for open_doc in list(app.Documents):
        if open_doc.IsFamilyDocument or open_doc.IsLinked:
            continue
        if same_document_key(open_doc, key):
            return open_doc
    return None


def state_path():
    return script.get_instance_data_file(STATE_FILE_ID)


def load_state():
    path = state_path()
    if not os.path.exists(path):
        return None
    try:
        with io.open(path, "r", encoding="utf-8") as state_file:
            return json.load(state_file)
    except Exception:
        try:
            os.remove(path)
        except Exception:
            pass
        return None


def save_state(state):
    with io.open(state_path(), "w", encoding="utf-8") as state_file:
        json.dump(state, state_file, ensure_ascii=False, indent=2)


def clear_state(log=None, reason=None):
    path = state_path()
    try:
        if os.path.exists(path):
            os.remove(path)
        if log and reason:
            log.info("Pending state cleared: {}".format(reason))
    except Exception as exc:
        if log:
            log.warning("Could not clear pending state: {}".format(exc))


def xyz_to_data(point):
    return {"x": point.X, "y": point.Y, "z": point.Z}


def data_to_xyz(data):
    return DB.XYZ(float(data["x"]), float(data["y"]), float(data["z"]))


def element_name(element):
    if element is None:
        return ""
    try:
        return element.Name or ""
    except Exception:
        try:
            return DB.Element.Name.GetValue(element) or ""
        except Exception:
            return ""


def category_data(element):
    try:
        category = element.Category
        if category is None:
            return {"id": -1, "name": "<No Category>"}
        return {"id": id_value(category.Id), "name": category.Name or ""}
    except Exception:
        return {"id": -1, "name": "<Unknown Category>"}


def element_center(element):
    try:
        location = element.Location
        if isinstance(location, DB.LocationPoint):
            return location.Point
        if isinstance(location, DB.LocationCurve):
            return location.Curve.Evaluate(0.5, True)
    except Exception:
        pass
    try:
        box = element.get_BoundingBox(None)
        if box is not None:
            local_center = DB.XYZ(
                (box.Min.X + box.Max.X) / 2.0,
                (box.Min.Y + box.Max.Y) / 2.0,
                (box.Min.Z + box.Max.Z) / 2.0
            )
            try:
                return box.Transform.OfPoint(local_center)
            except Exception:
                return local_center
    except Exception:
        pass
    return None


def type_descriptor(document, element):
    descriptor = {"family": "", "type": "", "category_id": -1}
    descriptor["category_id"] = category_data(element)["id"]
    try:
        type_id = element.GetTypeId()
        if type_id is None or id_value(type_id) < 0:
            return descriptor
        element_type = document.GetElement(type_id)
        if element_type is None:
            return descriptor
        descriptor["type"] = element_name(element_type)
        try:
            descriptor["family"] = element_type.FamilyName or ""
        except Exception:
            try:
                descriptor["family"] = element_type.Family.Name or ""
            except Exception:
                descriptor["family"] = element_type.GetType().Name
    except Exception:
        pass
    return descriptor


def descriptor_key(descriptor):
    return u"{}|{}|{}".format(
        descriptor.get("category_id", -1),
        descriptor.get("family", "").lower(),
        descriptor.get("type", "").lower()
    )


def parameter_data_type(parameter):
    try:
        data_type = parameter.Definition.GetDataType()
        return data_type.TypeId or ""
    except Exception:
        return ""


def parameter_storage_name(parameter):
    try:
        return str(parameter.StorageType)
    except Exception:
        return "None"


def parameter_value(parameter):
    storage = parameter.StorageType
    if storage == DB.StorageType.String:
        return parameter.AsString()
    if storage == DB.StorageType.Integer:
        return parameter.AsInteger()
    if storage == DB.StorageType.Double:
        return parameter.AsDouble()
    if storage == DB.StorageType.ElementId:
        return id_value(parameter.AsElementId())
    return None


def parameter_identifier(parameter):
    parameter_id = id_value(parameter.Id)
    if parameter_id < 0:
        return {"kind": "builtin", "value": parameter_id}
    try:
        if parameter.IsShared:
            return {"kind": "shared", "value": str(parameter.GUID)}
    except Exception:
        pass
    return {"kind": "name", "value": parameter.Definition.Name}


def snapshot_parameters(element, log):
    snapshots = []
    for parameter in element.Parameters:
        try:
            identifier = parameter_identifier(parameter)
            storage_name = parameter_storage_name(parameter)
            snapshots.append({
                "identifier": identifier,
                "name": parameter.Definition.Name,
                "storage": storage_name,
                "data_type": parameter_data_type(parameter),
                "has_value": bool(parameter.HasValue),
                "value": parameter_value(parameter)
            })
        except Exception as exc:
            log.warning(
                "Parameter snapshot skipped on source {}: {}".format(
                    id_value(element.Id), exc
                )
            )
    return snapshots


def source_workset_name(document, element):
    if not document.IsWorkshared:
        return None
    try:
        workset = document.GetWorksetTable().GetWorkset(element.WorksetId)
        return workset.Name if workset else None
    except Exception:
        return None


def capture_element(document, element, log):
    center = element_center(element)
    category = category_data(element)
    descriptor = type_descriptor(document, element)
    return {
        "unique_id": element.UniqueId,
        "element_id": id_value(element.Id),
        "category": category,
        "type": descriptor,
        "center": xyz_to_data(center) if center else None,
        "workset": source_workset_name(document, element),
        "parameters": snapshot_parameters(element, log)
    }


# ----------------------------------------------------------------------
# Selection and preflight
# ----------------------------------------------------------------------

def is_supported_model_element(element):
    if element is None or isinstance(element, DB.ElementType):
        return False
    try:
        if element.ViewSpecific:
            return False
    except Exception:
        pass
    try:
        category = element.Category
        return category is not None and category.CategoryType == DB.CategoryType.Model
    except Exception:
        return False


class ModelElementFilter(UI.Selection.ISelectionFilter):
    def AllowElement(self, element):
        return is_supported_model_element(element)

    def AllowReference(self, reference, position):
        return False


def collect_source_elements(log):
    log.set_stage("SOURCE_SELECTION")
    selected = []
    rejected = []
    for selected_id in list(uidoc.Selection.GetElementIds()):
        element = doc.GetElement(selected_id)
        if is_supported_model_element(element):
            selected.append(element)
        elif element is not None:
            rejected.append(id_value(element.Id))

    if rejected:
        log.warning("Rejected preselected non-model/view-specific IDs: {}".format(rejected))

    if not selected:
        try:
            references = uidoc.Selection.PickObjects(
                UI.Selection.ObjectType.Element,
                ModelElementFilter(),
                "Select model elements to copy, then click Finish"
            )
            selected = [doc.GetElement(reference.ElementId) for reference in references]
        except Exception as exc:
            log.info("Source selection cancelled: {}".format(exc))
            return []

    unique = []
    seen = set()
    for element in selected:
        if element is None or element.UniqueId in seen:
            continue
        seen.add(element.UniqueId)
        unique.append(element)
    log.info("Validated source element count: {}".format(len(unique)))
    return unique


def find_unselected_hosts(elements):
    selected_values = set([id_value(element.Id) for element in elements])
    missing = []
    for element in elements:
        try:
            host = element.Host
            if host is not None and id_value(host.Id) not in selected_values:
                missing.append((id_value(element.Id), id_value(host.Id)))
        except Exception:
            pass
    return missing


def resolve_source_elements(source_document, state, log):
    log.set_stage("SOURCE_VALIDATION")
    elements = []
    missing = []
    by_unique_id = {}
    for record in state.get("elements", []):
        unique_id = record.get("unique_id")
        element = None
        try:
            element = source_document.GetElement(unique_id)
        except Exception:
            element = None
        if element is None:
            missing.append(record.get("element_id"))
        else:
            elements.append(element)
            by_unique_id[unique_id] = element
    if missing:
        log.warning("Source elements no longer available: {}".format(missing))
    log.info("Live source elements available: {} of {}".format(
        len(elements), len(state.get("elements", []))
    ))
    return elements, by_unique_id


def duplicate_type_conflicts(source_document, source_elements, target_document, log):
    log.set_stage("TYPE_PREFLIGHT")
    source_keys = set()
    source_display = {}
    for element in source_elements:
        descriptor = type_descriptor(source_document, element)
        key = descriptor_key(descriptor)
        source_keys.add(key)
        source_display[key] = "{} : {}".format(
            descriptor.get("family") or category_data(element)["name"],
            descriptor.get("type") or "<Untyped>"
        )

    target_keys = set()
    collector = DB.FilteredElementCollector(target_document).WhereElementIsElementType()
    for target_type in collector:
        descriptor = {
            "category_id": category_data(target_type)["id"],
            "type": element_name(target_type),
            "family": ""
        }
        try:
            descriptor["family"] = target_type.FamilyName or ""
        except Exception:
            try:
                descriptor["family"] = target_type.Family.Name or ""
            except Exception:
                descriptor["family"] = target_type.GetType().Name
        target_keys.add(descriptor_key(descriptor))

    conflicts = sorted([source_display[key] for key in source_keys.intersection(target_keys)])
    log.info("Duplicate family/type conflicts detected: {}".format(len(conflicts)))
    for conflict in conflicts:
        log.debug("Duplicate type: {}".format(conflict))
    return conflicts


# ----------------------------------------------------------------------
# Copy/paste transaction support
# ----------------------------------------------------------------------

ACTIVE_LOG = None
LAST_OPERATION_ID = None


class UseDestinationTypesHandler(DB.IDuplicateTypeNamesHandler):
    def OnDuplicateTypeNamesFound(self, args):
        if ACTIVE_LOG:
            ACTIVE_LOG.warning("Revit requested duplicate type resolution; using target types.")
        return DB.DuplicateTypeAction.UseDestinationTypes


class CopyFailuresPreprocessor(DB.IFailuresPreprocessor):
    def PreprocessFailures(self, failures_accessor):
        try:
            messages = list(failures_accessor.GetFailureMessages())
            for message in messages:
                severity = message.GetSeverity()
                description = message.GetDescriptionText()
                failing_ids = [id_value(x) for x in list(message.GetFailingElementIds())]
                if ACTIVE_LOG:
                    ACTIVE_LOG.warning(
                        "Revit failure [{}] {} | element IDs {}".format(
                            severity, description, failing_ids
                        )
                    )
                if severity == DB.FailureSeverity.Warning:
                    failures_accessor.DeleteWarning(message)
        except Exception as exc:
            if ACTIVE_LOG:
                ACTIVE_LOG.error("Failure preprocessor error: {}".format(exc))
        return DB.FailureProcessingResult.Continue


def configure_transaction(transaction):
    options = transaction.GetFailureHandlingOptions()
    options.SetFailuresPreprocessor(CopyFailuresPreprocessor())
    options.SetClearAfterRollback(True)
    transaction.SetFailureHandlingOptions(options)


def commit_transaction(transaction, name):
    status = transaction.Commit()
    if status != DB.TransactionStatus.Committed:
        raise Exception("Transaction '{}' did not commit. Status: {}".format(name, status))


def rollback_transaction(transaction, log, name):
    try:
        if transaction.HasStarted():
            transaction.RollBack()
            log.warning("Rolled back transaction '{}'".format(name))
    except Exception as exc:
        log.error("Could not roll back transaction '{}': {}".format(name, exc))


def make_copy_options():
    options = DB.CopyPasteOptions()
    options.SetDuplicateTypeNamesHandler(UseDestinationTypesHandler())
    return options


def to_element_id_list(elements):
    result = List[DB.ElementId]()
    for element in elements:
        result.Add(element.Id)
    return result


def create_target_worksets(target_document, source_records, log):
    log.set_stage("WORKSET_PREFLIGHT")
    requested = sorted(set([
        record.get("workset") for record in source_records if record.get("workset")
    ]))
    mapping = {}
    stats = {"created": 0, "reused": 0, "failed": 0}
    if not target_document.IsWorkshared:
        log.warning("Target is not workshared; workset preservation is disabled.")
        return mapping, stats

    for workset in DB.FilteredWorksetCollector(target_document).OfKind(DB.WorksetKind.UserWorkset):
        mapping[workset.Name.lower()] = workset.Id

    missing = [name for name in requested if name.lower() not in mapping]
    stats["reused"] = len(requested) - len(missing)
    if not missing:
        log.info("All {} required worksets already exist.".format(len(requested)))
        return mapping, stats

    transaction = DB.Transaction(target_document, "Create Missing Source Worksets")
    transaction.Start()
    configure_transaction(transaction)
    try:
        for name in missing:
            try:
                created = DB.Workset.Create(target_document, name)
                mapping[name.lower()] = created.Id
                stats["created"] += 1
                log.info("Created target workset '{}'".format(name))
            except Exception as exc:
                stats["failed"] += 1
                log.error("Failed to create workset '{}': {}".format(name, exc))
        commit_transaction(transaction, "Create Missing Source Worksets")
    except Exception:
        rollback_transaction(transaction, log, "Create Missing Source Worksets")
        raise
    return mapping, stats


def copy_as_batch(source_document, source_elements, target_document, transform, log):
    log.set_stage("BATCH_COPY")
    transaction = DB.Transaction(target_document, "Copy Elements Between Projects")
    transaction.Start()
    configure_transaction(transaction)
    try:
        copied = DB.ElementTransformUtils.CopyElements(
            source_document,
            to_element_id_list(source_elements),
            target_document,
            transform,
            make_copy_options()
        )
        copied_ids = list(copied)
        commit_transaction(transaction, "Copy Elements Between Projects")
        log.info("Batch copy committed. Revit returned {} new IDs.".format(len(copied_ids)))
        return copied_ids, True, []
    except Exception as exc:
        log.error("Batch copy failed: {}".format(exc), include_traceback=True)
        rollback_transaction(transaction, log, "Copy Elements Between Projects")
        return [], False, []


def copy_individually(source_document, source_elements, target_document, transform, log):
    log.set_stage("INDIVIDUAL_RETRY")
    all_copied_ids = []
    per_source_ids = {}
    failures = []
    for element in source_elements:
        name = "Retry Source Element {}".format(id_value(element.Id))
        transaction = DB.Transaction(target_document, name)
        transaction.Start()
        configure_transaction(transaction)
        try:
            copied = DB.ElementTransformUtils.CopyElements(
                source_document,
                to_element_id_list([element]),
                target_document,
                transform,
                make_copy_options()
            )
            copied_ids = list(copied)
            commit_transaction(transaction, name)
            all_copied_ids.extend(copied_ids)
            per_source_ids[element.UniqueId] = copied_ids
            log.info(
                "Individual retry succeeded for source {} with {} returned IDs.".format(
                    id_value(element.Id), len(copied_ids)
                )
            )
        except Exception as exc:
            rollback_transaction(transaction, log, name)
            failures.append({"element_id": id_value(element.Id), "reason": safe_text(exc)})
            log.error(
                "Individual retry failed for source {}: {}".format(
                    id_value(element.Id), exc
                ),
                include_traceback=True
            )
    return all_copied_ids, per_source_ids, failures


# ----------------------------------------------------------------------
# Matching, worksets, and parameters
# ----------------------------------------------------------------------

def distance(first, second):
    try:
        return first.DistanceTo(second)
    except Exception:
        return float("inf")


def match_one_record(record, candidate_ids, target_document, translation, used_values, log):
    source_center_data = record.get("center")
    expected_center = None
    if source_center_data:
        expected_center = data_to_xyz(source_center_data).Add(translation)
    source_type_key = descriptor_key(record.get("type", {}))
    compatible = []
    for candidate_id in candidate_ids:
        value = id_value(candidate_id)
        if value in used_values:
            continue
        candidate = target_document.GetElement(candidate_id)
        if candidate is None or isinstance(candidate, DB.ElementType):
            continue
        if category_data(candidate)["id"] != record.get("category", {}).get("id"):
            continue
        candidate_type_key = descriptor_key(type_descriptor(target_document, candidate))
        if source_type_key != candidate_type_key:
            continue
        candidate_center = element_center(candidate)
        candidate_distance = distance(expected_center, candidate_center) if expected_center else None
        compatible.append((candidate_distance, candidate_id, candidate))

    if not compatible:
        log.warning("No target match for source element {}".format(record.get("element_id")))
        return None, "unmatched"

    if expected_center:
        compatible.sort(key=lambda item: item[0])
        best = compatible[0]
        if best[0] > MATCH_TOLERANCE_FT:
            log.warning(
                "Nearest target for source {} is {:.3f} mm away; match rejected.".format(
                    record.get("element_id"), best[0] * 304.8
                )
            )
            return None, "unmatched"
        if len(compatible) > 1 and abs(compatible[1][0] - best[0]) < 0.000001:
            log.warning("Ambiguous geometric match for source {}".format(record.get("element_id")))
            return None, "ambiguous"
        return best[1], "matched"

    if len(compatible) == 1:
        return compatible[0][1], "matched"
    log.warning("Ambiguous non-geometric match for source {}".format(record.get("element_id")))
    return None, "ambiguous"


def match_copied_elements(state, target_document, copied_ids, per_source_ids, translation, log):
    log.set_stage("ELEMENT_MATCHING")
    mapping = {}
    used_values = set()
    stats = {"matched": 0, "unmatched": 0, "ambiguous": 0}

    for record in state.get("elements", []):
        unique_id = record.get("unique_id")
        candidates = per_source_ids.get(unique_id, copied_ids)
        target_id, result = match_one_record(
            record, candidates, target_document, translation, used_values, log
        )
        if target_id is not None:
            mapping[unique_id] = target_id
            used_values.add(id_value(target_id))
        stats[result] += 1
        log.debug(
            "Match source {} -> target {} ({})".format(
                record.get("element_id"), id_value(target_id) if target_id else None, result
            )
        )
    log.info("Element matching totals: {}".format(stats))
    return mapping, stats


def find_target_parameter(target_element, snapshot):
    identifier = snapshot.get("identifier", {})
    kind = identifier.get("kind")
    value = identifier.get("value")
    if kind == "builtin":
        try:
            return target_element.get_Parameter(builtin_parameter_from_value(value)), "matched"
        except Exception:
            return None, "missing"
    if kind == "shared":
        try:
            return target_element.get_Parameter(Guid(value)), "matched"
        except Exception:
            return None, "missing"

    try:
        candidates = list(target_element.GetParameters(snapshot.get("name") or value))
    except Exception:
        candidate = target_element.LookupParameter(snapshot.get("name") or value)
        candidates = [candidate] if candidate else []
    compatible = []
    for candidate in candidates:
        if candidate is None:
            continue
        if parameter_storage_name(candidate) != snapshot.get("storage"):
            continue
        source_data_type = snapshot.get("data_type") or ""
        target_data_type = parameter_data_type(candidate)
        if source_data_type and target_data_type and source_data_type != target_data_type:
            continue
        compatible.append(candidate)
    if len(compatible) == 1:
        return compatible[0], "matched"
    if len(compatible) > 1:
        return None, "ambiguous"
    return None, "missing"


def set_parameter_value(parameter, snapshot):
    if not snapshot.get("has_value"):
        return False, "no_source_value"
    if parameter.IsReadOnly:
        return False, "read_only"
    if snapshot.get("storage") == "ElementId":
        return False, "element_reference"

    value = snapshot.get("value")
    if parameter.StorageType == DB.StorageType.String:
        parameter.Set(value if value is not None else "")
    elif parameter.StorageType == DB.StorageType.Integer:
        parameter.Set(int(value))
    elif parameter.StorageType == DB.StorageType.Double:
        parameter.Set(float(value))
    else:
        return False, "unsupported_storage"
    return True, "restored"


def restore_worksets_and_parameters(target_document, state, mapping, workset_mapping, log):
    log.set_stage("METADATA_RESTORE")
    workset_stats = {"assigned": 0, "skipped": 0, "failed": 0}
    parameter_stats = {
        "restored": 0,
        "missing": 0,
        "ambiguous": 0,
        "read_only": 0,
        "element_reference": 0,
        "no_source_value": 0,
        "unsupported_storage": 0,
        "failed": 0
    }
    records = dict((record.get("unique_id"), record) for record in state.get("elements", []))
    transaction = DB.Transaction(target_document, "Restore Worksets and Parameters")
    transaction.Start()
    configure_transaction(transaction)
    try:
        for unique_id, target_id in mapping.items():
            record = records.get(unique_id)
            target_element = target_document.GetElement(target_id)
            if record is None or target_element is None:
                continue

            workset_name = record.get("workset")
            if target_document.IsWorkshared and workset_name:
                target_workset_id = workset_mapping.get(workset_name.lower())
                if target_workset_id is None:
                    workset_stats["failed"] += 1
                    log.warning(
                        "No target workset mapping for source element {} ('{}')".format(
                            record.get("element_id"), workset_name
                        )
                    )
                else:
                    try:
                        workset_parameter = target_element.get_Parameter(
                            DB.BuiltInParameter.ELEM_PARTITION_PARAM
                        )
                        if workset_parameter and not workset_parameter.IsReadOnly:
                            workset_parameter.Set(target_workset_id.IntegerValue)
                            workset_stats["assigned"] += 1
                        else:
                            workset_stats["skipped"] += 1
                    except Exception as exc:
                        workset_stats["failed"] += 1
                        log.error(
                            "Workset assignment failed for source {} -> target {}: {}".format(
                                record.get("element_id"), id_value(target_id), exc
                            )
                        )

            for snapshot in record.get("parameters", []):
                identifier = snapshot.get("identifier", {})
                if (identifier.get("kind") == "builtin" and
                        identifier.get("value") == enum_value(DB.BuiltInParameter.ELEM_PARTITION_PARAM)):
                    continue
                target_parameter, lookup_status = find_target_parameter(target_element, snapshot)
                if target_parameter is None:
                    parameter_stats[lookup_status] = parameter_stats.get(lookup_status, 0) + 1
                    log.debug(
                        "Parameter '{}' {} on target {}".format(
                            snapshot.get("name"), lookup_status, id_value(target_id)
                        )
                    )
                    continue
                try:
                    changed, status = set_parameter_value(target_parameter, snapshot)
                    parameter_stats[status] = parameter_stats.get(status, 0) + 1
                    if not changed:
                        log.debug(
                            "Parameter '{}' skipped ({}) on target {}".format(
                                snapshot.get("name"), status, id_value(target_id)
                            )
                        )
                except Exception as exc:
                    parameter_stats["failed"] += 1
                    log.warning(
                        "Parameter '{}' failed on source {} -> target {}: {}".format(
                            snapshot.get("name"), record.get("element_id"),
                            id_value(target_id), exc
                        )
                    )
        commit_transaction(transaction, "Restore Worksets and Parameters")
    except Exception:
        rollback_transaction(transaction, log, "Restore Worksets and Parameters")
        raise

    log.info("Workset assignment totals: {}".format(workset_stats))
    log.info("Parameter restoration totals: {}".format(parameter_stats))
    return workset_stats, parameter_stats


# ----------------------------------------------------------------------
# Two-stage workflow
# ----------------------------------------------------------------------

def capture_source(log):
    if doc.IsFamilyDocument:
        forms.alert("Run this tool from a Revit project, not a family.", title=TOOL_TITLE)
        return

    elements = collect_source_elements(log)
    if not elements:
        log.info("No valid source elements selected. Capture ended.")
        return

    missing_hosts = find_unselected_hosts(elements)
    if missing_hosts:
        log.warning("Hosted elements with unselected hosts: {}".format(missing_hosts))
        continue_without_hosts = forms.alert(
            "{} hosted element(s) have hosts that are not selected.\n\n"
            "They may fail to copy. Continue with the current selection?".format(len(missing_hosts)),
            title=TOOL_TITLE,
            yes=True,
            no=True,
            warn_icon=True
        )
        if not continue_without_hosts:
            log.info("Capture cancelled because required hosts were not selected.")
            return

    log.set_stage("SOURCE_POINT")
    try:
        source_point = uidoc.Selection.PickPoint("Pick the SOURCE reference point")
    except Exception as exc:
        log.info("Source point pick cancelled: {}".format(exc))
        return

    log.set_stage("SOURCE_SNAPSHOT")
    records = []
    for element in elements:
        log.debug(
            "Snapshot source ID {} | {} | {}".format(
                id_value(element.Id), category_data(element)["name"], element_name(element)
            )
        )
        records.append(capture_element(doc, element, log))

    state = {
        "version": 1,
        "operation_id": log.operation_id,
        "captured_at": datetime.now().isoformat(),
        "source_document": document_key(doc),
        "source_point": xyz_to_data(source_point),
        "elements": records
    }
    save_state(state)
    log.info(
        "Source capture saved: {} elements at ({:.6f}, {:.6f}, {:.6f})".format(
            len(records), source_point.X, source_point.Y, source_point.Z
        )
    )
    forms.alert(
        "Captured {} source element(s).\n\n"
        "Switch to the target project, then click this button again and pick the target point.\n\n"
        "Operation ID: {}".format(len(records), log.operation_id),
        title="{} - Step 1 Complete".format(TOOL_TITLE)
    )


def handle_same_source_state(state, log):
    global LAST_OPERATION_ID
    choice = forms.CommandSwitchWindow.show(
        ["Replace Capture", "Clear Pending Copy", "Keep Existing Capture"],
        message="A pending copy was captured from this project."
    )
    if choice == "Replace Capture":
        clear_state(log, "replacing source capture")
        replacement_log = DiagnosticLog(new_operation_id())
        LAST_OPERATION_ID = replacement_log.operation_id
        replacement_log.info("Starting replacement source capture.")
        capture_source(replacement_log)
    elif choice == "Clear Pending Copy":
        clear_state(log, "cleared by user")
        forms.alert("Pending copy cleared.", title=TOOL_TITLE)
    else:
        log.info("Existing source capture retained.")


def perform_target_paste(state, source_document, source_elements, log):
    global ACTIVE_LOG
    ACTIVE_LOG = log
    log.set_stage("TARGET_PREFLIGHT")
    log.info("Source project: {}".format(source_document.Title))
    log.info("Target project: {}".format(doc.Title))

    if not doc.IsWorkshared:
        continue_without_worksets = forms.alert(
            "The target project is not workshared.\n\n"
            "Elements can be copied, but source worksets cannot be preserved. Continue?",
            title=TOOL_TITLE,
            yes=True,
            no=True,
            warn_icon=True
        )
        if not continue_without_worksets:
            clear_state(log, "non-workshared target declined")
            log.info("Paste cancelled by user at non-workshared warning.")
            return

    conflicts = duplicate_type_conflicts(source_document, source_elements, doc, log)
    if conflicts:
        preview = "\n".join(["- " + item for item in conflicts[:12]])
        if len(conflicts) > 12:
            preview += "\n- ... and {} more".format(len(conflicts) - 12)
        reuse = forms.alert(
            "{} source family/type definition(s) already exist in the target:\n\n{}\n\n"
            "Reuse the existing target definitions?".format(len(conflicts), preview),
            title=TOOL_TITLE,
            yes=True,
            no=True,
            warn_icon=True
        )
        if not reuse:
            clear_state(log, "duplicate type copy cancelled")
            log.info("Paste cancelled at duplicate type confirmation.")
            return
        log.info("User chose to reuse target type definitions.")

    log.set_stage("TARGET_POINT")
    try:
        target_point = uidoc.Selection.PickPoint("Pick the TARGET reference point")
    except Exception as exc:
        clear_state(log, "target point pick cancelled")
        log.info("Target point pick cancelled: {}".format(exc))
        return

    source_point = data_to_xyz(state["source_point"])
    translation = target_point.Subtract(source_point)
    transform = DB.Transform.CreateTranslation(translation)
    log.info(
        "Translation vector: X={:.3f} mm, Y={:.3f} mm, Z={:.3f} mm".format(
            translation.X * 304.8, translation.Y * 304.8, translation.Z * 304.8
        )
    )

    transaction_group = DB.TransactionGroup(doc, "Copy Elements Between Projects")
    transaction_group.Start()
    try:
        workset_mapping, workset_creation_stats = create_target_worksets(
            doc, state.get("elements", []), log
        )
        copied_ids, batch_ok, failures = copy_as_batch(
            source_document, source_elements, doc, transform, log
        )
        per_source_ids = {}
        if not batch_ok:
            copied_ids, per_source_ids, failures = copy_individually(
                source_document, source_elements, doc, transform, log
            )

        if not copied_ids:
            raise Exception("No elements could be copied into the target project.")

        mapping, match_stats = match_copied_elements(
            state, doc, copied_ids, per_source_ids, translation, log
        )
        workset_stats, parameter_stats = restore_worksets_and_parameters(
            doc, state, mapping, workset_mapping, log
        )
        transaction_group.Assimilate()
        clear_state(log, "paste completed")

        log.set_stage("SUMMARY")
        log.info("Copy mode: {}".format("batch" if batch_ok else "individual retry"))
        log.info("Returned copied IDs: {}".format([id_value(x) for x in copied_ids]))
        log.info("Copy failures: {}".format(failures))
        log.info("Workset creation totals: {}".format(workset_creation_stats))
        log.info("Match totals: {}".format(match_stats))
        log.info("Workset restore totals: {}".format(workset_stats))
        log.info("Parameter restore totals: {}".format(parameter_stats))

        forms.alert(
            "Copy complete.\n\n"
            "Copied IDs returned by Revit: {}\n"
            "Source elements matched: {}\n"
            "Source elements unmatched/ambiguous: {}\n"
            "Element copy failures: {}\n"
            "Worksets created: {}\n"
            "Parameters restored: {}\n\n"
            "Operation ID: {}".format(
                len(copied_ids),
                match_stats["matched"],
                match_stats["unmatched"] + match_stats["ambiguous"],
                len(failures),
                workset_creation_stats["created"],
                parameter_stats["restored"],
                log.operation_id
            ),
            title=TOOL_TITLE
        )
    except Exception:
        try:
            transaction_group.RollBack()
            log.warning("Fatal paste error: transaction group rolled back.")
        except Exception as rollback_exc:
            log.error("Transaction group rollback failed: {}".format(rollback_exc))
        clear_state(log, "fatal paste error")
        raise
    finally:
        ACTIVE_LOG = None


def run():
    global LAST_OPERATION_ID
    state = load_state()
    operation_id = state.get("operation_id") if state else new_operation_id()
    LAST_OPERATION_ID = operation_id
    log = DiagnosticLog(operation_id)
    log.info("{} started for Revit {}".format(TOOL_TITLE, app.VersionNumber))
    log.debug("Active document: '{}' | path='{}'".format(doc.Title, doc.PathName or "<unsaved>"))

    if doc.IsFamilyDocument:
        forms.alert("Run this tool from a Revit project, not a family.", title=TOOL_TITLE)
        return

    if not state:
        capture_source(log)
        return

    if same_document_key(doc, state.get("source_document", {})):
        handle_same_source_state(state, log)
        return

    source_document = find_open_document(state.get("source_document", {}))
    if source_document is None:
        clear_state(log, "source project is no longer open")
        forms.alert(
            "The captured source project is no longer open.\n\n"
            "The pending copy was cleared; start again from the source project.\n\n"
            "Operation ID: {}".format(log.operation_id),
            title=TOOL_TITLE,
            warn_icon=True
        )
        return

    source_elements, source_by_unique_id = resolve_source_elements(source_document, state, log)
    if not source_elements:
        clear_state(log, "no captured source elements remain")
        forms.alert(
            "None of the captured source elements still exist. The pending copy was cleared.",
            title=TOOL_TITLE,
            warn_icon=True
        )
        return

    if len(source_elements) != len(state.get("elements", [])):
        continue_partial = forms.alert(
            "Some captured source elements no longer exist.\n\n"
            "Continue with the remaining {} element(s)?".format(len(source_elements)),
            title=TOOL_TITLE,
            yes=True,
            no=True,
            warn_icon=True
        )
        if not continue_partial:
            clear_state(log, "partial source declined")
            return

    perform_target_paste(state, source_document, source_elements, log)


try:
    run()
except Exception:
    fallback_id = LAST_OPERATION_ID or new_operation_id()
    fallback_log = DiagnosticLog(fallback_id)
    fallback_log.set_stage("UNHANDLED_ERROR")
    clear_state(fallback_log, "unhandled error")
    show_error(fallback_log, "The copy operation could not be completed.")
