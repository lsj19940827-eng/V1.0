"""Actual-cut bedding includes both wedges without moving the trench floor."""
from copy import deepcopy
import math
import numpy as np
import pytest
from shapely.geometry import GeometryCollection,LineString,Polygon,box,shape

from 土石方计算.models.terrain import TINModel
from 土石方计算.services.network_alignment import build_ip_alignment
from 土石方计算.services.section_geometry import (
    section_structure,add_foundation_materials,construction_on_ground,structure_mapping,
    PIPE_BEDDING_EXCAVATION_RULE,
    _close_bedding_to_actual_excavation,
)
from 土石方计算.services.network_section_calculator import calculate_network_sections
from 土石方计算.services.workbench_calculator import query_workbench_section


def asset(diameter=.9,angle=120.,base=.2):
    return {"asset_id":"bedding-wedges","kind":"pipe","section_type":"circular_culvert","workbench_geometry":True,
        "station_start":0.,"station_end":20.,"section":{"earthwork_envelope_only":True,"outer_diameter":diameter},
        "design_profile":{"reference":"pipe_axis","elements":[{"kind":"line","station_start":0.,"station_end":20.,"z_start":100.,"slope":0.}]},
        "construction":{"target_mode":"restore_terrain","installation_mode":"buried","working_space_reference":"pipe_outer",
            "working_space_left":.8,"working_space_right":.8,"excavation_slope_left":1.,"excavation_slope_right":1.,
            "bedding_thickness":0.,"bedding_extension":0.,"pipe_seat":{"enabled":True,"material_role":"bedding",
                "bottom_width_mode":"trench_bottom","support_angle":angle,"base_thickness":base}}}


def prepare(a,slope=0.,ground=None):
    structure=add_foundation_materials(section_structure(a,elevation=100.,slope=slope,arc_segments=4096),a['construction'])
    state=construction_on_ground(a,structure,ground or [(-20.,105.),(20.,105.)],bottom=90.,top=110.)
    return structure,state


@pytest.mark.parametrize('diameter,slope,left,right',[(.9,0.,1.,1.),(.6,0.,1.,1.),(.9,.4,.5,2.)])
def test_default_trench_bottom_uses_actual_side_wedges_and_preserves_excavation(diameter,slope,left,right):
    a=asset(diameter);a['construction'].update(excavation_slope_left=left,excavation_slope_right=right)
    original,actual=prepare(a,slope)
    old=deepcopy(a);old['construction']['pipe_seat']['side_boundary_mode']='vertical'
    _,vertical=prepare(old,slope)
    bedding=actual['structure']['materials']['bedding'];previous=vertical['structure']['materials']['bedding']
    radius=diameter/2;vertical_radius=radius*math.hypot(1.,slope)
    height=.2+vertical_radius*(1-math.cos(math.pi/3))
    expected_increment=(left+right)/2*height**2
    assert bedding.area-previous.area==pytest.approx(expected_increment,abs=1e-9)
    assert bedding.bounds[0]==pytest.approx(-radius-.8-left*height)
    assert bedding.bounds[2]==pytest.approx(radius+.8+right*height)
    assert actual['floor_path']==vertical['floor_path']
    assert actual['roles']['excavation'].equals(vertical['roles']['excavation'])
    assert actual['roles']['measured'].equals(bedding)
    mapped=structure_mapping(actual['structure'])
    assert shape(mapped['materials']['bedding']).equals(bedding)
    assert mapped['bedding_side_boundary']['rule']==PIPE_BEDDING_EXCAVATION_RULE
    assert mapped['bedding_side_boundary']['resolved_from_actual_excavation'] is True
    # Actual-ground closure never mutates the unresolved input/template.
    assert 'bedding_side_boundary' not in original
    assert original['materials']['bedding'].equals(previous)


