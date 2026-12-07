"""Saved scheme choices drive actual calculation ranges without touching sources."""
from copy import deepcopy
import json

import pytest

from 土石方计算.services.section_scheme_bindings import (
    apply_section_scheme, edit_current_section_parameters, preview_scheme_application, replay_section_schemes,
    validate_section_scheme_bindings, list_asset_groups, parse_station, format_station,
)
from 土石方计算.services.design_profiles import normalize_design_profile, evaluate_profile


def inputs(height=1.5):
    return {"networks": [{"network_id": "route", "name": "当前工程",
        "assets": [{"asset_id": "pipe", "source_identity": "water:pipe", "name": "有压管道",
            "kind": "pipe", "section_type": "circular_culvert", "station_start": 0., "station_end": 300.,
            "section": {"inner_diameter": height, "wall_thickness": .1},
            "construction": {"bedding_thickness": .1, "installation_mode": "buried"},
            "design_profile": normalize_design_profile([
                {"station": 0., "elevation": 10.}, {"station": 300., "elevation": 13.}])}]}]}


def scheme(name="road", **updates):
    value = {"scheme_id": name, "title": name, "section_types": ["circular_culvert"],
        "structure_group": "有压管道", "condition": name, "description": "独立工况",
        "drawing_id": "source-pipe", "source_sha256": "a" * 64,
        "source_preview": "previews/source.svg", "source_layout": "Model",
        "source_bounds": [0, 0, 100, 100], "source_handles": ["ABC"],
        "fields": {"construction.bedding_thickness": .3}, "constraints": {}}
    value.update(updates)
    return value


def apply(value, start, end, chosen=None, overrides=None):
    return apply_section_scheme(value, route_id="route", asset_id="pipe", scheme=chosen or scheme(),
                                station_start=start, station_end=end, overrides=overrides)


def parts(value):
    return value["networks"][0]["assets"]


def test_retired_siphon_snapshot_can_replay_only_its_existing_binding(monkeypatch):
    from 土石方计算.services import section_scheme_bindings as bindings
    from 土石方计算.services.default_section_schemes import default_section_scheme

    source = inputs()
    parts(source)[0].update(section_type="circular_siphon", kind="siphon")
    past = scheme("tangniwan_3", section_types=["circular_siphon"], fields={"construction.bedding_thickness": .2})
    # Capture the format written by versions that offered this drawing.
    with monkeypatch.context() as old_version:
        old_version.setattr(bindings, "is_selectable_section_scheme", lambda *_: True)
        saved = apply(source, 0., 100., past)
    restored = replay_section_schemes(deepcopy(source), saved)
    assert validate_section_scheme_bindings(restored)["valid"]
    assert parts(restored)[0]["section_scheme_id"] == "tangniwan_3"
    assert parts(restored)[0]["construction"]["bedding_thickness"] == .2
    assert "section_scheme_id" not in parts(restored)[1]

    bridge = scheme("tzk_bridge_a", section_types=["circular_siphon", "circular_culvert"])
    allowed = default_section_scheme(parts(source)[0])
    assert [item["scheme_id"] for item in bindings.scheme_candidates(parts(restored)[0], [past, bridge, allowed])] == ["tzk_siphon_a"]
    for unavailable in (past, bridge):
        options = dict(route_id="route", asset_id="pipe", station_start=100., station_end=200., scheme=unavailable)
        assert not preview_scheme_application(restored, **options)["valid"]
        with pytest.raises(ValueError, match="撤下|A～E 型标准断面"):
            apply_section_scheme(restored, **options)


def test_parameter_dialog_material_parent_override_matches_nested_scheme_field():
    chosen=scheme(fields={"section.material_specs.bedding":{
        "name":"砂垫层","material":"sand","grade":"原图参考"}})
    value=apply(inputs(),0,300,chosen)
    asset=parts(value)[0]
    asset["section"]["material_specs"]={"bedding":{"name":"砂垫层","material":"sand"}}
    asset["drawing_user_overrides"]={"section.material_specs":deepcopy(asset["section"]["material_specs"])}
    asset.setdefault("parameter_sources",{})["section.material_specs"]="用户覆盖：批量施工参数设置"
    assert validate_section_scheme_bindings(value)["valid"]
    asset["section"]["material_specs"]["bedding"]["material"]="unrecorded_change"
    assert not validate_section_scheme_bindings(value)["valid"]


