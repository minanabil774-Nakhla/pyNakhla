# -*- coding: utf-8 -*-
"""SLD Manager - settings, reading the panels of the model and changing their feeds. No UI.

Circuit reading and the safe one-transaction-per-step writer come from lib/power_core.py.
pyRevit / IronPython 2.7, Revit 2023+.
"""

import io
import json
import os
import traceback

from Autodesk.Revit.DB import (
    BuiltInCategory, BuiltInParameter, Domain, ElementId, ElementSet, FilteredElementCollector,
    RevitLinkInstance, StorageType, UnitTypeId, UnitUtils,
)
from Autodesk.Revit.DB.Electrical import ElectricalSystem, ElectricalSystemType

import power_core as core
import power_plan
import sld_plan as sp

TITLE = "SLD Manager"
SETTINGS = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"),
                        "pyNakhla", "sld_manager.json")
# Panels the user removed from the SLD, per model. Kept beside the tool, as the user asked.
REMOVED = os.path.join(os.path.dirname(os.path.abspath(__file__)), "removed_panels.json")
DEFAULTS = {"geometry": u"", "links": True, "symbols": {}, "text_type": u"", "scale": 1,
            "style": sp.TREE, "colors": False,
            "pdf_content": u"window", "pdf_paper": u"ISO_A3", "pdf_orientation": u"Auto",
            "pdf_title_block": u"", "pdf_folder": u"", "pdf_open": True, "pdf_per_source": False}


# --------------------------------------------------------------------------
# Settings: %APPDATA%/pyNakhla/sld_manager.json
# --------------------------------------------------------------------------

def load_settings(path=SETTINGS):
    """(settings, problem). A missing file is normal; an unreadable one is reported."""
    settings = dict(DEFAULTS, symbols={})
    if not os.path.isfile(path):
        return settings, None
    try:
        with io.open(path, "r", encoding="utf-8") as stream:
            data = json.loads(stream.read())
        for name, default in DEFAULTS.items():
            value = data.get(name, default)
            if isinstance(default, type(u"")):
                settings[name] = u"{}".format(value or u"")
            elif isinstance(value, type(default)):
                settings[name] = value
        if settings["style"] not in dict(sp.STYLES):
            settings["style"] = sp.TREE
        settings["scale"] = min(24000, max(1, settings["scale"]))
        return settings, None
    except Exception as error:
        return dict(DEFAULTS, symbols={}), u"Settings could not be read, defaults are used ({})".format(error)


def save_settings(settings, path=SETTINGS):
    """None when saved, else the reason."""
    try:
        _write_json(path, settings)
        return None
    except Exception as error:
        traceback.print_exc()
        return u"Settings could not be saved: {}".format(error)


def _write_json(path, data):
    folder = os.path.dirname(path)
    if not os.path.isdir(folder):
        os.makedirs(folder)
    temp = path + ".tmp"
    with io.open(temp, "w", encoding="utf-8") as stream:
        stream.write(u"{}".format(json.dumps(data, indent=1, sort_keys=True)))
    if os.path.isfile(path):
        os.remove(path)
    os.rename(temp, path)


# --------------------------------------------------------------------------
# Panels removed from the SLD: {model: [Node.mark]}
# --------------------------------------------------------------------------

def _read_removed(path):
    if not os.path.isfile(path):
        return {}
    with io.open(path, "r", encoding="utf-8") as stream:
        data = json.loads(stream.read())
    if not isinstance(data, dict) or not all(isinstance(marks, list) for marks in data.values()):
        raise ValueError("unexpected content")
    return data


def load_removed(model, path=REMOVED):
    """(marks, problem) for one model, see power_core.model_key."""
    try:
        return set(_read_removed(path).get(model, [])), None
    except Exception as error:
        traceback.print_exc()
        return set(), u"The list of removed panels could not be read, all panels are shown ({})".format(error)


def save_removed(model, marks, path=REMOVED):
    """None when saved, else the reason. The lists of other models are kept."""
    try:
        try:
            data = _read_removed(path)
        except ValueError:                  # damaged: put it aside, do not overwrite it
            aside = path + ".bad"
            if os.path.isfile(aside):
                os.remove(aside)
            os.rename(path, aside)
            data = {}
        if marks:
            data[model] = sorted(marks)
        else:
            data.pop(model, None)
        _write_json(path, data)
        return None
    except Exception as error:
        traceback.print_exc()
        return u"The list of removed panels could not be saved: {}".format(error)


# --------------------------------------------------------------------------
# Reading
# --------------------------------------------------------------------------

def _shown(element, bip):
    """Value of a parameter as Revit shows it, or empty."""
    param = core._param(element, bip)
    if param is None or not param.HasValue:
        return u""
    return param.AsValueString() or param.AsString() or u""


