# -*- coding: utf-8 -*-
"""Check whether selected (unhosted) elements sit on a wall in an architectural link.

Point lookup, same idea as Map Spaces: take the element's insertion point, move it
into link coordinates, let Revit find the few walls whose box contains it, then
measure the distance from the point to those walls' faces.
"""
from __future__ import division
import time
import traceback
from pyrevit import DB, revit, forms, script
from System.Collections.Generic import List

__title__ = 'Interference\nCheck'
__doc__ = 'Check if selected elements touch a wall in a linked architectural model.'

doc = revit.doc
uidoc = revit.uidoc
output = script.get_output()

MM = 1.0 / 304.8           # 1 mm in feet
SEARCH = 300 * MM          # walls within this distance are measured (gap reported)
TOUCH, INSIDE, NONE, NOPOINT = 'Touching', 'Inside wall', 'No contact', 'No location'
ERROR = 'Error'
RANK = {INSIDE: 0, TOUCH: 1, NONE: 2, NOPOINT: 3, ERROR: 4}

# Problems that did not stop the run (bad wall geometry, nested link issues, ...).
ISSUES = []


def issue(where, error):
    """Record a non-fatal problem once; shown in the output's Issues section."""
    text = '{}: {}'.format(where, error)
    if text not in ISSUES:
        ISSUES.append(text)


def eid(value):
    try:
        return value.Value
    except AttributeError:
        return value.IntegerValue


def safe_name(element):
    try:
        return DB.Element.Name.GetValue(element) if element else ''
    except Exception:
        return ''


def type_label(element):
    try:
        elem_type = element.Document.GetElement(element.GetTypeId())
        if elem_type is None:
            return safe_name(element)
        family = getattr(elem_type, 'FamilyName', '') or ''
        name = safe_name(elem_type)
        return '{}: {}'.format(family, name) if family else name
    except Exception:
        return '?'


def category_name(element):
    try:
        return element.Category.Name if element.Category else ''
    except Exception:
        return ''


# ------------------------------------------------------------------ points ---

def element_points(element):
    """Points to test, in host coordinates: insertion point, then back of the box."""
    points = []
    try:
        loc = element.Location
        if isinstance(loc, DB.LocationPoint):
            points.append(loc.Point)
        elif isinstance(loc, DB.LocationCurve):
            points.append(loc.Curve.Evaluate(0.5, True))
    except Exception as error:
        issue('Element {} location'.format(eid(element.Id)), error)
    try:
        bbox = element.get_BoundingBox(None)
        if bbox is not None:
            centre = (bbox.Min + bbox.Max) / 2.0
            facing = getattr(element, 'FacingOrientation', None)
            if facing is not None and facing.GetLength() > 1e-9:
                half = (bbox.Max - bbox.Min) / 2.0
                reach = (abs(half.X * facing.X) + abs(half.Y * facing.Y) +
                         abs(half.Z * facing.Z))
                points.append(centre - facing.Normalize() * reach)  # back-face centre
            elif not points:
                points.append(centre)
    except Exception as error:
        issue('Element {} bounding box'.format(eid(element.Id)), error)
    return points


# ------------------------------------------------------------------- walls ---

class WallCache(object):
    """Wall solids per link document, read once and kept in link coordinates."""

    def __init__(self):
        self.options = DB.Options()
        self.options.DetailLevel = DB.ViewDetailLevel.Fine
        self.options.ComputeReferences = False
        self.data = {}

    def solids(self, wall, link_name):
        key = (link_name, eid(wall.Id))
        if key not in self.data:
            found = []
            try:
                self._collect(wall.get_Geometry(self.options), found)
            except Exception as error:
                issue('Wall {} in {} geometry skipped'.format(eid(wall.Id), link_name), error)
            self.data[key] = found
        return self.data[key]

    def _collect(self, geometry, found):
        if geometry is None:
            return
        for obj in geometry:
            try:
                if isinstance(obj, DB.Solid) and obj.Faces.Size > 0 and obj.Volume > 1e-9:
                    found.append(obj)
                elif isinstance(obj, DB.GeometryInstance):
                    self._collect(obj.GetInstanceGeometry(), found)
            except Exception:
                pass  # one bad geometry object should not lose the whole wall


