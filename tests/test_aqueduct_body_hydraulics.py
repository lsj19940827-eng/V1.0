import pytest

from 土石方计算.adapters.workbench_sources import import_workbench_project
from 土石方计算.services.aqueduct_body_hydraulics import (
    aqueduct_hydraulic_inputs, aqueduct_hydraulic_status, calculate_aqueduct_hydraulics,
)


def test_sizing_and_fixed_radius_use_the_hydraulic_design_kernel():
    from calc_渠系计算算法内核.渡槽设计 import quick_calculate_u

    inputs = {"Q": 6.4, "n": .014, "slope_inv": 2500., "manual_R": 1.6, "tie_rod_height": .30}
    for fixed in (False, True):
        actual = calculate_aqueduct_hydraulics(inputs, fixed_radius=fixed)
        expected = quick_calculate_u(6.4, .014, 2500., .1, 100., 1.6 if fixed else None, tie_rod_height=.30)
        assert actual == expected
        assert actual["f"] + actual["R"] == pytest.approx(actual["H_total"])
        assert actual["hydraulic_f"] + actual["R"] == pytest.approx(actual["tie_bottom_height"])
    for field, value in (("manual_R", None), ("slope_inv", "nan"), ("n", -1), ("Q", float("inf")),
                         ("manual_increase_percent", -1), ("v_max", 0), ("tie_rod_height", -.1)):
        with pytest.raises(ValueError):
            calculate_aqueduct_hydraulics({**inputs, field: value}, fixed_radius=True)


def test_fixed_velocity_warning_retains_depths_and_clearance_for_drawn_radius():
    inputs = {"Q": 4.2, "n": .014, "slope_inv": 2000., "manual_R": 1.33,
              "v_max": 1.30, "manual_increase_percent": 30., "tie_rod_height": .15}
    result = calculate_aqueduct_hydraulics(inputs, fixed_radius=True)
    assert not result["velocity_check_passed"] and "流速" in result["velocity_warning"]
    assert result["V_increased"] > inputs["v_max"]
    assert result["h_increased"] > result["h_design"] > 0
    assert result["increased_tie_bottom_clearance"] == pytest.approx(
        result["R"] + result["f"] - inputs["tie_rod_height"] - result["h_increased"])
    config = {"template_id": "SZ1", "hydraulic_result": result, "overrides": {"Straight": result["f"]}}
    assert aqueduct_hydraulic_status(config)[0] == "velocity"
    config["overrides"]["Straight"] -= .05
    assert aqueduct_hydraulic_status(config)[0] == "low_straight"


def test_batch_to_quantity_asset_preserves_hydraulic_inputs(tmp_path):
    from openpyxl import Workbook
    from app_渠系计算前端.batch.schema import (
        COL_BUILDING_NAME, COL_N, COL_Q, COL_R, COL_SECTION_TYPE, COL_SEGMENT, COL_SLOPE,
        COL_TIE_ROD_HEIGHT, COL_V_MAX, COL_V_MIN, COL_X, COL_Y, INPUT_HEADERS,
    )
    from 土石方计算.services.batch_water_profile import calculate_batch_water_profile

    book = Workbook()
    sheet = book.active
    sheet.append(["渠道名称", "试验", "渠道级别", "支渠", "起始水位", 100., "起始桩号", 0., "加大流量", "7.68"])
    sheet.append(INPUT_HEADERS)
    for station in (0., 40.):
        row = [None] * len(INPUT_HEADERS)
        for column, value in {
            COL_SEGMENT: 1, COL_BUILDING_NAME: "试验渡槽", COL_SECTION_TYPE: "渡槽-U形",
            COL_X: station, COL_Y: 0., COL_Q: 6.4, COL_R: 1.6, COL_TIE_ROD_HEIGHT: .30,
            COL_N: .014, COL_SLOPE: 2500., COL_V_MIN: .3, COL_V_MAX: 3.,
        }.items():
            row[column] = value
        sheet.append(row)
    path = tmp_path / "渡槽水力.xlsx"
    book.save(path)
    project = calculate_batch_water_profile(path)
    assets = [asset for network in import_workbench_project(project)["networks"] for asset in network["assets"]]
    asset, = [entry for entry in assets if entry["section_type"] == "aqueduct_u"]
    inputs = aqueduct_hydraulic_inputs(asset)
    assert inputs == pytest.approx({"Q": 6.4, "manual_R": 1.6, "n": .014, "slope_inv": 2500.,
                                   "tie_rod_height": .30, "v_min": .3, "v_max": 3., "manual_increase_percent": 20.})
    result = calculate_aqueduct_hydraulics(inputs, fixed_radius=True)
    batch = project["merged_panel"]["batch_panel_compat"]["batch_results"][0]["result"]
    for key in ("R", "H_total", "f", "h_design", "h_increased"):
        assert result[key] == pytest.approx(batch[key])


