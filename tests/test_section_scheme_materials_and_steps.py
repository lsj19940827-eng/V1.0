"""Independent hand calculations for material volumes and explicit stepped floors."""
from copy import deepcopy
import math

import pytest

from 土石方计算.services.contracts import ConstructionInputError
from 土石方计算.services.section_geometry import (
    section_structure, add_foundation_materials, construction_floor_steps, construction_on_ground,
)
from 土石方计算.services.network_section_calculator import calculate_network_sections
from 土石方计算.services.section_scheme_bindings import apply_section_scheme


def test_nonconcrete_pipes_and_lining_keep_each_material_and_real_axis_volume():
    from test_fixed_spacing_sections import source, terrain
    from 土石方计算.services.default_section_schemes import default_section_scheme
    network = source(10.)
    network["network_id"] = "n"
    asset = network["assets"][0]
    asset.update(section_type="circular_siphon", kind="siphon")
    asset["section"] = {"pipes": [
        {"inner_diameter": 1., "wall_thickness": .1, "material": "steel", "material_grade": "Q355",
         "lining_thickness": .02, "lining_material": "hdpe", "lining_grade": "PE100"},
        {"inner_diameter": .8, "wall_thickness": .1, "material": "ductile_iron", "material_grade": "K9"},
        {"inner_diameter": .6, "wall_thickness": .1, "material": "concrete"}], "pipe_spacing": [.5, .5]}
    asset["profile_points"] = [{"station": 0., "elevation": 5.}, {"station": 10., "elevation": 6.}]
    data = apply_section_scheme({"networks": [network]}, route_id="n", asset_id="a",
        scheme=default_section_scheme(asset), station_start=0, station_end=10)
    result = calculate_network_sections(terrain(), data["networks"][0], sampling_mode="fixed",
        profile_step=10., overlap_policy="independent_sections")
    rows = {item["component_id"]: item for item in result.quantity_items}
    axis = math.hypot(10., 1.)
    for cid, material, grade, expected in (
            ("pipe_wall_1", "steel", "Q355", math.pi*(.62**2-.52**2)*axis),
            ("pipe_lining_1", "hdpe", "PE100", math.pi*(.52**2-.5**2)*axis),
            ("pipe_wall_2", "ductile_iron", "K9", math.pi*(.5**2-.4**2)*axis)):
        assert rows[cid]["material"] == material and rows[cid]["grade"] == grade
        assert rows[cid]["unit"] == "m3"
        assert rows[cid]["quantity"] == pytest.approx(expected)
    assert "pipe_wall_3" not in rows
    assert rows["concrete"]["quantity"] == pytest.approx(math.pi*(.4**2-.3**2)*axis)
    from 土石方计算.services.workbench_calculator import query_workbench_section
    query = query_workbench_section(terrain(),data,data["networks"][0]["assets"][0]["asset_id"],5.)
    for item in query["quantity_components"]:
        if item["component_id"] in {"pipe_wall_1","pipe_lining_1","pipe_wall_2","concrete"}:
            assert item["rate"]*10 == pytest.approx(rows[item["component_id"]]["quantity"])


def stepped_asset():
    from test_fixed_spacing_sections import source
    asset = source()["assets"][0]
    asset["construction"]["floor_steps"] = {
        "reference": "foundation_bottom", "points": [[-2., -.5], [0., -.5], [0., -1.], [2., -1.]]}
    return asset


def test_explicit_step_floor_uses_real_datum_and_exact_vertical_steps():
    asset = stepped_asset()
    structure = add_foundation_materials(section_structure(asset, elevation=0.), asset["construction"])
    base = structure["occupancy"].bounds[1]
    prepared = construction_on_ground(asset, structure, [(-30., 10.), (30., 10.)], bottom=-20., top=20.)
    assert prepared["floor_path"] == [(-2.,base-.5),(0.,base-.5),(0.,base-1.),(2.,base-1.)]
    cut = prepared["roles"]["excavation"].intersection(prepared["soil"])
    assert cut.area == pytest.approx(2*(10-base+.5)+2*(10-base+1.))


