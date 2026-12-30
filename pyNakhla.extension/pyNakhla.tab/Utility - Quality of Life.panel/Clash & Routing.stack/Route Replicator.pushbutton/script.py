# -*- coding: utf-8 -*-
__title__   = "Route Replicator"
__doc__     = """Uses an existing conduit route as a skeleton to replicate another compound system (cable trays, busways, conduit banks, ducts) along it.

Workflow:
1. Select source conduits to form the centerline path.
2. Select sample elements in the project.
3. Select one element within the sample as the Reference Member.
4. Set options in the dialog and click Run."""

# ╦╔╦╗╔═╗╔═╗╦═╗╔╦╗╔═╗
# ║║║║╠═╝║ ║╠╦╝ ║ ╚═╗
# ╩╩ ╩╩  ╚═╝╩╚═ ╩ ╚═╝
#==================================================
import math
import clr

# Revit API
clr.AddReference('RevitAPI')
clr.AddReference('RevitAPIUI')
from Autodesk.Revit.DB import *
from Autodesk.Revit.DB.Electrical import Conduit, CableTray
from Autodesk.Revit.DB.Mechanical import Duct
from Autodesk.Revit.DB.Plumbing import Pipe
from Autodesk.Revit.UI import *
from Autodesk.Revit.UI.Selection import ObjectType, ISelectionFilter

# .NET / System
clr.AddReference('System')
from System.Collections.Generic import List

# pyRevit
from pyrevit import forms, script, revit

# Global variables
uidoc = __revit__.ActiveUIDocument
doc   = __revit__.ActiveUIDocument.Document
output = script.get_output()

# ╦ ╦╔═╗╦  ╔═╗╔═╗╦═╗╔═╗
# ╠═╣║╣ ║  ├═╝║╣ ╠╦╝╚═╗
# ╩ ╩╚═╝╩═╝╩  ╚═╝╩╚═╚═╝
#==================================================
def v_add(v1, v2):
    return XYZ(v1.X + v2.X, v1.Y + v2.Y, v1.Z + v2.Z)

def v_sub(v1, v2):
    return XYZ(v1.X - v2.X, v1.Y - v2.Y, v1.Z - v2.Z)

def v_mul(v, s):
    return XYZ(v.X * s, v.Y * s, v.Z * s)

def v_dot(v1, v2):
    return v1.X * v2.X + v1.Y * v2.Y + v1.Z * v2.Z

def v_cross(v1, v2):
    return XYZ(
        v1.Y * v2.Z - v1.Z * v2.Y,
        v1.Z * v2.X - v1.X * v2.Z,
        v1.X * v2.Y - v1.Y * v2.X
    )

def v_len(v):
    return math.sqrt(v.X**2 + v.Y**2 + v.Z**2)

def v_norm(v):
    l = v_len(v)
    if l < 1e-9:
        return XYZ(0, 0, 0)
    return XYZ(v.X / l, v.Y / l, v.Z / l)

def v_dist(p1, p2):
    return v_len(v_sub(p1, p2))

# ╔═╗╔═╗╦  ╔═╗╔═╗╔╦╗╦╔═╗╔╗ ╦  ╔═╗╔═╗
# ╚═╗║╣ ║  ║╣ ║   ║ ║║ ║╠╩╗║  ║╣ ╚═╗
# ╚═╝╚═╝╩═╝╚═╝╚═╝ ╩ ╩╚═╝╚═╝╩═╝╚═╝╚═╝
#==================================================
# Constants for generalized MEP categories mapping
CURVE_CATEGORIES = {
    int(BuiltInCategory.OST_Conduit),
    int(BuiltInCategory.OST_CableTray),
    int(BuiltInCategory.OST_DuctCurves),
    int(BuiltInCategory.OST_PipeCurves)
}

FITTING_CATEGORIES = {
    int(BuiltInCategory.OST_ConduitFitting),
    int(BuiltInCategory.OST_CableTrayFitting),
    int(BuiltInCategory.OST_DuctFitting),
    int(BuiltInCategory.OST_PipeFitting)
}

CURVE_TO_FITTING_MAP = {
    int(BuiltInCategory.OST_Conduit): int(BuiltInCategory.OST_ConduitFitting),
    int(BuiltInCategory.OST_CableTray): int(BuiltInCategory.OST_CableTrayFitting),
    int(BuiltInCategory.OST_DuctCurves): int(BuiltInCategory.OST_DuctFitting),
    int(BuiltInCategory.OST_PipeCurves): int(BuiltInCategory.OST_PipeFitting)
}

def get_id_value(element_id):
    """Integer of an ElementId: .Value (Revit 2024+) or .IntegerValue (removed in Revit 2026)."""
    if hasattr(element_id, "Value"):
        return int(element_id.Value)
    return int(element_id.IntegerValue)


class SourceRouteSelectionFilter(ISelectionFilter):
    def AllowElement(self, el):
        return el.Category and get_id_value(el.Category.Id) in CURVE_CATEGORIES
    def AllowReference(self, ref, pt):
        return False

class MEPElementSelectionFilter(ISelectionFilter):
    def AllowElement(self, el):
        if not el.Category:
            return False
        cat_id = get_id_value(el.Category.Id)
        allowed_cats = [
            int(BuiltInCategory.OST_Conduit),
            int(BuiltInCategory.OST_CableTray),
            int(BuiltInCategory.OST_DuctCurves),
            int(BuiltInCategory.OST_PipeCurves),
            int(BuiltInCategory.OST_ConduitFitting),
            int(BuiltInCategory.OST_CableTrayFitting),
            int(BuiltInCategory.OST_DuctFitting),
            int(BuiltInCategory.OST_PipeFitting)
        ]
        return cat_id in allowed_cats
    def AllowReference(self, ref, pt):
        return False

class ReferenceMemberSelectionFilter(ISelectionFilter):
    def __init__(self, allowed_elements):
        self.allowed_ids = set(get_id_value(el.Id) for el in allowed_elements)
    def AllowElement(self, el):
        if get_id_value(el.Id) not in self.allowed_ids:
            return False
        return hasattr(el, "Location") and isinstance(el.Location, LocationCurve)
    def AllowReference(self, ref, pt):
        return False

def get_connectors(element):
    """Returns a list of connectors from any MEP element or fitting.
    MEP curves (Conduit, CableTray, etc.) expose ConnectorManager directly.
    Fittings (FamilyInstance) expose it through MEPModel.ConnectorManager."""
    try:
        cm = getattr(element, "ConnectorManager", None)
        if cm:
            return list(cm.Connectors)
    except Exception:
        pass
    try:
        mep_model = getattr(element, "MEPModel", None)
        if mep_model:
            cm = mep_model.ConnectorManager
            if cm:
                return list(cm.Connectors)
    except Exception:
        pass
    return []

