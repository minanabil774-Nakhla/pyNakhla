# -*- coding: utf-8 -*-
"""Disconnect physical MEP connectors without moving model elements."""
from __future__ import division
from pyrevit import DB, UI, revit, forms, script
from Autodesk.Revit.Exceptions import OperationCanceledException

__title__ = 'Disconnect\nElements'
__doc__ = 'Disconnect physical MEP connections; keep elements and fittings in place.'
doc = revit.doc
uidoc = revit.uidoc
EPS = 1e-7


def physical(conn):
    return str(conn.ConnectorType) in ('End', 'Curve', 'Physical')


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


def collect_pairs(elements, selected_only):
    selected_ids = set(eid(e.Id) for e in elements)
    pairs, issues = set(), []
    for element in elements:
        try:
            for a in connectors(element):
                if not physical(a):
                    continue
                for b in a.AllRefs:
                    if not physical(b) or a.Owner.Id == b.Owner.Id:
                        continue
                    if selected_only and eid(b.Owner.Id) not in selected_ids:
                        continue
                    if a.IsConnectedTo(b):
                        pairs.add(tuple(sorted((key(a), key(b)))))
        except Exception as error:
            issues.append([str(eid(element.Id)), str(error)])
    return sorted(pairs), issues


def attempt(first, second):
    a, b = resolve(first), resolve(second)
    if not a.IsConnectedTo(b):
        return False, 'Already disconnected; no change.'
    snapshots = network_snapshot([a.Owner, b.Owner])
    original_ids = model_ids()
    group = DB.TransactionGroup(doc, 'Verify disconnection in place')
    transaction = DB.Transaction(doc, 'Disconnect MEP connectors')
    failures = RejectFailures()
    group.Start()
    try:
        transaction.Start()
        options = transaction.GetFailureHandlingOptions()
        options.SetFailuresPreprocessor(failures)
        options.SetClearAfterRollback(True)
        transaction.SetFailureHandlingOptions(options)
        a.DisconnectFrom(b)
        doc.Regenerate()
        verify(snapshots, original_ids)
        if resolve(first).IsConnectedTo(resolve(second)):
            raise ValueError('Revit retained the connection.')
        if transaction.Commit() != DB.TransactionStatus.Committed:
            raise ValueError('; '.join(failures.messages) or 'Revit rejected the disconnection.')
        verify(snapshots, original_ids)
        if resolve(first).IsConnectedTo(resolve(second)):
            raise ValueError('Revit restored the connection during commit.')
        if group.Assimilate() != DB.TransactionStatus.Committed:
            raise ValueError('Disconnection group did not commit.')
        return True, 'Disconnected'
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
                'Select elements to disconnect, then click Finish.')]
        except OperationCanceledException:
            return
    if not selected:
        return
    scope = forms.CommandSwitchWindow.show(
        ['All connections of selected elements', 'Between selected elements only'],
        message='Disconnect scope: the first option includes unselected neighbors.')
    if scope is None:
        return
    elements = [doc.GetElement(i) for i in selected]
    pairs, issues = collect_pairs(elements, scope == 'Between selected elements only')
    output = script.get_output()
    output.print_md('## Disconnect Elements')
    output.print_md('Scope: **{}** | Connections found: **{}**'.format(scope, len(pairs)))
    if issues:
        output.print_table(issues, columns=['Element', 'Inspection issue'])
    if not pairs:
        forms.alert('No physical MEP connections found for this selection and scope.\n'
                    'Elements without physical connectors are skipped.')
        return
    count, rows, cancelled = 0, [], False
    outer = DB.TransactionGroup(doc, 'Disconnect Elements')
    outer.Start()
    try:
        with forms.ProgressBar(title='Disconnecting {value} of {max_value}',
                               cancellable=True) as progress:
            for index, (first, second) in enumerate(pairs):
                progress.update_progress(index, len(pairs))
                if progress.cancelled:
                    cancelled = True
                    break
                try:
                    ok, reason = attempt(first, second)
                except Exception as error:
                    ok, reason = False, str(error)
                count += int(ok)
                rows.append([str(first[0]), str(first[1]), str(second[0]), str(second[1]), reason])
            progress.update_progress(len(pairs), len(pairs))
            cancelled = cancelled or progress.cancelled
        if cancelled:
            outer.RollBack()
            count = 0
            rows = [r[:4] + ['Cancelled: all changes undone'] for r in rows]
        elif outer.Assimilate() != DB.TransactionStatus.Committed:
            raise ValueError('The overall disconnection group did not commit.')
    except Exception:
        if outer.GetStatus() == DB.TransactionStatus.Started:
            outer.RollBack()
        raise
    finally:
        outer.Dispose()
    output.print_table(rows, columns=['Element A', 'Connector A', 'Element B', 'Connector B', 'Result'])
    forms.alert('{} connection(s) disconnected.{}\nSee the output window for details.'.format(
        count, '\nCancelled: all changes undone.' if cancelled else ''))


if __name__ == '__main__':
    main()
