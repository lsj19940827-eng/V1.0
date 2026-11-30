# -*- coding: utf-8 -*-
"""
单元测试：TINBuilder + TINInterpolator

覆盖：
- CDT 构建（点数/三角形数量正确）
- 约束边是否被保留（等高线约束验证）
- 高程插值精度（已知点误差为 0）
- 批量插值 vs 逐点插值一致性
- 超范围点返回 None / nan
- 缓存 save/load 往返一致
"""

import math
import os
import tempfile
import numpy as np
import pytest

from 土石方计算.models.terrain import TerrainPoint, ConstraintEdge, TINModel
from 土石方计算.core.tin_builder import TINBuilder
from 土石方计算.core.tin_interpolator import TINInterpolator


# ============================================================
# 测试数据工厂
# ============================================================

def make_grid_points(nx: int = 5, ny: int = 5,
                     z_fn=None) -> list[TerrainPoint]:
    """生成规则网格高程点"""
    if z_fn is None:
        z_fn = lambda x, y: 100.0 + 0.01 * x + 0.02 * y
    pts = []
    for i in range(nx):
        for j in range(ny):
            x, y = float(i * 10), float(j * 10)
            pts.append(TerrainPoint(x=x, y=y, z=z_fn(x, y)))
    return pts


def make_contour_ring(cx: float, cy: float, r: float,
                      z: float, n: int = 8):
    """生成一条圆形等高线（离散化为 n 个点 + 约束边）"""
    pts = []
    for k in range(n):
        angle = 2 * math.pi * k / n
        pts.append(TerrainPoint(
            x=cx + r * math.cos(angle),
            y=cy + r * math.sin(angle),
            z=z, source="contour"
        ))
    edges = [ConstraintEdge(i=k, j=(k + 1) % n) for k in range(n)]
    return pts, edges


# ============================================================
# TINBuilder 测试
# ============================================================

class TestTINBuilder:

    def _build_simple_tin(self) -> TINModel:
        builder = TINBuilder()
        pts = make_grid_points(5, 5)
        builder.add_elevation_points(pts)
        return builder.build()

    def test_build_returns_non_empty_tin(self):
        tin = self._build_simple_tin()
        assert not tin.is_empty
        assert tin.num_points >= 25
        assert tin.num_triangles > 0

    def test_spatial_index_built(self):
        tin = self._build_simple_tin()
        assert tin.spatial_index is not None

    def test_constraint_edges_preserved(self):
        """等高线约束边应被 CDT 保留（三角形边中存在对应点对）"""
        pytest.importorskip("triangle", reason="约束三角剖分必须安装 triangle")
        builder = TINBuilder()
        ring_pts, ring_edges = make_contour_ring(20, 20, 10, 105.0, n=8)
        builder.add_contour_points(ring_pts, ring_edges)
        bg_pts = make_grid_points(6, 6, z_fn=lambda x, y: 100.0)
        # 测试有效地形，背景点不能在同一平面位置另给冲突高程。
        bg_pts = [p for p in bg_pts if all(math.hypot(p.x - q.x, p.y - q.y) > 1e-6
                                         for q in ring_pts)]
        builder.add_elevation_points(bg_pts)
        tin = builder.build()
        assert tin.num_triangles > 0
        mesh_edges = {frozenset((int(a), int(b)))
                      for tri in tin.triangles
                      for a, b in ((tri[0], tri[1]), (tri[1], tri[2]), (tri[2], tri[0]))}
        assert len(tin.constraint_edges) == len(ring_edges)
        assert all(frozenset((e.i, e.j)) in mesh_edges for e in tin.constraint_edges)
        expected = {frozenset(((round(ring_pts[e.i].x, 8), round(ring_pts[e.i].y, 8)),
                               (round(ring_pts[e.j].x, 8), round(ring_pts[e.j].y, 8))))
                    for e in ring_edges}
        assert constraint_coordinates(tin) == expected

    def test_constraints_reject_missing_triangle(self, monkeypatch):
        """缺少约束引擎时必须明确失败，禁止静默丢弃约束边。"""
        import sys
        monkeypatch.setitem(sys.modules, "triangle", None)
        builder = TINBuilder()
        points, edges = make_contour_ring(0, 0, 10, 100)
        builder.add_contour_points(points, edges)
        with pytest.raises(ImportError, match="不能降级"):
            builder.build()

    def test_insufficient_points_raises(self):
        builder = TINBuilder()
        builder.add_elevation_points([
            TerrainPoint(0, 0, 100),
            TerrainPoint(1, 0, 101),
        ])
        with pytest.raises(ValueError, match="点数不足"):
            builder.build()

    def test_cache_roundtrip(self):
        builder = TINBuilder()
        builder.add_elevation_points(make_grid_points(4, 4))
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_path = os.path.join(tmpdir, "tin.npz")
            tin1 = builder.build(cache_path=cache_path)
            # 第二次应命中缓存
            builder2 = TINBuilder()
            builder2.add_elevation_points(make_grid_points(4, 4))
            tin2 = builder2.build(cache_path=cache_path)
            np.testing.assert_array_equal(tin1.points, tin2.points)
            np.testing.assert_array_equal(tin1.triangles, tin2.triangles)

    def test_deduplicate_does_not_crash(self):
        """含重复点时应正常构建（不报错）"""
        builder = TINBuilder()
        pts = make_grid_points(3, 3)
        pts.append(pts[0])  # 添加重复点
        builder.add_elevation_points(pts)
        tin = builder.build()
        assert not tin.is_empty

    def test_deduplication_mapping_uses_actual_output_order(self):
        points = np.array([[9., 9.], [0., 0.], [1., 0.], [9., 9.], [0., 0.]])
        unique, mask, mapping = TINBuilder._deduplicate_points(points)
        np.testing.assert_array_equal(unique, points[mask])
        np.testing.assert_array_equal(unique[mapping], points)

    def test_open_constraints_after_append_and_duplicate(self):
        pytest.importorskip("triangle")
        builder = TINBuilder()
        builder.add_elevation_points([TerrainPoint(1, 1, 10), TerrainPoint(0, 0, 10)])
        builder.add_contour_points(
            [TerrainPoint(1, 0, 10), TerrainPoint(0, 1, 10), TerrainPoint(1, 1, 10)],
            [ConstraintEdge(0, 1), ConstraintEdge(1, 2)])
        model = builder.build()
        assert model.num_triangles == 2
        assert constraint_coordinates(model) == {
            frozenset(((1., 0.), (0., 1.))), frozenset(((0., 1.), (1., 1.)))}

    def test_existing_vertex_splits_constraint_with_correct_indices(self):
        pytest.importorskip("triangle")
        builder = TINBuilder()
        builder.add_contour_points(
            [TerrainPoint(0, 0, 10), TerrainPoint(2, 0, 10), TerrainPoint(0, 2, 10),
             TerrainPoint(2, 2, 10), TerrainPoint(1, 1, 10)], [ConstraintEdge(0, 3)])
        model = builder.build()
        assert constraint_coordinates(model) == {
            frozenset(((0., 0.), (1., 1.))), frozenset(((1., 1.), (2., 2.)))}

    def test_crossing_constraints_reject_unknown_new_vertex_elevation(self):
        pytest.importorskip("triangle")
        builder = TINBuilder()
        builder.add_contour_points(
            [TerrainPoint(0, 0, 10), TerrainPoint(1, 0, 10),
             TerrainPoint(1, 1, 10), TerrainPoint(0, 1, 10)],
            [ConstraintEdge(0, 2), ConstraintEdge(1, 3)])
        with pytest.raises(ValueError, match="新增顶点"):
            builder.build()

    def test_duplicate_xy_with_conflicting_z_is_rejected(self):
        builder = TINBuilder()
        builder.add_elevation_points([TerrainPoint(0, 0, 0), TerrainPoint(1, 0, 0),
                                     TerrainPoint(0, 1, 0), TerrainPoint(0, 0, 1)])
        with pytest.raises(ValueError, match="冲突高程"):
            builder.build()


