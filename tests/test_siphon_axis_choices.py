from copy import deepcopy

import pytest

from 土石方计算.adapters.workbench_sources import import_workbench_project
from 土石方计算.services.batch_cover_profiles import prepare_batch_cover_profiles
from 土石方计算.services.design_profiles import evaluate_profile, normalize_design_profile
from 土石方计算.services.siphon_axis_choices import (
    configure_siphon_axis,
    describe_siphon_axis,
    refresh_siphon_axis_choices,
)
from 土石方计算.services.workbench_scope import preflight_calculation_assets


def _asset(start=100., end=110.):
    return {"asset_id": "siphon", "source_identity": "source-siphon", "kind": "siphon",
            "section_type": "circular_siphon", "station_start": start, "station_end": end}


def _axis():
    return {"reference": "pipe_axis", "vertices": [[0., 10.], [8., 11.]], "bulges": [.1]}


def test_reverse_cad_orientation_preserves_arcs_and_rejects_a_fold():
    profile = {"vertices": [[0., 10.], [8., 11.], [9., 11.]], "bulges": [.1]}
    reversed_profile = {"vertices": profile["vertices"][::-1], "bulges": [0., -.1]}
    assert normalize_design_profile(reversed_profile) == normalize_design_profile(profile)
    reversed_profile["vertices"] = [[9., 11.], [3., 10.], [8., 11.], [0., 10.]]
    with pytest.raises(ValueError, match="倒向"):
        normalize_design_profile(reversed_profile)


def test_siphon_alignment_preserves_arc_and_records_terminal_extension():
    asset = _asset()
    state = configure_siphon_axis(asset, mode="auto", profile=_axis(),
                                  source={"kind": "water_profile", "siphon_key": "S"})
    assert state["status"] == "aligned"
    assert state["axis_station_range_m"] == [0., 8.]
    assert state["asset_station_range_m"] == [100., 110.]
    assert state["length_difference_m"] == -2.
    assert state["adjustment"]["station_offset_m"] == 100.
    assert state["adjustment"]["extend_end_m"] == 2.
    assert [e["kind"] for e in asset["design_profile"]["elements"]] == ["arc", "line"]
    assert evaluate_profile(asset, 108., "left") == pytest.approx(evaluate_profile(asset, 108.))

    state = configure_siphon_axis(asset, mode="align_end")
    assert state["adjustment"]["extend_start_m"] == 2.
    assert state["adjustment"]["station_offset_m"] == 102.
    assert [e["kind"] for e in asset["design_profile"]["elements"]] == ["line", "arc"]
    assert evaluate_profile(asset, 110.)[0] == pytest.approx(11.)


def test_exact_mismatch_stays_pending_after_batch_cover_preparation():
    asset = _asset()
    state = configure_siphon_axis(asset, mode="exact", profile=_axis())
    assert state["status"] == "mismatch"
    assert "design_profile" not in asset
    inputs = {"networks": [{"network_id": "route", "alignment": {}, "assets": [asset]}]}
    pending, = preflight_calculation_assets(deepcopy(inputs), require_profile=False)
    assert pending["reason"] == state["message"]
    _, report = prepare_batch_cover_profiles(None, inputs)
    assert report["selected_count"] == 0
    assert report["skipped"][0]["reason"] == state["message"]

    state = configure_siphon_axis(asset, mode="cover_depth", cover_depth_m=2.8)
    assert state["status"] == "cover_estimate"
    assert asset["construction"]["cover_depth"] == 2.8
    assert asset["siphon_axis_input"]["profile"]
    assert configure_siphon_axis(asset, mode="auto")["status"] == "aligned"


