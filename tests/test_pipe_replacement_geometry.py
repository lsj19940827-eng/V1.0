"""The dimensions of a special foundation follow its drawing and the adopted project inputs."""
from copy import deepcopy
import math

import pytest

from test_default_section_schemes import source
from test_special_pipe_materials import base, group, quantity, selected
from 土石方计算.services.construction_rules import effective_construction
from 土石方计算.services.pipe_special_segments import save_pipe_segment, segment_records
from 土石方计算.services.replacement_geometry import WIDTH, WIDTH_ALIAS, SLOPE
from 土石方计算.services.section_scheme_bindings import draft_section_scheme_fields
from 土石方计算.services.special_pipe_materials import draft_special_material_fields, list_special_material_groups


def design():
    data = source()
    part = data["networks"][0]["assets"][0]
    part.update(parameter_source="user_confirmed")
    part["construction"].update(working_space_left=.65, working_space_right=.85,
                                excavation_slope_left=.5, excavation_slope_right=.5)
    return data


@pytest.mark.parametrize("resolve", [draft_section_scheme_fields, draft_special_material_fields])
def test_history_without_field_provenance_keeps_manual_values_and_can_restore_geometry(resolve):
    data = design()
    part = group(data)["general_asset"]
    scheme = selected("tzk_pipe_c")
    actual, fields = resolve(part, scheme, {})
    expected_width = 1.2 * math.sin(math.pi / 3) + 2 * fields["construction.pipe_seat.extension"] + .65 + .85
    assert fields[WIDTH] == pytest.approx(expected_width)
    assert fields[SLOPE] == .5
    # A historical nested width takes priority in the original geometry,
    # even when both it and the slope have no per-field provenance.
    part["construction"].update(foundation_replacement_width=2.9,
                                foundation_replacement={"width": 2.7, "side_slope": 0.})
    before = deepcopy(part["construction"])
    manual, _ = resolve(part, scheme, {})
    assert manual["construction"]["foundation_replacement_width"] == 2.7
    assert manual["construction"]["foundation_replacement"]["side_slope"] == 0
    assert manual["replacement_parameter_modes"] == {WIDTH: "manual", SLOPE: "manual"}
    reset, _ = resolve(part, scheme, {WIDTH: None, WIDTH_ALIAS: None, SLOPE: None})
    assert reset["replacement_parameter_modes"] == {WIDTH: "automatic", SLOPE: "automatic"}
    assert reset["construction"]["foundation_replacement_width"] == pytest.approx(expected_width)
    assert reset["construction"]["foundation_replacement"]["side_slope"] == .5
    assert "width" not in reset["construction"]["foundation_replacement"]
    assert part["construction"] == before
    same, _ = resolve(part, scheme, {WIDTH: expected_width, SLOPE: .5})
    assert same["replacement_parameter_modes"] == {WIDTH: "manual", SLOPE: "manual"}


def test_unknown_mixed_and_paddy_excavation_do_not_supply_replacement_slope():
    data = design()
    left = data["networks"][0]["assets"][0]
    right = deepcopy(left)
    left.update(parent_asset_id="pipe", asset_id="first", station_end=25.)
    right.update(parent_asset_id="pipe", asset_id="second", station_start=25.)
    right.pop("parameter_source")
    data["networks"][0]["assets"].append(right)
    groups = list_special_material_groups(data)
    assert len(groups) == 1
    general = groups[0]["general_asset"]
    for scheme_id in ("tzk_pipe_c", "tzk_pipe_paddy"):
        actual, fields = draft_special_material_fields(general, selected(scheme_id), {})
        assert SLOPE not in fields
        assert actual["construction"]["foundation_replacement"].get("side_slope") is None
    for part in (left, right):
        part["parameter_source"] = "user_confirmed"
    now = group(data)
    assert now["group_id"] == groups[0]["group_id"]
    assert draft_special_material_fields(now["general_asset"], selected("tzk_pipe_c"), {})[1][SLOPE] == .5
    assert SLOPE not in draft_special_material_fields(now["general_asset"], selected("tzk_pipe_paddy"), {})[1]


