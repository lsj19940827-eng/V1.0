"""Real drawing facts enter quantities only through exact project-scoped binding."""
from copy import deepcopy
import json

import pytest

from 土石方计算.services import drawing_bindings as drawing
from 土石方计算.services.construction_defaults import apply_assumed_construction
from 土石方计算.services.design_profiles import normalize_design_profile, evaluate_profile
from 土石方计算.services.network_alignment import NetworkAlignment
from 土石方计算.services.section_geometry import add_foundation_materials, section_structure


def inputs(*, name="马鹏支渠", start=3170., end=3200.):
    profile = normalize_design_profile([{"station": start, "elevation": 100.},
                                        {"station": end, "elevation": 100.3}])
    result = {"networks": [{"network_id": "network-source", "name": name, "source_identity": "water_profile",
        "alignment": NetworkAlignment([{"kind": "line", "station_start": start, "station_end": end,
            "length": end-start, "start_xy": [0., 0.], "end_xy": [end-start, 0.]}], [], start_station=start),
        "assets": [{"asset_id": "design-A", "source_identity": "water_profile:source-row", "name": "明渠A",
            "kind": "open_channel", "section_type": "u_channel", "station_start": start, "station_end": end,
            "section": {"inner_radius": .5, "inner_height": 1.151, "u_arc_angle_degrees": 152.,
                "u_side_angle_degrees": 13.9999998466}, "construction": {}, "original_fields": {"actual": "source"},
            "design_profile": profile, "source_top_elevations": [{"station": start, "elevation": 101.151}]}]}]}
    apply_assumed_construction(result)
    return result


def candidate(value, template="mp_u_lining"):
    return next(row for row in drawing.binding_candidates(value) if row["template_id"] == template)


def asset(value):
    return value["networks"][0]["assets"][0]


def test_real_mapeng_dimensions_keep_actual_height_and_grade_and_replace_only_assumptions():
    value = inputs()
    original = deepcopy(asset(value))
    proposal = candidate(value)
    assert proposal["status"] == "ready"
    report = drawing.apply_drawing_bindings(value, [proposal])
    assert report["applied_count"] == 1 and not report["rejected"]
    actual = asset(value)
    assert actual["section"]["base_thickness"] == .08
    assert actual["section"]["material_grade"] == "C25W6F100"
    assert actual["section"]["inner_height"] == original["section"]["inner_height"] == 1.151
    assert "structural_inner_height" not in actual["section"]
    assert actual["section"]["u_side_angle_degrees"] == original["section"]["u_side_angle_degrees"]
    assert actual["design_profile"] == original["design_profile"]
    assert actual["source_top_elevations"] == original["source_top_elevations"]
    assert actual["original_fields"] == original["original_fields"]
    assert actual["construction"]["working_space_left"] == .5
    assert actual["construction"]["bedding_thickness"] == 0.
    trace = actual["drawing_parameter_sources"]["section.base_thickness"]
    assert trace["original_value"] == .15 and trace["adopted_value"] == .08 and trace["source_handles"]
    assert value["drawing_bindings"][0]["template_snapshot"]["template_id"] == "mp_u_lining"
    assert all(len(row["sha256"]) == 64 for row in value["input_files"])
    assert len({row["sha256"] for row in value["input_files"]}) == len(value["input_files"])
    assert drawing.validate_active_bindings(value)["valid"]


def test_active_binding_mapping_is_reused_only_within_one_validation(monkeypatch):
    from 土石方计算.services import drawing_station_mapping as mapping
    value=inputs()
    assert drawing.apply_drawing_bindings(value,[candidate(value)])["applied_count"]==1
    value["drawing_bindings"].append(deepcopy(value["drawing_bindings"][0]))
    original=mapping.infer_drawing_station_mapping
    seen=[]
    def infer(current):
        seen.append(asset(current)["original_fields"]["actual"])
        return original(current)
    monkeypatch.setattr(mapping,"infer_drawing_station_mapping",infer)
    report=drawing.validate_active_bindings(value)
    assert report["valid"] and report["checked_count"]==2
    assert seen==["source"]
    asset(value)["original_fields"]["actual"]="changed source"
    report=drawing.validate_active_bindings(value)
    assert report["valid"] and report["checked_count"]==2
    assert seen==["source","changed source"]


