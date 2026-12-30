# -*- coding: utf-8 -*-
"""Revit API side of the Cable Tray tools.

Every function that changes the model runs inside run_tx(), which:
- catches Revit warnings (deleted, kept for the report) and errors
  (rolled back), so no Revit dialog interrupts the user;
- never leaves a transaction open, whatever happens.
Actions group their transactions in a TransactionGroup so the user gets a
single Undo per action, and the whole action is rolled back on a fatal error.
"""
from __future__ import division

from Autodesk.Revit import DB
from Autodesk.Revit.DB import (
    BuiltInParameter, ElementId, FailureProcessingResult, FailureSeverity,
    FilteredElementCollector, Transaction, TransactionGroup, TransactionStatus, XYZ,
)
from Autodesk.Revit.DB.Electrical import CableTray, CableTrayType
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.UI.Selection import ObjectSnapTypes
from System.Collections.Generic import List

from nakhla_tray import geometry as geo
from nakhla_tray.errors import Report, TrayError, clean_exception

FITTING_PARAMS = (
    ("Horizontal bend", "RBS_CURVETYPE_DEFAULT_HORIZONTAL_BEND_PARAM"),
    ("Vertical inside bend", "RBS_CURVETYPE_DEFAULT_ELBOWUP_PARAM"),
    ("Vertical outside bend", "RBS_CURVETYPE_DEFAULT_ELBOWDOWN_PARAM"),
)


def id_value(element_id):
    try:
        return element_id.Value            # Revit 2024+
    except AttributeError:
        return element_id.IntegerValue     # Revit 2023


def to_xyz(p_mm):
    return XYZ(geo.mm_to_ft(p_mm[0]), geo.mm_to_ft(p_mm[1]), geo.mm_to_ft(p_mm[2]))


def to_mm(xyz):
    return (geo.ft_to_mm(xyz.X), geo.ft_to_mm(xyz.Y), geo.ft_to_mm(xyz.Z))


# -- checks before anything changes ----------------------------------------------

def check_document(uidoc):
    if uidoc is None:
        raise TrayError(u"No model is open. Open a project and try again.")
    doc = uidoc.Document
    if doc is None or not doc.IsValidObject:
        raise TrayError(u"The model is no longer available. Close this panel and reopen it.")
    if doc.IsFamilyDocument:
        raise TrayError(u"This is a family file. Open a project model.")
    if doc.IsReadOnly:
        raise TrayError(u"The model is read-only.")
    if doc.IsModifiable:
        raise TrayError(u"Revit is in the middle of another edit. Finish it (Esc) and try again.")
    return doc


def check_pick_view(view):
    if view is None:
        raise TrayError(u"No active view.")
    if view.IsTemplate:
        raise TrayError(u"The active view is a view template.")
    if isinstance(view, DB.View3D) or isinstance(view, DB.ViewPlan):
        return view
    raise TrayError(u"Pick points in a 3D view or a floor / ceiling plan "
                    u"(the active view is '{}').".format(view.Name))


def fitting_status(doc, tray_type):
    """List of (fitting name, family : type or None) for the bends the router needs."""
    out = []
    for label, bip_name in FITTING_PARAMS:
        name = None
        try:
            param = tray_type.get_Parameter(getattr(BuiltInParameter, bip_name))
            if param is not None:
                fitting = doc.GetElement(param.AsElementId())
                if fitting is not None:
                    name = u"{} : {}".format(fitting.FamilyName, DB.Element.Name.GetValue(fitting))
        except Exception:
            name = None
        out.append((label, name))
    return out


def check_tray_type(doc, tray_type, needs_bends):
    if tray_type is None or not tray_type.IsValidObject:
        raise TrayError(u"Choose a cable tray type.", "type")
    if needs_bends:
        missing = [label for label, name in fitting_status(doc, tray_type) if not name]
        if missing:
            raise TrayError(
                u"Tray type '{}' has no {} assigned, so the bends cannot be built. "
                u"Pick a type 'with fittings', or assign the fittings in the type properties."
                .format(type_label(tray_type), u", ".join(missing).lower()), "type")
    return tray_type