def point_inside(solid, point, direction):
    """True if the point is inside the solid (a short line from it starts inside)."""
    try:
        line = DB.Line.CreateBound(point, point + direction * 10.0)
        result = solid.IntersectWithCurve(line, DB.SolidCurveIntersectionOptions())
        for i in range(result.SegmentCount):
            if result.GetCurveSegment(i).GetEndPoint(0).DistanceTo(point) < 1e-6:
                return True
    except Exception:
        pass
    return False


def measure(wall, point, cache, link_name):
    """(distance to nearest wall face, inside?) for a point in link coordinates."""
    best, inside = None, False
    try:
        direction = wall.Orientation
    except Exception:
        direction = DB.XYZ.BasisX
    for solid in cache.solids(wall, link_name):
        for face in solid.Faces:
            try:
                result = face.Project(point)
            except Exception:
                continue
            if result is not None and (best is None or result.Distance < best):
                best = result.Distance
        if not inside and point_inside(solid, point, direction):
            inside = True
    return best, inside


# ------------------------------------------------------------------- links ---

def loaded_docs_by_type_name():
    """Link type name -> loaded document, including nested links.

    Inside a linked document Revit does not return nested link documents,
    so they are matched by link type name to the copies loaded in the host.
    """
    docs = {}
    for inst in DB.FilteredElementCollector(doc).OfClass(DB.RevitLinkInstance):
        try:
            link_doc = inst.GetLinkDocument()
            if link_doc is not None:
                docs[safe_name(doc.GetElement(inst.GetTypeId())).lower()] = link_doc
        except Exception as error:
            issue('Link {}'.format(safe_name(inst)), error)
    return docs


def expand_link(link_doc, transform, found, docs_by_name, depth=0):
    """Add a link document and, recursively, the links nested inside it."""
    found.append((link_doc, transform))
    if depth >= 5:
        return found
    try:
        nested = list(DB.FilteredElementCollector(link_doc).OfClass(DB.RevitLinkInstance))
    except Exception as error:
        issue('Nested links of {}'.format(link_doc.Title), error)
        return found
    for inst in nested:
        try:
            nested_doc = inst.GetLinkDocument() or docs_by_name.get(
                safe_name(link_doc.GetElement(inst.GetTypeId())).lower())
            if nested_doc is None:
                issue('Nested link {} in {}'.format(safe_name(inst), link_doc.Title),
                      'not loaded, skipped')
                continue
            expand_link(nested_doc, transform.Multiply(inst.GetTotalTransform()),
                        found, docs_by_name, depth + 1)
        except Exception as error:
            issue('Nested link {} in {}'.format(safe_name(inst), link_doc.Title), error)
    return found


class LinkTarget(object):
    def __init__(self, link_doc, transform):
        self.doc = link_doc
        self.name = link_doc.Title
        self.inverse = transform.Inverse

    def walls_near(self, point_link, radius):
        return list(DB.FilteredElementCollector(self.doc)
                    .OfCategory(DB.BuiltInCategory.OST_Walls)
                    .WhereElementIsNotElementType()
                    .WherePasses(DB.BoundingBoxContainsPointFilter(point_link, radius)))


def build_targets(link_instances):
    docs_by_name, found = loaded_docs_by_type_name(), []
    for inst in link_instances:
        try:
            link_doc = inst.GetLinkDocument()
            if link_doc is None:
                issue('Link {}'.format(inst.Name), 'not loaded, skipped')
                continue
            expand_link(link_doc, inst.GetTotalTransform(), found, docs_by_name)
        except Exception as error:
            issue('Link {}'.format(safe_name(inst)), error)
    targets = []
    for link_doc, transform in found:
        try:
            targets.append(LinkTarget(link_doc, transform))
        except Exception as error:
            issue('Link {} transform'.format(link_doc.Title), error)
    return targets


# -------------------------------------------------------------------- input ---

class NamedItem(forms.TemplateListItem):
    """List item with a custom display label."""

    def __init__(self, item, label, checked=False):
        super(NamedItem, self).__init__(item, checked=checked)
        self._label = label

    @property
    def name(self):
        return self._label


