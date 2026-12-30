# -*- coding: utf-8 -*-
"""Tag elements (when needed) and arrange their tags along a drawn line.

pyRevit / IronPython 2.7, Revit 2023-2027.
"""

__title__ = "Auto Tag\nArrange"
__author__ = "Mina Nabil Nakhla"
__doc__ = """Tag the selected elements and line their tags up along a line you draw.

Click: select elements and/or tags, then pick the start and end of the alignment line.
A vertical line makes a column of tags; a horizontal one makes a row.
Tags are stacked from the start point at an equal pitch (or spread over the whole
line), all at the same distance from it, and ordered so leaders don't cross.
Elements already tagged in this view reuse their tag instead of getting a new one.

Shift+Click: settings - leader style (straight, or dial angle + shoulder;
90 degrees = orthogonal), tag side, distance from the line, gap, and tag types.
"""

from Autodesk.Revit.DB import (
    CategoryType, FilteredElementCollector, ImportInstance, IndependentTag,
    LeaderEndCondition, LocationCurve, LocationPoint, Reference,
    RevitLinkInstance, SpatialElement, SpatialElementTag, SubTransaction,
    TagMode, TagOrientation, Transaction, TransactionGroup, TransactionStatus,
    ViewType,
)
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.UI.Selection import ISelectionFilter, ObjectType
from Autodesk.Revit.DB import ElementId
from System.Collections.Generic import List
from pyrevit import forms

import autotag_core as core
import autotag_layout as layout


TITLE = core.TITLE
TAG_VIEW_TYPES = (
    ViewType.FloorPlan, ViewType.CeilingPlan, ViewType.EngineeringPlan,
    ViewType.AreaPlan, ViewType.Section, ViewType.Elevation, ViewType.Detail,
    ViewType.ThreeD,
)


# --------------------------------------------------------------------------
# Selection
# --------------------------------------------------------------------------

def view_problem(view):
    if view.ViewType not in TAG_VIEW_TYPES:
        return ("Tags can't be placed in this kind of view ({}). Open a plan, "
                "section, elevation or locked 3D view.".format(view.ViewType))
    if view.ViewType == ViewType.ThreeD and not view.IsLocked:
        return "Lock the 3D view (Save Orientation and Lock View) before tagging in it."
    return None


def rejection_reason(element, view_ids):
    """None if the element can be tagged or arranged here, else a short reason."""
    if element is None:
        return "Element not found."
    if isinstance(element, IndependentTag):
        if core.id_value(element.OwnerViewId) not in view_ids:
            return "This tag belongs to another view."
        return None
    if isinstance(element, (SpatialElement, SpatialElementTag)):
        return "Rooms, spaces and areas (and their tags) aren't supported yet."
    if isinstance(element, RevitLinkInstance):
        return "Elements in linked models aren't supported yet."
    if isinstance(element, ImportInstance):
        return "CAD imports can't be tagged."
    category = element.Category
    if category is None:
        return "Has no category, so it can't be tagged."
    if category.CategoryType != CategoryType.Model:
        return "Not a model element ({}).".format(category.Name)
    if element.ViewSpecific and core.id_value(element.OwnerViewId) not in view_ids:
        return "Belongs to another view."
    return None


class TaggableFilter(ISelectionFilter):
    def __init__(self, view_ids):
        self.view_ids = view_ids

    def AllowElement(self, element):
        try:
            return rejection_reason(element, self.view_ids) is None
        except Exception:
            return False

    def AllowReference(self, reference, position):
        return False


def summarize(rows, limit=8):
    """A few 'ID (Category): reason' lines for a message box."""
    lines = ["{}: {}".format(label, reason) for label, reason in rows[:limit]]
    if len(rows) > limit:
        lines.append("... and {} more.".format(len(rows) - limit))
    return "\n".join(lines)


def select_elements(uidoc, view):
    doc = uidoc.Document
    view_ids = core.owner_view_ids(view)
    chosen = []
    for element_id in uidoc.Selection.GetElementIds():
        element = doc.GetElement(element_id)
        if rejection_reason(element, view_ids) is None:
            chosen.append(element)
    if not chosen:
        references = uidoc.Selection.PickObjects(
            ObjectType.Element, TaggableFilter(view_ids),
            "Select elements and/or tags to arrange, then click Finish",
        )
        chosen = [doc.GetElement(reference.ElementId) for reference in references]
    return chosen


