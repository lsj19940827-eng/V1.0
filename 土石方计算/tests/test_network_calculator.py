"""全局三维去重、真圆弧离散、暗挖隧洞的手算体积回归。"""
from copy import deepcopy
import math

import numpy as np
import pytest

from 土石方计算.services.network_alignment import build_ip_alignment, NetworkAlignment
from 土石方计算.services.network_calculator import calculate_network, NetworkCalculationError, _sweep_regions, _union, _relative_regions
from 土石方计算.models.terrain import TINModel


def terrain(z=10, *, hole=False):
    points=np.array([[-30,-30,z],[60,-30,z],[60,60,z],[-30,60,z]],dtype=float)
    return TINModel(points,np.array([[0,1,2],[0,2,3]]))


def line():
    return build_ip_alignment([{'x':0,'y':0},{'x':10,'y':0}])


def asset(identifier='a',start=0,end=10,z=8,kind='rectangular_culvert'):
    return {'asset_id':identifier,'name':identifier,'station_start':start,'station_end':end,'section_type':kind,
            'section':{'inner_width':2.,'inner_height':1.,'wall_thickness':.2,'base_thickness':.2,
                       'roof_thickness':.2,'wall_height':.8,'arch_angle_degrees':180,
                       'foundation_width':3.,'foundation_height':1.},
            'construction':{'target_mode':'restore_terrain','working_space_left':.5,'working_space_right':.5,
                            'bedding_thickness':.1,'bedding_extension':.2,'excavation_slope_left':0.,
                            'excavation_slope_right':0.,'excavation_clearance':.3},
            'profile_points':[{'station':start,'elevation':z},{'station':end,'elevation':z}]}


def calculate(assets, alignment=None, **kwargs):
    return calculate_network(terrain(),{'alignment':alignment or line(),'assets':assets,'test_only':True},
                             profile_step=5,chord_tolerance=.03,absolute_tolerance=.005,
                             relative_tolerance=.001,max_refinements=3,**kwargs)


def test_original_tin_culvert_cut_and_backfill_match_hand_volume():
    result=calculate([asset()])
    # outer width2.4 + working spaces1 + bedding extensions.4 =3.8;
    # floor8-.2-.1=7.7; outer1.4*2.4=3.36; bedding2.8*.1=.28.
    assert result.quantities['excavation_volume']==pytest.approx(3.8*2.3*10,abs=1e-8)
    assert result.quantities['backfill_volume']==pytest.approx((3.8*2.3-3.36-.28)*10,abs=1e-8)
    assert result.quantities['embankment_volume']==0
    assert result.validation['global_overlap_resolved']
    assert len(result.convergence_history)>=2


def test_sloping_large_original_soil_retains_no_structure_and_matches_hand_integral():
    # 原土1.8亿m³，施工仅89.3m³；跨原TIN两三角面，不能以整土体积掩盖薄层误切。
    center=np.array([433000.,3040000.,2300.])
    xy=np.array([[-1000.,-1000.],[1000.,-1000.],[1000.,1000.],[-1000.,1000.]])
    points=np.column_stack((xy,100.+.01*xy[:,0]+.02*xy[:,1]))+center
    tin=TINModel(points,np.array([[0,1,2],[0,2,3]]))
    alignment=build_ip_alignment([{'x':center[0],'y':center[1]},
                                  {'x':center[0]+10,'y':center[1]}])
    a=asset(z=center[2]+98)
    result=calculate_network(tin,{'alignment':alignment,'assets':[a]},profile_step=5,
        chord_tolerance=.03,absolute_tolerance=.005,relative_tolerance=.001,max_refinements=3)
    # 横偏对称，平均地面2400.05、槽底2397.7；P=33.6，M=2.8。
    cut=3.8*(100.05-97.7)*10
    assert result.quantities['excavation_volume']==pytest.approx(cut,abs=1e-6)
    assert result.quantities['backfill_volume']==pytest.approx(cut-33.6-2.8,abs=1e-6)
    assert result.quantities['embankment_volume']==pytest.approx(0,abs=1e-8)
    for row in result.convergence_history:
        assert abs(row['excavation_conflict_volume_m3'])<1e-6
        assert abs(row['excavation_conflict_alternative_volume_m3'])<1e-6
        assert row['cut_void_backfill_partition_error_m3']<1e-6