def is_nested(instance):
    try:
        link_type = doc.GetElement(instance.GetTypeId())
        return bool(getattr(link_type, 'IsNestedLink', False))
    except Exception:
        return False


def looks_architectural(name):
    upper = name.upper()
    return '-AR-' in upper or 'ARCH' in upper


def pick_links():
    """Top-level loaded links; nested links are included through their parent."""
    links = []
    for inst in DB.FilteredElementCollector(doc).OfClass(DB.RevitLinkInstance):
        try:
            if inst.GetLinkDocument() is not None and not is_nested(inst):
                links.append(inst)
        except Exception:
            pass
    if not links:
        forms.alert('No loaded Revit links found in this model.\n'
                    'Load the architectural link and try again.', exitscript=True)
    if len(links) == 1:
        return links
    items = sorted(links, key=lambda l: l.Name)
    chosen = forms.SelectFromList.show(
        [NamedItem(l, l.Name, checked=looks_architectural(l.Name)) for l in items],
        title='Select architectural link(s) - nested links are included',
        multiselect=True, button_name='Use links')
    if not chosen:
        script.exit()
    return chosen


def pick_tolerance():
    choices = ['Exact contact (1 mm)', '5 mm', '10 mm', '25 mm', '50 mm']
    choice = forms.CommandSwitchWindow.show(
        choices, message='Count as touching when the gap is up to:')
    if choice is None:
        script.exit()
    return (1.0 if choice.startswith('Exact') else float(choice.split()[0])) * MM, choice


def pick_elements():
    """Only the elements currently selected in the model."""
    ids = list(uidoc.Selection.GetElementIds())
    if not ids:
        forms.alert('Select the element(s) to check first, then run the tool.',
                    exitscript=True)
    elements, skipped = [], 0
    for element_id in ids:
        element = doc.GetElement(element_id)
        try:
            valid = (element is not None and
                     not isinstance(element, (DB.RevitLinkInstance, DB.ImportInstance,
                                              DB.ElementType)) and
                     element.Category is not None and
                     element.Category.CategoryType == DB.CategoryType.Model)
        except Exception:
            valid = False
        if valid:
            elements.append(element)
        else:
            skipped += 1
    if not elements:
        forms.alert('The selection has no model elements to check\n'
                    '(links, imports, annotations and views are ignored).', exitscript=True)
    if skipped:
        issue('Selection', '{} non-model item(s) ignored'.format(skipped))
    return elements


def host_label(element):
    """Current host of the element, or 'Not hosted'."""
    try:
        host = getattr(element, 'Host', None)
        if host is None:
            return 'Not hosted'
        if isinstance(host, DB.RevitLinkInstance):
            return 'Link: {}'.format(host.Name)
        return '{} [{}]'.format(category_name(host), eid(host.Id))
    except Exception:
        return '?'


# --------------------------------------------------------------------- main ---

def check_element(element, targets, cache, tol):
    """Return (status, gap in ft or None, wall, link name)."""
    points = element_points(element)
    if not points:
        return NOPOINT, None, None, None
    best = (NONE, None, None, None)
    radius = max(tol, SEARCH)
    for point in points:
        for target in targets:
            try:
                point_link = target.inverse.OfPoint(point)
                walls = target.walls_near(point_link, radius)
            except Exception as error:
                issue('Wall search in {}'.format(target.name), error)
                continue
            for wall in walls:
                try:
                    distance, inside = measure(wall, point_link, cache, target.name)
                except Exception as error:
                    issue('Wall {} in {}'.format(eid(wall.Id), target.name), error)
                    continue
                if distance is None and not inside:
                    continue
                if distance is not None and distance <= tol:
                    status = TOUCH
                elif inside:
                    status = INSIDE
                else:
                    status = NONE
                candidate = (status, distance, wall, target.name)
                if (RANK[status], distance if distance is not None else 1e9) < \
                        (RANK[best[0]], best[1] if best[1] is not None else 1e9):
                    best = candidate
        if best[0] == TOUCH:
            break  # insertion point already touches; no need for the fallback point
    return best


