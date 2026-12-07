from __future__ import annotations

import json
import shutil
import time
import zipfile
from pathlib import Path

import pytest

import updater


def test_proxy_probe_rejects_html_landing_page(monkeypatch):
    url = "https://github.com/example/app/releases/download/v1/full.zip"
    monkeypatch.setattr(updater, "_DOWNLOAD_PROXIES", ["https://proxy.example/", ""])

    class Response:
        status = 200

        def __init__(self, content_type):
            self.headers = {"Content-Type": content_type}

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

    def open_probe(request, *, timeout):
        if request.full_url.startswith("https://proxy.example/"):
            return Response("text/html; charset=utf-8")
        time.sleep(0.02)
        return Response("application/octet-stream")

    monkeypatch.setattr(updater.urllib.request, "urlopen", open_probe)

    assert updater._pick_fastest_url(url) == url


def test_selected_proxy_failure_resumes_direct_without_probing_again(tmp_path, monkeypatch):
    url = "https://github.com/example/app/releases/download/v1/full.zip"
    proxy = "https://proxy.example/"
    package = tmp_path / "full.zip"
    package.write_bytes(b"partial")
    chosen = []
    downloads = []
    resumed = []
    monkeypatch.setattr(updater, "_DOWNLOAD_PROXIES", [proxy, ""])

    def select(source, _cancel_event=None):
        chosen.append(source)
        return proxy + source

    def interrupted(source, *_args):
        downloads.append(source)
        raise updater.PartialDownloadError(str(package), [(0, 3), (4, 7)], {1}, 8)

    def resume(source, *_args):
        resumed.append(source)
        package.write_bytes(b"complete")
        return str(package)

    monkeypatch.setattr(updater, "_pick_fastest_url", select)
    monkeypatch.setattr(updater, "_download_from_url", interrupted)
    monkeypatch.setattr(updater, "_resume_segments", resume)

    result = updater._download_update_one_url(url, str(tmp_path))

    assert result == str(package)
    assert chosen == [url]
    assert downloads == [proxy + url]
    assert resumed == [url]


def test_download_timeouts_exhaust_each_candidate_once_and_stop(tmp_path, monkeypatch):
    urls = ["https://primary.example/full.zip", "https://mirror.example/full.zip"]
    attempts = []
    monkeypatch.setattr(updater, "_pick_fastest_url", lambda url, _cancel_event=None: url)
    def timeout(url, *_args):
        attempts.append(url)
        raise TimeoutError("故障注入：连接超时")
    monkeypatch.setattr(updater, "_download_from_url", timeout)
    with pytest.raises(TimeoutError):
        updater.download_update([*urls, urls[0]], dest_dir=str(tmp_path))
    assert attempts == urls


def test_proxy_timeout_tries_direct_once_then_stops(tmp_path, monkeypatch):
    url = "https://github.com/example/full.zip"
    proxy = "https://proxy.example/"
    attempts = []
    monkeypatch.setattr(updater, "_DOWNLOAD_PROXIES", [proxy, ""])
    monkeypatch.setattr(updater, "_pick_fastest_url", lambda *_: proxy + url)
    def timeout(source, *_args):
        attempts.append(source)
        raise TimeoutError("故障注入：代理和直连均超时")
    monkeypatch.setattr(updater, "_download_from_url", timeout)
    with pytest.raises(TimeoutError):
        updater._download_update_one_url(url, str(tmp_path))
    assert attempts == [proxy + url, url]


def _make_full_zip(zip_path: Path, version: str, files: dict[str, str]) -> Path:
    root_name = f"{updater.APP_NAME_EN}-V{version}"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel_path, content in files.items():
            zf.writestr(f"{root_name}/{rel_path}", content)
    return zip_path


