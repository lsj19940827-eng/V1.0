"""Automatic gaps stay reversible, exact and distinct from user scope choices."""
from copy import deepcopy
import json

import pytest

from 土石方计算.services.design_profiles import normalize_design_profile, evaluate_profile
from 土石方计算.services.network_alignment import build_ip_alignment
from 土石方计算.services.section_scheme_bindings import apply_section_scheme, validate_section_scheme_bindings
from 土石方计算.services.pipe_axis_continuity import inspect_pipe_axis_continuity
from 土石方计算.services.unsupported_pipe_scope import (
    AUTOMATIC_UNSUPPORTED_PIPE_CODE as CODE,
    AUTOMATIC_UNSUPPORTED_PIPE_FIELD as FIELD,
    AUTOMATIC_UNSUPPORTED_PIPE_POLICY as POLICY,
    apply_detected_exclusions, restore_automatic_exclusions,
    automatic_scope_report, automatic_scope_matches_snapshot, has_automatic_source_assets,
)


def inputs(bound=False):
    profile=normalize_design_profile([(0.,10.),(150.,11.),(300.,10.5)],reference="pipe_axis")
    value={"networks":[{"network_id":"route","name":"测试线路","source_identity":"real-route",
        "alignment":build_ip_alignment([{"x":0.,"y":0.},{"x":300.,"y":0.}]).to_dict(),
        "assets":[{"asset_id":"pipe","source_identity":"water:pipe","name":"真实管道",
            "kind":"pipe","section_type":"circular_siphon","source_type":"有压管道",
            "station_start":0.,"station_end":300.,"design_profile":profile,
            "section":{"pipes":[{"inner_diameter":1.,"wall_thickness":.1,"material":"steel"}]},
            "construction":{"installation_mode":"buried","bedding_thickness":.1,
                "working_space_left":1.,"working_space_right":1.,"bedding_extension":0.,
                "target_mode":"restore_terrain","excavation_slope_left":1.,"excavation_slope_right":1.}}]}],
        "excluded":[],"pits":[]}
    if bound:
        scheme={"scheme_id":"tzk_siphon_b","title":"一般埋管","section_types":["circular_siphon"],
            "structure_group":"有压管道","condition":"general","drawing_id":"real-pipe",
            "source_sha256":"a"*64,"source_preview":"missing-portable.svg","source_layout":"Model",
            "source_bounds":[0,0,1,1],"source_handles":["A"],
            "fields":{"construction.bedding_thickness":.1},"constraints":{}}
        value=apply_section_scheme(value,route_id="route",asset_id="pipe",scheme=scheme,station_start=0.,station_end=300.)
        value["networks"][0]["assets"][0]["asset_id"]="pipe"
    return value


def ranges(*spans, asset_id="pipe", network_id="route"):
    return [{"network_id":network_id,"asset_id":asset_id,"name":"真实管道",
        "station_start":a,"station_end":b,"maximum_support_gap_m":2.,"pipe_indices":[1]}
        for a,b in spans]


def parts(value):return value["networks"][0]["assets"]
def spans(value):return [(a["station_start"],a["station_end"]) for a in parts(value)]
def payload(value, report=None):
    return {FIELD:report or automatic_scope_report(value),"inputs":{"workbench":deepcopy(value)},
        "excluded_assets":deepcopy(value.get("excluded",[]))}


def test_exact_ranges_and_single_original_snapshot_with_stable_source_ids():
    original=inputs();before=deepcopy(original)
    value,report=apply_detected_exclusions(original,ranges((120,130),(160,175)))
    assert original==before
    assert spans(value)==[(0,120),(130,160),(175,300)]
    assert report["policy"]==POLICY and report["range_count"]==2 and report["total_length_m"]==25
    assert len(value[FIELD]["source_assets"])==1
    assert value[FIELD]["source_assets"][0]["asset"]==parts(original)[0]
    assert all(r["code"]==CODE and r["reason"]=="管道悬空" and r["source_asset_id"]=="pipe" for r in value["excluded"])
    assert all("original_asset_snapshot" not in r for r in value["excluded"])
    for part in parts(value):
        for station in [part["station_start"],(part["station_start"]+part["station_end"])/2,part["station_end"]]:
            assert evaluate_profile(part,station)==pytest.approx(evaluate_profile(parts(original)[0],station))
    json.dumps(value,allow_nan=False)
    assert automatic_scope_matches_snapshot(payload(value),value)


