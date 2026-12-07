"""施工图实体、标准截面独立积分和逐段几何的回归检查。"""
import math

import pytest
from shapely.geometry import Polygon
from shapely.ops import unary_union

from 土石方计算.services.aqueduct_body import (
    AqueductBodySpan, BODY_TEMPLATES, body_section_outline, calculate_aqueduct_body,
)
from 土石方计算.services.aqueduct_body_takeoff import preview_body_range
from 土石方计算.services.contracts import ConstructionInputError


# 回归记录 default_SZ1、default_SZ3、default_DBS4 的 metadata.part_volumes_m3。
@pytest.mark.parametrize("code,span,volumes", [
    ("SZ1", 15, (19.3982339871, 2.5745500195, 0.2318220936, 0.420750, 22.6253561001)),
    ("SZ3", 12, (8.4857795563, 1.2519863748, 0.0833889627, 0.079200, 9.9003548938)),
    ("DBS4", 15, (10.6107660897, 1.2519863748, 0.0833889627, 0.079200, 12.0253414271)),
])
def test_span_takeoff_matches_rhino_solids(code, span, volumes):
    result = calculate_aqueduct_body(code, [span])
    keys = ("shell_m3", "ribs_m3", "haunches_m3", "ties_m3", "total_m3")
    assert [result[k] for k in keys] == pytest.approx(volumes, abs=0.00004)
    assert result["net_length"] == pytest.approx(span - 0.02)
    assert result["tie_count"] == 11
    if code == "SZ1":
        assert result["standard_area_m2"] == pytest.approx(1.2949421540788175, abs=1e-12)


@pytest.mark.parametrize("code,standard,tail,tail_volume", [
    ("SZ1", 15, 8, .2295), ("SZ3", 12, 6, .0432), ("DBS4", 15, 8, .0432),
])
def test_reference_pitch_preserves_standard_volume_and_adapts_to_tail(code, standard, tail, tail_volume):
    pitch = BODY_TEMPLATES[code]["reference_tie_pitch"]
    rows = calculate_aqueduct_body(code, [standard, tail], {"TieMode": 3, "TiePitch": pitch})["spans"]
    assert [r["tie_count"] for r in rows] == [11, 6]
    assert rows[0]["total_m3"] == pytest.approx(calculate_aqueduct_body(code, [standard])["total_m3"])
    assert rows[1]["ties_m3"] == pytest.approx(tail_volume)
    assert calculate_aqueduct_body(code, [tail])["tie_count"] == 11


def test_asymmetric_custom_span_matches_rhino_and_retains_independent_ends():
    changes = dict(R=1.5, Wall=0.2, SideLink=0, Wing_R=0.6, WalkIn_R=0.3,
                   WalkT_R=0.18, EndH1=1.5, EndH2=1.5, TieMode=3, TiePitch=1.8)
    result = calculate_aqueduct_body("SZ1", [18], changes)
    assert result["total_m3"] == pytest.approx(35.2985596898, abs=0.00004)
    assert result["tie_count"] == 10
    changes.update(EndLink=0, EndOn_2=0, HaunchL_2=0)
    span = AqueductBodySpan("SZ1", 18, changes)
    assert span.interval_quantities(9, 18)["ribs_m3"] == 0
    assert span.interval_quantities(0, 9)["ribs_m3"] > 0
    assert span.interval_quantities(9, 18)["haunches_m3"] == 0