def collect_connected_run(start_elements):
    """BFS through connectors to collect every MEP curve AND fitting in the connected run.
    Returns (curves, fittings) so the caller can use curves for graph building
    and fittings for deletion."""
    start_categories = set(get_id_value(el.Category.Id) for el in start_elements if el.Category)
    
    allowed_curve_cats = set()
    allowed_fitting_cats = set()
    for cat in start_categories:
        if cat in CURVE_TO_FITTING_MAP:
            allowed_curve_cats.add(cat)
            allowed_fitting_cats.add(CURVE_TO_FITTING_MAP[cat])

    visited = set(get_id_value(el.Id) for el in start_elements)
    stack = list(start_elements)
    curves_out = list(start_elements)
    fittings_out = []

    while stack:
        curr = stack.pop()
        for conn in get_connectors(curr):
            if not conn.IsConnected:
                continue
            for ref_conn in conn.AllRefs:
                owner = ref_conn.Owner
                if not owner or get_id_value(owner.Id) in visited:
                    continue
                if not owner.Category:
                    continue
                visited.add(get_id_value(owner.Id))
                cat_id = get_id_value(owner.Category.Id)
                if cat_id in allowed_curve_cats:
                    curves_out.append(owner)
                    stack.append(owner)
                elif cat_id in allowed_fitting_cats:
                    fittings_out.append(owner)
                    stack.append(owner)
    return curves_out, fittings_out

# ╔╗ ╔═╗╔╗╔╔╦╗  ╦═╗╔═╗╔╦╗╦╦ ╦╔═╗
# ╠╩╗║╣ ║║║ ║║  ╠╦╝╠═╣ ║║║║ ║╚═╗
# ╚═╝╚═╝╝╚╝═╩╝  ╩╚═╩ ╩═╩╝╩╚═╝╚═╝
#==================================================
def _get_fitting_bend_radius(fitting):
    """Extracts the bend radius from a fitting element.
    Tries built-in parameters first, then computes geometrically from connectors."""
    # Try known built-in parameters for bend radius
    bip_names = [
        "RBS_CONDUIT_BEND_RADIUS",
        "RBS_PIPE_BEND_RADIUS",
        "RBS_CURVETYPE_DEFAULT_BEND_RADIUS_PARAM",
    ]
    for bip_name in bip_names:
        bip = get_bip(bip_name)
        if bip:
            try:
                p = fitting.get_Parameter(bip)
                if p and p.AsDouble() > 0:
                    return p.AsDouble()
            except Exception:
                pass
    # Try string-named parameters
    for name in ["Bend Radius", "Radius"]:
        try:
            p = fitting.LookupParameter(name)
            if p and p.AsDouble() > 0:
                return p.AsDouble()
        except Exception:
            pass
    # Geometric fallback: compute radius from connector positions and angles
    try:
        conns = get_connectors(fitting)
        end_conns = [c for c in conns if c.ConnectorType == ConnectorType.End]
        if len(end_conns) >= 2:
            c1, c2 = end_conns[0], end_conns[1]
            p1, p2 = c1.Origin, c2.Origin
            d1 = v_norm(XYZ(c1.CoordinateSystem.BasisZ.X,
                            c1.CoordinateSystem.BasisZ.Y,
                            c1.CoordinateSystem.BasisZ.Z))
            d2 = v_norm(XYZ(c2.CoordinateSystem.BasisZ.X,
                            c2.CoordinateSystem.BasisZ.Y,
                            c2.CoordinateSystem.BasisZ.Z))
            # Angle between connector directions
            dot = v_dot(d1, d2)
            dot = max(-1.0, min(1.0, dot))
            angle = math.acos(abs(dot))
            if angle > 1e-6:
                chord = v_dist(p1, p2)
                radius = chord / (2.0 * math.sin(angle / 2.0))
                return radius
    except Exception:
        pass
    return 0.0

def extract_fitting_bend_data(source_fittings, nodes):
    """Extracts bend radius from source route fittings and maps them to graph nodes."""
    node_bend_radius = {}
    for fitting in source_fittings:
        loc = fitting.Location
        if isinstance(loc, LocationPoint):
            fit_pt = loc.Point
        elif isinstance(loc, LocationCurve):
            curve = loc.Curve
            fit_pt = v_mul(v_add(curve.GetEndPoint(0), curve.GetEndPoint(1)), 0.5)
        else:
            continue
        # Find the matching graph node
        for node in nodes:
            if v_dist(node.position, fit_pt) < 0.05:
                radius = _get_fitting_bend_radius(fitting)
                if radius > 0:
                    node_bend_radius[node] = radius
                break
    return node_bend_radius

def set_fitting_bend_radius(fitting_elem, radius):
    """Sets the bend radius on a newly created fitting element."""
    if not fitting_elem or radius <= 0:
        return
    # Try to get the fitting element from the return of NewElbowFitting
    # NewElbowFitting returns a FamilyInstance
    bip_names = [
        "RBS_CONDUIT_BEND_RADIUS",
        "RBS_PIPE_BEND_RADIUS",
        "RBS_CURVETYPE_DEFAULT_BEND_RADIUS_PARAM",
    ]
    for bip_name in bip_names:
        bip = get_bip(bip_name)
        if bip:
            try:
                p = fitting_elem.get_Parameter(bip)
                if p and not p.IsReadOnly:
                    p.Set(radius)
                    return
            except Exception:
                pass
    for name in ["Bend Radius", "Radius"]:
        try:
            p = fitting_elem.LookupParameter(name)
            if p and not p.IsReadOnly:
                p.Set(radius)
                return
        except Exception:
            pass

def _edge_dir_from_node(edge, nd):
    """Compute outward direction from a node along an edge."""
    other = edge.start_node if edge.end_node == nd else edge.end_node
    return v_norm(v_sub(other.position, nd.position))

