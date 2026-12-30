# Schedule Builder filter fixes

## Install
Back up the existing command folder. Extract the five application files into the
same pyRevit command folder, replacing their existing versions together:
script.py, schedule_core.py, schedule_revit.py, schedule_service.py, ScheduleBuilder.xaml.
The supplied script(2).py is packaged as script.py, the usual pyRevit entry point.
Reload pyRevit before using the command. schedule_service.py is unchanged.

## Changes
- Display stored numeric filter values in project units before parsing edits.
- Preserve exact internal thresholds for unchanged values, including preset
  serialization; editing the displayed value invalidates that cached threshold.
- Use Revit spec identities and built-in parameter storage types instead of
  broad substring guesses. Unknown types fail closed.
- Preserve verified existing filter types and portable reference descriptors.
- Separate Add and Update selected actions; adding never replaces a selected rule.
- Preserve string whitespace and permit empty-string comparisons.
- Reject unsupported operators even when the capability list is empty; also
  recheck capabilities on the live definition before applying filters.
- Disable value input for HasValue, HasNoValue and HasParameter.
- Report filter read failures instead of silently dropping unreadable rules.

## Verification
18 CPython regression tests passed with mocked Revit and UI boundaries.
Python syntax compilation and XAML event-handler checks passed.
The regression tests (test_filters.py) are kept on the dev branch.
The application has not been run inside Revit or WPF in this environment.

Before production use, test in a copy of a model:
1. In a millimetre project, open a schedule with a 304.8 mm numeric threshold;
   save unchanged and verify the threshold remains 304.8 mm. Repeat with an edit.
2. Edit a Level, Material or other reference filter; verify the referenced value.
3. Select an existing rule, click Add, and verify both rules remain. Then Update selected.
4. Verify text conditions with spaces, empty text and HasValue/HasNoValue.
5. Save/reload a preset and test any embedded schedule used by your workflow.

Old presets created by the buggy version have no reliable unit provenance for
numeric values. Reopen a verified source schedule and resave those presets.
This update cannot reconstruct thresholds already changed by the previous bug.
