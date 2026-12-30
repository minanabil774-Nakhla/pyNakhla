# -*- coding: utf-8 -*-
"""Route maths for the Cable Tray tools. Pure Python: no Revit imports.

Points are (x, y, z) tuples in millimetres. Revit internal units are feet;
convert only at the Revit boundary with mm_to_ft / ft_to_mm.
"""
from __future__ import division
import math

from nakhla_tray.errors import InputError, TrayError

MM_PER_FT = 304.8
SAME_POINT_MM = 1.0           # closer than this = the same point
STRAIGHT_DEG = 0.5            # bends under this angle are merged away
REVERSE_DEG = 179.0           # bends over this angle turn back on themselves
MIN_SEGMENT_MM = 10.0         # Revit cannot build trays much shorter than this
MAX_COORD_MM = 1.0e7          # 10 km - anything bigger is a typing mistake


def mm_to_ft(value):
    return value / MM_PER_FT


def ft_to_mm(value):
    return value * MM_PER_FT


# -- vectors -------------------------------------------------------------------

def sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def length(v):
    return math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])


def unit(v):
    n = length(v)
    if n < 1e-12:
        raise ValueError("zero-length vector")
    return (v[0] / n, v[1] / n, v[2] / n)


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def angle_between(a, b):
    """Angle in degrees between two direction vectors."""
    c = max(-1.0, min(1.0, dot(unit(a), unit(b))))
    return math.degrees(math.acos(c))


# -- input parsing -------------------------------------------------------------

def parse_number(text, label, field=None, minimum=None, maximum=None,
                 allow_zero=True, allow_negative=True):
    """Parse a number typed by the user. Never evaluates the text as code.

    Accepts a comma as the decimal separator. Raises InputError with a
    message that names the field.
    """
    raw = u"{}".format(text if text is not None else u"").strip()
    if not raw:
        raise InputError(u"{} is empty - type a number.".format(label), field)
    raw = raw.replace(u",", u".").replace(u" ", u"")
    try:
        value = float(raw)
    except (ValueError, OverflowError):
        raise InputError(u"{}: '{}' is not a number.".format(label, text), field)
    if math.isnan(value) or math.isinf(value):
        raise InputError(u"{} must be a finite number.".format(label), field)
    if not allow_negative and value < 0:
        raise InputError(u"{} cannot be negative.".format(label), field)
    if not allow_zero and abs(value) < 1e-9:
        raise InputError(u"{} cannot be zero.".format(label), field)
    if minimum is not None and value < minimum:
        raise InputError(u"{} must be at least {:g}.".format(label, minimum), field)
    if maximum is not None and value > maximum:
        raise InputError(u"{} must be at most {:g}.".format(label, maximum), field)
    return value


# -- typed segments ------------------------------------------------------------

def segment_delta(plan_length, plan_angle_deg, rise):
    """Offset (dx, dy, dz) in mm for a typed segment.

    plan_length : horizontal length (mm), >= 0
    plan_angle  : direction in plan, degrees counter-clockwise from +X
    rise        : vertical change (mm), + up / - down
    Both zero is rejected.
    """
    if plan_length < 0:
        raise InputError(u"Length cannot be negative - turn the angle by 180 instead.",
                         "length")
    if plan_length < 1e-9 and abs(rise) < 1e-9:
        raise InputError(u"Length and Rise are both zero - the segment has no size.",
                         "length")
    a = math.radians(plan_angle_deg)
    return (plan_length * math.cos(a), plan_length * math.sin(a), rise)


def describe_segment(p0, p1):
    """(true length, plan length, plan angle 0-360, rise) of one segment, mm/deg."""
    d = sub(p1, p0)
    plan = math.hypot(d[0], d[1])
    ang = math.degrees(math.atan2(d[1], d[0])) % 360.0 if plan > 1e-6 else 0.0
    if abs(ang - 360.0) < 1e-6:
        ang = 0.0
    return length(d), plan, ang, d[2]


def as_point(p):
    """(x, y, z) as floats - IronPython 2.7 cannot format ints with {:.0f}."""
    try:
        x, y, z = p
        return (float(x), float(y), float(z))
    except (TypeError, ValueError):
        raise TrayError(u"A route point is not a valid X, Y, Z value.")


def check_point(p):
    p = as_point(p)
    for v in p:
        if v != v or abs(v) > MAX_COORD_MM:
            raise TrayError(u"A point is outside the 10 km limit - check the typed values.")
    return p


# -- route cleaning --------------------------------------------------------------

def bend_angle(p0, p1, p2):
    """Change of direction at p1 in degrees (0 = straight on, 180 = back)."""
    return angle_between(sub(p1, p0), sub(p2, p1))


