"""Native source ranges and construction adoption, without terrain or Qt."""
from copy import deepcopy
import json

import pytest

from 土石方计算.adapters.workbench_sources import estimate_workbench_project_connections, import_workbench_project
from 土石方计算.services.design_profiles import evaluate_profile
from 土石方计算.services.network_alignment import build_ip_alignment
from 土石方计算.services.transition_connections import (
    apply_transition_candidates, automatically_apply_same_section_connections,
    collect_transition_candidates, replay_transition_connections, transition_section_defaults,
)


def node(kind, name, station, *, diameter=1.3, bottom=100., slope=1 / 3000):
    pressure = kind in {"有压管道", "顶管", "定向钻"}
    return {"profile_row_id": f"{name}-{station}", "structure_type": kind, "name": name,
        "station_MC": float(station), "x": float(station), "y": 0.,
        "bottom_elevation": bottom, "top_elevation": 102. if not pressure else 0.,
        "structure_height": 0. if pressure else 2., "slope_i": slope,
        "section_params": {"D": diameter, "B": 1.8, "H_total": 2., "H_straight": 1.1, "theta_deg": 180.}}


def source(nodes):
    return {"merged_panel": {"calculated_nodes": nodes}}


def snapshot(inputs):
    return json.dumps(inputs, sort_keys=True, allow_nan=False, default=lambda x: x.to_dict())


def pressure_source(*, jacking_diameter=1.3):
    return source([node("有压管道", "前段", s) for s in (0., 10.)]
        + [node("顶管", "穿路", s, diameter=jacking_diameter) for s in (20., 30.)]
        + [node("有压管道", "后段", s) for s in (40., 50.)])


def pipes(inputs):
    return [a for n in inputs["networks"] for a in n["assets"] if a["kind"] == "pipe"]


def test_native_pressure_runs_reach_exact_trenchless_boundaries_without_filling_jacking():
    original = pressure_source()
    before = deepcopy(original)
    imported = import_workbench_project(original)
    assert original == before
    assert [(a["station_start"], a["station_end"]) for a in pipes(imported)] == [(0., 20.), (30., 50.)]
    excluded, = imported["excluded"]
    assert (excluded["station_start"], excluded["station_end"]) == (20., 30.)
    assert excluded["code"] == "trenchless_no_earthwork_v1"
    assert not imported["transition_candidates"]


def test_unknown_or_changed_diameter_does_not_infer_an_unstated_connector():
    imported = import_workbench_project(pressure_source(jacking_diameter=1.2))
    assert [(a["station_start"], a["station_end"]) for a in pipes(imported)] == [(0., 10.), (40., 50.)]
    assert any(r["code"] == "unassigned_design_range" for r in imported["diagnostics"])


def test_single_point_culvert_without_bounded_extent_remains_pending():
    project = source([node("暗涵-矩形", "单点暗涵", 0.)] +
                     [node("有压管道", "下游管段", s, bottom=0.) for s in (10., 20.)])
    inputs = estimate_workbench_project_connections(import_workbench_project(project), project)
    pending, = [record for record in inputs["excluded"] if record["code"] == "estimated_connection_pending"]
    assert pending["name"] == "单点暗涵"
    assert pending["original_asset_snapshot"]["original_fields"]["records"][0]["station_MC"] == 0.
    assert not inputs.get("connector_estimates")
    assert all(n["alignment"] is not None for n in inputs["networks"])
    assert len(pipes(inputs)) == 1


def test_source_default_manager_ranges_get_same_connections_but_custom_ranges_stay_explicit():
    project = pressure_source()
    plan = build_ip_alignment([{"x": 0., "y": 0.}, {"x": 50., "y": 0.}]).elements
    project["pressure_pipe_manager_data"] = {"routes": {"main": {"plan_elements": plan}},
        "pipes": {
            "before": {"name": "前段", "route_key": "main", "start_mc": 0., "end_mc": 10., "D": 1.3},
            "jacking": {"name": "穿路", "structure_type": "顶管", "route_key": "main",
                        "start_mc": 20., "end_mc": 30., "D": 1.3},
            "after": {"name": "后段", "route_key": "main", "start_mc": 40., "end_mc": 50., "D": 1.3}}}
    imported = import_workbench_project(project)
    assert [(a["station_start"], a["station_end"]) for a in pipes(imported)] == [(0., 20.), (30., 50.)]
    project["pressure_pipe_manager_data"]["pipes"]["before"].update(start_mc=2., end_mc=8.)
    imported = import_workbench_project(project)
    assert (pipes(imported)[0]["station_start"], pipes(imported)[0]["station_end"]) == (2., 8.)


