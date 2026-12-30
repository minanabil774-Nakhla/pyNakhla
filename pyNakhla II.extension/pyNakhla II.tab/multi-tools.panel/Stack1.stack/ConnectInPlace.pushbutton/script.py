# -*- coding: utf-8 -*-
"""Connect selected compatible MEP ends, retaining their original placement."""
from __future__ import division
import math
from collections import defaultdict
from pyrevit import DB, UI, revit, forms, script
from Autodesk.Revit.Exceptions import OperationCanceledException

__title__ = 'Connect\nIn Place'
__doc__ = 'Connect selected open MEP ends within 1 mm or 2.5 mm, without moving them.'
doc = revit.doc
uidoc = revit.uidoc
EPS = 1e-7  # feet; numerical verification epsilon, not the search tolerance
ANGLE = math.cos(math.radians(1.0))


def eid(value):
    try:
        return value.Value
    except AttributeError:
        return value.IntegerValue


def connectors(element):
    manager = getattr(element, 'ConnectorManager', None)
    if manager is None:
        model = getattr(element, 'MEPModel', None)
        manager = getattr(model, 'ConnectorManager', None) if model else None
    return list(manager.Connectors) if manager else []


def physical(conn):
    return conn.ConnectorType == DB.ConnectorType.End


def key(conn):
    return (eid(conn.Owner.Id), conn.Id)


def resolve(ref):
    element = doc.GetElement(DB.ElementId(ref[0]))
    if element is not None:
        for conn in connectors(element):
            if conn.Id == ref[1]:
                return conn
    raise ValueError('Connector no longer available.')


def xyz(point):
    return (point.X, point.Y, point.Z)


def state(element):
    """Snapshot connector frames/sizes, placement, and curve shape."""
    result = []
    for conn in sorted(connectors(element), key=lambda c: c.Id):
        if not physical(conn):
            continue
        frame = conn.CoordinateSystem
        result.extend([conn.Id] + list(xyz(conn.Origin)))
        for vector in (frame.BasisX, frame.BasisY, frame.BasisZ):
            result.extend(xyz(vector))
        if conn.Shape == DB.ConnectorProfileType.Round:
            result.append(conn.Radius)
        elif conn.Shape in (DB.ConnectorProfileType.Rectangular,
                            DB.ConnectorProfileType.Oval):
            result.extend([conn.Width, conn.Height])
    location = element.Location
    if isinstance(location, DB.LocationPoint):
        result.extend(xyz(location.Point))
        result.append(location.Rotation)
    elif isinstance(location, DB.LocationCurve):
        curve = location.Curve
        result.append(curve.Length)
        for i in range(9):
            result.extend(xyz(curve.Evaluate(i / 8.0, True)))
    if isinstance(element, DB.FamilyInstance):
        transform = element.GetTransform()
        for vector in (transform.Origin, transform.BasisX,
                       transform.BasisY, transform.BasisZ):
            result.extend(xyz(vector))
    return tuple(result)


def unchanged(before, after):
    return len(before) == len(after) and all(
        abs(a - b) <= EPS for a, b in zip(before, after))


def compatible(a, b, tolerance):
    if a.Owner.Id == b.Owner.Id or a.IsConnected or b.IsConnected:
        return False
    if not physical(a) or not physical(b) or a.Domain != b.Domain:
        return False
    if a.Origin.DistanceTo(b.Origin) > tolerance + EPS:
        return False
    if a.Shape != b.Shape:
        return False
    if a.Shape == DB.ConnectorProfileType.Round:
        if abs(a.Radius - b.Radius) > EPS:
            return False
    elif a.Shape in (DB.ConnectorProfileType.Rectangular,
                     DB.ConnectorProfileType.Oval):
        if abs(a.Width - b.Width) > EPS or abs(a.Height - b.Height) > EPS:
            return False
        if abs(a.CoordinateSystem.BasisX.Normalize().DotProduct(
                b.CoordinateSystem.BasisX.Normalize())) < ANGLE:
            return False
    else:
        return False
    # Opposed connector normals; tolerance never permits mismatched directions.
    if a.CoordinateSystem.BasisZ.Normalize().DotProduct(
            b.CoordinateSystem.BasisZ.Normalize()) > -ANGLE:
        return False
    # Do not silently join two different assigned piping/HVAC system types.
    for name in ('RBS_PIPING_SYSTEM_TYPE_PARAM', 'RBS_DUCT_SYSTEM_TYPE_PARAM'):
        param = getattr(DB.BuiltInParameter, name)
        pa, pb = a.Owner.get_Parameter(param), b.Owner.get_Parameter(param)
        if pa and pb:
            va, vb = eid(pa.AsElementId()), eid(pb.AsElementId())
            if va > 0 and vb > 0 and va != vb:
                return False
    return True