def constraint_coordinates(model):
    """用真实平面坐标核对约束边，避免只比较错误索引却误判通过。"""
    return {frozenset((tuple(np.round(model.points[e.i, :2], 8)),
                       tuple(np.round(model.points[e.j, :2], 8)))) for e in model.constraint_edges}


class TestTINCacheIdentity:

    @staticmethod
    def _builder(height=10, edge=None):
        builder = TINBuilder()
        builder.add_contour_points(
            [TerrainPoint(0, 0, height), TerrainPoint(1, 0, height),
             TerrainPoint(1, 1, height), TerrainPoint(0, 1, height)],
            [] if edge is None else [ConstraintEdge(*edge)])
        return builder

    def test_cache_roundtrip_preserves_constraints_and_uses_cache(self, monkeypatch):
        pytest.importorskip("triangle")
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "tin.npz")
            original = self._builder(edge=(0, 2)).build(cache_path=path)
            reader = self._builder(edge=(0, 2))
            monkeypatch.setattr(reader, "_run_cdt", lambda: pytest.fail("相同输入应命中缓存"))
            restored = reader.build(cache_path=path)
            assert restored.constraint_edges == original.constraint_edges
            assert constraint_coordinates(restored) == constraint_coordinates(original)

    @pytest.mark.parametrize("change", ["points", "edges", "filter", "iqr"])
    def test_cache_changes_with_inputs_and_parameters(self, change):
        pytest.importorskip("triangle")
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "tin.npz")
            initial = self._builder(edge=(0, 2))
            initial.build(cache_path=path, filter_outliers=False)
            initial_signature = initial._build_signature(False, 3.0)
            builder = self._builder(height=11 if change == "points" else 10,
                                    edge=(1, 3) if change == "edges" else (0, 2))
            use_filter = change == "filter"
            iqr = 2.0 if change == "iqr" else 3.0
            assert builder._build_signature(use_filter, iqr) != initial_signature
            assert not builder._cache_is_valid(path, [], builder._build_signature(use_filter, iqr))
            updated = builder.build(cache_path=path, filter_outliers=use_filter, outlier_iqr_factor=iqr)
            if change == "points":
                assert np.all(updated.points[:, 2] == 11)
            if change == "edges":
                assert constraint_coordinates(updated) == {frozenset(((1., 0.), (0., 1.)))}

    def test_old_unsigned_cache_is_rebuilt(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "tin.npz")
            np.savez_compressed(path, points=np.zeros((3, 3)), triangles=np.array([[0, 1, 2]]),
                                source_files=np.array([], dtype=str), source_mtimes=np.array([]))
            builder = self._builder()
            restored = builder.build(cache_path=path)
            assert np.all(restored.points[:, 2] == 10)
            with np.load(path, allow_pickle=False) as saved:
                assert "cache_signature" in saved.files

    def test_filter_build_preserves_original_input_identity(self):
        builder = TINBuilder()
        builder.add_elevation_points(make_grid_points(4, 4))
        builder.add_elevation_points([TerrainPoint(15, 15, 10000)])
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "tin.npz")
            first = builder.build(cache_path=path, filter_outliers=True)
            assert len(builder._terrain_points) == 17
            assert first.num_points == 16
            signature = builder._build_signature(True, 3.0)
            assert builder._cache_is_valid(path, [], signature)


