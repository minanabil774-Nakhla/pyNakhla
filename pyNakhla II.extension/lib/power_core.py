# -*- coding: utf-8 -*-
"""Power to Panel - settings, reading the model and writing the circuits. No UI.
Shared: SLD Manager (sld_core.py) uses the readers and the Writer too.

pyRevit / IronPython 2.7, Revit 2023+.
"""

import io
import json
import os
import traceback

from Autodesk.Revit.DB import (
    BuiltInCategory, BuiltInParameter, CheckoutStatus, Domain, Element, ElementId, ElementSet,
    FailureProcessingResult, FailureSeverity, FilteredElementCollector, IFailuresPreprocessor,
    Level, ModelPathUtils, PartType, Transaction, TransactionGroup, TransactionStatus, UnitTypeId,
    UnitUtils, WorksharingUtils,
)
from Autodesk.Revit.DB.Electrical import ElectricalPhase, ElectricalSystem, ElectricalSystemType
from System.Collections.Generic import List

import power_plan as plan

TITLE = "Power to Panel"
SETTINGS = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"),
                        "pyNakhla", "power_to_panel.json")
POWER_TYPES = (ElectricalSystemType.PowerCircuit, ElectricalSystemType.PowerBalanced,
               ElectricalSystemType.PowerUnBalanced)


# --------------------------------------------------------------------------
# Settings: %APPDATA%/pyNakhla/power_to_panel.json
# --------------------------------------------------------------------------

def load_settings(path=SETTINGS):
    """(settings, problem). A missing file is normal; an unreadable one is reported."""
    settings = {"mode": plan.MODE_ELEMENT, "geometry": "", "hidden": {}}
    if not os.path.isfile(path):
        return settings, None
    try:
        with io.open(path, "r", encoding="utf-8") as stream:
            data = json.loads(stream.read())
        if not isinstance(data, dict):
            raise ValueError("not a settings file")
    except Exception as error:
        return settings, u"Settings could not be read, so no panels are hidden ({})".format(error)
    if data.get("mode") in plan.MODES:
        settings["mode"] = data["mode"]
    settings["geometry"] = u"{}".format(data.get("geometry") or "")
    hidden = data.get("hidden")
    if isinstance(hidden, dict):
        settings["hidden"] = dict((key, [uid for uid in value]) for key, value in hidden.items()
                                  if isinstance(value, list))
    return settings, None


def save_settings(settings, path=SETTINGS):
    """None when saved, else the reason. An unreadable old file is kept as .bak."""
    try:
        folder = os.path.dirname(path)
        if not os.path.isdir(folder):
            os.makedirs(folder)
        text = json.dumps(settings, indent=1, sort_keys=True)
        temp = path + ".tmp"
        with io.open(temp, "w", encoding="utf-8") as stream:
            stream.write(u"{}".format(text))
        if os.path.isfile(path):
            backup = path + ".bak"
            if load_settings(path)[1]:
                if os.path.isfile(backup):
                    os.remove(backup)
                os.rename(path, backup)
            else:
                os.remove(path)
        os.rename(temp, path)
        return None
    except Exception as error:
        traceback.print_exc()
        return u"Settings could not be saved: {}".format(error)


def model_key(doc):
    """One hidden list per model: the central path when workshared, else file path, else title."""
    path = u""
    try:
        if doc.IsWorkshared:
            central = doc.GetWorksharingCentralModelPath()
            if central is not None:
                path = ModelPathUtils.ConvertModelPathToUserVisiblePath(central)
    except Exception:
        path = u""              # detached models have no central path
    return u"{}".format(path or doc.PathName or doc.Title).lower()


def get_hidden(settings, doc):
    return set(settings["hidden"].get(model_key(doc), []))


def set_hidden(settings, doc, uids):
    key = model_key(doc)
    if uids:
        settings["hidden"][key] = sorted(uids)
    else:
        settings["hidden"].pop(key, None)


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------

def id_value(value):
    if hasattr(value, "Id"):
        value = value.Id
    if hasattr(value, "Value"):
        return int(value.Value)
    return int(value.IntegerValue)


