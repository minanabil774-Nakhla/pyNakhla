# -*- coding: utf-8 -*-
"""Move matching grips on tags and text notes with orthogonal snapping guides.

pyRevit / IronPython 2.7.
"""

__title__ = "Multi Drag\nTags + Text"
__author__ = "Mina Nabil Nakhla"
__doc__ = """Select tags and/or text notes, choose a grip, then pick two points.
The same displacement is applied to every supported annotation.

After picking the base point, temporary orthogonal dashed guide lines are drawn
so you can snap and align horizontally or vertically. With "Orthogonal lock"
on (default) the move is forced horizontal or vertical; turn it off for a free move.

Text / Tag Head: move text, keeping editable leader ends and bends fixed.
End: move all visible, editable leader arrowheads.
Corner: move existing leader elbows (arc control points for curved text leaders).
Head + Corner: move text and existing bends together, keeping leader ends fixed.

Attached tag ends must be changed to Free manually before using End.
Pinned, grouped, orphaned, and unsupported annotations are skipped and reported.
"""

import math

from Autodesk.Revit.DB import (
    BuiltInCategory, ElementId, GraphicsStyleType, IndependentTag, Line,
    LinePatternElement, Plane, SketchPlane, SpatialElementTag, TextNote,
    LeaderEndCondition, LeaderShape, SubTransaction, Transaction,
    TransactionGroup, TransactionStatus, View3D, ViewType, XYZ,
)
from Autodesk.Revit.Exceptions import (
    OperationCanceledException, RegenerationFailedException,
)
from Autodesk.Revit.UI.Selection import (
    ISelectionFilter, ObjectType,
)
from System.Collections.Generic import List
from pyrevit import forms, script


TITLE = "Multi Drag Tags + Text"
TEXT = "Text / Tag Head"
END = "End"
CORNER = "Corner / Elbow"
HEAD_AND_CORNER = "Head + Corner"
ORTHO_SWITCH = "Orthogonal lock"
# Preferred dashed line styles (English names); any non-solid style is the fallback.
DASHED_STYLE_NAMES = ["<Hidden>", "<Overhead>", "<Centerline>", "<Dashed>"]
TOLERANCE = 1e-6  # Internal feet; numerical position check.


def id_value(value):
    if hasattr(value, "Id"):
        value = value.Id
    if hasattr(value, "Value"):
        return int(value.Value)
    return int(value.IntegerValue)


def owner_view_ids(view):
    """Views whose annotations may be edited from the active view.

    Annotations placed in a dependent view are owned by its primary view,
    so the primary view's id is accepted too.
    """
    ids = set([id_value(view.Id)])
    try:
        primary = view.GetPrimaryViewId()
        if primary is not None and id_value(primary) != id_value(ElementId.InvalidElementId):
            ids.add(id_value(primary))
    except Exception:
        pass
    return ids


def rejection_reason(element, view_ids):
    """Return None if the element is supported, else a short reason."""
    if element is None:
        return "Element not found."
    if not isinstance(element, (IndependentTag, SpatialElementTag, TextNote)):
        return "Not a tag or text note (it is a {}). Labels built into a family's symbol are part of the family, not tags.".format(
            element.GetType().Name)
    try:
        owner = id_value(element.OwnerViewId)
    except Exception:
        return "Could not read the owner view."
    if owner not in view_ids:
        return "Belongs to another view (view id {}).".format(owner)
    return None


def supported(element, view_ids):
    try:
        return rejection_reason(element, view_ids) is None
    except Exception:
        return False


def id_collection(elements):
    result = List[ElementId]()
    for element in elements:
        result.Add(element.Id)
    return result


class AnnotationFilter(ISelectionFilter):
    def __init__(self, view_ids):
        self.view_ids = view_ids

    def AllowElement(self, element):
        return supported(element, self.view_ids)

    def AllowReference(self, reference, position):
        return False


def element_label(element):
    try:
        category = element.Category.Name if element.Category else "-"
    except Exception:
        category = "-"
    return "{} ({})".format(id_value(element.Id), category)


def report_rejected(rejected):
    if not rejected:
        return
    output = script.get_output()
    output.print_table(
        table_data=[[label, reason] for label, reason in rejected],
        columns=["Element", "Why it was not selected"], title=TITLE,
    )


