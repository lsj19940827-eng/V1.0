from copy import deepcopy
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QTabWidget

from app_渠系计算前端.earthwork.aqueduct_body_dialog import AqueductBodyDialog
from tests.workspace_history_host import undo_project, workspace_with_history


@pytest.fixture(scope="module")
def application():
    return QApplication.instance() or QApplication([])


def structure():
    return {"asset_id": "SZ3", "name": "石寨三流量段", "kind": "aqueduct", "section_type": "aqueduct_u",
            "station_start": 100., "station_end": 124.,
            "section": {"inner_radius": .7, "inner_height": 1.3},
            "aqueduct_source_inputs": {"Q": 1.1, "n": .014, "slope_inv": 1000., "manual_R": .7},
            "profile_points": [{"station":100., "elevation":10.}, {"station":124., "elevation":9.976}]}


def test_body_waterstop_material_and_joint_length_apply_together(application):
    editor = AqueductBodyDialog(structure())
    editor.spans_edit.setText("12×2")
    editor.stop_material.setText("铜止水")
    editor.stop_length.setText("bad")
    editor.refresh()
    assert not editor.apply_button.isEnabled()
    assert editor._invalid_edit is editor.stop_length
    editor.waterstop_check.setChecked(False)
    editor.refresh()
    assert editor.apply_button.isEnabled() and editor.stop_length.isHidden()
    editor.waterstop_check.setChecked(True)
    editor.stop_length.setText("4.6")
    editor.apply_button.click()
    from 土石方计算.services.aqueduct_body_takeoff import body_waterstop_rule
    rule = body_waterstop_rule(editor.asset)
    assert (rule["count"],rule["length_m"],rule["material"]) == (1,4.6,"铜止水")


def test_actual_spans_template_graphic_edit_and_reload(application):
    original = structure()
    editor = AqueductBodyDialog(original)
    editor.show()
    editor.spans_edit.setText("12×2")
    editor.refresh()
    application.processEvents()
    assert editor.template_choice.currentData() == "SZ3"
    assert editor._result["total_m3"] == pytest.approx(19.8007098, abs=.0001)
    assert editor.hydro_edits["Q"].text() == "1.1"
    key_rect = next(bounds for bounds, key in editor.view._hits if key == "Wall")
    QTest.mouseClick(editor.view, Qt.LeftButton, pos=key_rect.center().toPoint())
    assert not editor.findChildren(QTabWidget)
    assert editor.focusWidget() is editor.edits["Wall"]
    editor.edits["Wall"].setText("0.13")
    editor.refresh()
    assert editor._result["total_m3"] > 19.8007098
    editor.apply_button.click()
    assert editor.result() == QDialog.Accepted
    assert "aqueduct_body" not in original["section"]
    saved = deepcopy(editor.asset)
    reopened = AqueductBodyDialog(saved)
    assert reopened.edits["Wall"].text() == "0.13"
    assert reopened._result["total_m3"] == editor._result["total_m3"]
    reopened.spans_edit.setText("15+12")
    reopened.refresh()
    assert reopened.table.rowCount() == 2
    assert reopened.view._span["net_length"] == pytest.approx(11.98)
    assert "差 -3" in reopened.span_source.text()
    assert not reopened.apply_button.isEnabled()
    reopened.reject()
    assert saved == editor.asset


def test_flow_sizing_and_recompute_after_flow_change(application):
    source = structure()
    source["section"] = {}
    del source["aqueduct_source_inputs"]["manual_R"]
    editor = AqueductBodyDialog(source)
    assert editor.hydraulic_mode == "auto"
    assert editor._hydro_result["R"] > 0
    assert float(editor.edits["R"].text()) == pytest.approx(editor._hydro_result["R"])
    editor.spans_edit.setText("12+12")
    editor.hydro_edits["Q"].setText("1.2")
    editor.refresh()
    assert editor.apply_button.isEnabled()
    editor.hydro_button.click()
    assert editor.apply_button.isEnabled(), editor.notice.text()
    editor.apply_button.click()
    config = editor.asset["section"]["aqueduct_body"]
    assert config["spans"] == [12.,12.]
    assert config["hydraulic_mode"] == "auto"
    assert config["hydraulics"]["Q"] == 1.2
    assert config["overrides"]["R"] == pytest.approx(config["hydraulic_result"]["R"])