def test_repeated_calculation_keeps_ids_ranges_and_full_restore():
    original=inputs(bound=True)
    value,report=apply_detected_exclusions(original,ranges((120,180)))
    again,second=apply_detected_exclusions(value,ranges((120,180)))
    assert value==again and report==second
    restored=restore_automatic_exclusions(value)
    assert parts(restored)==parts(original)
    assert restored["section_scheme_bindings"]==original["section_scheme_bindings"]
    assert not restored["excluded"] and FIELD not in restored
    assert has_automatic_source_assets(value) and not has_automatic_source_assets(restored)


def test_new_ground_without_gaps_restores_old_excluded_area_and_cleans_metadata():
    original=inputs()
    value,_=apply_detected_exclusions(original,ranges((120,180)))
    refreshed,report=apply_detected_exclusions(value,[])
    assert spans(refreshed)==[(0,300)] and not refreshed["excluded"]
    assert report["range_count"]==0 and report["total_length_m"]==0
    assert automatic_scope_matches_snapshot(payload(refreshed),refreshed)
    fresh_again,_=apply_detected_exclusions(refreshed,[])
    assert fresh_again==refreshed


def test_recalculation_keeps_overlapping_selected_asset_when_another_is_disabled():
    original = inputs()
    disabled = {"asset_id": "另一个建筑物", "station_start": 120., "station_end": 135., "enabled": False}
    parts(original).append(disabled)
    scoped, _ = apply_detected_exclusions(original, ranges((140., 155.)))
    restored = restore_automatic_exclusions(scoped)
    assert parts(restored) == parts(original)


def test_changed_gap_recalculates_from_source_without_accumulating_old_cuts():
    value,_=apply_detected_exclusions(inputs(),ranges((120,180)))
    changed,_=apply_detected_exclusions(value,ranges((20,30)))
    assert spans(changed)==[(0,20),(30,300)]
    assert [(r["station_start"],r["station_end"]) for r in changed["excluded"]]==[(20,30)]


def test_user_construction_edit_survives_restore_and_subsequent_detection():
    value,_=apply_detected_exclusions(inputs(bound=True),ranges((120,180)))
    edited=parts(value)[0]
    edited["construction"]["working_space_left"]=2.5
    edited.setdefault("parameter_sources",{})["construction.working_space_left"]="用户覆盖：施工参数编辑"
    edited.setdefault("drawing_user_overrides",{})["construction.working_space_left"]=2.5
    restored=restore_automatic_exclusions(value)
    assert spans(restored)==[(0,120),(120,300)]
    assert [a["construction"]["working_space_left"] for a in parts(restored)]==[2.5,1.]
    assert validate_section_scheme_bindings(restored)["valid"]
    refreshed,report=apply_detected_exclusions(restored,[])
    assert spans(refreshed)==[(0,120),(120,300)]
    assert parts(refreshed)[0]["construction"]["working_space_left"]==2.5
    assert automatic_scope_matches_snapshot(payload(refreshed),refreshed)


def test_user_actual_axis_edit_survives_restore_in_its_exact_range():
    value,_=apply_detected_exclusions(inputs(),ranges((120,180)))
    parts(value)[0]["design_profile"]=normalize_design_profile([(0.,10.),(60.,9.),(120.,10.8)],reference="pipe_axis")
    edited=deepcopy(parts(value)[0]["design_profile"])
    restored=restore_automatic_exclusions(value)
    assert parts(restored)[0]["design_profile"]==edited
    assert spans(restored)==[(0,120),(120,300)]
    assert evaluate_profile(parts(restored)[1],150)[0]==11.


def test_existing_manual_trenchless_and_disabled_scope_is_not_restored():
    original=inputs()
    unrelated=deepcopy(parts(original)[0]);unrelated.update(asset_id="disabled",enabled=False,station_start=400,station_end=450)
    original["networks"][0]["assets"].append(unrelated)
    manual={"asset_id":"manual","route_id":"route","station_start":320.,"station_end":330.,"code":"user_excluded","reason":"用户不计"}
    trenchless={"asset_id":"jacking","route_id":"route","station_start":340.,"station_end":350.,"code":"trenchless_no_earthwork_v1","construction_method":"顶管"}
    original["excluded"]=[manual,trenchless]
    value,_=apply_detected_exclusions(original,ranges((120,180)))
    restored=restore_automatic_exclusions(value)
    assert restored["excluded"]==[manual,trenchless]
    assert parts(restored)==parts(original)