def test_staged_slopes_and_berms_determine_actual_bedding_edges():
    a=asset();a['construction'].update(
        excavation_stages_left=[{'height':.1,'slope':1.,'berm_width':.2},{'height':1.,'slope':2.}],
        excavation_stages_right=[{'height':.2,'slope':.5,'berm_width':.1},{'height':1.,'slope':1.5}])
    _,actual=prepare(a)
    old=deepcopy(a);old['construction']['pipe_seat']['side_boundary_mode']='vertical';_,vertical=prepare(old)
    height=.425
    # Independent integrals of each actual staged horizontal offset over H.
    left_area=.1**2/2+.3*(height-.1)+(height-.1)**2
    right_area=.5*.2**2/2+.2*(height-.2)+.75*(height-.2)**2
    bedding=actual['structure']['materials']['bedding']
    assert bedding.area-vertical['structure']['materials']['bedding'].area==pytest.approx(left_area+right_area,abs=1e-9)
    assert bedding.bounds[0]==pytest.approx(-1.25-.1-.2-2*(height-.1))
    assert bedding.bounds[2]==pytest.approx(1.25+.5*.2+.1+1.5*(height-.2))


def test_first_use_and_cached_sections_keep_their_own_ground_closure_and_preview():
    a=asset();alignment=build_ip_alignment([{'x':0.,'y':0.},{'x':20.,'y':0.}])
    low_ground=99.35+.425/2
    points=np.array([[x,y,low_ground+.2*x] for x,y in [(-5.,-20.),(25.,-20.),(25.,20.),(-5.,20.)]])
    tin=TINModel(points,np.array([[0,1,2],[0,2,3]]))
    result=calculate_network_sections(tin,{'alignment':alignment,'assets':[a]},sampling_mode='fixed',profile_step=10.,max_refinements=0)
    beds=[]
    for record in result.sections:
        elevation=min(99.775,low_ground+.2*record['station'])
        rise=elevation-99.35
        outer=shape(record['structure_geometry']['outer'])
        trapezoid=Polygon([(-1.25,99.35),(1.25,99.35),(1.25+rise,elevation),(-1.25-rise,elevation)])
        expected=trapezoid.difference(outer)
        bed=shape(record['structure_geometry']['materials']['bedding']);beds.append(bed)
        assert bed.symmetric_difference(expected).area<1e-9
        assert shape(record['construction_geometry']['measured']).equals(bed)
        assert record['structure_geometry']['bedding_side_boundary']['resolved_from_actual_excavation']
    assert beds[0].area<beds[1].area
    assert beds[1].equals(beds[2])
    # The desktop arbitrary-station preview uses this same checked API.
    preview=query_workbench_section(tin,{'networks':[{'alignment':alignment,'assets':[a]}]},a['asset_id'],10.)
    assert shape(preview['structure_geometry']['materials']['bedding']).equals(beds[1])
    assert shape(preview['construction_geometry']['measured']).equals(beds[1])


def test_concrete_trench_seat_does_not_acquire_new_bedding_default():
    a=asset();a['construction']['pipe_seat']['material_role']='concrete'
    structure,_=prepare(a)
    assert 'bedding_excavation_closure' not in structure
    assert structure['materials']['bedding'].is_empty
    assert structure['materials']['concrete'].area>0


@pytest.mark.parametrize('include_area,include_line',[(True,True),(False,True),(False,False)])
def test_bedding_closure_keeps_only_polygon_area_and_preserves_its_coordinates(include_area,include_line):
    outer=box(-2.,0.,-1.,1.)
    polygon=box(0.,0.,1.,1.)
    pieces=([polygon] if include_area else [])+([LineString([(2.,0.),(2.,1.)])] if include_line else [])
    excavation=GeometryCollection(pieces)
    structure={'outer':outer,'materials':{'concrete':Polygon()},'component_regions':{},
        'bedding_excavation_closure':{'rule':PIPE_BEDDING_EXCAVATION_RULE,'top_elevation':1.,
            'base_elevation':0.,'initial_bedding':Polygon(),'other_measured':GeometryCollection()}}
    result=_close_bedding_to_actual_excavation(structure,excavation,box(-5.,-5.,5.,5.))
    expected=polygon if include_area else Polygon()
    for key in ('measured',):
        actual=result[key]
        assert actual.geom_type=='Polygon'
        assert actual.area==expected.area
        assert actual.equals(expected)
        if include_area:assert set(actual.exterior.coords)==set(expected.exterior.coords)
    bedding=result['materials']['bedding']
    assert bedding.geom_type=='Polygon'
    assert bedding.area==expected.area
    assert bedding.equals(expected)
    if include_area:assert set(bedding.exterior.coords)==set(expected.exterior.coords)
    assert result['occupancy'].geom_type in {'Polygon','MultiPolygon'}
    assert result['occupancy'].area==outer.area+expected.area
