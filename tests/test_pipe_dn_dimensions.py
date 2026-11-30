"""DN occupations retain source hydraulics and never fabricate pipe materials."""
from copy import deepcopy
import math

import numpy as np
import pytest

from 土石方计算.adapters.source_adapters import adapt_profile_nodes, load_batch_sample
from 土石方计算.adapters.workbench_sources import import_workbench_project
from 土石方计算.models.terrain import TINModel
from 土石方计算.services.construction_defaults import apply_assumed_construction
from 土石方计算.services.contracts import ConstructionInputError
from 土石方计算.services.design_profiles import normalize_design_profile, evaluate_pipe_axis
from 土石方计算.services.network_alignment import build_ip_alignment
from 土石方计算.services.network_section_calculator import calculate_network_sections
from 土石方计算.services.pipe_dimensions import (
    construction_pipe_dimension_values, mark_imported_pipe_diameter,
    normalize_pipe_dimensions, use_nominal_pipe_envelope,
)
from 土石方计算.services.pipe_general_section import apply_general_section, edited_general_section, general_section_groups
from 土石方计算.services.section_geometry import pipe_specs, section_structure
from 土石方计算.services.section_scheme_bindings import validate_section_scheme_bindings
from 土石方计算.services.section_scheme_catalog import resolve_section_scheme_fields


def asset(*, kind="pipe", diameter=1., outer=None, reference="pipe_axis", count=1):
    section = {"inner_diameter": diameter, "pipe_count": count, "pipe_spacing": .5}
    if outer is not None:
        section["outer_diameter"] = outer
    result = {"asset_id": "P", "name": "P", "kind": kind,
        "section_type": "circular_culvert", "section": section, "construction": {},
        "alignment": {"elevation_reference": reference}, "workbench_geometry": True,
        "station_start": 0., "station_end": 10.}
    mark_imported_pipe_diameter(result)
    return result


def test_new_import_uses_dn_for_earthwork_and_preserves_hydraulic_d():
    value = asset(diameter=1.4)
    apply_assumed_construction({"networks": [{"assets": [value]}]})
    section = value["section"]
    assert section["inner_diameter"] == section["hydraulic_inner_diameter_m"] == 1.4
    assert section["nominal_diameter_m"] == section["outer_diameter"] == 1.4
    assert section["earthwork_envelope_only"] is True
    assert not {"wall_thickness", "lining_thickness", "material"}.intersection(section)
    structure = section_structure(value, elevation=8.)
    assert structure["outer"].bounds == pytest.approx((-.7, 7.3, .7, 8.7))
    assert all(g.is_empty for g in structure["materials"].values())


def test_existing_explicit_outer_and_full_construction_are_preserved():
    value = asset(outer=1.2)
    assert value["section"]["outer_diameter"] == 1.2
    assert "dn_envelope_diameter_m" not in value["section"]
    real = {"asset_id": "old", "kind": "pipe", "section_type": "circular_culvert",
        "section": {"inner_diameter": 1., "outer_diameter": 1.3, "wall_thickness": .15, "material": "steel"}}
    before = deepcopy(real)
    assert normalize_pipe_dimensions(real) is False
    assert real == before
    mark_imported_pipe_diameter(real)
    for key, prior in before["section"].items():
        assert real["section"][key] == prior
    assert "earthwork_envelope_only" not in real["section"]
    assert pipe_specs(real["section"], require_material=True)[0]["inner_diameter"] == 1.


def test_nominal_change_updates_only_auto_envelope_and_keeps_manual_outer():
    value = asset()
    value["section"]["nominal_diameter_m"] = 1.5
    normalize_pipe_dimensions(value)
    assert value["section"]["outer_diameter"] == 1.5
    value["section"]["outer_diameter"] = 1.7
    value["section"]["nominal_diameter_m"] = 1.6
    normalize_pipe_dimensions(value)
    assert value["section"]["outer_diameter"] == 1.7
    assert value["section"]["inner_diameter"] == 1.