def edit_blocker(doc, element):
    """Why this element cannot be edited, or None. Used before changing
    existing elements (pivot / roll tools)."""
    if element is None or not element.IsValidObject:
        return u"Element no longer exists."
    if element.Pinned:
        return u"Pinned - unpin it first."
    if element.GroupId != ElementId.InvalidElementId:
        return u"In a group - edit the group first."
    if doc.IsWorkshared:
        try:
            status = DB.WorksharingUtils.GetCheckoutStatus(doc, element.Id)
            if status == DB.CheckoutStatus.OwnedByOtherUser:
                owner = DB.WorksharingUtils.GetWorksharingTooltipInfo(doc, element.Id).Owner
                return u"Borrowed by {} - ask them to release it.".format(owner or u"another user")
            if DB.WorksharingUtils.GetModelUpdatesStatus(doc, element.Id) == DB.ModelUpdatesStatus.UpdatedInCentral:
                return u"Changed in central - Reload Latest first."
        except Exception:
            pass
    return None


# -- lists for the panel -------------------------------------------------------

def type_label(tray_type):
    return u"{} : {}".format(tray_type.FamilyName, DB.Element.Name.GetValue(tray_type))


def tray_types(doc):
    types = list(FilteredElementCollector(doc).OfClass(CableTrayType))
    return sorted(types, key=lambda t: type_label(t).lower())


def levels(doc):
    lv = list(FilteredElementCollector(doc).OfClass(DB.Level))
    return sorted(lv, key=lambda l: l.Elevation)


def level_elevation_mm(level):
    return geo.ft_to_mm(level.Elevation)


# -- safe transactions ------------------------------------------------------------

class FailureCollector(DB.IFailuresPreprocessor):
    """Deletes warnings (keeps the text) and rolls back on errors - no dialogs."""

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


def run_tx(doc, name, func):
    """Run func() in its own transaction.

    Returns (ok, result, errors, warnings). Never raises, never leaves the
    transaction open.
    """
    tx = Transaction(doc, name)
    collector = FailureCollector()
    try:
        tx.Start()
        options = tx.GetFailureHandlingOptions()
        options.SetFailuresPreprocessor(collector)
        options.SetClearAfterRollback(True)
        tx.SetFailureHandlingOptions(options)
        result = func()
        status = tx.Commit()
        if status != TransactionStatus.Committed:
            return False, None, collector.errors or [u"Revit rejected '{}'.".format(name)], collector.warnings
        return True, result, [], collector.warnings
    except Exception as error:
        try:
            if tx.GetStatus() == TransactionStatus.Started:
                tx.RollBack()
        except Exception:
            pass
        return False, None, collector.errors + [clean_exception(error)], collector.warnings
    finally:
        tx.Dispose()


class ActionGroup(object):
    """`with ActionGroup(doc, name) as group:` - one Undo for the whole action.

    Commits (assimilates) when the block ends normally; rolls everything back
    if the block raises or group.cancel() was called.
    """

    def __init__(self, doc, name):
        self.group = TransactionGroup(doc, name)
        self.cancelled = False

    def cancel(self):
        self.cancelled = True

    def __enter__(self):
        if self.group.Start() != TransactionStatus.Started:
            raise TrayError(u"Revit could not start the action. Finish any open command and retry.")
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            if self.group.GetStatus() == TransactionStatus.Started:
                if exc_type is None and not self.cancelled:
                    if self.group.Assimilate() != TransactionStatus.Committed:
                        raise TrayError(u"Revit did not accept the action; nothing was changed.")
                else:
                    self.group.RollBack()
        finally:
            self.group.Dispose()
        return False


# -- snapping to MEP ends -----------------------------------------------------------

SNAP_CATEGORIES = (
    ("OST_CableTray", u"Cable tray", True),
    ("OST_CableTrayFitting", u"Tray fitting", True),
    ("OST_Conduit", u"Conduit", False),
    ("OST_ConduitFitting", u"Conduit fitting", False),
    ("OST_DuctCurves", u"Duct", False),
    ("OST_DuctFitting", u"Duct fitting", False),
    ("OST_PipeCurves", u"Pipe", False),
    ("OST_PipeFitting", u"Pipe fitting", False),
    ("OST_ElectricalEquipment", u"Electrical equipment", False),
    ("OST_MechanicalEquipment", u"Mechanical equipment", False),
)


class SnapTarget(object):
    """A free (unconnected) MEP end the picker can jump to."""

    def __init__(self, point, element_id, label, is_tray, width=None, height=None, type_id=None):
        self.point = point              # mm tuple, real 3D position
        self.element_id = element_id
        self.label = label
        self.is_tray = is_tray          # a new tray can connect to it
        self.width = width              # mm, for rectangular ends
        self.height = height
        self.type_id = type_id          # CableTrayType id for trays

    def describe(self):
        return u"{} {}".format(self.label, id_value(self.element_id))


def _connector_manager(element):
    manager = getattr(element, "ConnectorManager", None)
    if manager is None:
        model = getattr(element, "MEPModel", None)
        manager = getattr(model, "ConnectorManager", None) if model is not None else None
    return manager


