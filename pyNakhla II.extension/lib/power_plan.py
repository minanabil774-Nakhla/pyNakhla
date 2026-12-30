# -*- coding: utf-8 -*-
"""Power to Panel - matching and planning. Plain Python, no Revit calls.

Row    one selected element: what it is now + what the user wants
Panel  one electrical panel of the model
build  rows -> operations (remove, disconnect, move, create)
"""

# What to do with an element
KEEP = "keep"
CONNECT = "connect"
REMOVE = "remove"
DISCONNECT = "disconnect"

# Operation kinds, in the order they run (leaving circuits first frees ways)
OP_REMOVE = "remove"
OP_DISCONNECT = "disconnect"
OP_MOVE = "move"
OP_CREATE = "create"
OP_ORDER = (OP_REMOVE, OP_DISCONNECT, OP_MOVE, OP_CREATE)

# Circuit modes
MODE_ELEMENT = "One circuit per element"
MODE_PANEL = "One circuit per panel"
MODE_MANUAL = "Manual groups"
MODES = [MODE_ELEMENT, MODE_PANEL, MODE_MANUAL]

VOLT_TOL = 0.5


class Panel(object):
    def __init__(self, key, uid, name, level_id=None, level=u"", point=None,
                 system=None, system_name=u"", free=None, per_circuit=False):
        self.key = key
        self.uid = uid
        self.name = name
        self.level_id = level_id
        self.level = level
        self.point = point
        self.system = system            # see compatible(); None = no distribution system
        self.system_name = system_name
        self.free = free                # free ways, None = unknown
        self.per_circuit = per_circuit  # switchboard: a circuit takes one way, not one per pole


class Option(object):
    """A panel as seen from one element."""
    def __init__(self, panel, distance, verified, same_level):
        self.panel = panel
        self.distance = distance        # feet, None = unknown
        self.verified = verified
        self.same_level = same_level


class Row(object):
    def __init__(self, key, name=u"", category=u"", level_id=None, level=u"", point=None,
                 voltage=None, poles=None, is_board=False, circuit_id=None, circuit_name=u"",
                 circuit_size=0, panel_id=None, panel_name=u"", excluded=(), warnings=()):
        self.key = key
        self.name = name
        self.category = category
        self.level_id = level_id
        self.level = level
        self.point = point
        self.voltage = voltage          # volts
        self.poles = poles
        self.is_board = is_board
        self.circuit_id = circuit_id
        self.circuit_name = circuit_name
        self.circuit_size = circuit_size
        self.panel_id = panel_id
        self.panel_name = panel_name
        self.excluded = set(excluded)   # panels this element must not be fed from
        self.warnings = list(warnings)
        self.circuit_selected = 0       # selected elements on the same circuit
        self.options = []
        self.closest = None
        self.only_hidden = False
        self.reset()

    def reset(self):
        self.action = KEEP
        self.target = None
        self.group = None
        self.split = False
        self.edited = False
        self.flag = u""

    def option(self, panel_id):
        for opt in self.options:
            if opt.panel.key == panel_id:
                return opt
        return None


# --------------------------------------------------------------------------
# Matching
# --------------------------------------------------------------------------

def distance(a, b):
    if a is None or b is None:
        return None
    return sum((p - q) ** 2 for p, q in zip(a, b)) ** 0.5


def _in_range(voltage, limits):
    return limits is not None and limits[0] - VOLT_TOL <= voltage <= limits[1] + VOLT_TOL


def compatible(voltage, poles, system):
    """True / False / None (not enough data: let Revit decide).
    system: {"three_phase": bool or None, "lg": (min, max) or None, "ll": (min, max) or None}"""
    if system is None:
        return False
    if poles == 3 and system.get("three_phase") is False:
        return False
    lg, ll = system.get("lg"), system.get("ll")
    if not voltage or (lg is None and ll is None):
        return None
    if poles == 1:
        return _in_range(voltage, lg)
    if poles in (2, 3):
        return _in_range(voltage, ll)
    return None if (_in_range(voltage, lg) or _in_range(voltage, ll)) else False


def downstream(board, feeds):
    """Every board fed by this one, at any depth, and itself. Safe with loops."""
    seen, todo = set([board]), [board]
    while todo:
        for child in feeds.get(todo.pop(), ()):
            if child not in seen:
                seen.add(child)
                todo.append(child)
    return seen


