SELECT RUN - pyRevit button

USE
1. Select one or more conduits, cable trays, ducts (rigid or flex) or their
   fittings, then click Select Run.
   If nothing suitable is selected, pick elements and click Finish.
   Escape cancels without changing the current selection.

SUPPORTED CATEGORIES
- Conduits and conduit fittings
- Cable trays and cable tray fittings
- Ducts, flex ducts, duct fittings and duct accessories (dampers etc.)

BEHAVIOR
- Selects each seed's physically connected component.
- Traverses elbows, tees, transitions, couplings and in-line accessories in
  both directions.
- Includes every connected branch at multiway fittings.
- Stops at equipment, air terminals, boxes outside the supported categories,
  and open ends.
- Does not bridge visually touching but unconnected elements.
- Ignores unrelated preselected objects; replaces selection with the run(s).
- Host project only; linked elements are not traversed.
- No model transaction, permanent changes, or persistent dialog.
- If connector inspection fails, keeps the original selection and reports IDs.
- Traverses only reachable elements; does not scan all elements in the model.

VALIDATION
Live Revit/pyRevit execution is required to validate against your project.
Suggested checks: elbow chain; multiple separate runs; connected branch;
closed loop; equipment endpoint; touching but disconnected element;
duct run through a damper; duct ending at an air terminal; Esc cancel.

API REFERENCE
https://help.autodesk.com/cloudhelp/2026/ENU/Revit-API-MainReference/files/html/11e07082-b3f2-26a1-de79-16535f44716c.htm
