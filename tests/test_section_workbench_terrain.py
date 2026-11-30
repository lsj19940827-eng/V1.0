"""Independent terrain imports: real heights, constraints and source identity."""
import hashlib
import json

import ezdxf
import numpy as np
import pytest

from 土石方计算.io.independent_terrain import TerrainImportError, load_terrain, save_terrain


def make_dxf(tmp_path, populate, name="survey.dxf"):
    doc = ezdxf.new("R2013")
    doc.units = 6
    populate(doc)
    path = tmp_path / name
    doc.saveas(path)
    return path


def scattered(doc, layer="GCD", origin=(400000., 3000000.)):
    for x, y in ((0, 0), (10, 0), (10, 10), (0, 10), (5, 5)):
        doc.modelspace().add_point((origin[0]+x, origin[1]+y, x-2*y), dxfattribs={"layer": layer})


def test_points_use_original_double_zero_negative_and_ignore_numeric_labels(tmp_path):
    def populate(doc):
        scattered(doc)
        doc.modelspace().add_text("999", dxfattribs={"layer": "GCD", "insert": (400005, 3000005)})
    path = make_dxf(tmp_path, populate)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    tin = load_terrain(path, terrain_mode="points")
    assert tin.points.dtype == np.float64
    assert set(tin.points[:, 2]) == {0., 10., -10., -20., -5.}
    assert len(tin.measured_points) == 5
    assert tin.import_report["ignored_label_count"] == 1
    assert tin.import_report["source_sha256"] == digest
    assert hashlib.sha256(path.read_bytes()).hexdigest() == digest
    assert tin.import_report["uses_rhino"] is False


def test_combined_constrains_real_contour_and_points_comparison(tmp_path):
    def populate(doc):
        scattered(doc)
        doc.modelspace().add_lwpolyline([(400000, 3000002.5), (400010, 3000007.5)],
                                       dxfattribs={"layer": "SQX", "elevation": -5})
    path = make_dxf(tmp_path, populate)
    tin = load_terrain(path)
    assert tin.constraint_edges
    assert tin.import_report["used_contour_count"] == 1
    assert len(tin.source_contours) == 1
    pure = load_terrain(path, terrain_mode="points")
    assert not pure.constraint_edges
    assert pure.import_report["used_contour_count"] == 0
    assert len(pure.points) == 5


def test_unknown_layers_require_confirmation_then_explicit_mapping_works(tmp_path):
    path = make_dxf(tmp_path, lambda doc: scattered(doc, "LOCAL_SURVEY"))
    with pytest.raises(TerrainImportError) as failure:
        load_terrain(path)
    assert failure.value.import_report["ambiguous_layers"] == ["LOCAL_SURVEY"]
    tin = load_terrain(path, terrain_options={"point_layers": ["LOCAL_SURVEY"], "contour_layers": []})
    assert len(tin.points) == 5


def test_duplicate_xy_reports_both_sources_without_averaging(tmp_path):
    def populate(doc):
        scattered(doc)
        doc.modelspace().add_point((400000, 3000000, 1), dxfattribs={"layer": "GCD"})
    path = make_dxf(tmp_path, populate)
    with pytest.raises(TerrainImportError) as failure:
        load_terrain(path, terrain_options={"duplicate_point_policy": "stop"})
    conflict = failure.value.import_report["conflicts"][0]
    assert conflict["kind"] == "duplicate_xy_height"
    assert conflict["xy"] == [400000., 3000000.]
    assert set(conflict["elevations"]) == {0., 1.}
    assert len(conflict["sources"]) == 2


def test_duplicate_measurements_max_keeps_original_values_and_selected_source(tmp_path):
    def populate(doc):
        scattered(doc)
        doc.modelspace().add_point((400000, 3000000, 1), dxfattribs={"layer": "GCD"})
    path = make_dxf(tmp_path, populate)
    tin = load_terrain(path)
    assert len(tin.measured_points) == 6
    assert len(tin.used_measured_points) == 5
    assert [p[2] for p in tin.measured_points if p[0] == 400000 and p[1] == 3000000] == [0., 1.]
    assert [p[2] for p in tin.points if p[0] == 400000 and p[1] == 3000000] == [1.]
    resolution = tin.import_report["duplicate_point_resolutions"][0]
    assert resolution["adopted_elevation"] == 1.
    assert resolution["discarded_from_tin"][0]["original_xyz"] == [400000., 3000000., 0.]
    assert resolution["original_source_modified"] is False


