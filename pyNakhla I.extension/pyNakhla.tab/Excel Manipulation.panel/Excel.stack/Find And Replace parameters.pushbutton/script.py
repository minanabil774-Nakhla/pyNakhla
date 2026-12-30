# -*- coding: utf-8 -*-
__title__ = "Find &\nReplace Parameters"
__doc__ = """Version = 2.0
Date    = 09.08.2026
________________________________________________________________

Description:

Filter elements by parameter value and batch-replace text inside parameter values.
Compatible with Revit 2023, 2024, and 2026.

________________________________________________________________
How-To:

1. Select one or more elements in Revit.
2. Click this button.
3. Use the Filter window to narrow down selection by parameter values.
4. Click Next to select a target parameter, enter Find/Replace text and apply.

________________________________________________________________
Author: Mina Nabil Nakhla"""

from Autodesk.Revit.DB import Transaction, StorageType, ElementId
import sys
import re
import clr
from pyrevit import revit, forms, script

clr.AddReference("PresentationFramework")
clr.AddReference("PresentationCore")
clr.AddReference("WindowsBase")

import System
import System.Windows as SW
import System.Windows.Controls as SWC
from System.Windows import Visibility
from System.Windows.Controls import TreeViewItem, CheckBox
import System.Windows.Media as SWM

# ╦  ╦╔═╗╦═╗╦╔═╗╔╗ ╦  ╔═╗╔═╗
# ╚╗╔╝╠═╣╠╦╝║╠═╣╠╩╗║  ║╣ ╚═╗
#  ╚╝ ╩ ╩╩╚═╩╩ ╩╚═╝╩═╝╚═╝╚═╝
#==================================================
doc = revit.doc
uidoc = revit.uidoc

# ══════════════════════════════════════════════════
#  HELPER FUNCTIONS
# ══════════════════════════════════════════════════
def get_id_value(item):
    """Extract integer / int64 ID value across Revit 2023 (IntegerValue) and 2024-2026 (Value)."""
    if item is None:
        return None
    if hasattr(item, "Id"):
        item = item.Id
    if hasattr(item, "Value"):
        return int(item.Value)
    if hasattr(item, "IntegerValue"):
        return int(item.IntegerValue)
    try:
        return int(item)
    except (TypeError, ValueError):
        return None


def get_instance_param(element, param_name):
    """Safely retrieves a writable instance parameter from an element by name."""
    if not element:
        return None
    try:
        param = element.LookupParameter(param_name)
        if param and not param.IsReadOnly:
            return param
    except Exception:
        pass
    try:
        for param in element.Parameters:
            try:
                if param.Definition and param.Definition.Name == param_name and not param.IsReadOnly:
                    return param
            except Exception:
                continue
    except Exception:
        pass
    return None

