"""测量范围和明显高程错误的独立回归，检查实际可查询三角面。"""

import numpy as np
import pytest

from 土石方计算.core.tin_builder import TINBuilder
from 土石方计算.core.tin_interpolator import TINInterpolator
from 土石方计算.models.terrain import ConstraintEdge, TerrainPoint


def grid(xs=range(9), ys=range(9), z=lambda x, y: 100.0):
    return [TerrainPoint(float(x), float(y), float(z(x, y))) for x in xs for y in ys]


def build(points, **options):
    builder = TINBuilder()
    builder.add_elevation_points(points)
    return builder.build(**options)


def test_automatic_range_does_not_bridge_separate_measurements():
    points = grid(range(5), range(5)) + grid(range(50, 55), range(5))
    tin = build(points)
    query = TINInterpolator(tin)
    assert query.query(2, 2) == pytest.approx(100)
    assert query.query(52, 2) == pytest.approx(100)
    assert query.query(25, 2) is None
    assert tin.boundary_report["removed_face_count"] > 0
    assert len(tin.points) == len(points)


def test_automatic_range_removes_wide_concave_cross_connections():
    points = [point for point in grid(range(21), range(21))
              if point.x <= 3 or point.x >= 17 or point.y >= 17]
    tin = build(points)
    query = TINInterpolator(tin)
    assert query.query(1, 5) == pytest.approx(100)
    assert query.query(19, 5) == pytest.approx(100)
    assert query.query(10, 19) == pytest.approx(100)
    assert query.query(10, 5) is None


def test_automatic_range_discards_remote_unsupported_vertex():
    points = grid(range(5), range(5)) + [TerrainPoint(1000, 2, 100)]
    tin = build(points)
    assert tin.num_points == 25
    assert tin.get_bbox() == (0.0, 0.0, 4.0, 4.0)
    assert TINInterpolator(tin).query(500, 2) is None
    assert tin.boundary_report["removed_unreferenced_point_count"] == 1


def test_automatic_range_retains_genuine_sparse_measurements():
    points = grid(range(11), range(11)) + grid(range(10, 51, 10), range(0, 41, 10))
    unique = {(point.x, point.y, point.z): point for point in points}
    tin = build(list(unique.values()))
    assert tin.num_points == len(unique)
    assert TINInterpolator(tin).query(45, 35) == pytest.approx(100)


def test_dense_contour_vertices_do_not_erase_space_between_lines():
    pytest.importorskip("triangle")
    builder = TINBuilder()
    for y in (0, 20):
        points = [TerrainPoint(x, y, 100, source="contour") for x in range(101)]
        builder.add_contour_points(points, [ConstraintEdge(i, i + 1) for i in range(100)])
    tin = builder.build()
    assert tin.num_points == 202
    assert len(tin.constraint_edges) == 200
    assert TINInterpolator(tin).query(50, 10) == pytest.approx(100)


def test_independent_scatter_domain_protects_mixed_density_without_restoring_external_bridges():
    """增加密等高线不能缩掉散点已支持的测区，也不能恢复两测区之间外跨面。"""
    pytest.importorskip("triangle")
    builder = TINBuilder()
    for shift in (0, 200):
        builder.add_elevation_points(grid(range(shift, shift+41, 10), range(0, 41, 10)))
        for y in (.1, 19.9, 20.1, 39.9):
            points = [TerrainPoint(float(x), y, 100, source="contour")
                      for x in np.arange(shift, shift+40.001, .2)]
            builder.add_contour_points(points, [ConstraintEdge(i, i+1) for i in range(len(points)-1)])
    # 复现旧混密度判据确实会误剥，避免只验证一个原本就通过的场景。
    previous = builder._run_cdt()
    TINBuilder._clip_automatic_boundary(previous, 4)
    probes = np.asarray([[x, y] for x in (1, 5, 15, 25, 35, 39, 201, 215, 235, 239)
                         for y in (1, 5, 10, 20, 30, 35, 39)])
    assert np.isnan(TINInterpolator(previous).query_batch(probes)).any()
    corrected = builder.build(filter_outliers=False)
    np.testing.assert_allclose(TINInterpolator(corrected).query_batch(probes), 100, atol=1e-9)
    assert TINInterpolator(corrected).query(120, 20) is None
    assert corrected.boundary_report["independent_scatter_supported_face_count"] > 0
    assert corrected.boundary_report["removed_face_count"] > 0
    # 保留的每个面仍完全处于两独立散点支持域之一；不增点、不改高程。
    xyz = corrected.points[corrected.triangles]
    assert np.all(np.all(xyz[:, :, 0] <= 40+1e-9, axis=1)
                  | np.all(xyz[:, :, 0] >= 200-1e-9, axis=1))
    assert set(map(tuple, corrected.points)).issubset({(p.x, p.y, p.z) for p in builder._terrain_points})


