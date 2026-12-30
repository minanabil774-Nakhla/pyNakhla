# -*- coding: utf-8 -*-
"""SLD Manager - diagram, pending changes, checks, order of the moves and layout.
Plain Python, no Revit calls.

Node     one panel (host or linked model)
Feed     one supply of a panel: a power connector and the circuit on it
Diagram  the panels plus the changes the user has not applied yet
"""

import power_plan

# Verdicts of Diagram.check
OK = "ok"
WARN = "warn"
NO = "no"

# Kinds of line in the diagram
MAIN = "main"               # the feed that places the panel in the tree
SECOND = "second"           # any other feed (ATS / two-feed panels)
OLD = "old"                 # where a changed feed comes from

# Styles of the diagram, in the window and in the drafting view
TREE, BUSBAR, LEFT, RISER, COMPACT = "tree", "busbar", "left", "riser", "compact"
STYLES = [(TREE, u"Standard tree"), (BUSBAR, u"Classic busbar"), (LEFT, u"Left to right"),
          (RISER, u"Riser by level"), (COMPACT, u"Compact")]

NO_PANEL = u"(no source)"
NO_SYSTEM = u"no distribution system"
WAYS_UNKNOWN = u"number of ways not set in the source, Revit may refuse"


class Final(object):
    """A circuit that does not feed a panel."""
    def __init__(self, number, name=u"", rating=u"", load=u"", spare=False):
        self.number = number
        self.name = name
        self.rating = rating
        self.load = load
        self.spare = spare

    def text(self):
        return u"  ".join(part for part in (self.number, self.name, self.rating, self.load) if part)


class Feed(object):
    def __init__(self, slot, connector=None, label=u"", parent=None, circuit_id=None, size=0,
                 number=u"", rating=u"", cable=u"", length=u"", voltage=None, poles=None):
        self.slot = slot
        self.connector = connector      # connector id, None = the circuit has no known connector
        self.label = label
        self.parent = parent            # key of the source panel, None = not fed
        self.circuit_id = circuit_id
        self.size = size                # elements on the circuit, this panel included
        self.number = number
        self.rating = rating
        self.cable = cable
        self.length = length
        self.voltage = voltage
        self.poles = poles

    @property
    def alone(self):
        return self.circuit_id is not None and self.size <= 1

    def lines(self, compact=False):
        """Texts beside the feeder line."""
        if compact:
            return [part for part in (self.rating, self.cable) if part]
        first = u"  ".join(part for part in (self.number, self.rating) if part)
        return [part for part in (first, self.cable, self.length) if part]


class Node(object):
    def __init__(self, key, name, eid=None, uid=u"", level=u"", elevation=0.0, system=None,
                 system_name=u"", load=u"", free=None, per_circuit=False, link=None, feeds=(),
                 finals=(), missing=NO_SYSTEM):
        self.key = key
        self.name = name
        self.eid = eid
        self.uid = uid
        self.level = level
        self.elevation = elevation
        self.system = system            # see power_plan.compatible(); None = not set
        self.system_name = system_name
        self.load = load
        self.free = free                # free ways, None = unknown
        self.per_circuit = per_circuit
        self.link = link                # name of the linked model, None = host
        self.feeds = list(feeds)
        self.finals = list(finals)
        self.missing = missing          # what to say when system is None

    @property
    def mark(self):
        """Identity that survives closing the model, for the list of removed panels."""
        return u"{}|{}".format(self.link or u"", self.uid or self.key)

    def feed(self, slot):
        for feed in self.feeds:
            if feed.slot == slot:
                return feed
        return None

    def lines(self):
        """Texts under the panel name."""
        free = u"" if self.free is None else u"{} free way(s)".format(self.free)
        rows = [u"  |  ".join(p for p in pair if p) for pair in (
            (self.level, self.system_name or self.missing), (self.load, free))]
        if self.link:
            rows.append(u"Link: {}".format(self.link))
        return [row for row in rows if row]


