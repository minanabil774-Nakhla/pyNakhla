# -*- coding: utf-8 -*-
"""Sync Views with Reference.

Normal Click : Toggle background view-sync ON/OFF.
Shift-Click  : Pick reference points to define the XY offset.
"""
#pylint: disable=import-error,invalid-name,broad-except,superfluous-parens
import os
import os.path as op
import pickle as pl
import json
import math

from pyrevit import framework
from pyrevit import script, revit
from pyrevit import DB, UI


logger = script.get_logger()

SYNC_VIEW_ENV_VAR = 'SYNCVIEWACTIVE'
MASTER_POINT_ENV_VAR = 'SYNC_VIEW_PENDING_MASTER'

SUPPORTED_VIEW_TYPES = (
    DB.ViewPlan,
    DB.ViewSection,
    DB.View3D,
    DB.ViewSheet,
    DB.ViewDrafting
)


# -------------------------------------------------------------------
# Zoom-state data file (per session, temp)
# -------------------------------------------------------------------

def get_id_value(element_id):
    """Integer of an ElementId: .Value (Revit 2024+) or .IntegerValue (removed in Revit 2026)."""
    if hasattr(element_id, "Value"):
        return int(element_id.Value)
    return int(element_id.IntegerValue)


def get_datafile(document):
    project_name = op.splitext(op.basename(document.PathName))[0]
    file_id = project_name + '_pySyncViewRefZoom'
    return script.get_instance_data_file(file_id)


# -------------------------------------------------------------------
# Offset storage (persistent JSON)
# -------------------------------------------------------------------

def _offset_filepath():
    return script.get_data_file('sync_view_ref_offset', 'json')


def save_offset(dx, dy, dz, master_view_id):
    data = {
        'dx': dx,
        'dy': dy,
        'dz': dz,
        'master_view_id': master_view_id
    }
    f = open(_offset_filepath(), 'w')
    try:
        json.dump(data, f)
    finally:
        f.close()


def load_offset():
    """Return (DB.XYZ, int master_view_id) or (None, None)."""
    fpath = _offset_filepath()
    if not op.exists(fpath):
        return None, None
    try:
        f = open(fpath, 'r')
        try:
            data = json.load(f)
        finally:
            f.close()
        offset = DB.XYZ(data['dx'], data['dy'], data['dz'])
        return offset, data.get('master_view_id')
    except Exception:
        return None, None


# -------------------------------------------------------------------
# Utility
# -------------------------------------------------------------------

def is_close(a, b, rnd=5):
    return a == b or int(a * 10**rnd) == int(b * 10**rnd)


def _is_shift_down():
    """Detect if Shift key is held. Tries pyRevit built-in first,
    then falls back to .NET WPF keyboard state."""
    try:
        # pyRevit sets this in the script scope on shift-click
        return __shiftclick__   #noqa
    except NameError:
        pass
    try:
        import clr
        clr.AddReference('PresentationCore')
        from System.Windows.Input import Keyboard, Key
        return (Keyboard.IsKeyDown(Key.LeftShift)
                or Keyboard.IsKeyDown(Key.RightShift))
    except Exception:
        pass
    return False


# -------------------------------------------------------------------
# Event handlers
# -------------------------------------------------------------------

def copy_zoomstate(sender, args):
    """ViewActivating -> save zoom corners + source view id."""
    try:
        if not (script.get_envvar(SYNC_VIEW_ENV_VAR)
                and isinstance(args.CurrentActiveView, SUPPORTED_VIEW_TYPES)):
            return

        event_uidoc = sender.ActiveUIDocument
        event_doc = sender.ActiveUIDocument.Document

        current_ui_view = None
        for uiv in event_uidoc.GetOpenUIViews():
            if uiv.ViewId == args.CurrentActiveView.Id:
                current_ui_view = uiv
        if not current_ui_view:
            return

        cornerlist = current_ui_view.GetZoomCorners()

        f = open(get_datafile(event_doc), 'wb')
        try:
            pl.dump(type(args.CurrentActiveView).__name__, f)
            pl.dump(get_id_value(args.CurrentActiveView.Id), f)
            pl.dump([revit.serialize(x) for x in cornerlist], f)
            if isinstance(args.CurrentActiveView, DB.View3D):
                pl.dump(revit.serialize(
                    args.CurrentActiveView.GetOrientation()), f)
            elif isinstance(args.CurrentActiveView, DB.ViewSection):
                pl.dump(revit.serialize(
                    args.CurrentActiveView.ViewDirection), f)
        except Exception as ex:
            logger.dev_log('copy_zoomstate::store', str(ex))
        finally:
            f.close()
    except Exception as ex:
        logger.dev_log('copy_zoomstate::', str(ex))


