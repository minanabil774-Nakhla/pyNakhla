# -*- coding: utf-8 -*-
"""SLD Manager - draws the diagram in a Revit drafting view, with the user's own symbols.

The view remembers what the tool drew (Extensible Storage), so drawing again replaces only
that and leaves anything the user added. Panels without a chosen symbol get a plain box.
"""

import json
import math
import traceback

from Autodesk.Revit.DB import (
    BuiltInCategory, BuiltInParameter, Color, ElementId, ElementTransformUtils, ElementTypeGroup,
    FamilyPlacementType, FamilySymbol, FilteredElementCollector, Line, OverrideGraphicSettings, TextNote, TextNoteType, Transaction,
    TransactionStatus, ViewDrafting, ViewFamily, ViewFamilyType, XYZ,
)
from Autodesk.Revit.DB.ExtensibleStorage import AccessLevel, Entity, Schema, SchemaBuilder
from System import Guid, String
from System.Collections.Generic import List

import power_core as core
import sld_plan as sp

VIEW_NAME = u"pyNakhla - SLD"
SCHEMA_ID = "5b0c7f0e-52b7-4b0a-9d0f-6f1d3a7c2e41"
FIELD = "DrawnIds"
MM = 1.0 / 304.8
BAR_WEIGHT = 6                  # Revit line weight of a busbar
NORMAL, EMERGENCY = (0, 90, 200), (210, 40, 30)     # feeder colours, when asked for

SOURCE, SUB, FINAL, TWO, BREAKER = "source", "sub", "final", "two", "breaker"
ROLES = [(SOURCE, u"Source / main panel"), (SUB, u"Sub-main panel (feeds other panels)"),
         (FINAL, u"Final panel"), (TWO, u"ATS / panel with two feeds"), (BREAKER, u"Feeder breaker")]


class DrawError(Exception):
    """A reason not to draw, worded for the user."""


# --------------------------------------------------------------------------
# Choices for the dialog
# --------------------------------------------------------------------------

def symbols(doc):
    """{"Family : Type": FamilySymbol} of the 2D symbols that go in a drafting view."""
    found = {}
    for category in (BuiltInCategory.OST_DetailComponents, BuiltInCategory.OST_GenericAnnotation):
        for symbol in FilteredElementCollector(doc).OfClass(FamilySymbol).OfCategory(category):
            try:
                if symbol.Family.FamilyPlacementType != FamilyPlacementType.ViewBased:
                    continue            # line-based details need two points
                found[u"{} : {}".format(core.name_of(symbol.Family), core.name_of(symbol))] = symbol
            except Exception:
                continue                # a type without a readable family cannot be placed
    return found


def text_types(doc):
    """{name: TextNoteType}"""
    return dict((core.name_of(kind), kind) for kind in FilteredElementCollector(doc).OfClass(TextNoteType))


def default_text(doc):
    kind = doc.GetElement(doc.GetDefaultElementTypeId(ElementTypeGroup.TextNoteType))
    return core.name_of(kind) if kind is not None else u""


def role(diagram, key, feeds):
    node = diagram.nodes[key]
    if len(node.feeds) > 1:
        return TWO
    if not any(diagram.parent(key, feed.slot) for feed in node.feeds) and feeds.get(key):
        return SOURCE
    return SUB if feeds.get(key) else FINAL


# --------------------------------------------------------------------------
# What the tool drew before
# --------------------------------------------------------------------------

def _schema():
    schema = Schema.Lookup(Guid(SCHEMA_ID))
    if schema is None:
        builder = SchemaBuilder(Guid(SCHEMA_ID))
        builder.SetSchemaName("pyNakhlaSLD")
        builder.SetReadAccessLevel(AccessLevel.Public)
        builder.SetWriteAccessLevel(AccessLevel.Public)
        builder.AddSimpleField(FIELD, String)
        schema = builder.Finish()
    return schema


def find_view(doc):
    """The drafting view made by an earlier run, or None."""
    schema = _schema()
    for view in FilteredElementCollector(doc).OfClass(ViewDrafting):
        if not view.IsTemplate and view.GetEntity(schema).IsValid():
            return view
    return None


def _drawn(view):
    entity = view.GetEntity(_schema())
    if not entity.IsValid():
        return []
    return json.loads(entity.Get[String](FIELD) or "[]")


def _remember(view, elements):
    entity = Entity(_schema())
    entity.Set[String](FIELD, json.dumps([element.UniqueId for element in elements]))
    view.SetEntity(entity)