@pytest.mark.parametrize("points,message", [
    ([[-1.,0.],[-2.,-1.],[2.,-1.]], "非递减"),
    ([[-2.,0.],[0.,0.],[0.,-1.],[0.,.5],[2.,.5]], "自交"),
    ([[-2.,0.],[float("nan"),0.],[2.,0.]], "有限"),
    ([[-1.,0.],[1.,0.]], "完整覆盖"),
    ([[-2.,1.],[2.,1.]], "切入"),
])
def test_bad_step_floor_is_rejected_without_guessing(points,message):
    asset = stepped_asset()
    asset["construction"]["floor_steps"]["points"] = points
    structure = add_foundation_materials(section_structure(asset),asset["construction"])
    with pytest.raises(ConstructionInputError,match=message):
        construction_on_ground(asset,structure,[(-30.,10.),(30.,10.)],bottom=-20.,top=20.)


def test_fixed_grid_step_floor_matches_same_actual_cross_sections():
    from test_fixed_spacing_sections import source, terrain
    network = source(20.)
    network["assets"][0]["construction"] = deepcopy(stepped_asset()["construction"])
    result = calculate_network_sections(terrain(),network,sampling_mode="fixed",profile_step=10.,
        overlap_policy="independent_sections")
    assert [row["station"] for row in result.sections] == [0.,10.,20.]
    # Foundation lowest point 7.7m. The explicitly entered floor is 7.2/6.7m.
    assert result.quantities["excavation_volume"] == pytest.approx(20*(2*2.8+2*3.3))


@pytest.mark.parametrize("section_type",["u_channel","rectangular_channel"])
def test_detached_retaining_wall_has_its_own_trench_and_restored_outer_ground(section_type):
    from test_channel_crown_excavation import channel, prepare
    from shapely.geometry import box
    asset=channel(section_type)
    baseline,prepared_base,state_base=prepare(asset)
    asset["section"]["retaining_wall_profile"]={"points":[[20.,-.5],[21.,-.5],[21.,.5],[20.,.5]],
        "reference":"inner_invert","material":"masonry","grade":"M7.5"}
    structure,prepared,state=prepare(asset)
    expected_trench=(1.+.7+.9)*5.5+(.5+1.)*5.5**2/2
    assert state.excavation.area-state_base.excavation.area==pytest.approx(expected_trench)
    assert structure["outer"].symmetric_difference(baseline["outer"]).area==0
    assert prepared["roles"]["excavation"].intersection(box(10.,-10.,11.,10.)).area==0
    assert prepared["target"].intersection(box(19.,-10.,22.,5.)).area==pytest.approx(45.)
    assert prepared["structure"]["component_regions"]["retaining_wall"]["geometry"].area==pytest.approx(1.)
    assert len(prepared["independent_excavation_floor_paths"])==2


def test_separate_wall_and_rectangular_channel_excavations_overlap_once_in_same_section():
    from test_channel_crown_excavation import channel, prepare
    asset=channel("rectangular_channel")
    asset["section"]["retaining_wall_profile"]={"points":[[4.,-.5],[5.,-.5],[5.,.5],[4.,.5]],
        "reference":"inner_invert","material":"masonry"}
    _,prepared,state=prepare(asset)
    channel_cut=2.8*5.1+(.5+1.)*5.1**2/2
    wall_cut=2.6*5.5+(.5+1.)*5.5**2/2
    # Main right slope x=1.6+z, wall left slope x=3.05-.5z;
    # their common upper triangle starts at z=1.45/1.5.
    overlap=(5.-1.45/1.5)*6.05/2
    assert state.excavation.area==pytest.approx(channel_cut+wall_cut-overlap)
    assert prepared["roles"]["measured"].area==pytest.approx(1.)
