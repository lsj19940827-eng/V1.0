"""Mixed alignments from construction preparation through Excel and CAD delivery."""
from copy import deepcopy
from math import fsum

import ezdxf
import pytest
from openpyxl import load_workbook

from app_渠系计算前端.earthwork.section_preparation import preparation_snapshot
from app_渠系计算前端.earthwork.workbench_readiness import workbench_readiness
from app_渠系计算前端.earthwork.workbench_results import _confirmation_rows
from 土石方计算.io.section_exporter import export_section_result
from 土石方计算.io.workbench_drawings import save_plan_envelopes_dxf
from 土石方计算.services.design_profiles import normalize_design_profile
from 土石方计算.services.pipe_axis_continuity import calculate_checked_workbench
from 土石方计算.services.workbench_calculator import calculate_workbench
from 土石方计算.services.workbench_identity import result_contract_is_current
from test_dedicated_structure_quantities import inputs as dedicated
from test_section_workbench_trenchless_scope import FIXED, network, pipe, terrain
from test_section_workbench_ui import inputs as channel_inputs
from test_slope_support_quantities import row as support_row
from test_special_pipe_material_workbench import source, length_source


def channel(identifier, start, end):
    asset = channel_inputs()["networks"][0]["assets"][0]
    asset.update(asset_id=identifier, name=identifier, station_start=start, station_end=end,
                 design_profile=normalize_design_profile([(start, 8.), (end, 8.)], reference="inner_invert"))
    return asset


@pytest.mark.parametrize("channel_type", ["trapezoidal_channel", "rectangular_channel"])
def test_route_through_transitions_bore_tunnel_and_aqueduct(tmp_path, channel_type):
    tunnel = dedicated("circular_tunnel", {"inner_diameter": 2., "lining_thickness": .2,
                         "shotcrete_thickness": .1})["networks"][0]["assets"][0]
    trough = dedicated("aqueduct_rectangular", {"inner_width": 2., "inner_height": 1.,
                        "base_thickness": .2, "wall_thickness_left": .2, "wall_thickness_right": .2},
                       kind="aqueduct")["networks"][0]["assets"][0]
    for asset, name, a, b, z in ((tunnel, "隧洞", 26., 34., 5.), (trough, "渡槽", 34., 42., 11.)):
        asset.update(asset_id=name, name=name, station_start=a, station_end=b,
                     profile_points=[{"station": a, "elevation": z}, {"station": b, "elevation": z}])
    inlet, outlet = channel("进口渐变", 8., 10.), channel("出口渐变", 24., 26.)
    assets = [channel("明渠", 0., 8.), inlet, pipe("进口管", 10., 15.),
              {**pipe("顶管", 15., 20.), "source_type": "顶管", "D": 1.},
              pipe("出口管", 20., 24.), outlet, tunnel, trough, channel("下游明渠", 42., 50.)]
    for reach in (assets[0], assets[-1]):
        reach["section_type"] = channel_type
        if channel_type == "trapezoidal_channel":
            reach["section"]["inner_side_slope"] = 1.
    data = {"networks": [network(assets)], "transition_candidates": []}
    for asset in (inlet, outlet):
        identifier = asset["asset_id"]
        asset["transition_candidate_id"] = identifier
        data["transition_candidates"].append({"candidate_id": identifier, "asset_id": identifier,
            "route_id": "route", "name": identifier, "status": "automatic", "auto_applied": True,
            "station_start": asset["station_start"], "station_end": asset["station_end"]})
    rows = preparation_snapshot(data).rows
    assert [r.name for r in rows] == [a["name"] for a in assets]
    assert [r.transition_state for r in rows if r.transition_id] == ["已自动采用"] * 2
    _, result = calculate_checked_workbench(terrain(), data, accuracy=FIXED, allow_partial_scope=True)
    assert result_contract_is_current(result)
    assert not result.get("calculation_deferred_assets")
    segments = result["segments"]
    assert all(s["station_end"] > s["station_start"] for s in segments)
    assert fsum(s["station_end"] - s["station_start"] for s in segments) == pytest.approx(45.)
    bore, = result["trenchless_excavation_rows"]
    assert (bore["station_start"], bore["station_end"], bore["status"]) == (15., 20., "calculated")
    intervals = sorted((row["station_start"], row["station_end"]) for row in [*segments, bore])
    assert intervals[0][0] == 0. and intervals[-1][1] == 50.
    assert all(left[1] == pytest.approx(right[0]) for left, right in zip(intervals, intervals[1:]))
    for left, right in ((assets[0], inlet), (outlet, tunnel), (tunnel, trough), (trough, assets[-1])):
        sides = {(row["asset_id"], row["side"]) for row in result["sections"]
                 if row["station"] == left["station_end"]}
        assert sides == {(left["asset_id"], "left"), (right["asset_id"], "right")}
    xlsx, dxf = tmp_path / "工程量.xlsx", tmp_path / "开口线.dxf"
    export_section_result(result, xlsx)
    save_plan_envelopes_dxf(result, dxf, opening_only=True)
    with xlsx.open("rb") as stream:
        book = load_workbook(stream, read_only=True, data_only=True)
        try:
            quantities = list(book["分建筑物工程量"].values)[1:]
            assert fsum(row[4] for row in quantities if row[2] == "天然开挖合计") == pytest.approx(result["excavation_volume"])
            assert [row[4] for row in quantities if row[2] == "非开挖洞挖"] == pytest.approx([bore["trenchless_excavation_volume"]])
            category_total, = (row for row in book["结构分类汇总"].values if row[0] == "全线合计")
            assert category_total[2:4] == pytest.approx((45., result["excavation_volume"]))
        finally:
            book.close()
    assert ezdxf.readfile(dxf).modelspace().query('LWPOLYLINE[layer=="开挖开口线"]')


