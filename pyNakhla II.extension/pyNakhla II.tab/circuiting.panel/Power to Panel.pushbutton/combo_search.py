# -*- coding: utf-8 -*-
"""Power to Panel - type to search inside a dropdown.

Works on every ComboBox with Tag="search" (the search box is in styles.xaml).
Rows are collapsed, not filtered out, so the current choice is never lost.
Enter takes the first match, Down goes to the list, Esc closes the list.
"""

import traceback

from System.Windows import LogicalTreeHelper, UIElement, Visibility
from System.Windows.Controls import (
    ComboBox, ComboBoxItem, ItemsControl, TextBox, TextChangedEventHandler,
)
from System.Windows.Controls.Primitives import TextBoxBase
from System.Windows.Input import Key, KeyEventHandler, TextCompositionEventHandler
from System.Windows.Media import Visual, VisualTreeHelper

BOX = "PART_Search"


def owner(element):
    """The searchable dropdown an element belongs to, or None."""
    while element is not None:
        combo = None
        if isinstance(element, ComboBox):
            combo = element
        elif isinstance(element, ComboBoxItem):
            combo = ItemsControl.ItemsControlFromItemContainer(element)
        elif isinstance(getattr(element, "TemplatedParent", None), ComboBox):
            combo = element.TemplatedParent
        if combo is not None:
            return combo if combo.Tag == "search" else None
        parent = VisualTreeHelper.GetParent(element) if isinstance(element, Visual) else None
        element = parent or LogicalTreeHelper.GetParent(element)
    return None


def search_box(combo):
    return combo.Template.FindName(BOX, combo) if combo.Template is not None else None


def matches(text, label):
    """Every typed word must be somewhere in the label."""
    label = u"{}".format(label).lower()
    return all(word in label for word in (text or u"").lower().split())


def visible_items(combo):
    result = []
    for index in range(combo.Items.Count):
        item = combo.ItemContainerGenerator.ContainerFromIndex(index)
        if item is not None and item.Visibility == Visibility.Visible:
            result.append(item)
    return result


def apply_filter(combo, text):
    if combo.IsDropDownOpen:
        combo.UpdateLayout()                # the rows exist only once the list is laid out
    for index in range(combo.Items.Count):
        item = combo.ItemContainerGenerator.ContainerFromIndex(index)
        if item is not None:
            item.Visibility = (Visibility.Visible if matches(text, combo.Items[index])
                               else Visibility.Collapsed)


class ComboSearch(object):
    """Handlers on the window: they also cover rows that WPF creates while scrolling."""

    def __init__(self, window):
        self.hooked = set()
        window.AddHandler(TextBoxBase.TextChangedEvent, TextChangedEventHandler(self.safe(self.on_text)))
        window.AddHandler(UIElement.PreviewTextInputEvent,
                          TextCompositionEventHandler(self.safe(self.on_input)))
        window.AddHandler(UIElement.PreviewKeyDownEvent, KeyEventHandler(self.safe(self.on_key)))

    def safe(self, action):
        def handler(sender, args):
            try:
                action(args)
            except Exception:
                traceback.print_exc()       # a search problem must never reach Revit
        return handler

    def on_text(self, args):
        box = args.OriginalSource
        if not isinstance(box, TextBox) or box.Name != BOX:
            return
        combo = owner(box)
        if combo is None:
            return
        if combo not in self.hooked:
            self.hooked.add(combo)
            combo.DropDownClosed += self.on_closed
        apply_filter(combo, box.Text)

    def on_closed(self, combo, args):
        box = search_box(combo)
        if box is not None:
            box.Text = u""                  # full list again next time

    def on_input(self, args):
        """Typing anywhere in the dropdown goes to its search box."""
        text = args.Text or u""
        if not text.strip() or isinstance(args.OriginalSource, TextBox):
            return
        combo = owner(args.OriginalSource)
        if combo is None:
            return
        combo.IsDropDownOpen = True
        combo.UpdateLayout()
        box = search_box(combo)
        if box is not None:
            box.Focus()
            box.Text += text
            box.CaretIndex = len(box.Text)
            args.Handled = True

    def on_key(self, args):
        if args.Key not in (Key.Enter, Key.Down, Key.Back):
            return
        combo = owner(args.OriginalSource)
        if combo is None or not combo.IsDropDownOpen:
            return
        box = search_box(combo)
        if box is None:
            return
        in_box = isinstance(args.OriginalSource, TextBox)
        if args.Key == Key.Back:
            if not in_box:                  # the mouse moved the focus to the list
                box.Focus()
                box.Text = box.Text[:-1]
                box.CaretIndex = len(box.Text)
                args.Handled = True
            return
        if not in_box:
            return
        found = visible_items(combo)
        args.Handled = True
        if not found:
            return
        if args.Key == Key.Down:
            found[0].Focus()
        elif box.Text.strip():
            combo.SelectedItem = found[0].Content
            combo.IsDropDownOpen = False
        else:
            combo.IsDropDownOpen = False    # nothing typed: keep the choice