class Move(object):
    """One feed that gets another source (target None = disconnect)."""
    def __init__(self, node, feed, target):
        self.key = node.key
        self.slot = feed.slot
        self.node = node
        self.feed = feed
        self.target = target


class Step(object):
    """Moves that succeed or fail together. kind is shown in the transaction name."""
    def __init__(self, moves, linked=False):
        self.moves = moves
        self.linked = linked            # disconnect all of them first, then connect
        self.kind = "linked changes" if linked else (
            "disconnect" if moves[0].target is None else "reconnect")


class Diagram(object):
    def __init__(self, nodes=(), notes=()):
        self.order = [node.key for node in nodes]
        self.nodes = dict((node.key, node) for node in nodes)
        self.notes = list(notes)
        self.pending = {}               # (key, slot) -> target key or None
        self.sequence = []              # pending keys, in the order the user made them
        self._names = {}
        for node in nodes:
            self._names[node.name] = self._names.get(node.name, 0) + 1

    # -- who feeds what ----------------------------------------------------

    def parent(self, key, slot, planned=True):
        if planned and (key, slot) in self.pending:
            return self.pending[(key, slot)]
        parent = self.nodes[key].feed(slot).parent
        return parent if parent in self.nodes else None

    def feeds_map(self, planned=True):
        """{panel: [panels it feeds]}"""
        result = {}
        for key in self.order:
            for feed in self.nodes[key].feeds:
                parent = self.parent(key, feed.slot, planned)
                if parent is not None:
                    result.setdefault(parent, []).append(key)
        return result

    def label(self, key):
        """Name of a panel; panels sharing a name also show their element id."""
        if key is None:
            return NO_PANEL
        node = self.nodes[key]
        return node.name if self._names[node.name] == 1 else u"{} [{}]".format(node.name, node.eid)

    # -- checks ------------------------------------------------------------

    def _incoming(self, target, skip):
        """Ways the pending changes, except those in skip, take from (or give back to) a panel."""
        panel, ways = self.nodes[target], 0
        for (key, slot), new in self.pending.items():
            if (key, slot) in skip:
                continue
            feed = self.nodes[key].feed(slot)
            size = 1 if panel.per_circuit else (feed.poles or 1)
            if new == target:
                ways += size
            elif feed.parent == target and (new is None or feed.alone):
                ways -= size
        return ways

    def _short(self, target, items):
        """Remark when the source has too few ways for these feeds [(key, slot)], or None."""
        source = self.nodes[target]
        if source.free is None:                             # a transformer has no ways to count
            return WAYS_UNKNOWN if source.missing == NO_SYSTEM else None
        need = sum(1 if source.per_circuit else (self.nodes[key].feed(slot).poles or 1) for key, slot in items)
        free = source.free - self._incoming(target, items)
        return u"needs {} way(s), {} free".format(need, max(0, free)) if need > free else None

    def check(self, key, slot, target, feeds=None, below=None, ways=True):
        """(verdict, reason) for feeding a panel from target. feeds: feeds_map() when known,
        below: the panels below this one when known, ways: count the free ways too."""
        node = self.nodes[key]
        feed = node.feed(slot)
        if node.link:
            return NO, u"It is in a linked model (read-only)"
        if feed is None:
            return NO, u"It has no power connector"
        if target is None:
            if feed.circuit_id is None and self.parent(key, slot) is None:
                return NO, u"It is not connected"
            return OK, u""
        source = self.nodes[target]
        if source.link:
            return NO, u"The source is in a linked model (read-only)"
        if target == key:
            return NO, u"A panel cannot feed itself"
        if target == self.parent(key, slot):
            return OK, u""
        if below is None:
            below = power_plan.downstream(key, self.feeds_map() if feeds is None else feeds)
        if target in below:
            return NO, u"Loop: the source is fed by this panel"
        if target == feed.parent:
            return OK, u""                              # back to where it is in Revit
        if source.system is None:
            return NO, u"The source has {}".format(source.missing)
        verdict = power_plan.compatible(feed.voltage, feed.poles, source.system)
        if verdict is False:
            return NO, u"Voltage or poles do not match {}".format(source.system_name or u"the source")
        reasons = []
        if verdict is None:
            reasons.append(u"voltage / poles not verified")
        short = self._short(target, [(key, slot)]) if ways else None
        if short:
            reasons.append(short)
        if any(other.slot != slot and self.parent(key, other.slot) == target for other in node.feeds):
            reasons.append(u"both feeds would come from the same source")
        return (WARN, u"; ".join(reasons)) if reasons else (OK, u"")

    # -- several panels at once --------------------------------------------

    def below(self, keys):
        """{panel: set of the panels below it, itself included}"""
        feeds = self.feeds_map()
        return dict((key, set(power_plan.downstream(key, feeds)) | set([key])) for key in keys)

    def together(self, keys):
        """What moves when these panels get a new source together: ([(key, [slots])], panels
        that stay with their source because it moves too, panels that cannot be fed)."""
        inside = set()                  # a source that cannot move does not hold its panels back
        for part in self.below([key for key in keys if self.nodes[key].feeds and not self.nodes[key].link]).values():
            inside |= part
        groups, along, fixed = [], [], []
        for key in self.order:
            if key not in keys:
                continue
            node = self.nodes[key]
            if node.link or not node.feeds:
                fixed.append(key)
            elif any(self.parent(key, feed.slot) in inside for feed in node.feeds):
                along.append(key)
            else:
                groups.append((key, [feed.slot for feed in node.feeds]))
        return groups, along, fixed

    def check_many(self, groups, target, below=None):
        """Feeding several panels from one source: ([(key, slot)] that work, [(key, reason)] that
        do not, remarks). groups: [(key, [slots to try])], below: see below()."""
        below = self.below([key for key, _ in groups]) if below is None else below
        good, bad, remarks = [], [], []
        for key, slots in groups:
            reason = u"It has no power connector"
            for slot in slots:
                verdict, reason = self.check(key, slot, target, below=below[key], ways=False)
                if verdict != NO:
                    good.append((key, slot))
                    if reason and reason not in remarks:
                        remarks.append(reason)
                    break
            else:
                bad.append((key, reason))
        new = [(key, slot) for key, slot in good
               if target not in (self.parent(key, slot), self.nodes[key].feed(slot).parent)]
        short = self._short(target, new) if new and target is not None else None
        return good, bad, remarks + ([short] if short else [])

    # -- pending changes ---------------------------------------------------

    def set(self, key, slot, target):
        """Plan a change. (verdict, reason); nothing is stored when the verdict is NO."""
        verdict, reason = self.check(key, slot, target)
        if verdict == NO:
            return verdict, reason
        if (key, slot) in self.pending:
            del self.pending[(key, slot)]
            self.sequence.remove((key, slot))
        if target != self.nodes[key].feed(slot).parent:
            self.pending[(key, slot)] = target
            self.sequence.append((key, slot))
        return verdict, reason

    def clear(self, key, slot):
        """Drop one change. False when the remaining changes would then form a loop."""
        if (key, slot) not in self.pending:
            return True
        target = self.pending.pop((key, slot))
        at = self.sequence.index((key, slot))
        self.sequence.remove((key, slot))
        if self.has_loop() and not self.has_loop(planned=False):
            self.pending[(key, slot)] = target
            self.sequence.insert(at, (key, slot))
            return False
        return True

    def clear_all(self):
        self.pending, self.sequence = {}, []

    def has_loop(self, planned=True):
        return _has_loop(self.feeds_map(planned))

    def take_pending(self, old):
        """After a refresh: keep the changes that still make sense. Returns how many were dropped."""
        dropped = 0
        for key, slot in old.sequence:
            target = old.pending[(key, slot)]
            known = key in self.nodes and self.nodes[key].feed(slot) is not None
            if not known or (target is not None and target not in self.nodes):
                dropped += 1
            elif target != self.nodes[key].feed(slot).parent and self.set(key, slot, target)[0] == NO:
                dropped += 1
        return dropped

    def moves(self):
        return [Move(self.nodes[key], self.nodes[key].feed(slot), self.pending[(key, slot)])
                for key, slot in self.sequence]

    def steps(self):
        """Pending changes in an order that never closes a loop on the way. Changes that
        need each other (a loop, or a way that must be freed first) become one linked step."""
        now = {}
        for key in self.order:
            for feed in self.nodes[key].feeds:
                now[(key, feed.slot)] = self.parent(key, feed.slot, planned=False)
        steps, waiting = [], []
        for move in self.moves():
            if move.target is None:
                now[(move.key, move.slot)] = None
                steps.append(Step([move]))
            else:
                waiting.append(move)
        groups = self._linked(waiting, _children(now))
        while groups:
            for group in groups:
                trial = dict(now)
                trial.update(((move.key, move.slot), move.target) for move in group)
                if not _has_loop(_children(trial)):
                    now = trial
                    groups.remove(group)
                    steps.append(Step(group, linked=len(group) > 1))
                    break
            else:                               # they only work all together
                steps.append(Step([move for group in groups for move in group], linked=True))
                break
        return steps

    def _linked(self, moves, children):
        """Groups of moves that depend on each other."""
        group_of = dict((id(move), [move]) for move in moves)

        def join(one, two):
            a, b = group_of[id(one)], group_of[id(two)]
            if a is not b:
                a.extend(b)
                for move in b:
                    group_of[id(move)] = a

        for move in moves:
            below = power_plan.downstream(move.key, children)
            if move.target in below:            # the new source must leave this branch first
                for other in moves:
                    if other is not move and other.key in below and \
                            move.target in power_plan.downstream(other.key, children):
                        join(move, other)
            source = self.nodes[move.target]
            if source.free is None:
                continue

            def ways(item):
                return 1 if source.per_circuit else (item.feed.poles or 1)

            free = source.free + sum(ways(m) for m in self.moves()
                                     if m.target is None and m.feed.parent == move.target and m.feed.alone)
            if sum(ways(m) for m in moves if m.target == move.target) > free:
                for other in moves:             # ways that must come free first
                    if other is not move and other.feed.parent == move.target and other.feed.alone:
                        join(move, other)
        result = []
        for move in moves:
            if not any(group_of[id(move)] is group for group in result):
                result.append(group_of[id(move)])
        return result

    def unmet(self, moves):
        """Moves that this (freshly read) diagram does not show as done."""
        result = []
        for move in moves:
            node = self.nodes.get(move.key)
            feed = node.feed(move.slot) if node else None
            if feed is None or feed.parent != move.target:
                result.append(move)
        return result


