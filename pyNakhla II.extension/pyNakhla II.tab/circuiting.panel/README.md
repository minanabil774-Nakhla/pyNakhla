# Load Schedule Manager

A pyRevit tool that builds electrical load schedules inside Revit. It arranges circuits on the boards, calculates loads, diversity, cables and voltage drop, checks the result against the Abu Dhabi (DoE) Electricity Wiring Regulations 2020, and exports to the company Excel format.

Author: Mina Nabil Nakhla. Part of the **pyNakhla II** extension.

> The tool supports the design; it does not replace the engineer's review. Check the results before you issue a schedule.

## Contents

1. [Quick start](#1-quick-start)
2. [Requirements](#2-requirements)
3. [Install and update](#3-install-and-update)
4. [Prepare the Revit model](#4-prepare-the-revit-model)
5. [How to use it, step by step](#5-how-to-use-it-step-by-step)
6. [Working with the window open](#6-working-with-the-window-open)
7. [Keeping your own values (locks)](#7-keeping-your-own-values-locks)
8. [Settings](#8-settings)
9. [What the checks test](#9-what-the-checks-test)
10. [Lookup tables](#10-lookup-tables)
11. [Where the files are](#11-where-the-files-are)
12. [Troubleshooting](#12-troubleshooting)
13. [Known limits](#13-known-limits)

## 1. Quick start

1. Save your model, then close every open panel schedule view.
2. In Revit, open the **pyNakhla II** tab, **circuiting** panel, and click **Load Schedule Manager**.
3. In **Settings**, choose the template set and the default premises.
4. In **Boards**, tick the boards you want to arrange and check. If none are ticked, all boards are used.
5. In **Run**, click **Full run** to tick the steps, then click **▶ Run**.
6. Read the results in **Checks**. If only the phase balance fails, use **Rebalance**.
7. Click **Export Excel**.

Try it on one board first. A run is one item in Revit's Undo list, "Load Schedule Manager". One Ctrl+Z undoes the whole run.

## 2. Requirements

- **Revit 2024, 2025 or 2026.** The tool works on these versions. Other versions are untested.
- **pyRevit**, with its CPython engine available. Excel export needs it.
- Boards and circuits modelled in Revit as power circuits.
- Microsoft Excel, only to open the export or edit the lookup tables.

## 3. Install and update

1. Put the folder `pyNakhla II.extension` inside a parent folder, for example `C:\pyNakhla\`.
2. In pyRevit **Settings**, add the **parent** folder (not the `.extension` folder) to the custom extension directories.
3. Save the settings and reload pyRevit.

To update, close the Manager, replace the files in `pyNakhla II.extension`, and reload pyRevit. Restart Revit if the old version still appears.

The `Data` folder sits next to the extension, so an update does not overwrite your settings or tables. Your account needs permission to write in the parent folder.

## 4. Prepare the Revit model

- **Name the boards clearly.** The board name decides the schedule type:

| Name contains | Type |
|---|---|
| `BUSBAR` | BUSBAR |
| `SMDB` (including `ESMDB`) | SMDB |
| `MDB` or `EMDB` | MDB |
| anything else | decided from the circuits; a board that feeds no other board is a final DB |

- **Connect the loads.** Assign families to circuits, and connect sub-boards to the boards that feed them.
- **Set the load classification** of each load. It drives the diversity, MCB, circuit type and RCD group.
- **Use a Switchboard family for SMDBs.** The family's Part Type must be *Switchboard*. A *Panelboard* family shows one row per pole instead of one row per way.
- **Check circuit lengths.** Voltage drop uses Revit's circuit length. Type a value in `Length_Override` to replace it.

**Setup** adds the parameters, the schedule templates and the schedule views for you.

## 5. How to use it, step by step

### Step 1: Settings, Load source and RCD tabs

Set these once per project, then click **Save settings**. See [Settings](#8-settings).

### Step 2: Boards tab

- Tick boards with **All**, **None** or **Final DBs**.
- Edit the white columns if needed: **Panel Type**, **Premises**, **Incomer (A)** and **Lock**.
- Click **Apply to Revit**. It turns amber while you have changes that are not written yet.
- If you changed a Panel Type, run **Setup** afterwards.
- A red **Spare %** cell is below the minimum set in Checks.
- Double-click a board to open its schedule.

### Step 3: Run tab

Tick the steps you need, or use a preset, then click **▶ Run**. Presets only tick the steps.

| Preset | Steps ticked |
|---|---|
| Quick: Calculate + Checks | 4, 5 |
| Full run | 1, 2, 4, 5 |
| Calculate + Export | 4, 6 |

| Step | What it does | Boards |
|---|---|---|
| 1. Setup | Adds parameters, sets R/Y/B phase names and circuit numbers (R1 Y1 B1), builds missing templates, creates a schedule view per board | All |
| 2. Arrange | Assigns RCD groups, groups circuits into RCD sections, adds spares, resizes boards | Ticked |
| 3. Rebalance | Moves single-pole circuits between phases, with no preview | Ticked |
| 4. Calculate | Loads, diversity, MCBs, cables, voltage drop, incomers and schedule blocks | **All** |
| 5. Checks | Fills the Checks tab | Ticked |
| 6. Export Excel | Saves the workbook | All |

**Rebuild templates and views** (next to Setup) replaces existing templates. Use it only when a template has changed.

**Arrange moves circuits and rebuilds all spares** on final DBs, including locked spares. Each RCD section starts on a new R/Y/B row and its size is a multiple of 3 ways.

### Step 4: Checks tab

Click **Run checks** after Calculate. Filter by board or tick **Failures only**. Double-click a row to select its board in Revit.

### Step 5: Rebalance tab (if phase imbalance fails)

1. Set the target, as % of average phase load or in kW.
2. Click **Preview** to see each move, with the R/Y/B loads before and after.
3. Click **Apply moves + Calculate**.

Circuits stay inside their own RCD section. Multi-pole circuits, spares and locked slots do not move.

### Step 6: Export Excel

Click **Export Excel** in the bottom bar. It exports the values from the **last Calculate**, so run Calculate first.

The file is named `<model> - Load Schedule <date>.xlsx`, with one sheet per board and a VOLTAGE DROP sheet. It goes to the folder in Settings, or the model's folder if that is empty. If the file is open in Excel, a new one is saved with the time added. The pyRevit output panel shows the path.

The workbook contains values only, no formulas. Make changes in Revit and export again.

## 6. Working with the window open

You can keep using Revit while the Manager is open.

| Control | What it does |
|---|---|
| Live update | Recalculates after you edit circuits, boards or loads. It does not redraw the Incomer and RCD blocks on schedules; Calculate does. Undo and Redo do not trigger it. |
| Follow selection | Selecting boards, circuits or loads in Revit ticks their boards |
| Select in Revit | Selects and zooms to the ticked boards |
| Open schedule | Opens the schedule of the highlighted board |

Live update is on each time you open the window. Untick it if you want to make many edits without recalculating.

## 7. Keeping your own values (locks)

Calculate fills in values automatically. To keep a value you typed, tick its lock. The locks are in Revit's Properties, under **Constraints**.

| Lock | On | Keeps |
|---|---|---|
| `MCB_Lock` | Circuit | MCB rating |
| `PN_E_Lock` | Circuit | Phase/neutral and earth cable sizes |
| `CCT_Type_Manual` | Circuit | Circuit type, RING or RAD |
| `Description_Lock` | Circuit | Circuit description |
| `RCD_Manual` | Circuit | RCD group, when Arrange runs |
| `Incomer_Lock` | Board | Incomer rating; also the **Lock** column in Boards |

`MCB_Lock` and `Description_Lock` tick themselves when you change a value the tool had filled in.

**Cable sizes are kept by default, even without a lock.** Calculate fills only blank sizes, so a size does not follow a later MCB change. To resize, clear `Cable_Size` on that circuit, or tick **Overwrite cable sizes** in Settings. With overwrite on, only circuits with `PN_E_Lock` keep their sizes.

To stop a circuit from moving, lock its slot in the Revit panel schedule.

## 8. Settings

| Tab | Setting | Default |
|---|---|---|
| Settings | Template set | pyNakhla (or IMP) |
| Settings | Default premises, used when a board has none | Residential |
| Settings | Power factor | 0.85 |
| Settings | SMDB / MDB load-after-diversity factor | 0.9 |
| Settings | Installation method | Cable_Tray |
| Settings | Feeder cable type | `XLPE/SWA/CU/PVC` |
| Settings | Final circuit cable type | `S/C` |
| Load source | Revit, Points, or Both | Revit |
| RCD | RCD groups | RCD-1 40A/100mA, RCD-2 63A/30mA |
| RCD | Spares per RCD section | 10%, at least 1 |

**Load source:**

- **Revit** uses the load of the connected families.
- **Points** uses number of points × watts per point, from `Points_No_1..3` and `Points_Type_1..3` on the circuit. Circuits without points keep the Revit load.
- **Both** uses the Revit load and lists circuits where the points total differs by more than the tolerance.

By default, lighting and AC circuits go to the first RCD group and everything else to the second. Change this per load classification in the **RCD** tab.

## 9. What the checks test

| Check | Limit | Basis |
|---|---|---|
| Earth-leakage zones on a final DB | At least 2 | Requirement, cl. 7.8.6 |
| RCD sensitivity by load type; 30 mA in wet rooms | RCD tab | Requirement, A5(m) |
| Single-phase circuits per RCD | Max 9 | Recommendation, cl. 7.8.6 note |
| Final DB size | Max 14 three-phase ways | Recommendation, cl. 7.8.8 note |
| SMDB size | Max 18 three-phase ways | Recommendation, cl. 7.8.8 note |
| Cable rating | At least 1.15 × MCB | Guidance, G2 and A6(f) |
| Spare ways | At least 10% | Company limit, set in Checks |
| Phase imbalance | Max 10% | Company rule |
| SMDB family is a Switchboard | Yes | Company rule |

The checks read the values stored in the Revit parameters, so a value you typed is what gets checked. A blank parameter uses the calculated value.

**Voltage drop has no PASS/FAIL row.** Review `VD_Cumulative` and `Cable_Check` (OK or RESIZE) on the feeder circuits, or the VOLTAGE DROP sheet. The voltage drop limit in Settings is stored but is not tested.

## 10. Lookup tables

Edit `Data\LoadSchedule_Tables.xlsx` in Excel. The tool reads it on the next Calculate.

| Sheet | Contents |
|---|---|
| FinalCircuit | Cable size for each MCB |
| MCBByUse | Default MCB and RING/RAD by use; the first matching row wins |
| Diversity | Diversity factors by premises |
| LoadTypes | Load codes and watts for the Points method |
| Cable, Impedance, Grouping | Feeder capacity, voltage drop and grouping factors |
| FeederCable, Electrodes | Feeder cable by breaker; earth electrodes by incomer |
| Constants, HVBreakdown | Voltages and rating factors; MDB load breakdown |

- Edit values from **row 5** down. Do not rename the sheets or the keys in **row 3**.
- Do not leave blank rows inside a table. Reading stops at the first one.
- Keep the **Reference** column up to date.
- Save the file before you run Calculate.
- If the workbook cannot be read, the tool uses its built-in values **without a warning**.
- Set the power factor in the Settings tab, not in the Constants sheet.

Calculate also sets the demand factors of Revit's load classifications to match the Diversity sheet, using the default premises.

## 11. Where the files are

```
pyNakhla\
├── Data\                                   created by the tool
│   ├── load_schedule.json                  settings
│   ├── LoadSchedule_Tables.xlsx            lookup tables you can edit
│   ├── LoadSchedule_SharedParameters.txt   shared parameters
│   ├── ls_manager_window.json              window size and last tab
│   └── load_schedule_snapshots\            last Calculate, one file per model
└── pyNakhla II.extension\
    ├── pyNakhla II.tab\circuiting.panel\
    │   ├── Load Schedule Manager.pushbutton\   the button
    │   └── Load Schedule Export.nobutton\      Excel export, hidden
    └── lib\                                    program files (ls_*.py) and Excel template
```

Settings are shared by all models on the PC, not saved per project. Back up `Data` to keep them.

## 12. Troubleshooting

| Problem | What to do |
|---|---|
| Setup is skipped | Close every open panel schedule view, then run again. Rebuilding an open schedule can crash Revit 2024. |
| "No panel schedule view yet" | Run Setup. |
| A cable size does not change | It is being kept. See [section 7](#7-keeping-your-own-values-locks). |
| An MCB or description does not change | Untick its lock, then Calculate. |
| Export says there is no calculated data | Run Calculate, then export. |
| Export not found | Reload pyRevit. |
| An SMDB shows one row per pole | Change it to a family with Part Type Switchboard. |
| A board has the wrong template | Set its Panel Type in Boards, click Apply to Revit, run Setup. |
| Rebalance finds no moves | The board is within the target, or no better split exists inside its RCD sections. |
| Edited table values have no effect | Check that you edited the copy in `Data`, not the one in `lib`, and that it is saved. |
| A step failed | Read the red lines in the Run tab log. |

## 13. Known limits

- Setup, Calculate and Export work on all boards, even when only some are ticked.
- Arrange and Rebalance work on final DBs. On SMDBs, Arrange only sets the number of ways.
- A 3-phase spare is added only if Revit accepts it. Otherwise the section keeps single-pole spares.
- An incomer with no feeding circuit and no Mains rating is sized from the board's load, never below 40A.
- ADDC transformer sizing and the Distribution Code are not covered.