def _make_patch_zip(
    zip_path: Path,
    *,
    included_files: dict[str, str],
    deleted: list[str] | None = None,
    allowed_source_hashes: dict[str, list[str]] | None = None,
    target_files: dict[str, str] | None = None,
    min_version: str = "1.0.0",
) -> Path:
    manifest = {
        "type": "universal_patch",
        "version": "9.9.9",
        "min_version": min_version,
        "included_files": sorted(included_files.keys()),
        "deleted": deleted or [],
        "allowed_source_hashes": allowed_source_hashes or {},
        "target_files": target_files or {},
    }
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("patch_manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        for rel_path, content in included_files.items():
            zf.writestr(rel_path, content)
    return zip_path


def _write_session(
    tmp_path: Path,
    *,
    app_dir: Path,
    zip_path: Path,
    is_patch: bool,
    session_id: str = "session-001",
    preserve_patterns: list[str] | None = None,
    expected_package_sha256: str = "",
    full_download_url: str = "",
    full_package_sha256: str = "",
    full_package_size_mb: float = 0,
) -> str:
    log_dir = tmp_path / "logs" / session_id
    session = updater.UpdateSession(
        session_id=session_id,
        app_dir=str(app_dir),
        main_exe_path=str(app_dir / f"{updater.APP_NAME_EN}.exe"),
        download_zip_path=str(zip_path),
        is_patch=is_patch,
        target_version="9.9.9",
        current_version="1.0.0",
        log_dir=str(log_dir),
        cleanup_targets=[],
        preserve_patterns=list(preserve_patterns or updater.DEFAULT_PRESERVE_PATTERNS),
        expected_package_sha256=expected_package_sha256,
        full_download_url=full_download_url,
        full_package_sha256=full_package_sha256,
        full_package_size_mb=full_package_size_mb,
        parent_pid=0,
        work_dir=str(app_dir / updater.INTERNAL_WORK_DIR / session_id),
    )
    return session.write(str(log_dir / "session.json"))


def test_create_update_session_writes_metadata(tmp_path, monkeypatch):
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    zip_path = _make_full_zip(tmp_path / "update.zip", "9.9.9", {"new.txt": "new"})
    log_root = tmp_path / "log-root"

    monkeypatch.setattr(updater, "_get_app_dir", lambda: str(app_dir))
    monkeypatch.setattr(
        updater,
        "_get_main_entry",
        lambda: (str(app_dir / f"{updater.APP_NAME_EN}.exe"), str(tmp_path / "main.py")),
    )
    monkeypatch.setattr(updater, "_get_update_log_root", lambda: str(log_root))

    session_path = updater.create_update_session(
        str(zip_path),
        is_patch=False,
        target_version="9.9.9",
        current_version="1.0.0",
        full_download_url="https://example.com/full.zip",
        full_package_sha256="f" * 64,
        full_package_size_mb=128.5,
    )

    session = updater.UpdateSession.from_file(session_path)
    assert session.app_dir == str(app_dir)
    assert session.download_zip_path == str(zip_path)
    assert session.target_version == "9.9.9"
    assert session.current_version == "1.0.0"
    assert session.full_download_url == "https://example.com/full.zip"
    assert session.full_package_sha256 == "f" * 64
    assert session.full_package_size_mb == 128.5
    assert session.cleanup_targets == [str(zip_path)]
    assert session.work_dir.endswith(session.session_id)


def test_ensure_install_ready_rejects_unwritable_dir(tmp_path, monkeypatch):
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    zip_path = _make_full_zip(tmp_path / "update.zip", "9.9.9", {"new.txt": "new"})

    monkeypatch.setattr(updater, "is_install_dir_writable", lambda path=None: False)

    with pytest.raises(updater.UpdatePreparationError):
        updater.ensure_install_ready(str(zip_path), is_patch=False, app_dir=str(app_dir))


def test_ensure_install_ready_rejects_low_disk_space(tmp_path, monkeypatch):
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    zip_path = _make_full_zip(tmp_path / "update.zip", "9.9.9", {"new.txt": "new" * 1024})

    monkeypatch.setattr(updater, "is_install_dir_writable", lambda path=None: True)
    monkeypatch.setattr(
        shutil,
        "disk_usage",
        lambda _path: shutil._ntuple_diskusage(total=1024, used=1000, free=24),
    )

    with pytest.raises(updater.UpdatePreparationError):
        updater.ensure_install_ready(str(zip_path), is_patch=False, app_dir=str(app_dir))


def test_ensure_install_ready_reports_validate_steps(tmp_path, monkeypatch):
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    for index in range(3):
        (app_dir / f"file-{index}.txt").write_text(f"payload-{index}", encoding="utf-8")
    zip_path = _make_full_zip(tmp_path / "update.zip", "9.9.9", {"new.txt": "new" * 1024})
    progress_messages: list[str] = []

    monkeypatch.setattr(updater, "PROGRESS_THROTTLE_SECONDS", 0)
    monkeypatch.setattr(updater, "is_install_dir_writable", lambda path=None: True)
    monkeypatch.setattr(
        shutil,
        "disk_usage",
        lambda _path: shutil._ntuple_diskusage(total=1024**4, used=1024, free=1024**4),
    )

    result = updater.ensure_install_ready(
        str(zip_path),
        is_patch=False,
        app_dir=str(app_dir),
        progress_callback=lambda text: progress_messages.append(text),
    )

    assert result["app_dir"] == str(app_dir)
    assert "正在检查写入权限" in progress_messages
    scan_messages = [text for text in progress_messages if text.startswith("正在统计安装目录大小（已扫描 ")]
    assert len(scan_messages) >= 3
    assert scan_messages[-1].endswith("3 个文件）")


def test_ensure_install_ready_skips_dir_scan_for_patch(tmp_path, monkeypatch):
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    zip_path = _make_patch_zip(
        tmp_path / "patch-update.zip",
        included_files={"keep.txt": "new-content"},
        allowed_source_hashes={"keep.txt": [updater.PATCH_MISSING_SENTINEL]},
    )

    monkeypatch.setattr(updater, "is_install_dir_writable", lambda path=None: True)
    monkeypatch.setattr(
        updater,
        "_dir_size",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("patch 路径不应扫描整个安装目录")),
    )
    monkeypatch.setattr(
        shutil,
        "disk_usage",
        lambda _path: shutil._ntuple_diskusage(total=1024**4, used=1024, free=1024**4),
    )

    result = updater.ensure_install_ready(
        str(zip_path),
        is_patch=True,
        app_dir=str(app_dir),
    )

    assert result["required_bytes"] == zip_path.stat().st_size * 2 + updater.INSTALL_SLACK_BYTES