def transition_source(*, known_bottom=True, inherited_pressure_bottom=False):
    upstream = [node("隧洞-圆拱直墙型", "洞口", s) for s in (0., 10.)]
    if not known_bottom:
        upstream[-1].update(bottom_elevation=None, slope_i=None)
    pressure_bottom = 100. if inherited_pressure_bottom else 0.
    transition = {"is_transition": True, "structure_type": "渐变段", "name": "-",
                  "station_MC": 10., "transition_length": 5., "bottom_elevation": 0.}
    return source(upstream + [transition] + [
        node("有压管道", "压力管", s, bottom=pressure_bottom) for s in (15., 25.)])


@pytest.mark.parametrize("inherited", [False, True])
def test_unowned_native_transition_is_visible_and_uses_declared_channel_bed(inherited):
    project = transition_source(inherited_pressure_bottom=inherited)
    before = deepcopy(project)
    inputs = import_workbench_project(project)
    assert project == before
    candidate, = inputs["transition_candidates"]
    assert candidate["status"] == "needs_parameters" and not candidate["auto_applied"]
    assert candidate["source_types"] == ["隧洞-圆拱直墙型", "有压管道"]
    assert (candidate["station_start"], candidate["station_end"]) == (10., 15.)
    assert candidate["suggested_section"]["diameter_m"] is None
    assert candidate["profile"]["reference"] == "inner_invert"
    assert candidate["profile"]["points"][0]["elevation"] == 100.
    assert candidate["profile"]["points"][-1]["elevation"] == pytest.approx(100. if inherited else 100. - 5 / 3000)


def test_native_transition_prefills_project_hydraulics_and_compatible_section_dimensions():
    project = transition_source()
    panel = project["merged_panel"]
    panel["project_settings"] = {"设计流量列表": [1., 2.], "加大流量列表": [1.25, 2.4]}
    nodes = panel["calculated_nodes"]
    for item in nodes:
        item["flow_section"] = "2"
    for item in nodes[-2:]:
        item.update(structure_type="暗涵-矩形", name="下游暗涵", structure_height=2.4,
                    bottom_elevation=99.95, slope_i=1./2500., roughness=.016,
                    section={"inner_width": 3.25, "base_thickness": .28})

    inputs = import_workbench_project(project)
    connection, = inputs["transition_candidates"]
    hydraulic = connection["channel_inputs"]
    assert {key: hydraulic[key] for key in ("flow", "increase_percent", "roughness", "slope_inverse")} == pytest.approx(
        {"flow": 2., "increase_percent": 20., "roughness": .016, "slope_inverse": 2500.})
    values = transition_section_defaults(inputs, connection, "rectangular_channel")
    assert values["reference_name"] == "下游暗涵"
    assert values["section"]["inner_width"] == 3.25
    assert values["section"]["inner_height"] == 2.4
    assert values["section"]["base_thickness"] == .28


def test_confirmed_D1_8_adoption_is_editable_idempotent_and_preserves_original_inputs():
    inputs = import_workbench_project(transition_source())
    before = snapshot(inputs)
    identifier = inputs["transition_candidates"][0]["candidate_id"]
    failed, report = apply_transition_candidates(inputs, [identifier], confirmed=True)
    assert not report["valid"] and not report["applied"] and snapshot(failed) == before
    prepared, report = apply_transition_candidates(inputs, [identifier], diameter_m=1.8, confirmed=True,
        construction={"working_space_left": 1., "working_space_right": 1.,
                      "pipe_seat": {"enabled": True, "material_role": "bedding", "support_angle": 120.,
                                    "base_thickness": .2, "bottom_width_mode": "trench_bottom"}})
    assert report["valid"] and len(report["applied"]) == 1 and snapshot(inputs) == before
    asset = next(a for n in prepared["networks"] for a in n["assets"] if a.get("transition_candidate_id"))
    assert asset["kind"] == "culvert" and asset["section"]["outer_diameter"] == 1.8
    assert asset["section"]["earthwork_envelope_only"]
    assert asset["construction"]["pipe_seat"]["base_thickness"] == .2
    assert asset["construction"]["working_space_left"] == asset["construction"]["working_space_right"] == 1.
    assert evaluate_profile(asset, 15.)[0] == pytest.approx(100. - 5 / 3000)
    repeated, report = apply_transition_candidates(prepared, [identifier], diameter_m=1.8, confirmed=True)
    assert report["valid"] and report["skipped"] and not report["applied"]
    assert snapshot(repeated) == snapshot(prepared)