def refusal(name, source, reason, poles, free, per_circuit):
    """Text for a circuit Revit did not accept on a panel. free: free ways now, None = unknown."""
    need = 1 if per_circuit else max(1, poles or 1)
    text = u"{} cannot feed {}. Revit: {} ".format(source, name, reason.strip())
    if free is None:
        return text + (u"The number of ways of {} is not set: check Max #1 Pole Breakers and its panel "
                       u"schedule".format(source))
    text += u"{} needs {} way(s), {} has {} free. ".format(name, need, source, max(0, free))
    if free < need:
        return text + u"Free some ways, give {} more ways, or choose another source".format(source)
    return text + (u"The free ways may be split up or held by spares and spaces: check the panel schedule "
                   u"of {}".format(source))


def _children(parents):
    result = {}
    for (key, _), parent in parents.items():
        if parent is not None:
            result.setdefault(parent, []).append(key)
    return result


def _has_loop(children):
    """Remove panels nobody feeds until none is left; a rest means a loop."""
    fed = {}
    for kids in children.values():
        for kid in kids:
            fed[kid] = fed.get(kid, 0) + 1
    free = [key for key in children if key not in fed]
    while free:
        for kid in children.get(free.pop(), ()):
            fed[kid] -= 1
            if not fed[kid]:
                del fed[kid]
                free.append(kid)
    return bool(fed)