def test_identical_and_partly_overlapping_structures_are_globally_deduplicated():
    original=calculate([asset()])
    result=calculate([asset('a'),asset('b',start=2,end=8)])
    for key in original.quantities:
        assert result.quantities[key]==pytest.approx(original.quantities[key],abs=1e-7)
    assert result.assets[1]['excavation_volume']==pytest.approx(0,abs=1e-8)
    assert result.assets[1]['backfill_volume']==pytest.approx(0,abs=1e-8)
    assert sum(a['total_fill_volume'] for a in result.assets)==pytest.approx(result.quantities['total_fill_volume'])


def test_open_channel_above_ground_has_fill_without_cut():
    a=asset(z=12,kind='rectangular_channel')
    a['construction'].update(target_mode='union_terrain',bank_top_width_left=.5,bank_top_width_right=.5,
                             bank_slope_left=1.,bank_slope_right=1.)
    result=calculate([a])
    assert result.quantities['excavation_volume']==pytest.approx(0,abs=1e-8)
    assert result.quantities['backfill_volume']==pytest.approx(0,abs=1e-8)
    assert result.quantities['embankment_volume']>0


def test_true_circular_arc_volume_uses_arc_length_and_converges():
    alignment=build_ip_alignment([{'x':0,'y':0},{'x':10,'y':0,'turn_radius':5},{'x':10,'y':10}])
    a=asset(end=alignment.end_station)
    result=calculate([a],alignment)
    expected=3.8*2.3*alignment.total_length
    assert result.quantities['excavation_volume']==pytest.approx(expected,rel=.002)
    assert alignment.total_length==pytest.approx(10+2.5*math.pi)


def test_tight_arc_wider_than_radius_is_split_and_union_removes_self_overlap():
    alignment=build_ip_alignment([{'x':0,'y':0},{'x':5,'y':0,'turn_radius':1},{'x':5,'y':5}])
    a=asset(end=alignment.end_station)
    result=calculate([a],alignment)
    assert result.validation['closed_manifold_solids']
    assert result.quantities['excavation_volume']>0
    assert result.quantities['excavation_volume']<3.8*2.3*alignment.total_length


def test_tunnel_excavation_does_not_open_surface_trench():
    a=asset(z=3,kind='arch_tunnel')
    result=calculate([a])
    bounds=result.solids['excavation'].bounding_box()
    assert bounds[5]+result.origin[2]<10
    assert result.quantities['excavation_volume']>result.quantities['backfill_volume']>0
    assert result.quantities['embankment_volume']==0


def test_uncovered_tunnel_crown_and_missing_terrain_are_not_zero_quantities():
    with pytest.raises(NetworkCalculationError,match='暗挖隧洞'):
        calculate([asset(z=9,kind='arch_tunnel')])
    with pytest.raises(NetworkCalculationError,match='缺测|有效地形'):
        calculate_network(terrain(),{'alignment':build_ip_alignment([{'x':0,'y':0},{'x':100,'y':0}]),
                                     'assets':[asset(end=100)]},profile_step=10)


