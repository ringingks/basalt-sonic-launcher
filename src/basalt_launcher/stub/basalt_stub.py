"""
basalt 桩：测试替身，模拟 basalt 的 doctor / config check / serve 子命令。
serve 起一个最小的 http.server，提供 /health 与 /，行为可用环境变量控制。
停止方式：默认 SIGTERM 即退出（控制器杀进程树），无需信号处理。
仅供本机开发与测试，绝不在生产路径使用。

A fake basalt for tests: doctor, config check, and a serve mode with a minimal
http.server exposing /health. Steered by environment variables. Default SIGTERM
ends it, which is all the controller needs (it kills the process tree).
Test-only; never on a production path.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

STUB_VERSION = "stub-0.0.0"


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        if self.path.startswith("/health"):
            loaded = os.environ.get("STUB_HEALTH_LOADED", "true").lower() == "true"
            percent = int(os.environ.get("STUB_LOAD_PERCENT", "100"))
            body = json.dumps({
                "ok": True,
                "loaded": loaded,
                "load": {"percent": percent, "gib": 1.0},
                "version": STUB_VERSION,
            }).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/":
            body = b"<html><body>basalt stub console</body></html>"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()

    def log_message(self, fmt, *args):  # noqa: A003 - 静音访问日志
        pass


def cmd_doctor() -> int:
    print("doctor: " + STUB_VERSION + " ok")
    return int(os.environ.get("STUB_DOCTOR_EXIT", "0"))


def cmd_config_check(args: list[str]) -> int:
    if not args:
        print("usage: config check FILE", file=sys.stderr)
        return 2
    path = args[0]
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError) as exc:
        print("config check failed: " + str(exc))
        return int(os.environ.get("STUB_CONFIG_CHECK_EXIT", "78"))
    if not isinstance(data, dict) or "server" not in data:
        print("config check failed: missing server block")
        return int(os.environ.get("STUB_CONFIG_CHECK_EXIT", "78"))
    print("config check ok: " + path)
    return 0


def cmd_serve(args: list[str]) -> int:
    config_path = None
    port = int(os.environ.get("STUB_PORT", "0"))
    i = 0
    while i < len(args):
        if args[i] == "--config" and i + 1 < len(args):
            config_path = args[i + 1]
            i += 2
            continue
        if args[i] == "--port" and i + 1 < len(args):
            port = int(args[i + 1])
            i += 2
            continue
        i += 1
    if config_path is not None and port == 0:
        try:
            with open(config_path, encoding="utf-8") as f:
                data = json.load(f)
            port = int((data.get("server") or {}).get("port", 8080))
        except (OSError, json.JSONDecodeError, ValueError, TypeError):
            pass
    if port == 0:
        port = 8080
    early_exit = os.environ.get("STUB_EXIT_CODE")
    if early_exit is not None:
        time.sleep(0.2)
        return int(early_exit)
    server = ThreadingHTTPServer(("127.0.0.1", port), HealthHandler)
    # 子进程模式：供进程树终止测试。STUB_CHILDREN=1 派生一个睡眠子进程，
    # 其 pid 写入 STUB_PIDFILE，供测试断言整树被杀。
    # Child mode for process-tree tests: spawn a sleeping child, record its pid.
    child = None
    if os.environ.get("STUB_CHILDREN"):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(3600)"])
        pidfile = os.environ.get("STUB_PIDFILE")
        if pidfile:
            with open(pidfile, "w", encoding="utf-8") as fh:
                fh.write(str(child.pid))
    print("stub serving on 127.0.0.1:" + str(port), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        if child is not None:
            child.terminate()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        print("usage: basalt_stub.py <doctor|config|serve> ...", file=sys.stderr)
        return 2
    cmd, rest = argv[0], argv[1:]
    if cmd == "doctor":
        return cmd_doctor()
    if cmd == "config" and rest and rest[0] == "check":
        return cmd_config_check(rest[1:])
    if cmd == "serve":
        return cmd_serve(rest)
    print("unknown command: " + cmd, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

