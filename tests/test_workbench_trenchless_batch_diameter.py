"""Read non-open-cut nominal diameters from the matched batch input rows."""

from copy import deepcopy

import pytest

from app_渠系计算前端.batch.schema import COL_BUILDING_NAME, COL_D, COL_SECTION_TYPE, COL_X, COL_Y, INPUT_HEADERS
from 土石方计算.adapters.workbench_sources import import_workbench_project, with_saved_batch_bore_diameters
from 土石方计算.services.earthwork_scope import (
    LEGACY_TRENCHLESS_EXCAVATION_RULE, trenchless_exclusion, trenchless_excavation_quantities,
)


def _batch_rows(values):
    rows = []
    for index, diameter in enumerate(values):
        row = [""] * len(INPUT_HEADERS)
        row[COL_BUILDING_NAME] = "陈家咀"
        row[COL_SECTION_TYPE] = "定向钻"
        row[COL_X], row[COL_Y] = 1000. + 10 * index, 500.
        row[COL_D] = diameter
        rows.append(row)
    return rows


def _nodes():
    return [
        {"profile_row_id": f"xlsx-row-{index + 3}", "name": "陈家咀", "structure_type": "定向钻",
         "x": 1000. + 10 * index, "y": 500., "station_MC": 10. + 10 * index,
         "section_params": {"D": .9}, "section": {"outer_diameter": 1.}}
        for index in range(2)
    ]


def _source(project, identity_prefix):
    record, = [item for item in import_workbench_project(project)["excluded"]
               if item.get("source_identity", "").startswith(identity_prefix)]
    return record["original_asset_snapshot"]


@pytest.mark.parametrize(("values", "nominal"), [((.7, "0.700"), .7), ((.7, ""), None), ((.7, .8), None)])
def test_batch_rows_take_priority_over_other_diameters(values, nominal):
    project = {"merged_panel": {"calculated_nodes": _nodes(),
                                "batch_panel_compat": {"input_rows": _batch_rows(values)}},
               "batch_panel": {"input_rows": _batch_rows([1.2, 1.2])}}
    original = deepcopy(project)

    source = _source(project, "water_profile:")
    assert source["source_nominal_diameter_m"] == nominal
    assert source["original_fields"]["records"][0]["section_params"]["D"] == .9
    assert project == original


def test_root_input_table_uses_saved_column_order_and_matches_shifted_row_ids_by_coordinates():
    nodes = _nodes()
    for index, node in enumerate(nodes):
        node["profile_row_id"] = f"existing-{index}"
    columns = [COL_D, COL_Y, COL_X, COL_BUILDING_NAME, COL_SECTION_TYPE]
    root_batch = {"input_header_order": [INPUT_HEADERS[col] for col in columns],
                  "input_rows": [[row[col] for col in columns] for row in _batch_rows([.75, .75])]}
    project = {"water_profile_panel": {"calculated_nodes": nodes}, "batch_panel": root_batch}

    assert _source(project, "water_profile:")["source_nominal_diameter_m"] == .75


@pytest.mark.parametrize("ambiguous", [True, False])
def test_input_row_identity_resolves_coincident_points_of_the_same_type_and_name(ambiguous):
    nodes = _nodes()
    rows = _batch_rows([.7, .7])
    overlapping = list(rows[0])
    overlapping[COL_D] = .8
    rows.append(overlapping)
    if ambiguous:
        nodes[0]["profile_row_id"] = "rebuilt-from-source"
    project = {"water_profile_panel": {"calculated_nodes": nodes}, "batch_panel": {"input_rows": rows}}

    assert _source(project, "water_profile:")["source_nominal_diameter_m"] == (None if ambiguous else .7)