# --------------------------------------------------------------------------
# Layout
# --------------------------------------------------------------------------

class Edge(object):
    def __init__(self, parent, child, slot, kind, pending=False):
        self.parent = parent
        self.child = child
        self.slot = slot
        self.kind = kind
        self.pending = pending
        self.points = []

    @property
    def side(self):
        """Direction in which the line enters the panel: down, up or right."""
        (x1, y1), (x2, y2) = self.points[-2:]
        return "right" if abs(x2 - x1) > abs(y2 - y1) else "down" if y2 > y1 else "up"


class Layout(object):
    def __init__(self):
        self.boxes = {}         # key -> (x, y, width, height)
        self.edges = []
        self.hidden = {}        # collapsed panel -> panels hidden below it
        self.loose = set()      # panels without source and without panels below
        self.loose_top = None   # y of the title above them
        self.bars = {}          # busbar style: panel -> (x1, x2, y) of its busbar
        self.stems = {}         # busbar style: panel -> [(x, edge)] lines from its top to the busbar
        self.bands = []         # riser style: [(level, y of the level line)]
        self.width = 0.0
        self.height = 0.0

    def at(self, x, y):
        """Key of the panel under a point, or None."""
        for key, (left, top, width, height) in self.boxes.items():
            if left <= x <= left + width and top <= y <= top + height:
                return key
        return None

    def within(self, x1, y1, x2, y2, touch):
        """Panels inside a rectangle; touch: also the ones it only touches."""
        x1, x2, y1, y2 = min(x1, x2), max(x1, x2), min(y1, y2), max(y1, y2)
        if touch:
            return set(key for key, (x, y, w, h) in self.boxes.items()
                       if x <= x2 and x + w >= x1 and y <= y2 and y + h >= y1)
        return set(key for key, (x, y, w, h) in self.boxes.items()
                   if x >= x1 and x + w <= x2 and y >= y1 and y + h <= y2)