def _new_view(doc, scale):
    kind = None
    for item in FilteredElementCollector(doc).OfClass(ViewFamilyType):
        if item.ViewFamily == ViewFamily.Drafting:
            kind = item
            break
    if kind is None:
        raise DrawError(u"This model has no drafting view type")
    view = ViewDrafting.Create(doc, kind.Id)
    names = set(core.name_of(v) for v in FilteredElementCollector(doc).OfClass(ViewDrafting))
    name, number = VIEW_NAME, 2
    while name in names:
        name, number = u"{} {}".format(VIEW_NAME, number), number + 1
    view.Name = name
    view.Scale = scale
    return view


# --------------------------------------------------------------------------
# Drawing. Sizes in mm on paper, y down like the window; _point converts.
# --------------------------------------------------------------------------

class Drawer(object):
    def __init__(self, doc, view, diagram, text_type, chosen, style=sp.TREE, colors=False):
        self.doc = doc
        self.view = view
        self.style = style
        self.colors = colors
        self.diagram = diagram
        self.text_type = text_type
        self.chosen = chosen                # role -> FamilySymbol
        self.unit = MM * view.Scale
        size = text_type.get_Parameter(BuiltInParameter.TEXT_SIZE)
        self.text = size.AsDouble() / MM if size is not None else 2.5
        self.made = []
        self.sizes = {}                     # role -> (width, height) of the symbol
        self.dashed = None
        self.feeds = diagram.feeds_map()

    def _point(self, x, y):
        return XYZ(x * self.unit, -y * self.unit, 0)

    def line(self, one, two, dashed=False, color=None, weight=None):
        start, end = self._point(*one), self._point(*two)
        if start.DistanceTo(end) <= self.doc.Application.ShortCurveTolerance * 1.01:
            return                          # Revit refuses very short lines
        curve = self.doc.Create.NewDetailCurve(self.view, Line.CreateBound(start, end))
        if dashed:
            if self.dashed is None:
                self.dashed = self._hidden_style(curve)
            if self.dashed:
                curve.LineStyle = self.dashed
        if color or weight:
            look = OverrideGraphicSettings()
            if color:
                look.SetProjectionLineColor(Color(*color))
            if weight:
                look.SetProjectionLineWeight(weight)
            self.view.SetElementOverrides(curve.Id, look)
        self.made.append(curve)

    def _hidden_style(self, curve):
        for key in curve.GetLineStyleIds():
            style = self.doc.GetElement(key)
            if style is not None and u"hidden" in core.name_of(style).lower():
                return style
        return False

    def note(self, x, y, lines):
        if lines:
            self.made.append(TextNote.Create(self.doc, self.view.Id, self._point(x, y),
                                             u"\r".join(lines), self.text_type.Id))

    def cross(self, x, y, color=None):
        """Breaker mark, for when no breaker symbol is chosen."""
        half = self.text * 0.45
        for sign in (1, -1):
            self.line((x - half, y - half * sign), (x + half, y + half * sign), color=color)

    def symbol(self, kind, x, y, turned=False):
        """Place a symbol with its middle on (x, y). turned: for a horizontal feeder."""
        item = self.doc.Create.NewFamilyInstance(self._point(x, y), self.chosen[kind], self.view)
        self.doc.Regenerate()
        box = item.get_BoundingBox(self.view)
        if box is not None:
            middle = (box.Min + box.Max) / 2.0
            target = self._point(x, y)
            item.Location.Move(XYZ(target.X - middle.X, target.Y - middle.Y, 0))
            if turned:
                ElementTransformUtils.RotateElement(
                    self.doc, item.Id, Line.CreateBound(target, target + XYZ.BasisZ), math.pi / 2.0)
        self.made.append(item)
        return item

    def measure(self):
        """Size on paper of every chosen symbol, from one trial copy each."""
        for kind, symbol in list(self.chosen.items()):
            if not symbol.IsActive:
                symbol.Activate()
                self.doc.Regenerate()
            item = self.symbol(kind, 0, 0)
            box = item.get_BoundingBox(self.view)
            self.made.remove(item)
            if box is None:
                raise DrawError(u"The symbol for '{}' is empty in this view".format(dict(ROLES)[kind]))
            self.sizes[kind] = ((box.Max.X - box.Min.X) / self.unit, (box.Max.Y - box.Min.Y) / self.unit)
            self.doc.Delete(item.Id)

    def _texts(self, key):
        node = self.diagram.nodes[key]
        return [self.diagram.label(key)] + ([] if self.style == sp.COMPACT else node.lines())

    def _feed_texts(self, feed):
        return ([feed.label] if feed.label else []) + feed.lines(self.style == sp.COMPACT)

    def _color(self, edge):
        """Colour of a feeder: the first feed of a panel is the normal one."""
        if not self.colors:
            return None
        return NORMAL if self.diagram.nodes[edge.child].feeds[0].slot == edge.slot else EMERGENCY

    def _text_size(self, lines):
        # about 0.95 of the text height for a capital or a digit, 0.75 for the rest
        longest = max([0.75 * len(line) + 0.2 * sum(1 for c in line if c.isupper() or c.isdigit())
                       for line in lines] or [0.0])
        return longest * self.text, len(lines) * self.text * 1.7

    def box_size(self, key):
        kind = role(self.diagram, key, self.feeds)
        extra = [u"+ 000 panel(s) below, not shown"] if key in self.collapsed else []
        width, height = self._text_size(self._texts(key) + extra)
        pad = self.text
        symbol = self.sizes.get(kind, (0.0, 0.0))
        return max(width + 2 * pad, symbol[0]), height + 2 * pad + symbol[1]

    def draw(self, only, collapsed):
        self.collapsed = collapsed
        self.measure()
        breaker = self.sizes.get(BREAKER, (0.0, 0.0))
        beside = max([self._text_size(self._feed_texts(f))[0] for k in self.diagram.order
                      for f in self.diagram.nodes[k].feeds] or [0.0])
        gap_x = max(self.text * 3, beside / 2.0)
        gap_y = max(self.text * 14, breaker[1] * 2 + self.text * 10)
        if self.style == sp.LEFT:
            gap_x = max(self.text * 3, breaker[0] - self.text * 5)     # turned breakers side by side
            gap_y = max(gap_y, (beside + breaker[1] + self.text * 3) / 0.75)
        elif self.style == sp.RISER:
            gap_y = max(gap_y, self.text * 16)
        elif self.style == sp.COMPACT:
            gap_y = max(self.text * 9, breaker[1] * 2 + self.text * 6)
        levels = [self._text_size([name])[0] for name in sp.level_heights(self.diagram)]
        plan = sp.layout(self.diagram, self.box_size, gap_x, gap_y, collapsed, only, style=self.style,
                         note=self.text * 7.5, margin=max(levels or [0.0]) + self.text * 2)
        for level, y in plan.bands:
            self.line((0, y), (plan.width, y))
            self.note(0, y - self.text * 2.2, [level])
        busbars = set()
        for edge in plan.edges:
            self._feeder(plan, edge, busbars, breaker)
        for key, box in plan.boxes.items():
            if key in plan.bars:
                self._busbar(plan, key)
            else:
                self._panel(key, box, plan.hidden.get(key))
        if plan.loose:
            self.note(0, plan.loose_top - self.text * 2, [u"NOT CONNECTED"])
        return len(plan.boxes)

    def _feeder(self, plan, edge, busbars, breaker):
        second, color = edge.kind == sp.SECOND, self._color(edge)
        points = edge.points
        for one, two in zip(points, points[1:]):
            mark = tuple(round(v, 2) for v in one + two)
            if mark not in busbars:         # feeders of one panel share the first drop
                busbars.add(mark)
                self.line(one, two, second, color)
        (x1, y1), (x, y) = points[-2:]
        lines = self._feed_texts(self.diagram.nodes[edge.child].feed(edge.slot))
        high, side = len(lines) * self.text * 1.7, edge.side
        if side == "right":                 # on the line, second feeds below it
            start = x1 + self.text * 0.6
            if BREAKER in self.chosen and x - x1 > breaker[1]:
                self.symbol(BREAKER, x1 + breaker[1] / 2.0 + self.text * 0.5, y, turned=True)
                start += breaker[1] + self.text * 0.5
            self.note(start, y + self.text * 0.5 if second else y - high - self.text * 0.3, lines)
            return
        way = 1 if side == "down" else -1
        if BREAKER in self.chosen:
            if abs(y - y1) > breaker[1]:
                self.symbol(BREAKER, x, y1 + way * (breaker[1] / 2.0 + self.text))
        elif self.style == sp.BUSBAR:
            self.cross(x, y1 + way * self.text * 1.2, color)
        self.note(x + breaker[0] / 2.0 + self.text * 0.6,
                  max(y1 + self.text * 0.5, y - high) if way == 1 else y + self.text * 0.5, lines)

    def _busbar(self, plan, key):
        """Busbar style: a panel that feeds others."""
        x, y, width, _ = plan.boxes[key]
        x1, x2, bar = plan.bars[key]
        kind, tall = role(self.diagram, key, self.feeds), 0.0
        if kind in self.chosen:
            tall = self.sizes[kind][1]
            self.symbol(kind, x + width / 2.0, y + tall / 2.0)
        self.line((x1, bar), (x2, bar), weight=BAR_WEIGHT)
        for at, edge in plan.stems.get(key, ()):
            color = self._color(edge)
            top = y if edge.kind == sp.SECOND else y + tall     # the main feeder ends at the symbol
            self.line((at, top), (at, bar), edge.kind == sp.SECOND, color)
            if BREAKER not in self.chosen:
                self.cross(at, bar - self.text * 1.2, color)
        self.note(x + width / 2.0 + self.text, y + tall + self.text * 0.6, self._texts(key))

    def _panel(self, key, box, hidden):
        x, y, width, height = box
        kind = role(self.diagram, key, self.feeds)
        lines = self._texts(key)
        if hidden:
            lines.append(u"+ {} panel(s) below, not shown".format(hidden))
        if kind in self.chosen:
            tall = self.sizes[kind][1]
            self.symbol(kind, x + width / 2.0, y + tall / 2.0)
            self.note(x + self.text, y + tall + self.text * 0.6, lines)
            return
        corners = [(x, y), (x + width, y), (x + width, y + height), (x, y + height), (x, y)]
        for one, two in zip(corners, corners[1:]):
            self.line(one, two)
        self.note(x + self.text, y + self.text * 0.8, lines)