# ══════════════════════════════════════════════════
#  WPF WINDOW 1: FILTER SELECTION ELEMENTS
# ══════════════════════════════════════════════════
class FilterWindow(forms.WPFWindow):
    def __init__(self, xaml_file, elements):
        forms.WPFWindow.__init__(self, xaml_file)
        self.elements = elements
        self.filtered_elements = list(elements)
        self._updating_tree = False
        
        # Dictionaries for tree and checkboxes tracking
        self.filter_data = {}
        self.category_checkboxes = []
        self.child_checkboxes = {}  # Map parent CheckBox -> list of child CheckBoxes
        self.parent_checkbox = {}   # Map child CheckBox -> parent CheckBox
        
        # Setup element grouping and filter dictionary
        self.group_elements()
        
        # Populate the filter tree
        self.setup_filters_tree()
        
        # Hook events
        self.TxtCategorySearch.TextChanged += self.on_search_changed
        self.TxtParameterSearch.TextChanged += self.on_search_changed
        self.BtnSelectAll.Click += self.on_select_all_click
        self.BtnClearAll.Click += self.on_clear_all_click
        self.BtnNext.Click += self.on_next_click
        self.BtnCancel.Click += self.on_cancel_click
        
        # Update matching elements preview initially
        self.update_filtered_elements()

    def _brush(self, hex_color):
        r = System.Convert.ToByte(int(hex_color[1:3], 16))
        g = System.Convert.ToByte(int(hex_color[3:5], 16))
        b = System.Convert.ToByte(int(hex_color[5:7], 16))
        return SWM.SolidColorBrush(SWM.Color.FromRgb(r, g, b))

    def group_elements(self):
        # Group selected elements by category
        elements_by_category = {}
        for elem in self.elements:
            if not elem:
                continue
            try:
                cat = elem.Category
                cat_name = cat.Name if cat else "Uncategorized"
            except Exception:
                cat_name = "Uncategorized"
            if cat_name not in elements_by_category:
                elements_by_category[cat_name] = []
            elements_by_category[cat_name].append(elem)

        # Collect parameters and unique values with cache
        self.element_param_values = {}
        for cat_name, elems in elements_by_category.items():
            self.filter_data[cat_name] = {}
            
            # Inspect a sample of elements to discover string instance parameters
            candidate_params = set()
            sample_size = min(len(elems), 20)
            for elem in elems[:sample_size]:
                try:
                    for param in elem.Parameters:
                        try:
                            if param.StorageType == StorageType.String and not param.IsReadOnly:
                                if param.Definition and param.Definition.Name:
                                    candidate_params.add(param.Definition.Name)
                        except Exception:
                            continue
                except Exception:
                    continue
            
            # Cache values only for candidate parameters on all elements
            for elem in elems:
                eid_int = get_id_value(elem.Id)
                if eid_int is None:
                    continue
                self.element_param_values[eid_int] = {}
                for p_name in candidate_params:
                    try:
                        param = elem.LookupParameter(p_name)
                        if param and param.StorageType == StorageType.String and not param.IsReadOnly:
                            val = param.AsString() or "[Not set]"
                            self.element_param_values[eid_int][p_name] = val
                            if p_name not in self.filter_data[cat_name]:
                                self.filter_data[cat_name][p_name] = {}
                            if val not in self.filter_data[cat_name][p_name]:
                                self.filter_data[cat_name][p_name][val] = []
                            self.filter_data[cat_name][p_name][val].append(elem)
                    except Exception:
                        continue

    def setup_filters_tree(self):
        self.TvFilters.Items.Clear()
        self.category_checkboxes = []
        for cat_name in sorted(self.filter_data.keys()):
            # Category node
            cat_item = TreeViewItem()
            cat_chk = CheckBox()
            cat_chk.Content = cat_name
            cat_chk.IsChecked = False
            cat_chk.FontWeight = SW.FontWeights.Bold
            cat_chk.Foreground = self._brush("#89B4FA")
            cat_item.Header = cat_chk
            self.TvFilters.Items.Add(cat_item)
            
            self.category_checkboxes.append(cat_chk)
            self.child_checkboxes[cat_chk] = []
            
            cat_chk.Checked += self.on_category_checked
            cat_chk.Unchecked += self.on_category_checked
            
            for p_name in sorted(self.filter_data[cat_name].keys()):
                # Parameter node
                p_item = TreeViewItem()
                p_chk = CheckBox()
                p_chk.Content = p_name
                p_chk.IsChecked = False
                p_chk.FontWeight = SW.FontWeights.SemiBold
                p_chk.Foreground = self._brush("#A6ADC8")
                p_item.Header = p_chk
                cat_item.Items.Add(p_item)
                
                self.child_checkboxes[p_chk] = []
                self.child_checkboxes[cat_chk].append(p_chk)
                self.parent_checkbox[p_chk] = cat_chk
                
                p_chk.Checked += self.on_parameter_checked
                p_chk.Unchecked += self.on_parameter_checked
                
                val_keys = sorted(self.filter_data[cat_name][p_name].keys())
                val_limit = 100
                for val in val_keys[:val_limit]:
                    # Value node
                    v_item = TreeViewItem()
                    v_chk = CheckBox()
                    el_count = len(self.filter_data[cat_name][p_name][val])
                    v_chk.Content = "{0} ({1} element(s))".format(val, el_count)
                    v_chk.IsChecked = False
                    v_chk.Foreground = self._brush("#CDD6F4")
                    v_item.Header = v_chk
                    p_item.Items.Add(v_item)
                    
                    self.child_checkboxes[p_chk].append(v_chk)
                    self.parent_checkbox[v_chk] = p_chk
                    
                    v_chk.Tag = (cat_name, p_name, val)
                    v_chk.Checked += self.on_value_checked
                    v_chk.Unchecked += self.on_value_checked
                    
                if len(val_keys) > val_limit:
                    more_item = TreeViewItem()
                    more_item.Header = "... and {0} more unique values".format(len(val_keys) - val_limit)
                    more_item.Foreground = self._brush("#6C7086")
                    p_item.Items.Add(more_item)

    def on_category_checked(self, sender, args):
        if self._updating_tree:
            return
        self._updating_tree = True
        state = sender.IsChecked
        for p_chk in self.child_checkboxes[sender]:
            p_chk.IsChecked = state
            for v_chk in self.child_checkboxes[p_chk]:
                v_chk.IsChecked = state
        self._updating_tree = False
        self.update_filtered_elements()

    def on_parameter_checked(self, sender, args):
        if self._updating_tree:
            return
        self._updating_tree = True
        state = sender.IsChecked
        for v_chk in self.child_checkboxes[sender]:
            v_chk.IsChecked = state
        
        # Update parent Category checkbox state
        parent = self.parent_checkbox[sender]
        siblings = self.child_checkboxes[parent]
        if all(s.IsChecked == state for s in siblings):
            parent.IsChecked = state
        else:
            parent.IsChecked = None # Indeterminate
            
        self._updating_tree = False
        self.update_filtered_elements()

    def on_value_checked(self, sender, args):
        if self._updating_tree:
            return
        self._updating_tree = True
        state = sender.IsChecked
        
        # Update parent Parameter checkbox state
        parent = self.parent_checkbox[sender]
        siblings = self.child_checkboxes[parent]
        if all(s.IsChecked == state for s in siblings):
            parent.IsChecked = state
        else:
            parent.IsChecked = None
            
        # Update grandparent Category checkbox state
        gparent = self.parent_checkbox[parent]
        gsiblings = self.child_checkboxes[gparent]
        all_gchild_checked = True
        all_gchild_unchecked = True
        for p_chk in gsiblings:
            for v_chk in self.child_checkboxes[p_chk]:
                if v_chk.IsChecked == True:
                    all_gchild_unchecked = False
                else:
                    all_gchild_checked = False
                    
        if all_gchild_checked:
            gparent.IsChecked = True
        elif all_gchild_unchecked:
            gparent.IsChecked = False
        else:
            gparent.IsChecked = None
            
        self._updating_tree = False
        self.update_filtered_elements()

    def on_search_changed(self, sender, args):
        cat_search = self.TxtCategorySearch.Text.strip().lower()
        param_search = self.TxtParameterSearch.Text.strip().lower()
        
        for cat_item in self.TvFilters.Items:
            cat_chk = cat_item.Header
            cat_name = cat_chk.Content.lower()
            cat_match = not cat_search or cat_search in cat_name
            
            any_param_visible = False
            for p_item in cat_item.Items:
                p_chk = p_item.Header
                if not isinstance(p_chk, CheckBox):
                    continue
                p_name = p_chk.Content.lower()
                p_name_match = not param_search or param_search in p_name
                
                any_val_match = False
                for v_item in p_item.Items:
                    v_chk = v_item.Header
                    if not isinstance(v_chk, CheckBox):
                        # Keep the "... and X more unique values" info label visible
                        v_item.Visibility = Visibility.Visible
                        continue
                    
                    val_str = str(v_chk.Tag[2]).lower()
                    # A value is visible if the parameter name itself matches or the value text matches
                    v_match = p_name_match or (not param_search or param_search in val_str)
                    
                    if v_match:
                        v_item.Visibility = Visibility.Visible
                        any_val_match = True
                    else:
                        v_item.Visibility = Visibility.Collapsed
                
                p_match = p_name_match or any_val_match
                
                if p_match:
                    p_item.Visibility = Visibility.Visible
                    any_param_visible = True
                else:
                    p_item.Visibility = Visibility.Collapsed
                    
            if cat_match and (not param_search or any_param_visible):
                cat_item.Visibility = Visibility.Visible
            else:
                cat_item.Visibility = Visibility.Collapsed

    def update_filtered_elements(self):
        # 1. Collect all checked filters: {cat_name: {p_name: set(val)}}
        checked_filters = {}
        for cat_chk in self.category_checkboxes:
            cat_name = cat_chk.Content
            p_chks = self.child_checkboxes.get(cat_chk, [])
            for p_chk in p_chks:
                p_name = p_chk.Content
                v_chks = self.child_checkboxes.get(p_chk, [])
                for v_chk in v_chks:
                    if v_chk.IsChecked == True:
                        if cat_name not in checked_filters:
                            checked_filters[cat_name] = {}
                        if p_name not in checked_filters[cat_name]:
                            checked_filters[cat_name][p_name] = set()
                        checked_filters[cat_name][p_name].add(v_chk.Tag[2])

        # 2. Filter elements — OR logic: element passes if it matches ANY checked value
        if not checked_filters:
            # No filters checked → all elements pass through
            self.filtered_elements = list(self.elements)
        else:
            self.filtered_elements = []
            for elem in self.elements:
                if not elem:
                    continue
                try:
                    cat = elem.Category
                    cat_name = cat.Name if cat else "Uncategorized"
                except Exception:
                    cat_name = "Uncategorized"
                if cat_name not in checked_filters:
                    continue
                eid_int = get_id_value(elem.Id)
                elem_params = self.element_param_values.get(eid_int, {})
                # Pass if the element's value for ANY checked parameter is in the allowed set
                match = False
                for p_name, allowed_vals in checked_filters[cat_name].items():
                    val = elem_params.get(p_name, "[Not set]")
                    if val in allowed_vals:
                        match = True
                        break
                if match:
                    self.filtered_elements.append(elem)

        # 3. Update right pane Element tree view
        self.update_elements_tree()

    def update_elements_tree(self):
        self.TvElements.Items.Clear()
        
        # Group matching elements by category
        grouped = {}
        for elem in self.filtered_elements:
            if not elem:
                continue
            try:
                cat = elem.Category
                cat_name = cat.Name if cat else "Uncategorized"
            except Exception:
                cat_name = "Uncategorized"
            if cat_name not in grouped:
                grouped[cat_name] = []
            grouped[cat_name].append(elem)
            
        for cat_name in sorted(grouped.keys()):
            cat_item = TreeViewItem()
            count = len(grouped[cat_name])
            
            # Header label style
            lbl = SWC.TextBlock()
            lbl.Text = "{0} [{1} element(s)]".format(cat_name, count)
            lbl.FontWeight = SW.FontWeights.Bold
            lbl.Foreground = self._brush("#A6E3A1")
            cat_item.Header = lbl
            cat_item.IsExpanded = True
            self.TvElements.Items.Add(cat_item)
            
            display_limit = 50
            for i, elem in enumerate(grouped[cat_name]):
                if i >= display_limit:
                    more_item = TreeViewItem()
                    more_item.Header = "... and {0} more elements".format(count - display_limit)
                    more_item.Foreground = self._brush("#6C7086")
                    cat_item.Items.Add(more_item)
                    break
                el_item = TreeViewItem()
                try:
                    el_name = elem.Name if hasattr(elem, "Name") else "Unnamed"
                except Exception:
                    el_name = "Unnamed"
                eid_val = get_id_value(elem.Id)
                el_item.Header = "ID: {0} ({1})".format(eid_val, el_name)
                el_item.Foreground = self._brush("#CDD6F4")
                cat_item.Items.Add(el_item)

    def on_select_all_click(self, sender, args):
        self._updating_tree = True
        for cat_chk in self.category_checkboxes:
            cat_chk.IsChecked = True
            for p_chk in self.child_checkboxes.get(cat_chk, []):
                p_chk.IsChecked = True
                for v_chk in self.child_checkboxes.get(p_chk, []):
                    v_chk.IsChecked = True
        self._updating_tree = False
        self.update_filtered_elements()

    def on_clear_all_click(self, sender, args):
        self._updating_tree = True
        for cat_chk in self.category_checkboxes:
            cat_chk.IsChecked = False
            for p_chk in self.child_checkboxes.get(cat_chk, []):
                p_chk.IsChecked = False
                for v_chk in self.child_checkboxes.get(p_chk, []):
                    v_chk.IsChecked = False
        self._updating_tree = False
        self.update_filtered_elements()

    def on_next_click(self, sender, args):
        if not self.filtered_elements:
            forms.alert("No elements match the current filter selection.", title="Filter Selection", warn_icon=True)
            return
        self.DialogResult = True
        self.Close()

    def on_cancel_click(self, sender, args):
        self.DialogResult = False
        self.Close()

