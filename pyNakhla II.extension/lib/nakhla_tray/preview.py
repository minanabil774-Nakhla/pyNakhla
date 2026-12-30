# -*- coding: utf-8 -*-
"""Preview maths shared by the panel sketch and the Revit ghost. Pure Python.

All points are (x, y, z) tuples in millimetres.
"""
from __future__ import division
import math

from nakhla_tray import geometry as geo

# Status of a segment or joint, used for colours in both previews.
OK, WARN, NEXT, SNAP = "ok", "warn", "next", "snap"

# Box corner order: 0-3 at the start of the segment, 4-7 at the end.
# Within each end: (-w,-h), (+w,-h), (+w,+h), (-w,+h).
BOX_FACES = [
    (0, 1, 2), (0, 2, 3),          # start cap
    (4, 6, 5), (4, 7, 6),          # end cap
    (0, 4, 5), (0, 5, 1),          # bottom
    (3, 2, 6), (3, 6, 7),          # top
    (0, 3, 7), (0, 7, 4),          # side -w
    (1, 5, 6), (1, 6, 2),          # side +w
]
BOX_EDGES = [(0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4),
             (0, 4), (1, 5), (2, 6), (3, 7)]


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def scale(v, s):
    return (v[0] * s, v[1] * s, v[2] * s)


def tray_frame(direction, prev_direction=None):
    """(width axis, height axis) for a tray running along direction.

    Level and sloped trays: height axis points as close to +Z as possible.
    Vertical trays: the width axis follows the previous non-vertical leg
    (like Revit does), else +X.
    """
    d = geo.unit(direction)
    side = cross(d, (0.0, 0.0, 1.0))
    if geo.length(side) < 1e-6:                       # vertical
        ref = None
        if prev_direction is not None:
            flat = (prev_direction[0], prev_direction[1], 0.0)
            if geo.length(flat) > 1e-6:
                ref = geo.unit(flat)
        width_axis = cross(ref, d) if ref else (1.0, 0.0, 0.0)
        if geo.length(width_axis) < 1e-6:
            width_axis = (1.0, 0.0, 0.0)
        width_axis = geo.unit(width_axis)
    else:
        width_axis = geo.unit(side)
    height_axis = geo.unit(cross(width_axis, d))
    return width_axis, height_axis


def tray_box(p0, p1, width, height, prev_direction=None):
    """8 corners of the tray envelope between p0 and p1 (centre-line)."""
    w_axis, h_axis = tray_frame(geo.sub(p1, p0), prev_direction)
    hw, hh = width / 2.0, height / 2.0
    offsets = [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]
    corners = []
    for base in (p0, p1):
        for ow, oh in offsets:
            corners.append(geo.add(base, geo.add(scale(w_axis, ow), scale(h_axis, oh))))
    return corners


def analyse(points, width, height):
    """Status for every segment and every joint.

    Returns (segment_status, joint_status, messages):
      segment_status[i] for segment i (points i -> i+1)
      joint_status[j] for point j (OK for the ends)
    """
    n = len(points)
    seg = [OK] * max(n - 1, 0)
    joint = [OK] * n
    messages = []
    tight = max(width, height)
    if n > 2:
        for i in range(n - 1):
            length = geo.length(geo.sub(points[i + 1], points[i]))
            if length < tight:
                seg[i] = WARN
                messages.append(u"S{} is {:.0f} mm - may be too short for the bends.".format(i + 1, float(length)))
    for j in range(1, n - 1):
        try:
            if geo.is_compound(points[j - 1], points[j], points[j + 1]):
                joint[j] = WARN
                messages.append(u"P{}: turns and slopes at once - split into two bends.".format(j + 1))
        except ValueError:
            pass
    return seg, joint, messages


def ghost_boxes(points, width, height, next_point=None, snapped=()):
    """List of (corners, status) boxes for the Revit ghost.

    snapped: indices of points that snapped to an MEP end (small marker cube).
    """
    seg, joint, _ = analyse(points, width, height)
    boxes = []
    prev = None
    for i in range(len(points) - 1):
        d = geo.sub(points[i + 1], points[i])
        if geo.length(d) < geo.SAME_POINT_MM:
            continue
        boxes.append((tray_box(points[i], points[i + 1], width, height, prev), seg[i]))
        prev = d
    if next_point is not None and points:
        d = geo.sub(next_point, points[-1])
        if geo.length(d) >= geo.SAME_POINT_MM:
            boxes.append((tray_box(points[-1], next_point, width, height, prev), NEXT))
    # a small cube on each problem joint
    size = max(width, height) * 1.2
    for j, status in enumerate(joint):
        if status == WARN:
            c = points[j]
            s = size / 2.0
            boxes.append((tray_box((c[0] - s, c[1], c[2]), (c[0] + s, c[1], c[2]), size, size), WARN))
    s = max(width, height) * 0.45
    for j in snapped:
        if 0 <= j < len(points):
            c = points[j]
            boxes.append((tray_box((c[0] - s, c[1], c[2]), (c[0] + s, c[1], c[2]), 2 * s, 2 * s), SNAP))
    return boxes


