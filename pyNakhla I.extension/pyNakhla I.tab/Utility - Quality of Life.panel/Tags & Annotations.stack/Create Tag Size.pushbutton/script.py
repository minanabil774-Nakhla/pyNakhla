# -*- coding: utf-8 -*-
__title__ = "Create Tag Size"
__doc__ = """1. Select one or more tag elements.
2. Enter the new text size.
3. Automatically creates a new type in the family (Option B: Visibility Toggle) and applies it to the selected tags."""

import clr
import math
import re

# Revit API
clr.AddReference('RevitAPI')
clr.AddReference('RevitAPIUI')
from Autodesk.Revit import DB

# pyRevit
from pyrevit import forms, script, revit

doc = revit.doc
output = script.get_output()

class FamilyLoadOptions(DB.IFamilyLoadOptions):
    def OnFamilyFound(self, familyInUse, overwriteParameterValues):
        overwriteParameterValues.Value = True
        return True

    def OnSharedFamilyFound(self, sharedFamily, familyInUse, source, overwriteParameterValues):
        source.Value = DB.FamilySource.Family
        overwriteParameterValues.Value = True
        return True

def get_id_val(elem_id):
    """Safely extracts an integer ID value, compatible across Revit 2023 and 2024+."""
    if elem_id is None:
        return -1
    try:
        return elem_id.Value
    except AttributeError:
        return elem_id.IntegerValue

def get_element_name(element):
    """Retrieves the name of a Revit element or type, bypassing IronPython's inheritance bugs."""
    if element is None:
        return ""
    try:
        return element.Name
    except AttributeError:
        try:
            return DB.Element.Name.__get__(element)
        except Exception:
            return ""

def parse_size_to_feet(size_str):
    """Parses a user input size string into decimal feet (Revit internal units).

    A plain number (e.g. 2.5, 3) or one with an 'mm' suffix is millimetres.
    Inches are still read when typed with a unit: 3/32", 0.125in, 1/8 inch."""
    s = size_str.strip().lower()

    # Handle millimeters
    if s.endswith("mm"):
        val_str = s[:-2].strip()
        try:
            return float(val_str) / 304.8
        except ValueError:
            raise ValueError("Could not parse millimeter value from '{}'".format(size_str))

    # Handle inches (only when a unit is given explicitly)
    if s.endswith('"') or s.endswith('in') or s.endswith('inch'):
        if s.endswith('"'):
            val_str = s[:-1].strip()
        elif s.endswith('inch'):
            val_str = s[:-4].strip()
        else:
            val_str = s[:-2].strip()
        # Fractional inches (e.g. 3/32")
        if "/" in val_str:
            parts = val_str.split("/")
            if len(parts) == 2:
                try:
                    num = float(parts[0].strip())
                    den = float(parts[1].strip())
                    return (num / den) / 12.0
                except ValueError:
                    pass
        try:
            return float(val_str) / 12.0
        except ValueError:
            raise ValueError("Could not parse inch value from '{}'".format(size_str))

    # No unit: millimetres
    try:
        return float(s) / 304.8
    except ValueError:
        raise ValueError("Could not parse size string '{}' (enter a size in mm, e.g. 2.5)".format(size_str))

def clean_param_name(size_str):
    """Generates a clean Yes/No parameter name from a size string."""
    cleaned = ""
    for char in size_str:
        if char.isalnum():
            cleaned += char
        elif char in (" ", "-", "_", "/"):
            cleaned += "_"
    while "__" in cleaned:
        cleaned = cleaned.replace("__", "_")
    suffix = cleaned.strip("_")
    if not suffix:
        return "Visible_Original"
    return "Visible_" + suffix

def strip_size_suffix(name):
    """Recursively removes standard size suffixes like ' - 1/8', ' - 3/32\"', ' - 3mm' from the end of the name."""
    if not name:
        return ""
    # Use unicode pattern for IronPython 2.7 and Python 3 compatibility, matching various quotes
    pattern = u'\\s*-\\s*\\d+(?:\\.\\d+)?(?:/\\d+)?(?:\\s*(?:"|\'\'|\'|\\u201d|\\u201c|\\u2019|\\u2018|in|inch|mm|\\\\"))?$'
    while True:
        cleaned = re.sub(pattern, u"", name, flags=re.IGNORECASE).strip()
        if cleaned == name:
            break
        name = cleaned
    return name

