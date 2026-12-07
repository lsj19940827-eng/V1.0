"""Connection choices remain staged, auditable and safe across project reopen."""
from copy import deepcopy
import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QPushButton
from qfluentwidgets import MessageBox

from app_渠系计算前端.earthwork.transition_connections_dialog import TransitionConnectionsDialog
from test_section_workbench_ui import inputs, terrain_file, ui, wait_for


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def candidate(identifier="connection-1", *, status="ready", profile=True, diameter=1.8):
    return {
        "candidate_id": identifier, "name": "进口短连接", "station_start": 100.25,
        "station_end": 103.75, "source_node_ids": ["source-1", "source-2"],
        "source_types": ["明渠-圆形", "倒虹吸"], "status": status,
        "profile": {"reference": "inner_invert", "points": [
            {"station": 100.25, "elevation": 330.15},
            {"station": 103.75, "elevation": 330.12}], "basis": "相邻实际水力节点"} if profile else None,
        "suggested_section": {"section_type": "circular_culvert", "diameter_m": diameter},
        "reasons": [] if profile else ["缺少可靠渠底高程"],
    }


def source(*candidates):
    return {"networks": [{"network_id": "route-1", "assets": []}], "pits": [],
            "transition_candidates": list(candidates)}


def service(monkeypatch, callback):
    from 土石方计算.services import transition_connections
    monkeypatch.setattr(transition_connections, "apply_transition_candidates", callback)


def test_detected_stations_and_source_elevations_are_visible_without_reentry(app):
    current = source(candidate(), candidate("missing", status="needs_parameters", profile=False),
                     candidate("already", status="automatic"), candidate("covered", status="covered"))
    original = deepcopy(current)
    dialog = TransitionConnectionsDialog(current)
    try:
        assert dialog.table.rowCount() == 4
        assert "K0+100.250" in dialog.table.item(0, 2).text()
        assert "330.15 → 330.12" in dialog.table.item(0, 4).text()
        assert dialog.selected_rows() == [0]
        assert not dialog.table.item(1, 0).flags() & Qt.ItemIsUserCheckable
        assert dialog.table.item(2, 0).flags() & Qt.ItemIsUserCheckable
        assert not dialog.table.item(3, 0).flags() & Qt.ItemIsUserCheckable
        assert "缺少可靠渠底高程" in dialog.details.toPlainText()
        assert current == original and dialog.updated_inputs is None
    finally:
        dialog.reject()


def test_bulk_and_individual_diameters_apply_once_through_service(app, monkeypatch):
    current = source(candidate(), candidate("connection-2"))
    original = deepcopy(current)
    calls = []

    def apply(inputs, ids, **kwargs):
        calls.append((deepcopy(inputs), ids, kwargs))
        updated = deepcopy(inputs)
        updated["networks"][0]["assets"] = [{"asset_id": identifier} for identifier in ids]
        return updated, {"valid": True, "applied": [{"candidate_id": key} for key in ids], "failures": []}

    service(monkeypatch, apply)
    dialog = TransitionConnectionsDialog(current)
    try:
        dialog.batch_diameter.setText("1.8")
        dialog.set_selected_circular()
        dialog.table.item(1, 6).setText("1.6")
        dialog.apply()
        assert dialog.result() == QDialog.Accepted
        assert calls[0][1] == ["connection-1", "connection-2"]
        assert calls[0][2] == {"confirmed": True, "overrides": {
            "connection-1": {"section_type": "circular_culvert", "diameter_m": 1.8},
            "connection-2": {"section_type": "circular_culvert", "diameter_m": 1.6}}}
        assert len(dialog.updated_inputs["networks"][0]["assets"]) == 2
        assert current == original
    finally:
        dialog.close()


def test_failed_batch_does_not_accept_partial_service_output(app, monkeypatch):
    current = source(candidate(), candidate("connection-2"))
    original = deepcopy(current)

    def fail(inputs, ids, **kwargs):
        return {"not_a_valid_partial_result": True}, {"valid": False, "applied": [],
            "failures": [{"candidate_id": ids[1], "message": "与已计对象范围冲突"}]}

    service(monkeypatch, fail)
    dialog = TransitionConnectionsDialog(current)
    try:
        dialog.apply()
        assert dialog.result() != QDialog.Accepted
        assert dialog.updated_inputs is None
        assert "与已计对象范围冲突" in dialog.status_label.text()
        assert dialog.selected_rows() == [0, 1]
        assert current == original
    finally:
        dialog.reject()