@pytest.mark.parametrize('void_z,missing_cut',[(8.,True),(11.,False)])
def test_final_coverage_guard_rejects_real_unexcavated_void_but_not_air(void_z,missing_cut):
    from 土石方计算.services.network_calculator import _backend
    def inject_post_sweep_void(stage,state):
        if stage=='roles':
            # 模拟上游漏包施工空域：在真实原TIN内部、E范围外加入1m³。
            # 直接走完整calculate末端漏挖gate，不能靠前面二维检查代替。
            local=np.array([20.,0.,void_z])-state['origin']
            extra=_backend().Manifold.cube((1,1,1)).translate(tuple(local))
            state['roles']['open_air']=_union([state['roles']['open_air'],extra])
    if missing_cut:
        with pytest.raises(NetworkCalculationError,match='仍有应挖未挖') as caught:
            calculate([asset()],checkpoint=inject_post_sweep_void)
        assert caught.value.code=='insufficient_excavation'
    else:
        result=calculate([asset()],checkpoint=inject_post_sweep_void)
        assert result.quantities['excavation_volume']==pytest.approx(87.4,abs=1e-7)
        assert result.quantities['backfill_volume']==pytest.approx(51,abs=1e-7)
        assert result.validation['excavation_coverage_formulas']==[
            'G_intersection_(V_minus_E)','(G_minus_E)_intersection_V']


def test_cancellation_rejects_partial_results():
    with pytest.raises(NetworkCalculationError,match='取消'):
        calculate([asset()],cancelled=lambda:True)


def test_partial_overlap_allocation_is_disjoint_and_additive():
    result=calculate([asset('first',end=7),asset('second',start=3)])
    assert result.quantities['excavation_volume']==pytest.approx(87.4,abs=1e-7)
    assert result.assets[0]['excavation_volume']==pytest.approx(61.18,abs=1e-7)
    assert result.assets[1]['excavation_volume']==pytest.approx(26.22,abs=1e-7)
    assert result.assets[0]['backfill_volume']+result.assets[1]['backfill_volume']==pytest.approx(51,abs=1e-7)


def test_early_bank_target_does_not_take_another_structure_excavation():
    from 土石方计算.services.network_calculator import _allocate, _backend
    m=_backend()
    ground=m.Manifold.cube((10,4,10))
    e1=m.Manifold.cube((4,2,12));e2=e1.translate((6,0,0))
    target=m.Manifold.cube((10,4,12));empty=m.Manifold()
    cut=(e1+e2)^ground
    final={'excavation':cut,'backfill':cut,'embankment':target-ground}
    rows,residuals,checked=_allocate([asset('A',end=4),asset('B',start=6)],
        {'excavation':[e1,e2],'target':[target,empty]},final,.005,soil=ground,void=empty)
    # A的填坡目标虽覆盖B的开挖，开挖仍随各自E归属；总填坡只归A。
    assert [row['excavation_volume'] for row in rows]==pytest.approx([80,80],abs=1e-8)
    assert [row['backfill_volume'] for row in rows]==pytest.approx([80,80],abs=1e-8)
    assert [row['embankment_volume'] for row in rows]==pytest.approx([80,0],abs=1e-8)
    assert all(row['allocation_policy']=='role_station_order_first_owner' for row in rows)
    assert max(map(abs,residuals.values()))<1e-8
    assert checked['global_component_sums_verified']


def test_fill_keeps_disjoint_backfill_and_embankment_model_components():
    below=asset('buried',end=5,z=8)
    above=asset('bank',start=5,z=12,kind='rectangular_channel')
    above['construction'].update(target_mode='union_terrain',bank_top_width_left=.5,bank_top_width_right=.5,
                                 bank_slope_left=1.,bank_slope_right=1.)
    result=calculate([below,above])
    assert result.quantities['backfill_volume']>0 and result.quantities['embankment_volume']>0
    assert 'fill' not in result.solids
    assert result.quantities['total_fill_volume']==pytest.approx(
        result.solids['backfill'].volume()+result.solids['embankment'].volume(),abs=1e-8)
    assert abs((result.solids['backfill']^result.solids['embankment']).volume())<1e-8
    assert result.validation['total_fill_representation']=='sum_of_disjoint_backfill_and_embankment_solids'
    assert result.to_dict()['allocation_policy']=='role_station_order_first_owner'