def test_independent_ends_custom_ties_and_split_section(application):
    editor = AqueductBodyDialog(structure())
    editor.spans_edit.setText("12×2")
    editor.refresh()
    editor.switches["EndLink"].setChecked(False)
    editor.edits["EndT_2"].setText("0.43")
    editor.tie_mode.setCurrentIndex(editor.tie_mode.findData(2))
    editor.tie_positions.setText("0.35, 3, 7, 10")
    editor.section_choice.setCurrentIndex(editor.section_choice.findData("end_rib"))
    editor._apply()
    assert editor.result() == QDialog.Accepted, editor.notice.text()
    assert editor._result["spans"][1]["tie_count"] == 4
    source = {**editor.asset, "station_start": 108.}
    part = AqueductBodyDialog(source)
    assert part.is_slice and part.start == 100.
    assert part.edits["EndT_2"].text() == "0.43"
    assert part.tie_positions.text() == "0.35, 3, 7, 10"
    assert part._result["spans"][0]["station_start"] == 108.
    assert 0 < part._result["total_m3"] < editor._result["total_m3"]
    part._apply()
    assert part.asset["section"]["aqueduct_body"]["station_start"] == 100.


def test_selected_workbench_entry_commits_only_this_asset_and_supports_undo(application, monkeypatch):
    item = structure()
    other = {**deepcopy(item), "name": "另一座渡槽", "asset_id": "other",
             "station_start": 124., "station_end": 148.}
    inputs = {"networks": [{"network_id": "route", "name": "线路", "assets": [item, other]}]}
    board = workspace_with_history(inputs=inputs)
    try:
        board.use_workbench_navigation()
        board.show()
        application.processEvents()
        assert board.aqueduct_body_button.isVisible()
        received = []
        def accept_body(dialog):
            received.append(dialog.asset["asset_id"])
            dialog.spans_edit.setText("12 + 12")
            dialog._apply()
            return dialog.result()
        monkeypatch.setattr(AqueductBodyDialog, "exec", accept_body)
        board.aqueduct_body_button.click()
        assert received == ["SZ3"]
        first, second = board.updated_inputs["networks"][0]["assets"]
        assert first["section"]["aqueduct_body"]["spans"] == [12.,12.]
        assert "aqueduct_body" not in second["section"]
        undo_project(board)
        assert "aqueduct_body" not in board.updated_inputs["networks"][0]["assets"][0]["section"]
        assert "aqueduct_body" not in item["section"]
    finally:
        board.close()
        board.runner.wait(3000)


def large_structure():
    source = structure()
    source["station_end"] = 153.
    source["section"].update(inner_radius=1.2, inner_height="1.90")
    source["aqueduct_source_inputs"].update(Q=4.2, manual_R=1.2)
    return source


@pytest.mark.parametrize("field,value", [("Q", "5.0"), ("n", "0.013"), ("slope_inv", "900")])
def test_editing_water_inputs_preserves_adopted_radius_through_reimport(application, field, value):
    from 土石方计算.services.aqueduct_body_hydraulics import refresh_aqueduct_body_hydraulics

    source = large_structure()
    first = AqueductBodyDialog(source)
    first.hydro_button.click()
    first.apply_button.click()
    saved = first.asset["section"]["aqueduct_body"]
    assert saved["hydraulic_mode"] == "auto" and saved["overrides"]["R"] == 1.19

    editor = AqueductBodyDialog(first.asset)
    editor.hydro_edits[field].setText(value)
    editor.apply_button.click()  # Save before the deferred preview fires.
    assert editor.result() == QDialog.Accepted
    adopted = editor.asset["section"]["aqueduct_body"]
    assert adopted["hydraulic_mode"] == "fixed"
    assert adopted["hydraulics"][field] == float(value)
    assert adopted["overrides"]["R"] == adopted["hydraulics"]["manual_R"] == 1.19
    imported = deepcopy(source)
    imported["section"]["inner_radius"] = 1.4
    imported["aqueduct_source_inputs"].update(Q=3.8, slope_inv=800.)
    refreshed = refresh_aqueduct_body_hydraulics(editor.asset, imported)
    assert refreshed["hydraulic_result"]["R"] == refreshed["overrides"]["R"] == 1.19