@pytest.mark.parametrize("value", ["", "0", "-1", "nan", "inf", "invalid"])
def test_unknown_or_invalid_diameter_remains_pending(app, monkeypatch, value):
    service(monkeypatch, lambda *_a, **_k: pytest.fail("invalid dimensions must not reach calculation service"))
    dialog = TransitionConnectionsDialog(source(candidate()))
    try:
        dialog.table.item(0, 6).setText(value)
        dialog.apply()
        assert dialog.result() != QDialog.Accepted and dialog.updated_inputs is None
        assert "明确圆管涵直径" in dialog.status_label.text()
    finally:
        dialog.reject()


def test_cancel_and_json_draft_restore_preserve_unapplied_values(app):
    import json

    current = source(candidate(), candidate("connection-2"))
    original = deepcopy(current)
    dialog = TransitionConnectionsDialog(current)
    dialog.table.item(0, 6).setText("1.65")
    dialog.table.item(1, 0).setCheckState(Qt.Unchecked)
    dialog.batch_kind.setCurrentIndex(dialog.batch_kind.findData("rectangular_channel"))
    dialog.batch_diameter.setText("1.75")
    dialog.batch_height.setText("1.25")
    saved = json.loads(json.dumps(dialog.draft_state()))
    dialog.reject()
    reopened = TransitionConnectionsDialog(current, draft_state=saved)
    try:
        assert reopened.selected_rows() == [0]
        assert reopened.table.item(0, 6).text() == "1.65"
        assert reopened.batch_diameter.text() == "1.75"
        assert reopened.batch_kind.currentData() == "rectangular_channel"
        assert reopened.batch_height.text() == "1.25"
        assert reopened.updated_inputs is None and current == original
    finally:
        reopened.reject()


def test_active_connection_draft_autosaves_and_explicit_discard_only_clears_current_row(ui, monkeypatch):
    _, create, _, warnings = ui
    panel = create()
    panel._inputs = source(candidate(), candidate("connection-2"))
    first, second = [row["candidate_id"] for row in panel._inputs["transition_candidates"]]
    batch = TransitionConnectionsDialog(panel._inputs)
    batch.table.item(1, 6).setText("2.25")
    panel._connection_draft_state = batch.draft_state()
    batch.reject()
    saved = {}

    def run(dialog):
        dialog.setModal(True)
        dialog.show()
        assert not dialog._has_draft()
        dialog.table.item(0, 6).setText("2.10")
        assert dialog.draft_label.isVisible()
        saved.update(panel.to_project_dict())
        state = saved["ui_state"]["connection_draft"]
        assert state["rows"][first]["diameter"] == "2.10" and state["rows"][second]["diameter"] == "2.25"
        def stay(box):
            assert {b.text() for b in box.buttonGroup.findChildren(QPushButton)} == {"留在此页", "应用修改并关闭", "放弃修改并关闭"}
            return QDialog.Rejected
        monkeypatch.setattr(MessageBox, "exec", stay)
        dialog.reject()
        assert dialog.isVisible() and dialog._has_draft()
        dialog.discard_button.click()
        return dialog.result()

    monkeypatch.setattr(TransitionConnectionsDialog, "exec", run)
    panel.open_transition_connections(candidate_id=first)
    assert first not in panel._connection_draft_state["rows"]
    assert panel._connection_draft_state["rows"][second]["diameter"] == "2.25"
    reopened = create()
    reopened.from_project_dict(json.loads(json.dumps(saved)))
    dialog = TransitionConnectionsDialog(reopened._inputs, candidate_id=first, draft_state=reopened._connection_draft_state)
    assert dialog.table.item(0, 6).text() == "2.10" and dialog._has_draft()
    assert not warnings


