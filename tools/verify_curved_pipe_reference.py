"""独立三角面竖直棱柱积分复核曲管与直纹垫层交叠，不读取生产布尔量。"""
from __future__ import annotations
import argparse
import hashlib
import importlib.util
import json
import math
from pathlib import Path
import time
import numpy as np
from shapely import polygons
from shapely.geometry import Polygon
from shapely.strtree import STRtree


def clip(poly, a, b, c):
    """保留二维线性半空间大于等于零的一侧。"""
    if not poly:
        return []
    out = []
    first = poly[-1]
    fd = a * first[0] + b * first[1] + c
    for last in poly:
        ld = a * last[0] + b * last[1] + c
        if (fd >= 0) != (ld >= 0):
            t = fd / (fd - ld)
            out.append((first[0] + t * (last[0] - first[0]), first[1] + t * (last[1] - first[1])))
        if ld >= 0:
            out.append(last)
        first, fd = last, ld
    return out


def integral(poly, a=0.0, b=0.0, c=1.0):
    """多边形上一次函数的解析面积积分。"""
    if len(poly) < 3:
        return 0.0
    value = 0.0
    first = poly[-1]
    for last in poly:
        cross = first[0] * last[1] - first[1] * last[0]
        value += cross * (a * (first[0] + last[0]) + b * (first[1] + last[1]) + 3 * c) / 6
        first = last
    return value


def projected_faces(vertices, faces):
    triangle = vertices[faces]
    normals = np.cross(triangle[:, 1] - triangle[:, 0], triangle[:, 2] - triangle[:, 0])
    selected = abs(normals[:, 2]) > 1e-14
    triangle, normals = triangle[selected], normals[selected]
    sign = np.sign(normals[:, 2])
    plane = np.column_stack((-normals[:, 0] / normals[:, 2], -normals[:, 1] / normals[:, 2],
                             np.einsum('ij,ij->i', normals, triangle[:, 0]) / normals[:, 2]))
    xy = triangle[:, :, :2].copy()
    xy[sign < 0] = xy[sign < 0, ::-1]
    return xy, plane, sign, STRtree(polygons(xy))


def section_world(section, ring, anchor):
    origin, lateral = np.asarray(section['origin']), np.asarray(section['lateral'])
    return np.asarray([[origin[0] + lateral[0] * x, origin[1] + lateral[1] * x, z]
                       for x, z in ring[:-1]]) - anchor


def material_cells(sections, anchor, subdivisions):
    """构造直纹顶面的平面逼近，并给出其四面体包络误差上界。"""
    cells, error_bound, exact_volume = [], 0.0, 0.0
    for first, last in zip(sections, sections[1:]):
        assert len(first['measured']) == len(last['measured']) == 1
        a, b = section_world(first, first['measured'][0], anchor), section_world(last, last['measured'][0], anchor)
        assert a.shape == b.shape == (4, 3)
        thickness = a[2, 2] - a[1, 2]
        assert thickness > 0 and abs(b[2, 2] - b[1, 2] - thickness) < 1e-10
        assert np.max(abs(a[[0, 1], :2] - a[[3, 2], :2])) < 1e-10
        assert np.max(abs(b[[0, 1], :2] - b[[3, 2], :2])) < 1e-10
        for index in range(subdivisions):
            u0, u1 = index / subdivisions, (index + 1) / subdivisions
            start, end = (1 - u0) * a + u0 * b, (1 - u1) * a + u1 * b
            top = np.asarray([start[2], start[3], end[3], end[2]])
            # 双线性顶面位于四个顶角的凸包中；两种对角剖分顶面间体积即此四面体体积。
            error_bound += abs(np.linalg.det(top[1:] - top[0])) / 6
            footprint = Polygon(top[:, :2])
            assert footprint.is_valid and footprint.area > 0 and abs(footprint.convex_hull.area - footprint.area) < 1e-10
            exact_volume += footprint.area * thickness
            for ids in ((0, 1, 2), (0, 2, 3)):
                triangle = top[list(ids)]
                edge1, edge2 = triangle[1, :2] - triangle[0, :2], triangle[2, :2] - triangle[0, :2]
                if edge1[0] * edge2[1] - edge1[1] * edge2[0] < 0:
                    triangle = triangle[::-1]
                plane = np.linalg.solve(np.column_stack((triangle[:, :2], np.ones(3))), triangle[:, 2])
                cells.append((triangle[:, :2], plane, thickness))
    return cells, error_bound, exact_volume