INVALID = id_value(ElementId.InvalidElementId)
CAT_EQUIPMENT = int(BuiltInCategory.OST_ElectricalEquipment)


def _param(element, bip):
    try:
        return element.get_Parameter(bip)
    except Exception:
        return None


def _volts(internal):
    return UnitUtils.ConvertFromInternalUnits(internal, UnitTypeId.Volts)


def name_of(element):
    """Name of any element. IronPython 2.7 cannot read .Name on types directly."""
    try:
        return element.Name or u""
    except AttributeError:
        return Element.Name.__get__(element) or u""


def board_name(element):
    param = _param(element, BuiltInParameter.RBS_ELEC_PANEL_NAME)
    return (param.AsString() if param else None) or name_of(element)


def element_label(element):
    family = u""
    try:
        family = name_of(element.Symbol.Family)
    except Exception:
        pass                    # not a loadable family
    name = name_of(element)
    if family and family != name:
        name = u"{}: {}".format(family, name)
    return u"{}  [{}]".format(name, id_value(element))


def element_point(element):
    try:
        point = element.Location.Point
        return (point.X, point.Y, point.Z)
    except Exception:
        pass                    # no point location: use the middle of the box
    box = element.get_BoundingBox(None)
    if box is None:
        return None
    return ((box.Min.X + box.Max.X) / 2.0, (box.Min.Y + box.Max.Y) / 2.0,
            (box.Min.Z + box.Max.Z) / 2.0)


LEVEL_PARAMS = (BuiltInParameter.INSTANCE_SCHEDULE_ONLY_LEVEL_PARAM,
                BuiltInParameter.FAMILY_LEVEL_PARAM,
                BuiltInParameter.INSTANCE_REFERENCE_LEVEL_PARAM,
                BuiltInParameter.SCHEDULE_LEVEL_PARAM)


class Levels(object):
    def __init__(self, doc):
        self.items = sorted(((level.ProjectElevation, id_value(level), name_of(level))
                             for level in FilteredElementCollector(doc).OfClass(Level)),
                            key=lambda item: item[0])
        self.names = dict((key, name) for _, key, name in self.items)

    def of(self, element, point):
        """(level id, name): own level, then level parameters, then the nearest level below."""
        candidates = []
        try:
            candidates.append(element.LevelId)
        except Exception:
            pass                # some elements have no LevelId
        for bip in LEVEL_PARAMS:
            param = _param(element, bip)
            if param is not None and param.HasValue:
                candidates.append(param.AsElementId())
        for candidate in candidates:
            if candidate is not None and id_value(candidate) in self.names:
                key = id_value(candidate)
                return key, self.names[key]
        if point is not None:
            below = [item for item in self.items if item[0] <= point[2] + 0.01]
            if below:
                return below[-1][1], below[-1][2]
        return None, u""


# --------------------------------------------------------------------------
# Reading
# --------------------------------------------------------------------------

def power_connectors(element):
    """Power connectors, the primary one first."""
    model = getattr(element, "MEPModel", None)
    manager = getattr(model, "ConnectorManager", None) if model is not None else None
    if manager is None:
        return []
    found = []
    for connector in manager.Connectors:
        try:
            if connector.Domain != Domain.DomainElectrical:
                continue
            if connector.ElectricalSystemType not in POWER_TYPES:
                continue
            info = connector.GetMEPConnectorInfo()
        except Exception:
            continue            # conduit / cable tray connectors have no system type
        found.append((0 if info is not None and info.IsPrimary else 1, connector.Id, info))
    found.sort(key=lambda item: item[:2])
    return [info for _, _, info in found]


def _connector_value(info, bip):
    try:
        value = info.GetConnectorParameterValue(ElementId(bip))
        return value.Value
    except Exception:
        return None             # the connector does not carry this value


def power_circuits(element):
    """Circuits that feed the element (not the ones a board feeds)."""
    try:
        systems = element.MEPModel.GetElectricalSystems()
    except Exception:
        return []
    own = id_value(element)
    result = []
    for system in systems or ():
        if system.SystemType != ElectricalSystemType.PowerCircuit:
            continue
        base = system.BaseEquipment
        if base is None or id_value(base) != own:
            result.append(system)
    return result


