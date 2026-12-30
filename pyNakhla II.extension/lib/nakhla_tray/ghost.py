# -*- coding: utf-8 -*-
"""Ghost preview in the Revit view, drawn with DirectContext3D.

Nothing is added to the model and nothing goes into Undo: the ghost is
temporary graphics that disappear when the server is removed.

Uses pyRevit's dc3dserver helper. Every call is guarded: if the ghost
cannot be drawn (old pyRevit, graphics driver, view type) the tool keeps
working without it and says so once.
"""
from Autodesk.Revit import DB
from System import Guid

from nakhla_tray import geometry as geo
from nakhla_tray import preview as pv
from nakhla_tray import storage

# Fixed id: a ghost left behind by a crash is replaced, never duplicated.
SERVER_GUID = "6c1f9a52-3d7e-4b8a-9e51-7a2f0c4d8b31"

# (R, G, B, transparency 0-255; higher = more see-through)
COLORS = {
    pv.OK: (47, 155, 255, 150),
    pv.WARN: (255, 165, 40, 110),
    pv.NEXT: (63, 210, 110, 170),
    pv.SNAP: (200, 120, 255, 60),
}


def _xyz(p):
    return DB.XYZ(geo.mm_to_ft(p[0]), geo.mm_to_ft(p[1]), geo.mm_to_ft(p[2]))


class Ghost(object):
    def __init__(self, uidoc, tool="TrayRouter"):
        self.tool = tool
        self.server = None
        self.error = None
        try:
            from pyrevit.revit import dc3dserver
            self._dc = dc3dserver
            self.server = dc3dserver.Server(
                guid=Guid(SERVER_GUID), uidoc=uidoc,
                name="pyNakhla Tray Router ghost",
                description="Preview of the cable tray route", vendor_id="pyNakhla",
                register=False)
            self.server.add_server()
        except Exception as error:
            self.server = None
            self.error = u"Ghost preview is not available here ({}). The tool works without it.".format(error)
            storage.log(tool, u"Ghost server failed to start", exc=True)

    @property
    def ok(self):
        return self.server is not None

    def set_document(self, uidoc):
        if self.server is not None:
            self.server.uidoc = uidoc

    def show(self, points, width, height, next_point=None, snapped=()):
        """Replace the ghost with the route (+ the next typed segment).
        snapped: indices of points snapped to MEP ends (purple markers)."""
        if self.server is None:
            return
        try:
            meshes = []
            for corners, status in pv.ghost_boxes(points, width, height, next_point, snapped):
                meshes.append(self._mesh(corners, COLORS[status]))
            self.server.meshes = meshes
        except Exception:
            storage.log(self.tool, u"Ghost build failed", exc=True)
            self.clear()

    def show_boxes(self, boxes):
        """Replace the ghost with ready-made (corners, status) boxes."""
        if self.server is None:
            return
        try:
            self.server.meshes = [self._mesh(corners, COLORS[status]) for corners, status in boxes]
        except Exception:
            storage.log(self.tool, u"Ghost build failed", exc=True)
            self.clear()

    def _mesh(self, corners, rgba):
        r, g, b, t = rgba
        fill = DB.ColorWithTransparency(r, g, b, t)
        line = DB.ColorWithTransparency(r, g, b, 0)
        pts = [_xyz(c) for c in corners]
        dc = self._dc
        triangles = []
        for i, j, k in pv.BOX_FACES:
            a, b_, c = pts[i], pts[j], pts[k]
            normal = (b_ - a).CrossProduct(c - a)
            if normal.GetLength() < 1e-12:
                continue
            triangles.append(dc.Triangle(a, b_, c, normal.Normalize(), fill))
        edges = [dc.Edge(pts[i], pts[j], line) for i, j in pv.BOX_EDGES]
        return dc.Mesh(edges, triangles)

    def clear(self):
        if self.server is None:
            return
        try:
            self.server.meshes = []
        except Exception:
            pass

    def close(self):
        """Remove the server. Safe to call more than once."""
        if self.server is None:
            return
        try:
            self.server.meshes = []
            self.server.remove_server()
        except Exception:
            storage.log(self.tool, u"Ghost server remove failed", exc=True)
        self.server = None
