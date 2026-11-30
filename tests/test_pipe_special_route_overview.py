"""All special types share one full pipe axis, including non-open-cut reaches."""
import pytest

from test_section_workbench_trenchless_scope import mixed_inputs, network, pipe
from 土石方计算.services.earthwork_scope import trenchless_exclusion
from 土石方计算.services.pipe_special_route_overview import pipe_special_route_overview
from 土石方计算.services.special_pipe_materials import list_special_material_groups


@pytest.mark.parametrize("precomputed", [False, True])
def test_whole_route_share_uses_bore_geometry_and_keeps_legacy_denominator_out_of_display(precomputed, monkeypatch):
    route, retained = mixed_inputs()
    for part in retained:
        part["name"] = "有压管道"
    retained[0]["design_profile"]["elements"][0]["slope"] = .75
    bore = route["assets"][1]
    bore["design_profile"] = {"reference": "pipe_axis", "elements": [{"kind": "line",
        "station_start": 10., "station_end": 20., "z_start": 8., "slope": .75}]}
    archived = trenchless_exclusion(bore, route_id=route["route_id"])
    route["assets"].remove(bore)
    inputs = {"networks": [route], "excluded": [archived]}
    selected = [(route["route_id"], part["asset_id"]) for part in retained]
    a, f = {"scheme_id": "A"}, {"scheme_id": "F"}
    records = [
        {"scheme": a, "mode": "station", "length": 5.},
        {"scheme": f, "mode": "ratio", "percent": 50., "length": 7.5},
        {"scheme": a, "mode": "length", "length": 2.5},
        {"scheme": f, "mode": "station", "length": 1., "soil_only": True},
    ]
    groups = list_special_material_groups(inputs, include_pipe_scopes=True) if precomputed else ()
    if precomputed:
        from 土石方计算.services import pipe_special_route_overview as model

        monkeypatch.setattr(model, "_axis_length", lambda *_: pytest.fail("expected existing axis length"))

    overview = pipe_special_route_overview(inputs, selected, records, material_groups=groups)

    assert (overview["station_start"], overview["station_end"]) == (0., 50.)
    assert overview["axis_length_m"] == pytest.approx(55.)
    assert overview["axis_basis"] == "plan_chainage_in_trenchless"
    assert overview["record_percentages"] == pytest.approx(tuple(value * 100 / 55 for value in (5., 7.5, 2.5, 1.)))
    assert overview["special_length_m"] == pytest.approx(15.)
    assert overview["special_percent"] == pytest.approx(15. * 100 / 55)
    assert [(row["scheme"], row["length_m"]) for row in overview["schemes"]] == [(a, 7.5), (f, 7.5)]
    assert overview["has_soil_only_records"]


def test_empty_route_reports_zero_and_missing_profile_withholds_affected_share():
    part = pipe("main", 0., 50.)
    inputs = {"networks": [network([part])]}
    selected = [("route", "main")]
    empty = pipe_special_route_overview(inputs, selected, [])
    assert empty["special_length_m"] == empty["special_percent"] == 0.
    assert not empty["schemes"]

    part["pipe_profile_choice"] = "pending_gap"
    scheme = {"scheme_id": "A"}
    pending = pipe_special_route_overview(inputs, selected, [{"scheme": scheme, "length": None}])
    assert pending["axis_length_m"] is None
    assert pending["special_length_m"] is None
    assert pending["record_percentages"] == (None,)
    assert pending["schemes"] == ({"scheme": scheme, "length_m": None, "percent": None},)


@pytest.mark.parametrize("profile_owner", ["record", "original_asset_snapshot"])
def test_old_nested_and_adopted_crossing_axis_use_same_length_in_calculation_and_route_preview(profile_owner):
    from app_渠系计算前端.earthwork.workbench_panel import SectionWorkbenchPanel
    from 土石方计算.services.earthwork_scope import trenchless_excavation_quantities
    from 土石方计算.services.design_profiles import normalize_design_profile
    route, retained = mixed_inputs()
    for part in retained:
        part["name"] = "有压管道"
    archived = trenchless_exclusion(route["assets"].pop(1), route_id=route["route_id"])
    owner = archived if profile_owner == "record" else archived["original_asset_snapshot"]
    owner["trenchless_route_profile"] = normalize_design_profile([(0., 20.), (50., 57.5)], reference="pipe_axis")
    inputs = {"networks": [route], "excluded": [archived]}
    keys = [(route["route_id"], part["asset_id"]) for part in retained]
    for groups in ((), list_special_material_groups(inputs, include_pipe_scopes=True)):
        info = pipe_special_route_overview(inputs, keys, [], material_groups=groups)
        assert info["axis_length_m"] == pytest.approx(52.5)
    row, = trenchless_excavation_quantities([archived])["trenchless_excavation_rows"]
    assert (row["length_m"], row["length_basis"]) == (12.5, "design_profile_spatial")
    (stations, heights), = SectionWorkbenchPanel._cover_bore_series([(archived, [(10., 20.)])])
    assert (stations[0], stations[-1], heights[0], heights[-1]) == pytest.approx((10., 20., 27.5, 35.))