@pytest.mark.parametrize("mutator", [
    lambda value: value["networks"][0].update(name="石河分干渠"),
    lambda value: asset(value).update(source_identity="water_profile:another-row"),
])
def test_cross_project_and_design_identity_changes_are_rejected_atomically(mutator):
    value = inputs()
    proposal = candidate(value)
    mutator(value)
    before = deepcopy(value)
    report = drawing.apply_drawing_bindings(value, [proposal])
    assert report["rejected_count"] == 1 and report["applied_count"] == 0
    # Alignment is a native object; compare every other live field plus points.
    assert value["networks"][0]["assets"] == before["networks"][0]["assets"]
    assert "drawing_bindings" not in value


@pytest.mark.parametrize("actual", [
    {"inner_radius": .8, "inner_height": 2.1, "u_arc_angle_degrees": 180., "u_side_angle_degrees": 0.},
    {"inner_radius": .3, "inner_height": .9, "u_arc_angle_degrees": 140., "u_side_angle_degrees": 20.},
])
def test_parameterized_construction_uses_live_water_profile_geometry_without_example_locks(actual):
    value = inputs()
    asset(value)["section"].update(actual)
    proposal = candidate(value)
    assert proposal["status"] == "ready"
    report = drawing.apply_drawing_bindings(value, [proposal])
    assert report["applied_count"] == 1
    assert {key: asset(value)["section"][key] for key in actual} == actual
    assert asset(value)["section"]["base_thickness"] == .08
    assert "structural_inner_height" not in asset(value)["section"]


def test_missing_live_angles_are_not_guessed_from_example_geometry():
    value = inputs()
    asset(value)["section"].pop("u_arc_angle_degrees")
    asset(value)["section"].pop("u_side_angle_degrees")
    report = drawing.apply_drawing_bindings(value, [candidate(value)])
    assert report["applied_count"] == 1
    assert "u_arc_angle_degrees" not in asset(value)["section"]
    assert "u_side_angle_degrees" not in asset(value)["section"]


@pytest.mark.parametrize("field",["section.inner_height","section.structural_inner_height",
                                  "section.u_arc_angle_degrees","section.pipes","section.pipes[1].inner_diameter"])
def test_template_cannot_promote_reference_dimensions_to_active_design(tmp_path,field):
    original=drawing.catalog_path().with_name("templates.json")
    data=json.loads(original.read_text(encoding="utf-8-sig"))
    data["templates"][0]["fields"][field]=1.4
    target=tmp_path/"templates.json"
    target.write_text(json.dumps(data,ensure_ascii=False),encoding="utf8")
    target.with_name("catalog.json").write_bytes(drawing.catalog_path().read_bytes())
    with pytest.raises(drawing.DrawingLibraryError,match="不得改写水力净尺寸"):
        drawing.list_templates(target)


def test_matching_numeric_stations_and_filename_do_not_establish_engineering_identity():
    value = inputs(name="当前渠道工程")
    value["input_files"] = [{"path": "马鹏支渠.dxf", "sha256": "a"*64}]
    rows = drawing.binding_candidates(value)
    assert rows and all(row["status"] == "needs_context" for row in rows)
    assert not any(row["auto_applicable"] for row in rows)
    value["design_source"] = {"water_profile_provenance": {"channel_name": "马鹏支渠"}}
    assert candidate(value)["status"] == "ready"


