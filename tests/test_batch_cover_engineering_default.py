"""Admission checks for the normal batch-cover entry, without caller overrides."""
from copy import deepcopy
import json
import math

import numpy as np
import pytest

from 土石方计算.models.terrain import TINModel
from 土石方计算.services.batch_cover_profiles import prepare_batch_cover_profiles
from 土石方计算.services.design_profiles import evaluate_profile, normalize_design_profile
from 土石方计算.services.finite_pipe_sections import pipe_top_envelope
from 土石方计算.services.network_alignment import NetworkAlignment
from 土石方计算.services.pipe_axis_continuity import (
    AXIS_ELEVATION_TOLERANCE, inspect_pipe_axis_continuity,
)


def ground_z(x, y, *, flat=False):
    return 20.0 if flat else 20.0 + .2 * max(0.0, x - 6.0) + .04 * y


def terrain(*, flat=False):
    xs = [-15., 0., 6., 10., 20., 35.]
    ys = [-20., 0., 10., 30.]
    points = np.array([[x, y, ground_z(x, y, flat=flat)] for y in ys for x in xs])
    faces = []
    for j in range(len(ys)-1):
        for i in range(len(xs)-1):
            a = j*len(xs)+i
            faces.extend([[a, a+1, a+1+len(xs)], [a, a+1+len(xs), a+len(xs)]])
    tin = TINModel(points, np.array(faces, dtype=int))
    tin.import_report = {"source_sha256": "synthetic-source", "terrain_mode": "combined"}
    return tin


def alignment(curved=False):
    elements = [{"kind": "line", "station_start": 0., "station_end": 6., "length": 6.,
                 "start_xy": [0., 0.], "end_xy": [6., 0.], "tangent_angle": 0.}]
    if curved:
        elements.append({"kind": "arc", "station_start": 6., "station_end": 14., "length": 8.,
                         "center_xy": [6., 10.], "radius": 10., "start_angle": -math.pi/2,
                         "sweep_angle": .8})
    else:
        elements.append({"kind": "line", "station_start": 6., "station_end": 14., "length": 8.,
                         "start_xy": [6., 0.], "end_xy": [14., 0.], "tangent_angle": 0.})
    return NetworkAlignment(elements, [], start_station=0.)


def inputs(*, curved=False, multi=False):
    route = alignment(curved)
    asset = {"asset_id": "pipe", "name": "cover-entry", "kind": "pipe", "source_type": "有压管道",
             "section_type": "circular_culvert", "enabled": True, "station_start": 0.,
             "station_end": route.end_station, "alignment": {"elevation_reference": "pipe_axis"},
             "section": {"inner_diameter": 1.1, "outer_diameter": 1.3,
                         "wall_thickness": .1, "material": "steel", "pipe_count": 1,
                         "pipe_spacing": 0.},
             "construction": {"burial_mode": "cover_depth", "cover_depth": 2.}}
    if multi:
        asset["section"]["pipe_count"] = 2
        asset["section"]["pipe_spacing"] = .5
    return {"networks": [{"route_id": "route", "alignment": route, "assets": [asset]}]}


def spy_generation(monkeypatch):
    import 土石方计算.services.design_profiles as profiles
    actual = profiles.generate_cover_profile
    calls = []
    def recording(*args, **kwargs):
        result = actual(*args, **kwargs)
        calls.append({"kwargs": deepcopy(kwargs), "preview": deepcopy(result)})
        return result
    monkeypatch.setattr(profiles, "generate_cover_profile", recording)
    return calls


@pytest.mark.parametrize("multi", [False, True], ids=["engineering", "exact"])
def test_cancel_inside_single_asset_cover_generation_leaves_original_design(monkeypatch, multi):
    from 土石方计算.core.tin_interpolator import TINInterpolator

    source = inputs(multi=multi)
    before = deepcopy(source["networks"][0]["assets"])
    cancelled = False
    original = TINInterpolator.section_line

    def cancel_after_first_cut(self, *args, **kwargs):
        nonlocal cancelled
        line = original(self, *args, **kwargs)
        cancelled = True
        return line

    monkeypatch.setattr(TINInterpolator, "section_line", cancel_after_first_cut)
    with pytest.raises(InterruptedError, match="取消"):
        prepare_batch_cover_profiles(terrain(), source, cancelled=lambda: cancelled, raise_on_error=False)
    assert source["networks"][0]["assets"] == before


