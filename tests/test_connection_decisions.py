from copy import deepcopy

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest

from app_渠系计算前端.earthwork.section_preparation import preparation_snapshot
from app_渠系计算前端.earthwork.transition_connections_dialog import TransitionConnectionsDialog
from app_渠系计算前端.earthwork.workbench_panel import restore_inputs, serialize_inputs
from test_section_workbench_geometry import terrain
from test_section_workbench_ui import ui, wait_for
from test_workbench_transition_connections import missing_ip_source, node, round_culverts_with_gate
from 土石方计算.adapters.workbench_sources import estimate_workbench_project_connections, import_workbench_project
from 土石方计算.services.network_alignment import build_ip_alignment
from 土石方计算.services.transition_connections import (
    apply_transition_candidates, collect_transition_candidates, connection_needs_settings, replay_transition_connections,
)


def estimated(project):
    return estimate_workbench_project_connections(import_workbench_project(project), project)


def decide(inputs, identifier, action):
    result, report = apply_transition_candidates(inputs, [identifier], confirmed=True,
        overrides={identifier: {"decision": action}})
    assert report["valid"] and report["applied"]
    return result


def assets(inputs):
    return {a["asset_id"]: a for n in inputs["networks"] for a in n["assets"]}


def adjacent_channels():
    nodes = [node("明渠-矩形", "上渠", s, bottom=8.) for s in (0., 10.)]
    nodes.append({"is_transition": True, "transition_length": 5.})
    nodes.extend(node("明渠-矩形", "下渠", s, bottom=7.5) for s in (15., 25.))
    alignment = build_ip_alignment([{"x": 0., "y": 0.}, {"x": 25., "y": 0.}])
    parts = []
    for name, records, width, lining in (("上渠", nodes[:2], 1.25, .15), ("下渠", nodes[-2:], 2.5, .3)):
        parts.append({"asset_id": name, "name": name, "kind": "open_channel", "section_type": "rectangular_channel",
            "station_start": records[0]["station_MC"], "station_end": records[-1]["station_MC"],
            "section": {"inner_width": width, "inner_height": 1., "base_thickness": lining,
                        "wall_thickness_left": lining, "wall_thickness_right": lining},
            "construction": {}, "original_fields": {"records": records}})
    inputs = {"networks": [{"network_id": "water_profile", "source": {"kind": "water_profile_panel"},
                           "alignment": alignment, "assets": parts}], "excluded": [], "diagnostics": []}
    inputs["transition_candidates"] = collect_transition_candidates(inputs, nodes, alignment)
    return inputs


def test_single_editor_side_choice_preview_symmetry_and_draft_reopen(ui):
    app, create, _, _ = ui
    panel = create()
    panel.resize(1280, 820)
    panel.show()
    data = adjacent_channels()
    candidate, = data["transition_candidates"]
    panel._inputs = data
    panel._tin = terrain()
    panel._refresh_assets()
    assert panel._show_connection_editor(candidate["candidate_id"])
    app.processEvents()
    editor = panel.connection_page.widget()
    assert editor.isVisible() and editor.preview.isVisible()
    assert "b=1.25" in editor.side_cards["upstream"].text() and "b=2.5" in editor.side_cards["downstream"].text()
    assert "起桩内底高程 8.000 m" in editor.side_cards["upstream"].text()
    assert "终桩内底高程 7.500 m" in editor.side_cards["downstream"].text()
    assert "\n起桩内底高程 8.000 m" in editor.side_cards["upstream"].text()
    assert "中点至净内底挖深" in editor.depth_label.text()
    editor.side_buttons["downstream"].click()
    assert editor.fields["inner_width"][1].text() == "2.5" and editor.fields["base_thickness"][1].text() == "0.3"
    assert editor.symmetry.isChecked() and editor.fields["wall_thickness_right"][1].isHidden()
    editor.fields["wall_thickness_left"][1].setText("0.33")
    assert editor.preview.geometry_model.structure["outer"].area > 0
    editor.outlines.click()
    assert {"上游断面", "下游断面"} <= {item.toolTip() for item in editor.preview.scene().items()}
    editor.calculator_toggle.click()
    assert editor.calculator.isVisible()
    editor.calculator_toggle.click()
    saved = panel.to_project_dict()
    assert saved["ui_state"]["connection_draft"]["rows"][candidate["candidate_id"]]["selected"]
    assert panel._show_connection_editor(candidate["candidate_id"])
    editor = panel.connection_page.widget()
    assert editor.fields["inner_width"][1].text() == "2.5" and "下游" in editor.parameters.title()
    editor.apply_current_button.click()
    applied = assets(panel._inputs)[candidate["candidate_id"]]
    assert applied["section"]["inner_width"] == 2.5
    assert applied["section"]["base_thickness"] == .3
    assert applied["section"]["wall_thickness_left"] == applied["section"]["wall_thickness_right"] == .33
    assert panel._connection_draft_state is None