def test_cache_signature_includes_independent_measurement_roles():
    first, second = TINBuilder(), TINBuilder()
    points = grid(range(3), range(3))
    first.add_elevation_points(points)
    second.add_contour_points(points, [])
    assert first._build_signature(False, 3) != second._build_signature(False, 3)


def test_dense_closed_five_lobe_contours_preserve_entire_center_coverage():
    """沿线 0.05 m 的密闭等高线不能把中心合法扇形误判成测区外部。"""
    pytest.importorskip("triangle")
    builder = TINBuilder()
    builder.add_elevation_points([TerrainPoint(0, 0, 100)])
    input_count = 1
    for radius in range(10, 101, 10):
        count = int(np.ceil(2 * np.pi * radius / 0.05))
        angles = np.arange(count) * 2 * np.pi / count
        radii = radius * (1 + 0.2 * np.cos(5 * angles))
        points = [TerrainPoint(float(r * np.cos(angle)), float(r * np.sin(angle)), 100,
                               source="contour") for r, angle in zip(radii, angles)]
        builder.add_contour_points(points, [ConstraintEdge(i, (i + 1) % count) for i in range(count)])
        input_count += count
    tin = builder.build()
    assert tin.num_points == input_count
    assert tin.boundary_report["retained_internal_candidate_face_count"] > 0
    angles = np.arange(80) * 2 * np.pi / 80
    query_points = np.vstack([np.column_stack((radius * np.cos(angles), radius * np.sin(angles)))
                              for radius in (0.5, 2.0, 4.0, 6.0, 7.5)])
    elevations = TINInterpolator(tin).query_batch(query_points)
    assert np.isfinite(elevations).all()
    np.testing.assert_allclose(elevations, 100, atol=1e-9)


def test_default_cleanup_removes_spike_on_flat_ground_even_with_zero_iqr():
    points = grid() + [TerrainPoint(3.5, 3.5, 10000)]
    tin = build(points)
    assert tin.num_points == 81
    assert np.all(tin.points[:, 2] == 100)
    assert tin.quality_report["removed_point_count"] == 1


def test_real_steep_slope_and_negative_elevations_are_preserved():
    points = grid(range(0, 81, 10), range(0, 81, 10), lambda x, y: -120 + 3 * x + 2 * y)
    tin = build(points)
    assert tin.num_points == len(points)
    assert tin.quality_report["removed_vertex_count"] == 0
    assert np.min(tin.points[:, 2]) == -120
    assert np.max(tin.points[:, 2]) == 280
    assert TINInterpolator(tin).query(35, 35) == pytest.approx(55)


def test_wrong_connected_contour_is_removed_whole_and_remaining_edges_remap():
    pytest.importorskip("triangle")
    builder = TINBuilder()
    background = grid(range(0, 81, 10), range(0, 81, 10))
    builder.add_elevation_points(background)
    valid = [TerrainPoint(x, 15, 100, source="contour") for x in range(5, 76, 10)]
    invalid = [TerrainPoint(x, 35, 1000, source="contour") for x in range(5, 76, 10)]
    edges = [ConstraintEdge(i, i + 1) for i in range(7)]
    builder.add_contour_points(valid, edges)
    builder.add_contour_points(invalid, edges)
    tin = builder.build()
    assert tin.quality_report["removed_contour_count"] == 1
    assert tin.quality_report["removed_vertex_count"] == len(invalid)
    assert tin.num_points == len(background) + len(valid)
    assert len(tin.constraint_edges) == len(edges)
    assert all(tin.points[edge.i, 1] == 15 and tin.points[edge.j, 1] == 15
               for edge in tin.constraint_edges)
    assert len(builder._terrain_points) == len(background) + len(valid) + len(invalid)


def test_outlier_without_nearby_evidence_is_retained_by_quality_filter():
    builder = TINBuilder()
    builder.add_elevation_points(grid() + [TerrainPoint(10000, 10000, -10000)])
    assert builder.filter_outliers() == 0
    assert builder.quality_report["retained_insufficient_evidence_count"] > 0


def test_cache_roundtrip_keeps_reports_and_original_input(tmp_path, monkeypatch):
    builder = TINBuilder()
    builder.add_elevation_points(grid() + [TerrainPoint(3.5, 3.5, 10000)])
    path = str(tmp_path / "terrain.npz")
    first = builder.build(cache_path=path)
    signature = builder._build_signature(True, 3)
    assert builder._cache_is_valid(path, [], signature)
    assert len(builder._terrain_points) == 82
    monkeypatch.setattr(TINBuilder, "_run_cdt", lambda self: pytest.fail("相同原始输入应命中已验收缓存"))
    second = builder.build(cache_path=path)
    np.testing.assert_array_equal(first.points, second.points)
    np.testing.assert_array_equal(first.triangles, second.triangles)
    assert first.quality_report == second.quality_report
    assert first.boundary_report == second.boundary_report


