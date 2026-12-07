"""Check drawing-derived dimensions from the actual segment and drawing-board entry points."""
import math
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from app_渠系计算前端.earthwork.engineering_drawings_dialog import ConstructionSectionWorkspace
from app_渠系计算前端.earthwork.pipe_special_segments import PipeSpecialSegmentsWidget
from test_default_section_schemes import source
from test_dedicated_structure_quantities import inputs as structure_inputs
from test_special_pipe_materials import base, group, quantity
from 土石方计算.services.pipe_special_segments import segment_records


WIDTH = "construction.foundation_replacement_width"
SLOPE = "construction.foundation_replacement.side_slope"


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def dn700():
    value = source()
    part = value["networks"][0]["assets"][0]
    part["section"].update(nominal_diameter_m=.7, inner_diameter=.65, hydraulic_inner_diameter_m=.65,
                           outer_diameter=.7, wall_thickness=.025)
    controls = {"working_space_left": .65, "working_space_right": .85,
                "excavation_slope_left": .5, "excavation_slope_right": .5}
    part["construction"].update(controls)
    part["parameter_sources"] = {"construction." + key: "用户覆盖：本段设计" for key in controls}
    return value


@pytest.mark.parametrize("mode", ["station", "length", "ratio"])
def test_c_replacement_computes_from_adopted_segment_without_opening_form(app, mode):
    value = dn700()
    g = group(value)
    widget = PipeSpecialSegmentsWidget()
    widget.set_context(value, g["route_id"], g["asset_id"])
    widget.open_add()
    widget._choose_mode(mode)
    widget.schemes.setCurrentIndex(widget.schemes.findData("tzk_pipe_c"))
    if mode == "station":
        widget.edits["start"].setText("5")
        widget.edits["end"].setText("15")
    else:
        widget.edits[mode].setText("20" if mode == "ratio" else "10")
    assert "待填写" not in widget.parameter_summary.text()
    assert widget.save(), widget.error.text()
    result = base(widget._inputs)
    seat = .7 * math.sin(math.radians(60)) + 2 * .2
    area = (seat + .65 + .85 - .5 * .6) * .6
    assert quantity(result, "foundation_replacement") == pytest.approx(10. * area)
    widget.close()


@pytest.mark.parametrize("mode, scope", [
    ("station", {"start": "5", "end": "15"}),
    ("length", {"length": "10"}),
    ("ratio", {"ratio": "20"}),
])
def test_new_pipe_paddy_prefills_editable_replacement_slope(app, mode, scope):
    value = dn700()
    pipe_group = group(value)
    widget = PipeSpecialSegmentsWidget()
    widget.set_context(value, pipe_group["route_id"], pipe_group["asset_id"])
    widget.open_add()
    widget._choose_mode(mode)
    widget.schemes.setCurrentIndex(widget.schemes.findData("tzk_pipe_paddy"))
    slope = widget._inline_editor.fields[SLOPE]
    assert slope.text() == "1" and not slope.isReadOnly()
    assert not widget._inline_editor.has_changes()
    for field, text in scope.items():
        widget.edits[field].setText(text)
    assert widget.save(), widget.error.text()
    record, = segment_records(group(widget._inputs))
    assert record["overrides"][SLOPE] == 1

    widget.table.selectRow(0)
    widget._edit()
    widget._inline_editor.fields[SLOPE].setText("0")
    assert widget.save(), widget.error.text()
    widget.table.selectRow(0)
    widget._edit()
    assert float(widget._inline_editor.fields[SLOPE].text()) == 0
    widget.close()


def test_board_partial_c_geometry_and_display_precision_do_not_create_overrides(app):
    initial = dn700()
    part = initial["networks"][0]["assets"][0]
    part["construction"]["excavation_slope_right"] = 1.
    board = ConstructionSectionWorkspace(inputs=initial)
    try:
        board.materials_widget.select_mode("station")
        board.scheme_list.setCurrentRow(next(i for i,s in enumerate(board._visible_schemes)
                                             if s["scheme_id"] == "tzk_pipe_c"))
        width = board._parameter_edits[WIDTH]
        assert float(width.text()) == pytest.approx(.7 * math.sin(math.radians(60)) + .4 + 1.5)
        assert board._parameter_edits[SLOPE].text() == ""
        assert WIDTH not in board._collect_overrides()
        control = board._replacement_rows[SLOPE]
        if control.edit.isReadOnly():
            control.action.click()
        control.edit.setText("0.25")
        assert board._collect_overrides()[SLOPE] == .25
        assert WIDTH not in board._collect_overrides()
    finally:
        board.close()
        board.runner.wait(3000)
        board.deleteLater()
        app.processEvents()