def _tree(diagram, only=None):
    """({panel: [children]}, {panel: slot of the feed that places it}, roots). Every panel
    appears once, also when the model contains a loop. only: leave the other panels out."""
    order = [key for key in diagram.order if only is None or key in only]
    above, slot_of = {}, {}
    for key in order:
        for feed in diagram.nodes[key].feeds:
            parent = diagram.parent(key, feed.slot)
            if parent is not None and (only is None or parent in only):
                above[key], slot_of[key] = parent, feed.slot
                break
    children = {}
    for key in order:
        if key in above:
            children.setdefault(above[key], []).append(key)
    roots = [key for key in order if key not in above]
    reached = set()
    for root in roots:
        reached |= power_plan.downstream(root, children)
    for key in order:
        if key not in reached:              # a loop: cut it here
            children[above.pop(key)].remove(key)
            slot_of.pop(key)
            roots.append(key)
            reached |= power_plan.downstream(key, children)
    return children, slot_of, roots


def with_branch(diagram, removed):
    """The removed panels and every panel that is fed only through them."""
    gone = set(key for key in removed if key in diagram.nodes)
    children, todo = diagram.feeds_map(), list(gone)
    while todo:
        for kid in children.get(todo.pop(), ()):
            sources = [diagram.parent(kid, feed.slot) for feed in diagram.nodes[kid].feeds]
            if kid not in gone and all(source is None or source in gone for source in sources):
                gone.add(kid)
                todo.append(kid)
    return gone