def test_connection_calculator_keeps_each_rows_draft_when_reopened(app):
    import json

    first = candidate(diameter=None)
    second = candidate("connection-2", diameter=None)
    first["design_flow"], second["design_flow"] = 2., 3.
    current = source(first, second)
    dialog = TransitionConnectionsDialog(current)
    assert not dialog._has_draft()
    dialog.table.selectRow(1)
    dialog.table.selectRow(0)
    assert not dialog._has_draft()
    dialog.calculator.fields["flow"].setText("2.5")
    dialog.calculator.fields["increase_percent"].setText("20")
    dialog.table.selectRow(1)
    assert float(dialog.calculator.fields["flow"].text()) == 3.
    dialog.calculator.fields["increase_percent"].setText("15")
    dialog.table.selectRow(0)
    assert dialog.calculator.fields["flow"].text() == "2.5"
    assert dialog.calculator.fields["increase_percent"].text() == "20"
    saved = json.loads(json.dumps(dialog.draft_state()))
    dialog.reject()

    reopened = TransitionConnectionsDialog(current, draft_state=saved)
    try:
        assert reopened.calculator.fields["flow"].text() == "2.5"
        assert reopened.calculator.fields["increase_percent"].text() == "20"
        reopened.table.selectRow(1)
        assert float(reopened.calculator.fields["flow"].text()) == 3.
        assert reopened.calculator.fields["increase_percent"].text() == "15"
    finally:
        reopened.reject()


def test_rectangular_connection_prefills_missing_dimensions_and_editable_lining(app):
    first = candidate(diameter=None)
    first["suggested_section"] = {"section_type": "rectangular_channel", "section": {"inner_width": 1.8}}
    first["channel_inputs"] = {"flow": 2., "increase_percent": 20., "roughness": .016, "slope_inverse": 2500.}
    second = deepcopy(first)
    second["candidate_id"] = "connection-2"
    current = source(first, second)
    original = deepcopy(current)
    dialog = TransitionConnectionsDialog(current)
    try:
        assert dialog.fields["inner_width"][1].text() == "1.8"
        assert float(dialog.fields["inner_height"][1].text()) > 0.
        assert dialog.fields["base_thickness"][1].text() == "0.15"
        assert dialog.fields["wall_thickness_left"][1].text() == "0.15"
        assert float(dialog.calculator.fields["bottom_width"].text()) == 1.8
        assert float(dialog.calculator.fields["increase_percent"].text()) == 20.
        previous_height = dialog._override_for(1)["section"]["inner_height"]
        assert previous_height > 0.
        assert "base_thickness" not in dialog._override_for(0)["section"]
        dialog.fields["base_thickness"][1].setText("0.24")
        dialog.fields["inner_height"][1].setText("1.95")
        saved = json.loads(json.dumps(dialog.draft_state()))
        assert current == original
    finally:
        dialog.reject()
    refreshed = deepcopy(current)
    refreshed["transition_candidates"][1]["channel_inputs"]["flow"] = 3.
    reopened = TransitionConnectionsDialog(refreshed, draft_state=saved)
    try:
        assert reopened._override_for(0)["section"] == {"inner_width": 1.8, "inner_height": 1.95, "base_thickness": .24}
        assert reopened.fields["wall_thickness_left"][1].text() == "0.15"
        assert "base_thickness" not in reopened._override_for(1)["section"]
        assert reopened._override_for(1)["section"]["inner_height"] > previous_height
    finally:
        reopened.reject()


@pytest.mark.parametrize("partial", [False, True])
def test_connection_elevation_edit_prefills_only_available_controls_and_keeps_interior_points(app, partial):
    from 土石方计算.services.network_alignment import build_ip_alignment

    item = candidate(profile=not partial)
    start, end = item["station_start"], item["station_end"]
    item["plan_alignment"] = build_ip_alignment([{"x": start, "y": 0.}, {"x": end, "y": 0.}],
                                               start_station=start).to_dict()
    interior = {"station": 102., "elevation": 330.14}
    first_elevation = 330.1500001
    if partial:
        item["source_inverts"] = {"start_invert": first_elevation}
    else:
        item["profile"]["points"][0]["elevation"] = first_elevation
        item["profile"]["points"].insert(1, interior)

    dialog = TransitionConnectionsDialog(source(item))
    try:
        if not partial:
            dialog.manual_profile_button.click()
        assert dialog.fields["start_invert"][1].isEnabled()
        assert dialog.fields["start_invert"][1].text() == "330.15"
        assert dialog.fields["end_invert"][1].text() == ("" if partial else "330.12")
        dialog.fields["end_invert"][1].setText("330.1")
        assert dialog._override_for(0)["profile"]["points"] == [
            {"station": start, "elevation": first_elevation}, *([] if partial else [interior]),
            {"station": end, "elevation": 330.1}]
    finally:
        dialog.reject()