def test_recalculation_uses_current_work_space_and_newer_manual_foundation_edit():
    data = design()
    scheme = selected("tzk_pipe_c")
    result = save_pipe_segment(data, group(data)["group_id"], mode="station", scheme=scheme, start=5., end=15.)
    part = next(a for a in result["networks"][0]["assets"] if a["station_start"] == 5.)
    original = part["construction"]["foundation_replacement_width"]
    # The normal construction editor writes the actual values and their field overrides.
    new_space = part["construction"]["working_space_left"] + .2
    path = "construction.working_space_left"
    part["construction"]["working_space_left"] = new_space
    part.setdefault("drawing_user_overrides", {})[path] = new_space
    part.setdefault("section_scheme_user_overrides", {})[path] = new_space
    assert effective_construction(part)["foundation_replacement_width"] == pytest.approx(original + .2)
    area = (original + .2 - .5 * .6) * .6
    assert quantity(base(result), "foundation_replacement") == pytest.approx(10. * area)
    part["construction"]["foundation_replacement_width"] = 3.
    part["drawing_user_overrides"][WIDTH] = 3.
    part["section_scheme_user_overrides"][WIDTH] = 3.
    part["parameter_sources"][WIDTH] = "用户覆盖：本段施工参数"
    record = segment_records(next(g for g in list_special_material_groups(result) if any(
        a["station_start"] == 5. for a in g["parts"])))[0]
    assert record["overrides"][path] == new_space
    assert record["overrides"][WIDTH] == 3.
    assert quantity(base(result), "foundation_replacement") == pytest.approx(10. * (3. - .5 * .6) * .6)


def test_box_paddy_uses_actual_walls_half_metre_spaces_and_its_own_vertical_edges():
    from 土石方计算.services.section_scheme_bindings import apply_section_scheme, validate_section_scheme_bindings

    data = design()
    part = data["networks"][0]["assets"][0]
    part.update(section_type="rectangular_culvert", kind="culvert")
    part["section"] = {"inner_width": 2.2, "inner_height": 2.}
    part.pop("parameter_source")
    c = part["construction"]
    c.update(bedding_thickness=0., bedding_extension=0.)
    # The working faces supplied by this particular drawing are distinct from
    # a previous family's unconfirmed widths.
    c.pop("working_space_left")
    c.pop("working_space_right")
    altered = {"section.wall_thickness_left": .25, "section.wall_thickness_right": .35,
               "construction.excavation_slope_left": .5, "construction.excavation_slope_right": .5}
    scheme = selected("tzk_box_paddy")
    actual = apply_section_scheme(data, route_id="route", asset_id="pipe", scheme=scheme,
                                  station_start=0., station_end=50., overrides=altered)
    part = actual["networks"][0]["assets"][0]
    assert validate_section_scheme_bindings(actual)["valid"]
    assert part["construction"]["foundation_replacement_width"] == pytest.approx(3.8)
    assert part["construction"]["foundation_replacement"]["side_slope"] == 0
    for key in (WIDTH, SLOPE):
        assert part["drawing_parameter_sources"][key]["geometry_derived"]
    draft, _ = draft_section_scheme_fields(part, scheme, {WIDTH: 4.1, SLOPE: .25})
    assert draft["replacement_parameter_modes"] == {WIDTH: "manual", SLOPE: "manual"}
    one, _ = draft_section_scheme_fields(draft, scheme, {WIDTH: None, SLOPE: .25})
    assert one["replacement_parameter_modes"] == {WIDTH: "automatic", SLOPE: "manual"}
    assert one["construction"]["foundation_replacement_width"] == pytest.approx(3.8)


@pytest.mark.parametrize("resolve", [draft_section_scheme_fields, draft_special_material_fields])
def test_other_workspace_drawings_keep_previously_confirmed_project_values(resolve):
    part = group(design())["general_asset"]
    actual, _ = resolve(part, selected("tzk_pipe_d"), {})
    assert [actual["construction"]["working_space_" + face] for face in ("left", "right")] == [.65, .85]
    assert "replacement_parameter_modes" not in actual


def test_ordinary_pipe_size_change_uses_new_drawing_row_before_terrain_and_in_quantity():
    data = design()
    scheme = selected("tzk_pipe_c")
    result = save_pipe_segment(data, group(data)["group_id"], mode="station", scheme=scheme, start=5., end=15.)
    part = next(a for a in result["networks"][0]["assets"] if a["station_start"] == 5.)
    for key, value in {"nominal_diameter_m": .5, "outer_diameter": .7, "inner_diameter": .5}.items():
        path = "section." + key
        part["section"][key] = value
        part["drawing_user_overrides"][path] = value
        part["parameter_sources"][path] = "用户覆盖：本段规格"
    construction = effective_construction(part)
    assert construction["pipe_seat"]["extension"] == .1
    width = .7 * math.sin(math.pi / 3) + 2 * .1 + .65 + .85
    assert construction["foundation_replacement_width"] == pytest.approx(width)
    assert quantity(base(result), "foundation_replacement") == pytest.approx(10 * .6 * (width - .5 * .6))