@pytest.mark.parametrize("gap_owner", ["channel", "pipe"])
def test_length_schedules_only_hold_their_owners_and_recover(gap_owner):
    data = length_source(source())
    route = network([channel("支护渠道", 0., 30.), channel("相邻渠道", 30., 50.)])
    route["route_id"] = "channels"
    data["networks"].append(route)
    data["slope_support_rows"] = [support_row(route_id="channels", asset_id="支护渠道")]
    asset = route["assets"][0] if gap_owner == "channel" else data["networks"][0]["assets"][0]
    design = asset.pop("design_profile")
    before = deepcopy(data["special_pipe_materials"])
    _, result = calculate_checked_workbench(terrain(), data, accuracy=FIXED, allow_partial_scope=True)
    assert result_contract_is_current(result)
    assert result["calculation_scope"] == "partial_assets"
    deferred, = result["calculation_deferred_assets"]
    assert deferred["asset_id"] == asset["asset_id"]
    assert ("支护" if gap_owner == "channel" else "总长度") in deferred["reason"]
    assert bool(result["slope_support"]["rows"]) == (gap_owner == "pipe")
    assert bool(result.get("special_pipe_material_items")) == (gap_owner == "channel")
    assert before == result["inputs"]["workbench"]["special_pipe_materials"]
    assert "相邻渠道" in {s["asset_id"] for s in result["segments"]}
    asset["design_profile"] = design
    _, full = calculate_checked_workbench(terrain(), data, accuracy=FIXED, allow_partial_scope=True)
    assert not full.get("calculation_deferred_assets")
    assert full["slope_support"]["rows"] and full["special_pipe_material_items"]


def test_confirmation_names_the_whole_object_dependency():
    data = length_source(source())
    route = network([channel("北渠", 0., 24.), channel("北渠下段", 24., 35.), channel("南渠", 35., 50.)])
    route["route_id"] = "channels"
    route["assets"][1]["parent_asset_id"] = "北渠"
    route["assets"][1]["design_profile"] = None
    data["networks"].append(route)
    data["slope_support_rows"] = [support_row(route_id="channels", asset_id="北渠")]
    readiness = workbench_readiness(preparation_snapshot(data), terrain_ready=True)
    assert readiness.action == "partial_ready"
    pending, = [r for r in readiness.rows if r.pending_spans]
    assert not pending.ready_spans and len(pending.schedule_reasons) == 2
    assert all("需先补齐所属渠道缺口" in reason for _, reason in pending.schedule_reasons)


