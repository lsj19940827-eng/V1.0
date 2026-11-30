"""The generated footing pit excludes its own buried pier from fill exactly once."""
from copy import deepcopy

import numpy as np
import pytest

from tests.test_aqueduct_frame_generation import asset, alignment, layout
from 土石方计算.models.terrain import TINModel
from 土石方计算.services.aqueduct_frames import generate_aqueduct_frames
from 土石方计算.services.workbench_calculator import calculate_workbench


def flat_ground():
    return TINModel(np.array([[-10., -20., 6.], [50., -20., 6.], [50., 20., 6.], [-10., 20., 6.]]),
                    np.array([[0, 1, 2], [0, 2, 3]]))


@pytest.mark.parametrize("step", [20., 1.])
@pytest.mark.parametrize("grade", ["C25", ""])
def test_pit_cut_fill_and_foundation_concrete_match_independent_flat_geometry(step, grade):
    ground, route = flat_ground(), alignment()
    settings = layout(); settings.pop("foundation_top_offset_m")
    settings.update(stations=[110.], foundation_mode="weathering", weathering_foundation={
        "bearing_layer": "weak", "strong_top_depth_m": .8, "strong_bottom_depth_m": 3.,
        "weak_bottom_depth_m": 8., "embedment_m": .5, "foundation_thickness_m": 1.},
        foundation={"enabled": True, "length_m": 2., "width_m": 2., "material": "concrete", "grade": grade,
                    "pit_construction": {**{f"working_space_{side}": 0. for side in ("left", "right", "front", "back")},
                                         **{f"excavation_slope_{side}": 0. for side in ("left", "right", "front", "back")},
                                         "bedding_thickness": 0., "bedding_extension": 0.}})
    settings["columns"] = settings["columns"][:1]
    source_asset = asset()
    # The new pit has an explicit straight slope. A parent's unrelated staged
    # excavation must not override that choice or introduce a berm.
    source_asset["construction"]["excavation_stages_left"] = [{"height": 2., "ratio": 3., "berm_width": 1.}]
    generated = generate_aqueduct_frames(source_asset, ground, layout=settings, alignment=route)
    original = deepcopy(generated)
    _, payload = calculate_workbench(ground, {"networks": [{"network_id": "TEST", "alignment": route, "assets": [generated]}]},
                                     accuracy={"profile_step": step})
    assert generated == original
    pits = [row for row in payload["rows"] if row.get("generated_aqueduct_foundation")]
    assert len(pits) == 1
    pit = pits[0]
    # Flat terrain Z6; base Z2.5; footing top Z3.5. Cut=2*2*3.5.
    # Footing=2*2*1; buried pier=.4*.5*(6-3.5); fill=14-4-.5.
    assert pit["excavation_volume"] == pytest.approx(14.)
    assert pit["concrete_volume"] == pytest.approx(4.)
    assert pit["backfill_volume"] == pytest.approx(9.5)
    assert pit["embankment_volume"] == pytest.approx(0.)
    items = [row for row in payload["quantity_items"] if row["asset_id"] == pit["asset_id"] and row["component_id"] == "concrete"]
    assert len(items) == 1 and items[0]["quantity"] == pytest.approx(4.) and items[0]["grade"] == grade
    column = next(row for row in generated["section"]["discrete_components"] if row.get("generated_aqueduct_frame"))
    measured = next(row for row in payload["quantity_items"] if row["component_id"] == column["component_id"])
    assert measured["quantity"] == pytest.approx(1.2) and measured["grade"] == "C30"
    assert payload["inputs"]["accuracy"]["overlap_policy"] == "independent_sections"
