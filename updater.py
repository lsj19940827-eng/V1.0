# -*- coding: utf-8 -*-
"""
应用内自动更新模块
功能：
1. 从 GitHub Gist 获取版本信息
2. 优先下载通用增量补丁包（覆盖所有 >= min_patch_version 的旧版本）
3. 版本不在补丁范围内、补丁不适用或下载失败时回退到全量包
4. 通过独立更新助手实现"关闭旧程序 → 覆盖文件 → 启动新程序"

更新源：GitHub Gist
下载优先级：通用补丁包 > 全量包
远程版本清单格式（version.json）：
{
    "latest_version": "1.0.7",
    "download_url": "https://github.com/.../CanalHydraulicCalc-V1.0.7.zip",
    "patch_url": "https://github.com/.../CanalHydraulicCalc-V1.0.7-patch.zip",
    "changelog": "- 修复xxx\\n- 新增xxx",
    "release_date": "2026-03-01",
    "min_version": "1.0.0",
    "file_size_mb": 286.5,
    "patch_size_mb": 5.2,
    "min_patch_version": "1.0.4"
}
"""

import hashlib
import json
import os
import re
import shutil
import socket
import sys
import tempfile
import threading
import time
import urllib.request
import urllib.error
import zipfile
import uuid
import subprocess
import fnmatch
from contextlib import contextmanager
from dataclasses import dataclass, asdict, replace, field
from pathlib import Path
from typing import Optional, Callable

from filesystem_paths import filesystem_path
from version import APP_VERSION, APP_NAME_EN
from repo_config import (
    GITHUB_VERSION_URL as _GITHUB_VERSION_URL,
    DOWNLOAD_PROXIES as _DOWNLOAD_PROXIES,
)
from update_artifact_rules import (
    DEFAULT_PRESERVE_PATTERNS as DEFAULT_RUNTIME_PRESERVE_PATTERNS,
    normalize_relative_path,
    path_matches_patterns,
)

_CHECK_TIMEOUT = 8  # 妫€鏌ユ洿鏂拌秴鏃讹紙绉掞級
_PROXY_PROBE_TIMEOUT = 5  # 代理探测超时（秒）
PROGRESS_THROTTLE_SECONDS = 0.5


# ============================================================
# 鐗堟湰姣旇緝
# ============================================================
def _parse_version(v: str) -> tuple:
    """将版本字符串解析为可比较的 4 段整数元组。"""
    if not isinstance(v, str):
        return (0, 0, 0, 0)
    nums = re.findall(r"\d+", v)
    if not nums:
        return (0, 0, 0, 0)
    parts = [int(x) for x in nums[:4]]
    while len(parts) < 4:
        parts.append(0)
    return tuple(parts)


def compare_versions(a: str, b: str) -> int:
    """
    比较两个版本号。
    Returns:
        1  -> a > b
        0  -> a == b
        -1 -> a < b
    """
    pa = _parse_version(a)
    pb = _parse_version(b)
    if pa > pb:
        return 1
    if pa < pb:
        return -1
    return 0


def is_newer(remote_ver: str, local_ver: str = APP_VERSION) -> bool:
    """远程版本是否比本地版本新。"""
    return compare_versions(remote_ver, local_ver) > 0


def _coerce_url_list(value) -> list[str]:
    """把 version.json 中的单个或多个下载地址整理为列表。"""
    if not value:
        return []
    if isinstance(value, str):
        items = [value]
    elif isinstance(value, (list, tuple)):
        items = list(value)
    else:
        return []
    urls: list[str] = []
    for item in items:
        url = str(item or "").strip()
        if url and url not in urls:
            urls.append(url)
    return urls


def _merge_url_candidates(primary: str, mirrors) -> list[str]:
    """主地址在前，镜像地址在后，去重后供下载重试。"""
    urls = _coerce_url_list(primary)
    for url in _coerce_url_list(mirrors):
        if url not in urls:
            urls.append(url)
    return urls


# ============================================================
# 妫€鏌ユ洿鏂?# ============================================================
class UpdateInfo:
    """从远程版本清单解析出的更新信息"""

    def __init__(self, data: dict):
        self.latest_version: str = data.get("latest_version", "0.0.0")
        # 优先使用直连地址，由客户端统一决定是否套代理。
        self.download_url: str = data.get("download_url_direct") or data.get("download_url", "")
        self.patch_url: str = data.get("patch_url_direct") or data.get("patch_url", "")
        self.download_sha256: str = data.get("download_sha256", "")
        self.patch_sha256: str = data.get("patch_sha256", "")
        self.source: str = data.get("source", "")
        self.channel: str = data.get("channel", "")
        self.changelog: str = data.get("changelog", "")
        self.release_date: str = data.get("release_date", "")
        self.min_version: str = data.get("min_version", "0.0.0")
        self.file_size_mb: float = data.get("file_size_mb", 0)
        self.patch_size_mb: float = data.get("patch_size_mb", 0)
        self.min_patch_version: str = data.get("min_patch_version", "")
        self.download_url_proxy: str = data.get("download_url_proxy", "")
        self.patch_url_proxy: str = data.get("patch_url_proxy", "")
        self.download_url_mirrors: list[str] = _coerce_url_list(data.get("download_url_mirrors", []))
        self.patch_url_mirrors: list[str] = _coerce_url_list(data.get("patch_url_mirrors", []))
        self.download_urls: list[str] = _merge_url_candidates(
            self.download_url,
            self.download_url_mirrors,
        )
        self.patch_urls: list[str] = _merge_url_candidates(
            self.patch_url,
            self.patch_url_mirrors,
        )
        self.allow_downgrade: bool = False
        # 兼容旧版 version.json 中的 patch_base_version 字段
        if not self.min_patch_version:
            self.min_patch_version = data.get("patch_base_version", "")

    @property
    def version_cmp(self) -> int:
        return compare_versions(self.latest_version, APP_VERSION)

    @property
    def is_newer_than_local(self) -> bool:
        return self.version_cmp > 0

    @property
    def is_older_than_local(self) -> bool:
        return self.version_cmp < 0

    @property
    def can_offer_downgrade(self) -> bool:
        """
        正式通道可提供“降级安装”入口：
        - 远程正式版低于当前本地版本
        - 存在可下载全量包
        """
        return (
            self.is_older_than_local
            and bool(self.download_url)
        )

    @property
    def has_update(self) -> bool:
        return self.is_newer_than_local or (
            self.allow_downgrade and self.can_offer_downgrade
        )

    @property
    def is_forced(self) -> bool:
        """当前版本低于最低要求版本时，强制更新"""
        return compare_versions(APP_VERSION, self.min_version) < 0

    @property
    def has_patch(self) -> bool:
        """是否提供了增量补丁包"""
        return bool(self.patch_url)

    @property
    def can_use_patch(self) -> bool:
        """当前版本是否可以使用通用补丁包（范围判断：APP_VERSION >= min_patch_version）"""
        if not self.has_patch:
            return False
        if not self.min_patch_version:
            return True
        return compare_versions(APP_VERSION, self.min_patch_version) >= 0


