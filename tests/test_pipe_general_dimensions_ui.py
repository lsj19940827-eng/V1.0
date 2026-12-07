"""General pipe dimensions in the embedded and enlarged section forms."""
from copy import deepcopy

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QCheckBox, QDialog, QGraphicsSimpleTextItem, QLabel, QLineEdit

from app_渠系计算前端.earthwork.pipe_general_section import PipeGeneralSectionWidget
from test_section_workbench_ui import inputs, ui


DN = "section.nominal_diameter_m"
WALL = "section.construction_wall_thickness_m"
OUTSIDE = "section.outer_diameter"
MEMBERS = [("N", "A")]


def _nominal_inputs():
    value = inputs(pipe=True)
    asset = value["networks"][0]["assets"][0]
    asset["section"] = {
        "nominal_diameter_m": .7, "hydraulic_inner_diameter_m": .65, "inner_diameter": .65,
        "outer_diameter": .7, "earthwork_envelope_only": True,
    }
    return value, asset


def _field(parent, kind, path):
    return next(widget for widget in parent.findChildren(kind) if widget.property("parameter_path") == path)


def test_general_size_preview_applies_and_restores_millimetres(ui):
    app, _, _, _ = ui
    value, asset = _nominal_inputs()
    before = deepcopy(asset["section"])
    board = PipeGeneralSectionWidget()
    applied = []
    board.inputs_applied.connect(applied.append)
    try:
        board.set_context(value, MEMBERS)
        board.show()
        app.processEvents()
        assert board.cancel_button.isHidden()
        assert board.edits[DN].text() == "700"
        assert board.edits[WALL].text() == "0"
        output = board.edits[OUTSIDE]
        assert not output.text() and output.placeholderText() == "0.700"
        assert "自动推算" in board.edit_form.labelForField(output).text()
        for field, unit in (("working_space_left", "（m）"), ("excavation_slope_left", "（1:m）")):
            assert unit in board.edit_form.labelForField(board.edits["construction." + field]).text()
        assert board.focus_parameter("section.pipes[1].outer_diameter")
        assert output.hasFocus()

        board.edits[WALL].setText("10")
        assert not board.cancel_button.isHidden()
        assert output.placeholderText() == "0.720"
        assert board.comparison.model.geometry_model.structure["pipes"][0]["outer_diameter"] == pytest.approx(.72)
        assert asset["section"] == before
        assert board.first_unapplied_edit() == ("N", "A")

        board.edits[WALL].setText("-10")
        assert output.placeholderText() == "—"
        assert not board.save_button.isEnabled()
        board.edits[WALL].setText("10")
        draft = board.export_drafts()
        board.set_context({}, ())
        board.restore_drafts(draft)
        board.set_context(value, MEMBERS)
        assert board.edits[WALL].text() == "10"
        assert board.edits[OUTSIDE].placeholderText() == "0.720"

        board.save_button.click()
        section = applied[-1]["networks"][0]["assets"][0]["section"]
        assert section["hydraulic_inner_diameter_m"] == .65
        assert section["construction_wall_thickness_m"] == .01
        assert section["outer_diameter"] == pytest.approx(.72)
        board.set_context(applied[-1], MEMBERS)
        board.edits[WALL].setText("0")
        assert board.edits[OUTSIDE].placeholderText() == "0.700"
        board.save_button.click()
        assert applied[-1]["networks"][0]["assets"][0]["section"]["construction_wall_thickness_m"] == 0.
    finally:
        board.close()
        board.deleteLater()
        app.processEvents()


def test_enlarged_general_form_edits_dn_and_uses_same_preview(ui):
    app, _, _, _ = ui
    value, _ = _nominal_inputs()
    board = PipeGeneralSectionWidget()
    applied = []
    board.inputs_applied.connect(applied.append)
    try:
        board.set_context(value, MEMBERS)
        board.show()
        board.edits[WALL].setText("10")
        board.comparison.enlarge_button.click()
        app.processEvents()
        dialog = board.findChild(QDialog, "enlargedGeneralPipeSection")
        assert dialog is not None and dialog.isVisible()
        assert _field(dialog, QLineEdit, WALL).text() == "10"
        assert _field(dialog, QLineEdit, OUTSIDE).placeholderText() == "0.720"
        _field(dialog, QLineEdit, DN).setText("800")
        assert _field(dialog, QLineEdit, OUTSIDE).placeholderText() == "0.820"
        # With both windows open, a newer change in the main form must survive.
        board.edits[WALL].setText("12")
        dialog.save_parameters.click()
        assert dialog.isVisible() and not applied and "已修改" in dialog.message.text()
        board.edits[WALL].setText("10")
        dialog.save_parameters.click()
        section = applied[-1]["networks"][0]["assets"][0]["section"]
        assert section["nominal_diameter_m"] == .8
        assert section["outer_diameter"] == pytest.approx(.82)
        assert board.first_unapplied_edit() is None
    finally:
        board.close()
        board.deleteLater()
        app.processEvents()