def test_round_connector_accepts_explicit_net_diameter_and_structural_wall():
    from 土石方计算.services.section_geometry import section_structure

    inputs = import_workbench_project(transition_source())
    identifier = inputs["transition_candidates"][0]["candidate_id"]
    prepared, report = apply_transition_candidates(inputs, [identifier], confirmed=True, overrides={identifier: {
        "section_type": "circular_culvert", "section": {"outer_diameter": 1.8, "inner_diameter": 1.4,
                                                         "wall_thickness": .2, "material": "concrete"}}})
    assert report["valid"]
    asset = next(a for n in prepared["networks"] for a in n["assets"] if a.get("transition_candidate_id"))
    assert not asset["section"].get("earthwork_envelope_only")
    geometry = section_structure(asset, arc_segments=256)
    assert geometry["net_void"].bounds[2] - geometry["net_void"].bounds[0] == pytest.approx(1.4)
    assert geometry["outer"].bounds[2] - geometry["outer"].bounds[0] == pytest.approx(1.8)
    assert geometry["materials"]["concrete"].area > 0.


def test_unknown_elevation_remains_visible_and_failed_batch_is_atomic():
    inputs = import_workbench_project(transition_source(known_bottom=False))
    candidate, = inputs["transition_candidates"]
    assert candidate["profile"] is None
    assert any("高程" in reason for reason in candidate["reasons"])
    before = snapshot(inputs)
    result, report = apply_transition_candidates(inputs, [candidate["candidate_id"]], diameter_m=1.8, confirmed=True)
    assert not report["valid"] and not report["applied"] and snapshot(result) == before
    known = import_workbench_project(transition_source())
    known["transition_candidates"].append({**deepcopy(candidate), "candidate_id": "unknown"})
    before = snapshot(known)
    result, report = apply_transition_candidates(known,
        [known["transition_candidates"][0]["candidate_id"], "unknown"], diameter_m=1.8, confirmed=True)
    assert not report["valid"] and not report["applied"] and snapshot(result) == before


def test_a_stale_candidate_cannot_reintroduce_an_explicitly_excluded_connection():
    inputs = import_workbench_project(transition_source())
    candidate, = inputs["transition_candidates"]
    inputs["excluded"].append({"name": "用户排除", "station_start": 10., "station_end": 15.})
    before = snapshot(inputs)
    result, report = apply_transition_candidates(inputs, [candidate["candidate_id"]],
                                                 diameter_m=1.8, confirmed=True)
    assert not report["valid"] and "已被排除" in report["failures"][0]["message"]
    assert snapshot(result) == before


def test_another_route_with_the_same_chainages_does_not_hide_a_native_connection():
    project = transition_source()
    imported = import_workbench_project(project)
    offset = build_ip_alignment([{"x": 0., "y": 100.}, {"x": 25., "y": 100.}])
    imported["networks"].append({"alignment": offset, "assets": [{
        "asset_id": "parallel", "station_start": 10., "station_end": 15.}]})
    actual = build_ip_alignment([{"x": 0., "y": 0.}, {"x": 25., "y": 0.}])
    candidates = collect_transition_candidates(imported, project["merged_panel"]["calculated_nodes"], actual)
    assert len(candidates) == 1 and (candidates[0]["station_start"], candidates[0]["station_end"]) == (10., 15.)
    imported["transition_candidates"] = candidates
    result, report = apply_transition_candidates(imported, [candidates[0]["candidate_id"]],
                                                 diameter_m=1.8, confirmed=True)
    assert report["valid"] and len(result["networks"]) == len(imported["networks"]) + 1
def test_an_ordinary_same_section_native_connector_adapts_without_duplicating_existing_spans():
    nodes = [node("明渠-矩形", "A", 0.), node("明渠-矩形", "A", 10.),
             {"is_transition": True, "structure_type": "渐变段", "transition_length": 5.},
             node("明渠-矩形", "B", 15.), node("明渠-矩形", "B", 25.)]
    alignment = build_ip_alignment([{"x": 0., "y": 0.}, {"x": 25., "y": 0.}])
    section = {"inner_width": 1.8, "inner_height": 2.}
    assets = [{"asset_id": key, "name": key, "kind": "open_channel", "section_type": "rectangular_channel",
        "station_start": start, "station_end": end, "section": deepcopy(section), "construction": {},
        "original_fields": {"records": values}}
        for key, start, end, values in (("A", 0., 10., nodes[:2]), ("B", 15., 25., nodes[3:]))]
    inputs = {"networks": [{"alignment": alignment, "assets": assets}], "excluded": [], "diagnostics": []}
    inputs["transition_candidates"] = collect_transition_candidates(inputs, nodes, alignment)
    candidate, = inputs["transition_candidates"]
    assert candidate["auto_applicable"]
    prepared = automatically_apply_same_section_connections(inputs)
    assert prepared["transition_candidates"][0]["status"] == "automatic"
    assert prepared["transition_candidates"][0]["auto_applied"]
    added = prepared["networks"][-1]["assets"][0]
    assert added["section_type"] == "rectangular_channel" and added["section"]["inner_width"] == 1.8
    assert snapshot(automatically_apply_same_section_connections(prepared)) == snapshot(prepared)