def test_sharp_corner_caps_use_each_line_tangent_and_union_corner_overlap():
    alignment=build_ip_alignment([{'x':0,'y':0},{'x':10,'y':0,'turn_radius':0},{'x':10,'y':10}])
    result=calculate([asset(end=20)],alignment)
    # 两条长10宽3.8的垂直槽在直角处重合一个1.9×1.9方块，乘挖深2.3。
    assert result.quantities['excavation_volume']==pytest.approx((20*3.8-1.9**2)*2.3,abs=1e-6)


def test_first_daylight_clipping_does_not_excavate_far_hill_islands():
    ys=[-20,-10,-6,6,10,20]; zs=[10,20,10,10,20,10]
    points=np.array([[x,y,z] for x in [-1,11] for y,z in zip(ys,zs)],dtype=float)
    triangles=[]
    for i in range(5):
        triangles.extend([[i,i+1,6+i+1],[i,6+i+1,6+i]])
    tin=TINModel(points,np.array(triangles))
    a=asset()
    a['construction'].update(excavation_slope_left=.5,excavation_slope_right=.5)
    result=calculate_network(tin,{'alignment':line(),'assets':[a]},profile_step=5,
                             chord_tolerance=.03,absolute_tolerance=.005,relative_tolerance=.001)
    assert result.quantities['excavation_volume']==pytest.approx((3.8*2.3+.5*2.3**2)*10,abs=1e-6)


def test_terrain_hole_between_route_samples_cannot_be_silently_clipped():
    xs=[-1,4,6,11]; ys=[-5,-.2,.2,5]
    points=np.array([[x,y,10] for x in xs for y in ys],dtype=float)
    triangles=[]
    for i in range(3):
        for j in range(3):
            if i==1 and j==1:
                continue
            a=i*4+j
            triangles.extend([[a,a+4,a+5],[a,a+5,a+1]])
    with pytest.raises(NetworkCalculationError,match='孔洞|缺测'):
        calculate_network(TINModel(points,np.array(triangles)),{'alignment':line(),'assets':[asset()]},profile_step=10)


def test_sloped_sweep_across_curvature_center_has_no_quad_diagonal_volume_bias():
    from shapely.geometry import box
    alignment=build_ip_alignment([{'x':0,'y':0},{'x':20,'y':0,'turn_radius':10},{'x':20,'y':20}])
    arc=next(e for e in alignment.elements if e['kind']=='arc')
    solids=[]
    for i in range(48):
        s0=arc['station_start']+arc['length']*i/48
        s1=arc['station_start']+arc['length']*(i+1)/48
        solids.append(_sweep_regions({'excavation':box(-15,0,15,1)},s0,s1,5*i/48,5*(i+1)/48,
                                     alignment,np.zeros(3))['excavation'])
    actual=_union(solids).volume()
    # 两个径向扇区不相交。z随桩号平移不改变dV=|R+u|dθdu dz。
    independent=.5*((10+15)**2+(15-10)**2)*(math.pi/2)
    assert actual==pytest.approx(independent,rel=.001)


def test_short_arc_asset_must_converge_even_when_long_straight_global_total_passes():
    alignment=build_ip_alignment([{'x':0,'y':0},{'x':1000,'y':0,'turn_radius':5},{'x':1000,'y':20}])
    tin=TINModel(np.array([[-30,-30,10],[1030,-30,10],[1030,60,10],[-30,60,10.]]),
                 np.array([[0,1,2],[0,2,3]]))
    assets=[asset('long',end=995),asset('short',start=995,end=alignment.end_station)]
    result=calculate_network(tin,{'alignment':alignment,'assets':assets},profile_step=100,
                             chord_tolerance=.03,relative_tolerance=.0005,absolute_tolerance=.0001,max_refinements=4)
    assert result.convergence_history[1]['global_volume_converged']
    assert not result.convergence_history[1]['asset_volume_converged']
    assert result.convergence_history[-1]['asset_volume_converged']
    assert len(result.convergence_history)>2
    assert result.validation['asset_volume_converged']
    assert result.solids['occupancy'].volume()>0