def test_round_radius_recheck_straight_velocity_and_missing_flow(application):
    editor = AqueductBodyDialog(large_structure())
    assert editor.edits["Straight"].text() == "0.7"
    editor.hydro_button.click()
    assert editor.edits["R"].text() == "1.19"
    editor.show()
    application.processEvents()
    bounds = next(r for r, k in editor.view._hits if k == "R")
    QTest.mouseClick(editor.view, Qt.LeftButton, pos=bounds.center().toPoint())
    edit = editor.edits["R"]
    assert editor.focusWidget() is edit
    edit.setText("1.20")
    QTest.qWait(220)
    assert editor._hydro_result["R"] == 1.2 and edit.text() == "1.20"
    assert editor.apply_button.isEnabled()
    assert editor.view._hydraulics["h_design"] == editor._hydro_result["h_design"]
    editor.focus_parameter("TieH")
    assert editor.edits["TieH"].isVisible() and editor.focusWidget() is editor.edits["TieH"]
    editor.edits["TieH"].setText("0.16")
    QTest.qWait(220)
    assert editor._hydro_result["tie_rod_height"] == .16
    assert editor.apply_button.isEnabled()
    editor.edits["Straight"].setText("0.50")
    editor.refresh()
    assert editor._hydro_state == "low_straight" and editor.apply_button.isEnabled()
    editor.hydro_action.click()
    assert float(editor.edits["Straight"].text()) == pytest.approx(editor._hydro_result["f"])
    editor.hydro_edits["v_max"].setText("1.65")
    editor.refresh()
    assert editor._hydro_state == "velocity" and editor.apply_button.isEnabled()
    editor._apply()
    config = editor.asset["section"]["aqueduct_body"]
    assert config["hydraulic_mode"] == "fixed" and config["hydraulics"]["manual_R"] == 1.2
    assert config["hydraulic_result"]["velocity_check_passed"] is False
    assert "manual_R" in config["hydraulic_user_input_fields"]
    manual = AqueductBodyDialog(editor.asset)
    manual.hydro_edits["Q"].clear()
    manual._apply()
    config = manual.asset["section"]["aqueduct_body"]
    assert config["hydraulic_mode"] == "manual" and config["hydraulic_result"] is None
    assert "Q" not in config["hydraulics"] and "Q" in config["hydraulic_user_input_fields"]
    reopened = AqueductBodyDialog(manual.asset)
    assert not reopened.hydro_edits["Q"].text()
    assert reopened._hydro_state == "manual" and reopened.apply_button.isEnabled()


def test_tail_retained_preview_frame_sync_and_dense_tie_spacing(application):
    source = large_structure()
    source["section"]["aqueduct_frame_layout"] = {"generated_snapshot": {
        "columns": [{"station": s} for s in (100., 110., 125., 140., 153.)]}}
    editor = AqueductBodyDialog(source)
    editor.show()
    editor.spans_edit.setText("15×3 + 8")
    editor.refresh()
    rows = editor._result["spans"]
    assert [r["tie_count"] for r in rows] == [11, 11, 11, 6]
    assert rows[0]["total_m3"] == pytest.approx(22.6254, abs=.0001)
    assert rows[3]["ties_m3"] == pytest.approx(.2295)
    editor.select_span(3)
    editor.spans_edit.setText("15×3")
    editor.refresh()
    assert editor.table.rowCount() == 4 and editor.view._span["span_index"] == 4
    assert "差 +8" in editor.span_source.text() and editor.tail_button.isVisible()
    assert not editor.apply_button.isEnabled()
    editor.spans_edit.setText("15×")
    editor.tail_button.click()
    assert not editor.apply_button.isEnabled()
    editor.spans_edit.setText("15×3")
    editor.refresh()
    editor.tail_button.click()
    assert editor._config["spans"] == [15., 15., 15., 8.] and editor.apply_button.isEnabled()
    assert "6 根" in editor.tie_summary.text()
    editor.tie_mode.setCurrentIndex(editor.tie_mode.findData(0))
    editor.refresh()
    assert editor._result["spans"][3]["tie_count"] == 11
    assert "第 4 跨" in editor.tie_warning.text()
    assert editor.edits["TiePitch"].isHidden() and not editor.edits["TieN"].isHidden()
    edge = editor.edits["TieEdge"]
    label = editor.tie_form.labelForField(edge)
    assert label.text() == edge.accessibleName() == "两端距端面（m）"
    editor.end_distance.setCurrentIndex(editor.end_distance.findData(0))
    assert label.text() == edge.accessibleName() == "首根中心距端面（m）"
    assert not editor.edits["TieEndEdge"].isHidden()
    editor.pitch_button.click()
    assert editor._config["overrides"]["TieMode"] == 3 and editor.edits["TieN"].isHidden()
    editor.sync_button.click()
    assert editor._config["spans"] == [10., 15., 15., 13.]
    editor.tie_on.setChecked(False)
    editor._apply()
    assert editor._result["ties_m3"] == 0 and editor._hydro_result["tie_rod_height"] == 0
    reopened = AqueductBodyDialog(editor.asset)
    assert not reopened.tie_on.isChecked() and reopened.tie_mode.isHidden()


