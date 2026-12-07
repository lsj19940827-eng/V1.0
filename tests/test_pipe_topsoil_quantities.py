"""Measure the open-cut topsoil strip and deduct it from eligible trench backfill."""
import math

from openpyxl import load_workbook
import pytest

from test_automatic_unsupported_pipe_calculation import source as suspension_source
from test_automatic_unsupported_pipe_calculation import terrain as valley_terrain
from test_automatic_unmeasured_terrain_delivery import strips
from test_section_workbench_trenchless_scope import FIXED, network, pipe, terrain
from 土石方计算.io.section_exporter import export_section_result
from 土石方计算.services.workbench_calculator import calculate_workbench, query_workbench_section


THICKNESS = "topsoil_stripping_thickness_m"
STRIPPED = "topsoil_stripping_volume"


def test_default_stripping_integrates_the_actual_sloping_cut():
    asset = pipe("p", 0., 20.)
    asset["design_profile"]["elements"][0]["z_start"] = 8.4
    asset["construction"].update(
        working_space_left=.1, working_space_right=.1,
        excavation_slope_left=1., excavation_slope_right=1.,
        bedding_thickness=0., bedding_extension=0., pipe_seat={"enabled": False},
        backfill_partition={"above_crown_height_m": .5},
    )
    data = network([asset], 20.)
    tin = terrain()
    _, result = calculate_workbench(tin, data, accuracy=FIXED)
    section = query_workbench_section(tin, data, "p", 9., accuracy=FIXED)
    roles = section["roles"]

    # The trench runs from z=7.8 to z=10, from 1.4 m at the bottom to 5.8 m at ground.
    gross_cut = (1.4 + 5.8) / 2 * 2.2
    stripped = 5.8 * .4 - .4**2
    gross_upper = 5.8 * .5 - .5**2
    assert roles["excavation"]["area"] == pytest.approx(gross_cut)
    assert roles["ordinary_excavation"]["area"] == pytest.approx(gross_cut - stripped)
    assert roles["topsoil_stripping"]["area"] == pytest.approx(stripped)
    assert roles["topsoil_backfill_deduction"]["area"] == pytest.approx(stripped)
    assert roles["mechanical_backfill"]["area"] == pytest.approx(gross_upper - stripped)
    assert roles["backfill"]["area"] + stripped == pytest.approx(roles["backfill_before_topsoil"]["area"])
    for row in [result, *result["rows"], *result["segments"]]:
        length = row.get("length", 20.)
        assert row[STRIPPED] == pytest.approx(stripped * length)
        assert row["excavation_volume"] == pytest.approx(row["ordinary_excavation_volume"] + row[STRIPPED])
        assert row["backfill_volume"] == pytest.approx(row["manual_backfill_volume"] + row["mechanical_backfill_volume"])
    handoff, = result["topsoil_stripping_ranges"]
    assert handoff[THICKNESS] == pytest.approx(.4)
    assert handoff[STRIPPED] == pytest.approx(stripped * 20.)


def test_shallow_cover_deducts_only_the_upper_backfill_above_compaction_boundary():
    asset = pipe("shallow", 0., 20.)
    asset["design_profile"]["elements"][0]["z_start"] = 9.
    asset["construction"].update(backfill_partition={"above_crown_height_m": .3},
                                 bedding_extension=0., pipe_seat={"enabled": False})
    asset["construction"][THICKNESS] = 0.
    tin = terrain()
    data = network([asset], 20.)
    _, before = calculate_workbench(tin, data, accuracy=FIXED)
    asset["construction"][THICKNESS] = .4
    _, after = calculate_workbench(tin, data, accuracy=FIXED)

    # The 2.2 m wide trench strips 0.4 m. Only the top 0.1 m is above the split at z=9.9.
    assert not before.get("topsoil_stripping_ranges")
    assert before["mechanical_backfill_volume"] == pytest.approx(2.2 * .1 * 20.)
    assert after[STRIPPED] == pytest.approx(2.2 * .4 * 20.)
    assert after["topsoil_backfill_deduction_volume"] == pytest.approx(2.2 * .1 * 20.)
    assert after["mechanical_backfill_volume"] == pytest.approx(0.)
    assert after["backfill_before_topsoil_volume"] == pytest.approx(before["backfill_volume"])
    assert after["backfill_volume"] == pytest.approx(before["manual_backfill_volume"])
    for field in ("excavation_volume", "manual_backfill_volume", "bedding_volume", "concrete_volume", "embankment_volume"):
        assert after[field] == pytest.approx(before[field])