def network_snapshot(elements):
    queue, seen, snapshots = list(elements), set(), {}
    while queue:
        element = queue.pop()
        element_id = eid(element.Id)
        if element_id in seen:
            continue
        seen.add(element_id)
        snapshots[element_id] = state(element)
        for conn in connectors(element):
            if physical(conn) and conn.IsConnected:
                for other in conn.AllRefs:
                    if physical(other) and eid(other.Owner.Id) not in seen:
                        queue.append(other.Owner)
    return snapshots


def model_ids():
    # Include non-model objects too, so unexpected deletion cannot go unnoticed.
    return set(eid(x) for x in DB.FilteredElementCollector(doc)
               .WhereElementIsNotElementType().ToElementIds())


def verify(snapshots, original_ids):
    current_ids = model_ids()
    for deleted in original_ids - current_ids:
        # System regeneration can replace a system; geometry may not disappear.
        if deleted in snapshots:
            raise ValueError('An existing connected element was deleted.')
    for added in current_ids - original_ids:
        element = doc.GetElement(DB.ElementId(added))
        if not isinstance(element, DB.MEPSystem):
            raise ValueError('Revit added an element/fitting; in-place attempt undone.')
    for element_id, before in snapshots.items():
        element = doc.GetElement(DB.ElementId(element_id))
        if element is None or not unchanged(before, state(element)):
            raise ValueError('Revit changed element position, shape or size; attempt undone.')


class RejectFailures(DB.IFailuresPreprocessor):
    def __init__(self):
        self.messages = []

    def PreprocessFailures(self, accessor):
        failures = list(accessor.GetFailureMessages())
        if failures:
            self.messages = [f.GetDescriptionText() for f in failures]
            return DB.FailureProcessingResult.ProceedWithRollBack
        return DB.FailureProcessingResult.Continue


def attempt(first, second, tolerance):
    a, b = resolve(first), resolve(second)
    if not compatible(a, b, tolerance):
        return False, 'Connector pair is no longer eligible.'
    snapshots = network_snapshot([a.Owner, b.Owner])
    original_ids = model_ids()
    group = DB.TransactionGroup(doc, 'Verify in-place connection')
    transaction = DB.Transaction(doc, 'Connect MEP ends')
    failures = RejectFailures()
    group.Start()
    try:
        transaction.Start()
        options = transaction.GetFailureHandlingOptions()
        options.SetFailuresPreprocessor(failures)
        options.SetClearAfterRollback(True)
        transaction.SetFailureHandlingOptions(options)
        a.ConnectTo(b)
        doc.Regenerate()
        verify(snapshots, original_ids)
        if not resolve(first).IsConnectedTo(resolve(second)):
            raise ValueError('Revit did not create a direct connection.')
        if transaction.Commit() != DB.TransactionStatus.Committed:
            raise ValueError('; '.join(failures.messages) or 'Revit rejected the connection.')
        # Check again after commit, when Revit has completed failure processing.
        verify(snapshots, original_ids)
        if not resolve(first).IsConnectedTo(resolve(second)):
            raise ValueError('Direct connection did not survive commit.')
        group.Assimilate()
        return True, 'Connected'
    except Exception as error:
        if transaction.GetStatus() == DB.TransactionStatus.Started:
            transaction.RollBack()
        if group.GetStatus() == DB.TransactionStatus.Started:
            group.RollBack()
        return False, str(error)
    finally:
        transaction.Dispose()
        group.Dispose()


