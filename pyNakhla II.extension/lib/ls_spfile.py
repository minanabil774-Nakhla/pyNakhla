# -*- coding: utf-8 -*-
"""Keep this PC's shared parameter file up to date with the copy shipped in lib.

ls_paths.data() copies the shipped file only when <pyNakhla>/Data has none, so a PC that
already had one never received parameters added later: Revit then created them with random
GUIDs, different on every PC. sync() adds the missing definitions with the shipped GUIDs.

Existing definitions are never changed or removed. A parameter that is already there with
another GUID is only reported, because projects made on this PC may be using it.
Pure Python (IronPython 2.7 / CPython 3); sync() never raises.
"""
# IMPORTS
import codecs
import io
import os
import shutil
import traceback


# FUNCTIONS
def _read(path):
    """Text of a shared parameter file. Revit writes UTF-16 with a BOM."""
    with io.open(path, "rb") as f:
        raw = f.read()
    if raw.startswith(codecs.BOM_UTF16_LE):
        return raw[2:].decode("utf-16-le")
    if raw.startswith(codecs.BOM_UTF16_BE):
        return raw[2:].decode("utf-16-be")
    if raw.startswith(codecs.BOM_UTF8):
        return raw[3:].decode("utf-8")
    return raw.decode("utf-8")


def _parse(text):
    """Returns (lines, {group id: name}, [param columns])."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    while lines and not lines[-1].strip():
        lines.pop()
    groups, params = {}, []
    for ln in lines:
        c = ln.split("\t")
        if c[0] == "GROUP" and len(c) >= 3:
            groups[c[1]] = c[2]
        elif c[0] == "PARAM" and len(c) >= 6:
            params.append(c)
    heads = [ln.split("\t")[0] for ln in lines]
    if "*GROUP" not in heads or "*PARAM" not in heads:
        raise ValueError("not a Revit shared parameter file")
    return lines, groups, params


def _write(path, lines):
    """Replace the file through a temporary copy; the previous version stays as .bak."""
    tmp, bak = path + ".tmp", path + ".bak"
    try:
        with io.open(tmp, "wb") as f:
            f.write(codecs.BOM_UTF16_LE + ("\r\n".join(lines) + "\r\n").encode("utf-16-le"))
        shutil.copy2(path, bak)
        try:
            shutil.copyfile(tmp, path)
        except Exception:
            shutil.copyfile(bak, path)
            raise
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def sync(path, shipped):
    """Add the definitions of `shipped` that `path` lacks. Returns (names added, warnings)."""
    try:
        if not os.path.isfile(path) or not os.path.isfile(shipped):
            return [], ["Shared parameter file not found: %s" % (shipped if os.path.isfile(path) else path)]
        if os.path.abspath(path) == os.path.abspath(shipped):
            return [], []
        lines, groups, params = _parse(_read(path))
        _, src_groups, src_params = _parse(_read(shipped))
        by_name = dict((c[2], c[1].lower()) for c in params)
        by_guid = dict((c[1].lower(), c[2]) for c in params)
        ids = dict((name, gid) for gid, name in groups.items())
        new_groups, new_params, added, warnings = [], [], [], []
        for c in src_params:
            guid, name = c[1].lower(), c[2]
            if name in by_name:
                if by_name[name] != guid:
                    warnings.append("Shared parameter '%s' has another GUID on this PC (%s, shipped %s). "
                                    "Left unchanged: existing projects may use it." % (name, by_name[name], guid))
                continue
            if guid in by_guid:
                warnings.append("Shared parameter '%s' not added: its GUID is already used by '%s' on this PC."
                                % (name, by_guid[guid]))
                continue
            grp = src_groups[c[5]]
            if grp not in ids:
                n = max([int(g) for g in groups] or [0]) + 1
                ids[grp] = str(n)
                groups[str(n)] = grp
                new_groups.append("GROUP\t%d\t%s" % (n, grp))
            new_params.append("\t".join(c[:5] + [ids[grp]] + c[6:]))
            by_name[name], by_guid[guid] = guid, name
            added.append(name)
        if new_params:
            at = [i for i, ln in enumerate(lines) if ln.split("\t")[0] in ("*GROUP", "GROUP")][-1] + 1
            _write(path, lines[:at] + new_groups + lines[at:] + new_params)
        return added, warnings
    except Exception as ex:
        traceback.print_exc()
        return [], ["Shared parameter file could not be updated (%s): %s" % (path, ex)]