# ══════════════════════════════════════════════════
#  WPF WINDOW 2: FIND & REPLACE PARAMETERS
# ══════════════════════════════════════════════════
class ReplaceWindow(forms.WPFWindow):
    def __init__(self, xaml_file, filtered_elements, element_param_values):
        forms.WPFWindow.__init__(self, xaml_file)
        self.elements = filtered_elements
        self.element_param_values = element_param_values
        self.was_applied = False
        self.param_checkboxes = []
        self._updating_params = False
        
        # Subtitle
        self.TxtSubtitle.Text = "Scope: {0} element(s) selected".format(len(self.elements))
        
        # Populate Target Parameter Checkboxes
        self._updating_params = True
        self.populate_parameters()
        self._updating_params = False
        
        # Hook events
        self.TxtParamSearch.TextChanged += self.on_param_search_changed
        self.ChkAllParams.Checked += self.on_select_all_params_toggled
        self.ChkAllParams.Unchecked += self.on_select_all_params_toggled
        self.BtnPreview.Click += self.on_preview_click
        self.BtnReplace.Click += self.on_replace_click
        self.BtnCancel.Click += self.on_cancel_click

    def _brush(self, hex_color):
        r = System.Convert.ToByte(int(hex_color[1:3], 16))
        g = System.Convert.ToByte(int(hex_color[3:5], 16))
        b = System.Convert.ToByte(int(hex_color[5:7], 16))
        return SWM.SolidColorBrush(SWM.Color.FromRgb(r, g, b))

    def populate_parameters(self):
        param_names = set()
        for elem in self.elements:
            if not elem:
                continue
            eid_int = get_id_value(elem.Id)
            cached_params = self.element_param_values.get(eid_int, {})
            for p_name in cached_params.keys():
                param_names.add(p_name)
                
        sorted_params = sorted(list(param_names))
        self.ParamCheckboxesPanel.Children.Clear()
        self.param_checkboxes = []
        
        for name in sorted_params:
            chk = CheckBox()
            chk.Content = "  " + name
            chk.FontSize = 12
            chk.Foreground = self._brush("#CDD6F4")
            chk.Margin = SW.Thickness(0, 2, 0, 2)
            chk.IsChecked = True
            chk.Tag = name
            
            chk.Checked += self.on_param_checked_changed
            chk.Unchecked += self.on_param_checked_changed
            
            self.ParamCheckboxesPanel.Children.Add(chk)
            self.param_checkboxes.append((name, chk))

    def on_param_search_changed(self, sender, args):
        search_text = self.TxtParamSearch.Text.strip().lower()
        for name, chk in self.param_checkboxes:
            if not search_text or search_text in name.lower():
                chk.Visibility = Visibility.Visible
            else:
                chk.Visibility = Visibility.Collapsed

    def on_select_all_params_toggled(self, sender, args):
        if self._updating_params:
            return
        self._updating_params = True
        state = self.ChkAllParams.IsChecked == True
        for name, chk in self.param_checkboxes:
            chk.IsChecked = state
        self._updating_params = False

    def on_param_checked_changed(self, sender, args):
        if self._updating_params:
            return
        self._updating_params = True
        total = len(self.param_checkboxes)
        checked_count = sum(1 for name, chk in self.param_checkboxes if chk.IsChecked == True)
        if checked_count == total:
            self.ChkAllParams.IsChecked = True
        elif checked_count == 0:
            self.ChkAllParams.IsChecked = False
        else:
            self.ChkAllParams.IsChecked = None # Indeterminate
        self._updating_params = False

    def get_selected_params(self):
        return [name for name, chk in self.param_checkboxes if chk.IsChecked == True]

    def is_match(self, value, find, case_sensitive, whole_value):
        if not value or not find:
            return False
        
        if whole_value:
            if case_sensitive:
                return value == find
            else:
                return value.lower() == find.lower()
        else:
            if case_sensitive:
                return find in value
            else:
                return find.lower() in value.lower()

    def do_replace(self, value, find, replace, case_sensitive, whole_value):
        if whole_value:
            return replace
        
        if case_sensitive:
            return value.replace(find, replace)
        else:
            return re.sub(re.escape(find), lambda m: replace, value, flags=re.IGNORECASE)

    def on_preview_click(self, sender, args):
        selected_params = self.get_selected_params()
        if not selected_params:
            self.TxtLog.Text = "⚠ Please select at least one parameter."
            self.TxtLog.Foreground = self._brush("#FAB387")
            return
            
        find_text = self.TxtFind.Text
        if not find_text:
            self.TxtLog.Text = "⚠ Please enter text to find."
            self.TxtLog.Foreground = self._brush("#FAB387")
            return
            
        replace_text = self.TxtReplace.Text or ""
        case_sensitive = self.ChkCase.IsChecked == True
        whole_value = self.ChkWhole.IsChecked == True
        
        matching_count = 0
        lines = []
        
        for elem in self.elements:
            if not elem:
                continue
            eid_int = get_id_value(elem.Id)
            cached_params = self.element_param_values.get(eid_int, {})
            
            for param_name in selected_params:
                val = cached_params.get(param_name, "")
                if val == "[Not set]":
                    val = ""
                if self.is_match(val, find_text, case_sensitive, whole_value):
                    new_val = self.do_replace(val, find_text, replace_text, case_sensitive, whole_value)
                    if new_val != val:
                        matching_count += 1
                        if len(lines) < 20:
                            try:
                                elem_name = elem.Name if hasattr(elem, "Name") else "Element"
                            except Exception:
                                elem_name = "Element"
                            lines.append("  ID {0} ({1}) | {2} | '{3}' -> '{4}'".format(
                                eid_int, elem_name[:12], param_name[:12], val, new_val
                            ))
                            
        if not lines:
            self.TxtLog.Text = "∅ No matches found."
            self.TxtLog.Foreground = self._brush("#FAB387")
        else:
            tail = "\n  ... (showing first 20)" if matching_count > 20 else ""
            self.TxtLog.Text = "🔍 Found {0} matches:\n\n".format(matching_count) + "\n".join(lines) + tail
            self.TxtLog.Foreground = self._brush("#89DCEB")

    def on_replace_click(self, sender, args):
        selected_params = self.get_selected_params()
        if not selected_params:
            self.TxtLog.Text = "⚠ Please select at least one parameter."
            self.TxtLog.Foreground = self._brush("#FAB387")
            return
            
        find_text = self.TxtFind.Text
        if not find_text:
            self.TxtLog.Text = "⚠ Please enter text to find."
            self.TxtLog.Foreground = self._brush("#FAB387")
            return
            
        replace_text = self.TxtReplace.Text or ""
        case_sensitive = self.ChkCase.IsChecked == True
        whole_value = self.ChkWhole.IsChecked == True
        
        matching_count = 0
        examples = []
        
        for elem in self.elements:
            if not elem:
                continue
            eid_int = get_id_value(elem.Id)
            cached_params = self.element_param_values.get(eid_int, {})
            
            for param_name in selected_params:
                val = cached_params.get(param_name, "")
                if val == "[Not set]":
                    val = ""
                if self.is_match(val, find_text, case_sensitive, whole_value):
                    new_val = self.do_replace(val, find_text, replace_text, case_sensitive, whole_value)
                    if new_val != val:
                        matching_count += 1
                        if len(examples) < 10:
                            examples.append((eid_int, param_name, val, new_val))
                            
        if matching_count == 0:
            forms.alert("No matching text found. No changes will be applied.", title="Find & Replace")
            return
            
        preview_msg = "Total filtered elements: {0}\n".format(len(self.elements))
        preview_msg += "Parameters checked: {0}\n".format(len(selected_params))
        preview_msg += "Matches to modify: {0}\n\n".format(matching_count)
        preview_msg += "First 10 examples:\n"
        for eid, pname, old, new in examples:
            preview_msg += "- ID {0} ({1}): '{2}' -> '{3}'\n".format(eid, pname, old, new)
        preview_msg += "\nDo you want to apply these changes?"
        
        confirmed = forms.alert(preview_msg, title="Confirm Changes", yes=True, no=True)
        if not confirmed:
            return
            
        self.changed_count = 0
        self.skipped_count = 0
        
        try:
            with revit.Transaction("Find and Replace Parameter Values"):
                for elem in self.elements:
                    if not elem:
                        continue
                    eid_int = get_id_value(elem.Id)
                    cached_params = self.element_param_values.get(eid_int, {})
                    
                    for param_name in selected_params:
                        val = cached_params.get(param_name, "")
                        if val == "[Not set]":
                            val = ""
                        if self.is_match(val, find_text, case_sensitive, whole_value):
                            new_val = self.do_replace(val, find_text, replace_text, case_sensitive, whole_value)
                            if new_val != val:
                                param = get_instance_param(elem, param_name)
                                if param and not param.IsReadOnly:
                                    try:
                                        success = param.Set(new_val)
                                        if success:
                                            self.changed_count += 1
                                            if eid_int in self.element_param_values:
                                                self.element_param_values[eid_int][param_name] = new_val
                                        else:
                                            self.skipped_count += 1
                                    except Exception:
                                        self.skipped_count += 1
                                else:
                                    self.skipped_count += 1
                            else:
                                self.skipped_count += 1
                        else:
                            self.skipped_count += 1
                            
            self.was_applied = True
            
            # Print final report to output window
            print("FIND & REPLACE PARAMETERS REPORT")
            print("================================")
            print("Parameters searched: {0}".format(", ".join(selected_params)))
            print("Find text:           '{0}'".format(find_text))
            print("Replacement text:    '{0}'".format(replace_text))
            print("Changed parameters:  {0}".format(self.changed_count))
            print("Skipped parameters:  {0}".format(self.skipped_count))
            
            # Display success report in log box
            self.TxtLog.Text = "✅ Changes applied successfully!\n\n"
            self.TxtLog.Text += "Changed Parameter Values: {0}\n".format(self.changed_count)
            self.TxtLog.Text += "Skipped Parameter Values: {0}".format(self.skipped_count)
            self.TxtLog.Foreground = self._brush("#A6E3A1")
            
            forms.toast("Find & Replace completed successfully.", title="Success", appid="pyNakhla")
            
        except Exception as ex:
            self.TxtLog.Text = "❌ An error occurred during replacement:\n\n{0}".format(str(ex))
            self.TxtLog.Foreground = self._brush("#F38BA8")

    def on_cancel_click(self, sender, args):
        self.Close()