def apply_zoomstate(sender, args):
    """ViewActivated -> restore zoom corners, applying offset."""
    try:
        if not (script.get_envvar(SYNC_VIEW_ENV_VAR)
                and isinstance(args.CurrentActiveView, SUPPORTED_VIEW_TYPES)):
            return

        event_uidoc = sender.ActiveUIDocument
        event_doc = sender.ActiveUIDocument.Document

        current_ui_view = None
        for uiv in event_uidoc.GetOpenUIViews():
            if uiv.ViewId == args.CurrentActiveView.Id:
                current_ui_view = uiv
        if not current_ui_view:
            return

        datafile = get_datafile(event_doc)
        if not op.exists(datafile):
            return

        f = open(datafile, 'rb')
        try:
            saved_type = pl.load(f)
            if saved_type != type(args.CurrentActiveView).__name__:
                raise Exception()
            source_view_id = pl.load(f)
            vc1, vc2 = pl.load(f)
            if isinstance(args.CurrentActiveView, DB.View3D):
                if args.CurrentActiveView.IsLocked:
                    raise Exception()
                vo = pl.load(f)
                args.CurrentActiveView.SetOrientation(vo.deserialize())
            elif isinstance(args.CurrentActiveView, DB.ViewSection):
                sd = pl.load(f)
                angle = sd.deserialize().AngleTo(
                    args.CurrentActiveView.ViewDirection)
                if not is_close(angle, math.pi) and not is_close(angle, 0):
                    raise Exception('View directions do not match')
        except Exception as ex:
            logger.dev_log('apply_zoomstate::load', str(ex))
        else:
            corner1 = vc1.deserialize()
            corner2 = vc2.deserialize()

            offset, master_id = load_offset()
            if offset is not None and master_id is not None:
                target_id = get_id_value(args.CurrentActiveView.Id)
                if source_view_id == master_id \
                        and target_id != master_id:
                    corner1 = corner1.Add(offset)
                    corner2 = corner2.Add(offset)
                elif source_view_id != master_id \
                        and target_id == master_id:
                    corner1 = corner1.Subtract(offset)
                    corner2 = corner2.Subtract(offset)

            current_ui_view.ZoomAndCenterRectangle(corner1, corner2)
        finally:
            f.close()
    except Exception as ex:
        logger.dev_log('apply_zoomstate::', str(ex))


# -------------------------------------------------------------------
# Shift-Click: pick reference points
# -------------------------------------------------------------------

def setup_offset():
    from pyrevit import forms

    pending = script.get_envvar(MASTER_POINT_ENV_VAR)

    if not pending:
        try:
            pt = revit.uidoc.Selection.PickPoint(
                'Pick the MASTER reference point in this view')
        except Exception:
            return

        vid = get_id_value(revit.uidoc.ActiveView.Id)
        script.set_envvar(
            MASTER_POINT_ENV_VAR,
            '{},{},{},{}'.format(pt.X, pt.Y, pt.Z, vid))

        forms.alert(
            'Master point saved.\n\n'
            'Now switch to the secondary view and\n'
            'Shift-Click again to pick the matching point.',
            title='Sync Views - Step 1 of 2')
    else:
        try:
            pt = revit.uidoc.Selection.PickPoint(
                'Pick the SECONDARY reference point in this view')
        except Exception:
            script.set_envvar(MASTER_POINT_ENV_VAR, '')
            return

        parts = pending.split(',')
        mx, my, mz = float(parts[0]), float(parts[1]), float(parts[2])
        master_vid = int(parts[3])

        dx = pt.X - mx
        dy = pt.Y - my
        dz = pt.Z - mz

        save_offset(dx, dy, dz, master_vid)
        script.set_envvar(MASTER_POINT_ENV_VAR, '')

        forms.alert(
            'Offset saved!\n\n'
            'dX = {:.1f} mm\n'
            'dY = {:.1f} mm\n'
            'dZ = {:.1f} mm\n\n'
            'Click the button normally to toggle sync.'.format(
                dx * 304.8, dy * 304.8, dz * 304.8),
            title='Sync Views - Setup Complete')


# -------------------------------------------------------------------
# Normal Click: toggle sync
# -------------------------------------------------------------------

def toggle_state():
    from pyrevit import forms
    new_state = not script.get_envvar(SYNC_VIEW_ENV_VAR)

    # If the user is trying to turn sync ON, make sure an offset exists first.
    if new_state:
        offset, master_id = load_offset()
        if offset is None:
            forms.alert(
                'No reference points are set.\n\n'
                'You must pick reference points before enabling sync.\n'
                'The setup wizard will start now.\n\n'
                'Step 1: Click OK, then pick the MASTER reference point.',
                title='Sync Views - Setup Required')
            setup_offset()
            return  # do not toggle ON yet; user must click again after setup

        try:
            datafile = get_datafile(revit.doc)
            if op.exists(datafile):
                os.remove(datafile)
        except Exception:
            pass

    script.set_envvar(SYNC_VIEW_ENV_VAR, new_state)
    script.toggle_icon(new_state)


# -------------------------------------------------------------------
# pyRevit smartbutton init
# -------------------------------------------------------------------

#pylint: disable=unused-argument
def __selfinit__(script_cmp, ui_button_cmp, __rvt__):
    try:
        __rvt__.ViewActivating += \
            framework.EventHandler[
                UI.Events.ViewActivatingEventArgs](copy_zoomstate)
        __rvt__.ViewActivated += \
            framework.EventHandler[
                UI.Events.ViewActivatedEventArgs](apply_zoomstate)
        return True
    except Exception:
        return False


# -------------------------------------------------------------------
# Entry point
# -------------------------------------------------------------------

if __name__ == '__main__':
    if _is_shift_down():
        setup_offset()
    else:
        toggle_state()