def confirmed_connection():
    imported = import_workbench_project(transition_source())
    candidate, = imported["transition_candidates"]
    prepared, report = apply_transition_candidates(imported, [candidate["candidate_id"]],
        diameter_m=1.8, construction={"working_space_left": 1.25, "working_space_right": .85},
        confirmed=True)
    assert report["valid"]
    asset, = [a for n in prepared["networks"] for a in n["assets"] if a.get("transition_candidate_id")]
    asset["enabled"] = False
    return prepared


def test_refresh_replays_chosen_construction_and_selection_on_fresh_source_elevations():
    previous = confirmed_connection()
    project = transition_source()
    project["merged_panel"]["calculated_nodes"][1]["bottom_elevation"] = 123.
    current = import_workbench_project(project)
    original_current, original_previous = snapshot(current), snapshot(previous)
    updated, report = replay_transition_connections(current, previous)
    assert len(report["replayed"]) == 1 and not report["pending_review"]
    asset, = [a for n in updated["networks"] for a in n["assets"] if a.get("transition_candidate_id")]
    assert asset["section"]["outer_diameter"] == 1.8 and asset["enabled"] is False
    assert asset["construction"]["working_space_left"] == 1.25
    assert asset["construction"]["working_space_right"] == .85
    assert evaluate_profile(asset, 10.)[0] == 123.
    assert evaluate_profile(asset, 15.)[0] == pytest.approx(123. - 5 / 3000)
    assert snapshot(current) == original_current and snapshot(previous) == original_previous
    repeated, report = replay_transition_connections(updated, previous)
    assert len(report["replayed"]) == 1
    assert sum(bool(a.get("transition_candidate_id")) for n in repeated["networks"] for a in n["assets"]) == 1
    assert snapshot(repeated) == snapshot(updated)


def test_refresh_matches_stable_source_rows_when_actual_connection_stations_change():
    previous = confirmed_connection()
    project = transition_source()
    project["merged_panel"]["calculated_nodes"][1].update(x=11., station_MC=11., bottom_elevation=120.)
    project["merged_panel"]["calculated_nodes"][2].update(station_MC=11., transition_length=4.)
    current = import_workbench_project(project)
    assert current["transition_candidates"][0]["candidate_id"] != previous["transition_candidates"][0]["candidate_id"]
    updated, report = replay_transition_connections(current, previous)
    assert len(report["replayed"]) == 1 and not report["pending_review"]
    asset, = [a for n in updated["networks"] for a in n["assets"] if a.get("transition_candidate_id")]
    assert (asset["station_start"], asset["station_end"]) == (11., 15.)
    assert evaluate_profile(asset, 11.)[0] == 120.


@pytest.mark.parametrize("changed", ["source_identity", "unknown_height"])
def test_source_changes_preserve_old_choices_for_review_without_counting_old_geometry(changed):
    previous = confirmed_connection()
    project = transition_source()
    if changed == "source_identity":
        project["merged_panel"]["calculated_nodes"][1]["profile_row_id"] = "new-source-row"
    else:
        project["merged_panel"]["calculated_nodes"][1].update(bottom_elevation=None, slope_i=None)
    current = import_workbench_project(project)
    updated, report = replay_transition_connections(current, previous)
    assert not report["replayed"] and len(report["pending_review"]) == 1
    assert not any(a.get("transition_candidate_id") for n in updated["networks"] for a in n["assets"])
    retained, = updated["unmatched_transition_choices"]
    assert retained["previous_assets"][0]["section"]["outer_diameter"] == 1.8
    assert retained["previous_assets"][0]["enabled"] is False
    assert any(row["code"] == "transition_source_changed" for row in updated["diagnostics"])
    again, repeated = replay_transition_connections(updated, previous)
    assert len(again["unmatched_transition_choices"]) == 1
    assert sum(row["code"] == "transition_source_changed" for row in again["diagnostics"]) == 1


def missing_ip_source(*, bottom=8.):
    return source([node("隧洞-圆拱直墙型", "洞口", s, bottom=bottom) for s in (0., 10.)] +
                  [node("倒虹吸", "倒虹吸", s, bottom=bottom) for s in (15., 25.)])


