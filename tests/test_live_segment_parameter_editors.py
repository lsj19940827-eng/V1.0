"""Both segment workflows bind their real form to an unsaved local section."""
from copy import deepcopy

import pytest

from app_渠系计算前端.earthwork.pipe_special_segments import PipeSpecialSegmentsWidget
from app_渠系计算前端.earthwork.segment_parameter_dialog import LocatedSegmentParameters
from test_default_section_schemes import source
from test_special_pipe_materials import group, selected
from test_special_pipe_materials_ui import app
from 土石方计算.services.section_scheme_bindings import draft_section_scheme_fields


@pytest.mark.parametrize("mode", ["station", "length"])
@pytest.mark.parametrize("family", ["pipe", "siphon"])
def test_live_encasement_edits_navigate_and_cancel_without_claiming_a_drawing_override(mode, family, app):
    from PySide6.QtWidgets import QLabel

    initial = source()
    if family == "siphon":
        initial["networks"][0]["assets"][0].update(kind="siphon", section_type="circular_siphon")
    original = deepcopy(initial["networks"][0]["assets"])
    item = group(initial)
    board = PipeSpecialSegmentsWidget()
    board.set_context(initial, item["route_id"], item["asset_id"])
    board.open_add()
    board.modes[mode].click()
    board.schemes.setCurrentIndex(board.schemes.findData(f"tzk_{family}_d"))
    path = "construction.encasement.side_thickness"
    if family == "siphon":
        board._draft()["overrides"].update({
            f"construction.encasement.{side}_thickness": .35 for side in ("top", "side", "bottom")
        })
        board._refresh_parameters()
    initial_overrides = deepcopy(board._applicable_overrides())
    board.resize(920, 710)
    board.show()
    board.activateWindow()
    app.processEvents()
    dialog = board._inline_editor
    app.processEvents()
    view = dialog.view
    body = view.geometry_model.structure["component_regions"]["pipe_encasement"]["geometry"]
    view.parameterRequested.emit(path)
    assert dialog.fields[path].hasFocus()
    dialog.fields[path].setText(".52")
    app.processEvents()
    current = view.geometry_model.structure["component_regions"]["pipe_encasement"]["geometry"]
    assert current.bounds[3] - body.bounds[3] == pytest.approx(.52-.35)
    assert "section.pipes" not in dialog.fields
    assert "section.nominal_diameter_m" not in dialog.fields
    if mode == "length":
        assert set(dialog.fields) == {path}
    else:
        assert "section.outer_diameter" not in dialog.fields
        assert any(label.text() == "1.2 m" for label in dialog.findChildren(QLabel))
    dialog.reject()
    assert board._applicable_overrides() == initial_overrides
    restored = view.geometry_model.structure["component_regions"]["pipe_encasement"]["geometry"]
    assert restored.equals(body)
    assert initial["networks"][0]["assets"] == original
    board.close()


@pytest.mark.parametrize("family", ["pipe", "siphon"])
def test_missing_dn_uses_one_local_input_that_refreshes_drawing_dimensions(family, app):
    from PySide6.QtWidgets import QTableWidget

    initial = source()
    actual = initial["networks"][0]["assets"][0]
    actual["section"] = {"pipe_count": 1}
    if family == "siphon":
        actual.update(kind="siphon", section_type="circular_siphon")
    item = group(initial)
    board = PipeSpecialSegmentsWidget()
    try:
        board.set_context(initial, item["route_id"], item["asset_id"])
        board.open_add()
        board.schemes.setCurrentIndex(board.schemes.findData(f"tzk_{family}_d"))
        dialog = board._inline_editor
        assert dialog.findChild(QTableWidget) is None
        dn = dialog.fields["section.nominal_diameter_m"]
        assert not dn.text()
        dn.setText("700")
        app.processEvents()
        assert dialog.view.geometry_model.structure.get("outer") is not None
        assert "construction.encasement.side_thickness" in dialog.fields
        if family == "pipe":
            assert dialog.fields["construction.encasement.side_thickness"].text()
        dialog.reject()
        assert not board._applicable_overrides()
        assert actual["section"] == {"pipe_count": 1}
    finally:
        board.close()


