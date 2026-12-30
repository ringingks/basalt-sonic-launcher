"""
根目录选择、校验与复制迁移（核心层，不依赖 Qt）。
Root selection, validation and copy migration (Qt-free core layer).
"""

from __future__ import annotations

import os
import shutil
import sys
import uuid
from pathlib import Path
from typing import Callable

# 迁移时复制的顶层条目；旧目录保留不删。
# Top-level items copied during migration; the old directory is left intact.
COPY_ITEMS = ("versions", "config", "models", "data", "api-key.txt")


class RootError(RuntimeError):
    """目录校验/迁移错误。Directory validation/migration error."""


class RootSwitchCancelled(RootError):
    """用户取消了复制。User cancelled the copy."""


def launcher_dir() -> Path:
    """启动器所在目录：冻结包用 exe 目录，开发态用当前工作目录。
    Launcher directory: exe folder when frozen, current working dir in dev."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path.cwd().resolve()


def portable_default_root(base: Path | None = None) -> Path:
    """默认根目录：启动器同级的 basalt 目录。Default root: ./basalt beside the launcher."""
    root = Path(base).resolve() if base is not None else launcher_dir()
    return root / "basalt"


def legacy_default_root() -> Path:
    """旧版默认根目录：Windows %LOCALAPPDATA%/basalt，其余 ~/.basalt。
    Legacy default root: %LOCALAPPDATA%/basalt on Windows, ~/.basalt elsewhere."""
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
        return base / "basalt"
    return Path.home() / ".basalt"


def default_root(settings, base: Path | None = None) -> Path:
    """设置里的 root_dir 优先，否则用启动器同级的 basalt 目录。
    Prefer configured root_dir; otherwise use ./basalt beside the launcher."""
    configured = settings.get("root_dir") if settings is not None else None
    if configured:
        return Path(str(configured)).expanduser()
    return portable_default_root(base)


def has_basalt_layout(root) -> bool:
    """目标目录是否看起来已经有 basalt 数据。Does the dir look like a basalt tree?"""
    root = Path(root)
    if not root.is_dir():
        return False
    return (
        (root / "versions").is_dir()
        or (root / "config").is_dir()
        or (root / "data").is_dir()
        or (root / "api-key.txt").exists()
    )


def is_directory_empty(path: Path) -> bool:
    """目录是否为空；不存在也视为空。True when missing or empty."""
    path = Path(path)
    if not path.exists():
        return True
    try:
        next(path.iterdir())
    except StopIteration:
        return True
    return False


def root_kind(root) -> str:
    """分类目标目录：missing/empty/layout/nonempty/file。Classify a target dir."""
    root = Path(root)
    if not root.exists():
        return "missing"
    if not root.is_dir():
        return "file"
    if has_basalt_layout(root):
        return "layout"
    if is_directory_empty(root):
        return "empty"
    return "nonempty"


def _is_relative_to(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def validate_root_target(target, old_root) -> Path:
    """校验目标目录的路径关系；返回规范化路径，失败抛 RootError。
    Validate the path relationship and return the normalized target; raise RootError."""
    target = Path(target).expanduser()
    if not target.is_absolute():
        raise RootError("目录必须是绝对路径 / path must be absolute: " + str(target))
    target = target.resolve(strict=False)
    old_root = Path(old_root).expanduser().resolve(strict=False)
    if target == old_root:
        raise RootError("这就是当前目录 / already the current root: " + str(target))
    if target == Path(target.anchor):
        raise RootError("不能把磁盘根目录作为 basalt 目录 / refusing filesystem root")
    if _is_relative_to(target, old_root):
        raise RootError("目标目录不能位于当前目录内部 / target must not be inside the current root")
    if _is_relative_to(old_root, target):
        raise RootError("目标目录不能包含当前目录 / target must not contain the current root")
    if target.exists() and not target.is_dir():
        raise RootError("目标是文件而不是目录 / target is a file: " + str(target))
    return target


def _nearest_existing(path: Path) -> Path:
    current = Path(path)
    while not current.exists() and current != current.parent:
        current = current.parent
    return current


def ensure_writable_dir(path) -> None:
    """确保目录存在且可写；失败抛 RootError。Ensure dir exists and is writable."""
    path = Path(path)
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise RootError("无法创建目录 / cannot create directory: " + str(path) + " (" + str(exc) + ")") from exc
    probe = path / (".basalt-write-test-" + uuid.uuid4().hex[:8])
    try:
        with open(probe, "w", encoding="utf-8") as handle:
            handle.write("")
        probe.unlink()
    except OSError as exc:
        try:
            probe.unlink()
        except OSError:
            pass
        raise RootError("目录不可写 / directory not writable: " + str(path) + " (" + str(exc) + ")") from exc


def _measure_path(path: Path, cancel: Callable[[], bool] | None = None) -> tuple[int, int]:
    """统计文件数/字节数。Count files and bytes under one copied item."""
    files = 0
    total = 0
    if path.is_symlink():
        return 1, 0
    if path.is_dir():
        for dirpath, _dirnames, filenames in os.walk(path):
            if cancel is not None and cancel():
                raise RootSwitchCancelled("已取消 / cancelled")
            for name in filenames:
                fp = Path(dirpath) / name
                files += 1
                try:
                    total += fp.stat().st_size
                except OSError:
                    pass
    else:
        files = 1
        try:
            total = path.stat().st_size
        except OSError:
            total = 0
    return files, total


def measure_copy(source) -> tuple[int, int]:
    """统计数据区文件数/总字节（用于进度与复制后校验）。
    Measure the copied data area (progress and post-copy verification)."""
    source = Path(source)
    files = 0
    total = 0
    for item in COPY_ITEMS:
        path = source / item
        if path.exists():
            f, b = _measure_path(path)
            files += f
            total += b
    return files, total


def check_disk_space(source, target) -> int:
    """检查目标所在磁盘空间；返回需复制字节数。Check free space; return bytes needed."""
    _files, needed = measure_copy(source)
    anchor = _nearest_existing(Path(target))
    try:
        free = shutil.disk_usage(anchor).free
    except OSError as exc:
        raise RootError("无法读取目标磁盘空间 / cannot read free space: " + str(exc)) from exc
    if needed > free:
        raise RootError(
            "磁盘空间不足 / not enough disk space: 需要 " + format_bytes(needed)
            + "，可用 " + format_bytes(free)
        )
    return needed


def format_bytes(count: int) -> str:
    """人类可读的大小。Human-readable byte size."""
    value = float(count)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{value:.1f} TiB"


def _copy_tree(src: Path, dst: Path, advance: Callable[[int], None],
               cancel: Callable[[], bool] | None) -> None:
    """递归复制（保留 copy2 元数据），取消时抛 RootSwitchCancelled。
    Recursive copy with copy2 metadata; raises RootSwitchCancelled on cancel."""
    if cancel is not None and cancel():
        raise RootSwitchCancelled("已取消 / cancelled")
    if src.is_symlink():
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.symlink(os.readlink(src), dst)
            advance(0)
        except OSError:
            if src.is_file():
                shutil.copy2(src, dst)
                try:
                    advance(src.stat().st_size)
                except OSError:
                    advance(0)
            else:
                raise RootError("无法复制符号链接 / cannot copy symlink: " + str(src))
        return
    if src.is_dir():
        dst.mkdir(parents=True, exist_ok=True)
        entries = sorted(src.iterdir(), key=lambda p: p.name)
        for entry in entries:
            _copy_tree(entry, dst / entry.name, advance, cancel)
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    try:
        advance(src.stat().st_size)
    except OSError:
        advance(0)


def copy_root_data(source, target, progress: Callable[[int, int], None] | None = None,
                   cancel: Callable[[], bool] | None = None) -> dict:
    """
    把旧根目录的数据复制到空目录 target：先写入同盘临时目录，校验文件数/字节数
    一致后再原子改名；失败或取消时清理临时目录，旧目录保持不变。
    Copy data from source into an empty target via a sibling temp dir, verify
    file count/bytes, then rename into place; clean the temp dir on failure/cancel.
    """
    source = Path(source)
    target = Path(target)
    if not source.is_dir():
        raise RootError("当前目录不存在 / source root missing: " + str(source))
    if target.exists() and not is_directory_empty(target):
        raise RootError("目标目录必须为空 / target must be empty: " + str(target))
    files, total_bytes = measure_copy(source)
    if progress is not None:
        progress(0, total_bytes)
    if cancel is not None and cancel():
        raise RootSwitchCancelled("已取消 / cancelled")
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.parent / (target.name + ".migrating-" + uuid.uuid4().hex[:8])
    temp.mkdir(parents=False, exist_ok=False)
    done = 0

    def advance(amount: int) -> None:
        nonlocal done
        done += max(int(amount), 0)
        if progress is not None:
            progress(min(done, total_bytes), total_bytes)

    try:
        for item in COPY_ITEMS:
            src = source / item
            if not src.exists():
                continue
            if cancel is not None and cancel():
                raise RootSwitchCancelled("已取消 / cancelled")
            _copy_tree(src, temp / item, advance, cancel)
        copied_files, copied_bytes = measure_copy(temp)
        if copied_files != files or copied_bytes != total_bytes:
            raise RootError(
                "复制校验失败 / copy verification failed: 源 " + str(files) + " 文件/" + str(total_bytes)
                + " 字节，目标 " + str(copied_files) + " 文件/" + str(copied_bytes) + " 字节"
            )
        if progress is not None:
            progress(total_bytes, total_bytes)
        if target.exists():
            if not target.is_dir() or not is_directory_empty(target):
                raise RootError("目标目录在复制期间被占用 / target became non-empty: " + str(target))
            target.rmdir()
        temp.rename(target)
        return {"files": files, "bytes": total_bytes, "target": str(target)}
    except BaseException:
        shutil.rmtree(temp, ignore_errors=True)
        raise