def _far(value):
    return float("inf") if value is None else value


def prepare(row, panels, hidden=()):
    """Fill row.options (nearest first) and row.closest (same level first)."""
    options, hidden_match = [], False
    for panel in panels:
        if panel.key == row.key or panel.key in row.excluded:
            continue
        verdict = compatible(row.voltage, row.poles, panel.system)
        if verdict is False:
            continue
        if panel.uid in hidden:
            hidden_match = True
            continue
        same = row.level_id is not None and row.level_id == panel.level_id
        options.append(Option(panel, distance(row.point, panel.point), verdict is True, same))
    options.sort(key=lambda o: (_far(o.distance), o.panel.name.lower()))
    row.options = options
    row.only_hidden = hidden_match and not options
    row.closest = min(options, key=lambda o: (not o.same_level, _far(o.distance))) if options else None


def count_selected(rows):
    counts = {}
    for row in rows:
        if row.circuit_id is not None:
            counts[row.circuit_id] = counts.get(row.circuit_id, 0) + 1
    for row in rows:
        row.circuit_selected = counts.get(row.circuit_id, 0)


def start(row):
    """Starting state: on a panel = keep; otherwise the closest panel."""
    row.reset()
    if row.panel_id is not None:
        return
    if row.circuit_id is not None and row.circuit_selected < row.circuit_size:
        row.flag = u"Its circuit has no panel and {} other element(s) not selected".format(
            row.circuit_size - row.circuit_selected)
        return
    if row.closest is not None:
        row.action = CONNECT
        row.target = row.closest.panel.key


def rehide(rows, panels, hidden):
    """The hidden list changed: new options, keep the user's edits that are still possible."""
    for row in rows:
        prepare(row, panels, hidden)
        if not row.edited:
            start(row)
        elif row.action == CONNECT and row.target != row.panel_id and row.option(row.target) is None:
            start(row)
            row.flag = u"Chosen panel is now hidden"


# --------------------------------------------------------------------------
# Edits
# --------------------------------------------------------------------------

def set_panel(row, panel_id):
    """False when the panel does not suit the element."""
    if panel_id == row.panel_id and panel_id is not None:
        row.action, row.target = KEEP, None
    elif row.option(panel_id) is None:
        return False
    else:
        row.action, row.target = CONNECT, panel_id
    row.edited, row.flag = True, u""
    return True


def set_action(row, action):
    """Keep, remove or disconnect. False when there is nothing to act on."""
    if action == REMOVE and row.circuit_id is None:
        return False
    if action == DISCONNECT and row.panel_id is None:
        return False
    row.action, row.target = action, None
    row.group, row.split = None, False
    row.edited, row.flag = True, u""
    return True


def _want_circuit(row):
    """Group / split only mean something when the element goes to a panel."""
    if row.action == CONNECT:
        return True
    if row.action == KEEP and row.panel_id is not None:
        row.action, row.target = CONNECT, row.panel_id
        return True
    return False


def next_group(rows):
    used = set(row.group for row in rows if row.group)
    number = 1
    while u"G{}".format(number) in used:
        number += 1
    return u"G{}".format(number)


def group_rows(chosen, all_rows):
    """Returns the rows left out: no panel yet, or a board (always on its own feeder)."""
    label = next_group(all_rows)
    left_out = []
    for row in chosen:
        if row.is_board or not _want_circuit(row):
            left_out.append(row)
            continue
        row.group, row.split, row.edited, row.flag = label, False, True, u""
    return left_out


def split_rows(chosen):
    left_out = []
    for row in chosen:
        if not _want_circuit(row):
            left_out.append(row)
            continue
        row.group, row.split, row.edited, row.flag = None, True, True, u""
    return left_out


# --------------------------------------------------------------------------
# Plan
# --------------------------------------------------------------------------

class Op(object):
    def __init__(self, kind, rows, panel_id=None, circuit_id=None):
        self.kind = kind
        self.rows = rows
        self.panel_id = panel_id
        self.circuit_id = circuit_id
        self.label = u""


