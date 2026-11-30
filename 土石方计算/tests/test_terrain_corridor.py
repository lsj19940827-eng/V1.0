import ezdxf
import numpy as np

from 土石方计算.io.dxf_terrain_reader import DXFTerrainReader
from 土石方计算.io.independent_terrain import load_terrain, rebuild_terrain_mode, save_terrain
from 土石方计算.io.terrain_corridor import TerrainCorridor


SCOPE = {"paths": [[[0., 0.], [100., 0.]]], "half_width_m": 5.,
         "constant_z_xy_tolerance_m": .05}


def test_scoped_survey_keeps_mixed_source_provenance_through_cache_and_rebuild(tmp_path):
    path = tmp_path / "survey.dxf"
    doc = ezdxf.new("R2013")
    doc.units = 6
    doc.appids.new("SURVEY_ORIGINAL")
    model = doc.modelspace()
    original_points = [(12.345678901, 0., 10.), (30., 0.5, 10.), (50., -.5, 10.)]
    for position in [*original_points, (80., 20., 800.)]:
        model.add_point(position, dxfattribs={"layer": "GCD"})
    native = model.add_lwpolyline([(x, 2.) for x in range(-30, 131)],
                                  dxfattribs={"layer": "SQX", "elevation": 10.})
    native.set_xdata("SURVEY_ORIGINAL", [(1000, "survey source")])
    patch = model.add_polyline3d([(x, -2., 10.) for x in range(-30, 131)],
                                  dxfattribs={"layer": "SQX", "color": 34, "true_color": 0xB34D00})
    doc.saveas(path)
    original_bytes = path.read_bytes()

    tin = load_terrain(path, terrain_options={"route_corridor": SCOPE,
        "automatic_boundary": False, "export_clean_terrain": False})
    assert np.array_equal(tin.measured_points, original_points)
    assert len(tin.source_contours) == 2
    assert all(len(curve) == 2 and {point[2] for point in curve} == {10.}
               for curve in tin.source_contours)
    by_handle = {source["source_handle"]: source for source in tin.contour_source_identities}
    assert by_handle[native.dxf.handle]["source_kind"] == "LWPOLYLINE"
    assert by_handle[native.dxf.handle]["cad_source"]["xdata_apps"] == ["SURVEY_ORIGINAL"]
    assert by_handle[patch.dxf.handle]["source_kind"] == "POLYLINE"
    assert by_handle[patch.dxf.handle]["cad_source"] == {
        "color": 34, "true_color": 0xB34D00, "xdata_apps": []}
    assert all(source["fragment_id"] == "/corridor:1" for source in by_handle.values())
    report = tin.import_report["corridor_preparation"]
    assert report["counts"]["original_point_entities"] == 4
    assert report["counts"]["retained_measured_points"] == 3
    assert report["counts"]["retained_contour_vertices"] == 4
    assert path.read_bytes() == original_bytes

    cache = tmp_path / "cache.npz"
    save_terrain(tin, cache)
    path.rename(tmp_path / "archive.dxf")
    loaded = load_terrain(cache)
    assert loaded.contour_source_identities == tin.contour_source_identities
    rebuilt = rebuild_terrain_mode(loaded, "combined")
    assert rebuilt.contour_source_identities == tin.contour_source_identities
    assert rebuilt.import_report["corridor_preparation"] == report
    assert np.array_equal(rebuilt.points, tin.points)


def test_scope_keeps_variable_elevation_curves_and_separates_disjoint_paths():
    scope = TerrainCorridor({**SCOPE, "paths": [[[0., 0.], [10., 0.]], [[90., 0.], [100., 0.]]]})
    source = {"kind": "polyline", "points": [[-10., 0., 5.], [10., 0., 10.], [120., 0., 15.]]}
    assert list(scope.select(source)) == [source]
    assert not list(scope.select({"kind": "point", "points": [[50., 0., 10.]]}))
    constant = {**source, "points": [[-10., 1., 5.], [120., 1., 5.]]}
    fragments = list(scope.select(constant))
    assert len(fragments) == 2
    assert all({point[2] for point in part["points"]} == {5.} for part in fragments)
    assert {part["fragment_id"] for part in fragments} == {"/corridor:1", "/corridor:2"}


def test_streamed_scope_still_identifies_circle_label_elevation_markers(tmp_path):
    doc = ezdxf.new("R2013")
    doc.units = 6
    model = doc.modelspace()
    for x in (10., 20., 30.):
        model.add_circle((x, 0., 10.), .1, dxfattribs={"layer": "GCD"})
        model.add_text("10.00", dxfattribs={"layer": "GCD", "insert": (x + 1., 0., 10.)})
    model.add_lwpolyline([(10., 2.), (30., 2.)], dxfattribs={"layer": "GCD", "elevation": 10.})
    path = tmp_path / "markers.dxf"
    doc.saveas(path)
    data = DXFTerrainReader(str(path)).read_terrain_sources(corridor=TerrainCorridor(SCOPE))
    assert data["report"]["source_layout"] == "gcd_circle_markers_with_gcd_contours"
    assert data["report"]["point_entity_count"] == 3
    assert data["report"]["contour_entity_count"] == 1
    assert {source["source_kind"] for source in data["sources"]} == {
        "CIRCLE_CENTER_WITH_LABEL", "LWPOLYLINE"}


def test_scoped_dxf_with_faces_keeps_existing_mesh_priority(tmp_path):
    doc = ezdxf.new("R2013")
    doc.units = 6
    doc.modelspace().add_3dface([(0., 20., 1.), (1., 20., 2.), (0., 21., 3.)])
    path = tmp_path / "mesh.dxf"
    doc.saveas(path)
    tin = load_terrain(path, terrain_options={"route_corridor": SCOPE})
    assert len(tin.triangles) == 1
    assert np.array_equal(tin.points, [[0., 20., 1.], [1., 20., 2.], [0., 21., 3.]])
    assert "corridor_preparation" not in tin.import_report
