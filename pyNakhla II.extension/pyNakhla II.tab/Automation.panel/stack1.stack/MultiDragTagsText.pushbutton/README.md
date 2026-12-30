# Multi Drag Tags + Text

A separate pyRevit button adapted from the supplied Multi Drag Coordinates button.
Written for pyRevit's IronPython engine and the Revit 2023-2026 API surface.
Revit runtime testing is still required; Revit is unavailable in this environment.

## Installation

Copy the entire `MultiDragTagsText.pushbutton` folder into the desired `.panel`
folder inside your existing pyRevit extension and tab, then reload pyRevit.
Keep `script.py` and `bundle.yaml` together. The existing Coordinates button
can stay alongside it. No extra Python packages are required.

## Use

1. Select tags and text notes in the active view, then click the button.
   Alternatively, start the button first and select annotations when prompted.
   Other element types are filtered out of mixed selections.
2. Choose **Text / Tag Head**, **End**, **Corner / Elbow**, or **Head + Corner**.
3. Pick a base point. Temporary orthogonal dashed guide lines are drawn through
   the base point across the view, allowing you to snap horizontally or vertically
   using standard Revit snapping (without aggressive vertex snap overrides).
   Pick the destination point. All supported grips receive the orthogonal displacement.
4. Successful annotations remain selected. Skipped items are reported with IDs.
   Temporary guide lines are automatically cleaned up and merged into a single Undo step.
   Pressing Escape at any point cancels cleanly without moving anything.

## Grip behavior

| Mode | Tags | Text notes |
| --- | --- | --- |
| Text / Tag Head | Moves tag head; preserves editable ends and existing elbows | Moves text; preserves ends and existing bends |
| End | Moves visible free ends; spatial-tag endpoints must stay inside their host | Moves all leader arrowheads |
| Corner / Elbow | Moves existing visible elbows | Moves existing bends or arc control points |

Supports IndependentTag annotations (including host-view tags referencing linked
elements), room/space/area tags, and TextNote annotations. Only annotations owned
by the active view are accepted. Select annotations in their view, not by selecting
a viewport on a sheet. Notes placed directly on a sheet belong to that sheet.

Multiple visible leaders are processed together. For Corner mode, only leaders
with an existing corner move. Merged tag elbows use positions captured before
editing so they do not accumulate repeated displacement. Hidden tag leaders are
not directly edited; shared merged elbows still follow Revit's coupling rules.

Attached IndependentTag arrowheads are skipped in End mode. Change their
**Leader End** setting to **Free** manually first if the tag supports that setting.
The tool never changes leader attachment mode or moves tagged model elements.
For attached leaders, Revit determines their attachment position as the head moves.

The Coordinates button's **Start** action has no direct equivalent here. The
leader attachment at the text is computed by Revit; use Text / Tag Head to move
the annotation. Straight leaders stay straight; Corner mode does not add elbows.

Pinned, grouped, orphaned, and multi-reference-annotation-controlled tags are
skipped. Revit permissions and geometric constraints can also reject an item.
Each item uses a subtransaction; its failed edits are rolled back. A fatal
regeneration or outer transaction failure aborts the batch. Position checks
reject items when Revit does not retain the requested editable grip positions.

Use an annotation view with a valid work plane for point picking. The button
does not create or replace work planes. The version range is an implementation
target, not a claim of testing in each Revit release.

## API references

- [IndependentTag.SetLeaderEnd: free-end restriction](https://help.autodesk.com/cloudhelp/2026/ENU/Revit-API-MainReference/files/html/fb54c007-6873-68f4-4772-e777609a441b.htm)
- [IndependentTag: per-reference leader methods and merged elbows](https://help.autodesk.com/cloudhelp/2026/ENU/Revit-API-MainReference/files/html/e52073e2-9d98-6fb5-eb43-288cf9ed2e28.htm)
- [TextElement.Coord](https://help.autodesk.com/cloudhelp/2026/ENU/Revit-API-MainReference/files/html/c76a355a-5356-33f4-eeeb-ae73fc463189.htm)
- [Leader.Elbow and straight/arc behavior](https://help.autodesk.com/cloudhelp/2026/ENU/Revit-API-MainReference/files/html/e6414172-adb4-b3cb-4446-04f6be3c5b96.htm)
- [Leader.Anchor is computed and read-only](https://help.autodesk.com/cloudhelp/2026/ENU/Revit-API-MainReference/files/html/2e8ccfe1-6336-5ad2-0a56-01fea76e4572.htm)
- [SpatialElementTag.LeaderEnd host constraints](https://help.autodesk.com/cloudhelp/2026/ENU/Revit-API-MainReference/files/html/32bac43c-9a67-7d69-4068-eb4fe34f6acb.htm)

## Validation completed

Python syntax compilation and 10 offline tests using API doubles passed.
Checks cover selection filtering, 32/64-bit IDs, view-plane projection, merged
elbows, multiple endpoints, text-head leader preservation, missing leaders,
straight-leader corner rejection, and pinned/grouped items. These tests do not
validate Revit transactions, worksharing, family-specific constraints, or the UI.