# ============================================================
# TINInterpolator 测试
# ============================================================

class TestTINInterpolator:

    def test_auto_keeps_supplied_diagonal_and_holes(self):
        """同一四点的两种对角线有不同高程，必须使用指定的三角拓扑。"""
        points = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 1], [0, 1, 0]], dtype=float)
        tin = TINModel(points=points, triangles=np.array([[0, 1, 2], [0, 2, 3]]),
                       constraint_edges=[ConstraintEdge(0, 2)])
        interp = TINInterpolator(tin)
        assert interp.backend == "matplotlib"
        assert interp.query(0.5, 0.5) == pytest.approx(0.5)
        assert interp.query(0.75, 0.25) == pytest.approx(0.25)
        partial = TINModel(points=points, triangles=np.array([[0, 1, 2]]))
        assert TINInterpolator(partial).query(0.1, 0.9) is None

    def test_startinpy_backend_is_rejected(self):
        tin, _ = self._build_tin_and_interp()
        with pytest.raises(ValueError, match="丢失已有 TIN 约束边"):
            TINInterpolator(tin, backend="startinpy")

    def _build_tin_and_interp(self, z_fn=None) -> tuple[TINModel, TINInterpolator]:
        if z_fn is None:
            z_fn = lambda x, y: 100.0 + 0.5 * x + 0.3 * y
        builder = TINBuilder()
        builder.add_elevation_points(make_grid_points(6, 6, z_fn=z_fn))
        tin = builder.build()
        interp = TINInterpolator(tin, backend="matplotlib")  # 不依赖 startinpy
        return tin, interp

    def test_query_known_vertex_exact(self):
        """查询 TIN 节点本身，高程误差应为 0"""
        z_fn = lambda x, y: 100.0 + 0.5 * x + 0.3 * y
        tin, interp = self._build_tin_and_interp(z_fn)
        for pt in tin.points[:5]:
            z_queried = interp.query(pt[0], pt[1])
            assert z_queried is not None
            assert abs(z_queried - pt[2]) < 0.01, (
                f"节点高程误差过大: {z_queried} vs {pt[2]}"
            )

    def test_query_interior_point(self):
        """查询 TIN 内部点，线性插值应近似平面方程"""
        z_fn = lambda x, y: 100.0 + 0.5 * x + 0.3 * y
        _, interp = self._build_tin_and_interp(z_fn)
        # 网格中心点（插值）
        z = interp.query(22.5, 22.5)
        z_expected = z_fn(22.5, 22.5)
        assert z is not None
        assert abs(z - z_expected) < 0.5   # 线性 TIN 对平面精确

    def test_query_outside_returns_none(self):
        """TIN 范围外的点应返回 None"""
        _, interp = self._build_tin_and_interp()
        z = interp.query(9999.0, 9999.0)
        assert z is None

    def test_batch_consistent_with_single(self):
        """批量查询与逐点查询结果一致"""
        _, interp = self._build_tin_and_interp()
        test_pts = [(5.0, 5.0), (10.0, 20.0), (30.0, 10.0)]
        single = [interp.query(x, y) for x, y in test_pts]
        batch = interp.query_batch(np.array(test_pts))
        for s, b in zip(single, batch):
            if s is None:
                assert np.isnan(b)
            else:
                assert abs(s - b) < 1e-9

    def test_empty_tin_raises(self):
        with pytest.raises(ValueError, match="TINModel 为空"):
            TINInterpolator(TINModel())

    @pytest.mark.parametrize("n_pts", [1000, 10000])
    def test_batch_performance(self, n_pts, benchmark):
        """批量查询性能：10000 点 < 1s（benchmark 模式）"""
        _, interp = self._build_tin_and_interp()
        rng = np.random.default_rng(42)
        pts = rng.uniform(0, 40, size=(n_pts, 2))
        benchmark(interp.query_batch, pts)
