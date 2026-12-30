# -*- coding: utf-8 -*-
"""
Replace selected fixtures with their face-based versions.

Any selected family instance whose family "<Name>" has a loaded family called
"<Name> (Face Based)" is replaced, e.g.
  E-Electrical Fixture-Socket Outlet   -> E-Electrical Fixture-Socket Outlet (Face Based)
  E-Electrical Fixture- GAS SWITCH     -> E-Electrical Fixture- GAS SWITCH (Face Based)

How to use:
  1. Load the "(Face Based)" family into the project.
  2. Select the fixtures to replace (other elements are ignored).
  3. Click pyNakhla II tab > Clashes > Replace FaceBased.

For each fixture it:
  - ray-casts back from in front of it to find the wall / column face it
    sits on (host model or any loaded Revit link),
  - places the face-based family on that face with the same type name, at
    the old insertion point (same position and height), symbol upright,
  - keeps the same level (Schedule Level) so Elevation from Level matches,
  - copies Mark, Comments, Phase Created/Demolished, Workset and all
    project/shared instance parameters with matching names,
  - reconnects it to the same electrical circuit (if any),
  - deletes the old fixture ONLY if the new one passed the checks.
Each fixture runs in its own sub-transaction; one failure doesn't undo the
others. Everything is one undo step. A report is printed at the end.
"""
from Autodesk.Revit.DB import *
from System.Collections.Generic import List

# ---------------- settings ----------------
SUFFIX = " (Face Based)"
BACK_OFFSET_MM = 50.0     # fixture location (faceplate) to back of box
SEARCH_MM = 300.0         # max distance from the faceplate to the host face
HOST_CATEGORIES = [BuiltInCategory.OST_Walls,
                   BuiltInCategory.OST_StructuralColumns,
                   BuiltInCategory.OST_Columns]
SKIP_PARAMS = set(["Elevation from Level", "Offset from Host", "Schedule Level",
                   "Level", "Host", "Host Id", "Moves With Nearby Elements",
                   "Family", "Type", "Family and Type", "IfcGUID"])
# ------------------------------------------

MM = 1.0 / 304.8
START_MM = 1000.0
uidoc = __revit__.ActiveUIDocument
doc = uidoc.Document

TARGETS = {}   # family name -> {type name: symbol}
for f in FilteredElementCollector(doc).OfClass(Family):
    if f.Name.endswith(SUFFIX):
        TARGETS[f.Name[:-len(SUFFIX)]] = dict(
            (Element.Name.GetValue(doc.GetElement(i)), doc.GetElement(i)) for i in f.GetFamilySymbolIds())


def get_id_value(element_id):
    """Integer of an ElementId: .Value (Revit 2024+) or .IntegerValue (removed in Revit 2026)."""
    if hasattr(element_id, "Value"):
        return int(element_id.Value)
    return int(element_id.IntegerValue)


def face_normal(ref):
    """Normal of the face a (possibly linked) reference points at, or None."""
    if ref.ElementReferenceType != ElementReferenceType.REFERENCE_TYPE_SURFACE:
        return None
    el = doc.GetElement(ref.ElementId)
    try:
        if isinstance(el, RevitLinkInstance):
            ld = el.GetLinkDocument()
            inner = ref.CreateReferenceInLink()
            g = ld.GetElement(inner.ElementId).GetGeometryObjectFromReference(inner)
            n = el.GetTotalTransform().OfVector(g.FaceNormal)
        else:
            g = el.GetGeometryObjectFromReference(ref)
            n = g.FaceNormal
        return n
    except Exception:
        return None