class Plan(object):
    def __init__(self):
        self.ops = []
        self.by_row = {}        # row key -> Op
        self.notes = {}         # row key -> [text]

    def note(self, row, text):
        self.notes.setdefault(row.key, []).append(text)

    def count(self, kind):
        return sum(1 for op in self.ops if op.kind == kind)

    def outside(self, op):
        """Elements on the circuit of a disconnect that the user did not mark."""
        return max(0, op.rows[0].circuit_size - len(op.rows))


def _load_key(row):
    volts = int(round(row.voltage)) if row.voltage else None
    return row.poles, volts


def _is_grouped(row, mode):
    return mode == MODE_MANUAL and row.group is not None


def _whole_circuits(rows):
    """Circuits whose every element goes to one same panel, none of them split off."""
    members = {}
    for row in rows:
        if row.circuit_id is not None:
            members.setdefault(row.circuit_id, []).append(row)
    return set(cid for cid, group in members.items()
               if len(group) == group[0].circuit_size
               and len(set(r.target for r in group)) == 1
               and not any(r.split for r in group))


def build(rows, mode):
    plan = Plan()
    ops = {}
    for kind in OP_ORDER:
        ops[kind] = []

    for action, kind in ((REMOVE, OP_REMOVE), (DISCONNECT, OP_DISCONNECT)):
        by_circuit, order = {}, []
        for row in rows:
            usable = row.circuit_id is not None and (action == REMOVE or row.panel_id is not None)
            if row.action == action and usable:
                if row.circuit_id not in by_circuit:
                    by_circuit[row.circuit_id] = []
                    order.append(row.circuit_id)
                by_circuit[row.circuit_id].append(row)
        for cid in order:
            ops[kind].append(Op(kind, by_circuit[cid], circuit_id=cid))

    wanted = [row for row in rows if row.action == CONNECT and row.target is not None
              and (row.target != row.panel_id or row.split or _is_grouped(row, mode))]
    whole = _whole_circuits(wanted)
    buckets, order, group_keys = {}, [], {}
    for row in wanted:
        if row.is_board or row.split:
            key = ("element", row.key)
        elif _is_grouped(row, mode):
            key = ("group", row.group, row.target) + _load_key(row)
            group_keys.setdefault(row.group, set()).add(key)
        elif mode == MODE_PANEL:
            key = ("panel", row.target) + _load_key(row)
        elif row.circuit_id in whole:
            key = ("circuit", row.circuit_id)
        else:
            key = ("element", row.key)
        if key not in buckets:
            buckets[key] = []
            order.append(key)
        buckets[key].append(row)

    for key in order:
        group = buckets[key]
        if key[0] == "group" and len(group_keys[key[1]]) > 1:
            for row in group:
                plan.note(row, u"{} needs several circuits: panel, voltage or poles differ".format(key[1]))
        circuits = set(row.circuit_id for row in group)
        cid = group[0].circuit_id
        exact = len(circuits) == 1 and cid is not None and len(group) == group[0].circuit_size
        if exact and group[0].target == group[0].panel_id:
            continue                                    # already exactly like this
        if exact:
            ops[OP_MOVE].append(Op(OP_MOVE, group, group[0].target, cid))
        else:
            ops[OP_CREATE].append(Op(OP_CREATE, group, group[0].target))

    number = 0
    for kind in OP_ORDER:
        for op in ops[kind]:
            if kind in (OP_MOVE, OP_CREATE):
                number += 1
                op.label = u"C{}".format(number)
            plan.ops.append(op)
            for row in op.rows:
                plan.by_row[row.key] = op
    return plan


def short_panels(plan, panels):
    """{panel key: (needed, free)} for panels that look too full for the plan."""
    known = dict((panel.key, panel) for panel in panels)
    need = {}
    for op in plan.ops:
        panel = known.get(op.panel_id)
        if panel is None or op.kind not in (OP_MOVE, OP_CREATE):
            continue
        if all(row.panel_id == op.panel_id for row in op.rows):
            continue                                    # regrouped on the same panel
        ways = 1 if panel.per_circuit else (op.rows[0].poles or 1)
        need[panel.key] = need.get(panel.key, 0) + ways
    return dict((key, (ways, known[key].free)) for key, ways in need.items()
                if known[key].free is not None and ways > known[key].free)
