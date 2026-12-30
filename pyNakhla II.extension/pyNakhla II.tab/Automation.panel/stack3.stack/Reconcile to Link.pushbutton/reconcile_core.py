# -*- coding: utf-8 -*-
"""Geometry and Revit helpers for Reconcile to Link.

pyRevit / IronPython 2.7 & CPython 3, Revit 2023-2027.

For each selected element, the nearest wall face / ceiling soffit in the
loaded linked models is found. Face-based families are re-created on that
linked face (same type, parameters and rotation); everything else is moved so
its insertion point sits on the face.
"""

from Autodesk.Revit.DB import (
    BoundingBoxIntersectsFilter, BuiltInCategory, BuiltInParameter, ElementId,
    ElementMulticategoryFilter, ElementTransformUtils, FamilyInstance,
    FamilyPlacementType, FilteredElementCollector, GeometryInstance,
    LocationPoint, Options, Outline, RevitLinkInstance, Solid, StorageType,
    UV, XYZ,
)
from System.Collections.Generic import List

TITLE = "Reconcile to Link"
TOL = 1e-6
FT_TO_MM = 304.8
ON_FACE_TOL = 1.0 / FT_TO_MM      # 1 mm: closer than this counts as already reconciled

WALL = "wall"
CEILING = "ceiling"
BOTH = "both"

# "Wall" = vertical faces of walls and columns; "Ceiling" = soffits of ceilings and slabs.
VERTICAL_CATS = ("OST_Walls", "OST_Columns", "OST_StructuralColumns")
SOFFIT_CATS = ("OST_Ceilings", "OST_Floors", "OST_Roofs")

# Never copied to the re-created instance (placement sets them, or they must stay unique).
SKIP_PARAMS = ("IFC_GUID", "INSTANCE_ELEVATION_PARAM", "FAMILY_BASE_LEVEL_OFFSET_PARAM",
               "FAMILY_TOP_LEVEL_OFFSET_PARAM", "INSTANCE_SCHEDULE_ONLY_LEVEL_PARAM",
               "HOST_ID_PARAM")


# --------------------------------------------------------------------------
# Ids
# --------------------------------------------------------------------------

def id_value(value):
    if hasattr(value, "Id"):
        value = value.Id
    if hasattr(value, "Value"):
        return int(value.Value)
    return int(value.IntegerValue)


def is_valid_id(element_id):
    return (element_id is not None
            and id_value(element_id) != id_value(ElementId.InvalidElementId))


# --------------------------------------------------------------------------
# Selected element
# --------------------------------------------------------------------------

def anchor_point(element):
    """Insertion point (LocationPoint) or bounding-box centre, or None."""
    location = getattr(element, "Location", None)
    if isinstance(location, LocationPoint):
        return location.Point
    box = element.get_BoundingBox(None)
    if box is None:
        return None
    return box.Min.Add(box.Max).Multiply(0.5)


def is_face_based(element):
    if not isinstance(element, FamilyInstance):
        return False
    try:
        return element.Symbol.Family.FamilyPlacementType == FamilyPlacementType.WorkPlaneBased
    except Exception:
        return False


def current_host_key(element):
    """(link instance id, linked element id) the instance is hosted on, or None."""
    try:
        host = element.Host
        face = element.HostFace
    except Exception:
        return None
    if not isinstance(host, RevitLinkInstance) or face is None:
        return None
    try:
        return (id_value(host.Id), id_value(face.LinkedElementId))
    except Exception:
        return None


# --------------------------------------------------------------------------
# Linked faces
# --------------------------------------------------------------------------

def _solids(geometry):
    if geometry is None:
        return
    for item in geometry:
        if isinstance(item, Solid):
            if item.Faces.Size:
                yield item
        elif isinstance(item, GeometryInstance):
            for solid in _solids(item.GetInstanceGeometry()):
                yield solid


def _face_normal(face):
    box = face.GetBoundingBox()
    middle = UV((box.Min.U + box.Max.U) / 2.0, (box.Min.V + box.Max.V) / 2.0)
    return face.ComputeNormal(middle)


class Hit(object):
    """Nearest face found for one point (world coordinates)."""

    def __init__(self, link, element, face, point, normal, distance, kind):
        self.link, self.element, self.face = link, element, face
        self.point, self.normal, self.distance, self.kind = point, normal, distance, kind

    @property
    def key(self):
        return (id_value(self.link.Id), id_value(self.element.Id))

    def reference(self):
        return self.face.Reference.CreateLinkReference(self.link)

    def label(self):
        try:
            link_name = self.link.Name.split(" : ")[0]
        except Exception:
            link_name = "link"
        return u"{} {} in {}".format(self.kind, id_value(self.element.Id), link_name)


