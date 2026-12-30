# -*- coding: utf-8 -*-
__title__   = "Copy With Dependents"
__doc__     = """Version = 1.2
Date    = 29.12.2026
______________________
Description:

Duplicates one or more primary views along with all
their dependent views. Copies scope boxes, crop regions
(including rotated crops and custom shapes) and
annotation crop settings to the new dependents.
Find & Replace can rename the copies on the way.

______________________
How-To:

1. Select one or more Primary Views in the Project
   Browser (or select nothing and pick them from a list).
   Selecting a dependent view uses its primary view.
2. Click the button and enter the number of copies.
3. Optional: enter Find / Replace text for the view
   names and check the preview. Leave Find empty to
   name the copies "<original> - Copy N". A name that is
   already taken also gets " - Copy N".
4. Each copy will include all dependent views with
   their crop regions / scope boxes preserved.

______________________
Last Updates:
- [29.12.2026] v1.2 Find & Replace in view names with
  live preview
- [04.12.2026] v1.1 Multi parent selection, unique copy
  names, rotated crop support, annotation crop copy,
  correct custom-shape detection
- [22.04.2026] v1.0 Initial Release
______________________
Author: Mina Nabil"""

# ╦╔╦╗╔═╗╔═╗╦═╗╔╦╗╔═╗
# ║║║║╠═╝║ ║╠╦╝ ║ ╚═╗
# ╩╩ ╩╩  ╚═╝╩╚═ ╩ ╚═╝
#==================================================
from Autodesk.Revit.DB import *

#.NET Imports
import clr
clr.AddReference('System')
clr.AddReference("PresentationCore")
import System
from System.Windows import Media

import math
import re
import traceback
from pyrevit import forms


# ╦  ╦╔═╗╦═╗╦╔═╗╔╗ ╦  ╔═╗╔═╗
# ╚╗╔╝╠═╣╠╦╝║╠═╣╠╩╗║  ║╣ ╚═╗
#  ╚╝ ╩ ╩╩╚═╩╩ ╩╚═╝╩═╝╚═╝╚═╝
#==================================================
app    = __revit__.Application
uidoc  = __revit__.ActiveUIDocument
doc    = uidoc.Document if uidoc else None #type:Document

TOOL_TITLE = "Copy With Dependents"

ANGLE_TOL = math.radians(0.001)   # rotation smaller than this is ignored
POINT_TOL = 1e-4                  # feet, for comparing crop loops

INVALID_NAME_CHARS = u"\\:{}[]|;<>?`~"   # not allowed by Revit in view names
PREVIEW_COPIES     = 5                   # copies per view shown in the preview