def compute_concentric_radius(R_source, d1, d2, offset_vector):
    """Computes the bend radius for a member so its arc shares the same center
    point as the source route's arc of radius R_source.
    
    At a bend junction, parallel members at different offsets need different
    radii to curve around the same center: inner members get smaller radii,
    outer members get larger radii.
    
    Args:
        R_source:      Bend radius of the source route's fitting at this junction.
        d1, d2:        Outward directions from the junction node along each edge.
        offset_vector: Displacement of the member from the junction centerline
                       (right_offset * R_frame + up_offset * U_frame).
    Returns:
        Adjusted bend radius for this member.
    """
    # Bend angle between the two edges
    cos_alpha = max(-1.0, min(1.0, v_dot(d1, d2)))
    alpha = math.acos(cos_alpha)     # angle between outward directions
    theta = math.pi - alpha          # bend / turn angle
    half_angle = theta / 2.0
    
    sin_half = math.sin(half_angle)
    if sin_half < 1e-6:
        return R_source  # Nearly straight — no bend adjustment needed
    
    # Center of source arc relative to junction node
    center_dir_raw = v_add(d1, d2)
    if v_len(center_dir_raw) < 1e-9:
        return R_source  # 180° bend — degenerate
    center_dir = v_norm(center_dir_raw)
    D_source = R_source / sin_half          # distance from node to arc center
    center_vec = v_mul(center_dir, D_source) # center position relative to node
    
    # Project member offset into the bend plane (discard axial component)
    bend_normal_raw = v_cross(d1, d2)
    if v_len(bend_normal_raw) < 1e-9:
        return R_source  # Collinear — no bend
    bend_normal = v_norm(bend_normal_raw)
    offset_in_plane = v_sub(offset_vector,
                            v_mul(bend_normal, v_dot(offset_vector, bend_normal)))
    
    # Distance from member (in bend plane) to the shared arc center
    member_to_center = v_sub(center_vec, offset_in_plane)
    D_member = v_len(member_to_center)
    
    R_member = D_member * sin_half
    
    # Clamp to a small positive minimum
    if R_member < 0.01:
        R_member = 0.01
    
    return R_member

# ╔═╗╦═╗╔═╗╔═╗╦ ╦  ╔═╗╔═╗╔╗ ╦  ╔═╗
# ║ ╦╠╦╝╠═╣║ ╦╠═╣  ║╣ ║ ║╠╩╗║  ║╣ 
# ╚═╝╩╚═╩ ╩╚═╝╩ ╩  ╚═╝╚═╝╚═╝╩═╝╚═╝
#==================================================
class RouteNode(object):
    def __init__(self, position):
        self.position = position
        self.connected_edges = []
        self.connectors = []

class RouteEdge(object):
    def __init__(self, start_node, end_node, source_element):
        self.start_node = start_node
        self.end_node = end_node
        self.source_element = source_element
        self.direction = v_norm(v_sub(end_node.position, start_node.position))
        self.length = v_dist(end_node.position, start_node.position)

def build_route_graph(curves):
    """Builds the route graph using connector topology.
    
    Two curves connected through a fitting share a single RouteNode
    at the fitting's location, so the graph is always fully connected.
    Fittings become zero-length junction nodes (elbows, tees, crosses).
    """
    nodes = []
    edges = []
    
    # Spatial node lookup
    def get_or_create_node(pt):
        for node in nodes:
            if v_dist(node.position, pt) < 0.005:
                return node
        new_node = RouteNode(pt)
        nodes.append(new_node)
        return new_node

    # Map fitting ElementId -> shared RouteNode
    # All curves meeting at the same fitting share one node
    fitting_node_map = {}

    def get_fitting_node(fitting, fallback_pt):
        """Returns the single shared node for a fitting junction."""
        fit_int = get_id_value(fitting.Id)
        if fit_int in fitting_node_map:
            return fitting_node_map[fit_int]
        # Use fitting's LocationPoint if available; otherwise fallback
        loc = fitting.Location
        if isinstance(loc, LocationPoint):
            pt = loc.Point
        else:
            pt = fallback_pt
        node = get_or_create_node(pt)
        fitting_node_map[fit_int] = node
        return node

    def resolve_endpoint_node(curve_connector):
        """Determines the RouteNode for one end of a curve.
        If the connector links to a fitting, returns the fitting's shared node.
        Otherwise returns a geometric node at the connector's origin."""
        if curve_connector.IsConnected:
            for ref_conn in curve_connector.AllRefs:
                owner = ref_conn.Owner
                if not owner:
                    continue
                cat_id = get_id_value(owner.Category.Id) if owner.Category else None
                if cat_id is None or cat_id not in CURVE_CATEGORIES:
                    return get_fitting_node(owner, curve_connector.Origin)
        return get_or_create_node(curve_connector.Origin)

    for curve_elem in curves:
        curve = curve_elem.Location.Curve
        p0 = curve.GetEndPoint(0)
        p1 = curve.GetEndPoint(1)
        
        conns = get_connectors(curve_elem)
        
        # Sort connectors to match curve endpoints
        conn_start = None
        conn_end = None
        if len(conns) >= 2:
            conns_sorted = sorted(conns, key=lambda c: v_dist(c.Origin, p0))
            conn_start = conns_sorted[0]
            conn_end = conns_sorted[-1]
        
        # Assign connectors to correct endpoints
        if conn_start and conn_end:
            n0 = resolve_endpoint_node(conn_start)
            n1 = resolve_endpoint_node(conn_end)
            n0.connectors.append(conn_start)
            n1.connectors.append(conn_end)
        else:
            # Fallback: no usable connectors, use geometry only
            n0 = get_or_create_node(p0)
            n1 = get_or_create_node(p1)

        edge = RouteEdge(n0, n1, curve_elem)
        edges.append(edge)
        n0.connected_edges.append(edge)
        n1.connected_edges.append(edge)

    return nodes, edges

def optimize_graph(nodes, edges):
    """Merges collinear degree-2 nodes to simplify the path graph."""
    changed = True
    while changed:
        changed = False
        for node in list(nodes):
            if len(node.connected_edges) != 2:
                continue

            e1, e2 = node.connected_edges[0], node.connected_edges[1]
            n1 = e1.start_node if e1.end_node is node else e1.end_node
            n2 = e2.start_node if e2.end_node is node else e2.end_node

            d1 = v_norm(v_sub(node.position, n1.position))
            d2 = v_norm(v_sub(n2.position, node.position))

            if abs(1.0 - abs(v_dot(d1, d2))) >= 1e-4:
                continue

            # Collinear — merge into one edge
            new_edge = RouteEdge(n1, n2, e1.source_element)

            n1.connected_edges = [new_edge if e is e1 else e for e in n1.connected_edges]
            n2.connected_edges = [new_edge if e is e2 else e for e in n2.connected_edges]

            edges.append(new_edge)
            edges.remove(e1)
            edges.remove(e2)
            nodes.remove(node)
            changed = True
            break  # restart scan after mutation

