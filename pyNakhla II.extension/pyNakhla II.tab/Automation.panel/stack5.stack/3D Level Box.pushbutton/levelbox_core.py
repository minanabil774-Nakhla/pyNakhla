# -*- coding: utf-8 -*-
"""Shared code for 3D Level Box (script.py and config.py).

Sets the bottom and top of a 3D view's section box from two levels plus typed
offsets, so a storey can be cut exactly without dragging the box grips.

pyRevit / IronPython 2.7 & CPython 3, Revit 2023-2027.
"""

from Autodesk.Revit.DB import FilteredElementCollector, Level, View3D
from pyrevit import script

TITLE = "3D Level Box"
MM_PER_FOOT = 304.8

# AppDomain slots shared by script.py (live overlay) and config.py (Shift+Click)
OVERLAY_KEY = "pyNakhla.LevelBox.Overlay"
SETTINGS_KEY = "pyNakhla.LevelBox.Settings"
TOL = 1e-6

DEFAULTS = {
    "bottom_level": "",       # level name; empty = lowest level in the model
    "top_level": "",          # level name; empty = the level above the bottom one
    "bottom_offset_mm": 0.0,
    "top_offset_mm": 0.0,
    "show_window": True,      # False = apply the saved levels and offsets, no live panel
    "grow_mm": 500.0,         # how far each -/+ click moves every side of the box in plan
}
TEXT_KEYS = ("bottom_level", "top_level")
NUMBER_KEYS = ("bottom_offset_mm", "top_offset_mm", "grow_mm")
BOOL_KEYS = ("show_window",)


# ---------------------------------------------------------------- settings

def _to_bool(value, default):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _to_float(value, default):
    try:
        return float(value)
    except Exception:
        return default


def load_settings():
    settings = dict(DEFAULTS)
    try:
        config = script.get_config()
    except Exception:
        return settings

    def raw(name):
        try:
            return config.get_option(name, None)
        except Exception:
            return None

    for name in TEXT_KEYS:
        value = raw(name)
        settings[name] = u"{}".format(value) if value is not None else DEFAULTS[name]
    for name in NUMBER_KEYS:
        settings[name] = _to_float(raw(name), DEFAULTS[name])
    for name in BOOL_KEYS:
        settings[name] = _to_bool(raw(name), DEFAULTS[name])
    return settings


def save_settings(settings):
    config = script.get_config()
    for name in TEXT_KEYS:
        config.set_option(name, u"{}".format(settings[name]))
    for name in NUMBER_KEYS:
        config.set_option(name, float(settings[name]))
    for name in BOOL_KEYS:
        config.set_option(name, bool(settings[name]))
    script.save_config()


# ---------------------------------------------------------------- numbers

def to_mm(feet):
    return feet * MM_PER_FOOT


def to_feet(mm):
    return mm / MM_PER_FOOT


def parse_mm(text, label):
    """Read a typed number in mm. Accepts '1200', '-150', '+3.5', '3,5'."""
    clean = (text or u"").strip().replace(u" ", u"")
    if u"," in clean and u"." not in clean:
        clean = clean.replace(u",", u".")
    else:
        clean = clean.replace(u",", u"")
    try:
        return float(clean)
    except Exception:
        raise ValueError(u"{} must be a number (mm).".format(label))


def fmt_mm(value, signed=False):
    value = float(value)      # IronPython can't format an int with a precision
    text = u"{:+.1f}".format(value) if signed else u"{:.1f}".format(value)
    if text.endswith(u".0"):
        text = text[:-2]
    if text in (u"-0", u"+0", u"0"):
        text = u"+0" if signed else u"0"
    return text


# ---------------------------------------------------------------- levels

def element_name(element):
    try:
        return element.Name
    except Exception:
        return u""


def _height_key(level):
    """Height rounded to 0.1 mm, so levels at the same height sort by name, not by float noise."""
    return round(to_mm(level.ProjectElevation), 1)


def sorted_levels(doc):
    levels = list(FilteredElementCollector(doc).OfClass(Level).WhereElementIsNotElementType())
    return sorted(levels, key=lambda lv: (_height_key(lv), element_name(lv).lower()))


def next_level_above(levels, level):
    """First level at least 1 mm higher than level, or None. levels must be sorted."""
    limit = level.ProjectElevation + to_feet(1.0)
    for other in levels:
        if other.ProjectElevation >= limit:
            return other
    return None