def select_annotations(uidoc, view):
    doc = uidoc.Document
    view_ids = owner_view_ids(view)
    preselected = [doc.GetElement(eid) for eid in uidoc.Selection.GetElementIds()]
    elements, rejected = [], []
    for element in preselected:
        reason = rejection_reason(element, view_ids) if element is not None else "Element not found."
        if reason is None:
            elements.append(element)
        elif element is not None:
            rejected.append((element_label(element), reason))
    report_rejected(rejected)

    if not elements:
        references = uidoc.Selection.PickObjects(
            ObjectType.Element, AnnotationFilter(view_ids),
            "Select tags and text notes, then click Finish",
        )
        elements = [doc.GetElement(ref.ElementId) for ref in references]
    unique = []
    seen = set()
    for element in elements:
        if supported(element, view_ids) and id_value(element.Id) not in seen:
            seen.add(id_value(element.Id))
            unique.append(element)
    if unique:
        uidoc.Selection.SetElementIds(id_collection(unique))
    return unique


def view_displacement(base, destination, normal):
    delta = destination.Subtract(base)
    normal = normal.Normalize()
    return delta.Subtract(normal.Multiply(delta.DotProduct(normal)))


def pick_point(uidoc, prompt):
    """Pick a point using standard Revit user snapping (no forced override flags)."""
    return uidoc.Selection.PickPoint(prompt)


def ensure_view_sketch_plane(doc, view, elements=None):
    """Ensure the active view has an active SketchPlane for PickPoint and model curves.

    Returns the created SketchPlane ElementId if a temporary one was created, else None.
    """
    try:
        if view.SketchPlane is not None:
            return None
    except Exception:
        return None

    t_plane = Transaction(doc, "Ensure Work Plane")
    try:
        t_plane.Start()
        normal = view.ViewDirection
        if normal is None or normal.GetLength() < 1e-9:
            normal = XYZ(0, 0, 1)
        else:
            normal = normal.Normalize()

        origin = None
        if elements:
            for elem in elements:
                try:
                    origin = head_position(elem)
                    if origin is not None:
                        break
                except Exception:
                    pass

        if origin is None:
            try:
                origin = view.Origin
            except Exception:
                origin = None

        if origin is None:
            origin = XYZ.Zero

        plane = Plane.CreateByNormalAndOrigin(normal, origin)
        sp = SketchPlane.Create(doc, plane)
        view.SketchPlane = sp
        t_plane.Commit()
        return sp.Id
    except Exception:
        if t_plane.HasStarted() and not t_plane.HasEnded():
            t_plane.RollBack()
        return None


def apply_orthogonal_snap(delta, view):
    """Snap displacement strictly to the dominant orthogonal axis (horizontal or vertical) of the view."""
    right = view.RightDirection.Normalize()
    up = view.UpDirection.Normalize()

    dx = delta.DotProduct(right)
    dy = delta.DotProduct(up)
    total_len = math.sqrt(dx * dx + dy * dy)
    if total_len < TOLERANCE:
        return delta

    if abs(dx) >= abs(dy):
        return right.Multiply(dx)
    else:
        return up.Multiply(dy)


def get_guide_length(view):
    """Compute a generous length for the guide lines based on view crop or default."""
    try:
        crop = view.CropBox
        if crop:
            diag = crop.Min.DistanceTo(crop.Max)
            if diag > 1.0:
                return max(500.0, diag * 2.0)
    except Exception:
        pass
    return 1000.0


def project_to_plane(point, plane):
    """Project a point onto a plane along the plane normal."""
    normal = plane.Normal.Normalize()
    offset = point.Subtract(plane.Origin).DotProduct(normal)
    return point.Subtract(normal.Multiply(offset))


def find_dashed_style(doc):
    """Return a GraphicsStyle for a dashed line style, or None.

    Tries the standard English names first, then any line style whose
    projection pattern is not solid (covers localized Revit versions).
    """
    try:
        lines_cat = doc.Settings.Categories.get_Item(BuiltInCategory.OST_Lines)
        subcats = lines_cat.SubCategories
    except Exception:
        return None

    for name in DASHED_STYLE_NAMES:
        try:
            if subcats.Contains(name):
                style = subcats.get_Item(name).GetGraphicsStyle(GraphicsStyleType.Projection)
                if style is not None:
                    return style
        except Exception:
            pass

    try:
        solid_id = id_value(LinePatternElement.GetSolidPatternId())
    except Exception:
        solid_id = None
    for subcat in subcats:
        try:
            pattern_id = subcat.GetLinePatternId(GraphicsStyleType.Projection)
            if pattern_id is None or id_value(pattern_id) in (solid_id, -1):
                continue
            style = subcat.GetGraphicsStyle(GraphicsStyleType.Projection)
            if style is not None:
                return style
        except Exception:
            pass
    return None


