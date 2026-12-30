# pyNakhla Revit Add-in

pyRevit tools for electrical and MEP work in Autodesk Revit: conduit and cable tray runs, view and sheet duplication, linked models, find and replace, annotation, panels and load schedules.

The repository holds two pyRevit extensions. Each adds its own ribbon tab:

| Extension | Tab | Main use |
|---|---|---|
| `pyNakhla.extension` | pyNakhla | Duplication, linked elements, run parameters, project to project copy, find and replace, alignment |
| `pyNakhla II.extension` | pyNakhla II | Selection and MEP editing, annotation and view automation, cable tray routing, circuiting and load schedules, clash checks |

All tools at a glance: [mind map](pynakhla_mind_map.png) ([SVG version](pynakhla_mind_map.svg)).

---

## Table of Contents

- [Requirements](#requirements)
- [Install and update](#install-and-update)
- [pyNakhla tab](#pynakhla-tab)
  - [1. Developer Info Panel](#1-developer-info-panel)
  - [2. Copying - Duplication Tools Panel](#2-copying---duplication-tools-panel)
  - [3. Selection - Linked Elements Panel](#3-selection---linked-elements-panel)
  - [4. Utility - Quality of Life Panel](#4-utility---quality-of-life-panel)
  - [5. Conduits Panel](#5-conduits-panel)
  - [6. Project to project Panel](#6-project-to-project-panel)
  - [7. Excel Manipulation Panel](#7-excel-manipulation-panel)
  - [8. Align Panel](#8-align-panel)
- [pyNakhla II tab](#pynakhla-ii-tab)
  - [1. Developer Info Panel](#1-developer-info-panel-1)
  - [2. multi-tools Panel](#2-multi-tools-panel)
  - [3. Automation Panel](#3-automation-panel)
  - [4. Cable Tray Panel](#4-cable-tray-panel)
  - [5. circuiting Panel](#5-circuiting-panel)
  - [6. Clashes Panel](#6-clashes-panel)
- [Shift-Click options](#shift-click-options)

---

## Requirements

- Autodesk Revit with [pyRevit](https://github.com/pyrevitlabs/pyRevit) installed.
- Revit 2023 or newer for most tools. Exceptions:
  - **Copy Elements Between Projects** needs Revit 2026.
  - **Load Schedule Manager** works on Revit 2024, 2025 and 2026; other versions are untested. Its Excel export needs pyRevit's CPython engine.

## Install and update

1. Put `pyNakhla.extension` and `pyNakhla II.extension` inside one parent folder.
2. In pyRevit **Settings**, add the **parent** folder (not the `.extension` folders) to the custom extension directories.
3. Save the settings and reload pyRevit.

To update, replace the files in the two extension folders and reload pyRevit. Restart Revit if an old version of a tool still appears.

---

# pyNakhla tab

## 1. Developer Info Panel

#### Mina Nabil
* **Folder**: `Developer Info.panel/Mina Nabil.pushbutton`
* **Function**: Shows the developer's contact information, with links to start a chat or write an email.
* **Workflow**:
  1. Click **Mina Nabil**. A dialog shows:
     - **Phone**: `0122 784 1011`
     - **Email**: `mina.nabil774@gmail.com`
  2. Click **Open WhatsApp Chat** or **Send Email**.

---

## 2. Copying - Duplication Tools Panel

#### Copy With Dependents
* **Folder**: `Copy.stack/Copy With Dependents.pushbutton`
* **Function**: Duplicates one or more primary views with all their dependent views. Scope boxes, crop regions (including rotated and custom shapes) and annotation crops are copied to the new dependents.
* **Workflow**:
  1. Select one or more primary views in the Project Browser, or select nothing and pick them from a list. Selecting a dependent view uses its primary view.
  2. Click **Copy With Dependents** and enter the number of copies.
  3. *(Optional)* Enter Find / Replace text for the view names and check the preview. Leave **Find** empty to name the copies `<original> - Copy N`.

#### Copy with Sheet + Shifting
* **Folder**: `Copy.stack/Copy with Sheets + Shifting.pushbutton`
* **Function**: Duplicates the active view with detailing, its dependent views and the sheets they are placed on. The new views go on the new sheets at the same positions, and the crop regions can be shifted.
* **Workflow**:
  1. Open the primary view you want to copy (placed on a sheet).
  2. Click **Copy with Sheet + Shifting**.
  3. Enter the number of copies, the grid bubble offset from the crop in mm (`0` to skip), and the X and Y shift of the crop region in mm.

#### Copy-Move Elements with Workset
* **Folder**: `Copy.stack/Copy-Move Elements with Workset.pushbutton`
* **Function**: Copies or moves the selected elements by an X, Y, Z distance and keeps their original worksets instead of using the active workset.
* **Workflow**:
  1. Select elements and click **Copy-Move Elements with Workset**.
  2. If the elements are on several worksets, tick the worksets to include.
  3. Choose **Copy** or **Move**.
  4. Enter the X, Y and Z shift in mm.

#### Instant Copy with Workset
* **Folder**: `Instant Copy.stack/Instant Copy with Workset.pushbutton`
* **Function**: Starts Revit's own Copy command, with its preview, temporary dimensions and Options Bar, and keeps each copy on its original workset.
* **Workflow**:
  1. Select elements and click **Instant Copy with Workset**.
  2. Use Revit's Copy command as usual. The copies and their worksets are one Undo step.

#### Copy to Levels with Workset
* **Folder**: `Instant Copy.stack/Copy to Levels with Workset.pushbutton`
* **Function**: Works like Revit's *Paste Aligned to Selected Levels / Selected Views*, but keeps each copy on its original workset.
* **Workflow**:
  1. Open a plan view, select elements and click **Copy to Levels with Workset**.
  2. Choose **Selected Levels** (model elements, associated with each level) or **Selected Views** (model elements and annotations).
  3. Tick the target levels or views. One Undo reverts everything.

---

## 3. Selection - Linked Elements Panel

#### Linked Selection Box
* **Folder**: `Linked Elements.stack/Linked Selection Box.pushbutton`
* **Function**: Puts a 3D section box around the selected host or linked elements, with a 600 mm offset by default. If the current view is not 3D, it opens your default `{3D}` view.
* **Workflow**:
  1. Tab-select elements (host or linked) and click **Linked Selection Box**. Or click it with nothing selected, pick linked elements and click **Finish**.
  2. **Shift-Click** to enter and save another offset. A plain number is millimetres; `cm` and `m` are also accepted (e.g. `600`, `60cm`, `0.6m`).

#### Get Element ID
* **Folder**: `Linked Elements.stack/Get Element ID.pushbutton`
* **Function**: Shows the Element ID of the selected host or linked elements and copies it to the clipboard.
* **Workflow**:
  1. Tab-select elements in a linked model, or select host elements normally.
  2. Click **Get Element ID**.

#### Get Conduit Run Length
* **Folder**: `Linked Elements.stack/Get Conduit Run Length.pushbutton`
* **Function**: Calculates the total run length of the selected conduits or fittings (host or linked) and copies it to the clipboard.
* **Workflow**:
  1. Select conduits or fittings and click **Get Conduit Run Length**. Or click it with nothing selected, choose the host or a linked model, and pick a conduit.
  2. **Shift-Click** to choose the clipboard format: project units, metres, millimetres or both.

---

## 4. Utility - Quality of Life Panel

### Views & Grids

#### Sync Views 2
* **Folder**: `Views & Grids.stack/Sync Views 2.smartbutton`
* **Function**: Keeps the zoom and position of views in step when you switch between them, with an optional offset between reference points for different sectors or levels.
* **Workflow**:
  1. Click to turn the sync on or off.
  2. **Shift-Click** to set the reference points.

#### Elegant Grids
* **Folder**: `Views & Grids.stack/Elegant Grids.pushbutton`
* **Function**: Shows all grid bubbles in the active view and places them at a set distance from the crop region.
* **Workflow**:
  1. Open the view and click **Elegant Grids**.
  2. Enter the bubble offset from the crop in mm.

#### Multi Drag Coordinates
* **Folder**: `Views & Grids.stack/Multi Drag Coordinates.pushbutton`
* **Function**: Moves the End, Start, Corner or Text grip of several Spot Coordinates by the same distance.
* **Workflow**:
  1. Select Spot Coordinates and click **Multi Drag Coordinates** (or select them when asked).
  2. Choose a grip, then pick a base point and a destination point.

### Tags & Annotations

#### Tag Clash Detector
* **Folder**: `Tags & Annotations.stack/Tag Clash Detector.pushbutton`
* **Function**: Finds overlapping annotations in the active 2D view and colours them. Dimension text size is an estimate.
  - **Red**: tag, spot or text against another tag, spot or text.
  - **Magenta**: annotation against dimension text.
  - **Blue**: dimension text against dimension text.
* **Workflow**:
  1. Open a 2D view and click **Tag Clash Detector**.
  2. **Shift-Click** for settings, report-only mode, or to restore the colours the tool set.

#### Reset Tag Overrides
* **Folder**: `Tags & Annotations.stack/Reset Tag Overrides.pushbutton`
* **Function**: Clears **all** graphic overrides from the tags, spot elevations, spot coordinates, text notes and dimensions in the active view, including overrides you set yourself.
* **Workflow**:
  1. Open the view and click **Reset Tag Overrides**, for example after using Tag Clash Detector.

#### Create Tag Size
* **Folder**: `Tags & Annotations.stack/Create Tag Size.pushbutton`
* **Function**: Creates new text sizes. In a project it works on spot elevations and spot coordinates. For tags, open the tag family (`.rfa`) and run it there.
* **Workflow**:
  1. In a project, select spot elevations or spot coordinates. In a tag family, *(optional)* select the labels to resize; with nothing selected, all labels are used.
  2. Click **Create Tag Size** and enter one or more sizes in mm, separated by commas (e.g. `2, 2.5, 3.5`).

### Clash & Routing

#### Import Clash Markers
* **Folder**: `Clash & Routing.stack/clash Sphere.pushbutton`
* **Function**: Reads a Navisworks Clash Detective XML report and places a sphere marker (Generic Model) at each clash point. Clashes that already have a marker are skipped.
* **Workflow**:
  1. Click **Import Clash Markers** and choose the XML file.
  2. Filter the clashes by status or name.
  3. Place the markers and read the summary report.

#### Route Replicator
* **Folder**: `Clash & Routing.stack/Route Replicator.pushbutton`
* **Function**: Uses an existing conduit route as a path and repeats another system along it (cable trays, busways, conduit banks or ducts).
* **Workflow**:
  1. Select the source conduits that form the path.
  2. Select the sample elements, then one of them as the reference member.
  3. Set the options and click **Run**.

### Schedules & Data

#### Map Spaces
* **Folder**: `Schedules & Data.stack/Map Spaces.pushbutton`
* **Function**: Finds which space of a linked model each host element is in and writes the space to a parameter. Elements above a space (e.g. in the ceiling void) take the space directly below, up to 3 m and never through another floor.
* **Workflow**:
  1. *(Optional)* Select elements to limit the run. With nothing selected, all elements of the chosen categories are used.
  2. Click **Map Spaces**, then select the linked model with the spaces and, if asked, its phase.
  3. Select the categories to process.
  4. Enter the name of the target parameter. A list of updated elements is shown.

#### Schedule Builder
* **Folder**: `Schedules & Data.stack/Schedule Builder.pushbutton`
* **Function**: Creates and edits Revit schedules in one window: fields, filters, sorting and grouping, formatting, appearance and reusable presets.
* **Workflow**:
  1. Click **Schedule Builder** and create a schedule or choose an existing one.
  2. Set the fields, filters and formatting, then apply.

#### Weld Counter
* **Folder**: `Schedules & Data.stack/Weld Counter.pushbutton`
* **Function**: Counts the connection welds and stock-length welds of a connected piping network, updates the `Joint Weld Count` parameter and creates a report (pyRevit and CSV).
* **Workflow**:
  1. Select one or more pipes of the network and click **Weld Counter**.
  2. Read the report.

---

## 5. Conduits Panel

#### Copy Run Parameters
* **Folder**: `stack1.stack/Copy Run Parameters.pushbutton`
* **Function**: Copies all text parameters and the workset from a source conduit or cable tray to everything connected in its run, including fittings.
* **Workflow**:
  1. Select one or more source conduits or cable trays.
  2. Click **Copy Run Parameters**.

#### Copy to Other Runs
* **Folder**: `stack1.stack/Copy to Other Runs.pushbutton`
* **Function**: Copies all text parameters and the workset from one conduit or cable tray to other complete runs.
* **Workflow**:
  1. Click **Copy to Other Runs** and select the source conduit or cable tray.
  2. Select one or more elements of the target runs and click **Finish**.

#### Copy from Linked Run
* **Folder**: `stack1.stack/Copy from Linked Run.pushbutton`
* **Function**: Copies all text parameters from a conduit in a linked model to complete runs in the host model.
* **Workflow**:
  1. Click **Copy from Linked Run** and select the source conduit in the linked model.
  2. Select one or more target conduits in the host model and click **Finish**.

---

## 6. Project to project Panel

For every tool except **Copy Elements Between Projects**: open both projects, make the **target** project active, click the tool and select the **source** project.

#### Copy Sheets with Views
* **Folder**: `Project.stack/Copy Sheets with Views from another project.pushbutton`
* **Function**: Copies sheets with their placed views, legends and schedules at the original positions. View filters, view templates (matched by name), sheet parameters and title blocks are transferred too.
* **Workflow**:
  1. Select the source project.
  2. Select the sheets to copy.

#### Copy Views from Project
* **Folder**: `Project.stack/copy views from project.pushbutton`
* **Function**: Copies model views, drafting views, legends and schedules, with view range, templates, filters and 2D annotations.
* **Workflow**:
  1. Select the source project.
  2. Select the views to copy.

#### Copy Worksets from Project
* **Folder**: `Project.stack/Copy Worksets.pushbutton`
* **Function**: Copies user worksets into the active project, which must be workshared.
* **Workflow**:
  1. Select the source project.
  2. Select the worksets to copy.

#### Copy Elements Between Projects
* **Folder**: `project2.stack/Copy Elements Between Projects.pushbutton`
* **Function**: Copies model elements from one open project to another using a reference point in each. Compatible worksets and instance parameters are kept. Needs Revit 2026.
* **Workflow**:
  1. In the source project, click the tool, then select the elements and a source point.
  2. Switch to the target project, click the tool again and pick the target point.

#### Copy Filters from Project
* **Folder**: `project2.stack/Copy Filters.pushbutton`
* **Function**: Copies view filters (rule-based and selection filters) into the active project.
* **Workflow**:
  1. Select the source project.
  2. Select the filters to copy.
  3. If a filter already exists, choose **Overwrite**, **Skip** or **Duplicate**.

---

## 7. Excel Manipulation Panel

Edit values in bulk inside Revit, without exporting to Excel.

#### Find & Replace in Views
* **Folder**: `Excel.stack/Find & Replace in Views.pushbutton`
* **Function**: Finds and replaces parameter values on the elements visible in the selected views (plans, sections, elevations, 3D views, schedules).
* **Workflow**:
  1. Select one or more views in the Project Browser and click **Find & Replace in Views**.
  2. Choose the parameters and enter the **Find** and **Replace** text.
  3. Click **Preview**, then **Replace All**.

#### Find & Replace in Schedule
* **Folder**: `Excel.stack/Find And Replace in Schedule.pushbutton`
* **Function**: Finds and replaces values in the active schedule.
* **Workflow**:
  1. Open a schedule. *(Optional)* Select elements in it.
  2. Click **Find & Replace in Schedule**, enter the text and choose the columns.
  3. Click **Preview**, then **Replace All**.

#### Find & Replace Parameters
* **Folder**: `Excel.stack/Find And Replace parameters.pushbutton`
* **Function**: Filters the selected elements by parameter value, then replaces text in a chosen parameter.
* **Workflow**:
  1. Select elements and click **Find & Replace Parameters**.
  2. Narrow the selection in the Filter window and click **Next**.
  3. Choose the target parameter, enter the text and apply.

#### Find and Replace in Text
* **Folder**: `Excel2.stack/Find And Replace in text.pushbutton`
* **Function**: Searches Text Notes by view, shows them in Revit, and edits or deletes the ones you tick.
* **Workflow**:
  1. Choose the views to search.
  2. Filter the Text Notes and tick the ones you want. Use **Show in View**, **Previous** and **Next** to find them.
  3. Choose a text operation, check the preview and apply.

#### Panel Template
* **Folder**: `Excel2.stack/Panel Template.pushbutton`
* **Function**: Applies a panel schedule template to several panel schedules or electrical equipment.
* **Workflow**:
  1. *(Optional)* Select panel schedules or electrical equipment, or open a panel schedule.
  2. Click **Panel Template** and choose the template.
  3. Select the schedules and click **Apply Template to Selected**.

---

## 8. Align Panel

#### Align Center X / Align Center Y / Align Center Z
* **Folder**: `Align Elements.stack/Align Center X.pushbutton`, `Align Center Y.pushbutton`, `Align Center Z.pushbutton`
* **Function**: Aligns the centres of the selected elements with the centre of a reference element along one axis.
* **Workflow**:
  1. Select the elements and click the button for the axis.
  2. Click the reference element.

#### Align Center XY
* **Folder**: `Align Distribute.stack/Align Center XY.pushbutton`
* **Function**: Aligns the centres along both X and Y. Z does not change.
* **Workflow**: the same as Align Center X.

#### Distribute Equal
* **Folder**: `Align Distribute.stack/Distribute Equal.pushbutton`
* **Function**: Spaces the selected elements equally between two points.
  - **Ends on Points**: the first and last elements sit on the picked points.
  - **X - 2X**: half a gap at both ends, a full gap between elements (e.g. light fittings centred in a room).
* **Workflow**:
  1. Select the elements, click **Distribute Equal** and choose an option.
  2. Pick the start point, then the end point. Guide lines help you keep a straight run.

---

# pyNakhla II tab

## 1. Developer Info Panel

The same **Mina Nabil** contact button as on the pyNakhla tab.

---

## 2. multi-tools Panel

#### Selection Filter
* **Folder**: `Selection Filter.pushbutton`
* **Function**: Filters elements by category, family / type and parameter rules. The window stays open while you work.
* **Workflow**:
  1. Click **Selection Filter** and choose where to look: current selection, active view, whole model, or *like the selection*.
  2. Tick categories and families / types, then add parameter rules joined by AND or OR. The match count updates live.
  3. Select, add to the selection, deselect, isolate or hide the result.

#### Select Run
* **Folder**: `Stack1.stack/Select Multi-Run.pushbutton`
* **Function**: Selects the complete connected runs of the selected conduits, cable trays, ducts or fittings, with all branches. It stops at equipment, air terminals and open ends.
* **Workflow**:
  1. Select one or more elements and click **Select Run**, or click it first, pick elements and click **Finish**.

#### Connect In Place
* **Folder**: `Stack1.stack/ConnectInPlace.pushbutton`
* **Function**: Connects open MEP ends that are within 1 mm or 2.5 mm of each other, without moving or resizing anything. Unclear pairs are skipped.
* **Workflow**:
  1. Select the elements and click **Connect In Place**.
  2. Choose the tolerance.

#### Disconnect Elements
* **Folder**: `Stack1.stack/DisconnectElements.pushbutton`
* **Function**: Disconnects MEP elements and keeps them and their fittings in place.
* **Workflow**:
  1. Select the elements and click **Disconnect Elements**.
  2. Choose all their connections, or only those between selected elements.

#### Rotate Local X / Rotate Local Y / Rotate Local Z
* **Folder**: `Stack2.stack/RotateLocalX.pushbutton`, `RotateLocalY.pushbutton`, `RotateLocalZ.pushbutton`
* **Function**: Rotates each selected element about its own local axis. Connected MEP elements are skipped.
* **Workflow**:
  1. Select the elements and click the button for the axis.
  2. Enter the angle in degrees.

#### Multi-Slice
* **Folder**: `Stack3.stack/Multi-Split.pushbutton`
* **Function**: Cuts the selected conduits or cable trays at two points and removes the part between them, with any fittings left loose in the gap.
* **Workflow**:
  1. Select conduits or cable trays and click **Multi-Slice**.
  2. Pick the start and end points along the run.

#### Multi-Trim
* **Folder**: `Stack3.stack/Multi-Trim.pushbutton`
* **Function**: Trims or extends two sets of conduits or cable trays to their corners and places the elbows, like Revit's Trim/Extend to Corner for many runs at once. Paired runs must have the same size and lie in the same plane.
* **Workflow**:
  1. Select the first set and click **Multi-Trim**.
  2. Pick the second set (the same number of runs) and click **Finish**.

---

## 3. Automation Panel

#### Auto Tag Arrange
* **Folder**: `stack1.stack/AutoTag Arrange.pushbutton`
* **Function**: Tags the selected elements and lines the tags up along a line you draw. Existing tags in the view are reused.
* **Workflow**:
  1. Select elements and/or tags and click **Auto Tag Arrange**.
  2. Pick the start and end of the line: vertical makes a column of tags, horizontal makes a row.
  3. **Shift-Click** for settings: leader style, tag side, distance, gap and tag types.

#### Copy Crops
* **Folder**: `stack1.stack/Copy croping.pushbutton`
* **Function**: Copies the crop of a parent view and of its dependent views to the active view. Matching dependents are updated or created. Split crops can't be copied.
* **Workflow**:
  1. Open the target view and click **Copy Crops**.
  2. Pick the source parent view.
  3. **Shift-Click** for settings: what to copy, existing dependents and naming.

#### Multi Drag Tags + Text
* **Folder**: `stack1.stack/MultiDragTagsText.pushbutton`
* **Function**: Moves the same grip of several tags and text notes by the same distance: Text / Tag Head, End, Corner, or Head + Corner.
* **Workflow**:
  1. Select tags and/or text notes, click **Multi Drag Tags + Text** and choose a grip.
  2. Pick a base point and a destination point. **Orthogonal lock** keeps the move horizontal or vertical.

#### Auto Dimension
* **Folder**: `stack2.stack/Auto Dimension.pushbutton`
* **Function**: Dimensions the selected electrical and mechanical families. In plans: to the nearest walls (host or linked) and in chains. In sections and elevations: chains and heights above level.
* **Workflow**:
  1. Select the families and click **Auto Dimension**.
  2. Choose the family reference the dimensions use.
  3. **Shift-Click** for settings.

#### Crop by Points
* **Folder**: `stack2.stack/Crop by Points.pushbutton`
* **Function**: Crops the active view to a rectangle you pick. A scope box or non-rectangular crop on the view is removed.
* **Workflow**:
  1. Click **Crop by Points** and choose 2 points (opposite corners) or 4 points (rotated rectangle, plan views only).
  2. Pick the points. With 4 points, the first two set the angle.

#### Distribute Lighting
* **Folder**: `stack2.stack/Distribute Lighting.pushbutton`
* **Function**: Places lighting fixtures or devices in a rectangular array with the x - 2x rule: x from each edge, 2x between. Face-based families are hosted on the ceiling above, including ceilings in linked models.
* **Workflow**:
  1. Select one fixture or device to copy, or pick a type from the list.
  2. Pick two opposite corners, then enter the angle and the counts.
  3. Check the preview and place. **Shift-Click** for settings.

#### Flip Work Plane
* **Folder**: `stack3.stack/Flip Work Plane.pushbutton`
* **Function**: Flips the work plane of the selected elements without moving their insertion points. Pinned, grouped and nested elements are skipped and listed.
* **Workflow**:
  1. Select elements and click **Flip Work Plane**.
  2. Choose toggle each, set all flipped, or set all unflipped.

#### Reconcile to Link
* **Folder**: `stack3.stack/Reconcile to Link.pushbutton`
* **Function**: Snaps the selected elements to the nearest wall face or ceiling in the linked models. **Face-based families are created again on the linked face and the originals deleted, so their tags and circuits are lost.**
* **Workflow**:
  1. Select elements and click **Reconcile to Link**.
  2. Choose walls, ceilings or either.

#### Schedule Level
* **Folder**: `stack3.stack/Schedule Level.pushbutton`
* **Function**: Sets the reference level and the Schedule Level of each selected element to the nearest level at or below it, without moving it. An element that would move is left unchanged and listed.
* **Workflow**:
  1. Select elements and click **Schedule Level**.
  2. **Shift-Click** to choose levels that are never assigned.

#### Copy View V/G
* **Folder**: `stack4.stack/Copy View Graphics.pushbutton`
* **Function**: Copies Visibility/Graphics from the active view to other views and view templates: categories, filters, worksets, Revit links and view display.
* **Workflow**:
  1. Open the source view and click **Copy View V/G**.
  2. Tick what to copy, then the target views or templates. Views controlled by a template can have it removed or be skipped.

#### DWG Layer Color
* **Folder**: `stack4.stack/DWG Layer Color.pushbutton`
* **Function**: Gives all layers of the selected CAD links or imports one colour.
* **Workflow**:
  1. Select the CAD files, or choose them from a list, and pick a colour.
  2. Apply it to Object Styles (every view) or to the active view only.
  3. **Shift-Click** to reuse the last colour and choice without asking.

#### Hide / Unhide
* **Folder**: `stack4.stack/Hide Unhide.pushbutton`
* **Function**: Permanently hides or unhides the selected elements in several views at once. Reveal Hidden Elements still shows them.
* **Workflow**:
  1. Select elements, click **Hide / Unhide** and choose Hide or Unhide.
  2. Tick the views.

#### 3D Level Box
* **Folder**: `stack5.stack/3D Level Box.pushbutton`
* **Function**: Cuts the active 3D view between two levels, live, from a small floating panel.
* **Workflow**:
  1. Open a 3D view and click **3D Level Box**.
  2. Type the offset from each level or the cut elevation. The **-** and **+** buttons change the size in plan.
  3. Click the button again or press Esc to close. **Shift-Click** to choose the levels and default offsets.

#### Temp Hide
* **Folder**: `stack5.stack/Temp Hide.pushbutton`
* **Function**: Lists the elements temporarily hidden (HH) in the open view, so you can show some of them again without resetting everything (HR).
* **Workflow**:
  1. Hide elements with HH, then click **Temp Hide**.
  2. Tick the elements to show and click **Apply**.

---

## 4. Cable Tray Panel

#### 3D Tray Router
* **Folder**: `3D Tray Router.pushbutton`
* **Function**: Routes cable trays in 3D and adds the bends from the tray type's fittings. A bend Revit can't build is left as a gap and listed in the report.
* **Workflow**:
  1. Click **3D Tray Router**. The panel stays open beside Revit.
  2. Pick points in a 3D view or plan, or type each segment as length, plan angle and rise.
  3. Check the report. Every action is one Undo step.

---

## 5. circuiting Panel

#### Auto Number
* **Folder**: `Auto Number.pushbutton`
* **Function**: Numbers elements in the order you click them, e.g. `DB-GF1 B`, `DB-GF2 B`, `DB-GF3 B`.
* **Workflow**:
  1. **Shift-Click** to set the prefix, start, step, suffix and parameter.
  2. Click **Auto Number**, then click the first element. It sets the family and type.
  3. Click the other elements in order. Use **+** to skip a number, **-** to go back and **Undo last** to take back a click.
  4. Press Esc or **Finish**.

#### Power to Panel
* **Folder**: `Power to Panel.pushbutton`
* **Function**: Connects fixtures and equipment to electrical panels. It suggests the closest suitable panel, same level first.
* **Workflow**:
  1. Select fixtures or equipment and click **Power to Panel**.
  2. Check the **New panel** of each row. You can also group, split, remove from circuit or disconnect.
  3. Click **Apply**. **Shift-Click** the button to choose panels to hide from the lists.

#### Load Schedule Manager
* **Folder**: `Load Schedule Manager.pushbutton`
* **Function**: Builds electrical load schedules: arranges circuits, calculates loads, diversity, cables and voltage drop, checks them against the Abu Dhabi (DoE) Electricity Wiring Regulations 2020, and exports to Excel. It supports the design and does not replace the engineer's review.
* **Workflow**:
  1. Save the model and close all open panel schedules.
  2. In **Settings**, choose the template set and premises. In **Boards**, tick the boards.
  3. In **Run**, click **Full run**, then **Run**.
  4. Read **Checks**, and use **Rebalance** if the phase balance fails.
  5. Click **Export Excel**.
* **More**: see the full guide, `circuiting.panel/README.md`.

#### SLD Manager
* **Folder**: `SLD Manager.pushbutton`
* **Function**: Shows a single line diagram of the panels in the model with loads, ratings, cables and free ways, and lets you reconnect them. Panels in linked models are read-only.
* **Workflow**:
  1. Click **SLD Manager**.
  2. Drag a panel onto its new source, check the list of changes and click **Apply**.
  3. *(Optional)* Remove panels from the diagram (the model does not change) or choose another style.
  4. **Draw in Revit** makes or updates a drafting view. **PDF** exports the diagram.
  5. **Shift-Click** for settings and the self-test.

---

## 6. Clashes Panel

#### Interference Check
* **Folder**: `stack1.stack/interferance check.pushbutton`
* **Function**: Checks whether the selected elements sit on a wall in a linked architectural model. Reports *Touching*, *Inside wall* or *No contact*, with the gap in mm and the nearest wall.
* **Workflow**:
  1. Select the elements and click **Interference Check**.

#### Replace FaceBased
* **Folder**: `stack1.stack/Replace FaceBased.pushbutton`
* **Function**: Replaces the selected fixtures with their face-based version on the wall or column they sit on (host or linked). Matching parameters, workset and circuit are kept. A fixture is deleted only if its replacement passes the checks.
* **Workflow**:
  1. Load the face-based family. Its name must be the original name plus ` (Face Based)`.
  2. Select the fixtures, click **Replace FaceBased** and read the report.

---

## Shift-Click options

Hold Shift while clicking these buttons:

| Tab | Tool | Shift-Click |
|---|---|---|
| pyNakhla | Linked Selection Box | Section box offset |
| pyNakhla | Get Conduit Run Length | Clipboard format |
| pyNakhla | Sync Views 2 | Reference points |
| pyNakhla | Tag Clash Detector | Settings, report only, restore colours |
| pyNakhla II | Auto Tag Arrange | Settings |
| pyNakhla II | Copy Crops | Settings |
| pyNakhla II | Auto Dimension | Settings |
| pyNakhla II | Distribute Lighting | Settings |
| pyNakhla II | Schedule Level | Levels to skip |
| pyNakhla II | DWG Layer Color | Reuse the last colour and choice |
| pyNakhla II | 3D Level Box | Levels and default offsets |
| pyNakhla II | Auto Number | Settings |
| pyNakhla II | Power to Panel | Panels to hide |
| pyNakhla II | SLD Manager | Settings and self-test |

## License

MIT License, see [LICENSE](LICENSE). Copyright (c) 2026 Mina Nabil Nakhla.

The bundled libraries keep their own licences: [openpyxl](pyNakhla%20II.extension/lib/openpyxl/LICENCE.rst) and [et_xmlfile](pyNakhla%20II.extension/lib/et_xmlfile/LICENCE.rst).