def level_label(level):
    """Name plus the elevation shown on the level head, e.g. 'Level 02   (+3200 mm)'."""
    return u"{}   ({} mm)".format(element_name(level), fmt_mm(to_mm(level.Elevation), signed=True))


def find_level(levels, name):
    for level in levels:
        if element_name(level) == name:
            return level
    return None


def resolve_levels(levels, settings):
    """Return (bottom, top, notes). Missing names fall back to the lowest level and the one above."""
    notes = []
    if not levels:
        return None, None, [u"The model has no levels."]
    bottom = find_level(levels, settings["bottom_level"]) if settings["bottom_level"] else None
    if bottom is None:
        if settings["bottom_level"]:
            notes.append(u"Bottom level '{}' not found - using the lowest level.".format(settings["bottom_level"]))
        bottom = levels[0]
    top = find_level(levels, settings["top_level"]) if settings["top_level"] else None
    if top is None:
        if settings["top_level"]:
            notes.append(u"Top level '{}' not found - using the level above the bottom one.".format(settings["top_level"]))
        top = next_level_above(levels, bottom)
        if top is None:
            top = bottom
            notes.append(u"No level above '{}' - the top uses the same level; give it a positive offset.".format(
                element_name(bottom)))
    return bottom, top, notes


def internal_z(level, offset_mm):
    """Model (internal) Z in feet of a point offset_mm above the level."""
    return level.ProjectElevation + to_feet(offset_mm)


def shown_elevation_mm(level, offset_mm):
    """Elevation as Revit shows it on the level head (project base / survey point), in mm."""
    return to_mm(level.Elevation) + offset_mm


def offset_from_shown_elevation(level, elevation_mm):
    return elevation_mm - to_mm(level.Elevation)


# ---------------------------------------------------------------- section box

def check_view(view):
    """Return an error message, or None when the view's section box can be set."""
    if not isinstance(view, View3D) or view.IsTemplate:
        return u"Open a 3D view first."
    try:
        if view.IsLocked:
            return u"This 3D view is locked. Unlock it to change its section box."
    except Exception:
        pass
    return None


def current_box_z(view):
    """(bottom, top) internal Z in feet of the active section box, or None."""
    if not view.IsSectionBoxActive:
        return None
    box = view.GetSectionBox()
    origin_z = box.Transform.Origin.Z
    if abs(box.Transform.BasisZ.Z - 1.0) > TOL:
        return None
    return origin_z + box.Min.Z, origin_z + box.Max.Z


def set_box_z(doc, view, bottom_z, top_z):
    """Turn the section box on (keeping its plan extents) and set its bottom/top. Needs an open transaction."""
    if top_z - bottom_z < to_feet(1.0):
        raise ValueError(u"The top must be above the bottom.")
    if not view.IsSectionBoxActive:
        view.IsSectionBoxActive = True      # Revit sizes it around the model
        doc.Regenerate()
    box = view.GetSectionBox()
    transform = box.Transform
    if abs(transform.BasisZ.Z - 1.0) > TOL:
        raise ValueError(u"The section box is tilted. Reset it (turn Section Box off and on) and try again.")
    origin_z = transform.Origin.Z
    from Autodesk.Revit.DB import XYZ
    box.Min = XYZ(box.Min.X, box.Min.Y, bottom_z - origin_z)
    box.Max = XYZ(box.Max.X, box.Max.Y, top_z - origin_z)
    view.SetSectionBox(box)


def plan_size_mm(view):
    """(width, depth) of the active section box in plan, in mm, or None."""
    if not view.IsSectionBoxActive:
        return None
    box = view.GetSectionBox()
    return to_mm(box.Max.X - box.Min.X), to_mm(box.Max.Y - box.Min.Y)


def grow_box_xy(view, grow_mm):
    """Move all four plan sides of the section box out (grow_mm > 0) or in (< 0).
    Top and bottom are not touched. Needs an open transaction."""
    if not view.IsSectionBoxActive:
        raise ValueError(u"Section box is off - turn it on first.")
    box = view.GetSectionBox()
    d = to_feet(grow_mm)
    smallest = min(box.Max.X - box.Min.X, box.Max.Y - box.Min.Y)
    if smallest + 2 * d < to_feet(10.0):
        raise ValueError(u"The box is too small to shrink by {} mm.".format(fmt_mm(-grow_mm)))
    from Autodesk.Revit.DB import XYZ
    box.Min = XYZ(box.Min.X - d, box.Min.Y - d, box.Min.Z)
    box.Max = XYZ(box.Max.X + d, box.Max.Y + d, box.Max.Z)
    view.SetSectionBox(box)