def test_manual_outer_survives_dn_edit_and_returns_to_formula(ui):
    from PySide6.QtWidgets import QCheckBox
    app, _, _, _ = ui
    project, _ = _nominal_inputs()
    board = PipeGeneralSectionWidget()
    adopted = []
    board.inputs_applied.connect(adopted.append)
    try:
        board.set_context(project, MEMBERS)
        toggle = next(box for box in board.findChildren(QCheckBox) if box.text() == "手动指定外径")
        toggle.click()
        board.edits[OUTSIDE].setText(".86")
        board.edits[DN].setText("720")
        board.edits[WALL].setText("20")
        board.save_button.click()
        section = adopted[-1]["networks"][0]["assets"][0]["section"]
        assert section["manual_construction_outer_m"] == .86
        assert section["outer_diameter"] == .86
        board.set_context(adopted[-1], MEMBERS)
        board.edits[DN].setText("750")
        board.save_button.click()
        assert adopted[-1]["networks"][0]["assets"][0]["section"]["outer_diameter"] == .86
        board.set_context(adopted[-1], MEMBERS)
        toggle = next(box for box in board.findChildren(QCheckBox) if box.text() == "手动指定外径")
        toggle.click()
        board.save_button.click()
        section = adopted[-1]["networks"][0]["assets"][0]["section"]
        assert section["outer_diameter"] == pytest.approx(.79)
        assert section.get("manual_construction_outer_m") is None
    finally:
        board.close()
        board.deleteLater()
        app.processEvents()


def test_legacy_general_outside_draft_can_be_applied_or_discarded(ui):
    app, _, _, _ = ui
    value, asset = _nominal_inputs()
    asset["section"]["outer_diameter"] = .75
    board = PipeGeneralSectionWidget()
    applied = []
    board.inputs_applied.connect(applied.append)
    try:
        board.set_context(value, MEMBERS)
        key = board._key(board._group())
        assert float(board.edits[OUTSIDE].text()) == .75
        draft = {key: {"member": ["N", "A"], "members": [["N", "A"]], "values": {OUTSIDE: ".81"}}}
        board.restore_drafts(draft)
        board.set_context(value, MEMBERS)
        assert board.first_unapplied_edit() == ("N", "A")
        assert board.edits[OUTSIDE].text() == ".81"
        assert board.edits[OUTSIDE].placeholderText() == "0.810"

        board.cancel_button.click()
        assert float(board.edits[OUTSIDE].text()) == .75
        assert board.first_unapplied_edit() is None

        board.restore_drafts(draft)
        board.set_context(value, MEMBERS)
        board.save_button.click()
        assert applied[-1]["networks"][0]["assets"][0]["section"]["outer_diameter"] == pytest.approx(.81)
        assert board.first_unapplied_edit() is None
        board.set_context(applied[-1], MEMBERS)
        board.edits[OUTSIDE].clear()
        assert board.edits[OUTSIDE].placeholderText() == "0.700"
        board.save_button.click()
        assert applied[-1]["networks"][0]["assets"][0]["section"]["outer_diameter"] == pytest.approx(.7)
    finally:
        board.close()
        board.deleteLater()
        app.processEvents()


def test_parallel_pipe_sizes_use_separate_fields_and_previews(ui):
    app, _, _, _ = ui
    value, asset = _nominal_inputs()
    asset["section"]["pipes"] = [
        {**asset["section"]},
        {**asset["section"], "nominal_diameter_m": .9, "outer_diameter": .9},
    ]
    asset["section"].update(pipe_count=2, pipe_spacing=.5)
    first, second = "section.pipes[1]", "section.pipes[2]"
    wall, outside = WALL.removeprefix("section"), OUTSIDE.removeprefix("section")
    board = PipeGeneralSectionWidget()
    try:
        board.set_context(value, MEMBERS)
        board.edits[second + wall].setText("12.5")
        assert board.edits[first + outside].placeholderText() == "0.700"
        assert board.edits[second + outside].placeholderText() == "0.925"
        assert board.focus_parameter(second + outside)
    finally:
        board.close()
        board.deleteLater()
        app.processEvents()