def test_material_parent_override_requires_an_explicit_matching_user_edit():
    chosen=scheme(fields={"section.material_specs.bedding":{"material":"sand","grade":"G"}})
    value=apply(inputs(),0,300,chosen)
    asset=parts(value)[0]
    asset["section"]["material_specs"]={"bedding":{"material":"sand"}}
    asset["drawing_user_overrides"]={"section.material_specs":deepcopy(asset["section"]["material_specs"])}
    asset.setdefault("parameter_sources",{})["section.material_specs"]="程序默认"
    assert not validate_section_scheme_bindings(value)["valid"]


def test_source_review_requires_explicit_true_and_survives_replay():
    chosen = scheme(source_review_required="来源图尺寸冲突须核定")
    for overrides in (None, {"section.source_review_confirmed": False}):
        with pytest.raises(ValueError, match="须先核定"):
            apply(inputs(), 0, 100, chosen, overrides)
    value = apply(inputs(), 0, 100, chosen, {"section.source_review_confirmed": True})
    assert validate_section_scheme_bindings(value)["valid"]
    refreshed = replay_section_schemes(inputs(2.), value)
    assert parts(refreshed)[0]["section"]["source_review_confirmed"] is True
    with pytest.raises(ValueError,match="须先核定"):
        apply(value,0,100,scheme("different_source",source_review_required="另一原图疑点"))


def test_preview_resources_are_hashed_portable_and_replayed(tmp_path,monkeypatch):
    from 土石方计算.services import section_scheme_catalog
    catalog = tmp_path / "catalog.json"
    monkeypatch.setattr(section_scheme_catalog, "section_scheme_catalog_path", lambda: catalog)
    (tmp_path / "previews").mkdir()
    for name in ("source", "fill", "selector"):
        (tmp_path / f"previews/{name}.svg").write_text(f"<svg>{name}</svg>",encoding="utf8")
    chosen = scheme(terrain_variants={"fill": {"fields": {}, "source_preview": "previews/fill.svg",
        "selectors": [{"metric": "cover_depth_m", "source_preview": "previews/selector.svg", "fields": {}}]}})
    value = apply(inputs(),0,100,chosen)
    assert len(value["input_files"]) == 3
    assert all(row["portable"] and row["role"] == "section_scheme_preview" for row in value["input_files"])
    assert value["section_scheme_bindings"][0]["scheme_snapshot"]["source_preview"] == "previews/source.svg"
    assert replay_section_schemes(inputs(2.),value)["input_files"] == value["input_files"]
    (tmp_path / "previews/fill.svg").write_text("changed",encoding="utf8")
    assert not validate_section_scheme_bindings(value)["valid"]


@pytest.mark.parametrize("text", [180, "180", "180m", "180米", "0+180", "K0+180", "Ｋ０＋１８０", " K 0 + 180.0 m "])
def test_station_inputs_share_metres(text):
    assert parse_station(text) == 180.


@pytest.mark.parametrize("text", ["", "K0+1000", "nan", "inf", "10foo", True, float("inf"), "0+12+34"])
def test_invalid_station_gives_actionable_error(text):
    with pytest.raises(ValueError):
        parse_station(text)


def test_prefix_and_negative_chainage_and_rounding():
    assert parse_station("左干1+020.125", "左干") == 1020.125
    assert parse_station("K-0+050") == -50.
    assert parse_station("支1K0+105.125", "支1K") == 105.125
    assert parse_station("支1K0+105.125") == 105.125
    assert parse_station("支10-0+005", "支10") == -5.
    with pytest.raises(ValueError, match="前缀"):
        parse_station("支2K0+100", "支1K")
    assert format_station(999.9999) == "K1+000"
    assert format_station(-50.25) == "K-0+050.25"
    with pytest.raises(ValueError, match="前缀"):
        parse_station("右干0+100", "左干")


def test_real_slices_preserve_ends_source_geometry_and_original_input():
    original = inputs()
    before = deepcopy(original)
    preview = preview_scheme_application(original, route_id="route", asset_id="pipe", scheme=scheme(),
                                          station_start="0+120", station_end="180米")
    assert preview["valid"] and preview["length"] == 60
    value = apply(original, 120, 180)
    assert original == before
    assert [(p["station_start"], p["station_end"]) for p in parts(value)] == [(0,120),(120,180),(180,300)]
    assert [p["construction"]["bedding_thickness"] for p in parts(value)] == [.1,.3,.1]
    assert all(p["section"]["inner_diameter"] == 1.5 for p in parts(value))
    assert evaluate_profile(parts(value)[1]["design_profile"], 150)[0] == pytest.approx(11.5)
    assert list_asset_groups(value)[0]["asset_id"] == "pipe"
    assert len(list_asset_groups(value)[0]["parts"]) == 3
    assert validate_section_scheme_bindings(value)["valid"]


