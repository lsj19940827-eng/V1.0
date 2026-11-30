"""验证插件与源码的一致性，以及验收构建不会覆盖正式产物。"""

import hashlib
import json

import pytest

from tools import build


def make_plugin(root):
    native = root / "integrations" / "rhino8"
    sources = native / "src"
    binaries = native / "build"
    sources.mkdir(parents=True)
    binaries.mkdir()
    source = sources / "Plugin.cs"
    source.write_text("source version one", encoding="utf-8")
    plugin = binaries / "QxEarthwork.Rhino8.rhp"
    plugin.write_bytes(b"compiled fixture")
    runner = binaries / "QxNativeRunner.exe"
    runner.write_bytes(b"native runner fixture")
    runner_source = sources / "NativeRunner.cs"
    runner_source.write_text("native source", encoding="utf-8")
    (native / "README.zh-CN.md").write_text("安装说明", encoding="utf-8")
    digest = lambda path: hashlib.sha256(path.read_bytes()).hexdigest()
    (binaries / "plugin-manifest.json").write_text(json.dumps({
        "plugin_sha256": digest(plugin), "source_files": {"src/Plugin.cs": digest(source)},
        "runner_sha256": digest(runner), "runner_source_sha256": digest(runner_source),
    }), encoding="utf-8")
    return source, plugin


def make_grasshopper(root):
    """建立与编译入口一致的组件清单，并放入不应交付普通用户的开发文件。"""
    native = root / "integrations" / "rhino8"
    grasshopper = native / "grasshopper"
    sources = grasshopper / "src"
    binaries = grasshopper / "build"
    sources.mkdir(parents=True)
    binaries.mkdir()
    for name in ("BridgeComponents.cs", "GeometryComponents.cs", "EmbeddedComponents.cs"):
        (sources / name).write_text("current " + name, encoding="utf-8")
    host = grasshopper / "tools" / "GrasshopperHost.cs"
    host.parent.mkdir()
    host.write_text("verification host", encoding="utf-8")
    gha = binaries / "QxEarthwork.Grasshopper.gha"
    gha.write_bytes(b"current component binary")
    (binaries / "QxGrasshopperHost.exe").write_bytes(b"verification executable")
    definitions = grasshopper / "definitions"
    definitions.mkdir()
    (definitions / "developer-preview.gh").write_bytes(b"developer definition")
    (definitions / "sample.json").write_text("{}", encoding="utf-8")
    digest = lambda path: hashlib.sha256(path.read_bytes()).hexdigest()
    all_sources = list((native / "src").glob("*.cs")) + list(sources.glob("*Components.cs")) + [host]
    manifest = binaries / "grasshopper-manifest.json"
    manifest.write_text(json.dumps({
        "gha_sha256": digest(gha),
        "source_files": {path.relative_to(root).as_posix(): digest(path) for path in all_sources},
    }), encoding="utf-8")
    return grasshopper, gha, manifest


def test_source_or_binary_change_requires_rebuilding_plugin(tmp_path, monkeypatch):
    source, plugin = make_plugin(tmp_path)
    monkeypatch.setattr(build, "PROJECT_ROOT", str(tmp_path))
    assert len(build.get_rhino_plugin_data_entries()) == 4
    source.write_text("changed protocol", encoding="utf-8")
    with pytest.raises(ValueError, match="源码已变化"):
        build.get_rhino_plugin_data_entries()
    plugin.write_bytes(b"replaced binary")
    with pytest.raises(ValueError, match="插件文件"):
        build.get_rhino_plugin_data_entries()


def test_validation_build_refuses_nonempty_destination(tmp_path):
    marker = tmp_path / "previous-delivery.txt"
    marker.write_text("保留", encoding="utf-8")
    with pytest.raises(ValueError, match="目录必须为空"):
        build.build(validation_dir=str(tmp_path))
    assert marker.read_text(encoding="utf-8") == "保留"


def test_validation_build_cannot_bump_version(tmp_path):
    with pytest.raises(ValueError, match="不允许递增"):
        build.build(bump="patch", validation_dir=str(tmp_path / "validation"))


def test_internal_gha_is_packaged_beside_rhp_without_developer_assets(tmp_path, monkeypatch):
    make_plugin(tmp_path)
    make_grasshopper(tmp_path)
    monkeypatch.setattr(build, "PROJECT_ROOT", str(tmp_path))
    entries = build.get_rhino_plugin_data_entries()
    from pathlib import Path
    names = {Path(source).name for source, _ in entries}
    assert names == {
        "QxEarthwork.Rhino8.rhp", "QxNativeRunner.exe", "plugin-manifest.json", "README.zh-CN.md",
        "QxEarthwork.Grasshopper.gha", "grasshopper-manifest.json",
    }
    assert len({destination for _, destination in entries}) == 1


@pytest.mark.parametrize("filename", ["grasshopper-manifest.json", "QxEarthwork.Grasshopper.gha"])
def test_existing_gh_directory_requires_complete_component_build(tmp_path, monkeypatch, filename):
    make_plugin(tmp_path)
    grasshopper, _, _ = make_grasshopper(tmp_path)
    (grasshopper / "build" / filename).unlink()
    monkeypatch.setattr(build, "PROJECT_ROOT", str(tmp_path))
    with pytest.raises(FileNotFoundError, match="Grasshopper"):
        build.get_rhino_plugin_data_entries()


def test_changed_gha_is_rejected_before_packaging(tmp_path, monkeypatch):
    make_plugin(tmp_path)
    _, gha, _ = make_grasshopper(tmp_path)
    gha.write_bytes(b"unmatched component binary")
    monkeypatch.setattr(build, "PROJECT_ROOT", str(tmp_path))
    with pytest.raises(ValueError, match="Grasshopper 电池文件"):
        build.get_rhino_plugin_data_entries()


@pytest.mark.parametrize("change", ["changed_component", "new_component", "missing_source_record", "old_shared_kernel"])
def test_changed_component_or_shared_source_blocks_mixed_package(tmp_path, monkeypatch, change):
    make_plugin(tmp_path)
    grasshopper, _, manifest = make_grasshopper(tmp_path)
    metadata = json.loads(manifest.read_text(encoding="utf-8"))
    if change == "changed_component":
        (grasshopper / "src" / "EmbeddedComponents.cs").write_text("changed bridge", encoding="utf-8")
    elif change == "new_component":
        (grasshopper / "src" / "AdditionalComponents.cs").write_text("new component", encoding="utf-8")
    elif change == "missing_source_record":
        metadata["source_files"].pop("integrations/rhino8/grasshopper/src/EmbeddedComponents.cs")
        manifest.write_text(json.dumps(metadata), encoding="utf-8")
    else:
        # 父 RHP 仍是当前版本，但 GHA 来源记录指向旧版本，不能混入终端包。
        metadata["source_files"]["integrations/rhino8/src/Plugin.cs"] = hashlib.sha256(b"old shared source").hexdigest()
        manifest.write_text(json.dumps(metadata), encoding="utf-8")
    monkeypatch.setattr(build, "PROJECT_ROOT", str(tmp_path))
    with pytest.raises(ValueError, match="Grasshopper 电池源码"):
        build.get_rhino_plugin_data_entries()
