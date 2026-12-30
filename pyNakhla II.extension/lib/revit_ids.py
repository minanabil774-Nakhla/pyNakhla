# -*- coding: utf-8 -*-
"""ElementId <-> number in Revit 2023 to 2026+.

Revit 2026 removed ElementId.IntegerValue, and there IronPython cannot tell which
ElementId(...) constructor a plain int means, so the 64-bit type has to be explicit."""


def id_value(element_id):
    """Integer of an ElementId (a number is returned as an int)."""
    if hasattr(element_id, "Value"):            # Revit 2024+
        return int(element_id.Value)
    if hasattr(element_id, "IntegerValue"):     # Revit 2023
        return int(element_id.IntegerValue)
    return int(element_id)


def make_id(value):
    """ElementId from its number."""
    from Autodesk.Revit.DB import ElementId
    from System import Int64
    try:
        return ElementId(Int64(int(value)))
    except Exception:
        return ElementId(int(value))            # Revit 2023: 32-bit ids only
