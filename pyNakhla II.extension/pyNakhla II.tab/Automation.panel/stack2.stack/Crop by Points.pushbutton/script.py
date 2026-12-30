# -*- coding: utf-8 -*-
"""Set the active view's crop from picked points.

pyRevit / IronPython 2.7 & CPython 3, Revit 2023-2027.
"""

__title__ = "Crop by\nPoints"
__author__ = "Mina Nabil Nakhla"
__doc__ = """Crop the active view to a rectangle picked on screen.

2 points: pick two opposite corners. The rectangle follows the view's
current crop orientation.

4 points: rotated rectangle. Points 1 -> 2 set the angle. Dashed guide lines
are drawn after each pick (parallel and perpendicular to that edge) so you can
snap the next point on their intersections. The crop becomes the smallest
rectangle at that angle holding all 4 points, and the crop box itself is
rotated to that angle (plan views only).

A scope box or non-rectangular crop on the view is removed. Esc cancels with
no changes; the whole operation is one Undo.
"""

from Autodesk.Revit.DB import Transaction, TransactionGroup
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.UI.Selection import ObjectSnapTypes
from pyrevit import forms

import crop_points_core as core


TITLE = core.TITLE
TWO_POINTS = "2 points (rectangle)"
FOUR_POINTS = "4 points (rotated rectangle)"


def snap_types():
    try:
        return (ObjectSnapTypes.Endpoints | ObjectSnapTypes.Midpoints
                | ObjectSnapTypes.Intersections | ObjectSnapTypes.Perpendicular
                | ObjectSnapTypes.Nearest | ObjectSnapTypes.Points)
    except Exception:
        return None


SNAPS = snap_types()


def pick(uidoc, prompt):
    if SNAPS is not None:
        try:
            return uidoc.Selection.PickPoint(SNAPS, prompt)
        except OperationCanceledException:
            raise
        except Exception:
            pass
    return uidoc.Selection.PickPoint(prompt)


class Guides(object):
    """Temporary dashed detail lines, redrawn between picks."""

    def __init__(self, doc, uidoc, view):
        self.doc, self.uidoc, self.view = doc, uidoc, view
        self.ids = []
        self.style = core.find_dashed_style(doc)

    def show(self, guides):
        transaction = Transaction(self.doc, "Crop guides")
        transaction.Start()
        try:
            core.delete_ids(self.doc, self.ids)
            self.ids = core.draw_guides(self.doc, self.view, guides, self.style)
            transaction.Commit()
        except Exception:
            if transaction.HasStarted() and not transaction.HasEnded():
                transaction.RollBack()
            self.ids = []
        try:
            self.uidoc.RefreshActiveView()
        except Exception:
            pass


def pick_points(uidoc, view, mode, guides):
    box = view.CropBox.Transform
    first = pick(uidoc, "Crop: pick point 1")
    guides.show([(first, box.BasisX), (first, box.BasisY)])
    if mode == TWO_POINTS:
        return [first, pick(uidoc, "Crop: pick the opposite corner")]

    second = pick(uidoc, "Crop: pick point 2 (sets the rectangle's angle)")
    u, v = core.edge_axes(view, first, second)
    edge = [(first, u), (first, v), (second, v)]
    guides.show(edge)
    third = pick(uidoc, "Crop: pick point 3 (snap to a perpendicular guide)")
    guides.show(edge + [(third, u)])
    fourth = pick(uidoc, "Crop: pick point 4 (snap to the guide intersection)")
    return [first, second, third, fourth]


def main():
    uidoc = __revit__.ActiveUIDocument
    if uidoc is None:
        return
    doc, view = uidoc.Document, uidoc.ActiveView
    if doc.IsReadOnly:
        forms.alert("The document is read-only.", title=TITLE)
        return
    problem = core.view_problem(view)
    if problem:
        forms.alert(problem, title=TITLE)
        return

    mode = forms.CommandSwitchWindow.show(
        [TWO_POINTS, FOUR_POINTS], message="Crop the active view by:")
    if not mode:
        return

    group = TransactionGroup(doc, TITLE)
    group.Start()
    temp_plane_id = None
    guides = None
    try:
        setup = Transaction(doc, "Crop work plane")
        setup.Start()
        try:
            temp_plane_id = core.ensure_sketch_plane(doc, view)
            setup.Commit()
        except Exception:
            setup.RollBack()

        guides = Guides(doc, uidoc, view)
        points = pick_points(uidoc, view, mode, guides)

        final = Transaction(doc, TITLE)
        final.Start()
        try:
            core.delete_ids(doc, guides.ids)
            if mode == TWO_POINTS:
                core.apply_two_point(doc, view, points[0], points[1])
            else:
                core.apply_four_point(doc, view, points)
            if temp_plane_id is not None:
                core.delete_ids(doc, [temp_plane_id])
            final.Commit()
        except Exception:
            if final.HasStarted() and not final.HasEnded():
                final.RollBack()
            raise
        group.Assimilate()
    except OperationCanceledException:
        if group.HasStarted() and not group.HasEnded():
            group.RollBack()
        return
    except Exception as error:
        if group.HasStarted() and not group.HasEnded():
            group.RollBack()
        forms.alert(u"Could not crop the view:\n\n{}".format(error), title=TITLE, warn_icon=True)
        return

    try:
        uidoc.RefreshActiveView()
    except Exception:
        pass


if __name__ == "__main__":
    main()
