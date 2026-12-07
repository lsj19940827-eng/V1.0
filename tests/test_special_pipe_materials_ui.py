"""Native Qt adoption boundaries for unlocated special pipe materials."""
from copy import deepcopy
import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt, QTimer, QPoint, QRect
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QLineEdit
from PySide6.QtGui import QFont

from app_渠系计算前端.earthwork.workbench_panel import serialize_inputs
from tests.workspace_history_host import undo_project, workspace_with_history
from 土石方计算.services.section_scheme_catalog import load_section_schemes
from 土石方计算.services.section_scheme_bindings import apply_section_scheme
from 土石方计算.services.special_pipe_materials import list_special_material_groups, apply_length_materials
from test_default_section_schemes import source as _raw_source


def source():
    value = _raw_source()
    for network in value["networks"]:
        if hasattr(network.get("alignment"), "to_dict"):
            network["alignment"] = network["alignment"].to_dict()
    return value


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def dialog(app):
    board = workspace_with_history(inputs=source())
    board.show()
    app.processEvents()
    yield board
    board.close()
    board.runner.wait(3000)
    board.deleteLater()
    app.processEvents()


def _add_road(widget, length="10"):
    widget.add_row()
    row = widget.table.rowCount()-1
    combo = widget.table.cellWidget(row,0)
    combo.setCurrentIndex(combo.findData("tzk_pipe_d"))
    widget.table.cellWidget(row,1).setText(length)
    return row


def test_new_group_default_length_with_both_obvious_entries(dialog):
    widget = dialog.materials_widget
    assert widget.group() and widget.current_mode() == "length"
    assert widget.length_button.isVisible() and widget.station_button.isVisible()
    assert "推荐" in widget.length_button.text()
    assert "选一种即可" in widget.choice_hint.text() and "无需重复填写" in widget.choice_hint.text()
    assert "土方依据" in widget.basis_label.text()
    assert not dialog.main_splitter.isVisible()
    assert not widget.has_pending_draft() and not dialog.has_pending_draft()


def test_length_apply_isolated_from_soil_and_undo_restores(dialog):
    widget = dialog.materials_widget
    before = deepcopy(dialog.updated_inputs)
    _add_road(widget)
    assert widget.has_pending_draft() and dialog.has_pending_draft()
    assert widget.apply_button.isEnabled(), widget.status_label.text()
    assert dialog.updated_inputs == before
    emitted=[]
    dialog.inputs_applied.connect(emitted.append)
    QTest.mouseClick(widget.apply_button, Qt.LeftButton)
    assert dialog.updated_inputs["networks"] == before["networks"]
    assert dialog.updated_inputs["special_pipe_materials"]["groups"]
    assert emitted and dialog.has_changes
    assert not dialog.has_pending_draft()
    assert "土方依据保留" in dialog.notice.text()
    undo_project(dialog)
    assert serialize_inputs(dialog.updated_inputs) == serialize_inputs(before)


def test_mode_draft_does_not_apply_and_rows_survive_switching(dialog):
    widget = dialog.materials_widget
    original=deepcopy(dialog.updated_inputs)
    _add_road(widget," 12.5 ")
    widget.select_mode("station")
    assert dialog.main_splitter.isVisible()
    assert widget.length_button.isVisible() and widget.station_button.isVisible()
    widget.select_mode("length")
    assert widget.table.cellWidget(0,1).text() == " 12.5 "
    assert dialog.updated_inputs == original
    dialog.discard_pending_draft()
    assert not dialog.has_pending_draft()
    assert dialog.materials_widget.table.rowCount() == 0


def test_invalid_and_excess_length_block_apply_without_changing_inputs(dialog):
    widget=dialog.materials_widget
    original=deepcopy(dialog.updated_inputs)
    _add_road(widget,"1000")
    assert not widget.apply_button.isEnabled()
    assert "超过" in widget.status_label.text()
    widget.apply()
    assert dialog.updated_inputs == original
    widget.table.cellWidget(0,1).setText("abc")
    assert not widget.apply_button.isEnabled() and "米数" in widget.status_label.text()
    assert dialog.has_pending_draft()


def test_unfinished_length_draft_saved_reopened_without_adoption(dialog,app):
    widget=dialog.materials_widget
    _add_road(widget," 1e ")
    state=json.loads(json.dumps(dialog.export_workspace_state(),ensure_ascii=False))
    original=deepcopy(dialog.updated_inputs)
    restored=workspace_with_history(inputs=original)
    try:
        assert restored.restore_workspace_state(state)
        assert restored.materials_widget.table.cellWidget(0,1).text()==" 1e "
        assert restored.has_pending_draft()
        assert restored.updated_inputs == original
        assert not restored.materials_widget.apply_button.isEnabled()
    finally:
        restored.close();restored.runner.wait(3000);restored.deleteLater();app.processEvents()