def test_crossing_contours_different_heights_report_location(tmp_path):
    def populate(doc):
        doc.modelspace().add_line((0, 0, 1), (10, 10, 1), dxfattribs={"layer": "SQX"})
        doc.modelspace().add_line((0, 10, 2), (10, 0, 2), dxfattribs={"layer": "JQX"})
    path = make_dxf(tmp_path, populate)
    with pytest.raises(TerrainImportError) as failure:
        load_terrain(path, terrain_options={"contour_crossing_policy": "stop"})
    conflict = failure.value.import_report["conflicts"][0]
    assert conflict["kind"] == "crossing_contour_height"
    assert conflict["xy"] == [5., 5.]
    assert set(conflict["elevations"]) == {1., 2.}
    assert len(conflict["released_constraint_candidates"]) == 2


def test_approved_contour_rule_releases_crossing_segments_keeps_source_xyz(tmp_path):
    original_a = [(0, 0, 1), (4, 4, 1), (6, 6, 1), (10, 10, 1)]
    original_b = [(0, 10, 2), (4, 6, 2), (6, 4, 2), (10, 0, 2)]

    def populate(doc):
        for x, y in [(-2, -2), (12, -2), (12, 12), (-2, 12)]:
            doc.modelspace().add_point((x, y, 0), dxfattribs={"layer": "GCD"})
        doc.modelspace().add_polyline3d(original_a, dxfattribs={"layer": "SQX"})
        doc.modelspace().add_polyline3d(original_b, dxfattribs={"layer": "JQX"})
    path = make_dxf(tmp_path, populate)
    tin = load_terrain(path)
    assert tin.source_contours == [[list(v) for v in original_a], [list(v) for v in original_b]]
    releases = tin.import_report["automatic_constraint_releases"]
    assert [v["segment_index"] for v in releases] == [1, 1]
    assert len(tin.constraint_edges) == 4
    resolution = tin.import_report["contour_crossing_resolutions"][0]
    assert resolution["xy"] == [5., 5.]
    assert resolution["elevations"] == [1., 2.]
    assert resolution["local_support_diagnostic"]["source_heights_unchanged"]


def test_explicit_constraint_release_is_specific_and_invalid_indices_do_not_succeed(tmp_path):
    def populate(doc):
        scattered(doc, origin=(0, 0))
        doc.modelspace().add_lwpolyline([(0, 6), (2, 6), (4, 6), (6, 6), (8, 6), (10, 6)],
                                       dxfattribs={"layer": "SQX", "elevation": 1})
    path = make_dxf(tmp_path, populate)
    handle = next(e.dxf.handle for e in ezdxf.readfile(path).modelspace() if e.dxftype() == "LWPOLYLINE")
    tin = load_terrain(path, terrain_options={"released_constraint_segments": [[handle, 2]],
                                             "filter_elevation_outliers": False})
    assert len(tin.constraint_edges) == 4
    assert tin.import_report["explicit_constraint_releases"][0]["segment_index"] == 2
    assert len(tin.source_contours[0]) == 6
    with pytest.raises(ValueError, match="原片段索引不存在"):
        load_terrain(path, terrain_options={"released_constraint_segments": [[handle, 99]]})


def test_same_height_contour_intersection_gets_exact_constraint_height(tmp_path):
    def populate(doc):
        doc.modelspace().add_line((400000, 3000000, 1), (400010, 3000010, 1), dxfattribs={"layer": "SQX"})
        doc.modelspace().add_line((400000, 3000010, 1), (400010, 3000000, 1), dxfattribs={"layer": "JQX"})
    path = make_dxf(tmp_path, populate)
    tin = load_terrain(path, terrain_options={"automatic_boundary": False})
    assert any(np.array_equal(v, [400005., 3000005., 1.]) for v in tin.points)
    assert len(tin.constraint_edges) == 4


def test_point_on_contour_interior_conflict_is_not_hidden_by_triangulation(tmp_path):
    def populate(doc):
        doc.modelspace().add_line((0, 0, 1), (10, 0, 1), dxfattribs={"layer": "SQX"})
        doc.modelspace().add_point((5, 0, 3), dxfattribs={"layer": "GCD"})
        doc.modelspace().add_point((5, 10, 3), dxfattribs={"layer": "GCD"})
    path = make_dxf(tmp_path, populate)
    with pytest.raises(TerrainImportError) as failure:
        load_terrain(path, terrain_options={"conflict_policy": "stop"})
    assert failure.value.import_report["conflicts"][0]["kind"] == "point_on_contour_height"