def _named(element, name):
    param = element.LookupParameter(name)
    if param is None or not param.HasValue:
        return u""
    return (param.AsString() or param.AsValueString() or u"").strip()


def _rating(circuit):
    param = core._param(circuit, BuiltInParameter.RBS_ELEC_CIRCUIT_RATING_PARAM)
    if param is None or not param.HasValue:
        return u""
    return u"{:g} A".format(round(UnitUtils.ConvertFromInternalUnits(param.AsDouble(), UnitTypeId.Amperes), 1))


def _cable(circuit):
    """Cable_Qty x Cable_Size of the Load Schedule tool, else Revit's wire size."""
    size = _named(circuit, "Cable_Size")
    if not size:
        return _shown(circuit, BuiltInParameter.RBS_ELEC_CIRCUIT_WIRE_SIZE_PARAM)
    count = _named(circuit, "Cable_Qty")
    size = size if u"mm" in size.lower() else size + u" mm\u00B2"
    return u"{} x {}".format(count, size) if count not in (u"", u"0", u"1") else size


def _length(circuit):
    """Length_Override of the Load Schedule tool, else Revit's circuit length."""
    override = circuit.LookupParameter("Length_Override")
    for param in (override, core._param(circuit, BuiltInParameter.RBS_ELEC_CIRCUIT_LENGTH_PARAM)):
        if param is not None and param.StorageType == StorageType.Double and param.AsDouble() > 0:
            return u"{:.1f} m".format(UnitUtils.ConvertFromInternalUnits(param.AsDouble(), UnitTypeId.Meters))
    return u""


def power_ports(board):
    """[(connector, info)] of the power connectors, the primary one first."""
    manager = getattr(getattr(board, "MEPModel", None), "ConnectorManager", None)
    found = []
    for connector in (manager.Connectors if manager is not None else ()):
        try:
            if connector.Domain != Domain.DomainElectrical or \
                    connector.ElectricalSystemType not in core.POWER_TYPES:
                continue
            info = connector.GetMEPConnectorInfo()
        except Exception:
            continue                # conduit / cable tray connectors have no system type
        found.append((0 if info is not None and info.IsPrimary else 1, connector.Id, connector, info))
    found.sort(key=lambda item: item[:2])
    return [item[2:] for item in found]


def port_circuits(board):
    """[(connector, info, feeding circuit or None)]. A circuit whose connector Revit does not
    tell goes to the first connector left without one."""
    ports = power_ports(board)
    circuits = dict((core.id_value(c), c) for c in core.power_circuits(board))
    result, left = [], dict(circuits)
    for connector, info in ports:
        circuit = None
        try:
            system = connector.MEPSystem
            if system is not None:
                circuit = left.pop(core.id_value(system), None)
        except Exception:
            circuit = None          # Revit cannot tell: matched below
        result.append([connector, info, circuit])
    for key in sorted(left):
        for item in result:
            if item[2] is None:
                item[2] = left[key]
                break
        else:
            result.append([None, None, left[key]])
    return result


def _prefix(link):
    return u"H:" if link is None else u"L:{}:".format(core.id_value(link))


def _feed(slot, count, item, prefix):
    connector, info, circuit = item
    label = u""
    if count > 1:
        try:
            label = (connector.Description or u"").strip()
        except Exception:
            label = u""             # no connector or no description
        label = label or (u"Normal" if slot == 0 else u"Emergency" if slot == 1 else u"Feed {}".format(slot + 1))
    volts = poles = None
    if info is not None:
        volts = core._connector_value(info, BuiltInParameter.RBS_ELEC_VOLTAGE)
        volts = core._volts(volts) if volts else None
        poles = core._connector_value(info, BuiltInParameter.RBS_ELEC_NUMBER_OF_POLES)
        poles = int(poles) if poles else None
    feed = sp.Feed(slot, connector.Id if connector is not None else None, label, voltage=volts, poles=poles)
    if circuit is not None:
        base = circuit.BaseEquipment
        feed.parent = prefix + u"{}".format(core.id_value(base)) if base is not None else None
        feed.circuit_id = core.id_value(circuit)
        feed.size = len(core.circuit_elements(circuit))
        feed.number = (circuit.CircuitNumber or u"") if base is not None else u""
        feed.rating, feed.cable, feed.length = _rating(circuit), _cable(circuit), _length(circuit)
    return feed


def supplies(feeds, system):
    """Feeds of a transformer without its output side: the connector that matches its secondary
    system, or the lowest voltage when that system is not set."""
    volts = [feed.voltage for feed in feeds if feed.voltage]
    if not volts or max(volts) - min(volts) <= power_plan.VOLT_TOL:
        return feeds

    def is_output(feed):
        if system is None:
            return feed.voltage is not None and feed.voltage <= min(volts) + power_plan.VOLT_TOL
        return power_plan.compatible(feed.voltage, feed.poles, system) is True

    kept = [feed for feed in feeds if feed.circuit_id is not None or not is_output(feed)]
    if not kept or len(kept) == len(feeds):
        return feeds
    if len(kept) == 1:
        kept[0].label = u""             # one supply left: no need to name it
    return kept


