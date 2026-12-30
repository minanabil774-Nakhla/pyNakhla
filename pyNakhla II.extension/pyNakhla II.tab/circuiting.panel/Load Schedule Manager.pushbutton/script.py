# -*- coding: utf-8 -*-
"""Load Schedule Manager: the one Load Schedule button. One window for boards, settings,
load source, RCD groups, rebalancing, checks against the Wiring Regulations 2020 and the
run of every step (Setup, Arrange, Rebalance, Calculate, Checks, Export Excel).

The window is modeless: keep it open while you select and edit in Revit. With 'Live update'
ticked it recalculates by itself after your edits. No pop-ups."""
__title__ = "Load Schedule\nManager"
__author__ = "Mina Nabil Nakhla"
__persistentengine__ = True   # keep the engine alive for the window's Revit events

from System import AppDomain
from pyrevit import revit, HOST_APP

import ls_manager_ui as UI

KEY = "pyNakhla.LoadScheduleManager"

old = AppDomain.CurrentDomain.GetData(KEY)
try:
    alive = old is not None and old.IsVisible and old.doc.Equals(revit.doc)
except Exception:
    alive = False

if alive:
    old.Activate()                      # one window per model: bring it to the front
else:
    if old is not None:
        try:
            old.Close()
        except Exception:
            pass
    AppDomain.CurrentDomain.SetData(KEY, UI.show(revit.doc, HOST_APP.uiapp))