def collect_snap_targets(doc, view):
    """Free MEP ends visible in the view. Returns (targets, error or None).

    Never raises: if collecting fails, picking simply works without snaps.
    Linked models are not included.
    """
    targets = []
    try:
        cats = List[DB.BuiltInCategory]()
        labels = {}
        for name, label, is_tray in SNAP_CATEGORIES:
            bic = getattr(DB.BuiltInCategory, name, None)
            if bic is not None:
                cats.Add(bic)
                labels[int(bic)] = (label, is_tray)
        elements = (FilteredElementCollector(doc, view.Id)
                    .WherePasses(DB.ElementMulticategoryFilter(cats))
                    .WhereElementIsNotElementType())
        for element in elements:
            manager = _connector_manager(element)
            if manager is None or element.Category is None:
                continue
            label, is_tray = labels.get(int(id_value(element.Category.Id)), (u"Element", False))
            type_id = element.GetTypeId() if isinstance(element, CableTray) else None
            for conn in manager.Connectors:
                try:
                    if conn.ConnectorType != DB.ConnectorType.End or conn.IsConnected:
                        continue
                    width = height = None
                    if conn.Shape == DB.ConnectorProfileType.Rectangular:
                        width, height = geo.ft_to_mm(conn.Width), geo.ft_to_mm(conn.Height)
                    targets.append(SnapTarget(to_mm(conn.Origin), element.Id, label, is_tray,
                                              width, height, type_id))
                except Exception:
                    continue
        return targets, None
    except Exception as error:
        return targets, u"Snapping is off for this pick: {}".format(clean_exception(error))


def view_ray(view, picked_xyz):
    """Line of sight through a picked point: (origin mm, direction)."""
    origin = to_mm(picked_xyz)
    if isinstance(view, DB.View3D):
        if view.IsPerspective:
            eye = to_mm(view.GetOrientation().EyePosition)
            return origin, geo.sub(origin, eye)
        d = view.ViewDirection                     # points towards the viewer
        return origin, (-d.X, -d.Y, -d.Z)
    return origin, (0.0, 0.0, -1.0)                # plans look straight down


# -- picking ---------------------------------------------------------------------

def pick_points(uidoc, view, center_z_mm, prompt, on_point=None, targets=None, radius_mm=0.0):
    """Pick points one after another until Esc.

    Without a snap, the point is where the line of sight crosses the current
    working height. With targets and radius_mm > 0, a click near a free MEP
    end jumps to that end at its real 3D height, and later picks continue at
    that height.

    on_point(p_mm, snap_or_None) is called after every pick (to grow the live
    previews); if it raises TrayError the point is reported and picking goes on.
    Returns (accepted [(p, snap)], skipped messages).

    In a 3D view Revit needs a work plane to pick on: one is set at the
    working height first (this is its own small undo step).
    """
    doc = uidoc.Document
    z_ft = geo.mm_to_ft(center_z_mm)
    needs_plane = isinstance(view, DB.View3D) or view.SketchPlane is None
    if needs_plane:
        def make_plane():
            plane = DB.Plane.CreateByNormalAndOrigin(XYZ.BasisZ, XYZ(0, 0, z_ft))
            view.SketchPlane = DB.SketchPlane.Create(doc, plane)
        ok, _, errors, _ = run_tx(doc, u"Tray Router - set work plane", make_plane)
        if not ok:
            raise TrayError(u"Could not set a work plane in this view: {}".format(u"; ".join(errors)))
    snaps = (ObjectSnapTypes.Endpoints | ObjectSnapTypes.Midpoints | ObjectSnapTypes.Nearest |
             ObjectSnapTypes.Intersections | ObjectSnapTypes.Perpendicular | ObjectSnapTypes.Centers)
    targets = targets or []
    current_z = float(center_z_mm)
    points, skipped = [], []
    while True:
        try:
            xyz = uidoc.Selection.PickPoint(snaps, u"{}  (point {}, Esc to finish)".format(prompt, len(points) + 1))
        except OperationCanceledException:
            break
        except Exception as error:
            if points:
                break                    # keep what was picked
            raise TrayError(u"Picking failed: {}".format(clean_exception(error)))
        origin, direction = view_ray(view, xyz)
        snap = None
        if targets and radius_mm > 0:
            try:
                snap = geo.nearest_target(targets, origin, direction, radius_mm)
            except ValueError:
                snap = None
        if snap is not None:
            p = tuple(float(v) for v in snap.point)
        else:
            p = geo.ray_at_z(origin, direction, current_z)
        if on_point is not None:
            try:
                on_point(p, snap)
            except TrayError as error:
                skipped.append(error.message)
                continue
        if snap is not None:
            current_z = p[2]
            targets = [t for t in targets if t is not snap]      # each end is used once
        points.append((p, snap))
    return points, skipped


