# -*- coding: utf-8 -*-
"""Select physically connected conduit, cable tray and duct runs."""
from collections import deque

from pyrevit import DB, forms, revit, script
from Autodesk.Revit.UI.Selection import ISelectionFilter, ObjectType
from Autodesk.Revit.Exceptions import OperationCanceledException
from System.Collections.Generic import List

__title__ = "Select Run"
__doc__ = ("Select whole connected runs from selected conduits, cable trays, "
           "ducts or their fittings.")
__Version__ = "0.2"
__Author__ = "Mina Nabil Zakaria"

TITLE = "Select Run"


def id_value(element_id):
    # Revit 2024+ uses 64-bit ElementId.Value.
    try:
        return element_id.Value
    except AttributeError:
        return element_id.IntegerValue


ALLOWED = (int(DB.BuiltInCategory.OST_Conduit),
           int(DB.BuiltInCategory.OST_ConduitFitting),
           int(DB.BuiltInCategory.OST_CableTray),
           int(DB.BuiltInCategory.OST_CableTrayFitting),
           int(DB.BuiltInCategory.OST_DuctCurves),
           int(DB.BuiltInCategory.OST_FlexDuctCurves),
           int(DB.BuiltInCategory.OST_DuctFitting),
           # In-line dampers etc., so runs do not stop at every accessory.
           int(DB.BuiltInCategory.OST_DuctAccessory))
PHYSICAL = (DB.ConnectorType.End, DB.ConnectorType.Curve,
            DB.ConnectorType.Physical)


def is_run_element(element):
    return (element is not None and element.Category is not None
            and id_value(element.Category.Id) in ALLOWED)


class RunFilter(ISelectionFilter):
    def AllowElement(self, element):
        return is_run_element(element)

    def AllowReference(self, reference, point):
        return False


def connectors(element):
    # Conduit, CableTray, Duct and FlexDuct derive from MEPCurve;
    # fittings and accessories are FamilyInstances with an MEPModel.
    if isinstance(element, DB.MEPCurve):
        manager = element.ConnectorManager
    else:
        model = getattr(element, "MEPModel", None)
        manager = model.ConnectorManager if model is not None else None
    if manager is None:
        raise ValueError("Element has no connector manager")
    return manager.Connectors


def collect_run(seeds):
    pending = deque(seeds)
    visited = set()
    found = []
    errors = []
    while pending:
        element = pending.popleft()
        key = id_value(element.Id)
        if key in visited:
            continue
        visited.add(key)
        found.append(element.Id)
        try:
            for connector in connectors(element):
                if connector.ConnectorType not in PHYSICAL:
                    continue
                for other in connector.AllRefs:
                    owner = other.Owner
                    if (not is_run_element(owner)
                            or id_value(owner.Id) in visited
                            or other.ConnectorType not in PHYSICAL):
                        continue
                    if connector.IsConnectedTo(other):
                        pending.append(owner)
        except Exception as exc:
            errors.append((key, str(exc)))
    return found, errors


def main():
    doc = revit.doc
    uidoc = revit.uidoc
    if doc is None or uidoc is None or doc.IsFamilyDocument:
        forms.alert("Open a Revit project to select conduit, cable tray "
                    "or duct runs.",
                    title=TITLE)
        return

    seeds = [doc.GetElement(eid) for eid in uidoc.Selection.GetElementIds()]
    seeds = [element for element in seeds if is_run_element(element)]
    if not seeds:
        try:
            refs = uidoc.Selection.PickObjects(
                ObjectType.Element, RunFilter(),
                "Select conduits, cable trays, ducts or their fittings, "
                "then click Finish.")
        except OperationCanceledException:
            return
        seeds = [doc.GetElement(ref.ElementId) for ref in refs]
    if not seeds:
        return

    try:
        result, errors = collect_run(seeds)
        if errors:
            logger = script.get_logger()
            for eid, message in errors:
                logger.warning("Could not inspect element %s: %s", eid, message)
            forms.alert(
                "Could not inspect connections on {0} element(s).\n"
                "Selection was left unchanged to avoid an incomplete run.\n"
                "See the output for element IDs and error details.".format(len(errors)),
                title=TITLE)
            return
        uidoc.Selection.SetElementIds(List[DB.ElementId](result))
    except Exception as exc:
        script.get_logger().exception("Could not select runs")
        forms.alert("Could not select runs:\n{0}".format(exc), title=TITLE)


if __name__ == "__main__":
    main()
