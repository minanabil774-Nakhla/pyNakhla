# -*- coding: utf-8 -*-
__title__ = "Map Spaces"
__doc__ = """1. Select Linked Model with Spaces
2. Select Category Filter
3. Define Target Parameter
Each element gets the space at its own height. An element above a space (e.g. in the
ceiling void) gets the space directly below it, up to 3 m and never through another floor.
Outputs a list of updated elements, and of elements where no space was found."""

from pyrevit import revit, DB, forms, script

doc = revit.doc
output = script.get_output()

# An element this far above the top of a space (ceiling void) still belongs to it
MAX_ABOVE_SPACE = 3000.0 / 304.8  # 3 m in internal feet
TOLERANCE = 50.0 / 304.8          # 50 mm in internal feet

def get_id_value(element_id):
    """Integer of an ElementId: .Value (64-bit, Revit 2024+) or .IntegerValue (removed in Revit 2026)."""
    if hasattr(element_id, "Value"):
        return element_id.Value
    return element_id.IntegerValue

def filter_by_categories(elements, category_ids):
    """Returns the elements that belong to one of the given categories."""
    wanted = set(get_id_value(cid) for cid in category_ids)
    return [el for el in elements
            if el.Category and get_id_value(el.Category.Id) in wanted]

def get_element_point(element):
    """Safely extracts a single XYZ point from an element, handling both point and curve-based elements."""
    loc = element.Location
    if isinstance(loc, DB.LocationPoint):
        return loc.Point
    elif isinstance(loc, DB.LocationCurve):
        # For linear elements like conduit or cable tray, use the midpoint
        curve = loc.Curve
        return curve.Evaluate(0.5, True)
    elif element.Location is None and hasattr(element, "get_BoundingBox"):
        # Fallback for elements without a defined location property
        bbox = element.get_BoundingBox(None)
        if bbox:
            return (bbox.Min + bbox.Max) / 2.0
    return None

def get_all_spaces(document):
    """Collects all Space elements from the given document."""
    return DB.FilteredElementCollector(document)\
             .OfCategory(DB.BuiltInCategory.OST_MEPSpaces)\
             .WhereElementIsNotElementType()\
             .ToElements()

def get_space_heights(spaces, phase):
    """[(base, top, space)] of the placed spaces of one phase, in link coordinates."""
    result = []
    for space in spaces:
        if not space.Location or space.Area <= 0:
            continue
        param = space.get_Parameter(DB.BuiltInParameter.ROOM_PHASE)
        if param and get_id_value(param.AsElementId()) != get_id_value(phase.Id):
            continue
        bbox = space.get_BoundingBox(None)
        if bbox:
            result.append((bbox.Min.Z, bbox.Max.Z, space))
    return result

def find_space_below(point, space_heights):
    """Finds the space directly under a point, never looking through another floor."""
    floors = [base for base, _, _ in space_heights if base <= point.Z]
    if not floors:
        return None
    floor = max(floors)
    below = [item for item in space_heights
             if item[0] <= point.Z
             and floor <= item[1] <= point.Z + TOLERANCE
             and point.Z - item[1] <= MAX_ABOVE_SPACE]
    for base, top, space in sorted(below, key=lambda item: -item[1]):
        z = base + min(1.0, (top - base) / 2.0)
        for dx, dy in ((0, 0), (TOLERANCE, 0), (-TOLERANCE, 0), (0, TOLERANCE), (0, -TOLERANCE)):
            try:
                if space.IsPointInSpace(DB.XYZ(point.X + dx, point.Y + dy, z)):
                    return space
            except Exception:
                continue
    return None

def find_space(link_doc, point, phase, space_heights):
    """Finds the space of a point at its real height. Returns (space, is_above_space)."""
    spaces = [item[2] for item in space_heights]
    # Second try 50 mm higher: elements sitting on or just under the floor line
    for z in (point.Z, point.Z + TOLERANCE):
        space = find_space_at_point(link_doc, DB.XYZ(point.X, point.Y, z), phase, spaces)
        if space:
            return space, False
    space = find_space_below(point, space_heights)
    return space, space is not None

def find_space_at_point(link_doc, point, phase, all_spaces):
    """Finds the Space containing a point, with fallback for Revit 2023.
    Expands search by 50 mm in each XY direction if original point misses."""
    offset = TOLERANCE
    
    # Build list of points to try: original first, then ±X/±Y offsets
    test_points = [
        point,
        DB.XYZ(point.X + offset, point.Y, point.Z),
        DB.XYZ(point.X - offset, point.Y, point.Z),
        DB.XYZ(point.X, point.Y + offset, point.Z),
        DB.XYZ(point.X, point.Y - offset, point.Z),
    ]
    
    for pt in test_points:
        # Primary method
        try:
            space = link_doc.GetSpaceAtPoint(pt, phase)
            if space:
                return space
        except Exception:
            pass

        # Fallback — iterate spaces
        for space in all_spaces:
            try:
                if space.IsPointInSpace(pt):
                    return space
            except Exception:
                continue

    return None