class LinkFaceFinder(object):
    """Searches the loaded linked models for wall faces and ceiling soffits."""

    def __init__(self, doc, target, radius):
        self.target, self.radius = target, radius
        self.links = []
        for link in FilteredElementCollector(doc).OfClass(RevitLinkInstance):
            try:
                if doc.GetElement(link.GetTypeId()).IsNestedLink:
                    continue    # Revit can't host on nested links
            except Exception:
                pass
            try:
                link_doc = link.GetLinkDocument()
            except Exception:
                link_doc = None
            if link_doc is not None:
                self.links.append((link, link_doc, link.GetTotalTransform()))
        categories = List[BuiltInCategory]()
        if target in (WALL, BOTH):
            for name in VERTICAL_CATS:
                categories.Add(getattr(BuiltInCategory, name))
        if target in (CEILING, BOTH):
            for name in SOFFIT_CATS:
                categories.Add(getattr(BuiltInCategory, name))
        self.category_filter = ElementMulticategoryFilter(categories)
        self.vertical_ids = set(id_value(ElementId(getattr(BuiltInCategory, n)))
                                for n in VERTICAL_CATS)
        self.options = Options()
        self.options.ComputeReferences = True
        self._faces = {}   # (link id, element id) -> [(face, kind)]

    def _outline(self, transform, point):
        inverse = transform.Inverse
        r = self.radius
        corners = [inverse.OfPoint(XYZ(point.X + dx, point.Y + dy, point.Z + dz))
                   for dx in (-r, r) for dy in (-r, r) for dz in (-r, r)]
        return Outline(XYZ(min(c.X for c in corners), min(c.Y for c in corners),
                           min(c.Z for c in corners)),
                       XYZ(max(c.X for c in corners), max(c.Y for c in corners),
                           max(c.Z for c in corners)))

    def _element_faces(self, link, element):
        key = (id_value(link.Id), id_value(element.Id))
        if key in self._faces:
            return self._faces[key]
        is_wall = id_value(element.Category.Id) in self.vertical_ids
        kind = element.Category.Name
        faces = []
        for solid in _solids(element.get_Geometry(self.options)):
            for face in solid.Faces:
                if face.Reference is None:
                    continue
                try:
                    normal = _face_normal(face)   # link coordinates; links are not tilted
                except Exception:
                    continue
                if is_wall and abs(normal.Z) < 0.3:          # wall sides
                    faces.append((face, kind))
                elif not is_wall and normal.Z < -0.3:        # ceiling soffit
                    faces.append((face, kind))
        self._faces[key] = faces
        return faces

    def nearest(self, point):
        """Closest Hit within the search radius, or None."""
        best = None
        for link, link_doc, transform in self.links:
            local_point = transform.Inverse.OfPoint(point)
            try:
                elements = (FilteredElementCollector(link_doc)
                            .WherePasses(self.category_filter)
                            .WherePasses(BoundingBoxIntersectsFilter(self._outline(transform, point)))
                            .WhereElementIsNotElementType())
            except Exception:
                continue
            for element in elements:
                try:
                    faces = self._element_faces(link, element)
                except Exception:
                    continue
                for face, kind in faces:
                    closest = closest_on_face(face, local_point)
                    if closest is None:
                        continue
                    local_hit, uv, distance = closest
                    if distance > self.radius or (best is not None and distance >= best.distance):
                        continue
                    try:
                        normal = face.ComputeNormal(uv) if uv is not None else _face_normal(face)
                        normal = transform.OfVector(normal).Normalize()
                    except Exception:
                        normal = None
                    best = Hit(link, element, face, transform.OfPoint(local_hit),
                               normal, distance, kind)
        return best


def closest_on_face(face, point):
    """(point on face, UV or None, distance): the foot of the perpendicular when
    it lands inside the face, otherwise the nearest point on the face's edges
    (nudged slightly inside so a family can be hosted there)."""
    try:
        result = face.Project(point)
    except Exception:
        result = None
    if result is not None:
        return result.XYZPoint, result.UVPoint, result.Distance
    best = None
    try:
        loops = face.EdgeLoops
    except Exception:
        return None
    for loop in loops:
        for edge in loop:
            try:
                hit = edge.AsCurve().Project(point)
            except Exception:
                hit = None
            if hit is not None and (best is None or hit.Distance < best.Distance):
                best = hit
    if best is None:
        return None
    on_edge = best.XYZPoint
    # nudge 5 mm toward the face centre so the point is inside the face
    try:
        box = face.GetBoundingBox()
        centre = face.Evaluate(UV((box.Min.U + box.Max.U) / 2.0, (box.Min.V + box.Max.V) / 2.0))
        towards = centre.Subtract(on_edge)
        if towards.GetLength() > 0.02:
            inside = face.Project(on_edge.Add(towards.Normalize().Multiply(5.0 / FT_TO_MM)))
            if inside is not None:
                return inside.XYZPoint, inside.UVPoint, inside.XYZPoint.DistanceTo(point)
    except Exception:
        pass
    return on_edge, None, best.Distance