def test_exact_piecewise_integrals_follow_cuts_and_boundaries():
    model = AqueductBodySpan("SZ1", 13.37, {"TieMode": 2, "TiePositions": "0.285，6.5；9.75"})
    assert model.cut_areas(model.start, "left")["shell"] == 0
    assert model.cut_areas(model.start, "right")["shell"] == model.standard_area_m2
    assert model.cut_areas(model.end, "right")["shell"] == 0
    edges = sorted({*model.break_offsets, 0.61, 0.65, 3.20, 12.81})
    sums = {key: 0 for key in ("shell", "ribs", "haunches", "ties")}
    for a, b in zip(edges, edges[1:]):
        integrals = model.interval_quantities(a, b)
        left = model.cut_areas(a, "right")
        mid = model.cut_areas((a + b)/2)
        right = model.cut_areas(b, "left")
        for k in sums:
            expected = (b-a)*(left[k]+4*mid[k]+right[k])/6
            assert integrals[k + "_m3"] == pytest.approx(expected, abs=1e-12)
            sums[k] += expected
    all_spans = calculate_aqueduct_body("SZ1", [13.37, 15], {"TieMode": 2, "TiePositions": [0.285, 6.5, 9.75]})
    for key, expected in sums.items():
        assert all_spans["spans"][0][key + "_m3"] == pytest.approx(expected)
    assert all_spans["tie_count"] == 6
    assert all_spans["total_m3"] == pytest.approx(sum(r["total_m3"] for r in all_spans["spans"]))


def test_cut_polygons_and_display_outline_use_exact_section_dimensions():
    model = AqueductBodySpan("SZ1", 15)
    for x in (0, 0.30, 0.63, 3.20, 14.8):
        geoms = model.cut(x, arc_segments=256)
        areas = model.cut_areas(x)
        for key, area in areas.items():
            assert geoms[key].is_valid
            assert geoms[key].area == pytest.approx(area, abs=0.00006)
        assert unary_union(list(geoms.values())).area == pytest.approx(sum(g.area for g in geoms.values()))
    coords = body_section_outline("SZ1", section="start_rib")
    assert Polygon(coords).equals(model.cut(0.10)["shell"].union(model.cut(0.10)["ribs"]))
    assert coords[0] == coords[-1]


def test_unthickened_shell_and_no_accessories_has_exact_annular_area():
    p = dict(BottomOn=0, TopBeamOn=0, EndOn=0, HaunchL=0, TieN=0)
    span = AqueductBodySpan("SZ1", 5, p)
    expected = math.pi*(1.35**2-1.2**2)/2 + 2*0.15*0.7
    assert span.standard_area_m2 == pytest.approx(expected, abs=1e-12)
    assert span.interval_quantities(0, 5)["total_m3"] == pytest.approx(expected*4.98)
    assert span.cut(2)["shell"].is_valid


@pytest.mark.parametrize("span,changes", [
    (float("inf"), {}), (1.0, {}), (15, {"R": float("nan")}),
    (15, {"EndBottom": 1.0}), (15, {"TieMode": 2, "TiePositions": "0.5,0.51"}),
    (15, {"TieH": 1.0}), (15, {"Joint": -0.3}),
])
def test_invalid_dimensions_report_error(span, changes):
    with pytest.raises(ValueError):
        AqueductBodySpan("SZ1", span, changes)


@pytest.mark.parametrize("changes,message", [
    ({"Straight": .4}, "顶梁总高（0.45 m）不能大于直段高（0.40 m）"),
    ({"SideLink": 0, "LipH1_R": .5003}, "右侧顶梁总高（0.7003 m）不能大于直段高（0.70 m）"),
    ({"Wing": .145}, "顶梁外挑总宽（0.145 m）不能小于槽壁厚（0.15 m）"),
    ({"SideLink": 0, "LipH1": -.001}, "左侧顶梁直边高（-0.001 m）须大于或等于 0 m"),
    ({"LipH2": -.01}, "顶梁斜边高（-0.01 m）须大于或等于 0 m"),
])
def test_beam_errors_name_the_failed_dimension_in_the_span_preview(changes, message):
    asset = {"section_type": "aqueduct_u", "station_start": 0., "station_end": 15., "section": {}}
    config = {"template_id": "SZ1", "spans": [15.], "station_start": 0., "station_end": 15.,
              "overrides": changes}
    with pytest.raises(ConstructionInputError) as exc:
        preview_body_range(asset, config)
    assert str(exc.value) == message


def test_beam_can_use_the_full_straight_height():
    assert body_section_outline("SZ1", {"LipH1": .1, "LipH2": .2, "Straight": .3})