def test_survey_gap_keeps_length_schedule_until_the_pipe_is_complete():
    from test_automatic_unmeasured_terrain_delivery import strips
    data = length_source(source())
    route = network([channel("支渠", 0., 10.)])
    route["route_id"] = "channel"
    data["networks"].append(route)
    tin = strips((-10., 16., 10.), (19., 60., 10.))
    _, partial = calculate_checked_workbench(tin, data, accuracy=FIXED, allow_partial_scope=True)
    assert result_contract_is_current(partial)
    assert {row["asset_id"] for row in partial["segments"]} == {"支渠"}
    assert partial["terrain_unmeasured_ranges"]["range_count"] == 1
    assert all("总长度" in row["reason"] for row in partial["calculation_deferred_assets"])
    assert not partial.get("special_pipe_material_items")
    _, complete = calculate_checked_workbench(terrain(), partial["inputs"]["workbench"], accuracy=FIXED,
                                              allow_partial_scope=True)
    assert result_contract_is_current(complete)
    assert complete["special_pipe_material_items"] and not complete.get("calculation_deferred_assets")


def test_excluding_channel_keeps_its_support_in_the_project_and_out_of_quantities():
    first, second = channel("支护渠道", 0., 10.), channel("相邻渠道", 10., 20.)
    first["enabled"] = False
    data = {"networks": [network([first, second], length=20.)],
            "slope_support_rows": [support_row(route_id="route", asset_id="支护渠道")]}
    _, result = calculate_checked_workbench(terrain(), data, accuracy=FIXED, allow_partial_scope=True)
    assert {row["asset_id"] for row in result["segments"]} == {"相邻渠道"}
    assert not result["slope_support"]["rows"]
    assert result["inputs"]["workbench"]["slope_support_rows"] == data["slope_support_rows"]
    first["enabled"] = True
    _, full = calculate_checked_workbench(terrain(), data, accuracy=FIXED, allow_partial_scope=True)
    assert [row["id"] for row in full["slope_support"]["rows"]] == [data["slope_support_rows"][0]["id"]]


@pytest.mark.parametrize("mode", ["station", "length"])
def test_unchecking_pipe_keeps_its_adopted_scheme_without_counting_special_materials(mode):
    from 土石方计算.services.special_pipe_materials import set_special_material_mode
    data = length_source(source())
    if mode == "station":
        group, = data["special_pipe_materials"]["groups"]
        data = set_special_material_mode(data, group, mode)
    pipe_asset = data["networks"][0]["assets"][0]
    pipe_asset["enabled"] = False
    data["networks"].append({**network([channel("支渠", 0., 10.)], length=10.), "route_id": "channel"})
    _, result = calculate_checked_workbench(terrain(), data, accuracy=FIXED, allow_partial_scope=True)
    assert result_contract_is_current(result) and not result.get("special_pipe_material_items")
    assert {row["asset_id"] for row in result["rows"]} == {"支渠"}
    assert result["inputs"]["workbench"]["section_scheme_bindings"] == data["section_scheme_bindings"]
    pipe_asset["enabled"] = True
    _, full = calculate_checked_workbench(terrain(), data, accuracy=FIXED, allow_partial_scope=True)
    assert result_contract_is_current(full)
    assert full["inputs"]["workbench"]["special_pipe_materials"] == data["special_pipe_materials"]
    assert bool(full.get("special_pipe_material_items")) == (mode == "length")


@pytest.mark.parametrize("culvert", [False, True])
def test_partially_selected_pipe_keeps_entire_length_schedule_pending_and_adjacent_channel_measures(culvert):
    from 土石方计算.services.default_section_schemes import ensure_default_section_schemes
    parts = [{**pipe("上段", 0., 20.), "parent_asset_id": "管道"},
             {**pipe("下段", 20., 50.), "parent_asset_id": "管道"}]
    if culvert:
        for part in parts:
            part.update(kind="culvert", section_type="circular_culvert", source_type="圆管涵")
    data = length_source(ensure_default_section_schemes({"networks": [network(parts)]})[0], length=40.)
    data["networks"].append({**network([channel("支渠", 0., 10.)], 10.), "route_id": "channels"})
    first = data["networks"][0]["assets"][0]
    first["enabled"] = False
    ready = workbench_readiness(preparation_snapshot(data), terrain_ready=True)
    assert ready.action == "partial_ready" and ready.ready_count == 1
    assert any("已有区段未纳入" in message for entry in ready.rows for _, message in entry.schedule_reasons)
    with pytest.raises(ValueError, match="已有区段未纳入"):
        calculate_workbench(terrain(), data, accuracy=FIXED)
    _, result = calculate_checked_workbench(terrain(), data, accuracy=FIXED, allow_partial_scope=True)
    assert result_contract_is_current(result)
    assert {a["asset_id"] for a in result["rows"]} == {"支渠"}
    held, = result["calculation_deferred_assets"]
    assert held["asset_id"] == "下段" and "已有区段未纳入" in held["reason"]
    assert not result.get("special_pipe_material_items")
    first["enabled"] = True
    _, full = calculate_checked_workbench(terrain(), data, accuracy=FIXED, allow_partial_scope=True)
    assert result_contract_is_current(full) and full["special_pipe_material_items"]
    assert not full.get("calculation_deferred_assets")
    for part in data["networks"][0]["assets"]:
        part["enabled"] = False
    _, excluded = calculate_checked_workbench(terrain(), data, accuracy=FIXED, allow_partial_scope=True)
    assert result_contract_is_current(excluded) and not excluded.get("special_pipe_material_items")
    assert {row["asset_id"] for row in excluded["rows"]} == {"支渠"}
    assert excluded["inputs"]["workbench"]["special_pipe_materials"] == data["special_pipe_materials"]