def assigned_circuits(board):
    try:
        systems = board.MEPModel.GetAssignedElectricalSystems()
    except Exception:
        return []
    return [s for s in systems or () if s.SystemType == ElectricalSystemType.PowerCircuit]


def circuit_elements(system):
    return [element for element in (system.Elements or ())]


def _voltage_range(voltage_type):
    if voltage_type is None:
        return None
    limits = []
    for bip, name in ((BuiltInParameter.RBS_VOLTAGETYPE_MINVOLTAGE_PARAM, "MinValue"),
                      (BuiltInParameter.RBS_VOLTAGETYPE_MAXVOLTAGE_PARAM, "MaxValue")):
        param = _param(voltage_type, bip)
        if param is not None and param.HasValue:
            limits.append(_volts(param.AsDouble()))
        else:
            limits.append(getattr(voltage_type, name))      # documented as volts
    return tuple(limits)


def _system_info(system):
    try:
        three = system.ElectricalPhase == ElectricalPhase.ThreePhase
    except Exception:
        three = None
    return {"three_phase": three, "lg": _voltage_range(system.VoltageLineToGround),
            "ll": _voltage_range(system.VoltageLineToLine)}


def _free_ways(board, equipment, circuits):
    """(free ways or None, one way per circuit?)"""
    try:
        if equipment.IsSwitchboard:
            total = equipment.MaxNumberOfCircuits
            return (total - len(circuits) if total > 0 else None), True
    except Exception:
        pass                    # not available for this equipment
    param = _param(board, BuiltInParameter.RBS_ELEC_MAX_POLE_BREAKERS)
    total = param.AsInteger() if param is not None and param.HasValue else 0
    if total <= 0:
        return None, False
    used = 0
    for circuit in circuits:
        try:
            used += max(1, circuit.PolesNumber)
        except Exception:
            used += 1
    return total - used, False


def is_transformer(board):
    param = _param(board.Symbol.Family, BuiltInParameter.FAMILY_CONTENT_PART_TYPE)
    return param is not None and param.AsInteger() == int(PartType.Transformer)


def output_system(board):
    """Distribution system the board feeds others with. For a transformer that is the
    secondary one: Revit refuses its circuits while it is not set."""
    if is_transformer(board):
        param = _param(board, BuiltInParameter.RBS_FAMILY_CONTENT_SECONDARY_DISTRIBSYS)
        return board.Document.GetElement(param.AsElementId()) if param is not None else None
    try:
        return board.MEPModel.DistributionSystem
    except Exception:
        return None                 # not an ElectricalEquipment model