def test_generated_cover_retains_general_section_binding_after_bulk_parameters():
    from 土石方计算.services.default_section_schemes import ensure_default_section_schemes
    from 土石方计算.services.section_scheme_bindings import validate_section_scheme_bindings

    source = inputs()
    asset = source["networks"][0]["assets"][0]
    asset["construction"].update(burial_mode="actual_axis", axis_confirmed=False)
    fields = {"construction.burial_mode": "actual_axis", "construction.axis_confirmed": False}
    asset["drawing_user_overrides"] = fields
    asset["parameter_sources"] = {path: "用户覆盖：批量施工参数设置" for path in fields}
    bound, defaults = ensure_default_section_schemes(source)
    assert defaults["changed"]
    assert validate_section_scheme_bindings(bound)["valid"]
    assert bound["section_scheme_bindings"][0]["overrides"]["construction.burial_mode"] == "actual_axis"

    prepared, report = prepare_batch_cover_profiles(terrain(flat=True), bound, cover_depth=None)

    assert report["valid"] and report["completed_count"] == 1
    updated = prepared["networks"][0]["assets"][0]
    assert updated["construction"]["burial_mode"] == "cover_depth"
    assert updated["construction"]["axis_confirmed"]
    assert validate_section_scheme_bindings(prepared)["valid"]
    assert prepared["section_scheme_bindings"] == bound["section_scheme_bindings"]
    updated["construction"]["bedding_thickness"] = 8.
    assert not validate_section_scheme_bindings(prepared)["valid"]


def test_imported_profile_supersedes_historical_cover_overrides_on_scheme_replay():
    from 土石方计算.services.default_section_schemes import ensure_default_section_schemes
    from 土石方计算.services.design_profiles import normalize_design_profile
    from 土石方计算.services.imported_design_profiles import apply_asset_profile
    from 土石方计算.services.section_scheme_bindings import apply_section_scheme,validate_section_scheme_bindings

    source = inputs()
    asset = source["networks"][0]["assets"][0]
    asset.update(drawing_user_overrides={"construction.burial_mode":"cover_depth"},
                 parameter_sources={"construction.burial_mode":"用户覆盖：施工参数编辑"})
    bound, _ = ensure_default_section_schemes(source)
    selected = bound["networks"][0]["assets"][0]
    record = bound["section_scheme_bindings"][0]
    profile = normalize_design_profile([(0.,13.),(14.,12.)],reference="pipe_axis")
    apply_asset_profile(selected,profile,{"path":"设计管轴.dxf"})
    assert validate_section_scheme_bindings(bound)["valid"]
    replayed = apply_section_scheme(bound,route_id="route",asset_id=record["asset_id"],
        scheme=record["scheme_snapshot"],station_start=0.,station_end=14.)
    part = replayed["networks"][0]["assets"][0]
    assert part["construction"]["burial_mode"]=="actual_axis"
    assert part["design_profile"]==profile and validate_section_scheme_bindings(replayed)["valid"]


def actual_min_cover(prepared):
    network = prepared["networks"][0]
    route = network["alignment"]
    asset = network["assets"][0]
    profile = asset["design_profile"]
    positions = sorted(set(np.linspace(0., route.end_station, 281).tolist()
                           + route.primitive_break_stations
                           + [e[k] for e in profile["elements"] for k in ("station_start", "station_end")]))
    minimum = math.inf
    for s in positions:
        sides = ["right"] if s == 0. else ["left"] if s == route.end_station else ["left", "right"]
        for side in sides:
            element = next(e for e in route.elements if
                           (e["station_start"] <= s < e["station_end"] if side == "right"
                            else e["station_start"] < s <= e["station_end"]))
            curvature = math.copysign(1./element["radius"], element["sweep_angle"]) if element["kind"] == "arc" else 0.
            z, slope = evaluate_profile(profile, s, side)
            height, offset = pipe_top_envelope(.65, 0., curvature, slope)
            x, y = route.get_xy_at_station(s)
            theta = route.get_tangent_angle_at_station(s)
            x += offset*math.sin(theta)
            y -= offset*math.cos(theta)
            minimum = min(minimum, ground_z(x, y)-z-height)
    return minimum