def test_changed_source_prevents_replaying_old_candidate_dimensions(app):
    current = source(candidate())
    dialog = TransitionConnectionsDialog(current)
    dialog.table.item(0, 6).setText("9.9")
    saved = dialog.draft_state()
    dialog.reject()
    changed = deepcopy(current)
    changed["transition_candidates"][0]["profile"]["points"][0]["elevation"] += 1
    reopened = TransitionConnectionsDialog(changed, draft_state=saved)
    try:
        assert reopened.table.item(0, 6).text() == "1.8"
        assert "设计来源已变化" in reopened.status_label.text()
        assert reopened.draft_state()["unmatched_prior"] == saved
        assert reopened.updated_inputs is None
    finally:
        reopened.reject()


def test_candidates_with_reliable_profile_start_selected_but_diameter_stays_blank(app):
    dialog = TransitionConnectionsDialog(source(candidate(status="needs_parameters", diameter=None)))
    try:
        assert dialog.table.item(0, 6).text() == ""
        assert dialog.selected_rows() == [0]
        dialog.batch_diameter.setText("1.8")
        dialog.set_selected_circular()
        assert dialog.table.item(0, 6).text() == "1.8"
        assert dialog.updated_inputs is None
    finally:
        dialog.reject()


def test_staged_status_updates_after_bulk_and_row_edits_but_preserves_source_reasons(app):
    first = candidate(status="needs_parameters", diameter=None)
    second = candidate("connection-2", status="needs_parameters", diameter=None)
    for item in (first, second):
        item["reasons"] = ["渐变两侧施工断面不同，需明确连接构造及尺寸"]
    current = source(first, second)
    original = deepcopy(current)
    dialog = TransitionConnectionsDialog(current)
    try:
        assert all("参数待明确" in dialog.table.item(row, 7).text() for row in (0, 1))
        dialog.batch_diameter.setText("1.8")
        dialog.set_selected_circular()
        assert [dialog.table.item(row, 7).text() for row in (0, 1)] == ["已设置，待应用"] * 2
        assert "需明确连接构造及尺寸" in dialog.details.toPlainText()
        assert "源资料提示" in dialog.table.item(0, 7).toolTip()
        dialog.table.item(1, 0).setCheckState(Qt.Unchecked)
        assert dialog.table.item(1, 7).text() == "已设置，未勾选"
        dialog.table.item(0, 6).setText("nan")
        assert "参数待明确" in dialog.table.item(0, 7).text()
        dialog.table.item(0, 6).setText("1.8")
        assert dialog.table.item(0, 7).text() == "已设置，待应用"
        assert current == original and dialog.updated_inputs is None
    finally:
        dialog.reject()


def test_configured_diameter_does_not_hide_missing_profile_or_already_adopted_status(app):
    dialog = TransitionConnectionsDialog(source(
        candidate("missing", status="needs_parameters", profile=False),
        candidate("adopted", status="automatic")))
    try:
        assert "参数待明确" in dialog.table.item(0, 7).text()
        assert "缺少可靠渠底高程" in dialog.table.item(0, 7).text()
        assert dialog.table.item(1, 7).text() == "已自动采用"
        assert dialog.selected_rows() == [] and dialog.updated_inputs is None
    finally:
        dialog.reject()