# -- building a route -----------------------------------------------------------------

def _end_connector(element, point_xyz):
    best, best_d = None, None
    manager = getattr(element, "ConnectorManager", None)
    if manager is None:
        return None
    for conn in manager.Connectors:
        if conn.ConnectorType != DB.ConnectorType.End:
            continue
        d = conn.Origin.DistanceTo(point_xyz)
        if best_d is None or d < best_d:
            best, best_d = conn, d
    return best


def _set_size(tray, width_mm, height_mm):
    problems = []
    for bip, value, label in ((BuiltInParameter.RBS_CABLETRAY_WIDTH_PARAM, width_mm, u"width"),
                              (BuiltInParameter.RBS_CABLETRAY_HEIGHT_PARAM, height_mm, u"height")):
        param = tray.get_Parameter(bip)
        if param is None or param.IsReadOnly:
            problems.append(u"{} could not be set".format(label))
        else:
            param.Set(geo.mm_to_ft(value))
    return problems


def build_route(doc, points_mm, tray_type, width_mm, height_mm, level,
                start_snap=None, end_snap=None):
    """Create trays along the points and an elbow at every bend.

    Trays are created together: if any tray fails the whole action is undone.
    Each bend is its own step: a bend Revit cannot build is left as a clean
    gap (trays disconnected) and reported; the rest of the route is kept.
    start_snap / end_snap: SnapTarget the first / last point snapped to. A
    route end on a free cable tray end is joined to it (union or bend).
    Returns a Report.
    """
    report = Report(u"Create route")
    points, notes = geo.clean_route(points_mm)
    for note in notes:
        report.add(u"Route", "Merged", note)
    for warn in geo.check_segments(points, warn_mm=max(width_mm, height_mm)):
        report.add(u"Route", "Warning", warn)
    compound = set()
    for j in range(1, len(points) - 1):
        if geo.is_compound(points[j - 1], points[j], points[j + 1]):
            compound.add(j)
            report.add(u"J{}".format(j), "Warning",
                       u"Turns in plan and changes slope at the same point - Revit has no single "
                       u"fitting for that. Split it: turn first on the level, then slope (or the reverse).")
    check_tray_type(doc, tray_type, needs_bends=len(points) > 2)
    if level is None or not level.IsValidObject:
        raise TrayError(u"Choose a reference level.", "level")

    xyz = [to_xyz(p) for p in points]
    trays = []

    with ActionGroup(doc, u"Tray Router - create route") as group:
        def make_trays():
            made = []
            for i in range(len(xyz) - 1):
                tray = CableTray.Create(doc, tray_type.Id, xyz[i], xyz[i + 1], level.Id)
                if tray is None:
                    raise TrayError(u"Revit did not create tray S{}.".format(i + 1))
                for problem in _set_size(tray, width_mm, height_mm):
                    report.add(u"S{}".format(i + 1), "Warning", problem)
                made.append(tray)
            return made

        ok, made, errors, warnings = run_tx(doc, u"Tray Router - trays", make_trays)
        if not ok:
            group.cancel()
            raise TrayError(u"The trays could not be created, so nothing was changed.\n" +
                            u"\n".join(u"- " + e for e in errors))
        trays = made
        for w in warnings:
            report.add(u"Trays", "Warning", w)
        for i, tray in enumerate(trays):
            report.add(u"S{}".format(i + 1), "Created", u"Tray {} ({:.0f} mm)".format(
                id_value(tray.Id), geo.length(geo.sub(points[i + 1], points[i]))))
            report.created_ids.append(tray.Id)

        for j in range(1, len(xyz) - 1):
            a, b = trays[j - 1], trays[j]
            corner = xyz[j]
            label = u"J{}".format(j)
            angle = geo.bend_angle(points[j - 1], points[j], points[j + 1])

            def make_elbow(a=a, b=b, corner=corner):
                ca, cb = _end_connector(a, corner), _end_connector(b, corner)
                if ca is None or cb is None:
                    raise TrayError(u"tray end connector not found")
                return doc.Create.NewElbowFitting(ca, cb)

            ok, fitting, errors, warnings = run_tx(doc, u"Tray Router - bend " + label, make_elbow)
            if ok and fitting is not None:
                report.add(label, "Created", u"Bend {:.0f} deg, fitting {}".format(angle, id_value(fitting.Id)))
                report.created_ids.append(fitting.Id)
                for w in warnings:
                    report.add(label, "Warning", w)
            else:
                report.add(label, "Failed",
                           u"Bend {:.0f} deg at {} not built - trays left disconnected there. {}{}".format(
                               angle, geo.fmt_point(points[j]),
                               u"Reason: plan turn + slope change in one bend. " if j in compound else u"",
                               u"; ".join(errors)))
                report.problem_ids.extend([a.Id, b.Id])

        if start_snap is not None:
            _join_end(doc, trays[0], xyz[0], start_snap, u"Start", width_mm, height_mm, report)
        if end_snap is not None:
            _join_end(doc, trays[-1], xyz[-1], end_snap, u"End", width_mm, height_mm, report)
    return report