def make_guide_lines(view, base, length):
    right = view.RightDirection.Normalize()
    up = view.UpDirection.Normalize()
    line_h = Line.CreateBound(
        base.Subtract(right.Multiply(length)), base.Add(right.Multiply(length)))
    line_v = Line.CreateBound(
        base.Subtract(up.Multiply(length)), base.Add(up.Multiply(length)))
    return line_h, line_v


def create_guide_curves(doc, view, base):
    """Draw temporary orthogonal dashed guide lines through the base point.

    Returns (created_ids, error_message_or_None).
    """
    created_ids = []
    length = get_guide_length(view)
    is_3d = isinstance(view, View3D) or view.ViewType == ViewType.ThreeD

    try:
        sp = view.SketchPlane
    except Exception:
        sp = None

    candidates = [base]
    if sp is not None:
        try:
            projected = project_to_plane(base, sp.GetPlane())
            if projected.DistanceTo(base) > TOLERANCE:
                candidates.append(projected)
        except Exception:
            pass

    last_error = None
    for point in candidates:
        try:
            line_h, line_v = make_guide_lines(view, point, length)
            if is_3d:
                if sp is None:
                    return [], "3D view has no work plane for guide lines."
                c_h = doc.Create.NewModelCurve(line_h, sp)
                c_v = doc.Create.NewModelCurve(line_v, sp)
            else:
                c_h = doc.Create.NewDetailCurve(view, line_h)
                c_v = doc.Create.NewDetailCurve(view, line_v)
            created_ids = [c_h.Id, c_v.Id]
            last_error = None
            break
        except Exception as error:
            last_error = str(error)

    if not created_ids:
        return [], last_error or "Revit could not create guide lines in this view."

    style = find_dashed_style(doc)
    if style is not None:
        for cid in created_ids:
            try:
                doc.GetElement(cid).LineStyle = style
            except Exception:
                pass

    return created_ids, None


def check_editable(element):
    if element.Pinned:
        raise ValueError("Pinned. Unpin this annotation first.")
    if id_value(element.GroupId) != id_value(ElementId.InvalidElementId):
        raise ValueError("In a group. Edit the group separately.")
    if getattr(element, "IsOrphaned", False):
        raise ValueError("The tag is orphaned; restore its reference first.")
    if isinstance(element, IndependentTag):
        mra = element.MultiReferenceAnnotationId
        if id_value(mra) != id_value(ElementId.InvalidElementId):
            raise ValueError("Controlled by a multi-reference annotation.")


def leader_snapshot(element):
    """Return (handle, end-or-None, elbow-or-None) before any mutations.

    Independent-tag handles are host References, including linked references.
    Text-note handles are Leader objects. Spatial tags use one None handle.
    Straight leaders have no elbow entry and are never converted to bends.
    """
    result = []
    if isinstance(element, TextNote):
        for leader in element.GetLeaders():
            elbow = None
            if leader.LeaderShape != LeaderShape.Straight:
                elbow = leader.Elbow
            result.append((leader, leader.End, elbow))
    elif isinstance(element, IndependentTag):
        if element.HasLeader:
            free = element.LeaderEndCondition == LeaderEndCondition.Free
            for reference in element.GetTaggedReferences():
                if not element.IsLeaderVisible(reference):
                    continue
                end = element.GetLeaderEnd(reference) if free else None
                elbow = None
                if element.HasLeaderElbow(reference):
                    elbow = element.GetLeaderElbow(reference)
                result.append((reference, end, elbow))
    elif element.HasLeader:
        elbow = element.LeaderElbow if element.HasElbow else None
        result.append((None, element.LeaderEnd, elbow))
    return result


def head_position(element):
    if isinstance(element, TextNote):
        return element.Coord
    return element.TagHeadPosition


def set_head(element, position):
    if isinstance(element, TextNote):
        element.Coord = position
    else:
        element.TagHeadPosition = position


def leader_point(element, handle, grip):
    if isinstance(element, TextNote):
        return handle.End if grip == END else handle.Elbow
    if isinstance(element, IndependentTag):
        if grip == END:
            return element.GetLeaderEnd(handle)
        return element.GetLeaderElbow(handle)
    return element.LeaderEnd if grip == END else element.LeaderElbow


