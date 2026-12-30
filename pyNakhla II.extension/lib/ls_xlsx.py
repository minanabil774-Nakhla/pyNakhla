# -*- coding: utf-8 -*-
"""Minimal .xlsx reader: values of every sheet as rows of python values.

Pure Python, no openpyxl: works in pyRevit's IronPython 2.7 and in CPython 3.
Reads cell values only (numbers, shared/inline strings, booleans, cached formula
results); styles are ignored.
"""
import re
import zipfile

_CELL = re.compile(r'<c\b([^>]*?)(?:/>|>(.*?)</c>)', re.S)
_ROW = re.compile(r'<row\b[^>]*>(.*?)</row>', re.S)
_T = re.compile(r'<t\b[^>]*>(.*?)</t>', re.S)
_V = re.compile(r'<v>(.*?)</v>', re.S)
_ATTR = re.compile(r'(\w+)="([^"]*)"')
_ENT = {"&lt;": "<", "&gt;": ">", "&quot;": '"', "&apos;": "'"}


def _unesc(s):
    s = re.sub(r"&#x([0-9a-fA-F]+);", lambda m: _chr(int(m.group(1), 16)), s)
    s = re.sub(r"&#(\d+);", lambda m: _chr(int(m.group(1))), s)
    for k, v in _ENT.items():
        s = s.replace(k, v)
    return s.replace("&amp;", "&")


def _chr(i):
    try:
        return unichr(i)          # noqa: F821  (IronPython 2.7)
    except NameError:
        return chr(i)


def _text(b):
    try:
        return b.decode("utf-8")
    except AttributeError:
        return b


def _col(ref):
    n = 0
    for ch in re.match(r"[A-Z]+", ref).group(0):
        n = n * 26 + ord(ch) - 64
    return n - 1


def read(path):
    """{sheet name: [[value, ...], ...]} (rows padded with None, 0-based)."""
    z = zipfile.ZipFile(path)
    try:
        names = z.namelist()
        shared = []
        if "xl/sharedStrings.xml" in names:
            for si in re.findall(r"<si>(.*?)</si>", _text(z.read("xl/sharedStrings.xml")), re.S):
                shared.append(_unesc("".join(_T.findall(si))))
        wb = _text(z.read("xl/workbook.xml"))
        rels = _text(z.read("xl/_rels/workbook.xml.rels"))
        target = {}
        for m in re.finditer(r"<Relationship\b([^>]*)/?>", rels):
            a = dict(_ATTR.findall(m.group(1)))
            target[a.get("Id")] = a.get("Target", "")
        out = {}
        for m in re.finditer(r"<sheet\b([^>]*)/>", wb):
            a = dict(re.findall(r'([\w:]+)="([^"]*)"', m.group(1)))
            t = target.get(a.get("r:id"), "")
            t = t.lstrip("/")
            p = t if t.startswith("xl/") else "xl/" + t
            out[_unesc(a.get("name", ""))] = _sheet(_text(z.read(p)), shared)
        return out
    finally:
        z.close()


def _sheet(xml, shared):
    rows = []
    for rm in _ROW.finditer(xml):
        cells = {}
        for cm in _CELL.finditer(rm.group(1)):
            a = dict(_ATTR.findall(cm.group(1)))
            body = cm.group(2) or ""
            t = a.get("t", "n")
            if t == "inlineStr":
                v = _unesc("".join(_T.findall(body)))
            else:
                vm = _V.search(body)
                if not vm:
                    continue
                raw = _unesc(vm.group(1))
                if t == "s":
                    v = shared[int(raw)]
                elif t == "b":
                    v = raw == "1"
                elif t in ("str", "e"):
                    v = raw
                else:
                    try:
                        f = float(raw)
                        v = int(f) if f == int(f) and "." not in raw and "E" not in raw.upper() else f
                    except ValueError:
                        v = raw
            cells[_col(a.get("r", "A1"))] = v
        r = int(re.search(r'\br="(\d+)"', rm.group(0)).group(1)) - 1 if re.search(r'\br="(\d+)"', rm.group(0)) else len(rows)
        while len(rows) < r:
            rows.append([])
        rows.append([cells.get(i) for i in range(max(cells) + 1)] if cells else [])
    return rows