def test_contiguous_special_environments_and_subrange_replacement_keep_global_records_disjoint():
    value = apply(inputs(), 0, 300, scheme("general"))
    value = apply(value, 120, 180, scheme("paddy", fields={"construction.bedding_thickness": .2}))
    value = apply(value, 180, 220, scheme("road"))
    value = apply(value, 150, 200, scheme("local", fields={"section.wall_thickness": .15}))
    assert [(r["station_start"], r["station_end"], r["scheme_id"]) for r in value["section_scheme_bindings"]] == [
        (0,120,"general"),(120,150,"paddy"),(150,180,"local"),(180,200,"local"),(200,220,"road"),(220,300,"general")]
    # A field unique to the old scheme must not leak into the replacement.
    changed = [p for p in parts(value) if p.get("section_scheme_id") == "local"]
    assert all(p["construction"]["bedding_thickness"] == .1 for p in changed)
    assert validate_section_scheme_bindings(value)["valid"]


def test_edit_current_section_parameters_keeps_adopted_scheme_and_unbound_parts():
    value = inputs()
    part = parts(value)[0]
    part.update(kind="culvert", section_type="rectangular_culvert",
                section={"inner_width": 2., "inner_height": 1.5})
    chosen = scheme("box", section_types=["rectangular_culvert"],
                    fields={"section.base_thickness": .3})
    current = apply(value, 0, 120, chosen)
    before = deepcopy(current)
    edited, report = edit_current_section_parameters(current, route_id="route", asset_id="pipe",
        station_start=60, station_end=300, overrides={"construction.bedding_thickness": .46})

    assert current == before and report["valid"]
    assert [(p["station_start"], p["station_end"], p.get("section_scheme_id")) for p in parts(edited)] == [
        (0, 60, "box"), (60, 120, "box"), (120, 300, None)]
    assert [p["construction"]["bedding_thickness"] for p in parts(edited)] == [.1, .46, .46]
    assert "base_thickness" not in parts(edited)[-1]["section"]
    assert evaluate_profile(parts(edited)[1]["design_profile"], 100)[0] == pytest.approx(11.)
    assert validate_section_scheme_bindings(edited)["valid"]


def test_user_overrides_replay_onto_new_waterline_and_can_restore_latest_source():
    chosen = scheme(fields={"construction.bedding_thickness": .3, "section.inner_diameter": 99.})
    value = apply(inputs(), 120, 180, chosen, {"section.inner_diameter": 2., "construction.bedding_thickness": .4})
    assert parts(value)[1]["section"]["inner_diameter"] == 2.
    refreshed = replay_section_schemes(inputs(height=1.8), value)
    assert [p["section"]["inner_diameter"] for p in parts(refreshed)] == [1.8, 2., 1.8]
    assert parts(refreshed)[1]["construction"]["bedding_thickness"] == .4
    restored = apply(refreshed, 120, 180, chosen, {"section.inner_diameter": None})
    assert parts(restored)[1]["section"]["inner_diameter"] == 1.8
    assert "section.inner_diameter" not in restored["section_scheme_bindings"][0]["overrides"]
    assert validate_section_scheme_bindings(restored)["valid"]


def test_later_existing_parameter_editor_changes_survive_replay():
    value = apply(inputs(), 120, 180)
    part = parts(value)[1]
    part["construction"]["bedding_thickness"] = .45
    part["parameter_sources"]["construction.bedding_thickness"] = "用户编辑"
    part["drawing_user_overrides"]["construction.bedding_thickness"] = .45
    refreshed = replay_section_schemes(inputs(height=1.8), value)
    assert parts(refreshed)[1]["construction"]["bedding_thickness"] == .45
    assert parts(refreshed)[1]["section"]["inner_diameter"] == 1.8


def test_terrain_variants_preserved_without_choosing_fill_cut_by_user():
    chosen = scheme(terrain_variants={key: {"fields": {"construction.bedding_thickness": thickness},
        "source_handles": [key]} for key, thickness in (("cut", .1), ("mixed", .2), ("fill", .3))},
        constraints={"terrain_mode": "automatic"})
    value = apply(inputs(), 0, 300, chosen, {"construction.bedding_thickness": .4})
    assert set(parts(value)[0]["section_scheme_terrain_variants"]) == {"cut", "mixed", "fill"}
    assert parts(value)[0]["section_scheme_user_overrides"]["construction.bedding_thickness"] == .4
    assert parts(value)[0]["drawing_binding"]["source_sha256"] == "a" * 64
    assert not value.get("drawing_bindings")


