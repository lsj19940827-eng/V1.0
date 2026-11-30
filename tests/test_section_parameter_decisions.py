from copy import deepcopy
import json
import math

import pytest

from 土石方计算.services.pipe_construction_defaults import apply_pipe_construction_defaults
from 土石方计算.services.pipe_dimensions import mark_imported_pipe_diameter
from 土石方计算.services.section_parameter_decisions import section_parameter_decisions
from 土石方计算.services.section_scheme_bindings import (
    _check_constraints, draft_section_scheme_fields, hydraulic_dimensions,
)
from 土石方计算.services.section_scheme_catalog import load_section_schemes, match_section_scheme_size
from 土石方计算.services.special_pipe_materials import draft_special_material_fields


@pytest.fixture(scope="module")
def drawings():
    return {s["scheme_id"]: s for s in load_section_schemes()}


def pipe(section):
    return {"kind": "pipe", "section_type": "circular_culvert", "section": section, "construction": {}}


def test_source_decisions_separate_actual_origins_and_keep_source_unchanged(drawings):
    asset = pipe({"inner_diameter": .7, "wall_thickness": .025, "lining_thickness": .01})
    asset["original_fields"] = {"records": [{"section_params": {"D": .7}}]}
    asset["construction"]["bedding_extension"] = 0.
    asset["parameter_sources"] = {"construction.bedding_extension": "施工参数假定：无独立垫层"}
    old = deepcopy(asset)
    scheme = drawings["tzk_pipe_d"]
    overrides = {"construction.working_space_left": .83}
    rows = section_parameter_decisions(asset, scheme, overrides=overrides)
    assert rows["section.inner_diameter"]["origin"] == "imported"
    assert rows["section.outer_diameter"]["origin"] == "derived"
    assert rows["section.outer_diameter"]["value"] == pytest.approx(.77)
    assert rows["construction.encasement.top_thickness"]["origin"] == "drawing"
    assert rows["construction.bedding_extension"]["origin"] == "project_default"
    assert rows["construction.working_space_left"]["origin"] == "manual"
    assert not any(r["required"] and r["missing"] for r in rows.values())
    candidate, _ = draft_section_scheme_fields(asset, scheme, overrides)
    _check_constraints(candidate, scheme)
    assert asset == old and "outer_diameter" not in candidate["section"]


def test_row_only_equal_dns_select_the_real_size_table_but_mixed_sizes_stay_individual(drawings):
    asset = pipe({"pipes": [{"inner_diameter": .7, "wall_thickness": .04},
                            {"inner_diameter": .7, "wall_thickness": .04}], "pipe_spacing": .5})
    assert hydraulic_dimensions(asset)["section.inner_diameter"] == .7
    d = drawings["tzk_pipe_d"]
    for resolve in (draft_section_scheme_fields, draft_special_material_fields):
        candidate, fields = resolve(asset, d, {})
        _check_constraints(candidate, d)
        assert fields["construction.encasement.top_thickness"] == .35
    asset["section"]["pipes"][1]["inner_diameter"] = 1.
    assert "section.inner_diameter" not in hydraulic_dimensions(asset)
    asset["section"]["inner_diameter"] = .7  # A saved section summary can mirror the first pipe.
    assert match_section_scheme_size(d, hydraulic_dimensions(asset))[1:] == ("section.pipes", None, None)
    row = section_parameter_decisions(asset, d)["section.outer_diameter"]
    assert row["value"] == pytest.approx([.78, 1.08]) and not row["missing"]
    for resolve in (draft_section_scheme_fields, draft_special_material_fields):
        candidate, fields = resolve(asset, d, {})
        assert "construction.encasement.top_thickness" not in fields
        with pytest.raises(ValueError, match="encasement.top_thickness"):
            _check_constraints(candidate, d)
    asset["section"]["pipes"][1]["inner_diameter"] = None
    assert section_parameter_decisions(asset, d)["section.outer_diameter"]["missing"]


def test_asymmetric_encasement_and_common_culvert_wall_satisfy_actual_geometry():
    source = {"construction": {"encasement": {"left_thickness": .26, "right_thickness": .33}},
              "section": {"wall_thickness": .22}}
    fields = ["construction.encasement.side_thickness", "section.wall_thickness_left", "section.wall_thickness_right"]
    scheme = {"required_fields": fields}
    rows = section_parameter_decisions(source, scheme)
    assert rows[fields[0]]["value"] == [.26, .33]
    assert rows[fields[1]]["value"] == rows[fields[2]]["value"] == .22
    assert not any(rows[path]["missing"] for path in fields)
    _check_constraints(source, scheme)
    del source["construction"]["encasement"]["right_thickness"]
    assert section_parameter_decisions(source, scheme)[fields[0]]["missing"]
    with pytest.raises(ValueError, match="encasement.side_thickness"):
        _check_constraints(source, scheme)