@pytest.mark.parametrize("section_type,dimensions", [
    ("rectangular_channel", {"inner_width": 2., "inner_height": 1.}),
    ("trapezoidal_channel", {"inner_width": 2., "inner_height": 1., "inner_side_slope": 1.}),
    ("compound_trapezoidal_channel", {"inner_width": 2., "inner_height": 1., "compound_lower_height": .5,
        "compound_bench_width": .5, "compound_lower_slope": .5, "compound_upper_slope": 1.,
        "compound_right_slope": 1.}),
    ("u_channel", {"inner_radius": .7, "inner_height": 1.}),
    ("rectangular_culvert", {"inner_width": 2., "inner_height": 1.}),
    ("arch_culvert", {"inner_width": 2., "wall_height": .5}),
    ("circular_culvert", {"inner_diameter": 1.}),
])
def test_missing_ip_estimate_can_be_replaced_and_measured_in_each_supported_shape(section_type, dimensions):
    from 土石方计算.services.workbench_calculator import calculate_workbench
    from test_section_workbench_geometry import terrain

    project = missing_ip_source()
    inputs = estimate_workbench_project_connections(import_workbench_project(project), project)
    candidate, = inputs["transition_candidates"]
    assert candidate["source_kind"] == "missing_ip_gap"
    assert (candidate["station_start"], candidate["station_end"]) == (10., 15.)
    assert candidate["status"] == "estimated"
    estimate_id, = candidate["estimated_asset_ids"]
    identifier = candidate["candidate_id"]
    options = {"section_type": section_type, "section": dimensions, "replace_existing": True}
    prepared, report = apply_transition_candidates(inputs, [identifier], confirmed=True,
        overrides={identifier: options})
    assert report["valid"], report["failures"]
    assert not prepared["connector_estimates"]
    assert all(estimate_id != a["asset_id"] for n in prepared["networks"] for a in n["assets"])
    assert all(estimate_id != r["asset_id"] for r in prepared["construction_assumptions"])
    network, = [n for n in prepared["networks"] if n["network_id"] == identifier]
    assert network["assets"][0]["section_type"] == section_type
    _, result = calculate_workbench(terrain(), {"networks": [network]})
    assert result["excavation_volume"] > 0.
    assert result["concrete_volume"] > 0.
    assert inputs["transition_candidates"][0]["status"] == "estimated"


def test_missing_ip_uses_default_estimate_without_opening_settings():
    from 土石方计算.services.workbench_calculator import calculate_workbench
    from test_section_workbench_geometry import terrain

    project = missing_ip_source()
    inputs = estimate_workbench_project_connections(import_workbench_project(project), project)
    candidate, = inputs["transition_candidates"]
    estimate_id, = candidate["estimated_asset_ids"]
    network, = [network for network in inputs["networks"] if network["network_id"] == estimate_id]
    default, = network["assets"]
    assert default["enabled"] and default["section_type"] == "rectangular_channel"
    _, result = calculate_workbench(terrain(), {"networks": [network]})
    assert result["excavation_volume"] > 0
    assert result["concrete_volume"] > 0


def test_connection_cover_adds_only_above_terrain_and_replays_its_side_slopes():
    from shapely.geometry import shape
    from 土石方计算.services.workbench_calculator import calculate_workbench
    from test_section_workbench_geometry import terrain

    project = missing_ip_source()
    inputs = import_workbench_project(project)
    candidate, = inputs["transition_candidates"]
    identifier = candidate["candidate_id"]
    options = {"section_type": "rectangular_culvert", "section": {"inner_width": 2., "inner_height": 1.},
        "construction": {"target_mode": "cover_above_terrain", "final_cover_depth": 1.7,
                         "bank_slope_left": .5, "bank_slope_right": 1.5}}
    covered, report = apply_transition_candidates(inputs, [identifier], confirmed=True, overrides={identifier: options})
    assert report["valid"], report["failures"]
    covered_network, = [n for n in covered["networks"] if n["network_id"] == identifier]
    _, result = calculate_workbench(terrain(), {"networks": [covered_network]})
    # Crest = 8.0 + 1.0 + 0.3 + 1.7 = 11.0. Original terrain EL10.0.
    # 2.6 m net-plus-wall width and 1.0 m height, trapezoidal side slopes.
    assert result["embankment_volume"] == pytest.approx(5. * 3.6)
    assert all(shape(row["construction_geometry"]["removal"]).is_empty for row in result["sections"])

    project["merged_panel"]["calculated_nodes"][1]["bottom_elevation"] = 8.1
    refreshed, replay = replay_transition_connections(import_workbench_project(project), covered)
    assert len(replay["replayed"]) == 1
    adopted, = refreshed["transition_candidates"]
    assert adopted["adopted_construction"]["bank_slope_left"] == .5
    assert adopted["adopted_construction"]["bank_slope_right"] == 1.5
    assert adopted["adopted_profile"]["points"][0]["elevation"] == 8.1
    restored, report = apply_transition_candidates(covered, [identifier], confirmed=True,
        overrides={identifier: {**options, "replace_existing": True,
                                "construction": {"target_mode": "restore_terrain"}}})
    assert report["valid"], report["failures"]
    restored_network, = [n for n in restored["networks"] if n["network_id"] == identifier]
    _, backfill = calculate_workbench(terrain(), {"networks": [restored_network]})
    assert backfill["embankment_volume"] == 0.
    assert backfill["excavation_volume"] == pytest.approx(result["excavation_volume"])
    assert backfill["backfill_volume"] == pytest.approx(result["backfill_volume"])


