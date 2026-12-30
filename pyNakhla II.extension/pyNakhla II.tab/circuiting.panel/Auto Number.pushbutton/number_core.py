# -*- coding: utf-8 -*-
"""Auto Number - settings, reading and writing elements, and the click-by-click run. No windows.

pyRevit / IronPython 2.7, Revit 2023+.
"""

# IMPORTS
import io
import json
import os
import shutil
import tempfile
import traceback

import clr
clr.AddReference("System.Drawing")
from System import Enum, Guid
from System.Drawing import (
    Bitmap, Color, Font, FontStyle, Graphics, GraphicsUnit, Pen, SolidBrush,
)
from System.Drawing.Imaging import ImageFormat, PixelFormat

from Autodesk.Revit.DB import (
    BuiltInCategory, BuiltInParameter, CategoryType, CheckoutStatus, Element, ElementId,
    FailureProcessingResult, FailureSeverity, FilteredElementCollector, IFailuresPreprocessor,
    InCanvasControlData, StorageType, TemporaryGraphicsManager, Transaction, TransactionGroup,
    TransactionStatus, WorksharingUtils, XYZ,
)

import number_plan as plan

# VARIABLES
TITLE = "Auto Number"
SETTINGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "auto_number.json")
AUTOMATIC_PARAMS = (BuiltInParameter.RBS_ELEC_PANEL_NAME, BuiltInParameter.ALL_MODEL_MARK)


# FUNCTIONS
# --------------------------------------------------------------------------
# Settings: auto_number.json, next to this file
# --------------------------------------------------------------------------

def load_settings(path=SETTINGS):
    """(settings, problem). A missing file is normal; an unreadable one is reported."""
    if not os.path.isfile(path):
        return plan.clean(None), None
    try:
        with io.open(path, "r", encoding="utf-8") as stream:
            data = json.loads(stream.read())
        if not isinstance(data, dict):
            raise ValueError("not a settings file")
        return plan.clean(data), None
    except Exception as error:
        return plan.clean(None), u"Settings could not be read, defaults are used ({})".format(error)


def save_settings(settings, path=SETTINGS):
    """None when saved, else the reason."""
    try:
        # IronPython's default ASCII encoder fails on accented letters
        text = json.dumps(settings, indent=1, sort_keys=True, ensure_ascii=False)
        temp = path + ".tmp"
        with io.open(temp, "w", encoding="utf-8") as stream:
            stream.write(u"{}".format(text))
        if os.path.isfile(path):
            os.remove(path)
        os.rename(temp, path)
        return None
    except Exception as error:
        traceback.print_exc()
        return u"Settings could not be saved: {}".format(error)


# --------------------------------------------------------------------------
# Elements and parameters
# --------------------------------------------------------------------------

class StepError(Exception):
    """A reason to leave one element out, worded for the user."""


def message_of(error):
    return u"{}".format(getattr(error, "Message", None) or error).strip() or u"unknown error"


def id_value(value):
    if hasattr(value, "Id"):
        value = value.Id
    if hasattr(value, "Value"):
        return int(value.Value)
    return int(value.IntegerValue)


INVALID = id_value(ElementId.InvalidElementId)


def name_of(element):
    """Name of any element. IronPython 2.7 cannot read .Name on types directly."""
    try:
        return element.Name or u""
    except AttributeError:
        return Element.Name.__get__(element) or u""


def param_key(param):
    """The same parameter has the same key in every family."""
    number = id_value(param.Id)
    if number < 0:
        return u"b:{}".format(number)
    if param.IsShared:
        return u"s:{}".format(param.GUID)
    return u"n:{}".format(param.Definition.Name)


def find_param(element, key):
    kind, value = key[:2], key[2:]
    if kind == u"b:":
        return element.get_Parameter(Enum.ToObject(BuiltInParameter, int(value)))
    if kind == u"s:":
        return element.get_Parameter(Guid(value))
    for param in element.GetParameters(value):
        if param_key(param) == key:
            return param
    return None


def is_writable(param):
    return param is not None and param.StorageType == StorageType.String and not param.IsReadOnly


def text_params(element):
    """[(name, key)] of the text parameters that can be edited."""
    return [(param.Definition.Name, param_key(param)) for param in element.Parameters
            if is_writable(param)]


def pick_param(element, settings):
    """(key, name) of the parameter to fill on this element, or None."""
    if settings["param_key"] != plan.AUTOMATIC:
        param = find_param(element, settings["param_key"])
        return (settings["param_key"], param.Definition.Name) if is_writable(param) else None
    for bip in AUTOMATIC_PARAMS:
        param = element.get_Parameter(bip)
        if is_writable(param):
            return param_key(param), param.Definition.Name
    return None


def read_values(doc, category_id, key):
    """{element id: value} of one category in the whole model."""
    result = {}
    for element in (FilteredElementCollector(doc).OfCategoryId(category_id)
                    .WhereElementIsNotElementType()):
        param = find_param(element, key)
        value = param.AsString() if param is not None else None
        if value:
            result[id_value(element)] = value
    return result


