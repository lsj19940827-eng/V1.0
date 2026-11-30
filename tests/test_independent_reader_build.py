"""Offline reader packaging, frozen layout, and release manifest contracts."""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

import pytest

from tools import build, release_snapshot
from tools.patch_builder import generate_manifest, save_manifest


def make_reader(root):
    directory = root / "tools/terrain_mesh_reader"
    binary = directory / "bin"
    binary.mkdir(parents=True)
    source = directory / "Program.cs"
    source.write_text("independent OpenNURBS reader source", encoding="utf-8")
    for name in build.INDEPENDENT_READER_DATA_FILES:
        (binary / name).write_bytes(("fixture " + name).encode())
    digest = lambda path: hashlib.sha256(path.read_bytes()).hexdigest()
    manifest = {"package": "Rhino3dm", "version": "8.35.0", "license": "MIT",
                "requires_rhino_installation": False, "source_sha256": digest(source),
                "files": {name: digest(binary / name) for name in build.INDEPENDENT_READER_DATA_FILES}}
    (directory / "build-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return directory


def make_distribution(root, source_root, internal=True):
    distribution = root / "app"
    resources = distribution / "_internal" if internal else distribution
    target = resources / "tools/terrain_mesh_reader"
    shutil.copytree(source_root, target)
    extension = resources / "rhino3dm/_rhino3dm.cp313-win_amd64.pyd"
    extension.parent.mkdir()
    extension.write_bytes(b"extension fixture")
    (distribution / (build.APP_NAME_EN + ".exe")).write_bytes(b"main executable fixture")
    return distribution


def frozen_modules(_):
    return {*build.INDEPENDENT_EARTHWORK_HIDDEN_IMPORTS, "rhino3dm"}


def test_reader_data_entries_require_offline_libraries_license_and_manifest(tmp_path, monkeypatch):
    make_reader(tmp_path)
    monkeypatch.setattr(build, "PROJECT_ROOT", str(tmp_path))
    entries = build.get_independent_reader_data_entries()
    assert {Path(source).name for source, _ in entries} == {
        *build.INDEPENDENT_READER_DATA_FILES, "build-manifest.json"}
    assert all("vendor" not in Path(source).parts for source, _ in entries)
    assert {Path(destination).as_posix() for _, destination in entries} == {
        "tools/terrain_mesh_reader", "tools/terrain_mesh_reader/bin"}


@pytest.mark.parametrize("changed", ["Program.cs", *build.INDEPENDENT_READER_DATA_FILES])
def test_changed_source_or_library_cannot_form_a_mixed_release(tmp_path, monkeypatch, changed):
    directory = make_reader(tmp_path)
    monkeypatch.setattr(build, "PROJECT_ROOT", str(tmp_path))
    target = directory / changed if changed == "Program.cs" else directory / "bin" / changed
    target.write_bytes(b"unrelated or rebuilt bytes")
    with pytest.raises(ValueError, match="源码已变化|清单不一致"):
        build.get_independent_reader_data_entries()


@pytest.mark.parametrize("internal", [True, False])
def test_distribution_resource_layout_supports_current_and_legacy_pyinstaller(tmp_path, monkeypatch, internal):
    directory = make_reader(tmp_path / "source")
    monkeypatch.setattr(build, "PROJECT_ROOT", str(tmp_path / "source"))
    distribution = make_distribution(tmp_path / "distribution", directory, internal)
    result = build.verify_independent_reader_distribution(str(distribution), module_reader=frozen_modules)
    assert len(result["reader_files"]) == 5


def test_postbuild_verify_rejects_missing_pyz_module_or_native_extension(tmp_path, monkeypatch):
    directory = make_reader(tmp_path / "source")
    monkeypatch.setattr(build, "PROJECT_ROOT", str(tmp_path / "source"))
    distribution = make_distribution(tmp_path / "distribution", directory)
    incomplete = frozen_modules(None) - {"tools.terrain_mesh_reader.reader"}
    with pytest.raises(ValueError, match="缺少独立土石方模块"):
        build.verify_independent_reader_distribution(str(distribution), module_reader=lambda _: incomplete)
    extension = next((distribution / "_internal/rhino3dm").glob("*.pyd"))
    extension.unlink()
    with pytest.raises(FileNotFoundError, match="本机扩展"):
        build.verify_independent_reader_distribution(str(distribution), module_reader=frozen_modules)


def test_postbuild_verify_rejects_changed_deployed_native_library(tmp_path, monkeypatch):
    directory = make_reader(tmp_path / "source")
    monkeypatch.setattr(build, "PROJECT_ROOT", str(tmp_path / "source"))
    distribution = make_distribution(tmp_path / "distribution", directory)
    (distribution / "_internal/tools/terrain_mesh_reader/bin/librhino3dm_native.dll").write_bytes(b"old engine")
    with pytest.raises(ValueError, match="不同版本"):
        build.verify_independent_reader_distribution(str(distribution), module_reader=frozen_modules)


def test_reader_resources_are_retained_in_version_manifest_and_snapshot(tmp_path, monkeypatch):
    directory = make_reader(tmp_path / "source")
    monkeypatch.setattr(build, "PROJECT_ROOT", str(tmp_path / "source"))
    distribution = make_distribution(tmp_path / "distribution", directory)
    manifest = generate_manifest(str(distribution))
    expected = {"_internal/tools/terrain_mesh_reader/build-manifest.json",
                *("_internal/tools/terrain_mesh_reader/bin/" + name for name in build.INDEPENDENT_READER_DATA_FILES)}
    assert expected <= set(manifest["files"])
    manifest_path = tmp_path / "manifest.json"
    save_manifest(manifest, str(manifest_path))
    package = tmp_path / "full.zip"
    with zipfile.ZipFile(package, "w") as archive:
        for name in expected:
            archive.write(distribution / name, name)
    snapshot = release_snapshot.write_release_snapshot(
        version="test-reader", tag_name="test-reader", full_zip_path=str(package),
        full_download_url="", version_data={}, manifest_path=str(manifest_path),
        snapshot_root=str(tmp_path / "snapshots"))
    copied = json.loads(Path(snapshot).with_name("manifest.json").read_text(encoding="utf-8"))
    assert expected <= set(copied["files"])


def test_hidden_import_verification_and_collection_include_independent_reader():
    assert set(build.INDEPENDENT_EARTHWORK_HIDDEN_IMPORTS) <= set(build.get_hidden_imports())
    assert "rhino3dm" in build.get_hidden_imports()
    assert "rhino3dm" in build.get_collect_all_packages()
    assert "tools.terrain_mesh_reader.reader" in build.get_verify_import_groups()["独立土石方计算"]
    assert "rhino3dm" in build.get_verify_import_groups()["独立土石方计算"]


def test_reader_module_finds_datas_beside_frozen_module_without_source_checkout(tmp_path, monkeypatch):
    directory = tmp_path / "_MEIPASS/tools/terrain_mesh_reader"
    (directory / "bin").mkdir(parents=True)
    source = Path(__file__).resolve().parents[1] / "tools/terrain_mesh_reader/reader.py"
    shutil.copyfile(source, directory / "reader.py")
    (directory / "bin/TerrainMeshReader.exe").write_bytes(b"frozen fixture")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path / "_MEIPASS"), raising=False)
    spec = importlib.util.spec_from_file_location("frozen_reader_contract", directory / "reader.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.HELPER == directory / "bin/TerrainMeshReader.exe"
    assert module.HELPER.is_file()


def test_git_snapshot_does_not_ignore_reader_runtime_but_excludes_download_cache():
    git = shutil.which("git")
    if git is None:
        pytest.skip("Git is not installed on this host")
    root = Path(__file__).resolve().parents[1]
    runtime = ["tools/terrain_mesh_reader/build-manifest.json",
               *("tools/terrain_mesh_reader/bin/" + name for name in build.INDEPENDENT_READER_DATA_FILES)]
    for path in runtime:
        result = subprocess.run([git, "check-ignore", "--no-index", "--quiet", "--", path],
                                cwd=root, capture_output=True)
        assert result.returncode == 1, path
    result = subprocess.run([git, "check-ignore", "--no-index", "--quiet", "--",
                             "tools/terrain_mesh_reader/vendor/rhino3dm.8.35.0.nupkg"],
                            cwd=root, capture_output=True)
    assert result.returncode == 0


@pytest.mark.parametrize("stdout,stderr,expected", [
    (None, None, "helper returned no diagnostic output"),
    ("legacy stdout diagnostic", None, "legacy stdout diagnostic"),
    (None, "中文路径读取失败", "中文路径读取失败"),
])
def test_reader_error_keeps_helper_exit_code_and_survives_empty_streams(
        tmp_path, monkeypatch, stdout, stderr, expected):
    from tools.terrain_mesh_reader import reader
    source = tmp_path / "中文地形.3dm"
    source.write_bytes(b"reader error fixture")
    helper = tmp_path / "TerrainMeshReader.exe"
    helper.write_bytes(b"process fixture")
    monkeypatch.setattr(reader, "HELPER", helper)
    captured = {}

    class FailedProcess:
        returncode = 23

        def poll(self):
            return self.returncode

        def communicate(self):
            return stdout, stderr

    def popen(command, **kwargs):
        captured.update(kwargs)
        return FailedProcess()

    monkeypatch.setattr(reader.subprocess, "Popen", popen)
    with pytest.raises(ValueError, match="helper exit code 23") as caught:
        reader.read_mesh(source)
    assert expected in str(caught.value)
    assert captured["encoding"] == "utf-8"
    assert captured["errors"] == "replace"


def test_reader_empty_success_stream_has_explicit_metadata_diagnostic(tmp_path, monkeypatch):
    from tools.terrain_mesh_reader import reader
    source = tmp_path / "中文地形.3dm"
    source.write_bytes(b"reader metadata fixture")
    helper = tmp_path / "TerrainMeshReader.exe"
    helper.write_bytes(b"process fixture")
    monkeypatch.setattr(reader, "HELPER", helper)

    class EmptyProcess:
        returncode = 0

        def poll(self):
            return self.returncode

        def communicate(self):
            return None, None

    monkeypatch.setattr(reader.subprocess, "Popen", lambda *args, **kwargs: EmptyProcess())
    with pytest.raises(ValueError, match="no metadata.*helper exit code 0"):
        reader.read_mesh(source)


def test_real_helper_errors_are_utf8_without_bom_for_chinese_paths(tmp_path):
    from tools.terrain_mesh_reader.reader import HELPER
    if not HELPER.is_file():
        pytest.skip("Standalone Windows reader is not built on this host")
    source = tmp_path / "不存在的中文地形.3dm"
    result = subprocess.run([str(HELPER), str(HELPER.parent), str(source),
                             str(tmp_path / "terrain.bin")], capture_output=True)
    assert result.returncode == 1
    assert not result.stdout.startswith(b"\xef\xbb\xbf")
    assert not result.stderr.startswith(b"\xef\xbb\xbf")
    assert result.stderr.decode("utf-8").strip()
