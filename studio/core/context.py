# -*- coding: utf-8 -*-
"""Core runtime context, path defaults, encoding helpers, and monkeypatch bridge."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
import shutil
import sys
from typing import Any


def _read_app_version_const(name: str, fallback: str) -> str:
    app_py = Path(__file__).resolve().parent.parent / "app.py"
    try:
        m = re.search(rf'^{re.escape(name)}\s*=\s*"([^"]+)"', app_py.read_text(encoding="utf-8"), re.MULTILINE)
        if m:
            return m.group(1).strip()
    except OSError:
        pass
    return fallback


STUDIO_VERSION = _read_app_version_const("STUDIO_VERSION", "0.5.3")
RECOMMENDED_TELA_VERSION = _read_app_version_const("RECOMMENDED_TELA_VERSION", "0.5.1")
BEST_TELA_VERSION = _read_app_version_const("BEST_TELA_VERSION", "0.5.22")


RUNTIME_SINGLETONS: dict[str, Any] = {}


def register_runtime_singletons(**items: Any) -> None:
    """Registers global runtime singletons as a canonical fallback for app_attr()."""
    RUNTIME_SINGLETONS.update(items)


def app_attr(name: str, default: Any = None) -> Any:
    """Reads *name* from ``studio.app``, ``__main__``, or registered singletons."""
    mod = sys.modules.get("studio.app")
    if mod is not None and hasattr(mod, name):
        return getattr(mod, name)
    main_mod = sys.modules.get("__main__")
    if main_mod is not None and hasattr(main_mod, "STUDIO_VERSION") and hasattr(main_mod, name):
        return getattr(main_mod, name)
    if default is None and name in RUNTIME_SINGLETONS:
        return RUNTIME_SINGLETONS[name]
    return default


def _configure_utf8_stdio() -> None:
    """Forces UTF-8 stdio/env on Chinese Windows (GBK/CP936) so console logs never crash."""
    os.environ["PYTHONUTF8"] = "1"
    os.environ["PYTHONIOENCODING"] = "utf-8"
    for stream in (sys.stdout, sys.stderr):
        try:
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _decode_text_bytes(raw: bytes) -> str:
    """Decodes UTF-8 (with or without BOM), UTF-16 BOM, or legacy GBK/GB18030 text cleanly."""
    if not raw:
        return ""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return raw.decode("utf-16")
        except UnicodeDecodeError:
            pass
    if raw.startswith(b"\xef\xbb\xbf"):
        try:
            return raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            pass
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("gb18030", errors="replace")


def _read_text_utf8_or_gbk(path: Path) -> str:
    return _decode_text_bytes(path.read_bytes())


@dataclass(frozen=True)
class StudioContext:
    """Immutable default directory and file paths for Tela Studio."""

    STUDIO_DIR: Path
    ROOT_DIR: Path
    BIN_DIR: Path
    TELA_EXE: Path
    OUTPUT_DIR: Path
    UPLOAD_DIR: Path
    CONFIG_FILE: Path
    RECIPES_FILE: Path
    PROMPTS_FILE: Path
    TASK_HISTORY_FILE: Path
    DEBUG_LOG_FILE: Path

    @classmethod
    def from_studio_dir(cls, studio_dir: Path | None = None) -> "StudioContext":
        s_dir = (studio_dir or Path(__file__).resolve().parent.parent).resolve()
        r_dir = s_dir.parent
        b_dir = r_dir / "bin"
        out_dir = r_dir / "outputs"
        return cls(
            STUDIO_DIR=s_dir,
            ROOT_DIR=r_dir,
            BIN_DIR=b_dir,
            TELA_EXE=b_dir / ("tela.exe" if os.name == "nt" else "tela"),
            OUTPUT_DIR=out_dir,
            UPLOAD_DIR=out_dir / "uploads",
            CONFIG_FILE=r_dir / "studio_config.json",
            RECIPES_FILE=r_dir / "studio_recipes.json",
            PROMPTS_FILE=r_dir / "studio_prompts.json",
            TASK_HISTORY_FILE=r_dir / "studio_task_history.json",
            DEBUG_LOG_FILE=out_dir / "latest_debug.log",
        )

    def ensure_runtime_dirs(self) -> None:
        self.BIN_DIR.mkdir(parents=True, exist_ok=True)
        for sub in ("images", "videos", "swaps", "upscales", "uploads", "cache"):
            (self.OUTPUT_DIR / sub).mkdir(parents=True, exist_ok=True)


def _find_tela_executable(root_dir: Path | None = None, bin_dir: Path | None = None) -> Path:
    base = StudioContext.from_studio_dir()
    bin_dir = bin_dir or base.BIN_DIR
    exe_name = "tela.exe" if os.name == "nt" else "tela"
    explicit = os.environ.get("TELA_BIN") or os.environ.get("TELA_EXE")
    if explicit:
        return Path(os.path.expandvars(explicit)).expanduser().resolve()
    candidates = [bin_dir / exe_name]
    if os.environ.get("TELA_ROOT"):
        candidates.insert(0, Path(os.environ["TELA_ROOT"]).expanduser() / "bin" / exe_name)
    found = shutil.which("tela")
    if found:
        candidates.append(Path(found))
    if os.name != "nt":
        candidates.extend([
            Path.home() / ".local" / "bin" / exe_name,
            *sorted(
                (Path.home() / "workspace" / "cpp_projects" / "tela" / "build").glob(f"*/{exe_name}"),
                key=lambda p: p.stat().st_mtime_ns if p.exists() else 0,
                reverse=True,
            ),
        ])
    return next((c for c in candidates if c.is_file()), candidates[0])


def _build_runtime_context() -> StudioContext:
    base = StudioContext.from_studio_dir()
    # Each GPU worker gets isolated state/history/output; model weights stay shared.
    state_dir = Path(os.environ.get("TELA_STUDIO_STATE_DIR", str(base.ROOT_DIR))).expanduser().resolve()
    output_dir = Path(os.environ.get("TELA_STUDIO_OUTPUT_DIR", str(state_dir / "outputs"))).expanduser().resolve()
    state_dir.mkdir(parents=True, exist_ok=True)
    return StudioContext(
        STUDIO_DIR=base.STUDIO_DIR,
        ROOT_DIR=base.ROOT_DIR,
        BIN_DIR=base.BIN_DIR,
        TELA_EXE=_find_tela_executable(base.ROOT_DIR, base.BIN_DIR),
        OUTPUT_DIR=output_dir,
        UPLOAD_DIR=output_dir / "uploads",
        CONFIG_FILE=state_dir / "studio_config.json",
        RECIPES_FILE=state_dir / "studio_recipes.json",
        PROMPTS_FILE=state_dir / "studio_prompts.json",
        TASK_HISTORY_FILE=state_dir / "studio_task_history.json",
        DEBUG_LOG_FILE=output_dir / "latest_debug.log",
    )


DEFAULT_CONTEXT = _build_runtime_context()
STUDIO_STATE_DIR = DEFAULT_CONTEXT.CONFIG_FILE.parent

_UVICORN_SERVER: Any = None
_EXIT_CODE_OVERRIDE: int = 0

STUDIO_DIR = DEFAULT_CONTEXT.STUDIO_DIR
STUDIO_STATE_DIR = DEFAULT_CONTEXT.CONFIG_FILE.parent
ROOT_DIR = DEFAULT_CONTEXT.ROOT_DIR
BIN_DIR = DEFAULT_CONTEXT.BIN_DIR
TELA_EXE = DEFAULT_CONTEXT.TELA_EXE
OUTPUT_DIR = DEFAULT_CONTEXT.OUTPUT_DIR
UPLOAD_DIR = DEFAULT_CONTEXT.UPLOAD_DIR
CONFIG_FILE = DEFAULT_CONTEXT.CONFIG_FILE
RECIPES_FILE = DEFAULT_CONTEXT.RECIPES_FILE
PROMPTS_FILE = DEFAULT_CONTEXT.PROMPTS_FILE
TASK_HISTORY_FILE = DEFAULT_CONTEXT.TASK_HISTORY_FILE
DEBUG_LOG_FILE = DEFAULT_CONTEXT.DEBUG_LOG_FILE

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]|\x1b\].*?(?:\x07|\x1b\\)")
HUD_UP_RE = re.compile(r"\x1b\[(\d+)A")
HUD_DOWN_RE = re.compile(r"\x1b\[(\d+)B")
HUD_HIDE_CURSOR = "\x1b[?25l"
HUD_SHOW_CURSOR = "\x1b[?25h"
HUD_EL = "\x1b[K"
_SEG_TMP_RE = re.compile(r"_seg\d+\.mp4$", re.I)

__all__ = [
    "ANSI_RE",
    "BEST_TELA_VERSION",
    "BIN_DIR",
    "CONFIG_FILE",
    "DEBUG_LOG_FILE",
    "DEFAULT_CONTEXT",
    "HUD_DOWN_RE",
    "HUD_EL",
    "HUD_HIDE_CURSOR",
    "HUD_SHOW_CURSOR",
    "HUD_UP_RE",
    "OUTPUT_DIR",
    "PROMPTS_FILE",
    "RECIPES_FILE",
    "RECOMMENDED_TELA_VERSION",
    "ROOT_DIR",
    "RUNTIME_SINGLETONS",
    "STUDIO_DIR",
    "STUDIO_STATE_DIR",
    "STUDIO_VERSION",
    "StudioContext",
    "TASK_HISTORY_FILE",
    "TELA_EXE",
    "UPLOAD_DIR",
    "_EXIT_CODE_OVERRIDE",
    "_SEG_TMP_RE",
    "_UVICORN_SERVER",
    "_configure_utf8_stdio",
    "_decode_text_bytes",
    "_read_text_utf8_or_gbk",
    "app_attr",
    "register_runtime_singletons",
]