def test_two_unknown_diameter_connections_use_real_service_and_reopen_without_duplicates(app):
    from app_渠系计算前端.earthwork.workbench_panel import restore_inputs, serialize_inputs
    from 土石方计算.services.network_alignment import build_ip_alignment

    first = candidate(status="needs_parameters", diameter=None)
    second = candidate("connection-2", status="needs_parameters", diameter=None)
    second.update(name="出口短连接", station_start=200.25, station_end=203.75)
    second["profile"]["points"] = [{"station": 200.25, "elevation": 329.5},
                                     {"station": 203.75, "elevation": 329.45}]
    for item in (first, second):
        item["plan_alignment"] = build_ip_alignment([
            {"x": item["station_start"], "y": 0},
            {"x": item["station_end"], "y": 0}], start_station=item["station_start"]).to_dict()
        item["suggested_section"].update(kind="culvert", section={}, construction={
            "working_space_left": 1., "working_space_right": 1., "bedding_thickness": .2})
    current = source(first, second)
    original = deepcopy(current)
    dialog = TransitionConnectionsDialog(current)
    try:
        assert dialog.selected_rows() == [0, 1]
        assert [dialog.table.item(row, 6).text() for row in (0, 1)] == ["", ""]
        dialog.batch_diameter.setText("1.8")
        dialog.set_selected_circular()
        dialog.apply()
        assert dialog.result() == QDialog.Accepted
        assert dialog.report["valid"] and len(dialog.report["applied"]) == 2
        adopted = [network["assets"][0] for network in dialog.updated_inputs["networks"] if network["assets"]]
        assert len(adopted) == 2
        for item in adopted:
            assert item["section"]["nominal_diameter_m"] == 1.8
            assert item["construction"]["working_space_left"] == 1.
            assert item["construction"]["bedding_thickness"] == .2
        assert adopted[0]["profile_points"][0]["elevation"] == 330.15
        assert adopted[1]["profile_points"][-1]["elevation"] == 329.45
        assert current == original
        reopened = TransitionConnectionsDialog(restore_inputs(serialize_inputs(dialog.updated_inputs)))
        try:
            assert reopened.selected_rows() == []
            assert not reopened.apply_button.isEnabled()
            assert [reopened.table.item(row, 6).text() for row in (0, 1)] == ["1.8", "1.8"]
        finally:
            reopened.reject()
    finally:
        dialog.close()


def test_workflow_entry_obeys_task_busy_state_and_section_draft_guard(ui, monkeypatch):
    application, create, _, _ = ui
    panel = create()
    panel.resize(1400, 950)
    panel.show()
    application.processEvents()
    assert not panel.preparation_transition_button.isVisible()
    panel._inputs["transition_candidates"] = [candidate()]
    panel._refresh_workflow()
    panel.section_page_button.click()
    assert panel.preparation_transition_button.isVisible()
    assert panel.preparation_transition_button.isEnabled()
    panel._ui_busy = True
    panel._refresh_workspace_actions()
    assert not panel.preparation_transition_button.isEnabled()
    panel._ui_busy = False
    panel._refresh_workspace_actions()
    opened = []
    monkeypatch.setattr(panel, "open_transition_connections", lambda: opened.append(True))
    monkeypatch.setattr(panel, "_require_applied_workspace", lambda: False)
    panel.preparation_transition_button.click()
    assert opened == []
    monkeypatch.setattr(panel, "_require_applied_workspace", lambda: True)
    panel.preparation_transition_button.click()
    assert opened == [True]


def test_pending_connections_are_visible_and_other_objects_still_calculate(ui, terrain_file, monkeypatch):
    application, create, _, warnings = ui
    project = inputs()
    first = candidate(status="needs_parameters", diameter=None)
    first.update(station_start=110.0, station_end=112.5, reasons=["缺少连接段施工断面"], source_kind="missing_ip_gap")
    second = candidate("connection-2", status="needs_parameters", diameter=None)
    second.update(station_start=112.5, station_end=118.0, reasons=["缺少连接段施工断面"], source_kind="missing_ip_gap")
    project["transition_candidates"] = [first, second, candidate("adopted", status="estimated")]
    panel = create()
    panel._inputs = project
    panel.auto_delivery.setChecked(False)
    panel._refresh_assets()
    panel.load_terrain_path(terrain_file)
    wait_for(application, lambda: not panel.runner.isRunning())
    panel.show()
    panel.section_page_button.click()
    assert panel._tin is not None, panel.messages.toPlainText()
    assert "可算 1" in panel.preparation_status.text(), panel._workbench_readiness()
    assert "待补 2" in panel.preparation_status.text()
    assert panel.preparation_tasks.topLevelItemCount() == 2
    task_row = panel.preparation_tasks.topLevelItem(1)
    panel._preparation_task_clicked(task_row, 0)
    application.processEvents()
    assert panel.section_views.currentWidget() is panel.connection_page
    assert panel.connection_page.widget().focus_id == "connection-2"
    panel.workbench_calculate.click()
    assert "待补 2 段" in panel.preflight_count.text()
    assert panel.calculate_button.text() == "先算已就绪区段"
    panel.calculate_button.click()
    wait_for(application, lambda: not panel.runner.isRunning())
    assert panel._valid and panel._result["excavation_volume"] > 0
    assert len(panel._result["assets"]) == 1 and not warnings

    assert panel.result_issue_table.rowCount() == 2
    assert "缺少连接段施工断面" in panel.result_issue_table.item(0, 0).text()
    panel.result_issue_table.selectRow(1)
    panel.result_locate_button.click()
    assert panel.section_views.currentWidget() is panel.connection_page
    assert panel.connection_page.widget().focus_id == "connection-2"