# --------------------------------------------------------------------------
# Anchors (where each leader ends)
# --------------------------------------------------------------------------

def element_anchor(element, view, transform=None):
    """Leader end point for an element: its location, kept inside the crop."""
    def model(point):
        return transform.OfPoint(point) if transform is not None else point

    location = element.Location
    try:
        if isinstance(location, LocationPoint):
            return model(location.Point)
        if isinstance(location, LocationCurve):
            curve = location.Curve
            samples = [model(curve.Evaluate(i / 20.0, True)) for i in range(21)]
            inside = [point for point in samples if core.in_crop(view, point)]
            return inside[len(inside) // 2] if inside else samples[10]
    except Exception:
        pass
    box = None
    if transform is None:
        box = element.get_BoundingBox(view)
    if box is None:
        box = element.get_BoundingBox(None)
    if box is None:
        return None
    return model(box.Min.Add(box.Max).Multiply(0.5))


def tag_anchor(doc, tag, view):
    """(reference, anchor) for an existing tag."""
    references = list(tag.GetTaggedReferences())
    if len(references) != 1:
        raise ValueError("Tags more than one element; arrange it manually.")
    reference = references[0]
    if tag.HasLeader and tag.LeaderEndCondition == LeaderEndCondition.Free:
        return reference, tag.GetLeaderEnd(reference)
    for link_id in tag.GetTaggedElementIds():
        if core.is_valid_id(link_id.HostElementId):
            anchor = element_anchor(doc.GetElement(link_id.HostElementId), view)
        else:
            link = doc.GetElement(link_id.LinkInstanceId)
            linked = link.GetLinkDocument().GetElement(link_id.LinkedElementId)
            anchor = element_anchor(linked, view, link.GetTotalTransform())
        if anchor is not None:
            return reference, anchor
    raise ValueError("Could not find the tagged element's position.")


# --------------------------------------------------------------------------
# Work items
# --------------------------------------------------------------------------

class Item(object):
    def __init__(self, element=None, tag=None):
        self.element = element
        self.tag = tag
        self.reference = None
        self.anchor = None
        self.created = False
        self.width = self.height = 0.0
        self.offset_x = self.offset_y = 0.0

    @property
    def label(self):
        return core.element_label(self.tag if self.tag is not None else self.element)


def existing_tags(doc, view):
    """{element id: [tags in this view that tag only that element]}"""
    result = {}
    for tag in FilteredElementCollector(doc, view.Id).OfClass(IndependentTag):
        try:
            ids = [core.id_value(eid) for eid in tag.GetTaggedLocalElementIds()
                   if core.is_valid_id(eid)]
        except Exception:
            continue
        if len(ids) == 1:
            result.setdefault(ids[0], []).append(tag)
    return result


def collect_items(doc, view, elements, settings):
    tags_by_element = existing_tags(doc, view)
    items, skipped, seen = [], [], set()

    def add_tag(tag):
        key = core.id_value(tag.Id)
        if key in seen:
            return
        seen.add(key)
        try:
            core.check_editable(tag)
            item = Item(tag=tag)
            item.reference, item.anchor = tag_anchor(doc, tag, view)
            items.append(item)
        except Exception as error:
            skipped.append((core.element_label(tag), str(error)))

    for element in elements:
        if isinstance(element, IndependentTag):
            add_tag(element)
            continue
        key = core.id_value(element.Id)
        existing = tags_by_element.get(key)
        if existing:
            for tag in existing:
                add_tag(tag)
            continue
        if key in seen:
            continue
        seen.add(key)
        if not settings["create_tags"]:
            skipped.append((core.element_label(element),
                            "Has no tag in this view, and tagging new elements "
                            "is off in the settings (Shift+Click)."))
            continue
        try:
            item = Item(element=element)
            item.anchor = element_anchor(element, view)
            if item.anchor is None:
                raise ValueError("Could not find the element's position.")
            items.append(item)
        except Exception as error:
            skipped.append((core.element_label(element), str(error)))
    return items, skipped


# --------------------------------------------------------------------------
# Revit edits
# --------------------------------------------------------------------------

def run_in_subtransaction(doc, action):
    """Run action in its own SubTransaction. Returns None or an error message."""
    sub = SubTransaction(doc)
    try:
        if sub.Start() != TransactionStatus.Started:
            raise RuntimeError("Could not start the item transaction.")
        action()
        if sub.Commit() != TransactionStatus.Committed:
            raise RuntimeError("Revit did not accept the change.")
        return None
    except Exception as error:
        if sub.GetStatus() == TransactionStatus.Started:
            sub.RollBack()
        return str(error) or error.__class__.__name__
    finally:
        sub.Dispose()


def create_tag(doc, view, item, type_ids):
    reference = Reference(item.element)
    tag, last_error = None, None
    for mode in (TagMode.TM_ADDBY_CATEGORY, TagMode.TM_ADDBY_MULTICATEGORY):
        try:
            tag = IndependentTag.Create(doc, view.Id, reference, False, mode,
                                        TagOrientation.Horizontal, item.anchor)
        except Exception as error:
            last_error, tag = error, None
        if tag is not None:
            break
    if tag is None:
        raise ValueError("No tag family is loaded for this category ({}).".format(last_error))
    override = type_ids.get(core.id_value(tag.Category.Id))
    if override is not None and core.id_value(override) != core.id_value(tag.GetTypeId()):
        tag.ChangeTypeId(override)
    item.tag = tag
    item.reference = list(tag.GetTaggedReferences())[0]
    item.created = True


def measure_tags(doc, view, items, right, up):
    """Tag size and head offset with the leader hidden, then undo the change.

    Returns [(item, reason)] for tags that could not be measured.
    """
    failures = []
    sub = SubTransaction(doc)
    sub.Start()
    try:
        for item in items:
            try:
                if item.tag.HasLeader:
                    item.tag.HasLeader = False
            except Exception:
                pass
        doc.Regenerate()
        for item in items:
            box = item.tag.get_BoundingBox(view)
            if box is None:
                failures.append((item, "Revit returned no size for this tag."))
                continue
            xs, ys = [], []
            for corner in core.box_corners(box):
                xs.append(corner.DotProduct(right))
                ys.append(corner.DotProduct(up))
            item.width = max(xs) - min(xs)
            item.height = max(ys) - min(ys)
            head = item.tag.TagHeadPosition
            item.offset_x = head.DotProduct(right) - (max(xs) + min(xs)) / 2.0
            item.offset_y = head.DotProduct(up) - (max(ys) + min(ys)) / 2.0
    finally:
        if sub.GetStatus() == TransactionStatus.Started:
            sub.RollBack()
        sub.Dispose()
    return failures


def apply_plan(doc, item, plan, to_model):
    tag = item.tag
    if not tag.HasLeader:
        tag.HasLeader = True
    if tag.LeaderEndCondition != LeaderEndCondition.Free:
        tag.LeaderEndCondition = LeaderEndCondition.Free
    doc.Regenerate()
    centre_x, centre_y = plan["centre"]
    tag.TagHeadPosition = to_model(centre_x + item.offset_x, centre_y + item.offset_y)
    tag.SetLeaderEnd(item.reference, to_model(*plan["end"]))
    tag.SetLeaderElbow(item.reference, to_model(*plan["elbow"]))
    doc.Regenerate()


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------

def main():
    uidoc = __revit__.ActiveUIDocument
    if uidoc is None:
        return
    doc, view = uidoc.Document, uidoc.ActiveView
    if doc.IsReadOnly:
        forms.alert("The document is read-only.", title=TITLE)
        return
    problem = view_problem(view)
    if problem:
        forms.alert(problem, title=TITLE)
        return

    settings = core.load_settings()
    try:
        elements = select_elements(uidoc, view)
    except OperationCanceledException:
        return
    if not elements:
        return
    items, failures = collect_items(doc, view, elements, settings)
    if not items:
        forms.alert("Nothing to tag or arrange.\n\n" + summarize(failures), title=TITLE)
        return

    scale = view.Scale if view.Scale > 0 else 1
    shoulder = core.paper_mm_to_feet(settings["shoulder_mm"], scale)
    gap = core.paper_mm_to_feet(settings["gap_mm"], scale)
    line_offset = core.paper_mm_to_feet(settings["offset_mm"], scale)
    fixed_pitch = core.paper_mm_to_feet(settings["pitch_mm"], scale)
    right = view.RightDirection.Normalize()
    up = view.UpDirection.Normalize()

    arranged, adjusted, created, crossings = [], 0, 0, 0
    group = TransactionGroup(doc, TITLE)
    group.Start()
    try:
        temp_plane = core.ensure_view_sketch_plane(doc, view, items[0].anchor)
        start = uidoc.Selection.PickPoint("Pick the start of the alignment line")
        guide_ids, guide_error = core.draw_guides(doc, view, start)
        uidoc.RefreshActiveView()
        end = uidoc.Selection.PickPoint(
            "Pick the end of the alignment line (vertical = column, horizontal = row)")

        delta = core.flatten(end.Subtract(start), view)
        dx, dy = delta.DotProduct(right), delta.DotProduct(up)
        if (dx * dx + dy * dy) ** 0.5 < core.TOLERANCE:
            group.RollBack()
            forms.alert("The two points are the same. Draw a line.", title=TITLE)
            return

        def to_model(x, y):
            return start.Add(right.Multiply(x)).Add(up.Multiply(y))

        transaction = Transaction(doc, TITLE)
        transaction.Start()
        try:
            for element_id in guide_ids + ([temp_plane] if temp_plane else []):
                try:
                    doc.Delete(element_id)
                except Exception:
                    pass

            type_ids = core.resolve_tag_types(doc, settings["tag_types"])
            ready = []
            for item in items:
                if item.tag is not None:
                    ready.append(item)
                    continue
                error = run_in_subtransaction(
                    doc, lambda: create_tag(doc, view, item, type_ids))
                if error:
                    failures.append((item.label, "Could not tag: " + error))
                else:
                    created += 1
                    ready.append(item)

            for item, reason in measure_tags(doc, view, ready, right, up):
                failures.append((item.label, reason))
                ready.remove(item)

            entries = []
            for item in ready:
                relative = item.anchor.Subtract(start)
                entries.append({
                    "x": relative.DotProduct(right), "y": relative.DotProduct(up),
                    "w": item.width, "h": item.height,
                })
            plans, info = layout.plan(
                entries, dx, dy, settings["angle"], style=settings["leader_style"],
                align=settings["align"], offset=line_offset, gap=gap,
                shoulder=shoulder, fill=settings["fill_line"], pitch=fixed_pitch)
            crossings = info["crossings"]

            for item, plan in zip(ready, plans):
                if not plan["ok"]:
                    failures.append((item.label, plan["reason"]))
                    continue
                error = run_in_subtransaction(
                    doc, lambda: apply_plan(doc, item, plan, to_model))
                if error:
                    failures.append((item.label, "Could not arrange: " + error))
                else:
                    arranged.append(item)
                    if plan["adjusted"]:
                        adjusted += 1

            if not arranged:
                transaction.RollBack()
                group.RollBack()
                forms.alert("No tags could be arranged.\n\n" + summarize(failures),
                            title=TITLE, warn_icon=True)
                return
            transaction.Commit()
        except Exception:
            if transaction.HasStarted() and not transaction.HasEnded():
                transaction.RollBack()
            raise
        group.Assimilate()
    except OperationCanceledException:
        if group.HasStarted() and not group.HasEnded():
            group.RollBack()
        return
    except Exception as error:
        if group.HasStarted() and not group.HasEnded():
            group.RollBack()
        forms.alert("Could not complete:\n\n{}".format(error), title=TITLE, warn_icon=True)
        return

    selection = List[ElementId]()
    for item in arranged:
        selection.Add(item.tag.Id)
    uidoc.Selection.SetElementIds(selection)

    if failures or adjusted or crossings:
        lines = ["Arranged {} tags ({} new).".format(len(arranged), created)]
        if adjusted:
            lines.append("{} leaders could not keep the exact angle without crossing "
                         "another tag, so their angle was adjusted.".format(adjusted))
        if crossings:
            lines.append("{} leader crossings could not be avoided. A vertical line (column "
                         "of tags) with all elements on one side gives the cleanest result."
                         .format(crossings))
        if failures:
            lines.append("{} items were skipped:\n{}".format(len(failures), summarize(failures)))
        forms.alert("\n\n".join(lines), title=TITLE)


if __name__ == "__main__":
    main()
