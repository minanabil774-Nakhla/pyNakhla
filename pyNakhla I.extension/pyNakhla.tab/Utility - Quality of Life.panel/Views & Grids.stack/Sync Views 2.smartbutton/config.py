# -*- coding: utf-8 -*-
"""Config: view or clear the stored reference-point offset."""
#pylint: disable=import-error,invalid-name,broad-except
import os
import os.path as op
import json
from pyrevit import forms, script


def _offset_filepath():
    return script.get_data_file('sync_view_ref_offset', 'json')


filepath = _offset_filepath()
if op.exists(filepath):
    try:
        f = open(filepath, 'r')
        try:
            data = json.load(f)
        finally:
            f.close()
        info = (
            'Current offset:\n\n'
            'dX = {:.1f} mm\n'
            'dY = {:.1f} mm\n'
            'dZ = {:.1f} mm\n'
            'Master View ID = {}\n\n'
            'Do you want to CLEAR the offset?'.format(
                data.get('dx', 0) * 304.8, data.get('dy', 0) * 304.8,
                data.get('dz', 0) * 304.8, data.get('master_view_id', '?')))
        if forms.alert(info, yes=True, no=True, title='Sync Views - Offset'):
            os.remove(filepath)
            forms.alert('Offset cleared.', title='Sync Views')
    except Exception:
        forms.alert('Could not read offset file.', title='Sync Views')
else:
    forms.alert(
        'No offset is stored.\n\n'
        'Shift-Click the button to set up reference points.',
        title='Sync Views')
