# -*- coding: utf-8 -*-
"""Shift+Click settings window for the Load Schedule tools (IronPython + pyRevit forms)."""
import os
import clr
clr.AddReference("System.Data")
from System.Data import DataTable
from System import String, Double
from pyrevit import forms
from Autodesk.Revit.DB import FilteredElementCollector
from Autodesk.Revit.DB.Electrical import ElectricalLoadClassification

import ls_settings as S

XAML = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ls_settings_window.xaml")
METHODS = ["Cable_Tray", "Cable_Ladder", "Conduit", "Clipped"]


def _f(text, default):
    try:
        return float(str(text).strip())
    except ValueError:
        return default


class SettingsWindow(forms.WPFWindow):
    def __init__(self, doc):
        forms.WPFWindow.__init__(self, XAML)
        self.doc = doc
        self.saved = False
        self._fill(S.load())

    def _fill(self, st):
        self.premises.ItemsSource = S.PREMISES
        self.premises.SelectedItem = st["premises"]
        self.install_method.ItemsSource = METHODS
        self.install_method.SelectedItem = st["install_method"]
        self.pf.Text = str(st["pf"])
        self.smdb_factor.Text = str(st["smdb_factor"])
        self.vd_limit.Text = str(st.get("vd_limit", 4.0))
        self.feeder_cable_type.Text = st["feeder_cable_type"]
        self.final_cable_type.Text = st["final_cable_type"]
        self.overwrite_cables.IsChecked = bool(st["overwrite_cables"])
        self.excel_template.Text = st.get("excel_template", "")
        t = st["templates"]
        self.t_mdb.IsChecked, self.t_busbar.IsChecked = t.get("MDB", True), t.get("BUSBAR", True)
        self.t_smdb.IsChecked, self.t_fdb.IsChecked = t.get("SMDB", True), t.get("FDB-3PH", True)

        self.rcd = DataTable()
        self.rcd.Columns.Add("Name", String)
        self.rcd.Columns.Add("Rating", Double)
        self.rcd.Columns.Add("mA", Double)
        for g in st["rcd_groups"]:
            self.rcd.Rows.Add(g["name"], float(g["rating"]), float(g["ma"]))
        self.rcd_grid.ItemsSource = self.rcd.DefaultView

        self.map = DataTable()
        self.map.Columns.Add("LoadClass", String)
        self.map.Columns.Add("DivType", String)
        self.map.Columns.Add("RcdGroup", String)
        names = sorted(set(lc.Name for lc in FilteredElementCollector(self.doc).OfClass(ElectricalLoadClassification)))
        for n in names:
            self.map.Rows.Add(n, S.div_type_for(st, n), S.rcd_group_for(st, n) or "None")
        self.divtype_col.ItemsSource = S.DIV_TYPES
        self.rcd_col.ItemsSource = [g["name"] for g in st["rcd_groups"]] + ["None"]
        self.map_grid.ItemsSource = self.map.DefaultView

    # ---- buttons
    def browse_template(self, sender, args):
        p = forms.pick_file(file_ext="xlsx")
        if p:
            self.excel_template.Text = p

    def reset_click(self, sender, args):
        self._fill(S.load_defaults())

    def cancel_click(self, sender, args):
        self.Close()

    def save_click(self, sender, args):
        st = S.load()
        st["premises"] = self.premises.SelectedItem or "Residential"
        st["install_method"] = self.install_method.SelectedItem or "Cable_Tray"
        st["pf"] = _f(self.pf.Text, 0.85)
        st["smdb_factor"] = _f(self.smdb_factor.Text, 0.9)
        st["vd_limit"] = _f(self.vd_limit.Text, 4.0)
        st["feeder_cable_type"] = self.feeder_cable_type.Text.strip()
        st["final_cable_type"] = self.final_cable_type.Text.strip()
        st["overwrite_cables"] = bool(self.overwrite_cables.IsChecked)
        st["excel_template"] = self.excel_template.Text.strip()
        st["templates"] = {"MDB": bool(self.t_mdb.IsChecked), "BUSBAR": bool(self.t_busbar.IsChecked),
                           "SMDB": bool(self.t_smdb.IsChecked), "FDB-3PH": bool(self.t_fdb.IsChecked)}
        groups = []
        for row in self.rcd.Rows:
            name = row["Name"]
            if name is None or str(name).strip() == "" or str(type(name)) == "<type 'DBNull'>":
                continue
            try:
                groups.append({"name": str(name).strip(), "rating": float(row["Rating"]), "ma": float(row["mA"])})
            except Exception:
                continue
        st["rcd_groups"] = groups
        st["div_map"] = dict((str(r["LoadClass"]), str(r["DivType"])) for r in self.map.Rows
                             if r["DivType"] is not None and str(r["DivType"]) in S.DIV_TYPES)
        # store only the RCD groups that differ from the default rule
        st["rcd_map"] = {}
        for r in self.map.Rows:
            lc, g = str(r["LoadClass"]), str(r["RcdGroup"])
            if g and g != str(S.rcd_group_for(dict(st, rcd_map={}), lc) or "None"):
                st["rcd_map"][lc] = g
        S.save(st)
        self.saved = True
        self.Close()


def show(doc):
    w = SettingsWindow(doc)
    w.ShowDialog()
    return w.saved