def find_host(ri, loc, facing):
    """Nearest flat wall/column face next to the fixture, on either side of it
    (some families face into the wall, some out of it). Returns (gap, ref, normal)
    where normal points out of the wall, toward the room."""
    side = XYZ.BasisZ.CrossProduct(facing).Normalize()
    offsets = [XYZ.Zero, XYZ.BasisZ * (25 * MM), XYZ.BasisZ * (-25 * MM),
               side * (25 * MM), side * (-25 * MM)]
    best = None
    for out in (facing, facing.Negate()):
        for off in offsets:
            start = loc + off + out * (START_MM * MM)
            found = False
            for h in ri.Find(start, out.Negate()):
                gap = h.Proximity * 304.8 - START_MM
                if gap < -2 * BACK_OFFSET_MM or gap > SEARCH_MM:
                    continue
                ref = h.GetReference()
                n = face_normal(ref)
                if n is None or n.DotProduct(out) < 0.99:
                    continue
                found = True
                if best is None or abs(gap) < abs(best[0]):
                    best = (gap, ref, n)
            if found:
                break
    return best


def set_value(dp, sp):
    st = sp.StorageType
    if st == StorageType.String:
        dp.Set(sp.AsString() or "")
    elif st == StorageType.Integer:
        dp.Set(sp.AsInteger())
    elif st == StorageType.Double:
        dp.Set(sp.AsDouble())
    elif st == StorageType.ElementId:
        dp.Set(sp.AsElementId())


def copy_params(old, new):
    for bip in (BuiltInParameter.ALL_MODEL_MARK, BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS,
                BuiltInParameter.PHASE_CREATED, BuiltInParameter.PHASE_DEMOLISHED,
                BuiltInParameter.ELEM_PARTITION_PARAM):
        sp, dp = old.get_Parameter(bip), new.get_Parameter(bip)
        if sp and dp and sp.HasValue and not dp.IsReadOnly:
            set_value(dp, sp)
    for sp in old.Parameters:
        try:
            dfn = sp.Definition
            if dfn.BuiltInParameter != BuiltInParameter.INVALID or dfn.Name in SKIP_PARAMS:
                continue
            dp = new.LookupParameter(dfn.Name)
            if dp and sp.HasValue and not dp.IsReadOnly and dp.StorageType == sp.StorageType:
                set_value(dp, sp)
        except Exception:
            pass


def old_level(old):
    if isinstance(old.Host, Level):
        return old.Host.Id
    lp = old.get_Parameter(BuiltInParameter.INSTANCE_SCHEDULE_ONLY_LEVEL_PARAM)
    if lp and get_id_value(lp.AsElementId()) > 0:
        return lp.AsElementId()
    return old.LevelId


def circuits_of(el):
    try:
        s = el.MEPModel.GetElectricalSystems()
        return list(s) if s else []
    except Exception:
        return []


def host_name(ref):
    el = doc.GetElement(ref.ElementId)
    if isinstance(el, RevitLinkInstance):
        ld = el.GetLinkDocument()
        le = ld.GetElement(ref.LinkedElementId)
        return "%s : %s %d" % (ld.Title, le.Category.Name, get_id_value(le.Id))
    return "%s %d" % (el.Category.Name, get_id_value(el.Id))


def solid_centre(el):
    """Volume-weighted centre of the element's 3D solids (ignores symbols)."""
    tot, acc = 0.0, XYZ.Zero
    stack = list(el.get_Geometry(Options()) or [])
    while stack:
        g = stack.pop()
        if isinstance(g, GeometryInstance):
            stack.extend(list(g.GetInstanceGeometry()))
        elif isinstance(g, Solid) and g.Volume > 1e-9:
            acc = acc + g.ComputeCentroid() * g.Volume
            tot += g.Volume
    return acc / tot if tot > 0 else None