def test_only_pending_connection_opens_settings_and_is_advisory_for_strict_scope():
    from app_渠系计算前端.earthwork.section_preparation import preparation_snapshot
    from app_渠系计算前端.earthwork.workbench_readiness import workbench_readiness

    missing = candidate("pending", status="needs_parameters", diameter=None)
    missing.update(station_start=90., station_end=95., reasons=["缺少连接段施工断面"])
    snapshot = preparation_snapshot(source(missing), channel_name="算例支渠")
    assert workbench_readiness(snapshot, terrain_ready=True).action == "task"
    assert snapshot.priority_task.action == "transition"
    assert snapshot.priority_task.asset_id == "pending"
    assert snapshot.priority_task.route_name == "算例支渠"

    project = inputs()
    project.update(transition_candidates=[missing], slope_support_templates={"T": {}})
    snapshot = preparation_snapshot(project, channel_name="算例支渠")
    assert snapshot.allow_partial
    assert workbench_readiness(snapshot, terrain_ready=True).action == "partial_ready"


def test_saved_draft_with_only_pending_connections_can_reopen(ui, tmp_path, monkeypatch):
    application, create, _, warnings = ui
    original = create()
    original._inputs = {"transition_candidates": [candidate("pending", status="needs_parameters", diameter=None)]}
    path = tmp_path / "待补连接.qxproj"
    path.write_text(json.dumps({"version": "2.0", "earthwork_panel": original.to_project_dict()}), encoding="utf8")

    reopened = create()
    reopened.load_input(path)
    assert "已恢复连接段资料" in reopened.messages.toPlainText()
    reopened.results_page_button.click()
    assert not reopened.calculate_button.isEnabled()
    action = reopened.results_task_table.itemWidget(reopened.results_task_table.topLevelItem(0), 1)
    assert action.text() == "渐变与衔接缺口"
    assert not reopened.result_scope_button.isEnabled()
    action.click()
    application.processEvents()
    assert reopened.connection_page.widget().focus_id == "pending" and not warnings


def test_apply_current_missing_ip_culvert_passes_cover_geometry_without_other_rows(app, monkeypatch):
    first = candidate(status="needs_parameters", diameter=None)
    first["source_kind"] = "missing_ip_gap"
    second = candidate("incomplete", status="needs_parameters", diameter=None)
    current = source(first, second)
    calls = []

    def apply(inputs, ids, **kwargs):
        calls.append((ids, kwargs["overrides"]))
        return inputs, {"valid": True}

    service(monkeypatch, apply)
    dialog = TransitionConnectionsDialog(current)
    try:
        assert dialog.selected_rows() == [1]
        dialog._section_choices[0].setCurrentIndex(dialog._section_choices[0].findData("rectangular_culvert"))
        dialog.fields["inner_width"][1].setText("1.8")
        dialog.fields["inner_height"][1].setText("1.5")
        dialog.target_mode.setCurrentIndex(dialog.target_mode.findData("cover_above_terrain"))
        dialog.fields["final_cover_depth"][1].setText("1.25")
        dialog.fields["bank_slope_left"][1].setText("1.25")
        dialog.fields["bank_slope_right"][1].setText("1.75")
        dialog.apply_current_button.click()
        assert dialog.result() == QDialog.Accepted
        ids, overrides = calls[0]
        assert ids == ["connection-1"]
        override = overrides["connection-1"]
        assert override["section"] == {"inner_width": 1.8, "inner_height": 1.5}
        assert override["construction"]["target_mode"] == "cover_above_terrain"
        assert override["construction"]["final_cover_depth"] == 1.25
        assert override["construction"]["bank_slope_left"] == 1.25
        assert override["construction"]["bank_slope_right"] == 1.75
    finally:
        dialog.close()