def _choices(doc, settings):
    """(text type, role -> symbol, notes) from the settings."""
    notes, chosen = [], {}
    loaded = symbols(doc)
    for kind, title in ROLES:
        name = settings["symbols"].get(kind)
        if name and name in loaded:
            chosen[kind] = loaded[name]
        elif name:
            notes.append(u"Symbol '{}' is not loaded: {} drawn plain".format(name, title.lower()))
    kinds = text_types(doc)
    text = kinds.get(settings["text_type"]) or kinds.get(default_text(doc))
    if text is None:
        raise DrawError(u"This model has no text type")
    return text, chosen, notes


def in_transaction(doc, name, job):
    """Result of job(). All or nothing: any problem rolls it back and is raised."""
    failures = core.Failures()
    transaction = Transaction(doc, name)
    try:
        transaction.Start()
        options = transaction.GetFailureHandlingOptions()
        options.SetFailuresPreprocessor(failures)
        options.SetClearAfterRollback(True)
        transaction.SetFailureHandlingOptions(options)
        result = job()
        if transaction.Commit() != TransactionStatus.Committed:
            raise DrawError(u"; ".join(failures.errors) or u"Revit rolled the drawing back")
        return result
    except Exception as error:
        if transaction.HasStarted() and not transaction.HasEnded():
            transaction.RollBack()
        if not isinstance(error, DrawError):
            traceback.print_exc()
        raise
    finally:
        transaction.Dispose()


