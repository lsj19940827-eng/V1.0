"""Exercise cancellation through the update dialog and a stalled HTTP transfer."""

import hashlib
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app_渠系计算前端.update_dialog import UpdateDialog
import updater


@pytest.fixture
def download_server():
    release = threading.Event()
    payload = b"a" * (10 * 1024 * 1024)
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def send_package_headers(self):
            requests.append((self.command, self.path))
            range_header = self.headers.get("Range")
            if range_header:
                first, last = map(int, re.fullmatch(r"bytes=(\d+)-(\d+)", range_header).groups())
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {first}-{last}/{len(payload)}")
            else:
                first, last = 0, len(payload) - 1
                self.send_response(200)
            self.send_header("Content-Length", str(last - first + 1))
            if self.path == "/patch.zip":
                self.send_header("Accept-Ranges", "bytes")
            self.end_headers()
            return first, last

        def do_HEAD(self):
            self.send_package_headers()

        def do_GET(self):
            first, last = self.send_package_headers()
            split = first + 1024 * 1024
            try:
                self.wfile.write(payload[first:split])
                self.wfile.flush()
                if release.wait(10):
                    self.wfile.write(payload[split:last + 1])
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        host, port = server.server_address
        try:
            yield f"http://{host}:{port}", payload, release, requests
        finally:
            release.set()
            server.shutdown()
            thread.join()


def _wait_for(predicate, timeout=4):
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        QTest.qWait(10)
    assert predicate()


def _start_download(server, monkeypatch, tmp_path, *, use_patch):
    base_url, payload, _release, _requests = server
    sha256 = hashlib.sha256(payload).hexdigest()
    info = updater.UpdateInfo({
        "latest_version": "99.0.0",
        "download_url": f"{base_url}/full.zip",
        "download_sha256": sha256,
        "file_size_mb": 10,
        "patch_url": f"{base_url}/patch.zip",
        "patch_sha256": sha256,
        "patch_size_mb": 10,
    })
    monkeypatch.setattr(updater.tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(updater, "_NUM_WORKERS", 2)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    app = QApplication.instance() or QApplication([])
    dialog = UpdateDialog(info=info, force_full_package_once=not use_patch)
    dialog.show()
    _wait_for(dialog._btn_download.isVisible)
    QTest.mouseClick(dialog._btn_download, Qt.LeftButton)
    return app, dialog


def _wait_for_stalled_download(dialog, tmp_path, use_patch):
    if use_patch:
        _wait_for(lambda: dialog._progress_bar.value() >= 20)
    else:
        _wait_for(lambda: any(path.stat().st_size >= 512 * 1024 for path in tmp_path.rglob("full.zip")))


@pytest.mark.parametrize("use_patch", [True, False], ids=["parallel-patch", "single-full"])
def test_cancel_stalled_download_and_retry(download_server, monkeypatch, tmp_path, use_patch):
    _base_url, payload, release, requests = download_server
    app, dialog = _start_download(download_server, monkeypatch, tmp_path, use_patch=use_patch)
    package_name = "patch.zip" if use_patch else "full.zip"
    try:
        _wait_for_stalled_download(dialog, tmp_path, use_patch)
        QTest.mouseClick(dialog._btn_cancel, Qt.LeftButton)
        _wait_for(lambda: dialog._status_label.text() == "已取消下载", timeout=2)
        assert dialog._btn_download.isEnabled()
        assert dialog._zip_path is None
        assert not list(tmp_path.iterdir())
        assert {path for _, path in requests} == {f"/{package_name}"}

        release.set()
        QTest.mouseClick(dialog._btn_download, Qt.LeftButton)
        _wait_for(lambda: dialog._zip_path is not None)
        assert Path(dialog._zip_path).read_bytes() == payload
        assert dialog._btn_download.text() == "立即安装更新"
        assert {path for _, path in requests} == {f"/{package_name}"}
    finally:
        release.set()
        thread = dialog._download_thread
        if thread and thread.isRunning():
            thread.wait(3000)
        dialog.close()


@pytest.mark.parametrize("action", ["close", "escape"])
def test_close_during_stalled_download(download_server, monkeypatch, tmp_path, action):
    _base_url, _payload, release, requests = download_server
    app, dialog = _start_download(download_server, monkeypatch, tmp_path, use_patch=True)
    try:
        _wait_for_stalled_download(dialog, tmp_path, True)
        started = time.monotonic()
        if action == "close":
            dialog.close()
        else:
            QTest.keyClick(dialog, Qt.Key_Escape)
        assert time.monotonic() - started < 1
        _wait_for(lambda: not dialog.isVisible(), timeout=2)
        assert dialog._download_thread is None
        assert not list(tmp_path.iterdir())
        assert {path for _, path in requests} == {"/patch.zip"}
    finally:
        release.set()
        thread = dialog._download_thread
        if thread and thread.isRunning():
            thread.wait(3000)
        dialog.close()


@pytest.mark.parametrize("success", [True, False], ids=["ready-to-install", "ready-to-fallback"])
def test_cancellation_wins_over_a_result_queued_for_the_dialog(monkeypatch, tmp_path, success):
    calls = []

    def completed_download(url, **_kwargs):
        calls.append(url)
        if not success:
            raise TimeoutError("download stalled")
        package_dir = tmp_path / "canal_update_completed"
        package_dir.mkdir()
        package = package_dir / "patch.zip"
        package.write_bytes(b"completed download")
        return str(package)

    monkeypatch.setattr(updater, "download_update", completed_download)
    app = QApplication.instance() or QApplication([])
    info = updater.UpdateInfo({
        "latest_version": "99.0.0",
        "download_url": "https://example.com/full.zip",
        "patch_url": "https://example.com/patch.zip",
    })
    dialog = UpdateDialog(info=info)
    dialog.show()
    try:
        _wait_for(dialog._btn_download.isVisible)
        dialog._btn_download.click()
        assert dialog._download_thread.wait(3000)
        dialog._btn_cancel.click()
        _wait_for(lambda: dialog._status_label.text() == "已取消下载", timeout=2)
        assert calls == [["https://example.com/patch.zip"]]
        assert dialog._zip_path is None
        assert not dialog._patch_failed
        assert not list(tmp_path.iterdir())
    finally:
        dialog.close()