@pytest.mark.parametrize("options", [
    {"auto_boundary": False}, {"boundary_gap_factor": 5},
    {"filter_outliers": False}, {"outlier_absolute_error_m": 30},
])
def test_range_and_quality_parameters_invalidate_cache(tmp_path, options):
    builder = TINBuilder()
    builder.add_elevation_points(grid())
    path = str(tmp_path / "terrain.npz")
    builder.build(cache_path=path)
    values = {"filter_outliers": True, "outlier_iqr_factor": 3.0,
              "auto_boundary": True, "boundary_gap_factor": 4.0,
              "outlier_absolute_error_m": 20.0, **options}
    assert not builder._cache_is_valid(path, [], builder._build_signature(**values))


def test_legacy_build_thread_keeps_appended_cloud_and_uses_shifted_coordinates():
    from 土石方计算.ui.panel_handlers import _TINBuildThread
    points = np.array([[0, 0, 100], [1, 0, 100], [0, 1, 100], [1, 1, 100]], dtype=float)
    # 旧输入可能只记载等高线的来源列表；数值点表包含新增点，必须全部建网。
    source = [TerrainPoint(1000, 1000, 100), TerrainPoint(1001, 1000, 100)]
    thread = _TINBuildThread(points, tp_list=source, edges=[ConstraintEdge(0, 1)])
    output, errors = [], []
    thread.finished.connect(output.append)
    thread.error.connect(errors.append)
    thread.run()
    assert not errors
    assert len(output) == 1
    assert output[0].num_points == 4
    assert output[0].get_bbox() == (0.0, 0.0, 1.0, 1.0)


def legacy_panel(path):
    from types import SimpleNamespace

    def text_control(value):
        return SimpleNamespace(text=lambda: value, currentText=lambda: value, value=lambda: value)

    return SimpleNamespace(
        _fmt=text_control("CSV/TXT (X,Y,Z)"), _terrain_path=text_control(str(path)),
        _ox=text_control(1000), _oy=text_control(2000),
        _terrain_lbl=SimpleNamespace(setText=lambda _: None),
        _tin_stat=SimpleNamespace(setText=lambda _: None),
        _btn_tin=SimpleNamespace(setEnabled=lambda _: None),
        _log_msg=lambda *args: None, _infobar=lambda *args: None,
        _terrain_tp_list=[TerrainPoint(99999, 99999, 100)],
        _terrain_edges=[ConstraintEdge(0, 0)], _terrain_src_files=["old.dxf"],
    )


def test_legacy_file_load_resets_sources_and_shifts_all_point_representations(tmp_path):
    from 土石方计算.ui.panel_handlers import _EarthworkPanelHandlers
    path = tmp_path / "points.csv"
    path.write_text("1000,2000,100\n1001,2000,100\n1000,2001,100\n1001,2001,100\n")
    panel = legacy_panel(path)
    _EarthworkPanelHandlers._on_load_terrain(panel)
    assert panel._terrain_src_files == [str(path)]
    assert panel._terrain_edges == []
    np.testing.assert_array_equal(panel._terrain_pts,
                                  [[point.x, point.y, point.z] for point in panel._terrain_tp_list])
    assert panel._terrain_pts[:, :2].max() == 1


def test_legacy_append_counts_cloud_points_in_later_constraint_indices(tmp_path, monkeypatch):
    from 土石方计算.ui.panel_handlers import _EarthworkPanelHandlers
    from 土石方计算.io.dxf_terrain_reader import DXFTerrainReader
    path = tmp_path / "contour.dxf"
    path.write_text("mock DXF source")
    panel = legacy_panel(path)
    panel._terrain_pts = np.array([[0, 0, 100], [1, 0, 100]], dtype=float)
    panel._terrain_tp_list = [TerrainPoint(0, 0, 100), TerrainPoint(1, 0, 100)]
    panel._terrain_edges = []
    panel._fmt.currentText = lambda: "DXF 等高线"
    panel._layer_name = type("Text", (), {"text": lambda self: "SQX"})()
    panel._contour_step = type("Step", (), {"value": lambda self: 1})()
    monkeypatch.setattr(DXFTerrainReader, "__init__", lambda self, path: None)
    monkeypatch.setattr(DXFTerrainReader, "read_contours", lambda *args, **kwargs:
                        ([TerrainPoint(1000, 2001, 100), TerrainPoint(1001, 2001, 100)],
                         [ConstraintEdge(0, 1)]))
    _EarthworkPanelHandlers._on_append_terrain(panel)
    assert panel._terrain_edges == [ConstraintEdge(2, 3)]
    np.testing.assert_array_equal(panel._terrain_pts,
                                  [[point.x, point.y, point.z] for point in panel._terrain_tp_list])
