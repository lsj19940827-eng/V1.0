import pytest

from 土石方计算.services.aqueduct_substructure import calculate_pier, foundation_footprint
from 土石方计算.services.aqueduct_substructure_presets import default_layout, get_preset, resolve_preset


def compute(kind, terrain=None, **kwargs):
    base = dict.fromkeys(("minimum","maximum","center","front","back","edge_min"),100.)
    base.update(terrain or {})
    layout = default_layout()
    return calculate_pier(get_preset("YDS_"+kind),invert_elevation=112.,terrain=base,
                          geology=layout["geology"],top_interface=layout["top_interface"],**kwargs)


def test_flat_footprint_and_slope_outside_rock_control():
    flat = compute("S1_SPREAD")
    assert flat["foundation_bottom_elevation"] == 96.
    sloped = compute("S1_SPREAD",dict(front=102.,back=98.,minimum=97.,maximum=102.,
                                      edge_min=97.,outside=94.))
    assert sloped["foundation_bottom_elevation"] == 92.
    assert sloped["foundation_evidence"]["rule"] == "斜坡下坡侧水平覆岩"
    assert sloped["pit_floor_elevation"] == pytest.approx(91.9)
    assert len(sloped["foundation_evidence"]["controls"]) == 3
    with pytest.raises(ValueError, match="外延"):
        compute("S1_SPREAD",dict(front=102.,back=98.))


def test_drilling_is_clipped_to_each_pile_actual_ground_and_rounded_up():
    row = compute("DP_PILE",dict(pile_grounds=[98.4,99.7,101.2,102.]))
    for pile in row["piles"]:
        assert pile["length_m"] == pytest.approx(10.5)
        assert pile["socket_depth_m"] >= 4.
        assert sum(pile[k] for k in ("drill_soil","drill_strong","drill_weak")) == pytest.approx(
            min(pile["ground_elevation"],pile["top_elevation"])-pile["bottom_elevation"])
    assert row["piles"][0]["drill_soil"] < row["piles"][0]["length_m"]-row["piles"][0]["drill_strong"]-row["piles"][0]["drill_weak"]


def test_explicit_short_piles_and_conflicting_record_keep_measured_quantities():
    row = compute("SP_PILE",dict(pile_grounds=[100.,101.]),elevation_mode="explicit_height",
                  overrides={"frame_height_m":11.,"foundation_bottom_elevation":98.,"pile_length_m":7.})
    assert row["foundation_evidence"]["closure_error_m"] == 1.
    assert row["pile_length_m"] == 7
    assert any("弱风化" in warn for warn in row["warnings"])
    assert any("建基面" in warn for warn in row["warnings"])


def test_ground_offset_end_base_and_explicit_c15_underfill():
    row = compute("S2_SPREAD",elevation_mode="ground_offset",overrides={"ground_offset_m":-.5})
    assert row["foundation_top_elevation"] == 99.5
    end = compute("END_BASE",overrides={"foundation":{"underfill_enabled":True}})
    assert end["frame_height_m"] == 0. and end["quantities"]["columns"] == 0.
    assert end["quantities"]["underfill"] == pytest.approx((110.-98.)*6.)
    assert end["quantities"]["bearing_pad"] == 0.


def test_independent_foundations_use_each_footprint_and_all_associated_columns():
    changes = {"foundation":{"shared_across_columns":False,
                             "tiers":[{"width_y":1.4,"length_x":1.5,"thickness":.6}]}}
    template = resolve_preset(get_preset("YDS_S1_SPREAD"),changes)
    assert foundation_footprint(template) == (1.5,1.4)
    sites = [dict.fromkeys(("center","minimum","front","back","edge_min"),z) for z in (100.,99.)]
    row = compute("S1_SPREAD",dict(footprints=sites),overrides=changes)
    assert row["foundation_bottom_elevation"] == 95.
    assert [t["offset_y"] for t in row["foundation_tiers"]] == [-1.05,1.05]
    assert row["quantities"]["footing"] == pytest.approx(2*1.4*1.5*.6)
    assert row["quantities"]["bedding"] == pytest.approx(2*1.4*1.5*.1)
    assert len([e for e in row["occupancies"] if e["kind"]=="columns"]) == 2


def test_support_reserve_has_its_own_optional_actual_pad_quantity():
    preset,layout = get_preset("YDS_END_BASE"),default_layout()
    site = dict.fromkeys(("center","minimum","maximum","front","back","edge_min"),100.)
    interface = dict(layout["top_interface"],bearing_pad_include_in_concrete=True,bearing_height_m=.08)
    row = calculate_pier(preset,invert_elevation=104.,terrain=site,geology=layout["geology"],top_interface=interface)
    assert row["quantities"]["total_net"] == 6.
    assert row["quantities"]["bearing_count"] == 2
    assert row["quantities"]["bearing_pad"] == pytest.approx(2*.4*.4*.12)
    assert len([p for p in row["contours"]["front"] if p["kind"]=="bearing"]) == 2


def test_digging_and_drilling_draw_their_actual_distinct_boundaries():
    preset, layout = get_preset("YDS_DP_PILE"), default_layout()
    geology = dict(layout["geology"],overburden_thickness_m=.8,strong_top_depth_m=2.)
    site = dict.fromkeys(("center","minimum","maximum","front","back","edge_min"),100.)
    site.update(view_profiles={v:[(-10.,100.),(10.,100.)] for v in ("front","side")},
                pile_grounds=[100.]*4)
    row = calculate_pier(preset,invert_elevation=117.,geology=geology,terrain=site,
                         pit_defaults=layout["pit_defaults"],top_interface=layout["top_interface"])
    shapes = row["contours"]["front"]
    for kind,z in (("bedrock_top",99.2),("strong_top",98.),("weak_top",94.)):
        line = next(s for s in shapes if s["kind"]==kind)
        assert [v for u,v in line["points"]] == pytest.approx([z]*len(line["points"]))
    # The pit changes from rock to soil at 99.2; the piles start at 98.6
    # and drill through 0.6 m of cover down to the 98 m strong-weathered top.
    assert any(abs(z-99.2)<1e-8 for s in shapes if s["kind"]=="excavation" for _,z in s["points"])
    assert [p["drill_soil"] for p in row["piles"]] == pytest.approx([.6]*4)