DIALOG_XAML = u"""
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="Copy With Dependents" Width="700" Height="600"
        MinWidth="520" MinHeight="480" ShowInTaskbar="False"
        WindowStartupLocation="CenterScreen" Background="#1E293B">
  <Window.Resources>
    <Style TargetType="TextBlock">
      <Setter Property="Foreground" Value="#CBD5E1"/>
      <Setter Property="FontSize" Value="12"/>
    </Style>
    <Style TargetType="TextBox">
      <Setter Property="Background" Value="#0F172A"/>
      <Setter Property="Foreground" Value="#F1F5F9"/>
      <Setter Property="CaretBrush" Value="#F1F5F9"/>
      <Setter Property="BorderBrush" Value="#475569"/>
      <Setter Property="FontSize" Value="13"/>
      <Setter Property="Padding" Value="6,5"/>
      <Setter Property="Margin" Value="0,4,0,12"/>
    </Style>
    <Style TargetType="Button">
      <Setter Property="Foreground" Value="#F1F5F9"/>
      <Setter Property="Background" Value="#475569"/>
      <Setter Property="FontSize" Value="13"/>
      <Setter Property="FontWeight" Value="SemiBold"/>
      <Setter Property="MinWidth" Value="110"/>
      <Setter Property="Height" Value="34"/>
      <Setter Property="Margin" Value="10,0,0,0"/>
      <Setter Property="Template">
        <Setter.Value>
          <ControlTemplate TargetType="Button">
            <Border x:Name="bd" Background="{TemplateBinding Background}" CornerRadius="4">
              <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/>
            </Border>
            <ControlTemplate.Triggers>
              <Trigger Property="IsMouseOver" Value="True">
                <Setter TargetName="bd" Property="Opacity" Value="0.85"/>
              </Trigger>
              <Trigger Property="IsKeyboardFocused" Value="True">
                <Setter TargetName="bd" Property="BorderBrush" Value="#F1F5F9"/>
                <Setter TargetName="bd" Property="BorderThickness" Value="1"/>
              </Trigger>
              <Trigger Property="IsEnabled" Value="False">
                <Setter TargetName="bd" Property="Opacity" Value="0.4"/>
              </Trigger>
            </ControlTemplate.Triggers>
          </ControlTemplate>
        </Setter.Value>
      </Setter>
    </Style>
  </Window.Resources>
  <Grid Margin="20">
    <Grid.RowDefinitions>
      <RowDefinition Height="Auto"/>
      <RowDefinition Height="Auto"/>
      <RowDefinition Height="Auto"/>
      <RowDefinition Height="Auto"/>
      <RowDefinition Height="*"/>
      <RowDefinition Height="Auto"/>
      <RowDefinition Height="Auto"/>
    </Grid.RowDefinitions>
    <TextBlock x:Name="header_tb" FontSize="16" FontWeight="SemiBold"
               Foreground="#32C5FF" Margin="0,0,0,14"/>
    <StackPanel Grid.Row="1">
      <TextBlock Text="Copies of each view"/>
      <TextBox x:Name="copies_tb" Text="1" Width="90" HorizontalAlignment="Left"/>
    </StackPanel>
    <Grid Grid.Row="2">
      <Grid.ColumnDefinitions>
        <ColumnDefinition/>
        <ColumnDefinition Width="14"/>
        <ColumnDefinition/>
      </Grid.ColumnDefinitions>
      <StackPanel>
        <TextBlock Text="Find in view name (optional)"/>
        <TextBox x:Name="find_tb"/>
      </StackPanel>
      <StackPanel Grid.Column="2">
        <TextBlock Text="Replace with"/>
        <TextBox x:Name="replace_tb"/>
      </StackPanel>
    </Grid>
    <CheckBox x:Name="case_cb" Grid.Row="3" Content="Match case" Foreground="#CBD5E1"
              Margin="0,0,0,12" HorizontalAlignment="Left"/>
    <TextBox x:Name="preview_tb" Grid.Row="4" IsReadOnly="True" FontSize="12"
             FontFamily="Consolas" VerticalScrollBarVisibility="Auto"
             HorizontalScrollBarVisibility="Auto" Margin="0,0,0,10"/>
    <TextBlock x:Name="status_tb" Grid.Row="5" TextWrapping="Wrap" MinHeight="32"/>
    <StackPanel Grid.Row="6" Orientation="Horizontal" HorizontalAlignment="Right" Margin="0,10,0,0">
      <Button x:Name="cancel_b" Content="Cancel" IsCancel="True"/>
      <Button x:Name="create_b" Content="Create" IsDefault="True"
              Background="#32C5FF" Foreground="#0F172A"/>
    </StackPanel>
  </Grid>
</Window>
"""


# ╔═╗╦ ╦╔╗╔╔═╗╔╦╗╦╔═╗╔╗╔╔═╗
# ╠╣ ║ ║║║║║   ║ ║║ ║║║║╚═╗
# ╚  ╚═╝╝╚╝╚═╝ ╩ ╩╚═╝╝╚╝╚═╝
#==================================================
def eid_int(eid):
    """ElementId -> int (works before and after Revit 2024)."""
    try:
        return eid.Value
    except AttributeError:
        return eid.IntegerValue


def make_eid(value):
    """int -> ElementId (works before and after Revit 2024)."""
    try:
        return ElementId(System.Int64(value))
    except Exception:
        return ElementId(int(value))


def normalize_angle(a):
    """Bring an angle into (-pi, pi]."""
    while a > math.pi:
        a -= 2 * math.pi
    while a <= -math.pi:
        a += 2 * math.pi
    return a


