"""Independent normal-disk surface and actual channel API anchors."""
import math
from copy import deepcopy
import numpy as np
import pytest
from shapely.geometry import Polygon,shape
from 土石方计算.services.section_geometry import section_structure
from 土石方计算.services.finite_pipe_sections import helix_height,UnsupportedPipeGeometry
from 土石方计算.services.network_section_calculator import polygon_metrics
from 土石方计算.services.network_alignment import NetworkAlignment
from 土石方计算.services.workbench_calculator import calculate_workbench,query_workbench_section
from 土石方计算.services.design_profiles import generate_cover_profile,apply_cover_preview
from 土石方计算.models.terrain import TINModel


def source(reference="common_outer_bottom",grade=1.):
    return {"asset_id":"pipes","kind":"pipe","section_type":"circular_siphon","enabled":True,
        "station_start":0.,"station_end":10.,"section":{"pipes":[
            {"outer_diameter":1.2,"wall_thickness":.1,"material":"concrete","offset":-1.},
            {"outer_diameter":2.4,"wall_thickness":.2,"material":"concrete","offset":1.}],"pipe_spacing":.2},
        "design_profile":{"reference":reference,"elements":[{"kind":"line","station_start":0.,
            "station_end":10.,"z_start":7.,"slope":grade}]},
        "construction":{"installation_mode":"buried","target_mode":"restore_terrain","bedding_thickness":.1,
            "bedding_extension":0.,"working_space_left":.2,"working_space_right":.2,
            "excavation_slope_left":0.,"excavation_slope_right":0.}}


def alignment(sign=1):
    return NetworkAlignment([{"kind":"arc","station_start":0.,"station_end":10.,"length":10.,
        "center_xy":[0.,0.],"radius":10.,"start_angle":0.,"sweep_angle":float(sign)}],[])


def terrain(tilt=0.):
    xy=np.array([[-100.,-100.],[100.,-100.],[100.,100.],[-100.,100.]])
    return TINModel(np.c_[xy,30.+tilt*xy[:,1]],np.array([[0,1,2],[0,2,3]]))


def disk_surface(radius,offset,k,m,count=65536):
    """Build a world normal disk, rotate its axis, solve the y=0 plane."""
    sign=math.copysign(1.,k);r=abs(1/k+offset);g=m/(1+k*offset)
    beta=np.arange(count)*2*math.pi/count;fac=math.hypot(1.,g)
    theta=np.arctan2(-sign*radius*np.sin(beta)*g/fac,r+radius*np.cos(beta))
    axis=np.c_[r*np.cos(theta),r*np.sin(theta),sign*g*r*theta]
    normal=np.c_[np.cos(theta),np.sin(theta),np.zeros(count)]
    tangent=np.c_[-sign*np.sin(theta)/fac,sign*np.cos(theta)/fac,np.full(count,g/fac)]
    binormal=sign*np.cross(tangent,normal)
    displacement=radius*(np.cos(beta)[:,None]*normal+np.sin(beta)[:,None]*binormal)
    actual=axis+displacement
    assert np.max(np.abs(actual[:,1]))<1e-13
    assert np.max(np.abs(np.sum(displacement*tangent,axis=1)))<1e-13
    assert np.max(np.abs(np.linalg.norm(displacement,axis=1)-radius))<1e-13
    return Polygon(np.c_[offset+sign*(actual[:,0]-r),actual[:,2]])


@pytest.mark.parametrize("k",[.1,-.1])
def test_true_surface_height_and_weighted_occupancy_against_normal_disks(k):
    a=source();s=section_structure(a,elevation=7.,slope=1.,station=0.,plan_curvature=k,arc_segments=2048)
    for p in s["pipes"]:
        r=p["outer_diameter"]/2;ref=disk_surface(r,p["offset"],k,1.)
        height=-ref.bounds[1]
        assert p["axis_elevation"]-7.==pytest.approx(height,abs=5e-9)
        assert p["outer_bottom"]==pytest.approx(7.,abs=2e-14)
        assert p["outer_top"]==pytest.approx(7.+2*height,abs=1e-8)
        assert p["outer_bottom_offset"]!=p["offset"]
        exact=math.pi*r*r*math.hypot(1+k*p["offset"],1.)
        assert polygon_metrics(ref,k)["weighted_area"]==pytest.approx(exact,rel=1e-8)
    exact=sum(math.pi*(p["outer_diameter"]/2)**2*math.hypot(1+k*p["offset"],1.) for p in s["pipes"])
    assert polygon_metrics(s["outer"],k)["weighted_area"]==pytest.approx(exact,rel=2e-6)