def test_drawing_station_scope_requires_mapping_then_splits_source_without_chords_or_overreach():
    value = inputs()
    assert candidate(value, "mp_u_half_fill")["status"] == "incompatible"
    value["drawing_project_context"] = {"project_key": "mapeng", "station_mapping_confirmed": True}
    proposal = candidate(value, "mp_u_half_fill")
    assert proposal["station_start"] == 3174.88 and proposal["station_end"] == 3197.38
    original_profile = deepcopy(asset(value)["design_profile"])
    bad = {**proposal, "station_end": 3199.}
    assert drawing.apply_drawing_bindings(value, [bad])["rejected_count"] == 1
    assert len(value["networks"][0]["assets"]) == 1
    report = drawing.apply_drawing_bindings(value, [proposal])
    assert report["applied_count"] == 1
    parts = value["networks"][0]["assets"]
    assert [(row["station_start"], row["station_end"]) for row in parts] == [(3170., 3174.88), (3174.88, 3197.38), (3197.38, 3200.)]
    assert parts[1]["parent_asset_id"] == "design-A"
    assert {row["component_id"] for row in parts[1]["section"]["component_specs"]} == {"mp_m10_leveling", "mp_composite_membrane"}
    assert "component_specs" not in parts[0]["section"] and "component_specs" not in parts[2]["section"]
    assert evaluate_profile(parts[1], 3180.) == evaluate_profile(original_profile, 3180.)
    assert value["networks"][0]["alignment"].start_station == 3170.
    assert value["networks"][0]["alignment"].end_station == 3200.
    assert drawing.validate_active_bindings(value)["valid"]


def test_user_changes_survive_reimport_and_clear_source_defaults():
    value = inputs()
    drawing.apply_drawing_bindings(value, [candidate(value)])
    asset(value)["section"]["base_thickness"] = .09
    asset(value)["parameter_sources"]["section.base_thickness"] = "用户覆盖：参数编辑"
    bindings = drawing.capture_drawing_overrides(value)
    assert any(row["field"] == "section.base_thickness" and row["value"] == .09 for row in bindings[0]["user_overrides"])
    fresh = inputs()
    report = drawing.apply_drawing_bindings(fresh, bindings)
    assert report["applied_count"] == 1 and not report["rejected"]
    assert asset(fresh)["section"]["base_thickness"] == .09
    assert asset(fresh)["section"]["wall_thickness_left"] == .08
    assert report["preserved_overrides"]


def test_split_user_construction_overrides_outside_template_survive_new_waterline():
    value=inputs()
    value["drawing_project_context"]={"project_key":"mapeng","station_mapping_confirmed":True}
    drawing.apply_drawing_bindings(value,[candidate(value),candidate(value,"mp_u_half_fill")])
    parts=value["networks"][0]["assets"]
    for part,space in zip(parts,(.61,.83,.72)):
        part["construction"]["working_space_left"]=space
        part.setdefault("drawing_user_overrides",{})["construction.working_space_left"]=space
        # A local old hydraulic-height edit must yield to the new waterline.
        part["section"]["inner_height"]=1.9
        part["drawing_user_overrides"]["section.inner_height"]=1.9
    saved=drawing.capture_drawing_overrides(value)
    fresh=inputs()
    fresh["drawing_project_context"]=deepcopy(value["drawing_project_context"])
    asset(fresh)["section"]["inner_height"]=1.67
    report=drawing.apply_drawing_bindings(fresh,saved)
    assert not report["rejected"]
    actual=fresh["networks"][0]["assets"]
    assert [(part["station_start"],part["station_end"]) for part in actual]==[(3170.,3174.88),(3174.88,3197.38),(3197.38,3200.)]
    assert [part["construction"]["working_space_left"] for part in actual]==[.61,.83,.72]
    assert all(part["section"]["inner_height"]==1.67 for part in actual)
    assert all(part["parameter_sources"]["construction.working_space_left"].startswith("用户") for part in actual)
    assert drawing.validate_active_bindings(fresh)["valid"]


def test_replayed_user_cover_is_rechecked_against_construction_scope_atomically():
    value=inputs(name="石河分干渠",start=13804.58,end=13899.56)
    item=asset(value)
    item.update(kind="culvert",section_type="rectangular_culvert")
    item["section"]={"inner_width":2.2,"inner_height":2.}
    item["construction"]={"cover_depth":2.}
    item["parameter_sources"]={}
    apply_assumed_construction(value)
    value["drawing_project_context"]={"project_key":"shihe","station_mapping_confirmed":True}
    chosen=candidate(value,"shihe_box")
    chosen["user_overrides"]=[{"field":"construction.cover_depth","value":5.1,"station_start":13804.58,"station_end":13899.56}]
    before=deepcopy(item)
    report=drawing.apply_drawing_bindings(value,[chosen])
    assert report["rejected_count"]==1 and report["applied_count"]==0
    assert "覆土" in report["rejected"][0]["reason"]
    assert asset(value)==before and not value.get("drawing_bindings")


