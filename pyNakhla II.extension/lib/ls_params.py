# -*- coding: utf-8 -*-
"""Bind the LoadSchedule shared parameters to a project (IronPython, Revit 2024+).

Definitions come from LoadSchedule_SharedParameters.txt shipped next to this module,
so every project gets the same GUIDs. Missing definitions are added to that file.
"""
import os
from Autodesk.Revit.DB import (BuiltInCategory, Category, ExternalDefinitionCreationOptions,
                               SpecTypeId, GroupTypeId, InstanceBinding)

HERE = os.path.dirname(os.path.abspath(__file__))
import ls_paths
import ls_spfile
# shared parameter file in <pyNakhla>/Data (seeded from the copy shipped in lib)
SP_SHIPPED = os.path.join(HERE, "LoadSchedule_SharedParameters.txt")
SP_FILE = ls_paths.data("LoadSchedule_SharedParameters.txt", SP_SHIPPED)
# a file already on this PC gets the parameters shipped since, with the same GUIDs
SP_ADDED, SP_WARNINGS = ls_spfile.sync(SP_FILE, SP_SHIPPED)
RETIRED = ("RCD1_Rating", "RCD1_mA", "RCD2_Rating", "RCD2_mA")

PI = ["Load_Sched_Date", "Main_Consultant", "MEP_Consultant", "Main_Contractor", "Electrical_Contractor", "Document_No"]
EQ = (["Premises_Type", "Incomer_Type", "Incomer_Rating", "Incomer_Lock", "Feeder_Cable_Type", "Feeder_Cable_Qty",
       "Feeder_Cable_Size", "Feeder_ECC_Size", "Earth_Electrodes", "Busbar_Rating", "Busbar_Earth",
       "Gross_Area", "W_per_sqm", "Overall_Diversity", "DB_Location", "RCD_Summary",
       "Load_After_Diversity", "LS_Template", "Phase_Imbalance"]
      + ["TCL_%s" % p for p in ("R", "Y", "B", "Total")] + ["TDL_%s" % p for p in ("R", "Y", "B", "Total")]
      + ["TDL_%s" % t for t in ("PWR", "LTG", "WH", "MO", "AC")]
      + ["HV_%s_%s" % (k, s) for k in ("Other", "AC", "Motor", "EVSE", "Retail", "Future", "Dead") for s in ("TCL", "TDL")]
      + ["HV_TCL_Total", "HV_TDL_Total"])
CI = ["EP_mA", "RCD_Group", "RCD_Rating", "Cable_Type", "Cable_Qty", "Cable_Cores", "Cable_Size", "ECC_Size",
      "Cable_Rating", "Circuit_Type", "Install_Method", "Grouping_No", "PF", "Length_Override", "Load_Per_Point",
      "Diversity_Type", "Diversity_Factor", "Div_Load_R", "Div_Load_Y", "Div_Load_B", "Div_Load_Total",
      "VD_Percent", "VD_Cumulative", "Cable_Check", "HV_Load_Type", "Remarks", "RCD_Manual", "CCT_Type_Manual", "Description_Lock", "Description_Default", "PN_E_Lock", "MCB_Lock", "MCB_Default", "SP_TP",
      "Diversity_Lock", "Diversity_Type_Lock",
      "Points_No_1", "Points_No_2", "Points_No_3", "Points_Type_1", "Points_Type_2", "Points_Type_3",
      "Point_Location", "Conn_Load_1", "Conn_Load_2", "Conn_Load_3",
      "Circuit_Load_R", "Circuit_Load_Y", "Circuit_Load_B"]

# data types for definitions that may be missing from the shipped file
NEW_SPECS = {"Load_After_Diversity": "ElectricalPower", "LS_Template": "Text", "RCD_Manual": "YesNo",
             "Incomer_Lock": "YesNo", "CCT_Type_Manual": "YesNo",
             "Description_Lock": "YesNo", "Description_Default": "Text", "PN_E_Lock": "YesNo", "MCB_Lock": "YesNo", "MCB_Default": "Text",
             "Diversity_Lock": "YesNo", "Diversity_Type_Lock": "YesNo",
             "Points_No_1": "Integer", "Points_No_2": "Integer", "Points_No_3": "Integer",
             "Conn_Load_1": "ElectricalPower", "Conn_Load_2": "ElectricalPower", "Conn_Load_3": "ElectricalPower",
             "Phase_Imbalance": "ElectricalPower", "HV_TCL_Total": "ElectricalPower", "HV_TDL_Total": "ElectricalPower",
             "Circuit_Load_R": "ElectricalPower", "Circuit_Load_Y": "ElectricalPower", "Circuit_Load_B": "ElectricalPower"}