@pytest.mark.parametrize(("gap", "percentage"), [("悬空", False), ("全段悬空", False), ("缺测并悬空", False), ("悬空", True)])
def test_automatic_pipe_exclusions_hold_only_the_owner_and_recalculate_from_saved_scope(gap, percentage, tmp_path):
    from test_automatic_unsupported_pipe_calculation import terrain as valley
    from test_automatic_unmeasured_terrain_delivery import strips
    from test_special_pipe_material_workbench import ROAD
    from 土石方计算.services.default_section_schemes import ensure_default_section_schemes
    from 土石方计算.services.special_pipe_materials import apply_length_materials, list_special_material_groups

    parts = [pipe("进口", 0., 4.), pipe("跨沟管", 4., 20.)]
    for part in parts:
        part["parent_asset_id"] = "整管"
        part["design_profile"] = normalize_design_profile([(part["station_start"], 10.), (part["station_end"], 10.)],
                                                           reference="pipe_axis")
    data = ensure_default_section_schemes({"networks": [network(parts, 20.)]})[0]
    quantity = {"object_percent": 95., "percent_basis": "whole_pipe"} if percentage else {"length_m": 19.}
    group, = list_special_material_groups(data)
    data = apply_length_materials(data, group["group_id"], [{"scheme_id": "tzk_pipe_d", "overrides": ROAD, **quantity}])
    data["networks"].append({**network([channel("邻渠", 0., 3.)], 3.), "route_id": "channel"})
    confirmation = _confirmation_rows(workbench_readiness(preparation_snapshot(data), terrain_ready=True))
    assert len(confirmation) == 3
    assert all(("整管折算" in detail) == (name != "邻渠") for _, name, _, detail, _ in confirmation)
    tin = valley() if gap == "悬空" else valley(False, 7.) if gap == "全段悬空" else strips((-10., 5., 11.), (8., 30., 7.))
    _, partial = calculate_checked_workbench(tin, data, accuracy=FIXED, allow_partial_scope=True)
    assert result_contract_is_current(partial)
    assert {row["asset_id"] for row in partial["rows"]} == {"邻渠"}
    suspended = partial["automatic_unsupported_pipe_ranges"]
    assert suspended["range_count"] >= 1
    if gap == "缺测并悬空":
        assert partial["terrain_unmeasured_ranges"]["range_count"] == 1
    if gap != "全段悬空":
        assert all("悬空" in r["reason"] for r in partial["calculation_deferred_assets"])
        assert {r["source_asset_id"] for r in partial["calculation_deferred_assets"]} <= {"跨沟管", "进口"}
    else:
        issue, = [r for r in partial["quantity_scope_issues"] if r.get("source_asset_ref")]
        assert issue["source_asset_ref"] in {r["source_asset_ref"] for r in partial["excluded_assets"]}
    assert any("悬空" in r["message"] and "总长度" in r["message"] for r in partial["quantity_scope_issues"])
    assert not partial.get("special_pipe_material_items")
    export_section_result(partial, tmp_path / "当前工程量.xlsx")
    book = load_workbook(tmp_path / "当前工程量.xlsx", read_only=True, data_only=True)
    try:
        assert list(book["悬空区段"].values)[-1][4] == pytest.approx(suspended["total_length_m"])
        if gap == "缺测并悬空":
            assert list(book["地形缺测区段"].values)[-1][4] == pytest.approx(partial["terrain_unmeasured_ranges"]["total_length_m"])
    finally:
        book.close()
    saved = partial["inputs"]["workbench"]
    assert saved["special_pipe_materials"] == data["special_pipe_materials"]
    _, repeated = calculate_checked_workbench(tin, saved, accuracy=FIXED, allow_partial_scope=True)
    assert repeated["input_hash"] == partial["input_hash"] and result_contract_is_current(repeated)
    _, full = calculate_checked_workbench(valley(False, 11.), saved, accuracy=FIXED, allow_partial_scope=True)
    assert result_contract_is_current(full) and full["special_pipe_material_items"]
    assert not full.get("calculation_deferred_assets") and not full.get("automatic_unsupported_pipe_ranges")
    assert {row["asset_id"] for row in full["rows"]} == {"邻渠", "进口", "跨沟管"}
    if gap == "悬空" and not percentage:
        _, direct = calculate_workbench(valley(False, 11.), saved, accuracy=FIXED)
        assert result_contract_is_current(direct) and direct["rows"] == full["rows"]
        assert direct["special_pipe_material_items"] == full["special_pipe_material_items"]


