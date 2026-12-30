# -*- coding: utf-8 -*-
"""Core logic for the Flip Work Plane button.

For every family instance Revit allows to flip: set IsWorkPlaneFlipped,
then make sure the insertion point did not move. Each element runs in its
own SubTransaction, so one failure never affects the others.

pyRevit / IronPython 2.7 & CPython 3, Revit 2023-2027.
"""

# IMPORTS
import traceback

from Autodesk.Revit.DB import (
    CheckoutStatus, ElementId, ElementTransformUtils, FamilyInstance,
    LocationCurve, LocationPoint, SubTransaction, WorksharingUtils,
)

# VARIABLES
TITLE = "Flip Work Plane"
FT_TO_MM = 304.8
POS_TOL_FT = 0.5 / FT_TO_MM        # allowed position drift after the flip

MODE_TOGGLE = "Toggle each element"
MODE_FLIPPED = "Set all flipped"
MODE_UNFLIPPED = "Set all unflipped"
MODES = [MODE_TOGGLE, MODE_FLIPPED, MODE_UNFLIPPED]


# FUNCTIONS
class FlipError(Exception):
    """The flip was refused or could not be kept in place."""


class Report(object):
    def __init__(self):
        self.changed = []          # element ids
        self.already = 0
        self.not_flippable = 0
        self.moved_back = 0
        self.skipped = []          # text
        self.errors = []           # text
        self.disconnected = []     # text
        self.traces = []           # full tracebacks for the log


def describe(element):
    try:
        name = element.Name
    except Exception:
        name = ""
    category = element.Category.Name if element.Category else "Element"
    return u"{} [{}]".format(u"{} {}".format(category, name).strip(), element.Id)


def can_flip(element):
    return isinstance(element, FamilyInstance) and bool(element.CanFlipWorkPlane)


def target_state(current, mode):
    if mode == MODE_TOGGLE:
        return not current
    if mode == MODE_FLIPPED:
        return True
    if mode == MODE_UNFLIPPED:
        return False
    raise ValueError("Unknown mode: {}".format(mode))


def anchor_point(element):
    """Insertion point, or the midpoint of a line-based family. None if neither."""
    location = element.Location
    if isinstance(location, LocationPoint):
        return location.Point
    if isinstance(location, LocationCurve):
        return location.Curve.Evaluate(0.5, True)
    return None


def connected_count(element):
    """Number of connected MEP connectors, or None when not applicable."""
    try:
        model = element.MEPModel
        manager = model.ConnectorManager if model is not None else None
        if manager is None:
            return None
        return len([c for c in manager.Connectors if c.IsConnected])
    except Exception:      # some connector types do not support IsConnected
        return None


def skip_reason(doc, element):
    """Why a flippable element must be left alone, or None."""
    if element.Pinned:
        return "pinned"
    if element.GroupId is not None and not element.GroupId.Equals(ElementId.InvalidElementId):
        return "inside a group"
    if element.SuperComponent is not None:
        return "nested in another family (flip the parent)"
    if doc.IsWorkshared:
        status = WorksharingUtils.GetCheckoutStatus(doc, element.Id)
        if status == CheckoutStatus.OwnedByOtherUser:
            return "owned by another user"
    return None


def _flip_in_place(doc, element, target):
    """Flip and restore the position. Returns True if it had to be moved back."""
    before = anchor_point(element)
    element.IsWorkPlaneFlipped = target
    doc.Regenerate()

    moved_back = False
    if before is not None:
        after = anchor_point(element)
        if after is None:
            raise FlipError("lost its location")
        if after.DistanceTo(before) > POS_TOL_FT:
            ElementTransformUtils.MoveElement(doc, element.Id, before - after)
            doc.Regenerate()
            drift = anchor_point(element).DistanceTo(before)
            if drift > POS_TOL_FT:
                raise FlipError("would move {:.0f} mm, left unchanged".format(
                    drift * FT_TO_MM))
            moved_back = True

    if element.IsWorkPlaneFlipped != target:
        raise FlipError("Revit did not keep the flip, left unchanged")
    return moved_back


def flip_one(doc, element, mode, report):
    if not can_flip(element):
        report.not_flippable += 1
        return
    reason = skip_reason(doc, element)
    if reason:
        report.skipped.append(u"{} - {}".format(describe(element), reason))
        return
    current = element.IsWorkPlaneFlipped
    target = target_state(current, mode)
    if target == current:
        report.already += 1
        return

    links_before = connected_count(element)
    sub = SubTransaction(doc)
    sub.Start()
    try:
        moved_back = _flip_in_place(doc, element, target)
        sub.Commit()
    except Exception:
        if sub.HasStarted() and not sub.HasEnded():
            sub.RollBack()
        raise

    report.changed.append(element.Id)
    if moved_back:
        report.moved_back += 1
    links_after = connected_count(element)
    if links_before is not None and links_after is not None and links_after < links_before:
        report.disconnected.append(describe(element))


def flip_all(doc, elements, mode):
    report = Report()
    for element in elements:
        try:
            flip_one(doc, element, mode, report)
        except Exception as error:
            report.errors.append(u"{} - {}".format(describe(element), error))
            if not isinstance(error, FlipError):
                report.traces.append(traceback.format_exc())
    return report