# ══════════════════════════════════════════════════
#  MAIN EXECUTION
# ══════════════════════════════════════════════════
def main():
    if not doc:
        forms.alert("No active document found.", title="Find & Replace Parameters", warn_icon=True)
        sys.exit()

    if doc.IsFamilyDocument:
        forms.alert("This tool must be run from a project document, not a family document.", title="Find & Replace Parameters", warn_icon=True)
        sys.exit()

    # 1. Get the current selected elements from Revit
    raw_ids = list(uidoc.Selection.GetElementIds()) if uidoc and uidoc.Selection else []

    if not raw_ids:
        forms.alert("No elements selected. Please select Revit elements first.", title="Find & Replace Parameters", warn_icon=True)
        sys.exit()

    elements = []
    for eid in raw_ids:
        try:
            elem = doc.GetElement(eid)
            if elem is not None:
                elements.append(elem)
        except Exception:
            continue

    if not elements:
        forms.alert("No valid elements could be retrieved. Please check your selection.", title="Find & Replace Parameters", warn_icon=True)
        sys.exit()

    # 2. Show Window 1 (Filter Selection Window)
    filter_xaml = script.get_bundle_file("ui_filter.xaml")
    filter_window = FilterWindow(filter_xaml, elements)
    
    if not filter_window.ShowDialog():
        sys.exit()
        
    filtered_elements = filter_window.filtered_elements
    if not filtered_elements:
        forms.alert("No elements matched the filter criteria.", title="Filter selection")
        sys.exit()
        
    # 3. Show Window 2 (Replace Window)
    replace_xaml = script.get_bundle_file("ui_replace.xaml")
    replace_window = ReplaceWindow(replace_xaml, filtered_elements, filter_window.element_param_values)
    replace_window.ShowDialog()

if __name__ == '__main__':
    main()

