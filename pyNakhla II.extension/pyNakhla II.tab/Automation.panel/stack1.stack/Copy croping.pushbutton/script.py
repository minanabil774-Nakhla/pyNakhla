# -*- coding: utf-8 -*-
"""Copy the crop of a parent view and all its dependents onto the active view.

pyRevit / IronPython 2.7 & CPython 3, Revit 2023-2027.
"""

__title__ = "Copy\nCrops"
__author__ = "Mina Nabil Nakhla"
__doc__ = """Copy a parent view's crop and its dependent views' crops to the active view.

Click: pick the source parent view (only views with dependents, of the same type
and direction as the active view are listed). The active view gets the source
parent's crop, and each source dependent gets a matching dependent under the
active view - updated if one with the same name suffix exists, created otherwise.
  L1 - Power - Zone A  ->  L2 - Power - Zone A
Works across levels; rectangular, rotated and non-rectangular crops, scope boxes
and annotation crops are copied. Split crops can't be copied (Revit API limit).

Shift+Click: settings - copy parent crop, annotation crop, scope boxes,
what to do with existing dependents, and naming.
"""

from Autodesk.Revit.DB import (
    SubTransaction, Transaction, TransactionStatus, ViewDuplicateOption,
)
from pyrevit import forms

import crop_core as core


TITLE = core.TITLE


def run_in_subtransaction(doc, action):
    """Run action in its own SubTransaction. Returns (error or None, result)."""
    sub = SubTransaction(doc)
    try:
        if sub.Start() != TransactionStatus.Started:
            raise RuntimeError("Could not start the view transaction.")
        result = action()
        if sub.Commit() != TransactionStatus.Committed:
            raise RuntimeError("Revit did not accept the change.")
        return None, result
    except Exception as error:
        if sub.GetStatus() == TransactionStatus.Started:
            sub.RollBack()
        return (str(error) or error.__class__.__name__), None
    finally:
        sub.Dispose()


def summarize(rows, limit=12):
    lines = [u"{}: {}".format(name, detail) for name, detail in rows[:limit]]
    if len(rows) > limit:
        lines.append("... and {} more.".format(len(rows) - limit))
    return u"\n".join(lines)


def describe(method, warnings):
    text = method
    if warnings:
        text += " (" + "; ".join(warnings) + ")"
    return text


def pick_source(sources):
    labels = {}
    for view in sources:
        count = view.GetDependentViewIds().Count
        label = u"{}   [{} dependent{}]".format(view.Name, count, "" if count == 1 else "s")
        labels[label] = view
    choice = forms.SelectFromList.show(
        sorted(labels.keys(), key=lambda text: text.lower()),
        title="{} - pick the source parent view".format(TITLE),
        button_name="Copy crops", multiselect=False, width=520, height=520)
    return labels.get(choice) if choice else None


def main():
    uidoc = __revit__.ActiveUIDocument
    if uidoc is None:
        return
    doc = uidoc.Document
    if doc.IsReadOnly:
        forms.alert("The document is read-only.", title=TITLE)
        return

    target, note = core.resolve_target(doc, uidoc.ActiveView)
    problem = core.view_problem(target)
    if problem:
        forms.alert(problem, title=TITLE)
        return
    sources = core.candidate_sources(doc, target)
    if not sources:
        forms.alert("No other {} view with dependent views was found.\n\nThe source must have "
                    "dependents and look in the same direction as the active view."
                    .format(target.ViewType), title=TITLE)
        return
    source = pick_source(sources)
    if source is None:
        return

    settings = core.load_settings()
    source_parent = core.CropData(source)
    source_dependents = [core.CropData(view) for view in core.dependents(doc, source)]
    target_dependents = core.dependents(doc, target)
    can_create = target.CanViewBeDuplicated(ViewDuplicateOption.AsDependent)
    taken = core.view_names(doc)
    used = set()

    updated, created, skipped, failed = [], [], [], []

    transaction = Transaction(doc, TITLE)
    transaction.Start()
    try:
        if settings["copy_parent"]:
            error, result = run_in_subtransaction(
                doc, lambda: core.apply_crop(target, source_parent, settings))
            if error:
                failed.append((target.Name, error))
            else:
                updated.append((target.Name, describe(*result)))

        for data in source_dependents:
            key = core.match_key(data.name, source.Name)
            match = None
            if settings["existing"] != "new":
                for view in target_dependents:
                    view_id = core.id_value(view.Id)
                    if view_id not in used and core.match_key(view.Name, target.Name) == key:
                        match = view
                        used.add(view_id)
                        break

            if match is not None:
                if settings["existing"] == "skip":
                    skipped.append((match.Name, u"already exists (matches '{}')".format(data.name)))
                    continue
                error, result = run_in_subtransaction(
                    doc, lambda: core.apply_crop(match, data, settings))
                if error:
                    failed.append((match.Name, error))
                else:
                    updated.append((match.Name, describe(*result)))
                continue

            if not can_create:
                failed.append((data.name, "The active view can't have dependent views."))
                continue

            def create():
                new_view = doc.GetElement(target.Duplicate(ViewDuplicateOption.AsDependent))
                if settings["rename"]:
                    new_view.Name = core.unique_name(
                        core.new_dependent_name(data.name, source.Name, target.Name), taken)
                doc.Regenerate()
                method, warnings = core.apply_crop(new_view, data, settings)
                return new_view.Name, method, warnings

            error, result = run_in_subtransaction(doc, create)
            if error:
                failed.append((data.name, "Could not create: " + error))
            else:
                name, method, warnings = result
                taken.add(name.lower())
                created.append((name, describe(method, warnings)))

        if not (updated or created):
            transaction.RollBack()
            message = "Nothing was changed."
            if failed:
                message += "\n\n" + summarize(failed)
            if skipped:
                message += "\n\nSkipped (existing dependents, see Shift+Click settings):\n" + \
                    summarize(skipped)
            forms.alert(message, title=TITLE, warn_icon=bool(failed))
            return
        transaction.Commit()
    except Exception as error:
        if transaction.HasStarted() and not transaction.HasEnded():
            transaction.RollBack()
        forms.alert(u"Could not complete:\n\n{}".format(error), title=TITLE, warn_icon=True)
        return

    lines = [u"Source: {}\nTarget: {}".format(source.Name, target.Name)]
    if note:
        lines.append(note)
    if updated:
        lines.append(u"Updated {}:\n{}".format(len(updated), summarize(updated)))
    if created:
        lines.append(u"Created {} dependent{}:\n{}".format(
            len(created), "" if len(created) == 1 else "s", summarize(created)))
    if skipped:
        lines.append(u"Skipped {}:\n{}".format(len(skipped), summarize(skipped)))
    if failed:
        lines.append(u"Failed {}:\n{}".format(len(failed), summarize(failed)))
    forms.alert(u"\n\n".join(lines), title=TITLE, warn_icon=bool(failed))


if __name__ == "__main__":
    main()
