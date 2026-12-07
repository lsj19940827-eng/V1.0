"""5-3-119～121 模板与营顶山 Rhino 7 清单（451 件实体）的独立量值回归。"""
import math

import pytest

from 土石方计算.services.aqueduct_substructure import calculate_pier, pile_offsets
from 土石方计算.services.aqueduct_substructure_presets import default_layout, get_preset


# 营顶山渡槽_Rhino7_构件清单.json，按 02_支承结构、03_端部基础逐墩相加，剔除支座预留。
PIERS = [
    ("END_BASE", 0, 0, 6.000000000), ("S1_SPREAD",4.6,1,20.052109507),
    ("S1_SPREAD",9.5,3,22.762509504), ("S2_SPREAD",13.6,5,30.018426173),
    ("SP_PILE",13.1,4,32.078978487), ("DP_PILE",16.6,5,89.265798500),
    ("DP_PILE",18.1,6,91.893798501), ("DP_PILE",18.1,6,91.893798506),
    ("DP_PILE",16.7,5,89.346798510), ("SP_PILE",14.9,5,33.387278486),
    ("SP_PILE",14.,5,32.820278511), ("SP_PILE",13.5,5,32.505278516),
    ("SP_PILE",11.,4,30.755978497), ("S2_SPREAD",12.5,4,29.151126173),
    ("S1_SPREAD",6.5,2,21.143309507), ("END_BASE",0,0,6.000000000),
]
# Gross comes from the 16 Rhino groups. Each of the five ties intersects
# two R0.5 piles, with a 0.8 m chord and 1.0 m of common height.
RHINO_GROSS = math.fsum(volume for _, _, _, volume in PIERS)
RHINO_NET = RHINO_GROSS - 10 * (.5**2 * math.asin(.4/.5) - .4 * math.sqrt(.5**2-.4**2))


def pier(kind, height, **overrides):
    preset, layout = get_preset("YDS_"+kind), default_layout()
    terrain = dict.fromkeys(("center","minimum","maximum","front","back","edge_min"), 105.)
    terrain["pile_grounds"] = [105.]*len(pile_offsets(preset))
    return calculate_pier(preset, invert_elevation=120., terrain=terrain, geology=layout["geology"],
                          top_interface=layout["top_interface"], pit_defaults=layout["pit_defaults"],
                          elevation_mode="explicit_height",
                          overrides={"frame_height_m":height,"pile_length_m":13.,**overrides})


@pytest.mark.parametrize("kind,height,tiers,gross", PIERS)
def test_individual_rhino_pier(kind,height,tiers,gross):
    row = pier(kind,height)
    assert row["beam_tiers"] == row["rule_beam_tiers"] == tiers
    assert row["quantities"]["total_gross"] == pytest.approx(gross, rel=0, abs=1e-6)
    if tiers:
        assert 1 <= row["bottom_clearance_m"] < (3.6 if kind=="DP_PILE" else 3.35)
    assert all(row["contours"].values())


def test_whole_alignment_and_circular_segment_deduction():
    q = [pier(k,h)["quantities"] for k,h,_,_ in PIERS]
    assert sum(p["total_gross"] for p in q) == pytest.approx(RHINO_GROSS,abs=2e-6,rel=0)
    assert sum(p["total_net"] for p in q) == pytest.approx(RHINO_NET,abs=2e-6,rel=0)
    assert sum(p["bearing_count"] for p in q) == 32
    assert q[4]["tie_net"] == pytest.approx(.976352,abs=1e-6)
    assert q[4]["tie_gross"] == pytest.approx(1.20)
    assert q[4]["piles"]/2 == pytest.approx(10.210176,abs=1e-6)
    assert sum(p["bedding"] for p in q) == pytest.approx(8.957)


@pytest.mark.parametrize("kind,h,cap,one_y,one_x", [
    ("S1_SPREAD",4.6,1.850910,.179200,0.),("S2_SPREAD",13.6,1.886426,.174300,0.),
    ("DP_PILE",18.1,3.911094,.4815,.2250),
])
def test_real_component_solids(kind,h,cap,one_y,one_x):
    row = pier(kind,h)
    q = row["quantities"]
    assert q["cap"] == pytest.approx(cap,abs=1e-6)
    rows = row["preset"]["frame"]["rows_longitudinal"]
    assert q["beams_y"]/(rows*row["beam_tiers"]) == pytest.approx(one_y)
    assert q["beams_x"]/(2*row["beam_tiers"]) == pytest.approx(one_x)
    parts = row["occupancies"]
    assert len([p for p in parts if p["kind"]=="columns"]) == rows*2
    assert all(len(p["profile_points"])==8 for p in parts if p["kind"].startswith("beams"))


def test_parametric_cap_solid_uses_edited_dimensions():
    normal = pier("S2_SPREAD",13.6)
    taller = pier("S2_SPREAD",13.6,frame={"keeper_height":.65})
    assert taller["quantities"]["cap"] > normal["quantities"]["cap"]
    assert taller["contours"]["front"] != normal["contours"]["front"]
    plain = pier("S2_SPREAD",13.6,frame={"keeper_enabled":False})
    assert plain["quantities"]["cap"] < normal["quantities"]["cap"]


@pytest.mark.parametrize("kind,height", [("S1_SPREAD", 4.6), ("S2_SPREAD", 13.6), ("DP_PILE", 18.1)])
def test_cap_occupancy_integrates_to_its_solid_at_an_offset_footing(kind, height):
    from 土石方计算.services.aqueduct_substructure_pits import _cap_occupancy
    from 土石方计算.services.pit_sections import _associated_section, pit_material_events

    row = pier(kind, height)
    cap = _cap_occupancy(row, 1.3, -.9)
    asset = {"section": {}, "construction": {}, "associated_pier_occupancy": [cap]}
    cfg = {"extents": dict.fromkeys(("front", "back"), 1.), "grades": dict.fromkeys(("front", "back"), [])}
    events = sorted(x for x in pit_material_events(asset, cfg) if cap["local_start"] <= x <= cap["local_end"])
    volume = 0.
    for start, end in zip(events, events[1:]):
        areas = [_associated_section(cap, x).area for x in (start, (start+end)/2, end)]
        volume += (end-start) * (areas[0] + 4*areas[1] + areas[2]) / 6
    assert volume == pytest.approx(row["quantities"]["cap"], abs=1e-9, rel=0)
    centre = _associated_section(cap, -1.3)
    end = _associated_section(cap, cap["local_end"])
    ymin, _, ymax, _ = centre.bounds
    assert (ymin+ymax)/2 == pytest.approx(.9)
    if kind == "DP_PILE":
        assert end.equals(centre)
    else:
        assert 0 < end.area < centre.area


@pytest.mark.parametrize("kind,height", [("DP_PILE",18.1),("SP_PILE",13.1)])
def test_optional_bedding_excludes_intersecting_pile_shafts(kind,height):
    import math
    row = pier(kind,height,foundation={"bedding_thickness":.1})
    if kind == "DP_PILE":
        expected = (4.50*3.90-4*math.pi*.5**2)*.1
    else:
        # Both circular segments continue through the bedding below the tie.
        expected = row["quantities"]["tie_net"]*.1
    assert row["quantities"]["bedding"] == pytest.approx(expected)