def main():
    # ==========================================
    # INPUT 1: Select linked file containing spaces
    # ==========================================
    link_instances = DB.FilteredElementCollector(doc).OfClass(DB.RevitLinkInstance).ToElements()
    if not link_instances:
        forms.alert("No linked models found in the project.", exitscript=True)
        
    link_dict = {link.Name: link for link in link_instances}
    selected_link_name = forms.SelectFromList.show(
        sorted(link_dict.keys()),
        title="1. Select Link Containing Spaces",
        button_name="Select Link"
    )
    if not selected_link_name:
        script.exit()
        
    selected_link = link_dict[selected_link_name]
    link_doc = selected_link.GetLinkDocument()
    
    if not link_doc:
        forms.alert("The selected link is unloaded. Please reload it first.", exitscript=True)

    # Select Phase from the linked document (required for Revit 2023)
    link_phases = DB.FilteredElementCollector(link_doc).OfClass(DB.Phase).ToElements()
    if not link_phases:
        forms.alert("No phases found in the linked model.", exitscript=True)

    phase_dict = {p.Name: p for p in link_phases}
    if len(phase_dict) == 1:
        selected_phase = list(phase_dict.values())[0]
    else:
        selected_phase_name = forms.SelectFromList.show(
            sorted(phase_dict.keys()),
            title="Select Phase for Space Lookup",
            button_name="Select Phase"
        )
        if not selected_phase_name:
            script.exit()
        selected_phase = phase_dict[selected_phase_name]

    # ==========================================
    # INPUT 2: Select model elements with category filter
    # ==========================================
    # Gather all valid model categories in the current document
    categories = doc.Settings.Categories
    model_categories = {
        c.Name: c.Id for c in categories 
        if c.CategoryType == DB.CategoryType.Model and c.AllowsBoundParameters
    }
    
    selected_cat_names = forms.SelectFromList.show(
        sorted(model_categories.keys()),
        title="2. Select Element Categories",
        button_name="Select Categories",
        multiselect=True
    )
    if not selected_cat_names:
        script.exit()
        
    selected_cat_ids = [model_categories[name] for name in selected_cat_names]
    
    # If user has elements selected, filter the selection. Otherwise, get all in project.
    selection = revit.get_selection()
    if selection and len(selection) > 0:
        elements = filter_by_categories(selection, selected_cat_ids)
        if not elements:
            forms.alert("None of the pre-selected elements match the chosen categories.", exitscript=True)
    else:
        # Collect elements from all chosen categories
        elements = []
        for cat_id in selected_cat_ids:
            elems = DB.FilteredElementCollector(doc)\
                      .OfCategoryId(cat_id)\
                      .WhereElementIsNotElementType()\
                      .ToElements()
            elements.extend(elems)
                     
    if not elements:
        forms.alert("No elements found in the chosen categories.", exitscript=True)

    # Pre-collect all spaces from the linked doc for the fallback lookup
    space_heights = get_space_heights(get_all_spaces(link_doc), selected_phase)
    if not space_heights:
        forms.alert("The selected link has no placed spaces in phase '{}'."
                    .format(selected_phase.Name), exitscript=True)

    # ==========================================
    # INPUT 3: Parameter name that will contain the space data
    # ==========================================
    target_param_name = forms.ask_for_string(
        default="eVolve_Description",
        prompt="Enter the parameter name to update:",
        title="3. Target Parameter"
    )
    if not target_param_name:
        script.exit()

    # ==========================================
    # PROCESSING & OUTPUT: Update parameters and list elements
    # ==========================================
    link_transform = selected_link.GetTotalTransform()
    inverse_transform = link_transform.Inverse
    
    updated_elements = []
    above_count = 0
    not_found = []
    
    with revit.Transaction("Map Spaces to {}".format(target_param_name)):
        for element in elements:
            # Safely grab the point regardless of element type (point, line, or bounding box)
            host_pt = get_element_point(element)
            
            if host_pt:
                pt_in_link = inverse_transform.OfPoint(host_pt)
                
                # Check for space
                space, is_above = find_space(link_doc, pt_in_link, selected_phase, space_heights)
                
                if space:
                    s_name = space.get_Parameter(DB.BuiltInParameter.ROOM_NAME)
                    s_num = space.get_Parameter(DB.BuiltInParameter.ROOM_NUMBER)
                    space_name = s_name.AsString() if s_name else ""
                    space_number = s_num.AsString() if s_num else ""
                    location_string = "{}-{}".format(space_name, space_number)
                    param = element.LookupParameter(target_param_name)
                    
                    if param and not param.IsReadOnly:
                        param.Set(location_string)
                        updated_elements.append((element, location_string))
                        above_count += int(is_above)
                else:
                    not_found.append(element)

    # Print the output list with clickable Element IDs
    output.print_md("## Space Mapping Complete")
    output.print_md("Mapped **{}** elements from **{}** using parameter **{}**."
                    .format(len(updated_elements), ", ".join(selected_cat_names), target_param_name))
    
    if above_count:
        output.print_md("**{}** of them are above a space and took the space directly below."
                        .format(above_count))

    if updated_elements:
        output.print_md("### Updated Elements List:")
        for elem, val in updated_elements:
            # output.link() creates a clickable green link in the pyRevit output window
            # that instantly selects and zooms to the element in the Revit model.
            print("{} - New Value: {}".format(output.linkify(elem.Id), val))

    if not_found:
        output.print_md("### No Space Found (value not changed): {}".format(len(not_found)))
        for elem in not_found:
            print(output.linkify(elem.Id))

if __name__ == '__main__':
    main()