def test_existing_station_configuration_kept_and_imported_as_length_draft(app):
    initial=source()
    scheme=next(s for s in load_section_schemes() if s["scheme_id"]=="tzk_pipe_d")
    initial=apply_section_scheme(initial,route_id="route",asset_id="pipe",scheme=scheme,
        station_start=10.,station_end=20.,overrides={
            "construction.encasement.side_thickness":.3,
            "construction.encasement.bottom_thickness":.3,
            "construction.encasement.top_thickness":.3})
    board=workspace_with_history(inputs=initial)
    board.show();app.processEvents()
    try:
        widget=board.materials_widget
        assert widget.current_mode()=="station"
        assert "已有桩号特殊构造" in widget.basis_label.text()
        soil=deepcopy(board.updated_inputs["networks"])
        widget.select_mode("length")
        assert widget.table.rowCount()==1
        assert float(widget.table.cellWidget(0,1).text())==pytest.approx(10.)
        assert widget.apply_button.isEnabled(),widget.status_label.text()
        widget.apply()
        assert serialize_inputs({"networks":board.updated_inputs["networks"]})==serialize_inputs({"networks":soil})
        groups=list_special_material_groups(board.updated_inputs)
        assert all(group["mode"]=="length" for group in groups)
        assert "已有桩号特殊构造" in board.materials_widget.basis_label.text()
        widget=board.materials_widget
        widget.table.setCurrentCell(0,1)
        widget.remove_selected_row();widget.apply()
        widget=board.materials_widget
        assert widget.table.rowCount()==0
        widget.select_mode("station");widget.apply()
        widget=board.materials_widget
        widget.select_mode("length")
        assert widget.table.rowCount()==0, "已明确清空的长度配置不应从土方桩号自动重新填回"
        assert serialize_inputs({"networks":board.updated_inputs["networks"]})==serialize_inputs({"networks":soil})
    finally:
        board.close();board.runner.wait(3000);board.deleteLater();app.processEvents()


def test_paddy_requires_real_replacement_geometry_and_does_not_override_pipe(dialog,app):
    widget=dialog.materials_widget
    _add_road(widget)
    combo=widget.table.cellWidget(0,0)
    combo.setCurrentIndex(combo.findData("tzk_pipe_paddy"))
    assert not widget.apply_button.isEnabled()
    assert "换填" in widget.status_label.text()
    def fill_parameters():
        editor=QApplication.activeModalWidget()
        assert isinstance(editor,QDialog)
        from app_渠系计算前端.earthwork.section_scheme_view import DrawingPreview
        preview=editor.findChild(DrawingPreview)
        assert preview is not None
        preview.fit_to_window()
        fitted=preview.mapFromScene(preview.sceneRect()).boundingRect()
        assert preview.viewport().rect().contains(fitted), (fitted,preview.viewport().rect())
        edits={edit.property("parameter_path"):edit for edit in editor.findChildren(QLineEdit)
               if edit.property("parameter_path")}
        assert edits["section.outer_diameter"].isReadOnly()
        edits["construction.foundation_replacement_width"].setText("3")
        edits["construction.foundation_replacement.side_slope"].setText("0.2")
        buttons=editor.findChild(QDialogButtonBox)
        QTest.mouseClick(buttons.button(QDialogButtonBox.Save),Qt.LeftButton)
    QTimer.singleShot(50,fill_parameters)
    widget.edit_parameters(0)
    assert widget.apply_button.isEnabled(),widget.status_label.text()
    assert all(not path.startswith("section.") for path in widget._state()["rows"][0]["overrides"])
    soil=deepcopy(dialog.updated_inputs["networks"])
    widget.apply()
    assert dialog.updated_inputs["networks"]==soil
    widget=dialog.materials_widget
    combo=widget.table.cellWidget(0,0)
    combo.setCurrentIndex(combo.findData("tzk_pipe_d"))
    assert widget.apply_button.isEnabled(),widget.status_label.text()
    widget.apply()
    saved=next(iter(dialog.updated_inputs["special_pipe_materials"]["groups"].values()))
    assert saved["rows"][0]["scheme_id"]=="tzk_pipe_d"
    assert dialog.updated_inputs["networks"]==soil