def slope_deg(v):
    """Slope of a direction in degrees (0 = level, 90 = straight up)."""
    return math.degrees(math.atan2(v[2], math.hypot(v[0], v[1])))


def is_compound(p0, p1, p2, tol=STRAIGHT_DEG):
    """True when the bend at p1 turns in plan AND changes slope at once.

    Revit has no single fitting for that; it needs two bends.
    """
    a, b = sub(p1, p0), sub(p2, p1)
    if math.hypot(a[0], a[1]) < 1e-6 or math.hypot(b[0], b[1]) < 1e-6:
        return False                    # a vertical leg: a normal vertical bend
    plan_turn = angle_between((a[0], a[1], 0.0), (b[0], b[1], 0.0))
    return plan_turn > tol and abs(slope_deg(a) - slope_deg(b)) > tol


def clean_route(points):
    """Tidy a point list before building trays.

    - drops a point that repeats the one before it
    - drops a middle point where the route goes straight on (no fitting needed)
    - rejects a route that doubles back on itself (180 degree bend)
    Returns (clean_points, notes). notes are human-readable lines.
    Raises TrayError when the route cannot be built.
    """
    notes = []
    pts = []
    for i, p in enumerate(points):
        p = check_point(p)
        if pts and length(sub(p, pts[-1])) < SAME_POINT_MM:
            notes.append(u"P{} repeats the previous point - removed.".format(i + 1))
            continue
        pts.append(p)
    if len(pts) < 2:
        raise TrayError(u"The route needs at least two different points.")

    changed = True
    while changed:
        changed = False
        for i in range(1, len(pts) - 1):
            ang = bend_angle(pts[i - 1], pts[i], pts[i + 1])
            if ang < STRAIGHT_DEG:
                notes.append(u"Point at {} is on a straight line - merged.".format(fmt_point(pts[i])))
                del pts[i]
                changed = True
                break
            if ang > REVERSE_DEG:
                raise TrayError(
                    u"The route turns back on itself at {} (about 180 degrees). "
                    u"Remove that point or add a side step.".format(fmt_point(pts[i])))
    return pts, notes


def check_segments(points, min_mm=MIN_SEGMENT_MM, warn_mm=None):
    """Reject segments Revit cannot build; warn about ones that are tight.

    warn_mm: segments shorter than this get a warning (fittings may not fit).
    Returns a list of warning lines.
    """
    warnings = []
    for i in range(len(points) - 1):
        seg = float(length(sub(points[i + 1], points[i])))
        if seg < min_mm:
            raise TrayError(u"Segment S{} is only {:.0f} mm long; the minimum is {:.0f} mm."
                            .format(i + 1, seg, min_mm))
        if warn_mm and len(points) > 2 and seg < warn_mm:
            warnings.append(u"S{} is {:.0f} mm - may be too short for the fittings."
                            .format(i + 1, seg))
    return warnings


# -- snapping ----------------------------------------------------------------

