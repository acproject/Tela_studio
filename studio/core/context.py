# -*- coding: utf-8 -*-
"""Core runtime context, path defaults, encoding helpers, and monkeypatch bridge."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
import shutil
import subprocess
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


STUDIO_VERSION = _read_app_version_const("STUDIO_VERSION", "0.5.9")
RECOMMENDED_TELA_VERSION = _read_app_version_const("RECOMMENDED_TELA_VERSION", "0.5.1")
BEST_TELA_VERSION = _read_app_version_const("BEST_TELA_VERSION", "0.5.26")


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


_POSIX_TELA_DIR_CANDIDATES: tuple[str, ...] = (
    "tela-linux-x86_64-cu134",
    "tela-linux-x86_64-cu128",
    "tela-linux-x86_64",
    "tela",
)


def no_window_flags(subproc_mod: Any = None, os_mod: Any = None) -> int:
    """Returns CREATE_NO_WINDOW on Windows and 0 on POSIX."""
    o = os_mod if os_mod is not None else app_attr("os", os)
    if getattr(o, "name", os.name) != "nt":
        return 0
    sp = subproc_mod if subproc_mod is not None else subprocess
    return int(getattr(sp, "CREATE_NO_WINDOW", 0) or 0)


def resolve_tela_executable(
    root_dir: Path | None = None,
    bin_dir: Path | None = None,
    *,
    os_name: str | None = None,
) -> Path:
    """Resolves the local tela executable across Windows and Linux package layouts."""
    ctx = globals().get("DEFAULT_CONTEXT")
    r_dir = Path(root_dir) if root_dir is not None else Path(app_attr("ROOT_DIR", ctx.ROOT_DIR if ctx else Path(__file__).resolve().parents[2]))
    b_dir = Path(bin_dir) if bin_dir is not None else Path(app_attr("BIN_DIR", ctx.BIN_DIR if ctx else (r_dir / "bin")))
    eff_os = os_name if os_name is not None else getattr(app_attr("os", os), "name", os.name)
    if eff_os == "nt":
        for cand in (b_dir / "tela.exe", r_dir / "tela" / "tela.exe"):
            if cand.is_file():
                return cand
        return b_dir / "tela.exe"
    candidates: list[Path] = [b_dir / "tela"]
    for sub_name in _POSIX_TELA_DIR_CANDIDATES:
        candidates.append(b_dir / sub_name / "tela")
    for sub_name in _POSIX_TELA_DIR_CANDIDATES:
        candidates.append(r_dir / sub_name / "tela")
    for cand in candidates:
        if cand.is_file():
            return cand
    which_tela = shutil.which("tela")
    if which_tela:
        return Path(which_tela)
    return b_dir / "tela"


def _coerce_path(value: Any, fallback: Path | None = None) -> Path | None:
    """Coerces string or PathLike values to Path while tolerating test mocks."""
    if isinstance(value, (str, os.PathLike)):
        return Path(value)
    return fallback


def tela_root_dir(
    root_dir: Path | None = None,
    bin_dir: Path | None = None,
    tela_exe: Path | None = None,
) -> Path:
    """Returns the base directory hosting the active tela binary and sibling libraries."""
    ctx = globals().get("DEFAULT_CONTEXT")
    default_root = Path(__file__).resolve().parents[2]
    r_dir = _coerce_path(root_dir if root_dir is not None else app_attr("ROOT_DIR", ctx.ROOT_DIR if ctx else default_root), default_root)
    b_dir = _coerce_path(bin_dir if bin_dir is not None else app_attr("BIN_DIR", ctx.BIN_DIR if ctx else (r_dir / "bin")), r_dir / "bin")
    exe = _coerce_path(tela_exe) if tela_exe is not None else resolve_tela_executable(root_dir=r_dir, bin_dir=b_dir)
    if exe is not None and exe.is_file():
        return exe.parent
    for base in (b_dir, r_dir):
        for sub_name in _POSIX_TELA_DIR_CANDIDATES:
            cand_dir = base / sub_name
            if (cand_dir / "tela").is_file() or (cand_dir / "lib").is_dir():
                return cand_dir
    return b_dir


def tela_working_dir(tela_exe: Path | None = None, bin_dir: Path | None = None) -> Path:
    """Returns the working directory for tela invocations without breaking BIN_DIR mocks."""
    ctx = globals().get("DEFAULT_CONTEXT")
    default_bin = Path(__file__).resolve().parents[2] / "bin"
    exe = _coerce_path(tela_exe if tela_exe is not None else app_attr("TELA_EXE", ctx.TELA_EXE if ctx else resolve_tela_executable()))
    b_dir = _coerce_path(bin_dir if bin_dir is not None else app_attr("BIN_DIR", ctx.BIN_DIR if ctx else default_bin), default_bin)
    if exe is not None:
        exe_parent = exe.parent
        if (not b_dir.is_dir() or exe_parent != b_dir) and exe.is_file() and exe_parent.is_dir():
            return exe_parent
        if b_dir.is_dir():
            return b_dir
        if exe_parent.is_dir():
            return exe_parent
    return b_dir


def ensure_tela_library_path(
    tela_exe: Path | None = None,
    bin_dir: Path | None = None,
    root_dir: Path | None = None,
    env: dict[str, str] | None = None,
    *,
    os_name: str | None = None,
) -> str:
    """Prepends bundled tela shared library directories to LD_LIBRARY_PATH on POSIX."""
    os_mod = app_attr("os", os)
    eff_os = os_name if os_name is not None else getattr(os_mod, "name", os.name)
    if eff_os == "nt":
        return ""
    ctx = globals().get("DEFAULT_CONTEXT")
    default_root = Path(__file__).resolve().parents[2]
    r_dir = _coerce_path(root_dir if root_dir is not None else app_attr("ROOT_DIR", ctx.ROOT_DIR if ctx else default_root), default_root)
    b_dir = _coerce_path(bin_dir if bin_dir is not None else app_attr("BIN_DIR", ctx.BIN_DIR if ctx else (r_dir / "bin")), r_dir / "bin")
    exe = _coerce_path(
        tela_exe
        if tela_exe is not None
        else app_attr("TELA_EXE", ctx.TELA_EXE if ctx else resolve_tela_executable(root_dir=r_dir, bin_dir=b_dir, os_name=eff_os))
    )
    cand_dirs: list[Path] = []
    if exe is not None:
        cand_dirs.extend([
            exe.parent,
            exe.parent / "lib",
            exe.parent / "lib64",
            exe.parent.parent / "lib",
        ])
    cand_dirs.extend([b_dir, b_dir / "lib"])
    for sub_name in _POSIX_TELA_DIR_CANDIDATES:
        cand_dirs.extend([
            b_dir / sub_name,
            b_dir / sub_name / "lib",
            r_dir / sub_name,
            r_dir / sub_name / "lib",
        ])
    target_env = env if env is not None else os_mod.environ
    existing = [p for p in str(target_env.get("LD_LIBRARY_PATH") or "").split(os_mod.pathsep) if p]
    seen = set(existing)
    added: list[str] = []
    for d in cand_dirs:
        if not d.is_dir():
            continue
        ds = str(d)
        if ds not in seen and ds not in added:
            added.append(ds)
    merged = added + existing
    val = os_mod.pathsep.join(merged)
    if val:
        target_env["LD_LIBRARY_PATH"] = val
    return val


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
            TELA_EXE=resolve_tela_executable(root_dir=r_dir, bin_dir=b_dir),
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
def apply_tela_bin_dir(
    raw_dir: str | Path | None = None,
    *,
    root_dir: Path | None = None,
) -> tuple[Path, Path]:
    """Updates active TELA_BIN_DIR and TELA_EXE without altering default BIN_DIR (FFmpeg)."""
    ctx = globals().get("DEFAULT_CONTEXT")
    r_dir = Path(root_dir) if root_dir is not None else Path(app_attr("ROOT_DIR", ctx.ROOT_DIR if ctx else Path(__file__).resolve().parents[2]))
    default_bin = ctx.BIN_DIR if ctx else (r_dir / "bin")
    cleaned = str(raw_dir or "").strip().strip('"')
    if not cleaned:
        target_bin = default_bin
    else:
        cand = Path(cleaned)
        if cand.is_file() and cand.name.lower() in ("tela.exe", "tela"):
            target_bin = cand.parent
        else:
            target_bin = cand
    eff_exe = resolve_tela_executable(root_dir=r_dir, bin_dir=target_bin)
    globals()["TELA_BIN_DIR"] = target_bin
    globals()["TELA_EXE"] = eff_exe
    register_runtime_singletons(TELA_BIN_DIR=target_bin, TELA_EXE=eff_exe)
    for mod_name in ("studio.app", "__main__"):
        mod = sys.modules.get(mod_name)
        if mod is not None and (mod_name == "studio.app" or hasattr(mod, "STUDIO_VERSION")):
            setattr(mod, "TELA_BIN_DIR", target_bin)
            setattr(mod, "TELA_EXE", eff_exe)
    ensure_tela_library_path(tela_exe=eff_exe, bin_dir=target_bin, root_dir=r_dir)
    return target_bin, eff_exe


BIN_DIR = DEFAULT_CONTEXT.BIN_DIR
TELA_BIN_DIR = DEFAULT_CONTEXT.BIN_DIR
TELA_EXE = DEFAULT_CONTEXT.TELA_EXE
OUTPUT_DIR = DEFAULT_CONTEXT.OUTPUT_DIR
UPLOAD_DIR = DEFAULT_CONTEXT.UPLOAD_DIR
CONFIG_FILE = DEFAULT_CONTEXT.CONFIG_FILE
RECIPES_FILE = DEFAULT_CONTEXT.RECIPES_FILE
PROMPTS_FILE = DEFAULT_CONTEXT.PROMPTS_FILE
TASK_HISTORY_FILE = DEFAULT_CONTEXT.TASK_HISTORY_FILE
DEBUG_LOG_FILE = DEFAULT_CONTEXT.DEBUG_LOG_FILE
ensure_tela_library_path(
    tela_exe=TELA_EXE,
    bin_dir=BIN_DIR,
    root_dir=ROOT_DIR,
)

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
    "TELA_BIN_DIR",
    "TELA_EXE",
    "UPLOAD_DIR",
    "_EXIT_CODE_OVERRIDE",
    "_SEG_TMP_RE",
    "_UVICORN_SERVER",
    "_configure_utf8_stdio",
    "_decode_text_bytes",
    "_read_text_utf8_or_gbk",
    "app_attr",
    "apply_tela_bin_dir",
    "ensure_tela_library_path",
    "no_window_flags",
    "register_runtime_singletons",
    "resolve_tela_executable",
    "tela_root_dir",
    "tela_working_dir",
]
