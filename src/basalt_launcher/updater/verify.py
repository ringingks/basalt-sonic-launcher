"""
更新包验证：release.json 的 minisign 验签（公钥钉死）+ 压缩包 sha256 核对。
Update verification: minisign verification of release.json (pinned public key)
plus sha256 checking of downloaded archives.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

# 官方 minisign 公钥（来自官方文档，钉死在代码里）。
# Official minisign public key from the upstream docs, pinned in code.
PINNED_PUBLIC_KEY = "RWRhA2IaIZdjqpYwsI09d0kn79OedZqql6BE0BIpxuM49IRvLdET+a65"


class VerifyError(RuntimeError):
    """
    验签或哈希核对失败。Signature or hash verification failed.
    """


def sha256_of(path: Path | str, chunk: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            block = f.read(chunk)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def verify_asset_sha256(path: Path | str, expected: str) -> None:
    """核对压缩包 sha256；不符抛 VerifyError。Check an archive hash; raise on mismatch."""
    actual = sha256_of(path)
    if actual.lower() != expected.lower():
        raise VerifyError("sha256 不符 / sha256 mismatch: expected " + expected + ", got " + actual)


def verify_manifest(manifest: bytes, signature: bytes, public_key: str = PINNED_PUBLIC_KEY) -> None:
    """
    用 py-minisign 验签 release.json；失败抛 VerifyError。
    Verify release.json with py-minisign; raise VerifyError on any failure.
    """
    try:
        from minisign import PublicKey, Signature
    except ImportError as exc:  # noqa: EM101
        raise VerifyError("py-minisign 未安装 / not installed: " + str(exc)) from exc
    try:
        key = PublicKey.from_base64(public_key)
        sig = Signature.from_bytes(signature)
        key.verify(manifest, sig)
    except Exception as exc:  # noqa: BLE001 - 库的异常族较宽，统一包装
        raise VerifyError("minisign 验签失败 / verification failed: " + str(exc)) from exc

