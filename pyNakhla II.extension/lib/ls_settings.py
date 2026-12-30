# -*- coding: utf-8 -*-
"""Load Schedule settings (Shift+Click). Stored in <pyNakhla>/Data/load_schedule.json (ls_paths).
Pure Python (IronPython 2.7 / CPython 3)."""
import json
import os

import ls_paths as P

DIV_TYPES = ["PWR", "LTG", "WH", "MO", "AC", "CCU"]
PREMISES = ["Residential", "Commercial", "Hotel"]
HV_TYPES = ["Other", "AC", "Motor", "EVSE", "Retail", "Future", "Dead"]

DEFAULTS = {
    "premises": "Residential",          # diversity column when a board has no Premises_Type
    "pf": 0.85,
    "smdb_factor": 0.9,                 # Excel 'Load After Diversity' = TDL x 0.9 (SMDB / MDB level)
    "vd_limit": 4.0,                    # cumulative voltage drop warning limit, %
    "install_method": "Cable_Tray",
    "feeder_cable_type": "XLPE/SWA/CU/PVC",
    "final_cable_type": "S/C",
    "overwrite_cables": False,          # False: keep cable sizes typed on circuits, fill blanks only
    "rcd_groups": [{"name": "RCD-1", "rating": 40, "ma": 100},
                   {"name": "RCD-2", "rating": 63, "ma": 30}],
    "div_map": {},                      # Revit load classification -> PWR/LTG/WH/MO/AC/CCU
    "rcd_map": {},                      # Revit load classification -> RCD group name (or "None")
    "rcd_by_divtype": {"LTG": 0, "AC": 0, "*": 1},   # default rule: index into rcd_groups
    "templates": {"MDB": True, "BUSBAR": True, "SMDB": True, "FDB-3PH": True},
    "export_folder": "",
    "excel_template": "",
    # ---- Load Schedule Manager
    "template_set": "pyNakhla",         # pyNakhla (FDB-3PH/SMDB/MDB/BUSBAR) or IMP (A20(e) brief)
    "load_source": "Revit",             # Revit (families) | Points (No. x W) | Both (Revit, list differences)
    "both_tolerance_pct": 10.0,
    "load_types": [],                   # designer rows added to / overriding the REF load-code library
    "balance": {"cross_rcd": False, "limit": 10.0, "unit": "%"},
    "checks": {"max_per_rcd": 9, "min_spare_pct": 10.0, "fdb_max_ways_3ph": 14, "smdb_max_ways_3ph": 18,
               "imbalance_limit": 10.0, "imbalance_unit": "%"},
    # A5(m) maximum residual operating current by diversity type (Wiring Regs 2020 p.109)
    "rcd_ma_by_divtype": {"PWR": 30, "WH": 30, "CCU": 30, "LTG": 100, "AC": 100, "MO": 100},
    "wet_room_words": ["bath", "toilet", "wc", "shower"],   # A5(m) Note 2: 30 mA in bathrooms
    "spares": {"enabled": True, "pct": 10.0, "min": 1, "rating": "auto"},   # spare ways per RCD section
    "imp_merge_rcd": False,   # IMP_Final schedules: one RCD cell per circuit row (True = merged RCD blocks)
}


def path():
    return P.data("load_schedule.json", os.path.join(P.OLD_APPDATA, "load_schedule.json"))


def load_defaults():
    return json.loads(json.dumps(DEFAULTS))


def snapshot_path(doc_title):
    """Where Calculate leaves the data for Export (one file per model)."""
    safe = "".join(ch if ch.isalnum() or ch in " ._-" else "_" for ch in (doc_title or "model"))
    d = P.migrate_dir(os.path.join(P.OLD_APPDATA, "load_schedule_snapshots"), "load_schedule_snapshots")
    return os.path.join(d, safe + ".json")


def load():
    s = json.loads(json.dumps(DEFAULTS))
    try:
        with open(path()) as f:
            s.update(json.load(f))
    except (IOError, OSError, ValueError):
        pass
    return s


def save(s):
    p = path()
    d = os.path.dirname(p)
    if not os.path.isdir(d):
        os.makedirs(d)
    with open(p, "w") as f:
        json.dump(s, f, indent=1)


def guess_div_type(load_class):
    """Default diversity type for a Revit load classification name (used until mapped)."""
    import re
    n = (load_class or "").lower()
    words = set(re.split(r"[^a-z0-9]+", n))
    if "light" in n or "ltg" in words:
        return "LTG"
    if "water heater" in n or words & set(["ewh", "wh", "heater"]):
        return "WH"
    if "cook" in n or words & set(["range", "ccu"]):
        return "CCU"
    if words & set(["motor", "motors", "pump", "pumps", "elevator", "lift", "lifts", "fan", "fans"]):
        return "MO"
    if "hvac" in n or "cooling" in n or words & set(["ac", "fcu", "ahu", "vav"]):
        return "AC"
    return "PWR"


def div_type_for(settings, load_class):
    return settings.get("div_map", {}).get(load_class) or guess_div_type(load_class)


def rcd_group_for(settings, load_class):
    """RCD group for a load classification: explicit map first, else by diversity type
    (default: lighting & AC/FCU -> 1st group, everything else -> 2nd group)."""
    g = settings.get("rcd_map", {}).get(load_class)
    if g:
        return None if g == "None" else g
    groups = [x["name"] for x in settings.get("rcd_groups", [])]
    if not groups:
        return None
    rule = settings.get("rcd_by_divtype", DEFAULTS["rcd_by_divtype"])
    i = rule.get(div_type_for(settings, load_class), rule.get("*", 0))
    try:
        i = int(i)
    except (TypeError, ValueError):
        return i if i in groups else groups[-1]
    return groups[min(i, len(groups) - 1)]
