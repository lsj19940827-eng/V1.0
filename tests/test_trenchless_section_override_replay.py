"""Non-open-cut construction overrides stay with their verified source objects."""

from copy import deepcopy

import pytest

from 土石方计算.services.earthwork_scope import TRENCHLESS_SECTION_OVERRIDE, trenchless_exclusion
from 土石方计算.services.network_alignment import NetworkAlignment
from 土石方计算.services.trenchless_edits import replay_trenchless_section_overrides


_OVERRIDE = {"bore_diameter_override_m": 1.6, "radial_clearance_m": .25}


def _source(identifier="water_profile:xlsx-row-5", *, start=20., end=40., method="顶管"):
    return {"source_identity": identifier, "source_type": method, "name": "铁路穿越", "kind": "pipe",
            "asset_id": identifier, "station_start": start, "station_end": end, "D": .9}


def _plan(start=20., end=40., *, offset=0.):
    return {"kind": "line", "station_start": start, "station_end": end, "length": end - start,
            "start_xy": [700000., 3000000. + offset], "end_xy": [700000. + end - start, 3000000. + offset],
            "tangent_angle": 0.}


def _archive(identifier="water_profile:xlsx-row-5", *, route="water_profile", offset=0.,
             plan=True, start=20., end=40., method="顶管"):
    record = trenchless_exclusion(_source(identifier, start=start, end=end, method=method), route_id=route)
    if plan:
        record["plan_elements"] = [_plan(start, end, offset=offset)]
    return record


def _project(*records, project="试验工程", live=False):
    if not live:
        return {"project_name": project, "networks": [], "excluded": list(records)}
    alignment = NetworkAlignment([_plan()], [], start_station=20.)
    owner = {"source_identity": "section-source", "route_id": "water_profile", "alignment": alignment, "assets": list(records)}
    return {"project_name": project, "networks": [owner], "excluded": []}


@pytest.mark.parametrize("old_live,new_live", [(False, False), (False, True), (True, False)])
def test_exact_identity_retains_overrides_on_fresh_data(old_live, new_live):
    old = _source() if old_live else _archive(plan=False)
    new = _source() if new_live else _archive(plan=False)
    old[TRENCHLESS_SECTION_OVERRIDE] = _OVERRIDE
    if new_live:
        new["design_profile"] = [(20., 7.), (40., 11.)]
    else:
        new["trenchless_route_profile"] = [(20., 7.), (40., 11.)]
    initial = deepcopy(new)
    refreshed = _project(new, live=new_live)

    updated = replay_trenchless_section_overrides(refreshed, _project(old, live=old_live), same_project=True)

    retained = updated["networks"][0]["assets"][0] if new_live else updated["excluded"][0]
    assert retained == {**initial, TRENCHLESS_SECTION_OVERRIDE: _OVERRIDE}
    assert new == initial
    assert retained[TRENCHLESS_SECTION_OVERRIDE] is not _OVERRIDE


@pytest.mark.parametrize("kwargs,project_name", [({"offset": 301.}, "试验工程"), ({"plan": False}, "试验工程"),
                                                ({"method": "定向钻"}, "试验工程"), ({}, "另一个工程"),
                                                ({"start": 20.2}, "试验工程")])
def test_bore_only_refresh_does_not_reuse_coincident_table_ids(kwargs, project_name):
    old = _archive()
    old[TRENCHLESS_SECTION_OVERRIDE] = _OVERRIDE
    fresh = _project(_archive(**kwargs), project=project_name)

    assert replay_trenchless_section_overrides(fresh, _project(old)) is fresh


@pytest.mark.parametrize("specialist", [False, True])
def test_bore_only_refresh_can_match_independent_plan_evidence(specialist):
    old = _archive()
    old[TRENCHLESS_SECTION_OVERRIDE] = _OVERRIDE
    record = _archive("pressure:crossing-a", route="pressure_route:east") if specialist else _archive()
    fresh = _project(record)

    result = replay_trenchless_section_overrides(fresh, _project(old))

    assert result["excluded"] == [{**record, TRENCHLESS_SECTION_OVERRIDE: _OVERRIDE}]
    assert result["excluded"][0]["plan_elements"] == record["plan_elements"]
    assert result["excluded"][0]["original_asset_snapshot"] == record["original_asset_snapshot"]


def test_ambiguous_specialist_crossings_keep_new_defaults():
    old = _archive()
    old[TRENCHLESS_SECTION_OVERRIDE] = _OVERRIDE
    fresh = _project(_archive("pressure:a", route="pressure_route:east"),
                     _archive("pressure:b", route="pressure_route:west"))

    assert replay_trenchless_section_overrides(fresh, _project(old), same_project=True) is fresh


def test_reread_keeps_a_moved_crossings_current_profile_and_reuses_its_confirmed_size():
    from 土石方计算.services.imported_design_profiles import apply_trenchless_route_profile
    old = _archive()
    old[TRENCHLESS_SECTION_OVERRIDE] = _OVERRIDE
    apply_trenchless_route_profile(old, [(20., 7.), (40., 11.)], {"path": "铁路穿越.dxf"})
    fresh = _archive(offset=80.)
    updated = replay_trenchless_section_overrides(_project(fresh), _project(old), same_project=True)
    assert updated["excluded"] == [{**fresh, TRENCHLESS_SECTION_OVERRIDE: _OVERRIDE}]


def test_verified_plan_can_recover_project_without_a_saved_display_name():
    old = _archive()
    old[TRENCHLESS_SECTION_OVERRIDE] = _OVERRIDE
    fresh = _project(_archive())

    result = replay_trenchless_section_overrides(fresh, _project(old, project=None))

    assert result["excluded"][0][TRENCHLESS_SECTION_OVERRIDE] == _OVERRIDE


def test_effective_live_representation_wins_over_an_archived_duplicate():
    archive = _archive()
    archive[TRENCHLESS_SECTION_OVERRIDE] = {"bore_diameter_override_m": 2.}
    live = _source()
    live[TRENCHLESS_SECTION_OVERRIDE] = _OVERRIDE
    previous = _project(live, live=True)
    previous["excluded"].append(archive)
    fresh = _project(_archive())

    result = replay_trenchless_section_overrides(fresh, previous, same_project=True)

    assert result["excluded"][0][TRENCHLESS_SECTION_OVERRIDE] == _OVERRIDE
