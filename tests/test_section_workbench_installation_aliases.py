"""Existing exposed-pipe aliases must not turn into buried pipes on editing."""
from copy import deepcopy
import pytest
from PySide6.QtWidgets import QDialog

from app_渠系计算前端.earthwork.workbench_parameters import AssetParameterDialog
from 土石方计算.services.unburied_preview import is_unburied_pipe
from test_section_workbench_ui import ui,inputs


@pytest.mark.parametrize('mode',['above_ground','open','exposed','elevated'])
def test_parameter_roundtrip_keeps_exposed_aliases_outside_earthwork_scope(ui,mode):
    app,_,_,warnings=ui
    asset=inputs(pipe=True)['networks'][0]['assets'][0]
    asset['construction']['installation_mode']=mode
    asset['original_fields']={'actual_installation_mode':mode}
    original=deepcopy(asset['original_fields'])
    dialog=AssetParameterDialog(asset)
    try:
        expected='elevated' if mode=='elevated' else 'exposed'
        assert dialog.combos['construction.installation_mode'].currentData()==expected
        dialog.fields['construction.bedding_thickness'].setText('0.3')
        dialog.accept()
        assert dialog.result()==QDialog.Accepted,warnings
        assert dialog.asset['construction']['installation_mode']==expected
        assert is_unburied_pipe(dialog.asset)
        assert dialog.asset['original_fields']==original
        assert asset['construction']['installation_mode']==mode
    finally:
        dialog.close();dialog.deleteLater();app.processEvents()


def test_unknown_installation_is_shown_for_confirmation(ui):
    app,_,_,_=ui
    asset=inputs(pipe=True)['networks'][0]['assets'][0]
    asset['construction']['installation_mode']='unrecognized_source_mode'
    dialog=AssetParameterDialog(asset)
    try:
        assert dialog.combos['construction.installation_mode'].currentData() is None
        assert '待确认' in dialog.combos['construction.installation_mode'].currentText()
    finally:
        dialog.close();dialog.deleteLater();app.processEvents()


def test_changing_to_exposed_pipe_uses_structure_preview_without_a_burial_confirmation(ui,monkeypatch):
    app,create,_,warnings=ui
    panel=create();panel._inputs=inputs(pipe=True);asset=panel._inputs['networks'][0]['assets'][0]
    asset['construction'].update(burial_mode='cover_depth',cover_depth=3.)
    asset['cover_preview_confirmed']=False
    panel._refresh_assets();panel.table.selectRow(0)
    previews=[];generated=[]
    monkeypatch.setattr(panel,'preview_selected',lambda:previews.append(True))
    monkeypatch.setattr(panel,'generate_cover',lambda:generated.append(True))
    def edit(dialog):
        box=dialog.combos['construction.installation_mode'];box.setCurrentIndex(box.findData('exposed'))
        dialog.accept();return dialog.result()
    monkeypatch.setattr(AssetParameterDialog,'exec',edit)
    panel.edit_parameters();app.processEvents()
    assert not warnings
    assert is_unburied_pipe(panel.selected_asset()[1])
    assert previews==[True] and not generated
    panel._validate_cover_confirmations(panel._inputs,panel._cover_request())