def test_earlier_explicit_design_is_preserved_and_assumption_replacement_is_optional():
    value = inputs()
    asset(value)["section"]["base_thickness"] = .2
    asset(value)["parameter_sources"]["section.base_thickness"] = "原结构设计明确值"
    report = drawing.apply_drawing_bindings(value, [candidate(value)], replace_assumptions=False)
    assert report["applied_count"] == 1
    assert asset(value)["section"]["base_thickness"] == .2
    assert asset(value)["section"]["wall_thickness_left"] == .15
    assert asset(value)["section"]["material_grade"] == "C25W6F100"


def test_saved_binding_template_change_is_stale_and_not_automatically_upgraded(monkeypatch):
    value = inputs()
    drawing.apply_drawing_bindings(value, [candidate(value)])
    saved = deepcopy(value["drawing_bindings"])
    old = drawing.list_templates()
    changed = deepcopy(old)
    changed[0]["version"] = "future-version"
    changed[0]["template_sha256"] = "b"*64
    monkeypatch.setattr(drawing, "_read_templates", lambda path=None: deepcopy(changed))
    report = drawing.validate_active_bindings(value)
    assert not report["valid"] and any("版本" in message for message in report["errors"])
    fresh = inputs()
    assert drawing.apply_drawing_bindings(fresh, saved)["rejected_count"] == 1
    assert asset(fresh)["section"]["base_thickness"] == .15


def test_shihe_dimensions_cover_scope_and_c15_bedding_are_admitted_together():
    value = inputs(name="石河分干渠", start=13804.58, end=13899.56)
    item = asset(value)
    item.update(kind="culvert", section_type="rectangular_culvert")
    item["section"] = {"inner_width": 2.2, "inner_height": 2.}
    item["construction"] = {"cover_depth": 2.}
    item["parameter_sources"] = {}
    apply_assumed_construction(value)
    value["drawing_project_context"] = {"project_key": "shihe", "station_mapping_confirmed": True}
    proposal = candidate(value, "shihe_box")
    assert proposal["status"] == "ready"
    report = drawing.apply_drawing_bindings(value, [proposal])
    assert report["applied_count"] == 1
    item = asset(value)
    assert item["section"]["inner_chamfers"] == .3
    assert item["construction"]["bedding_thickness"] == .1
    assert item["construction"]["bedding_extension"] == .3
    assert item["section"]["material_specs"]["bedding"]["grade"] == "C15"
    item["construction"]["cover_depth"] = 5.1
    assert not drawing.validate_active_bindings(value)["valid"]


def test_conflicting_source_rows_remain_inactive():
    templates = drawing.list_templates()
    for template in templates:
        assert all(row["status"] == "verified_source" for row in template.get("station_ranges", []))
        assert template["source_handles"] and len(template["source_sha256"]) == 64
        assert not any(field.startswith(("design_profile", "alignment")) for field in template["fields"])


def tangniwan_pipe(construction=None):
    value = inputs(name="棉桠分干渠塘泥湾倒虹管", start=9000., end=9010.)
    item = asset(value)
    item.update(kind="siphon", section_type="circular_siphon")
    item["section"] = {"inner_diameter": 1.1, "material": "steel", "wall_thickness": .008,
                       "pipes": [{"inner_diameter": 1.1, "wall_thickness": .008, "material": "steel"}]}
    item["construction"] = dict(construction or {})
    item["parameter_sources"] = {}
    apply_assumed_construction(value)
    return value


@pytest.fixture
def legacy_template_menu(monkeypatch):
    """Recreate the menu used by projects saved before the drawing was archived."""
    monkeypatch.setattr(drawing, "list_templates", drawing._read_templates)