@pytest.mark.parametrize("curved", [False, True], ids=["grade-break", "R10-crown-offset"])
def test_default_single_pipe_uses_continuous_engineering_axis_and_two_metre_control(monkeypatch, tmp_path, curved):
    source = inputs(curved=curved)
    before_asset = deepcopy(source["networks"][0]["assets"][0])
    calls = spy_generation(monkeypatch)
    # No sample_step or generation_options: exercise the ordinary formal entry.
    prepared, report = prepare_batch_cover_profiles(terrain(), source, cover_depth=2.)
    assert report["valid"] and report["completed_count"] == 1
    call, = calls
    assert call["kwargs"]["sampling_policy"] == "engineering"
    assert call["kwargs"]["sample_step"] <= 2.
    asset = prepared["networks"][0]["assets"][0]
    assert asset["design_profile"]["reference"] == "pipe_axis"
    assert asset["cover_generation_options"]
    assert asset["cover_actual_cover_summary"]
    assert max(e["station_end"]-e["station_start"] for e in asset["design_profile"]["elements"]) <= 2.+1e-7
    assert inspect_pipe_axis_continuity(prepared)["valid"]
    actual_cover = actual_min_cover(prepared)
    assert actual_cover >= 2.-1e-7
    assert source["networks"][0]["assets"][0] == before_asset
    # Saved generation metadata must keep an unchanged second normal call pending-free.
    prepared_again, report_again = prepare_batch_cover_profiles(terrain(), prepared, cover_depth=2.)
    assert report_again["completed_count"] == 0 and report_again["selected_count"] == 0
    assert len(calls) == 1
    assert prepared_again["networks"][0]["assets"][0] == asset
    evidence = {"case": "R10" if curved else "grade-break", "sampling_policy": call["preview"]["sampling_policy"],
                "effective_control_step_m": call["kwargs"]["sample_step"],
                "minimum_checked_cover_m": call["preview"]["minimum_checked_cover"],
                "independent_dense_actual_crown_minimum_cover_m": actual_cover,
                "axis_continuity_tolerance_m": AXIS_ELEVATION_TOLERANCE, "batch_report": report}
    (tmp_path/"cover_admission_evidence.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")


def test_twenty_metre_quantity_settings_are_not_replaced_by_two_metre_axis_controls(monkeypatch):
    source = inputs(curved=True)
    source["accuracy"] = {"sampling_mode": "fixed", "profile_step": 20.,
                          "max_refinements": 0, "overlap_policy": "independent_sections"}
    before = deepcopy(source["accuracy"])
    calls = spy_generation(monkeypatch)
    prepared, report = prepare_batch_cover_profiles(terrain(), source, cover_depth=2., sample_step=20.)
    assert report["valid"]
    call, = calls
    assert call["kwargs"]["sampling_policy"] == "engineering"
    assert call["kwargs"]["sample_step"] <= 2.
    assert prepared["accuracy"] == source["accuracy"] == before
    assert inspect_pipe_axis_continuity(prepared)["valid"]
    assert actual_min_cover(prepared) >= 2.-1e-7


def test_default_multi_pipe_keeps_existing_exact_path(monkeypatch):
    calls = spy_generation(monkeypatch)
    prepared, report = prepare_batch_cover_profiles(terrain(flat=True), inputs(multi=True), cover_depth=2.)
    assert report["valid"]
    call, = calls
    assert call["kwargs"].get("sampling_policy", "exact") == "exact"
    assert prepared["networks"][0]["assets"][0]["design_profile"]["reference"] == "common_outer_bottom"


@pytest.mark.parametrize("profile_end", [13., 14.], ids=["coverage-pending", "complete"])
def test_actual_design_profile_is_preserved_without_generation(monkeypatch, profile_end):
    source = inputs()
    asset = source["networks"][0]["assets"][0]
    asset["construction"]["burial_mode"] = "actual_design"
    asset["design_profile"] = normalize_design_profile([(0., 10.), (profile_end, 10.)], reference="pipe_axis")
    before = deepcopy(asset)
    def forbidden(*args, **kwargs):
        raise AssertionError("existing actual design must not enter cover generation")
    monkeypatch.setattr("土石方计算.services.design_profiles.generate_cover_profile", forbidden)
    prepared, report = prepare_batch_cover_profiles(terrain(), source, cover_depth=2.)
    assert report["valid"] and report["completed_count"] == 0 and report["selected_count"] == 0
    assert prepared["networks"][0]["assets"][0] == before
    assert source["networks"][0]["assets"][0] == before
    assert "实际设计纵断面" in report["skipped"][0]["reason"]


def test_global_millimetre_guard_still_rejects_legacy_common_bottom_jump():
    source = inputs()
    asset = source["networks"][0]["assets"][0]
    asset["design_profile"] = normalize_design_profile([(0., 10.), (6., 10.), (14., 11.6)], reference="common_outer_bottom")
    report = inspect_pipe_axis_continuity(source)
    assert AXIS_ELEVATION_TOLERANCE == 1e-3
    assert not report["valid"]
    assert any(d["code"] == "pipe_axis_transition_undefined" and abs(d["axis_jump"]) > .01
               for d in report["diagnostics"])