def test_adopted_construction_wall_updates_general_section_and_can_be_reset_to_zero():
    from test_section_workbench_trenchless_scope import network
    value = asset(diameter=.7, outer=.75)
    value["drawing_user_overrides"] = {"section.outer_diameter": .75}
    inputs = {"networks": [network([value], length=10.)], "historical_results": {"volumes": [999.]}}
    member = ("route", "P")
    original = deepcopy(inputs)
    sizes, = construction_pipe_dimension_values(value)
    assert sizes["construction_wall_thickness_m"] == 0.
    assert sizes["outer_diameter"] == .75 and sizes["has_legacy_outer_diameter"]
    group, = general_section_groups(inputs, [member])
    path = "section.construction_wall_thickness_m"
    draft = edited_general_section(group["asset"], {path: .01})
    changed = apply_general_section(inputs, group["spans"], {path: .01})
    adopted = changed["networks"][0]["assets"][0]
    assert draft["section"]["outer_diameter"] == adopted["section"]["outer_diameter"] == pytest.approx(.72)
    assert adopted["section"]["hydraulic_inner_diameter_m"] == .7
    assert "wall_thickness" not in adopted["section"]
    assert "section.outer_diameter" not in adopted["drawing_user_overrides"]
    assert validate_section_scheme_bindings(changed)["valid"]
    latest, = general_section_groups(changed, [member])
    reset = apply_general_section(changed, latest["spans"], {path: 0.})
    assert reset["networks"][0]["assets"][0]["section"]["outer_diameter"] == .7
    assert reset["historical_results"] == original["historical_results"]
    assert inputs["networks"][0]["assets"] == original["networks"][0]["assets"]
    with pytest.raises(ConstructionInputError, match="非负"):
        apply_general_section(changed, latest["spans"], {path: -.01})
    legacy_edit = apply_general_section(changed, latest["spans"], {"section.outer_diameter": .78})
    legacy_section = legacy_edit["networks"][0]["assets"][0]["section"]
    assert legacy_section["outer_diameter"] == .78
    assert "construction_wall_thickness_m" not in legacy_section
    assert validate_section_scheme_bindings(legacy_edit)["valid"]


def test_construction_wall_is_independent_per_pipe_and_keeps_the_other_legacy_outer():
    value = asset(diameter=.7, count=2)
    value["section"]["pipes"] = [
        {"inner_diameter": .7, "nominal_diameter_m": .7, "outer_diameter": .7},
        {"inner_diameter": .9, "nominal_diameter_m": .9, "outer_diameter": .95},
    ]
    changed = edited_general_section(value, {
        "section.pipes[1].nominal_diameter_m": .72,
        "section.pipes[1].construction_wall_thickness_m": .01,
    })
    assert [p["outer_diameter"] for p in pipe_specs(changed["section"])] == pytest.approx([.74, .95])
    assert changed["section"]["pipes"][0]["inner_diameter"] == .7
    assert construction_pipe_dimension_values(changed)[1]["has_legacy_outer_diameter"]


def test_inline_general_layout_preserves_individual_specs_and_replays_after_count_and_actual_outer_edits():
    from test_section_workbench_trenchless_scope import network
    from 土石方计算.services.section_scheme_bindings import replay_section_schemes

    value = asset(diameter=.7, count=2)
    value["section"]["pipes"] = [
        {"inner_diameter": .7, "nominal_diameter_m": .7, "outer_diameter": .7, "offset": -.65},
        {"inner_diameter": .9, "nominal_diameter_m": .9, "outer_diameter": .9, "offset": .65},
    ]
    original = {"networks": [network([value], length=10.)]}
    member = ("route", "P")
    group, = general_section_groups(original, [member])
    changed = apply_general_section(original, group["spans"], {
        "section.pipe_count": 3, "section.pipe_spacing": [0., .2]})
    group, = general_section_groups(changed, [member])
    pipes = pipe_specs(group["asset"]["section"])
    assert [p["outer_diameter"] for p in pipes] == [.7, .9, .9]
    assert [b["offset"] - a["offset"] for a, b in zip(pipes, pipes[1:])] == pytest.approx([.8, 1.1])
    assert validate_section_scheme_bindings(changed)["valid"]

    path = "section.pipes[2].outer_diameter"
    # Give unequal pipes enough clear space to change one diameter.
    changed = apply_general_section(changed, group["spans"], {
        path: .96, "section.pipe_spacing": [.1, .2]})
    assert validate_section_scheme_bindings(changed)["valid"]
    refreshed = deepcopy(original)
    refreshed["networks"][0]["assets"][0]["section"]["pipes"][0].update(
        inner_diameter=.75, nominal_diameter_m=.75, outer_diameter=.75)
    replayed = replay_section_schemes(refreshed, changed)
    assert validate_section_scheme_bindings(replayed)["valid"]
    refreshed_rows = replayed["networks"][0]["assets"][0]["section"]["pipes"]
    assert refreshed_rows[0]["hydraulic_inner_diameter_m"] == .75
    assert [row["outer_diameter"] for row in refreshed_rows] == [.75, .96, .9]
    assert refreshed_rows[1]["offset"] - refreshed_rows[0]["offset"] == pytest.approx(.955)
    group, = general_section_groups(changed, [member])
    assert group["asset"]["section"]["pipes"][1]["outer_diameter"] == pytest.approx(.96)
    changed = apply_general_section(changed, group["spans"], {path: None, "section.pipe_count": 1})
    replayed = replay_section_schemes(original, changed)
    assert validate_section_scheme_bindings(replayed)["valid"]
    assert len(pipe_specs(replayed["networks"][0]["assets"][0]["section"])) == 1
    assert len(original["networks"][0]["assets"][0]["section"]["pipes"]) == 2