def test_default_preserve_patterns_cover_runtime_autosave_files():
    assert updater._should_preserve(
        "data/siphon_autosave.json",
        updater.DEFAULT_PRESERVE_PATTERNS,
    )
    assert updater._should_preserve(
        "_internal/data/autosave/demo.qxproj",
        updater.DEFAULT_PRESERVE_PATTERNS,
    )


def test_download_update_rejects_checksum_mismatch(tmp_path, monkeypatch):
    source_zip = tmp_path / "source.zip"
    source_zip.write_bytes(b"fake-update-package")
    dest_dir = tmp_path / "downloads"
    dest_dir.mkdir()

    def fake_download(_url, download_dir, progress_callback=None, cancel_event=None):
        _ = progress_callback
        _ = cancel_event
        target = Path(download_dir) / source_zip.name
        shutil.copy2(source_zip, target)
        return str(target)

    monkeypatch.setattr(updater, "_download_from_url", fake_download)

    with pytest.raises(updater.UpdatePreparationError):
        updater.download_update(
            "https://example.com/full.zip",
            dest_dir=str(dest_dir),
            expected_sha256="0" * 64,
        )

    assert not (dest_dir / source_zip.name).exists()


def test_download_update_tries_mirror_after_primary_failure(tmp_path, monkeypatch):
    source_zip = tmp_path / "source.zip"
    source_zip.write_bytes(b"fake-update-package")
    dest_dir = tmp_path / "downloads"
    dest_dir.mkdir()
    calls: list[str] = []

    def fake_download(url, download_dir, progress_callback=None, cancel_event=None):
        _ = progress_callback
        _ = cancel_event
        calls.append(url)
        if "github.com" in url:
            raise OSError("primary unavailable")
        target = Path(download_dir) / source_zip.name
        shutil.copy2(source_zip, target)
        return str(target)

    monkeypatch.setattr(updater, "_download_from_url", fake_download)

    result = updater.download_update(
        [
            "https://github.com/example/full.zip",
            "https://mirror.example.test/full.zip",
        ],
        dest_dir=str(dest_dir),
        expected_sha256=updater._sha256_file(str(source_zip)),
    )

    assert Path(result).read_bytes() == b"fake-update-package"
    assert calls == [
        "https://github.com/example/full.zip",
        "https://mirror.example.test/full.zip",
    ]


def test_download_update_removes_bad_primary_before_using_mirror(tmp_path, monkeypatch):
    dest_dir = tmp_path / "downloads"
    dest_dir.mkdir()
    good_zip = tmp_path / "good.zip"
    good_zip.write_bytes(b"good-update-package")

    def fake_download(url, download_dir, progress_callback=None, cancel_event=None):
        _ = progress_callback
        _ = cancel_event
        target = Path(download_dir) / "update.zip"
        if "github.com" in url:
            target.write_bytes(b"bad-update-package")
        else:
            shutil.copy2(good_zip, target)
        return str(target)

    monkeypatch.setattr(updater, "_download_from_url", fake_download)

    result = updater.download_update(
        [
            "https://github.com/example/full.zip",
            "https://mirror.example.test/full.zip",
        ],
        dest_dir=str(dest_dir),
        expected_sha256=updater._sha256_file(str(good_zip)),
    )

    assert Path(result).read_bytes() == b"good-update-package"


def test_run_update_session_rolls_back_full_install_on_failure(tmp_path, monkeypatch):
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / "old.txt").write_text("old-version", encoding="utf-8")
    (app_dir / f"{updater.APP_NAME_EN}.exe").write_text("binary", encoding="utf-8")
    zip_path = _make_full_zip(
        tmp_path / "full-update.zip",
        "9.9.9",
        {
            "old.txt": "new-version",
            "new.txt": "brand-new",
        },
    )
    session_path = _write_session(tmp_path, app_dir=app_dir, zip_path=zip_path, is_patch=False)

    monkeypatch.setattr(updater, "_wait_for_process_exit", lambda pid: None)
    real_copy_tree = updater._copy_tree_contents

    def flaky_copy(src_dir, dst_dir):
        real_copy_tree(src_dir, dst_dir)
        raise RuntimeError("copy failed after overwrite")

    monkeypatch.setattr(updater, "_copy_tree_contents", flaky_copy)

    result = updater.run_update_session(session_path)

    assert result["success"] is False
    assert result["rollback_ok"] is True
    assert (app_dir / "old.txt").read_text(encoding="utf-8") == "old-version"
    assert not (app_dir / "new.txt").exists()


