# -*- coding: utf-8 -*-
__title__ = "Import Clash\nMarkers"
__doc__ = """Version = 1.0
Date    = 09.06.2026
________________________________________________________________

Description:

Imports Navisworks Clash Detective XML reports and places Generic Model
Sphere markers at each clash point.

Features:
  - Supports filtering by status and searching clash name.
  - Native file picker.
  - Single transaction for fast batch processing.
  - Skips duplicate markers (by Clash GUID) without modification.
  - Generates a beautifully formatted summary report.

Compatible with Revit 2023+.
________________________________________________________________
Author: Mina Nabil Nakhla"""

# ╦╔╦╗╔═╗╔═╗╦═╗╔╦╗╔═╗
# ║║║║╠═╝║ ║╠╦╝ ║ ╚═╗
# ╩╩ ╩╩  ╚═╝╩╚═ ╩ ╚═╝
#==================================================
from Autodesk.Revit.DB import (
    FilteredElementCollector,
    BuiltInCategory,
    FamilySymbol,
    FamilyInstance,
    Transaction,
    XYZ,
    ElementId,
    Element
)
from Autodesk.Revit.DB.Structure import StructuralType

import clr
clr.AddReference("System")
clr.AddReference("PresentationFramework")
clr.AddReference("PresentationCore")
clr.AddReference("WindowsBase")

from Microsoft.Win32 import OpenFileDialog
import System.Windows
from System.Windows.Controls import CheckBox, TextBox, TextChangedEventHandler

import os
import sys
import xml.etree.ElementTree as ET
import traceback
from pyrevit import forms
from pyrevit import output

# ╦  ╦╔═╗╦═╗╦╔═╗╔╗ ╦  ╔═╗╔═╗
# ╚╗╔╝╠═╣╠╦╝║╠═╣╠╩╗║  ║╣ ╚═╗
#  ╚╝ ╩ ╩╩╚═╩╩ ╩╚═╝╩═╝╚═╝╚═╝
#==================================================
doc = __revit__.ActiveUIDocument.Document

# ══════════════════════════════════════════════════
#  GUARD: must be a project document, not a family
# ══════════════════════════════════════════════════
if doc.IsFamilyDocument:
    forms.alert(
        "This tool must be run from a project document, not a family.",
        title="Import Clash Markers",
        warn_icon=True
    )
    sys.exit()

# ══════════════════════════════════════════════════
#  CLASSES & HELPER FUNCTIONS
# ══════════════════════════════════════════════════

class FamilySymbolItem(object):
    """Wrapper class for ComboBox items displaying family symbols."""
    def __init__(self, symbol):
        self.symbol = symbol
    
    @property
    def display_name(self):
        try:
            family_name = Element.Name.__get__(self.symbol.Family)
            symbol_name = Element.Name.__get__(self.symbol)
            return "{}: {}".format(family_name, symbol_name)
        except Exception:
            return "Unknown Family Symbol"