def test_clearing_the_actual_diameter_restores_nominal_construction_occupancy():
    from test_section_workbench_trenchless_scope import network

    value = asset(diameter=.7)
    inputs = {"networks": [network([value], length=10.)]}
    member = ("route", "P")
    group, = general_section_groups(inputs, [member])
    actual = apply_general_section(inputs, group["spans"], {"section.outer_diameter": .83})
    group, = general_section_groups(actual, [member])
    assert group["asset"]["section"]["outer_diameter"] == .83
    automatic = apply_general_section(actual, group["spans"], {"section.outer_diameter": None})
    adopted = automatic["networks"][0]["assets"][0]
    assert adopted["section"]["outer_diameter"] == adopted["section"]["hydraulic_inner_diameter_m"] == .7
    assert "section.outer_diameter" not in adopted["drawing_user_overrides"]
    assert validate_section_scheme_bindings(automatic)["valid"]


def test_inline_general_finished_ground_changes_only_the_selected_ordinary_range():
    from test_section_workbench_trenchless_scope import network

    before, after = asset(), asset()
    before.update(asset_id="P1", parent_asset_id="P", station_end=5.)
    after.update(asset_id="P2", parent_asset_id="P", station_start=5.)
    after["construction"].update(target_mode="finished_profile", target_profile=[[-3., 5.], [3., 5.]])
    inputs = {"networks": [network([before, after], length=10.)]}
    group, historic = general_section_groups(inputs, [("route", "P")])
    with pytest.raises(ConstructionInputError, match="回填完成面高度"):
        apply_general_section(inputs, group["spans"], {"construction.target_mode": "cover_depth"})
    fields = {"construction.target_mode": "cover_depth", "construction.final_cover_depth": 0.,
              "construction.bank_top_width_left": 0., "construction.bank_top_width_right": .6,
              "construction.bank_slope_left": 0., "construction.bank_slope_right": 1.5}
    changed = apply_general_section(inputs, group["spans"], fields)
    measured, legacy = changed["networks"][0]["assets"]
    assert all(measured["construction"][path.removeprefix("construction.")] == value
               for path, value in fields.items())
    assert historic["asset"]["construction"]["target_mode"] == "finished_profile"
    assert legacy["construction"] == after["construction"]
    assert validate_section_scheme_bindings(changed)["valid"]


def test_edited_construction_occupation_preserves_the_physical_pipe_wall_area():
    value = asset(diameter=.7, outer=.8)
    value["section"].update(wall_thickness=.05, material="steel")
    normalize_pipe_dimensions(value)
    changed = edited_general_section(value, {"section.construction_wall_thickness_m": .075})
    before = section_structure(value, elevation=8.)
    after = section_structure(changed, elevation=8.)
    assert after["outer"].bounds == pytest.approx((-.425, 7.575, .425, 8.425))
    assert after["materials"]["pipe_wall"].equals(before["materials"]["pipe_wall"])
    assert after["net_void"].equals(before["net_void"])
    assert changed["section"]["wall_thickness"] == .05
    assert changed["section"]["hydraulic_inner_diameter_m"] == .7
    with pytest.raises(ConstructionInputError, match="不能小于实际管外径"):
        pipe_specs(edited_general_section(value, {"section.construction_wall_thickness_m": .01})["section"])


def test_existing_inputs_can_opt_into_dn_removing_only_declared_assumptions():
    value = {"asset_id": "old", "kind": "pipe", "section_type": "circular_culvert",
        "section": {"inner_diameter": 1., "outer_diameter": 1.24, "wall_thickness": .12,
                    "material": "concrete", "lining_thickness": 0.},
        "parameter_sources": {"section.wall_thickness": "施工参数假定：有压管壁0.12m",
            "section.material": "施工参数假定：混凝土", "section.lining_thickness": "施工参数假定：无另设内衬",
            "section.outer_diameter": "水力内径＋管壁及内衬厚度"},
        "original_fields": {"section": {"inner_diameter": 1.}},
        "saved_result": {"concrete_volume": 999.}}
    original = deepcopy(value["original_fields"])
    assert use_nominal_pipe_envelope(value) is value
    assert value["section"]["outer_diameter"] == 1.
    assert value["section"]["earthwork_envelope_only"] is True
    assert not {"wall_thickness", "material", "lining_thickness"}.intersection(value["section"])
    assert value["original_fields"] == original
    assert value["saved_result"] == {"concrete_volume": 999.}
    assert {r["field"] for r in value["pipe_dn_replaced_assumptions"]} == {
        "section.wall_thickness", "section.material", "section.lining_thickness", "section.outer_diameter"}