def test_run_update_session_preserves_runtime_autosave_files_on_full_install(tmp_path, monkeypatch):
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / "old.txt").write_text("old-version", encoding="utf-8")
    (app_dir / f"{updater.APP_NAME_EN}.exe").write_text("binary", encoding="utf-8")
    autosave_dir = app_dir / "data" / "autosave"
    autosave_dir.mkdir(parents=True)
    (app_dir / "data" / "siphon_autosave.json").write_text('{"case":"user"}', encoding="utf-8")
    (autosave_dir / "draft.qxproj").write_text("user-draft", encoding="utf-8")
    zip_path = _make_full_zip(
        tmp_path / "full-update.zip",
        "9.9.9",
        {
            "old.txt": "new-version",
            "new.txt": "brand-new",
        },
    )
    session_path = _write_session(tmp_path, app_dir=app_dir, zip_path=zip_path, is_patch=False)

    monkeypatch.setattr(updater, "_wait_for_process_exit", lambda pid: None)

    result = updater.run_update_session(session_path)

    assert result["success"] is True
    assert (app_dir / "old.txt").read_text(encoding="utf-8") == "new-version"
    assert (app_dir / "new.txt").read_text(encoding="utf-8") == "brand-new"
    assert (app_dir / "data" / "siphon_autosave.json").read_text(encoding="utf-8") == '{"case":"user"}'
    assert (app_dir / "data" / "autosave" / "draft.qxproj").read_text(encoding="utf-8") == "user-draft"
    assert "data/siphon_autosave.json" in result["preserved_files"]
    assert "data/autosave/draft.qxproj" in result["preserved_files"]


@pytest.mark.parametrize("data_root", ["data", "_internal/data"])
@pytest.mark.parametrize("is_patch", [False, True])
def test_update_preserves_saved_siphon_cases(tmp_path, monkeypatch, data_root, is_patch):
    app_dir = tmp_path / "app"
    cases_dir = app_dir / data_root / "siphon_cases"
    cases_dir.mkdir(parents=True)
    saved_case = f"{data_root}/siphon_cases/工况1.siphon.json"
    removed_case = f"{data_root}/siphon_cases/工况2.siphon.json"
    (app_dir / saved_case).write_text("user-saved-case", encoding="utf-8")
    (app_dir / removed_case).write_text("user-second-case", encoding="utf-8")
    (app_dir / "program.txt").write_text("old-program", encoding="utf-8")
    (app_dir / f"{updater.APP_NAME_EN}.exe").write_text("binary", encoding="utf-8")
    if is_patch:
        zip_path = _make_patch_zip(
            tmp_path / "update.zip",
            included_files={"program.txt": "new-program", saved_case: "bundled-case"},
            deleted=[removed_case],
            allowed_source_hashes={
                "program.txt": [updater._sha256_file(str(app_dir / "program.txt"))],
                saved_case: ["original-case-hash"],
                removed_case: ["original-second-case-hash"],
            },
        )
    else:
        zip_path = _make_full_zip(
            tmp_path / "update.zip", "9.9.9",
            {"program.txt": "new-program", saved_case: "bundled-case"},
        )
    session_path = _write_session(tmp_path, app_dir=app_dir, zip_path=zip_path, is_patch=is_patch)
    monkeypatch.setattr(updater, "_wait_for_process_exit", lambda pid: None)

    result = updater.run_update_session(session_path)

    assert result["success"] is True
    assert (app_dir / "program.txt").read_text(encoding="utf-8") == "new-program"
    assert (app_dir / saved_case).read_text(encoding="utf-8") == "user-saved-case"
    assert (app_dir / removed_case).read_text(encoding="utf-8") == "user-second-case"


