# -*- coding: utf-8 -*-
"""Mina Nabil"""
__title__ = "Mina Nabil"
__author__ = "Mina Nabil"

import webbrowser
from Autodesk.Revit.UI import TaskDialog, TaskDialogIcon, TaskDialogCommandLinkId, TaskDialogResult

dialog = TaskDialog("Contact Information")
dialog.MainIcon = TaskDialogIcon.TaskDialogIconInformation
dialog.Title = "Mina Nabil"
dialog.MainInstruction = "Contact Information"
dialog.MainContent = (
    u"\U0001F4DE  Telephone:  0122 784 1011\n\n"
    u"\U0001F4E7  Mail:  mina.nabil774@gmail.com"
)

# Add command links for interactive actions
dialog.AddCommandLink(TaskDialogCommandLinkId.CommandLink1, u"Open WhatsApp Chat", u"Click to start a conversation with Mina Nabil.")
dialog.AddCommandLink(TaskDialogCommandLinkId.CommandLink2, u"Send Email", u"Click to send an email to mina.nabil774@gmail.com.")

result = dialog.Show()

if result == TaskDialogResult.CommandLink1:
    webbrowser.open("https://wa.me/201227841011")
elif result == TaskDialogResult.CommandLink2:
    webbrowser.open("mailto:mina.nabil774@gmail.com")

