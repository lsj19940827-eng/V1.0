from copy import deepcopy

import pytest

from 土石方计算.services.aqueduct_substructure import beam_layout, calculate_pier
from 土石方计算.services.aqueduct_substructure_presets import (
    default_layout, get_preset, resolve_preset, save_custom_preset, select_preset,
)


def test_manual_beam_count_with_amber_advice_and_exact_level_quantity():
    layout = default_layout()
    pr = get_preset("YDS_DP_PILE")
    terrain = dict.fromkeys(("center","minimum","maximum","edge_min","front","back"), 98.)
    terrain["pile_grounds"] = [98.]*4
    row = calculate_pier(pr,invert_elevation=119.1,terrain=terrain,geology=layout["geology"],
                         top_interface=layout["top_interface"],elevation_mode="explicit_height",
                         overrides=dict(frame_height_m=18.1,beam_tiers=4,pile_length_m=13))
    assert row["warnings"] and (row["beam_tiers"],row["rule_beam_tiers"]) == (4,6)
    assert row["quantities"]["beams_y"] == pytest.approx(8*.4815)
    assert row["quantities"]["beams_x"] == pytest.approx(8*.225)


def test_discrete_threshold_at_first_level_and_impossible_manual_layer():
    f = get_preset("YDS_S1_SPREAD")["frame"]
    assert beam_layout(f,3.8499999)[0] == 0
    assert beam_layout(f,3.85)[0] == 1
    with pytest.raises(ValueError, match="加腋"):
        beam_layout(f,3.85,3)


def test_explicit_preset_changes_are_independent_and_project_scoped():
    original = get_preset("YDS_S1_SPREAD")
    changed = resolve_preset(original, {"frame":{"col_depth_x":.48}})
    changed.update(preset_id="custom-a",name="跨路单排架")
    entries = save_custom_preset({},changed)
    old = deepcopy(entries)
    loaded = get_preset("custom-a",entries)
    loaded["frame"]["col_depth_x"] = .41
    assert entries == old and original["frame"]["col_depth_x"] == .60
    assert entries["custom-a"]["frame"]["col_depth_x"] == .48
    rules = default_layout()["auto_selection_rules"]
    assert select_preset(10,2,rules) == "YDS_S1_SPREAD"
    assert select_preset(11,2,rules) == "YDS_S2_SPREAD"
    assert select_preset(11,5,rules) == "YDS_SP_PILE"
    assert select_preset(16,2,rules) == "YDS_DP_PILE"


def test_unusable_dimensions_are_rejected():
    p = get_preset("YDS_DP_PILE")
    with pytest.raises(ValueError,match="柱净距"):
        resolve_preset(p,{"frame":{"col_spacing_x":.40}})
    with pytest.raises(ValueError,match="桩径"):
        resolve_preset(p,{"foundation":{"pile_diameter":float("nan")}})


def test_trial_spread_outside_pit_opening_does_not_block_adopted_pile_cap():
    import numpy as np
    from tests.test_aqueduct_frame_generation import alignment, asset
    from 土石方计算.models.terrain import TINModel
    from 土石方计算.services.aqueduct_frames import generate_aqueduct_frames

    source = asset()
    source["profile_points"] = [dict(station=s,elevation=15.3) for s in (100.,140.)]
    ground = TINModel(np.array([[0.,-5.,0.],[40.,-5.,0.],[40.,5.,0.],[0.,5.,0.]]),
                      np.array([[0,1,2],[0,2,3]]))
    layout = default_layout()
    layout["stations"] = [120.]
    # Starting at H=14.3 selects a spread. Its bedrock constraint raises H
    # to 17.1, selecting the pile cap. Only the latter's opening fits the survey.
    for _ in range(2):
        source = generate_aqueduct_frames(source,ground,alignment=alignment(),layout=layout)
        row, = source["section"]["aqueduct_frame_layout"]["generated_snapshot"]["piers"]
        assert row["preset_id"]=="YDS_DP_PILE" and len(row["piles"])==4
        assert row["frame_height_m"] == pytest.approx(14.3)
        assert any("分档边界" in warning for warning in row["warnings"])