def test_opt_in_keeps_actual_outside_and_explicit_user_overrides():
    value = {"kind": "pipe", "section_type": "circular_culvert", "section": {
        "inner_diameter": 1., "outer_diameter": 1.5, "wall_thickness": .12, "material": "steel"},
        "parameter_sources": {"section.wall_thickness": "施工参数假定：0.12m",
            "section.outer_diameter": "用户输入实际外径"}}
    use_nominal_pipe_envelope(value)
    assert value["section"]["outer_diameter"] == 1.5
    assert value["section"]["material"] == "steel"
    real = {"kind": "pipe", "section_type": "circular_culvert", "section": {
        "inner_diameter": 1., "outer_diameter": 1.24, "wall_thickness": .12, "material": "steel"},
        "parameter_sources": {"section.wall_thickness": "施工参数假定：0.12m"},
        "drawing_user_overrides": {"section.wall_thickness": .12}}
    use_nominal_pipe_envelope(real)
    assert real["section"]["wall_thickness"] == .12
    assert real["drawing_user_overrides"] == {"section.wall_thickness": .12}
    assert not real["section"].get("earthwork_envelope_only")


def test_real_wall_exits_dn_envelope_without_overwriting_hydraulic_input():
    value = asset()
    value["section"].update(wall_thickness=.05, material="steel")
    normalize_pipe_dimensions(value)
    assert not value["section"].get("earthwork_envelope_only")
    assert value["section"]["inner_diameter"] == value["section"]["hydraulic_inner_diameter_m"] == 1.
    spec = pipe_specs(value["section"], require_material=True)[0]
    assert spec["outer_diameter"] == 1.
    assert spec["inner_diameter"] == pytest.approx(.9)
    structure = section_structure(value, elevation=8.)
    assert structure["materials"]["pipe_wall"].area > 0
    assert not any("未计" in note for note in value["quantity_scope_notes"])
    value["section"].pop("wall_thickness")
    normalize_pipe_dimensions(value)
    assert value["section"]["earthwork_envelope_only"] is True


def test_unknown_material_is_still_required_after_real_wall_is_supplied():
    value = asset()
    value["section"]["wall_thickness"] = .05
    apply_assumed_construction({"networks": [{"assets": [value]}]})
    assert "material" not in value["section"]
    with pytest.raises(ConstructionInputError, match="管材"):
        section_structure(value, elevation=8.)


@pytest.mark.parametrize("kind", ["culvert", "pipe", "siphon"])
@pytest.mark.parametrize("reference", ["pipe_axis", "common_outer_bottom", "inner_invert"])
def test_dn_occupations_follow_declared_height_reference(kind, reference):
    value = asset(kind=kind, diameter=1., outer=1.2, reference=reference)
    structure = section_structure(value, elevation=8.)
    expected_center = {"pipe_axis": 8., "common_outer_bottom": 8.6, "inner_invert": 8.5}[reference]
    assert structure["pipe_centers"][0][1] == pytest.approx(expected_center)
    assert structure["outer"].bounds[1] == pytest.approx(expected_center-.6)


def test_real_sloped_inner_invert_profile_keeps_source_waterline_bottom():
    value = asset(kind="culvert", diameter=1., outer=1.2, reference="inner_invert")
    value["design_profile"] = normalize_design_profile({"reference": "inner_invert", "elements": [
        {"kind": "line", "station_start": 0., "station_end": 10., "z_start": 8., "slope": .2}]})
    value["alignment"]["elevation_reference"] = "inner_invert"
    center, grade = evaluate_pipe_axis(value, .6, .6, 5.)
    assert center == pytest.approx(9.+.5*math.hypot(1., .2))
    structure = section_structure(value, elevation=9., slope=.2, station=5.)
    assert structure["pipe_centers"][0][1] == pytest.approx(center)
    assert grade == .2