def test_run_update_session_rolls_back_patch_install_on_failure(tmp_path, monkeypatch):
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / "keep.txt").write_text("old-content", encoding="utf-8")
    (app_dir / "obsolete.txt").write_text("remove-me", encoding="utf-8")
    (app_dir / f"{updater.APP_NAME_EN}.exe").write_text("binary", encoding="utf-8")
    allowed_source_hashes = {
        "keep.txt": [updater._sha256_file(str(app_dir / "keep.txt"))],
        "new.txt": [updater.PATCH_MISSING_SENTINEL],
        "obsolete.txt": [updater._sha256_file(str(app_dir / "obsolete.txt"))],
    }
    zip_path = _make_patch_zip(
        tmp_path / "patch-update.zip",
        included_files={
            "keep.txt": "new-content",
            "new.txt": "brand-new",
        },
        deleted=["obsolete.txt"],
        allowed_source_hashes=allowed_source_hashes,
    )
    session_path = _write_session(tmp_path, app_dir=app_dir, zip_path=zip_path, is_patch=True)

    monkeypatch.setattr(updater, "_wait_for_process_exit", lambda pid: None)
    real_apply_patch = updater._apply_patch_update

    def flaky_apply(session, extract_root, patch_manifest):
        real_apply_patch(session, extract_root, patch_manifest)
        raise RuntimeError("patch failed after apply")

    monkeypatch.setattr(updater, "_apply_patch_update", flaky_apply)

    result = updater.run_update_session(session_path)

    assert result["success"] is False
    assert result["rollback_ok"] is True
    assert (app_dir / "keep.txt").read_text(encoding="utf-8") == "old-content"
    assert not (app_dir / "new.txt").exists()
    assert (app_dir / "obsolete.txt").read_text(encoding="utf-8") == "remove-me"


def test_run_update_session_validates_patch_target_files_after_apply(tmp_path, monkeypatch):
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / "keep.txt").write_text("old-content", encoding="utf-8")
    (app_dir / f"{updater.APP_NAME_EN}.exe").write_text("binary", encoding="utf-8")
    zip_path = _make_patch_zip(
        tmp_path / "patch-update.zip",
        included_files={
            "keep.txt": "new-content",
            "new.txt": "brand-new",
        },
        allowed_source_hashes={
            "keep.txt": [updater._sha256_file(str(app_dir / "keep.txt"))],
            "new.txt": [updater.PATCH_MISSING_SENTINEL],
        },
        target_files={
            "keep.txt": "sha256-target-will-not-match",
            "new.txt": updater._sha256_text("brand-new"),
        },
    )
    session_path = _write_session(tmp_path, app_dir=app_dir, zip_path=zip_path, is_patch=True)

    monkeypatch.setattr(updater, "_wait_for_process_exit", lambda pid: None)

    result = updater.run_update_session(session_path)

    assert result["success"] is False
    assert result["error_code"] == "target_verify_failed"
    assert result["retry_mode"] == updater.RETRY_MODE_FULL_PACKAGE
    assert result["rollback_status"] == "completed"
    assert (app_dir / "keep.txt").read_text(encoding="utf-8") == "old-content"
    assert not (app_dir / "new.txt").exists()


def test_run_update_session_restores_entries_when_full_backup_fails(tmp_path, monkeypatch):
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    first_file = app_dir / "first.txt"
    second_file = app_dir / "second.txt"
    first_file.write_text("first", encoding="utf-8")
    second_file.write_text("second", encoding="utf-8")
    (app_dir / f"{updater.APP_NAME_EN}.exe").write_text("binary", encoding="utf-8")
    zip_path = _make_full_zip(
        tmp_path / "full-update.zip",
        "9.9.9",
        {
            "new.txt": "brand-new",
        },
    )
    session_path = _write_session(tmp_path, app_dir=app_dir, zip_path=zip_path, is_patch=False)

    monkeypatch.setattr(updater, "_wait_for_process_exit", lambda pid: None)

    real_move = shutil.move
    real_listdir = updater.os.listdir

    def ordered_listdir(path):
        items = real_listdir(path)
        if Path(path) == app_dir:
            return sorted(items)
        return items

    def flaky_move(src, dst, *args, **kwargs):
        if Path(src) == second_file and Path(dst).name == second_file.name:
            raise OSError("backup target unavailable")
        return real_move(src, dst, *args, **kwargs)

    monkeypatch.setattr(updater.os, "listdir", ordered_listdir)
    monkeypatch.setattr(shutil, "move", flaky_move)

    result = updater.run_update_session(session_path)

    assert result["success"] is False
    assert result["rollback_status"] == "not_needed"
    assert first_file.read_text(encoding="utf-8") == "first"
    assert second_file.read_text(encoding="utf-8") == "second"
    assert not (app_dir / "new.txt").exists()


def test_run_update_session_rejects_patch_when_min_version_mismatched(tmp_path, monkeypatch):
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / "keep.txt").write_text("old-content", encoding="utf-8")
    (app_dir / f"{updater.APP_NAME_EN}.exe").write_text("binary", encoding="utf-8")
    zip_path = _make_patch_zip(
        tmp_path / "patch-update.zip",
        included_files={"keep.txt": "new-content"},
        allowed_source_hashes={
            "keep.txt": [updater._sha256_file(str(app_dir / "keep.txt"))],
        },
        min_version="2.0.0",
    )
    session_path = _write_session(tmp_path, app_dir=app_dir, zip_path=zip_path, is_patch=True)

    monkeypatch.setattr(updater, "_wait_for_process_exit", lambda pid: None)

    result = updater.run_update_session(session_path)

    assert result["success"] is False
    assert result["error_code"] == "patch_mismatch"
    assert result["retry_mode"] == updater.RETRY_MODE_FULL_PACKAGE
    assert result["rollback_ok"] is False
    assert (app_dir / "keep.txt").read_text(encoding="utf-8") == "old-content"