def test_nanometre_profile_event_keeps_positive_volume_at_large_local_coordinates():
    alignment=build_ip_alignment([{'x':634000,'y':3480000},{'x':635000,'y':3480000}])
    s0=15.188853672597407
    s1=15.188853679064842
    regions=_relative_regions(asset(kind='arch_tunnel'),0,-20,20,52)
    result=_sweep_regions(regions,s0,s1,510,510,alignment,np.array([632000,3478000,500.]))
    volume=result['permanent'].volume()
    assert 0<volume<1e-6
    assert result['permanent'].status().name=='NoError'
    # 真事件起终点未舍入、未删段；移回世界坐标的体积保持为正。
    assert s1-s0==pytest.approx(6.467434587875687e-9,abs=1e-18)


def test_common_floor_nodes_avoid_artificial_sloped_arc_bedding_correction():
    alignment=build_ip_alignment([{'x':0,'y':0},{'x':10,'y':0,'turn_radius':5},{'x':10,'y':10}])
    a=asset(end=alignment.end_station,z=2)
    a['profile_points'][-1]['elevation']=8
    result=calculate([a],alignment)
    corrections=[h['hierarchy_correction_volume_m3'] for h in result.convergence_history]
    assert all(0 <= value < 1e-9 for value in corrections)
    assert result.validation['hierarchy_2d_containment_verified']
    assert result.validation['first_daylight_preserved']
    assert result.validation['hierarchy_correction_volume_m3']<1e-9


def test_actual_2d_occupancy_outside_excavation_is_not_hidden_by_hierarchy_union(monkeypatch):
    from shapely.affinity import translate
    from 土石方计算.services import network_calculator as core
    actual=core._relative_regions
    def wrong_envelope(*args,**kwargs):
        regions=actual(*args,**kwargs)
        regions['permanent']=translate(regions['permanent'],xoff=1)
        return regions
    monkeypatch.setattr(core,'_relative_regions',wrong_envelope)
    with pytest.raises(NetworkCalculationError,match='二维permanent超出'):
        calculate([asset()])


def test_hierarchy_measurement_uses_nested_positive_volumes_and_rejects_wrong_sign():
    from 土石方计算.services.network_calculator import _backend, _hierarchy_measurement
    m=_backend();raw=m.Manifold.cube((3,2,4));corrected=m.Manifold.cube((4,2,4))
    measured=_hierarchy_measurement({'excavation':corrected,'excavation_unadjusted':raw})
    assert measured['corrected_excavation_volume_m3']==pytest.approx(32,abs=1e-10)
    assert measured['unadjusted_excavation_volume_m3']==pytest.approx(24,abs=1e-10)
    assert measured['volume_delta_m3']==pytest.approx(8,abs=1e-10)
    assert measured['negative_volume_rejection_m3']==-1e-7
    assert corrected.volume()==pytest.approx(32) and raw.volume()==pytest.approx(24)
    with pytest.raises(NetworkCalculationError,match='层级修正体积差无效'):
        _hierarchy_measurement({'excavation':raw,'excavation_unadjusted':corrected})