# ╔╦╗╔═╗╔╦╗╔═╗╦  ╔═╗╔╦╗╔═╗  ╔═╗╔╗ ╦╔═╗╔═╗╔╦╗╔═╗  ╔═╗╔╗ ╔═╗╔═╗╔═╗╔╦╗╔═╗
#  ║ ║╣ ║║║╠═╝║  ╠═╣ ║ ║╣   ║ ║╠╩╗║║╣ ║   ║ ╚═╗  ║ ║╠╩╗╚═╗║╣ ╚═╗ ║ ╚═╗
#  ╩ ╚═╝╩ ╩╩  ╩═╝╩ ╩ ╩ ╚═╝  ╚═╝╚═╝╩╚═╝╚═╝ ╩ ╚═╝  ╚═╝╚═╝╚═╝╚═╝╚═╝ ╩ ╚═╝
#=====================================================================
def get_mep_element_lcs(element):
    """Extracts local coordinate system (Tangent, Right, Up) from an MEP element.
    
    Uses the same cross(tangent, Z_world) convention as the RMF frame
    initialization in compute_graph_frames, so offset extraction and
    offset application always share the same coordinate system.
    
    DO NOT use connector BasisY/BasisZ — Revit assigns those arbitrarily
    for round cross-sections (conduits, pipes), causing offset mismatches.
    """
    curve = element.Location.Curve
    p0 = curve.GetEndPoint(0)
    p1 = curve.GetEndPoint(1)
    tangent = v_norm(v_sub(p1, p0))
    
    if abs(tangent.Z) > 0.999:  # vertical / near-vertical
        right = XYZ(1, 0, 0)
        up = XYZ(0, 1, 0)
    else:
        up_temp = XYZ(0, 0, 1)
        right = v_norm(v_cross(tangent, up_temp))
        up = v_norm(v_cross(right, tangent))
    return tangent, right, up

def get_bip(name):
    """Safely retrieves a BuiltInParameter enum member by string name to prevent AttributeErrors on different versions."""
    try:
        return getattr(BuiltInParameter, name, None)
    except Exception:
        return None

def get_element_dimension(element, built_in_param_names, string_names):
    """Safely extracts a dimension value from an element using built-in or custom parameters."""
    for bip_name in built_in_param_names:
        bip = get_bip(bip_name)
        if bip:
            try:
                p = element.get_Parameter(bip)
                if p:
                    return p.AsDouble()
            except Exception:
                pass
    for name in string_names:
        try:
            p = element.LookupParameter(name)
            if p:
                return p.AsDouble()
        except Exception:
            pass
    return 0.0

def extract_member_data(element, ref_p0, ref_tangent, ref_right, ref_up, ref_element):
    """Extracts geometry offsets and parameters from a sample arrangement member."""
    category = element.Category
    cat_id = get_id_value(category.Id)
    type_id = element.GetTypeId()
    
    # Levels and dimensions
    level_id = element.LevelId
    
    width = get_element_dimension(
        element, 
        ["RBS_CABLETRAY_WIDTH_PARAM", "RBS_CURVE_WIDTH_PARAM"], 
        ["Width", "Duct Width", "Cable Tray Width"]
    )
    height = get_element_dimension(
        element, 
        ["RBS_CABLETRAY_HEIGHT_PARAM", "RBS_CURVE_HEIGHT_PARAM"], 
        ["Height", "Duct Height", "Cable Tray Height"]
    )
    diameter = get_element_dimension(
        element, 
        ["RBS_CONDUIT_DIAMETER_PARAM", "RBS_PIPE_OUTER_DIAMETER", "RBS_PIPE_DIAMETER_PARAM"], 
        ["Diameter", "Conduit Size", "Pipe Size"]
    )
    
    # Workset
    workset_bip = get_bip("ELEM_PARTITION_PARAM")
    workset_param = element.get_Parameter(workset_bip) if workset_bip else None
    workset_id = workset_param.AsInteger() if workset_param else -1
    
    # System Type (for Ducts / Pipes)
    system_type_id = ElementId.InvalidElementId
    duct_sys_bip = get_bip("RBS_DUCT_SYSTEM_TYPE_PARAM")
    if hasattr(element, "MEPSystem") and element.MEPSystem:
        system_type_id = element.MEPSystem.GetTypeId()
    elif duct_sys_bip and element.get_Parameter(duct_sys_bip):
        system_type_id = element.get_Parameter(duct_sys_bip).AsElementId()
        
    # Offset relative to Reference Member
    # Use midpoint of both curves projected onto the cross-section plane
    # to compute the perpendicular displacement accurately.
    ref_mid = v_mul(v_add(ref_element.Location.Curve.GetEndPoint(0),
                           ref_element.Location.Curve.GetEndPoint(1)), 0.5)
    elem_curve = element.Location.Curve
    elem_mid = v_mul(v_add(elem_curve.GetEndPoint(0),
                            elem_curve.GetEndPoint(1)), 0.5)
    
    disp = v_sub(elem_mid, ref_mid)
    right_offset = v_dot(disp, ref_right)
    up_offset = v_dot(disp, ref_up)
    
    # Parameter extraction
    params_to_copy = {}
    param_names = [
        "Comments", 
        "RBS_CTC_SERVICE_TYPE", 
        "ALL_MODEL_DESCRIPTION", 
        "eVolve_Description",
        "RBS_DUCT_SERVICE_TYPE"
    ]
    for p_name in param_names:
        p = None
        if p_name.startswith("RBS_") or p_name.startswith("ALL_") or p_name.startswith("ELEM_"):
            try:
                bip = getattr(BuiltInParameter, p_name)
                p = element.get_Parameter(bip)
            except Exception:
                pass
        if not p:
            p = element.LookupParameter(p_name)
            
        if p and not p.IsReadOnly:
            if p.StorageType == StorageType.String:
                params_to_copy[p_name] = p.AsString()
            elif p.StorageType == StorageType.Integer:
                params_to_copy[p_name] = p.AsInteger()
            elif p.StorageType == StorageType.Double:
                params_to_copy[p_name] = p.AsDouble()
            elif p.StorageType == StorageType.ElementId:
                params_to_copy[p_name] = p.AsElementId()
                
    return {
        "category_id": cat_id,
        "type_id": type_id,
        "level_id": level_id,
        "width": width,
        "height": height,
        "diameter": diameter,
        "workset_id": workset_id,
        "system_type_id": system_type_id,
        "right_offset": right_offset,
        "up_offset": up_offset,
        "params_to_copy": params_to_copy,
        "is_reference": (get_id_value(element.Id) == get_id_value(ref_element.Id))
    }