def test_known_shallow_overburden_limits_stripping_without_reclassifying_bedrock():
    asset = pipe("分层管段", 0., 20.)
    asset["construction"].update(
        bedding_thickness=0., bedding_extension=0., pipe_seat={"enabled": False},
        excavation_layer_mode="surface_thickness", overburden_thickness=.2,
        overburden_slope_left=0., overburden_slope_right=0., bedrock_slope_left=0., bedrock_slope_right=0.,
    )
    data = network([asset], 20.)
    asset["construction"][THICKNESS] = 0.
    _, unstripped = calculate_workbench(terrain(), data, accuracy=FIXED)
    asset["construction"][THICKNESS] = .4
    _, result = calculate_workbench(terrain(), data, accuracy=FIXED)

    # The 2.2 m trench has 0.2 m of overburden above bedrock at z=9.8.
    actual_strip = 2.2 * .2 * 20.
    assert unstripped["overburden_volume"] == pytest.approx(actual_strip)
    assert result["overburden_volume"] == pytest.approx(0.)
    assert result["bedrock_volume"] == pytest.approx(unstripped["bedrock_volume"])
    assert result[STRIPPED] == pytest.approx(actual_strip)
    assert result["ordinary_excavation_volume"] == pytest.approx(result["bedrock_volume"])
    assert result["topsoil_backfill_deduction_volume"] == pytest.approx(actual_strip)
    handoff, = result["topsoil_stripping_ranges"]
    assert handoff[THICKNESS] == pytest.approx(.4)


def test_actual_station_ranges_and_coordination_workbook_use_the_same_volumes(tmp_path):
    assets = [pipe("薄层区段", 0., 4.25), pipe("厚层区段", 4.25, 14.75), pipe("免剥区段", 14.75, 20.)]
    for asset, thickness in zip(assets, (.2, .55, 0.), strict=True):
        asset["construction"]["bedding_extension"] = 0.
        asset["construction"][THICKNESS] = thickness
    data = network(assets, 20.)
    data["name"] = "配合试验线路"
    tin = strips((-10., 6.99, 10.), (7.01, 30., 10.))
    _, result = calculate_workbench(tin, data, accuracy=FIXED)
    gap, = result["terrain_unmeasured_ranges"]["ranges"]
    a, b = gap["station_start"], gap["station_end"]
    expected = [(0., 4.25, .2), (4.25, a, .55), (b, 14.75, .55)]
    measured = sorted(result["topsoil_stripping_ranges"], key=lambda row: row["start_station"])
    assert len(measured) == len(expected)
    assert [row["asset_name"] for row in measured] == ["薄层区段", "厚层区段", "厚层区段"]
    for row, (start, end, depth) in zip(measured, expected, strict=True):
        assert row["line_name"] == "配合试验线路"
        assert (row["start_station"], row["end_station"], row["length_m"], row[THICKNESS]) == pytest.approx(
            (start, end, end - start, depth)
        )
        assert row[STRIPPED] == pytest.approx(2.2 * depth * (end - start))
    expected_total = math.fsum(row[STRIPPED] for row in measured)
    assert result[STRIPPED] == pytest.approx(expected_total)

    target = tmp_path / "工程量.xlsx"
    export_section_result(result, target)
    workbook = load_workbook(target, read_only=True, data_only=True)
    try:
        headers, *coordination = workbook["表土剥离区段"].values
        assert headers == ("线路", "建筑物", "起桩（m）", "终桩（m）", "计量长度（m）", "表土剥离（m³）")
        *details, total = coordination
        assert len(details) == len(measured)
        for row, source in zip(sorted(details, key=lambda row: row[2]), measured, strict=True):
            assert row[:2] == (source["line_name"], source["asset_name"])
            assert row[2:] == pytest.approx(tuple(source[key] for key in ("start_station", "end_station", "length_m", STRIPPED)))
        assert total[0] == "合计" and total[-1] == pytest.approx(expected_total)
        summary = {label: amount for _, label, _, amount in list(workbook["结构形式汇总"].values)[1:]}
        assert summary["表土剥离"] == pytest.approx(expected_total)
        assert summary["普通开挖"] + summary["表土剥离"] == pytest.approx(summary["天然开挖合计"])
        assert summary["土石回填"] == pytest.approx(result["manual_backfill_volume"])
        assert summary["土石填筑"] == pytest.approx(result["mechanical_backfill_volume"])
        assert summary["周边回填合计"] == pytest.approx(result["backfill_volume"])
        assert "地形缺测区段" in workbook.sheetnames
    finally:
        workbook.close()


def test_automatic_suspension_interrupts_the_stripping_ranges():
    inputs = suspension_source()
    inputs["networks"][0]["assets"][0]["construction"].pop(THICKNESS)
    _, result = calculate_workbench(valley_terrain(), inputs, accuracy={"profile_step": 2.})
    suspended, = result["automatic_unsupported_pipe_ranges"]["ranges"]
    a, b = suspended["station_start"], suspended["station_end"]
    left, right = sorted(result["topsoil_stripping_ranges"], key=lambda row: row["start_station"])
    assert (left["start_station"], left["end_station"]) == pytest.approx((0., a))
    assert (right["start_station"], right["end_station"]) == pytest.approx((b, 20.))
    assert left[STRIPPED] > 0. and right[STRIPPED] > 0.
    assert left[STRIPPED] + right[STRIPPED] == pytest.approx(result[STRIPPED])
