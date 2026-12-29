"""
发布包下载：断点续传（Range）、进度回调、下载后 sha256 核对。
Release archive download: resume via Range, progress callback, sha256 check
afterwards.
"""

from __future__ import annotations

import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, IO

from .verify import VerifyError, sha256_of, verify_asset_sha256

# opener(url, offset) -> (http_status, stream)。offset>0 表示断点续传。
# opener(url, offset) -> (http_status, stream). offset>0 means a resumed download.
Opener = Callable[[str, int], tuple[int, IO[bytes]]]


class DownloadError(RuntimeError):
    """
    下载失败（网络、状态码、校验）。Download failure (network, status, checksum).
    """


@dataclass
class DownloadResult:
    path: Path
    size: int
    sha256: str
    resumed: bool


def _default_opener(url: str, offset: int) -> tuple[int, IO[bytes]]:
    req = urllib.request.Request(url)
    if offset > 0:
        req.add_header("Range", "bytes=" + str(offset) + "-")
    resp = urllib.request.urlopen(req, timeout=60)  # noqa: S310 - 仅 https 发布地址
    status = getattr(resp, "status", 200)
    return status, resp


def download_asset(
    url: str,
    dest: Path,
    expected_size: int | None = None,
    expected_sha256: str | None = None,
    opener: Opener = _default_opener,
    progress: Callable[[int, int | None], None] | None = None,
    chunk: int = 256 * 1024,
) -> DownloadResult:
    """
    下载到 dest（先写 dest.part，完成后改名）。progress(done_bytes, total_or_None)。
    Download to dest (written as dest.part, then renamed). progress(done, total).
    """
    if not url.lower().startswith("https://"):
        raise DownloadError("仅接受 https / https only: " + url)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    offset = part.stat().st_size if part.exists() else 0
    resumed = offset > 0
    status, stream = opener(url, offset)
    if offset > 0 and status != 206:
        # 服务器不支持续传：丢弃部分文件从头来。Server lacks Range: restart from zero.
        if part.exists():
            part.unlink()
        offset = 0
        resumed = False
        status, stream = opener(url, 0)
    if status not in (200, 206):
        stream.close()
        raise DownloadError("HTTP " + str(status) + " for " + url)
    try:
        with open(part, "ab" if offset > 0 else "wb") as f:
            while True:
                block = stream.read(chunk)
                if not block:
                    break
                f.write(block)
                offset += len(block)
                if progress is not None:
                    progress(offset, total)
    finally:
        stream.close()
    size = part.stat().st_size
    if expected_size is not None and size != expected_size:
        part.unlink(missing_ok=True)
        raise DownloadError("大小不符 / size mismatch: expected " + str(expected_size) + ", got " + str(size))
    sha = ""
    if expected_sha256 is not None:
        try:
            verify_asset_sha256(part, expected_sha256)
        except VerifyError as exc:
            part.unlink(missing_ok=True)
            raise DownloadError("校验失败 / verification failed: " + str(exc)) from exc
        sha = sha256_of(part)
    part.rename(dest)
    return DownloadResult(path=dest, size=size, sha256=sha, resumed=resumed)

