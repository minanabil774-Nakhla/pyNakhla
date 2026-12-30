# -*- coding: utf-8 -*-
"""Shift-Click on SLD Manager: settings and the self-test."""

import traceback

from pyrevit import forms

import sld_core
import sld_selftest
import sld_window

TITLE = "SLD Manager settings"


def main():
    settings, problem = sld_core.load_settings()
    window = sld_window.SettingsWindow(settings)
    window.ShowDialog()
    if window.answer == "test":
        sld_selftest.main(__revit__.ActiveUIDocument)
    elif window.answer == "save":
        settings["pdf_per_source"] = bool(window.pages_cb.IsChecked)
        problem = sld_core.save_settings(settings)
        if problem:
            forms.alert(problem, title=TITLE, warn_icon=True)
        else:
            forms.toast("Settings saved.", title=TITLE, appid="pyNakhla")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        detail = traceback.format_exc()
        print(detail)
        forms.alert("The settings or the self-test stopped.", title=TITLE, expanded=detail[-3000:], warn_icon=True)