def extract_size_suffix(name):
    """Extracts the trailing size suffix (e.g., '1/8\"', '3mm') from a style or type name."""
    base = strip_size_suffix(name).strip()
    if base == name.strip():
        return ""
    suffix = name[len(base):].strip()
    # Remove leading hyphens or spaces from the suffix
    suffix = suffix.lstrip("-").strip()
    return suffix

def add_yes_no_family_parameter(fam_doc, param_name, is_instance=False):
    """Creates a Yes/No family parameter, compatible across all Revit versions."""
    fm = fam_doc.FamilyManager
    existing = fm.get_Parameter(param_name)
    if existing:
        return existing, False
    
    # Try Revit 2024+ style (using ForgeTypeId)
    try:
        from Autodesk.Revit.DB import GroupTypeId, SpecTypeId
        return fm.AddParameter(param_name, GroupTypeId.Graphics, SpecTypeId.Boolean.YesNo, is_instance), True
    except (ImportError, AttributeError):
        # Try Revit 2022/2023 style
        try:
            from Autodesk.Revit.DB import BuiltInParameterGroup, SpecTypeId
            return fm.AddParameter(param_name, BuiltInParameterGroup.PG_GRAPHICS, SpecTypeId.Boolean.YesNo, is_instance), True
        except (ImportError, AttributeError):
            # Fallback to pre-2022 style
            from Autodesk.Revit.DB import BuiltInParameterGroup, ParameterType
            return fm.AddParameter(param_name, BuiltInParameterGroup.PG_GRAPHICS, ParameterType.YesNo, is_instance), True

# ── Revit 2026 compatibility helpers ─────────────────────────────────────────

def collect_label_elements(fam_doc):
    """
    Collects label/text elements in a family document.
    Revit 2026+: tag labels are DB.FamilyLabel, not DB.TextElement.
    Falls back to DB.TextElement for older versions.
    """
    try:
        elems = list(
            DB.FilteredElementCollector(fam_doc)
            .OfClass(DB.FamilyLabel)
            .WhereElementIsNotElementType()
            .ToElements()
        )
        if elems:
            print("Debug: Collected {} element(s) via DB.FamilyLabel".format(len(elems)))
            return elems
    except AttributeError:
        pass

    elems = list(
        DB.FilteredElementCollector(fam_doc)
        .OfClass(DB.TextElement)
        .WhereElementIsNotElementType()
        .ToElements()
    )
    print("Debug: Collected {} element(s) via DB.TextElement (fallback)".format(len(elems)))
    return elems

def is_label_element(el):
    """
    True if el is a family label or text element.
    Checks DB.FamilyLabel first (Revit 2026+), then DB.TextElement.
    """
    try:
        if isinstance(el, DB.FamilyLabel):
            return True
    except AttributeError:
        pass
    return isinstance(el, DB.TextElement)

def get_vis_param(element):
    """
    Gets the element's Visible parameter.
    Tries IS_VISIBLE_PARAM first, then scans by definition name
    as a fallback for DB.FamilyLabel in Revit 2026+.
    """
    vis_param = element.get_Parameter(DB.BuiltInParameter.IS_VISIBLE_PARAM)
    if vis_param:
        return vis_param
    for p in element.Parameters:
        try:
            if p.Definition.Name.lower() == "visible" and not p.IsReadOnly:
                return p
        except Exception:
            continue
    return None

def find_existing_text_style(fam_doc, style_name):
    """
    Finds an existing text style by name.
    Tries TextNoteType first, then TextElementType for Revit 2026+ FamilyLabel types.
    """
    for ts in DB.FilteredElementCollector(fam_doc).OfClass(DB.TextNoteType):
        if get_element_name(ts) == style_name:
            return ts
    try:
        for ts in DB.FilteredElementCollector(fam_doc).OfClass(DB.TextElementType):
            if get_element_name(ts) == style_name:
                return ts
    except AttributeError:
        pass
    return None

