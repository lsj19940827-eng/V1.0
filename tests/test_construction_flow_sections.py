"""Hydraulic flow sections remain separate through construction and quantities."""
from copy import deepcopy

import numpy as np
import pytest

from 土石方计算.adapters.workbench_sources import import_workbench_project
from 土石方计算.io.concise_quantities import quantity_records
from 土石方计算.models.terrain import TINModel
from 土石方计算.services.design_profiles import evaluate_profile
from 土石方计算.services.pipe_construction_objects import construction_objects
from 土石方计算.services.section_scheme_bindings import (
    apply_section_scheme, edit_current_section_parameters, replay_section_schemes,
    replay_unbound_flow_section_parameters, validate_section_scheme_bindings,
)
from 土石方计算.services.workbench_calculator import calculate_workbench
from test_section_workbench_ui import ui


def _project(kind, *, origin=0.):
    nodes = []
    for flow, width, stations in ((1, 2., (0., 9.)), ("2", 3., (10., 20.))):
        for offset in stations:
            station = origin + offset
            nodes.append({
                "profile_row_id": f"row-{station:g}", "name": "同名建筑物",
                "structure_type": kind, "flow_section": flow, "station_MC": station,
                "x": offset, "y": 0., "bottom_elevation": 8., "structure_height": 2.,
                "top_elevation": 10., "section_params": {"B": width, "D": width, "m": 1.},
            })
    return {"water_profile_panel": {"calculated_nodes": nodes}}


def _assets(inputs):
    return [asset for network in inputs["networks"] for asset in network["assets"]]


@pytest.mark.parametrize("kind", ("明渠-梯形", "暗涵-矩形", "渡槽-矩形", "隧洞-圆形", "倒虹吸"))
def test_same_name_construction_is_partitioned_at_the_flow_section_boundary(kind):
    project = _project(kind)
    project["water_profile_panel"]["calculated_nodes"][1]["flow_section"] = "1.0"
    first, second = _assets(import_workbench_project(project))
    assert first["asset_id"] != second["asset_id"]
    assert first["source_identity"] != second["source_identity"]
    assert [(asset["flow_section"], asset["station_start"], asset["station_end"])
            for asset in (first, second)] == [("1", 0., 10.), ("2", 10., 20.)]
    assert [asset["section"]["inner_width"] for asset in (first, second)] == [2., 3.]


def test_named_culverts_with_explicit_exit_and_entry_keep_physical_endpoints():
    project = _project("暗涵-矩形")
    nodes = project["water_profile_panel"]["calculated_nodes"]
    nodes[1]["in_out"] = "出口"
    nodes[2]["in_out"] = "进口"
    first, second = _assets(import_workbench_project(project))
    assert first["station_end"] == 9.
    assert second["station_start"] == 10.


def test_specialist_siphon_axis_keeps_one_alignment_across_flow_sections():
    project = _project("倒虹吸", origin=100.)
    project["siphon_manager_data"] = {"siphons": {"同名建筑物": {
        "longitudinal_nodes": [{"chainage": 0., "elevation": 5.},
                               {"chainage": 20., "elevation": 7.}],
    }}}
    inputs = import_workbench_project(project)
    first, second = _assets(inputs)
    assert [asset["flow_section"] for asset in (first, second)] == ["1", "2"]
    assert [asset["section"]["inner_diameter"] for asset in (first, second)] == [2., 3.]
    assert evaluate_profile(first, 100.)[0] == pytest.approx(5.)
    assert evaluate_profile(first, 110., "left")[0] == pytest.approx(6.)
    assert evaluate_profile(second, 110.)[0] == pytest.approx(6.)
    assert evaluate_profile(second, 120., "left")[0] == pytest.approx(7.)
    assert [len(members) for members in construction_objects(inputs).values()] == [1, 1]


def test_each_flow_section_uses_its_own_structure_quantity_parameters():
    inputs = import_workbench_project(_project("暗涵-矩形"))
    for asset, thickness in zip(_assets(inputs), (.2, .4)):
        asset["section"].update(base_thickness=thickness, roof_thickness=thickness,
                                wall_thickness_left=thickness, wall_thickness_right=thickness)
        asset["construction"].update(target_mode="restore_terrain",
            working_space_left=.5, working_space_right=.5, bedding_thickness=.1,
            bedding_extension=.2, excavation_slope_left=0., excavation_slope_right=0.)
    ground = TINModel(np.array([[-10., -10., 12.], [30., -10., 12.],
                                [30., 10., 12.], [-10., 10., 12.]]),
                      np.array([[0, 1, 2], [0, 2, 3]]))
    _, payload = calculate_workbench(ground, inputs, accuracy={"profile_step": 5., "max_refinements": 1})
    items = {row["flow_section"]: row["quantity"] for row in payload["quantity_items"]
             if row["component_id"] == "concrete"}
    assert items == pytest.approx({"1": (2.4 * 2.4 - 2. * 2.) * 10.,
                                   "2": (3.8 * 2.8 - 3. * 2.) * 10.})
    concrete_labels = [row[0] for row in quantity_records(payload) if row[2] == "结构混凝土"]
    assert len(concrete_labels) == 2
    assert any(label.startswith("同名建筑物（流量段 1）") for label in concrete_labels)
    assert any(label.startswith("同名建筑物（流量段 2）") for label in concrete_labels)