def test_old_asset_reads_water_profile_gradient_and_ignores_hydraulic_radius():
    nodes = [{"structure_type": "渡槽-U形", "name": "试验渡槽", "flow_section": "1",
              "x": x, "y": 0., "station_MC": x, "flow": 2., "roughness": .015, "slope_i": .0004,
              "structure_height": 1.8, "section_params": {"R": .57, "use_increase": False}}
             for x in (0., 20.)]
    project = {"water_profile_panel": {"calculated_nodes": nodes,
                                       "project_settings": {"设计流量列表": [2.], "加大流量列表": [2.5]}}}
    asset = import_workbench_project(project)["networks"][0]["assets"][0]
    assert aqueduct_hydraulic_inputs(asset)["manual_increase_percent"] == 0.
    asset.pop("aqueduct_source_inputs")
    assert aqueduct_hydraulic_inputs(asset) == pytest.approx(
        {"Q": 2., "n": .015, "slope_inv": 2500., "manual_increase_percent": 0., "v_min": .1})
    asset["section"]["inner_radius"] = .57  # 旧版水面线适配器曾将 R 当作净半径保存。
    assert "manual_R" not in aqueduct_hydraulic_inputs(asset)
    asset["drawing_user_overrides"] = {"section.inner_radius": .57}
    assert aqueduct_hydraulic_inputs(asset)["manual_R"] == .57


def test_batch_inputs_match_building_and_flow_section_at_coincident_points():
    from app_渠系计算前端.batch.schema import (
        COL_BUILDING_NAME, COL_N, COL_Q, COL_R, COL_SECTION_TYPE, COL_SEGMENT, COL_SLOPE, COL_X, COL_Y, INPUT_HEADERS,
    )

    nodes = []
    rows = []
    for x in (0., 20.):
        nodes.append({"structure_type": "渡槽-U形", "name": "甲槽", "flow_section": "2",
                      "x": x, "y": 0., "station_MC": x})
        for name, segment, q, radius in (("甲槽", 1, 9., 2.5), ("乙槽", 2, 12., 3.), ("甲槽", 2, 4., 1.4)):
            row = [None] * len(INPUT_HEADERS)
            for column, value in {COL_BUILDING_NAME: name, COL_SEGMENT: segment, COL_X: x, COL_Y: 0.,
                                  COL_SECTION_TYPE: "渡槽-U形", COL_Q: q, COL_R: radius,
                                  COL_SLOPE: 2200., COL_N: .015}.items():
                row[column] = value
            rows.append(row)
    project = {"water_profile_panel": {"calculated_nodes": nodes}, "batch_panel": {"input_rows": rows}}
    asset = import_workbench_project(project)["networks"][0]["assets"][0]
    assert aqueduct_hydraulic_inputs(asset) == pytest.approx(
        {"Q": 4., "n": .015, "slope_inv": 2200., "manual_R": 1.4, "v_min": .1})


def test_body_sizing_preserves_explicit_velocity_limits(monkeypatch):
    from calc_渠系计算算法内核 import 渡槽设计
    from calc_渠系计算算法内核.velocity_limits import UNLIMITED_VELOCITY

    limits = []
    def calculate(**values):
        limits.append(values["v_max"])
        return {"success": True}

    monkeypatch.setattr(渡槽设计, "quick_calculate_u", calculate)
    inputs = {"Q": 4., "n": .015, "slope_inv": 2200.}
    for extra in ({}, {"v_max": ""}, {"v_max": 100}):
        calculate_aqueduct_hydraulics({**inputs, **extra})
    assert limits == [UNLIMITED_VELOCITY, UNLIMITED_VELOCITY, 100.]
    assert "v_max" not in aqueduct_hydraulic_inputs({"aqueduct_source_inputs": {}})
    assert aqueduct_hydraulic_inputs({"aqueduct_source_inputs": {"v_max": 100.}})["v_max"] == 100.