@pytest.mark.parametrize("make_project", [missing_ip_source, round_culverts_with_gate])
def test_estimate_omit_reopen_refresh_restore_and_confirm_preserves_real_geometry(make_project):
    project = make_project()
    initial = estimated(project)
    candidate = initial["transition_candidates"][0]
    identifier = candidate["candidate_id"]
    estimate_id, = candidate["estimated_asset_ids"]
    omitted = restore_inputs(serialize_inputs(decide(initial, identifier, "omit")))
    assert not assets(omitted)[estimate_id]["enabled"]
    assert not connection_needs_settings(omitted["transition_candidates"][0])
    refreshed, report = replay_transition_connections(import_workbench_project(project), omitted)
    assert report["replayed"] and not report["pending_review"]
    refreshed = estimate_workbench_project_connections(refreshed, project)
    assert not assets(refreshed)[estimate_id]["enabled"]
    restored = decide(refreshed, identifier, "restore")
    before = assets(restored)[estimate_id]
    assert before["enabled"] and before["source_type"] == "自动估算连接段"
    official = decide(restored, identifier, "confirm_estimate")
    after = assets(official)[estimate_id]
    assert (before["section"], before["construction"]) == (after["section"], after["construction"])
    assert after["source_type"] != "自动估算连接段" and after["transition_candidate_id"] == identifier
    assert not any(r["asset_id"] == estimate_id for r in official["connector_estimates"])
    assert official["transition_candidates"][0]["status"] == "applied"


def test_filtered_batch_can_omit_and_restore_a_gap_with_no_elevations(ui):
    data = adjacent_channels()
    gap, = data["transition_candidates"]
    gap["profile"] = None
    extra = {**deepcopy(gap), "candidate_id": "other", "status": "covered"}
    data["transition_candidates"].append(extra)
    dialog = TransitionConnectionsDialog(data)
    next(b for b in dialog.filters.buttons() if b.text() == "待设置").click()
    assert dialog.table.isRowHidden(1)
    dialog.batch_kind.setCurrentIndex(dialog.batch_kind.findData("omit"))
    dialog.select_ready_button.click()
    dialog.batch_button.click()
    omitted = dialog.updated_inputs
    assert omitted["transition_candidates"][0]["omit_from_quantity"]
    assert not omitted["transition_candidates"][1].get("omit_from_quantity")
    assert not [task for task in preparation_snapshot(omitted).tasks if task.action == "transition"]
    dialog = TransitionConnectionsDialog(omitted)
    next(b for b in dialog.filters.buttons() if b.text() == "不计").click()
    dialog.batch_kind.setCurrentIndex(dialog.batch_kind.findData("restore"))
    dialog.select_ready_button.click()
    dialog.batch_button.click()
    assert connection_needs_settings(dialog.updated_inputs["transition_candidates"][0])


@pytest.mark.parametrize("button", [True, False])
def test_estimate_workspace_confirms_only_after_explicit_apply(ui, button):
    from 土石方计算.services.structure_quantities import structure_category
    app, create, _, _ = ui
    panel = create()
    panel._inputs = estimated(missing_ip_source())
    panel._refresh_assets()
    panel.show()
    candidate, = panel._inputs["transition_candidates"]
    estimate_id, = candidate["estimated_asset_ids"]
    row = next(r for r in panel._section_preparation().rows if r.transition_id == candidate["candidate_id"])
    panel._open_section_preparation_item(row.route_id, row.asset_id)
    app.processEvents()
    assert panel.connection_banner.isVisible() and panel.confirm_estimate_button.isVisible()
    assert structure_category({}, assets(panel._inputs)[estimate_id]) == "连接段估算"
    if button:
        panel.confirm_estimate_button.click()
    else:
        editor = panel._section_workspace
        edit = editor._parameter_edits["construction.working_space_left"]
        edit.selectAll()
        QTest.keyClicks(edit, "0.76")
        assert panel._inputs["transition_candidates"][0]["status"] == "estimated"
        editor.apply_button.click()
        assert assets(panel._inputs)[estimate_id]["construction"]["working_space_left"] == .76
    assert panel._inputs["transition_candidates"][0]["status"] == "applied"
    assert structure_category({}, assets(panel._inputs)[estimate_id]) == "明渠-矩形"
    assert not panel._inputs.get("connector_estimates")