# -- panel sketch projection --------------------------------------------------------

VIEWS = {"Plan": (0.0, 90.0), "Iso": (-45.0, 35.264), "Front": (0.0, 0.0)}


def project(p, yaw_deg, pitch_deg):
    """Orthographic projection: turn by yaw about Z, then tilt by pitch.

    pitch 90 = looking straight down (plan), 0 = looking along +Y (front).
    Returns (screen_x, screen_y_up, depth).
    """
    yaw, pitch = math.radians(yaw_deg), math.radians(pitch_deg)
    x = p[0] * math.cos(yaw) - p[1] * math.sin(yaw)
    y = p[0] * math.sin(yaw) + p[1] * math.cos(yaw)
    sy = y * math.sin(pitch) + p[2] * math.cos(pitch)
    depth = y * math.cos(pitch) - p[2] * math.sin(pitch)
    return x, sy, depth


def fit(points2d, width_px, height_px, margin=24.0):
    """Scale and offset that fit the 2D points into the canvas, Y flipped.

    Returns a function (sx, sy) -> (px, py).
    """
    if not points2d:
        return lambda sx, sy: (width_px / 2.0, height_px / 2.0)
    xs = [p[0] for p in points2d]
    ys = [p[1] for p in points2d]
    span_x = max(max(xs) - min(xs), 1.0)
    span_y = max(max(ys) - min(ys), 1.0)
    avail_w = max(width_px - 2 * margin, 10.0)
    avail_h = max(height_px - 2 * margin, 10.0)
    k = min(avail_w / span_x, avail_h / span_y)
    cx = (max(xs) + min(xs)) / 2.0
    cy = (max(ys) + min(ys)) / 2.0

    def to_px(sx, sy):
        return (width_px / 2.0 + (sx - cx) * k, height_px / 2.0 - (sy - cy) * k)
    return to_px


# -- pivot preview ---------------------------------------------------------------

def turn_segments(segments, origin, axis, angle):
    """Rotate (p0, p1, w, h) tray segments for the preview."""
    return [(geo.rotate_point(a, origin, axis, angle), geo.rotate_point(b, origin, axis, angle), w, h)
            for a, b, w, h in segments]


def turn_points(points, origin, axis, angle):
    return [geo.rotate_point(p, origin, axis, angle) for p in points]


def pivot_boxes(segments, fittings, origin, axis, angle, bad_points=()):
    """Ghost boxes for a pivot: the turned trays and fittings (green), the
    axis (orange rod) and an orange cube on every joint that will fail."""
    boxes = []
    turned = turn_segments(segments, origin, axis, angle)
    for a, b, w, h in turned:
        if geo.length(geo.sub(b, a)) >= geo.SAME_POINT_MM:
            boxes.append((tray_box(a, b, w, h), NEXT))
    for centre, size in fittings:
        c = geo.rotate_point(centre, origin, axis, angle)
        s = size * 0.4
        boxes.append((tray_box(geo.add(c, (-s, 0, 0)), geo.add(c, (s, 0, 0)), 2 * s, 2 * s), NEXT))
    # axis rod: as long as the turning part, at least 2 m
    pts = [p for seg in segments for p in seg[:2]] + [f[0] for f in fittings]
    reach = max([geo.length(geo.sub(p, origin)) for p in pts] + [1000.0])
    u = geo.unit(axis)
    a = geo.add(origin, scale(u, -reach * 1.2))
    b = geo.add(origin, scale(u, reach * 1.2))
    boxes.append((tray_box(a, b, 40.0, 40.0), WARN))
    for p in bad_points:
        boxes.append((tray_box(geo.add(p, (-250, 0, 0)), geo.add(p, (250, 0, 0)), 500, 500), WARN))
    return boxes
