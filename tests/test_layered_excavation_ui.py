"""User-entered simplified geology survives the real parameter edit paths."""
from copy import deepcopy
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from app_渠系计算前端.earthwork.workbench_parameters import AssetParameterDialog, LAYERED_EXCAVATION_FIELDS
from app_渠系计算前端.earthwork.workbench_panel import SectionWorkbenchPanel, serialize_inputs, restore_inputs


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def warnings(monkeypatch):
    messages=[]
    from qfluentwidgets import InfoBar
    monkeypatch.setattr(InfoBar,"warning",lambda title, content, **kwargs: messages.append(content))
    return messages


def channel(identifier="a"):
    return {"asset_id":identifier,"name":"明渠"+identifier,"kind":"open_channel",
        "section_type":"rectangular_channel","station_start":0.,"station_end":100.,
        "section":{"inner_width":2.,"inner_height":2.,"wall_thickness_left":.2,
                   "wall_thickness_right":.2,"base_thickness":.2},
        "construction":{"excavation_slope_left":1.1,"excavation_slope_right":1.2}}


def set_layered(dialog,thickness="3.5"):
    dialog.layer_mode.setCurrentIndex(dialog.layer_mode.findData("surface_thickness"))
    values={"overburden_thickness":thickness,"overburden_slope_left":"1.5",
            "overburden_slope_right":"1.8","bedrock_slope_left":"0.5","bedrock_slope_right":"0.6"}
    for key,value in values.items():dialog.fields["construction."+key].setText(value)


def close(widget,app):
    if isinstance(widget,SectionWorkbenchPanel):widget.shutdown()
    widget.close();widget.deleteLater();app.processEvents()


def test_layer_mode_requires_user_values_and_reopens_with_vertical_thickness(app,warnings):
    original=channel();before=deepcopy(original);dialog=AssetParameterDialog(original)
    try:
        assert "原地面竖直下移厚度" in dialog.layer_mode.itemText(dialog.layer_mode.findData("surface_thickness"))
        assert all(dialog.fields["construction."+key].text()=="" for key in LAYERED_EXCAVATION_FIELDS[1:])
        assert not dialog.fields["construction.overburden_thickness"].isEnabled()
        dialog.layer_mode.setCurrentIndex(dialog.layer_mode.findData("surface_thickness"))
        dialog.accept()
        assert dialog.result()!=QDialog.Accepted and "须填写" in warnings[-1]
        set_layered(dialog)
        dialog.layer_link.click()
        dialog.accept()
        assert dialog.result()==QDialog.Accepted
        assert original==before
        construction=dialog.asset["construction"]
        assert construction["overburden_thickness"]==3.5
        assert construction["overburden_slope_right"]==construction["overburden_slope_left"]==1.5
        assert construction["bedrock_slope_right"]==construction["bedrock_slope_left"]==.5
        assert construction["excavation_slope_left"]==1.1  # The original single-slope draft is retained.
        assert "construction.overburden_thickness" in dialog.changed_fields
        saved=serialize_inputs({"networks":[{"assets":[dialog.asset]}],"pits":[]})
        restored=restore_inputs(saved)["networks"][0]["assets"][0]
        reopened=AssetParameterDialog(restored)
        try:
            assert reopened.layer_mode.currentData()=="surface_thickness"
            assert float(reopened.fields["construction.overburden_thickness"].text())==3.5
            assert not reopened.fields["construction.excavation_slope_left"].isEnabled()
            assert not reopened.stage_buttons["excavation_stages_left"].isEnabled()
        finally:close(reopened,app)
    finally:close(dialog,app)


def test_layer_mode_archives_and_restores_stages_after_reopening(app,warnings):
    asset=channel();stage=[{"height":2.,"slope":1.,"berm_width":.5}]
    asset["construction"]["excavation_stages_left"]=stage
    dialog=AssetParameterDialog(asset)
    try:
        set_layered(dialog)
        assert dialog.layer_mode.currentData()=="surface_thickness"
        dialog.accept()
        assert dialog.result()==QDialog.Accepted
        construction = dialog.asset["construction"]
        assert "excavation_stages_left" not in construction
        assert construction["saved_excavation_stages"]["excavation_stages_left"] == stage
        reopened = AssetParameterDialog(dialog.asset)
        try:
            reopened.layer_mode.setCurrentIndex(reopened.layer_mode.findData("none"))
            reopened.accept()
            assert reopened.asset["construction"]["excavation_stages_left"] == stage
            assert "saved_excavation_stages" not in reopened.asset["construction"]
        finally:close(reopened,app)
    finally:close(dialog,app)