def test_missing_ip_without_source_bed_accepts_and_preserves_two_manual_endpoint_levels():
    project = missing_ip_source(bottom=None)
    inputs = estimate_workbench_project_connections(import_workbench_project(project), project)
    candidate, = inputs["transition_candidates"]
    assert candidate["profile"] is None and candidate["status"] == "needs_parameters"
    identifier = candidate["candidate_id"]
    manual = {"reference": "inner_invert", "points": [
        {"station": 10., "elevation": 8.}, {"station": 15., "elevation": 7.95}],
        "basis": "用户设置连接两端净内底高程"}
    prepared, report = apply_transition_candidates(inputs, [identifier], confirmed=True, overrides={identifier: {
        "section_type": "rectangular_channel", "section": {"inner_width": 2., "inner_height": 1.},
        "profile": manual}})
    assert report["valid"], report["failures"]
    project["merged_panel"]["calculated_nodes"][1].update(x=11., station_MC=11.)
    refreshed, replay = replay_transition_connections(import_workbench_project(project), prepared)
    assert len(replay["replayed"]) == 1 and not replay["replayed"][0]["source_elevations_refreshed"]
    updated, = refreshed["transition_candidates"]
    assert updated["adopted_profile"]["points"] == [
        {"station": 11., "elevation": 8.}, {"station": 15., "elevation": 7.95}]


def test_batch_circular_diameter_stays_local_to_native_transitions():
    from 土石方计算.services.quantity_workflow import prepare_quantity_inputs

    prepared = prepare_quantity_inputs(missing_ip_source(), options={"connector_diameter_m": 1.8})
    candidate, = prepared["transition_candidates"]
    assert candidate["source_kind"] == "missing_ip_gap"
    assert candidate["status"] == "estimated"
    assert candidate["adopted_section_type"] == "rectangular_channel"


def round_culverts_with_gate(*, upstream=1.4, downstream=1.4, has_elevations=True):
    nodes = [
        node("明渠-圆形", "上游涵", 0., diameter=upstream, bottom=9.10),
        node("明渠-圆形", "上游涵", 10., diameter=upstream, bottom=9.09),
        node("节水闸", "控制闸", 12., bottom=9.05),
        node("明渠-圆形", "下游涵", 15., diameter=downstream, bottom=8.985),
        node("明渠-圆形", "下游涵", 25., diameter=downstream, bottom=8.975),
    ]
    if not has_elevations:
        for entry in nodes:
            entry.update(bottom_elevation=None, slope_i=None)
    return source(nodes)


def test_explicit_round_estimate_geometry_edits_are_adopted_and_replay_on_new_beds():
    from 土石方计算.services.estimated_connections import estimate_circular_connection_gaps

    project = round_culverts_with_gate()
    estimated = estimate_workbench_project_connections(import_workbench_project(project), project)
    left, right = estimated["connector_estimates"]
    asset = connector_assets(estimated)[left["asset_id"]]
    asset["section"]["outer_diameter"] = 1.6
    asset["parameter_source"] = "user_confirmed"
    asset.setdefault("drawing_user_overrides", {})["section.outer_diameter"] = 1.6

    project["merged_panel"]["calculated_nodes"][1]["bottom_elevation"] = 9.08
    refreshed, report = replay_transition_connections(import_workbench_project(project), estimated)
    refreshed = estimate_workbench_project_connections(refreshed, project)
    assert len(report["replayed"]) == 1
    assert connector_assets(refreshed)[left["asset_id"]]["section"]["outer_diameter"] == 1.6
    assert connector_assets(refreshed)[left["asset_id"]]["profile_points"][0]["elevation"] == 9.08
    assert [row["asset_id"] for row in refreshed["connector_estimates"]] == [right["asset_id"]]

    adopted = estimate_circular_connection_gaps(estimated)
    assert [row["asset_id"] for row in adopted["connector_estimates"]] == [right["asset_id"]]
    edited, = [row for row in adopted["transition_candidates"] if row["candidate_id"] == left["asset_id"]]
    assert edited["status"] == "applied" and edited["adopted_section"]["outer_diameter"] == 1.6