def set_leader_point(element, handle, grip, position):
    if isinstance(element, TextNote):
        if grip == END:
            handle.End = position
        else:
            handle.Elbow = position
    elif isinstance(element, IndependentTag):
        if grip == END:
            element.SetLeaderEnd(handle, position)
        else:
            element.SetLeaderElbow(handle, position)
    elif grip == END:
        element.LeaderEnd = position
    else:
        element.LeaderElbow = position


def require_close(actual, expected):
    if actual.DistanceTo(expected) > TOLERANCE:
        raise ValueError("Revit constrained the grip position. This item was rolled back.")


def move_grip(doc, element, grip, delta):
    check_editable(element)
    leaders = leader_snapshot(element)
    if grip not in (TEXT, HEAD_AND_CORNER) and not leaders:
        raise ValueError("No visible leader for the chosen grip.")
    if grip == END and any(end is None for _, end, _ in leaders):
        raise ValueError("Attached leader end. Set Leader End to Free, then retry.")
    if grip == CORNER and not any(elbow is not None for _, _, elbow in leaders):
        raise ValueError("No existing elbow. Straight leaders have no corner to move.")

    old_head = head_position(element)
    target_head = old_head.Add(delta) if grip in (TEXT, HEAD_AND_CORNER) else old_head
    targets = []
    for handle, end, elbow in leaders:
        target_end = end.Add(delta) if grip == END and end is not None else end
        target_elbow = (
            elbow.Add(delta)
            if grip in (CORNER, HEAD_AND_CORNER) and elbow is not None
            else elbow
        )
        targets.append((handle, target_end, target_elbow))

    if grip in (TEXT, HEAD_AND_CORNER):
        set_head(element, target_head)
        doc.Regenerate()

    # Restore nonselected grips too, since moving a head/end can move its bend.
    for handle, end, _ in targets:
        if end is not None:
            set_leader_point(element, handle, END, end)
    doc.Regenerate()
    for handle, _, elbow in targets:
        if elbow is not None:
            set_leader_point(element, handle, CORNER, elbow)
    doc.Regenerate()
    require_close(head_position(element), target_head)
    for handle, end, elbow in targets:
        if end is not None:
            require_close(leader_point(element, handle, END), end)
        if elbow is not None:
            require_close(leader_point(element, handle, CORNER), elbow)
        elif isinstance(element, TextNote) and handle.LeaderShape != LeaderShape.Straight:
            raise ValueError("Revit changed a straight leader's shape. Item rolled back.")


def apply_moves_to_elements(doc, elements, grip, delta):
    moved, failures = [], []
    for element in elements:
        sub = SubTransaction(doc)
        try:
            if sub.Start() != TransactionStatus.Started:
                raise RuntimeError("Could not start the item transaction.")
            move_grip(doc, element, grip, delta)
            if sub.Commit() != TransactionStatus.Committed:
                raise RuntimeError("Revit did not commit the item.")
            moved.append(element)
        except RegenerationFailedException:
            if sub.GetStatus() == TransactionStatus.Started:
                sub.RollBack()
            raise
        except Exception as error:
            if sub.GetStatus() == TransactionStatus.Started:
                sub.RollBack()
            failures.append((id_value(element.Id), str(error)))
        finally:
            sub.Dispose()
    return moved, failures


def choose_grip(count):
    """Show the grip picker with an Orthogonal lock switch.

    Returns (grip, ortho_lock) or (None, None) when cancelled.
    """
    result = forms.CommandSwitchWindow.show(
        [TEXT, END, CORNER, HEAD_AND_CORNER],
        switches={ORTHO_SWITCH: True},
        message=(
            "Choose the grip to move on {} annotations.\n\n"
            "Text / Tag Head: move text; keep editable leader ends/bends fixed.\n"
            "End: move all visible free leader ends.\n"
            "Corner / Elbow: move all existing bends / arc control points.\n"
            "Head + Corner: move text and existing bends together; keep leader ends fixed.\n\n"
            "Orthogonal lock ON: the move is forced horizontal or vertical.\n"
            "Orthogonal lock OFF: free move; guides are still shown for alignment.\n\n"
            "Attached tag ends are skipped in End mode.\n"
            "The leader start at the text follows Revit's attachment rules."
        ).format(count),
    )
    if not result:
        return None, None
    if isinstance(result, tuple):
        grip, switches = result
    else:
        grip, switches = result, {}
    if not grip:
        return None, None
    ortho = True
    if switches and ORTHO_SWITCH in switches:
        ortho = bool(switches[ORTHO_SWITCH])
    return grip, ortho