def test_construction_diameter_preview_preserves_physical_pipe_wall(ui):
    app, _, _, _ = ui
    board = PipeGeneralSectionWidget()
    try:
        board.set_context(inputs(pipe=True), MEMBERS)
        view = board.comparison.model
        initial_area = view.geometry_model.structure["materials"]["pipe_wall"].area
        board.edits["section.pipes[1].construction_wall_thickness_m"].setText("150")
        assert board.edits["section.pipes[1].outer_diameter"].placeholderText() == "1.300"
        structure = view.geometry_model.structure
        assert structure["pipes"][0]["outer_diameter"] == pytest.approx(1.3)
        assert structure["materials"]["pipe_wall"].area == pytest.approx(initial_area)
        endpoints, label = view._details["section.pipes[1].wall_thickness"]
        center_x = structure["pipe_centers"][0][0]
        assert endpoints[1][0] - center_x == pytest.approx(.6)
        assert label == "壁厚 100 mm"
    finally:
        board.close()
        board.deleteLater()
        app.processEvents()


def test_one_general_spec_displays_all_affected_station_ranges(ui):
    app, _, _, _ = ui
    value, asset = _nominal_inputs()
    following = deepcopy(asset)
    following.update(asset_id="B", station_start=120., station_end=130.)
    value["networks"][0]["assets"].append(following)
    board = PipeGeneralSectionWidget()
    try:
        board.set_context(value, [("N", "A"), ("N", "B")], preferred_asset_id="B")
        assert board.scope.isHidden()
        assert not board.scope_summary.isHidden()
        assert "K0+100" in board.scope_summary.text() and "K0+130" in board.scope_summary.text()
    finally:
        board.close()
        board.deleteLater()
        app.processEvents()


def test_multi_pipe_and_completion_controls_show_applicable_inputs(ui):
    app, _, _, _ = ui
    value, _ = _nominal_inputs()
    board = PipeGeneralSectionWidget()
    applied = []
    board.inputs_applied.connect(applied.append)
    try:
        board.set_context(value, MEMBERS)
        board.show()
        app.processEvents()
        count = board.edits["section.pipe_count"]
        spacing = board.edits["section.pipe_spacing"]
        mode = board.edits["construction.target_mode"]
        fill = {
            "final_cover_depth": "2",
            "bank_top_width_left": ".6",
            "bank_top_width_right": "1.2",
            "bank_slope_left": "1.4",
            "bank_slope_right": "2",
        }
        note = next(label for label in board.findChildren(QLabel) if label.text() == "机械夯填厚度随地形计算")
        assert not count.isVisible() and not spacing.isVisible()
        assert mode.isVisible() and note.isVisible()
        assert all(not board.edits[f"construction.{key}"].isVisible() for key in fill)
        next(check for check in board.findChildren(QCheckBox) if check.text() == "多管并行").click()
        assert count.isVisible() and spacing.isVisible()
        count.setText("3")
        spacing.setText(".45，.75")
        mode.setCurrentIndex(mode.findData("cover_depth"))
        assert not note.isVisible()
        assert not board.save_button.isEnabled()
        symmetric = next(check for check in board.findChildren(QCheckBox) if check.text() == "左右对称")
        if symmetric.isChecked():
            symmetric.click()
        for key, text in fill.items():
            field = board.edits[f"construction.{key}"]
            assert field.isVisible()
            field.setText(text)
        mode.setCurrentIndex(mode.findData("restore_terrain"))
        assert note.isVisible()
        assert all(not board.edits[f"construction.{key}"].isVisible() for key in fill)
        mode.setCurrentIndex(mode.findData("cover_depth"))
        assert board.edits["construction.final_cover_depth"].text() == "2"
        assert board.save_button.isEnabled()
        board.save_button.click()
        asset = applied[-1]["networks"][0]["assets"][0]
        assert asset["section"]["pipe_count"] == 3
        assert asset["section"]["pipe_spacing"] == [.45, .75]
        assert asset["construction"]["target_mode"] == "cover_depth"
        assert {key: asset["construction"][key] for key in fill} == {key: float(text) for key, text in fill.items()}

        board.set_context(applied[-1], MEMBERS)
        board.comparison.enlarge_button.click()
        app.processEvents()
        dialog = board.findChild(QDialog, "enlargedGeneralPipeSection")
        path = "construction.bank_top_width_left"
        field = _field(dialog, QLineEdit, path)
        assert field.isVisible()
        view = dialog.view
        label = next(item for item in view.scene().items()
                     if isinstance(item, QGraphicsSimpleTextItem) and item.data(0) == path)
        QTest.mouseClick(view.viewport(), Qt.LeftButton, pos=view.mapFromScene(label.sceneBoundingRect().center()))
        assert field.isVisible() and field.hasFocus()
        dialog.reject()
    finally:
        board.close()
        board.deleteLater()
        app.processEvents()
