"""
手动安装：停服 → 解压到 versions/<tag>.new → 新版 config check + doctor 复检 →
切换 installed_tag；任一步失败即回滚（删 .new、恢复旧 tag、按需重启旧版）。
Manual install: stop → extract to versions/<tag>.new → recheck with the new
version (config check + doctor) → switch installed_tag; any failure rolls back.
"""

from __future__ import annotations

import logging
import shutil
import subprocess

from ..core.nospawn import no_console_kwargs
import sys
import tarfile
import zipfile
from dataclasses import dataclass
from pathlib import Path

from ..core.appstate import AppState

log = logging.getLogger(__name__)


class InstallError(RuntimeError):
    """
    安装流程失败。Install procedure failed.
    """


@dataclass
class InstallOutcome:
    success: bool
    message: str
    previous_tag: str | None
    new_tag: str | None = None
    rolled_back: bool = False


def extract_archive(archive: Path, dest: Path) -> None:
    """
    解压 zip/tar.gz 到 dest；成员路径越界（../、绝对路径）直接拒绝。
    Extract zip/tar.gz into dest; members escaping dest are rejected.
    """
    dest.mkdir(parents=True, exist_ok=True)
    name = archive.name.lower()
    resolved = str(dest.resolve())
    if name.endswith(".zip"):
        with zipfile.ZipFile(archive) as zf:
            for member in zf.namelist():
                target = str((dest / member).resolve())
                if not target.startswith(resolved):
                    raise InstallError("压缩包成员越界 / zip member escapes dest: " + member)
            zf.extractall(dest)
    elif name.endswith(".tar.gz") or name.endswith(".tgz"):
        with tarfile.open(archive, "r:gz") as tf:
            for member in tf.getmembers():
                target = str((dest / member.name).resolve())
                if not target.startswith(resolved):
                    raise InstallError("压缩包成员越界 / tar member escapes dest: " + member.name)
                if member.issym() or member.islnk():
                    raise InstallError("压缩包含符号/硬链接，拒绝 / symlink in archive refused: " + member.name)
            tf.extractall(dest)
    else:
        raise InstallError("不支持的包格式 / unsupported archive: " + archive.name)


class Installer:
    """
    把已下载并通过验证的发布包装成新版本。核心层不依赖 Qt。
    Install a downloaded, verified release archive as a new version. Qt-free.
    """

    def __init__(self, layout, controller, app_state: AppState):
        self.layout = layout
        self.controller = controller
        self.app_state = app_state

    def install(self, tag: str, archive: Path, restart: bool = False) -> InstallOutcome:
        previous = self.app_state.get("installed_tag")
        was_running = self.controller.state.name in ("STARTING", "RUNNING")
        staging = self.layout.versions / (tag + ".new")
        final = self.layout.version_dir(tag)
        if final.exists():
            return InstallOutcome(False, "版本目录已存在 / version dir exists: " + str(final), previous, tag)
        if not archive.exists():
            return InstallOutcome(False, "发布包不存在 / archive missing: " + str(archive), previous, tag)
        if was_running:
            self.controller.stop()
        try:
            if staging.exists():
                shutil.rmtree(staging)
            extract_archive(archive, staging)
            # 复检：新版可执行文件的 config check 与 doctor。
            # Recheck: the new binary runs config check and doctor.
            exe = self._staged_exe(staging)
            if exe is None:
                raise InstallError("解压后找不到可执行文件 / no executable after extract")
            check = self._run_staged(
                staging, ["config", "check", str(self.layout.resolve_config_file())])
            if check != 0:
                raise InstallError("新版 config check 未通过 / config check failed (exit " + str(check) + ")")
            doctor = self._run_staged(staging, ["doctor"])
            if doctor != 0:
                raise InstallError("新版 doctor 未通过 / doctor failed (exit " + str(doctor) + ")")
            staging.rename(final)
            self.app_state.set("installed_tag", tag)
        except Exception as exc:  # noqa: BLE001
            log.warning("安装失败，回滚 / install failed, rolling back: %s", exc)
            if staging.exists():
                shutil.rmtree(staging, ignore_errors=True)
            if was_running and restart:
                try:
                    self.controller.start()
                except Exception:  # noqa: BLE001
                    pass
            return InstallOutcome(False, "安装失败已回滚 / rolled back: " + str(exc),
                                  previous, tag, rolled_back=True)
        if was_running and restart:
            try:
                self.controller.start()
            except Exception as exc:  # noqa: BLE001
                return InstallOutcome(True, "已安装；重启失败 / installed, restart failed: " + str(exc),
                                      previous, tag)
        return InstallOutcome(True, "安装完成 / installed " + tag, previous, tag)

    @staticmethod
    def _staged_exe(staging: Path) -> Path | None:
        name = "basalt.exe" if sys.platform == "win32" else "basalt"
        for candidate in (staging / "bin" / name, staging / name, staging / ("basalt-" + name)):
            if candidate.exists():
                return candidate
        # 有些包把 bin 放在一层子目录里。Some archives nest bin one level down.
        for child in staging.iterdir():
            if child.is_dir() and (child / "bin" / name).exists():
                return child / "bin" / name
        return None

    @staticmethod
    def _run_staged(staging: Path, args: list[str]) -> int | None:
        exe = Installer._staged_exe(staging)
        if exe is None:
            return None
        try:
            proc = subprocess.run([str(exe)] + args, capture_output=True,
                                  timeout=120, cwd=str(staging),
                                  **no_console_kwargs())
            return proc.returncode
        except (subprocess.TimeoutExpired, OSError):
            return None