def test_run_update_session_rejects_patch_when_file_hash_mismatched(tmp_path, monkeypatch):
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / "keep.txt").write_text("tampered", encoding="utf-8")
    (app_dir / f"{updater.APP_NAME_EN}.exe").write_text("binary", encoding="utf-8")
    zip_path = _make_patch_zip(
        tmp_path / "patch-update.zip",
        included_files={"keep.txt": "new-content", "new.txt": "brand-new"},
        allowed_source_hashes={
            "keep.txt": ["sha256-will-not-match"],
            "new.txt": [updater.PATCH_MISSING_SENTINEL],
        },
    )
    session_path = _write_session(tmp_path, app_dir=app_dir, zip_path=zip_path, is_patch=True)

    monkeypatch.setattr(updater, "_wait_for_process_exit", lambda pid: None)

    result = updater.run_update_session(session_path)

    assert result["success"] is False
    assert result["error_code"] == "patch_mismatch"
    assert result["retry_mode"] == updater.RETRY_MODE_FULL_PACKAGE
    assert not (app_dir / "new.txt").exists()


def test_run_update_session_falls_back_to_full_package_when_patch_mismatched(
    tmp_path,
    monkeypatch,
):
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / "keep.txt").write_text("tampered", encoding="utf-8")
    (app_dir / f"{updater.APP_NAME_EN}.exe").write_text("binary", encoding="utf-8")
    patch_zip = _make_patch_zip(
        tmp_path / "patch-update.zip",
        included_files={"keep.txt": "new-content"},
        allowed_source_hashes={
            "keep.txt": ["sha256-will-not-match"],
        },
    )
    full_zip = _make_full_zip(
        tmp_path / "full-update.zip",
        "9.9.9",
        {
            "keep.txt": "full-content",
            "new.txt": "from-full",
        },
    )
    full_sha256 = updater._sha256_file(str(full_zip))
    session_path = _write_session(
        tmp_path,
        app_dir=app_dir,
        zip_path=patch_zip,
        is_patch=True,
        full_download_url="https://example.com/full-update.zip",
        full_package_sha256=full_sha256,
        full_package_size_mb=123.4,
    )
    stage_events: list[tuple[str, str]] = []

    def fake_download_update(url, dest_dir=None, progress_callback=None, **kwargs):
        assert url == "https://example.com/full-update.zip"
        assert kwargs.get("expected_sha256") == full_sha256
        target_dir = Path(dest_dir or tmp_path / "download")
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / full_zip.name
        shutil.copy2(full_zip, target)
        if progress_callback:
            progress_callback(1, 1)
        return str(target)

    monkeypatch.setattr(updater, "_wait_for_process_exit", lambda pid: None)
    monkeypatch.setattr(updater, "download_update", fake_download_update)

    result = updater.run_update_session(
        session_path,
        stage_callback=lambda key, text: stage_events.append((key, text)),
    )

    assert result["success"] is True
    assert result["session"].is_patch is False
    assert (app_dir / "keep.txt").read_text(encoding="utf-8") == "full-content"
    assert (app_dir / "new.txt").read_text(encoding="utf-8") == "from-full"
    assert any("正在改用完整安装包" in text for _key, text in stage_events)
    assert any("正在下载完整安装包" in text for _key, text in stage_events)


def test_run_update_session_does_not_fallback_when_patch_rollback_fails(
    tmp_path,
    monkeypatch,
):
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / "keep.txt").write_text("old-content", encoding="utf-8")
    (app_dir / f"{updater.APP_NAME_EN}.exe").write_text("binary", encoding="utf-8")
    patch_zip = _make_patch_zip(
        tmp_path / "patch-update.zip",
        included_files={"keep.txt": "new-content"},
        allowed_source_hashes={
            "keep.txt": [updater._sha256_file(str(app_dir / "keep.txt"))],
        },
    )
    full_zip = _make_full_zip(
        tmp_path / "full-update.zip",
        "9.9.9",
        {"keep.txt": "full-content"},
    )
    session_path = _write_session(
        tmp_path,
        app_dir=app_dir,
        zip_path=patch_zip,
        is_patch=True,
        full_download_url="https://example.com/full-update.zip",
        full_package_sha256=updater._sha256_file(str(full_zip)),
        full_package_size_mb=123.4,
    )
    download_calls: list[str] = []
    real_apply_patch = updater._apply_patch_update

    def flaky_apply(session, extract_root, patch_manifest):
        real_apply_patch(session, extract_root, patch_manifest)
        raise RuntimeError("patch failed after apply")

    def failing_rollback(_session, _backup_dir, _patch_backup):
        raise RuntimeError("rollback failed")

    def fake_download_update(url, **_kwargs):
        download_calls.append(url)
        return str(full_zip)

    monkeypatch.setattr(updater, "_wait_for_process_exit", lambda pid: None)
    monkeypatch.setattr(updater, "_apply_patch_update", flaky_apply)
    monkeypatch.setattr(updater, "_rollback_patch", failing_rollback)
    monkeypatch.setattr(updater, "download_update", fake_download_update)

    result = updater.run_update_session(session_path)

    assert result["success"] is False
    assert result["error_code"] == "rollback_failed"
    assert download_calls == []


