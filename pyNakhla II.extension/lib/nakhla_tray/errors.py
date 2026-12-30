# -*- coding: utf-8 -*-
"""Error types and the per-action report used by every Cable Tray tool."""


class TrayError(Exception):
    """A problem the user can fix. The message is shown as-is in the panel.

    field: optional name of the input box that caused it, so the panel can
    highlight that box.
    """

    def __init__(self, message, field=None):
        Exception.__init__(self, message)
        self.message = message
        self.field = field

    def __str__(self):
        return self.message


class InputError(TrayError):
    """A value typed in the panel is missing or out of range."""
    pass


class Report(object):
    """Collects what happened during one action.

    Rows are (item, result, details). result is one of
    OK / Created / Failed / Skipped / Merged / Warning / Undone.
    """

    def __init__(self, title):
        self.title = title
        self.rows = []
        self.created_ids = []      # ElementIds created and kept
        self.problem_ids = []      # ElementIds the user should look at

    def add(self, item, result, details=u""):
        self.rows.append((u"{}".format(item), result, u"{}".format(details)))

    def count(self, result):
        return sum(1 for r in self.rows if r[1] == result)

    @property
    def has_problems(self):
        return any(r[1] in ("Failed", "Warning", "Skipped") for r in self.rows)

    def summary(self):
        parts = []
        for key in ("Created", "OK", "Merged", "Failed", "Skipped", "Warning", "Undone"):
            n = self.count(key)
            if n:
                parts.append(u"{} {}".format(n, key.lower()))
        return u"{}: {}".format(self.title, u", ".join(parts) if parts else u"nothing to do")

    def as_text(self):
        lines = [self.summary(), u""]
        for item, result, details in self.rows:
            line = u"{:<9} {:<8} {}".format(result, item, details)
            lines.append(line.rstrip())
        return u"\n".join(lines)


def clean_exception(error):
    """Short, readable text for an unexpected exception."""
    text = u"{}".format(error).strip()
    if not text:
        text = error.__class__.__name__
    # Revit API exceptions repeat themselves over several lines.
    return text.splitlines()[0][:300]