def replace(old, ri):
    facing = old.FacingOrientation.Normalize()
    fname = old.Symbol.Family.Name
    tname = Element.Name.GetValue(old.Symbol)
    sym = TARGETS[fname].get(tname)
    if sym is None:
        raise Exception("type '%s' not in '%s%s'" % (tname, fname, SUFFIX))
    old_c = solid_centre(old) or old.Location.Point
    hit = find_host(ri, old_c, facing)
    if hit is None:
        raise Exception("no wall/column face found within %d mm" % SEARCH_MM)
    gap, ref, wall_n = hit
    facing = wall_n          # from here on: direction out of the wall
    pt = ref.GlobalPoint
    if not sym.IsActive:
        sym.Activate()
        doc.Regenerate()
    new = doc.Create.NewFamilyInstance(ref, pt, XYZ.BasisZ.CrossProduct(facing).Normalize(), sym)
    doc.Regenerate()
    out = new.HandOrientation.CrossProduct(new.FacingOrientation)
    if out.DotProduct(facing) < 0.99 or new.FacingOrientation.Z < 0.99:
        raise Exception("placement check failed (hit face may be facing the wrong way)")
    # slide along the face so the insertion point matches the old one
    old_loc = old.Location.Point
    target = old_loc - facing * (old_loc - pt).DotProduct(facing)
    d = target - new.Location.Point
    d = d - facing * d.DotProduct(facing)
    if d.GetLength() > 0.1 * MM:
        ElementTransformUtils.MoveElement(doc, new.Id, d)
        doc.Regenerate()
    off = target - new.Location.Point
    off = off - facing * off.DotProduct(facing)
    if off.GetLength() > 1 * MM:
        raise Exception("could not match the old position (off by %.0f mm)" % (off.GetLength() * 304.8))
    copy_params(old, new)
    lvl = old_level(old)
    sp = new.get_Parameter(BuiltInParameter.INSTANCE_SCHEDULE_ONLY_LEVEL_PARAM)
    if sp and not sp.IsReadOnly and lvl and get_id_value(lvl) > 0:
        sp.Set(lvl)
        doc.Regenerate()
    oe = old.get_Parameter(BuiltInParameter.INSTANCE_ELEVATION_PARAM)
    ne = new.get_Parameter(BuiltInParameter.INSTANCE_ELEVATION_PARAM)
    if oe and ne and abs(oe.AsDouble() - ne.AsDouble()) > 1 * MM:
        print("   ! %d: elevation %s -> %s" % (get_id_value(old.Id), oe.AsValueString(), ne.AsValueString()))
    circ = circuits_of(old)
    doc.Delete(old.Id)
    doc.Regenerate()
    for c in circ:
        es = ElementSet()
        es.Insert(new)
        try:
            c.AddToCircuit(es)
        except Exception as ex:
            print("   ! could not reconnect circuit %s: %s" % (c.Name, ex))
    return new, host_name(ref), gap


# ---------------- run ----------------
sel = [doc.GetElement(i) for i in uidoc.Selection.GetElementIds()]
targets = [e for e in sel if isinstance(e, FamilyInstance) and e.Symbol.Family.Name in TARGETS]
print("Selected: %d | fixtures with a face-based version: %d" % (len(sel), len(targets)))
done, failed, new_ids = [], [], []
if targets:
    t = Transaction(doc, "Replace fixtures with face-based")
    t.Start()
    try:
        vft = [v for v in FilteredElementCollector(doc).OfClass(ViewFamilyType)
               if v.ViewFamily == ViewFamily.ThreeDimensional][0]
        tmp_view = View3D.CreateIsometric(doc, vft.Id)
        cats = ElementMulticategoryFilter(List[BuiltInCategory](HOST_CATEGORIES))
        ri = ReferenceIntersector(cats, FindReferenceTarget.Face, tmp_view)
        ri.FindReferencesInRevitLinks = True
        for old in targets:
            oid = get_id_value(old.Id)
            st = SubTransaction(doc)
            st.Start()
            try:
                new, hdesc, gap = replace(old, ri)
                st.Commit()
                done.append(oid)
                new_ids.append(new.Id)
                print("OK   %d -> %d  on %s  elev %s" % (oid, get_id_value(new.Id), hdesc, new.get_Parameter(BuiltInParameter.INSTANCE_ELEVATION_PARAM).AsValueString()))
            except Exception as ex:
                if st.HasStarted() and not st.HasEnded():
                    st.RollBack()
                failed.append(oid)
                print("SKIP %d : %s" % (oid, ex))
        doc.Delete(tmp_view.Id)
        t.Commit()
    except Exception:
        if t.HasStarted() and not t.HasEnded():
            t.RollBack()
        raise
    if new_ids:
        uidoc.Selection.SetElementIds(List[ElementId](new_ids))
print("Replaced %d, skipped %d%s" % (len(done), len(failed),
      (" -> skipped ids: %s" % failed) if failed else ""))