# ---------- Parent view selection ----------
def is_primary_candidate(v):
    """A non-template primary view that can be duplicated with detailing."""
    try:
        return (isinstance(v, View)
                and not isinstance(v, (ViewSheet, ViewSchedule))
                and not v.IsTemplate
                and v.GetPrimaryViewId() == ElementId.InvalidElementId
                and v.CanViewBeDuplicated(ViewDuplicateOption.WithDetailing))
    except Exception:
        return False


def get_parent_views():
    """Views selected in the Project Browser, otherwise ask the user to pick."""
    parents = []
    seen    = set()

    def add(v):
        if v and is_primary_candidate(v) and eid_int(v.Id) not in seen:
            seen.add(eid_int(v.Id))
            parents.append(v)

    for el_id in uidoc.Selection.GetElementIds():
        el = doc.GetElement(el_id)
        if isinstance(el, View):
            primary_id = el.GetPrimaryViewId()
            if primary_id != ElementId.InvalidElementId:
                el = doc.GetElement(primary_id)   # dependent selected -> use its parent
            add(el)

    if parents:
        print("Using {} view(s) selected in the Project Browser.".format(len(parents)))
        return parents

    picked = forms.select_views(
        title="Select Parent Views to Copy",
        button_name="Select",
        multiple=True,
        filterfunc=is_primary_candidate
    )
    for v in (picked or []):
        add(v)
    return parents


# ---------- View names ----------
def collect_view_names():
    """Lower-case names in use. Sheets are skipped: their names cannot clash with views."""
    return set(v.Name.lower() for v in FilteredElementCollector(doc).OfClass(View)
               if not isinstance(v, ViewSheet))


def replace_in_name(name, find, repl, match_case):
    """Literal find & replace. An empty find text returns the name unchanged."""
    if not find:
        return name
    flags = 0 if match_case else re.IGNORECASE
    new_name = re.sub(re.escape(find), lambda m: repl, name, flags=flags)
    return new_name.strip() if new_name != name else name


def name_problem(name):
    """Reason why Revit would refuse this view name, or None."""
    if not name.strip():
        return u"The replacement leaves a view name empty."
    bad = [c for c in name if c in INVALID_NAME_CHARS or ord(c) < 32]
    if bad:
        return u"View names cannot contain: {}".format(u" ".join(sorted(set(bad))))
    return None


def plan_names(sources, copies, find, repl, match_case, taken):
    """Work out every new view name before the model is touched.

    sources : list of name lists, [parent, dependent, dependent, ...]
    taken   : lower-case names already used in the project
    Returns one list per source, holding one name list per copy. A name that is
    free is used as it is; a name that is taken gets " - Copy N", with the same
    N for every view of that copy.
    """
    used = set(taken)
    plan = []
    for source in sources:
        bases = [replace_in_name(n, find, repl, match_case) for n in source]
        source_plan = []
        next_n = 1
        for _ in range(copies):
            names = [None] * len(bases)
            clashes = []
            for i, base in enumerate(bases):
                if base.lower() in used:
                    clashes.append(i)
                else:
                    names[i] = base
                    used.add(base.lower())

            # Names that became identical after the replace need a number of their own
            while clashes:
                n = next_n
                while any(u"{} - copy {}".format(bases[i].lower(), n) in used for i in clashes):
                    n += 1
                remaining = []
                for i in clashes:
                    name = u"{} - Copy {}".format(bases[i], n)
                    if name.lower() in used:
                        remaining.append(i)
                    else:
                        names[i] = name
                        used.add(name.lower())
                clashes = remaining
                next_n = n + 1
            source_plan.append(names)
        plan.append(source_plan)
    return plan