def overlap(prepared, cells):
    xy, pipe_planes, signs, tree = prepared
    values, candidates = [], 0
    for cell_index, (triangle, top, thickness) in enumerate(cells):
        ids = tree.query(Polygon(triangle), predicate='intersects')
        candidates += len(ids)
        # 闭合网格的上下投影覆盖数相等，满厚度常数项相消。
        # 保留所有法向方向，精确积分“面片以上的垫层厚度”，不假定只存在一条竖向交段。
        if len(ids):
            difference = top[None, :] - pipe_planes[ids]
            depth = np.einsum('nij,nj->ni', xy[ids], difference[:, :2]) + difference[:, 2, None]
            ids = ids[depth.max(axis=1) > 0]
        lines = []
        for a, b in zip(triangle, np.roll(triangle, -1, axis=0)):
            edge = b - a
            lines.append((-edge[1], edge[0], edge[1] * a[0] - edge[0] * a[1]))
        cell_values = []
        for index in ids:
            poly = [tuple(point) for point in xy[index]]
            for line in lines:
                poly = clip(poly, *line)
                if len(poly) < 3:
                    break
            if len(poly) < 3:
                continue
            depth = top - pipe_planes[index]
            above_thickness = depth.copy()
            above_thickness[2] -= thickness
            distances = [depth[0] * p[0] + depth[1] * p[1] + depth[2] for p in poly]
            if min(distances) >= thickness:
                part = thickness * integral(poly)
            elif max(distances) <= 0:
                part = 0.0
            else:
                part = integral(clip(poly, *depth), *depth) - integral(clip(poly, *above_thickness), *above_thickness)
            cell_values.append(-signs[index] * part)
        value = math.fsum(cell_values)
        if value < -1e-8:
            raise AssertionError('有向棱柱积分得到负交叠体积：' + str(value))
        values.append(value)
        if (cell_index + 1) % 400 == 0:
            print(f'cells={cell_index+1}/{len(cells)} candidates={candidates} overlap={math.fsum(values):.9f}', flush=True)
    return math.fsum(values), candidates


def validate_integrator():
    """用解析长方体检查上下截断、斜面及一条竖线上多个实体区间。"""
    vertices = np.array([[0, 0, 0], [2, 0, 0], [2, 2, 0], [0, 2, 0],
                         [0, 0, 2], [2, 0, 2], [2, 2, 2], [0, 2, 2]], dtype=float)
    faces = np.array([[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7],
                      [0, 1, 5], [0, 5, 4], [1, 2, 6], [1, 6, 5],
                      [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]])
    triangles = (np.array([[0, 0], [2, 0], [2, 2]], dtype=float),
                 np.array([[0, 0], [2, 2], [0, 2]], dtype=float))
    prepared = projected_faces(vertices, faces)
    checks = []
    for top, expected in ((-.25, 0.), (.25, 1.), (.75, 2.), (2.25, 1.), (2.75, 0.)):
        actual, _ = overlap(prepared, [(triangle, np.array([0., 0., top]), .5) for triangle in triangles])
        if abs(actual - expected) > 1e-10:
            raise AssertionError(('水平半空间积分自检失败', top, actual, expected))
        checks.append({'top': top, 'actual': actual, 'expected': expected})
    actual, _ = overlap(prepared, [(triangle, np.array([1., 0., .25]), .5) for triangle in triangles])
    if abs(actual - 1.875) > 1e-10:
        raise AssertionError(('倾斜半空间积分自检失败', actual, 1.875))
    checks.append({'sloped_top': 'z=x+0.25', 'actual': actual, 'expected': 1.875})
    lower = vertices.copy()
    lower[:, 2] *= .5
    upper = lower + np.array([0., 0., 2.])
    prepared = projected_faces(np.vstack((lower, upper)), np.vstack((faces, faces + 8)))
    actual, _ = overlap(prepared, [(triangle, np.array([0., 0., 2.5]), 2.) for triangle in triangles])
    if abs(actual - 4.) > 1e-10:
        raise AssertionError(('多个竖向实体区间积分自检失败', actual, 4.))
    checks.append({'disconnected_vertical_intervals': True, 'actual': actual, 'expected': 4.})
    return checks