class ClashMarkerWindow(forms.WPFWindow):
    """Custom WPF Window for filtering and selecting family symbols."""
    def __init__(self, xaml_file_path, clashes, family_types):
        forms.WPFWindow.__init__(self, xaml_file_path)
        self.clashes = clashes
        self.family_types = family_types
        self.selected_symbol = None
        self.selected_clashes = []
        self._setup_ui()

    def _setup_ui(self):
        # 1. Populate ComboBoxes
        self.cboFamilyType.ItemsSource = self.family_types
        if self.family_types:
            self.cboFamilyType.SelectedIndex = 0

        # Get unique clash names and populate Search ComboBox
        clash_names = sorted(list(set(c['name'] for c in self.clashes if c['name'])))
        self.cboSearch.ItemsSource = clash_names

        # 2. Get unique statuses from clashes
        statuses = set()
        for c in self.clashes:
            if c['status']:
                statuses.add(c['status'])
        
        # 3. Populate Status ListBox with checkboxes
        for st in sorted(statuses):
            cb = CheckBox()
            cb.Content = st
            cb.IsChecked = True
            cb.Margin = System.Windows.Thickness(2)
            cb.Checked += self.on_filter_changed
            cb.Unchecked += self.on_filter_changed
            self.lstStatus.Items.Add(cb)
            
        # 4. Bind events programmatically
        self.btnSelectAll.Click += self.SelectAllStatus
        self.btnSelectNone.Click += self.SelectNoneStatus
        self.btnImport.Click += self.ImportClick
        self.btnCancel.Click += self.CancelClick
        self.cboSearch.SelectionChanged += self.SearchSelectionChanged
        self.cboSearch.AddHandler(TextBox.TextChangedEvent, TextChangedEventHandler(self.SearchTextChanged))

        # 5. Initial update of the matching count
        self.update_matches()

    def on_filter_changed(self, sender, e):
        self.update_matches()

    def SearchTextChanged(self, sender, e):
        self.update_matches()

    def SearchSelectionChanged(self, sender, e):
        self.update_matches()

    def SelectAllStatus(self, sender, e):
        for cb in self.lstStatus.Items:
            cb.IsChecked = True
        self.update_matches()

    def SelectNoneStatus(self, sender, e):
        for cb in self.lstStatus.Items:
            cb.IsChecked = False
        self.update_matches()

    def get_checked_statuses(self):
        checked = []
        for cb in self.lstStatus.Items:
            if cb.IsChecked:
                checked.append(cb.Content)
        return checked

    def get_search_term(self):
        selected = self.cboSearch.SelectedItem
        if selected is not None:
            return str(selected).strip().lower()
        return self.cboSearch.Text.strip().lower()

    def update_matches(self):
        search_term = self.get_search_term()
        checked_statuses = set(self.get_checked_statuses())
        
        matching_count = 0
        total_count = len(self.clashes)
        
        for c in self.clashes:
            status_match = c['status'] in checked_statuses
            name_match = True
            if search_term:
                name_match = search_term in c['name'].lower()
                
            if status_match and name_match:
                matching_count += 1
                
        self.lblClashCount.Text = "{} of {} Clashes selected".format(matching_count, total_count)

    def CancelClick(self, sender, e):
        self.Close()

    def ImportClick(self, sender, e):
        # Validate symbol selection
        selected_item = self.cboFamilyType.SelectedItem
        if not selected_item:
            forms.alert("Please select a Family Symbol.", title="Import Warning", warn_icon=True)
            return
        self.selected_symbol = selected_item.symbol

        # Filter clashes based on UI state
        search_term = self.get_search_term()
        checked_statuses = set(self.get_checked_statuses())
        
        self.selected_clashes = []
        for c in self.clashes:
            status_match = c['status'] in checked_statuses
            name_match = True
            if search_term:
                name_match = search_term in c['name'].lower()
                
            if status_match and name_match:
                self.selected_clashes.append(c)
                
        if not self.selected_clashes:
            forms.alert("No clashes match the selected filters.", title="Import Warning", warn_icon=True)
            return

        self.DialogResult = True
        self.Close()

def set_parameter_value(instance, param_name, value, warning_set):
    """Safely sets a parameter value on a family instance and logs any warnings."""
    param = instance.LookupParameter(param_name)
    if param:
        try:
            if not param.IsReadOnly:
                param.Set(value or "")
                return True
            else:
                warning_set.add("Parameter '{}' is read-only in the selected family.".format(param_name))
        except Exception as e:
            warning_set.add("Failed to set parameter '{}': {}".format(param_name, e))
    else:
        warning_set.add("Parameter '{}' is missing from the family.".format(param_name))
    return False

# ══════════════════════════════════════════════════
#  MAIN SCRIPT EXECUTION
# ══════════════════════════════════════════════════

# 1. Native File Dialog to select XML files
dialog = OpenFileDialog()
dialog.Filter = "XML files (*.xml)|*.xml|All files (*.*)|*.*"
dialog.Title = "Select Navisworks Clash XML Files"
dialog.Multiselect = True

if not dialog.ShowDialog():
    sys.exit()

file_names = dialog.FileNames
if not file_names:
    sys.exit()

# 2. Parse XML Files and combine clashes
clashes = []
processed_guids = set()
failed_files = []