@pytest.mark.parametrize("value",["-0.1","nan","inf"])
def test_layer_mode_rejects_invalid_vertical_thickness(app,warnings,value):
    dialog=AssetParameterDialog(channel())
    try:
        set_layered(dialog,value);dialog.accept()
        assert dialog.result()!=QDialog.Accepted and warnings
    finally:close(dialog,app)


def test_unburied_and_special_structures_cannot_enable_simplified_layers(app,warnings):
    asset=channel();asset["construction"].update(installation_mode="exposed")
    dialog=AssetParameterDialog(asset)
    try:
        assert not dialog.layer_mode.isEnabled()
        set_layered(dialog);dialog.accept()
        assert dialog.result()!=QDialog.Accepted and "不适用" in warnings[-1]
    finally:close(dialog,app)
    tunnel=channel();tunnel.update(kind="tunnel",section_type="circular_tunnel")
    tunnel["section"]={"inner_diameter":2.,"lining_thickness":.2}
    tunnel["construction"].update(excavation_layer_mode="surface_thickness")
    dialog=AssetParameterDialog(tunnel)
    try:
        assert not hasattr(dialog,"layer_mode")
        dialog.accept()
        assert dialog.result()!=QDialog.Accepted and "不适用" in warnings[-1]
    finally:close(dialog,app)


def make_panel(assets,monkeypatch):
    panel=SectionWorkbenchPanel()
    panel._inputs={"networks":[{"network_id":"n","assets":assets}],"pits":[]}
    panel._refresh_assets();panel.table.selectRow(0)
    monkeypatch.setattr(panel,"preview_selected",lambda:None)
    return panel


def test_full_line_copy_preserves_layer_fields_and_skips_tunnels(app,warnings,monkeypatch):
    tunnel={"asset_id":"tunnel","name":"隧洞","kind":"tunnel","section_type":"circular_tunnel",
            "station_start":100.,"station_end":200.,"section":{},"construction":{}}
    panel=make_panel([channel(),channel("b"),tunnel],monkeypatch)
    def edit(dialog):
        set_layered(dialog);dialog.scope.setCurrentIndex(dialog.scope.findData("all"));dialog.accept();return dialog.result()
    monkeypatch.setattr(AssetParameterDialog,"exec",edit)
    try:
        panel.edit_parameters()
        assets=panel._inputs["networks"][0]["assets"]
        assert all(assets[i]["construction"]["excavation_layer_mode"]=="surface_thickness" for i in (0,1))
        assert assets[1]["construction"]["bedrock_slope_right"]==.6
        assert not any(key in tunnel["construction"] for key in LAYERED_EXCAVATION_FIELDS)
        assert not panel._valid
        assert not warnings
    finally:close(panel,app)


def test_full_line_layer_copy_with_staged_recipient_is_atomic(app,warnings,monkeypatch):
    recipient=channel("b");recipient["construction"]["excavation_stages_right"]=[{"height":2.,"slope":1.,"berm_width":.5}]
    panel=make_panel([channel(),recipient],monkeypatch);before=deepcopy(panel._inputs)
    def edit(dialog):
        set_layered(dialog);dialog.scope.setCurrentIndex(dialog.scope.findData("all"));dialog.accept();return dialog.result()
    monkeypatch.setattr(AssetParameterDialog,"exec",edit)
    try:
        panel.edit_parameters()
        copied = panel._inputs["networks"][0]["assets"][1]["construction"]
        assert "excavation_stages_right" not in copied
        assert copied["saved_excavation_stages"]["excavation_stages_right"] == before["networks"][0]["assets"][1]["construction"]["excavation_stages_right"]
    finally:close(panel,app)


def test_range_edit_and_disabled_mode_keep_layer_draft(app,warnings,monkeypatch):
    panel=make_panel([channel()],monkeypatch)
    def edit(dialog):
        set_layered(dialog);dialog.start.setText("20");dialog.end.setText("60");dialog.accept();return dialog.result()
    monkeypatch.setattr(AssetParameterDialog,"exec",edit)
    try:
        panel.edit_parameters()
        assets=panel._inputs["networks"][0]["assets"]
        assert [(a["station_start"],a["station_end"]) for a in assets]==[(0.,20.),(20.,60.),(60.,100.)]
        assert assets[1]["construction"]["overburden_thickness"]==3.5
        assert "excavation_layer_mode" not in assets[0]["construction"]
        dialog=AssetParameterDialog(assets[1])
        try:
            dialog.layer_mode.setCurrentIndex(dialog.layer_mode.findData("none"));dialog.accept()
            assert dialog.result()==QDialog.Accepted
            assert dialog.asset["construction"]["excavation_layer_mode"]=="none"
            assert dialog.asset["construction"]["overburden_thickness"]==3.5
        finally:close(dialog,app)
        assert not warnings
    finally:close(panel,app)