# ─────────────────────────────────────────────────────────────────────────────

def get_selected_elements():
    """Gathers all selected tag and spot dimension elements from the active document selection."""
    selection = revit.get_selection()
    selected_tags = []
    selected_spots = []
    
    if selection:
        for el in selection:
            # Match standard tags (Independent, SpatialElement, etc.)
            if isinstance(el, (DB.IndependentTag, DB.SpatialElementTag)):
                selected_tags.append(el)
            # Match spot dimensions (elevations, coordinates, etc.)
            elif isinstance(el, DB.SpotDimension):
                selected_spots.append(el)
                
    return selected_tags, selected_spots

def process_family_document(fam_doc, original_symbol_name, sizes_info, notes_to_process=None):
    """
    Modifies a family document to support one or more new sizes.
    sizes_info is a list of tuples: (new_size_str, new_size_feet)
    """
    fm = fam_doc.FamilyManager
    
    # Safeguard original symbol name
    original_symbol_name = original_symbol_name.strip() if original_symbol_name else ""
    if not original_symbol_name:
        original_symbol_name = "Default"
        
    # Keep track of all visibility parameters by their size suffix
    # key: size_str (e.g. "1/8\"", "1/32\"", "Original"), value: set of family parameters
    size_to_params = {}
    new_sizes = {info[0] for info in sizes_info}
    
    # Find the starting FamilyType (the original type we are duplicating from)
    starting_type = None
    for ft in fm.Types:
        if get_element_name(ft) == original_symbol_name:
            starting_type = ft
            break
    if not starting_type:
        starting_type = fm.CurrentType
    print("Debug: Starting family type is '{}'".format(get_element_name(starting_type)))
        
    # Process and duplicate label elements
    if notes_to_process is None:
        notes_to_process = collect_label_elements(fam_doc)
                       
    print("Debug: Processing {} label/text element(s)".format(len(notes_to_process)))
    
    for note in notes_to_process:
        try:
            # Get the element's visibility parameter
            vis_param = get_vis_param(note)
            if not vis_param:
                print("Debug: Element {} has no visibility parameter, skipping.".format(note.Id))
                continue
                
            orig_text_style = fam_doc.GetElement(note.GetTypeId())
            if not orig_text_style:
                print("Debug: Could not retrieve text style for element {}, skipping.".format(note.Id))
                continue
                
            orig_style_name = get_element_name(orig_text_style)
            base_style_name = strip_size_suffix(orig_style_name).strip()
            orig_size_str = extract_size_suffix(orig_style_name)
            
            # Determine the parameter name for the original label
            orig_param_name = clean_param_name(orig_style_name)
            try:
                orig_fam_param, orig_existed = add_yes_no_family_parameter(fam_doc, orig_param_name, False)
                print("Debug: Original visibility parameter '{}' (Existed: {})".format(orig_param_name, orig_existed))
            except Exception as e:
                print("Error creating original visibility parameter '{}': {}".format(orig_param_name, e))
                continue
                
            # Record this parameter under its size
            if orig_size_str not in size_to_params:
                size_to_params[orig_size_str] = set()
            size_to_params[orig_size_str].add(orig_fam_param)
            
            # Check/establish association for the original label
            existing_assoc = fam_doc.FamilyManager.GetAssociatedFamilyParameter(vis_param)
            if not existing_assoc:
                try:
                    fam_doc.FamilyManager.AssociateElementParameterToFamilyParameter(vis_param, orig_fam_param)
                    existing_assoc = orig_fam_param
                    print("Debug: Associated element {} with original parameter '{}'".format(note.Id, orig_param_name))
                except Exception as e:
                    print("Error associating element {} with parameter '{}': {}".format(note.Id, orig_param_name, e))
                    
            # Check if it is visible in the starting family type
            is_visible_in_starting_type = True
            if starting_type and existing_assoc:
                try:
                    if starting_type.AsInteger(existing_assoc) == 0:
                        is_visible_in_starting_type = False
                except Exception as e:
                    print("Debug: Could not read integer value of parameter on starting type for element {}: {}".format(note.Id, e))
                    
            # Skip duplicating labels that are already invisible/inactive for the starting type
            if not is_visible_in_starting_type:
                print("Debug: Element {} is invisible in starting type, skipping duplication.".format(note.Id))
                continue
                
            # For each new size, duplicate the label element at the exact same location
            for size_str, size_feet in sizes_info:
                try:
                    if not base_style_name:
                        new_style_name = size_str
                    else:
                        new_style_name = "{} - {}".format(base_style_name, size_str)
                        
                    new_text_style = find_existing_text_style(fam_doc, new_style_name)
                            
                    if not new_text_style:
                        try:
                            new_text_style = orig_text_style.Duplicate(new_style_name)
                            size_param = new_text_style.get_Parameter(DB.BuiltInParameter.TEXT_SIZE)
                            if size_param:
                                size_param.Set(size_feet)
                            print("Debug: Created text style '{}'".format(new_style_name))
                        except Exception as e:
                            print("Error duplicating text style to '{}': {}".format(new_style_name, e))
                            continue
                            
                    # Create parameter for new size
                    new_param_name = clean_param_name(new_style_name)
                    try:
                        new_fam_param, new_existed = add_yes_no_family_parameter(fam_doc, new_param_name, False)
                        print("Debug: Created/retrieved parameter '{}' (Existed: {})".format(new_param_name, new_existed))
                    except Exception as e:
                        print("Error creating visibility parameter '{}': {}".format(new_param_name, e))
                        continue
                        
                    # Record this parameter under its size
                    if size_str not in size_to_params:
                        size_to_params[size_str] = set()
                    size_to_params[size_str].add(new_fam_param)
                    
                    # Duplicate the label element
                    copied_ids = DB.ElementTransformUtils.CopyElement(fam_doc, note.Id, DB.XYZ.Zero)
                    if not copied_ids or copied_ids.Count == 0:
                        print("Error: CopyElement returned empty for element {}.".format(note.Id))
                        continue
                        
                    copied_note = fam_doc.GetElement(copied_ids[0])
                    if not copied_note:
                        print("Error: Could not retrieve copied element from {}.".format(note.Id))
                        continue
                    
                    # Assign the new scaled text style to the duplicated label
                    copied_note.ChangeTypeId(new_text_style.Id)
                    
                    # Associate the duplicated label with the new size parameter
                    copied_vis_param = get_vis_param(copied_note)
                    if copied_vis_param:
                        fam_doc.FamilyManager.AssociateElementParameterToFamilyParameter(copied_vis_param, new_fam_param)
                        print("Debug: Duplicated label {} -> copy {} associated with '{}'".format(
                            note.Id, copied_note.Id, new_param_name))
                    else:
                        print("Debug: No visibility param on copied element {}.".format(copied_note.Id))
                except Exception as ex:
                    print("Error duplicating element {} for size '{}': {}".format(note.Id, size_str, ex))
                    
        except Exception as note_ex:
            print("General error processing element {}: {}".format(note.Id, note_ex))
            
    # Add new Family Types to the family
    base_symbol_name = strip_size_suffix(original_symbol_name).strip()
    created_types_info = []

    for size_str, size_feet in sizes_info:
        if base_symbol_name:
            new_fam_type_name = "{} - {}".format(base_symbol_name, size_str)
        else:
            new_fam_type_name = size_str

        new_fam_type = None
        for ft in fm.Types:
            if get_element_name(ft) == new_fam_type_name:
                new_fam_type = ft
                break
        if not new_fam_type:
            try:
                new_fam_type = fm.NewType(new_fam_type_name)
                print("Debug: Created family type '{}'".format(new_fam_type_name))
            except Exception as e:
                print("Error creating family type '{}': {}".format(new_fam_type_name, e))
                continue

        created_types_info.append({
            "size_str": size_str,
            "type_name": new_fam_type_name,
            "family_type": new_fam_type
        })
            
    # Set parameter visibility values for each Family Type
    for ft in fm.Types:
        try:
            fm.CurrentType = ft
            ft_name = get_element_name(ft)
            ft_size = extract_size_suffix(ft_name)
            
            print("Debug: Setting parameter values for type '{}' (size: '{}')".format(ft_name, ft_size))
            
            # Apply rule for this type
            if ft_size in new_sizes:
                # This is one of the newly created sizes
                for size_key, params in size_to_params.items():
                    val = 1 if size_key == ft_size else 0
                    for p in params:
                        fm.Set(p, val)
            else:
                # This is the original type/size, or a generic type
                for size_key, params in size_to_params.items():
                    val = 1 if size_key not in new_sizes else 0
                    for p in params:
                        fm.Set(p, val)
                        
            print("Debug: Set visibility parameters for family type '{}'".format(ft_name))
        except Exception as e:
            print("Error setting visibility parameter values for type '{}': {}".format(get_element_name(ft), e))
            
    return created_types_info