# ╦═╗╔╦╗╔═╗  ╔═╗╦═╗╔═╗╔═╗╔═╗╔═╗╔═╗╔╦╗╦╔═╗╔╗ ╦  ╔═╗
# ╠╦╝║║║╠╣   ╠═╝╠╦╝║ ║╠═╝╠═╣║ ╦╠═╣ ║ ║║ ║╠╩╗║  ║╣ 
# ╩╚═╩ ╩╩    ╩  ╩╚═╚═╝╩  ╩ ╩╚═╝╩ ╩ ╩ ╩╚═╝╚═╝╩═╝╚═╝
#==================================================
def rmf_step(t_i, t_next, r_i):
    """Performs one step of Rotation Minimizing Frame propagation from t_i to t_next."""
    v = v_add(t_i, t_next)
    v_l = v_len(v)
    if v_l > 1e-5:
        scale = 2.0 * v_dot(v, r_i) / (v_l * v_l)
        r_next = v_sub(r_i, v_mul(v, scale))
        r_next = v_norm(r_next)
        u_next = v_norm(v_cross(t_next, r_next))
        return r_next, u_next
    else:
        r_next = v_norm(v_mul(r_i, -1.0))
        u_next = v_norm(v_cross(t_next, r_next))
        return r_next, u_next

def compute_graph_frames(nodes, edges):
    """Traverses the route graph using DFS, propagating frames with RMF."""
    # Find a dead end node (degree 1) to start
    start_node = None
    for n in nodes:
        if len(n.connected_edges) == 1:
            start_node = n
            break
    if not start_node and nodes:
        start_node = nodes[0]
        
    if not start_node:
        return {}
        
    visited_nodes = set([start_node])
    edge_frames = {}
    
    # DFS stack: (current_node, incoming_edge, incoming_frame)
    stack = [(start_node, None, None)]
    
    while stack:
        curr_node, in_edge, prev_frame = stack.pop()
        
        for edge in curr_node.connected_edges:
            if edge == in_edge:
                continue
                
            other_node = edge.start_node if edge.end_node == curr_node else edge.end_node
            if other_node in visited_nodes:
                continue
                
            visited_nodes.add(other_node)
            
            # Traversal direction
            t_curr = v_norm(v_sub(other_node.position, curr_node.position))
            
            if prev_frame:
                t_prev, r_prev, u_prev = prev_frame
                r_curr, u_curr = rmf_step(t_prev, t_curr, r_prev)
            else:
                # Initialize starting frame (vertical vs sloped/horizontal)
                if abs(t_curr.Z) > 0.999:
                    r_curr = XYZ(1, 0, 0)
                    u_curr = XYZ(0, 1, 0)
                else:
                    u_temp = XYZ(0, 0, 1)
                    r_curr = v_norm(v_cross(t_curr, u_temp))
                    u_curr = v_norm(v_cross(r_curr, t_curr))
            
            # Fix mirrored orientation: if DFS traversal direction is opposite
            # to the source element's tangent, negate R and U to un-mirror
            src_curve = edge.source_element.Location.Curve
            src_tangent = v_norm(v_sub(
                src_curve.GetEndPoint(1),
                src_curve.GetEndPoint(0)))
            if v_dot(t_curr, src_tangent) < 0:
                r_curr = v_mul(r_curr, -1.0)
                u_curr = v_mul(u_curr, -1.0)
                    
            edge_frames[edge] = (r_curr, u_curr)
            stack.append((other_node, edge, (t_curr, r_curr, u_curr)))
            
    return edge_frames

# ╦ ╦╔═╗╦  ╔═╗╔═╗╦═╗╔═╗  ╔═╗╔═╗╔═╗╔═╗╔╦╗╔═╗  ╔═╗╔═╗╔╗ ╔═╗╔═╗╔╦╗╔═╗
# ╠═╣║╣ ║  ├═╝║╣ ╠╦╝╚═╗  ║  ║ ║║  ║ ║ ║ ║╣   ╚═╗║╣ ╠╩╗║ ╦║╣  ║ ╚═╗
# ╩ ╩╚═╝╩═╝╩  ╚═╝╩╚═╚═╝  ╚═╝╚═╝╚═╝╚═╝ ╩ ╚═╝  ╚═╝╚═╝╚═╝╚═╝╚═╝ ╩ ╚═╝
#==================================================================
def set_param_value(elem, bip, val):
    if not bip:
        return
    p = elem.get_Parameter(bip)
    if p and not p.IsReadOnly:
        try:
            p.Set(val)
        except Exception:
            pass

def set_element_dimensions(elem, member):
    cat_id = member["category_id"]
    if cat_id == int(BuiltInCategory.OST_CableTray):
        set_param_value(elem, get_bip("RBS_CABLETRAY_WIDTH_PARAM"), member["width"])
        set_param_value(elem, get_bip("RBS_CABLETRAY_HEIGHT_PARAM"), member["height"])
    elif cat_id == int(BuiltInCategory.OST_DuctCurves):
        set_param_value(elem, get_bip("RBS_CURVE_WIDTH_PARAM"), member["width"])
        set_param_value(elem, get_bip("RBS_CURVE_HEIGHT_PARAM"), member["height"])
    elif cat_id == int(BuiltInCategory.OST_Conduit):
        set_param_value(elem, get_bip("RBS_CONDUIT_DIAMETER_PARAM"), member["diameter"])
    elif cat_id == int(BuiltInCategory.OST_PipeCurves):
        set_param_value(elem, get_bip("RBS_PIPE_DIAMETER_PARAM"), member["diameter"])

def align_element_to_frame(doc, element, U_desired):
    """Rotates a rectangular-cross-section element (cable tray, duct) around its
    centerline so its cross-section 'up' matches the RMF frame's U vector.
    
    This ensures vertical/sloped cable trays keep the same orientation as
    the connected horizontal tray, rather than using Revit's arbitrary default.
    Round cross-sections (conduit, pipe) are skipped — rotation is meaningless."""
    cat_id = get_id_value(element.Category.Id)
    # Only rotate rectangular cross-sections
    if cat_id not in (int(BuiltInCategory.OST_CableTray), int(BuiltInCategory.OST_DuctCurves)):
        return
    
    curve = element.Location.Curve
    p0 = curve.GetEndPoint(0)
    p1 = curve.GetEndPoint(1)
    seg_len = v_dist(p0, p1)
    if seg_len < 1e-6:
        return
    tangent = v_norm(v_sub(p1, p0))
    
    # Read the element's actual cross-section "up" from its connector BasisZ
    # (For rectangular elements, BasisZ reliably points to the tray/duct top)
    conns = get_connectors(element)
    actual_up = None
    for c in conns:
        if c.ConnectorType == ConnectorType.End:
            actual_up = v_norm(c.CoordinateSystem.BasisZ)
            break
    if not actual_up:
        return
    
    # Project both onto the plane perpendicular to the tangent
    actual_perp = v_sub(actual_up, v_mul(tangent, v_dot(actual_up, tangent)))
    desired_perp = v_sub(U_desired, v_mul(tangent, v_dot(U_desired, tangent)))
    
    al = v_len(actual_perp)
    dl = v_len(desired_perp)
    if al < 1e-6 or dl < 1e-6:
        return
    actual_perp = v_norm(actual_perp)
    desired_perp = v_norm(desired_perp)
    
    # Angle between them
    cos_a = max(-1.0, min(1.0, v_dot(actual_perp, desired_perp)))
    angle = math.acos(cos_a)
    if abs(angle) < 1e-6:
        return  # Already aligned
    
    # Determine rotation sign via cross product
    cross_vec = v_cross(actual_perp, desired_perp)
    if v_dot(cross_vec, tangent) < 0:
        angle = -angle
    
    # Rotate element around its centerline axis
    axis_line = Line.CreateBound(p0, p1)
    ElementTransformUtils.RotateElement(doc, element.Id, axis_line, angle)