def test_measurements_priority_yields_only_local_constraints_keeps_original_contour(tmp_path):
    original = [(0., 5., 1.), (4., 5., 1.), (6., 5., 1.), (10., 5., 1.)]

    def populate(doc):
        for x, y in [(0, 0), (10, 0), (0, 10), (10, 10)]:
            doc.modelspace().add_point((x, y, 1), dxfattribs={"layer": "GCD"})
        doc.modelspace().add_point((5, 5, 3), dxfattribs={"layer": "GCD"})
        doc.modelspace().add_polyline3d(original, dxfattribs={"layer": "SQX"})
    path = make_dxf(tmp_path, populate)
    tin = load_terrain(path, terrain_options={"filter_elevation_outliers": False})
    assert tin.import_report["conflict_policy"] == "points_priority"
    assert tin.source_contours == [[list(v) for v in original]]
    assert any(np.array_equal(point, [5., 5., 3.]) for point in tin.points)
    assert len(tin.constraint_edges) == 2
    resolution = tin.import_report["conflict_resolutions"][0]
    assert resolution["adopted_elevation"] == 3.
    assert resolution["yielded_segment_indices"] == [1]
    assert resolution["yielded_segments"] == [[list(original[1]), list(original[2])]]
    assert resolution["original_source_modified"] is False


def test_curved_contour_uses_arc_not_chord_and_preserves_wcs(tmp_path):
    def populate(doc):
        scattered(doc)
        doc.modelspace().add_lwpolyline([(400002, 3000004, 0, 0, 1), (400008, 3000004, 0, 0, 0)],
                                       format="xyseb", dxfattribs={"layer": "SQX", "elevation": 2.})
    path = make_dxf(tmp_path, populate)
    tin = load_terrain(path, terrain_options={"filter_elevation_outliers": False, "curve_tolerance": .02})
    curve = np.asarray(tin.source_contours[0])
    assert len(curve) > 2
    assert np.ptp(curve[:, 1]) > 2.9
    assert np.all(curve[:, 2] == 2.)


@pytest.mark.parametrize("suffix,body", [("csv", "ID,X,Y,Z\nA,400000,3000000,0\nB,400010,3000000,-2\nC,400000,3000010,3\n"),
                                        ("xyz", "400000 3000000 0\n400010 3000000 -2\n400000 3000010 3\n")])
def test_measurement_tables_build_directly(tmp_path, suffix, body):
    path = tmp_path / ("测点."+suffix)
    path.write_text(body, encoding="utf-8-sig")
    tin = load_terrain(path)
    assert len(tin.points) == 3
    assert tin.import_report["reader"] == "point_table"
    assert set(tin.points[:, 2]) == {0., -2., 3.}


def test_explicit_boundary_and_hole_clip_original_planes(tmp_path):
    path = make_dxf(tmp_path, lambda doc: scattered(doc, origin=(0, 0)))
    tin = load_terrain(path, terrain_options={"boundary": [(1, 1), (9, 1), (9, 9), (1, 9)],
                                             "holes": [[(4, 4), (6, 4), (6, 6), (4, 6)]]})
    vertices = tin.points[tin.triangles, :2]
    area = np.abs(np.cross(vertices[:, 1]-vertices[:, 0], vertices[:, 2]-vertices[:, 0])).sum()/2
    assert area == pytest.approx(60.)
    assert np.allclose(tin.points[:, 2], tin.points[:, 0]-2*tin.points[:, 1])
    assert tin.import_report["boundary_report"]["hole_count"] == 1


def test_existing_mesh_preserves_internal_hole_and_connectivity(tmp_path):
    points = np.array([[0, 0, 0], [10, 0, 1], [0, 10, 2], [10, 10, 3], [20, 0, 4]], dtype=np.float64)
    triangles = np.array([[0, 1, 2], [1, 4, 3]])
    path = tmp_path / "mesh.npz"
    np.savez(path, points=points, triangles=triangles)
    loaded = load_terrain(path)
    assert np.array_equal(loaded.points, points)
    assert np.array_equal(loaded.triangles, triangles)
    assert loaded.import_report["topology"] == "existing_mesh"


def test_existing_mesh_explicit_clip_has_new_geometry_identity_and_shared_vertices(tmp_path):
    points = np.array([[0., 0., 0.], [10., 0., 10.], [10., 10., -10.], [0., 10., -20.]])
    triangles = np.array([[0, 1, 2], [0, 2, 3]])
    path = tmp_path / "mesh.npz"
    np.savez(path, points=points, triangles=triangles)
    original = load_terrain(path)
    clipped = load_terrain(path, terrain_options={"boundary": [(1, 1), (9, 1), (9, 9), (1, 9)]})
    assert original.import_report["terrain_sha256"] != clipped.import_report["terrain_sha256"]
    assert clipped.import_report["topology"] == "existing_mesh_explicit_clip"
    assert len(set(map(tuple, clipped.points[:, :2]))) == len(clipped.points)
    assert np.allclose(clipped.points[:, 2], clipped.points[:, 0]-2*clipped.points[:, 1])
    tri = clipped.points[clipped.triangles, :2]
    assert np.abs(np.cross(tri[:, 1]-tri[:, 0], tri[:, 2]-tri[:, 0])).sum()/2 == pytest.approx(64.)