def run_family_editor_workflow(sizes_info):
    fm = doc.FamilyManager
    
    # Check selection of TextNotes/TextElements/FamilyLabels
    selection = revit.get_selection()
    if selection:
        sel_types = [el.GetType().FullName for el in selection]
        print("Debug: Selected element class names: {}".format(sel_types))
        
    # Inspect all elements in document to find what classes represent labels/text notes
    all_elems = DB.FilteredElementCollector(doc).WhereElementIsNotElementType().ToElements()
    class_counts = {}
    for el in all_elems:
        cls_name = el.GetType().FullName
        class_counts[cls_name] = class_counts.get(cls_name, 0) + 1
    print("Debug: All elements in family by class: {}".format(class_counts))
    
    selected_notes = []
    if selection:
        selected_notes = [el for el in selection if is_label_element(el)]
        
    # Start transaction on Family Document
    fam_tx = DB.Transaction(doc, "Create Type and Visibility")
    fam_tx.Start()
    try:
        # Determine current/starting type
        current_type = fm.CurrentType
        original_symbol_name = ""
        if current_type:
            original_symbol_name = current_type.Name
            
        original_symbol_name = original_symbol_name.strip() if original_symbol_name else ""
        if not original_symbol_name:
            # If no active type name, default it
            default_name = doc.Title
            if default_name.lower().endswith(".rfa"):
                default_name = default_name[:-4]
            try:
                current_type = fm.NewType(default_name)
                original_symbol_name = default_name
            except Exception:
                try:
                    current_type = fm.NewType("Default")
                    original_symbol_name = "Default"
                except Exception:
                    pass
        
        # Run modification logic
        notes_to_process = selected_notes if selected_notes else None
        if notes_to_process:
            output.print_md("Processing **{}** selected label/text elements.".format(len(notes_to_process)))
        else:
            output.print_md("No labels selected. Processing all label/text elements in the family.")
            
        new_params_info = process_family_document(
            fam_doc=doc,
            original_symbol_name=original_symbol_name,
            sizes_info=sizes_info,
            notes_to_process=notes_to_process
        )
        
        # Set active family type to the first new type created so user sees a change
        if new_params_info and new_params_info[0]["family_type"]:
            fm.CurrentType = new_params_info[0]["family_type"]
            
        fam_tx.Commit()
        
        output.print_md("## Tag Size Creator Complete (Family Editor)")
        created_types_str = ", ".join("**{}**".format(info["type_name"]) for info in new_params_info)
        output.print_md("Successfully created type(s): {}.".format(created_types_str))
        
    except Exception as e:
        import traceback
        traceback.print_exc()
        fam_tx.RollBack()
        forms.alert("Error modifying family: {}".format(e), exitscript=True)