@pytest.mark.parametrize("bound_scheme", [False, True])
def test_legacy_adopted_parameters_are_replayed_only_on_originally_covered_stations(bound_scheme):
    project = _project("暗涵-矩形")
    legacy = deepcopy(project)
    for node in legacy["water_profile_panel"]["calculated_nodes"]:
        node.pop("flow_section")
    previous = import_workbench_project(legacy)
    asset, = _assets(previous)
    asset["original_fields"]["records"] = deepcopy(project["water_profile_panel"]["calculated_nodes"])
    options = dict(route_id=previous["networks"][0]["network_id"], asset_id=asset["asset_id"],
                   station_start=4., station_end=16., overrides={"section.base_thickness": .42})
    if bound_scheme:
        scheme = {"scheme_id": "test-culvert", "title": "旧涵洞断面", "section_types": ["rectangular_culvert"],
                  "source_sha256": "a" * 64, "fields": {"section.roof_thickness": .4}}
        previous = apply_section_scheme(previous, scheme=scheme, **options)
    else:
        previous, _ = edit_current_section_parameters(previous, **options)
    before = deepcopy(_assets(previous))

    current = import_workbench_project(project)
    replay = replay_section_schemes if bound_scheme else replay_unbound_flow_section_parameters
    updated = replay(current, previous)
    assert [(part["flow_section"], part["station_start"], part["station_end"],
             part["section"].get("base_thickness")) for part in _assets(updated)] == [
         ("1", 0., 4., None), ("1", 4., 10., .42), ("2", 10., 16., .42), ("2", 16., 20., None)]
    assert _assets(previous) == before
    if bound_scheme:
        assert validate_section_scheme_bindings(updated)["valid"]


def test_partial_flow_section_edit_survives_repeated_design_import():
    project = _project("暗涵-矩形")
    previous = import_workbench_project(project)
    _, second = _assets(previous)
    previous, _ = edit_current_section_parameters(
        previous, route_id=previous["networks"][0]["network_id"], asset_id=second["asset_id"],
        station_start=14., station_end=16., overrides={"section.base_thickness": .42})
    updated = replay_unbound_flow_section_parameters(import_workbench_project(project), previous)
    assert [(part["flow_section"], part["station_start"], part["station_end"],
             part["section"].get("base_thickness")) for part in _assets(updated)] == [
         ("1", 0., 10., None), ("2", 10., 14., None), ("2", 14., 16., .42), ("2", 16., 20., None)]


def test_applied_gate_dimensions_survive_the_same_project_import(ui):
    _, create, _, warnings = ui
    project = _project("明渠-梯形")
    project["water_profile_panel"]["calculated_nodes"].insert(2, {
        "profile_row_id": "gate-row", "name": "分水闸", "structure_type": "分水闸",
        "flow_section": "1", "station_MC": 9.5, "x": 9.5, "y": 0., "bottom_elevation": 8.,
    })
    panel = create(project_provider=lambda: project)
    assert panel.import_current_project()
    owner, asset = next((owner, asset) for owner, asset in panel._all_assets() if asset.get("kind") == "gate")
    section = {"inner_width": 2.7, "inner_height": 1.6, "base_thickness": .36}
    construction = {"gate_length": 2.3, "gate_lining_multiplier": 1.8}
    candidate = deepcopy(asset)
    candidate["section"].update(section)
    candidate["construction"].update(construction)
    panel._apply_gate_section((owner["network_id"], asset["asset_id"]), candidate)

    assert panel.import_current_project()
    restored, = [asset for _, asset in panel._all_assets() if asset.get("kind") == "gate"]
    assert {key: restored["section"][key] for key in section} == section
    assert {key: restored["construction"][key] for key in construction} == construction
    assert not warnings


@pytest.mark.parametrize("legacy", (False, True))
def test_refreshed_gate_source_dimensions_preserve_only_user_overrides(ui, legacy):
    _, create, _, _ = ui
    project = _project("明渠-梯形")
    gate_node = {"profile_row_id": "gate-row", "name": "分水闸", "structure_type": "分水闸",
                 "flow_section": "1", "station_MC": 9.5, "x": 9.5, "y": 0., "bottom_elevation": 8.,
                 "section": {"inner_width": 2.4, "inner_height": 1.5}, "gate_length": 4.}
    project["water_profile_panel"]["calculated_nodes"].insert(2, gate_node)
    panel = create(project_provider=lambda: project)
    assert panel.import_current_project()
    current, = [asset for _, asset in panel._all_assets() if asset.get("kind") == "gate"]
    current["section"]["inner_width"] = 2.7
    current["construction"]["gate_lining_basis"] = "rectangular_channel_default"
    if legacy:
        current.pop("gate_source_parameters")
    else:
        current["gate_user_overrides"] = ["section.inner_width", "construction.gate_lining_basis"]

    gate_node["section"].update(inner_width=3., inner_height=1.8)
    gate_node.update(gate_length=5., gate_lining_multiplier=1.8)
    project["water_profile_panel"]["extra_caches"] = {"custom_struct_thickness": {
        "rect_channel": {"wall_t": .21}, "trap_channel": {"wall_t": .23}}}
    assert panel.import_current_project()

    refreshed, = [asset for _, asset in panel._all_assets() if asset.get("kind") == "gate"]
    assert refreshed["section"] == {"inner_width": 2.7, "inner_height": 1.8}
    assert refreshed["construction"] == {"gate_length": 5., "gate_lining_multiplier": 1.8}
    assert refreshed["gate_user_overrides"] == ["section.inner_width"]
    assert refreshed["water_profile_lining"]["base_thickness"] == .21
    assert refreshed["gate_source_parameters"] == {"section.inner_width": 3., "section.inner_height": 1.8,
                                        "construction.gate_length": 5., "construction.gate_lining_multiplier": 1.8}