def verify(snapshot_path, mesh_paths, output, subdivisions):
    started = time.perf_counter()
    self_checks = validate_integrator()
    if not subdivisions or any(division < 1 for division in subdivisions):
        raise ValueError('垫层每跨细分数必须为正整数')
    snapshot = json.loads(Path(snapshot_path).read_text(encoding='utf-8'))
    asset = snapshot['assets'][0]
    sections = asset['geometry_sections']
    anchor = np.mean([section['origin'] for section in sections], axis=0)
    module_path = Path(snapshot_path).parent / 'generate_native_curve_case.py'
    spec = importlib.util.spec_from_file_location('independent_loft', module_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    cut = module.loft_volume(sections, 'excavation')
    material = module.loft_volume(sections, 'measured')
    levels = []
    for mesh_path in mesh_paths:
        raw = json.loads(Path(mesh_path).read_text(encoding='utf-8'))
        vertices = np.asarray(raw.pop('vertices'), dtype=float) - anchor
        faces = np.asarray(raw.pop('faces'), dtype=int)
        triangle = vertices[faces]
        mesh_volume = np.einsum('ij,ij->i', triangle[:, 0], np.cross(triangle[:, 1], triangle[:, 2])).sum() / 6
        assert mesh_volume > 0
        del triangle
        prepared = projected_faces(vertices, faces)
        for division in subdivisions:
            cells, material_bound, check_material = material_cells(sections, anchor, division)
            assert abs(check_material - material) < 1e-7, (check_material, material)
            intersection, candidates = overlap(prepared, cells)
            analytic_pipe = raw['analytic_pipe_volume']
            reference = cut - material - analytic_pipe + intersection
            level = {'mesh_path': str(Path(mesh_path).resolve()), 'mesh_sha256': hashlib.sha256(Path(mesh_path).read_bytes()).hexdigest(),
                'mesh_tolerance': raw['mesh_tolerance'], 'mesh_vertices': len(vertices), 'mesh_triangles': len(faces),
                'mesh_pipe_volume': mesh_volume, 'analytic_pipe_volume': analytic_pipe,
                'native_complete_pipe_volume': raw['native_complete_pipe_volume'],
                'native_vs_analytic_pipe_volume_difference': raw['native_complete_pipe_volume'] - analytic_pipe,
                'mesh_vs_analytic_pipe_volume_difference': mesh_volume - analytic_pipe,
                'material_subdivisions_per_span': division, 'material_volume': material,
                'material_intersection_error_bound': material_bound, 'overlap_volume': intersection,
                'backfill_reference': reference,
                'backfill_reference_using_native_complete_pipe': cut - material - raw['native_complete_pipe_volume'] + intersection,
                'cut_reference': cut, 'candidate_face_pairs': candidates}
            levels.append(level)
            print(json.dumps(level, ensure_ascii=False), flush=True)
            Path(output).write_text(json.dumps({'test_only': True, 'levels': levels}, ensure_ascii=False, indent=2), encoding='utf-8')
        del prepared, vertices, faces
    answer = {'test_only': True, 'method': 'oriented_pipe_mesh_triangle_vertical_prisms_clipped_by_independent_ruled_bedding_triangles',
              'no_production_boolean_result_used': True, 'snapshot_sha256': hashlib.sha256(Path(snapshot_path).read_bytes()).hexdigest(),
              'levels': levels, 'analytic_integrator_checks': self_checks,
              'reference_kind': 'independent_numerical_convergence_not_zero_error_analytic',
              'error_scope': 'material_intersection_error_bound仅约束固定P网格时的垫层直纹面离散误差；P网格收敛差和整体体积差都不是交叠误差的严格上界。',
              'elapsed_seconds': time.perf_counter() - started,
              'original_reference': {'cut_volume': cut, 'material_volume': material,
                                     'backfill_volume': cut - material - levels[-1]['analytic_pipe_volume']}}
    Path(output).write_text(json.dumps(answer, ensure_ascii=False, indent=2), encoding='utf-8')
    return answer


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot'); parser.add_argument('output'); parser.add_argument('mesh', nargs='+')
    parser.add_argument('--subdivisions', nargs='+', type=int, default=[16, 32])
    args = parser.parse_args()
    verify(args.snapshot, args.mesh, args.output, args.subdivisions)