# ---------- Dialog ----------
class CopyDialog(forms.WPFWindow):
    """Copies, Find, Replace and Match case, with a live preview of the new names."""

    def __init__(self, sources, taken):
        forms.WPFWindow.__init__(self, DIALOG_XAML, literal_string=True)
        self.sources = sources
        self.taken   = taken
        self.plan    = None      # set only when the user clicks Create

        dep_count = sum(len(s) - 1 for s in sources)
        self.header_tb.Text = u"{} primary view(s), {} dependent view(s)".format(
            len(sources), dep_count)

        self.copies_tb.TextChanged  += self.on_input_changed
        self.find_tb.TextChanged    += self.on_input_changed
        self.replace_tb.TextChanged += self.on_input_changed
        self.case_cb.Click          += self.on_input_changed
        self.create_b.Click         += self.on_create
        self.refresh_preview()
        self.find_tb.Focus()

    def read_copies(self):
        """Number of copies, or None if the text is not a whole number >= 1."""
        try:
            copies = int(self.copies_tb.Text.strip())
        except ValueError:
            return None
        return copies if copies >= 1 else None

    def build_plan(self, copies):
        return plan_names(self.sources, copies, self.find_tb.Text, self.replace_tb.Text,
                          self.case_cb.IsChecked == True, self.taken)

    def find_problem(self):
        """First reason that blocks Create, or None."""
        if self.read_copies() is None:
            return u"Copies must be a whole number of 1 or more."
        find = self.find_tb.Text
        for source in self.sources:
            for name in source:
                new_name = replace_in_name(name, find, self.replace_tb.Text,
                                           self.case_cb.IsChecked == True)
                problem = name_problem(new_name) if new_name != name else None
                if problem:
                    return problem
        return None

    def set_status(self, text, color):
        self.status_tb.Text = text
        self.status_tb.Foreground = Media.SolidColorBrush(
            Media.ColorConverter.ConvertFromString(color))

    def refresh_preview(self):
        problem = self.find_problem()
        self.create_b.IsEnabled = problem is None
        if problem:
            self.preview_tb.Text = u""
            self.set_status(problem, "#FCA5A5")
            return

        copies = self.read_copies()
        shown  = min(copies, PREVIEW_COPIES)
        find, repl = self.find_tb.Text, self.replace_tb.Text
        match_case = self.case_cb.IsChecked == True
        lines = []
        suffixed = 0
        for source, source_plan in zip(self.sources, self.build_plan(shown)):
            for names in source_plan:
                for i, (old, new) in enumerate(zip(source, names)):
                    lines.append(u"{}{}  \u2192  {}".format(u"    " if i else u"", old, new))
                    if new != replace_in_name(old, find, repl, match_case):
                        suffixed += 1
                lines.append(u"")
        if copies > shown:
            lines.append(u"Showing the first {} of {} copies of each view.".format(shown, copies))
        self.preview_tb.Text = u"\r\n".join(lines).rstrip()

        if find and not any(re.search(re.escape(find), n, 0 if match_case else re.IGNORECASE)
                            for source in self.sources for n in source):
            self.set_status(u"The Find text is not in any of these view names. "
                            u"The copies will be named \" - Copy N\".", "#FCD34D")
        elif find and suffixed:
            self.set_status(u"{} name(s) in the preview are already taken and get "
                            u"\" - Copy N\".".format(suffixed), "#FCD34D")
        else:
            self.set_status(u"", "#CBD5E1")

    def on_input_changed(self, sender, args):
        try:
            self.refresh_preview()
        except Exception as e:
            self.create_b.IsEnabled = False
            self.set_status(u"Could not build the preview: {}".format(e), "#FCA5A5")
            traceback.print_exc()

    def on_create(self, sender, args):
        try:
            if self.find_problem():
                self.refresh_preview()
                return
            self.plan = self.build_plan(self.read_copies())
            self.Close()
        except Exception as e:
            self.plan = None
            self.set_status(u"Could not build the names: {}".format(e), "#FCA5A5")
            traceback.print_exc()

# ---------- Crop helpers ----------
def get_crop_loop(view):
    loops = view.GetCropRegionShapeManager().GetCropShape()
    if loops and loops.Count > 0:
        return loops[0]
    return None


def loop_points(loop):
    return [c.GetEndPoint(0) for c in loop]


def loop_center(loop):
    pts = loop_points(loop)
    return XYZ(sum(p.X for p in pts) / len(pts),
               sum(p.Y for p in pts) / len(pts),
               sum(p.Z for p in pts) / len(pts))


def loops_match(loop_a, loop_b, normal):
    """True if both loops have the same corners (ignoring depth along the view direction)."""
    if loop_a is None or loop_b is None:
        return False
    pa, pb = loop_points(loop_a), loop_points(loop_b)
    if len(pa) != len(pb):
        return False

    def flat(p):
        return p - normal.Multiply(p.DotProduct(normal))

    fb = [flat(p) for p in pb]
    for p in pa:
        fp = flat(p)
        if not any(fp.DistanceTo(q) < POINT_TOL for q in fb):
            return False
    return True