# --------------------------------------------------------------------------
# Reconcile
# --------------------------------------------------------------------------

def on_face(vector, normal):
    """vector projected onto the face plane, normalised (fallback: any in-plane axis)."""
    if normal is None:
        return vector
    projected = vector.Subtract(normal.Multiply(vector.DotProduct(normal)))
    if projected.GetLength() > 1e-3:
        return projected.Normalize()
    fallback = XYZ.BasisZ.CrossProduct(normal)
    if fallback.GetLength() < 1e-3:
        fallback = XYZ.BasisX
    return fallback.Normalize()


def _skip_ids():
    skip = set()
    for name in SKIP_PARAMS:
        try:
            skip.add(id_value(ElementId(getattr(BuiltInParameter, name))))
        except Exception:
            pass
    return skip


def copy_params(source, target, skip):
    for param in source.Parameters:
        try:
            if param.IsReadOnly or not param.HasValue:
                continue
            if param.StorageType == StorageType.ElementId:
                continue  # level, host, phase, ... are set by placement
            if id_value(param.Id) in skip:
                continue
            dest = target.get_Parameter(param.Definition)
            if dest is None or dest.IsReadOnly:
                continue
            if param.StorageType == StorageType.Double:
                dest.Set(param.AsDouble())
            elif param.StorageType == StorageType.Integer:
                dest.Set(param.AsInteger())
            elif param.StorageType == StorageType.String:
                value = param.AsString()
                if value is not None:
                    dest.Set(value)
        except Exception:
            pass


def rehost(doc, element, hit, skip):
    """Re-create a face-based instance on the linked face. Returns the new instance."""
    symbol = element.Symbol
    if not symbol.IsActive:
        symbol.Activate()
    try:
        hand = element.HandOrientation
    except Exception:
        hand = XYZ.BasisX
    ref_dir = on_face(hand, hit.normal)
    new = doc.Create.NewFamilyInstance(hit.reference(), hit.point, ref_dir, symbol)
    copy_params(element, new, skip)
    try:   # flips
        if element.CanFlipFacing and element.FacingFlipped != new.FacingFlipped:
            new.flipFacing()
        if element.CanFlipHand and element.HandFlipped != new.HandFlipped:
            new.flipHand()
    except Exception:
        pass
    doc.Delete(element.Id)
    return new


def move_onto(doc, element, point, hit):
    delta = hit.point.Subtract(point)
    if delta.GetLength() > TOL:
        ElementTransformUtils.MoveElement(doc, element.Id, delta)


class Report(object):
    def __init__(self):
        self.rehosted = []      # new instances
        self.moved = []         # element ids
        self.already = 0
        self.no_face = 0
        self.skipped = []       # text
        self.errors = []

    def touched_ids(self):
        ids = [instance.Id for instance in self.rehosted]
        ids.extend(self.moved)
        return ids


def reconcile_all(doc, elements, finder, rehost_face_based):
    """Inside a Transaction. Returns a Report."""
    report = Report()
    skip = _skip_ids()
    for element in elements:
        label = u"{} {}".format(getattr(element.Category, "Name", "Element"), id_value(element.Id))
        try:
            if element.Pinned:
                report.skipped.append(u"{}: pinned".format(label))
                continue
            if is_valid_id(element.GroupId):
                report.skipped.append(u"{}: inside a group".format(label))
                continue
            point = anchor_point(element)
            if point is None:
                report.skipped.append(u"{}: no location".format(label))
                continue
            hit = finder.nearest(point)
            if hit is None:
                report.no_face += 1
                continue
            face_based = is_face_based(element)
            same_host = current_host_key(element) == hit.key
            if hit.distance < ON_FACE_TOL and (same_host or not face_based or not rehost_face_based):
                report.already += 1
                continue
            if face_based and rehost_face_based:
                report.rehosted.append(rehost(doc, element, hit, skip))
            elif face_based and same_host:
                report.already += 1     # hosted on that face; moving would break it
            else:
                move_onto(doc, element, point, hit)
                report.moved.append(element.Id)
        except Exception as error:
            text = u"{}: {}".format(label, error)
            if text not in report.errors:
                report.errors.append(text)
    return report