def test_retired_pipe_cannot_be_adopted_but_existing_exact_binding_and_edits_restore(monkeypatch):
    inputs_before = tangniwan_pipe({"drawing_variant": "pccp_buried_general"})
    assert "tangniwan_general" not in {row["template_id"] for row in drawing.list_templates()}
    assert "tangniwan_general" not in {row["template_id"] for row in drawing.binding_candidates(inputs_before)}
    historical = deepcopy(inputs_before)
    with monkeypatch.context() as old_menu:
        old_menu.setattr(drawing, "list_templates", drawing._read_templates)
        proposal = candidate(historical, "tangniwan_general")
        assert drawing.apply_drawing_bindings(historical, [proposal])["applied_count"] == 1
    asset(historical)["construction"]["working_space_left"] = 1.25
    saved = drawing.capture_drawing_overrides(historical)
    assert drawing.validate_active_bindings(historical)["valid"]
    broken = deepcopy(historical)
    broken["drawing_bindings"][0]["template_snapshot"] = {}
    assert not drawing.validate_active_bindings(broken)["valid"]
    for request in (proposal, saved[0]):
        assert drawing.apply_drawing_bindings(inputs_before, [request])["rejected_count"] == 1
        assert not inputs_before.get("drawing_bindings")
    assert drawing.restore_drawing_bindings(inputs_before, [proposal])["rejected_count"] == 1
    changed = deepcopy(saved)
    changed[0]["template_snapshot"]["title"] = "修改过的快照"
    assert drawing.restore_drawing_bindings(inputs_before, changed)["rejected_count"] == 1
    assert drawing.restore_drawing_bindings(inputs_before, saved)["applied_count"] == 1
    assert asset(inputs_before)["construction"]["working_space_left"] == 1.25
    assert drawing.validate_active_bindings(inputs_before)["valid"]


def test_tangniwan_only_explicit_general_variant_preserves_actual_pipe_material_and_envelope(legacy_template_menu):
    value = tangniwan_pipe()
    item = asset(value)
    assert item["construction"]["pipe_seat"]["base_thickness"] == .2
    assert item["construction"]["bedding_thickness"] == 0
    proposal = candidate(value, "tangniwan_general")
    assert proposal["status"] == "incompatible"
    item["construction"]["drawing_variant"] = "pccp_buried_general"
    proposal = candidate(value, "tangniwan_general")
    assert proposal["status"] == "ready"
    changes = {row["field"]: row["current"] for row in proposal["changes"]}
    assert changes["construction.bedding_thickness"] == .15
    assert changes["construction.pipe_seat.enabled"] is False
    report = drawing.apply_drawing_bindings(value, [proposal])
    assert report["applied_count"] == 1
    section = asset(value)["section"]
    assert section["wall_thickness"] == .008 and section["outer_diameter"] == pytest.approx(1.116)
    assert section["pipes"][0]["wall_thickness"] == .008
    assert section["pipes"][0]["outer_diameter"] == pytest.approx(1.116)
    assert section["material"] == section["pipes"][0]["material"] == "steel"
    assert "material_grade" not in section
    actual = asset(value)
    construction = actual["construction"]
    assert construction["bedding_thickness"] == .15
    assert construction["working_space_left"] == construction["working_space_right"] == .75
    assert section["material_specs"]["bedding"]["material"] == "sand_gravel"
    assert actual["drawing_parameter_sources"]["construction.bedding_thickness"]["original_value"] == 0
    structure = add_foundation_materials(section_structure(actual), construction)
    gravel = structure["materials"]["bedding"]
    assert gravel.area == pytest.approx(1.116 * .15)
    assert gravel.bounds[3] == pytest.approx(structure["outer"].bounds[1])