class Target(object):
    """What may be clicked. Any usable element first; then the family and type of that one."""
    def __init__(self, doc, settings):
        self.doc = doc
        self.settings = settings
        self.first = None               # (type id, family name, category id) of the first element
        self.label = u""
        self.param = None               # (key, name)

    def _kind(self, element):
        kind = self.doc.GetElement(element.GetTypeId())
        family = getattr(kind, "FamilyName", None) or u""
        return kind, (id_value(element.GetTypeId()), family, id_value(element.Category))

    def allows(self, element):
        """Called by Revit for the element under the mouse."""
        if element is None or element.Category is None \
                or element.Category.CategoryType != CategoryType.Model:
            return False
        if self.first is None:
            return id_value(element.GetTypeId()) != INVALID \
                and pick_param(element, self.settings) is not None
        type_id, family, category = self.first
        if id_value(element.Category) != category:
            return False
        if self.settings["limit"] == plan.LIMIT_TYPE:
            return id_value(element.GetTypeId()) == type_id
        return self._kind(element)[1][1] == family

    def learn(self, element):
        """Take the family, type and parameter from the first element."""
        param = pick_param(element, self.settings)
        if param is None:
            raise StepError(u"This element has no editable {} parameter".format(
                self.settings["param_name"] or u"Panel Name or Mark"))
        kind, self.first = self._kind(element)
        self.param = param
        self.label = self.first[1] or element.Category.Name
        if self.settings["limit"] == plan.LIMIT_TYPE and kind is not None:
            self.label = u"{} : {}".format(self.label, name_of(kind))


# --------------------------------------------------------------------------
# Labels: temporary graphics, never saved in the model
# --------------------------------------------------------------------------

class Labels(object):
    """The new name next to each numbered element, only while the tool runs."""
    def __init__(self, doc, state):
        self.doc = doc
        self.on = state
        self.folder = None
        self.controls = {}              # {element key: control index}

    def _draw(self, key, text):
        """Path of a small picture with the name. RGB 0,128,128 is transparent in Revit."""
        if self.folder is None:
            self.folder = tempfile.mkdtemp(prefix="pyNakhla_number_")
        path = os.path.join(self.folder, "{}_{}.bmp".format(key, len(os.listdir(self.folder))))
        font = Font("Segoe UI", 13.0, FontStyle.Bold, GraphicsUnit.Pixel)
        probe = Bitmap(1, 1)
        canvas = Graphics.FromImage(probe)
        width = int(canvas.MeasureString(text, font).Width) + 8
        canvas.Dispose()
        probe.Dispose()
        image = Bitmap(width, 22, PixelFormat.Format24bppRgb)
        canvas = Graphics.FromImage(image)
        try:
            canvas.Clear(Color.FromArgb(50, 197, 255))
            canvas.DrawRectangle(Pen(Color.FromArgb(16, 32, 43)), 0, 0, width - 1, 21)
            canvas.DrawString(text, font, SolidBrush(Color.FromArgb(16, 32, 43)), 4.0, 2.0)
            image.Save(path, ImageFormat.Bmp)
        finally:
            canvas.Dispose()
            image.Dispose()
            font.Dispose()
        return path

    def add(self, element, text):
        if not self.on:
            return
        try:
            view = self.doc.ActiveView
            box = element.get_BoundingBox(view) or element.get_BoundingBox(None)
            if box is None:
                return
            spot = XYZ(box.Max.X, box.Max.Y, box.Max.Z)     # beside it, so it stays clickable
            key = id_value(element)
            self.remove(key)
            self.controls[key] = TemporaryGraphicsManager.GetTemporaryGraphicsManager(
                self.doc).AddControl(InCanvasControlData(self._draw(key, text), spot), view.Id)
        except Exception:
            traceback.print_exc()
            self.on = False             # numbering works without labels

    def remove(self, key):
        index = self.controls.pop(key, None)
        if index is not None:
            try:
                TemporaryGraphicsManager.GetTemporaryGraphicsManager(self.doc).RemoveControl(index)
            except Exception:
                traceback.print_exc()

    def clear(self):
        for key in list(self.controls):
            self.remove(key)
        if self.folder is not None:
            shutil.rmtree(self.folder, ignore_errors=True)
            self.folder = None


# --------------------------------------------------------------------------
# Writing
# --------------------------------------------------------------------------

class Failures(IFailuresPreprocessor):
    """Collects Revit's messages instead of showing dialogs. Errors roll the step back."""
    def __init__(self):
        self.errors = []

    def PreprocessFailures(self, accessor):
        for failure in list(accessor.GetFailureMessages()):
            if failure.GetSeverity() == FailureSeverity.Warning:
                accessor.DeleteWarning(failure)
            else:
                self.errors.append(failure.GetDescriptionText())
        if self.errors:
            return FailureProcessingResult.ProceedWithRollBack
        return FailureProcessingResult.Continue


