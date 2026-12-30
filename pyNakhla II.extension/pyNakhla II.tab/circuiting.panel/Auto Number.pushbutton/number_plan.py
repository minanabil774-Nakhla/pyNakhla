# -*- coding: utf-8 -*-
"""Auto Number - entries, names and counting. No Revit and no UI, so it can be tested alone."""

import re

# VARIABLES
AUTOMATIC = u""             # parameter: Panel Name, or Mark when the element has none

LIMIT_TYPE = u"Same family and type"
LIMIT_FAMILY = u"Same family, any type"
LIMITS = (LIMIT_TYPE, LIMIT_FAMILY)

USED_SKIP = u"Skip to the next free number"
USED_ALLOW = u"Use it anyway"
USED = (USED_SKIP, USED_ALLOW)

NAMED_REPLACE = u"Replace it"
NAMED_KEEP = u"Leave the element as it is"
NAMED = (NAMED_REPLACE, NAMED_KEEP)

BEGIN_START = u"At the Start number"
BEGIN_CONTINUE = u"Continue from the last run"
BEGINS = (BEGIN_START, BEGIN_CONTINUE)

DEFAULTS = {
    "prefix": u"DB-GF", "start": u"1", "step": u"1", "suffix": u" B", "digits": 1,
    "param_key": AUTOMATIC, "param_name": u"", "limit": LIMIT_TYPE, "used": USED_SKIP,
    "named": NAMED_REPLACE, "begin": BEGIN_START, "labels": True,
    "next": -1, "bar": u"",         # remembered by the tool: next number, bar position
}
CHOICES = {"limit": LIMITS, "used": USED, "named": NAMED, "begin": BEGINS, "digits": (1, 2, 3, 4)}


class EntryError(Exception):
    """An entry the user has to correct, worded for the user."""


# FUNCTIONS
def clean(data):
    """Settings with every missing or unknown value replaced by its default."""
    result = dict(DEFAULTS)
    if not isinstance(data, dict):
        return result
    for key, default in DEFAULTS.items():
        value = data.get(key, default)
        if key in CHOICES:
            valid = value in CHOICES[key] and not isinstance(value, bool)
        elif isinstance(default, bool):
            valid = isinstance(value, bool)
        elif isinstance(default, int):
            valid = isinstance(value, int) and not isinstance(value, bool)
        else:
            valid = isinstance(value, (type(u""), str))
        if valid:
            result[key] = value
    return result


def read_start(text):
    """(number, digits typed): '01' means two digits."""
    text = (text or u"").strip()
    if not re.match(r"^[0-9]{1,9}$", text):
        raise EntryError(u"Start must be a whole number, 0 or more.")
    return int(text), len(text) if text.startswith(u"0") else 1


def read_step(text):
    text = (text or u"").strip()
    if not re.match(r"^[+-]?[0-9]{1,6}$", text) or int(text) == 0:
        raise EntryError(u"Step must be a whole number, not 0. Use -1 to count down.")
    return int(text)


def same(text):
    return (text or u"").strip().lower()


class Names(object):
    """The current value of every element whose name matters."""
    def __init__(self, values=None):
        self.values = {}
        self.holders = {}               # {name in lower case: set of element keys}
        for key, value in (values or {}).items():
            self.put(key, value)

    def put(self, key, value):
        old = same(self.values.get(key))
        if old:
            self.holders[old].discard(key)
        self.values[key] = value or u""
        if same(value):
            self.holders.setdefault(same(value), set()).add(key)

    def is_used(self, name):
        return bool(self.holders.get(same(name)))

    def duplicates(self, keys):
        """Names of these elements that another element has too."""
        return sorted(set(self.values[key] for key in keys
                          if len(self.holders.get(same(self.values.get(key)), ())) > 1))


class Counter(object):
    """The next number. number is None when the count went below 0."""
    def __init__(self, settings, names):
        start, typed = read_start(settings["start"])
        self.step = read_step(settings["step"])
        self.digits = max(settings["digits"], typed)
        self.prefix, self.suffix = settings["prefix"], settings["suffix"]
        self.skip_used = settings["used"] == USED_SKIP
        self.names = names
        if settings["begin"] == BEGIN_CONTINUE and settings["next"] >= 0:
            start = settings["next"]
        self.number = start
        self.settle()

    def name(self, number=None):
        number = self.number if number is None else number
        return u"" if number is None else u"{}{}{}".format(
            self.prefix, u"{}".format(number).zfill(self.digits), self.suffix)

    def _free(self, number, step):
        """(first usable number from here on, how many used ones were passed)"""
        passed = 0
        while number >= 0 and self.skip_used and self.names.is_used(self.name(number)):
            number += step
            passed += 1
        return (number if number >= 0 else None), passed

    def settle(self):
        """Leave a number that is already used. Returns how many were skipped."""
        if self.number is None:
            return 0
        self.number, passed = self._free(self.number, self.step)
        return passed

    def forward(self):
        """After a click, or +. Returns how many used numbers were skipped."""
        if self.number is None:
            return 0
        self.number, passed = self._free(self.number + self.step, self.step) \
            if self.number + self.step >= 0 else (None, 0)
        return passed

    def back(self):
        """-. False when there is no usable number before this one."""
        if self.number is None:
            return False
        lowest = self.number - self.step
        # counting down goes up here: that always ends, because names are limited
        number, _ = self._free(lowest, -self.step) if lowest >= 0 else (None, 0)
        if number is None:
            return False
        self.number = number
        return True

    @property
    def clash(self):
        """True when the next name is taken and 'Use it anyway' is on."""
        return self.number is not None and self.names.is_used(self.name())