def connector_assets(inputs):
    return {asset["asset_id"]: asset for network in inputs["networks"] for asset in network["assets"]}


def test_round_culvert_estimates_on_each_side_of_a_gate_use_the_local_envelope_and_known_beds():
    from 土石方计算.services.construction_defaults import apply_assumed_construction
    from 土石方计算.services.workbench_calculator import calculate_workbench
    from test_section_workbench_geometry import terrain

    project = round_culverts_with_gate(upstream=1.4, downstream=1.6)
    original = deepcopy(project)
    imported = import_workbench_project(project)
    candidates_by_span = {(row["station_start"], row["station_end"]): row
                          for row in deepcopy(imported["transition_candidates"])}
    inputs = estimate_workbench_project_connections(imported, project)
    assert project == original
    left, right = inputs["connector_estimates"]
    assert [(row["station_start"], row["station_end"]) for row in (left, right)] == [(10., 12.), (12., 15.)]
    assets = connector_assets(inputs)
    for estimate, name, diameter in ((left, "上游涵", 1.4), (right, "下游涵", 1.6)):
        reference = assets[estimate["reference_asset_id"]]
        estimated = assets[estimate["asset_id"]]
        a, b = estimate["station_start"], estimate["station_end"]
        expected = candidates_by_span[a, b]["profile"]["points"]
        assert reference["name"] == name
        assert "圆管涵" in estimate["basis"]
        assert estimate["envelope_diameter_m"] == diameter
        assert estimate["diameter_basis"] == "nominal_dn_construction_envelope"
        assert (estimate["reference_station_start"], estimate["reference_station_end"]) == (
            reference["station_start"], reference["station_end"])
        assert estimated["kind"] == "culvert"
        assert estimated["section_type"] == "circular_culvert"
        assert estimated["section"]["outer_diameter"] == diameter
        assert estimated["section"]["earthwork_envelope_only"] is True
        assert not estimated["section"].get("wall_thickness")
        assert estimated["design_profile"]["reference"] == "inner_invert"
        assert estimated["profile_points"] == expected
        assert [estimate[key] for key in ("bottom_start_m", "bottom_end_m")] == [p["elevation"] for p in expected]
    assert [candidate["status"] for candidate in inputs["transition_candidates"]] == ["estimated", "estimated"]
    gate, = [asset for asset in assets.values() if asset.get("kind") == "gate"]
    assert (gate["name"], gate["gate_station"]) == ("控制闸", 12.)
    gate["enabled"] = False
    apply_assumed_construction(inputs)
    _, quantities = calculate_workbench(terrain(), inputs)
    estimated_assets = {left["asset_id"], right["asset_id"]}
    measured = [row for row in quantities["assets"] if row["asset_id"] in estimated_assets]
    assert {row["asset_id"] for row in measured} == estimated_assets
    assert all(row["excavation_volume"] > 0 and row["concrete_volume"] == 0 for row in measured)


@pytest.mark.parametrize("downstream,expected_status", [(1.4, "estimated"), (1.6, "needs_parameters")])
def test_round_culvert_gap_with_two_adjacent_references_requires_matching_envelopes(downstream, expected_status):
    project = round_culverts_with_gate(downstream=downstream)
    imported = import_workbench_project(project)
    nodes = project["merged_panel"]["calculated_nodes"]
    nodes[:] = [row for row in nodes if row["structure_type"] != "节水闸"]
    imported["excluded"].clear()
    for network in imported["networks"]:
        network["assets"] = [asset for asset in network["assets"] if asset.get("kind") != "gate"]
    alignment = build_ip_alignment([{"x": 0., "y": 0.}, {"x": 25., "y": 0.}])
    imported["transition_candidates"] = collect_transition_candidates(imported, nodes, alignment)

    inputs = estimate_workbench_project_connections(imported, project)
    candidate, = inputs["transition_candidates"]
    assert (candidate["station_start"], candidate["station_end"]) == (10., 15.)
    assert candidate["status"] == expected_status
    if expected_status == "estimated":
        estimate, = inputs["connector_estimates"]
        asset = connector_assets(inputs)[estimate["asset_id"]]
        assert asset["section"]["outer_diameter"] == 1.4
    else:
        assert not inputs.get("connector_estimates")
        assert candidate["profile"]["reference"] == "inner_invert"
        assert any("断面" in reason or "包络" in reason for reason in candidate["reasons"])
        assert {(a["station_start"], a["station_end"]) for a in connector_assets(inputs).values()} == {
            (0., 10.), (15., 25.)}