def write(doc, element, key, value):
    """Set one value in its own transaction. StepError when it was not written."""
    if doc.IsWorkshared and WorksharingUtils.GetCheckoutStatus(doc, element.Id) \
            == CheckoutStatus.OwnedByOtherUser:
        owner = WorksharingUtils.GetWorksharingTooltipInfo(doc, element.Id).Owner
        raise StepError(u"Owned by {}".format(owner))
    failures = Failures()
    transaction = Transaction(doc, TITLE)
    try:
        transaction.Start()
        options = transaction.GetFailureHandlingOptions()
        options.SetFailuresPreprocessor(failures)
        options.SetClearAfterRollback(True)
        transaction.SetFailureHandlingOptions(options)
        param = find_param(element, key)
        if not is_writable(param):
            raise StepError(u"The parameter is missing or read-only on this element")
        if not param.Set(value):
            raise StepError(u"Revit did not accept the value")
        if transaction.Commit() != TransactionStatus.Committed:
            raise StepError(u"; ".join(failures.errors) or u"Revit rolled the change back")
    finally:
        if transaction.HasStarted() and not transaction.HasEnded():
            transaction.RollBack()
        transaction.Dispose()


class Step(object):
    def __init__(self, element, old, new, number):
        self.element, self.key = element, id_value(element)
        self.old, self.new, self.number = old, new, number


class Run(object):
    """One numbering run: every click is saved at once, all of it is one Undo item."""
    def __init__(self, doc, settings):
        self.doc = doc
        self.settings = settings
        self.target = Target(doc, settings)
        self.names = plan.Names()
        self.category = None            # category the names were read from
        self.steps = []
        self.labels = Labels(doc, settings["labels"])
        self.message, self.warning = u"Click the first element", False
        if settings["param_key"] == plan.AUTOMATIC:     # most runs: show the right number now
            self._read_names(ElementId(BuiltInCategory.OST_ElectricalEquipment),
                             u"b:{}".format(int(AUTOMATIC_PARAMS[0])))
        self.counter = plan.Counter(settings, self.names)

    def _read_names(self, category_id, key):
        source = (id_value(category_id), key)
        if source != self.category:
            self.names = plan.Names(read_values(self.doc, category_id, key))
            self.category = source

    def say(self, text, warning=False):
        self.message, self.warning = text, warning

    def click(self, element):
        """Number one element. Problems become a message; the run goes on."""
        try:
            self._click(element)
        except StepError as error:
            self._refuse(error)
        except Exception as error:
            traceback.print_exc()
            self._refuse(error)

    def _refuse(self, error):
        self.say(u"Not changed: {}".format(message_of(error)), True)
        if not self.steps:
            self.target.first = None    # nothing numbered yet: the next click may be another family

    def _click(self, element):
        skipped = 0
        if self.target.first is None:
            self.target.learn(element)
            self._read_names(element.Category.Id, self.target.param[0])
            self.counter.names = self.names
            skipped = self.counter.settle()
        key = id_value(element)
        if any(step.key == key for step in self.steps):
            self.say(u"Already numbered in this run: {}".format(self.names.values.get(key)), True)
            return
        param = find_param(element, self.target.param[0])
        old = (param.AsString() or u"") if param is not None else u""
        if old.strip() and self.settings["named"] == plan.NAMED_KEEP:
            self.say(u"Left as it is: {}".format(old), True)
            return
        if self.counter.number is None:
            raise StepError(u"no numbers left")
        new, number = self.counter.name(), self.counter.number
        write(self.doc, element, self.target.param[0], new)
        self.steps.append(Step(element, old, new, number))
        self.names.put(key, new)
        skipped += self.counter.forward()
        self.labels.add(element, new)
        text = u"{}  >  {}".format(old or u"(empty)", new)
        if skipped:
            text += u"    ({} used number(s) skipped)".format(skipped)
        self.say(text)

    def undo(self):
        """Take back the last click: old value and its number."""
        if not self.steps:
            return
        step = self.steps[-1]
        try:
            write(self.doc, step.element, self.target.param[0], step.old)
        except Exception as error:
            traceback.print_exc()
            self.say(u"Could not undo: {}".format(message_of(error)), True)
            return
        self.steps.pop()
        self.names.put(step.key, step.old)
        self.counter.number = step.number
        self.counter.settle()
        self.labels.remove(step.key)
        self.say(u"Undone: {}".format(step.new))
        if not self.steps:
            self.target.first = None    # start over, also with another family
            self.say(u"Undone. Click the first element")

    def plus(self):
        self.counter.forward()
        self.say(u"")

    def minus(self):
        self.say(u"" if self.counter.back() else u"No free number before this one",
                 False)

    def go(self, pick, refresh):
        """pick(target) gives an element, "undo", or None to finish. refresh() updates the bar."""
        group = TransactionGroup(self.doc, TITLE)
        group.Start()
        try:
            while True:
                refresh()
                answer = pick(self.target)
                if answer is None:
                    break
                if answer == "undo":
                    self.undo()
                else:
                    self.click(answer)
            if self.steps:
                group.Assimilate()
            else:
                group.RollBack()
        except Exception:
            if group.HasStarted() and not group.HasEnded():
                group.RollBack()
            raise
        finally:
            self.labels.clear()
            group.Dispose()
        if self.steps and self.counter.number is not None:
            self.settings["next"] = self.counter.number
        return len(self.steps)

    def duplicates(self):
        return self.names.duplicates([step.key for step in self.steps])