def test_new_manual_exclusion_and_new_disabled_child_remain_unmeasured():
    value,_=apply_detected_exclusions(inputs(bound=True),ranges((120,180)))
    parts(value)[0]["enabled"]=False
    value["excluded"].append({"asset_id":"manual","source_asset_id":"pipe","route_id":"route","station_start":150.,"station_end":160.,"code":"user_excluded"})
    restored=restore_automatic_exclusions(value)
    assert spans(restored)==[(0,120),(120,150),(160,300)]
    assert not parts(restored)[0]["enabled"]
    assert len(restored["excluded"])==1 and restored["excluded"][0]["code"]=="user_excluded"
    assert validate_section_scheme_bindings(restored)["valid"]


def test_all_unsupported_restores_after_json_roundtrip_without_active_assets():
    original=inputs(bound=True)
    value,report=apply_detected_exclusions(original,ranges((0,300)))
    assert not parts(value) and report["total_length_m"]==300
    assert has_automatic_source_assets(value)
    assert automatic_scope_matches_snapshot(payload(value),value)
    restored=restore_automatic_exclusions(json.loads(json.dumps(value)))
    assert parts(restored)==parts(original)
    assert validate_section_scheme_bindings(restored)["valid"]


def test_scheme_scope_records_hashes_and_continuity_survive_multiple_gaps():
    original=inputs(bound=True)
    value,_=apply_detected_exclusions(original,ranges((5,10),(50,80),(120,150),(299,300)))
    assert validate_section_scheme_bindings(value)["valid"]
    assert inspect_pipe_axis_continuity(value)["valid"]
    assert [(r["station_start"],r["station_end"]) for r in value["section_scheme_bindings"]]==spans(value)
    assert all(a["source_identity"]=="water:pipe" for a in parts(value))


def test_direct_drawing_template_scope_and_exact_source_snapshot_are_clipped():
    original=inputs()
    binding={"network_id":"route","asset_id":"pipe","station_start":0.,"station_end":300.,
        "template_snapshot":{"id":"real-original","vertices":[[0,0],[1,2]]},"source_sha256":"c"*64}
    original["drawing_bindings"]=[deepcopy(binding)]
    value,_=apply_detected_exclusions(original,ranges((120,180)))
    assert [(r["station_start"],r["station_end"]) for r in value["drawing_bindings"]]==[(0,120),(180,300)]
    assert all(r["template_snapshot"]==binding["template_snapshot"] for r in value["drawing_bindings"])
    restored=restore_automatic_exclusions(value)
    assert restored["drawing_bindings"]==[binding]


def test_shared_asset_ids_on_different_routes_use_detector_network_identity():
    original=inputs();other=deepcopy(original["networks"][0]);other["network_id"]="other";other["source_identity"]="second-route"
    original["networks"].append(other)
    value,report=apply_detected_exclusions(original,ranges((120,180),network_id="other"))
    assert spans(value)==[(0,300)]
    assert len(value["networks"][1]["assets"])==2 and report["range_count"]==1
    assert automatic_scope_matches_snapshot(payload(value),value)


@pytest.mark.parametrize("where",["report","state","baseline","source_list","result_list","scope_asset","missing_range"])
def test_export_evidence_rejects_missing_lists_changed_scope_and_markers(where):
    value,_=apply_detected_exclusions(inputs(),ranges((120,180)))
    saved=payload(value)
    if where=="report":saved[FIELD]["total_length_m"]+=1
    elif where=="state":value[FIELD]["evaluation_complete"]=False
    elif where=="baseline":value[FIELD]["source_assets"][0]["asset"]["construction"]["working_space_left"]=99
    elif where=="source_list":value["excluded"].clear()
    elif where=="result_list":saved["excluded_assets"].clear()
    elif where=="scope_asset":parts(value)[0]["station_end"]-=1
    else:
        value[FIELD]["ranges"].clear();value["excluded"].clear()
        saved=payload(value)
    assert not automatic_scope_matches_snapshot(saved,value)