def test_round_culvert_with_known_wall_estimates_using_the_construction_outside_diameter():
    from 土石方计算.services.section_geometry import pipe_specs

    project = round_culverts_with_gate()
    for entry in project["merged_panel"]["calculated_nodes"][:2]:
        entry["section"] = {"inner_diameter": 1.4, "outer_diameter": 1.64, "wall_thickness": .12,
                            "material": "concrete"}
    inputs = estimate_workbench_project_connections(import_workbench_project(project), project)
    left, right = inputs["connector_estimates"]
    assets = connector_assets(inputs)
    known_wall, = pipe_specs(assets[left["asset_id"]]["section"])
    nominal_only, = pipe_specs(assets[right["asset_id"]]["section"])
    assert known_wall["outer_diameter"] == pytest.approx(1.64)
    assert known_wall["reference_inner_diameter_m"] == 1.4
    assert known_wall["earthwork_envelope_only"] is True
    assert nominal_only["outer_diameter"] == 1.4
    assert nominal_only["earthwork_envelope_only"] is True


def test_round_culvert_without_known_bed_is_pending_with_adjacent_assets_preserved():
    project = round_culverts_with_gate(has_elevations=False)
    inputs = estimate_workbench_project_connections(import_workbench_project(project), project)
    assert not inputs.get("connector_estimates")
    assert [candidate["status"] for candidate in inputs["transition_candidates"]] == [
        "needs_parameters", "needs_parameters"]
    assert all(candidate["profile"] is None and any("高程" in reason for reason in candidate["reasons"])
               for candidate in inputs["transition_candidates"])
    assert {asset["name"] for asset in connector_assets(inputs).values()} == {"上游涵", "下游涵", "控制闸"}


def test_user_override_of_round_culvert_estimate_is_preserved_without_a_duplicate_after_source_refresh():
    project = round_culverts_with_gate()
    inputs = estimate_workbench_project_connections(import_workbench_project(project), project)
    candidate = inputs["transition_candidates"][0]
    identifier = candidate["candidate_id"]
    initial_estimate, = candidate["estimated_asset_ids"]
    prepared, adoption = apply_transition_candidates(inputs, [identifier], confirmed=True,
        overrides={identifier: {"section_type": "circular_culvert", "diameter_m": 1.75,
                                "replace_existing": True}})
    assert adoption["valid"], adoption["failures"]
    assert not any(row["asset_id"] == initial_estimate for row in prepared["connector_estimates"])
    assert len(prepared["connector_estimates"]) == 1
    assert connector_assets(prepared)[identifier]["section"]["outer_diameter"] == 1.75

    previous = json.loads(snapshot(prepared))
    project["merged_panel"]["calculated_nodes"][2]["bottom_elevation"] = 8.95
    current, report = replay_transition_connections(import_workbench_project(project), previous)
    assert len(report["replayed"]) == 1 and not report["pending_review"]
    refreshed = estimate_workbench_project_connections(current, project)
    assets = connector_assets(refreshed)
    user_asset = assets[identifier]
    assert user_asset["section"]["outer_diameter"] == 1.75
    assert evaluate_profile(user_asset, 12.)[0] == 8.95
    assert len(refreshed["connector_estimates"]) == 1
    [(first, first_status), (second, second_status)] = [
        ((item["station_start"], item["station_end"]), item["status"])
        for item in refreshed["transition_candidates"]]
    assert (first, first_status) == ((10., 12.), "applied")
    assert (second, second_status) == ((12., 15.), "estimated")
    assert sorted((a["station_start"], a["station_end"]) for a in assets.values()
                  if a.get("kind") != "gate") == [(0., 10.), (10., 12.), (12., 15.), (15., 25.)]


def test_round_culvert_estimate_rechecks_saved_pending_candidates_and_respects_manual_scope():
    from 土石方计算.services.estimated_connections import estimate_circular_connection_gaps

    project = round_culverts_with_gate()
    previous = estimate_workbench_project_connections(import_workbench_project(project), project, estimate_circular=False)
    saved = json.loads(snapshot(previous))
    left, right = saved["transition_candidates"]
    saved["excluded"].append({"name": "手工排除", "station_start": 11., "station_end": 11.5})

    current = estimate_circular_connection_gaps(saved)
    left_after, right_after = current["transition_candidates"]
    assert left_after["status"] == "needs_parameters"
    assert any("已被排除" in reason for reason in left_after["reasons"])
    assert right_after["status"] == "estimated"
    assert left["candidate_id"] not in connector_assets(current)
    assert right["candidate_id"] in connector_assets(current)
    (record,) = current["connector_estimates"]
    assert (record["station_start"], record["station_end"]) == (12., 15.)
    before = snapshot(current)
    assert snapshot(estimate_circular_connection_gaps(current)) == before