def report_guide_problem(message):
    output = script.get_output()
    output.print_md(
        "**{}:** temporary guide lines could not be drawn, so the "
        "destination was picked without them.\n\nRevit said: `{}`".format(TITLE, message)
    )


def main():
    uidoc = __revit__.ActiveUIDocument
    if uidoc is None:
        return
    doc, view = uidoc.Document, uidoc.ActiveView
    if doc.IsReadOnly:
        forms.alert("The document is read-only.", title=TITLE)
        return
    try:
        elements = select_annotations(uidoc, view)
        if not elements:
            return
        grip, ortho = choose_grip(len(elements))
        if grip is None:
            return
    except OperationCanceledException:
        return
    except Exception as error:
        forms.alert(
            "Could not select annotations:\n\n{}".format(error),
            title=TITLE, warn_icon=True,
        )
        return

    moved, failures = [], []
    guide_error = None

    # One transaction group: work plane, temporary guides and the move undo as one step.
    tg = TransactionGroup(doc, "Multi Drag Tags + Text - " + grip)
    tg.Start()
    temp_sp_id = None
    guide_ids = []
    try:
        temp_sp_id = ensure_view_sketch_plane(doc, view, elements)

        base = pick_point(uidoc, "Pick base point for multi-drag")

        t_guide = Transaction(doc, "Temporary Orthogonal Guides")
        t_guide.Start()
        try:
            guide_ids, guide_error = create_guide_curves(doc, view, base)
            t_guide.Commit()
            uidoc.RefreshActiveView()
        except Exception as error:
            guide_error = str(error)
            if t_guide.HasStarted() and not t_guide.HasEnded():
                t_guide.RollBack()

        if guide_error:
            report_guide_problem(guide_error)

        prompt = "Pick destination point"
        prompt += " (locked horizontal/vertical)" if ortho else " (free move)"
        destination = pick_point(uidoc, prompt)

        # Move elements and clean up guides & temporary sketch plane in one transaction.
        t_move = Transaction(doc, "Multi Drag Tags + Text - " + grip)
        t_move.Start()
        try:
            delta = view_displacement(base, destination, view.ViewDirection)
            if ortho:
                delta = apply_orthogonal_snap(delta, view)

            if delta.GetLength() < TOLERANCE:
                t_move.RollBack()
                tg.RollBack()
                forms.alert("The picked points have no displacement in this view.", title=TITLE)
                return

            moved, failures = apply_moves_to_elements(doc, elements, grip, delta)

            if not moved:
                t_move.RollBack()
                tg.RollBack()
                details = "\n".join("ID {}: {}".format(eid, reason)
                                    for eid, reason in failures[:8])
                forms.alert("No annotations could be moved.\n\n{}".format(details),
                            title=TITLE, warn_icon=True)
                return

            for gid in guide_ids:
                try:
                    doc.Delete(gid)
                except Exception:
                    pass

            if temp_sp_id:
                try:
                    doc.Delete(temp_sp_id)
                except Exception:
                    pass

            t_move.Commit()
            tg.Assimilate()

        except Exception:
            if t_move.HasStarted() and not t_move.HasEnded():
                t_move.RollBack()
            raise

    except OperationCanceledException:
        if tg.HasStarted() and not tg.HasEnded():
            tg.RollBack()
        return
    except Exception as error:
        if tg.HasStarted() and not tg.HasEnded():
            tg.RollBack()
        forms.alert("Could not complete drag operation:\n\n{}".format(error),
                    title=TITLE, warn_icon=True)
        return

    if moved:
        uidoc.Selection.SetElementIds(id_collection(moved))
        uidoc.RefreshActiveView()

    if failures:
        output = script.get_output()
        output.print_table(
            table_data=[[eid, reason] for eid, reason in failures],
            columns=["Element ID", "Skipped reason"], title=TITLE,
        )
        details = "\n".join("ID {}: {}".format(eid, reason)
                            for eid, reason in failures[:8])
        if len(failures) > 8:
            details += "\nSee the output window for all skipped items."
        forms.alert("Moved {} of {} annotations.\n\n{}".format(
            len(moved), len(elements), details), title=TITLE, warn_icon=True)


if __name__ == "__main__":
    main()