@pytest.mark.parametrize("reference",["pipe_axis","inner_invert"])
def test_real_first_axis_or_hydraulic_invert_preserved(reference):
    a=source(reference);s=section_structure(a,elevation=7.,slope=1.,station=0.,plan_curvature=.1)
    if reference=="pipe_axis":assert s["pipe_centers"][0][1]==7.
    else:
        parts=list(s["net_void"].geoms)
        assert min(parts,key=lambda p:p.centroid.x).bounds[1]==pytest.approx(7.,abs=1e-14)
    assert s["pipes"][0]["outer_bottom"]==pytest.approx(s["pipes"][1]["outer_bottom"],abs=1e-14)


def test_actual_calculation_material_axis_length_and_query_true_common_bottom():
    a=source();network={"alignment":alignment(),"assets":[a]}
    settings={"profile_step":5.,"relative_tolerance":.001,"absolute_tolerance":.01,
        "max_refinements":3,"arc_segments":256,"lateral_step":.25}
    _,p=calculate_workbench(terrain(),network,accuracy=settings)
    hand=sum(math.pi*((o/2)**2-(o/2-t)**2)*math.hypot(1+.1*u,1.)*10
             for o,t,u in ((1.2,.1,-1.),(2.4,.2,1.)))
    assert p["concrete_volume"]==pytest.approx(hand,abs=1e-10)
    assert p["status"]=="READY" and p["support_validation"]["passed"]
    q=query_workbench_section(terrain(),network,"pipes",5.,accuracy=settings)
    assert q["view_only"]
    assert all(pipe["outer_bottom"]==pytest.approx(12.,abs=1e-13) for pipe in q["structure_geometry"]["pipes"])


def test_coupled_true_vertical_arc_stops_as_algorithm_unsupported():
    a=source();a["design_profile"]={"reference":"pipe_axis","elements":[{"kind":"arc","station_start":0.,
        "station_end":10.,"center_station":5.,"center_elevation":25.,"radius":6.5,"branch":-1}]}
    with pytest.raises(UnsupportedPipeGeometry,match="算法尚不支持"):
        section_structure(a,elevation=20.,slope=.2,station=5.,plan_curvature=.1)
    with pytest.raises(ValueError,match="算法尚不支持") as error:
        calculate_workbench(terrain(),{"alignment":alignment(),"assets":[a]})
    assert error.value.code=="unsupported_coupled_pipe_curve"
    assert error.value.diagnostics[0]["asset_id"]=="pipes"


def test_generated_cover_uses_real_per_pipe_height_and_formal_query():
    a=source(grade=.1);frozen=deepcopy(a);route=alignment()
    preview=generate_cover_profile(terrain(.1),route,a["section"]["pipes"],spacing=.2,sample_step=1.)
    assert preview["valid"] and not preview["confirmed"] and a==frozen
    assert all(pipe["actual_cover"]>=3.-2e-7 for row in preview["samples"] for pipe in row["pipes"])
    generated=apply_cover_preview(a,preview,confirmed=True)
    for row in preview["samples"]:
        for side in ("left","right"):
            q=query_workbench_section(terrain(.1),{"alignment":route,"assets":[generated]},"pipes",row["station"],side=side)
            for pipe,ground in zip(q["structure_geometry"]["pipes"],row["pipes"]):
                limit=next(v for v in ground["side_limits"] if v["side"]==side)
                assert limit["ground_elevation"]-pipe["outer_top"]>=3.-2e-7
                assert pipe["actual_cover"]==pytest.approx(limit["actual_cover"],abs=2e-12)


@pytest.mark.parametrize("cross_grade",[2.,-2.])
def test_query_samples_ground_above_true_helix_top_on_cross_slope(cross_grade):
    a=source();a["section"]["pipes"]=[{"outer_diameter":2.4,"wall_thickness":.2,"material":"concrete","offset":-1.}]
    a["section"]["pipe_spacing"]=0.
    xy=np.array([[-100.,-100.],[100.,-100.],[100.,100.],[-100.,100.]])
    tin=TINModel(np.c_[xy,80.+cross_grade*xy[:,0]],np.array([[0,1,2],[0,2,3]]))
    from 土石方计算.services.finite_pipe_sections import pipe_top_envelope
    h,foot=pipe_top_envelope(1.2,-1.,.1,1.)
    nominal_ground=80.+cross_grade*9.
    a["design_profile"]["elements"][0]["z_start"]=nominal_ground-3.-2*h
    q=query_workbench_section(tin,{"alignment":alignment(),"assets":[a]},"pipes",0.)
    p=q["structure_geometry"]["pipes"][0]
    assert p["outer_top_offset"]==pytest.approx(foot,abs=2e-14)
    assert p["ground_elevation"]==pytest.approx(80.+cross_grade*(10.+foot),abs=2e-12)
    assert p["actual_cover"]==pytest.approx(3.+cross_grade*(foot+1.),abs=2e-12)
    if cross_grade>0:
        a["construction"].update(burial_mode="cover_depth",cover_depth=3.,axis_confirmed=True)
        with pytest.raises(ValueError,match="实际覆土不足"):
            query_workbench_section(tin,{"alignment":alignment(),"assets":[a]},"pipes",0.)