def _finals(circuits):
    result = []
    for circuit in circuits:
        if any(e.Category is not None and core.id_value(e.Category) == core.CAT_EQUIPMENT
               for e in core.circuit_elements(circuit)):
            continue
        kind = u"{}".format(circuit.CircuitType)
        spare = kind in (u"Spare", u"Space")
        name = _shown(circuit, BuiltInParameter.RBS_ELEC_CIRCUIT_NAME) or (kind if spare else u"")
        result.append((circuit.StartSlot, sp.Final(
            circuit.CircuitNumber or u"", name, u"" if kind == u"Space" else _rating(circuit),
            u"" if spare else _shown(circuit, BuiltInParameter.RBS_ELEC_APPARENT_LOAD), spare)))
    result.sort(key=lambda item: item[0])
    return [final for _, final in result]



def _node(board, levels, prefix, link_name):
    equipment, transformer = board.MEPModel, core.is_transformer(board)
    system = core.output_system(board)
    circuits = core.assigned_circuits(board)
    point = core.element_point(board)
    level_id, level = levels.of(board, point)
    free, per_circuit = core._free_ways(board, equipment, circuits)
    system_info = core._system_info(system) if system is not None else None
    ports = port_circuits(board)
    feeds = [_feed(slot, len(ports), item, prefix) for slot, item in enumerate(ports)]
    if transformer:
        feeds = supplies(feeds, system_info)
    return sp.Node(
        prefix + u"{}".format(core.id_value(board)), core.board_name(board), core.id_value(board),
        board.UniqueId, level, point[2] if point else 0.0,
        system_info,
        core.name_of(system) if system is not None else u"",
        _shown(board, BuiltInParameter.RBS_ELEC_PANEL_TOTALLOAD_PARAM), free, per_circuit, link_name,
        feeds, _finals(circuits), u"no secondary distribution system" if transformer else sp.NO_SYSTEM)


def _read_document(doc, link, link_name, nodes, notes):
    levels = core.Levels(doc)
    failed = 0
    boards = (FilteredElementCollector(doc).OfCategory(BuiltInCategory.OST_ElectricalEquipment)
              .WhereElementIsNotElementType())
    for board in boards:
        if getattr(board, "MEPModel", None) is None:
            continue
        try:
            nodes.append(_node(board, levels, _prefix(link), link_name))
        except Exception:
            traceback.print_exc()
            failed += 1
    if failed:
        notes.append(u"{} board(s) could not be read{}".format(
            failed, u" in {}".format(link_name) if link_name else u""))


def read(doc, with_links=True):
    """Diagram of the host model and, read-only, of its loaded links."""
    nodes, notes = [], []
    _read_document(doc, None, None, nodes, notes)
    if with_links:
        seen, unloaded = set(), 0
        for link in FilteredElementCollector(doc).OfClass(RevitLinkInstance):
            linked = link.GetLinkDocument()
            if linked is None:
                unloaded += 1
                continue
            path = linked.PathName or linked.Title
            if path in seen:
                continue                # the same model placed twice
            seen.add(path)
            _read_document(linked, link, linked.Title, nodes, notes)
        if unloaded:
            notes.append(u"{} link(s) not loaded".format(unloaded))
    nodes.sort(key=lambda node: (node.link or u"", node.name.lower(), node.eid))
    return sp.Diagram(nodes, notes)


# --------------------------------------------------------------------------
# Writing
# --------------------------------------------------------------------------

# Never copied to a new circuit: identity, or set by the panel the circuit is on
NOT_COPIED = ("ALL_MODEL_MARK", "RBS_ELEC_CIRCUIT_PANEL_PARAM", "RBS_ELEC_CIRCUIT_NUMBER",
              "RBS_ELEC_CIRCUIT_START_SLOT")


def read_values(circuit):
    """[(definition, value)] of the writable parameters of a circuit."""
    skip = set()
    for name in NOT_COPIED:
        bip = getattr(BuiltInParameter, name, None)
        if bip is not None:
            skip.add(int(bip))
    values = []
    for param in circuit.Parameters:
        if param.IsReadOnly or not param.HasValue or core.id_value(param) in skip:
            continue
        kind = param.StorageType
        if kind == StorageType.String:
            value = param.AsString()
        elif kind == StorageType.Integer:
            value = param.AsInteger()
        elif kind == StorageType.Double:
            value = param.AsDouble()
        elif kind == StorageType.ElementId:
            value = param.AsElementId()
        else:
            continue
        if value is not None:
            values.append((param.Definition, value))
    return values


