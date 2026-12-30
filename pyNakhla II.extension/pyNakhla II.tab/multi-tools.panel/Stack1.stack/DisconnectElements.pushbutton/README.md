# Disconnect Elements — pyRevit button

## Install

Extract this ZIP and copy `DisconnectElements.pushbutton` into the same pyRevit panel folder as your Connect In Place button, for example:

`YourTools.extension/MEP.tab/Tools.panel/DisconnectElements.pushbutton/`

Reload pyRevit. This button is standalone; the Connect In Place button is not a dependency.

## Use

1. Select elements and click **Disconnect Elements**. With no selection, pick elements when prompted and click Finish.
2. Choose the scope:
   - **All connections of selected elements:** disconnects their physical links to both selected and unselected neighbors.
   - **Between selected elements only:** disconnects a link only when both owners are selected.
3. Review the result table. Connector pairs are deduplicated so each is processed once.

No tolerance is needed: the command acts on existing connections, not nearby geometry. No intentional movement, resizing, fitting removal, or element deletion is performed. Elements may still visually touch after disconnection.

The discovery is category-independent and supports physical End, Curve, and Physical connectors exposed through ConnectorManager or MEPModel. Intended for pipes, ducts, conduits, cable trays, fittings, accessories, and equipment where Revit supports DisconnectFrom. Unsupported elements are skipped; inspection issues and rejected operations are reported. Linked elements cannot be edited.

This does not delete electrical circuits, disconnect logical system references, unjoin wall/beam geometry, or split an element.

## Verification and undo

The button snapshots the physically connected network before each attempt. It compares connector frames and sizes, location points, family transforms, and sampled location curves before and after commit. Detected movement, size changes, disappearance of network elements, or new non-system elements cause rollback of that attempt. Numerical position epsilon is 0.00003048 mm. Revit system objects may regenerate after disconnection.

Revit failures, including warnings, reject the affected attempt and are reported. Worksharing, groups, constraints, or unsupported connector behavior can prevent disconnection. Large connected networks can take time because each attempt includes a network snapshot and document-ID checks.

Successful attempts are grouped into one Undo action. Cancel rolls back the entire run.

## Compatibility and validation

Written for pyRevit's IronPython engine and Revit 2023+ APIs. Static syntax and isolated pair-discovery tests were run outside Revit; live Revit runtime behavior is not yet verified.

Before production use, check a small test model for both scope options, selected-to-unselected links, fittings, equipment, unsupported elements, Cancel, and Undo. Confirm the output count and inspect connector status after disconnection.