class Model(object):
    """Panels of the document and what feeds what."""
    def __init__(self, doc):
        self.doc = doc
        self.levels = Levels(doc)
        self.panels = []
        self.no_system = 0          # boards without a distribution system
        self.feeds = {}             # board id -> [board ids it feeds]
        boards = (FilteredElementCollector(doc)
                  .OfCategory(BuiltInCategory.OST_ElectricalEquipment)
                  .WhereElementIsNotElementType())
        for board in boards:
            equipment = getattr(board, "MEPModel", None)
            if equipment is None:
                continue
            system = output_system(board)
            circuits = assigned_circuits(board)
            key = id_value(board)
            self.feeds[key] = [id_value(e) for c in circuits for e in circuit_elements(c)
                               if e.Category is not None and id_value(e.Category) == CAT_EQUIPMENT]
            if system is None:
                self.no_system += 1
                continue
            point = element_point(board)
            level_id, level = self.levels.of(board, point)
            free, per_circuit = _free_ways(board, equipment, circuits)
            self.panels.append(plan.Panel(key, board.UniqueId, board_name(board), level_id, level,
                                          point, _system_info(system), name_of(system), free, per_circuit))
        self.panels.sort(key=lambda p: (p.name.lower(), p.key))
        self.by_id = dict((panel.key, panel) for panel in self.panels)

    def row(self, element):
        """A plan.Row, or a text saying why the element cannot be used."""
        if element is None or not element.IsValidObject or element.Category is None:
            return u"not a model element"
        infos = power_connectors(element)
        if not infos:
            return u"no power connector"
        key = id_value(element)
        point = element_point(element)
        level_id, level = self.levels.of(element, point)
        volts = _connector_value(infos[0], BuiltInParameter.RBS_ELEC_VOLTAGE)
        volts = _volts(volts) if volts else None
        poles = _connector_value(infos[0], BuiltInParameter.RBS_ELEC_NUMBER_OF_POLES)
        warnings = []
        if len(infos) > 1:
            warnings.append(u"{} power connectors: only the primary one is used".format(len(infos)))

        circuits = power_circuits(element)
        circuit = circuits[0] if circuits else None
        circuit_id, circuit_name, size, panel_id, panel_name = None, u"", 0, None, u""
        if circuit is not None:
            circuit_id = id_value(circuit)
            circuit_name = circuit.CircuitNumber or u""
            size = len(circuit_elements(circuit))
            if circuit.BaseEquipment is not None:
                panel_id = id_value(circuit.BaseEquipment)
                panel_name = board_name(circuit.BaseEquipment)
            if len(circuits) > 1:
                warnings.append(u"On {} circuits: only {} is handled".format(
                    len(circuits), circuit_name or circuit_id))

        is_board = id_value(element.Category) == CAT_EQUIPMENT
        excluded = plan.downstream(key, self.feeds) if is_board else ()
        return plan.Row(key, element_label(element), element.Category.Name, level_id, level, point,
                        volts, int(poles) if poles else None, is_board, circuit_id, circuit_name,
                        size, panel_id, panel_name, excluded, warnings)


def read_rows(doc, model, ids, hidden):
    """(rows, skipped): skipped is a list of (element id, reason)."""
    rows, skipped = [], []
    for element_id in ids:
        key = id_value(element_id)
        try:
            row = model.row(doc.GetElement(element_id))
        except Exception as error:
            traceback.print_exc()
            row = u"could not be read: {}".format(error)
        if isinstance(row, plan.Row):
            rows.append(row)
        else:
            skipped.append((key, row))
    plan.count_selected(rows)
    for row in rows:
        plan.prepare(row, model.panels, hidden)
        plan.start(row)
    return rows, skipped


# --------------------------------------------------------------------------
# Writing
# --------------------------------------------------------------------------

class Failures(IFailuresPreprocessor):
    """Collects Revit's messages instead of showing dialogs. Errors roll the step back."""
    def __init__(self):
        self.warnings = []
        self.errors = []

    def PreprocessFailures(self, accessor):
        for failure in list(accessor.GetFailureMessages()):
            text = failure.GetDescriptionText()
            if failure.GetSeverity() == FailureSeverity.Warning:
                self.warnings.append(text)
                accessor.DeleteWarning(failure)
            else:
                self.errors.append(text)
        if self.errors:
            return FailureProcessingResult.ProceedWithRollBack
        return FailureProcessingResult.Continue


class Result(object):
    def __init__(self, op, ok, message=u"", warnings=()):
        self.op = op
        self.ok = ok
        self.message = message
        self.warnings = list(warnings)


class StepError(Exception):
    """A reason to skip one step, worded for the user."""