def test_mixed_pipe_axis_jump_and_connection_open_different_editors(ui):
    from test_section_workbench_axis_continuity import pipe_input
    _, create, _, _ = ui
    data = adjacent_channels()
    data["networks"].extend(pipe_input()[0]["networks"])
    panel = create()
    panel._inputs = data
    panel._refresh_assets()
    tasks = panel._section_preparation().tasks
    transition = next(t for t in tasks if t.action_label == "渐变与衔接缺口")
    pipe = next(t for t in tasks if t.action_label == "管线纵断面衔接")
    panel._open_section_task(transition)
    assert panel.section_views.currentWidget() is panel.connection_page
    panel._open_section_task(pipe)
    assert panel.section_views.currentWidget() is panel.pipe_profile_page


@pytest.mark.parametrize("shape", ["rectangular_channel", "trapezoidal_channel", "rectangular_culvert"])
def test_bulk_channel_and_culvert_dimensions_reach_construction_objects(ui, shape):
    data = adjacent_channels()
    if shape == "trapezoidal_channel":
        upstream = data["networks"][0]["assets"][0]
        upstream["section_type"] = shape
        upstream["section"]["inner_side_slope"] = 1.25
    dialog = TransitionConnectionsDialog(data)
    dialog.batch_kind.setCurrentIndex(dialog.batch_kind.findData(shape))
    dialog.select_ready_button.click()
    dialog.batch_diameter.setText("3.6")
    dialog.batch_height.setText("1.8")
    dialog.batch_button.click()
    dialog.apply_button.click()
    assert dialog.updated_inputs is not None, dialog.status_label.text()
    asset = assets(dialog.updated_inputs)[data["transition_candidates"][0]["candidate_id"]]
    assert asset["section_type"] == shape
    assert (asset["section"]["inner_width"], asset["section"]["inner_height"]) == (3.6, 1.8)
    if shape == "trapezoidal_channel":
        assert asset["section"]["inner_side_slope"] == 1.25


def test_trapezoid_batch_checks_slope_before_staging_and_uses_explicit_value(ui):
    data = adjacent_channels()
    dialog = TransitionConnectionsDialog(data)
    dialog.batch_kind.setCurrentIndex(dialog.batch_kind.findData("trapezoidal_channel"))
    dialog.batch_diameter.setText("2.0")
    dialog.batch_height.setText("1.2")
    for invalid in ("", "-1", "abc"):
        dialog.batch_slope.setText(invalid)
        dialog.batch_button.click()
        assert "内边坡比 m" in dialog.status_label.text()
        assert dialog._section_choices[0].currentData() == "rectangular_channel"
    dialog.batch_slope.setText("1.5")
    dialog.batch_button.click()
    dialog.apply_button.click()
    asset = assets(dialog.updated_inputs)[data["transition_candidates"][0]["candidate_id"]]
    assert asset["section"]["inner_side_slope"] == 1.5


def test_batch_kind_switch_leaves_clean_dialog_and_checkmarks_intact(ui):
    data = adjacent_channels()
    first, = data["transition_candidates"]
    data["transition_candidates"].append({**deepcopy(first), "candidate_id": "second"})
    dialog = TransitionConnectionsDialog(data)
    for method in ("rectangular_channel", "omit", "restore", "trapezoidal_channel"):
        dialog.batch_kind.setCurrentIndex(dialog.batch_kind.findData(method))
        assert not dialog._has_draft() and dialog.pending_state() is None
    assert dialog.selected_rows() == [0, 1]
    dialog.table.item(1, 0).setCheckState(Qt.Unchecked)
    dialog.batch_kind.setCurrentIndex(dialog.batch_kind.findData("restore"))
    dialog.batch_kind.setCurrentIndex(dialog.batch_kind.findData("rectangular_channel"))
    assert dialog.selected_rows() == [0] and dialog._has_draft()