def test_missing_support_identifier_reports_its_own_field_during_partial_takeoff():
    from 土石方计算.services.contracts import ConstructionInputError
    from 土石方计算.services.workbench_scope import measurable_schedules
    missing, ready = channel("东渠", 0., 15.), channel("西渠", 0., 10.)
    missing.pop("design_profile")
    missing["calculation_deferred"] = {"code": "missing_profile"}
    data = {"networks": [network([missing], 15.), {**network([ready], 10.), "route_id": "west"}],
            "slope_support_rows": [support_row(id=None)]}
    assert measurable_schedules(data, issues=[])["slope_support_rows"] == data["slope_support_rows"]
    with pytest.raises(ConstructionInputError, match="支护行编号"):
        calculate_checked_workbench(terrain(), data, accuracy=FIXED, allow_partial_scope=True)


def test_legacy_unassigned_support_waits_without_deferring_ready_channels_on_another_route():
    first, second = channel("东渠", 0., 15.), channel("西渠", 0., 10.)
    data = {"networks": [network([first], 15.), {**network([second], 10.), "route_id": "west"}],
            "slope_support_rows": [support_row()]}
    profile = first.pop("design_profile")
    ready = workbench_readiness(preparation_snapshot(data), terrain_ready=True)
    assert ready.ready_count == 1 and ready.action == "partial_ready"
    assert len(ready.pending_support) == 1
    _, result = calculate_checked_workbench(terrain(), data, accuracy=FIXED, allow_partial_scope=True)
    assert result_contract_is_current(result)
    assert {a["asset_id"] for a in result["rows"]} == {"西渠"} and not result["slope_support"]["rows"]
    assert any(ready.pending_support[0] == issue.get("message") for issue in result["quantity_scope_issues"])
    first["design_profile"] = profile
    _, full = calculate_checked_workbench(terrain(), data, accuracy=FIXED, allow_partial_scope=True)
    assert len(full["slope_support"]["rows"]) == 1 and result_contract_is_current(full)


@pytest.mark.parametrize(("field", "value"), [("working_space_left", None), ("excavation_slope_left", 2.)])
def test_construction_change_holds_only_the_pipe_with_the_affected_schedule(field, value):
    data = length_source(source())
    data["networks"].append({**network([channel("支渠", 0., 10.)], 10.), "route_id": "channels"})
    construction = data["networks"][0]["assets"][0]["construction"]
    original = construction[field]
    construction[field] = value
    ready = workbench_readiness(preparation_snapshot(data), terrain_ready=True)
    assert ready.action == "partial_ready" and ready.ready_count == 1
    if value is not None:
        assert any(task.action == "special_materials" for task in ready.snapshot.tasks)
    _, partial = calculate_checked_workbench(terrain(), data, accuracy=FIXED, allow_partial_scope=True)
    assert result_contract_is_current(partial)
    assert {row["asset_id"] for row in partial["rows"]} == {"支渠"} and not partial.get("special_pipe_material_items")
    assert partial["inputs"]["workbench"]["special_pipe_materials"] == data["special_pipe_materials"]
    held, = partial["calculation_deferred_assets"]
    assert held["asset_id"] == "pipe" and ("工作面" in held["reason"] or "working_space" in held["reason"] or "规格" in held["reason"])
    construction[field] = original
    _, full = calculate_checked_workbench(terrain(), data, accuracy=FIXED, allow_partial_scope=True)
    assert result_contract_is_current(full) and full["special_pipe_material_items"]
