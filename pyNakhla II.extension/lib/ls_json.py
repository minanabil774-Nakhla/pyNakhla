# -*- coding: utf-8 -*-
"""Save Load Schedule data as JSON. Pure Python (IronPython 2.7 / CPython 3).

IronPython's json fails on the characters U+0080 to U+00FF (e.g. e-acute, squared, diameter, degree) unless
ensure_ascii is False. So the escaping is done here; the file stays plain ASCII and any JSON reader opens it.
"""
import json
import re

NOT_ASCII = re.compile(u"[^\x00-\x7f]")


def _escape(match):
    code = ord(match.group(0))
    if code > 0xFFFF:                    # CPython 3: one character, two \u escapes in JSON
        code -= 0x10000
        return "\\u%04x\\u%04x" % (0xD800 + (code >> 10), 0xDC00 + (code & 0x3FF))
    return "\\u%04x" % code


def to_text(data):
    return NOT_ASCII.sub(_escape, json.dumps(data, indent=1, ensure_ascii=False))


def save(path, data):
    """The text is made first: if that fails, the existing file is not touched."""
    text = to_text(data)
    with open(path, "w") as f:
        f.write(text)