class Writer(object):
    def __init__(self, doc, operations, title=TITLE):
        self.doc = doc
        self.operations = operations
        self.title = title              # Undo text

    def _find(self, key):
        try:
            from System import Int64
            element_id = ElementId(Int64(key))
        except Exception:
            element_id = ElementId(int(key))        # Revit 2023: 32-bit ids only
        element = self.doc.GetElement(element_id)
        if element is None:
            raise StepError(u"element {} no longer exists".format(key))
        return element

    def _check_free(self, elements):
        """Worksharing: stop before Revit does when someone else owns an element."""
        if not self.doc.IsWorkshared:
            return
        for element in elements:
            status = WorksharingUtils.GetCheckoutStatus(self.doc, element.Id)
            if status == CheckoutStatus.OwnedByOtherUser:
                owner = WorksharingUtils.GetWorksharingTooltipInfo(self.doc, element.Id).Owner
                raise StepError(u"{} is owned by {}".format(element_label(element), owner))

    def _leave(self, elements):
        """Take the elements off their circuits; a circuit left empty is deleted."""
        by_circuit = {}
        for element in elements:
            for circuit in power_circuits(element)[:1]:
                by_circuit.setdefault(id_value(circuit), (circuit, []))[1].append(element)
        for circuit, leaving in by_circuit.values():
            self._check_free([circuit])
            going = set(id_value(e) for e in leaving)
            if all(id_value(e) in going for e in circuit_elements(circuit)):
                self.doc.Delete(circuit.Id)
            else:
                members = ElementSet()
                for element in leaving:
                    members.Insert(element)
                circuit.RemoveFromCircuit(members)
        if by_circuit:
            self.doc.Regenerate()

    def _select_panel(self, circuit, panel):
        circuit.SelectPanel(panel)
        self.doc.Regenerate()
        base = circuit.BaseEquipment
        if base is None or id_value(base) != id_value(panel):
            raise StepError(u"Revit did not assign the circuit to {}".format(board_name(panel)))

    def _do(self, op):
        elements = [self._find(row.key) for row in op.rows]
        self._check_free(elements)
        if op.kind == plan.OP_REMOVE:
            self._leave(elements)
            return u"removed from circuit"
        if op.kind == plan.OP_DISCONNECT:
            circuit = self._find(op.circuit_id)
            self._check_free([circuit])
            circuit.DisconnectPanel()
            return u"circuit disconnected from panel"
        panel = self._find(op.panel_id)
        self._check_free([panel])
        if op.kind == plan.OP_MOVE:
            circuit = self._find(op.circuit_id)
            self._check_free([circuit])
            self._select_panel(circuit, panel)
            return u"circuit moved to {}, circuit {}".format(board_name(panel), circuit.CircuitNumber)
        self._leave(elements)
        ids = List[ElementId]()
        for element in elements:
            ids.Add(element.Id)
        circuit = ElectricalSystem.Create(self.doc, ids, ElectricalSystemType.PowerCircuit)
        if circuit is None:
            raise StepError(u"Revit did not create the circuit")
        self.doc.Regenerate()
        joined = set(id_value(e) for e in circuit_elements(circuit))
        if any(id_value(e) not in joined for e in elements):
            raise StepError(u"Revit did not accept every element on one circuit")
        self._select_panel(circuit, panel)
        return u"new circuit {} on {}".format(circuit.CircuitNumber, board_name(panel))

    def _step(self, op):
        """One operation, one transaction: a failure leaves the old circuit as it was."""
        failures = Failures()
        transaction = Transaction(self.doc, u"{} - {}".format(self.title, op.kind))
        try:
            transaction.Start()
            options = transaction.GetFailureHandlingOptions()
            options.SetFailuresPreprocessor(failures)
            options.SetClearAfterRollback(True)
            transaction.SetFailureHandlingOptions(options)
            message = self._do(op)
            if transaction.Commit() != TransactionStatus.Committed:
                reason = u"; ".join(failures.errors) or u"Revit rolled the change back"
                return Result(op, False, reason, failures.warnings)
            return Result(op, True, message, failures.warnings)
        except Exception as error:
            if transaction.HasStarted() and not transaction.HasEnded():
                transaction.RollBack()
            if not isinstance(error, StepError):
                traceback.print_exc()
            text = u"{}".format(getattr(error, "Message", None) or error).strip()
            return Result(op, False, text or u"unknown error", failures.warnings)
        finally:
            transaction.Dispose()

    def run(self):
        """All operations as one Undo item. Raises after a full rollback if anything unexpected fails."""
        group = TransactionGroup(self.doc, self.title)
        group.Start()
        try:
            results = [self._step(op) for op in self.operations]
            if any(result.ok for result in results):
                group.Assimilate()
            else:
                group.RollBack()
            return results
        except Exception:
            if group.HasStarted() and not group.HasEnded():
                group.RollBack()
            raise
        finally:
            group.Dispose()
