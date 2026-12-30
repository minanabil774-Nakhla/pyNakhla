# -*- coding: utf-8 -*-
"""One data folder for every pyNakhla tool: <pyNakhla folder>/Data, i.e. the folder that
holds pyNakhla II.extension.

Settings, window state, Calculate snapshots, editable tables, the shared parameter file
and the Cable Tray tools' logs all live there. Files found in the old places
(%APPDATA%\\pyNakhla, Documents\\pyNakhla, lib\\) are copied in the first time.
Pure Python (IronPython 2.7 / CPython 3); nothing here raises.
"""
import os
import shutil

LIB = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(LIB))          # ...\pyNakhla  (parent of the .extension)
DATA = os.path.join(ROOT, "Data")
OLD_APPDATA = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "pyNakhla")


def _mkdir(p):
    try:
        if not os.path.isdir(p):
            os.makedirs(p)
    except Exception:
        pass
    return p


def folder(*sub):
    """Data folder (or a sub-folder of it), created when missing."""
    return _mkdir(os.path.join(DATA, *sub))


def data(name, *old):
    """Path of a data file. When it does not exist yet, the first existing file in `old`
    (earlier locations, or the copy shipped in lib) is copied in."""
    p = os.path.join(folder(), name)
    if not os.path.exists(p):
        for o in old:
            try:
                if o and os.path.isfile(o):
                    shutil.copy2(o, p)
                    break
            except Exception:
                pass
    return p


def migrate_dir(old_dir, sub, skip=()):
    """Copy files from an old folder into Data/<sub> once (existing files are kept)."""
    new = folder(sub) if sub else folder()
    try:
        if os.path.isdir(old_dir):
            for n in os.listdir(old_dir):
                s, d = os.path.join(old_dir, n), os.path.join(new, n)
                if os.path.isfile(s) and not os.path.exists(d) and not n.startswith(tuple(skip)):
                    shutil.copy2(s, d)
    except Exception:
        pass
    return new
