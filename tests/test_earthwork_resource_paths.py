"""工程资源在长路径和复制失败时的保存约束。"""

import hashlib
import os
from pathlib import Path

import pytest

from app_渠系计算前端.earthwork import project_resources


def test_point_cloud_source_and_height_audit_travel_with_project(tmp_path, monkeypatch):
    # 迁移后能追溯采用高程的依据，不能只带最终网格而丢失原点云和调整清单。
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "cache"))
    source = tmp_path / "source"
    source.mkdir()
    mesh, points, audit = [source / name for name in ("mesh.json", "points.jsonl", "height-audit.json")]
    mesh.write_text('{"vertices":[[0,0,0],[1,0,0],[0,1,0]],"faces":[[0,1,2]]}', encoding="utf-8")
    points.write_text('{"kind":"header","schema_version":"1.0"}\n', encoding="utf-8")
    audit.write_text('{"policy":"gcd_max","changes":[]}', encoding="utf-8")
    evidence = {"native_sources_path": str(points), "native_sources_sha256": project_resources._hash_file(points),
                "height_resolution_path": str(audit), "height_resolution_sha256": project_resources._hash_file(audit),
                "conflict_policy": "gcd_max", "constraint_mode": "point_cloud"}
    original = {"earthwork_panel": {"project_id": "point-cloud-portable", "terrain": {
        "mesh_path": str(mesh), "mesh_sha256": project_resources._hash_file(mesh), "source_preprocessing": evidence}}}
    project = tmp_path / "project" / "terrain.qxproj"
    saved = project_resources.prepare_project_resources(original, project)
    portable = saved["earthwork_panel"]["relative_resource_paths"]
    assert len(portable) == 3
    assert portable["terrain.source_preprocessing.native_sources_path"]["path"].endswith(".jsonl")
    assert portable["terrain.source_preprocessing.height_resolution_path"]["path"].endswith(".json")
    for file in (mesh, points, audit):
        file.unlink()
    restored = project_resources.restore_project_resources(saved, project)
    assert not restored["earthwork_panel"].get("resource_issues")
    actual = restored["earthwork_panel"]["terrain"]["source_preprocessing"]
    for path, digest in (("native_sources_path", "native_sources_sha256"), ("height_resolution_path", "height_resolution_sha256")):
        assert Path(actual[path]).is_file()
        assert project_resources._hash_file(actual[path]) == evidence[digest]
    assert actual["conflict_policy"] == "gcd_max"
    assert original["earthwork_panel"]["terrain"]["source_preprocessing"] == evidence


def _extended_windows_path(path):
    """测试准备独立使用 Windows 扩展路径，不依赖被测转换函数。"""
    value = str(path.absolute())
    return Path("\\\\?\\UNC\\" + value[2:] if value.startswith("\\\\")
                else "\\\\?\\" + value)


@pytest.mark.skipif(os.name != "nt", reason="真实 Windows 长路径文件操作")
@pytest.mark.parametrize("source_long,target_long", [(False, True), (True, False), (True, True)])
def test_atomic_copy_supports_actual_windows_long_paths(tmp_path, source_long, target_long):
    long_dir = tmp_path / ("资源目录_" + "a" * 120) / ("第二级_" + "b" * 80)
    source = (long_dir if source_long else tmp_path) / "地形.json"
    contents = b"actual-windows-long-path-resource"
    source_io = _extended_windows_path(source)
    source_io.parent.mkdir(parents=True, exist_ok=True)
    source_io.write_bytes(contents)
    digest = hashlib.sha256(contents).hexdigest()
    target = (long_dir / "目标" if target_long else tmp_path / "目标") / (digest + ".json")
    assert all(len(part) <= 255 for part in target.parts)
    assert not source_long or len(str(source)) > 260
    assert not target_long or len(str(target)) > 260

    # 传入普通路径，验证实际复制及读取，不用模拟长度异常制造结果。
    project_resources._atomic_copy(source, target, digest)

    target_io = _extended_windows_path(target)
    assert target_io.read_bytes() == contents
    assert project_resources._hash_file(target) == digest
    assert list(target_io.parent.iterdir()) == [target_io]