def main():
    if doc is None or doc.IsFamilyDocument or doc.IsReadOnly:
        forms.alert('Open an editable Revit project.', exitscript=True)
    selected = list(uidoc.Selection.GetElementIds())
    if not selected:
        try:
            selected = [r.ElementId for r in uidoc.Selection.PickObjects(
                UI.Selection.ObjectType.Element,
                'Select elements to connect to each other, then click Finish.')]
        except OperationCanceledException:
            return
    elements = [doc.GetElement(i) for i in selected]
    choice = forms.CommandSwitchWindow.show(
        ['1 mm', '2.5 mm'], message='Maximum connector separation')
    if choice is None:
        return
    tolerance = (1.0 if choice == '1 mm' else 2.5) / 304.8
    ends, skipped = [], 0
    for element in elements:
        try:
            found = [c for c in connectors(element) if physical(c) and not c.IsConnected]
            if found:
                ends.extend(found)
            else:
                skipped += 1
        except Exception:
            skipped += 1
    # Spatial buckets avoid checking every connector against every other one.
    buckets, candidates, neighbors = defaultdict(list), [], defaultdict(list)
    def cell(point):
        return tuple(int(math.floor(v / tolerance)) for v in xyz(point))
    for a in ends:
        base = cell(a.Origin)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for b in buckets[(base[0]+dx, base[1]+dy, base[2]+dz)]:
                        try:
                            if compatible(a, b, tolerance):
                                ka, kb = key(a), key(b)
                                candidates.append((a.Origin.DistanceTo(b.Origin), ka, kb))
                                neighbors[ka].append(kb)
                                neighbors[kb].append(ka)
                        except Exception:
                            pass
        buckets[base].append(a)
    # Multiple compatible neighbors are ambiguous: skip instead of guessing.
    pairs = [p for p in sorted(candidates)
             if len(neighbors[p[1]]) == 1 and len(neighbors[p[2]]) == 1]
    ambiguous = len(candidates) - len(pairs)
    output = script.get_output()
    output.print_md('## Connect In Place')
    output.print_md('Tolerance: **{}** | Open end connectors: **{}**'.format(choice, len(ends)))
    if not pairs:
        forms.alert('No unambiguous compatible pairs found.\n'
                    'Selected elements must have open, matching physical end connectors.\n'
                    'Ambiguous candidate pairs: {}'.format(ambiguous))
        return
    count, rows, cancelled = 0, [], False
    outer = DB.TransactionGroup(doc, 'Connect In Place')
    outer.Start()
    try:
        with forms.ProgressBar(title='Connecting {value} of {max_value}', cancellable=True) as progress:
            for index, (distance, first, second) in enumerate(pairs):
                progress.update_progress(index, len(pairs))
                if progress.cancelled:
                    cancelled = True
                    break
                try:
                    ok, reason = attempt(first, second, tolerance)
                except Exception as error:
                    ok, reason = False, str(error)
                count += int(ok)
                rows.append([str(first[0]), str(second[0]),
                             '{:.4f}'.format(distance * 304.8), reason])
            progress.update_progress(len(pairs), len(pairs))
        if cancelled:
            outer.RollBack()
            count = 0
            rows = [[a, b, gap, 'Cancelled: all changes undone'] for a, b, gap, reason in rows]
        else:
            outer.Assimilate()
    except Exception:
        if outer.GetStatus() == DB.TransactionStatus.Started:
            outer.RollBack()
        raise
    finally:
        outer.Dispose()
    output.print_table(rows, columns=['Element A', 'Element B', 'Gap (mm)', 'Result'])
    output.print_md('Connected: **{}** | Ambiguous pairs skipped: **{}** | '
                    'Elements with no usable open ends: **{}**'.format(count, ambiguous, skipped))
    forms.alert('{} connection(s) made.{}\nSee the output window for details.'.format(
        count, '\nCancelled: all changes undone.' if cancelled else ''))


if __name__ == '__main__':
    main()
