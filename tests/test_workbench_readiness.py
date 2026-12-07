"""The displayed calculation range follows the adopted data and terrain."""
import pytest

from app_渠系计算前端.earthwork.section_preparation import preparation_snapshot
from app_渠系计算前端.earthwork.workbench_readiness import workbench_readiness
from 土石方计算.services.earthwork_scope import (
    trenchless_excavation_quantities, trenchless_exclusion, trenchless_exclusions,
)
from test_section_workbench_trenchless_scope import network, pipe
from test_section_workbench_ui import inputs


def _project(*assets):
    return {"networks": [network(assets, 30.)]}


def _readiness(project, *, terrain_ready=False, **kwargs):
    return workbench_readiness(preparation_snapshot(project), terrain_ready=terrain_ready, **kwargs)


@pytest.mark.parametrize("terrain_ready", [False, True])
def test_missing_design_is_first_even_when_terrain_is_missing(terrain_ready):
    state = _readiness({}, terrain_ready=terrain_ready)

    assert state.action == "design"
    assert not state.has_design and not state.can_calculate
    assert state.terrain_action is None


@pytest.mark.parametrize("terrain_failed, action", [(False, "terrain"), (True, "retry_terrain")])
def test_open_cut_with_complete_construction_still_needs_terrain(terrain_failed, action):
    state = _readiness(_project(pipe("open", 0., 10.)), terrain_failed=terrain_failed)

    assert state.has_design and not state.terrain_ready
    assert state.action == state.terrain_action == action
    assert not state.can_calculate and state.ready_count == 0 and state.pending_count == 1
    (row,) = state.rows
    assert row.status == "pending"
    assert row.awaiting_terrain and row.terrain_spans == row.pending_spans
    assert not row.construction_pending


@pytest.mark.parametrize("archived", [False, True])
def test_measurable_bore_can_run_first_and_missing_diameter_cannot(archived):
    open_cut = pipe("open", 0., 10.)
    bore = {**pipe("bore", 10., 20.), "source_type": "顶管", "D": 1.}

    def project():
        if archived:
            return {**_project(open_cut), "excluded": [trenchless_exclusion(bore, route_id="route")]}
        return _project(open_cut, bore)

    state = _readiness(project())

    assert state.action == "partial_bore" and state.can_calculate
    assert state.terrain_action == "terrain"
    assert state.ready_count == state.pending_count == 1
    assert state.rows[1].bore_spans == state.rows[1].ready_spans

    bore.pop("D")
    without_diameter = _readiness(project())
    assert without_diameter.action == "terrain"
    assert without_diameter.ready_count == 0 and without_diameter.pending_count == 2
    assert not without_diameter.can_calculate
    assert without_diameter.rows[1].row.issues[0].action == "bore_source"


def test_mixed_ranges_distinguish_terrain_pending_and_intentionally_excluded():
    open_cut = {**pipe("open", 0., 10.), "section_scheme_root_asset_id": "group"}
    bore = {**pipe("bore", 10., 20.), "source_type": "定向钻", "D": 1., "section_scheme_root_asset_id": "group"}
    manual = {**pipe("manual", 20., 30.), "enabled": False, "section_scheme_root_asset_id": "group"}
    project = _project(open_cut, bore, manual)

    state = _readiness(project)
    (row,) = state.rows
    assert state.action == "partial_bore" and row.status == "partial"
    assert row.ready_parts == row.pending_parts == row.excluded_parts == 1
    assert row.ready_spans == row.bore_spans and row.pending_spans == row.terrain_spans

    with_terrain = _readiness(project, terrain_ready=True)
    assert with_terrain.action == "calculate"
    assert with_terrain.ready_count == 1 and with_terrain.pending_count == 0
    assert with_terrain.rows[0].excluded_spans == row.excluded_spans


def test_strict_scope_does_not_offer_a_separate_bore_calculation():
    project = _project(pipe("open", 0., 10.), {**pipe("bore", 10., 20.), "source_type": "顶管", "D": 1.})
    project["special_pipe_materials"] = {"enabled": True}

    state = _readiness(project)

    assert state.action == "terrain"
    assert state.ready_count == 0 and not state.can_calculate