@pytest.mark.parametrize("related", [True, False])
def test_specialist_uses_the_batch_only_when_its_own_source_span_matches(related):
    nodes = _nodes()
    points = [{"x": node["x"], "y": node["y"] + (0 if related else 100), "chainage": node["station_MC"]}
              for node in nodes]
    project = {
        "merged_panel": {"calculated_nodes": nodes, "batch_panel_compat": {"input_rows": _batch_rows([.7, .7])}},
        "pressure_pipe_manager_data": {"pipes": {"bore": {
            "name": "陈家咀", "structure_type": "定向钻", "start_mc": 10., "end_mc": 20.,
            "ip_points": points, "D": .9, "outer_diameter": 1.,
        }}},
    }

    source = _source(project, "pressure:")
    assert source["D"] == .9
    if related:
        assert source["source_nominal_diameter_m"] == .7
    else:
        assert "source_nominal_diameter_m" not in source


def test_legacy_without_batch_keeps_original_diameter_for_compatibility():
    project = {"merged_panel": {"calculated_nodes": _nodes()}}

    assert "source_nominal_diameter_m" not in _source(project, "water_profile:")


def _saved_project(record, *, table=(.7, .7), nodes=None):
    records = [record]
    return {
        "merged_panel": {"calculated_nodes": nodes or [],
                         "batch_panel_compat": {"input_rows": _batch_rows(table)}},
        "earthwork_panel": {
            "workbench_inputs": {"excluded": records},
            "last_result": {"input_hash": "old-calculation", "excluded_assets": records,
                            **trenchless_excavation_quantities(records, policy=LEGACY_TRENCHLESS_EXCAVATION_RULE)},
        },
    }


@pytest.mark.parametrize(("table", "nominal"), [((.7, .7), .7), ((.7, .8), None), ((.7, ""), None)])
def test_saved_batch_binding_updates_only_archived_editable_inputs(table, nominal):
    record = trenchless_exclusion({
        "name": "陈家咀", "source_identity": "water_profile:xlsx-row-3", "source_type": "定向钻",
        "station_start": 10., "station_end": 20., "original_fields": {"records": _nodes()},
        "section": {"outer_diameter": 1.},
    }, route_id="water_profile")
    record["plan_elements"] = [{"kind": "line", "start_xy": [1000., 500.], "end_xy": [1010., 500.]}]
    project = _saved_project(record, table=table)
    original = deepcopy(project)

    adopted = with_saved_batch_bore_diameters(project)
    earthwork = adopted["earthwork_panel"]
    saved = project["earthwork_panel"]["last_result"]
    inputs = earthwork["workbench_inputs"]
    current, = inputs["excluded"]
    assert earthwork["last_result"] is saved
    assert current["original_asset_snapshot"]["source_nominal_diameter_m"] == nominal
    assert current["plan_elements"] is record["plan_elements"]
    assert current["original_asset_snapshot"]["section"] is record["original_asset_snapshot"]["section"]
    assert project == original
    assert with_saved_batch_bore_diameters(adopted) is adopted


def test_equal_saved_nominal_does_not_change_input_equality():
    nodes = _nodes()
    for node in nodes:
        node["section_params"]["D"] = .7
    record = trenchless_exclusion({
        "source_identity": "water_profile:xlsx-row-3", "source_type": "定向钻",
        "station_start": 10., "station_end": 20., "original_fields": {"records": nodes},
    })
    project = _saved_project(record)

    assert with_saved_batch_bore_diameters(project) is project


@pytest.mark.parametrize("related", [True, False])
def test_saved_specialist_diameter_requires_linked_plan_and_station(related):
    nodes = _nodes()
    points = [{"x": node["x"], "y": node["y"] + (0 if related else 100)}
              for node in nodes]
    record = trenchless_exclusion({
        "name": "陈家咀", "source_identity": "pressure:bore", "source_type": "定向钻",
        "station_start": 10., "station_end": 20., "start_mc": 10., "end_mc": 20.,
        "ip_points": points, "D": .9,
    }, route_id="pressure_route:route")
    project = _saved_project(record, nodes=nodes)

    adopted = with_saved_batch_bore_diameters(project)
    if related:
        archive, = adopted["earthwork_panel"]["workbench_inputs"]["excluded"]
        assert archive["original_asset_snapshot"]["source_nominal_diameter_m"] == .7
    else:
        assert adopted is project
