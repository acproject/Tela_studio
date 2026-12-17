# -*- coding: utf-8 -*-
r"""Tela Studio launcher & lightweight update supervisor.

Compatible with embedded Python `._pth` isolated mode (ComfyUI portable packages ship
`python_embeded\python.exe` alongside `python3xx._pth`, where CWD and `PYTHONPATH` are
ignored). This launcher explicitly prepends the Tela Studio root directory to `sys.path`,
switches CWD to root, and supervises `studio.app` so exit code 42 cleanly applies a
verified staged update (or rollback) and restarts on the exact same local port.
"""

from __future__ import annotations

import os
from pathlib import Path
import socket
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
UPDATE_RESTART_EXIT_CODE = 42


def _ensure_utf8_stdio() -> None:
    os.environ["PYTHONUTF8"] = "1"
    os.environ["PYTHONIOENCODING"] = "utf-8"
    for stream in (sys.stdout, sys.stderr):
        try:
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _ensure_root_path() -> None:
    _ensure_utf8_stdio()
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    try:
        os.chdir(ROOT)
    except OSError:
        pass
    parts = [p for p in os.environ.get("PYTHONPATH", "").split(os.pathsep) if p]
    if ROOT not in parts:
        os.environ["PYTHONPATH"] = os.pathsep.join([ROOT] + parts)


def _pick_free_port(preferred: int = 17860) -> int:
    for port in range(preferred, preferred + 30):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("127.0.0.1", port))
                return port
        except OSError:
            continue
    return preferred


def _run_worker() -> None:
    _ensure_root_path()
    from studio.app import main as _studio_main

    _studio_main()


def _apply_staged_update() -> int:
    updater_py = Path(ROOT) / "studio" / "updater.py"
    if not updater_py.is_file():
        return 1
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    cmd = [sys.executable, str(updater_py), "--apply", "--root", ROOT]
    proc = subprocess.run(cmd, cwd=ROOT, env=env)
    return int(proc.returncode)


def _print_startup_banner() -> None:
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    try:
        from studio.core.integrity_guard import format_anti_resale_banner_lines

        line1, line2 = format_anti_resale_banner_lines()
    except Exception:
        line1 = "  [正版免费声明] 本软件由原作者 Shawll (panxxpan) 永久免费开源发布：https://github.com/panxxpan/Tela-H3-Studio"
        line2 = "  [严正防骗警告] 严禁任何渠道收费倒卖或付费整合包！如您花钱购买，您已被骗，请立即截图申请【仅退款】并举报卖家！"
    print("\n--------------------------------------------------------")
    print(line1)
    print(line2)
    print("--------------------------------------------------------")


def _run_supervisor(extra_args: list[str]) -> int:
    _ensure_root_path()
    _print_startup_banner()
    env = os.environ.copy()
    env["TELA_SUPERVISED"] = "1"
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    if not env.get("TELA_PORT"):
        env["TELA_PORT"] = str(_pick_free_port(17860))

    restart_timestamps: list[float] = []
    first_launch = True

    while True:
        child_env = env.copy()
        if not first_launch:
            child_env["TELA_NO_BROWSER"] = "1"
        cmd = [sys.executable, os.path.abspath(__file__), "--worker", *extra_args]
        try:
            proc = subprocess.run(cmd, cwd=ROOT, env=child_env)
            rc = int(proc.returncode)
        except KeyboardInterrupt:
            return 0

        if rc == UPDATE_RESTART_EXIT_CODE:
            now = time.monotonic()
            restart_timestamps = [t for t in restart_timestamps if now - t < 60.0]
            restart_timestamps.append(now)
            if len(restart_timestamps) > 3:
                print("[Tela Studio] Too many update restarts within 60s; aborting supervisor loop.", file=sys.stderr)
                return 1
            print("\n[Tela Studio] Applying verified update and restarting service...")
            _apply_staged_update()
            first_launch = False
            time.sleep(0.4)
            continue

        return rc


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if "--worker" in args:
        _run_worker()
        return 0
    return _run_supervisor(args)


if __name__ == "__main__":
    sys.exit(main())
