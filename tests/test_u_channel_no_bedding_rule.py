"""Permanent U-channel bedding rule at geometry and saved-project boundaries."""
from copy import deepcopy

from 土石方计算.services.construction_rules import normalize_construction_inputs
from 土石方计算.services.section_geometry import section_structure, add_foundation_materials
from 土石方计算.services.construction_templates import build_construction_section
from app_渠系计算前端.earthwork.project_state import normalize_earthwork_payload


def mapeng_u_asset():
    return {"asset_id": "mapeng-u", "section_type": "u_channel", "kind": "open_channel",
            "workbench_geometry": True,
            "section": {"inner_radius": .5, "inner_height": 1.5, "u_arc_angle_degrees": 152.,
                        "u_side_angle_degrees": 14., "wall_thickness": .2, "base_thickness": .2},
            "construction": {"bedding_thickness": .15, "bedding_extension": .2,
                "working_space_left": .5, "working_space_right": .5,
                "excavation_slope_left": .5, "excavation_slope_right": .5,
                "target_mode": "restore_terrain"},
            "original_fields": {"source": "马鹏152度底弧、14度侧墙"}}


def test_nonzero_legacy_bedding_cannot_lower_u_trench_or_add_material():
    asset = mapeng_u_asset()
    structure = section_structure(asset)
    lining = structure["materials"]["concrete"]
    result = add_foundation_materials(structure, asset["construction"])
    assert result["materials"]["bedding"].is_empty
    assert result["materials"]["concrete"].equals(lining)
    assert result["occupancy"].equals(result["outer"])
    legacy = build_construction_section(asset, station=0, origin=[0, 0, 10], tangent=[1, 0, 0],
        settings={"base_z": -20, "clip_top_z": 20, "arc_segments": 64})
    assert legacy["measured"] == []
    assert min(p[1] for p in legacy["excavation"][0]) == min(p[1] for p in legacy["permanent"][0])
    other = deepcopy(asset)
    other.update(section_type="rectangular_channel")
    other["section"].update(inner_width=2.)
    rectangular = add_foundation_materials(section_structure(other), other["construction"])
    assert rectangular["materials"]["bedding"].area > 0


def test_old_u_inputs_migrate_without_changing_lining_sources_or_other_bedding():
    asset = mapeng_u_asset()
    asset["geometry_sections"] = [{"old_bedding": True}]
    other = deepcopy(asset)
    other.update(asset_id="rectangular", section_type="rectangular_channel")
    old_asset, old_other = deepcopy(asset), deepcopy(other)
    collection = {"networks": [{"assets": [asset, other]}]}
    changes = normalize_construction_inputs(collection)
    assert len(changes) == 1 and changes[0]["requires_recalculation"]
    assert changes[0]["prepared_geometry_invalidated"]
    assert asset["construction"]["bedding_thickness"] == asset["construction"]["bedding_extension"] == 0
    assert asset["section"] == old_asset["section"]
    assert asset["original_fields"] == old_asset["original_fields"]
    assert asset["geometry_sections"] == [] and other == old_other
    assert normalize_construction_inputs(collection) == []
    reopened = normalize_earthwork_payload({"schema_version": "1.0", "assets": [old_asset],
                                            "valid_result": True, "last_result": {"status": "READY"}})
    assert reopened["valid_result"] is False
    assert reopened["last_result"]["status"] == "READY"
    assert reopened["construction_rule_migrations"][0]["code"] == "u_channel_no_bedding_v1"