def test_multiple_different_dn_pipes_keep_spacing_and_common_support_without_walls():
    value = asset(count=2)
    value["section"]["pipes"] = [{"inner_diameter": 1., "nominal_diameter_m": 1.},
                                 {"inner_diameter": 1.4, "nominal_diameter_m": 1.4}]
    normalize_pipe_dimensions(value)
    structure = section_structure(value, elevation=8.)
    specs = structure["pipes"]
    assert [p["outer_diameter"] for p in specs] == [1., 1.4]
    assert specs[1]["offset"]-specs[0]["offset"] == pytest.approx(1.7)
    assert [p["outer_bottom"] for p in specs] == pytest.approx([7.5, 7.5])
    assert all(p["concrete_normal_area"] == 0 for p in specs)


def test_pipe_schedule_uses_nominal_dn_without_reinterpreting_tunnel_diameter():
    scheme = {"dimension_schedules": [{"match_field": "section.inner_diameter", "rows": [
        {"match_value": 1., "fields": {"construction.bedding_thickness": .2}},
        {"match_value": 1.2, "fields": {"construction.bedding_thickness": .3}}]}]}
    fields = {"asset_kind": "pipe", "section.inner_diameter": 1., "section.nominal_diameter_m": 1.2}
    assert resolve_section_scheme_fields(scheme, hydraulic_dimensions=fields)["construction.bedding_thickness"] == .3
    fields["asset_kind"] = "tunnel"
    assert resolve_section_scheme_fields(scheme, hydraulic_dimensions=fields)["construction.bedding_thickness"] == .2
    value = {"kind": "tunnel", "section_type": "circular_tunnel", "section": {"inner_diameter": 1.2}}
    before = deepcopy(value)
    mark_imported_pipe_diameter(value)
    assert value == before


def test_waterline_import_marks_only_pipes_and_does_not_require_culvert_roof_walls():
    nodes = [{"structure_type": "明渠-圆形", "name": "C", "x": s, "y": 0., "station_MC": s,
        "bottom_elevation": 8., "water_depth": .5, "structure_height": 1., "section_params": {"D": 1.}}
        for s in (0., 10.)]
    before = deepcopy(nodes)
    direct = adapt_profile_nodes(nodes)["assets"][0]
    imported = import_workbench_project({"water_profile_panel": {"calculated_nodes": nodes}})["networks"][0]["assets"][0]
    assert nodes == before
    for value in (direct, imported):
        assert value["section"]["nominal_diameter_m"] == value["section"]["outer_diameter"] == 1.
    assert not {"section.roof_thickness", "section.wall_thickness_left", "section.base_thickness"}.intersection(imported["missing_fields"])


def test_excel_pipeline_d_column_is_nominal_metres_and_source_is_unchanged(tmp_path):
    from openpyxl import Workbook
    path = tmp_path / "source.xlsx"
    book = Workbook()
    sheet = book.active
    sheet.append(["项目"])
    sheet.append(["结构形式", "建筑物名称", "X", "Y", "直径D(m)"])
    for x in (0., 10.):
        sheet.append(["明渠-圆形", "C", x, 0., 1.4])
    book.save(path)
    payload = path.read_bytes()
    value = load_batch_sample(path)["assets"][0]
    assert path.read_bytes() == payload
    assert value["section"]["nominal_diameter_m"] == value["section"]["outer_diameter"] == 1.4


def test_dn_and_explicit_same_outside_envelope_have_equal_saved_earthwork():
    value = asset()
    apply_assumed_construction({"networks": [{"assets": [value]}]})
    value["profile_points"] = [{"station": 0., "elevation": 8.}, {"station": 10., "elevation": 8.}]
    value["construction"]["burial_mode"] = "actual_axis"
    actual = deepcopy(value)
    actual["section"] = {"inner_diameter": .9, "outer_diameter": 1., "wall_thickness": .05, "material": "steel"}
    terrain = TINModel(np.array([[-100., -100., 10.], [100., -100., 10.], [100., 100., 10.], [-100., 100., 10.]]),
        np.array([[0, 1, 2], [0, 2, 3]]))
    alignment = build_ip_alignment([{"x": 0., "y": 0.}, {"x": 10., "y": 0.}])
    results = [calculate_network_sections(terrain, {"alignment": alignment, "assets": [v]}, profile_step=10.,
        sampling_mode="fixed", max_refinements=0, terrain_event_policy="regular", material_joint_policy="section_union",
        overlap_policy="independent_sections") for v in (value, actual)]
    for key in ("excavation_volume", "backfill_volume", "total_fill_volume"):
        assert results[0].quantities[key] == pytest.approx(results[1].quantities[key])
    assert results[0].quantities["concrete_volume"] == 0.