def test_run_update_session_applies_patch_when_missing_file_is_allowed(tmp_path, monkeypatch):
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / "keep.txt").write_text("old-content", encoding="utf-8")
    (app_dir / f"{updater.APP_NAME_EN}.exe").write_text("binary", encoding="utf-8")
    zip_path = _make_patch_zip(
        tmp_path / "patch-update.zip",
        included_files={"keep.txt": "new-content", "new.txt": "brand-new"},
        allowed_source_hashes={
            "keep.txt": [updater._sha256_file(str(app_dir / "keep.txt"))],
            "new.txt": [updater.PATCH_MISSING_SENTINEL],
        },
    )
    session_path = _write_session(tmp_path, app_dir=app_dir, zip_path=zip_path, is_patch=True)

    monkeypatch.setattr(updater, "_wait_for_process_exit", lambda pid: None)

    result = updater.run_update_session(session_path)

    assert result["success"] is True
    assert (app_dir / "keep.txt").read_text(encoding="utf-8") == "new-content"
    assert (app_dir / "new.txt").read_text(encoding="utf-8") == "brand-new"


def test_run_update_session_reports_patch_validation_progress(tmp_path, monkeypatch):
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / "keep.txt").write_text("old-content", encoding="utf-8")
    (app_dir / f"{updater.APP_NAME_EN}.exe").write_text("binary", encoding="utf-8")
    zip_path = _make_patch_zip(
        tmp_path / "patch-update.zip",
        included_files={
            "keep.txt": "new-content",
            "new.txt": "brand-new",
        },
        allowed_source_hashes={
            "keep.txt": [updater._sha256_file(str(app_dir / "keep.txt"))],
            "new.txt": [updater.PATCH_MISSING_SENTINEL],
        },
    )
    session_path = _write_session(tmp_path, app_dir=app_dir, zip_path=zip_path, is_patch=True)
    stage_events: list[tuple[str, str]] = []

    monkeypatch.setattr(updater, "PROGRESS_THROTTLE_SECONDS", 0)
    monkeypatch.setattr(updater, "_wait_for_process_exit", lambda pid: None)

    result = updater.run_update_session(
        session_path,
        stage_callback=lambda key, text: stage_events.append((key, text)),
    )

    assert result["success"] is True
    validate_messages = [text for key, text in stage_events if key == "validate"]
    assert "校验安装环境" in validate_messages
    assert "正在清理上次失败残留" in validate_messages
    assert "正在检查写入权限" in validate_messages
    assert "正在检查已安装的文件（1/2）" in validate_messages
    assert "正在检查已安装的文件（2/2）" in validate_messages
    assert "正在解压更新文件（1/3）" in validate_messages
    assert "正在解压更新文件（3/3）" in validate_messages


def test_run_update_session_reports_patch_hash_progress_inside_large_file(tmp_path, monkeypatch):
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    large_file = app_dir / "large.bin"
    large_file.write_bytes(b"x" * (256 * 1024 + 1))
    (app_dir / f"{updater.APP_NAME_EN}.exe").write_text("binary", encoding="utf-8")
    zip_path = _make_patch_zip(
        tmp_path / "patch-update.zip",
        included_files={
            "large.bin": "new-content",
        },
        allowed_source_hashes={
            "large.bin": [updater._sha256_file(str(large_file))],
        },
    )
    session_path = _write_session(tmp_path, app_dir=app_dir, zip_path=zip_path, is_patch=True)
    stage_events: list[tuple[str, str]] = []

    monkeypatch.setattr(updater, "PROGRESS_THROTTLE_SECONDS", 0)
    monkeypatch.setattr(updater, "_wait_for_process_exit", lambda pid: None)

    result = updater.run_update_session(
        session_path,
        stage_callback=lambda key, text: stage_events.append((key, text)),
    )

    assert result["success"] is True
    validate_messages = [text for key, text in stage_events if key == "validate"]
    assert any(
        text.startswith("正在检查已安装的文件（1/1，")
        for text in validate_messages
    )