@pytest.mark.parametrize("start,end", [(-1,50),(0,301),(50,50),(80,40)])
def test_range_errors_are_atomic(start,end):
    value = inputs()
    before = deepcopy(value)
    report = preview_scheme_application(value, route_id="route", asset_id="pipe", scheme=scheme(),
                                          station_start=start, station_end=end)
    assert not report["valid"] and report["errors"]
    with pytest.raises(ValueError):
        apply(value, start, end)
    assert value == before


def test_gap_and_trenchless_ranges_cannot_be_bridged():
    value = inputs()
    left = parts(value)[0]
    right = deepcopy(left)
    left["station_end"] = 100.
    right.update(asset_id="pipe-right", parent_asset_id="pipe", station_start=120.)
    parts(value).append(right)
    with pytest.raises(ValueError, match="不连续"):
        apply(value, 80, 180)
    right["station_start"] = 100.
    right["original_fields"] = {"施工方式": "顶管"}
    with pytest.raises(ValueError, match="非开挖"):
        apply(value, 80, 180)


@pytest.mark.parametrize("split", [False, True])
def test_new_pipe_scheme_respects_archived_trenchless_ranges(split):
    from 土石方计算.services.earthwork_scope import trenchless_exclusion

    value = inputs()
    left = parts(value)[0]
    archived = {**left, "asset_id": "jack", "station_start": 100., "station_end": 120., "source_type": "顶管"}
    other_route = {**archived, "station_start": 80., "station_end": 95.}
    value["excluded"] = [trenchless_exclusion(archived, route_id="route"),
                         trenchless_exclusion(other_route, route_id="other")]
    if split:
        right = {**deepcopy(left), "asset_id": "pipe-right", "parent_asset_id": "pipe", "station_start": 120.}
        left["station_end"] = 100.
        parts(value).append(right)

    before = deepcopy(value)
    message = "非开挖区段 K0+100 ～ K0+120"
    report = preview_scheme_application(value, route_id="route", asset_id="pipe", scheme=scheme(),
                                        station_start=80., station_end=180.)
    assert not report["valid"] and message in report["errors"][0]
    with pytest.raises(ValueError, match=r"非开挖区段 K0\+100 ～ K0\+120"):
        apply(value, 80., 180.)
    assert value == before
    for start, end in [(80., 100.), (120., 180.)]:
        updated = apply(value, start, end)
        record, = updated["section_scheme_bindings"]
        assert (record["station_start"], record["station_end"]) == (start, end)

    if not split:
        ordinary = apply(value, 80., 180., scheme("general"))
        assert validate_section_scheme_bindings(ordinary)["valid"]


def test_required_parameters_can_be_supplied_explicitly_and_source_project_is_not_gate():
    chosen = scheme(project_name="其他工程", constraints={"required_fields": ["construction.cover_depth"]})
    with pytest.raises(ValueError, match="补齐参数"):
        apply(inputs(), 0, 100, chosen)
    value = apply(inputs(), 0, 100, chosen, {"construction.cover_depth": 2.})
    assert validate_section_scheme_bindings(value)["valid"]


def test_json_roundtrip_keeps_snapshots_and_tampering_blocks_replay():
    value = apply(inputs(), 120, 180)
    saved = json.loads(json.dumps(value, ensure_ascii=False))
    assert validate_section_scheme_bindings(saved)["valid"]
    saved["section_scheme_bindings"][0]["scheme_snapshot"]["fields"]["construction.bedding_thickness"] = 8.
    assert not validate_section_scheme_bindings(saved)["valid"]
    refreshed = replay_section_schemes(inputs(), saved)
    assert refreshed["section_scheme_binding_issues"]
    assert len(parts(refreshed)) == 1


def test_replay_outside_shortened_new_line_records_failure_without_losing_source():
    value = apply(inputs(), 200, 280)
    current = inputs()
    parts(current)[0]["station_end"] = 250
    refreshed = replay_section_schemes(current, value)
    assert refreshed["section_scheme_binding_issues"]
    assert parts(refreshed) == parts(current)


def test_submillimetre_slices_have_unique_stable_asset_ids():
    value = apply(inputs(), .0001, .0002)
    assert len({part["asset_id"] for part in parts(value)}) == 3
    assert validate_section_scheme_bindings(value)["valid"]


