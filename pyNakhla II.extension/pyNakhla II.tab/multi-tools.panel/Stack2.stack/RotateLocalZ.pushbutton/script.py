# -*- coding: utf-8 -*-
"""Rotate each selected element about an individual local axis."""
from __future__ import division
import math
from pyrevit import DB, UI, revit, forms, script
from Autodesk.Revit.Exceptions import OperationCanceledException

AXIS = 'Z'
__title__ = 'Rotate Local\n' + AXIS
doc = revit.doc
uidoc = revit.uidoc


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


def has_connections(element):
    for connector in connectors(element):
        if str(connector.ConnectorType) in ('End', 'Curve', 'Physical'):
            for other in connector.AllRefs:
                if (str(other.ConnectorType) in ('End', 'Curve', 'Physical')
                        and other.Owner.Id != element.Id
                        and connector.IsConnectedTo(other)):
                    return True
    return False


def project_normal(vector, longitudinal):
    return vector.Subtract(longitudinal.Multiply(vector.DotProduct(longitudinal)))


def frame(element):
    """Return individual pivot and named local directions in model coordinates."""
    location = element.Location
    if isinstance(element, DB.FamilyInstance):
        transform = element.GetTransform()
        if isinstance(location, DB.LocationCurve):
            pivot = location.Curve.Evaluate(0.5, True)
        elif isinstance(location, DB.LocationPoint):
            pivot = location.Point
        else:
            pivot = transform.Origin
        return pivot, {'X': transform.BasisX.Normalize(),
                       'Y': transform.BasisY.Normalize(),
                       'Z': transform.BasisZ.Normalize()}
    if isinstance(element, DB.MEPCurve) and isinstance(location, DB.LocationCurve):
        curve = location.Curve
        if not isinstance(curve, DB.Line):
            raise ValueError('Curved/flexible runs have no single straight local axis; skipped.')
        pivot = curve.Evaluate(0.5, True)
        start = curve.GetEndPoint(0)
        x = curve.GetEndPoint(1).Subtract(start).Normalize()
        ends = sorted([c for c in connectors(element)
                       if c.ConnectorType == DB.ConnectorType.End],
                      key=lambda c: (c.Origin.DistanceTo(start), c.Id))
        if not ends:
            raise ValueError('No end connector frame available for this run.')
        # End connector Y supplies the profile's up/height direction.
        z = project_normal(ends[0].CoordinateSystem.BasisY, x)
        if z.GetLength() < 1e-9:
            raise ValueError('Cannot derive a stable transverse local axis.')
        z = z.Normalize()
        y = z.CrossProduct(x).Normalize()
        return pivot, {'X': x, 'Y': y, 'Z': z}
    raise ValueError('Supported: model family instances and straight MEP runs. No local frame found.')


def parse_angle(value):
    # Accept either decimal separator, but never evaluate input as Python.
    angle = float(value.strip().replace(',', '.'))
    if math.isnan(angle) or math.isinf(angle):
        raise ValueError('Enter a finite angle.')
    angle = math.fmod(angle, 360.0)
    if abs(angle) < 1e-9:
        raise ValueError('A multiple of 360 degrees produces no rotation.')
    return angle


class RejectFailures(DB.IFailuresPreprocessor):
    def __init__(self):
        self.messages = []

    def PreprocessFailures(self, accessor):
        failures = list(accessor.GetFailureMessages())
        if failures:
            self.messages = [f.GetDescriptionText() for f in failures]
            return DB.FailureProcessingResult.ProceedWithRollBack
        return DB.FailureProcessingResult.Continue


def prepare(element):
    if element.ViewSpecific:
        raise ValueError('View-specific element; no supported 3D local rotation.')
    if element.Pinned:
        raise ValueError('Pinned element; unpin it first.')
    if element.GroupId != DB.ElementId.InvalidElementId:
        raise ValueError('Group member; rotate it in group edit mode.')
    if isinstance(element, DB.FamilyInstance) and element.SuperComponent is not None:
        raise ValueError('Nested component; rotate its parent or edit the family.')
    if has_connections(element):
        raise ValueError('Connected MEP element; use Disconnect Elements first.')
    pivot, axes = frame(element)
    return pivot, axes[AXIS]