def test_ledger_decisions_commit_immediately_preserving_other_rows_and_survive_close(ui, monkeypatch):
    _, create, _, _ = ui
    panel = create()
    data = estimated(missing_ip_source())
    data["transition_candidates"].append(adjacent_channels()["transition_candidates"][0])
    panel._inputs = data
    panel._refresh_assets()

    def review(dialog):
        dialog.show()
        dialog.table.selectRow(1)
        choice = dialog._section_choices[1]
        choice.setCurrentIndex(choice.findData("rectangular_channel"))
        dialog.fields["inner_width"][1].setText("2.35")
        dialog.table.selectRow(0)
        for button, omitted in ((dialog.omit_button, True), (dialog.omit_button, False)):
            button.click()
            assert dialog.isVisible()
            assert bool(panel._inputs["transition_candidates"][0].get("omit_from_quantity")) == omitted
            assert f"不计 {int(omitted)} 个" in dialog.summary_label.text()
        dialog.confirm_button.click()
        assert dialog.isVisible() and panel._inputs["transition_candidates"][0]["status"] == "applied"
        assert dialog.table.item(0, 7).text() == "已采用"
        dialog.table.selectRow(1)
        assert dialog.fields["inner_width"][1].text() == "2.35"
        dialog.discard_button.click()
        return dialog.result()

    monkeypatch.setattr(TransitionConnectionsDialog, "exec", review)
    panel.open_transition_connections()
    assert panel._inputs["transition_candidates"][0]["status"] == "applied"
    assert panel._connection_draft_state is None


def test_circular_channel_card_and_missing_midpoint_ground(ui):
    from app_渠系计算前端.earthwork.connection_comparison import midpoint_ground, side_description
    data = adjacent_channels()
    candidate, = data["transition_candidates"]
    circular = {"kind": "open_channel", "section_type": "circular_channel", "section": {"inner_diameter": 1.4}}
    assert "内径1.4" in side_description(candidate, 0, circular, 10)
    ground = terrain()
    assert midpoint_ground(ground, {**candidate, "station_start": 25, "station_end": 25.0001}) is None
    candidate["plan_alignment"] = {"elements": []}
    dialog = TransitionConnectionsDialog(data, candidate_id=candidate["candidate_id"], inline=True, terrain=ground)
    assert "中点地形缺测" in dialog.depth_label.text()
    assert "高程依据" in dialog.source_note.text() and "源节点" in dialog.source_note.text()
    assert dialog.apply_current_button.property("ewRole") == "primary"


def test_omit_and_confirm_flow_through_calculation_and_excel(tmp_path):
    from openpyxl import load_workbook
    from test_section_workbench_ui import inputs as channel_inputs
    from 土石方计算.io.section_exporter import export_section_result
    from 土石方计算.services.workbench_calculator import calculate_workbench
    data = estimated(missing_ip_source())
    candidate, = data["transition_candidates"]
    identifier = candidate["candidate_id"]
    estimate_id, = candidate["estimated_asset_ids"]
    data["networks"] = [*channel_inputs()["networks"],
                        *(n for n in data["networks"] if n["network_id"] == estimate_id)]
    for label, state in (("估算", data), ("不计", decide(data, identifier, "omit")),
                         ("核定", decide(data, identifier, "confirm_estimate"))):
        _, result = calculate_workbench(terrain(), state)
        assert (estimate_id in {r["asset_id"] for r in result["assets"]}) == (label != "不计")
        path = tmp_path / (label + ".xlsx")
        export_section_result(result, path)
        book = load_workbook(path, read_only=True, data_only=True)
        try:
            header, record = book["连接段"].values
            detail = dict(zip(header, record))
            assert detail["来源"] == "建筑物衔接缺口"
            assert detail["计量状态"] == {"估算": "估算已计", "不计": "本次不计", "核定": "已计"}[label]
            categories = {row[0] for row in book["结构分类汇总"].values}
            assert ("连接段估算" in categories) == (label == "估算")
        finally:
            book.close()


def test_route_chart_click_hits_connection_after_profile_redraw(ui):
    app, create, _, _ = ui
    panel = create()
    panel._inputs = adjacent_channels()
    panel._refresh_assets()
    panel.show()
    key, = panel._channel_profile_groups
    panel._show_channel_profile(key)
    app.processEvents()
    chart = panel.route_profile_page.chart
    chart.set_data([([0., 25.], [8., 7.5])])
    plot, left, right, *_ = chart._layout()
    point = QPoint(round(plot.left() + (12.5-left)*plot.width()/(right-left)), round(plot.center().y()))
    assert "长度 5 m" in chart._boundary_hint(point)
    QTest.mouseClick(chart, Qt.LeftButton, pos=point)
    wait_for(app, lambda: panel.section_views.currentWidget() is panel.connection_page)
    assert panel.connection_page.widget().focus_id == panel._inputs["transition_candidates"][0]["candidate_id"]