def test_conditional_terrain_geometry_does_not_block_global_adoption(drawings):
    scheme = drawings["tzk_rect_family"]
    asset = {"section": {"wall_thickness": .2, "base_thickness": .2}, "construction": {}}
    rows = section_parameter_decisions(asset, scheme)
    profile = rows["section.foundation_replacement_profile"]
    assert profile["missing"] and profile["conditional"] and not profile["required"]
    assert any("半挖半填" in name for name in profile["conditions"])
    assert not any(r["missing"] and r["required"] for r in rows.values())
    _check_constraints(asset, scheme)
    scheme = {"source_review_required": "原图有效性待核定"}
    assert section_parameter_decisions(asset, scheme)["section.source_review_confirmed"]["required"]


@pytest.mark.parametrize("resolve", [draft_section_scheme_fields, draft_special_material_fields])
def test_unlisted_variant_cannot_use_the_ordinary_sand_bed_as_concrete_seat(resolve, drawings):
    source = pipe({"inner_diameter": .775})
    mark_imported_pipe_diameter(source)
    apply_pipe_construction_defaults(source)
    assert source["construction"]["pipe_seat"]["base_thickness"] == .15
    scheme = drawings["tzk_pipe_a"]
    candidate, fields = resolve(source, scheme, {})
    rows = section_parameter_decisions(candidate, scheme, resolved_fields=fields)
    assert rows["construction.pipe_seat.base_thickness"]["missing"]
    assert rows["construction.pipe_seat.extension"]["missing"]
    assert rows["construction.working_space_left"]["value"] == .8
    with pytest.raises(ValueError, match="pipe_seat.base_thickness"):
        _check_constraints(candidate, scheme)
    wrap = drawings["tzk_pipe_d"]
    candidate, _ = resolve(source, wrap, {})
    assert not (candidate["construction"].get("pipe_seat") or {}).get("enabled")


def test_uniform_wall_survives_defaults_save_and_actual_quantity_calculation():
    from test_dedicated_structure_quantities import inputs, terrain
    from 土石方计算.services.construction_defaults import apply_assumed_construction
    from 土石方计算.services.workbench_calculator import calculate_workbench

    data = inputs("rectangular_culvert", {"inner_width": 1.5, "inner_height": 1.2, "wall_thickness": .42,
        "wall_thickness_left": None, "wall_thickness_right": .36, "roof_thickness": .25, "base_thickness": .2}, kind="culvert")
    apply_assumed_construction(data)
    network = data["networks"][0]
    network["assets"] = json.loads(json.dumps(network["assets"]))
    asset = network["assets"][0]
    assert asset["section"].get("wall_thickness_left") is None and asset["section"]["wall_thickness_right"] == .36
    _, actual = calculate_workbench(terrain(5.), data)
    assert actual["concrete_volume"] == pytest.approx(((1.5 + .42 + .36) * (1.2 + .25 + .2) - 1.5 * 1.2) * 10.)


def test_multi_pipe_offsets_survive_defaults_drawing_save_and_recalculation(drawings):
    from test_default_section_schemes import source
    from test_section_workbench_trenchless_scope import terrain, FIXED
    from 土石方计算.services.construction_defaults import apply_assumed_construction
    from 土石方计算.services.section_scheme_bindings import apply_section_scheme
    from 土石方计算.services.workbench_calculator import calculate_workbench

    data = source()
    part = data["networks"][0]["assets"][0]
    part["section"] = {"nominal_diameter_m": .7, "pipes": [
        {"nominal_diameter_m": .7, "inner_diameter": .7, "outer_diameter": .8, "wall_thickness": .05,
         "material": "steel", "offset": x} for x in (-.7, .7)]}
    apply_assumed_construction(data)
    assert "pipe_spacing" not in part["section"]
    data = apply_section_scheme(data, route_id="route", asset_id="pipe", scheme=drawings["tzk_pipe_d"],
                                station_start=0., station_end=50.)
    network = data["networks"][0]
    network["assets"] = json.loads(json.dumps(network["assets"]))
    asset = network["assets"][0]
    row = section_parameter_decisions(asset, drawings["tzk_pipe_d"])["section.pipe_spacing"]
    assert row["origin"] == "derived" and row["value"] == pytest.approx([.6])
    _, actual = calculate_workbench(terrain(), data, accuracy=FIXED)
    enclosure = next(item for item in actual["quantity_items"] if item.get("component_id") == "pipe_encasement")
    assert enclosure["quantity"] == pytest.approx(((1.4 + .8 + .7) * (.8 + .7) - 2 * math.pi * .4**2) * 50, rel=.003)


def test_reopening_a_concrete_seat_keeps_its_manual_value_after_replacing_sand(drawings):
    from test_default_section_schemes import source
    from 土石方计算.services.section_scheme_bindings import apply_section_scheme, validate_section_scheme_bindings

    data = source()
    part = data["networks"][0]["assets"][0]
    apply_pipe_construction_defaults(part)
    scheme = drawings["tzk_pipe_a"]
    path = "construction.pipe_seat.base_thickness"
    args = dict(route_id="route", asset_id="pipe", scheme=scheme, station_start=0., station_end=50.)
    data = apply_section_scheme(data, overrides={path: .28}, **args)
    data = apply_section_scheme(data, **args)
    assert validate_section_scheme_bindings(data)["valid"]
    part = data["networks"][0]["assets"][0]
    assert part["construction"]["pipe_seat"]["base_thickness"] == .28
    assert part["section_scheme_user_overrides"][path] == .28
