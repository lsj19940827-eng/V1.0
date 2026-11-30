"""Public workbench actions preserve local connection choices on source refresh."""
import json

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from app_渠系计算前端.earthwork.channel_size_calculator import RectangularChannelCalculator
from app_渠系计算前端.earthwork.transition_connections_dialog import TransitionConnectionsDialog
from test_section_workbench_ui import ui
from test_workbench_transition_connections import round_culverts_with_gate, transition_source
from 土石方计算.services import estimated_connections
from 土石方计算.services.design_profiles import evaluate_profile
from 土石方计算.services.workbench_identity import source_project_hash


def connections(panel):
    return [asset for _, asset in panel._all_assets() if asset.get("transition_candidate_id")]


@pytest.mark.parametrize("named", [False, True])
def test_public_import_button_refreshes_connection_beds_and_keeps_user_selection(ui, monkeypatch, named):
    app, create, _, warnings = ui
    source = transition_source()
    if named:
        source["merged_panel"]["project_settings"] = {"channel_name": "连接重读工程"}
    panel = create(project_provider=lambda: source)
    # An existing project may contain a confirmed choice made before estimates.
    with monkeypatch.context() as legacy:
        legacy.setattr(estimated_connections, "add_estimated_connections", lambda inputs, *_: inputs)
        QTest.mouseClick(panel.import_button, Qt.LeftButton)
    assert len(panel._inputs["transition_candidates"]) == 1

    def adopt(dialog):
        dialog.batch_diameter.setText("1.8")
        dialog.set_selected_circular()
        dialog.apply()
        return dialog.result()

    monkeypatch.setattr(TransitionConnectionsDialog, "exec", adopt)
    panel.show()
    panel.section_page_button.click()
    assert panel.preparation_transition_button.isVisible()
    QTest.mouseClick(panel.preparation_transition_button, Qt.LeftButton)
    assert len(connections(panel)) == 1
    identifier = connections(panel)[0]["asset_id"]
    for row, (_, asset) in enumerate(panel._all_assets()):
        if asset.get("transition_candidate_id"):
            panel.table.item(row, 0).setCheckState(Qt.Unchecked)
    app.processEvents()
    assert connections(panel)[0]["enabled"] is False

    # Saving/reopening the editable workbench must retain adopted candidates.
    reopened = create(project_provider=lambda: source)
    reopened.from_project_dict(json.loads(json.dumps(panel.to_project_dict())))
    assert len(connections(reopened)) == 1 and connections(reopened)[0]["enabled"] is False
    for elevation in (115., 120.):
        source["merged_panel"]["calculated_nodes"][1]["bottom_elevation"] = elevation
        QTest.mouseClick(reopened.import_button, Qt.LeftButton)
        app.processEvents()
        current, = connections(reopened)
        assert current["asset_id"] == identifier and current["enabled"] is False
        assert current["section"]["outer_diameter"] == 1.8
        assert evaluate_profile(current, 10.)[0] == elevation
        assert evaluate_profile(current, 15.)[0] == pytest.approx(elevation - 5 / 3000)
        assert reopened._source_hash == source_project_hash(source)
        assert reopened._inputs["transition_candidates"][0]["status"] == "applied"
        connection_networks = [network for network in reopened._inputs["networks"]
            if any(a.get("transition_candidate_id") for a in network["assets"])]
        assert len(connection_networks) == 1
        assert connection_networks[0]["alignment"].start_station == 10.
        assert connection_networks[0]["alignment"].end_station == 15.
        assert not reopened._inputs.get("connector_estimates")
        assert not any(not network["assets"] for network in reopened._inputs["networks"])
    assert not warnings