def test_current_water_profile_preserves_actual_axis_and_defaults_only_missing_siphons():
    def node(key, name, s):
        return {"profile_row_id": key, "name": name, "structure_type": "倒虹吸", "x": s,
                "y": 0., "station_MC": s, "turn_radius": 0., "section_params": {"D": 1.6}}

    nodes = [node("1", "已导入", 100.), node("2", "已导入", 110.),
             node("3", "无纵断面", 112.), node("4", "无纵断面", 120.)]
    project = {"water_profile_panel": {"calculated_nodes": nodes},
               "siphon_manager_data": {"siphons": {
                   "已导入": {"name": "已导入", "longitudinal_nodes": [
                       {"chainage": 0., "elevation": 10.}, {"chainage": 10., "elevation": 9.}]}}}}
    saved = deepcopy(project)
    inputs = import_workbench_project(project)
    by_name = {a["name"]: a for n in inputs["networks"] for a in n["assets"]}
    assert project == saved
    assert set(by_name) == {"已导入", "无纵断面"}
    given, missing = by_name["已导入"], by_name["无纵断面"]
    assert given["section"]["inner_diameter"] == 1.6
    assert describe_siphon_axis(given)["source"]["kind"] == "water_profile"
    assert evaluate_profile(given, 100.)[0] == 10.
    assert evaluate_profile(given, 110.)[0] == 9.
    assert describe_siphon_axis(missing)["status"] == "cover_estimate"
    assert missing["construction"]["cover_depth"] == 2.


def test_refresh_reuses_manual_axis_but_adopts_updated_water_source_for_automatic_axis():
    def inp(asset):
        return {"networks": [{"network_id": "net", "source_identity": "route", "assets": [asset]}]}

    old = _asset()
    old["original_fields"] = {"records": [{"profile_row_id": "start"}, {"profile_row_id": "end"}]}
    configure_siphon_axis(old, mode="align_end", cover_depth_m=3., profile=_axis(),
                          source={"kind": "water_profile", "siphon_key": "S"})
    new = _asset(end=111.)
    new.update(asset_id="manager-siphon", source_identity="siphon:已导入",
               original_fields=deepcopy(old["original_fields"]))
    configure_siphon_axis(new, mode="auto", profile={"vertices": [[0, 20], [8, 21]]},
                          source={"kind": "water_profile", "siphon_key": "S"})
    refresh_siphon_axis_choices(inp(new), inp(old))
    assert describe_siphon_axis(new)["mode"] == "align_end"
    assert new["construction"]["cover_depth"] == 3.
    assert evaluate_profile(new, 111.)[0] == 21.

    configure_siphon_axis(old, mode="align_end", profile=_axis(),
                          source={"kind": "quantity_dxf", "path": "C:/source.dxf"})
    refresh_siphon_axis_choices(inp(new), inp(old))
    assert describe_siphon_axis(new)["source"]["path"] == "C:/source.dxf"
    assert "path" not in new["profile_source_file"]
    assert evaluate_profile(new, 111.)[0] == pytest.approx(11.)


def test_same_name_siphons_require_a_unique_span_for_specialist_axis():
    nodes = []
    for station, name, kind in [(0., "S", "倒虹吸"), (10., "S", "倒虹吸"),
                                (12., "C", "明渠-矩形"), (15., "C", "明渠-矩形"),
                                (20., "S", "倒虹吸"), (30., "S", "倒虹吸")]:
        nodes.append({"profile_row_id": str(station), "name": name, "structure_type": kind,
                      "x": station, "y": 0., "station_MC": station, "turn_radius": 0.})
    config = {"name": "S", "longitudinal_nodes": [
        {"chainage": 0., "elevation": 10.}, {"chainage": 10., "elevation": 9.}]}
    project = {"water_profile_panel": {"calculated_nodes": nodes},
               "siphon_manager_data": {"siphons": {"S": config}}}

    def find_states():
        result = import_workbench_project(project)
        return {a["station_start"]: describe_siphon_axis(a)["status"]
                for n in result["networks"] for a in n["assets"] if a["kind"] == "siphon"}

    assert find_states() == {0.: "cover_estimate", 20.: "cover_estimate"}
    config["plan_feature_points"] = [{"x": 20., "y": 0., "chainage": 20.},
                                     {"x": 30., "y": 0., "chainage": 30.}]
    assert find_states() == {0.: "cover_estimate", 20.: "actual"}
