"""
Basalt 控制器：启动/停止 serve、轮询健康、运行 doctor 与 config check。
Basalt controller: start/stop serve, poll health, run doctor and config check.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
import time

from ..core.nospawn import no_console_kwargs
from dataclasses import dataclass
from pathlib import Path

from ..core.appstate import AppState
from .health import HealthSnapshot, health_url, probe
from .process import ProcessHandle, ProcessTreeManager
from .state import ServerState, StateMachine

IS_WINDOWS = sys.platform == "win32"

# basalt.exe 缺 VC++ 运行库时的静默退出码（0xC0000135 的有符号形式）。
# Silent exit code of basalt.exe on Windows when the VC++ runtime is missing.
EXIT_MISSING_REDIST = -1073741515
# 配置类启动失败，上游约定不重试。Config-class start failure; no retry per upstream.
EXIT_CONFIG_ERROR = 78


class ControllerError(RuntimeError):
    """
    控制器层面的操作错误（未安装版本、已在运行等）。
    Controller-level operation errors (no version installed, already running).
    """


@dataclass
class ToolResult:
    code: int | None
    output: str


class BasaltController:
    """
    单个 basalt 安装的生命周期管理。核心层不依赖 Qt：状态变化经 on_event 回调外发，
    UI 桥负责接 Qt 信号。

    Lifecycle of one basalt install. The core is Qt-free: state changes go out via
    on_event; the UI bridge maps them to Qt signals.
    """

    def __init__(
        self,
        layout,
        app_state: AppState,
        manager: ProcessTreeManager | None = None,
        port: int = 8080,
        host: str = "127.0.0.1",
        startup_timeout: float = 120.0,
        poll_interval: float = 2.0,
        extra_env: dict[str, str] | None = None,
        on_event=None,
    ):
        self.layout = layout
        self.app_state = app_state
        self.manager = manager or ProcessTreeManager()
        self.port = port
        self.host = host
        self.startup_timeout = startup_timeout
        self.poll_interval = poll_interval
        self.extra_env = extra_env or {}
        self._on_event = on_event
        self._machine = StateMachine(on_change=self._emit)
        self._handle: ProcessHandle | None = None
        self._stop_requested = False
        self._poll_thread: threading.Thread | None = None
        self._log_file = None
        self._log_path: Path | None = None
        self.last_health = HealthSnapshot()

    # ---- 状态与事件 / state & events ----

    @property
    def state(self) -> ServerState:
        return self._machine.state

    @property
    def detail(self) -> str:
        return self._machine.detail

    def _emit(self, event) -> None:
        if self._on_event is not None:
            try:
                self._on_event(event)
            except Exception:  # noqa: BLE001 - 回调异常不能拖垮控制器
                pass

    # ---- 版本与可执行文件 / version & executable ----

    @property
    def process_pid(self) -> int | None:
        """当前 basalt 进程 pid（无进程时 None），供资源指标采集。
        Current basalt process pid (None when no process), for metrics."""
        handle = self._handle
        return handle.pid if handle is not None else None

    @property
    def installed_tag(self) -> str | None:
        """登记簿为空时扫描版本目录自动识别并写回 / auto-detect when registry empty.

        用户直接选用已有 basalt 主目录时 state.json 尚无 installed_tag，
        但 versions/ 下可能已有下载好的版本；识别后写回登记簿，避免误报未安装。
        When the user picks an existing basalt root, state.json may lack
        installed_tag while versions/ already holds downloaded releases;
        detect newest and persist so we don't report "not installed".
        """
        tag = self.app_state.get("installed_tag")
        if tag is None:
            tag = self._scan_installed_tag()
            if tag is not None:
                self.app_state.set("installed_tag", tag)
        return tag

    def _scan_installed_tag(self) -> str | None:
        """扫描 versions/ 下含可执行文件的目录，按版本号自然排序取最新。
        Scan versions/ for dirs holding the executable; newest tag wins.
        """
        try:
            dirs = [p for p in self.layout.versions.iterdir() if p.is_dir()]
        except OSError:
            dirs = []  # versions/ 不存在也要走布局兜底 / fall through to layout fallback
        name = "basalt.exe" if IS_WINDOWS else "basalt"
        cands = [p for p in dirs if (p / "bin" / name).exists()]
        if not cands:
            # 布局兜底：根目录下 bin/ 或直接根目录也认 / also accept root/bin and root
            for cand in (self.layout.root / "bin" / name, self.layout.root / name):
                if cand.exists():
                    return self.layout.root.name
            return None

        def _key(p: Path):
            # 数字段与字符串段分域比较，避免 int/str 混比 / split-domain natural sort
            return [
                (0, int(x)) if x.isdigit() else (1, x) for x in re.split(r"(\d+)", p.name)
            ]

        return sorted(cands, key=_key)[-1].name

    def exe_path(self) -> Path | None:
        tag = self.installed_tag
        if not tag:
            return None
        name = "basalt.exe" if IS_WINDOWS else "basalt"
        for cand in (
            self.layout.version_dir(tag) / "bin" / name,
            self.layout.root / "bin" / name,
            self.layout.root / name,
        ):
            if cand.exists():
                return cand
        return None

    # ---- 启动 / start ----

    def start(self) -> None:
        """
        拉起 basalt serve 并进入 STARTING；健康轮询在后台线程进行。
        Launch basalt serve into STARTING; health polling runs on a background thread.
        """
        if self._machine.state in (ServerState.STARTING, ServerState.RUNNING, ServerState.STOPPING):
            raise ControllerError("basalt 已在运行或正在切换 / already running or transitioning")
        exe = self.exe_path()
        if exe is None:
            # 报错附期望的完整可执行文件路径，便于按路径排查目录布局。
            # Error carries the expected full exe path for layout troubleshooting.
            name = "basalt.exe" if IS_WINDOWS else "basalt"
            root = self.layout.root
            # 报错列出全部可接受落点，不再用未替换的占位符 / list every accepted location
            raise ControllerError(
                "未识别到已安装版本 / no installed version\n"
                "已查找（按序）: \n"
                "  " + str(root / "versions" / "*" / "bin" / name) + "\n"
                "  " + str(root / "bin" / name) + "\n"
                "  " + str(root / name) + "\n"
                "请从「更新」页安装，或把可执行文件放到上述任一位置。"
            )
        config = self.layout.resolve_config_file()
        if not config.exists():
            raise ControllerError("配置文件不存在 / config file missing: " + str(config))
        cmd = [str(exe), "serve", "--config", str(config)]
        if self.layout.api_key_file.exists():
            cmd += ["--api-key-file", str(self.layout.api_key_file)]
        env = dict(os.environ)
        env.update(self.extra_env)
        log_dir = self.layout.data_dir / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / ("basalt-" + time.strftime("%Y%m%d-%H%M%S") + ".log")
        self._log_path = log_path
        self._log_file = open(log_path, "a", encoding="utf-8")
        self._stop_requested = False
        self._machine.transition(ServerState.STARTING, "starting " + str(self.installed_tag))
        self._handle = self.manager.spawn(
            cmd, cwd=str(self.layout.root), env=env,
            stdout=self._log_file, stderr=subprocess.STDOUT,
        )
        self._poll_thread = threading.Thread(target=self._poll_loop, daemon=True)
        self._poll_thread.start()

    def _poll_loop(self) -> None:
        started = time.monotonic()
        url = health_url(self.host, self.port)
        while True:
            handle = self._handle
            if handle is None:
                return
            if self._machine.state in (ServerState.STOPPING, ServerState.STOPPED):
                return
            if handle.popen.poll() is not None:
                self._handle_exited(handle.popen.poll())
                return
            snap = probe(url, timeout=min(self.poll_interval, 3.0))
            self.last_health = snap
            if snap.reachable:
                pct = "" if snap.load_percent is None else " load " + str(int(snap.load_percent)) + "%"
                detail = ("loaded" if snap.loaded else "serving") + pct
                self._machine.transition(ServerState.RUNNING, detail)
            elif time.monotonic() - started > self.startup_timeout:
                self._machine.transition(ServerState.FAILED, "启动超时：端口未就绪 / startup timeout")
                return
            time.sleep(self.poll_interval)

    def _handle_exited(self, code: int | None) -> None:
        if self._stop_requested:
            self._machine.transition(ServerState.STOPPED, "stopped")
            return
        if code == EXIT_CONFIG_ERROR:
            self._machine.transition(ServerState.FAILED, "配置错误（退出码 78）/ config error (exit 78)")
        elif code == EXIT_MISSING_REDIST:
            self._machine.transition(ServerState.FAILED,
                                     "疑似缺少 VC++ v14 Redistributable（0xC0000135）/ missing VC++ redist")
        else:
            self._machine.transition(ServerState.FAILED, "进程意外退出 code=" + str(code))

    # ---- 停止 / stop ----

    def stop(self, grace: float = 10.0) -> ServerState:
        """
        停止并杀整棵进程树；返回最终状态。
        Stop and kill the whole process tree; return the final state.
        """
        if self._machine.state == ServerState.STOPPED:
            return self._machine.state
        # FAILED 且没有残留句柄时，把状态收回到 STOPPED，供切换目录等操作继续。
        # A FAILED state without a live handle is normalized to STOPPED so callers
        # (for example root switching) can proceed.
        if self._machine.state == ServerState.FAILED and self._handle is None:
            self._machine.transition(ServerState.STOPPING, "stopping")
            self._machine.transition(ServerState.STOPPED, "stopped")
            return self._machine.state
        self._stop_requested = True
        if self._machine.state != ServerState.STOPPING:
            self._machine.transition(ServerState.STOPPING, "stopping")
        handle = self._handle
        if handle is None:
            self._machine.transition(ServerState.STOPPED, "stopped")
            return self._machine.state
        code = self.manager.stop(handle, grace=grace)
        self._close_log()
        if self._machine.can(ServerState.STOPPED):
            self._machine.transition(ServerState.STOPPED, "stopped (exit " + str(code) + ")")
        else:
            self._machine.transition(ServerState.FAILED, "停止失败 / stop failed")
        return self._machine.state

    def _close_log(self) -> None:
        if self._log_file is not None:
            try:
                self._log_file.close()
            except OSError:
                pass
            self._log_file = None

    @property
    def current_log_path(self) -> Path | None:
        """当前或最近一次 basalt 进程的日志文件路径 / path of current or latest basalt log."""
        return self._log_path

    # ---- 工具命令 / tool commands ----

    def _run_tool(self, args: list[str], timeout: float) -> ToolResult:
        exe = self.exe_path()
        if exe is None:
            return ToolResult(code=None, output="未安装版本 / no installed version")
        try:
            proc = subprocess.run([str(exe)] + args, capture_output=True,
                                  timeout=timeout, cwd=str(self.layout.root),
                                  env={**os.environ, **self.extra_env},
                                  **no_console_kwargs())
        except subprocess.TimeoutExpired:
            return ToolResult(code=None, output="超时 / timeout")
        out = (proc.stdout or b"").decode("utf-8", errors="replace")
        out += (proc.stderr or b"").decode("utf-8", errors="replace")
        return ToolResult(code=proc.returncode, output=out.strip())

    def doctor(self, timeout: float = 120.0) -> ToolResult:
        return self._run_tool(["doctor"], timeout)

    def config_check(self, config_path: Path | None = None, timeout: float = 60.0) -> ToolResult:
        path = config_path or self.layout.resolve_config_file()
        return self._run_tool(["config", "check", str(path)], timeout)