def _free_connector_at(element, point_xyz, tolerance_ft=0.02):
    manager = _connector_manager(element)
    if manager is None:
        return None
    best, best_d = None, None
    for conn in manager.Connectors:
        if conn.ConnectorType != DB.ConnectorType.End or conn.IsConnected:
            continue
        d = conn.Origin.DistanceTo(point_xyz)
        if d <= tolerance_ft and (best_d is None or d < best_d):
            best, best_d = conn, d
    return best


def _join_end(doc, tray, end_xyz, snap, label, width_mm, height_mm, report):
    """Join a route end to the existing free end it snapped to."""
    what = snap.describe()
    if not snap.is_tray:
        report.add(label, "OK", u"On {} - position only (a tray cannot connect to it).".format(what))
        return
    existing = doc.GetElement(snap.element_id)
    if existing is None:
        report.add(label, "Failed", u"{} no longer exists - not joined.".format(what))
        return
    blocker = edit_blocker(doc, existing)
    if blocker:
        report.add(label, "Failed", u"{}: {} Not joined.".format(what, blocker))
        report.problem_ids.append(tray.Id)
        return
    ex_conn = _free_connector_at(existing, end_xyz)
    new_conn = _end_connector(tray, end_xyz)
    if ex_conn is None or new_conn is None:
        report.add(label, "Failed", u"{}: its free end moved or is already connected - not joined.".format(what))
        report.problem_ids.append(tray.Id)
        return
    ex_dir = ex_conn.CoordinateSystem.BasisZ
    new_dir = new_conn.CoordinateSystem.BasisZ
    kind = geo.classify_join((ex_dir.X, ex_dir.Y, ex_dir.Z), (new_dir.X, new_dir.Y, new_dir.Z))
    if kind == geo.OVERLAP:
        report.add(label, "Failed", u"The new tray runs back over {} - not joined.".format(what))
        report.problem_ids.extend([tray.Id, existing.Id])
        return

    size_note = u""
    if snap.width and snap.height and (abs(snap.width - width_mm) > 1 or abs(snap.height - height_mm) > 1):
        size_note = u" Sizes differ ({:.0f}x{:.0f} vs new {:.0f}x{:.0f}).".format(
            float(snap.width), float(snap.height), float(width_mm), float(height_mm))

    if kind == geo.STRAIGHT:
        steps = [(u"union", lambda: doc.Create.NewUnionFitting(ex_conn, new_conn)),
                 (u"direct", lambda: ex_conn.ConnectTo(new_conn))]
    else:
        steps = [(u"bend", lambda: doc.Create.NewElbowFitting(ex_conn, new_conn))]
    reasons = []
    for name, make in steps:
        ok, result, errors, warnings = run_tx(doc, u"Tray Router - join " + label.lower(), make)
        if ok:
            # trust the model, not the return value: are the ends really joined?
            check = _end_connector(tray, end_xyz)
            if check is None or not check.IsConnected:
                reasons.append(u"{}: Revit returned but the ends are not connected".format(name))
                continue
            fitting = u", fitting {}".format(id_value(result.Id)) if result is not None and hasattr(result, "Id") else u""
            report.add(label, "Created", u"Joined to {} ({}{}).{}".format(what, name, fitting, size_note))
            if result is not None and hasattr(result, "Id"):
                report.created_ids.append(result.Id)
            for w in warnings:
                report.add(label, "Warning", w)
            return
        reasons.append(u"{}: {}".format(name, u"; ".join(errors)))
    report.add(label, "Failed", u"Could not join to {} - left as a gap.{} {}".format(
        what, size_note, u" | ".join(reasons)))
    report.problem_ids.extend([tray.Id, existing.Id])


def select_ids(uidoc, ids):
    try:
        valid = [i for i in ids if uidoc.Document.GetElement(i) is not None]
        uidoc.Selection.SetElementIds(List[ElementId](valid))
    except Exception:
        pass
