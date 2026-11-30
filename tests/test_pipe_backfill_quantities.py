"""The pipe compaction boundary partitions net trench backfill by volume."""

import math

import pytest

from test_section_workbench_geometry import asset as rectangular_culvert
from test_section_workbench_trenchless_scope import FIXED, network, pipe, terrain
from 土石方计算.services.pipe_batch_parameters import apply_pipe_batch_parameters
from 土石方计算.services.workbench_calculator import calculate_workbench


def assert_workbench_backfill_partition(payload, mechanical):
    for result in [payload, *payload["rows"], *payload["segments"]]:
        length_fraction = result.get("length", 20.) / 20.
        assert result["mechanical_backfill_volume"] == pytest.approx(mechanical * length_fraction)
        assert result["manual_backfill_volume"] + result["mechanical_backfill_volume"] == pytest.approx(
            result["backfill_volume"]
        )


def test_batch_height_moves_only_the_compaction_boundary():
    asset = pipe("p", 0., 20.)
    asset["construction"]["topsoil_stripping_thickness_m"] = 0.
    asset["construction"]["backfill_partition"] = {"above_crown_height_m": 0.5}
    inputs = {"networks": [network([asset], 20.)]}
    updated = apply_pipe_batch_parameters(inputs, [("route", "p")], {"manual_backfill_height": 0.8})

    _, initial = calculate_workbench(terrain(), inputs, accuracy=FIXED)
    _, changed = calculate_workbench(terrain(), updated, accuracy=FIXED)

    # The 2.2 m wide trench extends to z=10, and the pipe outside crown is at z=8.6.
    assert_workbench_backfill_partition(initial, mechanical=2.2 * (10. - 9.1) * 20.)
    assert_workbench_backfill_partition(changed, mechanical=2.2 * (10. - 9.4) * 20.)
    assert changed["manual_backfill_volume"] - initial["manual_backfill_volume"] == pytest.approx(13.2)
    assert changed["backfill_volume"] == pytest.approx(initial["backfill_volume"])
    assert changed["embankment_volume"] == initial["embankment_volume"] == 0.


def test_sloped_pipe_uses_the_outside_crown_on_each_vertical_section():
    asset = pipe("p", 0., 20.)
    asset["construction"]["topsoil_stripping_thickness_m"] = 0.
    asset["design_profile"]["elements"][0]["slope"] = 0.04
    asset["construction"]["backfill_partition"] = {"above_crown_height_m": 0.5}

    _, payload = calculate_workbench(terrain(), network([asset], 20.), accuracy=FIXED)

    # The crown of the vertical elliptical cut lies R*sqrt(1+grade²) above the axis.
    projected_radius = 0.6 * math.hypot(1., 0.04)
    mechanical = 20. * 2.2 * (10. - (8.4 + projected_radius + 0.5))
    assert payload["mechanical_backfill_volume"] == pytest.approx(mechanical)
    assert payload["manual_backfill_volume"] + mechanical == pytest.approx(payload["backfill_volume"])


def test_general_completion_editor_drives_asymmetric_embankment_quantities():
    from 土石方计算.services.pipe_general_section import apply_general_section, general_section_groups

    inputs = {"networks": [network([pipe("p", 0., 20.)], 20.)]}
    general, = general_section_groups(inputs, [("route", "p")])
    updated = apply_general_section(inputs, general["spans"], {
        "construction.target_mode": "cover_depth",
        "construction.final_cover_depth": 2.,
        "construction.bank_top_width_left": .6, "construction.bank_top_width_right": .3,
        "construction.bank_slope_left": 1., "construction.bank_slope_right": 2.,
    })

    _, initial = calculate_workbench(terrain(), inputs, accuracy=FIXED)
    _, changed = calculate_workbench(terrain(), updated, accuracy=FIXED)
    assert initial["embankment_volume"] == 0.
    # Crown z=8.6 plus 2 m gives a 0.6 m fill over the original z=10.
    # The top is 1.2 + 0.6 + 0.3 m wide with asymmetric 1:1/1:2 sides.
    assert changed["embankment_volume"] == pytest.approx((2.1 * .6 + 3. * .6**2 / 2) * 20)


@pytest.mark.parametrize(("height", "mechanical"), [(0.5, 33.2), (1.6, 0.)])
def test_pipe_encasement_and_new_embankment_are_outside_backfill_partition(height, mechanical):
    asset = pipe("p", 0., 20.)
    asset["construction"].update(
        target_mode="cover_above_terrain", final_cover_depth=2.,
        bank_top_width_left=0.6, bank_top_width_right=0.6,
        bank_slope_left=0.5, bank_slope_right=0.5,
        encasement={"side_thickness": 0.2, "bottom_thickness": 0.2, "top_thickness": 0.7},
        working_space_reference="pipe_outer", bedding_thickness=0., pipe_seat={"enabled": False},
        backfill_partition={"above_crown_height_m": height},
    )

    _, payload = calculate_workbench(terrain(), network([asset], 20.), accuracy=FIXED)

    # At height 0.5 m, the boundary is z=9.1 and the 1.6 m wide encasement ends at z=9.3.
    # The upper net trench therefore has (9.3-9.1)*(2.2-1.6) + (10-9.3)*2.2 m².
    assert_workbench_backfill_partition(payload, mechanical)
    assert payload["backfill_volume"] == pytest.approx(56.)
    assert payload["embankment_volume"] == pytest.approx(32.4)
    assert payload["total_fill_volume"] == pytest.approx(88.4)


def test_mixed_routes_report_compaction_volumes_only_for_pipe_rows():
    buried_pipe = pipe("p", 0., 20.)
    buried_pipe["construction"]["backfill_partition"] = {"above_crown_height_m": 0.5}
    pipe_route = network([buried_pipe], 20.)
    culvert_route = network([rectangular_culvert()], 10.)
    culvert_route["route_id"] = "culvert"

    _, payload = calculate_workbench(terrain(), {"networks": [pipe_route, culvert_route]}, accuracy=FIXED)

    pipe_row = next(row for row in payload["rows"] if row["section_type"] == "circular_culvert")
    culvert_row = next(row for row in payload["rows"] if row["section_type"] == "rectangular_culvert")
    assert culvert_row["backfill_volume"] > 0.
    assert payload["backfill_volume"] == pytest.approx(pipe_row["backfill_volume"] + culvert_row["backfill_volume"])
    culvert_segments = [segment for segment in payload["segments"] if segment["asset_id"] == culvert_row["asset_id"]]
    assert culvert_segments
    for key in ("manual_backfill_volume", "mechanical_backfill_volume"):
        assert payload[key] == pytest.approx(pipe_row[key])
        assert all(key not in result for result in [culvert_row, *culvert_segments])