def first_edge_angle(loop, view):
    """Angle of the loop's first edge from the view's right direction, modulo 90 degrees."""
    curve = next(iter(loop))
    direction = (curve.GetEndPoint(1) - curve.GetEndPoint(0)).Normalize()
    a = view.RightDirection.AngleOnPlaneTo(direction, view.ViewDirection)
    return a % (math.pi / 2)


def get_rotation_delta(orig, new):
    """Angle to rotate the new crop around the view direction so it matches the original."""
    normal = new.ViewDirection
    a = new.CropBox.Transform.BasisX.AngleOnPlaneTo(orig.CropBox.Transform.BasisX, normal)
    a = normalize_angle(a)
    if abs(a) > ANGLE_TOL:
        return a

    # Fallback: compare the crop rectangle edges (rectangle symmetry -> modulo 90 deg)
    if orig.GetCropRegionShapeManager().ShapeSet:
        return 0.0
    ol, nl = get_crop_loop(orig), get_crop_loop(new)
    if ol is None or nl is None:
        return 0.0
    d = first_edge_angle(ol, orig) - first_edge_angle(nl, new)
    quarter = math.pi / 2
    d = (d + quarter / 2) % quarter - quarter / 2      # into [-45, 45)
    return d if abs(d) > ANGLE_TOL else 0.0


def collect_viewer_ids(view):
    return set(eid_int(i) for i in FilteredElementCollector(doc, view.Id)
               .OfCategory(BuiltInCategory.OST_Viewers).ToElementIds())


def is_crop_element_of(el, view):
    """Plan crop elements carry the view's name and are not owned by any view."""
    return (el is not None
            and not isinstance(el, View)
            and el.OwnerViewId == ElementId.InvalidElementId
            and el.Name == view.Name)


def find_crop_element_id(view):
    """Find the crop region element of a view. Rotating it rotates the view."""
    vid = eid_int(view.Id)

    # 1. The crop element is created right after the view (usually view id + 2)
    for offset in (2, 1, 3, 4, -1):
        try:
            el = doc.GetElement(make_eid(vid + offset))
        except Exception:
            el = None
        if is_crop_element_of(el, view):
            return el.Id

    # 2. Sections / elevations: crop is an OST_Viewers element visible only while the crop is shown
    found = None
    st = SubTransaction(doc)
    st.Start()
    try:
        view.CropBoxVisible = True
        doc.Regenerate()
        shown = collect_viewer_ids(view)
        view.CropBoxVisible = False
        doc.Regenerate()
        hidden = collect_viewer_ids(view)
        diff = shown - hidden
        if len(diff) == 1:
            found = make_eid(diff.pop())
    except Exception:
        found = None
    finally:
        st.RollBack()

    if found is not None:
        return found

    # 3. Last resort: see what deleting the view would remove, then undo
    candidates = []
    st = SubTransaction(doc)
    st.Start()
    try:
        candidates = [i for i in doc.Delete(view.Id) if i != view.Id]
    except Exception:
        candidates = []
    finally:
        st.RollBack()
    for i in candidates:
        if is_crop_element_of(doc.GetElement(i), view):
            return i
    return None


def rotate_crop(view, angle):
    """Rotate the view's crop region element around its center. Returns True on success."""
    crop_id = find_crop_element_id(view)
    if crop_id is None:
        return False
    loop = get_crop_loop(view)
    if loop is None:
        return False
    center = loop_center(loop)
    axis = Line.CreateBound(center, center + view.ViewDirection)
    ElementTransformUtils.RotateElement(doc, crop_id, axis, angle)
    doc.Regenerate()
    return True


def apply_rect_crop(orig, new):
    """Copy the crop rectangle size/position, expressed in the new view's crop frame."""
    ob, nb = orig.CropBox, new.CropBox
    to_new = nb.Transform.Inverse
    p1 = to_new.OfPoint(ob.Transform.OfPoint(ob.Min))
    p2 = to_new.OfPoint(ob.Transform.OfPoint(ob.Max))

    bb = BoundingBoxXYZ()
    bb.Transform = nb.Transform
    bb.Min = XYZ(min(p1.X, p2.X), min(p1.Y, p2.Y), nb.Min.Z)
    bb.Max = XYZ(max(p1.X, p2.X), max(p1.Y, p2.Y), nb.Max.Z)
    new.CropBox = bb
    doc.Regenerate()