def test_switching_spec_groups_keeps_other_draft_and_blocks_finish(app):
    data=source()
    first=data["networks"][0]["assets"][0]
    first["station_end"]=25.
    first["design_profile"]["elements"][0]["station_end"]=25.
    second=deepcopy(first)
    second.update(asset_id="pipe-b",parent_asset_id="pipe",station_start=25.,station_end=50.)
    first["parent_asset_id"]="pipe"
    second["section"].update(inner_diameter=1.5,outer_diameter=1.7)
    second["design_profile"]["elements"][0].update(station_start=25.,station_end=50.)
    data["networks"][0]["assets"].append(second)
    board=workspace_with_history(inputs=data)
    board.show();app.processEvents()
    try:
        widget=board.materials_widget
        assert widget.group_choice.count()==2
        _add_road(widget,"bad")
        widget.group_choice.setCurrentIndex(1)
        assert widget.table.rowCount()==0
        assert widget.has_pending_draft() and board.has_pending_draft()
        assert not widget.apply_button.isEnabled()
        widget.group_choice.setCurrentIndex(0)
        assert widget.table.cellWidget(0,1).text()=="bad"
    finally:
        board.close();board.runner.wait(3000);board.deleteLater();app.processEvents()


def test_apply_station_keeps_inactive_length_text_without_blocking_station(dialog):
    widget=dialog.materials_widget
    _add_road(widget,"unfinished")
    widget.select_mode("station")
    assert widget.apply_button.isEnabled()
    widget.apply()
    widget=dialog.materials_widget
    assert widget.current_mode()=="station"
    assert not dialog.has_pending_draft()
    widget.select_mode("length")
    assert widget.table.cellWidget(0,1).text()=="unfinished"
    assert dialog.has_pending_draft() and not widget.apply_button.isEnabled()


def test_real_pipe_compact_embedded_both_entries_and_actions_fit(app):
    prior_font=app.font()
    app.setFont(QFont("Microsoft YaHei",9))
    board=workspace_with_history(inputs=source())
    board.resize(1100,600);board.show();app.processEvents()
    try:
        widget=board.materials_widget
        for mode in ("length","station"):
            widget.select_mode(mode);app.processEvents()
            assert board.minimumSizeHint().height()<=600
            controls=[widget.length_button,widget.station_button,widget.apply_button,board.done_button]
            controls += [widget.table] if mode=="length" else [board.start_edit,board.end_edit,board.apply_button]
            for control in controls:
                assert control.isVisible()
                rect=QRect(control.mapTo(board,QPoint()),control.size())
                assert board.rect().contains(rect), (mode,rect,board.rect())
        assert widget.height()<=130
    finally:
        board.dispose_workspace();board.runner.wait(3000);board.deleteLater();app.processEvents()
        app.setFont(prior_font)


@pytest.mark.parametrize("removed",[False,True])
def test_invalid_material_settings_visible_recoverable_and_undo_preserves_soil(app,removed):
    data=source()
    group=list_special_material_groups(data)[0]
    data=apply_length_materials(data,group["group_id"],[{"scheme_id":"tzk_pipe_d","length_m":10.}])
    original_config=deepcopy(data["special_pipe_materials"]["groups"])
    if removed:
        data["networks"][0]["assets"]=[]
    else:
        data["networks"][0]["assets"][0]["section"].update(inner_diameter=1.5,outer_diameter=1.7)
    board=workspace_with_history(inputs=data)
    board.show();app.processEvents()
    try:
        widget=board.materials_widget
        soil=deepcopy(board.updated_inputs["networks"])
        assert widget.isVisible() and widget.invalid_panel.isVisible()
        assert widget.archive_button.isVisible()
        assert "route / pipe" in widget.invalid_notice.text()
        if removed:
            assert not widget.length_button.isVisible() and not widget.station_button.isVisible()
        QTest.mouseClick(widget.archive_button,Qt.LeftButton)
        assert serialize_inputs({"networks":board.updated_inputs["networks"]})==serialize_inputs({"networks":soil})
        config=board.updated_inputs["special_pipe_materials"]
        assert not config["groups"]
        assert config["archived_groups"][0]["configuration"]==next(iter(original_config.values()))
        assert not board.materials_widget.invalid_panel.isVisible()
        undo_project(board)
        assert board.updated_inputs["special_pipe_materials"]["groups"]==original_config
        assert serialize_inputs({"networks":board.updated_inputs["networks"]})==serialize_inputs({"networks":soil})
        assert board.materials_widget.invalid_panel.isVisible()
    finally:
        board.close();board.runner.wait(3000);board.deleteLater();app.processEvents()