def test_zero_ranges_still_require_complete_bound_evidence():
    value,report=apply_detected_exclusions(inputs(),[])
    assert automatic_scope_matches_snapshot(payload(value,report),value)
    assert not automatic_scope_matches_snapshot({FIELD:{"policy":POLICY}},inputs())


def test_disabled_and_trenchless_detector_rows_are_never_automatically_split():
    original=inputs();parts(original)[0]["enabled"]=False
    value,report=apply_detected_exclusions(original,ranges((120,180)))
    assert parts(value)==parts(original) and report["range_count"]==0


def test_vertical_arc_is_clipped_as_the_same_real_circle_not_chords():
    original=inputs()
    parts(original)[0].update(station_end=100.,design_profile=normalize_design_profile(
        {"vertices":[(0.,10.),(100.,10.)],"bulges":[.1]},reference="pipe_axis"))
    curve=parts(original)[0]["design_profile"]["elements"][0]
    value,_=apply_detected_exclusions(original,ranges((40,60)))
    for part in parts(value):
        actual=part["design_profile"]["elements"][0]
        assert actual["kind"]=="arc"
        assert all(actual[k]==curve[k] for k in ["center_station","center_elevation","radius","branch"])
        for s in [part["station_start"],part["station_end"]]:
            assert evaluate_profile(part,s)==pytest.approx(evaluate_profile(parts(original)[0],s))
    assert parts(restore_automatic_exclusions(value))==parts(original)


def test_ambiguous_route_or_nonfinite_detected_boundaries_fail_without_source_changes():
    original=inputs();original["networks"].append(deepcopy(original["networks"][0]))
    original["networks"][1]["network_id"]="other"
    row={"asset_id":"pipe","station_start":120.,"station_end":180.}
    with pytest.raises(ValueError,match="唯一"):apply_detected_exclusions(original,[row])
    original=inputs();before=deepcopy(original)
    with pytest.raises(ValueError,match="有限"):apply_detected_exclusions(original,ranges((float('nan'),180)))
    assert original==before


def test_other_overlapping_asset_manual_scope_does_not_remove_restored_independent_sections():
    original=inputs()
    other=deepcopy(parts(original)[0]);other.update(asset_id="other",source_identity="water:other")
    original["networks"][0]["assets"].append(other)
    original["excluded"].append({"asset_id":"other","route_id":"route","code":"user_excluded",
        "station_start":20.,"station_end":30.})
    value,_=apply_detected_exclusions(original,ranges((20,30)))
    restored=restore_automatic_exclusions(value)
    assert [(a["asset_id"],a["station_start"],a["station_end"]) for a in parts(restored)]==[
        ("pipe",0,300),("other",0,300)]
    assert restored["excluded"]==original["excluded"]


def test_detected_gap_witnesses_do_not_cross_routes_with_shared_asset_ids():
    original=inputs();other=deepcopy(original["networks"][0]);other["network_id"]="other";other["source_identity"]="second"
    original["networks"].append(other)
    detected=ranges((20,30))+ranges((20,30),network_id="other")
    detected[1].update(maximum_support_gap_m=9.,pipe_indices=[2])
    value,_=apply_detected_exclusions(original,detected)
    records={row["network_id"]:row for row in value["excluded"]}
    assert records["route"]["pipe_indices"]==[1] and records["route"]["maximum_support_gap_m"]==2
    assert records["other"]["pipe_indices"]==[2] and records["other"]["maximum_support_gap_m"]==9


def test_user_reenabling_a_previously_disabled_child_restores_its_saved_binding():
    value,_=apply_detected_exclusions(inputs(bound=True),ranges((120,180)))
    parts(value)[0]["enabled"]=False
    restored=restore_automatic_exclusions(value)
    refreshed,_=apply_detected_exclusions(restored,[])
    assert not parts(refreshed)[0]["enabled"]
    parts(refreshed)[0]["enabled"]=True
    active=restore_automatic_exclusions(refreshed)
    assert validate_section_scheme_bindings(active)["valid"]
    assert parts(active)[0]["section_scheme_binding"]["station_end"]==120
    original=inputs();parts(original)[0]["source_type"]="顶管"
    value,report=apply_detected_exclusions(original,ranges((120,180)))
    assert parts(value)==parts(original) and report["range_count"]==0
