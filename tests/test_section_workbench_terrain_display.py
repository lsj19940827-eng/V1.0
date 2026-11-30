"""Exact plan layers from the original TIN, with no modelling backend."""
from copy import deepcopy
import math
import numpy as np
import pytest

from 土石方计算.models.terrain import TINModel
from 土石方计算.io.terrain_display import build_terrain_display
from 土石方计算.io.independent_terrain import save_terrain,load_terrain


def mesh():
    # The supplied diagonal is part of the true piecewise planar surface.
    return TINModel(points=np.array([[0.,0.,0.],[10.,0.,10.],[10.,10.,0.],[0.,10.,0.]]),
                    triangles=np.array([[0,1,2],[0,2,3]]))


def test_generated_contours_intersect_original_triangles_without_retin_or_height_changes():
    tin=mesh();old_points=tin.points.copy();old_faces=tin.triangles.copy()
    display=build_terrain_display(tin,interval=5.)
    level=next(v for v in display["generated_contours"] if v["elevation"]==5.)
    assert level["segments"].shape==(1,2,3)
    np.testing.assert_allclose(level["segments"][0],[[5.,0.,5.],[10.,5.,5.]])
    np.testing.assert_array_equal(tin.points,old_points);np.testing.assert_array_equal(tin.triangles,old_faces)
    assert display["metadata"]["method"]=="original_triangle_horizontal_intersection"
    assert not display["metadata"]["uses_rhino"]


def test_vertex_crossings_duplicate_edges_and_flat_faces_do_not_create_diagonal_contours():
    tin=TINModel(points=np.array([[0.,0.,0.],[1.,0.,0.],[1.,1.,0.],[0.,1.,0.]]),
                 triangles=np.array([[0,1,2],[0,2,3]]))
    display=build_terrain_display(tin,interval=1.)
    assert not display["generated_contours"]
    assert len(display["boundary_segments"])==4
    tin.points[1,2]=1.;tin.points[3,2]=-1.
    display=build_terrain_display(tin,interval=1.)
    level=next(v for v in display["generated_contours"] if v["elevation"]==0.)
    assert len(level["segments"])==1
    np.testing.assert_allclose(level["segments"][0],[[0.,0.,0.],[1.,1.,0.]])


def test_display_selection_never_closes_mesh_holes_or_calls_selected_edges_effective_boundary():
    # A ring with a genuine inner hole. The narrow display view contains a
    # portion of faces but must not label their artificial selection edges.
    tin=TINModel(points=np.array([[0.,0.,0.],[4.,0.,4.],[4.,4.,4.],[0.,4.,0.],
                                 [1.,1.,1.],[3.,1.,3.],[3.,3.,3.],[1.,3.,1.]]),
                 triangles=np.array([[0,1,5],[0,5,4],[1,2,6],[1,6,5],[2,3,7],[2,7,6],[3,0,4],[3,4,7]]))
    full=build_terrain_display(tin,interval=1.)
    assert len(full["boundary_segments"])==8
    near=build_terrain_display(tin,interval=1.,bounds=(.1,.1,.9,.9),chunk_size=2)
    assert len(near["boundary_segments"])==0
    assert 0<near["metadata"]["selected_face_count"]<len(tin.triangles)
    assert len(tin.triangles)==8


def test_original_sources_and_anomalies_keep_real_source_coordinates_and_negative_heights(tmp_path):
    tin=mesh();tin.measured_points=np.array([[2.,2.,-10.],[3.,3.,999.],[4.,4.,4.]])
    tin.source_contours=[[[0.,1.,7.],[5.,1.,7.]],[[0.,2.,888.],[5.,2.,888.]]]
    tin.point_source_identities=[{"source_handle":s} for s in ("P1","P2","P3")]
    tin.contour_source_identities=[{"source_handle":s} for s in ("C1","C2")]
    tin.import_report={"quality_report":{"removed_entities":[{"kind":"point","source_handle":"P2"},{"kind":"polyline","source_handle":"C2"}]},
                      "conflicts":[{"xy":[4.,1.]}],"automatic_constraint_releases":[{"original_xyz":[[0.,1.,7.],[5.,1.,7.]]}]}
    source=tmp_path/"display.npz";save_terrain(tin,source);restored=load_terrain(source)
    display=build_terrain_display(restored,interval=1.)
    assert display["measured_points"][:,2].tolist()==[-10.,999.,4.]
    assert display["source_contours"][1][:,2].tolist()==[888.,888.]
    assert display["anomaly_points"].tolist()==[[3.,3.],[4.,1.]]
    assert len(display["anomaly_contours"])==2
    assert display["anomaly_contours"][0][0,2]==888.


def test_long_display_job_checks_cancellation_between_chunks_and_levels():
    tin=mesh();counter=0
    def cancelled():
        nonlocal counter
        counter+=1;return counter>=6
    with pytest.raises(InterruptedError,match="停止地形显示"):
        build_terrain_display(tin,interval=1.,chunk_size=1,cancelled=cancelled)
    assert counter==6


def test_display_density_guard_does_not_modify_calculation_mesh():
    tin=mesh();before=tin.points.copy()
    with pytest.raises(ValueError,match="级数过多"):
        build_terrain_display(tin,interval=.001,max_levels=50)
    np.testing.assert_array_equal(tin.points,before)
    display=build_terrain_display(tin,interval=0.)
    assert display["metadata"]["display_interval"]==.5
    assert display["metadata"]["source_face_count"]==2


def test_points_are_sampled_only_for_display_while_all_vertices_and_faces_remain():
    tin=mesh();tin.measured_points=np.column_stack((np.arange(100001),np.zeros(100001),-np.arange(100001)))
    display=build_terrain_display(tin,include_contours=False,include_boundary=False,max_points=1000)
    assert display["shown_point_count"]<=1000
    assert display["original_display_point_count"]==100001
    assert len(tin.measured_points)==100001 and len(tin.triangles)==2


def test_automatic_spacing_can_become_sparser_without_dropping_contour_segments():
    tin=mesh();display=build_terrain_display(tin,interval=0.,max_segments=3)
    assert display["metadata"]["display_interval"]>=4.
    assert display["metadata"]["generated_segment_count"]<=3
    explicit=build_terrain_display(tin,interval=display["metadata"]["display_interval"])
    assert [v["elevation"] for v in display["generated_contours"]]==[v["elevation"] for v in explicit["generated_contours"]]
    for a,b in zip(display["generated_contours"],explicit["generated_contours"]):np.testing.assert_array_equal(a["segments"],b["segments"])


@pytest.mark.parametrize("bounds",[(1,2,0,3),(0,0,1,float('nan')),(0,0,1)])
def test_invalid_display_bounds_are_reported(bounds):
    with pytest.raises(ValueError,match="显示范围无效"):build_terrain_display(mesh(),bounds=bounds)