def apply_shape(orig_loop, new, label):
    mgr = new.GetCropRegionShapeManager()
    if mgr.IsCropRegionShapeValid(orig_loop):
        mgr.SetCropShape(orig_loop)
        doc.Regenerate()
        return True
    print("  '{}': Crop shape is not valid for the new view.".format(label))
    return False


def copy_annotation_crop(orig, new):
    try:
        src = orig.get_Parameter(BuiltInParameter.VIEWER_ANNOTATION_CROP_ACTIVE)
        dst = new.get_Parameter(BuiltInParameter.VIEWER_ANNOTATION_CROP_ACTIVE)
        if src and dst and not dst.IsReadOnly:
            dst.Set(src.AsInteger())
    except Exception as e:
        print("  Warning: Could not copy annotation crop on/off. Reason: {}".format(e))

    om = orig.GetCropRegionShapeManager()
    nm = new.GetCropRegionShapeManager()
    if not (om.CanHaveAnnotationCrop and nm.CanHaveAnnotationCrop):
        return
    for side in ("Left", "Right", "Top", "Bottom"):
        prop = side + "AnnotationCropOffset"
        try:
            setattr(nm, prop, getattr(om, prop))
        except Exception as e:
            print("  Warning: Could not copy {} annotation crop offset. Reason: {}".format(side.lower(), e))


def copy_crop(orig, new, label):
    """Copy scope box or crop region (rectangle, rotated rectangle or custom shape)."""
    scope_param = orig.get_Parameter(BuiltInParameter.VIEWER_VOLUME_OF_INTEREST_CROP)
    if scope_param and scope_param.AsElementId() != ElementId.InvalidElementId:
        new.get_Parameter(BuiltInParameter.VIEWER_VOLUME_OF_INTEREST_CROP).Set(scope_param.AsElementId())
        print("  '{}': Scope box applied.".format(label))
    else:
        orig_mgr  = orig.GetCropRegionShapeManager()
        orig_loop = get_crop_loop(orig)
        is_custom = orig_mgr.ShapeSet

        new.CropBoxActive = True
        doc.Regenerate()

        # 1. Match the crop rotation
        angle = get_rotation_delta(orig, new)
        rotated_ok = True
        if abs(angle) > ANGLE_TOL:
            rotated_ok = rotate_crop(new, angle)
            if rotated_ok:
                print("  '{}': Crop rotated by {:.3f} deg.".format(label, math.degrees(angle)))
            else:
                print("  '{}': Could not find the crop element to rotate.".format(label))

        # 2. Match the crop size / shape
        if is_custom:
            if orig_loop is not None and apply_shape(orig_loop, new, label):
                print("  '{}': Custom crop shape applied.".format(label))
        elif rotated_ok:
            apply_rect_crop(orig, new)
            if loops_match(orig_loop, get_crop_loop(new), new.ViewDirection):
                print("  '{}': Rectangular crop applied.".format(label))
            elif orig_loop is not None and apply_shape(orig_loop, new, label):
                print("  '{}': Crop applied as a shape (rectangle copy did not match).".format(label))
        else:
            # Rotation failed: draw the rotated rectangle as a shape so the extent is still right
            if orig_loop is not None and apply_shape(orig_loop, new, label):
                print("  '{}': Rotated crop applied as a shape.".format(label))

        new.CropBoxActive = orig.CropBoxActive

    new.CropBoxVisible = orig.CropBoxVisible
    copy_annotation_crop(orig, new)


def rename_view(view, name, not_renamed):
    """Name a new view. A refused name is reported and the view keeps its default name."""
    try:
        view.Name = name
    except Exception as e:
        not_renamed.append(u"{} (kept as {})".format(name, view.Name))
        print(u"Warning: Could not name a view '{}'. Reason: {}".format(name, e))