def test_run_update_session_cleans_stale_update_sessions_before_install(tmp_path, monkeypatch):
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / "old.txt").write_text("old-content", encoding="utf-8")
    (app_dir / f"{updater.APP_NAME_EN}.exe").write_text("binary", encoding="utf-8")
    stale_dir = app_dir / updater.INTERNAL_WORK_DIR / "stale-session"
    (stale_dir / "extract").mkdir(parents=True)
    (stale_dir / "extract" / "leftover.txt").write_text("leftover", encoding="utf-8")
    zip_path = _make_full_zip(
        tmp_path / "full-update.zip",
        "9.9.9",
        {
            "old.txt": "new-content",
            "new.txt": "brand-new",
        },
    )
    session_path = _write_session(
        tmp_path,
        app_dir=app_dir,
        zip_path=zip_path,
        is_patch=False,
        session_id="session-keep",
    )
    stage_events: list[tuple[str, str]] = []

    monkeypatch.setattr(updater, "PROGRESS_THROTTLE_SECONDS", 0)
    monkeypatch.setattr(updater, "_wait_for_process_exit", lambda pid: None)

    result = updater.run_update_session(
        session_path,
        stage_callback=lambda key, text: stage_events.append((key, text)),
    )

    assert result["success"] is True
    assert not stale_dir.exists()
    assert ("validate", "正在清理上次失败残留") in stage_events


def test_run_update_session_reports_stale_session_cleanup_failure(tmp_path, monkeypatch):
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / "old.txt").write_text("old-content", encoding="utf-8")
    (app_dir / f"{updater.APP_NAME_EN}.exe").write_text("binary", encoding="utf-8")
    stale_dir = app_dir / updater.INTERNAL_WORK_DIR / "stale-session"
    (stale_dir / "extract").mkdir(parents=True)
    (stale_dir / "extract" / "leftover.txt").write_text("leftover", encoding="utf-8")
    zip_path = _make_full_zip(
        tmp_path / "full-update.zip",
        "9.9.9",
        {
            "old.txt": "new-content",
            "new.txt": "brand-new",
        },
    )
    session_path = _write_session(
        tmp_path,
        app_dir=app_dir,
        zip_path=zip_path,
        is_patch=False,
        session_id="session-keep",
    )
    stage_events: list[tuple[str, str]] = []
    real_rmtree = shutil.rmtree

    monkeypatch.setattr(updater, "_wait_for_process_exit", lambda pid: None)

    def flaky_rmtree(path, *args, **kwargs):
        if Path(path) == stale_dir:
            raise PermissionError("used by another process")
        return real_rmtree(path, *args, **kwargs)

    monkeypatch.setattr(shutil, "rmtree", flaky_rmtree)

    result = updater.run_update_session(
        session_path,
        stage_callback=lambda key, text: stage_events.append((key, text)),
    )

    assert result["success"] is False
    assert result["error_code"] == "stale_session_cleanup_failed"
    assert result["rollback_ok"] is False
    assert "关闭软件" in result["user_message"]
    assert "重启" in result["user_message"]
    assert str(stale_dir) in result["error"]
    assert ("validate", "正在清理上次失败残留") in stage_events


def test_run_update_session_reports_full_package_validate_steps(tmp_path, monkeypatch):
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / "old.txt").write_text("old-content", encoding="utf-8")
    (app_dir / f"{updater.APP_NAME_EN}.exe").write_text("binary", encoding="utf-8")
    stale_dir = app_dir / updater.INTERNAL_WORK_DIR / "stale-session"
    stale_dir.mkdir(parents=True)
    (stale_dir / "leftover.txt").write_text("leftover", encoding="utf-8")
    zip_path = _make_full_zip(
        tmp_path / "full-update.zip",
        "9.9.9",
        {
            "old.txt": "new-content",
            "new.txt": "brand-new",
        },
    )
    session_path = _write_session(
        tmp_path,
        app_dir=app_dir,
        zip_path=zip_path,
        is_patch=False,
        session_id="session-keep",
    )
    stage_events: list[tuple[str, str]] = []

    monkeypatch.setattr(updater, "PROGRESS_THROTTLE_SECONDS", 0)
    monkeypatch.setattr(updater, "_wait_for_process_exit", lambda pid: None)

    result = updater.run_update_session(
        session_path,
        stage_callback=lambda key, text: stage_events.append((key, text)),
    )

    assert result["success"] is True
    validate_messages = [text for key, text in stage_events if key == "validate"]
    expected_messages = [
        "校验安装环境",
        "正在清理上次失败残留",
        "正在检查写入权限",
        "正在统计安装目录大小（已扫描 2 个文件）",
        "正在解压完整安装包（1/2）",
        "正在解压完整安装包（2/2）",
    ]
    for message in expected_messages:
        assert message in validate_messages
    indices = [validate_messages.index(message) for message in expected_messages]
    assert indices == sorted(indices)