def test_special_segment_entry_points_to_only_missing_slope(app):
    value = dn700()
    value["networks"][0]["assets"][0]["construction"]["excavation_slope_right"] = 1.
    g = group(value)
    widget = PipeSpecialSegmentsWidget()
    widget.set_context(value, g["route_id"], g["asset_id"])
    widget.open_add()
    widget.schemes.setCurrentIndex(widget.schemes.findData("tzk_pipe_c"))
    assert "换填收坡" in widget.parameter_summary.toolTip()
    assert "换填上宽" not in widget.parameter_summary.text()
    dialog = widget._inline_editor
    assert dialog.fields[SLOPE].text() == ""
    assert dialog.view.geometry_model.structure.get("outer") is not None
    assert dialog.fields[WIDTH].isReadOnly()
    dialog.reject()
    assert not widget._applicable_overrides()
    widget.close()


def test_board_parametric_c_section_tracks_draft_and_locates_working_space(app):
    from copy import deepcopy

    value = dn700()
    board = ConstructionSectionWorkspace(inputs=value)
    try:
        board.materials_widget.select_mode("station")
        adopted = deepcopy(board.updated_inputs["networks"][0]["assets"])
        previous_change_state = board.has_changes
        board.scheme_list.setCurrentRow(next(i for i, scheme in enumerate(board._visible_schemes)
                                             if scheme["scheme_id"] == "tzk_pipe_c"))
        board.view_mode.setCurrentIndex(board.view_mode.findData("model"))
        board._start_preview()
        assert board.preview_stack.currentWidget() is board.model_view
        assert "地形" not in board.view_status.text()
        path = "construction.working_space_left"
        before = board.model_view.geometry_model
        left, right, _ = before.work_spaces["left"]
        assert abs(right-left) == pytest.approx(.65)
        board.model_view.parameterRequested.emit(path)
        assert board.parameters_toggle.isChecked()
        edit = board._parameter_edits[path]
        edit.setText("1.25")
        board._parameter_changed(path)
        board._start_preview()
        current = board.model_view.geometry_model
        left, right, _ = current.work_spaces["left"]
        assert abs(right-left) == pytest.approx(1.25)
        assert value["networks"][0]["assets"][0]["construction"]["working_space_left"] == .65
        assert board.updated_inputs["networks"][0]["assets"] == adopted
        assert board.has_changes == previous_change_state
        board.view_mode.setCurrentIndex(board.view_mode.findData("source"))
        assert board.preview_stack.currentWidget() is board.preview and board.preview.source_path
    finally:
        board.close()
        board.runner.wait(3000)
        board.deleteLater()
        app.processEvents()


def test_board_box_paddy_uses_box_walls_and_rectangular_foundation(app):
    data = structure_inputs("rectangular_culvert", {"inner_width": 1.5, "inner_height": 1.2}, z=3., kind="culvert")
    board = ConstructionSectionWorkspace(inputs=data)
    try:
        board.scheme_list.setCurrentRow(next(i for i, s in enumerate(board._visible_schemes)
                                             if s["scheme_id"] == "tzk_box_paddy"))
        board.start_edit.setText("0")
        board.end_edit.setText("10")
        assert float(board._parameter_edits[WIDTH].text()) == pytest.approx(1.5 + .4 + .4 + .5 + .5)
        assert float(board._parameter_edits[SLOPE].text()) == 0.
        assert "管座" not in board._replacement_rows[WIDTH].basis.text()
        assert {WIDTH, SLOPE}.isdisjoint(board._collect_overrides())
        updated = board._application_inputs()
        assert quantity(base(updated), "foundation_replacement") == pytest.approx(3.3 * .6 * 10)
    finally:
        board.close()
        board.runner.wait(3000)
        board.deleteLater()
        app.processEvents()


def test_board_updates_all_faces_from_drawing_b1_and_preserves_split_work_spaces(app):
    board = ConstructionSectionWorkspace(inputs=dn700())
    try:
        board.materials_widget.select_mode("station")
        board.scheme_list.setCurrentRow(next(i for i, s in enumerate(board._visible_schemes)
                                             if s["scheme_id"] == "tzk_pipe_d"))
        board.start_edit.setText("5")
        board.end_edit.setText("15")
        spaces, enclosure = board._shared_dimensions
        assert spaces.separate.isChecked()
        assert not enclosure.separate.isChecked()
        enclosure.value.setText("0.42")
        part = next(a for a in board._application_inputs()["networks"][0]["assets"] if a["station_start"] == 5.)
        c = part["construction"]
        assert [c["encasement"][key + "_thickness"] for key in ("side", "top", "bottom")] == [.42] * 3
        assert (c["working_space_left"], c["working_space_right"]) == (.65, .85)
    finally:
        board.close()
        board.runner.wait(3000)
        board.deleteLater()
        app.processEvents()