def level_heights(diagram):
    """{level: height of its lowest panel}"""
    result = {}
    for node in diagram.nodes.values():
        result[node.level] = min(node.elevation, result.get(node.level, node.elevation))
    return result


def visible_for_level(diagram, level, gone=()):
    """Panels of one level plus everything that feeds them, without the ones in gone.
    None = all panels."""
    if not level:
        return set(key for key in diagram.order if key not in gone) if gone else None
    keep = set(key for key in diagram.order if diagram.nodes[key].level == level and key not in gone)
    todo = list(keep)
    while todo:
        key = todo.pop()
        for feed in diagram.nodes[key].feeds:
            parent = diagram.parent(key, feed.slot)
            if parent is not None and parent not in keep and parent not in gone:
                keep.add(parent)
                todo.append(parent)
    return keep


def by_source(diagram, only=None):
    """Panels for one page per main source: [set]. A source that is only a second feed goes on
    the page of the panel it feeds; the panels without any connection share the last page."""
    children, _, roots = _tree(diagram, only)
    feeding = diagram.feeds_map()
    pages, loose, guests, waiting = [], set(), set(), []
    for root in roots:
        if children.get(root):
            page = set(power_plan.downstream(root, children))
            for key in list(page):
                for feed in diagram.nodes[key].feeds:
                    parent = diagram.parent(key, feed.slot)
                    if parent is not None and parent not in page and (only is None or parent in only):
                        page.add(parent)
                        guests.add(parent)
            pages.append(page)
        elif feeding.get(root):
            waiting.append(root)
        else:
            loose.add(root)
    pages += [set([root]) for root in waiting if root not in guests]
    return pages + ([loose] if loose else [])


def deep_keys(diagram, depth):
    """Panels with children at this depth or deeper: what to collapse in a large model."""
    children, _, roots = _tree(diagram)
    found, row = set(), roots
    while row:
        if depth <= 0:
            found.update(key for key in row if children.get(key))
        row = [kid for key in row for kid in children.get(key, ())]
        depth -= 1
    return found


