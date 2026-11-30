"""验证局部影响闭包与安全退回全算；原生实体复用另由 A-18 实测比较。"""

from copy import deepcopy

import pytest

from 土石方计算.services.construction_templates import apply_test_profile, prepare_assets
from 土石方计算.services.impact_planner import build_reuse_context, plan_incremental_recompute


def snapshot_for(starts=(0, 10, 80)):
    raw = []
    for index, start in enumerate(starts):
        identifier = chr(ord("a") + index)
        raw.append({"asset_id": identifier, "name": identifier, "kind": "open_channel",
                    "section_type": "rectangular_channel", "enabled": True, "section": {},
                    "construction": {}, "original_fields": {}, "alignment": {
                        "plan_points": [{"x": start, "y": 0, "station": start},
                                        {"x": start + 20, "y": 0, "station": start + 20}],
                        "profile_points": []}})
    assets = apply_test_profile(raw, ground_elevations={a["asset_id"]: [100, 100] for a in raw})
    settings = {"base_z": 80., "clip_top_z": 110., "section_max_spacing": 5.,
                "arc_segments": 64, "linear_tolerance": 0.001}
    return {"schema_version": "1.0", "project_id": "impact-test", "settings": settings,
            "coordinate_reference": {"units": "m"}, "terrain": {"mesh_sha256": "f" * 64,
                "mesh_path": "old/terrain.json"}, "assets": prepare_assets(assets, settings)}


def previous_for(snapshot):
    identifiers = [a["asset_id"] for a in snapshot["assets"]]
    return {"result_id": "previous", "input_hash": "old-input", "engine_sha256": "e" * 64,
            "model_path": "previous.3dm", "model_sha256": "f" * 64, "geometry_hash": "f" * 64,
            "units": "m", "processed_asset_ids": identifiers, "reuse_context": build_reuse_context(snapshot),
            "validation": {key: True for key in ("closed_solids", "nonnegative_volumes", "topology_valid",
                                                   "section_check_passed", "overlap_resolved")},
            "rows": [{"participants": [identifier], "validation_status": "PASS"} for identifier in identifiers]}


def changed(snapshot, identifier="a"):
    result = deepcopy(snapshot)
    next(a for a in result["assets"] if a["asset_id"] == identifier)["section"]["inner_width"] += 0.4
    result["assets"] = prepare_assets(result["assets"], result["settings"])
    return result


def test_edit_includes_intersecting_neighbor_and_reuses_disconnected_asset():
    original = snapshot_for()
    context, plan = plan_incremental_recompute(changed(original), previous_for(original))
    assert plan["mode"] == "incremental"
    assert plan["changed_asset_ids"] == ["a"]
    assert plan["affected_asset_ids"] == ["a", "b"]
    assert plan["reused_asset_ids"] == ["c"]
    assert context["asset_hashes"]["c"] == previous_for(original)["reuse_context"]["asset_hashes"]["c"]


def test_endpoint_neighbor_is_included_without_following_every_touching_segment():
    original = snapshot_for((0, 20, 40, 80))
    _, plan = plan_incremental_recompute(changed(original), previous_for(original))
    assert plan["affected_asset_ids"] == ["a", "b"]
    assert plan["reused_asset_ids"] == ["c", "d"]


def test_positive_overlap_closure_includes_indirectly_intersecting_asset():
    original = snapshot_for((0, 10, 25, 80))
    _, plan = plan_incremental_recompute(changed(original), previous_for(original))
    assert plan["affected_asset_ids"] == ["a", "b", "c"]
    assert plan["reused_asset_ids"] == ["d"]


def test_deleted_asset_uses_old_domain_to_invalidate_its_neighbor():
    original = snapshot_for()
    edited = deepcopy(original)
    edited["assets"] = edited["assets"][1:]
    _, plan = plan_incremental_recompute(edited, previous_for(original))
    assert plan["removed_asset_ids"] == ["a"]
    assert plan["affected_asset_ids"] == ["b"]
    assert plan["reused_asset_ids"] == ["c"]


def test_shared_old_cell_is_never_split_between_reuse_and_recompute():
    original = snapshot_for()
    previous = previous_for(original)
    previous["rows"].append({"participants": ["b", "c"], "validation_status": "PASS"})
    _, plan = plan_incremental_recompute(changed(original), previous)
    assert plan["mode"] == "full"
    assert plan["reused_asset_ids"] == []


@pytest.mark.parametrize("mutation", ["terrain", "coordinates", "settings", "native_curve", "invalid_previous", "missing_domain"])
def test_unsafe_reuse_automatically_falls_back_to_full(mutation):
    original = snapshot_for()
    edited, previous = changed(original), previous_for(original)
    if mutation == "terrain":
        edited["terrain"]["mesh_sha256"] = "0" * 64
    elif mutation == "coordinates":
        edited["coordinate_reference"]["vertical_datum"] = "changed"
    elif mutation == "settings":
        edited["settings"]["linear_tolerance"] = 0.002
    elif mutation == "native_curve":
        edited["assets"][0]["alignment"]["native_curve_sha256"] = "a" * 64
    elif mutation == "invalid_previous":
        previous["validation"]["section_check_passed"] = False
    else:
        previous["reuse_context"]["asset_domains"].pop("c")
    _, plan = plan_incremental_recompute(edited, previous)
    assert plan["mode"] == "full"
    assert plan["reused_asset_ids"] == []


def test_verified_resource_relocation_does_not_force_full_calculation():
    original = snapshot_for()
    edited = changed(original)
    edited["terrain"]["mesh_path"] = "moved/terrain.json"
    _, plan = plan_incremental_recompute(edited, previous_for(original))
    assert plan["mode"] == "incremental"
    assert plan["reused_asset_ids"] == ["c"]


def test_full_recompute_can_be_requested_for_independent_comparison():
    original = snapshot_for()
    _, plan = plan_incremental_recompute(changed(original), previous_for(original), force_full=True)
    assert plan["mode"] == "full"
    assert plan["affected_asset_ids"] == ["a", "b", "c"]


def test_planning_does_not_mutate_input_or_previous_result():
    original = snapshot_for()
    edited, previous = changed(original), previous_for(original)
    saved = deepcopy((edited, previous))
    plan_incremental_recompute(edited, previous)
    assert (edited, previous) == saved
