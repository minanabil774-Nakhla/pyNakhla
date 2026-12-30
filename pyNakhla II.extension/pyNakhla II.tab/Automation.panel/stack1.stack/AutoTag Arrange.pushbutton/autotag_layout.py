# -*- coding: utf-8 -*-
"""Pure 2D layout math for Auto Tag + Arrange (no Revit imports, testable anywhere).

View coordinates: x to the right, y up, origin at the first picked point of
the alignment line (P1). The line runs from P1 toward P2.

* Tags go into fixed slots along the line at an equal pitch, starting at P1
  (or spread evenly over the whole drawn line).
* Every tag keeps the same distance (offset) from the line.
* Tags are assigned to slots so leaders do not cross each other or other tags:
  start in element order, then swap pairs while that reduces crossings.

Revit attaches a tag leader to the tag's left or right side at mid-height, so
the last leader segment always enters the tag horizontally.

Leader styles
  straight : element -> tag, one straight line (elbow placed on that line).
  orthogonal: element -> straight up/down to the tag's height -> straight across
             into the tag (90-degree leaders).
  angled   : element -> elbow at the dial angle, then a horizontal shoulder.
"""

import math

EPS = 1e-9
TOL = 1e-6  # feet

BEYOND = "beyond"   # tags on the far side of the line from the elements
INSIDE = "inside"   # tags between the elements and the line
STRAIGHT = "straight"
ORTHO = "orthogonal"
ANGLED = "angled"


# --------------------------------------------------------------------------
# Small geometry helpers
# --------------------------------------------------------------------------

def _orient(a, b, c):
    value = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    if abs(value) < EPS:
        return 0
    return 1 if value > 0 else -1


def segments_cross(p1, p2, q1, q2):
    """Proper crossing of two segments (touching at an end does not count)."""
    o1, o2 = _orient(p1, p2, q1), _orient(p1, p2, q2)
    o3, o4 = _orient(q1, q2, p1), _orient(q1, q2, p2)
    return o1 * o2 < 0 and o3 * o4 < 0


def segment_hits_rect(p1, p2, rect):
    """True if the segment passes through the (slightly shrunk) rectangle."""
    x0, y0, x1, y1 = rect[0] + TOL, rect[1] + TOL, rect[2] - TOL, rect[3] - TOL
    if x0 >= x1 or y0 >= y1:
        return False
    for p in (p1, p2):
        if x0 < p[0] < x1 and y0 < p[1] < y1:
            return True
    corners = ((x0, y0), (x1, y0), (x1, y1), (x0, y1))
    for k in range(4):
        if segments_cross(p1, p2, corners[k], corners[(k + 1) % 4]):
            return True
    return False


def _length(segments):
    return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in segments)


# --------------------------------------------------------------------------
# Layout
# --------------------------------------------------------------------------

class _Frame(object):
    """Everything that does not depend on which tag sits in which slot."""

    def __init__(self, entries, line_dx, line_dy, angle_deg, style, align,
                 offset, gap, shoulder, fill, pitch_override=0.0):
        self.entries = entries
        self.column = abs(line_dy) > abs(line_dx)
        along_delta = line_dy if self.column else line_dx
        self.direction = 1.0 if along_delta >= 0 else -1.0
        length = abs(along_delta)

        self.style, self.align = style, align
        self.offset, self.shoulder = float(offset), float(shoulder)
        radians = math.radians(angle_deg)
        sin_a, cos_a = abs(math.sin(radians)), abs(math.cos(radians))
        self.run_per_rise = None if sin_a < 1e-6 else cos_a / sin_a

        across = [e["x"] if self.column else e["y"] for e in entries]
        total = sum(1 if value > 0 else -1 for value in across)
        elements_side = 1.0 if total > 0 else -1.0
        self.tag_side = -elements_side if align == BEYOND else elements_side

        sizes = [e["h"] if self.column else e["w"] for e in entries]
        slot_size = max(sizes) if sizes else 0.0
        count = len(entries)
        pitch = slot_size + gap
        if pitch_override and pitch_override > 0:
            pitch = float(pitch_override)
        if fill and count > 1:
            spread = (length - slot_size) / (count - 1)
            if spread > pitch:
                pitch = spread
        self.pitch = pitch
        self.slots = [self.direction * (slot_size / 2.0 + k * pitch) for k in range(count)]

    def geometry(self, index, slot):
        """Tag centre, rectangle and leader for entry `index` in slot `slot`."""
        entry = self.entries[index]
        ax, ay, w, h = entry["x"], entry["y"], entry["w"], entry["h"]
        position = self.slots[slot]
        side = self.tag_side
        if self.column:
            cx, cy = side * (self.offset + w / 2.0), position
            if self.align == BEYOND:
                qx = side * self.offset
            else:
                qx = side * (self.offset + w)
        else:
            cx, cy = position, side * (self.offset + h / 2.0)
            qx = cx - w / 2.0 if ax < cx else cx + w / 2.0
        attach = (qx, cy)
        end = (ax, ay)
        # With a fixed spacing tighter than Revit's tag box, use the slot size for
        # collision checks so neighbouring boxes don't count as obstacles.
        if self.column:
            half_w, half_h = w / 2.0, min(h, self.pitch) / 2.0
        else:
            half_w, half_h = min(w, self.pitch) / 2.0, h / 2.0
        rect = (cx - half_w, cy - half_h, cx + half_w, cy + half_h)

        adjusted = False
        if self.style == STRAIGHT:
            elbow = ((ax + qx) / 2.0, (ay + cy) / 2.0)
            segments = [(end, attach)]
        elif self.style == ORTHO:
            facing = (qx - ax) * (self.tag_side if self.column else 1.0)
            if abs(qx - ax) < TOL or abs(cy - ay) < TOL:
                elbow = ((ax + qx) / 2.0, (ay + cy) / 2.0)  # already in line
            elif self.column and facing < 0:
                # Element sits on the tag side of the attach point: a horizontal
                # run would go through the tag, so turn before reaching it.
                run_dir = 1.0 if qx >= ax else -1.0
                elbow = (qx - run_dir * min(self.shoulder, abs(qx - ax) / 2.0), cy)
                adjusted = True
            else:
                elbow = (ax, cy)
            segments = [(end, elbow), (elbow, attach)]
        else:
            rise = abs(cy - ay)
            run_dir = 1.0 if qx >= ax else -1.0
            available = abs(qx - ax)
            if rise < TOL:
                elbow = ((ax + qx) / 2.0, cy)
            elif self.run_per_rise is not None and \
                    rise * self.run_per_rise <= available - self.shoulder + TOL:
                elbow = (ax + run_dir * rise * self.run_per_rise, cy)
            else:
                # The angle can't reach this slot: keep the shoulder, bend the angle.
                elbow = (qx - run_dir * min(self.shoulder, available / 2.0), cy)
                adjusted = True
            segments = [(end, elbow), (elbow, attach)]
        return {
            "centre": (cx, cy), "rect": rect, "end": end, "elbow": elbow,
            "segments": segments, "adjusted": adjusted,
            "length": _length(segments),
        }


