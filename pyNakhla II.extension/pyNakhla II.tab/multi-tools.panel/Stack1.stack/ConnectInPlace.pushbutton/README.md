# Connect In Place — pyRevit button

## Install

Extract the ZIP. Copy the entire `ConnectInPlace.pushbutton` folder into a panel in your pyRevit extension, for example:

`YourTools.extension/MEP.tab/Tools.panel/ConnectInPlace.pushbutton/`

Reload pyRevit. Designed for the IronPython engine and Revit 2023 or later; live Revit compatibility has not been tested here.

## Use

1. Select the elements you want to connect to each other, then click **Connect In Place**. With no selection, the button asks you to select elements.
2. Choose **1 mm** or **2.5 mm**.
3. Read the results in the pyRevit output window. One Undo reverses the accepted connections. Cancel during processing undoes the whole run.

## Scope and rules

- Category-independent discovery of physical End connectors through ConnectorManager or MEPModel. Intended for pipes, ducts, conduits, cable trays, fittings, accessories, and equipment with supported connectors. Revit remains the final authority on which connections are allowed.
- Only selected elements are candidates. Unselected connected neighbors are inspected for placement changes, but are not connection candidates.
- Elements without usable physical End connectors are skipped. This is not Join Geometry, electrical circuit creation, wire drawing, or connector creation. Linked elements cannot be edited.
- Pairs must be in the same connector domain, have matching profiles and dimensions, and face each other within one degree. Assigned piping/HVAC system types must not conflict.
- If a connector has several compatible nearby candidates, its pairs are skipped instead of guessing.
- Tolerance is a search radius, not a command to close the gap. A nearby pair may still be rejected by Revit.
- No Move, Rotate, curve-edit, or fitting-creation API is called. If ConnectTo itself introduces a fitting or another non-system element, the attempt is rolled back.
- Connector frames, connector dimensions, family transforms, location points, and sampled location curves are compared across the physically connected network before and after each attempt, including after transaction commit. Detected changes roll back that pair. Numerical comparison epsilon is 0.00003048 mm.
- Connections that produce Revit failures, including warnings, are rolled back and reported. Existing connected ends are not disconnected.
- Processing includes network snapshots and document element-ID checks for each pair. Large connected networks may therefore take time even though candidate searching uses spatial buckets.

## Validation

Python syntax and nine isolated checks passed for tolerance boundaries, connected ends, size/domain/orientation rejection, and movement comparison. These checks use stand-ins for Revit objects; they do not establish Revit API runtime compatibility.

Live checks still needed in a test model: direct pipe/duct/conduit/tray connections; fitting-to-run connections; equipment connectors; both tolerances; a case Revit tries to move; automatic fitting rejection; occupied or incompatible ends; ambiguous candidates; worksharing restrictions; Cancel and Undo.