def test_public_import_estimates_known_connection_and_refreshes_reopened_project(ui):
    app, create, _, warnings = ui
    source = transition_source(inherited_pressure_bottom=True)
    panel = create(project_provider=lambda: source)
    QTest.mouseClick(panel.import_button, Qt.LeftButton)

    def estimate(current):
        record, = current._inputs["connector_estimates"]
        asset, = [asset for _, asset in current._all_assets() if asset["asset_id"] == record["asset_id"]]
        return asset

    asset = estimate(panel)
    assert (asset["station_start"], asset["station_end"], asset["section_type"]) == (10., 15., "rectangular_channel")
    assert panel._inputs["transition_candidates"][0]["status"] == "estimated"
    dialog = TransitionConnectionsDialog(panel._inputs)
    assert dialog.selected_rows() == []
    assert dialog.table.cellWidget(0, 5).currentText() == "矩形明渠"
    dialog.close()
    for row, (_, item) in enumerate(panel._all_assets()):
        if item["asset_id"] == asset["asset_id"]:
            panel.table.item(row, 0).setCheckState(Qt.Unchecked)
    app.processEvents()

    reopened = create(project_provider=lambda: source)
    reopened.from_project_dict(json.loads(json.dumps(panel.to_project_dict())))
    assert not estimate(reopened)["enabled"]
    source["merged_panel"]["calculated_nodes"][1]["bottom_elevation"] = 115.
    QTest.mouseClick(reopened.import_button, Qt.LeftButton)
    app.processEvents()
    refreshed = estimate(reopened)
    assert refreshed["asset_id"] == asset["asset_id"] and not refreshed["enabled"]
    assert evaluate_profile(refreshed, 10.)[0] == 115.
    assert not warnings


def test_round_culvert_estimate_keeps_user_scope_when_project_is_reopened_and_refreshed(ui):
    app, create, _, warnings = ui
    source = round_culverts_with_gate()
    panel = create(project_provider=lambda: source)
    QTest.mouseClick(panel.import_button, Qt.LeftButton)

    def estimated_assets(current):
        records = current._inputs["connector_estimates"]
        ids = {record["asset_id"] for record in records}
        return sorted([asset for _, asset in current._all_assets() if asset["asset_id"] in ids],
                      key=lambda asset: asset["station_start"])

    left, right = estimated_assets(panel)
    assert left["enabled"] and right["enabled"]
    left_id = left["asset_id"]
    table_row = next(row for row, (_, asset) in enumerate(panel._all_assets())
                     if asset["asset_id"] == left_id)
    panel.table.item(table_row, 0).setCheckState(Qt.Unchecked)
    app.processEvents()
    assert not estimated_assets(panel)[0]["enabled"]

    reopened = create(project_provider=lambda: source)
    saved_project = json.loads(json.dumps(panel.to_project_dict()))
    reopened.from_project_dict(saved_project)
    assert not estimated_assets(reopened)[0]["enabled"]
    source["merged_panel"]["calculated_nodes"][1]["bottom_elevation"] = 9.08
    QTest.mouseClick(reopened.import_button, Qt.LeftButton)
    app.processEvents()
    left, right = estimated_assets(reopened)
    assert left["asset_id"] == left_id and not left["enabled"]
    assert right["enabled"]
    assert evaluate_profile(left, 10.)[0] == 9.08
    assert not warnings


def test_round_culvert_estimate_refresh_checks_the_adjoining_culverts_after_restoring_scope(ui):
    app, create, _, warnings = ui
    source = round_culverts_with_gate()
    panel = create(project_provider=lambda: source)
    QTest.mouseClick(panel.import_button, Qt.LeftButton)
    reference_id = panel._inputs["connector_estimates"][0]["reference_asset_id"]
    reference_row = next(row for row, (_, asset) in enumerate(panel._all_assets())
                         if asset["asset_id"] == reference_id)
    panel.table.item(reference_row, 0).setCheckState(Qt.Unchecked)
    app.processEvents()
    source["merged_panel"]["calculated_nodes"][1]["bottom_elevation"] = 9.08
    QTest.mouseClick(panel.import_button, Qt.LeftButton)
    app.processEvents()
    left, right = sorted(panel._inputs["transition_candidates"], key=lambda row: row["station_start"])
    assert left["status"] == "needs_parameters"
    assert right["status"] == "estimated"
    estimate, = panel._inputs["connector_estimates"]
    assert estimate["asset_id"] == right["candidate_id"]
    assert not warnings