def report(results, targets, tol_label, cancelled):
    counts = {}
    for r in results:
        counts[r[1]] = counts.get(r[1], 0) + 1
    link_names = []
    for target in targets:
        if target.name not in link_names:
            link_names.append(target.name)

    output.print_md('## Interference Check - walls')
    output.print_md('Links: **{}** | Tolerance: **{}**'.format(', '.join(link_names), tol_label))
    output.print_md('Checked: **{}** | Touching: **{}** | Inside wall: **{}** | '
                    'No contact: **{}** | Errors: **{}**{}'.format(
                        len(results), counts.get(TOUCH, 0), counts.get(INSIDE, 0),
                        counts.get(NONE, 0), counts.get(ERROR, 0),
                        ' | **Cancelled before finishing**' if cancelled else ''))
    rows = []
    for element, status, gap, wall, link_name, seconds, detail in results:
        try:
            if gap is None:
                gap_text = '> {:.0f}'.format(SEARCH / MM) if status == NONE else '-'
            else:
                gap_text = '{:.1f}'.format(gap / MM)
            if wall is not None:
                wall_text = '{} [{}] ({})'.format(type_label(wall), eid(wall.Id), link_name)
            else:
                wall_text = detail or '-'
            rows.append([output.linkify(element.Id), category_name(element),
                         type_label(element), host_label(element), status, gap_text,
                         wall_text, '{:.2f}'.format(seconds)])
        except Exception as error:
            rows.append([str(eid(element.Id)), '', '', '', ERROR, '-',
                         'Report failed: {}'.format(error), '-'])
    output.print_table(rows, columns=['Element', 'Category', 'Type', 'Current host',
                                      'Result', 'Gap (mm)', 'Nearest wall / error',
                                      'Time (s)'])
    if ISSUES:
        output.print_md('### Issues ({})'.format(len(ISSUES)))
        for text in ISSUES:
            output.print_md('- {}'.format(text))


def offer_selection(results):
    touching = [r[0].Id for r in results if r[1] in (TOUCH, INSIDE)]
    free = [r[0].Id for r in results if r[1] == NONE]
    choice = forms.CommandSwitchWindow.show(
        ['Select touching ({})'.format(len(touching)),
         'Select not touching ({})'.format(len(free)), 'Done'],
        message='Check finished. Select elements in the model?')
    try:
        if choice and choice.startswith('Select touching'):
            uidoc.Selection.SetElementIds(List[DB.ElementId](touching))
        elif choice and choice.startswith('Select not'):
            uidoc.Selection.SetElementIds(List[DB.ElementId](free))
    except Exception as error:
        forms.alert('Could not change the selection:\n{}'.format(error))


def main():
    if doc is None or doc.IsFamilyDocument:
        forms.alert('Open a Revit project (not a family) first.', exitscript=True)
    elements = pick_elements()
    link_instances = pick_links()
    tol, tol_label = pick_tolerance()

    targets = build_targets(link_instances)
    if not targets:
        forms.alert('None of the chosen links could be read.\n' +
                    '\n'.join(ISSUES[:10]), exitscript=True)
    cache = WallCache()

    results, cancelled = [], False
    with forms.ProgressBar(title='Checking {value} of {max_value}',
                           cancellable=True) as progress:
        for index, element in enumerate(elements):
            if progress.cancelled:
                cancelled = True
                break
            progress.update_progress(index, len(elements))
            started = time.time()
            detail = None
            try:
                status, gap, wall, link_name = check_element(element, targets, cache, tol)
            except Exception as error:
                status, gap, wall, link_name = ERROR, None, None, None
                detail = str(error)
                issue('Element {}'.format(eid(element.Id)), traceback.format_exc())
            results.append((element, status, gap, wall, link_name,
                            time.time() - started, detail))

    results.sort(key=lambda r: RANK.get(r[1], 9))
    report(results, targets, tol_label, cancelled)
    offer_selection(results)


if __name__ == '__main__':
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        output.print_md('## Interference Check failed')
        output.print_code(traceback.format_exc())
        forms.alert('Interference Check stopped because of an unexpected error.\n'
                    'Details are in the output window.')