@pytest.mark.parametrize("cross_grade",[2.,-2.])
def test_generated_cover_matches_physical_top_ground_and_between_samples(cross_grade):
    a=source();xy=np.array([[-100.,-100.],[100.,-100.],[100.,100.],[-100.,100.]])
    tin=TINModel(np.c_[xy,80.+cross_grade*xy[:,0]+xy[:,1]],np.array([[0,1,2],[0,2,3]]))
    route=alignment();preview=generate_cover_profile(tin,route,a["section"]["pipes"],spacing=.2,sample_step=1.)
    assert preview["valid"]
    generated=apply_cover_preview(a,preview,confirmed=True)
    for row in preview["samples"]:
        for p in row["pipes"]:
            for limit in p["side_limits"]:
                x,y=limit["ground_xy"]
                assert limit["ground_elevation"]==pytest.approx(80.+cross_grade*x+y,abs=2e-12)
                assert limit["actual_cover"]>=3.-2e-7
    # Independently ask the formal section API at points absent from the preview.
    for s in np.linspace(.07,9.93,61):
        q=query_workbench_section(tin,{"alignment":route,"assets":[generated]},"pipes",float(s))
        assert all(p["actual_cover"]>=3.-2e-7 for p in q["structure_geometry"]["pipes"])


def test_generated_cover_rejects_ground_missing_only_above_physical_top():
    # The nominal r=9 footprint stays inside x>=8.99; the true helix top is
    # inward of that boundary. Nominal ground must not conceal this absence.
    xy=np.array([[8.99,-5.],[15.,-5.],[15.,5.],[8.99,5.]])
    tin=TINModel(np.c_[xy,80.+xy[:,1]],np.array([[0,1,2],[0,2,3]]))
    route=NetworkAlignment([{"kind":"arc","station_start":0.,"station_end":.1,"length":.1,
        "center_xy":[0.,0.],"radius":10.,"start_angle":0.,"sweep_angle":.01}],[])
    pipe={"outer_diameter":2.4,"wall_thickness":.2,"material":"concrete","offset":-1.}
    with pytest.raises(ValueError,match="真实管顶上方缺测") as error:
        generate_cover_profile(tin,route,[pipe],sample_step=.1)
    assert error.value.code=="missing_terrain"


def test_true_top_path_cannot_bridge_a_hole_between_all_preview_samples():
    # The nominal r=9 circle passes outside this hole. All existing preview
    # samples are valid, while the shifted real-top path crosses the hole.
    xy=np.array([[8.,-1.],[11.,-1.],[11.,4.],[8.,4.],
                 [8.95,.1401],[8.96,.1401],[8.96,.1402],[8.95,.1402]])
    faces=np.array([[0,1,5],[0,5,4],[1,2,6],[1,6,5],
                    [2,3,7],[2,7,6],[3,0,4],[3,4,7]])
    tin=TINModel(np.c_[xy,80.+xy[:,1]],faces)
    saved_points=tin.points.copy();saved_faces=tin.triangles.copy()
    route=NetworkAlignment([{"kind":"arc","station_start":0.,"station_end":1.,"length":1.,
        "center_xy":[0.,0.],"radius":10.,"start_angle":0.,"sweep_angle":.1}],[])
    pipe={"outer_diameter":2.4,"wall_thickness":.2,"material":"concrete","offset":-1.}
    with pytest.raises(ValueError,match="真实管顶路径穿过缺测") as error:
        generate_cover_profile(tin,route,[pipe],sample_step=1.)
    names=[];frame=error.value.__traceback__
    while frame is not None:
        names.append(frame.tb_frame.f_code.co_name);frame=frame.tb_next
    assert "certify_curved_cells" in names
    assert error.value.code=="missing_terrain"
    assert 0.<error.value.station<1.
    np.testing.assert_array_equal(tin.points,saved_points)
    np.testing.assert_array_equal(tin.triangles,saved_faces)
