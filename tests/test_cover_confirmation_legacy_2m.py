"""Read-only compatibility for already confirmed continuous 2 m profiles."""
from copy import deepcopy

import pytest

from test_batch_cover_engineering_default import inputs, terrain
from 土石方计算.services.batch_cover_profiles import (
    cover_confirmed, cover_hash, cover_input_hash, cover_parameters, cover_terrain,
    needs_cover_generation,
    prepare_batch_cover_profiles,
)


def legacy_profile():
    tin = terrain()
    prepared, _ = prepare_batch_cover_profiles(tin, inputs(), cover_depth=2.)
    network = prepared["networks"][0]
    asset = network["assets"][0]
    asset.pop("cover_generation_options")
    asset.pop("cover_actual_cover_summary")
    request = {"mode": "combined", "options": {}, "identity": tin.import_report,
               "cover_sample_step": 10.}
    return tin, network, asset, request


def test_legacy_two_metre_confirmation_is_read_without_rebinding():
    tin, network, asset, request = legacy_profile()
    before, request_before = deepcopy(asset), deepcopy(request)
    saved_hash = asset["cover_confirmation"]["input_sha256"]
    assert saved_hash != cover_input_hash(network, asset, request, tin)
    assert saved_hash == cover_input_hash(network, asset, {**request, "cover_sample_step": 2.}, tin)
    assert cover_confirmed(asset, network, request, tin)
    assert not needs_cover_generation(asset, network, request, tin)
    assert asset == before and request == request_before


def test_legacy_compatibility_rejects_changed_cover_plan_terrain_or_profile():
    tin, network, asset, request = legacy_profile()
    original = deepcopy(asset)
    asset["construction"]["cover_depth"] = 2.1
    assert not cover_confirmed(asset, network, request, tin)
    asset.clear()
    asset.update(deepcopy(original))
    changed_terrain = {**request, "identity": {**request["identity"], "source_sha256": "changed"}}
    assert not cover_confirmed(asset, network, changed_terrain)
    changed_network = {**network, "alignment": deepcopy(network["alignment"])}
    changed_network["alignment"].elements[0]["start_xy"][1] = .1
    assert not cover_confirmed(asset, changed_network, request, tin)
    asset["design_profile"]["elements"][0]["z_start"] += .01
    assert not cover_confirmed(asset, network, request, tin)
    assert asset["cover_confirmation"] == original["cover_confirmation"]


@pytest.fixture
def saved_continuous_cover():
    tin = terrain()
    tin.import_report.update(source_sha256="1" * 64, cache_sha256="2" * 64)
    source, _ = prepare_batch_cover_profiles(tin, inputs(), cover_depth=2.)
    network = source["networks"][0]
    asset = network["assets"][0]
    old_request = {"mode": "combined", "options": {}, "identity": tin.import_report,
                   "cover_sample_step": 10.}
    asset["cover_confirmation"].update(
        confirmation_source="user_parameter_batch_with_local_continuous_DN_join",
        input_sha256=cover_hash({
            "generation": cover_parameters(network, asset, 2.)[-1],
            "terrain": cover_terrain(old_request, tin),
            "calculation_contract": "workbench_engineering_sections_4.10_special_pipe_material_lengths",
        }),
    )
    request = {**old_request, "options": {
        "conflict_policy": "points_priority", "duplicate_point_policy": "max",
        "contour_crossing_policy": "release_conflicting_segments", "automatic_boundary": True,
        "boundary_gap_factor": 4., "filter_elevation_outliers": True,
        "clean_output_dir": "新建的成果目录",
    }}
    return tin, source, network, asset, request


def test_reopen_keeps_old_confirmed_profile_with_default_terrain_options(saved_continuous_cover, monkeypatch):
    tin, source, network, asset, request = saved_continuous_cover
    before = deepcopy(asset)
    assert cover_confirmed(asset, network, request)
    assert cover_input_hash(network, asset, request, tin) == cover_input_hash(
        network, asset, {**request, "options": {}}, tin)

    def unexpected_generation(*args, **kwargs):
        pytest.fail("重开后不应重新生成已确认的连续管轴")

    monkeypatch.setattr("土石方计算.services.batch_cover_profiles.generate_workbench_cover_preview", unexpected_generation)
    prepared, report = prepare_batch_cover_profiles(tin, source, cover_depth=None, terrain_request=request)
    assert report["selected_count"] == report["completed_count"] == 0
    assert prepared["networks"][0]["assets"][0] == asset == before


@pytest.mark.parametrize("changed", ["terrain_options", "terrain_hash", "cover_depth", "profile", "next_contract"])
def test_legacy_contract_does_not_allow_changed_cover_binding(saved_continuous_cover, monkeypatch, changed):
    from 土石方计算.services import workbench_identity

    tin, _, network, asset, request = saved_continuous_cover
    if changed == "terrain_options":
        request["options"]["filter_elevation_outliers"] = False
    elif changed == "terrain_hash":
        tin.import_report["cache_sha256"] = "3" * 64
    elif changed == "cover_depth":
        asset["construction"]["cover_depth"] = 2.1
    elif changed == "profile":
        asset["design_profile"]["elements"][0]["z_start"] += .01
    else:
        monkeypatch.setattr(workbench_identity, "COMPUTATION_CONTRACT", "different_cover_geometry")
    assert needs_cover_generation(asset, network, request, tin)


def test_legacy_contract_requires_the_saved_mesh_identity(saved_continuous_cover):
    tin, _, network, asset, request = saved_continuous_cover
    tin.import_report.update(path="旧测量资料.dwg", cache_sha256=None)
    asset["cover_confirmation"]["input_sha256"] = cover_hash({
        "generation": cover_parameters(network, asset, 2.)[-1],
        "terrain": cover_terrain({**request, "options": {}}, tin),
        "calculation_contract": "workbench_engineering_sections_4.10_special_pipe_material_lengths",
    })
    assert needs_cover_generation(asset, network, request, tin)