for xml_path in file_names:
    if not os.path.exists(xml_path):
        failed_files.append((os.path.basename(xml_path), "File not found"))
        continue
    try:
        tree = ET.parse(xml_path)
        root = tree.getroot()
        
        clash_elements = root.findall('.//clashgroup') + root.findall('.//clashresult')
        
        for el in clash_elements:
            name = el.get('name') or ""
            guid = el.get('guid') or ""
            status = el.get('status') or ""
            
            if not guid or guid in processed_guids:
                continue
                
            clashpoint_el = el.find('clashpoint')
            if clashpoint_el is None:
                continue
            pos3f_el = clashpoint_el.find('pos3f')
            if pos3f_el is None:
                continue
                
            try:
                x = float(pos3f_el.get('x', 0.0))
                y = float(pos3f_el.get('y', 0.0))
                z = float(pos3f_el.get('z', 0.0))
            except ValueError:
                continue
                
            clashes.append({
                'name': name,
                'guid': guid,
                'status': status,
                'x': x,
                'y': y,
                'z': z
            })
            processed_guids.add(guid)
    except Exception as e:
        failed_files.append((os.path.basename(xml_path), str(e)))

if not clashes:
    forms.alert("No valid clashes with 3D coordinates found in the selected XML files.", title="Empty XML", warn_icon=True)
    sys.exit()

# 4. Query available Revit Generic Model family symbols
symbols = FilteredElementCollector(doc)\
    .OfCategory(BuiltInCategory.OST_GenericModel)\
    .OfClass(FamilySymbol)\
    .ToElements()

family_types = [FamilySymbolItem(sym) for sym in symbols]

if not family_types:
    forms.alert(
        "No Generic Model family symbols found in the project.\n"
        "Please load a marker family (e.g. Sphere) first.",
        title="Import Error",
        warn_icon=True
    )
    sys.exit()

# 5. Display WPF Window
xaml_path = os.path.join(os.path.dirname(__file__), 'ui.xaml')
win = ClashMarkerWindow(xaml_path, clashes, family_types)
win.ShowDialog()

if not win.DialogResult:
    sys.exit()

selected_symbol = win.selected_symbol
clashes_to_import = win.selected_clashes

# 6. Build Lookup Dictionary of existing markers
existing_guids = set()
collector = FilteredElementCollector(doc)\
    .OfCategory(BuiltInCategory.OST_GenericModel)\
    .OfClass(FamilyInstance)

for inst in collector:
    param = inst.LookupParameter("Clash GUID")
    if param and param.HasValue:
        guid_val = param.AsString()
        if guid_val:
            existing_guids.add(guid_val)

# 7. Perform Placement under a Single Transaction
created_count = 0
updated_count = 0  # Will remain 0 as per "don't update" requirement
skipped_count = 0
failed_count = 0
warning_msgs = set()
error_msgs = []

t = Transaction(doc, "Import Navisworks Clash Markers")
t.Start()

try:
    # Activate symbol if not active (required before placing instances)
    if not selected_symbol.IsActive:
        selected_symbol.Activate()
        doc.Regenerate()
        
    for clash in clashes_to_import:
        guid = clash['guid']
        
        # Duplicate Prevention check
        if guid in existing_guids:
            skipped_count += 1
            continue
            
        # Place new family instance
        point = XYZ(clash['x'], clash['y'], clash['z'])
        try:
            instance = doc.Create.NewFamilyInstance(
                point,
                selected_symbol,
                StructuralType.NonStructural
            )
            
            # Map parameters
            set_parameter_value(instance, "Clash Name", clash['name'], warning_msgs)
            set_parameter_value(instance, "Clash GUID", clash['guid'], warning_msgs)
            set_parameter_value(instance, "Clash Status", clash['status'], warning_msgs)
            
            # Add to lookup to prevent duplicate in the same session
            existing_guids.add(guid)
            created_count += 1
            
        except Exception as ex:
            failed_count += 1
            error_msgs.append("Clash '{}' placement failed: {}".format(clash['name'], ex))
            
    t.Commit()
except Exception as e:
    t.RollBack()
    forms.alert("Import transaction failed and was rolled back:\n{}".format(e), title="Transaction Error", warn_icon=True)
    sys.exit()