def test_portable_cache_reloads_sources_constraints_and_exact_mesh(tmp_path):
    def populate(doc):
        scattered(doc)
        doc.modelspace().add_line((400000, 3000002.5, -5), (400010, 3000007.5, -5), dxfattribs={"layer": "SQX"})
    source = make_dxf(tmp_path, populate)
    tin = load_terrain(source)
    path = tmp_path / "portable.npz"
    save_terrain(tin, path)
    reloaded = load_terrain(path)
    assert np.array_equal(reloaded.points, tin.points)
    assert np.array_equal(reloaded.triangles, tin.triangles)
    assert reloaded.source_contours == tin.source_contours
    assert np.array_equal(reloaded.measured_points, tin.measured_points)
    assert reloaded.constraint_edges == tin.constraint_edges
    assert reloaded.point_source_identities == tin.point_source_identities
    assert reloaded.contour_source_identities == tin.contour_source_identities
    assert reloaded.import_report["terrain_sha256"] == tin.import_report["terrain_sha256"]


def test_survey_mesh_removes_generated_sliver_and_preserves_other_faces(tmp_path):
    source = tmp_path / "survey.csv"
    source.write_text("x,y,z\n-1,0,100\n0,1e-13,100\n1,0,100\n0,1,100\n", encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    expected_points = [(-1., 0., 100.), (0., 1e-13, 100.), (1., 0., 100.), (0., 1., 100.)]

    tin = load_terrain(source, terrain_options={"automatic_boundary": False, "filter_elevation_outliers": False})

    assert set(map(tuple, tin.measured_points)) == set(expected_points)
    actual_faces = {frozenset(map(tuple, tin.points[face])) for face in tin.triangles}
    assert actual_faces == {
        frozenset(expected_points[index] for index in (0, 1, 3)),
        frozenset(expected_points[index] for index in (1, 2, 3)),
    }
    report = tin.import_report["degenerate_projected_faces_filtered"]
    assert report["face_count"] == 1
    assert report["removed_projected_area_m2"] == pytest.approx(1e-13, rel=1e-12, abs=0)
    assert hashlib.sha256(source.read_bytes()).hexdigest() == digest

    # Validation of a prebuilt mesh remains strict.
    malformed = tmp_path / "prebuilt.npz"
    np.savez(malformed, points=expected_points, triangles=[[0, 1, 3], [1, 2, 3], [0, 1, 2]])
    with pytest.raises(ValueError, match="平面投影退化"):
        load_terrain(malformed)


def test_cancellation_stops_import_without_modifying_source(tmp_path):
    path = make_dxf(tmp_path, scattered)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    with pytest.raises(InterruptedError):
        load_terrain(path, cancelled=lambda: True)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == digest


def test_dxf_path_never_imports_rhino_bridge_or_solid_calculator(tmp_path, monkeypatch):
    import builtins
    path = make_dxf(tmp_path, scattered)
    original_import = builtins.__import__

    def guarded(name, *args, **kwargs):
        assert name not in ("Rhino", "rhino3dm", "土石方计算.services.network_calculator")
        assert not name.startswith("土石方计算.bridge")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guarded)
    tin = load_terrain(path)
    assert tin.import_report["uses_rhino"] is False


def test_dwg_conversion_uses_copied_readonly_library_isolated_profile(tmp_path, monkeypatch):
    from 土石方计算.io import terrain_preprocessor as module
    core = tmp_path / "AutoCAD" / "accoreconsole.exe"
    core.parent.mkdir()
    core.write_bytes(b"fixture")
    (core.parent / "Drawing1.dwg").write_bytes(b"template")
    source, output = tmp_path / "source.dwg", tmp_path / "output.dxf"
    source.write_bytes(b"original")
    calls = []

    def run(arguments, **options):
        calls.append((arguments, options))
        if arguments[0] == core:
            config = json.loads(open(options["env"]["QX_SURVEY_EXPORT_CONFIG"], encoding="utf-8").read())
            assert config["source"] != str(source)
            from pathlib import Path
            Path(config["output"]).write_bytes(b"converted")
            Path(config["report"]).write_text(json.dumps({"passed": True}), encoding="utf-8")
            text = (Path(options["cwd"]) / "QxSurveyExport.cs").read_text()
            assert "OpenForReadAndReadShare" in text
            assert "DxfOut" in text
        return 0

    monkeypatch.setattr(module, "_run", run)
    report = module.convert_dwg_to_dxf(source, output, core_console=core)
    assert report["source_unchanged"]
    assert source.read_bytes() == b"original"
    assert "/isolate" in calls[1][0]
    assert report["uses_rhino"] is False