def test_actual_parameter_or_terrain_snapshot_tampering_is_not_accepted():
    value = apply(inputs(), 120, 180)
    parts(value)[1]["construction"]["bedding_thickness"] = 9.
    assert not validate_section_scheme_bindings(value)["valid"]
    value = apply(inputs(), 120, 180)
    parts(value)[1]["section_scheme_binding"]["scheme_snapshot"]["title"] = "改坏的快照"
    assert not validate_section_scheme_bindings(value)["valid"]
    value = apply(inputs(), 120, 180)
    value["section_scheme_binding_issues"] = [{"reason": "已保存的未解决范围"}]
    with pytest.raises(ValueError, match="未解决范围"):
        validate_section_scheme_bindings(value, raise_on_error=True)


def test_real_calculator_consumes_split_materials_and_sources():
    from test_section_workbench_trenchless_scope import pipe, network, terrain, FIXED
    from 土石方计算.services.workbench_calculator import calculate_workbench
    source = {"networks": [network([pipe("pipe", 0., 50.)])]}
    # Compare two explicit rectangular-bed choices. Unassigned pipes now use
    # the full 120-degree general sand bed, which has a different section shape.
    source = apply(source, 0, 50, scheme("base", fields={"construction.bedding_thickness": .1}))
    baseline = calculate_workbench(terrain(), source, accuracy=FIXED)[1]
    value = apply(source, 20, 30, scheme(fields={"construction.bedding_thickness": .3}))
    calculated = calculate_workbench(terrain(), value, accuracy=FIXED)[1]
    assert calculated["bedding_volume"] > baseline["bedding_volume"]
    items = [row for row in calculated["quantity_items"] if row.get("template_id") == "road"]
    assert items and all(row["source_sha256"] == "a" * 64 for row in items)
    assert calculated["inputs"]["workbench"]["section_scheme_bindings"]


def test_new_scheme_trims_old_global_binding_and_reverts_old_only_components():
    value = inputs()
    old = {"template_id": "old", "network_id": "route", "asset_id": "pipe",
           "station_start": 0., "station_end": 300.}
    value["drawing_bindings"] = [deepcopy(old)]
    part = parts(value)[0]
    part["drawing_bindings"] = [deepcopy(old)]
    part["section"]["component_specs"] = [{"component_id": "old_mortar"}]
    part["drawing_parameter_sources"] = {"section.component_specs": {
        "original_value": [], "adopted_value": deepcopy(part["section"]["component_specs"])}}
    part["parameter_sources"] = {"section.component_specs": "图纸依据：旧模板"}
    actual = apply(value, 120, 180)
    assert [(row["station_start"],row["station_end"]) for row in actual["drawing_bindings"]] == [(0,120),(180,300)]
    assert parts(actual)[1]["section"]["component_specs"] == []
    assert len(parts(actual)[1]["drawing_bindings"]) == 1
    assert parts(actual)[1]["drawing_bindings"][0]["template_id"] == "road"
    assert parts(actual)[0]["section"]["component_specs"] == [{"component_id": "old_mortar"}]


def test_dimension_schedule_uses_actual_or_explicit_diameter_and_replays_new_size():
    chosen=scheme(dimension_schedules=[{"match_field":"section.inner_diameter","selection":"exact",
        "rows":[{"match_value":1.5,"fields":{"construction.working_space_left":.5}},
                {"match_value":1.8,"fields":{"construction.working_space_left":.8}}]}],
        required_fields=["construction.working_space_left"])
    first=apply(inputs(),0,100,chosen)
    assert parts(first)[0]["construction"]["working_space_left"]==.5
    replayed=replay_section_schemes(inputs(height=1.8),first)
    assert parts(replayed)[0]["construction"]["working_space_left"]==.8
    assert replayed["section_scheme_bindings"][0]["resolved_fields"]["construction.working_space_left"]==.8
    assert validate_section_scheme_bindings(replayed)["valid"]
    with pytest.raises(ValueError,match="补齐参数"):
        apply(inputs(height=1.65),0,100,chosen)


def test_variant_missing_confirmation_is_visible_before_calculation():
    chosen=scheme(terrain_variants={"fill":{"fields":{},"required_fields":["section.fill_membrane_confirmed"]}})
    report=preview_scheme_application(inputs(),route_id="route",asset_id="pipe",scheme=chosen,
        station_start=0,station_end=100)
    assert report["valid"]
    assert report["pending_terrain_requirements"][0]["fields"]==["section.fill_membrane_confirmed"]
    assert any("全填" in message for message in report["warnings"])