def write_values(circuit, values):
    """Names of the values Revit did not accept."""
    refused = []
    for definition, value in values:
        param = circuit.get_Parameter(definition)
        if param is None or param.IsReadOnly:
            continue
        try:
            if param.Set(value) is False:
                refused.append(definition.Name)
        except Exception:
            refused.append(definition.Name)
    return refused


class Reconnector(core.Writer):
    """Applies sld_plan steps: one transaction per step, one Undo for all of them."""

    def __init__(self, doc, steps):
        core.Writer.__init__(self, doc, steps, TITLE)

    def _do(self, step):
        for move in step.moves:
            self._ready(move)
        kept = {}
        for move in step.moves:
            if step.linked or not move.feed.alone:
                kept[move.key, move.slot] = self._detach(move)
        self.doc.Regenerate()
        return u"; ".join(self._connect(move, kept.get((move.key, move.slot))) for move in step.moves)

    def _port(self, move):
        """(board, connector, circuit) as they are now."""
        board = self._find(move.node.eid)
        for connector, _, circuit in port_circuits(board):
            if (connector.Id if connector is not None else None) == move.feed.connector:
                return board, connector, circuit
        raise core.StepError(u"{} has changed since the diagram was read: use Refresh".format(move.node.name))

    def _ready(self, move):
        board, _, circuit = self._port(move)
        base = circuit.BaseEquipment if circuit is not None else None
        now = (core.id_value(circuit) if circuit is not None else None,
               u"H:{}".format(core.id_value(base)) if base is not None else None)
        if now != (move.feed.circuit_id, move.feed.parent):
            raise core.StepError(u"The feed of {} has changed since the diagram was read: use Refresh".format(
                move.node.name))
        touched = [item for item in (board, circuit, base) if item is not None]
        if move.target is not None:
            touched.append(self._target(move))
        self._check_free(touched)

    def _target(self, move):
        return self._find(int(move.target.split(u":")[-1]))

    def _detach(self, move):
        """Free the feed. Values of the circuit when the panel had to leave it, else None."""
        board, _, circuit = self._port(move)
        if circuit is None:
            return None
        if len(core.circuit_elements(circuit)) <= 1:
            if circuit.BaseEquipment is not None:
                circuit.DisconnectPanel()
            return None
        values = read_values(circuit)
        members = ElementSet()
        members.Insert(board)
        circuit.RemoveFromCircuit(members)
        return values

    def _feeds(self, board, source):
        """True when board feeds source, at any depth."""
        wanted, seen, todo = core.id_value(board), set(), [source]
        while todo:
            item = todo.pop()
            key = core.id_value(item)
            if key == wanted:
                return True
            if key not in seen:
                seen.add(key)
                todo.extend(c.BaseEquipment for c in core.power_circuits(item) if c.BaseEquipment is not None)
        return False

    def _assign(self, circuit, source, name):
        """Put the circuit on the source. A refusal names the source and its free ways."""
        try:
            self._select_panel(circuit, source)
        except core.StepError:
            raise
        except Exception as error:
            reason = u"{}".format(getattr(error, "Message", None) or error)
            free, per_circuit = core._free_ways(source, source.MEPModel, [
                item for item in core.assigned_circuits(source) if core.id_value(item) != core.id_value(circuit)])
            raise core.StepError(sp.refusal(name, core.board_name(source), reason, circuit.PolesNumber,
                                            free, per_circuit))

    def _connect(self, move, values):
        board, connector, circuit = self._port(move)
        name = core.board_name(board)
        if move.target is None:
            if circuit is not None and circuit.BaseEquipment is not None:
                circuit.DisconnectPanel()
            return u"{} disconnected".format(name)
        source = self._target(move)
        if self._feeds(board, source):
            raise core.StepError(u"{} feeds {}: this would be a loop".format(name, core.board_name(source)))
        new = circuit is None
        if new:
            if connector is None:
                raise core.StepError(u"{} has no free power connector".format(name))
            circuit = ElectricalSystem.Create(connector, ElectricalSystemType.PowerCircuit)
            if circuit is None:
                raise core.StepError(u"Revit did not create a circuit for {}".format(name))
            self.doc.Regenerate()
        self._assign(circuit, source, name)
        text = u"{} fed from {}, circuit {}{}".format(
            name, core.board_name(source), circuit.CircuitNumber, u" (new circuit)" if new else u"")
        if values:
            refused = write_values(circuit, values)
            self.doc.Regenerate()
            if refused:
                text += u" - not copied: {}".format(u", ".join(sorted(set(refused))))
        return text


def to_id(key):
    try:
        from System import Int64
        return ElementId(Int64(key))
    except Exception:
        return ElementId(int(key))      # Revit 2023: 32-bit ids only