def test_missing_replacement_slope_opens_live_and_secondary_settings_are_omitted(app):
    initial = source()
    item = group(initial)
    board = PipeSpecialSegmentsWidget()
    board.set_context(initial, item["route_id"], item["asset_id"])
    board.open_add()
    board.schemes.setCurrentIndex(board.schemes.findData("tzk_pipe_c"))
    board.resize(920, 710)
    board.show()
    board.activateWindow()
    app.processEvents()
    dialog = board._inline_editor
    app.processEvents()
    slope = "construction.foundation_replacement.side_slope"
    dialog.view.parameterRequested.emit(slope)
    control = dialog.replacement_dimensions[slope]
    assert not control.edit.text() and control.edit.hasFocus()
    assert "construction.bedding_grade" not in dialog.fields
    assert "construction.excavation_stages_left" not in dialog.fields
    control.edit.setText(".4")
    app.processEvents()
    assert "foundation_replacement" in dialog.view.geometry_model.structure["component_regions"]
    dialog.reject()
    assert not board._applicable_overrides()
    board.close()


def test_siphon_crossing_edits_gabion_geometry_in_the_compact_form(app, monkeypatch):
    from PySide6.QtWidgets import QPushButton
    from app_渠系计算前端.earthwork import engineering_drawings_dialog

    initial = source()
    initial["networks"][0]["assets"][0].update(kind="siphon", section_type="circular_siphon")
    item = group(initial)
    board = PipeSpecialSegmentsWidget()
    outline = [[3., 0.], [5., 0.], [5., 1.], [3., 1.]]
    edited = []

    def edit_outline(_, asset, path):
        assert asset["construction"]["pipe_seat"]["base_thickness"] == .2
        edited.append(path)
        return outline

    monkeypatch.setattr(engineering_drawings_dialog, "edit_section_profile", edit_outline)
    try:
        board.set_context(initial, item["route_id"], item["asset_id"])
        board.open_add()
        board.modes["length"].click()
        board.schemes.setCurrentIndex(board.schemes.findData("tzk_siphon_c"))
        dialog = board._inline_editor
        switch = next(button for button in dialog.findChildren(QPushButton)
                      if button.text() == "按起止桩号设置")
        board.edits["length"].setText("10")
        assert not switch.isEnabled()
        switch.click()
        assert board._draft()["mode"] == "length"
        board.edits["length"].clear()
        assert switch.isEnabled()
        dialog.fields["construction.pipe_seat.base_thickness"].setText(".2")
        dialog.fields["construction.pipe_seat.extension"].setText(".2")
        switch.click()
        assert board._draft()["mode"] == "station"
        dialog = board._inline_editor
        assert float(dialog.fields["construction.pipe_seat.base_thickness"].text()) == .2
        assert float(dialog.fields["construction.pipe_seat.extension"].text()) == .2
        dialog.gabion.click()
        dialog.review.setChecked(True)
        assert edited == ["section.gabion_profile"]
        assert dialog.view.geometry_model.structure["component_regions"]["gabion"]["geometry"].area == pytest.approx(2.)
        assert board.finish_inline_edit()
        board.edits["start"].setText("5")
        board.edits["end"].setText("15")
        assert board.save(), board.error.text()
        assert board._inputs["networks"][0]["assets"][1]["section"]["gabion_profile"] == outline
    finally:
        board.close()


def test_partial_uniform_encasement_reports_one_b1_and_accepts_the_known_size(app):
    from PySide6.QtWidgets import QGraphicsSimpleTextItem

    initial = source()
    initial["networks"][0]["assets"][0].update(kind="siphon", section_type="circular_siphon")
    item = group(initial)
    board = PipeSpecialSegmentsWidget()
    side = "construction.encasement.side_thickness"
    try:
        board.set_context(initial, item["route_id"], item["asset_id"])
        board.open_add()
        board.schemes.setCurrentIndex(board.schemes.findData("tzk_siphon_d"))
        board._draft()["overrides"][side] = .3
        board._refresh_parameters()
        assert "均匀包封厚度 b1" in board.parameter_summary.text()
        assert "等" not in board.parameter_summary.text()
        dialog = board._inline_editor
        labels = {label.text() for label in dialog.view.scene().items() if isinstance(label, QGraphicsSimpleTextItem)}
        assert {"待补 1 项", "均匀包封厚度 b1"} <= labels
        dialog.fields[side].setText("0.3")
        assert board.finish_inline_edit()
        board.edits["start"].setText("5")
        board.edits["end"].setText("15")
        assert board.save(), board.error.text()
        part = board._inputs["networks"][0]["assets"][1]
        shape = part["construction"]["encasement"]
        assert [shape[f"{face}_thickness"] for face in ("side", "top", "bottom")] == [.3] * 3
    finally:
        board.close()


