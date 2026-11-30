"""Hand-checkable analytic projections for section-only quantity integration."""
import math
import numpy as np
import pytest
from shapely.geometry import LineString

from 土石方计算.services.network_alignment import NetworkAlignment
from 土石方计算.services.network_section_projection import Catalog


def arc_catalog(sweep=math.pi/2,width=(-6.,2.)):
    radius=4.;length=radius*abs(sweep)
    e={'kind':'arc','station_start':0.,'station_end':length,'length':length,
       'center_xy':[100.,200.],'radius':radius,'start_angle':0.,'sweep_angle':sweep,
       'start_xy':[104.,200.],'end_xy':[100.+radius*math.cos(sweep),200.+radius*math.sin(sweep)]}
    alignment=NetworkAlignment([e],[])
    assets=[{'asset_id':'a','station_start':0.,'station_end':length}]
    return Catalog(alignment,assets,[100.,200.],{'a':width})


def test_line_right_offset_round_trip_and_query():
    e={'kind':'line','station_start':0.,'station_end':10.,'length':10.,
       'start_xy':[100.,200.],'end_xy':[110.,200.],'tangent_angle':0.}
    cat=Catalog(NetworkAlignment([e],[]),[{'asset_id':'a','station_start':0.,'station_end':10.}],
                [100.,200.],{'a':3.})
    assert cat.query(LineString([[5.,-5.],[5.,5.]]))==[0]
    record=cat.preimages([5.,-2.])[0]
    assert record['station']==pytest.approx(5.)
    assert record['offset']==pytest.approx(2.)
    center,tangent,k=cat.center_tangent_curvature(0,5.)
    assert np.allclose(center+record['offset']*np.array([tangent[1],-tangent[0]]),[5.,-2.])
    assert k==0.


def test_ccw_arc_negative_radius_branch_is_not_lost():
    cat=arc_catalog()
    records=cat.preimages([-1.,-1.])
    assert len(records)==1
    row=records[0]
    assert row['branch']==-1
    assert row['station']==pytest.approx(math.pi)
    assert row['offset']==pytest.approx(-4.-math.sqrt(2))
    c,t,k=cat.center_tangent_curvature(0,row['station'])
    assert np.allclose(c+row['offset']*np.array([t[1],-t[0]]),[-1.,-1.])
    assert 1+k*row['offset']<0


def test_ccw_arc_positive_radius_branch():
    row=arc_catalog().preimages([1.,1.])[0]
    assert row['branch']==1
    assert row['offset']==pytest.approx(math.sqrt(2)-4.)
    assert row['station']==pytest.approx(math.pi)


def test_clockwise_arc_right_offset_and_negative_branch():
    cat=arc_catalog(-math.pi/2,(-2.,6.))
    row=cat.preimages([-1.,1.])[0]
    assert row['branch']==-1
    assert row['offset']==pytest.approx(4.+math.sqrt(2))
    c,t,k=cat.center_tangent_curvature(0,row['station'])
    assert k==pytest.approx(-.25)
    assert np.allclose(c+row['offset']*np.array([t[1],-t[0]]),[-1.,1.])


def test_long_arc_returns_both_preimages_for_same_XY():
    records=arc_catalog(3*math.pi/2).preimages([1.,1.])
    assert {row['branch'] for row in records}=={-1,1}
    assert len(records)==2
    assert sorted(row['station'] for row in records)==pytest.approx([math.pi,5*math.pi])


def test_one_sided_part_at_sharp_or_primitive_joint():
    elements=[{'kind':'line','station_start':float(i*10),'station_end':float((i+1)*10),'length':10.,
               'start_xy':[float(i*10),0.],'end_xy':[float((i+1)*10),0.],'tangent_angle':0.} for i in range(2)]
    cat=Catalog(NetworkAlignment(elements,[]),[{'asset_id':'a','station_start':0.,'station_end':20.}],
                [0.,0.],{'a':2.})
    assert cat.part_at('a',10.,'left')==0
    assert cat.part_at('a',10.,'right')==1


def test_normal_events_include_profile_caps_width_and_center():
    cat=arc_catalog()
    events=cat.normal_events([-10.,0.],[1.,0.],0.,20.,[0],{'a':[math.pi]})
    for expected in (0.,4.,8.,10.,12.,16.,20.):
        assert any(abs(v-expected)<1e-9 for v in events)


def test_center_is_explicit_measure_zero_singularity():
    rows=arc_catalog().preimages([0.,0.])
    assert len(rows)==1 and rows[0]['singular'] is True
    assert rows[0]['branch']==0 and rows[0]['offset']==-4.


def test_no_millimetre_threshold_discards_short_primitive():
    tiny=1e-9
    e={'kind':'line','station_start':0.,'station_end':tiny,'length':tiny,
       'start_xy':[0.,0.],'end_xy':[tiny,0.],'tangent_angle':0.}
    cat=Catalog(NetworkAlignment([e],[]),[{'asset_id':'a','station_start':0.,'station_end':tiny}],
                [0.,0.],{'a':1.})
    assert len(cat.parts)==1
    assert cat.preimages([tiny/2,.5])[0]['station']==pytest.approx(tiny/2,abs=1e-18)