@pytest.mark.parametrize("mode", range(6))
def test_six_historic_tie_layouts_reopen_and_apply(application, mode):
    source = structure()
    source["section"]["aqueduct_body"] = {
        "template_id": "SZ3", "station_start": 100., "station_end": 124., "spans": [12., 12.],
        "overrides": {"TieMode": mode, "TieN": 6, "TiePitch": 1.4, "TiePositions": ".6;5;11"},
    }
    from 土石方计算.services.aqueduct_body_takeoff import preview_body_range
    original = preview_body_range(source)
    editor = AqueductBodyDialog(source)
    assert editor.tie_mode.count() == 3
    editor._apply()
    assert editor.result() == QDialog.Accepted
    assert editor._config["overrides"]["TieMode"] == mode
    assert editor._result["spans"] == original["spans"]


def test_overwritten_body_preset_can_restore_raw_dimensions(application, monkeypatch):
    from app_渠系计算前端.earthwork import undo_feedback
    callbacks = []
    monkeypatch.setattr(undo_feedback,"offer_undo",lambda parent,title,callback: callbacks.append(callback))
    editor = AqueductBodyDialog(structure())
    editor.show()
    editor.edits["Wall"].setText(".135")
    prior = editor._form_signature()
    editor.restore_preset_defaults()
    assert editor.edits["Wall"].text() != ".135"
    assert callbacks.pop()()
    assert editor._form_signature() == prior
    editor.apply_button.click()


def test_water_and_presets_preserve_manual_dimensions(application):
    editor = AqueductBodyDialog(structure())
    editor.edits["Wall"].setText(".13")
    editor.hydro_edits["Q"].setText("4.2")
    editor.hydro_button.click()
    assert editor.template_choice.currentData() == "SZ3" and editor.edits["Wall"].text() == ".13"
    rounded = editor.edits["R"].text()
    assert not editor.match_button.isHidden()
    editor.match_button.click()
    assert editor.template_choice.currentData() == "SZ1" and editor.edits["Wall"].text() == ".13"
    assert editor.edits["R"].text() == rounded
    editor.edits["Wall"].setText("not a number")
    editor.refresh()
    assert not editor.apply_button.isEnabled() and "槽壁厚" in editor.notice.text()


def test_failed_water_check_can_be_adopted_for_takeoff(application):
    editor = AqueductBodyDialog(structure())
    editor.hydro_edits["Q"].setText("99")
    editor.refresh()
    assert editor._hydro_state == "capacity"
    assert editor.apply_button.isEnabled()
    editor._apply()
    assert editor.result() == QDialog.Accepted and editor._config["hydraulic_refresh_error"]
    assert AqueductBodyDialog(editor.asset)._result["total_m3"] == pytest.approx(editor._result["total_m3"])


def test_short_straight_identifies_beam_dimensions_in_editor_notice(application):
    editor = AqueductBodyDialog(large_structure())
    editor.edits["Straight"].setText("0.40")
    editor.refresh()
    assert not editor.apply_button.isEnabled()
    assert "顶梁总高（0.45 m）不能大于直段高（0.40 m）" in editor.notice.text()
    assert "SZ1" not in editor.notice.text()


def test_numeric_strings_and_graphic_focus_in_asymmetric_saved_body(application):
    source = structure()
    source["section"]["aqueduct_body"] = {
        "template_id": "SZ3", "station_start": 100., "station_end": 124., "spans": [12., 12.],
        "hydraulic_mode": "manual",
        "overrides": {"Wall": "0.13", "EndLink": "0", "EndT_2": "0.43",
                      "TieMode": "0", "TieN": "0", "SideLink": "1"},
    }
    editor = AqueductBodyDialog(source)
    editor.show()
    editor.focus_parameter("EndT_2")
    application.processEvents()
    assert editor.section_choice.currentData() == "end_rib"
    assert editor.edits["EndT_2"].isVisible() and editor.focusWidget() is editor.edits["EndT_2"]
    assert editor.edits["Wall"].text() == "0.13"
    assert not editor.switches["EndLink"].isChecked() and editor.switches["SideLink"].isChecked()
    assert editor._result["ties_m3"] == 0 and not editor.tie_on.isChecked()
    editor._apply()
    assert editor.result() == QDialog.Accepted and editor._config["overrides"]["EndT_2"] == .43
    assert editor._config["hydraulic_mode"] == "fixed"
    assert source["section"]["aqueduct_body"]["hydraulic_mode"] == "manual"