def get_closest_connector(elem, point):
    conns = get_connectors(elem)
    closest_conn = None
    min_dist = float('inf')
    for c in conns:
        dist = v_dist(c.Origin, point)
        if dist < min_dist:
            min_dist = dist
            closest_conn = c
    return closest_conn

# ╦ ╦╦  ╦ ╦╦╔╗╔╔╦╗╔═╗╦ ╦
# ║ ║║  ║║║║║║║ ║║║ ║║║║
# ╚═╝╩  ╚╩╝╩╝╚╝╚═╝╚═╝╚╩╝
#==================================================
class RouteReplicatorWindow(forms.WPFWindow):
    def __init__(self, xaml_file_name):
        forms.WPFWindow.__init__(self, xaml_file_name)
        self.run_clicked = False
        
    def run_click(self, sender, args):
        self.run_clicked = True
        self.Close()
        
    def cancel_click(self, sender, args):
        self.run_clicked = False
        self.Close()

# ╔╦╗╔═╗╦╔╗╔
# ║║║╠═╣║║║║
# ╩ ╩╩ ╩╩╝╚╝
#==================================================
def run_replicator():
    # =========================================================================
    # Step 1: Select Source Route Elements
    # =========================================================================
    selection_ids = uidoc.Selection.GetElementIds()
    source_elements = []
    for eid in selection_ids:
        el = doc.GetElement(eid)
        if el and el.Category and get_id_value(el.Category.Id) in CURVE_CATEGORIES:
            source_elements.append(el)
            
    if not source_elements:
        try:
            ref_elements = uidoc.Selection.PickObjects(
                ObjectType.Element,
                SourceRouteSelectionFilter(),
                "Select multiple source elements (conduits, cable trays, ducts, pipes) to replicate along, then click Finish."
            )
            source_elements = [doc.GetElement(r.ElementId) for r in ref_elements]
        except Exception as e:
            if "OperationCanceledException" in type(e).__name__ or "canceled" in str(e).lower():
                script.exit()
            forms.alert("Source route selection failed: {}".format(e))
            script.exit()

    if not source_elements:
        forms.alert("No source elements selected.", exitscript=True)

    # Automatically expand selection to include the whole connected run
    source_elements, source_fittings = collect_connected_run(source_elements)

    # =========================================================================
    # Step 2: Select Sample Compound Arrangement
    # =========================================================================
    try:
        ref_sample = uidoc.Selection.PickObjects(
            ObjectType.Element,
            MEPElementSelectionFilter(),
            "Select all elements representing the sample bank arrangement, then click Finish."
        )
        sample_elements = [doc.GetElement(r.ElementId) for r in ref_sample]
    except Exception as e:
        if "OperationCanceledException" in type(e).__name__ or "canceled" in str(e).lower():
            script.exit()
        forms.alert("Sample arrangement selection failed: {}".format(e))
        script.exit()

    if not sample_elements:
        forms.alert("No sample arrangement elements selected.", exitscript=True)

    # Filter out fittings from the sample elements list for reference member selection
    straight_samples = [el for el in sample_elements 
                        if hasattr(el, "Location") and isinstance(el.Location, LocationCurve)]
                        
    if not straight_samples:
        forms.alert("The sample arrangement must contain at least one linear member (no fittings only).", exitscript=True)

    # =========================================================================
    # Step 3: Select Reference Member
    # =========================================================================
    try:
        ref_ref_member = uidoc.Selection.PickObject(
            ObjectType.Element,
            ReferenceMemberSelectionFilter(straight_samples),
            "Select the Reference Member within the sample (must be one of the selected straight elements)."
        )
        ref_element = doc.GetElement(ref_ref_member.ElementId)
    except Exception as e:
        if "OperationCanceledException" in type(e).__name__ or "canceled" in str(e).lower():
            script.exit()
        forms.alert("Reference member selection failed: {}".format(e))
        script.exit()

    # =========================================================================
    # Step 4: Options Dialog
    # =========================================================================
    window = RouteReplicatorWindow(script.get_bundle_file("ui.xaml"))
    window.ShowDialog()
    
    if not window.run_clicked:
        print("Cancelled by user.")
        return
        
    optimize_geom = window.ChkOptimize.IsChecked
    fitting_mode = window.ChkFittings.IsChecked
    delete_source = window.ChkDeleteSource.IsChecked

    # =========================================================================
    # Step 5: Process and Replicate
    # =========================================================================
    # 5.1 Reconstruct graph
    nodes, edges = build_route_graph(source_elements)
    
    if not edges:
        forms.alert("Could not build a connectivity graph from the selected route.", exitscript=True)
        
    # 5.2 Optimize graph if enabled
    if optimize_geom:
        optimize_graph(nodes, edges)
        
    # 5.3 Extract bend radius data from source fittings
    node_bend_radius = extract_fitting_bend_data(source_fittings, nodes)
    
    # 5.4 Propagate local coordinate systems along the route
    edge_frames = compute_graph_frames(nodes, edges)
    
    # 5.5 Extract Template Arrangement data relative to reference member
    ref_curve = ref_element.Location.Curve
    ref_p0 = ref_curve.GetEndPoint(0)
    ref_tangent, ref_right, ref_up = get_mep_element_lcs(ref_element)
    
    template_members = []
    for elem in straight_samples:
        member_data = extract_member_data(elem, ref_p0, ref_tangent, ref_right, ref_up, ref_element)
        template_members.append(member_data)

    # Setup unified transaction group
    tg = TransactionGroup(doc, "Route Replicator Group")
    tg.Start()
    
    created_runs = {} # (edge, member_idx) -> created element
    warning_count = 0
    created_count = 0
    
    try:
        # Determine average level to use from source elements
        default_level_id = source_elements[0].LevelId
        
        # Transaction 1: Create and Align Linear Elements
        t1 = Transaction(doc, "Create and Align Linear Elements")
        t1.Start()
        
        for edge in edges:
            edge_level = edge.source_element.LevelId
            if edge_level == ElementId.InvalidElementId:
                edge_level = default_level_id
                
            start_pos = edge.start_node.position
            end_pos = edge.end_node.position
            
            # Frame for this edge
            if edge in edge_frames:
                R, U = edge_frames[edge]
            else:
                # Fallback direction frame
                T = edge.direction
                if abs(T.Z) > 0.999:
                    R = XYZ(1, 0, 0)
                    U = XYZ(0, 1, 0)
                else:
                    u_temp = XYZ(0, 0, 1)
                    R = v_norm(v_cross(T, u_temp))
                    U = v_norm(v_cross(R, T))
            
            for idx, member in enumerate(template_members):
                # Calculate offset endpoints
                offset_start = v_add(start_pos, v_add(v_mul(R, member["right_offset"]), v_mul(U, member["up_offset"])))
                offset_end = v_add(end_pos, v_add(v_mul(R, member["right_offset"]), v_mul(U, member["up_offset"])))
                
                new_elem = None
                cat_id = member["category_id"]
                type_id = member["type_id"]
                system_type_id = member["system_type_id"]
                
                try:
                    if cat_id == int(BuiltInCategory.OST_Conduit):
                        new_elem = Conduit.Create(doc, type_id, offset_start, offset_end, edge_level)
                    elif cat_id == int(BuiltInCategory.OST_CableTray):
                        new_elem = CableTray.Create(doc, type_id, offset_start, offset_end, edge_level)
                    elif cat_id == int(BuiltInCategory.OST_DuctCurves):
                        new_elem = Duct.Create(doc, system_type_id, type_id, edge_level, offset_start, offset_end)
                    elif cat_id == int(BuiltInCategory.OST_PipeCurves):
                        new_elem = Pipe.Create(doc, system_type_id, type_id, edge_level, offset_start, offset_end)
                except Exception as create_ex:
                    warning_count += 1
                    print("Could not create element of type {} along segment {}. Error: {}".format(
                        cat_id, edge.source_element.Id, create_ex))
                    continue
                    
                if new_elem:
                    # Apply dimensions
                    set_element_dimensions(new_elem, member)
                    
                    # Apply workset
                    if member["workset_id"] != -1:
                        set_param_value(new_elem, get_bip("ELEM_PARTITION_PARAM"), member["workset_id"])
                        
                    # Copy parameters
                    for p_name, p_val in member["params_to_copy"].items():
                        p = new_elem.LookupParameter(p_name)
                        if not p:
                            try:
                                bip = getattr(BuiltInParameter, p_name)
                                p = new_elem.get_Parameter(bip)
                            except Exception:
                                pass
                        if p and not p.IsReadOnly:
                            try:
                                p.Set(p_val)
                            except Exception:
                                pass
                                
                    created_runs[(edge, idx)] = (new_elem, U)
                    created_count += 1
                    
        # Regenerate database to initialize connectors for new elements
        doc.Regenerate()
        
        # Align rotations before creating fittings (while still in Segment transaction)
        for (edge, idx), (elem, U_desired) in created_runs.items():
            try:
                align_element_to_frame(doc, elem, U_desired)
            except Exception as align_ex:
                print("Could not align rotation for element {}. Error: {}".format(elem.Id, align_ex))
        
        # Regenerate database to update connector geometry after rotation
        doc.Regenerate()
        t1.Commit()
        
        # Transaction 2: Create Fittings (Trim)
        t2 = Transaction(doc, "Create Fittings")
        t2.Start()
        if fitting_mode:
            # Diagnostic check: print connectors for created elements
            for (edge, idx), (elem, _) in created_runs.items():
                try:
                    conns = get_connectors(elem)
                    print("DIAGNOSTIC: Created Element {} (Cat: {}) has {} connectors.".format(
                        get_id_value(elem.Id), elem.Category.Name if elem.Category else "Unknown", len(conns)))
                except Exception as diag_ex:
                    print("DIAGNOSTIC: Failed to read connectors for {}. Error: {}".format(get_id_value(elem.Id), diag_ex))
            print("DIAGNOSTIC: Number of nodes in graph: {}".format(len(nodes)))
            for node in nodes:
                print("DIAGNOSTIC: Node at {} has {} connected edges.".format(node.position, len(node.connected_edges)))
            
            for node in nodes:
                deg = len(node.connected_edges)
                if deg == 2:
                    # Elbow fitting
                    e1, e2 = node.connected_edges[0], node.connected_edges[1]
                    for idx in range(len(template_members)):
                        entry1 = created_runs.get((e1, idx))
                        entry2 = created_runs.get((e2, idx))
                        if entry1 and entry2:
                            run1, _ = entry1
                            run2, _ = entry2
                            # Use per-edge frames to compute each offset point correctly
                            R1, U1 = edge_frames.get(e1, (XYZ(1,0,0), XYZ(0,1,0)))
                            R2, U2 = edge_frames.get(e2, (XYZ(1,0,0), XYZ(0,1,0)))
                            offset_pt1 = v_add(node.position, v_add(v_mul(R1, template_members[idx]["right_offset"]), v_mul(U1, template_members[idx]["up_offset"])))
                            offset_pt2 = v_add(node.position, v_add(v_mul(R2, template_members[idx]["right_offset"]), v_mul(U2, template_members[idx]["up_offset"])))
                            
                            c1 = get_closest_connector(run1, offset_pt1)
                            c2 = get_closest_connector(run2, offset_pt2)
                            
                            if c1 and c2:
                                try:
                                    elbow = doc.Create.NewElbowFitting(c1, c2)
                                    # Compute concentric bend radius so all members
                                    # share the same arc center point
                                    if elbow and node in node_bend_radius:
                                        try:
                                            d1_out = _edge_dir_from_node(e1, node)
                                            d2_out = _edge_dir_from_node(e2, node)
                                            offset_vec = v_add(
                                                v_mul(R1, template_members[idx]["right_offset"]),
                                                v_mul(U1, template_members[idx]["up_offset"]))
                                            R_concentric = compute_concentric_radius(
                                                node_bend_radius[node], d1_out, d2_out, offset_vec)
                                            set_fitting_bend_radius(elbow, R_concentric)
                                        except Exception as br_ex:
                                            print("Could not set bend radius on elbow {}. Error: {}".format(
                                                elbow.Id if elbow else "None", br_ex))
                                except Exception as elbow_ex:
                                    warning_count += 1
                                    print("Could not create elbow fitting for member type {}/cat {}. Error: {}".format(
                                        template_members[idx]["type_id"], template_members[idx]["category_id"], elbow_ex))
                            else:
                                print("Skipping elbow fitting: missing connector for runs near {}, {}".format(offset_pt1, offset_pt2))
                                    
                elif deg == 3:
                    # Tee fitting — use node-relative directions to find main run vs branch
                    e1, e2, e3 = node.connected_edges[0], node.connected_edges[1], node.connected_edges[2]
                    
                    d1 = _edge_dir_from_node(e1, node)
                    d2 = _edge_dir_from_node(e2, node)
                    d3 = _edge_dir_from_node(e3, node)
                    
                    # Main run is the pair closest to 180° (dot product closest to -1.0)
                    pairs = [(e1, e2, d1, d2), (e2, e3, d2, d3), (e1, e3, d1, d3)]
                    best_pair = None
                    min_dot = 1.0
                    for ea, eb, da, db in pairs:
                        dot_val = v_dot(da, db)
                        if dot_val < min_dot:
                            min_dot = dot_val
                            best_pair = (ea, eb)
                            
                    main1, main2 = best_pair
                    branch = [e for e in [e1, e2, e3] if e != main1 and e != main2][0]
                    
                    for idx in range(len(template_members)):
                        e_m1 = created_runs.get((main1, idx))
                        e_m2 = created_runs.get((main2, idx))
                        e_b = created_runs.get((branch, idx))
                        
                        if e_m1 and e_m2 and e_b:
                            m1, _ = e_m1
                            m2, _ = e_m2
                            b, _ = e_b
                            # Per-edge offset points for tee connectors
                            R_m1, U_m1 = edge_frames.get(main1, (XYZ(1,0,0), XYZ(0,1,0)))
                            R_m2, U_m2 = edge_frames.get(main2, (XYZ(1,0,0), XYZ(0,1,0)))
                            R_b, U_b = edge_frames.get(branch, (XYZ(1,0,0), XYZ(0,1,0)))
                            offset_pt_m1 = v_add(node.position, v_add(v_mul(R_m1, template_members[idx]["right_offset"]), v_mul(U_m1, template_members[idx]["up_offset"])))
                            offset_pt_m2 = v_add(node.position, v_add(v_mul(R_m2, template_members[idx]["right_offset"]), v_mul(U_m2, template_members[idx]["up_offset"])))
                            offset_pt_b = v_add(node.position, v_add(v_mul(R_b, template_members[idx]["right_offset"]), v_mul(U_b, template_members[idx]["up_offset"])))
                            
                            c_m1 = get_closest_connector(m1, offset_pt_m1)
                            c_m2 = get_closest_connector(m2, offset_pt_m2)
                            c_b = get_closest_connector(b, offset_pt_b)
                            
                            if c_m1 and c_m2 and c_b:
                                try:
                                    doc.Create.NewTeeFitting(c_m1, c_m2, c_b)
                                except Exception as tee_ex:
                                    warning_count += 1
                                    print("Could not create tee fitting for member type {}/cat {}. Error: {}".format(
                                        template_members[idx]["type_id"], template_members[idx]["category_id"], tee_ex))
                            else:
                                print("Skipping tee fitting: missing connector for runs near node {}".format(node.position))
                                    
                elif deg == 4:
                    # Cross fitting — pair edges into two main runs using node-relative directions
                    all_edges = node.connected_edges[:4]
                    
                    # Find the pair most anti-parallel (main run 1)
                    best_dot = 1.0
                    main_pair = (0, 1)
                    for i in range(4):
                        for j in range(i+1, 4):
                            di = _edge_dir_from_node(all_edges[i], node)
                            dj = _edge_dir_from_node(all_edges[j], node)
                            dot_val = v_dot(di, dj)
                            if dot_val < best_dot:
                                best_dot = dot_val
                                main_pair = (i, j)
                    
                    main1_idx, main2_idx = main_pair
                    branch_indices = [k for k in range(4) if k != main1_idx and k != main2_idx]
                    
                    e_main1 = all_edges[main1_idx]
                    e_main2 = all_edges[main2_idx]
                    e_branch1 = all_edges[branch_indices[0]]
                    e_branch2 = all_edges[branch_indices[1]]
                    
                    for idx in range(len(template_members)):
                        entries = [
                            created_runs.get((e_main1, idx)),
                            created_runs.get((e_main2, idx)),
                            created_runs.get((e_branch1, idx)),
                            created_runs.get((e_branch2, idx))
                        ]
                        
                        if all(entries):
                            runs = [e[0] for e in entries]
                            edge_list = [e_main1, e_main2, e_branch1, e_branch2]
                            # Per-edge offset points
                            connectors = []
                            for ei, run in zip(edge_list, runs):
                                R_f, U_f = edge_frames.get(ei, (XYZ(1,0,0), XYZ(0,1,0)))
                                offset_pt = v_add(node.position, v_add(v_mul(R_f, template_members[idx]["right_offset"]), v_mul(U_f, template_members[idx]["up_offset"])))
                                connectors.append(get_closest_connector(run, offset_pt))
                            
                            if all(connectors):
                                try:
                                    doc.Create.NewCrossFitting(connectors[0], connectors[1], connectors[2], connectors[3])
                                except Exception as cross_ex:
                                    warning_count += 1
                                    print("Could not create cross fitting for member type {}/cat {}. Error: {}".format(
                                        template_members[idx]["type_id"], template_members[idx]["category_id"], cross_ex))
                            else:
                                print("Skipping cross fitting: missing connector for runs near node {}".format(node.position))
        t2.Commit()
        
        # Transaction 3: Delete Source
        t3 = Transaction(doc, "Delete Source Elements")
        t3.Start()
        if delete_source:
            # Delete fittings first to avoid connected-element errors
            for fit in source_fittings:
                try:
                    doc.Delete(fit.Id)
                except Exception:
                    pass
            for elem in source_elements:
                try:
                    doc.Delete(elem.Id)
                except Exception:
                    pass
        t3.Commit()
        
        tg.Assimilate()
        
        # Completion output
        output.print_md("# Route Replicator Complete")
        output.print_md("Successfully created **{}** linear elements along **{}** segments."
                        .format(created_count, len(edges)))
        if warning_count > 0:
            output.print_md("⚠️ **{}** warnings or fitting failures occurred. Some connections may remain open."
                            .format(warning_count))
                            
    except Exception as ex:
        tg.RollBack()
        forms.alert("Replication failed and was rolled back.\nError: {}".format(ex), title="Route Replicator Error")

def main():
    try:
        run_replicator()
    except Exception as ex:
        import traceback
        tb = traceback.format_exc()
        print("An unexpected error occurred:\n{}\n{}".format(ex, tb))
        forms.alert("An unexpected error occurred:\n{}\n\nTraceback:\n{}".format(ex, tb), title="Route Replicator Error")

if __name__ == '__main__':
    main()
