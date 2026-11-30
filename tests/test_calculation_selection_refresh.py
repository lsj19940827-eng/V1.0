"""Refresh local construction slices against new source geometry and elevations."""
from copy import deepcopy
import json

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from app_渠系计算前端.earthwork.workbench_parameters import AssetParameterDialog
from 土石方计算.adapters.workbench_sources import import_workbench_project
from 土石方计算.services.calculation_selection import replay_calculation_selection
from 土石方计算.services.construction_defaults import apply_assumed_construction
from 土石方计算.services.design_profiles import evaluate_profile
from 土石方计算.services.drawing_bindings import _slice
from test_workbench_supplement_refresh import snapshot
from test_section_workbench_ui import ui


def imported(source):
    value = import_workbench_project(source)
    apply_assumed_construction(value)
    return value


def prior_choices():
    previous = imported(snapshot(kind="明渠-矩形"))
    network = previous["networks"][0]
    middle = _slice(network, network["assets"][0], 110., 130.)
    middle["enabled"] = False
    middle["construction"]["working_space_left"] = 1.25
    middle["construction"]["excavation_clearance"] = .3
    middle.setdefault("drawing_user_overrides", {})["construction.working_space_left"] = 1.25
    middle.setdefault("parameter_sources", {})["construction.excavation_clearance"] = "用户覆盖：施工参数编辑"
    # This unrelated stale net size must never replace new source dimensions.
    middle["section"]["inner_width"] = 999.
    return previous


def serial(value):
    return json.dumps(value, sort_keys=True, default=lambda item: item.to_dict())


def test_split_inclusion_and_only_explicit_construction_replay_on_new_beds_and_net_sizes():
    previous = prior_choices()
    source = snapshot(kind="明渠-矩形")
    for node in source["water_profile_panel"]["calculated_nodes"]:
        node["bottom_elevation"] += 2.
        node["section_params"]["B"] = 3.
    current = imported(source)
    current["networks"][0]["assets"][0]["construction"]["excavation_clearance"] = .8
    current["networks"][0]["assets"][0]["source_tunnel_parameter_paths"] = ["construction.excavation_clearance"]
    before = serial(current)
    result, report = replay_calculation_selection(current, previous)
    assets = result["networks"][0]["assets"]
    assert [(a["station_start"], a["station_end"], a.get("enabled", True)) for a in assets] == [
        (100., 110., True), (110., 130., False), (130., 140., True)]
    assert [a["section"]["inner_width"] for a in assets] == [3., 3., 3.]
    assert assets[1]["construction"]["working_space_left"] == 1.25
    assert assets[1]["construction"]["excavation_clearance"] == .8
    assert report["source_fields_preferred"][0]["fields"] == ["construction.excavation_clearance"]
    assert evaluate_profile(assets[1], 110.)[0] == 12.1
    assert evaluate_profile(assets[1], 130.)[0] == 12.3
    assert serial(current) == before and not report["warnings"]


def test_new_source_intervals_without_old_choices_keep_current_defaults():
    source = snapshot(kind="明渠-矩形")
    nodes = source["water_profile_panel"]["calculated_nodes"]
    nodes[0].update(x=-10., station_MC=90.)
    nodes[-1].update(x=50., station_MC=150.)
    result, report = replay_calculation_selection(imported(source), prior_choices())
    assert [(a["station_start"], a["station_end"], a.get("enabled", True))
            for a in result["networks"][0]["assets"]] == [
        (90., 100., True), (100., 110., True), (110., 130., False), (130., 140., True), (140., 150., True)]
    assert not report["warnings"]


def test_unmatched_or_conflicting_source_selection_is_visible_without_transferring_it():
    previous = prior_choices()
    source = snapshot(kind="明渠-矩形", identity="different")
    result, report = replay_calculation_selection(imported(source), previous)
    assert report["warnings"] and len(result["networks"][0]["assets"]) == 1
    assert result["networks"][0]["assets"][0].get("enabled", True)
    assert result["unmatched_calculation_selection"] == report["warnings"]
    duplicate = deepcopy(previous["networks"][0]["assets"][1])
    duplicate["enabled"] = True
    previous["networks"][0]["assets"].append(duplicate)
    result, report = replay_calculation_selection(imported(snapshot(kind="明渠-矩形")), previous)
    assert any("冲突" in row["message"] for row in report["warnings"])
    assert all(a.get("enabled", True) for a in result["networks"][0]["assets"])


def test_public_range_edit_and_inclusion_survive_refresh_and_saved_reopen_on_new_elevations(ui, monkeypatch):
    app, create, _, warnings = ui
    source = snapshot(kind="明渠-矩形")
    panel = create(project_provider=lambda: source)
    QTest.mouseClick(panel.import_button, Qt.LeftButton)

    def edit(dialog):
        dialog.start.setText("110")
        dialog.end.setText("130")
        dialog.fields["construction.working_space_left"].setText("1.25")
        dialog.accept()
        return dialog.result()

    monkeypatch.setattr(AssetParameterDialog, "exec", edit)
    panel.table.selectRow(0)
    panel.edit_parameters()
    for row, (_, asset) in enumerate(panel._all_assets()):
        if asset["station_start"] == 110.:
            panel.table.item(row, 0).setCheckState(Qt.Unchecked)
    app.processEvents()
    reopened = create(project_provider=lambda: source)
    reopened.from_project_dict(json.loads(json.dumps(panel.to_project_dict())))
    for node in source["water_profile_panel"]["calculated_nodes"]:
        node["bottom_elevation"] += 2.
        node["section_params"]["B"] = 3.
    QTest.mouseClick(reopened.import_button, Qt.LeftButton)
    app.processEvents()
    assets = [asset for _, asset in reopened._all_assets()]
    assert [(a["station_start"], a["station_end"], a.get("enabled", True)) for a in assets] == [
        (100., 110., True), (110., 130., False), (130., 140., True)]
    assert assets[1]["construction"]["working_space_left"] == 1.25
    assert assets[1]["section"]["inner_width"] == 3.
    assert evaluate_profile(assets[1], 110.)[0] == 12.1
    assert evaluate_profile(assets[1], 130.)[0] == 12.3
    final = create(project_provider=lambda: source)
    final.from_project_dict(json.loads(json.dumps(reopened.to_project_dict())))
    final_assets = [asset for _, asset in final._all_assets()]
    assert [(a["station_start"], a["station_end"], a.get("enabled", True)) for a in final_assets] == [
        (100., 110., True), (110., 130., False), (130., 140., True)]
    assert final_assets[1]["construction"]["working_space_left"] == 1.25
    assert evaluate_profile(final_assets[1], 110.)[0] == 12.1
    assert not warnings