def test_drafts_stale_design_and_exclusion_route_to_the_corresponding_action():
    project = _project(pipe("open", 0., 10.))

    draft = _readiness(project, terrain_ready=True, has_draft=True)
    assert draft.has_draft and draft.action == "calculate" and draft.can_calculate

    stale = _readiness(project, terrain_ready=True, design_stale=True)
    assert stale.action == "design" and stale.design_stale
    assert stale.ready_count == 0 and not stale.can_calculate

    project["networks"][0]["assets"][0]["enabled"] = False
    excluded = _readiness(project)
    assert excluded.action == "scope" and excluded.excluded_count == 1


def test_blocking_work_points_to_the_actual_object():
    project = _project(pipe("first", 0., 10.), pipe("pending", 10., 40.))
    project["special_pipe_materials"] = {"enabled": True}

    state = _readiness(project, terrain_ready=True)

    assert state.action == "task" and state.priority_task.asset_id == "pending"
    assert state.ready_count == 0 and not state.can_calculate
    assert state.rows[0].blocked_by_task


def test_with_terrain_only_the_ready_parts_can_enter_confirmation():
    first = {**pipe("first", 0., 10.), "section_scheme_root_asset_id": "group"}
    pending = {**pipe("pending", 10., 40.), "section_scheme_root_asset_id": "group"}

    state = _readiness(_project(first, pending), terrain_ready=True)

    assert state.action == "partial_ready" and state.can_calculate
    assert state.priority_task is None
    assert state.ready_count == state.pending_count == 1
    (row,) = state.rows
    assert row.status == "partial" and row.ready_parts == row.pending_parts == 1
    assert row.ready_spans == ("K0+000.000 ～ K0+010.000",)
    assert row.pending_spans == ("K0+010.000 ～ K0+040.000",)


def test_missing_terrain_precedes_a_construction_parameter_task():
    project = inputs()
    project["networks"][0]["assets"][0]["construction"].pop("working_space_left")

    state = _readiness(project)
    assert state.action == "terrain" and not state.can_calculate
    assert state.rows[0].row.issues[0].action == "parameters"
    assert state.rows[0].construction_pending
    assert _readiness(project, terrain_ready=True).action == "task"


def test_bore_only_has_no_terrain_dependency():
    project = _project({**pipe("bore", 0., 10.), "source_type": "顶管", "D": 1.})

    state = _readiness(project)

    assert state.action == "calculate" and state.ready_count == 1
    assert state.can_calculate and state.terrain_action is None


@pytest.mark.parametrize("live_ready", [False, True])
def test_live_bore_supersedes_archived_measurement_for_the_same_source_range(live_ready):
    live = {**pipe("live", 0., 10.), "source_type": "顶管", "D": 1., "source_identity": "source"}
    archived = {**pipe("archived", 0., 10.), "source_type": "顶管", "D": 1., "source_identity": "source"}
    (archived if live_ready else live).pop("D")
    project = _project(live)
    project["excluded"] = [trenchless_exclusion(archived, route_id="route")]

    state = _readiness(project)
    actual = trenchless_excavation_quantities(trenchless_exclusions(project))

    assert [row.row.asset_id for row in state.rows] == ["live"]
    assert state.ready_count == sum(row["status"] == "calculated" for row in actual["trenchless_excavation_rows"])
    assert state.action == ("calculate" if live_ready else "task")


@pytest.mark.parametrize("different_source", [False, True])
def test_bores_with_the_same_name_keep_distinct_source_identities_or_station_ranges(different_source):
    live = {**pipe("live", 0., 10.), "source_type": "顶管", "D": 1., "source_identity": "source", "name": "同名顶管"}
    start, end = (0., 10.) if different_source else (10., 20.)
    archived = {**pipe("archived", start, end), "source_type": "顶管", "D": 1., "name": "同名顶管",
                "source_identity": "other" if different_source else "source"}
    project = _project(live)
    project["excluded"] = [trenchless_exclusion(archived, route_id="route")]

    state = _readiness(project)

    assert {row.row.asset_id for row in state.rows} == {"live", "archived"}
    assert state.action == "calculate" and state.ready_count == 2