def test_edit_default_connection_keeps_estimated_shape_and_dimensions(app):
    estimate = candidate(status="estimated")
    estimate.update(source_kind="missing_ip_gap", estimated_asset_ids=["estimate-1"])
    current = source(estimate)
    current["networks"][0]["assets"] = [
        {"asset_id": "estimate-1", "section_type": "rectangular_culvert",
         "station_start": estimate["station_start"], "station_end": estimate["station_end"],
         "section": {"inner_width": 3.2, "inner_height": 2.4},
         "construction": {"target_mode": "restore_terrain"}}
    ]
    current["connector_estimates"] = [{"asset_id": "estimate-1", "section_type": "rectangular_culvert",
                                       "name": "进口短连接", "basis": "继承相邻暗涵",
                                       "inner_width": 3.2, "inner_height": 2.4}]
    dialog = TransitionConnectionsDialog(current)
    try:
        assert dialog.selected_rows() == []
        assert dialog.table.item(0, 7).text() == "采用默认估算"
        dialog.edit_existing_button.click()
        assert dialog._section_choices[0].currentData() == "rectangular_culvert"
        assert dialog.fields["inner_width"][1].text() == "3.2"
        assert dialog.fields["inner_height"][1].text() == "2.4"
        assert dialog.target_mode.currentData() == "restore_terrain"
        dialog.fields["inner_width"][1].setText("3.4")
        assert dialog._override_for(0)["section"] == {"inner_width": 3.4, "inner_height": 2.4}
    finally:
        dialog.close()


def test_round_connection_wall_m_round_trips_new_and_legacy_drafts(app):
    current = source(candidate())
    dialog = TransitionConnectionsDialog(current)
    try:
        label, field = dialog.fields["wall_thickness"]
        assert "（m）" in label.text()
        field.setText("0.125")
        assert dialog._override_for(0)["section"]["wall_thickness"] == .125
        saved = dialog.draft_state()
        assert saved["wall_thickness_unit"] == "m"
        legacy = deepcopy(saved)
        legacy["wall_thickness_unit"] = "mm"
        legacy["rows"]["connection-1"]["settings"]["circular_culvert"]["wall_thickness"] = "125"
        for state in (saved, legacy):
            restored = TransitionConnectionsDialog(current, draft_state=state)
            try:
                assert restored.fields["wall_thickness"][1].text() == "0.125"
                assert restored._override_for(0)["section"]["inner_diameter"] == pytest.approx(1.55)
            finally:
                restored.reject()
    finally:
        dialog.reject()


def test_replace_estimated_round_culvert_shows_basis_and_keeps_source_invert(app):
    from 土石方计算.services.network_alignment import build_ip_alignment

    estimate = candidate(status="estimated", diameter=1.4)
    start, end = estimate["station_start"], estimate["station_end"]
    estimate.update(source_kind="missing_ip_gap", estimated_asset_ids=["estimate-1"],
                    plan_alignment=build_ip_alignment([{"x": start, "y": 0}, {"x": end, "y": 0}],
                                                      start_station=start).to_dict())
    current = source(estimate)
    current["networks"][0]["assets"] = [
        {"asset_id": "estimate-1", "kind": "culvert", "section_type": "circular_culvert",
         "station_start": start, "station_end": end,
         "section": {"outer_diameter": 1.4, "nominal_diameter_m": 1.4, "earthwork_envelope_only": True},
         "construction": {"target_mode": "restore_terrain"}},
    ]
    current["connector_estimates"] = [
        {"asset_id": "estimate-1", "section_type": "circular_culvert", "name": "进口短连接",
         "basis": "沿用相邻圆管涵的施工包络", "envelope_diameter_m": 1.4, "reference_name": "进口涵",
         "diameter_basis": "nominal_dn_construction_envelope",
         "reference_station_start": 80., "reference_station_end": start},
    ]
    dialog = TransitionConnectionsDialog(current)
    try:
        assert dialog.selected_rows() == []
        assert dialog.table.item(0, 6).text() == "1.4"
        assert "施工包络直径 1.4 m（公称直径 DN）" in dialog.details.toPlainText()
        assert "参考断面 进口涵 K0+080.000～K0+100.250" in dialog.details.toPlainText()
        assert "相邻实际水力节点" in dialog.details.toPlainText()

        dialog.edit_existing_button.click()
        assert dialog._section_choices[0].currentData() == "circular_culvert"
        dialog.table.item(0, 6).setText("1.6")
        dialog.target_mode.setCurrentIndex(dialog.target_mode.findData("cover_above_terrain"))
        dialog.fields["final_cover_depth"][1].setText("0.7")
        dialog.apply()

        assert dialog.result() == QDialog.Accepted and dialog.report["valid"]
        updated = dialog.updated_inputs
        assert not updated["connector_estimates"]
        asset, = [asset for network in updated["networks"] for asset in network["assets"]]
        assert asset["section"]["outer_diameter"] == 1.6
        assert asset["construction"]["target_mode"] == "cover_above_terrain"
        assert asset["construction"]["final_cover_depth"] == 0.7
        assert asset["profile_points"] == estimate["profile"]["points"]
        assert updated["transition_candidates"][0]["status"] == "applied"
    finally:
        dialog.close()