def layout(diagram, size, gap_x, gap_y, collapsed=(), only=None, row_width=6, style=TREE,
           note=0.0, margin=0.0):
    """Sources at the top, each panel centred above the panels it feeds. Panels without any
    connection go in a grid below. size(key) -> (width, height).
    note: height of the feeder texts (left to right), margin: room for level names (riser)."""
    result = Layout()
    children, slot_of, roots = _tree(diagram, only)
    kids = {}
    trees, loose = [], []
    feeding = diagram.feeds_map()           # second feeds count too: an emergency source is no loose panel
    for root in roots:
        (trees if feeding.get(root) else loose).append(root)

    # rows, top to bottom, without recursion (deep trees)
    order, depth = [], {}
    todo = [(root, 0) for root in reversed(trees)]
    while todo:
        key, level = todo.pop()
        order.append(key)
        depth[key] = level
        below = children.get(key, ())
        if key in collapsed and below:
            result.hidden[key] = len(power_plan.downstream(key, children)) - 1
            below = []
        kids[key] = below
        todo.extend((kid, level + 1) for kid in reversed(below))

    sizes = dict((key, size(key)) for key in order + loose)
    bused = set()
    if style == BUSBAR:                     # the feeder runs down the middle, the texts are beside it
        bused = set(key for key in order if kids[key] or (feeding.get(key) and key not in collapsed))
        for key in bused:
            sizes[key] = (sizes[key][0] * 2.0, sizes[key][1])
    elif style == LEFT:                     # laid out as a tree on its side, turned at the end
        gap_x = max(gap_x, note * 0.7)
        for key in order:
            width, height = sizes[key]
            if len(diagram.nodes[key].feeds) > 1:
                height = max(height, note * 2.0)
            sizes[key] = (height, width)
    if style == RISER:
        rows, tops, y = _level_rows(diagram, result, order, kids, sizes, gap_y)
    else:
        rows, tops, y = depth, {}, 0.0
        heights = {}
        for key in order:
            heights[depth[key]] = max(heights.get(depth[key], 0.0), sizes[key][1])
        for level in sorted(heights):
            tops[level] = y
            y += heights[level] + gap_y

    # width of each branch, bottom-up, then positions top-down
    span = {}
    for key in reversed(order):
        inner = sum(span[kid] for kid in kids[key]) + gap_x * max(0, len(kids[key]) - 1)
        span[key] = max(sizes[key][0], inner)
    x = margin if style == RISER else 0.0
    left = {}
    for root in trees:
        left[root] = x
        x += span[root] + gap_x
    for key in order:
        width, height = sizes[key]
        top = tops[rows[key]] - (height if style == RISER else 0.0)     # riser: rows share the bottom
        result.boxes[key] = (left[key] + (span[key] - width) / 2.0, top, width, height)
        inner = sum(span[kid] for kid in kids[key]) + gap_x * max(0, len(kids[key]) - 1)
        at = left[key] + (span[key] - inner) / 2.0
        for kid in kids[key]:
            left[kid] = at
            at += span[kid] + gap_x

    if style == LEFT:
        for key in order:
            result.boxes[key] = _turned(result.boxes[key])
        y = max([box[1] + box[3] for box in result.boxes.values()] or [0.0]) + gap_x * 2.0
    for key in bused:
        px, py, width, height = result.boxes[key]
        middle = px + width / 2.0
        ends = [middle - width * 0.3, middle + width * 0.3]
        ends += [result.boxes[kid][0] + result.boxes[kid][2] / 2.0 for kid in kids[key]]
        result.bars[key] = (min(ends) - gap_x * 0.3, max(ends) + gap_x * 0.3, py + height)

    if loose:
        result.loose = set(loose)
        result.loose_top = y
        y += gap_y * 0.5
        for start in range(0, len(loose), row_width):
            row, x = loose[start:start + row_width], 0.0
            for key in row:
                result.boxes[key] = (x, y) + tuple(sizes[key])
                x += sizes[key][0] + gap_x
            y += max(sizes[key][1] for key in row) + gap_x

    for key in result.boxes:
        for feed in diagram.nodes[key].feeds:
            parent = diagram.parent(key, feed.slot)
            pending = (key, feed.slot) in diagram.pending
            if parent in result.boxes:
                kind = MAIN if slot_of.get(key) == feed.slot else SECOND
                result.edges.append(_route(result, Edge(parent, key, feed.slot, kind, pending), gap_y, style))
            if pending and feed.parent in result.boxes and feed.parent != parent:
                result.edges.append(_route(result, Edge(feed.parent, key, feed.slot, OLD, True), gap_y, style))
    if result.boxes:
        result.width = max(box[0] + box[2] for box in result.boxes.values())
        result.height = max(box[1] + box[3] for box in result.boxes.values())
    return result


def _turned(box):
    x, y, width, height = box
    return y, x, height, width


def _level_rows(diagram, result, order, kids, sizes, gap_y):
    """Rows of the riser: ({panel: row}, {row: y of its bottom}, y below all). One band per level,
    the lowest level last. Inside a level the rows follow the feeder: upwards when it comes
    from below, downwards when it comes from above."""
    levels = level_heights(diagram)
    rows, passed = {}, {}
    for key in order:
        level = diagram.nodes[key].level
        source, way, used = passed.pop(key, (level, 1, {}))     # used: level -> rows its sources take
        if source != level:
            way = 1 if (levels[level], level) > (levels[source], source) else -1
        if level not in used:
            low = high = row = 0
        else:
            low, high = used[level]
            if source != level:                 # back on a level: take the side the feeder comes from
                way = -way
            row = high + 1 if way > 0 else low - 1
            low, high = min(low, row), max(high, row)
        rows[key] = (level, row)
        if kids[key]:
            taken = dict(used)
            taken[level] = (low, high)
            for kid in kids[key]:
                passed[kid] = (level, way, taken)
    heights = {}
    for key in order:
        heights[rows[key]] = max(heights.get(rows[key], 0.0), sizes[key][1])
    last = {}
    for level, row in heights:
        last[level] = min(row, last.get(level, row))
    bottoms, y = {}, 0.0
    for row in sorted(heights, key=lambda item: (levels[item[0]], item[0], item[1]), reverse=True):
        y += heights[row]
        bottoms[row] = y
        if row[1] == last[row[0]]:
            result.bands.append((row[0] or u"(no level)", y + gap_y * 0.66))
        y += gap_y
    return rows, bottoms, y