def test_shared_profile_end_rings_use_identical_elevations_without_midpoint_roundtrip(monkeypatch):
    from collections import defaultdict
    from 土石方计算.services import network_calculator as core
    observed=defaultdict(set)
    actual=core._sweep_regions
    def capture(regions,s0,s1,z0,z1,*args,**kwargs):
        observed[s0].add(z0); observed[s1].add(z1)
        return actual(regions,s0,s1,z0,z1,*args,**kwargs)
    monkeypatch.setattr(core,'_sweep_regions',capture)
    alignment=build_ip_alignment([{'x':0,'y':0},{'x':12000,'y':0}])
    a=asset(start=11883.03984877257,end=11893.287271029649,z=396.)
    a['profile_points']=[{'station':11883.03984877257,'elevation':396.7692938962082},
                         {'station':11883.580956272277,'elevation':396.7135507638383},
                         {'station':11893.287271029649,'elevation':395.58378415961954}]
    tin=TINModel(np.array([[-10,-30,410],[12010,-30,410],[12010,30,410],[-10,30,410.]]),
                 np.array([[0,1,2],[0,2,3]]))
    calculate_network(tin,{'alignment':alignment,'assets':[a]},profile_step=1.1,max_refinements=1)
    assert observed
    assert all(len(values)==1 for values in observed.values())


def test_checkpoints_expose_actual_roles_before_boolean_and_global_before_allocation():
    checkpoints=[]
    measured_volumes=[]
    def checkpoint(stage,state):
        assert state['roles']['excavation'].get_tolerance()>0
        assert len(state['origin'])==3
        if stage=='roles':
            measured_volumes.append((state['roles']['excavation'].volume(),state['roles']['excavation_unadjusted'].volume()))
        if stage=='global':
            assert state['final']['excavation'].volume()>0
            assert state['conflict'].volume()<1e-7
            assert state['conflict_alternative'].volume()<1e-7
        checkpoints.append((stage,state['refinement']))
    result=calculate([asset()],checkpoint=checkpoint)
    assert checkpoints==[(stage,i) for i in range(len(result.convergence_history)) for stage in ('roles','global')]
    assert result.validation['allocation_each_refinement']
    assert result.validation['conflict_two_equivalent_formulas_verified']
    for row,(corrected,raw) in zip(result.convergence_history,measured_volumes):
        measure=row['hierarchy_correction_measurement']
        assert measure['method']=='constructive_inclusion_signed_volume_difference'
        assert measure['corrected_excavation_volume_m3']==corrected
        assert measure['unadjusted_excavation_volume_m3']==raw
        assert row['hierarchy_correction_volume_m3']==math.fsum((corrected,-raw))


def test_arc_line_share_exact_world_ring_including_curvature_center():
    from 土石方计算.services.network_calculator import _world_offsets
    alignment=build_ip_alignment([{'x':624500.,'y':3481000.},
                                  {'x':624520.,'y':3481000.,'turn_radius':10.},
                                  {'x':624520.,'y':3481020.}])
    arc=next(e for e in alignment.elements if e['kind']=='arc')
    straight=next(e for e in alignment.elements if e['station_start']==arc['station_end'])
    offsets=np.array([-15.,-10.,-1.,0.,1.,15.])
    first=_world_offsets(alignment,arc['station_end'],offsets,arc['station_start'],arc['station_end'])
    second=_world_offsets(alignment,arc['station_end'],offsets,straight['station_start'],straight['station_end'])
    assert np.array_equal(first,second)
    assert np.array_equal(first[1],np.array(arc['center_xy']))


def test_nanometre_line_cell_uses_analytic_one_sided_tangent_at_true_corner():
    from 土石方计算.services.network_calculator import _cell_tangent
    start,end=10000.,10000.+5e-9
    elements=[{'kind':'line','station_start':0.,'station_end':start,'length':start,
               'start_xy':[0.,0.],'end_xy':[start,0.],'tangent_angle':0.},
              {'kind':'line','station_start':start,'station_end':end,'length':end-start,
               'start_xy':[start,0.],'end_xy':[end,0.],'tangent_angle':0.},
              {'kind':'line','station_start':end,'station_end':end+10.,'length':10.,
               'start_xy':[end,0.],'end_xy':[end,10.],'tangent_angle':math.pi/2}]
    alignment=NetworkAlignment(elements,[])
    assert end-min((end-start)*1e-6,1e-8)==end
    assert _cell_tangent(alignment,end,start,end)==0.
    assert _cell_tangent(alignment,end,end,end+10.)==math.pi/2


