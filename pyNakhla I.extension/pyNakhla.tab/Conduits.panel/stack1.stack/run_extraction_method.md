# Single Conduit Run Extraction Method

Saved: 2026-06-29

Purpose:

Use Revit MEP connector topology to start from one conduit/run element, walk through
physically connected elements, and collect the run. This is useful as the first step
before ordering conduit segments for cable pulling, parameter copying, or run reports.

Original Dynamo Python method:

```python
import clr
import math

clr.AddReference("RevitServices")
import RevitServices
from RevitServices.Persistence import DocumentManager
from RevitServices.Transactions import TransactionManager
doc = DocumentManager.Instance.CurrentDBDocument

clr.AddReference("RevitAPI")
import Autodesk
from Autodesk.Revit.DB import *

clr.AddReference("RevitNodes")
import Revit
clr.ImportExtensions(Revit.Elements)
clr.ImportExtensions(Revit.GeometryConversion)

# The inputs to this node will be stored as a list in the IN variables.
if isinstance(IN[0], list):
    element = UnwrapElement(IN[0])
    toggle = 0
else:
    element = [UnwrapElement(IN[0])]
    toggle = 1

def nextElements(elem):
    listout = []
    try:
        connectors = elem.ConnectorManager.Connectors
    except:
        connectors = elem.MEPModel.ConnectorManager.Connectors

    for conn in connectors:
        for c in conn.AllRefs:
            if c.Owner.Id.Equals(elem.Id):
                continue
            elif c.Owner.GetType() == Mechanical.MechanicalSystem:
                continue
            else:
                newelem = c.Owner
            listout.append(newelem)

    return listout

def systemcheck(elem):
    if elem.GetType() == Mechanical.MechanicalSystem or elem.GetType() == Plumbing.PipingSystem:
        return True
    else:
        return False

def collector(elem):
    cont = 0
    for x in nextElements(elem):
        if x.Id in lookup:
            cont += 1
        else:
            item = doc.GetElement(x.Id)
            if systemcheck(item):
                return elem
            else:
                lookup[x.Id] = item
                collector(x)

    if cont == len(nextElements(elem)):
        return elem

listout = []
for x in element:
    lookup = {}
    collector(x)
    listout.append(lookup.values())

# Assign your output to the OUT variable.
if toggle:
    OUT = lookup.values()
else:
    OUT = listout
```

Implementation notes for pyRevit:

- For conduit ordering, treat each conduit/fitting as a graph node and each physical
  connector reference as an edge.
- Start from the selected conduit, collect only `OST_Conduit` and
  `OST_ConduitFitting` categories.
- Find endpoints by locating nodes with one valid connected neighbor.
- Walk from one endpoint to the other to produce an ordered segment list.
- Use `list(lookup.values())` when adapting this Dynamo code so the result is a
  normal Python list.
- Avoid recursion for large conduit runs; a queue/stack traversal is safer.