def _riser(result, edge, x1, start, x2, end, rise, gap_y):
    """Points from the source to the panel. The long run passes beside the panels in between.
    rise and gap_y are negative on the way up."""
    turn, lane = start + rise, x2
    if abs(end - start) > abs(gap_y) * 1.01:
        top, bottom = min(turn, end), max(turn, end)
        between = [box for key, box in result.boxes.items() if key not in (edge.parent, edge.child)
                   and box[1] < bottom and box[1] + box[3] > top]
        clear = abs(gap_y) * 0.07
        for _ in between:                       # each pass gets past at least one panel
            hit = [box[0] + box[2] for box in between if box[0] < lane < box[0] + box[2]]
            if not hit:
                break
            lane = max(hit) + clear
    if lane == x2:
        return [(x1, start), (x1, turn), (x2, turn), (x2, end)]
    near = end - gap_y * 0.37                   # back to the panel, just before its feeder text
    return [(x1, start), (x1, turn), (lane, turn), (lane, near), (x2, near), (x2, end)]


def _route(result, edge, gap_y, style=TREE):
    """Down from the source, across just below it, down into the panel."""
    source, panel = result.boxes[edge.parent], result.boxes[edge.child]
    if style == LEFT:
        source, panel = _turned(source), _turned(panel)
    px, py, pw, ph = source
    cx, cy, cw, ch = panel
    shift = {MAIN: 0.0, SECOND: 0.25, OLD: -0.25}[edge.kind]
    if style == BUSBAR:
        shift = -shift                      # the texts of a busbar are on the right
    x1, x2 = px + pw * (0.5 + shift / 2.0), cx + cw * (0.5 + shift)
    rise = gap_y * {MAIN: 0.44, SECOND: 0.36, OLD: 0.5}[edge.kind]
    if style == BUSBAR and edge.kind == MAIN and cy > py + ph:
        edge.points = [(x2, py + ph), (x2, cy)]
    elif style == RISER and cy + ch < py:   # across just above the source, then up
        edge.points = _riser(result, edge, x1, py, x2, cy + ch, -rise, -gap_y)
    elif style == RISER and cy > py + ph:
        edge.points = _riser(result, edge, x1, py + ph, x2, cy, rise, gap_y)
    elif cy > py + ph:
        drop = {MAIN: 0.75, SECOND: 0.85, OLD: 0.65}[edge.kind]
        middle = cy - gap_y * drop          # one height per row: brothers share the busbar
        edge.points = [(x1, py + ph), (x1, middle), (x2, middle), (x2, cy)]
    else:                                   # the source is beside or below: go round the side
        side = max(px + pw, cx + cw) + gap_y * 0.1
        edge.points = [(px + pw, py + ph / 2.0), (side, py + ph / 2.0),
                       (side, cy - gap_y * 0.15), (x2, cy - gap_y * 0.15), (x2, cy)]
    if style == LEFT:
        edge.points = [(y, x) for x, y in edge.points]
    if edge.child in result.bars and edge.kind != OLD:
        result.stems.setdefault(edge.child, []).append((x2, edge))
    return edge