def rotate_one(element_id, pivot, direction, radians):
    transaction = DB.Transaction(doc, 'Rotate element about local ' + AXIS)
    failure_handler = RejectFailures()
    try:
        transaction.Start()
        options = transaction.GetFailureHandlingOptions()
        options.SetFailuresPreprocessor(failure_handler)
        options.SetClearAfterRollback(True)
        transaction.SetFailureHandlingOptions(options)
        axis = DB.Line.CreateBound(pivot, pivot.Add(direction))
        DB.ElementTransformUtils.RotateElement(doc, element_id, axis, radians)
        doc.Regenerate()
        if transaction.Commit() != DB.TransactionStatus.Committed:
            return False, '; '.join(failure_handler.messages) or 'Revit rejected rotation.'
        return True, 'Rotated'
    except Exception as error:
        if transaction.GetStatus() == DB.TransactionStatus.Started:
            transaction.RollBack()
        return False, str(error)
    finally:
        transaction.Dispose()


def main():
    if doc is None or doc.IsFamilyDocument or doc.IsReadOnly:
        forms.alert('Open an editable Revit project.', exitscript=True)
    selected = list(uidoc.Selection.GetElementIds())
    if not selected:
        try:
            selected = [r.ElementId for r in uidoc.Selection.PickObjects(
                UI.Selection.ObjectType.Element,
                'Select elements to rotate about their own local ' + AXIS + ' axis.')]
        except OperationCanceledException:
            return
    if not selected:
        return
    config = script.get_config()
    default = str(getattr(config, 'angle', 90.0))
    while True:
        entered = forms.ask_for_string(default=default,
                                      prompt='Angle in degrees, e.g. 90, -90, 45.\n'
                                      'Each element rotates around its own local ' + AXIS + ' axis.',
                                      title='Rotate Local ' + AXIS)
        if entered is None:
            return
        try:
            degrees = parse_angle(entered)
            break
        except (ValueError, OverflowError):
            forms.alert('Enter a finite nonzero angle, such as 90, -90, or 45.\n'
                        'Multiples of 360 degrees have no effect.')
            default = entered
    config.angle = degrees
    script.save_config()
    # Capture each local axis before any element is changed.
    jobs, rows, seen = [], [], set()
    for element_id in selected:
        value = eid(element_id)
        if value in seen:
            continue
        seen.add(value)
        try:
            pivot, direction = prepare(doc.GetElement(element_id))
            jobs.append((element_id, pivot, direction))
        except Exception as error:
            rows.append([str(value), 'Skipped', str(error)])
    count, cancelled = 0, False
    if jobs:
        group = DB.TransactionGroup(doc, 'Rotate Local ' + AXIS)
        group.Start()
        try:
            with forms.ProgressBar(title='Rotating {value} of {max_value}', cancellable=True) as progress:
                for index, (element_id, pivot, direction) in enumerate(jobs):
                    progress.update_progress(index, len(jobs))
                    if progress.cancelled:
                        cancelled = True
                        break
                    ok, reason = rotate_one(element_id, pivot, direction, math.radians(degrees))
                    count += int(ok)
                    rows.append([str(eid(element_id)), 'Rotated' if ok else 'Failed', reason])
                progress.update_progress(len(jobs), len(jobs))
                cancelled = cancelled or progress.cancelled
            if cancelled:
                group.RollBack()
                count = 0
                rows = [[r[0], 'Undone', 'Cancelled: all rotations undone']
                        if r[1] == 'Rotated' else r for r in rows]
            elif group.Assimilate() != DB.TransactionStatus.Committed:
                raise ValueError('The rotation group did not commit.')
        except Exception:
            if group.GetStatus() == DB.TransactionStatus.Started:
                group.RollBack()
            raise
        finally:
            group.Dispose()
    output = script.get_output()
    output.print_md('## Rotate Local {} — {} degrees'.format(AXIS, degrees))
    output.print_table(rows, columns=['Element ID', 'Result', 'Details'])
    forms.alert('{} element(s) rotated about their own local {} axis.{}\n'
                'See the output window for skipped/failed elements.'.format(
                    count, AXIS, '\nCancelled: all rotations undone.' if cancelled else ''))


if __name__ == '__main__':
    main()