def draw(doc, diagram, settings, only=None, collapsed=()):
    """(view, number of panels, notes) of the SLD drafting view, made or updated."""
    text, chosen, notes = _choices(doc, settings)

    def job():
        view = find_view(doc)
        if view is None:
            view = _new_view(doc, settings["scale"])
        else:
            old = List[ElementId]()
            for uid in _drawn(view):
                element = doc.GetElement(uid)
                if element is not None and element.OwnerViewId == view.Id:
                    old.Add(element.Id)
            if old.Count:
                doc.Delete(old)
        doc.Regenerate()
        drawer = Drawer(doc, view, diagram, text, chosen, settings["style"], settings["colors"])
        count = drawer.draw(only, collapsed)
        _remember(view, drawer.made)
        return view, count, notes
    return in_transaction(doc, "SLD Manager - draw", job)


def draw_pages(doc, diagram, settings, pages, collapsed=()):
    """(new drafting views, number of panels, notes), one view per page. For exports: the
    caller rolls them back."""
    text, chosen, notes = _choices(doc, settings)

    def job():
        views, count = [], 0
        for only in pages:
            view = _new_view(doc, settings["scale"])
            doc.Regenerate()
            drawer = Drawer(doc, view, diagram, text, chosen, settings["style"], settings["colors"])
            count += drawer.draw(only, collapsed)
            views.append(view)
        return views, count, notes
    return in_transaction(doc, "SLD Manager - pages", job)