@pytest.mark.skipif(os.name != "nt", reason="真实 Windows 长路径文件操作")
def test_prepare_and_restore_keep_long_resources_portable_and_readable(tmp_path, monkeypatch):
    long_dir = tmp_path / ("资源目录_" + "a" * 120) / ("第二级_" + "b" * 80)
    source = long_dir / "地形.json"
    source_io = _extended_windows_path(source)
    source_io.parent.mkdir(parents=True)
    source_io.write_bytes(b"portable-long-path-resource")
    digest = hashlib.sha256(source_io.read_bytes()).hexdigest()
    data = {"earthwork_panel": {"project_id": "long-path-project", "terrain": {
        "mesh_path": str(source), "mesh_sha256": digest}}}
    project = long_dir / "工程" / "设计.qxproj"
    cache_root = tmp_path / ("缓存目录_" + "c" * 120)
    monkeypatch.setenv("LOCALAPPDATA", str(cache_root))

    saved = project_resources.prepare_project_resources(data, project)
    entry = saved["earthwork_panel"]["relative_resource_paths"]["terrain.mesh_path"]
    assert not Path(entry["path"]).is_absolute()
    restored = project_resources.restore_project_resources(saved, project)
    resource = Path(restored["earthwork_panel"]["terrain"]["mesh_path"])
    assert resource.is_file()
    assert resource.read_bytes() == source_io.read_bytes()
    assert resource.is_relative_to(_extended_windows_path(cache_root))
    resaved = project_resources.prepare_project_resources(restored, project.with_name("再次保存.qxproj"))
    assert resaved["earthwork_panel"]["terrain"]["mesh_sha256"] == digest
    assert data["earthwork_panel"]["terrain"]["mesh_path"] == str(source)


def test_atomic_copy_keeps_temporary_path_within_windows_limit(tmp_path, monkeypatch):
    source = tmp_path / "地形.json"
    source.write_bytes(b"terrain-resource")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    filename = digest + ".json"
    padding = 250 - len(str(tmp_path / filename)) - 1
    if padding < 1:
        pytest.skip("测试根目录过长，无法构造传统 Windows 长度范围内的目标")
    target = tmp_path / ("工" * padding) / filename
    assert len(str(target)) == 250
    # 原来的临时命名会超过 260 字符，即使系统开启长路径也要稳定复现此约束。
    assert len(str(target.with_name(f".{filename}.{'0' * 32}.tmp"))) >= 260
    copyfile = project_resources.shutil.copyfile
    temporary_paths = []

    def copy_with_legacy_path_limit(src, dst):
        temporary = Path(dst)
        temporary_paths.append(temporary)
        if len(str(temporary)) >= 260:
            raise OSError("临时路径超过传统 Windows 长度限制")
        assert temporary.parent == target.parent
        return copyfile(src, dst)

    monkeypatch.setattr(project_resources.shutil, "copyfile", copy_with_legacy_path_limit)
    project_resources._atomic_copy(source, target, digest)

    assert target.read_bytes() == source.read_bytes()
    assert len(temporary_paths) == 1
    assert not temporary_paths[0].exists()
    assert list(target.parent.iterdir()) == [target]


@pytest.mark.parametrize("failure", ["copy", "hash", "replace"])
def test_atomic_copy_failure_preserves_existing_target_and_cleans_temporary(
    tmp_path, monkeypatch, failure
):
    source = tmp_path / "新资源.json"
    source.write_bytes(b"new-resource")
    target = tmp_path / "工程资源" / "resource.json"
    target.parent.mkdir()
    target.write_bytes(b"existing-resource")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()

    if failure == "copy":
        def fail_after_partial_copy(src, dst):
            Path(dst).write_bytes(b"partial-resource")
            raise OSError("复制中断")

        monkeypatch.setattr(project_resources.shutil, "copyfile", fail_after_partial_copy)
        expected_error, message = OSError, "复制中断"
    elif failure == "hash":
        # 在已记录摘要后改变源文件，验证复制后的摘要检查仍能保护已有资源。
        source.write_bytes(b"changed-during-save")
        expected_error, message = ValueError, "复制期间几何资源发生变化"
    else:
        def fail_replace(src, dst):
            assert Path(src).read_bytes() == b"new-resource"
            raise OSError("替换失败")

        monkeypatch.setattr(project_resources.os, "replace", fail_replace)
        expected_error, message = OSError, "替换失败"

    with pytest.raises(expected_error, match=message):
        project_resources._atomic_copy(source, target, digest)

    assert target.read_bytes() == b"existing-resource"
    assert list(target.parent.iterdir()) == [target]