def _conflicts(a, b):
    count = 0
    for p1, p2 in a["segments"]:
        for q1, q2 in b["segments"]:
            if segments_cross(p1, p2, q1, q2):
                count += 1
        if segment_hits_rect(p1, p2, b["rect"]):
            count += 1
    for q1, q2 in b["segments"]:
        if segment_hits_rect(q1, q2, a["rect"]):
            count += 1
    return count


def plan(entries, line_dx, line_dy, angle_deg, style=STRAIGHT, align=BEYOND,
         offset=0.0, gap=0.0, shoulder=0.0, fill=False, pitch=0.0,
         max_passes=25):
    """Lay tags out along the line.

    entries: dicts with x, y (leader end, relative to P1) and w, h (tag size).
    line_dx, line_dy: P2 - P1 in view coordinates.
    Returns (results, info). results[i] belongs to entries[i] and holds
    centre, elbow, end, adjusted, slot. info holds column, crossings, adjusted.
    """
    count = len(entries)
    if count == 0:
        return [], {"column": abs(line_dy) > abs(line_dx), "crossings": 0,
                    "adjusted": 0, "pitch": 0.0}
    frame = _Frame(entries, line_dx, line_dy, angle_deg, style, align,
                   offset, gap, shoulder, fill, pitch)

    # Initial order: elements sorted along the line in the slot direction.
    along_key = (lambda i: entries[i]["y"]) if frame.column else (lambda i: entries[i]["x"])
    order = sorted(range(count), key=lambda i: frame.direction * along_key(i))
    slot_of = [0] * count
    for slot, index in enumerate(order):
        slot_of[index] = slot
    geo = [frame.geometry(i, slot_of[i]) for i in range(count)]

    def item_score(i, skip):
        crossings = 0
        for j in range(count):
            if j != i and j != skip:
                crossings += _conflicts(geo[i], geo[j])
        return crossings

    def pair_cost(a, b):
        crossings = item_score(a, b) + item_score(b, a) + _conflicts(geo[a], geo[b])
        adjusted = int(geo[a]["adjusted"]) + int(geo[b]["adjusted"])
        return (crossings, adjusted, geo[a]["length"] + geo[b]["length"])

    for _ in range(max_passes):
        improved = False
        for a in range(count):
            for b in range(a + 1, count):
                before = pair_cost(a, b)
                old_a, old_b = geo[a], geo[b]
                slot_of[a], slot_of[b] = slot_of[b], slot_of[a]
                geo[a] = frame.geometry(a, slot_of[a])
                geo[b] = frame.geometry(b, slot_of[b])
                after = pair_cost(a, b)
                better = (after[0] < before[0] or
                          (after[0] == before[0] and after[1] < before[1]) or
                          (after[0] == before[0] and after[1] == before[1]
                           and after[2] < before[2] - 1e-6))
                if better:
                    improved = True
                else:
                    slot_of[a], slot_of[b] = slot_of[b], slot_of[a]
                    geo[a], geo[b] = old_a, old_b
        if not improved:
            break

    crossings = 0
    for i in range(count):
        for j in range(i + 1, count):
            crossings += _conflicts(geo[i], geo[j])
    results = []
    for i in range(count):
        g = geo[i]
        results.append({
            "ok": True, "centre": g["centre"], "elbow": g["elbow"],
            "end": g["end"], "adjusted": g["adjusted"], "slot": slot_of[i],
        })
    info = {
        "column": frame.column, "crossings": crossings,
        "adjusted": sum(1 for g in geo if g["adjusted"]), "pitch": frame.pitch,
    }
    return results, info