def test_setting_missing_invert_keeps_the_suggested_round_culvert_envelope(app):
    from 土石方计算.services.network_alignment import build_ip_alignment

    item = candidate(status="needs_parameters", profile=False, diameter=None)
    start, end = item["station_start"], item["station_end"]
    item.update(source_kind="missing_ip_gap", plan_alignment=build_ip_alignment([
        {"x": start, "y": 0}, {"x": end, "y": 0}], start_station=start).to_dict())
    item["suggested_section"]["section"] = {
        "outer_diameter": 1.5, "inner_diameter": 1.2, "nominal_diameter_m": 1.4,
        "earthwork_envelope_only": True, "diameter_basis": "explicit_outer_construction_envelope",
    }
    dialog = TransitionConnectionsDialog(source(item))
    try:
        assert dialog.table.item(0, 6).text() == "1.5"
        assert dialog.selected_rows() == []
        dialog.manual_profile_button.click()
        dialog.fields["start_invert"][1].setText("330.15")
        dialog.fields["end_invert"][1].setText("330.12")
        dialog.apply()

        assert dialog.result() == QDialog.Accepted and dialog.report["valid"]
        asset, = [asset for network in dialog.updated_inputs["networks"] for asset in network["assets"]]
        assert asset["section"]["outer_diameter"] == 1.5
        assert asset["section"]["inner_diameter"] == 1.2
        assert asset["section"]["nominal_diameter_m"] == 1.4
        assert asset["profile_points"] == [
            {"station": start, "elevation": 330.15}, {"station": end, "elevation": 330.12},
        ]
    finally:
        dialog.close()


def test_connection_write_resolves_other_drafts_and_uses_latest_construction(ui, monkeypatch):
    from test_pipe_construction_workflow import open_pipe_object
    app, create, _, _ = ui
    panel = create()
    panel._inputs = inputs(pipe=True)
    panel._inputs["transition_candidates"] = [candidate()]
    panel._refresh_assets()
    open_pipe_object(app, panel)
    panel.pipe_general.edits["construction.working_space_left"].setText("0.91")
    decisions, adopted = [], []
    def decide():
        decisions.append(True)
        return "stay" if len(decisions) == 1 else "apply"
    monkeypatch.setattr(panel, "_draft_leave_decision", decide)
    def apply(current, ids, **kwargs):
        adopted.append(current["networks"][0]["assets"][0]["construction"]["working_space_left"])
        return deepcopy(current), {"valid": True}
    service(monkeypatch, apply)
    def run(dialog):
        assert not decisions
        dialog._apply_current()
        assert decisions == [True] and not adopted and panel._workspace_has_draft()
        dialog._apply_current()
        assert dialog.result() == QDialog.Accepted
        return dialog.result()
    monkeypatch.setattr(TransitionConnectionsDialog, "exec", run)
    panel.open_transition_connections(candidate_id="connection-1")
    assert decisions == [True, True] and adopted == [.91] and not panel._workspace_has_draft()
    assert panel._inputs["networks"][0]["assets"][0]["construction"]["working_space_left"] == .91
