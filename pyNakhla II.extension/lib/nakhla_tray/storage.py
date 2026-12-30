# -*- coding: utf-8 -*-
"""Settings and log file for the Cable Tray tools.

Both live in <pyNakhla>\\Data\\nakhla_tray so they survive pyRevit reloads and do not
depend on the pyRevit command context (which is gone once a modeless window
outlives its script). Nothing here ever raises: storage problems must never
stop the tool.
"""
import io
import json
import os
import time
import traceback

LOG_LIMIT = 1024 * 1024          # rotate the log at 1 MB


def folder():
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    old = os.path.join(base, "pyNakhla")
    path = old
    try:
        import ls_paths                     # <pyNakhla>/Data/nakhla_tray, old files copied in once
        if ls_paths.os.path.isdir(ls_paths.ROOT):
            path = ls_paths.migrate_dir(old, "nakhla_tray", skip=("load_schedule", "ls_"))
    except Exception:
        path = old
    try:
        if not os.path.isdir(path):
            os.makedirs(path)
    except Exception:
        pass
    return path


def _path(name):
    return os.path.join(folder(), name)


# -- log ---------------------------------------------------------------------

def log(tool, message, exc=False):
    """Append one line (and the traceback when exc=True) to <tool>.log."""
    try:
        path = _path(u"{}.log".format(tool))
        try:
            if os.path.isfile(path) and os.path.getsize(path) > LOG_LIMIT:
                old = path + ".old"
                if os.path.isfile(old):
                    os.remove(old)
                os.rename(path, old)
        except Exception:
            pass
        text = u"{}  {}\n".format(time.strftime("%Y-%m-%d %H:%M:%S"), message)
        if exc:
            text += u"{}\n".format(traceback.format_exc())
        with io.open(path, "a", encoding="utf-8") as handle:
            handle.write(text)
    except Exception:
        pass


def log_path(tool):
    return _path(u"{}.log".format(tool))


# -- settings ------------------------------------------------------------------

def load_settings(tool, defaults):
    """Return defaults updated with saved values of the same type.

    A corrupt file is renamed to .bad and the defaults are used, so a broken
    settings file can never stop the tool. Returns (settings, note) where note
    is a message for the user or None.
    """
    settings = dict(defaults)
    path = _path(u"{}.json".format(tool))
    if not os.path.isfile(path):
        return settings, None
    try:
        with io.open(path, "r", encoding="utf-8") as handle:
            saved = json.load(handle)
        if not isinstance(saved, dict):
            raise ValueError("settings file is not a JSON object")
    except Exception:
        log(tool, "Settings file unreadable, defaults used", exc=True)
        try:
            bad = path + ".bad"
            if os.path.isfile(bad):
                os.remove(bad)
            os.rename(path, bad)
        except Exception:
            pass
        return settings, u"Saved settings were damaged, so defaults were loaded."
    for key, default in defaults.items():
        if key not in saved:
            continue
        value = saved[key]
        try:
            if isinstance(default, bool):
                value = bool(value)
            elif isinstance(default, (int, float)):
                value = float(value)
                if value != value or value in (float("inf"), float("-inf")):
                    continue
            else:
                value = u"{}".format(value)
            settings[key] = value
        except Exception:
            continue                  # keep the default for this key only
    return settings, None


def save_settings(tool, settings):
    try:
        path = _path(u"{}.json".format(tool))
        tmp = path + ".tmp"
        data = json.dumps(settings, indent=2, sort_keys=True)
        if not isinstance(data, type(u"")):
            data = data.decode("utf-8")
        with io.open(tmp, "w", encoding="utf-8") as handle:
            handle.write(data)
        if os.path.isfile(path):
            os.remove(path)
        os.rename(tmp, path)
        return True
    except Exception:
        log(tool, "Could not save settings", exc=True)
        return False