def test_length_editor_exposes_working_widths_when_the_scheme_needs_missing_inputs(app):
    from app_渠系计算前端.earthwork.pipe_special_parameter_editor import PipeSpecialParameterEditor
    from 土石方计算.services.special_pipe_materials import draft_special_material_fields

    asset = source()["networks"][0]["assets"][0]
    asset.update(kind="siphon", section_type="circular_siphon")
    for side in ("left", "right"):
        asset["construction"].pop("working_space_" + side, None)
    scheme = selected("tzk_siphon_d")

    def resolve(values):
        return draft_special_material_fields(asset, scheme, values)

    candidate, _ = resolve({})
    dialog = PipeSpecialParameterEditor(candidate, scheme, set(scheme["required_fields"]), {}, resolve,
                                       None, located=False, title=scheme["title"], terrain_case=None)
    for side in ("left", "right"):
        field = dialog.fields["construction.working_space_" + side]
        assert not field.text()
        field.setText(".8")
    dialog.fields["construction.encasement.side_thickness"].setText(".3")
    assert dialog.save_parameters.isEnabled()
    dialog.accept()
    assert dialog.values["construction.working_space_left"] == .8
    assert dialog.values["construction.working_space_right"] == .8


def test_empty_single_pipe_prioritizes_dn_and_does_not_save_new_table_values_as_manual(app, monkeypatch):
    from PySide6.QtWidgets import QDialog, QMessageBox
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda parent, title, message: warnings.append(message))
    actual = source()["networks"][0]["assets"][0]
    actual["section"] = {"pipe_count": 1}
    for key in ("working_space_left", "working_space_right"):
        actual["construction"].pop(key, None)
    scheme = selected("tzk_pipe_c")
    candidate, _ = draft_section_scheme_fields(actual, scheme, {})
    candidate["section_scheme_binding"] = {"scheme_id": scheme["scheme_id"], "scheme_snapshot": scheme}
    required = set(scheme["required_fields"])
    dialog = LocatedSegmentParameters(candidate, scheme, required, required, "K", None, general=actual)
    try:
        dialog.show()
        app.processEvents()
        preview = dialog.parameter_preview
        assert preview.first_missing == "section.nominal_diameter_m"
        assert dialog.pipe_table.currentColumn() == 6 and dialog.pipe_table.hasFocus()
        assert "先填规格" in preview.pending_count.text()
        dialog.pipe_table.item(0, 6).setText("700")
        app.processEvents()
        assert preview.first_missing == "construction.foundation_replacement.side_slope"
        assert preview.pending_list.count() == 1
        assert float(dialog.fields["construction.working_space_left"].text()) == pytest.approx(.8)
        assert float(dialog.fields["construction.foundation_replacement_width"].text()) == pytest.approx(2.60621778, abs=1e-5)
        dialog.replacement_dimensions[preview.first_missing].edit.setText(".4")
        dialog.accept()
        assert dialog.result() == QDialog.Accepted, warnings
        changes = dialog.adopted_changes()
        assert changes["construction.foundation_replacement.side_slope"] == .4
        assert not ({"construction.working_space_left", "construction.working_space_right",
                     "construction.pipe_seat.extension", "construction.pipe_seat.base_thickness",
                     "construction.foundation_replacement_width"} & changes.keys())
    finally:
        dialog.close()


def test_second_pipe_can_remove_and_restore_the_shared_drawing_size(app):
    actual = source()["networks"][0]["assets"][0]
    actual["section"] = {"pipe_count": 2, "pipe_spacing": .35, "inner_diameter": .7,
                         "pipes": [{"inner_diameter": .7}, {"inner_diameter": .7}]}
    from 土石方计算.services.pipe_dimensions import mark_imported_pipe_diameter
    mark_imported_pipe_diameter(actual)
    scheme = selected("tzk_pipe_d")
    candidate, _ = draft_section_scheme_fields(actual, scheme, {})
    candidate["section_scheme_binding"] = {"scheme_id": scheme["scheme_id"], "scheme_snapshot": scheme}
    required = set(scheme["required_fields"])
    dialog = LocatedSegmentParameters(candidate, scheme, required, required, "K", None, general=actual)
    try:
        assert float(dialog.fields["construction.working_space_left"].text()) == .8
        dialog.pipe_table.item(1, 6).setText("350")
        app.processEvents()
        assert float(dialog.fields["construction.working_space_left"].text()) == .5
        assert dialog.parameter_preview.size_input is None
        dialog.pipe_table.item(1, 6).setText("700")
        app.processEvents()
        assert float(dialog.fields["construction.working_space_left"].text()) == .8
    finally:
        dialog.close()