# 8. Output Summary Report
out = output.get_output()
out.print_html("<div style='font-family: Segoe UI, sans-serif; padding: 10px;'>")
out.print_html("<h2 style='color: #2C3E50; border-bottom: 2px solid #3498DB; padding-bottom: 5px;'>Import Navisworks Clash Markers - Summary</h2>")

# List imported files
out.print_html("<h4 style='color: #2C3E50; margin-top: 15px; margin-bottom: 5px;'>Imported XML Files:</h4>")
out.print_html("<ul style='color: #5C5C65; line-height: 1.5; font-size: 12px; margin-top: 0;'>")
for xml_path in file_names:
    filename = os.path.basename(xml_path)
    fail_reason = next((reason for f, reason in failed_files if f == filename), None)
    if fail_reason:
        out.print_html("<li style='color: #C0392B;'><b>{}</b> - Failed: {}</li>".format(filename, fail_reason))
    else:
        out.print_html("<li style='color: #27AE60;'><b>{}</b> - Successfully imported</li>".format(filename))
out.print_html("</ul>")

out.print_html("""
<table style='width: 100%; border-collapse: collapse; margin-top: 15px; margin-bottom: 15px; font-size: 13px;'>
  <tr style='background-color: #ECF0F1; font-weight: bold;'>
    <th style='padding: 8px; border: 1px solid #BDC3C7; text-align: left;'>Metric</th>
    <th style='padding: 8px; border: 1px solid #BDC3C7; text-align: right; width: 100px;'>Count</th>
  </tr>
  <tr>
    <td style='padding: 8px; border: 1px solid #BDC3C7;'>Total Clashes in XML</td>
    <td style='padding: 8px; border: 1px solid #BDC3C7; text-align: right;'>{}</td>
  </tr>
  <tr>
    <td style='padding: 8px; border: 1px solid #BDC3C7;'>Total Clashes after Filters</td>
    <td style='padding: 8px; border: 1px solid #BDC3C7; text-align: right;'>{}</td>
  </tr>
  <tr style='color: #27AE60; font-weight: bold;'>
    <td style='padding: 8px; border: 1px solid #BDC3C7;'>Created Markers</td>
    <td style='padding: 8px; border: 1px solid #BDC3C7; text-align: right;'>{}</td>
  </tr>
  <tr style='color: #7F8C8D;'>
    <td style='padding: 8px; border: 1px solid #BDC3C7;'>Updated Markers</td>
    <td style='padding: 8px; border: 1px solid #BDC3C7; text-align: right;'>{}</td>
  </tr>
  <tr style='color: #F39C12; font-weight: bold;'>
    <td style='padding: 8px; border: 1px solid #BDC3C7;'>Skipped Markers (Existing/Duplicates)</td>
    <td style='padding: 8px; border: 1px solid #BDC3C7; text-align: right;'>{}</td>
  </tr>
  <tr style='color: #C0392B; font-weight: bold;'>
    <td style='padding: 8px; border: 1px solid #BDC3C7;'>Failed Markers (Errors)</td>
    <td style='padding: 8px; border: 1px solid #BDC3C7; text-align: right;'>{}</td>
  </tr>
</table>
""".format(
    len(clashes),
    len(clashes_to_import),
    created_count,
    updated_count,
    skipped_count,
    failed_count
))

if warning_msgs:
    out.print_html("<h4 style='color: #E67E22; margin-top: 20px;'>Warnings & Information:</h4>")
    out.print_html("<ul style='color: #7F8C8D; line-height: 1.5; font-size: 12px;'>")
    for w in sorted(warning_msgs):
        out.print_html("<li>{}</li>".format(w))
    out.print_html("</ul>")

if error_msgs:
    out.print_html("<h4 style='color: #C0392B; margin-top: 20px;'>Failed Placements:</h4>")
    out.print_html("<ul style='color: #C0392B; line-height: 1.5; font-size: 12px;'>")
    for err in error_msgs[:20]:
        out.print_html("<li>{}</li>".format(err))
    if len(error_msgs) > 20:
        out.print_html("<li>... and {} more errors</li>".format(len(error_msgs) - 20))
    out.print_html("</ul>")

out.print_html("</div>")