def test_common_bands_keep_valid_disconnected_regions_and_holes_without_contact_lines():
    from shapely.geometry import box,MultiPolygon
    from shapely.ops import unary_union
    from 土石方计算.services.network_calculator import _common_bands
    separate=MultiPolygon([box(-3,-1,-2,1),box(2,-1,3,1)])
    holed=box(-4,-3,4,3).difference(box(-1,-1,1,1))
    for shape,offsets in ((separate,(-2.,)),(holed,(-2.,0.,2.))):
        parts=_common_bands(shape,offsets)
        assert unary_union(parts).equals(shape)
        assert sum(p.area for p in parts)==pytest.approx(shape.area,abs=1e-12)
        assert all(a.intersection(b).area==0 for i,a in enumerate(parts) for b in parts[i+1:])
    solid=_sweep_regions({'excavation':separate},0,10,0,0,line(),np.zeros(3),partition_offsets=(-2.,))['excavation']
    assert solid.volume()==pytest.approx(40.,abs=1e-9)


def test_shared_edge_nodes_preserve_outline_and_remove_only_exact_repeated_vertices():
    from shapely.geometry import Polygon,box
    from 土石方计算.services.network_calculator import _node_shared_edges
    outer=Polygon([(-2,0),(2,0),(2,0),(2,2),(-2,2)])
    inner=box(-1,0,1,.1)
    nearby=box(-.5,1e-8,.5,.2)
    noded=dict(_node_shared_edges((('excavation',outer),('measured',inner),('nearby',nearby))))
    assert noded['excavation'].equals(outer)
    coords=list(noded['excavation'].exterior.coords)
    assert (-1.,0.) in coords and (1.,0.) in coords
    assert (-.5,1e-8) not in coords and (.5,1e-8) not in coords
    assert all(a!=b for a,b in zip(coords,coords[1:]))


def test_oblique_cut_uses_correctly_rounded_exact_intersection_with_ulp_certificate():
    from fractions import Fraction
    from shapely.geometry import Polygon
    from 土石方计算.services.network_calculator import _common_bands,_band_refinement
    shape=Polygon([(1.9000000000000001,-.35),(5.0634650246249295,5.976930049249859),
                   (-5.0634650246249295,5.976930049249859),(-1.9000000000000001,-.35)])
    parts=_common_bands(shape,(-3.,));refined,certificate=_band_refinement(shape,(-3.,))
    a=(-5.0634650246249295,5.976930049249859);b=(-1.9000000000000001,-.35)
    exact=Fraction(a[1])+(Fraction(-3)-Fraction(a[0]))*(Fraction(b[1])-Fraction(a[1]))/(Fraction(b[0])-Fraction(a[0]))
    expected=(-3.,float(exact))
    assert all(expected in list(p.exterior.coords) for p in parts)
    assert certificate['maximum_coordinate_roundoff']<=math.ulp(expected[1])/2
    assert certificate['area_roundoff_bound']<1e-15
    assert all(p in list(refined.exterior.coords) for p in shape.exterior.coords)


def test_band_topology_rejects_equal_area_small_displacement_or_duplicated_piece():
    from shapely.geometry import box
    from shapely.affinity import translate
    from 土石方计算.services.network_calculator import _common_bands,_band_refinement,_validate_band_partition
    shape=box(-2,-1,2,1);parts=_common_bands(shape,(0.,));refined,_=_band_refinement(shape,(0.,))
    bad=[translate(parts[0],xoff=1e-8),parts[1]]
    assert sum(p.area for p in bad)==shape.area
    with pytest.raises(NetworkCalculationError,match='边拓扑'):
        _validate_band_partition(refined,bad)
    with pytest.raises(NetworkCalculationError,match='边拓扑'):
        _validate_band_partition(refined,[parts[0],parts[0]])