@pytest.mark.parametrize("origin, depth", [
    ("explicit_input", 0.), ("user_source", 0.), ("edited_default", .23), ("previous_drawing", .18),
])
def test_tangniwan_preview_and_adoption_preserve_explicit_bedding(origin, depth, legacy_template_menu):
    field = "construction.bedding_thickness"
    value = tangniwan_pipe({"bedding_thickness": depth} if origin == "explicit_input" else {})
    item = asset(value)
    item["construction"].update(drawing_variant="pccp_buried_general", bedding_thickness=depth)
    if origin == "user_source":
        item["parameter_sources"][field] = "用户覆盖：指定不设垫层"
    elif origin == "previous_drawing":
        item["parameter_sources"][field] = "图纸依据：已采用图纸"
    proposal = candidate(value, "tangniwan_general")
    assert field in [row["field"] for row in proposal["preserved_overrides"]]
    report = drawing.apply_drawing_bindings(value, [proposal])
    assert report["applied_count"] == 1
    assert field in [row["field"] for row in report["preserved_overrides"]]
    actual = asset(value)
    structure = add_foundation_materials(section_structure(actual), actual["construction"])
    assert actual["construction"]["bedding_thickness"] == depth
    assert structure["materials"]["bedding"].area == pytest.approx(1.116 * depth)


def test_tangniwan_preserves_edited_sand_cradle_and_counts_shared_gravel_once(legacy_template_menu):
    value = tangniwan_pipe()
    item = asset(value)
    item["construction"]["drawing_variant"] = "pccp_buried_general"
    item["construction"]["pipe_seat"]["base_thickness"] = .21
    proposal = candidate(value, "tangniwan_general")
    assert "construction.pipe_seat.enabled" not in [row["field"] for row in proposal["changes"]]
    assert drawing.apply_drawing_bindings(value, [proposal])["applied_count"] == 1
    actual = asset(value)
    construction = actual["construction"]
    assert construction["pipe_seat"]["enabled"] and construction["pipe_seat"]["base_thickness"] == .21
    assert construction["bedding_thickness"] == .15
    combined = add_foundation_materials(section_structure(actual), construction)["materials"]["bedding"]
    cradle_only = add_foundation_materials(section_structure(actual), {**construction, "bedding_thickness": 0})
    assert combined.equals(cradle_only["materials"]["bedding"])


def test_tangniwan_explicit_concrete_support_needs_separate_bedding_reference(legacy_template_menu):
    value = tangniwan_pipe({"pipe_seat": {"enabled": True, "material_role": "concrete", "base_thickness": .22},
                            "drawing_variant": "pccp_buried_general"})
    proposal = candidate(value, "tangniwan_general")
    assert proposal["status"] == "incompatible" and any("管座底" in reason for reason in proposal["reasons"])
    assert drawing.apply_drawing_bindings(value, [proposal])["rejected_count"] == 1
    keep_defaults = deepcopy(value)
    assert drawing.apply_drawing_bindings(keep_defaults, [proposal], replace_assumptions=False)["applied_count"] == 1
    assert asset(keep_defaults)["construction"]["bedding_thickness"] == 0
    asset(value)["construction"]["bedding_reference"] = "pipe_seat_bottom"
    proposal = candidate(value, "tangniwan_general")
    assert proposal["status"] == "ready"
    assert drawing.apply_drawing_bindings(value, [proposal])["applied_count"] == 1
    actual = asset(value)
    assert actual["construction"]["pipe_seat"]["base_thickness"] == .22
    structure = add_foundation_materials(section_structure(actual), actual["construction"])
    concrete, gravel = structure["materials"]["concrete"], structure["materials"]["bedding"]
    assert gravel.area == pytest.approx(1.116 * .15)
    assert gravel.bounds[3] == pytest.approx(concrete.bounds[1])


def test_blocked_original_scope_handle_cannot_be_applied_by_checking_mapping_box():
    value = inputs()
    value["drawing_project_context"] = {"project_key": "mapeng", "station_mapping_confirmed": True,
        "station_mapping_evidence": {"confirmed": True, "safe_ranges": [],
            "blocked_ranges": [{"station_handle": "6E49", "binding_status": "blocked_current_structure_conflict"}]}}
    proposal = candidate(value, "mp_u_half_fill")
    assert proposal["status"] == "incompatible"
    assert any("6E49" in text for text in proposal["reasons"])
    assert drawing.apply_drawing_bindings(value, [proposal])["rejected_count"] == 1
    assert len(value["networks"][0]["assets"]) == 1