def cross3(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def ray_distance(point, ray_origin, ray_dir):
    """Shortest distance from point to the infinite line of sight."""
    d = unit(ray_dir)
    return length(cross3(sub(point, ray_origin), d))


def ray_at_z(ray_origin, ray_dir, z):
    """Where the line of sight crosses the level plane at height z.

    Falls back to the picked point at height z when the line is (nearly)
    level, e.g. a 3D view looking straight from the side.
    """
    if abs(ray_dir[2]) < 1e-6:
        return (ray_origin[0], ray_origin[1], z)
    t = (z - ray_origin[2]) / ray_dir[2]
    return (ray_origin[0] + ray_dir[0] * t, ray_origin[1] + ray_dir[1] * t, z)


def nearest_target(targets, ray_origin, ray_dir, radius):
    """The snap target closest to the line of sight within radius, or None.

    targets: objects with a .point attribute (mm tuple).
    Ties are broken by distance to the camera side of the ray (closest first).
    """
    best, best_key = None, None
    d = unit(ray_dir)
    for target in targets:
        dist = ray_distance(target.point, ray_origin, d)
        if dist > radius:
            continue
        key = (round(dist, 3), dot(sub(target.point, ray_origin), d))   # smaller = nearer the camera
        if best_key is None or key < best_key:
            best, best_key = target, key
    return best


STRAIGHT, ELBOW, OVERLAP = "straight", "elbow", "overlap"


def classify_join(existing_out, new_out, tol_deg=1.0):
    """How a new tray end meets an existing free end.

    Both vectors point OUT of their element at the joint.
    Opposite (180) = continue straight on; same (0) = new tray runs back
    over the existing one; anything else = a bend.
    """
    ang = angle_between(existing_out, new_out)
    if ang > 180.0 - tol_deg:
        return STRAIGHT
    if ang < tol_deg:
        return OVERLAP
    return ELBOW


# -- pivot / rotation ----------------------------------------------------------

def rotate_vec(v, axis, angle_deg):
    """Rotate vector v about a unit axis (right-hand rule), Rodrigues formula."""
    k = unit(axis)
    a = math.radians(angle_deg)
    c, s = math.cos(a), math.sin(a)
    kxv = cross3(k, v)
    kdv = dot(k, v)
    return (v[0] * c + kxv[0] * s + k[0] * kdv * (1 - c),
            v[1] * c + kxv[1] * s + k[1] * kdv * (1 - c),
            v[2] * c + kxv[2] * s + k[2] * kdv * (1 - c))


def rotate_point(p, origin, axis, angle_deg):
    return add(origin, rotate_vec(sub(p, origin), axis, angle_deg))


def line_gap(p1, d1, p2, d2):
    """Shortest distance between two infinite lines (0 = they meet)."""
    n = cross3(d1, d2)
    if length(n) < 1e-9:                         # parallel
        return ray_distance(p2, p1, d1)
    return abs(dot(sub(p2, p1), unit(n)))


def closest_meeting_point(p1, d1, p2, d2):
    """Midpoint of the shortest link between two lines (their corner)."""
    d1, d2 = unit(d1), unit(d2)
    w = sub(p1, p2)
    a, b, c = dot(d1, d1), dot(d1, d2), dot(d2, d2)
    d, e = dot(d1, w), dot(d2, w)
    den = a * c - b * b
    if abs(den) < 1e-12:
        return p1
    s = (b * e - c * d) / den
    t = (a * e - b * d) / den
    q1 = add(p1, scale3(d1, s))
    q2 = add(p2, scale3(d2, t))
    return scale3(add(q1, q2), 0.5)


def scale3(v, k):
    return (v[0] * k, v[1] * k, v[2] * k)


MEET_MM = 2.0
LEVEL_SLOPE = 0.0035        # about 0.2 deg: Revit treats flatter trays as level


def is_level(direction):
    d = unit(direction)
    return abs(d[2]) < LEVEL_SLOPE


def rolls_level_tray(seg_dir, axis, angle_deg):
    """True when turning a level tray would leave it level but rolled -
    a turn Revit refuses ("Horizontal cable tray cannot be rotated").

    Turning in plan (vertical axis) is fine; tilting it to a slope is fine.
    """
    if not is_level(seg_dir) or abs(math.fmod(angle_deg, 360.0)) < 1e-6:
        return False
    if abs(unit(axis)[2]) > 0.9999:
        return False
    return is_level(rotate_vec(seg_dir, axis, angle_deg))


def is_quarter_turn(angle_deg):
    r = math.fmod(abs(angle_deg), 90.0)
    return r < 1e-6 or 90.0 - r < 1e-6


def predict_join(out_p, out_dir, in_p, in_dir):
    """Can two free tray ends be joined again? Directions point OUT of each tray.

    Returns (ok, kind, reason). kind: straight / elbow / overlap.
    """
    kind = classify_join(out_dir, in_dir)
    if kind == OVERLAP:
        return False, kind, u"the trays would fold back over each other"
    gap = line_gap(out_p, out_dir, in_p, in_dir)
    if gap > MEET_MM:
        return False, kind, u"the tray lines no longer meet ({:.0f} mm apart)".format(float(gap))
    if kind == ELBOW:
        corner = closest_meeting_point(out_p, out_dir, in_p, in_dir)
        # the corner must lie ahead of both free ends, not behind them
        if dot(sub(corner, out_p), out_dir) < -MEET_MM or dot(sub(corner, in_p), in_dir) < -MEET_MM:
            return True, kind, u"a tray will be shortened to fit the bend"
    return True, kind, u""


def fmt_point(p):
    return u"({:.0f}, {:.0f}, {:.0f})".format(float(p[0]), float(p[1]), float(p[2]))


def justified_center_z(level_elev_mm, offset_mm, justification, height_mm):
    """Centre-line elevation for a horizontal tray.

    justification: 'Bottom' (offset = underside), 'Center', or 'Top'.
    """
    if justification == "Bottom":
        return level_elev_mm + offset_mm + height_mm / 2.0
    if justification == "Top":
        return level_elev_mm + offset_mm - height_mm / 2.0
    return level_elev_mm + offset_mm
