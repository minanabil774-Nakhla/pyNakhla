# Rotate Local X / Y / Z — three pyRevit buttons

## Install

Copy all three `.pushbutton` folders into the same panel folder as your existing buttons, for example:

```
YourTools.extension/
  MEP.tab/
    Tools.panel/
      RotateLocalX.pushbutton/
      RotateLocalY.pushbutton/
      RotateLocalZ.pushbutton/
```

Reload pyRevit. Each button is standalone with no shared-module dependency.

## Use

Select elements, click the desired axis button, then enter an angle in degrees. If nothing is selected, the button prompts for selection. Positive and negative angles are accepted (90, -90, 45, 22.5). Each button remembers its last angle. Positive angles follow the right-hand rule about the positive local direction.

Each selected element rotates individually around its own pivot. Axes are captured at the beginning of each command, so later clicks use each element's updated local orientation. The selection is never rotated around a shared group center. One Undo reverses the whole operation; Cancel rolls back all rotations in that run.

## Axis and pivot definitions

| Element | Pivot | Local axes |
| --- | --- | --- |
| Point-based model family, including fittings/equipment | Insertion/location point | X, Y, Z from the family instance transform |
| Curve-based model family | Location-curve midpoint | X, Y, Z from the family instance transform |
| Other model family instance with a usable transform | Family transform origin | X, Y, Z from the family instance transform |
| Straight pipe, duct, conduit, cable tray | Location-curve midpoint | X along endpoint 0 to endpoint 1; Z from the closest start-end connector's BasisY projected perpendicular to X; Y = Z cross X |

For runs, this is an explicitly defined longitudinal frame: X rolls the run about its length; Y and Z tilt it about its midpoint. The connector profile supplies the transverse orientation, including existing roll. These labels do not match the raw connector frame labels, whose Z commonly lies along the run. Round profiles can have an arbitrary transverse orientation.

Family axes follow the family's authored coordinates, even when mirrored or rotated. An insertion point may differ from the visible geometry's center. A round or symmetric element may look unchanged after rotating around its symmetry axis.

## Supported behavior and limitations

- Supports model family instances and straight MEPCurves where Revit permits the requested rotation.
- Physically connected MEP elements are skipped. Use **Disconnect Elements** first, rotate, then reconnect if appropriate. This command never disconnects automatically. Logical electrical circuit membership is not a physical connector link and is not removed.
- Pinned elements, group members, nested components, view-specific elements, curved/flexible MEP runs, and elements without a supported local frame are skipped and reported.
- Wall/floor/face-hosted families, always-vertical families, constraints and worksharing restrictions may prevent some axes from rotating. The button does not remove hosts, unpin elements, edit family definitions or resolve ownership.
- Each element gets its own transaction. Revit failures, including warnings, roll back that element; other eligible elements continue.
- Families rotate through the normal Revit API; dependent/nested geometry belonging to a rotating parent can follow that parent. This is not a universal command for arbitrary wall, floor, annotation or linked-model geometry.
- Output lists successful, failed and skipped elements by ID. No movement/rotation has been executed in your model by downloading this package.

## Validation

Written for pyRevit's IronPython engine and Revit 2023+ APIs. All three scripts passed Python syntax compilation. Twenty-seven isolated assertions checked family local axes, horizontal/rolled/sloped/vertical run frames, orthogonality, midpoint pivots, angle signs and invalid input. These use test stand-ins and do not establish live Revit API compatibility.

Live Revit testing is still required: test positive and negative angles on a free family and disconnected straight MEP runs, then verify hosted-family rejection, connected-element skips, multi-selection pivots, Undo and Cancel in a test model.