def test_connection_uses_adjacent_culvert_dimensions_after_public_import(ui, monkeypatch):
    app, create, _, warnings = ui
    source = transition_source()
    for node in source["merged_panel"]["calculated_nodes"][-2:]:
        node.update(name="下游暗涵", structure_type="暗涵-矩形", flow_section="2",
                    section={"inner_width": 3.25, "inner_height": 2.4, "base_thickness": .28})
    panel = create(project_provider=lambda: source)
    QTest.mouseClick(panel.import_button, Qt.LeftButton)
    app.processEvents()
    candidate, = panel._inputs["transition_candidates"]
    assert candidate["source_types"] == ["隧洞-圆拱直墙型", "暗涵-矩形"]

    def adopt(dialog):
        if dialog.edit_existing_button.isEnabled():
            dialog.edit_existing_button.click()
        choice = dialog.table.cellWidget(0, 5)
        choice.setCurrentIndex(choice.findData("rectangular_culvert"))
        assert float(dialog.fields["inner_width"][1].text()) == 3.25
        assert float(dialog.fields["inner_height"][1].text()) == 2.4
        assert float(dialog.fields["base_thickness"][1].text()) == .28
        assert dialog.calculator.isHidden()
        dialog.apply_current_button.click()
        return dialog.result()

    monkeypatch.setattr(TransitionConnectionsDialog, "exec", adopt)
    panel.open_transition_connections(candidate_id=candidate["candidate_id"])
    result, = connections(panel)
    assert result["section_type"] == "rectangular_culvert"
    assert result["flow_section"] == "2"
    assert result["section"]["inner_width"] == 3.25
    assert result["section"]["inner_height"] == 2.4
    assert result["section"]["base_thickness"] == .28
    assert (result["station_start"], result["station_end"]) == (10., 15.)
    assert evaluate_profile(result, 10.)[0] == 100.
    assert not warnings


def test_connection_adopts_calculated_dimensions_without_adjacent_channel_or_culvert(ui, monkeypatch):
    app, create, _, warnings = ui
    source = transition_source()
    for node in source["merged_panel"]["calculated_nodes"]:
        if not node.get("is_transition"):
            node.update(flow=2., flow_section="2")
    panel = create(project_provider=lambda: source)
    QTest.mouseClick(panel.import_button, Qt.LeftButton)
    app.processEvents()
    candidate, = panel._inputs["transition_candidates"]
    assert candidate["status"] == "needs_parameters"
    dimensions = []

    def adopt(dialog):
        calculator = dialog.findChild(RectangularChannelCalculator)
        assert calculator is not None and not calculator.isHidden()
        calculator.dimensions_applied.connect(lambda width, height: dimensions.append((width, height)))
        assert float(calculator.fields["flow"].text()) == 2.
        calculator.fields["increase_percent"].setText("35")
        calculator.calculate_button.click()
        assert "2.700 m³/s" in calculator.result_label.text()
        calculator.apply_button.click()
        dialog.apply_current_button.click()
        return dialog.result()

    monkeypatch.setattr(TransitionConnectionsDialog, "exec", adopt)
    panel.open_transition_connections(candidate_id=candidate["candidate_id"])
    result, = connections(panel)
    assert result["section_type"] == "rectangular_channel"
    assert result["flow_section"] == "2"
    expected, = dimensions
    assert (result["section"]["inner_width"], result["section"]["inner_height"]) == pytest.approx(expected)
    assert (result["station_start"], result["station_end"]) == (10., 15.)
    assert evaluate_profile(result, 15.)[0] == pytest.approx(100. - 5 / 3000)
    assert not warnings