def _spec(name):
    k = NEW_SPECS.get(name, "Text")
    if k == "Text":
        return SpecTypeId.String.Text
    if k == "YesNo":
        return SpecTypeId.Boolean.YesNo
    if k == "Integer":
        return SpecTypeId.Int.Integer
    return getattr(SpecTypeId, k, SpecTypeId.Number)


# every lock / manual tick box: one Properties group. Revit has no custom Properties
# groups, so they all go under the built-in "Constraints" group; in the shared
# parameter file they sit in a group called "Locking".
LOCKS = ["RCD_Manual", "CCT_Type_Manual", "Description_Lock", "PN_E_Lock", "MCB_Lock", "Incomer_Lock",
         "Diversity_Lock", "Diversity_Type_Lock"]
LOCK_GROUP = "Locking"


def _group(name, target):
    if name in LOCKS:
        return GroupTypeId.Constraints
    if target == "pi" or name == "Remarks":
        return GroupTypeId.IdentityData
    if name.startswith(("TCL", "TDL", "HV_", "Div", "Diversity", "Load_", "Overall", "Conn_Load", "Phase_Imbalance", "Circuit_Load")):
        return GroupTypeId.ElectricalLoads
    return GroupTypeId.Electrical


# parameters no longer used: unbound from the project when found
OBSOLETE = ["Circuit_Ref"]          # CCT Ref = Revit's own Circuit Number now


def remove_obsolete(doc):
    """Call inside a Transaction. Returns names removed."""
    gone = []
    defs = []
    it = doc.ParameterBindings.ForwardIterator()
    while it.MoveNext():
        if it.Key.Name in OBSOLETE:
            defs.append(it.Key)
    for d in defs:
        if doc.ParameterBindings.Remove(d):
            gone.append(d.Name)
    return gone


def ensure(doc):
    """Bind every missing parameter. Call inside a Transaction. Returns names added."""
    app = doc.Application
    remove_obsolete(doc)
    bound = set()
    it = doc.ParameterBindings.ForwardIterator()
    while it.MoveNext():
        bound.add(it.Key.Name)
    regroup_locks(doc)
    todo = [(n, "pi") for n in PI if n not in bound] + [(n, "eq") for n in EQ if n not in bound] \
        + [(n, "ci") for n in CI if n not in bound]
    if not todo:
        return []
    cats = {"pi": BuiltInCategory.OST_ProjectInformation, "eq": BuiltInCategory.OST_ElectricalEquipment,
            "ci": BuiltInCategory.OST_ElectricalCircuit}
    orig = app.SharedParametersFilename
    added = []
    try:
        app.SharedParametersFilename = SP_FILE
        f = app.OpenSharedParameterFile()
        main = f.Groups.get_Item("LoadSchedule") or f.Groups.Create("LoadSchedule")
        for name, target in todo:
            grp = main
            if name in LOCKS and main.Definitions.get_Item(name) is None:
                grp = f.Groups.get_Item(LOCK_GROUP) or f.Groups.Create(LOCK_GROUP)
            d = grp.Definitions.get_Item(name) or grp.Definitions.Create(
                ExternalDefinitionCreationOptions(name, _spec(name)))
            cs = app.Create.NewCategorySet()
            cs.Insert(Category.GetCategory(doc, cats[target]))
            if doc.ParameterBindings.Insert(d, InstanceBinding(cs), _group(name, target)):
                added.append(name)
    finally:
        app.SharedParametersFilename = orig
    return added


def regroup_locks(doc):
    """Move lock / manual boxes already in the project into the lock Properties group.
    Call inside a Transaction. Returns names moved."""
    moved = []
    want = GroupTypeId.Constraints
    found = []
    it = doc.ParameterBindings.ForwardIterator()
    while it.MoveNext():
        if it.Key.Name in LOCKS:
            found.append((it.Key, it.Current))
    for d, b in found:
        try:
            if d.GetGroupTypeId() != want and doc.ParameterBindings.ReInsert(d, b, want):
                moved.append(d.Name)
        except Exception:
            pass
    return moved