def duplicate_parent(parent, deps, names, not_renamed):
    """One copy of the parent view plus all of its dependents.

    names holds the new parent name followed by one name per dependent.
    """
    new_parent = doc.GetElement(parent.Duplicate(ViewDuplicateOption.WithDetailing))
    rename_view(new_parent, names[0], not_renamed)

    for orig_dep, dep_name in zip(deps, names[1:]):
        new_dep = doc.GetElement(new_parent.Duplicate(ViewDuplicateOption.AsDependent))
        rename_view(new_dep, dep_name, not_renamed)

        try:
            copy_crop(orig_dep, new_dep, orig_dep.Name)
        except Exception as e:
            print("Warning: Failed to copy crop for '{}'. Reason: {}".format(orig_dep.Name, e))
            traceback.print_exc()


# ╔╦╗╔═╗╦╔╗╔
# ║║║╠═╣║║║║
# ╩ ╩╩ ╩╩╝╚╝
#==================================================
def roll_back(transaction):
    """Undo a Transaction or TransactionGroup that is still open."""
    if transaction.HasStarted() and not transaction.HasEnded():
        transaction.RollBack()


def copy_views(parents, deps_by_parent, plan):
    """Create all copies as one Undo step. Returns (done, failed names, not renamed)."""
    done, failed, not_renamed = 0, [], []

    tg = TransactionGroup(doc, TOOL_TITLE)
    tg.Start()
    try:
        for parent, deps, copies in zip(parents, deps_by_parent, plan):
            parent_name = parent.Name
            parent_not_renamed = []
            print(u"\n=== '{}' ({} dependent view(s)) ===".format(parent_name, len(deps)))
            t = Transaction(doc, u"Duplicate '{}' with Dependents".format(parent_name))
            try:
                t.Start()
                for i, names in enumerate(copies):
                    print(u"--- Creating '{}' ({}/{}) ---".format(names[0], i + 1, len(copies)))
                    duplicate_parent(parent, deps, names, parent_not_renamed)
                if t.Commit() != TransactionStatus.Committed:
                    raise Exception("Revit did not commit the copies.")
                done += 1
                not_renamed.extend(parent_not_renamed)
            except Exception as e:
                roll_back(t)
                failed.append(parent_name)
                print(u"Critical Error: Copies of '{}' rolled back. Details: {}".format(parent_name, e))
                traceback.print_exc()
        if done:
            tg.Assimilate()
        else:
            tg.RollBack()
    except Exception:
        roll_back(tg)
        raise
    return done, failed, not_renamed


def main():
    if doc is None:
        forms.alert("Open a project first.", title=TOOL_TITLE)
        return
    if doc.IsFamilyDocument:
        forms.alert("This tool works in a project, not in a family.", title=TOOL_TITLE)
        return

    parents = get_parent_views()
    if not parents:
        print("No primary views selected. Cancelled.")
        return

    deps_by_parent = []
    for parent in parents:
        deps = [doc.GetElement(i) for i in parent.GetDependentViewIds()]
        deps_by_parent.append(sorted([d for d in deps if d is not None], key=lambda v: v.Name))

    sources = [[p.Name] + [d.Name for d in deps] for p, deps in zip(parents, deps_by_parent)]
    dialog = CopyDialog(sources, collect_view_names())
    dialog.ShowDialog()
    if dialog.plan is None:
        print("Cancelled by user.")
        return

    done, failed, not_renamed = copy_views(parents, deps_by_parent, dialog.plan)

    num_copies = len(dialog.plan[0])
    if done:
        summary = u"Created {} copy/copies of {} view(s).".format(num_copies, done)
    else:
        summary = u"No copies were created."
    print(u"\n" + summary)
    if failed or not_renamed:
        if failed:
            summary += u"\n\nFailed and rolled back:\n" + u"\n".join(failed)
        if not_renamed:
            summary += u"\n\nCreated, but Revit refused the new name:\n" + u"\n".join(not_renamed)
        forms.alert(summary, title=TOOL_TITLE)
    else:
        try:
            forms.toast(summary, title=TOOL_TITLE, appid="pyNakhla")
        except Exception as e:      # the copies are already made; only the pop-up failed
            print(u"Note: Could not show the notification. Reason: {}".format(e))


try:
    main()
except Exception as e:
    traceback.print_exc()
    forms.alert(u"The tool stopped because of an error:\n{}".format(e), title=TOOL_TITLE)