def main():
    # 1. Prompt for new size(s)
    sizes_input = forms.ask_for_string(
        default="2.5mm",
        prompt="Enter the new text size(s) in mm, separated by commas (e.g. 2, 2.5, 3.5):",
        title="Create Tag/Spot Size(s)"
    )
    if not sizes_input:
        script.exit()
        
    # Split input and parse into list of tuples: (size_str, size_feet)
    size_strs = [s.strip() for s in sizes_input.replace(";", ",").split(",") if s.strip()]
    if not size_strs:
        script.exit()
        
    sizes_info = []
    for s_str in size_strs:
        try:
            s_feet = parse_size_to_feet(s_str)
            # A plain number is mm: name the new types/styles "2.5mm", not "2.5".
            try:
                float(s_str)
                s_str = s_str + "mm"
            except ValueError:
                pass
            sizes_info.append((s_str, s_feet))
        except ValueError as e:
            forms.alert(str(e), exitscript=True)
            
    # 2. Check document environment
    if doc.IsFamilyDocument:
        run_family_editor_workflow(sizes_info)
        return

    # Project workflow
    # 1. Get selected elements
    selected_tags, selected_spots = get_selected_elements()
    if selected_tags:
        forms.alert("Tag families cannot be edited from the project environment. Please open the Tag Family (.rfa) directly to resize its labels.", title="Create Tag Size")
        script.exit()
        
    if not selected_spots:
        forms.alert("Please select one or more spot elevations or spot coordinates first.", exitscript=True)
        
    # Process spot dimensions (elevations and coordinates)
    updated_spots_count = 0
    if selected_spots:
        spots_by_type = {}
        for spot in selected_spots:
            type_id = spot.GetTypeId()
            type_id_val = get_id_val(type_id)
            if type_id_val not in spots_by_type:
                spots_by_type[type_id_val] = {
                    "type": doc.GetElement(type_id),
                    "spots": []
                }
            spots_by_type[type_id_val]["spots"].append(spot)
            
        with revit.Transaction("Create and Apply Spot Dimension Size"):
            all_types = DB.FilteredElementCollector(doc).OfClass(DB.DimensionType).ToElements()
            
            for type_id_val, data in spots_by_type.items():
                orig_type = data["type"]
                spots = data["spots"]
                if not orig_type:
                    continue
                    
                orig_name = get_element_name(orig_type)
                base_name = strip_size_suffix(orig_name)
                
                # Create duplicate types for all specified sizes
                first_new_type = None
                for size_str, size_feet in sizes_info:
                    new_type_name = "{} - {}".format(base_name, size_str)
                    
                    # Check if the type already exists
                    new_type = None
                    for dt in all_types:
                        try:
                            style_type_match = (dt.StyleType == orig_type.StyleType)
                        except Exception:
                            style_type_match = False
                            
                        if get_element_name(dt) == new_type_name and style_type_match:
                            new_type = dt
                            break
                            
                    if not new_type:
                        try:
                            new_type = orig_type.Duplicate(new_type_name)
                            size_param = new_type.get_Parameter(DB.BuiltInParameter.TEXT_SIZE)
                            if size_param and not size_param.IsReadOnly:
                                size_param.Set(size_feet)
                        except Exception as e:
                            print("Error duplicating spot dimension type '{}' for size '{}': {}".format(orig_name, size_str, e))
                            continue
                            
                    if not first_new_type:
                        first_new_type = new_type
                        
                if first_new_type:
                    for spot in spots:
                        try:
                            spot.ChangeTypeId(first_new_type.Id)
                            updated_spots_count += 1
                        except Exception as e:
                            print("Error changing spot dimension type for element {}: {}".format(spot.Id, e))
                            
    # 5. Output feedback to user
    if updated_spots_count > 0:
        output.print_md("## Spot Size Creator Complete")
        output.print_md("Successfully created types and updated **{}** spot dimensions to size **{}**."
                        .format(updated_spots_count, sizes_info[0][0]))
                        
        for spot in selected_spots:
            print("Updated spot: {} -> {}".format(output.linkify(spot.Id), sizes_info[0][0]))
    else:
        output.print_md("## Spot Size Creator Failed")
        print("No elements were updated. Check output logs for details.")

if __name__ == '__main__':
    main()
