"""更新检测：查询 GitHub releases/latest（仅 stable），解析发布信息与 release.json 清单。
Update detection: query GitHub releases/latest (stable only), parse release info
and the release.json manifest."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Callable
from urllib.request import Request, urlopen

# 钉死的 minisign 公钥（docs/release-manifest.md）。换钥随新版本发布，故做成版本化常量。
# Pinned minisign public key (docs/release-manifest.md). Key rotation ships with new
# releases, so this is kept as a versioned constant.
MINISIGN_PUBLIC_KEY = "RWRhA2IaIZdjqpYwsI09d0kn79OedZqql6BE0BIpxuM49IRvLdET+a65"

API_LATEST_RELEASE = "https://api.github.com/repos/jesdga95/basalt/releases/latest"

# windows-x64 资产名形如 basalt-v0.11.0-windows-x64.zip（本项目仅支持该平台）。
# Windows x64 asset names look like basalt-v0.11.0-windows-x64.zip (the only
# platform this project supports).
ASSET_NAME_RE = re.compile(r"^basalt-v\d+\.\d+\.\d+-windows-x64\.zip$")
TAG_RE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")


class ManifestError(ValueError):
    """清单不可读或不符合 schema 1 时抛出；schema 未知一律拒绝（上游约定：
    reader refuses a number it does not know）。
    Raised when the manifest is unreadable or not schema 1; unknown schemas are
    refused per the upstream convention."""


@dataclass(frozen=True)
class AssetInfo:
    """release.json 中单个压缩包资产的元数据。One archive asset in release.json."""

    name: str
    platform: str
    size: int
    sha256: str
    cuda_version: str


@dataclass(frozen=True)
class ReleaseManifest:
    """release.json（schema 1）的解析结果。Parsed release.json (schema 1)."""

    schema: int
    version: str
    tag: str
    commit: str
    min_driver: int
    assets: tuple[AssetInfo, ...]


@dataclass(frozen=True)
class ReleaseInfo:
    """releases/latest 的解析结果；manifest 在清单另行下载后填入。
    Parsed releases/latest payload; manifest is filled in after the manifest
    asset is downloaded separately."""

    tag: str
    version: tuple[int, int, int]
    name: str
    prerelease: bool
    draft: bool
    published_at: str
    summary: str
    body: str
    manifest: ReleaseManifest | None


def parse_version(tag: str) -> tuple[int, int, int]:
    """把 vX.Y.Z 解析成三元组；不合规则抛 ValueError。
    Parse vX.Y.Z into a triple; raise ValueError otherwise."""
    m = TAG_RE.match(tag)
    if not m:
        raise ValueError(f"not a vMAJOR.MINOR.PATCH tag: {tag!r}")
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def parse_manifest(obj: Any) -> ReleaseManifest:
    """解析 release.json（schema 1）。字段缺失、类型不符或 schema 未知抛 ManifestError。
    Parse a release.json (schema 1). Missing fields, wrong types or an unknown
    schema raise ManifestError."""
    if not isinstance(obj, dict):
        raise ManifestError("manifest is not a JSON object")
    schema = obj.get("schema")
    if schema != 1:
        raise ManifestError(f"unsupported manifest schema: {schema!r}")
    for key in ("version", "tag", "commit", "min_driver", "assets"):
        if key not in obj:
            raise ManifestError(f"manifest missing field: {key}")
    assets_raw = obj["assets"]
    if not isinstance(assets_raw, list) or not assets_raw:
        raise ManifestError("manifest assets must be a non-empty list")
    assets: list[AssetInfo] = []
    for i, a in enumerate(assets_raw):
        if not isinstance(a, dict):
            raise ManifestError(f"asset #{i} is not a JSON object")
        for key in ("name", "platform", "size", "sha256", "cuda_version"):
            if key not in a:
                raise ManifestError(f"asset #{i} missing field: {key}")
        assets.append(AssetInfo(
            name=str(a["name"]), platform=str(a["platform"]),
            size=int(a["size"]), sha256=str(a["sha256"]),
            cuda_version=str(a["cuda_version"]),
        ))
    commit = str(obj["commit"])
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ManifestError(f"commit is not 40 hex digits: {commit!r}")
    return ReleaseManifest(
        schema=1, version=str(obj["version"]), tag=str(obj["tag"]),
        commit=commit, min_driver=int(obj["min_driver"]), assets=tuple(assets),
    )


def select_windows_x64(manifest: ReleaseManifest) -> AssetInfo | None:
    """选出 windows-x64 资产（本项目仅支持该平台）；没有则返回 None。
    Select the windows-x64 asset (the only supported platform); None if absent."""
    for a in manifest.assets:
        if a.platform == "windows-x64" and ASSET_NAME_RE.match(a.name):
            return a
    return None


def extract_summary(body: str) -> str:
    """取 Release body 首段（上游约定：即 changelog 的 Summary 行，<=280 字符）。
    Take the first paragraph of the release body (upstream convention: this is the
    changelog Summary line, <= 280 chars)."""
    paragraphs = [p.strip() for p in body.split("\n\n") if p.strip()]
    if not paragraphs:
        return ""
    first = paragraphs[0]
    if first.startswith("Summary:"):
        first = first[len("Summary:"):].strip()
    return first


def parse_release(obj: Any, manifest_obj: Any | None = None) -> ReleaseInfo:
    """解析 GitHub releases/latest 的 JSON；manifest_obj 为 release.json 内容（可选）。
    Parse the GitHub releases/latest JSON; manifest_obj is the release.json content
    (optional)."""
    if not isinstance(obj, dict):
        raise ValueError("release API payload is not a JSON object")
    tag = str(obj.get("tag_name", ""))
    body = str(obj.get("body") or "")
    manifest = parse_manifest(manifest_obj) if manifest_obj is not None else None
    return ReleaseInfo(
        tag=tag, version=parse_version(tag), name=str(obj.get("name") or tag),
        prerelease=bool(obj.get("prerelease", False)),
        draft=bool(obj.get("draft", False)),
        published_at=str(obj.get("published_at") or ""),
        summary=extract_summary(body), body=body, manifest=manifest,
    )


def fetch_latest_release(fetch: Callable[[str], Any] | None = None) -> ReleaseInfo:
    """拉取最新 stable 发布。releases/latest 天然排除 prerelease/draft。
    fetch 可注入（离线单测用）。
    Fetch the latest stable release (releases/latest excludes prerelease/draft by
    design). fetch is injectable for offline unit tests."""
    if fetch is None:
        def fetch(url: str) -> Any:
            req = Request(url, headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": "basalt-launcher",
            })
            with urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
    # 清单（release.json）不在 API 响应内，需从资产 URL 另行下载后传入 parse_release。
    # The manifest is not embedded in the API response; download it from the asset
    # URL and pass it to parse_release separately.
    return parse_release(fetch(API_LATEST_RELEASE))