def _check_remote(url: str, source_name: str) -> Optional[UpdateInfo]:
    """浠庤繙绋?URL 璇诲彇鐗堟湰淇℃伅"""
    try:
        if not url:
            return None
        req = urllib.request.Request(
            url,
            headers={"User-Agent": f"{APP_NAME_EN}/{APP_VERSION}"},
        )
        with urllib.request.urlopen(req, timeout=_CHECK_TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        info = UpdateInfo(data)
        info.source = source_name
        return info
    except Exception:
        return None


def check_for_update(allow_downgrade: bool = False) -> Optional[UpdateInfo]:
    """
    Check updates from GitHub.
    Args:
        allow_downgrade: 是否允许在正式通道提供降级入口
    Returns:
        UpdateInfo or None
    """
    info = _check_remote(_GITHUB_VERSION_URL, "github:prod")
    if info is not None:
        info.allow_downgrade = bool(allow_downgrade)
        return info

    return None

# ============================================================
# 代理探测：自动选择最快下载源
# ============================================================
def _pick_fastest_url(url: str, cancel_event=None) -> str:
    """
    并发探测各代理前缀，返回第一个有效文件响应的完整 URL。
    探测失败或超时则跳过，全部失败时返回原始直连 URL。
    """
    if not url.startswith("https://github.com/"):
        return url  # 非 GitHub URL 不走代理

    candidates = []
    for prefix in _DOWNLOAD_PROXIES:
        candidates.append(prefix + url if prefix else url)

    result_holder = [None]
    found_event = threading.Event()

    def _probe(candidate_url: str):
        try:
            req = urllib.request.Request(
                candidate_url, method="HEAD",
                headers={"User-Agent": f"{APP_NAME_EN}/{APP_VERSION}"},
            )
            with urllib.request.urlopen(req, timeout=_PROXY_PROBE_TIMEOUT) as resp:
                content_type = resp.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
                # 某些代理只返回状态为 200 的网页，不能把这类响应当成更新包。
                is_web_page = content_type.startswith("text/") or content_type in {
                    "application/xhtml+xml", "application/json",
                }
                if resp.status < 400 and not is_web_page and not found_event.is_set():
                    result_holder[0] = candidate_url
                    found_event.set()
        except Exception:
            pass

    threads = [threading.Thread(target=_probe, args=(c,), daemon=True) for c in candidates]
    for t in threads:
        t.start()
    deadline = time.monotonic() + _PROXY_PROBE_TIMEOUT + 1
    while not found_event.is_set():
        _check_download_cancelled(cancel_event)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        found_event.wait(min(remaining, 0.1) if cancel_event is not None else remaining)

    chosen = result_holder[0] or url
    if chosen != url:
        prefix_used = chosen[: len(chosen) - len(url)]
        print(f"[updater] 使用代理加速: {prefix_used}")
    return chosen


def _strip_proxy_prefix(url: str) -> str:
    """去掉代理前缀，还原为 GitHub 直连 URL（用于兜底重试）"""
    for prefix in _DOWNLOAD_PROXIES:
        if prefix and url.startswith(prefix):
            return url[len(prefix):]
    return url


class PartialDownloadError(Exception):
    """多线程分段下载部分失败时抛出，保留已下载内容供断点续传"""
    def __init__(self, dest_path: str, segments: list, failed_indices: set, total: int):
        self.dest_path = dest_path
        self.segments = segments          # list of (start, end)
        self.failed_indices = failed_indices  # 失败的分段下标集合
        self.total = total
        super().__init__(f"{len(failed_indices)}/{len(segments)} segments failed")


# ============================================================
# 涓嬭浇鏇存柊鍖?# ============================================================
_NUM_WORKERS = max(1, min(16, int(os.getenv("UPDATER_DOWNLOAD_WORKERS", "8"))))
_CHUNK_SIZE = 1024 * 1024  # 1MB per read
_INTERACTIVE_REQUEST_TIMEOUT = 10


def _check_download_cancelled(cancel_event):
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("download cancelled")


class DownloadCancellation(threading.Event):
    """Interrupt active HTTP reads when the user cancels the download."""

    def __init__(self):
        super().__init__()
        self._lock = threading.Lock()
        self._sockets: set[socket.socket] = set()

    def set(self):
        with self._lock:
            super().set()
            active_sockets = tuple(self._sockets)
        for stream in active_sockets:
            try:
                # Wake the reader without closing its buffered response from another thread.
                socket.socket.shutdown(stream, socket.SHUT_RDWR)
            except OSError:
                pass
            if os.name == "nt":
                # Winsock may leave the read waiting after shutdown until the handle closes.
                handle = stream.detach()
                if handle != -1:
                    try:
                        socket.close(handle)
                    except OSError:
                        pass

    @contextmanager
    def watch_response(self, response, read_timeout):
        # urllib's HTTPResponse wraps the socket in a buffered SocketIO reader.
        stream = getattr(getattr(getattr(response, "fp", None), "raw", None), "_sock", None)
        with self._lock:
            _check_download_cancelled(self)
            if isinstance(stream, socket.socket):
                stream.settimeout(read_timeout)
                self._sockets.add(stream)
        try:
            yield
        finally:
            with self._lock:
                self._sockets.discard(stream)


@contextmanager
def _open_download_response(request, timeout, cancel_event):
    _check_download_cancelled(cancel_event)
    # Until headers arrive there is no response socket to interrupt.
    interactive = isinstance(cancel_event, DownloadCancellation)
    request_timeout = _INTERACTIVE_REQUEST_TIMEOUT if interactive else timeout
    with urllib.request.urlopen(request, timeout=request_timeout) as response:
        if interactive:
            with cancel_event.watch_response(response, timeout):
                yield response
        else:
            _check_download_cancelled(cancel_event)
            yield response


def _remove_download_file(path):
    try:
        os.remove(path)
    except OSError:
        pass


def _expected_segment_length(start: int, end: int) -> int:
    """返回分段应下载的总字节数。"""
    return max(0, end - start + 1)


def _segment_content_range_ok(content_range: str, start: int, end: int) -> bool:
    """判断 Range 响应是否与请求的分段一致。"""
    if not content_range:
        return False
    return content_range.startswith(f"bytes {start}-{end}/")


def _download_segment(
    url: str, start: int, end: int, dest_path: str,
    progress_arr: list, seg_idx: int,
    cancel_event=None,
):
    """将 [start, end] 字节段写入目标文件的对应位置。"""
    headers = {
        "User-Agent": f"{APP_NAME_EN}/updater",
        "Range": f"bytes={start}-{end}",
    }
    req = urllib.request.Request(url, headers=headers)
    expected_bytes = _expected_segment_length(start, end)
    downloaded = 0
    with _open_download_response(req, 120, cancel_event) as resp:
        status = getattr(resp, "status", None)
        if status not in (None, 206):
            raise IOError(f"Range 响应异常：期望 206，实际 {status}")
        if status == 206 and not _segment_content_range_ok(resp.headers.get("Content-Range", ""), start, end):
            raise IOError(f"Range 响应范围不匹配：{resp.headers.get('Content-Range', '')}")
        with open(dest_path, "r+b") as f:
            f.seek(start)
            while True:
                _check_download_cancelled(cancel_event)
                chunk = resp.read1(_CHUNK_SIZE)
                _check_download_cancelled(cancel_event)
                if not chunk:
                    break
                f.write(chunk)
                downloaded += len(chunk)
                progress_arr[seg_idx] = downloaded
    if downloaded != expected_bytes:
        raise IOError(f"分段下载字节数不完整：期望 {expected_bytes}，实际 {downloaded}")


def _download_from_url(
    url: str,
    dest_dir: str,
    progress_callback: Optional[Callable[[int, int], None]] = None,
    cancel_event=None,
) -> str:
    """从 HTTP URL 下载更新包，支持并发分段。"""
    from concurrent.futures import ThreadPoolExecutor, as_completed

    filename = url.rsplit("/", 1)[-1] or f"{APP_NAME_EN}-update.zip"
    dest_path = os.path.join(dest_dir, filename)

    # 鐢?HEAD 璇锋眰鎺㈡祴鏂囦欢澶у皬鍜?Range 鏀寔锛堥伩鍏嶄笅杞芥暣涓枃浠讹級
    req = urllib.request.Request(
        url, method="HEAD",
        headers={"User-Agent": f"{APP_NAME_EN}/{APP_VERSION}"},
    )
    with _open_download_response(req, 60, cancel_event) as resp:
        total = int(resp.headers.get("Content-Length", 0))
        accept_ranges = resp.headers.get("Accept-Ranges", "").lower() == "bytes"
    _check_download_cancelled(cancel_event)

    if total <= 0 or total < 10 * 1024 * 1024 or not accept_ranges:
        return _download_single(url, dest_path, total, progress_callback, cancel_event)

    with open(dest_path, "wb") as f:
        f.seek(total - 1)
        f.write(b"\0")

    # 鍒嗘
    num_workers = min(_NUM_WORKERS, max(1, total // (5 * 1024 * 1024)))
    seg_size = total // num_workers
    segments = []
    for i in range(num_workers):
        start = i * seg_size
        end = (total - 1) if i == num_workers - 1 else (start + seg_size - 1)
        segments.append((start, end))

    progress_arr = [0] * num_workers

    # 鍚姩杩涘害鐩戞帶
    _CB_INTERVAL = 0.2
    stop_event = threading.Event()

    def _report_progress():
        while not stop_event.is_set():
            if progress_callback:
                progress_callback(sum(progress_arr), total)
            stop_event.wait(_CB_INTERVAL)

    monitor = threading.Thread(target=_report_progress, daemon=True)
    monitor.start()

    # 并发下载，收集所有失败分段（不提前中止）
    future_to_idx: dict = {}
    failed_indices: set = set()
    cancelled = False
    try:
        with ThreadPoolExecutor(max_workers=num_workers) as pool:
            for i, (start, end) in enumerate(segments):
                fut = pool.submit(
                    _download_segment, url, start, end, dest_path,
                    progress_arr, i, cancel_event,
                )
                future_to_idx[fut] = i

            for fut in as_completed(future_to_idx):
                try:
                    fut.result()
                except InterruptedError:
                    cancelled = True
                    failed_indices.add(future_to_idx[fut])
                except Exception:
                    failed_indices.add(future_to_idx[fut])
    except Exception:
        _remove_download_file(dest_path)
        raise
    finally:
        stop_event.set()
        monitor.join(timeout=1)

    if cancelled or (cancel_event is not None and cancel_event.is_set()):
        _remove_download_file(dest_path)
        raise InterruptedError("download cancelled")

    if failed_indices:
        # 保留已下载的分段，抛出专用异常供上层断点续传
        raise PartialDownloadError(dest_path, segments, failed_indices, total)

    if progress_callback:
        progress_callback(total, total)

    if total > 0 and os.path.getsize(dest_path) != total:
        actual_size = os.path.getsize(dest_path)
        try:
            os.remove(dest_path)
        except OSError:
            pass
        raise IOError(f"下载文件大小不匹配：期望 {total}，实际 {actual_size}")

    return dest_path


def _resume_segments(
    url: str,
    dest_path: str,
    segments: list,
    failed_indices: set,
    already_bytes: int,
    total: int,
    progress_callback: Optional[Callable[[int, int], None]] = None,
    cancel_event=None,
) -> str:
    """
    仅重新下载失败的分段，复用已写入文件的其余分段（断点续传）。
    url 应为直连 GitHub URL。
    """
    from concurrent.futures import ThreadPoolExecutor, as_completed
    n = len(failed_indices)
    progress_arr = [0] * n
    stop_event = threading.Event()

    def _report():
        while not stop_event.is_set():
            if progress_callback:
                progress_callback(already_bytes + sum(progress_arr), total)
            stop_event.wait(0.2)

    monitor = threading.Thread(target=_report, daemon=True)
    monitor.start()

    try:
        with ThreadPoolExecutor(max_workers=n) as pool:
            futures = []
            for j, i in enumerate(sorted(failed_indices)):
                start, end = segments[i]
                fut = pool.submit(
                    _download_segment, url, start, end, dest_path,
                    progress_arr, j, cancel_event,
                )
                futures.append(fut)
            for fut in as_completed(futures):
                fut.result()  # 若直连也失败则直接抛出
        _check_download_cancelled(cancel_event)
    except Exception:
        _remove_download_file(dest_path)
        raise
    finally:
        stop_event.set()
        monitor.join(timeout=1)

    if progress_callback:
        progress_callback(total, total)

    if total > 0 and os.path.getsize(dest_path) != total:
        actual_size = os.path.getsize(dest_path)
        try:
            os.remove(dest_path)
        except OSError:
            pass
        raise IOError(f"断点续传后的文件大小不匹配：期望 {total}，实际 {actual_size}")

    return dest_path


def _download_single(
    url: str, dest_path: str, total: int,
    progress_callback: Optional[Callable[[int, int], None]] = None,
    cancel_event=None,
) -> str:
    """通过单个 HTTP 请求下载更新包。"""
    req = urllib.request.Request(
        url, headers={"User-Agent": f"{APP_NAME_EN}/{APP_VERSION}"}
    )
    downloaded = 0
    last_cb_time = 0.0
    _CB_INTERVAL = 0.2

    with _open_download_response(req, 60, cancel_event) as resp:
        if total <= 0:
            total = int(resp.headers.get("Content-Length", 0))
        try:
            with open(dest_path, "wb") as f:
                while True:
                    _check_download_cancelled(cancel_event)
                    chunk = resp.read1(_CHUNK_SIZE)
                    _check_download_cancelled(cancel_event)
                    if not chunk:
                        break
                    f.write(chunk)
                    downloaded += len(chunk)
                    if progress_callback:
                        now = time.monotonic()
                        if now - last_cb_time >= _CB_INTERVAL:
                            progress_callback(downloaded, total)
                            last_cb_time = now
        except Exception:
            _remove_download_file(dest_path)
            raise

    if progress_callback:
        progress_callback(downloaded, total)

    if total > 0 and downloaded != total:
        _remove_download_file(dest_path)
        raise IOError(f"下载文件大小不完整：期望 {total}，实际 {downloaded}")

    return dest_path


def _verify_package_checksum(zip_path: str, expected_sha256: str, cancel_event=None):
    """校验下载包完整性，避免把坏包交给安装流程。"""
    expected_sha256 = (expected_sha256 or "").strip().lower()
    if not expected_sha256:
        return

    def check_progress(_read, _total):
        _check_download_cancelled(cancel_event)

    actual_sha256 = _sha256_file(zip_path, check_progress if cancel_event is not None else None).lower()
    if actual_sha256 != expected_sha256:
        raise UpdatePreparationError("下载的更新包校验失败，请重新下载后再试。")


def _download_update_one_url(
    url: str,
    dest_dir: str,
    progress_callback: Optional[Callable[[int, int], None]] = None,
    expected_sha256: str = "",
    cancel_event=None,
) -> str:
    """下载单个候选地址，并在成功后校验 checksum。"""
    download_path = ""
    # 在本层选源并保留实际地址，失败后才有条件识别代理并直连续传。
    selected_url = _pick_fastest_url(url, cancel_event)
    _check_download_cancelled(cancel_event)
    try:
        download_path = _download_from_url(selected_url, dest_dir, progress_callback, cancel_event)
    except InterruptedError:
        raise  # 取消不走代理回退逻辑
    except PartialDownloadError as e:
        # 代理中途断流：已下载分段保留，仅直连补全失败分段
        try:
            _check_download_cancelled(cancel_event)
            direct_url = _strip_proxy_prefix(selected_url)
            if direct_url == selected_url:
                raise
            already = sum(
                e.segments[i][1] - e.segments[i][0] + 1
                for i in range(len(e.segments))
                if i not in e.failed_indices
            )
            print(
                f"[updater] 代理中途失败 "
                f"({len(e.failed_indices)}/{len(e.segments)} 段)，"
                f"断点续传 {already // (1024*1024)} MB 已保留，"
                f"直连补全剩余分段"
            )
            # 进度重置到确认已完成的字节数，避免进度条回跳
            if progress_callback:
                progress_callback(already, e.total)
            download_path = _resume_segments(
                direct_url, e.dest_path, e.segments,
                e.failed_indices, already, e.total, progress_callback,
                cancel_event,
            )
        except Exception:
            _remove_download_file(e.dest_path)
            raise
    except Exception:
        _check_download_cancelled(cancel_event)
        direct_url = _strip_proxy_prefix(selected_url)
        if direct_url != selected_url:
            print(f"[updater] 代理连接失败，回退直连: {direct_url}")
            download_path = _download_from_url(direct_url, dest_dir, progress_callback, cancel_event)
        else:
            raise
    try:
        _check_download_cancelled(cancel_event)
        _verify_package_checksum(download_path, expected_sha256, cancel_event)
        _check_download_cancelled(cancel_event)
        return download_path
    except Exception:
        _remove_download_file(download_path)
        raise


def download_update(
    url: str | list[str] | tuple[str, ...],
    dest_dir: Optional[str] = None,
    progress_callback: Optional[Callable[[int, int], None]] = None,
    source: str = "",
    expected_sha256: str = "",
    cancel_event=None,
) -> str:
    """
    Download update zip to local temp directory.
    source is kept for backward compatibility and is ignored now.
    如果代理下载失败，自动去掉代理前缀回退到 GitHub 直连重试。
    支持 cancel_event (threading.Event) 取消下载。
    """
    _ = source
    candidates = _coerce_url_list(url)
    if not candidates:
        raise UpdatePreparationError("没有可用的更新包下载地址。")

    _check_download_cancelled(cancel_event)
    owns_dest_dir = dest_dir is None
    if owns_dest_dir:
        dest_dir = tempfile.mkdtemp(prefix="canal_update_")

    last_error: Optional[BaseException] = None
    try:
        for candidate in candidates:
            _check_download_cancelled(cancel_event)
            try:
                return _download_update_one_url(
                    candidate, dest_dir, progress_callback, expected_sha256, cancel_event,
                )
            except InterruptedError:
                raise
            except Exception as exc:
                _check_download_cancelled(cancel_event)
                last_error = exc
                print(f"[updater] 下载源失败，尝试下一个源: {candidate}")

        if last_error:
            raise last_error
        raise UpdatePreparationError("所有更新包下载地址都不可用。")
    except Exception:
        if owns_dest_dir:
            try:
                os.rmdir(dest_dir)
            except OSError:
                pass
        raise

# ============================================================
# 安装会话 / 独立更新助手
# ============================================================
UPDATE_HELPER_NAME = f"{APP_NAME_EN}Updater"
UPDATE_HELPER_EXE = f"{UPDATE_HELPER_NAME}.exe"
UPDATE_FLAG_OPEN_DIALOG = "--show-update-dialog"
UPDATE_FLAG_FORCE_FULL_PACKAGE = "--force-full-package"
DEFAULT_PRESERVE_PATTERNS = list(DEFAULT_RUNTIME_PRESERVE_PATTERNS)
INSTALL_SLACK_BYTES = 256 * 1024 * 1024
INTERNAL_WORK_DIR = "_update_sessions"
PATCH_MISSING_SENTINEL = "__MISSING__"
PATCH_DIRECTORY_SENTINEL = "__UNEXPECTED_DIRECTORY__"
RETRY_MODE_FULL_PACKAGE = "full_package"


class UpdatePreparationError(RuntimeError):
    """安装前检查失败。"""


class UpdateInstallError(RuntimeError):
    """安装阶段失败。"""

    def __init__(
        self,
        message: str,
        *,
        code: str = "apply_failed",
        user_message: Optional[str] = None,
        retry_mode: Optional[str] = None,
    ):
        super().__init__(message)
        self.code = code
        self.user_message = user_message or message
        self.retry_mode = retry_mode


@dataclass
class UpdateSession:
    session_id: str
    app_dir: str
    main_exe_path: str
    download_zip_path: str
    is_patch: bool
    target_version: str
    current_version: str
    log_dir: str
    cleanup_targets: list[str]
    preserve_patterns: list[str]
    expected_package_sha256: str = ""
    full_download_url: str = ""
    full_download_urls: list[str] = field(default_factory=list)
    full_package_sha256: str = ""
    full_package_size_mb: float = 0
    parent_pid: int = 0
    work_dir: str = ""
    main_script_path: str = ""
    session_file: str = ""

    def to_payload(self) -> dict:
        payload = asdict(self)
        payload.pop("session_file", None)
        return payload

    def write(self, session_file: str) -> str:
        os.makedirs(os.path.dirname(session_file), exist_ok=True)
        with open(session_file, "w", encoding="utf-8") as f:
            json.dump(self.to_payload(), f, ensure_ascii=False, indent=2)
        self.session_file = session_file
        return session_file

    @classmethod
    def from_file(cls, session_file: str) -> "UpdateSession":
        with open(session_file, "r", encoding="utf-8") as f:
            payload = json.load(f)
        payload.setdefault("full_download_url", "")
        payload.setdefault("full_download_urls", _coerce_url_list(payload.get("full_download_url", "")))
        payload.setdefault("full_package_sha256", "")
        payload.setdefault("full_package_size_mb", 0)
        payload["session_file"] = session_file
        return cls(**payload)


def _get_project_root() -> str:
    return os.path.dirname(os.path.abspath(__file__))


def _get_app_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return _get_project_root()


def _get_main_entry() -> tuple[str, str]:
    if getattr(sys, "frozen", False):
        return sys.executable, ""
    return sys.executable, os.path.join(_get_project_root(), "main.py")


def _get_update_helper_entry() -> str:
    if getattr(sys, "frozen", False):
        return os.path.join(_get_app_dir(), UPDATE_HELPER_EXE)
    return os.path.join(_get_project_root(), "update_helper.py")


def _get_update_log_root() -> str:
    base_dir = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    root = os.path.join(base_dir, APP_NAME_EN, "updater")
    os.makedirs(root, exist_ok=True)
    return root


def _with_pythonpath(env: dict[str, str], project_root: str) -> dict[str, str]:
    env = env.copy()
    existing = env.get("PYTHONPATH", "")
    if existing:
        env["PYTHONPATH"] = os.pathsep.join([project_root, existing])
    else:
        env["PYTHONPATH"] = project_root
    return env


def _normalize_relpath(path: str) -> str:
    return normalize_relative_path(path)


def _should_preserve(rel_path: str, patterns: list[str]) -> bool:
    return path_matches_patterns(rel_path, patterns)


class _ThrottledProgressEmitter:
    """按固定节流间隔回报进度，避免窗口和日志被高频刷新刷满。"""

    def __init__(self, interval_sec: Optional[float] = None):
        self.interval_sec = PROGRESS_THROTTLE_SECONDS if interval_sec is None else interval_sec
        self._last_emit_time: Optional[float] = None

    def emit(self, callback: Optional[Callable], *args, force: bool = False):
        """满足节流条件时触发回调；结束时可强制回报最后一次。"""
        if callback is None:
            return
        now = time.monotonic()
        if (
            force
            or self.interval_sec <= 0
            or self._last_emit_time is None
            or now - self._last_emit_time >= self.interval_sec
        ):
            callback(*args)
            self._last_emit_time = now


def _dir_size(
    path: str,
    ignored_names: Optional[set[str]] = None,
    progress_callback: Optional[Callable[[str], None]] = None,
) -> int:
    ignored_names = ignored_names or set()
    total = 0
    scanned_files = 0
    progress_emitter = _ThrottledProgressEmitter()
    for root, dirs, files in os.walk(filesystem_path(path, extended=True)):
        dirs[:] = [d for d in dirs if d not in ignored_names]
        for filename in files:
            if filename in ignored_names:
                continue
            scanned_files += 1
            try:
                total += os.path.getsize(os.path.join(root, filename))
            except OSError:
                pass
            progress_emitter.emit(
                progress_callback,
                f"正在统计安装目录大小（已扫描 {scanned_files} 个文件）",
            )
    if scanned_files:
        progress_emitter.emit(
            progress_callback,
            f"正在统计安装目录大小（已扫描 {scanned_files} 个文件）",
            force=True,
        )
    return total


def _sha256_file(
    path: str,
    progress_callback: Optional[Callable[[int, int], None]] = None,
) -> str:
    """计算文件 SHA256；需要时按读取字节数回报进度。"""
    digest = hashlib.sha256()
    try:
        total_bytes = os.path.getsize(path)
    except OSError:
        total_bytes = 0
    read_bytes = 0
    progress_emitter = _ThrottledProgressEmitter()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(128 * 1024), b""):
            digest.update(chunk)
            read_bytes += len(chunk)
            progress_emitter.emit(progress_callback, read_bytes, total_bytes)
    if read_bytes:
        progress_emitter.emit(progress_callback, read_bytes, total_bytes, force=True)
    return digest.hexdigest()


def _format_hash_progress_detail(rel_path: str, read_bytes: int, total_bytes: int) -> str:
    """把单文件哈希读取进度转换成用户能看懂的短文案。"""
    display_name = os.path.basename(rel_path) or rel_path
    if total_bytes > 0:
        percent = min(100, int(read_bytes * 100 / total_bytes))
        return f"{display_name} {percent}%"
    read_mb = read_bytes / (1024 * 1024)
    return f"{display_name} 已读取 {read_mb:.1f} MB"


def _sha256_text(text: str) -> str:
    """计算文本内容的 SHA256，供补丁目标校验复用。"""
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def is_install_dir_writable(app_dir: Optional[str] = None) -> bool:
    app_dir = app_dir or _get_app_dir()
    marker = os.path.join(app_dir, f".update-write-test-{uuid.uuid4().hex}.tmp")
    try:
        with open(marker, "w", encoding="utf-8") as f:
            f.write("ok")
        os.remove(marker)
        return True
    except OSError:
        return False


def estimate_required_space(
    zip_path: str,
    is_patch: bool,
    app_dir: Optional[str] = None,
    progress_callback: Optional[Callable[[str], None]] = None,
) -> int:
    app_dir = app_dir or _get_app_dir()
    zip_size = os.path.getsize(zip_path)
    if is_patch:
        return zip_size * 2 + INSTALL_SLACK_BYTES
    app_size = _dir_size(
        app_dir,
        ignored_names={INTERNAL_WORK_DIR, "__pycache__"},
        progress_callback=progress_callback,
    )
    return zip_size + app_size + INSTALL_SLACK_BYTES


def ensure_update_package_ready(
    zip_path: str,
    expected_sha256: str = "",
) -> dict:
    """只校验更新包本身，避免安装前重复扫描整个安装目录。"""
    if not zip_path or not os.path.isfile(zip_path):
        raise UpdatePreparationError("未找到已下载的更新包，请重新下载后再试。")
    if not os.access(zip_path, os.R_OK):
        raise UpdatePreparationError("更新包无法读取，请重新下载后再试。")
    _verify_package_checksum(zip_path, expected_sha256)
    return {
        "zip_path": zip_path,
        "zip_size": os.path.getsize(zip_path),
    }


def ensure_install_ready(
    zip_path: str,
    is_patch: bool,
    app_dir: Optional[str] = None,
    expected_sha256: str = "",
    progress_callback: Optional[Callable[[str], None]] = None,
) -> dict:
    app_dir = app_dir or _get_app_dir()
    if progress_callback:
        progress_callback("正在校验更新包完整性")
    package_info = ensure_update_package_ready(zip_path, expected_sha256)
    if not os.path.isdir(app_dir):
        raise UpdatePreparationError("当前安装目录不存在，无法继续安装。")
    if progress_callback:
        progress_callback("正在检查写入权限")
    if not is_install_dir_writable(app_dir):
        raise UpdatePreparationError(
            "当前软件目录没有写入权限，请将软件解压到普通目录后再更新。"
        )

    required_bytes = estimate_required_space(
        zip_path,
        is_patch,
        app_dir,
        progress_callback=progress_callback,
    )
    try:
        free_bytes = shutil.disk_usage(app_dir).free
    except OSError as exc:
        raise UpdatePreparationError(f"无法检查磁盘空间：{exc}") from exc
    if free_bytes < required_bytes:
        need_mb = required_bytes / (1024 * 1024)
        free_mb = free_bytes / (1024 * 1024)
        raise UpdatePreparationError(
            f"可用磁盘空间不足：当前约 {free_mb:.0f} MB，可至少需要 {need_mb:.0f} MB。"
        )

    return {
        "app_dir": app_dir,
        "zip_size": package_info["zip_size"],
        "required_bytes": required_bytes,
        "free_bytes": free_bytes,
    }


def create_update_session(
    zip_path: str,
    is_patch: bool,
    target_version: str,
    *,
    current_version: str = APP_VERSION,
    preserve_patterns: Optional[list[str]] = None,
    expected_package_sha256: str = "",
    full_download_url: str = "",
    full_download_urls: Optional[list[str]] = None,
    full_package_sha256: str = "",
    full_package_size_mb: float = 0,
) -> str:
    app_dir = _get_app_dir()
    ensure_update_package_ready(zip_path, expected_package_sha256)

    session_id = uuid.uuid4().hex[:12]
    log_dir = os.path.join(_get_update_log_root(), "logs", session_id)
    work_dir = os.path.join(app_dir, INTERNAL_WORK_DIR, session_id)
    main_exe_path, main_script_path = _get_main_entry()

    session = UpdateSession(
        session_id=session_id,
        app_dir=app_dir,
        main_exe_path=main_exe_path,
        download_zip_path=os.path.abspath(zip_path),
        is_patch=bool(is_patch),
        target_version=target_version or APP_VERSION,
        current_version=current_version or APP_VERSION,
        log_dir=log_dir,
        cleanup_targets=[os.path.abspath(zip_path)],
        preserve_patterns=list(preserve_patterns or DEFAULT_PRESERVE_PATTERNS),
        expected_package_sha256=expected_package_sha256,
        full_download_url=full_download_url,
        full_download_urls=list(full_download_urls or _coerce_url_list(full_download_url)),
        full_package_sha256=full_package_sha256,
        full_package_size_mb=full_package_size_mb,
        parent_pid=os.getpid(),
        work_dir=work_dir,
        main_script_path=main_script_path,
    )
    session_file = os.path.join(log_dir, "session.json")
    return session.write(session_file)


def apply_update(zip_path: str, is_patch: bool = False) -> str:
    """兼容旧入口：现在返回更新会话文件路径。"""
    return create_update_session(
        zip_path,
        is_patch=is_patch,
        target_version=APP_VERSION,
        current_version=APP_VERSION,
    )


def _prefer_windowed_python() -> str:
    exe_path = Path(sys.executable)
    if exe_path.name.lower() == "python.exe":
        candidate = exe_path.with_name("pythonw.exe")
        if candidate.exists():
            return str(candidate)
    return sys.executable


def launch_updater_and_exit(session_path: str, *, exit_application=None):
    helper_entry = _get_update_helper_entry()
    if not os.path.exists(helper_entry):
        raise UpdatePreparationError(f"未找到更新助手：{helper_entry}")

    env = os.environ.copy()
    cwd = None
    creationflags = 0
    if os.name == "nt":
        creationflags |= getattr(subprocess, "CREATE_NO_WINDOW", 0)
        creationflags |= getattr(subprocess, "DETACHED_PROCESS", 0)

    if getattr(sys, "frozen", False):
        cmd = [helper_entry, "--spawn-session", session_path]
    else:
        project_root = _get_project_root()
        env = _with_pythonpath(env, project_root)
        cwd = project_root
        cmd = [_prefer_windowed_python(), helper_entry, "--spawn-session", session_path]

    subprocess.Popen(
        cmd,
        env=env,
        cwd=cwd,
        creationflags=creationflags,
        close_fds=False,
    )
    (exit_application or sys.exit)(0)


class _UpdateSessionLogger:
    def __init__(self, log_dir: str):
        os.makedirs(log_dir, exist_ok=True)
        self.log_path = os.path.join(log_dir, "install.log")

    def log(self, message: str):
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(f"[{stamp}] {message}\n")

    def exception(self, message: str, exc: BaseException):
        self.log(f"{message}: {exc!r}")


def _wait_for_process_exit(pid: int, timeout_sec: int = 60):
    if pid <= 0:
        return
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        if not _process_exists(pid):
            return
        time.sleep(0.3)
    raise UpdateInstallError(
        "主程序仍未退出，请关闭软件后重试。",
        code="wait_timeout",
        user_message="软件还没有完全退出，请关闭后重新尝试安装。",
    )


def _process_exists(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False

    import ctypes

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    SYNCHRONIZE = 0x00100000
    handle = ctypes.windll.kernel32.OpenProcess(
        PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE,
        False,
        pid,
    )
    if not handle:
        return False
    try:
        return ctypes.windll.kernel32.WaitForSingleObject(handle, 0) == 0x00000102
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)


def _collect_lock_probe_paths(session: UpdateSession) -> list[str]:
    """收集需要确认是否仍被占用的关键安装文件。"""
    candidates = [
        session.main_exe_path,
        os.path.join(session.app_dir, "_internal", "base_library.zip"),
    ]
    return [path for path in candidates if path and os.path.exists(path)]


def _is_file_locked(path: str) -> bool:
    """尝试独占打开文件，失败则认为仍被其它进程占用。"""
    if os.name != "nt":
        try:
            with open(path, "rb"):
                return False
        except OSError:
            return True

    import ctypes
    from ctypes import wintypes

    GENERIC_READ = 0x80000000
    OPEN_EXISTING = 3
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
    handle = ctypes.windll.kernel32.CreateFileW(
        wintypes.LPCWSTR(path),
        GENERIC_READ,
        0,
        None,
        OPEN_EXISTING,
        0,
        None,
    )
    if handle == INVALID_HANDLE_VALUE:
        return True
    ctypes.windll.kernel32.CloseHandle(handle)
    return False


def _ensure_installation_files_unlocked(session: UpdateSession, logger: "_UpdateSessionLogger"):
    """等待主进程后，再确认关键安装文件没有残留占用。"""
    locked_paths = [
        path
        for path in _collect_lock_probe_paths(session)
        if _is_file_locked(path)
    ]
    if not locked_paths:
        return
    logger.log(f"检测到仍被占用的文件：{', '.join(locked_paths)}")
    locked_names = "、".join(os.path.basename(path) for path in locked_paths[:3])
    raise UpdateInstallError(
        f"安装文件仍被占用：{'; '.join(locked_paths)}",
        code="file_locked",
        user_message=f"检测到仍有文件被占用（{locked_names}），请关闭相关进程后重试。",
    )


def _clean_dir(path: str):
    path = filesystem_path(path, extended=True)
    if os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)


def _ensure_parent(path: str):
    os.makedirs(os.path.dirname(path), exist_ok=True)


def _copy_tree_contents(src_dir: str, dst_dir: str):
    src_dir = filesystem_path(src_dir, extended=True)
    dst_dir = filesystem_path(dst_dir, extended=True)
    for root, _dirs, files in os.walk(src_dir):
        rel_root = os.path.relpath(root, src_dir)
        target_root = dst_dir if rel_root == "." else os.path.join(dst_dir, rel_root)
        os.makedirs(target_root, exist_ok=True)
        for filename in files:
            shutil.copy2(os.path.join(root, filename), os.path.join(target_root, filename))


def _cleanup_stale_update_sessions(
    app_dir: str,
    current_session_id: str,
    logger: "_UpdateSessionLogger",
) -> list[str]:
    """清理当前会话之外的旧更新残留目录，避免失败残留拖住后续安装。"""
    session_root = os.path.join(app_dir, INTERNAL_WORK_DIR)
    if not os.path.isdir(session_root):
        return []

    cleaned_paths: list[str] = []
    for name in os.listdir(session_root):
        if name == current_session_id:
            continue
        target = os.path.join(session_root, name)
        if not os.path.isdir(target):
            continue
        try:
            shutil.rmtree(target)
            cleaned_paths.append(target)
            logger.log(f"已清理旧更新会话目录：{target}")
        except OSError as exc:
            logger.exception(f"清理旧更新会话目录失败（{target}）", exc)
            raise UpdateInstallError(
                f"无法清理旧更新会话目录：{target}",
                code="stale_session_cleanup_failed",
                user_message=(
                    "检测到上次失败留下的临时更新文件，但当前无法清理。"
                    "请关闭软件后重试；如仍失败，请重启电脑后再试。"
                ),
            ) from exc
    return cleaned_paths


def _extract_zip(
    zip_path: str,
    extract_dir: str,
    progress_callback: Optional[Callable[[int, int], None]] = None,
) -> str:
    # Archive members can exceed the Windows path limit even when the root fits.
    extract_dir = str(filesystem_path(extract_dir, extended=True))
    _clean_dir(extract_dir)
    os.makedirs(extract_dir, exist_ok=True)
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            members = zf.infolist()
            total_members = len(members)
            progress_emitter = _ThrottledProgressEmitter()
            for index, member in enumerate(members, start=1):
                zf.extract(member, extract_dir)
                progress_emitter.emit(progress_callback, index, total_members)
            if total_members:
                progress_emitter.emit(
                    progress_callback,
                    total_members,
                    total_members,
                    force=True,
                )
    except zipfile.BadZipFile as exc:
        raise UpdateInstallError(
            f"更新包损坏：{zip_path}",
            code="invalid_archive",
            user_message="下载的更新包已损坏，请重新下载后再试。",
        ) from exc

    entries = [os.path.join(extract_dir, name) for name in os.listdir(extract_dir)]
    dirs = [path for path in entries if os.path.isdir(path)]
    files = [path for path in entries if os.path.isfile(path)]
    if len(dirs) == 1 and not files:
        return dirs[0]
    return extract_dir


def _collect_preserved_files(session: UpdateSession, preserve_dir: str) -> list[str]:
    preserved = []
    app_dir = filesystem_path(session.app_dir, extended=True)
    preserve_dir = filesystem_path(preserve_dir, extended=True)
    _clean_dir(preserve_dir)
    for root, dirs, files in os.walk(app_dir):
        rel_root = os.path.relpath(root, app_dir)
        if rel_root == ".":
            dirs[:] = [d for d in dirs if d != INTERNAL_WORK_DIR]
        else:
            dirs[:] = [d for d in dirs if not _should_preserve(os.path.join(rel_root, d), [])]
        for filename in files:
            rel_path = filename if rel_root == "." else os.path.join(rel_root, filename)
            if not _should_preserve(rel_path, session.preserve_patterns):
                continue
            src = os.path.join(app_dir, rel_path)
            dst = os.path.join(preserve_dir, rel_path)
            _ensure_parent(dst)
            shutil.copy2(src, dst)
            preserved.append(_normalize_relpath(rel_path))
    return preserved


def _restore_preserved_files(preserve_dir: str, app_dir: str):
    if not filesystem_path(preserve_dir).is_dir():
        return
    _copy_tree_contents(preserve_dir, app_dir)


def _move_app_entries_to_backup(session: UpdateSession, backup_dir: str):
    _clean_dir(backup_dir)
    os.makedirs(backup_dir, exist_ok=True)
    moved_entries: list[tuple[str, str]] = []
    try:
        for name in os.listdir(session.app_dir):
            if name == INTERNAL_WORK_DIR:
                continue
            src = os.path.join(session.app_dir, name)
            dst = os.path.join(backup_dir, name)
            shutil.move(src, dst)
            moved_entries.append((src, dst))
    except OSError as exc:
        for src, dst in reversed(moved_entries):
            try:
                shutil.move(dst, src)
            except OSError:
                pass
        raise UpdateInstallError(
            f"备份当前版本失败：{exc}",
            code="backup_failed",
            user_message="备份旧版本时失败，本次更新尚未开始覆盖，请稍后重试。",
        ) from exc


def _remove_current_installation(session: UpdateSession):
    for name in os.listdir(session.app_dir):
        if name == INTERNAL_WORK_DIR:
            continue
        target = os.path.join(session.app_dir, name)
        if os.path.isdir(target):
            _clean_dir(target)
        else:
            try:
                os.remove(target)
            except OSError:
                pass


def _restore_full_backup(session: UpdateSession, backup_dir: str):
    _remove_current_installation(session)
    if not os.path.isdir(backup_dir):
        return
    for name in os.listdir(backup_dir):
        shutil.move(os.path.join(backup_dir, name), os.path.join(session.app_dir, name))


def _load_patch_manifest(extract_root: str) -> dict:
    manifest_path = os.path.join(extract_root, "patch_manifest.json")
    if not os.path.isfile(manifest_path):
        raise UpdateInstallError(
            "补丁包缺少 patch_manifest.json，无法继续安装。",
            code="invalid_archive",
            user_message="更新文件不完整，请重新下载完整安装包后再试。",
            retry_mode=RETRY_MODE_FULL_PACKAGE,
        )
    try:
        with open(manifest_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except json.JSONDecodeError as exc:
        raise UpdateInstallError(
            f"补丁清单格式损坏：{manifest_path}",
            code="invalid_archive",
            user_message="更新文件不完整，请重新下载完整安装包后再试。",
            retry_mode=RETRY_MODE_FULL_PACKAGE,
        ) from exc


def _get_current_file_state_hash(
    app_dir: str,
    rel_path: str,
    progress_callback: Optional[Callable[[int, int], None]] = None,
) -> str:
    """读取安装目录中单个文件的当前状态哈希。"""
    target = str(filesystem_path(os.path.join(app_dir, rel_path.replace("/", os.sep))))
    if os.path.isdir(target):
        return PATCH_DIRECTORY_SENTINEL
    if not os.path.isfile(target):
        return PATCH_MISSING_SENTINEL
    return _sha256_file(target, progress_callback=progress_callback)


def _raise_patch_mismatch(message: str):
    raise UpdateInstallError(
        message,
        code="patch_mismatch",
        user_message="当前版本需要使用完整安装包更新，请重新下载后再试。",
        retry_mode=RETRY_MODE_FULL_PACKAGE,
    )


def _validate_patch_prerequisites(
    session: UpdateSession,
    patch_manifest: dict,
    progress_callback: Optional[Callable[..., None]] = None,
):
    min_version = (patch_manifest.get("min_version") or "").strip()
    if min_version and compare_versions(session.current_version, min_version) < 0:
        _raise_patch_mismatch(
            f"当前版本 {session.current_version} 低于补丁最低要求 {min_version}。"
        )

    allowed_source_hashes = patch_manifest.get("allowed_source_hashes")
    if not isinstance(allowed_source_hashes, dict) or not allowed_source_hashes:
        _raise_patch_mismatch("补丁包缺少 allowed_source_hashes，无法验证源文件状态。")

    watched_paths = sorted(
        {
            _normalize_relpath(path)
            for path in (patch_manifest.get("included_files") or []) + patch_manifest.get("deleted", [])
        }
    )
    effective_paths = [
        rel_path
        for rel_path in watched_paths
        if not _should_preserve(rel_path, session.preserve_patterns)
    ]
    total_paths = len(effective_paths)
    for index, rel_path in enumerate(effective_paths, start=1):
        if progress_callback:
            progress_callback(index, total_paths)
        allowed_values = allowed_source_hashes.get(rel_path)
        if not isinstance(allowed_values, list) or not allowed_values:
            _raise_patch_mismatch(f"补丁包缺少文件校验信息：{rel_path}")
        current_hash = _get_current_file_state_hash(
            session.app_dir,
            rel_path,
            progress_callback=(
                lambda read_bytes, total_bytes, rel_path=rel_path, index=index: progress_callback(
                    index,
                    total_paths,
                    _format_hash_progress_detail(rel_path, read_bytes, total_bytes),
                )
                if progress_callback
                else None
            ),
        )
        if current_hash not in allowed_values:
            _raise_patch_mismatch(
                f"本机文件状态与补丁预期不一致：{rel_path} -> {current_hash}"
            )


def _prepare_patch_backup(session: UpdateSession, backup_dir: str, patch_manifest: dict) -> dict:
    app_dir = filesystem_path(session.app_dir, extended=True)
    backup_dir = filesystem_path(backup_dir, extended=True)
    _clean_dir(backup_dir)
    existing_backups: list[str] = []
    created_files: list[str] = []
    changed_files = patch_manifest.get("included_files") or (
        patch_manifest.get("added", []) + patch_manifest.get("modified", [])
    )
    deleted_files = patch_manifest.get("deleted", [])

    for rel_path in changed_files:
        normalized = _normalize_relpath(rel_path)
        if _should_preserve(normalized, session.preserve_patterns):
            continue
        target = os.path.join(app_dir, normalized.replace("/", os.sep))
        if os.path.exists(target):
            backup_target = os.path.join(backup_dir, normalized.replace("/", os.sep))
            _ensure_parent(backup_target)
            shutil.copy2(target, backup_target)
            existing_backups.append(normalized)
        else:
            created_files.append(normalized)

    for rel_path in deleted_files:
        normalized = _normalize_relpath(rel_path)
        if _should_preserve(normalized, session.preserve_patterns):
            continue
        target = os.path.join(app_dir, normalized.replace("/", os.sep))
        if os.path.exists(target) and normalized not in existing_backups:
            backup_target = os.path.join(backup_dir, normalized.replace("/", os.sep))
            _ensure_parent(backup_target)
            shutil.copy2(target, backup_target)
            existing_backups.append(normalized)

    return {
        "backed_up_files": existing_backups,
        "created_files": created_files,
    }


def _apply_patch_update(session: UpdateSession, extract_root: str, patch_manifest: dict):
    app_dir = filesystem_path(session.app_dir, extended=True)
    changed_files = patch_manifest.get("included_files") or (
        patch_manifest.get("added", []) + patch_manifest.get("modified", [])
    )
    for rel_path in changed_files:
        normalized = _normalize_relpath(rel_path)
        if _should_preserve(normalized, session.preserve_patterns):
            continue
        src = os.path.join(extract_root, normalized.replace("/", os.sep))
        if not os.path.isfile(src):
            raise UpdateInstallError(
                f"补丁包缺少文件：{normalized}",
                code="invalid_archive",
                user_message="更新文件不完整，请重新下载完整安装包后再试。",
                retry_mode=RETRY_MODE_FULL_PACKAGE,
            )
        dst = os.path.join(app_dir, normalized.replace("/", os.sep))
        _ensure_parent(dst)
        shutil.copy2(src, dst)

    for rel_path in patch_manifest.get("deleted", []):
        normalized = _normalize_relpath(rel_path)
        if _should_preserve(normalized, session.preserve_patterns):
            continue
        target = os.path.join(app_dir, normalized.replace("/", os.sep))
        if os.path.isdir(target):
            shutil.rmtree(target, ignore_errors=True)
        elif os.path.exists(target):
            os.remove(target)


def _validate_patch_target_files(
    session: UpdateSession,
    patch_manifest: dict,
    progress_callback: Optional[Callable[[int, int], None]] = None,
):
    """补丁落地后再做一次目标版本验收，确保最终状态真到位。"""
    target_files = patch_manifest.get("target_files") or {}
    if not isinstance(target_files, dict) or not target_files:
        return
    included_files = {
        _normalize_relpath(path)
        for path in (patch_manifest.get("included_files") or [])
    }
    deleted_files = {
        _normalize_relpath(path)
        for path in (patch_manifest.get("deleted") or [])
    }
    watched_paths = sorted(
        rel_path
        for rel_path in included_files.union(deleted_files)
        if not _should_preserve(rel_path, session.preserve_patterns)
    )

    total_paths = len(watched_paths)
    for index, rel_path in enumerate(watched_paths, start=1):
        if progress_callback:
            progress_callback(index, total_paths)
        if rel_path in deleted_files:
            current_hash = _get_current_file_state_hash(session.app_dir, rel_path)
            if current_hash != PATCH_MISSING_SENTINEL:
                raise UpdateInstallError(
                    f"补丁应用后仍存在应删除文件：{rel_path}",
                    code="target_verify_failed",
                    user_message="更新后的文件校验失败，请重新下载完整安装包后再试。",
                    retry_mode=RETRY_MODE_FULL_PACKAGE,
                )
            continue

        expected_hash = (target_files.get(rel_path) or "").strip()
        if not expected_hash:
            raise UpdateInstallError(
                f"补丁包缺少目标文件校验信息：{rel_path}",
                code="target_verify_failed",
                user_message="更新后的文件校验失败，请重新下载完整安装包后再试。",
                retry_mode=RETRY_MODE_FULL_PACKAGE,
            )
        current_hash = _get_current_file_state_hash(session.app_dir, rel_path)
        if current_hash != expected_hash:
            raise UpdateInstallError(
                f"补丁应用后目标文件校验失败：{rel_path} -> {current_hash}",
                code="target_verify_failed",
                user_message="更新后的文件校验失败，请重新下载完整安装包后再试。",
                retry_mode=RETRY_MODE_FULL_PACKAGE,
            )


def _rollback_patch(session: UpdateSession, backup_dir: str, patch_backup: dict):
    app_dir = filesystem_path(session.app_dir, extended=True)
    backup_dir = filesystem_path(backup_dir, extended=True)
    for rel_path in patch_backup.get("created_files", []):
        target = os.path.join(app_dir, rel_path.replace("/", os.sep))
        if os.path.isdir(target):
            shutil.rmtree(target, ignore_errors=True)
        elif os.path.exists(target):
            try:
                os.remove(target)
            except OSError:
                pass

    for rel_path in patch_backup.get("backed_up_files", []):
        src = os.path.join(backup_dir, rel_path.replace("/", os.sep))
        dst = os.path.join(app_dir, rel_path.replace("/", os.sep))
        if os.path.exists(src):
            _ensure_parent(dst)
            shutil.copy2(src, dst)


def _success_result(
    session: UpdateSession,
    log_path: str,
    work_dir: str,
    preserved_files: list[str],
    cleanup_errors: list[str],
) -> dict:
    return {
        "success": True,
        "session": session,
        "error_code": "",
        "user_message": "",
        "retry_mode": None,
        "rollback_ok": None,
        "rollback_status": "not_needed",
        "log_path": log_path,
        "log_dir": session.log_dir,
        "work_dir": work_dir,
        "preserved_files": preserved_files,
        "cleanup_errors": cleanup_errors,
    }


def _failure_result(
    session: UpdateSession,
    log_path: str,
    work_dir: str,
    exc: BaseException,
    *,
    rollback_status: str,
    rollback_error: Optional[BaseException] = None,
) -> dict:
    if rollback_error is not None:
        error_code = "rollback_failed"
        user_message = "安装失败，且自动回滚未能完成，请查看日志并重新解压完整安装包。"
        retry_mode = RETRY_MODE_FULL_PACKAGE
    elif isinstance(exc, UpdatePreparationError):
        error_code = "prepare_failed"
        user_message = str(exc)
        retry_mode = None
    elif isinstance(exc, UpdateInstallError):
        error_code = exc.code
        user_message = exc.user_message
        retry_mode = exc.retry_mode
    else:
        error_code = "apply_failed"
        user_message = "安装过程中发生异常，请重新下载后再试。"
        retry_mode = None

    return {
        "success": False,
        "session": session,
        "error_code": error_code,
        "user_message": user_message,
        "retry_mode": retry_mode,
        "rollback_ok": rollback_status == "completed",
        "rollback_status": rollback_status,
        "log_path": log_path,
        "log_dir": session.log_dir,
        "work_dir": work_dir,
        "error": str(exc),
    }


def _run_update_session_once(
    session: UpdateSession,
    logger: "_UpdateSessionLogger",
    work_dir: str,
    push: Callable[[str, str], None],
) -> dict:
    """安装一次指定包，可用于补丁包或完整包。"""
    extract_dir = os.path.join(work_dir, "extract")
    backup_dir = os.path.join(work_dir, "backup")
    preserve_dir = os.path.join(work_dir, "preserved")
    session.work_dir = work_dir

    preserved_files: list[str] = []
    cleanup_errors: list[str] = []
    patch_backup: dict = {}
    patch_manifest: Optional[dict] = None
    backup_ready = False

    try:
        push("prepare", "准备安装")
        os.makedirs(work_dir, exist_ok=True)

        push("wait", "等待主程序退出")
        _wait_for_process_exit(session.parent_pid)
        _ensure_installation_files_unlocked(session, logger)

        push("validate", "校验安装环境")
        push("validate", "正在清理上次失败残留")
        _cleanup_stale_update_sessions(session.app_dir, session.session_id, logger)
        ensure_install_ready(
            session.download_zip_path,
            session.is_patch,
            app_dir=session.app_dir,
            expected_sha256=session.expected_package_sha256,
            progress_callback=lambda text: push("validate", text),
        )
        extracted_root = _extract_zip(
            session.download_zip_path,
            extract_dir,
            progress_callback=lambda current, total: push(
                "validate",
                (
                    f"正在解压更新文件（{current}/{total}）"
                    if session.is_patch
                    else f"正在解压完整安装包（{current}/{total}）"
                ),
            ),
        )
        if session.is_patch:
            patch_manifest = _load_patch_manifest(extracted_root)
            _validate_patch_prerequisites(
                session,
                patch_manifest,
                progress_callback=lambda current, total, detail="": push(
                    "validate",
                    (
                        f"正在检查已安装的文件（{current}/{total}，{detail}）"
                        if detail
                        else f"正在检查已安装的文件（{current}/{total}）"
                    ),
                ),
            )

        push("backup", "备份当前版本")
        if session.is_patch:
            patch_backup = _prepare_patch_backup(session, backup_dir, patch_manifest)
        else:
            preserved_files = _collect_preserved_files(session, preserve_dir)
            _move_app_entries_to_backup(session, backup_dir)
        backup_ready = True

        push("apply", "解压并应用更新")
        if session.is_patch:
            _apply_patch_update(session, extracted_root, patch_manifest or {})
            _validate_patch_target_files(
                session,
                patch_manifest or {},
                progress_callback=lambda current, total: push(
                    "apply",
                    f"正在核对更新后的文件（{current}/{total}）",
                ),
            )
        else:
            _copy_tree_contents(extracted_root, session.app_dir)
            _restore_preserved_files(preserve_dir, session.app_dir)

        push("cleanup", "清理临时文件")
        for target in session.cleanup_targets:
            try:
                if os.path.isdir(target):
                    shutil.rmtree(target, ignore_errors=True)
                elif os.path.exists(target):
                    os.remove(target)
            except OSError as exc:
                logger.exception("清理临时文件失败", exc)
                cleanup_errors.append(f"临时文件清理失败：{target} -> {exc}")
        try:
            _clean_dir(work_dir)
        except OSError as exc:
            logger.exception("清理工作目录失败", exc)
            cleanup_errors.append(f"工作目录清理失败：{work_dir} -> {exc}")

        push("done", "安装完成")
        return _success_result(
            session,
            logger.log_path,
            work_dir,
            preserved_files,
            cleanup_errors,
        )
    except Exception as exc:
        logger.exception("安装失败", exc)
        rollback_status = "not_needed"
        rollback_error: Optional[BaseException] = None
        if backup_ready:
            try:
                push("rollback", "安装失败，正在回滚")
                if session.is_patch:
                    _rollback_patch(session, backup_dir, patch_backup)
                else:
                    _restore_full_backup(session, backup_dir)
                rollback_status = "completed"
            except Exception as rollback_exc:
                logger.exception("回滚失败", rollback_exc)
                rollback_error = rollback_exc
                rollback_status = "failed"

        return _failure_result(
            session,
            logger.log_path,
            work_dir,
            exc,
            rollback_status=rollback_status,
            rollback_error=rollback_error,
        )


def _should_auto_fallback_to_full_package(session: UpdateSession, result: dict) -> bool:
    """判断补丁失败后是否可以继续自动改用完整包。"""
    if not session.is_patch or result.get("success"):
        return False
    if not (session.full_download_urls or _coerce_url_list(session.full_download_url)):
        return False
    if result.get("rollback_status") not in {"not_needed", "completed"}:
        return False
    if result.get("error_code") in {"rollback_failed", "stale_session_cleanup_failed"}:
        return False
    if result.get("retry_mode") == RETRY_MODE_FULL_PACKAGE:
        return True
    return result.get("error_code") in {"apply_failed", "patch_mismatch", "target_verify_failed"}


def _download_full_package_for_fallback(
    session: UpdateSession,
    work_dir: str,
    push: Callable[[str, str], None],
) -> str:
    """下载补丁失败后的完整安装包兜底包。"""
    download_dir = os.path.join(work_dir, "download")
    os.makedirs(download_dir, exist_ok=True)
    start_time = time.monotonic()

    def on_progress(downloaded: int, total: int):
        downloaded_mb = downloaded / (1024 * 1024)
        speed_mb = downloaded_mb / max(time.monotonic() - start_time, 0.001)
        if total > 0:
            percent = max(0, min(100, int(downloaded * 100 / total)))
            total_mb = total / (1024 * 1024)
            push(
                "download",
                f"正在下载完整安装包（{downloaded_mb:.1f}/{total_mb:.1f} MB，{percent}%，{speed_mb:.2f} MB/s）",
            )
        else:
            push("download", f"正在下载完整安装包（已下载 {downloaded_mb:.1f} MB，{speed_mb:.2f} MB/s）")

    full_url_candidates = session.full_download_urls or _coerce_url_list(session.full_download_url)
    download_target = full_url_candidates if len(full_url_candidates) != 1 else full_url_candidates[0]
    return download_update(
        download_target,
        dest_dir=download_dir,
        progress_callback=on_progress,
        expected_sha256=session.full_package_sha256,
    )


def _run_full_package_fallback(
    session: UpdateSession,
    logger: "_UpdateSessionLogger",
    push: Callable[[str, str], None],
) -> dict:
    """补丁失败后在同一日志中自动下载并安装完整包。"""
    fallback_session_id = f"{session.session_id}-full"
    work_dir = os.path.join(session.app_dir, INTERNAL_WORK_DIR, fallback_session_id)
    try:
        push("fallback", "正在改用完整安装包")
        push("download", "正在下载完整安装包")
        full_zip_path = _download_full_package_for_fallback(session, work_dir, push)
        cleanup_targets = list(dict.fromkeys([*session.cleanup_targets, full_zip_path]))
        full_session = replace(
            session,
            session_id=fallback_session_id,
            download_zip_path=full_zip_path,
            is_patch=False,
            expected_package_sha256=session.full_package_sha256,
            cleanup_targets=cleanup_targets,
            work_dir=work_dir,
        )
        return _run_update_session_once(full_session, logger, work_dir, push)
    except Exception as exc:
        logger.exception("完整包兜底失败", exc)
        return _failure_result(
            session,
            logger.log_path,
            work_dir,
            exc,
            rollback_status="not_needed",
        )


def run_update_session(
    session_path: str,
    *,
    stage_callback: Optional[Callable[[str, str], None]] = None,
) -> dict:
    session = UpdateSession.from_file(session_path)
    logger = _UpdateSessionLogger(session.log_dir)
    work_dir = session.work_dir or os.path.join(session.app_dir, INTERNAL_WORK_DIR, session.session_id)

    def push(stage_key: str, message: str):
        logger.log(message)
        if stage_callback:
            stage_callback(stage_key, message)

    result = _run_update_session_once(session, logger, work_dir, push)
    if not _should_auto_fallback_to_full_package(session, result):
        return result
    return _run_full_package_fallback(session, logger, push)


