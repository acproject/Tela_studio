# -*- coding: utf-8 -*-
"""Tela Studio v0.4.14 — Visual Workbench & Production Backend for sfumato-ai/tela."""

from __future__ import annotations

import asyncio
import base64
from collections import deque
import ctypes
import datetime
import hashlib
import importlib
import io
import json
import math
import mimetypes
import os
from pathlib import Path
import queue
import re
import secrets
import shlex
import shutil
import site
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from typing import Any
from urllib.parse import urlparse
import uuid
import webbrowser
import zipfile

from fastapi import Body, FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
import requests

from studio.i18n import message, request_language
from studio.h3_prompt_skill import (
    H3_MAX_TOKENS,
    H3_TEMPERATURE,
    H3SkillError,
    H3SkillRoute,
    build_h3_repair_instruction,
    build_h3_system_prompt,
    resolve_h3_skill_route,
    validate_h3_prompt_output,
)

from studio.model_registry import (
    MODEL_CATALOG,
    _read_safetensors_header,
    build_bundle_model_ids,
    flatten_subfolders_with_hardlinks,
    inspect_controlnet_header,
    inspect_dial_header,
    inspect_latent_upscaler_header,
    inspect_safetensors_header,
    inspect_text_encoder_header,
    resolve_model_cli_spec,
    scan_models_directory,
)
from studio.updater import (
    BACKUP_NAME_RE,
    GITHUB_RELEASES_URL,
    TELA_RELEASES_URL,
    UPDATE_RESTART_EXIT_CODE,
    apply_pending_update,
    check_remote_release,
    create_backup,
    download_release_archive,
    evaluate_tela_compatibility,
    get_update_paths,
    is_git_repo,
    list_backups,
    load_cached_check,
    mark_last_result_seen,
    normalize_update_mirror,
    read_last_result,
    save_cached_check,
    stage_archive_for_apply,
    validate_update_archive,
)
from studio.task_queue import (
    BatchQueueController,
    KIND_TO_FOLDER,
    TaskHistoryStore,
    expand_batch_seeds,
    extract_video_last_frame,
    outputs_url,
    resolve_out_path,
)
from studio.mcp_server import (
    DEFAULT_MCP_PORT,
    McpBridge,
    McpServerManager,
    configure_lan_firewall_rule,
    generate_mcp_token,
    resolve_opaque_media_id,
)

STUDIO_VERSION = "0.4.14"
RECOMMENDED_TELA_VERSION = "0.5.1"
BEST_TELA_VERSION = "0.5.20"
os.environ.setdefault("CUDA_DEVICE_ORDER", "PCI_BUS_ID")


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
_UVICORN_SERVER: Any = None
_EXIT_CODE_OVERRIDE: int = 0
STUDIO_DIR = Path(__file__).resolve().parent
ROOT_DIR = STUDIO_DIR.parent
BIN_DIR = ROOT_DIR / "bin"


def _find_tela_executable() -> Path:
    exe_name = "tela.exe" if os.name == "nt" else "tela"
    explicit = os.environ.get("TELA_BIN") or os.environ.get("TELA_EXE")
    if explicit:
        return Path(os.path.expandvars(explicit)).expanduser().resolve()
    candidates = [BIN_DIR / exe_name]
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
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return candidates[0]


TELA_EXE = _find_tela_executable()
# Each GPU worker gets an isolated state root so separate queue threads and
# histories cannot overwrite one another. Model weights remain shared.
STUDIO_STATE_DIR = Path(os.environ.get("TELA_STUDIO_STATE_DIR", str(ROOT_DIR))).expanduser().resolve()
OUTPUT_DIR = Path(os.environ.get("TELA_STUDIO_OUTPUT_DIR", str(STUDIO_STATE_DIR / "outputs"))).expanduser().resolve()
UPLOAD_DIR = OUTPUT_DIR / "uploads"
CONFIG_FILE = STUDIO_STATE_DIR / "studio_config.json"
RECIPES_FILE = STUDIO_STATE_DIR / "studio_recipes.json"
PROMPTS_FILE = STUDIO_STATE_DIR / "studio_prompts.json"
TASK_HISTORY_FILE = STUDIO_STATE_DIR / "studio_task_history.json"
STUDIO_STATE_DIR.mkdir(parents=True, exist_ok=True)

BIN_DIR.mkdir(parents=True, exist_ok=True)
for sub in ("images", "videos", "swaps", "upscales", "uploads", "cache"):
    (OUTPUT_DIR / sub).mkdir(parents=True, exist_ok=True)

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]|\x1b\].*?(?:\x07|\x1b\\)")
HUD_UP_RE = re.compile(r"\x1b\[(\d+)A")
HUD_DOWN_RE = re.compile(r"\x1b\[(\d+)B")
HUD_HIDE_CURSOR = "\x1b[?25l"
HUD_SHOW_CURSOR = "\x1b[?25h"
HUD_EL = "\x1b[K"
_SEG_TMP_RE = re.compile(r"_seg\d+\.mp4$", re.I)

# Official 32-multiple video resolution ladder (0.38 ~ 2.0 MP, including Viggle Remake 480p & 0.57 MP)
VIDEO_SIZE_MAP: dict[str, dict[str, str]] = {
    "0.38": {"16:9": "832x480", "21:9": "928x416", "9:16": "480x832", "4:3": "704x544", "3:4": "544x704", "1:1": "608x608"},
    "0.4": {"16:9": "832x480", "21:9": "960x416", "9:16": "480x832", "4:3": "736x544", "3:4": "544x736", "1:1": "640x640"},
    "0.5": {"16:9": "928x544", "21:9": "1088x448", "9:16": "544x928", "4:3": "832x608", "3:4": "608x832", "1:1": "704x704"},
    "0.57": {"16:9": "1024x576", "21:9": "1120x480", "9:16": "576x1024", "4:3": "864x640", "3:4": "640x864", "1:1": "768x768"},
    "0.7": {"16:9": "1120x640", "21:9": "1280x544", "9:16": "640x1120", "4:3": "960x736", "3:4": "736x960", "1:1": "832x832"},
    "0.98": {"16:9": "1312x736", "21:9": "1504x640", "9:16": "736x1312", "4:3": "1152x864", "3:4": "864x1152", "1:1": "992x992"},
    "1.5": {"16:9": "1632x928", "21:9": "1856x800", "9:16": "928x1632", "4:3": "1408x1056", "3:4": "1056x1408", "1:1": "1216x1216"},
    "2.0": {"16:9": "1888x1056", "21:9": "2144x928", "9:16": "1056x1888", "4:3": "1632x1216", "3:4": "1216x1632", "1:1": "1408x1408"},
}

# Corrected standard still-image resolution grid (true 9:16, 3:4, 4:3, 16:9, 21:9, 1:1 up to 16MP)
IMAGE_SIZE_MAP: dict[tuple[str, str], str] = {
    ("9:16", "4mp"): "1536x2720",
    ("9:16", "8mp"): "2144x3808",
    ("9:16", "16mp"): "3072x5440",
    ("3:4", "4mp"): "1728x2304",
    ("3:4", "8mp"): "2432x3264",
    ("3:4", "16mp"): "3456x4608",
    ("4:3", "4mp"): "2304x1728",
    ("4:3", "8mp"): "3264x2432",
    ("4:3", "16mp"): "4608x3456",
    ("16:9", "4mp"): "2560x1440",
    ("16:9", "8mp"): "3840x2176",
    ("16:9", "16mp"): "5120x2880",
    ("21:9", "4mp"): "3040x1312",
    ("21:9", "8mp"): "4320x1856",
    ("21:9", "16mp"): "6112x2624",
    ("1:1", "4mp"): "2048x2048",
    ("1:1", "8mp"): "2816x2816",
    ("1:1", "16mp"): "4096x4096",
}

BUILTIN_RECIPES: list[dict[str, Any]] = [
    {
        "id": "builtin_lightx2v8",
        "name": "LightX2V 8步官方极速 (FL2VA 主力)",
        "short_name": "LightX2V 8步",
        "short_sub": "FL2VA 主力稳态",
        "builtin": True,
        "badge": "首推",
        "source": "builtin",
        "desc": "上游官方主推 FL2VA 加速流：8 步 Euler + Shift 6/3 + Spark 全稀疏（CFG=1.0，免手工曲线），速度与动态稳定性最均衡。",
        "params": {
            "prefer_role": "fl2va",
            "lora": "auto_lightx2v",
            "lora_strength": 1.0,
            "dwd_adapter": "",
            "sampler": "euler",
            "steps": 8,
            "cfg": 1.0,
            "shift": "6/3",
            "knots": "",
            "spark_mode": "on",
            "spark_tau": None,
            "spark_warmup": None,
            "spark_min_rows": None,
            "step_cache": "off",
            "step_cache_thresh": 0.15,
            "window_mode": "auto",
            "aspect": "16:9",
            "mp": "0.98",
            "seconds": 5,
        },
    },
    {
        "id": "builtin_anyflow2",
        "name": "AnyFlow 2.0 4步连续轨 (Apache-2.0)",
        "short_name": "AnyFlow2 4步",
        "short_sub": "4步 Euler · 12/3",
        "builtin": True,
        "badge": "AnyFlow2",
        "source": "builtin",
        "desc": "NVIDIA AnyFlow 2.0 4步连续时间轨 LoRA（Euler + 4/6/8步 + Shift 12/3 + CFG=1.0），自动匹配 Ref2VA/T2VA（INT8 零开销融合）。",
        "params": {
            "prefer_role": "auto_submode",
            "lora": "auto_anyflow2",
            "lora_strength": 1.0,
            "dwd_adapter": "",
            "sampler": "euler",
            "steps": 4,
            "cfg": 1.0,
            "shift": "12/3",
            "knots": "",
            "spark_mode": "on",
            "spark_tau": None,
            "spark_warmup": None,
            "spark_min_rows": None,
            "step_cache": "off",
            "step_cache_thresh": 0.15,
            "window_mode": "auto",
            "aspect": "16:9",
            "mp": "0.98",
            "seconds": 5,
        },
    },
    {
        "id": "builtin_pika6",
        "name": "Pika Flex 6步极速 (抽卡 / 图生)",
        "short_name": "Pika Flex 6步",
        "short_sub": "抽卡 / 图生极速",
        "builtin": True,
        "badge": "极速",
        "source": "builtin",
        "desc": "6 步 LCM 蒸馏曲线（CFG=1.0，关 TeaCache），适合快速抽分镜构图、图生视频与 Ref2VA 多参极速预览。",
        "params": {
            "prefer_role": "auto_submode",
            "lora": "auto_pika",
            "lora_strength": 1.0,
            "dwd_adapter": "",
            "sampler": "lcm",
            "steps": 0,
            "cfg": 1.0,
            "shift": "",
            "knots": "1.0,0.972973,0.923077,0.8,0.571429,0.333333,0.0",
            "spark_mode": "on",
            "spark_tau": None,
            "spark_warmup": None,
            "spark_min_rows": None,
            "step_cache": "off",
            "step_cache_thresh": 0.15,
            "window_mode": "auto",
            "aspect": "16:9",
            "mp": "0.98",
            "seconds": 5,
        },
    },
    {
        "id": "builtin_czx15",
        "name": "CZX 15步渐进流 (电影级画质)",
        "short_name": "CZX 15步",
        "short_sub": "无LoRA 电影质感",
        "builtin": True,
        "badge": "口碑",
        "source": "builtin",
        "desc": "免 LoRA 原生 FL2VA 15 步渐进 Sigma 曲线 + Spark 保护，光影与镜头质感极强；推荐 0.5MP 或搭配 NVFP4 / 自动滑窗。",
        "params": {
            "prefer_role": "fl2va",
            "lora": "none",
            "lora_strength": 1.0,
            "dwd_adapter": "",
            "sampler": "euler",
            "steps": 15,
            "cfg": 1.0,
            "shift": "",
            "knots": "1,0.99,0.975,0.95,0.915,0.87,0.81,0.735,0.645,0.545,0.435,0.325,0.22,0.13,0.055,0",
            "spark_mode": "on",
            "spark_tau": 1.3,
            "spark_warmup": 0.2,
            "spark_min_rows": 12288,
            "step_cache": "off",
            "step_cache_thresh": 0.15,
            "window_mode": "auto",
            "aspect": "16:9",
            "mp": "0.5",
            "seconds": 15,
        },
    },
    {
        "id": "builtin_native25_tea",
        "name": "原生 25步全质量 + TeaCache",
        "short_name": "原生 25步",
        "short_sub": "TeaCache 满血",
        "builtin": True,
        "badge": "满血",
        "source": "builtin",
        "desc": "不挂加速 LoRA 的原生 25 步 Euler + TeaCache，支持开启 CFG>1 与负向提示词（开 CFG 时需单次直出不切窗）。",
        "params": {
            "prefer_role": "fl2va",
            "lora": "none",
            "lora_strength": 1.0,
            "dwd_adapter": "",
            "sampler": "euler",
            "steps": 25,
            "cfg": 1.0,
            "shift": "",
            "knots": "",
            "spark_mode": "on",
            "spark_tau": None,
            "spark_warmup": None,
            "spark_min_rows": None,
            "step_cache": "tea",
            "step_cache_thresh": 0.15,
            "window_mode": "auto",
            "aspect": "16:9",
            "mp": "0.98",
            "seconds": 5,
        },
    },
    {
        "id": "builtin_pih3_dwd",
        "name": "pi-H3 4步 DWD (免解码秒出)",
        "short_name": "pi-H3 4步",
        "short_sub": "DWD 免解码秒出",
        "builtin": True,
        "badge": "4步",
        "source": "builtin",
        "desc": "FL2VA INT8 + pi-H3 1.5 4步 DWD + piflow，绕过 3D Video VAE 直接出片（需单次直出、禁挂其它 LoRA、仅支持 INT8 底座）。",
        "params": {
            "prefer_role": "fl2va",
            "prefer_precision": "int8",
            "lora": "none",
            "lora_strength": 1.0,
            "dwd_adapter": "auto_pih3",
            "sampler": "piflow",
            "steps": 4,
            "cfg": 1.0,
            "shift": "",
            "knots": "",
            "spark_mode": "on",
            "spark_tau": None,
            "spark_warmup": None,
            "spark_min_rows": None,
            "step_cache": "off",
            "step_cache_thresh": 0.15,
            "window_mode": "off",
            "aspect": "16:9",
            "mp": "0.98",
            "seconds": 5,
        },
    },
]


# ==============================================================================
# Config & Environment Helpers
# ==============================================================================
_CONFIG_IO_LOCK = threading.RLock()


def _safe_float(raw: Any, default: float = 0.0) -> float:
    try:
        v = float(raw)
        return v if math.isfinite(v) else default
    except (TypeError, ValueError):
        return default


def _safe_int(raw: Any, default: int = 0) -> int:
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


def _normalize_vram_policy(raw: Any) -> str:
    val = str(raw or "auto").strip().lower()
    return val if val in ("auto", "quality", "speed", "low_vram") else "auto"


def _normalize_vram_budget_mode(raw: Any) -> str:
    val = str(raw or "recommended").strip().lower()
    return val if val in ("recommended", "low", "high", "custom") else "recommended"


def _normalize_ram_budget_mode(raw: Any) -> str:
    val = str(raw or "auto").strip().lower()
    return val if val in ("auto", "custom") else "auto"


def _normalize_extra_models_dirs(raw_dirs: Any, primary_models_dir: str = "") -> list[str]:
    """Normalizes configured additional read-only model root paths, deduplicated against primary."""
    if not isinstance(raw_dirs, list):
        return []
    prim_key = _norm_model_dir_key(primary_models_dir) if (primary_models_dir or "").strip() else ""
    out: list[str] = []
    seen: set[str] = set()
    for item in raw_dirs:
        s = str(item or "").strip().strip('"').strip()
        if not s:
            continue
        p = Path(s)
        if p.is_dir():
            p = _resolve_comfy_models_dir(str(p))
        clean = str(p)
        k = _norm_model_dir_key(clean)
        if not k or k == prim_key or k in seen:
            continue
        seen.add(k)
        out.append(clean)
    return out


def load_config() -> dict[str, Any]:
    default_models = os.environ.get("TELA_MODELS") or os.environ.get("H3_MODELS") or ""
    cfg: dict[str, Any] = {
        "onboarding_done": False,
        "user_mode": "",
        "user_ui_mode": "beginner",  # beginner | pro
        "models_dir": default_models,
        "extra_models_dirs": [],
        "gpu_device": 0,
        "vram_policy": "auto",  # auto | quality | speed | low_vram
        "vram_budget_mode": "recommended",  # recommended | low | high | custom
        "vram_budget_custom_gb": 0.0,
        "ram_budget_mode": "auto",  # auto | custom
        "ram_budget_custom_gb": 0.0,
        "spill_dir": "",
        "text_quant": "auto",  # auto | int8 | int4 | w4a8 | nvfp4 | nvfp4a8
        "text_int4": False,  # Legacy compat synced with text_quant == "int4"
        "gpu_limit": 0,  # 0=off, or 10..100 for --gpu-limit <N>%
        "comfyui_fallback": True,  # Read-only $COMFYUI_MODELS fallback discovery
        "llm_api_base": "",
        "llm_api_key": "",
        "llm_model": "deepseek-chat",
        "llm_auto_analyze": True,
        "auto_check_update": True,
        "update_mirror": "",
        "skipped_update_version": "",
        "mcp_lan_enabled": False,
        "mcp_lan_port": DEFAULT_MCP_PORT,
        "mcp_lan_token": "",
        "expert_override_default": False,
    }
    with _CONFIG_IO_LOCK:
        config_path = CONFIG_FILE
        if not config_path.is_file() and STUDIO_STATE_DIR != ROOT_DIR:
            # New GPU workers inherit local model/render defaults, not secrets or LAN services.
            inherited = ROOT_DIR / "studio_config.json"
            if inherited.is_file():
                try:
                    saved = json.loads(_read_text_utf8_or_gbk(inherited))
                    if isinstance(saved, dict):
                        for key, value in saved.items():
                            if not any(token in key for token in ("api_key", "token", "mcp_lan")):
                                cfg[key] = value
                        cfg["onboarding_done"] = True
                        cfg["gpu_device"] = 0
                except Exception:
                    pass
        if config_path.is_file():
            try:
                saved = json.loads(_read_text_utf8_or_gbk(config_path))
                if isinstance(saved, dict):
                    cfg.update(saved)
                    if "text_quant" not in saved and saved.get("text_int4"):
                        cfg["text_quant"] = "int4"
            except Exception:
                pass
    cfg["user_ui_mode"] = "pro" if str(cfg.get("user_ui_mode") or "").strip().lower() == "pro" else "beginner"
    cfg["gpu_device"] = max(0, _safe_int(os.environ.get("TELA_GPU", cfg.get("gpu_device")), 0))
    cfg["vram_policy"] = _normalize_vram_policy(cfg.get("vram_policy"))
    cfg["vram_budget_mode"] = _normalize_vram_budget_mode(cfg.get("vram_budget_mode"))
    cfg["vram_budget_custom_gb"] = max(0.0, round(_safe_float(cfg.get("vram_budget_custom_gb"), 0.0), 1))
    cfg["ram_budget_mode"] = _normalize_ram_budget_mode(cfg.get("ram_budget_mode"))
    cfg["ram_budget_custom_gb"] = max(0.0, round(_safe_float(cfg.get("ram_budget_custom_gb"), 0.0), 1))
    cfg["spill_dir"] = str(cfg.get("spill_dir") or "").strip()
    cfg["text_quant"] = _normalize_text_quant(str(cfg.get("text_quant") or "auto"))
    cfg["text_int4"] = cfg["text_quant"] == "int4"
    cfg["gpu_limit"] = _normalize_gpu_limit(cfg.get("gpu_limit"))
    cfg["comfyui_fallback"] = bool(cfg.get("comfyui_fallback", True))
    cfg["extra_models_dirs"] = _normalize_extra_models_dirs(cfg.get("extra_models_dirs"), str(cfg.get("models_dir") or ""))
    cfg["expert_override_default"] = bool(cfg.get("expert_override_default", False))
    port_v = _safe_int(cfg.get("mcp_lan_port"), DEFAULT_MCP_PORT)
    cfg["mcp_lan_port"] = port_v if 1024 <= port_v <= 65535 else DEFAULT_MCP_PORT
    return cfg


def _normalize_text_quant(raw: str) -> str:
    val = (raw or "auto").strip().lower()
    return val if val in ("auto", "int8", "int4", "w4a8", "nvfp4", "nvfp4a8") else "auto"


def _normalize_gpu_limit(raw: Any) -> int:
    try:
        val = int(raw or 0)
    except (TypeError, ValueError):
        return 0
    if val <= 0:
        return 0
    return max(10, min(100, val))


def _tela_runtime_env(cfg: dict[str, Any]) -> dict[str, str]:
    """Builds subprocess environment variables for tela CLI calls respecting ComfyUI fallback preference."""
    env: dict[str, str] = {
        "TELA_PREVIEW_PROTO": "ansi",
        "TERM": "xterm-256color",
        "NO_COLOR": "",
        "CUDA_DEVICE_ORDER": "PCI_BUS_ID",
    }
    models_dir_env = str(cfg.get("models_dir") or "").strip() if isinstance(cfg, dict) else ""
    if models_dir_env:
        # TELA_MODELS pins the primary search root WITHOUT disabling the read-only
        # ComfyUI fallback (unlike passing `--models`, which short-circuits discovery).
        env["TELA_MODELS"] = _win_short_path(models_dir_env) or models_dir_env
    if not bool(cfg.get("comfyui_fallback", True)):
        env["COMFYUI_MODELS"] = "off"
    if os.name != "nt":
        ffmpeg = find_tool("ffmpeg")
        ffprobe = find_tool("ffprobe")
        if ffmpeg:
            env["TELA_FFMPEG"] = ffmpeg
        if ffprobe:
            env["TELA_FFPROBE"] = ffprobe
    return env


def _norm_model_dir_key(raw: str) -> str:
    try:
        return os.path.normcase(str(Path(raw).resolve()))
    except OSError:
        return os.path.normcase(str(raw or ""))


def _fallback_model_roots(cfg: dict[str, Any], doc: dict[str, Any] | None = None) -> list[Path]:
    """Extracts user-configured extra model roots plus verified ComfyUI fallback roots."""
    if not isinstance(cfg, dict):
        cfg = {}
    own_dir_key = _norm_model_dir_key(str(cfg.get("models_dir") or ""))
    out: list[Path] = []
    seen: set[str] = set()

    def _add_root(raw_p: str) -> None:
        s = str(raw_p or "").strip()
        if not s:
            return
        p = Path(s)
        if not p.is_dir():
            return
        k = _norm_model_dir_key(s)
        if not k or (own_dir_key and k == own_dir_key) or k in seen:
            return
        seen.add(k)
        out.append(p)

    for extra_p in _normalize_extra_models_dirs(cfg.get("extra_models_dirs"), str(cfg.get("models_dir") or "")):
        _add_root(extra_p)

    if bool(cfg.get("comfyui_fallback", True)) and isinstance(doc, dict):
        for item in doc.get("models_roots") or []:
            if not isinstance(item, dict):
                continue
            if not item.get("exists") or str(item.get("source") or "").lower() in ("tela", "explicit"):
                continue
            _add_root(str(item.get("path") or ""))
    return out


def _atomic_write_json(path: Path, payload: Any) -> None:
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    with _CONFIG_IO_LOCK:
        try:
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(path)
        finally:
            if tmp.exists():
                tmp.unlink(missing_ok=True)


def save_config(cfg: dict[str, Any]) -> None:
    _atomic_write_json(CONFIG_FILE, cfg)


def load_user_recipes() -> list[dict[str, Any]]:
    if not RECIPES_FILE.is_file():
        return []
    try:
        data = json.loads(_read_text_utf8_or_gbk(RECIPES_FILE))
        if isinstance(data, list):
            return [r for r in data if isinstance(r, dict) and r.get("id") and r.get("name")]
    except Exception:
        pass
    return []


def save_user_recipes(recipes: list[dict[str, Any]]) -> None:
    _atomic_write_json(RECIPES_FILE, recipes)


_SESSION_PROMPTS_LOCK = threading.Lock()
_SESSION_PROMPTS: list[dict[str, Any]] = []
_VALID_PROMPT_KINDS = ("video", "swap", "image")
_MAX_SESSION_PROMPTS_PER_KIND = 20
_MAX_SAVED_PROMPTS = 120


def _prompt_short_title(text: str, max_len: int = 34) -> str:
    first = " ".join((text or "").strip().splitlines()[0].split()) if (text or "").strip() else ""
    if len(first) <= max_len:
        return first
    return first[: max_len - 1].rstrip() + "…"


def load_saved_prompts() -> list[dict[str, Any]]:
    if not PROMPTS_FILE.is_file():
        return []
    try:
        data = json.loads(_read_text_utf8_or_gbk(PROMPTS_FILE))
        if isinstance(data, list):
            return [
                p
                for p in data
                if isinstance(p, dict)
                and p.get("id")
                and p.get("kind") in _VALID_PROMPT_KINDS
                and isinstance(p.get("text"), str)
                and p["text"].strip()
            ]
    except Exception:
        pass
    return []


def save_saved_prompts(items: list[dict[str, Any]]) -> None:
    _atomic_write_json(PROMPTS_FILE, items[:_MAX_SAVED_PROMPTS])


def record_session_prompt(kind: str, text: str) -> dict[str, Any] | None:
    k = (kind or "").strip().lower()
    cleaned = (text or "").strip()
    if k not in _VALID_PROMPT_KINDS or len(cleaned) < 2:
        return None
    now_str = datetime.datetime.now().strftime("%H:%M:%S")
    now_ts = time.monotonic()
    with _SESSION_PROMPTS_LOCK:
        # Deduplicate identical prompt for the same kind (bump to top)
        for idx, item in enumerate(_SESSION_PROMPTS):
            if item["kind"] == k and item["text"] == cleaned:
                item["time_str"] = now_str
                item["_ts"] = now_ts
                _SESSION_PROMPTS.insert(0, _SESSION_PROMPTS.pop(idx))
                return {key: val for key, val in item.items() if not key.startswith("_")}
        # If the newest entry for the same kind was typed <45s ago and one is a direct edit/prefix of the other, update in-place
        for idx, item in enumerate(_SESSION_PROMPTS):
            if item["kind"] == k:
                prev = item["text"]
                if (now_ts - float(item.get("_ts") or 0.0)) < 45.0 and (
                    cleaned.startswith(prev) or prev.startswith(cleaned)
                ):
                    item["text"] = cleaned
                    item["title"] = _prompt_short_title(cleaned)
                    item["time_str"] = now_str
                    item["_ts"] = now_ts
                    _SESSION_PROMPTS.insert(0, _SESSION_PROMPTS.pop(idx))
                    return {key: val for key, val in item.items() if not key.startswith("_")}
                break
        entry: dict[str, Any] = {
            "id": f"tmp_{uuid.uuid4().hex[:10]}",
            "kind": k,
            "title": _prompt_short_title(cleaned),
            "text": cleaned,
            "time_str": now_str,
            "_ts": now_ts,
        }
        _SESSION_PROMPTS.insert(0, entry)
        # Trim per kind
        kept: list[dict[str, Any]] = []
        counts: dict[str, int] = {}
        for item in _SESSION_PROMPTS:
            ik = item["kind"]
            counts[ik] = counts.get(ik, 0) + 1
            if counts[ik] <= _MAX_SESSION_PROMPTS_PER_KIND:
                kept.append(item)
        _SESSION_PROMPTS[:] = kept
        return {key: val for key, val in entry.items() if not key.startswith("_")}


def list_prompts_payload(kind: str = "") -> dict[str, list[dict[str, Any]]]:
    want = (kind or "").strip().lower()
    with _SESSION_PROMPTS_LOCK:
        temps = [
            {k: v for k, v in item.items() if not k.startswith("_")}
            for item in _SESSION_PROMPTS
            if not want or item["kind"] == want
        ]
    saved = [
        item
        for item in load_saved_prompts()
        if not want or item["kind"] == want
    ]
    return {"temp": temps, "saved": saved}


def refresh_windows_path() -> None:
    if os.name != "nt":
        return
    try:
        import winreg  # type: ignore

        reg_parts: list[str] = []
        for root, subkey in (
            (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
            (winreg.HKEY_CURRENT_USER, r"Environment"),
        ):
            try:
                with winreg.OpenKey(root, subkey) as key:
                    val, _ = winreg.QueryValueEx(key, "Path")
                    if val:
                        for seg in os.path.expandvars(str(val)).split(os.pathsep):
                            s = seg.strip()
                            if s:
                                reg_parts.append(s)
            except OSError:
                pass
        if reg_parts:
            cur_parts = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p.strip()]
            merged: list[str] = []
            seen: set[str] = set()
            for entry in [str(BIN_DIR), *cur_parts, *reg_parts]:
                norm = entry.rstrip("\\/").lower()
                if norm and norm not in seen:
                    seen.add(norm)
                    merged.append(entry)
            os.environ["PATH"] = os.pathsep.join(merged)
    except Exception:
        pass


def set_persistent_env_models(models_dir: str) -> None:
    os.environ["TELA_MODELS"] = models_dir
    if os.name == "nt":
        try:
            import winreg  # type: ignore

            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Environment") as key:
                winreg.SetValueEx(key, "TELA_MODELS", 0, winreg.REG_SZ, models_dir)
        except Exception:
            pass


def _normalize_win_path_entry(raw: str) -> str:
    txt = os.path.expandvars((raw or "").strip().strip('"')).rstrip("\\/")
    if not txt:
        return ""
    try:
        return os.path.normcase(os.path.normpath(txt))
    except Exception:
        return txt.lower()


def _is_dir_in_windows_user_path(directory: str | Path) -> bool:
    if os.name != "nt":
        return True
    target = _normalize_win_path_entry(str(directory))
    if not target:
        return False
    try:
        import winreg  # type: ignore

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment") as key:
            val, _ = winreg.QueryValueEx(key, "Path")
            entries = [_normalize_win_path_entry(p) for p in str(val).split(";") if p.strip()]
            return target in entries
    except OSError:
        return False


def add_dir_to_persistent_windows_path(directory: str | Path) -> bool:
    """Ensure *directory* is registered in persistent HKCU\\Environment\\Path and current process PATH."""
    dir_str = str(Path(directory))
    if not dir_str:
        return False

    cur_parts = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p.strip()]
    target_norm = _normalize_win_path_entry(dir_str)
    if target_norm not in {_normalize_win_path_entry(p) for p in cur_parts}:
        os.environ["PATH"] = dir_str + (os.pathsep + os.environ["PATH"] if os.environ.get("PATH") else "")

    if os.name != "nt":
        return True

    try:
        import winreg  # type: ignore

        existing_val = ""
        reg_type = winreg.REG_EXPAND_SZ
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Environment") as key:
            try:
                raw_val, found_type = winreg.QueryValueEx(key, "Path")
                existing_val = str(raw_val or "")
                if found_type in (winreg.REG_SZ, winreg.REG_EXPAND_SZ):
                    reg_type = found_type
            except FileNotFoundError:
                existing_val = ""

            entries = [p.strip() for p in existing_val.split(";") if p.strip()]
            norms = {_normalize_win_path_entry(p) for p in entries}
            if target_norm not in norms:
                entries.append(dir_str)
                new_val = ";".join(entries)
                winreg.SetValueEx(key, "Path", 0, reg_type, new_val)
                try:
                    # Broadcast WM_SETTINGCHANGE so newly spawned shells pick up updated user PATH immediately
                    ctypes.windll.user32.SendMessageTimeoutW(
                        0xFFFF, 0x001A, 0, "Environment", 0x0002, 2000, None
                    )
                except Exception:
                    pass
        return True
    except Exception:
        return False


def _probe_exe_output(exe_path: str, args: list[str], timeout_sec: float = 5.0) -> tuple[bool, str]:
    if not exe_path:
        return False, ""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        proc = subprocess.run(
            [exe_path, *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="ignore",
            timeout=timeout_sec,
            creationflags=flags,
        )
        return proc.returncode == 0, (proc.stdout or "")
    except Exception:
        return False, ""


def probe_ffmpeg_capabilities() -> dict[str, Any]:
    """Verify ffmpeg/ffprobe execute cleanly directly (bypassing cmd AutoRun) and check full-build codecs."""
    ffmpeg_path = find_tool("ffmpeg")
    ffprobe_path = find_tool("ffprobe")
    ffplay_path = find_tool("ffplay", refresh_path=False)
    info: dict[str, Any] = {
        "ok": False,
        "ffmpeg_path": ffmpeg_path,
        "ffprobe_path": ffprobe_path,
        "ffplay_path": ffplay_path,
        "version": "",
        "has_libx264": False,
        "has_libx265": False,
        "has_aac": False,
        "is_full_build": False,
        "in_user_path": False,
        "needs_upgrade": True,
        "source": "",
    }
    if not ffmpeg_path or not ffprobe_path:
        return info

    ok_ver, ver_out = _probe_exe_output(ffmpeg_path, ["-version"])
    ok_probe, _ = _probe_exe_output(ffprobe_path, ["-version"])
    if not ok_ver or not ok_probe:
        return info

    first_line = next((ln.strip() for ln in ver_out.splitlines() if ln.strip()), "")
    ok_enc, enc_out = _probe_exe_output(ffmpeg_path, ["-hide_banner", "-encoders"])
    has_x264 = ok_enc and ("libx264" in enc_out)
    has_x265 = ok_enc and ("libx265" in enc_out)
    has_aac = ok_enc and (" aac " in enc_out or "\taac" in enc_out or " libfdk_aac" in enc_out or " aac\n" in enc_out)

    ffmpeg_parent = str(Path(ffmpeg_path).resolve().parent)
    in_path = _is_dir_in_windows_user_path(ffmpeg_parent)
    is_full = bool(has_x264 and has_x265)
    is_local_bin = _normalize_win_path_entry(ffmpeg_parent) == _normalize_win_path_entry(str(BIN_DIR))

    info.update({
        "ok": bool(ok_ver and ok_probe and has_x264),
        "version": first_line[:120],
        "has_libx264": has_x264,
        "has_libx265": has_x265,
        "has_aac": has_aac,
        "is_full_build": is_full,
        "in_user_path": in_path,
        "needs_upgrade": not (ok_ver and ok_probe and has_x264 and is_full and in_path),
        "source": "bin" if is_local_bin else ("system_path" if ffmpeg_path else ""),
    })
    return info


def find_tool(name: str, *, refresh_path: bool = True) -> str:
    exe_name = f"{name}.exe" if os.name == "nt" else name
    local_bin = BIN_DIR / exe_name
    if local_bin.is_file() and (os.name == "nt" or _probe_exe_output(str(local_bin), ["-version"], timeout_sec=3.0)[0]):
        return str(local_bin)
    if os.name == "nt":
        found = shutil.which(name)
        if found:
            return found
        if refresh_path:
            refresh_windows_path()
            return shutil.which(name) or ""
        return ""
    # Skip broken PATH entries (for example a non-static ffmpeg missing a shared library).
    seen: set[str] = set()
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        directory = entry or os.curdir
        candidate = Path(directory) / exe_name
        try:
            key = str(candidate.resolve())
        except OSError:
            continue
        if key in seen or not candidate.is_file() or not os.access(candidate, os.X_OK):
            continue
        seen.add(key)
        if _probe_exe_output(str(candidate), ["-version"], timeout_sec=3.0)[0]:
            return str(candidate)
    return ""


REQUIRED_CU12_DLLS = ("cudart64_12.dll", "cublas64_12.dll", "cublasLt64_12.dll")
REQUIRED_CU13_DLLS = ("cudart64_13.dll", "cublasLt64_13.dll")
REQUIRED_CUDA_DLLS = REQUIRED_CU12_DLLS


def discover_nvidia_cuda_bin_dirs() -> list[Path]:
    """Discovers unmodified official NVIDIA CUDA 12/13 runtime directories (pip packages & CUDA Toolkit)."""
    if os.name != "nt":
        return []
    found: list[Path] = []
    seen: set[str] = set()

    def _add(p: Path) -> None:
        if p.is_dir():
            key = str(p.resolve()).lower()
            if key not in seen:
                seen.add(key)
                found.append(p)

    site_roots: list[Path] = []
    try:
        for sp in site.getsitepackages():
            site_roots.append(Path(sp))
    except Exception:
        pass
    try:
        usp = site.getusersitepackages()
        if usp:
            site_roots.append(Path(usp))
    except Exception:
        pass
    for sp in sys.path:
        if sp:
            site_roots.append(Path(sp))

    cfg_models = load_config().get("models_dir", "")
    if cfg_models:
        mp = Path(cfg_models)
        site_roots.extend([
            mp.parent.parent / "python_embeded" / "Lib" / "site-packages",
            mp.parent / "venv" / "Lib" / "site-packages",
        ])

    for root in site_roots:
        for rel in (
            Path("nvidia") / "cu13" / "bin" / "x86_64",
            Path("nvidia") / "cu13" / "bin",
            Path("nvidia") / "cuda_runtime" / "bin",
            Path("nvidia") / "cublas" / "bin",
            Path("torch") / "lib",
        ):
            _add(root / rel)

    cuda_root = Path(r"C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA")
    if cuda_root.is_dir():
        for ver_dir in sorted(list(cuda_root.glob("v13.*")) + list(cuda_root.glob("v12.*")), reverse=True):
            _add(ver_dir / "bin")

    return found


def inject_nvidia_cuda_paths() -> list[Path]:
    """Prepends discovered official CUDA 12 runtime bin dirs to process PATH (zero DLL copying)."""
    dirs = discover_nvidia_cuda_bin_dirs()
    if not dirs:
        return []
    cur_parts = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    cur_norm = {p.rstrip("\\/").lower() for p in cur_parts}
    to_prepend = [str(d) for d in dirs if str(d).rstrip("\\/").lower() not in cur_norm]
    if to_prepend:
        os.environ["PATH"] = os.pathsep.join(to_prepend + cur_parts)
    return dirs


def _infer_required_cuda_major() -> int:
    """Infers whether local bin/ requires CUDA 13 (`cu13`) vs CUDA 12 (`cu12`) via PE import scan first."""
    for bin_cand in (TELA_EXE, BIN_DIR / "tela.dll", BIN_DIR / "h3.dll"):
        if not bin_cand.is_file():
            continue
        try:
            raw = bin_cand.read_bytes().lower()
        except OSError:
            continue
        if b"cudart64_13.dll" in raw or b"cublaslt64_13.dll" in raw:
            return 13
        if b"cudart64_12.dll" in raw or b"cublas64_12.dll" in raw:
            return 12
    if (BIN_DIR / "cudart64_13.dll").is_file() or (BIN_DIR / "cublasLt64_13.dll").is_file():
        return 13
    if (BIN_DIR / "cudart64_12.dll").is_file() or (BIN_DIR / "cublas64_12.dll").is_file():
        return 12
    ver = get_tela_version()
    if ver and tela_version_at_least(ver, (0, 5, 8)):
        return 13
    return 12


def check_cuda_runtime_details() -> dict[str, Any]:
    req_major = _infer_required_cuda_major()
    req_tk = "cu13" if req_major == 13 else "cu12"
    if os.name != "nt":
        return {"ok": True, "missing_dlls": [], "toolkit": req_tk}
    inject_nvidia_cuda_paths()
    path_dirs = [Path(p) for p in os.environ.get("PATH", "").split(os.pathsep) if p]

    def _missing(req_dlls: tuple[str, ...]) -> list[str]:
        miss: list[str] = []
        for dll_name in req_dlls:
            if (BIN_DIR / dll_name).is_file():
                continue
            if any((d / dll_name).is_file() for d in path_dirs):
                continue
            miss.append(dll_name)
        return miss

    req_dlls = REQUIRED_CU13_DLLS if req_major == 13 else REQUIRED_CU12_DLLS
    miss = _missing(req_dlls)
    return {"ok": not miss, "missing_dlls": miss, "toolkit": req_tk}


def check_cublas_installed() -> bool:
    return bool(check_cuda_runtime_details()["ok"])


_GPU_LIST_CACHE_LOCK = threading.Lock()
_GPU_LIST_CACHE: dict[str, Any] = {"ts": 0.0, "cuda_vis": None, "gpus": None}


def _invalidate_gpu_caches() -> None:
    with _DOCTOR_CACHE_LOCK:
        _DOCTOR_CACHE["ts"] = 0.0
        _DOCTOR_CACHE["data"] = None
    with _GPU_LIST_CACHE_LOCK:
        _GPU_LIST_CACHE["ts"] = 0.0
        _GPU_LIST_CACHE["gpus"] = None


def _find_nvidia_smi() -> str:
    smi = shutil.which("nvidia-smi")
    if not smi and os.name == "nt":
        sys32_smi = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "nvidia-smi.exe"
        if sys32_smi.is_file():
            smi = str(sys32_smi)
    return smi or ""


def _parse_compute_cap(raw: str) -> int:
    s = (raw or "").strip()
    if not s:
        return 0
    try:
        if "." in s:
            maj, minor = s.split(".", 1)
            return int(maj) * 10 + int(minor[:1])
        return int(s)
    except Exception:
        return 0


def _win_short_path(path_str: str) -> str:
    """Returns Windows 8.3 ASCII short path when available for legacy ACP CLI binaries."""
    raw = (path_str or "").strip()
    if os.name != "nt" or not raw or raw.isascii():
        return raw
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = ctypes.windll.kernel32.GetShortPathNameW(raw, buf, len(buf))
        if 0 < n < len(buf) and buf.value and buf.value.isascii():
            return buf.value
    except Exception:
        pass
    return raw


def _probe_tela_doctor_json(
    models_dir: str = "",
    device: int = 0,
    *,
    comfyui_fallback: bool = True,
) -> tuple[dict[str, Any] | None, str]:
    if not (TELA_EXE.is_file() and check_cublas_installed()):
        return None, ""
    inject_nvidia_cuda_paths()
    cli_models_dir = _win_short_path(models_dir) if models_dir else ""
    cmd = [str(TELA_EXE), "doctor", "--json", "--device", str(max(0, int(device)))]
    # Passing `--models <dir>` short-circuits discovery to that single root
    # (native/src/core/parse.h), so only pass it when ComfyUI fallback is OFF;
    # otherwise TELA_MODELS keeps the primary root AND enables comfyui fallback.
    if cli_models_dir and not comfyui_fallback:
        cmd += ["--models", cli_models_dir]
    env = dict(os.environ)
    env["NO_COLOR"] = "1"
    env["CUDA_DEVICE_ORDER"] = "PCI_BUS_ID"
    if cli_models_dir:
        env["TELA_MODELS"] = cli_models_dir
    if not comfyui_fallback:
        env["COMFYUI_MODELS"] = "off"
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(BIN_DIR),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=12,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        raw_out = (proc.stdout or "").strip()
        full_raw = raw_out or (proc.stderr or "").strip()
        s_idx = raw_out.find("{")
        e_idx = raw_out.rfind("}")
        if s_idx != -1 and e_idx > s_idx:
            data = json.loads(raw_out[s_idx : e_idx + 1])
            if isinstance(data, dict):
                return data, full_raw
        return None, full_raw
    except Exception as exc:
        return None, f"doctor --json 调用异常: {exc}"


def _query_nvidia_smi_gpus() -> list[dict[str, Any]]:
    smi = _find_nvidia_smi()
    if not smi:
        return []
    try:
        proc = subprocess.run(
            [smi, "--query-gpu=index,name,driver_version,memory.total,memory.free,compute_cap", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=6,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        gpus: list[dict[str, Any]] = []
        for raw_line in (proc.stdout or "").strip().splitlines():
            parts = [x.strip() for x in raw_line.split(",")]
            if len(parts) < 5:
                continue
            try:
                phys_idx = int(parts[0])
            except ValueError:
                phys_idx = len(gpus)
            cc = _parse_compute_cap(parts[5]) if len(parts) >= 6 else 0
            v_tot = round(float(parts[3]) / 1024.0, 1) if parts[3] else 0.0
            v_free = round(float(parts[4]) / 1024.0, 1) if parts[4] else 0.0
            gpus.append({
                "index": len(gpus),
                "physical_index": phys_idx,
                "name": parts[1],
                "driver_version": parts[2],
                "vram_total_gb": v_tot,
                "vram_free_gb": v_free,
                "gpu_cc": cc,
                "cc_supported": _is_gpu_cc_supported(cc, tela_version=get_tela_version()) if 0 < cc < 86 else True,
                "is_blackwell": cc >= 120,
                "recommended_precision": "nvfp4" if cc >= 120 else "int4",
            })
        return gpus
    except Exception:
        return []


def enumerate_nvidia_gpus(force_refresh: bool = False) -> list[dict[str, Any]]:
    """Enumerates all CUDA-visible NVIDIA GPUs aligned to tela `--device N` ordinals."""
    cuda_vis = os.environ.get("CUDA_VISIBLE_DEVICES", "").strip()
    now = time.monotonic()
    if not force_refresh:
        with _GPU_LIST_CACHE_LOCK:
            if (
                _GPU_LIST_CACHE["gpus"] is not None
                and _GPU_LIST_CACHE["cuda_vis"] == cuda_vis
                and (now - _GPU_LIST_CACHE["ts"]) <= 15.0
            ):
                return [dict(g) for g in _GPU_LIST_CACHE["gpus"]]

    smi_gpus = _query_nvidia_smi_gpus()
    drv_ver = smi_gpus[0]["driver_version"] if smi_gpus else ""

    # Respect CUDA_VISIBLE_DEVICES filtering/reordering so ordinal index matches tela `--device N`
    if cuda_vis and smi_gpus:
        tokens = [t.strip() for t in cuda_vis.split(",") if t.strip()]
        if tokens == ["-1"] or tokens == ["NoDevFiles"]:
            visible: list[dict[str, Any]] = []
        elif all(t.isdigit() for t in tokens):
            by_phys = {g["physical_index"]: g for g in smi_gpus}
            visible = []
            for tok in tokens:
                p = int(tok)
                if p in by_phys:
                    rec = dict(by_phys[p])
                    rec["index"] = len(visible)
                    visible.append(rec)
        else:
            visible = smi_gpus[: max(1, len(tokens))]
    else:
        visible = smi_gpus

    # On multi-GPU hosts, reconcile exact CUDA device ordinals & cc via `tela doctor --json --device N`
    if len(visible) > 1 and TELA_EXE.is_file() and check_cublas_installed():
        reconciled: list[dict[str, Any]] = []
        for idx in range(len(visible)):
            data, _ = _probe_tela_doctor_json("", device=idx)
            gpu = (data or {}).get("gpu") or {}
            if gpu.get("ok") is False and not gpu.get("name"):
                continue
            base = dict(visible[idx])
            if gpu.get("name"):
                base["name"] = str(gpu["name"])
            if gpu.get("cc") is not None:
                base["gpu_cc"] = int(gpu["cc"])
            if gpu.get("vram_total_mb"):
                base["vram_total_gb"] = round(float(gpu["vram_total_mb"]) / 1024.0, 1)
            if gpu.get("vram_free_mb"):
                base["vram_free_gb"] = round(float(gpu["vram_free_mb"]) / 1024.0, 1)
            cc = int(base.get("gpu_cc") or 0)
            base["index"] = idx
            base["driver_version"] = base.get("driver_version") or drv_ver
            base["cc_supported"] = _is_gpu_cc_supported(cc, tela_version=get_tela_version()) if 0 < cc < 86 else True
            base["is_blackwell"] = cc >= 120
            base["recommended_precision"] = "nvfp4" if cc >= 120 else "int4"
            reconciled.append(base)
        if reconciled:
            visible = reconciled
    elif not visible and TELA_EXE.is_file() and check_cublas_installed():
        for idx in range(8):
            data, _ = _probe_tela_doctor_json("", device=idx)
            gpu = (data or {}).get("gpu") or {}
            if not gpu.get("name"):
                break
            cc = int(gpu.get("cc") or 0)
            visible.append({
                "index": idx,
                "physical_index": idx,
                "name": str(gpu["name"]),
                "driver_version": drv_ver,
                "vram_total_gb": round(float(gpu.get("vram_total_mb") or 0) / 1024.0, 1),
                "vram_free_gb": round(float(gpu.get("vram_free_mb") or 0) / 1024.0, 1),
                "gpu_cc": cc,
                "cc_supported": _is_gpu_cc_supported(cc, tela_version=get_tela_version()) if 0 < cc < 86 else True,
                "is_blackwell": cc >= 120,
                "recommended_precision": "nvfp4" if cc >= 120 else "int4",
            })

    with _GPU_LIST_CACHE_LOCK:
        _GPU_LIST_CACHE["ts"] = time.monotonic()
        _GPU_LIST_CACHE["cuda_vis"] = cuda_vis
        _GPU_LIST_CACHE["gpus"] = [dict(g) for g in visible]
    return visible


def get_active_gpu_device(cfg: dict[str, Any] | None = None, gpus: list[dict[str, Any]] | None = None) -> int:
    conf = cfg if cfg is not None else load_config()
    try:
        dev = max(0, int(conf.get("gpu_device") or 0))
    except (TypeError, ValueError):
        dev = 0
    if gpus is not None and gpus and dev >= len(gpus):
        dev = 0
    return dev


def _device_cli_flags(doc: dict[str, Any], cfg: dict[str, Any]) -> list[str]:
    dev = int(doc["gpu_device"]) if doc.get("gpu_device") is not None else get_active_gpu_device(cfg)
    cnt = int(doc.get("gpu_count") or 1)
    if dev > 0 or cnt > 1:
        return ["--device", str(max(0, dev))]
    return []


def inspect_nvidia_driver(device: int | None = None) -> dict[str, Any]:
    res: dict[str, Any] = {
        "has_gpu": False,
        "gpu_name": "",
        "driver_version": "",
        "vram_total_gb": 0.0,
        "gpu_count": 0,
        "driver_ok": True,
        "driver_warn": "",
        "message": "待检测",
    }
    if not _find_nvidia_smi():
        res["driver_ok"] = False
        minimum_driver = "572+" if os.name == "nt" else "570+"
        res["message"] = f"未检测到 NVIDIA 显卡驱动（请先安装 NVIDIA 官方驱动 {minimum_driver}）"
        return res
    try:
        gpus = enumerate_nvidia_gpus()
        res["gpu_count"] = len(gpus)
        if gpus:
            idx = get_active_gpu_device(gpus=gpus) if device is None else max(0, min(len(gpus) - 1, int(device)))
            g = gpus[idx]
            res["has_gpu"] = True
            res["gpu_name"] = g["name"]
            res["driver_version"] = g.get("driver_version", "")
            res["vram_total_gb"] = g["vram_total_gb"]
            ver_str = res["driver_version"]
            if ver_str and ver_str.split(".")[0].isdigit():
                major = int(ver_str.split(".")[0])
                if major < 570:
                    res["driver_ok"] = False
                    recommended = "572+" if os.name == "nt" else "570+"
                    res["driver_warn"] = f"当前驱动 {ver_str} 低于 CUDA 12.8 要求，请升级至 NVIDIA {recommended} 驱动"
                    res["message"] = res["driver_warn"]
                elif major < 572 and os.name == "nt":
                    res["driver_ok"] = True
                    res["driver_warn"] = f"当前驱动 {ver_str} 建议升级至 572+ 以获得完整 CUDA 12.8 支持"
                    res["message"] = f"{g['name']} ({g['vram_total_gb']:.0f}GB) · 驱动 {ver_str}"
                else:
                    res["driver_ok"] = True
                    res["message"] = f"{g['name']} ({g['vram_total_gb']:.0f}GB) · 驱动 {ver_str}"
            else:
                res["message"] = f"{g['name']} ({g['vram_total_gb']:.0f}GB)"
    except Exception as exc:
        res["message"] = f"驱动读取提示: {exc}"
    return res


def get_host_memory_info() -> dict[str, float]:
    """Reads real physical RAM AND Windows total/available commit memory (RAM + PageFile)."""
    info = {
        "ram_total_gb": 0.0,
        "ram_avail_gb": 0.0,
        "commit_total_gb": 0.0,
        "commit_avail_gb": 0.0,
        "pagefile_gb": 0.0,
    }
    if os.name == "nt":
        try:
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(stat)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                info["ram_total_gb"] = round(stat.ullTotalPhys / (1024**3), 1)
                info["ram_avail_gb"] = round(stat.ullAvailPhys / (1024**3), 1)
                info["commit_total_gb"] = round(stat.ullTotalPageFile / (1024**3), 1)
                info["commit_avail_gb"] = round(stat.ullAvailPageFile / (1024**3), 1)
                info["pagefile_gb"] = round(max(0.0, (stat.ullTotalPageFile - stat.ullTotalPhys) / (1024**3)), 1)
                return info
        except Exception:
            pass
    else:
        try:
            pages = os.sysconf("SC_PHYS_PAGES")
            page_size = os.sysconf("SC_PAGE_SIZE")
            total = round((pages * page_size) / (1024**3), 1)
            info["ram_total_gb"] = total
            info["commit_total_gb"] = total
        except Exception:
            pass
    return info


def get_host_ram_gb() -> float:
    return get_host_memory_info()["ram_total_gb"]


def compute_vram_budget_flags(
    vram_total_gb: float,
    vram_policy: str,
    explicit_budget: str = "",
    *,
    skip_auto_cap: bool = False,
) -> list[str]:
    """Computes exact --vram-budget, --qkv-chunk and small-VRAM --preload-codecs flags for 6GB~32GB+ GPUs."""
    small_gpu = vram_policy == "low_vram" or (0 < vram_total_gb <= 13.5)
    tail = ["--qkv-chunk", "auto"] + (["--preload-codecs", "off"] if small_gpu else [])
    if explicit_budget:
        return ["--vram-budget", explicit_budget, *tail]
    if skip_auto_cap:
        return tail
    if vram_policy == "low_vram":
        cap = "4600mb" if 0 < vram_total_gb <= 7.0 else "6gb"
        return ["--vram-budget", cap, *tail]
    if vram_total_gb <= 0:
        return tail
    if vram_total_gb <= 7.0:
        return ["--vram-budget", "4600mb", *tail]
    if vram_total_gb <= 9.0:
        return ["--vram-budget", "6gb", *tail]
    if vram_total_gb <= 11.0:
        return ["--vram-budget", "7gb", *tail]
    if vram_total_gb <= 13.5:
        return ["--vram-budget", "9gb", *tail]
    if vram_total_gb <= 17.5:
        return ["--vram-budget", "12gb", *tail]
    return tail


def compute_ram_budget_flags(
    cfg: dict[str, Any] | None = None,
    *,
    ram_budget_supported: bool = True,
    spill_dir_supported: bool = True,
) -> list[str]:
    """Emits --ram-budget / --spill-dir when user configured explicit host RAM limits."""
    if not isinstance(cfg, dict):
        return []
    flags: list[str] = []
    rmode = _normalize_ram_budget_mode(cfg.get("ram_budget_mode"))
    rgb = max(0.0, _safe_float(cfg.get("ram_budget_custom_gb"), 0.0))
    if rmode == "custom" and rgb >= 4.0 and ram_budget_supported:
        if abs(rgb - round(rgb)) < 0.05:
            flags += ["--ram-budget", f"{int(round(rgb))}gb"]
        else:
            mb = max(4096, int((rgb * 1024.0) // 100.0) * 100)
            flags += ["--ram-budget", f"{mb}mb"]
    sdir = str(cfg.get("spill_dir") or "").strip()
    if sdir and spill_dir_supported:
        flags += ["--spill-dir", sdir]
    return flags


def _parse_vram_budget_gb(flag_val: str) -> float:
    s = (flag_val or "").strip().lower()
    if s.endswith("mb"):
        try:
            return round(float(s[:-2]) / 1024.0, 2)
        except ValueError:
            return 0.0
    if s.endswith("gb"):
        try:
            return float(s[:-2])
        except ValueError:
            return 0.0
    return 0.0


def resolve_effective_vram_budget_gb(
    vram_total_gb: float,
    vram_policy: str,
    explicit_budget: str = "",
) -> float:
    """Returns the effective --vram-budget GiB passed to tela.exe (0.0 when uncapped)."""
    flags = compute_vram_budget_flags(vram_total_gb, vram_policy, explicit_budget)
    for idx, tok in enumerate(flags):
        if tok == "--vram-budget" and idx + 1 < len(flags):
            return _parse_vram_budget_gb(flags[idx + 1])
    return 0.0


_DOCTOR_CACHE_LOCK = threading.Lock()
_DOCTOR_CACHE: dict[str, Any] = {"ts": 0.0, "models_dir": "", "device": -1, "data": None}


def get_cached_doctor(models_dir: str = "", max_age: float = 8.0, device: int | None = None) -> dict[str, Any]:
    dev = get_active_gpu_device() if device is None else max(0, int(device))
    now = time.monotonic()
    with _DOCTOR_CACHE_LOCK:
        if (
            _DOCTOR_CACHE["data"] is not None
            and _DOCTOR_CACHE["models_dir"] == models_dir
            and _DOCTOR_CACHE["device"] == dev
            and (now - _DOCTOR_CACHE["ts"]) <= max_age
        ):
            return dict(_DOCTOR_CACHE["data"])
    doc = run_tela_doctor(models_dir, device=dev)
    with _DOCTOR_CACHE_LOCK:
        _DOCTOR_CACHE["ts"] = time.monotonic()
        _DOCTOR_CACHE["models_dir"] = models_dir
        _DOCTOR_CACHE["device"] = dev
        _DOCTOR_CACHE["data"] = dict(doc)
    return doc


def list_windows_drives() -> list[dict[str, Any]]:
    drives: list[dict[str, Any]] = []
    if os.name == "nt":
        for letter in "CDEFGHIJ":
            root = Path(f"{letter}:\\")
            if root.exists():
                try:
                    usage = shutil.disk_usage(str(root))
                    drives.append({
                        "drive": f"{letter}:",
                        "default_dir": f"{letter}:\\Tela_Models",
                        "free_gb": round(usage.free / (1024**3), 1),
                        "total_gb": round(usage.total / (1024**3), 1),
                    })
                except OSError:
                    pass
    else:
        usage = shutil.disk_usage(str(ROOT_DIR))
        drives.append({
            "drive": "/",
            "default_dir": str(ROOT_DIR / "models"),
            "free_gb": round(usage.free / (1024**3), 1),
            "total_gb": round(usage.total / (1024**3), 1),
        })
    return drives


def get_tela_version() -> str:
    if not TELA_EXE.is_file():
        return ""
    try:
        proc = subprocess.run(
            [str(TELA_EXE), "--version"],
            cwd=str(BIN_DIR),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        out = (proc.stdout or proc.stderr or "").strip()
        m = re.search(r"tela\s+([0-9]+\.[0-9]+\.[0-9]+[^\s]*)", out, re.I)
        return m.group(1) if m else out[:40]
    except Exception:
        return ""


def parse_semver(ver: str) -> tuple[int, int, int] | None:
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", ver or "")
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def tela_version_at_least(ver: str, min_ver: tuple[int, int, int]) -> bool:
    """Returns True when ver is unknown/absent (preserves unit-test mocks) or >= min_ver."""
    parsed = parse_semver(ver)
    return True if parsed is None else parsed >= min_ver


def _is_gpu_cc_supported(
    cc: int,
    *,
    tela_version: str = "",
    tela_caps: dict[str, Any] | None = None,
) -> bool:
    if cc <= 0 or cc >= 86:
        return True
    if cc >= 75:
        if isinstance(tela_caps, dict) and "turing_sm75" in tela_caps:
            return bool(tela_caps["turing_sm75"])
        return tela_version_at_least(tela_version, (0, 5, 20))
    if cc >= 70:
        # Volta support depends on a self-compiled sm_70 build; the UI advisory says so.
        return tela_version_at_least(tela_version, (0, 5, 20))
    return False


_CLI_CAPS_CACHE_LOCK = threading.Lock()
_CLI_CAPS_CACHE: dict[str, Any] = {"sig": None, "caps": None}


def _probe_tela_cli_capabilities() -> dict[str, bool]:
    """Detects live CLI flags supported by local tela.exe (works even on dev/unreleased semver tags)."""
    defaults = {
        "upscaler": False,
        "ram_budget": False,
        "spill_dir": False,
        "res_2s": False,
        "swiglu_quant": False,
        "audio_window": False,
        "relayvsr_x4": False,
        "latent_upscaler": False,
        "selflift": False,
        "controlnet": False,
        "dial": False,
        "ref_match_max": False,
        "ref_prompt_only": False,
        "spark_reblock_reuse": False,
    }
    if not TELA_EXE.is_file():
        return defaults
    try:
        st = TELA_EXE.stat()
        sig = (st.st_mtime_ns, st.st_size)
    except OSError:
        return defaults
    with _CLI_CAPS_CACHE_LOCK:
        if _CLI_CAPS_CACHE["sig"] == sig and isinstance(_CLI_CAPS_CACHE["caps"], dict):
            return dict(_CLI_CAPS_CACHE["caps"])
    if not check_cublas_installed():
        return defaults
    inject_nvidia_cuda_paths()
    try:
        proc = subprocess.run(
            [str(TELA_EXE), "render", "--help"],
            cwd=str(BIN_DIR),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        help_txt = ((proc.stdout or "") + "\n" + (proc.stderr or "")).lower()
    except Exception:
        return defaults
    caps = {
        "upscaler": "--upscaler" in help_txt,
        "ram_budget": "--ram-budget" in help_txt,
        "spill_dir": "--spill-dir" in help_txt,
        "res_2s": "res_2s" in help_txt,
        "swiglu_quant": "--swiglu-quant" in help_txt,
        "audio_window": "<start>-<end>" in help_txt or "start-end" in help_txt,
        "relayvsr_x4": "relayvsr-x4" in help_txt,
        "latent_upscaler": "--latent-upscaler" in help_txt,
        "selflift": "--stop-after-step" in help_txt and "--resume-step" in help_txt,
        "controlnet": "--controlnet" in help_txt,
        "dial": "--dial" in help_txt,
        "ref_match_max": ":max" in help_txt,
        "ref_prompt_only": ":prompt" in help_txt,
        "spark_reblock_reuse": "--spark-reblock-reuse" in help_txt,
    }
    with _CLI_CAPS_CACHE_LOCK:
        _CLI_CAPS_CACHE["sig"] = sig
        _CLI_CAPS_CACHE["caps"] = dict(caps)
    return caps


def compute_tela_capabilities(ver: str, *, probe_cli: bool = False) -> dict[str, Any]:
    parsed = parse_semver(ver)
    rec = parse_semver(RECOMMENDED_TELA_VERSION) or (0, 5, 1)
    best = parse_semver(BEST_TELA_VERSION) or rec
    cli_caps = _probe_tela_cli_capabilities() if probe_cli else {
        "upscaler": False,
        "ram_budget": False,
        "spill_dir": False,
        "res_2s": False,
        "swiglu_quant": False,
        "audio_window": False,
        "relayvsr_x4": False,
        "latent_upscaler": False,
        "selflift": False,
        "controlnet": False,
        "dial": False,
        "ref_match_max": False,
        "ref_prompt_only": False,
        "spark_reblock_reuse": False,
    }
    # Semver >= 0.5.19 / >= 0.5.20 implies upstream release features (unless explicit binary probe says otherwise)
    ver_0519 = parsed is None or parsed >= (0, 5, 19) or ("dev" in (ver or "").lower() and parsed >= (0, 5, 18))
    ver_0520 = parsed is None or parsed >= (0, 5, 20) or ("dev" in (ver or "").lower() and parsed >= (0, 5, 19))
    return {
        "ref_cache": tela_version_at_least(ver, (0, 4, 9)),
        "attn_fp4": tela_version_at_least(ver, (0, 4, 11)),
        "vae_bf16": tela_version_at_least(ver, (0, 4, 16)),
        "viggle_remake": tela_version_at_least(ver, (0, 4, 19)),
        "text_4bit": tela_version_at_least(ver, (0, 4, 22)),
        "window_warmup": tela_version_at_least(ver, (0, 4, 23)),
        "gpu_limit": tela_version_at_least(ver, (0, 4, 25)),
        "multi_video_ref": tela_version_at_least(ver, (0, 5, 0)),
        "inpaint": tela_version_at_least(ver, (0, 5, 0)),
        "refmod": tela_version_at_least(ver, (0, 5, 0)),
        "shots_batch": tela_version_at_least(ver, (0, 5, 0)),
        "comfyui_multi_root": tela_version_at_least(ver, (0, 5, 0)),
        "doctor_abi_v4": tela_version_at_least(ver, (0, 5, 1)),
        "res_multistep": tela_version_at_least(ver, (0, 5, 3)),
        "multistep_samplers": tela_version_at_least(ver, (0, 5, 5)),
        "multi_audio_ref": tela_version_at_least(ver, (0, 5, 5)),
        "multi_video_window": tela_version_at_least(ver, (0, 5, 5)),
        "pins_none": tela_version_at_least(ver, (0, 5, 5)),
        "window_ref_scope": tela_version_at_least(ver, (0, 5, 5)),
        "anyflow2": tela_version_at_least(ver, (0, 5, 6)),
        "sub4gb_vram": tela_version_at_least(ver, (0, 5, 7)),
        "doctor_abi_v5": tela_version_at_least(ver, (0, 5, 8)),
        "text_nvfp4_ampere": tela_version_at_least(ver, (0, 5, 11)),
        "shot_ref_with_frames": tela_version_at_least(ver, (0, 5, 13)),
        "vae_audio_auto": tela_version_at_least(ver, (0, 5, 18)),
        "upscaler": bool(cli_caps["upscaler"] or ver_0519),
        "ram_budget": bool(cli_caps["ram_budget"] or ver_0519),
        "spill_dir": bool(cli_caps["spill_dir"] or ver_0519),
        "res_2s": bool(cli_caps["res_2s"] or ver_0519),
        "swiglu_quant": bool(cli_caps["swiglu_quant"] or ver_0519),
        "audio_window": bool(cli_caps["audio_window"] or ver_0519),
        "relayvsr_x4": bool(cli_caps["relayvsr_x4"] or ver_0520),
        "latent_upscaler": bool(cli_caps["latent_upscaler"] or ver_0520),
        "selflift": bool(cli_caps["selflift"] or ver_0520),
        "controlnet": bool(cli_caps["controlnet"] or ver_0520),
        "dial": bool(cli_caps["dial"] or ver_0520),
        "ref_match_max": bool(cli_caps["ref_match_max"] or ver_0520),
        "ref_prompt_only": bool(cli_caps["ref_prompt_only"] or ver_0520),
        "spark_reblock_reuse": bool(cli_caps["spark_reblock_reuse"] or ver_0520),
        "turing_sm75": bool(ver_0520),
        "shots_upscaler_fixed": bool(ver_0520),
        "recommended_version": RECOMMENDED_TELA_VERSION,
        "best_version": BEST_TELA_VERSION,
        "needs_upgrade": parsed is not None and parsed < rec,
        "recommend_upgrade_best": parsed is not None and parsed < best,
    }


def run_tela_doctor(models_dir: str = "", device: int | None = None) -> dict[str, Any]:
    """Runs `tela doctor --json --device N` for the selected GPU and merges real Windows physical + commit memory stats."""
    mem = get_host_memory_info()
    gpus = enumerate_nvidia_gpus()
    dev = get_active_gpu_device(gpus=gpus) if device is None else max(0, int(device))
    if gpus and dev >= len(gpus):
        dev = 0
    cuda_vis = os.environ.get("CUDA_VISIBLE_DEVICES", "").strip()
    tela_ver = get_tela_version()
    info: dict[str, Any] = {
        "tela_exists": TELA_EXE.is_file(),
        "tela_path": str(TELA_EXE),
        "tela_version": tela_ver,
        "tela_caps": compute_tela_capabilities(tela_ver, probe_cli=True),
        "abi_version": 0,
        "cuda_toolkit": "",
        "l2_hints": False,
        "codec_gazer": None,
        "models_roots": [],
        "models_write_dir": models_dir or "",
        "doctor_checkpoints": [],
        "gpu_device": dev,
        "gpu_count": len(gpus),
        "cuda_visible_devices": cuda_vis,
        "gpu_name": "未检测到 NVIDIA GPU",
        "gpu_cc": 0,
        "gpu_support": "unknown",
        "gpu_unified": False,
        "cc_supported": True,
        "is_blackwell": False,
        "recommended_precision": "int4",
        "vram_total_gb": 0.0,
        "vram_free_gb": 0.0,
        "cuda_driver_version": 0,
        "cuda_runtime_version": 0,
        "max_resident_blocks": {},
        "ram_total_gb": mem["ram_total_gb"],
        "ram_avail_gb": mem["ram_avail_gb"],
        "commit_total_gb": mem["commit_total_gb"],
        "commit_avail_gb": mem["commit_avail_gb"],
        "pagefile_gb": mem["pagefile_gb"],
        "host_os": "windows" if os.name == "nt" else "linux",
        "host_pin_free_gb": 0.0,
        "host_allow_pin": True,
        "host_ram_budget_gb": 0.0,
        "host_env_overrides": {},
        "presets": [],
        "spill_dir": "",
        "spill_writable": True,
        "spill_free_gb": 0.0,
        "cache_subdirs": [],
        "vram_tier": "mid",
        "raw_output": "",
    }
    if gpus and dev < len(gpus):
        sel = gpus[dev]
        info["gpu_name"] = sel["name"]
        info["vram_total_gb"] = sel["vram_total_gb"]
        info["vram_free_gb"] = sel["vram_free_gb"]
        info["gpu_cc"] = sel["gpu_cc"]

    comfy_fb = True
    if CONFIG_FILE.is_file():
        try:
            saved_cfg = json.loads(_read_text_utf8_or_gbk(CONFIG_FILE))
            if isinstance(saved_cfg, dict):
                comfy_fb = bool(saved_cfg.get("comfyui_fallback", True))
        except Exception:
            pass
    data, raw_out = _probe_tela_doctor_json(models_dir, device=dev, comfyui_fallback=comfy_fb)
    if raw_out:
        info["raw_output"] = raw_out
    if data:
        if data.get("abi_version") is not None:
            info["abi_version"] = int(data["abi_version"])
        build = data.get("build") or {}
        if isinstance(build, dict):
            if build.get("cuda_toolkit"):
                info["cuda_toolkit"] = str(build["cuda_toolkit"])
            if "l2_hints" in build:
                info["l2_hints"] = bool(build.get("l2_hints"))
        gpu = data.get("gpu") or {}
        host = data.get("host") or {}
        media = data.get("media") or {}
        models_block = data.get("models") or {}
        if isinstance(models_block, dict):
            if isinstance(models_block.get("roots"), list):
                info["models_roots"] = models_block["roots"]
            if models_block.get("write_dir"):
                info["models_write_dir"] = str(models_block["write_dir"])
            if isinstance(models_block.get("checkpoints"), list):
                info["doctor_checkpoints"] = models_block["checkpoints"]
        if "codec_gazer" in media:
            info["codec_gazer"] = bool(media.get("codec_gazer"))
        if gpu.get("name"):
            info["gpu_name"] = str(gpu["name"])
        if gpu.get("cc") is not None:
            info["gpu_cc"] = int(gpu["cc"])
        if gpu.get("support"):
            info["gpu_support"] = str(gpu["support"])
        if "unified" in gpu:
            info["gpu_unified"] = bool(gpu.get("unified"))
        if gpu.get("vram_total_mb"):
            info["vram_total_gb"] = round(float(gpu["vram_total_mb"]) / 1024.0, 1)
        if gpu.get("vram_free_mb"):
            info["vram_free_gb"] = round(float(gpu["vram_free_mb"]) / 1024.0, 1)
        if gpu.get("driver_version"):
            info["cuda_driver_version"] = int(gpu["driver_version"])
        if gpu.get("runtime_version"):
            info["cuda_runtime_version"] = int(gpu["runtime_version"])
        if isinstance(gpu.get("max_resident_blocks"), dict):
            info["max_resident_blocks"] = gpu["max_resident_blocks"]
        if host.get("ram_total_mb") and info["ram_total_gb"] <= 0:
            info["ram_total_gb"] = round(float(host["ram_total_mb"]) / 1024.0, 1)
        if host.get("ram_avail_mb") and info["ram_avail_gb"] <= 0:
            info["ram_avail_gb"] = round(float(host["ram_avail_mb"]) / 1024.0, 1)
        if host.get("os"):
            info["host_os"] = str(host["os"])
        if host.get("pin_free_bytes") is not None:
            info["host_pin_free_gb"] = round(float(host["pin_free_bytes"]) / (1024.0**3), 1)
        if "allow_pin" in host:
            info["host_allow_pin"] = bool(host.get("allow_pin"))
        if host.get("ram_budget_bytes") is not None:
            info["host_ram_budget_gb"] = round(float(host["ram_budget_bytes"]) / (1024.0**3), 1)
        if isinstance(host.get("env"), dict):
            info["host_env_overrides"] = dict(host["env"])
        assets_block = data.get("assets") or {}
        if isinstance(assets_block, dict) and isinstance(assets_block.get("presets"), list):
            info["presets"] = [str(x) for x in assets_block["presets"] if str(x).strip()]
        spill_block = data.get("spill") or {}
        if isinstance(spill_block, dict):
            if spill_block.get("dir"):
                info["spill_dir"] = str(spill_block["dir"])
            if "writable" in spill_block:
                info["spill_writable"] = bool(spill_block.get("writable"))
            if spill_block.get("free_bytes") is not None:
                info["spill_free_gb"] = round(float(spill_block["free_bytes"]) / (1024.0**3), 1)
        cache_block = data.get("cache") or {}
        if isinstance(cache_block, dict) and isinstance(cache_block.get("subdirs"), list):
            info["cache_subdirs"] = list(cache_block["subdirs"])

    cc = info["gpu_cc"]
    info["cc_supported"] = _is_gpu_cc_supported(cc, tela_version=tela_ver, tela_caps=info["tela_caps"])
    info["is_blackwell"] = cc >= 120
    info["recommended_precision"] = "nvfp4" if cc >= 120 else "int4"

    total_vram = info["vram_total_gb"]
    if total_vram >= 20.0:
        info["vram_tier"] = "high"
    elif total_vram >= 11.5:
        info["vram_tier"] = "mid"
    elif total_vram > 0:
        info["vram_tier"] = "low"
    with _DOCTOR_CACHE_LOCK:
        _DOCTOR_CACHE["ts"] = time.monotonic()
        _DOCTOR_CACHE["models_dir"] = models_dir
        _DOCTOR_CACHE["device"] = dev
        _DOCTOR_CACHE["data"] = dict(info)
    return info


# ==============================================================================
# Global Task Runner & Live Log Broadcaster (Single GPU Serial Queue)
# ==============================================================================
DEBUG_LOG_FILE = OUTPUT_DIR / "latest_debug.log"


def fmt_elapsed(sec: float) -> str:
    """Formats elapsed duration in seconds cleanly (e.g. 48.2 秒 / 5 分 12 秒 / 1 小时 04 分)."""
    try:
        sec = max(0.0, float(sec))
    except (TypeError, ValueError):
        return "-"
    if sec < 60:
        return f"{sec:.1f} 秒"
    total = int(round(sec))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h} 小时 {m:02d} 分"
    return f"{m} 分 {s:02d} 秒"


class TelaHudParser:
    """Stateful virtual-screen ANSI HUD parser for sfumato-ai/tela `--preview on`.

    Handles full-frame redraws (`\\x1b[NA\\r` + N lines), in-place single-row patches
    (`\\x1b[NA\\r<row>\\x1b[NB\\r` emitted by tela v0.4.x preview.cpp), Windows CRLF
    (`\\r\\n`) vs Unix LF (`\\n`) line endings, cursor hide/show delimiters
    (`\\x1b[?25l` / `\\x1b[?25h`), and pre-HUD single-line status updates (`\\r...\\x1b[K`),
    without swallowing normal log lines or wiping HUD rows.
    """

    def __init__(
        self,
        on_hud: Any,
        on_status: Any,
        on_log: Any,
        *,
        emit_interval: float = 0.08,
    ) -> None:
        self.on_hud = on_hud
        self.on_status = on_status
        self.on_log = on_log
        self.emit_interval = emit_interval
        self.in_hud = False
        self.rows: list[str] = []
        self.cursor = 0
        self.buf = ""
        self.last_emit = 0.0
        self._dirty = False
        self._cr_wrote_row = False
        self._pending_cr_log = ""

    def _write_row(self, row: str, *, advance: bool) -> None:
        if self.cursor < 0:
            self.cursor = 0
        while len(self.rows) < self.cursor:
            self.rows.append("")
        if self.cursor < len(self.rows):
            self.rows[self.cursor] = row
        else:
            self.rows.append(row)
        if advance:
            self.cursor += 1
        self._dirty = True

    def _maybe_emit(self, *, force: bool = False) -> None:
        if not self._dirty or not self.rows:
            return
        now = time.monotonic()
        if force or self.cursor >= len(self.rows) or (now - self.last_emit) >= self.emit_interval:
            self.on_hud(list(self.rows))
            self.last_emit = now
            self._dirty = False

    def _enter_hud(self) -> None:
        self.in_hud = True
        self.rows = []
        self.cursor = 0
        self._dirty = False
        self._cr_wrote_row = False
        self._pending_cr_log = ""
        self.on_status("")

    def _exit_hud(self) -> None:
        self._maybe_emit(force=True)
        self.in_hud = False
        self._cr_wrote_row = False
        self.on_status("")

    def feed_char(self, ch: str) -> None:
        if ch == "\n":
            line = self.buf
            self.buf = ""
            pending_log = self._pending_cr_log
            self._pending_cr_log = ""
            cr_wrote = self._cr_wrote_row
            self._cr_wrote_row = False

            if HUD_HIDE_CURSOR in line:
                self._enter_hud()
                line = line.replace(HUD_HIDE_CURSOR, "")
                cr_wrote = False
            m_up = HUD_UP_RE.search(line)
            if m_up:
                if not self.in_hud:
                    self.in_hud = True
                    self.on_status("")
                self.cursor = max(0, self.cursor - int(m_up.group(1)))
                line = HUD_UP_RE.sub("", line).lstrip("\r")
                cr_wrote = False
                if not line:
                    return
            has_show = HUD_SHOW_CURSOR in line
            if has_show:
                line = line.replace(HUD_SHOW_CURSOR, "")
            if self.in_hud:
                row = line.replace(HUD_EL, "").rstrip("\r")
                if cr_wrote and not row:
                    # Windows CRLF (`<row>\r\n`): `\r` already wrote this row; `\n` only advances cursor
                    self.cursor += 1
                elif row or not has_show:
                    self._write_row(row, advance=True)
                self._maybe_emit(force=has_show)
            else:
                if not line and pending_log:
                    line = pending_log
                clean_chunk = line.replace(HUD_EL, "").rstrip("\r")
                if clean_chunk.strip():
                    self.on_log(clean_chunk, preserve_ansi=True)
            if has_show:
                self._exit_hud()
            return

        if ch == "\r":
            seg = self.buf
            self.buf = ""
            self._cr_wrote_row = False
            self._pending_cr_log = ""
            if HUD_HIDE_CURSOR in seg:
                self._enter_hud()
                seg = seg.replace(HUD_HIDE_CURSOR, "")
            has_show = HUD_SHOW_CURSOR in seg
            if has_show:
                seg = seg.replace(HUD_SHOW_CURSOR, "")

            # In-place single-row patch: \x1b[NA\r<content>\x1b[NB\r
            m_up = HUD_UP_RE.search(seg)
            m_down = HUD_DOWN_RE.search(seg)
            if m_up and not m_down:
                if not self.in_hud:
                    self.in_hud = True
                    self.on_status("")
                self.cursor = max(0, self.cursor - int(m_up.group(1)))
                rest = HUD_UP_RE.sub("", seg).replace(HUD_EL, "")
                if rest:
                    self._write_row(rest, advance=False)
                    self._cr_wrote_row = True
                    self._maybe_emit(force=True)
            elif m_down and self.in_hud:
                if m_up:
                    self.cursor = max(0, self.cursor - int(m_up.group(1)))
                    seg = HUD_UP_RE.sub("", seg)
                    m_down = HUD_DOWN_RE.search(seg)
                before = seg[: m_down.start()] if m_down else seg
                row = before.replace(HUD_EL, "")
                if row:
                    self._write_row(row, advance=False)
                if m_down:
                    self.cursor = min(len(self.rows), self.cursor + int(m_down.group(1)))
                self._maybe_emit(force=True)
            elif self.in_hud:
                has_el = HUD_EL in seg
                row = seg.replace(HUD_EL, "")
                if row or has_el:
                    self._write_row(row, advance=False)
                    self._cr_wrote_row = True
                    self._maybe_emit(force=False)
            elif HUD_EL in seg:
                status_txt = seg.replace(HUD_EL, "")
                self.on_status(status_txt if status_txt.strip() else "")
            elif seg.strip():
                # Defer non-HUD text before `\r`: if followed by `\n` (Windows CRLF), emit as normal log
                self._pending_cr_log = seg

            if has_show:
                self._exit_hud()
            return

        # Any regular character cancels a pending CRLF continuation
        self._cr_wrote_row = False
        self._pending_cr_log = ""
        self.buf += ch
        if self.buf.endswith(HUD_HIDE_CURSOR):
            self.buf = self.buf[: -len(HUD_HIDE_CURSOR)]
            self._enter_hud()
        elif self.buf.endswith(HUD_SHOW_CURSOR):
            prefix = self.buf[: -len(HUD_SHOW_CURSOR)].replace(HUD_EL, "")
            self.buf = ""
            if self.in_hud and prefix:
                self._write_row(prefix, advance=True)
            self._exit_hud()
        elif not self.in_hud and self.buf.endswith(HUD_EL):
            status_txt = self.buf[: -len(HUD_EL)]
            self.on_status(status_txt if status_txt.strip() else "")
            self.buf = ""

    def feed(self, text: str) -> None:
        for ch in text:
            self.feed_char(ch)

    def flush(self) -> None:
        rem = self.buf or self._pending_cr_log
        self.buf = ""
        self._pending_cr_log = ""
        self._cr_wrote_row = False
        if rem.strip():
            if self.in_hud:
                self._write_row(rem.replace(HUD_EL, ""), advance=True)
            else:
                self.on_log(rem.replace(HUD_EL, ""), preserve_ansi=True)
        self._maybe_emit(force=True)


_HUD_MILESTONE_RE = re.compile(
    r"\b(step\s+\d+/\d+|done\s+\d+/\d+|encode|decode|calibrate|loading)\b",
    re.IGNORECASE,
)


class TaskManager:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.running = False
        self.task_type = ""
        self.title = ""
        self.progress_text = ""
        self.last_result: dict[str, Any] | None = None
        self.download_items: list[dict[str, str]] = []
        self.last_error: str = ""
        self.started_at: float = 0.0
        self.elapsed_sec: float = 0.0
        self.proc: subprocess.Popen[str] | None = None
        self.cancel_flag = False
        self.history: deque[str] = deque(maxlen=2000)
        self.hud_lines: list[str] = []
        self.hud_status: str = ""
        self._last_hud_milestone: str = ""
        self.subscribers: list[queue.Queue[dict[str, Any]]] = []

    def _record_hud_milestone(self, plain: str) -> None:
        cleaned = " ".join((plain or "").split())
        if not cleaned:
            return
        m = _HUD_MILESTONE_RE.search(cleaned)
        if not m:
            return
        key = m.group(1).lower()
        if key != self._last_hud_milestone:
            self._last_hud_milestone = key
            self.log(f"[Tela] {cleaned[:160]}")

    def _broadcast(self, payload: dict[str, Any]) -> None:
        for q in list(self.subscribers):
            try:
                q.put_nowait(payload)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(payload)
                except Exception:
                    pass

    def update_hud(self, lines: list[str]) -> None:
        self.hud_lines = list(lines)
        for raw_ln in lines:
            plain = ANSI_RE.sub("", raw_ln).replace("▀", "").strip()
            if plain and _HUD_MILESTONE_RE.search(plain):
                self.progress_text = plain[:140]
                QUEUE_CTRL.update_active_progress(self.progress_text)
                self._record_hud_milestone(plain)
                break
        self._broadcast({"hud_lines": self.hud_lines})

    def update_hud_status(self, raw_line: str) -> None:
        self.hud_status = raw_line
        plain = ANSI_RE.sub("", raw_line).strip()
        if plain:
            self.progress_text = plain[:140]
            QUEUE_CTRL.update_active_progress(self.progress_text)
            self._record_hud_milestone(plain)
        self._broadcast({"hud_status": self.hud_status})

    def _append_log_line(self, line: str, preserve_ansi: bool = False, raw_msg: str = "") -> None:
        with self.lock:
            self.history.append(line)
        try:
            with open(DEBUG_LOG_FILE, "a", encoding="utf-8") as lf:
                lf.write(line + "\n")
        except OSError:
            pass
        payload: dict[str, Any] = {"line": line}
        if preserve_ansi and "\x1b[" in raw_msg:
            prefix = line[: len(line) - len(ANSI_RE.sub("", raw_msg).rstrip("\r\n"))]
            payload["ansi"] = f"{prefix}{raw_msg.rstrip(chr(13) + chr(10))}"
        self._broadcast(payload)

    def log(self, msg: str, is_progress_cr: bool = False, preserve_ansi: bool = False) -> None:
        clean = ANSI_RE.sub("", msg).rstrip("\r\n")
        if not clean.strip():
            return
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        prefix = f"[{ts}] [进度] " if is_progress_cr else f"[{ts}] "
        line = f"{prefix}{clean}"
        self.progress_text = clean[:140]
        QUEUE_CTRL.update_active_progress(self.progress_text)
        self._append_log_line(line, preserve_ansi=preserve_ansi, raw_msg=msg)
        low = clean.lower()
        if "context windowing enabled" in low:
            self._append_log_line(
                f"{prefix}⚠ 提示：tela 引擎因显存预算上限自动切分了时间窗，建议提高显存预设、减少参考图或降低分辨率，或用 || 分段写作避免重复。"
            )
        elif "using the full prompt for all" in low or "last beat will repeat" in low:
            self._append_log_line(
                f"{prefix}⚠ 提示：当前时间窗数多于 || 提示词段数，多出窗口将复用原提示词；长视频建议用 || 拆分各段剧情。"
            )

    def _begin_task_runtime(self, task_type: str, title: str, *, preserve_debug_log: bool = False) -> None:
        with self.lock:
            self.running = True
            self.task_type = task_type
            self.title = title
            self.progress_text = "正在启动..."
            self.last_error = ""
            self.last_result = None
            self.download_items = []
            self.started_at = time.monotonic()
            self.elapsed_sec = 0.0
            self.cancel_flag = False
            self.history.clear()
            self.hud_lines = []
            self.hud_status = ""
            self._last_hud_milestone = ""
            self._broadcast({"clear_hud": True})
            try:
                header = f"=== Tela Studio v{STUDIO_VERSION} Debug Log ({datetime.datetime.now().isoformat()}) ===\n"
                if preserve_debug_log and DEBUG_LOG_FILE.is_file():
                    with open(DEBUG_LOG_FILE, "a", encoding="utf-8") as lf:
                        lf.write(f"\n=== Queue Task: {title} ({datetime.datetime.now().isoformat()}) ===\n")
                else:
                    DEBUG_LOG_FILE.write_text(header, encoding="utf-8")
            except OSError:
                pass

    def run_queued_render(self, item: dict[str, Any]) -> dict[str, Any]:
        """Execute one queued creative render task synchronously inside BatchQueueController's pump thread."""
        title = str(item.get("title") or "渲染任务")
        kind = str(item.get("kind") or "generate")
        target_fn = item.get("_fn")
        target_args = item.get("_args") or ()
        self._begin_task_runtime("generate", title, preserve_debug_log=bool(item.get("_pump_continuing")))
        self._broadcast({"queue_event": "start", "task_id": item.get("id", ""), "title": title})
        self.log(f"▶ 开始任务：{title} (类型={kind})")
        self.log(f"[调试信息] Python={sys.executable} | 工作目录={ROOT_DIR}")
        status = "done"
        try:
            res = target_fn(*target_args)
            if self.cancel_flag:
                status = "canceled"
                self.last_error = "任务已手动取消"
                self.log("⏹ 任务已由用户手动取消。")
            else:
                self.last_result = res or {"ok": True}
                self.log(f"✅ 任务完成：{title}")
        except RuntimeError as exc:
            status = "canceled" if self.cancel_flag else "failed"
            self.last_error = "任务已手动取消" if self.cancel_flag else str(exc)
            self.log(f"❌ 任务未完成：{self.last_error}")
        except Exception as exc:
            status = "canceled" if self.cancel_flag else "failed"
            self.last_error = "任务已手动取消" if self.cancel_flag else str(exc)
            self.log(f"❌ 程序内部异常：{self.last_error}")
            for tb_line in traceback.format_exc().splitlines():
                if tb_line.strip():
                    self.log(f"  [Traceback] {tb_line}")
        finally:
            with self.lock:
                self.proc = None
                self.running = False
                if self.started_at:
                    self.elapsed_sec = round(time.monotonic() - self.started_at, 1)
                elapsed_text = fmt_elapsed(self.elapsed_sec)
                if self.last_error:
                    self.progress_text = f"总耗时 {elapsed_text} · 已中止"
                else:
                    self.progress_text = f"总耗时 {elapsed_text}"
        return {
            "status": status,
            "result": self.last_result,
            "error": self.last_error,
            "elapsed_sec": self.elapsed_sec,
            "elapsed_text": fmt_elapsed(self.elapsed_sec),
            "progress_text": self.progress_text,
        }

    def start_task(self, task_type: str, title: str, target_fn, *args) -> None:
        """Exclusive entry point for system maintenance tasks (env_fix / download / quantize / update)."""
        try:
            QUEUE_CTRL.acquire_system_task(title)
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        with self.lock:
            if self.running:
                QUEUE_CTRL.release_system_task()
                raise HTTPException(status_code=409, detail=f"当前正在执行任务：{self.title}，请等待完成或先点击停止。")
        self._begin_task_runtime(task_type, title)

        def wrapper() -> None:
            self.log(f"▶ 开始任务：{title} (类型={task_type})")
            self.log(f"[调试信息] Python={sys.executable} | 工作目录={ROOT_DIR}")
            try:
                res = target_fn(*args)
                if self.cancel_flag:
                    self.last_error = "任务已手动取消"
                    self.log("⏹ 任务已由用户手动取消。")
                else:
                    self.last_result = res or {"ok": True}
                    self.log(f"✅ 任务完成：{title}")
            except RuntimeError as exc:
                if self.cancel_flag:
                    self.last_error = "任务已手动取消"
                    self.log("⏹ 任务已由用户手动取消。")
                else:
                    self.last_error = str(exc)
                    self.log(f"❌ 任务未完成：{exc}")
            except Exception as exc:
                if self.cancel_flag:
                    self.last_error = "任务已手动取消"
                    self.log("⏹ 任务已由用户手动取消。")
                else:
                    self.last_error = str(exc)
                    self.log(f"❌ 程序内部异常：{exc}")
                    for tb_line in traceback.format_exc().splitlines():
                        if tb_line.strip():
                            self.log(f"  [Traceback] {tb_line}")
            finally:
                with self.lock:
                    self.proc = None
                    for item in self.download_items:
                        if item["state"] in ("downloading", "verifying"):
                            item["state"] = "cancelled" if self.cancel_flag else "failed"
                    self.running = False
                    if self.started_at:
                        self.elapsed_sec = round(time.monotonic() - self.started_at, 1)
                    if self.last_error:
                        self.progress_text = f"总耗时 {fmt_elapsed(self.elapsed_sec)} · 已中止"
                    else:
                        self.progress_text = f"总耗时 {fmt_elapsed(self.elapsed_sec)}"
                QUEUE_CTRL.release_system_task()

        threading.Thread(target=wrapper, daemon=True).start()

    def set_download_item(self, model_id: str, **fields: str) -> None:
        with self.lock:
            for item in self.download_items:
                if item["id"] == model_id:
                    item.update(fields)
                    break

    def download_snapshot(self) -> list[dict[str, str]]:
        with self.lock:
            return [dict(item) for item in self.download_items]

    def run_cmd(
        self,
        cmd: list[str],
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
        capture_tela_hud: bool = False,
    ) -> int:
        if self.cancel_flag:
            raise RuntimeError("任务已取消")
        work_cwd = cwd or BIN_DIR
        cmd_display = " ".join(f'"{c}"' if (" " in c and not c.startswith('"')) else c for c in cmd)
        self.log(f"[CMD] {cmd_display}")
        if env:
            env_summary = ", ".join(f"{k}={v}" for k, v in env.items() if v != "")
            if env_summary:
                self.log(f"[ENV] {env_summary}")

        inject_nvidia_cuda_paths()
        merged_env = dict(os.environ)
        merged_env["PYTHONUNBUFFERED"] = "1"
        merged_env["PYTHONUTF8"] = "1"
        merged_env["PYTHONIOENCODING"] = "utf-8"
        merged_env["NO_COLOR"] = "1"
        merged_env["PIP_PROGRESS_BAR"] = "on"
        merged_env["TQDM_MININTERVAL"] = "1.0"
        if env:
            for k, v in env.items():
                if v == "":
                    merged_env.pop(k, None)
                else:
                    merged_env[k] = v

        exec_cmd, staged_files = _stage_tela_cmd_for_windows(cmd)
        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        try:
            if capture_tela_hud:
                proc = subprocess.Popen(
                    exec_cmd,
                    cwd=str(work_cwd),
                    env=merged_env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    bufsize=0,
                    creationflags=creationflags,
                )
                assert proc.stdout is not None
                stream = io.TextIOWrapper(proc.stdout, encoding="utf-8", errors="replace", newline="")
            else:
                proc = subprocess.Popen(
                    exec_cmd,
                    cwd=str(work_cwd),
                    env=merged_env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    creationflags=creationflags,
                )
                assert proc.stdout is not None
                stream = proc.stdout
            with self.lock:
                if self.cancel_flag:
                    if proc.poll() is None:
                        proc.terminate()
                    raise RuntimeError("任务已取消")
                self.proc = proc

            buf = ""
            last_cr_emit = 0.0
            hud_parser = (
                TelaHudParser(
                    on_hud=self.update_hud,
                    on_status=self.update_hud_status,
                    on_log=self.log,
                )
                if capture_tela_hud
                else None
            )
            while True:
                ch = stream.read(1)
                if not ch:
                    if hud_parser is not None:
                        hud_parser.flush()
                    elif buf.strip():
                        self.log(buf, preserve_ansi=False)
                    break

                if hud_parser is not None:
                    hud_parser.feed_char(ch)
                else:
                    if ch == "\n":
                        if buf.strip():
                            self.log(buf, is_progress_cr=False)
                        buf = ""
                    elif ch == "\r":
                        now = time.monotonic()
                        if buf.strip() and (now - last_cr_emit >= 0.9 or "100%" in buf):
                            self.log(buf, is_progress_cr=True)
                            last_cr_emit = now
                        buf = ""
                    else:
                        buf += ch

                if self.cancel_flag and proc.poll() is None:
                    proc.terminate()
                    break

            if capture_tela_hud and self.hud_lines:
                summary_parts = [ANSI_RE.sub("", ln).replace("▀", "").strip() for ln in self.hud_lines]
                summary_parts = [s for s in summary_parts if s]
                if summary_parts:
                    try:
                        with open(DEBUG_LOG_FILE, "a", encoding="utf-8") as lf:
                            lf.write("[TELA HUD SUMMARY]\n" + "\n".join(summary_parts) + "\n")
                    except OSError:
                        pass

            rc = proc.wait()
            self.log(f"[EXIT] 子进程退出码: {rc}")
            with self.lock:
                self.proc = None
            return rc
        finally:
            with self.lock:
                self.proc = None
            for sf in staged_files:
                try:
                    sf.unlink(missing_ok=True)
                except OSError:
                    pass

    def last_tela_error(self) -> str:
        """Finds the actual `tela:` error line, ignoring `[tela:perf]` timing lines."""
        with self.lock:
            lines_snap = list(self.history)
        for line in reversed(lines_snap):
            if "[tela:perf]" in line:
                continue
            m = re.search(r"(?:^|\s)tela:\s*(.+)$", line)
            if m:
                err = m.group(1).strip()
                low = err.lower()
                if (
                    "no mapping for the unicode character" in low
                    or "invalid utf-8 byte" in low
                    or "prompt file is not valid utf-8" in low
                    or "prompt file is utf-16" in low
                ):
                    return (
                        f"{err}（检测到 Windows 中文 GBK/UTF-8 编码兼容错误："
                        f"请升级 bin/tela.exe 至 v{BEST_TELA_VERSION}+，并确保导入文本/路径使用 UTF-8 编码）"
                    )
                return err
        return ""

    def cancel(self) -> None:
        with self.lock:
            self.cancel_flag = True
            if self.proc and self.proc.poll() is None:
                try:
                    self.proc.terminate()
                except Exception:
                    pass


TASKS = TaskManager()
TASK_HISTORY = TaskHistoryStore(TASK_HISTORY_FILE, max_items=500)
_LAST_BROADCAST_COMP_SEQ = 0


def _broadcast_queue_change(snap: dict[str, Any]) -> None:
    global _LAST_BROADCAST_COMP_SEQ
    comp_seq = int(snap.get("completion_seq") or 0)
    payload: dict[str, Any] = {"queue_updated": True, "queue": snap}
    if comp_seq > _LAST_BROADCAST_COMP_SEQ and snap.get("active") is None and snap.get("last_completed"):
        _LAST_BROADCAST_COMP_SEQ = comp_seq
        payload["queue_event"] = "done"
        payload["completed"] = snap["last_completed"]
    TASKS._broadcast(payload)


QUEUE_CTRL = BatchQueueController(
    history_store=TASK_HISTORY,
    run_render_item=TASKS.run_queued_render,
    on_queue_change=_broadcast_queue_change,
    max_remote_pending=20,
)
MCP_SERVER = McpServerManager()
app = FastAPI(title="Tela Studio", version=STUDIO_VERSION)
app.mount("/outputs", StaticFiles(directory=str(OUTPUT_DIR)), name="outputs")
app.mount("/static", StaticFiles(directory=str(STUDIO_DIR / "static")), name="static")


# ==============================================================================
# Media Probing, Frame/Size Grid & CLI Flag Resolution
# ==============================================================================
_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
_VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi"}
_MEDIA_SIZE_TAG_RE = re.compile(r"_(\d{3,4})x(\d{3,4})(?:\D|$)")


def _classify_aspect_for_dimensions(w: int, h: int) -> tuple[str, str, str]:
    """Maps display pixel dimensions `(w, h)` to `(aspect_label, recommended_size, orientation)`."""
    if w <= 0 or h <= 0:
        return "9:16", VIDEO_SIZE_MAP["0.98"]["9:16"], "unknown"
    orient = "portrait" if h > w else ("landscape" if w > h else "square")
    ratio = w / float(h)
    if ratio >= 2.05:
        aspect = "21:9"
    elif ratio >= 1.55:
        aspect = "16:9"
    elif ratio >= 1.15:
        aspect = "4:3"
    elif ratio <= 0.65:
        aspect = "9:16"
    elif ratio <= 0.88:
        aspect = "3:4"
    else:
        aspect = "1:1"
    return aspect, VIDEO_SIZE_MAP["0.98"].get(aspect, VIDEO_SIZE_MAP["0.98"]["16:9"]), orient


def _parse_jpeg_exif_orientation(exif_bytes: bytes) -> int:
    """Extracts TIFF IFD0 Orientation (0x0112) from a JPEG EXIF payload; returns 1..8."""
    if len(exif_bytes) < 14 or exif_bytes[:6] != b"Exif\x00\x00":
        return 1
    tiff = exif_bytes[6:]
    if tiff[:2] == b"II":
        endian = "<"
    elif tiff[:2] == b"MM":
        endian = ">"
    else:
        return 1
    if struct.unpack(endian + "H", tiff[2:4])[0] != 42:
        return 1
    ifd_off = struct.unpack(endian + "I", tiff[4:8])[0]
    if ifd_off + 2 > len(tiff):
        return 1
    count = struct.unpack(endian + "H", tiff[ifd_off : ifd_off + 2])[0]
    pos = ifd_off + 2
    for _ in range(min(count, 128)):
        if pos + 12 > len(tiff):
            break
        tag, ftype, cnt = struct.unpack(endian + "HHI", tiff[pos : pos + 8])
        if tag == 0x0112 and ftype == 3 and cnt >= 1:
            val = struct.unpack(endian + "H", tiff[pos + 8 : pos + 10])[0]
            return val if 1 <= val <= 8 else 1
        pos += 12
    return 1


def _probe_image_dimensions(file_path: Path) -> tuple[int, int, int]:
    """Reads PNG/JPEG/WebP/GIF/BMP pixel dimensions + EXIF 90/270 orientation swap using stdlib only."""
    try:
        with file_path.open("rb") as fh:
            head = fh.read(262144)
    except OSError:
        return 0, 0, 0
    n = len(head)
    if n < 10:
        return 0, 0, 0
    if head[:8] == b"\x89PNG\r\n\x1a\n" and n >= 24 and head[12:16] == b"IHDR":
        w, h = struct.unpack(">II", head[16:24])
        return int(w), int(h), 0
    if head[:6] in (b"GIF87a", b"GIF89a"):
        w, h = struct.unpack("<HH", head[6:10])
        return int(w), int(h), 0
    if head[:2] == b"BM" and n >= 26:
        dib = struct.unpack("<I", head[14:18])[0]
        if dib == 12:
            w, h = struct.unpack("<HH", head[18:22])
            return int(w), int(h), 0
        w, h = struct.unpack("<ii", head[18:26])
        return abs(int(w)), abs(int(h)), 0
    if head[:4] == b"RIFF" and n >= 30 and head[8:12] == b"WEBP":
        chunk = head[12:16]
        if chunk == b"VP8X" and n >= 30:
            w = 1 + int.from_bytes(head[24:27], "little")
            h = 1 + int.from_bytes(head[27:30], "little")
            return w, h, 0
        if chunk == b"VP8 " and n >= 30 and head[23:26] == b"\x9d\x01\x2a":
            raw_w, raw_h = struct.unpack("<HH", head[26:30])
            return int(raw_w & 0x3FFF), int(raw_h & 0x3FFF), 0
        if chunk == b"VP8L" and n >= 25 and head[20] == 0x2F:
            bits = struct.unpack("<I", head[21:25])[0]
            return int((bits & 0x3FFF) + 1), int(((bits >> 14) & 0x3FFF) + 1), 0
    if head[:2] == b"\xff\xd8":
        w, h, orient = 0, 0, 1
        pos = 2
        while pos + 2 <= n:
            if head[pos] != 0xFF:
                pos += 1
                continue
            while pos < n and head[pos] == 0xFF:
                pos += 1
            if pos >= n:
                break
            marker = head[pos]
            pos += 1
            if marker in (0x00, 0x01, 0xD8) or 0xD0 <= marker <= 0xD7:
                continue
            if marker in (0xD9, 0xDA) or pos + 2 > n:
                break
            seg_len = struct.unpack(">H", head[pos : pos + 2])[0]
            if seg_len < 2 or pos + seg_len > n:
                break
            seg = head[pos + 2 : pos + seg_len]
            if marker == 0xE1 and len(seg) >= 14 and seg[:6] == b"Exif\x00\x00":
                orient = _parse_jpeg_exif_orientation(seg)
            elif marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF) and len(seg) >= 5:
                h, w = struct.unpack(">HH", seg[1:5])
                if orient != 1:
                    break
            pos += seg_len
        rot = 90 if orient in (5, 6, 7, 8) else 0
        return int(w), int(h), rot
    return 0, 0, 0


def probe_media_file(file_path: Path) -> dict[str, Any]:
    ffprobe = find_tool("ffprobe")
    res: dict[str, Any] = {
        "width": 0,
        "height": 0,
        "rotation": 0,
        "probed": False,
        "orientation": "unknown",
        "duration": 0.0,
        "fps": 24.0,
        "nb_frames": 0,
        "has_audio": False,
        "suggested_aspect": "9:16",
        "suggested_size": VIDEO_SIZE_MAP["0.98"]["9:16"],
    }
    if not file_path.is_file():
        return res
    if file_path.suffix.lower() in _IMAGE_EXTS:
        iw, ih, rot = _probe_image_dimensions(file_path)
        if iw > 0 and ih > 0:
            disp_w, disp_h = (ih, iw) if rot in (90, 270) else (iw, ih)
            asp, sz, orient = _classify_aspect_for_dimensions(disp_w, disp_h)
            res.update({
                "width": disp_w,
                "height": disp_h,
                "rotation": rot,
                "probed": True,
                "orientation": orient,
                "suggested_aspect": asp,
                "suggested_size": sz,
            })
            return res
    if not ffprobe:
        return res
    try:
        proc = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-print_format",
                "json",
                "-show_format",
                "-show_streams",
                str(file_path),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        data = json.loads(proc.stdout or "{}")
        for st in data.get("streams", []):
            ctype = st.get("codec_type")
            if ctype == "video" and res["width"] == 0:
                vw = int(st.get("width") or 0)
                vh = int(st.get("height") or 0)
                try:
                    res["nb_frames"] = int(st.get("nb_frames") or 0)
                except (TypeError, ValueError):
                    res["nb_frames"] = 0
                rot = 0
                raw_rot = (st.get("tags") or {}).get("rotate")
                if raw_rot is not None:
                    try:
                        rot = abs(int(float(raw_rot))) % 360
                    except (TypeError, ValueError):
                        rot = 0
                if rot == 0:
                    for sd in st.get("side_data_list") or []:
                        if isinstance(sd, dict) and sd.get("rotation") is not None:
                            try:
                                rot = abs(int(float(sd["rotation"]))) % 360
                            except (TypeError, ValueError):
                                rot = 0
                            break
                if vw > 0 and vh > 0 and rot in (90, 270):
                    vw, vh = vh, vw
                res["width"] = vw
                res["height"] = vh
                res["rotation"] = rot
                r_fps = st.get("r_frame_rate", "24/1")
                if "/" in r_fps:
                    num, den = r_fps.split("/", 1)
                    if float(den) > 0:
                        res["fps"] = round(float(num) / float(den), 2)
            elif ctype == "audio":
                res["has_audio"] = True
        dur = data.get("format", {}).get("duration")
        if dur:
            res["duration"] = round(float(dur), 2)

        w, h = res["width"], res["height"]
        if w > 0 and h > 0:
            asp, sz, orient = _classify_aspect_for_dimensions(w, h)
            res["probed"] = True
            res["orientation"] = orient
            res["suggested_aspect"] = asp
            res["suggested_size"] = sz
    except Exception:
        pass
    return res


def align32(val: int) -> int:
    return max(256, int(round(val / 32.0)) * 32)


def seconds_to_h3_frames(sec: float) -> int:
    """Snaps any positive duration (including decimals like 2.5s) @ 24fps onto MiniMax-H3's nearest 17k+5 frame grid."""
    s = max(0.5, float(sec))
    k = max(1, int(round((s * 24.0 - 5.0) / 17.0)))
    return 17 * k + 5


def _calc_h3_tail_pad_frames(nb_frames: int) -> tuple[int, int]:
    """Round frame count UP to MiniMax-H3's ``17k+5`` grid; returns ``(grid_frames, pad_frames)``."""
    n = int(nb_frames or 0)
    if n < 5:
        return (n, 0)
    floor_f = ((n - 5) // 17) * 17 + 5
    if n == floor_f:
        return (n, 0)
    ceil_f = floor_f + 17
    return (ceil_f, ceil_f - n)


def _pad_video_tail_frames(
    ffmpeg_bin: str,
    src_path: Path,
    dst_path: Path,
    *,
    orig_frames: int,
    pad_frames: int,
    has_audio: bool,
    vf_prefix: str = "",
    crf: int = 18,
    fps: float = 24.0,
    preserve_fps: bool = False,
) -> bool:
    """Clone the last frame by ``pad_frames`` (and pad silence if needed) so tela receives an exact ``17k+5`` input."""
    if not ffmpeg_bin or pad_frames <= 0 or orig_frames <= 0 or not src_path.is_file():
        return False
    total_frames = int(orig_frames) + int(pad_frames)
    eff_fps = max(1.0, float(fps or 24.0))
    dur_cap = total_frames / eff_fps + 0.005
    vf = f"{vf_prefix},tpad=stop_mode=clone:stop={pad_frames}" if vf_prefix else f"tpad=stop_mode=clone:stop={pad_frames}"
    rate_args = [] if preserve_fps else ["-r", "24"]
    cmd = [
        ffmpeg_bin, "-y", "-i", str(src_path),
        *rate_args, "-vf", vf,
        "-frames:v", str(total_frames),
        "-c:v", "libx264", "-crf", str(max(0, min(51, int(crf)))), "-pix_fmt", "yuv420p",
    ]
    if has_audio:
        cmd += ["-af", "apad", "-t", f"{dur_cap:.6f}", "-c:a", "aac", "-b:a", "192k"]
    else:
        cmd += ["-an"]
    cmd.append(str(dst_path))
    rc = TASKS.run_cmd(cmd)
    return rc == 0 and dst_path.is_file()


def _trim_video_to_exact_frames(
    ffmpeg_bin: str,
    video_path: Path,
    target_frames: int,
    *,
    crf: int = 16,
    pix_fmt: str = "yuv420p",
) -> bool:
    """Trim temporarily tail-padded video back to exact ``target_frames`` @ 24fps atomically."""
    if not ffmpeg_bin or target_frames <= 0 or not video_path.is_file():
        return False
    tmp_trim = video_path.with_name(f"{video_path.stem}_trim_{uuid.uuid4().hex[:6]}.mp4")
    dur_cap = int(target_frames) / 24.0 + 0.005
    safe_pf = pix_fmt if pix_fmt in ("yuv420p", "yuv444p") else "yuv420p"
    cmd = [
        ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(video_path),
        "-map", "0:v:0", "-map", "0:a?",
        "-frames:v", str(int(target_frames)),
        "-t", f"{dur_cap:.6f}",
        "-c:v", "libx264", "-crf", str(max(0, min(51, int(crf)))),
        "-pix_fmt", safe_pf,
        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
        str(tmp_trim),
    ]
    try:
        rc = TASKS.run_cmd(cmd)
        if rc == 0 and tmp_trim.is_file():
            os.replace(str(tmp_trim), str(video_path))
            return True
        return False
    finally:
        tmp_trim.unlink(missing_ok=True)


def snap_h3_window_frames(raw_frames: int) -> int:
    """Snaps context window frames onto MiniMax-H3's 17k+5 5-token phase grid (min 73 = 17*4+5)."""
    k = max(4, int(round((int(raw_frames or 141) - 5) / 17.0)))
    return 17 * k + 5


def snap_h3_window_overlap(raw_overlap: int, window_frames: int) -> int:
    """Snaps context window overlap onto MiniMax-H3's 17j+5 phase grid (min 22, stride = wf-wo = 17m >= 17)."""
    max_j = max(1, (window_frames - 5) // 17 - 1)
    j = max(1, min(max_j, int(round((int(raw_overlap or 39) - 5) / 17.0))))
    return 17 * j + 5


def count_h3_windows(frames: int, window_frames: int, window_overlap: int) -> int:
    """Exact MiniMax-H3 MultiDiffusion window count for (frames, wf, wo)."""
    if frames <= window_frames:
        return 1
    stride = max(17, window_frames - window_overlap)
    return 1 + int(math.ceil((frames - window_frames) / float(stride)))


def count_prompt_window_beats(prompt: str) -> int:
    """Counts explicit Tela MultiDiffusion window beats separated by '||'."""
    if not prompt or "||" not in prompt:
        return 1
    parts = [p.strip() for p in prompt.split("||") if p.strip()]
    return max(1, len(parts))


MAX_SAFE_SINGLE_PASS_SECONDS = 22.0
MAX_RECOMMENDED_WINDOW_FRAMES = 209  # 17*12 + 5 (~8.7s per window)
HARD_SINGLE_WINDOW_FRAMES = 532      # ~22.1s temporal RoPE limit


def ceil_h3_window_frames(frames: int) -> int:
    """Returns smallest valid MiniMax-H3 17k+5 window size >= frames to lock true single-pass mode."""
    k = max(4, int(math.ceil(max(0, int(frames) - 5) / 17.0)))
    return 17 * k + 5


def recommend_long_video_beats(
    seconds: float,
    window_frames: int = MAX_RECOMMENDED_WINDOW_FRAMES,
    window_overlap: int = 39,
) -> int:
    """Recommends non-repeating || beat count so long videos (>22s) fit safe <=8.7s context windows."""
    sec = float(seconds or 5.0)
    if sec <= MAX_SAFE_SINGLE_PASS_SECONDS:
        return 1
    frames = seconds_to_h3_frames(sec)
    wf = snap_h3_window_frames(min(MAX_RECOMMENDED_WINDOW_FRAMES, max(141, int(window_frames or MAX_RECOMMENDED_WINDOW_FRAMES))))
    wo = snap_h3_window_overlap(int(window_overlap or 39), wf)
    return max(2, count_h3_windows(frames, wf, wo))


def estimate_tela_single_pass_gb(
    mp_val: float,
    frames: int,
    ref_img_count: int = 0,
    has_video_ref: bool = False,
) -> float:
    """Mirrors tela.exe's internal context-window threshold estimate (GiB)."""
    patch_per_step = max(16.0, float(mp_val or 0.98) * 977.0)
    t_chunks = max(4, (max(73, int(frames)) - 5) // 17)
    total_t = 5 * t_chunks + 2
    vid_tok = (total_t + 1) * patch_per_step
    rcnt = max(0, int(ref_img_count or 0))
    ref_tok = rcnt * (760 if rcnt <= 1 else 620) + (320 if has_video_ref else 0) + 256
    eff_tok = vid_tok + 3.0 * ref_tok
    return round(2.91 + (eff_tok * 79_872.0) / (1024.0 ** 3), 1)


def compute_window_for_beats(frames: int, n_beats: int, default_overlap: int = 39) -> tuple[int, int]:
    """Computes MiniMax-H3 17k+5 (window_frames, window_overlap) so Tela creates exactly n_beats unbroken windows."""
    if n_beats <= 1 or frames <= 73:
        wf = snap_h3_window_frames(max(73, frames))
        return wf, snap_h3_window_overlap(default_overlap, wf)

    total_k = max(4, (frames - 5) // 17)
    pref_o = max(1, (snap_h3_window_overlap(default_overlap, frames) - 5) // 17)
    o_candidates = [pref_o] + [o for o in (2, 1, 3) if o != pref_o]

    for overlap_k in o_candidates:
        w_start = max(4, overlap_k + 1, int(math.ceil((total_k + (n_beats - 1) * overlap_k) / float(n_beats))))
        for win_k in (w_start, w_start - 1, w_start + 1):
            if win_k < max(4, overlap_k + 1):
                continue
            wf = 17 * win_k + 5
            wo = 17 * overlap_k + 5
            if count_h3_windows(frames, wf, wo) == n_beats:
                return wf, wo

    overlap_k = 1
    win_k = max(4, int(math.ceil((total_k + (n_beats - 1) * overlap_k) / float(n_beats))))
    wf = 17 * win_k + 5
    wo = snap_h3_window_overlap(17 * overlap_k + 5, wf)
    return wf, wo


_WIN_LABEL_RE = re.compile(
    r"(?:第\s*[一二三四五六七八九十\d]+\s*窗|窗口\s*[一二三四五六七八九十\d]+|window\s*\d+)",
    re.IGNORECASE,
)
_SHOT_LABEL_RE = re.compile(
    r"(?:第\s*[一二三四五六七八九十\d]+\s*[镜幕段]|镜头\s*[一二三四五六七八九十\d]+|shot\s*\d+)",
    re.IGNORECASE,
)


def _detect_requested_window_beats(text: str, seconds: float, explicit_beats: int = 1) -> int:
    """Determines whether multi-window || beats are needed (explicit markers or duration > 22s)."""
    if int(explicit_beats or 1) >= 2:
        return int(explicit_beats)
    s = (text or "").strip()
    if "||" in s:
        return count_prompt_window_beats(s)
    win_hits = {m.group(0).lower().replace(" ", "") for m in _WIN_LABEL_RE.finditer(s)}
    if len(win_hits) >= 2:
        return len(win_hits)
    sec = float(seconds or 5.0)
    if sec > 15.0:
        shot_hits = {m.group(0).lower().replace(" ", "") for m in _SHOT_LABEL_RE.finditer(s)}
        if len(shot_hits) >= 2:
            return len(shot_hits)
    if sec > MAX_SAFE_SINGLE_PASS_SECONDS:
        return recommend_long_video_beats(sec)
    return 1


def _analyze_video_window_safety(
    req: Any,
    cfg: dict[str, Any],
    vplan: dict[str, Any],
    frames: int,
    tw: int,
    th: int,
    use_window: bool,
    vram_gb: float,
) -> dict[str, Any]:
    """Analyzes multi-ref / long-duration window safety and computes explicit single-pass lock frames."""
    submode = (getattr(req, "video_submode", "standard") or "standard").strip().lower()
    is_shots = submode == "shots"
    is_inpaint = submode == "inpaint" or bool((getattr(req, "canvas_path", "") or "").strip())
    ref_items = [str(it).strip() for it in (getattr(req, "ref_items", None) or []) if str(it).strip()]
    vid_cnt = sum(1 for it in ref_items if _is_video_path(it))
    aud_cnt = sum(1 for it in ref_items if _is_audio_path(it))
    if submode == "multiref":
        img_cnt = max(0, len(ref_items) - vid_cnt - aud_cnt)
    elif submode == "fl2va":
        img_cnt = int(bool((getattr(req, "first_frame", "") or "").strip())) + int(bool((getattr(req, "last_frame", "") or "").strip()))
    elif submode == "standard":
        img_cnt = 1 if ((getattr(req, "ref_image", "") or "").strip() or (getattr(req, "first_frame", "") or "").strip()) else 0
    else:
        img_cnt = 0
    has_multi_video = submode == "multiref" and vid_cnt >= 2
    prompt_beats = count_prompt_window_beats(getattr(req, "prompt", "") or "")
    dur = frames / 24.0
    policy = str(cfg.get("vram_policy", "auto") or "auto")
    eff_cli_budget_gb = resolve_effective_vram_budget_gb(vram_gb, policy, vplan.get("vram_budget", ""))
    extra_tokens = parse_extra_cli_args(getattr(req, "extra_args", "") or "")
    has_explicit_wf_flag = any(tok == "--window-frames" for tok in extra_tokens)
    has_explicit_budget_flag = any(tok == "--vram-budget" for tok in extra_tokens)
    mp_val = (tw * th) / 1_000_000.0
    est_tela_sp_gb = estimate_tela_single_pass_gb(mp_val, frames, img_cnt, vid_cnt > 0)
    tela_would_auto_window = bool(eff_cli_budget_gb > 0 and est_tela_sp_gb > eff_cli_budget_gb + 0.1)
    can_lock_single_pass = bool(
        not use_window
        and not is_shots
        and not is_inpaint
        and not has_multi_video
        and not has_explicit_wf_flag
        and frames > 22
        and dur <= MAX_SAFE_SINGLE_PASS_SECONDS
        and prompt_beats <= 1
        and not vplan.get("stream_floor_tight")
        and not vplan.get("commit_tight")
    )
    single_pass_lock_wf = (
        ceil_h3_window_frames(frames)
        if (can_lock_single_pass and (eff_cli_budget_gb > 0 or has_explicit_budget_flag))
        else 0
    )
    return {
        "submode": submode,
        "is_shots": is_shots,
        "is_inpaint": is_inpaint,
        "vid_cnt": vid_cnt,
        "img_cnt": img_cnt,
        "has_multi_video": has_multi_video,
        "prompt_beats": prompt_beats,
        "dur": dur,
        "eff_cli_budget_gb": eff_cli_budget_gb,
        "est_tela_sp_gb": est_tela_sp_gb,
        "tela_would_auto_window": tela_would_auto_window,
        "has_explicit_wf_flag": has_explicit_wf_flag,
        "can_lock_single_pass": can_lock_single_pass,
        "single_pass_lock_wf": single_pass_lock_wf,
    }


PIKA_6STEP_KNOTS = "1.0,0.972973,0.923077,0.8,0.571429,0.333333,0.0"
CZX_15STEP_KNOTS = "1,0.99,0.975,0.95,0.915,0.87,0.81,0.735,0.645,0.545,0.435,0.325,0.22,0.13,0.055,0"
VIGGLE_SWAP_KNOTS = "1.0,0.990476,0.965243,0.923077,0.8,0.631579,0.0"
VIGGLE_EDIT_KNOTS = "1.0,0.983607,0.96,0.923077,0.857143,0.705882,0.0"


def infer_ckpt_precision(ckpt: str) -> str:
    low = (ckpt or "").lower()
    if "nvfp4" in low:
        return "nvfp4"
    if "int4" in low or "w4a4" in low or "w4a8" in low:
        return "int4"
    if "bf16" in low:
        return "bf16"
    return "int8"


def infer_ckpt_role(ckpt: str) -> str:
    low = (ckpt or "").lower()
    if "viggle" in low or "remake" in low:
        return "remake_edit" if "edit" in low else "remake_swap"
    if "image" in low:
        return "image"
    if "ref2va" in low or "ref2v" in low or "singularity" in low or "omniref" in low or "fasth3" in low:
        return "ref2va"
    return "fl2va"


def _infer_is_fasth3_omni(ckpt: str) -> bool:
    low = (ckpt or "").lower()
    return "fasth3" in low or "omniref" in low


_PIN_NONE_TOKENS = {"none", "off", "-", "x"}


def parse_and_validate_pins(raw_pins: str) -> tuple[list[int | str], str]:
    """Parses comma/space separated frame indices (or `none`/`off`/`-`/`x` per v0.5.5+) for `--pins`."""
    cleaned = (raw_pins or "").strip()
    if not cleaned or cleaned.lower() == "off":
        return [], ""
    parts = [p.strip() for p in re.split(r"[\s,，]+", cleaned) if p.strip()]
    vals: list[int | str] = []
    seen_ints: set[int] = set()
    for p in parts:
        pl = p.lower()
        if pl in _PIN_NONE_TOKENS:
            vals.append("none")
            continue
        if not re.fullmatch(r"\d+", p):
            return [], f"关键帧号 (--pins) 必须为非负整数或 none 占位（例如 12,184 或 none,0），发现无效项：{p}"
        n = int(p)
        if n in seen_ints:
            return [], f"关键帧号 (--pins) 包含重复帧号：{n}"
        seen_ints.add(n)
        vals.append(n)
    return vals, ""


def _parse_ref_item_modifiers(raw: str) -> dict[str, Any]:
    """Parses `<path>[:size|:match|:max][:w<spec>][:prompt]` in any order (preserving Windows drive letters).

    Returns `{path, size_spec, win_spec, win_valid, prompt_only, size_conflict}`.
    """
    rem = (raw or "").strip()
    if not rem:
        return {
            "path": "",
            "size_spec": "",
            "win_spec": "",
            "win_valid": True,
            "prompt_only": False,
            "size_conflict": False,
        }
    size_spec = ""
    win_spec = ""
    win_valid = True
    prompt_only = False
    size_conflict = False

    while rem:
        low = rem.lower()
        if low.endswith(":prompt") and len(rem) > len(":prompt"):
            prompt_only = True
            rem = rem[: -len(":prompt")]
            continue
        if low.endswith(":match") and len(rem) > len(":match"):
            if size_spec and size_spec != "match":
                size_conflict = True
            size_spec = "match"
            rem = rem[: -len(":match")]
            continue
        if low.endswith(":max") and len(rem) > len(":max"):
            if size_spec and size_spec != "max":
                size_conflict = True
            size_spec = "max"
            rem = rem[: -len(":max")]
            continue
        m_win = re.search(r":(w[A-Za-z0-9,\-_]*)$", rem, re.I)
        if m_win and len(rem[: m_win.start()]) >= 1:
            cand = m_win.group(1).lower()
            win_spec = cand
            if not re.fullmatch(r"w\d+(?:(?:-\d+|,\d+)*)", cand):
                win_valid = False
            rem = rem[: m_win.start()]
            continue
        m_sz = re.search(r":(\d+x\d+|[0-9]+(?:\.[0-9]+)?mp)$", rem, re.I)
        if m_sz and len(rem[: m_sz.start()]) >= 1:
            cand_sz = m_sz.group(1).lower()
            if size_spec and size_spec != cand_sz:
                size_conflict = True
            size_spec = cand_sz
            rem = rem[: m_sz.start()]
            continue
        break

    return {
        "path": rem.strip(),
        "size_spec": size_spec,
        "win_spec": win_spec,
        "win_valid": win_valid,
        "prompt_only": prompt_only,
        "size_conflict": size_conflict,
    }


def _format_ref_spec_with_modifiers(
    path: str,
    *,
    size_spec: str = "",
    win_spec: str = "",
    prompt_only: bool = False,
) -> str:
    out = (path or "").strip()
    if not out:
        return ""
    if size_spec:
        out += f":{size_spec}"
    if win_spec:
        out += f":{win_spec}"
    if prompt_only:
        out += ":prompt"
    return out


def _split_ref_item_spec(raw: str) -> tuple[str, str, str, bool]:
    """Splits `<path>[:size][:w<spec>]` safely (preserving Windows drive letters).
    Returns `(clean_path, size_spec, win_spec, win_spec_valid)`."""
    parsed = _parse_ref_item_modifiers(raw)
    return parsed["path"], parsed["size_spec"], parsed["win_spec"], bool(parsed["win_valid"])


def infer_lora_family(lora: str) -> str:
    low = (lora or "").strip().lower()
    if low in ("", "none", "auto"):
        return low or "none"
    if "codecopsd" in low:
        return "codecopsd"
    if "dwd" in low or "pi_h3" in low:
        return "dwd"
    if "anyflow" in low:
        return "anyflow2"
    if "fl2v_turbo_8step" in low or "lightx2v" in low:
        return "lightx2v"
    if "pika" in low:
        return "pika_8step" if "8step" in low else "pika"
    return "style"


_ACCEL_LORA_FAMILIES = {"lightx2v", "pika", "pika_8step"}
VALID_SAMPLERS = (
    "lcm",
    "euler",
    "piflow",
    "euler_ancestral",
    "res_2s",
    "res_multistep",
    "dpmpp_2m",
    "dpmpp_2m_sde",
    "er_sde",
    "dpmpp_3m_sde",
)
MULTISTEP_SAMPLERS = ("res_multistep", "dpmpp_2m", "dpmpp_2m_sde", "er_sde", "dpmpp_3m_sde")
NATIVE_SAMPLERS = ("euler", "euler_ancestral", "res_2s", *MULTISTEP_SAMPLERS)


def is_accel_lora(name: str) -> bool:
    """Only distilled/acceleration LoRAs may be auto-selected; style LoRAs are never auto-attached."""
    return infer_lora_family(name) in _ACCEL_LORA_FAMILIES


def infer_lora_role(lora: str) -> str:
    low = (lora or "").strip().lower()
    if low in ("", "none", "auto"):
        return "any"
    if "codecopsd" in low:
        return "codecopsd"
    if "dwd" in low or "pi_h3" in low:
        return "dwd_adapter"
    if "fl2v" in low or ("anyflow" in low and "t2v" in low):
        return "fl2va"
    if "ref2v" in low:
        return "ref2va"
    return "any"


def _parse_custom_size(raw_size: str, *, min_side: int = 256, max_side: int = 2560) -> str:
    """Parses `WxH` custom resolution, clamps to safe bounds, and aligns each side to 32px."""
    s = str(raw_size or "").strip().lower()
    if not s:
        return ""
    m = re.match(r"^\s*(\d{2,5})\s*[x×*]\s*(\d{2,5})\s*$", s)
    if not m:
        return ""
    w_raw = max(min_side, min(max_side, int(m.group(1))))
    h_raw = max(min_side, min(max_side, int(m.group(2))))
    max_aligned = max(min_side, (max_side // 32) * 32)
    w = min(max_aligned, max(min_side, align32(w_raw)))
    h = min(max_aligned, max(min_side, align32(h_raw)))
    return f"{w}x{h}"


def resolve_video_size(aspect: str, mp: str, fallback_size: str = "") -> str:
    """Resolves official aspect x MP (0.4/0.5/0.7/0.98/1.5/2.0) or custom WxH to exact 32-multiple size."""
    mp_key = (mp or "").strip().lower().replace("mp", "")
    asp_key = (aspect or "").strip()
    if asp_key.lower() == "custom" or mp_key == "custom":
        custom_sz = _parse_custom_size(fallback_size, min_side=256, max_side=2560)
        if custom_sz:
            return custom_sz
        return VIDEO_SIZE_MAP["0.98"]["16:9"]
    if mp_key in VIDEO_SIZE_MAP and asp_key in VIDEO_SIZE_MAP[mp_key]:
        return VIDEO_SIZE_MAP[mp_key][asp_key]
    custom_fb = _parse_custom_size(fallback_size, min_side=256, max_side=2560)
    if custom_fb:
        return custom_fb
    return VIDEO_SIZE_MAP["0.98"]["16:9"]


def resolve_image_size(aspect: str, megapixels: str, fallback_size: str = "") -> str:
    """Resolves official still image aspect x MP or custom WxH to 32-aligned WxH."""
    asp_key = (aspect or "9:16").strip()
    mp_key = (megapixels or "4mp").strip().lower()
    if asp_key.lower() == "custom" or mp_key == "custom":
        custom_sz = _parse_custom_size(fallback_size, min_side=256, max_side=6144)
        if custom_sz:
            return custom_sz
        return "1536x2720"
    return IMAGE_SIZE_MAP.get((asp_key, mp_key), "1536x2720")


def validate_knots_csv(raw_knots: str) -> str:
    """Validates strictly decreasing sigma knots in [0.0, 1.0] with >= 2 points."""
    cleaned = (raw_knots or "").strip()
    if not cleaned:
        return ""
    parts = [p.strip() for p in re.split(r"[\s,，]+", cleaned) if p.strip()]
    if len(parts) < 2:
        raise RuntimeError("手动 Sigmas (--knots) 至少需要 2 个递减数值（例如 1.0, 0.5, 0.0）。")
    vals: list[float] = []
    for p in parts:
        try:
            v = float(p)
        except ValueError as exc:
            raise RuntimeError(f"手动 Sigmas 包含无效数字：{p}") from exc
        if v < 0.0 or v > 1.0:
            raise RuntimeError(f"手动 Sigmas 数值必须在 [0, 1] 范围内，发现越界值：{v}")
        if vals and v >= vals[-1]:
            raise RuntimeError(f"手动 Sigmas 必须严格递减（{vals[-1]} 之后不能出现 {v}）。")
        vals.append(v)
    return ",".join(f"{v:g}" for v in vals)


def generate_scheduler_knots(preset: str, steps: int = 20, shift: float = 3.0) -> str:
    """Compute strictly decreasing `--knots` sigma schedules for common scheduler presets."""
    name = (preset or "").strip().lower()
    if name not in ("linear", "simple", "sgm_uniform", "karras", "beta"):
        raise ValueError(f"Unsupported scheduler preset: {preset}")
    n = max(2, min(60, int(steps or 20)))
    try:
        s = float(shift if shift is not None else 3.0)
    except (TypeError, ValueError):
        s = 3.0
    if not math.isfinite(s) or s <= 0.0:
        s = 3.0
    s = max(0.5, min(20.0, s))

    vals: list[float] = []
    rho = 7.0
    smin = 0.02
    smax = 1.0
    min_inv = smin ** (1.0 / rho)
    max_inv = smax ** (1.0 / rho)

    for i in range(n + 1):
        if i == 0:
            vals.append(1.0)
            continue
        if i == n:
            vals.append(0.0)
            continue
        t = 1.0 - (i / float(n))
        r = i / float(n)
        if name == "linear":
            raw = t
        elif name == "simple":
            raw = (s * t) / (1.0 + (s - 1.0) * t)
        elif name == "sgm_uniform":
            u = t ** 0.75
            raw = (s * u) / (1.0 + (s - 1.0) * u)
        elif name == "karras":
            k_sig = (max_inv + r * (min_inv - max_inv)) ** rho
            raw = (k_sig - smin) / (smax - smin)
        else:  # beta (blended raised-cosine S-curve emphasizing top & bottom noise)
            raw = 0.25 * t + 0.75 * (0.5 * (1.0 - math.cos(math.pi * t)))
        v = round(max(0.0001, min(0.9999, raw)), 4)
        if vals and v >= vals[-1]:
            v = round(max(0.0001, vals[-1] - 0.0001), 4)
        vals.append(v)

    return validate_knots_csv(",".join(f"{v:g}" for v in vals))


def parse_extra_cli_args(raw: str) -> list[str]:
    if not raw or not raw.strip():
        return []
    try:
        tokens = shlex.split(raw.strip(), posix=False)
    except Exception:
        tokens = raw.strip().split()
    out: list[str] = []
    for tok in tokens:
        if len(tok) >= 2 and ((tok[0] == '"' and tok[-1] == '"') or (tok[0] == "'" and tok[-1] == "'")):
            out.append(tok[1:-1])
        else:
            out.append(tok)
    return out


def resolve_auto_checkpoint_and_lora(
    models_dir: str,
    requested_ckpt: str,
    requested_lora: str,
    prefer_role: str,  # "ref2va" | "fl2va" | "image"
    gpu_cc: int = 0,
    *,
    prefer_precision: str = "",
    allow_missing_for_preview: bool = False,
    extra_roots: list[Path] | None = None,
    tela_version: str = "",
    allow_same_family_role_map: bool = False,
    require_pruned_adaln: bool = False,
) -> tuple[str, str]:
    """Resolves 'auto' checkpoint/LoRA while 100% respecting any explicit user selection."""
    scan = scan_models_directory(
        Path(models_dir) if models_dir else None,
        gpu_cc=gpu_cc,
        extra_roots=extra_roots,
        tela_version=tela_version,
    )
    dits = scan.get("available_dit", [])
    loras = scan.get("available_loras", [])

    def _pick_dit(role: str) -> str:
        cands = [d for d in dits if d["role"] == role]
        if require_pruned_adaln:
            cands = [
                d for d in cands
                if d.get("has_adaln_table", "pruned" in str(d.get("filename") or "").lower())
            ]
        if prefer_precision:
            p_hit = next((d["filename"] for d in cands if d.get("precision") == prefer_precision), "")
            if p_hit:
                return p_hit
        return cands[0]["filename"] if cands else ""

    if not requested_ckpt or requested_ckpt == "auto":
        if prefer_role == "fl2va":
            picked = _pick_dit("fl2va") or _pick_dit("ref2va")
        elif prefer_role == "ref2va":
            picked = _pick_dit("ref2va") or _pick_dit("fl2va")
        elif prefer_role == "remake_swap":
            picked = _pick_dit("remake_swap")
        elif prefer_role == "remake_edit":
            picked = _pick_dit("remake_edit")
        else:
            picked = _pick_dit("image") or _pick_dit("ref2va") or _pick_dit("fl2va") or (dits[0]["filename"] if dits else "")
        final_ckpt = picked
    else:
        final_ckpt = requested_ckpt

    if not final_ckpt:
        if allow_missing_for_preview:
            fallback_map = {
                "fl2va": "minimax-h3-fl2va-nvfp4.safetensors" if gpu_cc >= 120 else "minimax_h3_fl2va_pruned_int8_convrot.safetensors",
                "ref2va": "minimax-h3-ref2va-nvfp4.safetensors" if gpu_cc >= 120 else "minimax_h3_ref2va_pruned_int8_convrot.safetensors",
                "remake_swap": "viggle_remake_swap_pruned_int8_convrot.safetensors",
                "remake_edit": "viggle_remake_edit_pruned_int8_convrot.safetensors",
                "image": (
                    "minimax-h3-image-nvfp4.safetensors" if gpu_cc >= 120
                    else "minimax_h3_image_pruned_int8_convrot.safetensors" if 0 < gpu_cc < 86
                    else "minimax-h3-image-int4.safetensors"
                ),
            }
            final_ckpt = fallback_map.get(prefer_role, fallback_map["fl2va"])
        elif prefer_role in ("remake_swap", "remake_edit"):
            need_name = "viggle_remake_edit_pruned_int8_convrot.safetensors" if prefer_role == "remake_edit" else "viggle_remake_swap_pruned_int8_convrot.safetensors"
            raise RuntimeError(f"未检测到 Viggle Remake 底座 ({need_name})，请先在顶部『模型管家』下载 Viggle Remake 模型。")
        else:
            raise RuntimeError("未检测到可用的 MiniMax-H3 主模型，请先在顶部『模型管家』下载或关联 ComfyUI 目录。")

    if prefer_role in ("remake_swap", "remake_edit") or infer_ckpt_role(final_ckpt) in ("remake_swap", "remake_edit"):
        return final_ckpt, "none"

    ckpt_role = infer_ckpt_role(final_ckpt)
    role_want = "fl2va" if ckpt_role == "fl2va" else ("ref2va" if ckpt_role == "ref2va" else ("fl2va" if "fl2va" in final_ckpt.lower() else "ref2va"))

    req_lora = (requested_lora or "auto").strip()
    if req_lora == "auto_lightx2v":
        matched = next((l["filename"] for l in loras if "fl2v_turbo_8step" in l["filename"].lower()), "")
        if not matched:
            matched = next((l["filename"] for l in loras if l["role"] == "fl2va" and is_accel_lora(l["filename"])), "")
        final_lora = matched or "none"
    elif req_lora == "auto_anyflow2":
        matched = next(
            (l["filename"] for l in loras if "anyflow" in l["filename"].lower() and l["role"] == role_want),
            "",
        )
        if not matched:
            matched = next((l["filename"] for l in loras if "anyflow" in l["filename"].lower()), "")
        final_lora = matched or "none"
    elif req_lora == "auto_pika":
        matched = next(
            (l["filename"] for l in loras if "pika" in l["filename"].lower() and l["role"] == role_want),
            "",
        )
        if not matched:
            matched = next((l["filename"] for l in loras if l["role"] == role_want and is_accel_lora(l["filename"])), "")
        final_lora = matched or "none"
    elif not req_lora or req_lora == "auto":
        ckpt_low = final_ckpt.lower()
        if "image" in ckpt_low:
            final_lora = "none"
        elif "fl2va" in ckpt_low:
            matched = next((l["filename"] for l in loras if "fl2v_turbo_8step" in l["filename"].lower()), "")
            if not matched:
                matched = next((l["filename"] for l in loras if l["role"] == "fl2va" and is_accel_lora(l["filename"])), "")
            final_lora = matched or "none"
        else:
            if prefer_role == "fl2va" and not allow_same_family_role_map:
                final_lora = "none"
            else:
                matched = next((l["filename"] for l in loras if l["role"] == "ref2va" and is_accel_lora(l["filename"])), "")
                final_lora = matched or "none"
    else:
        final_lora = req_lora
        if allow_same_family_role_map and role_want in ("fl2va", "ref2va"):
            l_role = infer_lora_role(req_lora)
            l_fam = infer_lora_family(req_lora)
            if l_role in ("fl2va", "ref2va") and l_role != role_want and l_fam in ("pika", "pika_8step", "anyflow2", "lightx2v"):
                fam_kw = "anyflow" if l_fam == "anyflow2" else ("8step" if l_fam == "pika_8step" else ("lightx2v" if l_fam == "lightx2v" else "pika"))
                mapped = next(
                    (l["filename"] for l in loras if fam_kw in l["filename"].lower() and l["role"] == role_want and infer_lora_family(l["filename"]) == l_fam),
                    "",
                )
                if not mapped and l_fam == "pika":
                    mapped = next((l["filename"] for l in loras if "pika" in l["filename"].lower() and l["role"] == role_want), "")
                if mapped:
                    final_lora = mapped

    return final_ckpt, final_lora


def _resolve_nested_catalog_vae(scan: dict[str, Any], cat_id: str, models_dir: str) -> str:
    """Returns absolute path for a catalog VAE only when nested or on fallback root (avoiding hardlinks)."""
    if not scan:
        return ""
    for entry in scan.get("catalog") or []:
        if entry.get("id") != cat_id or not entry.get("installed"):
            continue
        abs_p = str(entry.get("abs_path") or "").strip()
        fname = str(entry.get("matched_file") or entry.get("filename") or "").strip()
        if not abs_p:
            return ""
        if entry.get("from_fallback"):
            return abs_p
        if models_dir:
            try:
                if Path(abs_p).parent.resolve() != (Path(models_dir) / "vae").resolve():
                    return abs_p
            except OSError:
                if fname and "/" in fname:
                    return abs_p
        return ""
    return ""


def _resolve_default_nested_text_encoder(scan: dict[str, Any], models_dir: str) -> str:
    """If the highest-priority text encoder is in a nested subfolder or fallback root, pass its CLI spec explicitly."""
    tes = scan.get("available_text_encoders") or []
    if not tes:
        return ""
    top = tes[0]
    fname = str(top.get("filename") or "")
    if "/" in fname or top.get("from_fallback"):
        return resolve_model_cli_spec(fname, tes)
    return ""


# tela's bare `--quant text=<x>` filename defaults (h3/options.cpp:79-93) do NOT match
# the files Studio downloads (e.g. text=nvfp4 wants qwen3vl_..._nvfp4.safetensors while
# Studio ships ..._nvfp4_awq.safetensors; text=int4 wants ..._int8_convrot while Studio
# ships ..._int4.safetensors). Whenever a global text_quant is pinned, resolve the
# precision-compatible installed encoder and pass it explicitly.
_TEXT_QUANT_COMPAT_PRECISIONS: dict[str, tuple[str, ...]] = {
    "nvfp4": ("nvfp4", "nvfp4_awq"),
    "nvfp4a8": ("nvfp4", "nvfp4_awq"),
    "int4": ("w4a8",),
    "w4a8": ("w4a8",),
    "int8": ("int8",),
    "bf16": ("bf16",),
}


def _resolve_quant_text_encoder_cli(scan: dict[str, Any], text_quant: str) -> str:
    """Resolve an installed text encoder matching the pinned global text_quant precision."""
    eff_tq = _normalize_text_quant(str(text_quant or "auto"))
    if eff_tq == "auto":
        return ""
    compat = _TEXT_QUANT_COMPAT_PRECISIONS.get(eff_tq, ())
    tes = scan.get("available_text_encoders") or []
    for te in tes:
        if str(te.get("precision") or "").lower() in compat:
            return resolve_model_cli_spec(str(te.get("filename") or ""), tes)
    return ""


def _resolve_auto_text_encoder_cli(
    scan: dict[str, Any],
    models_dir: str,
    text_quant: str,
    text_int4: bool = False,
) -> str:
    """Resolves the `--text-encoder` CLI spec for tasks without an explicit encoder.

    A pinned global text_quant (or the legacy ``text_int4`` flag) takes precedence:
    the precision-compatible installed encoder is resolved FIRST so a nested /
    higher-priority encoder of a DIFFERENT precision can never override the user's
    quantization choice. Only when nothing matches do we fall back to the plain
    nested-default resolution.
    """
    eff_tq = _normalize_text_quant(str(text_quant or "auto"))
    if eff_tq == "auto" and text_int4:
        eff_tq = "int4"
    if eff_tq != "auto":
        return (
            _resolve_quant_text_encoder_cli(scan, eff_tq)
            or _resolve_default_nested_text_encoder(scan, models_dir)
        )
    return _resolve_default_nested_text_encoder(scan, models_dir)


def _resolve_effective_video_vae_cli(scan: dict[str, Any], models_dir: str) -> str:
    """Resolves --video-vae prioritizing video_vae_int8 (even top-level) before video_vae_fp16."""
    for cid in ("video_vae_int8", "video_vae_fp16"):
        if any(e.get("id") == cid and e.get("installed") for e in (scan.get("catalog") or [])):
            return _resolve_nested_catalog_vae(scan, cid, models_dir)
    return ""


def resolve_dwd_adapter(
    models_dir: str,
    requested_dwd: str,
    gpu_cc: int = 0,
    *,
    extra_roots: list[Path] | None = None,
    tela_version: str = "",
) -> str:
    raw = (requested_dwd or "").strip()
    if not raw or raw.lower() == "none":
        return ""
    if raw.lower() == "auto_pih3":
        scan = scan_models_directory(
            Path(models_dir) if models_dir else None,
            gpu_cc=gpu_cc,
            extra_roots=extra_roots,
            tela_version=tela_version,
        )
        dwds = scan.get("available_dwd_adapters", [])
        return dwds[0]["filename"] if dwds else ""
    return raw


def _format_lora_spec(lora_file: str, strength: float, lora_mode: str, is_lowbit_ckpt: bool) -> str:
    s = max(0.0, min(2.0, float(strength if strength is not None else 1.0)))
    mode = (lora_mode or "auto").strip().lower()
    # Hard engine rule (tela.dll): pre-quantized NVFP4/INT4 checkpoints NEVER support :fold
    if is_lowbit_ckpt:
        return f"{lora_file}:{s:g}:branch"
    if mode == "branch":
        return f"{lora_file}:{s:g}:branch"
    if mode == "fold":
        return f"{lora_file}:{s:g}:fold"
    if mode == "ref":
        return f"{lora_file}:{s:g}:ref"
    return f"{lora_file}:{s:g}"


def _normalize_extra_loras(
    extra_loras: list[Any] | None = None,
    *,
    legacy_lora2: str = "",
    legacy_lora2_strength: float = 1.0,
    default_mode: str = "auto",
    primary_lora: str = "",
) -> list[dict[str, Any]]:
    """Normalize arbitrary-count additional LoRAs while folding legacy lora2 and deduplicating."""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    prim_low = (primary_lora or "").strip().lower()
    if prim_low and prim_low not in ("none", "auto"):
        seen.add(prim_low)

    def _push(raw_item: Any, fallback_strength: float = 1.0) -> None:
        if isinstance(raw_item, dict):
            f = str(raw_item.get("file") or raw_item.get("lora") or raw_item.get("name") or "").strip()
            s_raw = raw_item.get("strength", fallback_strength)
            m_raw = str(raw_item.get("mode") or default_mode or "auto").strip().lower()
        elif isinstance(raw_item, str):
            f = raw_item.strip()
            s_raw = fallback_strength
            m_raw = (default_mode or "auto").strip().lower()
        else:
            return
        low = f.lower()
        if not f or low in ("none", "auto") or low in seen:
            return
        try:
            s_val = float(s_raw if s_raw is not None else fallback_strength)
        except (TypeError, ValueError):
            s_val = fallback_strength
        s_val = round(max(0.0, min(2.0, s_val)), 3)
        mode_val = m_raw if m_raw in ("auto", "branch", "fold", "ref") else "auto"
        seen.add(low)
        out.append({"file": f, "strength": s_val, "mode": mode_val})

    if legacy_lora2 and legacy_lora2.strip():
        _push(legacy_lora2, legacy_lora2_strength)
    if isinstance(extra_loras, list):
        for item in extra_loras:
            _push(item)
    return out


def _resolve_effective_sampler(
    sampler: str,
    lora_file: str,
    dwd_adapter: str = "",
    checkpoint: str = "",
    has_knots: bool = False,
) -> str:
    samp = (sampler or "auto").strip().lower()
    if samp in VALID_SAMPLERS:
        return samp
    lora_low = (lora_file or "none").strip().lower()
    lora_fam = infer_lora_family(lora_file)
    has_dwd = bool(dwd_adapter and dwd_adapter.strip().lower() not in ("", "none"))
    if has_dwd or lora_fam == "dwd":
        return "piflow"
    if lora_fam == "pika":
        return "lcm"
    if lora_fam in ("lightx2v", "pika_8step", "anyflow2"):
        return "euler"
    if has_knots:
        return "lcm" if "pika" in lora_low else "euler"
    if lora_low == "none":
        return "" if "image" in (checkpoint or "").lower() else "euler"
    return ""


def select_quant_and_lora_flags(
    checkpoint: str,
    lora_file: str,
    vram_total_gb: float,
    vram_policy: str,
    *,
    gpu_cc: int = 0,
    text_int4: bool = False,
    text_quant: str = "auto",
    gpu_limit: int = 0,
    dit_quant: str = "auto",
    attn_quant: str = "auto",
    vae_enc_quant: str = "auto",
    vae_dec_quant: str = "auto",
    cuda_graph: str = "auto",
    ref_vlm_drop: str = "auto",
    ref_cache: str = "off",
    remake_mode: str = "",  # "" | "viggle_swap" | "viggle_edit"
    pins_csv: str = "",
    keyframe_until: float = 0.9,
    lora_strength: float = 1.0,
    lora_mode: str = "auto",
    lora2_file: str = "",
    lora2_strength: float = 1.0,
    extra_loras: list[dict[str, Any]] | None = None,
    dwd_adapter: str = "",
    steps: int = 0,
    sampler: str = "auto",
    cfg: float = 1.0,
    shift: str = "",
    knots: str = "",
    spark_mode: str = "auto",
    spark_tau: float | None = None,
    spark_warmup: float | None = None,
    spark_min_rows: int | None = None,
    spark_topk: float | None = None,
    step_cache: str = "off",
    step_cache_thresh: float | None = None,
    text_encoder: str = "",
    is_video: bool = True,
    explicit_vram_budget: str = "",
    cli_lora_file: str = "",
    cli_lora2_file: str = "",
    cli_dwd_adapter: str = "",
    cli_text_encoder: str = "",
    cli_video_vae: str = "",
    cli_audio_vae: str = "",
    skip_auto_vram_cap: bool = False,
    ram_budget_flags: list[str] | None = None,
    spark_reblock_reuse: str = "on",
    tela_caps: dict[str, Any] | None = None,
) -> list[str]:
    """Compiles verified Tela v0.4.x CLI flags (never emits deprecated v0.3 flags)."""
    flags: list[str] = []
    ckpt_low = checkpoint.lower()
    is_nvfp4 = "nvfp4" in ckpt_low
    is_int4 = "int4" in ckpt_low
    is_bf16 = "bf16" in ckpt_low
    is_lowbit = is_nvfp4 or is_int4

    # 1. DiT quantization (strict v0.4.x vocabulary: nvfp4|nvfp4a8|w4a8|int8|bf16)
    dq = (dit_quant or "auto").strip().lower()
    if dq in ("", "auto"):
        if is_nvfp4:
            dq = "nvfp4"
        elif is_int4:
            dq = "w4a8"
        elif is_bf16:
            dq = "bf16"
        else:
            dq = "int8"
    elif dq == "int4":
        dq = "w4a8"
    elif dq == "w4a4" and gpu_cc >= 90:
        dq = "nvfp4" if is_nvfp4 and gpu_cc >= 120 else "w4a8"
    flags += ["--quant", f"dit={dq}"]

    # 1b. Explicit model paths MUST come before `--quant vae-video-dec=...`:
    # h3/options.cpp resets video_vae_decode to the bare int8 filename when the quant
    # flag is parsed while no explicit --video-vae-decode was seen yet (and an
    # --video-vae-decode appearing AFTER `--quant vae-video-dec=int4` downgrades the
    # precision back to int8), so nested/custom VAE paths only survive if emitted first.
    eff_te = (cli_text_encoder or (text_encoder if text_encoder and text_encoder.strip() not in ("", "auto") else "")).strip()
    if eff_te:
        flags += ["--text-encoder", eff_te]
    if cli_video_vae:
        flags += ["--video-vae", cli_video_vae, "--video-vae-decode", cli_video_vae]
    if cli_audio_vae:
        flags += ["--audio-vae", cli_audio_vae]

    # 2. Video VAE quantization (v0.4.21: vae-video-enc=int8|fp16, vae-video-dec=int8|int8:bf16|int4 [no int4 on sm_90+])
    veq = (vae_enc_quant or "auto").strip().lower()
    if veq == "fp16" or (veq == "auto" and vram_policy == "quality" and vram_total_gb >= 20.0):
        flags += ["--quant", "vae-video-enc=fp16"]
    elif veq == "int8":
        flags += ["--quant", "vae-video-enc=int8"]

    vdq = (vae_dec_quant or "auto").strip().lower()
    if vdq == "int8:bf16":
        flags += ["--quant", "vae-video-dec=int8:bf16"]
    elif vdq == "int4" and 0 < gpu_cc < 90:
        flags += ["--quant", "vae-video-dec=int4"]
    else:
        flags += ["--quant", "vae-video-dec=int8"]

    # 3. Attention, Text Encoder, CUDA Graph, Ref VLM Drop & DnA Ref Cache (v0.4.9–v0.5.20)
    aq = (attn_quant or "auto").strip().lower()
    if aq == "fp4" and (gpu_cc == 0 or gpu_cc >= 120):
        flags += ["--quant", "attn=fp4"]
    elif aq == "fp8" and (gpu_cc == 0 or gpu_cc >= 89):
        flags += ["--quant", "attn=fp8"]
    elif aq == "int8":
        flags += ["--quant", "attn=int8"]

    eff_tq = _normalize_text_quant(text_quant)
    if eff_tq == "auto" and text_int4:
        eff_tq = "int4"
    if eff_tq != "auto":
        flags += ["--quant", f"text={eff_tq}"]

    lim = _normalize_gpu_limit(gpu_limit)
    if lim >= 10:
        flags += ["--gpu-limit", f"{lim}%"]

    cg = (cuda_graph or "auto").strip().lower()
    if cg in ("on", "off", "auto"):
        # tela's built-in default is `off` (plan.h) — emit `auto` explicitly so the
        # UI selection survives instead of silently behaving like `off`.
        flags += ["--cuda-graph", cg]

    rvd = (ref_vlm_drop or "auto").strip().lower()
    if rvd in ("on", "off"):
        flags += ["--ref-vlm-drop", rvd]

    rc_val = (ref_cache or "off").strip().lower()
    is_remake = remake_mode in ("viggle_swap", "viggle_edit")
    if is_video and rc_val and rc_val != "off":
        if rc_val in ("auto", "dna") or rc_val.startswith("dna:"):
            if not (is_remake and pins_csv and float(keyframe_until or 0.0) > 0.0):
                flags += ["--ref-cache", rc_val]

    if is_remake:
        flags += ["--remake", "on"]
        if pins_csv:
            ku = max(0.0, min(1.0, float(keyframe_until if keyframe_until is not None else 0.9)))
            flags += ["--pins", pins_csv, "--keyframe-until", f"{ku:g}"]

    flags += compute_vram_budget_flags(
        vram_total_gb,
        vram_policy,
        explicit_budget=explicit_vram_budget,
        skip_auto_cap=skip_auto_vram_cap,
    )
    if ram_budget_flags:
        flags += list(ram_budget_flags)

    # 4. Spark sparse attention (must be explicit because --checkpoint skips presets/default.txt!)
    sm = (spark_mode or "auto").strip().lower()
    if is_video:
        if sm == "off":
            flags += ["--spark", "off"]
        elif sm == "on" or (sm == "auto" and (is_remake or vram_policy != "quality")):
            flags += ["--spark", "on"]
            if spark_tau is not None and float(spark_tau) > 0:
                flags += ["--spark-tau", f"{float(spark_tau):g}"]
            if spark_warmup is not None and 0.0 <= float(spark_warmup) <= 1.0:
                flags += ["--spark-warmup", f"{float(spark_warmup):g}"]
            if spark_min_rows is not None and int(spark_min_rows) > 0:
                flags += ["--spark-min-rows", str(int(spark_min_rows))]
            if spark_topk is not None and 0.0 < float(spark_topk) <= 1.0:
                flags += ["--spark-topk", f"{float(spark_topk):g}"]
            if (spark_reblock_reuse or "on").strip().lower() == "off" and (
                tela_caps is None or tela_caps.get("spark_reblock_reuse")
            ):
                flags += ["--spark-reblock-reuse", "off"]

    # 5. Step cache (TeaCache / Taylor / Reuse)
    sc = (step_cache or "off").strip().lower()
    if is_video and not is_remake and sc in ("tea", "taylor", "reuse", "reuse+tea"):
        flags += ["--step-cache", sc]
        if step_cache_thresh is not None and float(step_cache_thresh) > 0:
            flags += ["--step-cache-thresh", f"{float(step_cache_thresh):g}"]

    # 6. LoRAs & optional pi-H3 DWD adapter (--checkpoint skips preset LoRAs, so omit redundant `--lora none`)
    lora_low = "none" if is_remake else (lora_file or "none").strip().lower()
    lora_fam = "none" if is_remake else infer_lora_family(lora_file)
    if not is_remake:
        if lora_file and lora_low not in ("none", ""):
            lora_spec_name = (cli_lora_file or lora_file).strip().replace("\\", "/")
            flags += ["--lora", _format_lora_spec(lora_spec_name, lora_strength, lora_mode, is_lowbit)]
        if extra_loras is not None:
            for ex in extra_loras:
                ex_file = str(ex.get("cli_file") or ex.get("file") or "").strip().replace("\\", "/")
                if not ex_file or ex_file.lower() in ("none", "auto"):
                    continue
                ex_str = float(ex.get("strength", 1.0) if ex.get("strength") is not None else 1.0)
                ex_mode_raw = str(ex.get("mode") or "auto").strip().lower()
                ex_mode = ex_mode_raw if ex_mode_raw in ("branch", "fold", "ref") else lora_mode
                flags += ["--lora", _format_lora_spec(ex_file, ex_str, ex_mode, is_lowbit)]
        elif lora2_file and lora2_file.strip().lower() not in ("none", ""):
            lora2_spec_name = (cli_lora2_file or lora2_file).strip().replace("\\", "/")
            flags += ["--lora", _format_lora_spec(lora2_spec_name, lora2_strength, lora_mode, is_lowbit)]

    has_dwd = (not is_remake) and bool(dwd_adapter and dwd_adapter.strip().lower() not in ("", "none"))
    if has_dwd:
        flags += ["--dwd-adapter", (cli_dwd_adapter or dwd_adapter).strip()]

    # 7. Sampler, CFG, Shift, Knots / Steps
    valid_knots = validate_knots_csv(knots)
    if is_remake:
        remake_knots = valid_knots or (VIGGLE_EDIT_KNOTS if remake_mode == "viggle_edit" else VIGGLE_SWAP_KNOTS)
        flags += ["--sampler", "euler", "--cfg", "1.0", "--knots", remake_knots]
        return flags
    samp = _resolve_effective_sampler(sampler, lora_file, dwd_adapter, checkpoint, bool(valid_knots))
    if samp in VALID_SAMPLERS:
        flags += ["--sampler", samp]

    eff_cfg = float(cfg) if cfg is not None else 1.0
    is_omni = _infer_is_fasth3_omni(checkpoint)
    if eff_cfg > 1.0:
        flags += ["--cfg", f"{eff_cfg:g}"]
    elif samp in NATIVE_SAMPLERS or lora_low == "none" or lora_fam in ("lightx2v", "pika", "pika_8step", "anyflow2") or has_dwd or is_omni:
        flags += ["--cfg", "1.0"]

    eff_shift = (shift or "").strip()
    if not eff_shift and not valid_knots:
        if lora_fam == "lightx2v":
            eff_shift = "6/3"
        elif lora_fam == "anyflow2":
            eff_shift = "12/3"
        elif is_omni and lora_low == "none":
            eff_shift = "6/3"
    if eff_shift and "/" not in eff_shift:
        # `--shift` requires `video/audio` (two positive floats) — normalize a bare
        # scalar (e.g. ComfyUI single-float shift) to "X/3".
        try:
            scalar_shift = float(eff_shift)
        except ValueError:
            scalar_shift = 0.0
        if scalar_shift > 0 and math.isfinite(scalar_shift):
            eff_shift = f"{scalar_shift:g}/3"
    if eff_shift:
        flags += ["--shift", eff_shift]

    if valid_knots:
        flags += ["--knots", valid_knots]
    elif steps and int(steps) > 0:
        flags += ["--steps", str(int(steps))]
    else:
        if has_dwd or lora_fam == "dwd":
            flags += ["--steps", "4"]
        elif lora_fam == "anyflow2":
            flags += ["--steps", "4"]
        elif lora_fam == "pika":
            flags += ["--knots", PIKA_6STEP_KNOTS]
        elif lora_fam in ("lightx2v", "pika_8step"):
            flags += ["--steps", "8"]
        elif is_omni and lora_low == "none":
            flags += ["--steps", "8"]
        elif lora_low == "none" and "image" not in ckpt_low:
            flags += ["--steps", "25"]

    return flags


def estimate_resident_weight_gb(precision: str, dit_quant: str = "auto") -> float:
    dq = (dit_quant or "auto").strip().lower()
    eff = precision if dq in ("", "auto") else ("int4" if dq in ("w4a8", "w4a4", "int4") else ("nvfp4" if dq.startswith("nvfp4") else dq))
    if eff == "bf16":
        return 42.0
    if eff == "int8":
        return 24.2
    if eff == "nvfp4":
        return 13.8
    return 12.8


def _format_vram_budget_gb(gb: float, *, min_gb: float = 4.0) -> str:
    """Formats a GiB budget into a valid Tela --vram-budget flag (e.g., 3gb, 6gb, 4600mb, 24gb)."""
    floor_gb = 3.0 if min_gb <= 3.05 else 4.0
    val = max(floor_gb, float(gb))
    if abs(val - round(val)) < 0.05:
        return f"{int(round(val))}gb"
    mb = max(int(round(floor_gb * 1024)), int((val * 1024.0) // 100.0) * 100)
    return f"{mb}mb"


def compute_safe_vram_gb(vram_total_gb: float, vram_free_gb: float = 0.0) -> float:
    """Computes realistic safe VRAM ceiling after Windows desktop reserve & safety cushion."""
    if vram_total_gb <= 0:
        return 0.0
    if vram_total_gb >= 28.0:
        idle_desktop_reserve, safety_pad = 3.2, 0.8
    elif vram_total_gb >= 20.0:
        idle_desktop_reserve, safety_pad = 2.8, 0.8
    elif vram_total_gb >= 14.0:
        idle_desktop_reserve, safety_pad = 2.2, 0.8
    elif vram_total_gb >= 9.5:
        idle_desktop_reserve, safety_pad = 1.8, 0.6
    elif vram_total_gb > 7.0:
        idle_desktop_reserve, safety_pad = 1.2, 0.5
    else:
        idle_desktop_reserve, safety_pad = 1.1, 0.4
    idle_avail_gb = max(3.5, vram_total_gb - idle_desktop_reserve)
    if vram_free_gb > 0 and vram_free_gb >= vram_total_gb * 0.45:
        return round(max(3.5, min(idle_avail_gb, vram_free_gb) - safety_pad), 1)
    return round(max(3.5, idle_avail_gb - safety_pad), 1)


def compute_vram_budget_presets(
    vram_total_gb: float,
    vram_free_gb: float = 0.0,
    *,
    tela_version: str = "",
) -> dict[str, Any]:
    """Computes real-hardware Low / Recommended / High block-streaming safety lines for any GPU (6GB~96GB)."""
    total = max(0.0, float(vram_total_gb or 0.0))
    safe = compute_safe_vram_gb(total, vram_free_gb)
    min_custom = 3.0 if tela_version_at_least(tela_version, (0, 5, 7)) else 4.0
    if total <= 0:
        return {
            "vram_total_gb": 0.0,
            "safe_vram_gb": 0.0,
            "low_gb": 6.0, "low_flag": "6gb",
            "recommended_gb": 12.0, "recommended_flag": "12gb",
            "high_gb": 16.0, "high_flag": "16gb",
            "min_custom_gb": min_custom,
            "max_custom_gb": 24.0,
        }

    if total <= 7.0:
        rec_gb = 4.5 if safe >= 4.4 else (4.2 if safe >= 4.1 else (3.5 if min_custom <= 3.0 else 4.0))
        low_gb = 3.0 if min_custom <= 3.0 else 4.0
        high_gb = round(min(total - 0.8, 5.0), 1)
    elif total <= 9.0:
        rec_gb = 6.0 if safe >= 5.9 else 5.0
        low_gb = 4.5
        high_gb = round(min(total - 1.2, 6.8), 1)
    elif total <= 11.0:
        rec_gb = float(max(6, min(8, int(math.floor(safe))))) if safe > 0 else 7.0
        low_gb = 5.5
        high_gb = round(min(total - 1.5, 8.5), 1)
    elif total <= 13.5:
        rec_gb = float(max(7, min(9, int(math.floor(safe))))) if safe > 0 else 9.0
        low_gb = 6.5
        high_gb = round(min(total - 1.5, 10.5), 1)
    elif total <= 17.5:
        rec_gb = float(max(10, min(12, int(math.floor(safe - 0.5))))) if safe > 0 else 12.0
        low_gb = 8.0
        high_gb = round(min(total - 2.0, 14.0), 1)
    elif total <= 27.5:
        rec_gb = float(max(12, min(int(math.floor(safe - 2.0)), int(math.floor(total - 6.0)))))
        low_gb = float(max(10, int(round(rec_gb * 0.67))))
        high_gb = float(max(rec_gb + 1.0, int(math.floor(total - 3.0))))
    else:
        rec_gb = float(max(16, min(int(math.floor(safe - 3.0)), int(math.floor(total - 7.0)))))
        low_gb = float(max(12, int(round(rec_gb * 0.75))))
        high_gb = float(max(rec_gb + 2.0, int(math.floor(total - 4.5))))

    low_gb = max(min_custom, min(low_gb, rec_gb))
    high_gb = max(rec_gb, high_gb)
    max_custom_gb = round(max(high_gb, total - (0.5 if total <= 13.5 else 1.3)), 1)
    return {
        "vram_total_gb": round(total, 1),
        "safe_vram_gb": safe,
        "low_gb": round(low_gb, 1),
        "low_flag": _format_vram_budget_gb(low_gb, min_gb=min_custom),
        "recommended_gb": round(rec_gb, 1),
        "recommended_flag": _format_vram_budget_gb(rec_gb, min_gb=min_custom),
        "high_gb": round(high_gb, 1),
        "high_flag": _format_vram_budget_gb(high_gb, min_gb=min_custom),
        "min_custom_gb": min_custom,
        "max_custom_gb": max_custom_gb,
    }


def _compute_streaming_budget(
    vram_total_gb: float,
    safe_vram_gb: float,
    vram_policy: str,
    est_active_gb: float,
    *,
    vram_free_gb: float = 0.0,
    vram_budget_mode: str = "recommended",
    vram_budget_custom_gb: float = 0.0,
    tela_version: str = "",
) -> tuple[str, float, bool, str]:
    """Computes adaptive block-streaming --vram-budget across ALL GPU tiers (6GB~96GB), honoring manual safety lines.
    Returns (budget_flag_str, budget_gb, anti_wddm_triggered, resolved_mode)."""
    presets = compute_vram_budget_presets(vram_total_gb, vram_free_gb, tela_version=tela_version)
    min_gb = float(presets["min_custom_gb"])
    bmode = (vram_budget_mode or "recommended").strip().lower()
    if bmode not in ("recommended", "low", "high", "custom"):
        bmode = "recommended"

    # Explicit user custom GB safety line (always enforced!)
    if bmode == "custom" and float(vram_budget_custom_gb or 0.0) >= min_gb:
        gb = float(vram_budget_custom_gb)
        if vram_total_gb > 0:
            gb = min(float(presets["max_custom_gb"]), max(min_gb, round(gb, 1)))
        else:
            gb = max(min_gb, round(gb, 1))
        return _format_vram_budget_gb(gb, min_gb=min_gb), gb, False, "custom"

    # Explicit low_vram policy constrains recommended/low presets uniformly without inverting tiers
    if vram_policy == "low_vram" and bmode in ("recommended", "low"):
        cap_flag = "4600mb" if 0 < vram_total_gb <= 7.0 else "6gb"
        cap_gb = 4.5 if 0 < vram_total_gb <= 7.0 else 6.0
        low_gb = float(presets["low_gb"])
        if bmode == "low" and low_gb < cap_gb:
            return presets["low_flag"], low_gb, False, "low"
        return cap_flag, cap_gb, False, "low"

    # Explicit "low" conservative safety line (always enforced to reserve headroom for desktop/multitasking)
    if bmode == "low":
        return presets["low_flag"], float(presets["low_gb"]), False, "low"

    if vram_total_gb <= 0:
        return "", 0.0, False, bmode

    # Explicit "high" aggressive safety line (pushes closer to physical VRAM ceiling for max resident blocks)
    if bmode == "high":
        hi_gb = float(presets["high_gb"])
        if vram_total_gb <= 13.5:
            return presets["high_flag"], hi_gb, False, "high"
        if est_active_gb > hi_gb:
            return presets["high_flag"], hi_gb, True, "high"
        return "", 0.0, False, "high"

    # Default "recommended" safety line
    rec_gb = float(presets["recommended_gb"])
    if vram_total_gb <= 13.5:
        return presets["recommended_flag"], rec_gb, False, "recommended"
    if safe_vram_gb <= 0 or est_active_gb > safe_vram_gb:
        return presets["recommended_flag"], rec_gb, True, "recommended"
    return "", 0.0, False, "recommended"


def evaluate_vram_and_window(
    *,
    vram_total_gb: float,
    vram_free_gb: float,
    commit_avail_gb: float,
    ckpt_precision: str,
    dit_quant: str,
    width: int,
    height: int,
    frames: int,
    is_image: bool,
    is_swap: bool,
    has_video_ref: bool,
    ref_img_count: int,
    cfg: float,
    spark_off: bool,
    spark_warmup: float | None,
    has_dwd: bool,
    window_mode: str,
    window_frames: int,
    window_overlap: int,
    vram_policy: str,
    text_int4: bool,
    text_quant: str = "auto",
    text_encoder: str = "",
    prompt_beats: int = 1,
    vram_budget_mode: str = "recommended",
    vram_budget_custom_gb: float = 0.0,
    tela_version: str = "",
) -> dict[str, Any]:
    """L4 + L5 real-VRAM planner: single-pass by default across 6GB~96GB GPUs using adaptive 50-block streaming
    (--vram-budget + --qkv-chunk auto + --preload-codecs off on <=13.5GB); supports manual Low/Recommended/High/Custom
    safety lines. Context windowing for video generation ONLY activates via explicit '||' prompt beats or manual mode."""
    mp_val = (max(256, width) * max(256, height)) / 1_000_000.0
    dur = max(0.5, frames / 24.0) if not is_image else 1.0
    resident_wt_gb = estimate_resident_weight_gb(ckpt_precision, dit_quant)
    n_beats = max(1, int(prompt_beats or 1))

    safe_vram_gb = compute_safe_vram_gb(vram_total_gb, vram_free_gb)

    def _est_act_gb(seg_dur: float) -> float:
        if is_image:
            cfg_m = 1.55 if cfg > 1.0 else 1.0
            ref_m = 1.25 if ref_img_count >= 3 else (1.10 if ref_img_count >= 1 else 1.0)
            return round((0.8 + 0.25 * mp_val) * cfg_m * ref_m, 2)
        mp_sec = mp_val * max(1.0, seg_dur)
        dense_m = 1.45 if (spark_off or (spark_warmup is not None and spark_warmup >= 0.1 and mp_sec >= 5.0)) else 1.0
        cfg_m = 1.65 if cfg > 1.0 else 1.0
        ref_m = (
            (1.25 + 0.04 * min(6, max(0, ref_img_count - 3)))
            if (is_swap or has_video_ref or ref_img_count >= 3)
            else (1.10 if ref_img_count >= 1 else 1.0)
        )
        return round((0.75 + 0.42 * mp_sec) * dense_m * cfg_m * ref_m, 2)

    est_single_act_gb = _est_act_gb(dur)
    est_single_pass_gb = round(resident_wt_gb + est_single_act_gb, 1)

    wf = snap_h3_window_frames(window_frames)
    wo = snap_h3_window_overlap(window_overlap, wf)

    use_window = False
    auto_windowed = False
    single_pass_exceeds = bool(safe_vram_gb > 0 and est_single_pass_gb > safe_vram_gb)

    if not is_image:
        if window_mode == "manual":
            use_window = True
        elif window_mode == "auto":
            if is_swap:
                can_split = frames > wf and not has_dwd
                if can_split and ((dur >= 12.0 and single_pass_exceeds) or dur > 18.0):
                    use_window = True
                    auto_windowed = True
            else:
                if n_beats >= 2 and not has_dwd and frames > 73:
                    wf, wo = compute_window_for_beats(frames, n_beats, wo)
                    use_window = True
                    auto_windowed = True

    actual_windows = count_h3_windows(frames, wf, wo) if use_window else 1
    win_dur = wf / 24.0
    est_window_act_gb = _est_act_gb(win_dur)
    est_window_gb = round(resident_wt_gb + est_window_act_gb, 1)
    est_active_gb = est_window_gb if use_window else est_single_pass_gb
    est_active_act_gb = est_window_act_gb if use_window else est_single_act_gb

    # L5 Adaptive Block-Streaming --vram-budget (honors Low / Recommended / High / Custom safety lines)
    vram_budget, vram_budget_gb, anti_wddm_triggered, resolved_bmode = _compute_streaming_budget(
        vram_total_gb,
        safe_vram_gb,
        vram_policy,
        est_active_gb,
        vram_free_gb=vram_free_gb,
        vram_budget_mode=vram_budget_mode,
        vram_budget_custom_gb=vram_budget_custom_gb,
        tela_version=tela_version,
    )
    custom_near_ceiling = bool(
        resolved_bmode == "custom" and vram_total_gb > 0 and vram_budget_gb > 0 and vram_budget_gb >= vram_total_gb - 1.5
    )

    # Non-streamable working floor (resident=0: keep_mib + 2-block ring + activations)
    eff_prec = ckpt_precision
    dq_low = (dit_quant or "auto").strip().lower()
    if dq_low in ("w4a8", "w4a4", "int4"):
        eff_prec = "int4"
    elif dq_low.startswith("nvfp4"):
        eff_prec = "nvfp4"
    elif dq_low in ("int8", "bf16"):
        eff_prec = dq_low
    keep_ring_gb = 4.5 if eff_prec == "bf16" else (3.1 if eff_prec == "int8" else 2.2)
    est_stream_floor_gb = round(keep_ring_gb + est_active_act_gb, 1)
    stream_floor_tight = bool(
        not is_image and vram_budget and vram_budget_gb > 0 and est_stream_floor_gb > vram_budget_gb + 0.3
    )

    is_int8_like = ckpt_precision in ("int8", "bf16")
    tq_low = _normalize_text_quant(text_quant)
    te_low = (text_encoder or "").strip().lower()
    is_text_4bit = bool(
        text_int4
        or tq_low in ("int4", "w4a8", "nvfp4", "nvfp4a8")
        or ("int4" in te_low or "nvfp4" in te_low or "awq" in te_low)
    )
    need_commit_gb = (16 if is_text_4bit else 28) + (22 if is_int8_like else 13)
    commit_tight = bool(commit_avail_gb > 0 and commit_avail_gb < need_commit_gb)

    mode_cn = {"low": "最低保守", "recommended": "推荐安全", "high": "最高激进", "custom": "手动自定义"}.get(resolved_bmode, "推荐安全")

    if commit_tight:
        level = "err"
        summary = f"提交内存偏紧：当前可用提交 {commit_avail_gb} GB（预计需 ~{need_commit_gb} GB），建议在设置开启 text=int4 或调大虚拟内存。"
    elif stream_floor_tight:
        level = "warn"
        summary = f"流式预算偏紧：当前安全线 ({mode_cn}) = {vram_budget}，但本任务全流式底噪约 ~{est_stream_floor_gb}G（建议降分辨率档位、调高安全线或用 || 分段）。"
    elif custom_near_ceiling:
        level = "warn"
        summary = f"自定义安全线偏高：已设定 --vram-budget {vram_budget}（接近 {vram_total_gb:.0f}G 物理上限，若开浏览器等可能触碰共享内存）。"
    elif not is_image and not is_swap and auto_windowed:
        level = "ok"
        b_note = f" + 按块流式 --vram-budget {vram_budget}({mode_cn})" if vram_budget else ""
        summary = f"按 || 提示词自动分窗：检测到 {n_beats} 段剧情，对齐 {actual_windows} 窗（每窗 {wf}f≈{win_dur:.1f}s，重叠 {wo}f）{b_note}。"
    elif anti_wddm_triggered:
        if not use_window and not is_swap and dur <= 22.0 and not stream_floor_tight:
            level = "ok"
            summary = f"单次整段直出 + 按块流式护航：预计峰值 ~{est_active_gb}G，已按「{mode_cn}」注入 --vram-budget {vram_budget}（已锁定单窗直出、剧情不重复）。"
        elif use_window:
            level = "warn"
            summary = f"防击穿流式保护：单窗峰值约 {est_active_gb}G > 安全显存 {safe_vram_gb}G，已启用滑窗 ({wf}/{wo}帧·{actual_windows}窗) + --vram-budget {vram_budget}。"
        else:
            level = "warn"
            summary = f"防击穿流式保护：单次直出峰值约 {est_active_gb}G > 安全显存 {safe_vram_gb}G，已按「{mode_cn}」注入 --vram-budget {vram_budget}。"
    elif auto_windowed:
        level = "warn"
        summary = f"长片自动滑窗：{mp_val:.2f}MP × {dur:.1f}s 单次预计 {est_single_pass_gb}G，已自动启用滑窗 ({wf}/{wo}帧·{actual_windows}窗)，单窗约 {est_window_gb}G。"
    elif vram_budget:
        level = "ok"
        mode_lbl = f"{mp_val:.1f}MP 单帧" if is_image else (f"手动滑窗 ({actual_windows}窗)" if use_window else "单次整段直出")
        preload_note = " + 按需卸载编解码" if (vram_policy == "low_vram" or (0 < vram_total_gb <= 13.5)) else ""
        summary = f"按块流式护航 ({mode_cn})：{vram_total_gb:.0f}G 显存 · 预算 {vram_budget}{preload_note} · 提交 {commit_avail_gb}G · {mode_lbl}。"
    else:
        level = "ok"
        mode_lbl = f"{mp_val:.1f}MP 单帧直出" if is_image else (f"手动滑窗 ({actual_windows}窗)" if use_window else "单次整段直出")
        summary = f"显存充裕 · {vram_total_gb}G 显存 (安全可用 ~{safe_vram_gb}G · 预计峰值 ~{est_active_gb}G) · 提交 {commit_avail_gb}G · {mode_lbl}"

    return {
        "level": level,
        "summary": summary,
        "vram_total_gb": vram_total_gb,
        "vram_free_gb": vram_free_gb,
        "safe_budget_gb": safe_vram_gb,
        "resident_weight_gb": resident_wt_gb,
        "est_single_pass_gb": est_single_pass_gb,
        "est_window_gb": est_window_gb,
        "est_active_gb": est_active_gb,
        "est_stream_floor_gb": est_stream_floor_gb,
        "stream_floor_tight": stream_floor_tight,
        "custom_near_ceiling": custom_near_ceiling,
        "commit_avail_gb": commit_avail_gb,
        "need_commit_gb": need_commit_gb,
        "commit_tight": commit_tight,
        "use_window": use_window,
        "auto_windowed": auto_windowed,
        "window_frames": wf,
        "window_overlap": wo,
        "prompt_beats": n_beats,
        "actual_windows": actual_windows,
        "vram_budget": vram_budget,
        "vram_budget_gb": vram_budget_gb,
        "vram_budget_mode": resolved_bmode,
        "anti_wddm_triggered": anti_wddm_triggered,
    }


def should_auto_window(vram_total_gb: float, width: int, height: int, seconds: float) -> bool:
    """Backward-compatible wrapper using realistic INT8-safe single-pass limits."""
    plan = evaluate_vram_and_window(
        vram_total_gb=vram_total_gb,
        vram_free_gb=0.0,
        commit_avail_gb=999.0,
        ckpt_precision="int8",
        dit_quant="auto",
        width=width,
        height=height,
        frames=seconds_to_h3_frames(seconds),
        is_image=False,
        is_swap=False,
        has_video_ref=False,
        ref_img_count=0,
        cfg=1.0,
        spark_off=False,
        spark_warmup=None,
        has_dwd=False,
        window_mode="auto",
        window_frames=141,
        window_overlap=39,
        vram_policy="auto",
        text_int4=False,
    )
    return bool(plan["use_window"])


_GUARDED_CLI_FLAGS = {
    "--device",
    "--checkpoint",
    "--quant",
    "--vram-budget",
    "--lora",
    "--dwd-adapter",
    "--sampler",
    "--steps",
    "--knots",
    "--cfg",
    "--shift",
    "--spark",
    "--spark-tau",
    "--spark-warmup",
    "--spark-min-rows",
    "--step-cache",
    "--window-frames",
    "--window-overlap",
    "--window-blend",
    "--window-rope",
    "--gpu-limit",
    "--ref-tokens",
    "--ref-cache",
    "--refmod",
    "--shots",
    "--canvas",
    "--mask",
    "--denoise",
    "--diff-diffusion",
    "--facefix",
    "--preset",
    "--remake",
    "--pins",
    "--keyframe-until",
    "--first-frame",
    "--last-frame",
    "--controlnet",
    "--control",
    "--latent-upscaler",
    "--dial",
    "--spark-reblock-reuse",
}


def _audit_extra_cli_args(extra_tokens: list[str], gpu_cc: int, tela_version: str = "") -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    if not extra_tokens:
        return issues
    overridden: list[str] = []
    for idx, tok in enumerate(extra_tokens):
        low = tok.lower()
        nxt = extra_tokens[idx + 1].lower() if idx + 1 < len(extra_tokens) else ""
        if low in _GUARDED_CLI_FLAGS and low not in overridden:
            overridden.append(low)
        if low == "--quant" and nxt:
            ampere_text_nvfp4_ok = (nxt == "text=nvfp4" and tela_version_at_least(tela_version, (0, 5, 11)) and (gpu_cc == 0 or gpu_cc >= 86))
            if nxt in ("dit=nvfp4", "dit=nvfp4a8", "attn=fp4", "attn-dense=fp4", "attn-sparse=fp4", "text=nvfp4", "text=nvfp4a8") and 0 < gpu_cc < 120 and not ampere_text_nvfp4_ok:
                issues.append({
                    "id": "extra_quant_nvfp4_gpu",
                    "layer": "L0",
                    "severity": "error",
                    "hard": True,
                    "message": f"附加 CLI 中的 `--quant {nxt}` 仅支持 RTX 50 系 (sm_120+)，当前显卡 sm_{gpu_cc} 会直接崩溃。",
                    "fix_label": "清空附加参数",
                    "fix_patch": {"extra_args": ""},
                })
            if nxt in ("attn=fp8", "attn-dense=fp8", "attn-sparse=fp8") and 0 < gpu_cc < 89:
                issues.append({
                    "id": "extra_quant_fp8_ada",
                    "layer": "L0",
                    "severity": "error",
                    "hard": True,
                    "message": f"附加 CLI 中的 `--quant {nxt}` 需 RTX 40 系 Ada 及以上 (sm_89+)，当前显卡 sm_{gpu_cc} 不支持 FP8 注意力。",
                    "fix_label": "清空附加参数",
                    "fix_patch": {"extra_args": ""},
                })
            if nxt in ("dit=w4a4", "vae-video-dec=int4") and gpu_cc >= 90:
                issues.append({
                    "id": "extra_quant_w4a4_sm90",
                    "layer": "L0",
                    "severity": "error",
                    "hard": True,
                    "message": f"附加 CLI 中的 `--quant {nxt}` 在 sm_{gpu_cc} (40/50 系) 已被硬件移除，会直接崩溃。",
                    "fix_label": "清空附加参数",
                    "fix_patch": {"extra_args": ""},
                })
            if nxt in ("vae-video-dec=int8:tile", "vae-video-dec=int4:tile") and tela_version_at_least(tela_version, (0, 4, 16)):
                issues.append({
                    "id": "extra_quant_tile_removed",
                    "layer": "L0",
                    "severity": "error",
                    "hard": True,
                    "message": f"附加 CLI 中的 `--quant {nxt}` 已在 tela v0.4.16+ 移除（现已默认使用无缝羽化解码），继续传入会报错。",
                    "fix_label": "清空附加参数",
                    "fix_patch": {"extra_args": ""},
                })
    if overridden:
        issues.append({
            "id": "extra_args_override",
            "layer": "L6",
            "severity": "warn",
            "hard": False,
            "message": f"附加 CLI 参数包含受保护项 ({', '.join(overridden)})，将追加在命令行末尾并可能覆盖中台保护策略。",
            "fix_label": "清空附加参数",
            "fix_patch": {"extra_args": ""},
        })
    return issues


def _format_cmd_display(cmd: list[str]) -> str:
    return " ".join(f'"{c}"' if (" " in c and not c.startswith('"')) else c for c in cmd)


def _add_conflict(
    conflicts: list[dict[str, Any]],
    *,
    cid: str,
    layer: str,
    severity: str,
    hard: bool,
    message: str,
    fix_label: str = "",
    fix_patch: dict[str, Any] | None = None,
    expert_override: bool = False,
) -> None:
    eff_sev = severity
    if severity == "error" and not hard and expert_override:
        eff_sev = "warn"
    conflicts.append({
        "id": cid,
        "layer": layer,
        "severity": eff_sev,
        "hard": hard,
        "message": message,
        "fix_label": fix_label,
        "fix_patch": fix_patch or {},
    })


def _add_model_readiness(
    conflicts: list[dict[str, Any]],
    scan: dict[str, Any],
    req: Any,
    checkpoint: str,
    preferred_role: str,
    lora: str,
    *,
    use_second_lora: bool = True,
    use_image_vae: bool = False,
) -> None:
    """Use the models that the command compiler selected, including supported fallbacks."""
    def found(value: str, collection: str) -> bool:
        key = str(value or "").replace("\\", "/").casefold()
        if not key:
            return False
        return any(
            key in {str(item.get(field) or "").replace("\\", "/").casefold() for field in ("filename", "abs_path")}
            for item in scan.get(collection, [])
        )

    role_label = {
        "remake_edit": "Viggle 视频编辑主模型",
        "remake_swap": "Viggle 换人主模型",
        "ref2va": "Ref2VA / H3 主模型",
        "fl2va": "FL2VA / H3 主模型",
        "image": "H3 生图主模型",
    }[preferred_role]
    missing: list[str] = []
    if not found(checkpoint, "available_dit"):
        requested = str(req.checkpoint or "").strip()
        missing.append(role_label if requested in ("", "auto") else f"指定主模型 {requested}")
    elif preferred_role in ("remake_edit", "remake_swap") and infer_ckpt_role(checkpoint) != preferred_role:
        missing.append(role_label)
    text = str(getattr(req, "text_encoder", "") or "").strip()
    if text not in ("", "auto"):
        if not found(text, "available_text_encoders"):
            missing.append(f"指定文本编码器 {text}")
    elif not scan.get("available_text_encoders"):
        missing.append("Qwen3-VL 文本编码器")
    installed = {item["id"] for item in scan.get("catalog", []) if item["installed"]}
    if not use_image_vae:
        if "video_vae_int8" not in installed and "video_vae_fp16" not in installed:
            missing.append("视频 VAE")
        if "audio_vae_fp32" not in installed:
            missing.append("音频 VAE")
    if lora not in ("", "auto", "none") and not found(lora, "available_loras"):
        missing.append(f"LoRA {lora}")
    lora2 = str(getattr(req, "lora2", "") or "").strip()
    if use_second_lora:
        norm_extras = _normalize_extra_loras(
            getattr(req, "extra_loras", None),
            legacy_lora2=lora2,
            primary_lora=lora,
        )
        for ex in norm_extras:
            ex_f = str(ex.get("file") or "").strip()
            if ex_f and not found(ex_f, "available_loras"):
                if lora2 and ex_f.casefold() == lora2.casefold():
                    missing.append(f"第二个 LoRA {ex_f}")
                else:
                    missing.append(f"追加 LoRA {ex_f}")
    if use_image_vae:
        image_vae = str(getattr(req, "image_vae", "auto") or "auto").strip()
        if image_vae in ("", "auto"):
            if not scan.get("available_image_vaes"):
                missing.append("2D 生图 VAE")
        elif image_vae.lower() != "off" and not found(image_vae, "available_image_vaes"):
            missing.append(f"指定生图 VAE {image_vae}")
    if missing:
        _add_conflict(conflicts, cid="model_dependencies_missing", layer="L1", severity="error",
                      hard=True, message="缺少或无法读取：" + "、".join(missing))


_READINESS_CONFLICTS = {
    "model_dependencies_missing", "gpu_unsupported", "upscaler_requires_0519",
    "upscaler_ckpt_missing", "upscaler_vae_missing",
    "latent_upscaler_ckpt_missing", "controlnet_ckpt_missing",
    "relayvsr_x4_requires_0520", "latent_upscaler_requires_0520",
    "controlnet_requires_0520", "dial_requires_0520",
    "attn_fp8_requires_ada",
}


def _plan_readiness(plan: dict[str, Any], task_kind: str) -> dict[str, Any]:
    reasons = [c["message"] for c in plan.get("conflicts", [])
               if c["id"] in _READINESS_CONFLICTS or (c["hard"] and c["layer"] == "L0")]
    reasons.extend(c["message"] for c in plan.get("model_conflicts", []))
    if not TELA_EXE.is_file():
        reasons.insert(0, "未找到 Tela 引擎")
    elif not check_cublas_installed():
        reasons.insert(0, "缺少 Tela 所需的 CUDA 运行库")
    if task_kind in ("swap", "upscale") and not (find_tool("ffmpeg") and find_tool("ffprobe")):
        reasons.append("缺少 FFmpeg 或 ffprobe")
    return {"ready": not reasons, "reasons": reasons}


def _validate_l0_l2_l3_common(
    *,
    task_kind: str,  # "video" | "swap" | "image"
    submode: str,
    effective_ckpt: str,
    effective_lora: str,
    lora2_file: str,
    extra_loras: list[dict[str, Any]] | None = None,
    lora_mode: str,
    dwd_adapter: str,
    dit_quant: str,
    text_quant: str = "auto",
    attn_quant: str = "auto",
    vae_dec_quant: str = "int8",
    ref_cache: str = "off",
    swap_engine: str = "ref2va",
    sampler: str,
    steps: int,
    knots_raw: str,
    shift: str,
    cfg: float,
    step_cache: str,
    gpu_cc: int,
    tela_version: str = "",
    models_dir: str,
    expert_override: bool,
    tela_caps: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], str]:
    """Runs L0/L1/L2/L3 priority checks shared across Video, Swap, and Image."""
    conflicts: list[dict[str, Any]] = []
    ckpt_prec = infer_ckpt_precision(effective_ckpt)
    ckpt_role = infer_ckpt_role(effective_ckpt)
    lora_fam = infer_lora_family(effective_lora)
    lora_role = infer_lora_role(effective_lora)
    has_dwd = bool(dwd_adapter and dwd_adapter.strip().lower() not in ("", "none"))
    is_lowbit = ckpt_prec in ("nvfp4", "int4")
    is_remake = task_kind == "swap" and swap_engine in ("viggle_swap", "viggle_edit")

    # Validate knots syntax safely (L3 hard)
    valid_knots = ""
    knot_steps = 0
    if (knots_raw or "").strip():
        try:
            valid_knots = validate_knots_csv(knots_raw)
            knot_steps = len(valid_knots.split(",")) - 1
        except RuntimeError as exc:
            _add_conflict(
                conflicts,
                cid="invalid_knots",
                layer="L3",
                severity="error",
                hard=True,
                message=str(exc),
                fix_label="清空无效 Sigmas",
                fix_patch={"knots": ""},
            )

    # L0: GPU architecture & hardware quant gates
    turing_ok = _is_gpu_cc_supported(75, tela_version=tela_version, tela_caps=tela_caps)
    volta_ok = _is_gpu_cc_supported(70, tela_version=tela_version, tela_caps=tela_caps)
    if gpu_cc > 0 and not _is_gpu_cc_supported(gpu_cc, tela_version=tela_version, tela_caps=tela_caps):
        min_sm = "70" if volta_ok else ("75" if turing_ok else "86")
        _add_conflict(
            conflicts,
            cid="gpu_unsupported",
            layer="L0",
            severity="error",
            hard=True,
            message=(
                f"当前显卡架构 sm_{gpu_cc} 不受当前 Tela 内核支持"
                f"（{'升级 tela v0.5.20+ 并使用含 sm_75 编译版可支持 Turing；' if 75 <= gpu_cc < 86 and not turing_ok else ''}"
                f"{'升级 tela v0.5.20+ 并使用含 sm_70 编译版可支持 Volta；' if 70 <= gpu_cc < 75 and not volta_ok else ''}"
                f"需 sm_{min_sm}+）。"
            ),
        )
    elif 70 <= gpu_cc < 75:
        _add_conflict(
            conflicts,
            cid="gpu_volta_sm70_advisory",
            layer="L0",
            severity="warn",
            hard=False,
            message=(
                f"当前显卡为 Volta 架构 (sm_{gpu_cc})：需使用 tela v0.5.20+ 且包含 sm_70 的自编译构建；"
                "官方预编译包和 NVFP4/FP8 等新特性不适用于 V100。"
            ),
        )
    elif 75 <= gpu_cc < 86:
        _add_conflict(
            conflicts,
            cid="gpu_turing_sm75_advisory",
            layer="L0",
            severity="warn",
            hard=False,
            message=(
                f"当前显卡为 Turing 架构 (sm_{gpu_cc})：tela v0.5.20 已新增 Turing 编译与运行时兼容，"
                "但 GitHub 官方预编译发布包仅含 sm_86/89/120，运行 Turing 需使用含 sm_75 的自编译 tela。"
            ),
        )
    dq = (dit_quant or "auto").strip().lower()
    if (ckpt_prec == "nvfp4" or dq in ("nvfp4", "nvfp4a8")) and 0 < gpu_cc < 120:
        _add_conflict(
            conflicts,
            cid="nvfp4_requires_blackwell",
            layer="L0",
            severity="error",
            hard=True,
            message=f"NVFP4 仅支持 RTX 50 系 Blackwell (sm_120+)，当前显卡为 sm_{gpu_cc}，请换用 INT4/INT8 底座。",
            fix_label="切回自动底座与精度",
            fix_patch={"checkpoint": "auto", "dit_quant": "auto"},
        )
    if dq == "w4a4" and gpu_cc >= 90:
        _add_conflict(
            conflicts,
            cid="w4a4_removed_sm90",
            layer="L0",
            severity="error",
            hard=True,
            message=f"dit=w4a4 在 sm_{gpu_cc} (40/50 系) 已被硬件移除，请改用 dit=auto / w4a8 / nvfp4。",
            fix_label="DiT 精度切回自动",
            fix_patch={"dit_quant": "auto"},
        )
    aq_low = (attn_quant or "auto").strip().lower()
    if aq_low == "fp4":
        if 0 < gpu_cc < 120:
            _add_conflict(
                conflicts,
                cid="attn_fp4_requires_blackwell",
                layer="L0",
                severity="error",
                hard=True,
                message=f"NVFP4 注意力 (`attn=fp4`) 仅支持 RTX 50 系 Blackwell (sm_120+)，当前显卡为 sm_{gpu_cc}。",
                fix_label="注意力精度切回自动",
                fix_patch={"attn_quant": "auto"},
            )
        elif not tela_version_at_least(tela_version, (0, 4, 11)):
            _add_conflict(
                conflicts,
                cid="attn_fp4_requires_tela_0411",
                layer="L0",
                severity="error",
                hard=True,
                message=f"NVFP4 注意力 (`attn=fp4`) 需 tela v0.4.11+（当前本机为 tela {tela_version}），请升级 bin/tela.exe 或切回自动。",
                fix_label="注意力精度切回自动",
                fix_patch={"attn_quant": "auto"},
            )
    elif aq_low == "fp8" and 0 < gpu_cc < 89:
        _add_conflict(
            conflicts,
            cid="attn_fp8_requires_ada",
            layer="L0",
            severity="error",
            hard=True,
            message=f"FP8 注意力 (`attn=fp8`) 需 RTX 40 系 Ada 及以上 (sm_89+)，当前显卡为 sm_{gpu_cc}。",
            fix_label="注意力精度切回自动",
            fix_patch={"attn_quant": "auto"},
        )
    eff_tq = _normalize_text_quant(text_quant)
    ampere_te_nvfp4_ok = eff_tq == "nvfp4" and tela_version_at_least(tela_version, (0, 5, 11)) and gpu_cc >= 86
    if eff_tq in ("nvfp4", "nvfp4a8") and 0 < gpu_cc < 120 and not ampere_te_nvfp4_ok:
        _add_conflict(
            conflicts,
            cid="text_nvfp4_requires_blackwell",
            layer="L0",
            severity="error",
            hard=True,
            message=(
                f"文本编码器量化 `text={eff_tq}` 需 RTX 50 系 (sm_120+){'，或升级 tela v0.5.11+ 以在 RTX 30/40 系 (sm_86+) 运行 NVFP4-AWQ' if eff_tq == 'nvfp4' else ''}，当前显卡为 sm_{gpu_cc}，请在设置切换 auto / w4a8 / int4。"
            ),
        )

    vdq_low = (vae_dec_quant or "").strip().lower()
    if vdq_low == "int4" and gpu_cc >= 90:
        _add_conflict(
            conflicts,
            cid="vae_dec_int4_sm90",
            layer="L0",
            severity="warn",
            hard=False,
            message=f"vae-video-dec=int4 在 sm_{gpu_cc} (40/50 系) 不可用，已自动回退为 int8。",
            fix_label="VAE 解码切为 int8",
            fix_patch={"vae_dec_quant": "int8"},
        )
    elif vdq_low == "int8:bf16" and not tela_version_at_least(tela_version, (0, 4, 16)):
        _add_conflict(
            conflicts,
            cid="vae_dec_bf16_requires_tela_0416",
            layer="L0",
            severity="error",
            hard=True,
            message=f"`vae-video-dec=int8:bf16` 需 tela v0.4.16+（当前为 tela {tela_version}），请升级引擎或切回默认 int8。",
            fix_label="VAE 解码切为 int8",
            fix_patch={"vae_dec_quant": "int8"},
        )

    rc_low = (ref_cache or "off").strip().lower()
    if rc_low not in ("", "off") and not tela_version_at_least(tela_version, (0, 4, 9)):
        _add_conflict(
            conflicts,
            cid="ref_cache_requires_tela_049",
            layer="L0",
            severity="error",
            hard=True,
            message=f"DnA 参考缓存 (`--ref-cache`) 需 tela v0.4.9+（当前为 tela {tela_version}），请升级引擎或关闭参考缓存。",
            fix_label="关闭参考缓存",
            fix_patch={"ref_cache": "off"},
        )

    if is_remake and not tela_version_at_least(tela_version, (0, 4, 19)):
        _add_conflict(
            conflicts,
            cid="viggle_remake_requires_tela_0419",
            layer="L0",
            severity="error",
            hard=True,
            message=f"Viggle Remake 模式 (`--remake` / `--pins`) 需 tela v0.4.19+（当前为 tela {tela_version}），请升级至 tela v0.4.21。",
            fix_label="切回 Ref2VA 换人",
            fix_patch={"swap_engine": "ref2va", "checkpoint": "auto"},
        )

    # L1: Task modality <-> Checkpoint role
    if task_kind in ("video", "image") and ckpt_role in ("remake_swap", "remake_edit"):
        _add_conflict(
            conflicts,
            cid="remake_ckpt_wrong_task",
            layer="L1",
            severity="error",
            hard=True,
            message=f"主模型 `{effective_ckpt}` 属于 Viggle Remake 专用底座，请在「视频换人」页的 Viggle Remake 模式中使用。",
            fix_label="切回自动底座",
            fix_patch={"checkpoint": "auto"},
        )
    elif task_kind in ("video", "swap") and ckpt_role == "image":
        _add_conflict(
            conflicts,
            cid="image_ckpt_in_video",
            layer="L1",
            severity="error",
            hard=True,
            message=f"主模型 `{effective_ckpt}` 是纯静态生图底座 (H3-Image)，无音频/视频流，在视频/换人模式下会直接崩溃。",
            fix_label="切回自动视频底座",
            fix_patch={"checkpoint": "auto"},
        )
    elif task_kind == "video" and submode == "fl2va" and ckpt_role == "ref2va":
        _add_conflict(
            conflicts,
            cid="fl2va_submode_ref_ckpt",
            layer="L1",
            severity="warn",
            hard=False,
            message="当前处于「首尾帧 (FL2VA)」子模式，但主模型为 Ref2VA 底座，首尾帧锁定效果会明显下降。",
            fix_label="自动匹配 FL2VA 底座",
            fix_patch={"checkpoint": "auto"},
        )
    elif task_kind == "video" and submode == "multiref" and ckpt_role == "fl2va":
        _add_conflict(
            conflicts,
            cid="multiref_submode_fl2va_ckpt",
            layer="L1",
            severity="warn",
            hard=False,
            message="当前处于「多参合拍」子模式，但主模型为 FL2VA 底座，建议改用 Ref2VA 底座以保持多图一致性。",
            fix_label="自动匹配 Ref2VA 底座",
            fix_patch={"checkpoint": "auto"},
        )
    elif task_kind == "swap" and is_remake:
        if ckpt_role not in ("remake_swap", "remake_edit"):
            _add_conflict(
                conflicts,
                cid="remake_requires_viggle_ckpt",
                layer="L1",
                severity="error",
                hard=True,
                message=f"Viggle Remake 模式必须使用 Viggle Remake 底座，当前所选 `{effective_ckpt}` 为普通 H3 底座。",
                fix_label="自动匹配 Viggle 底座",
                fix_patch={"checkpoint": "auto"},
            )
        elif swap_engine == "viggle_swap" and ckpt_role == "remake_edit":
            _add_conflict(
                conflicts,
                cid="remake_swap_edit_mismatch",
                layer="L1",
                severity="warn",
                hard=False,
                message="当前处于「Viggle 换人」模式，但底座选择了 `viggle_remake_edit`（视频编辑专用），建议切至「Viggle 视频编辑」或换回 swap 底座。",
                fix_label="切至 Viggle 视频编辑",
                fix_patch={"swap_engine": "viggle_edit"},
            )
        elif swap_engine == "viggle_edit" and ckpt_role == "remake_swap":
            _add_conflict(
                conflicts,
                cid="remake_edit_swap_mismatch",
                layer="L1",
                severity="warn",
                hard=False,
                message="当前处于「Viggle 视频编辑」模式，但底座选择了 `viggle_remake_swap`（换人专用），建议切至「Viggle 换人」或换回 edit 底座。",
                fix_label="切至 Viggle 换人",
                fix_patch={"swap_engine": "viggle_swap"},
            )
    elif task_kind == "swap" and not is_remake and ckpt_role in ("remake_swap", "remake_edit"):
        target_eng = "viggle_edit" if ckpt_role == "remake_edit" else "viggle_swap"
        _add_conflict(
            conflicts,
            cid="ref2va_mode_with_remake_ckpt",
            layer="L1",
            severity="error",
            hard=False,
            message=f"所选 `{effective_ckpt}` 是 Viggle Remake 专用底座，需开启对应的 Viggle Remake 引擎模式（自动配置 6 步曲线与 `--remake on`）。",
            fix_label="切换至 Viggle Remake 模式",
            fix_patch={"swap_engine": target_eng},
            expert_override=expert_override,
        )
    elif task_kind == "swap" and not is_remake and ckpt_role == "fl2va":
        _add_conflict(
            conflicts,
            cid="swap_fl2va_ckpt",
            layer="L1",
            severity="warn",
            hard=False,
            message="视频换人应使用 Ref2VA / Singularity 底座，当前所选为 FL2VA 底座。",
            fix_label="自动匹配 Ref2VA 底座",
            fix_patch={"checkpoint": "auto"},
        )

    # L2: Checkpoint file format <-> dit_quant <-> lora_mode <-> DWD
    if dq not in ("", "auto"):
        if ckpt_prec == "nvfp4" and dq not in ("nvfp4", "nvfp4a8"):
            _add_conflict(
                conflicts,
                cid="quant_mismatch_nvfp4",
                layer="L2",
                severity="error",
                hard=True,
                message=f"所选底座为预量化 NVFP4 文件，但 DiT 精度设为 `{dq}`，引擎仅接受 `nvfp4` / `nvfp4a8`。",
                fix_label="DiT 精度切回自动",
                fix_patch={"dit_quant": "auto"},
            )
        elif ckpt_prec == "int4" and dq not in ("w4a8", "w4a4", "int4"):
            _add_conflict(
                conflicts,
                cid="quant_mismatch_int4",
                layer="L2",
                severity="error",
                hard=True,
                message=f"所选底座为预量化 INT4 文件，但 DiT 精度设为 `{dq}`，引擎仅接受 `w4a8`。",
                fix_label="DiT 精度切回自动",
                fix_patch={"dit_quant": "auto"},
            )
        elif ckpt_prec == "int8" and dq in ("nvfp4", "nvfp4a8", "w4a8", "w4a4", "int4"):
            _add_conflict(
                conflicts,
                cid="quant_mismatch_int8",
                layer="L2",
                severity="error",
                hard=True,
                message=f"所选底座为 INT8 文件，不能直接以 `{dq}` 运行（需在模型管家先量化导出 NVFP4/INT4 文件）。",
                fix_label="DiT 精度切回自动",
                fix_patch={"dit_quant": "auto"},
            )

    norm_extra_loras = list(extra_loras or [])
    if not norm_extra_loras and lora2_file and lora2_file.strip().lower() not in ("", "none"):
        norm_extra_loras = [{"file": lora2_file.strip(), "strength": 1.0, "mode": lora_mode}]
    has_any_lora = (effective_lora or "none").strip().lower() not in ("", "none") or bool(norm_extra_loras)
    any_fold_mode = (lora_mode or "auto").strip().lower() == "fold" or any(
        str(ex.get("mode") or "").strip().lower() == "fold" for ex in norm_extra_loras
    )
    if is_lowbit and has_any_lora and any_fold_mode:
        _add_conflict(
            conflicts,
            cid="lowbit_lora_fold",
            layer="L2",
            severity="error",
            hard=True,
            message="NVFP4 / INT4 预量化底座不支持 `:fold` 融合挂载 LoRA，必须使用 `:branch` 模式。",
            fix_label="LoRA 模式切为 branch",
            fix_patch={"lora_mode": "branch", "extra_lora_mode": "branch"},
        )

    stacked_accel: list[str] = []
    if lora_fam in ("pika", "pika_8step", "lightx2v", "anyflow2"):
        stacked_accel.append(effective_lora)
    for ex in norm_extra_loras:
        ex_f = str(ex.get("file") or "").strip()
        if infer_lora_family(ex_f) in ("pika", "pika_8step", "lightx2v", "anyflow2"):
            stacked_accel.append(ex_f)
    if len(stacked_accel) >= 2:
        _add_conflict(
            conflicts,
            cid="multi_accel_lora_stack",
            layer="L3",
            severity="error",
            hard=False,
            message=f"同时叠加了多个步数加速/蒸馏 LoRA（{', '.join(stacked_accel[:3])}），可能导致画面过曝或运动塌陷；建议只保留 1 个加速 LoRA，其余改挂普通风格/角色 LoRA。",
            fix_label="只保留主 LoRA",
            fix_patch={"lora2": "", "extra_loras": []},
            expert_override=expert_override,
        )

    if has_dwd:
        if is_lowbit or ckpt_role != "fl2va":
            scan = scan_models_directory(Path(models_dir) if models_dir else None, gpu_cc=gpu_cc, tela_version=tela_version)
            fl2va_int8 = next(
                (d["filename"] for d in scan.get("available_dit", []) if d["role"] == "fl2va" and d["precision"] == "int8"),
                "",
            )
            fix_p = {"checkpoint": fl2va_int8} if fl2va_int8 else {"dwd_adapter": ""}
            fix_l = "切至 FL2VA INT8 底座" if fl2va_int8 else "关闭 DWD 适配器"
            _add_conflict(
                conflicts,
                cid="dwd_requires_fl2va_int8",
                layer="L2",
                severity="error",
                hard=True,
                message="pi-H3 1.5 DWD 适配器仅支持非低比特的 FL2VA INT8/BF16 底座（不能与 NVFP4/INT4 或 Ref2VA 混用）。",
                fix_label=fix_l,
                fix_patch=fix_p,
            )
        if has_any_lora:
            _add_conflict(
                conflicts,
                cid="dwd_with_lora",
                layer="L2",
                severity="error",
                hard=False,
                message="启用 pi-H3 DWD 4 步模式时不应同时叠加主/副 LoRA（可能触发 DiT adapter overlay 冲突或崩坏）。",
                fix_label="清空主/副 LoRA",
                fix_patch={"lora": "none", "lora2": "", "extra_loras": []},
                expert_override=expert_override,
            )
        samp_low = (sampler or "auto").strip().lower()
        if samp_low not in ("", "auto", "piflow") or valid_knots or (steps > 0 and steps != 4) or cfg > 1.0:
            _add_conflict(
                conflicts,
                cid="dwd_sampling_mismatch",
                layer="L3",
                severity="error",
                hard=False,
                message="pi-H3 DWD 需配合 `piflow` 采样器 + `4 步` + `CFG=1.0`（且留空手动 Sigmas）。",
                fix_label="套用 pi-H3 4步标准采样",
                fix_patch={"sampler": "piflow", "steps": 4, "knots": "", "shift": "", "cfg": 1.0, "step_cache": "off"},
                expert_override=expert_override,
            )

    # L3: Pipeline / LoRA <-> Sampler / Knots / Shift / CFG / TeaCache
    samp_low = (sampler or "auto").strip().lower()
    sc_low = (step_cache or "off").strip().lower()
    is_omni = _infer_is_fasth3_omni(effective_ckpt)

    if samp_low not in ("", "auto", "lcm", "euler", "piflow"):
        if samp_low not in VALID_SAMPLERS:
            _add_conflict(
                conflicts,
                cid="invalid_sampler",
                layer="L3",
                severity="error",
                hard=True,
                message=f"不支持的采样器：`{sampler}`（可选 lcm / euler / piflow / euler_ancestral / res_2s / res_multistep / dpmpp_2m / dpmpp_2m_sde / er_sde / dpmpp_3m_sde）。",
                fix_label="切回自动采样器",
                fix_patch={"sampler": "auto"},
            )
        elif samp_low == "res_multistep" and not tela_version_at_least(tela_version, (0, 5, 3)):
            _add_conflict(
                conflicts,
                cid="sampler_requires_053",
                layer="L0",
                severity="error",
                hard=True,
                message=f"采样器 `{samp_low}` 需 tela v0.5.3+（当前本机为 tela {tela_version}），请升级引擎或切回 `euler`。",
                fix_label="切回 euler",
                fix_patch={"sampler": "euler"},
            )
        elif samp_low == "res_2s":
            if isinstance(tela_caps, dict) and "res_2s" in tela_caps:
                res2s_ok = bool(tela_caps.get("res_2s"))
            else:
                res2s_ok = bool(compute_tela_capabilities(tela_version, probe_cli=True).get("res_2s"))
            if not res2s_ok:
                _add_conflict(
                    conflicts,
                    cid="sampler_requires_0519",
                    layer="L0",
                    severity="error",
                    hard=True,
                    message=f"采样器 `res_2s` 需 tela main / v0.5.19+（当前本机为 tela {tela_version}），请升级引擎或切回 `euler`。",
                    fix_label="切回 euler",
                    fix_patch={"sampler": "euler"},
                )
        elif samp_low != "res_multistep" and not tela_version_at_least(tela_version, (0, 5, 5)):
            _add_conflict(
                conflicts,
                cid="sampler_requires_055",
                layer="L0",
                severity="error",
                hard=True,
                message=f"采样器 `{samp_low}` 需 tela v0.5.5+（当前本机为 tela {tela_version}），请升级引擎或切回 `euler`。",
                fix_label="切回 euler",
                fix_patch={"sampler": "euler"},
            )

    if task_kind == "image" and ckpt_role == "image" and lora_fam in ("pika", "pika_8step", "lightx2v", "codecopsd", "dwd"):
        _add_conflict(
            conflicts,
            cid="video_lora_on_image_ckpt",
            layer="L3",
            severity="error",
            hard=False,
            message=f"原生 H3-Image 生图底座已内置 6 步 PDD，不能挂视频加速 LoRA (`{effective_lora}`)。",
            fix_label="切为不使用 LoRA",
            fix_patch={"lora": "none"},
            expert_override=expert_override,
        )

    if task_kind in ("video", "swap") and lora_fam in ("codecopsd", "dwd"):
        _add_conflict(
            conflicts,
            cid="special_adapter_as_main_lora",
            layer="L3",
            severity="error",
            hard=True,
            message=f"`{effective_lora}` 属于专用适配器（CodecOPSD / DWD），请勿放在「主 LoRA」槽位。",
            fix_label="主 LoRA 切回自动",
            fix_patch={"lora": "auto"},
        )
    elif task_kind in ("video", "swap") and lora_role in ("fl2va", "ref2va") and ckpt_role in ("fl2va", "ref2va") and lora_role != ckpt_role:
        _add_conflict(
            conflicts,
            cid="lora_ckpt_role_mismatch",
            layer="L3",
            severity="error",
            hard=False,
            message=f"底座是 {ckpt_role.upper()}，但主 LoRA `{effective_lora}` 属于 {lora_role.upper()} 路线，跨线混挂会导致画面崩坏。",
            fix_label="自动匹配同线 LoRA",
            fix_patch={"lora": "auto"},
            expert_override=expert_override,
        )

    if task_kind in ("video", "swap") and not has_dwd and not is_remake:
        if lora_fam == "pika":
            if (valid_knots and knot_steps != 6) or (samp_low in ("euler", "piflow")) or (steps > 0 and steps != 6):
                _add_conflict(
                    conflicts,
                    cid="pika_sampling_conflict",
                    layer="L3",
                    severity="error",
                    hard=False,
                    message=f"Pika Flex 6 步蒸馏 LoRA 与当前采样参数冲突（采样器={samp_low or 'auto'}，Sigmas={knot_steps or steps}步），会严重拖慢且过采样发糊。",
                    fix_label="一键对齐 Pika 6步配置",
                    fix_patch={
                        "sampler": "lcm",
                        "steps": 0,
                        "knots": PIKA_6STEP_KNOTS,
                        "shift": "",
                        "cfg": 1.0,
                        "step_cache": "off",
                        "spark_tau": None,
                        "spark_warmup": None,
                        "spark_min_rows": None,
                    },
                    expert_override=expert_override,
                )
            if cfg > 1.0:
                _add_conflict(
                    conflicts,
                    cid="distill_cfg_gt_1",
                    layer="L3",
                    severity="error",
                    hard=False,
                    message="Pika 6 步蒸馏 LoRA 在 CFG=1.0 下训练，拉高 CFG 会导致画面过曝/畸变且耗时翻倍。",
                    fix_label="CFG 归 1.0",
                    fix_patch={"cfg": 1.0},
                    expert_override=expert_override,
                )
            if sc_low != "off":
                _add_conflict(
                    conflicts,
                    cid="teacache_on_short_steps",
                    layer="L3",
                    severity="warn",
                    hard=False,
                    message="6 步蒸馏流开启 TeaCache 跳步极易丢细节或闪烁，建议关闭。",
                    fix_label="关闭 TeaCache",
                    fix_patch={"step_cache": "off"},
                )
        elif lora_fam == "lightx2v":
            if valid_knots or samp_low in ("lcm", "piflow") or (steps > 0 and steps != 8):
                _add_conflict(
                    conflicts,
                    cid="lightx2v_sampling_conflict",
                    layer="L3",
                    severity="error",
                    hard=False,
                    message="LightX2V 8 步 LoRA 需配合 `euler + 8 步 + Shift 6/3`（残留手动 Sigmas 会吞掉 Shift 并错配步数）。",
                    fix_label="一键对齐 LightX2V 8步",
                    fix_patch={
                        "sampler": "euler",
                        "steps": 8,
                        "knots": "",
                        "shift": "6/3",
                        "cfg": 1.0,
                        "step_cache": "off",
                        "spark_tau": None,
                        "spark_warmup": None,
                        "spark_min_rows": None,
                    },
                    expert_override=expert_override,
                )
            if cfg > 1.0:
                _add_conflict(
                    conflicts,
                    cid="distill_cfg_gt_1",
                    layer="L3",
                    severity="error",
                    hard=False,
                    message="LightX2V 8 步蒸馏 LoRA 要求 CFG=1.0，拉高 CFG 会画质崩坏且耗时翻倍。",
                    fix_label="CFG 归 1.0",
                    fix_patch={"cfg": 1.0},
                    expert_override=expert_override,
                )
            if sc_low != "off":
                _add_conflict(
                    conflicts,
                    cid="teacache_on_short_steps",
                    layer="L3",
                    severity="warn",
                    hard=False,
                    message="8 步蒸馏流不建议叠加 TeaCache 跳步，易产生闪烁残影。",
                    fix_label="关闭 TeaCache",
                    fix_patch={"step_cache": "off"},
                )
        elif lora_fam == "anyflow2":
            if samp_low in ("lcm", "piflow") or (steps > 0 and steps not in (4, 6, 8)):
                _add_conflict(
                    conflicts,
                    cid="anyflow2_sampling_conflict",
                    layer="L3",
                    severity="warn",
                    hard=False,
                    message="AnyFlow 2.0 推荐使用 `euler + 4/6/8 步 + Shift 12/3 + CFG=1.0`。",
                    fix_label="对齐 AnyFlow 2.0 4步",
                    fix_patch={"sampler": "euler", "steps": 4, "knots": "", "shift": "12/3", "cfg": 1.0, "step_cache": "off"},
                )
            if cfg > 1.0:
                _add_conflict(
                    conflicts,
                    cid="distill_cfg_gt_1",
                    layer="L3",
                    severity="error",
                    hard=False,
                    message="AnyFlow 2.0 连续轨蒸馏在 CFG=1.0 下训练，拉高 CFG 会过曝或破坏运动轨迹。",
                    fix_label="CFG 归 1.0",
                    fix_patch={"cfg": 1.0},
                    expert_override=expert_override,
                )
        elif lora_fam == "none":
            if samp_low in ("lcm", "piflow"):
                _add_conflict(
                    conflicts,
                    cid="native_wrong_sampler",
                    layer="L3",
                    severity="error",
                    hard=False,
                    message=f"未挂载蒸馏 LoRA / DWD 适配器，不能使用 `{samp_low}` 采样器，请切回 `euler`。",
                    fix_label="切回 euler 采样器",
                    fix_patch={"sampler": "euler"},
                    expert_override=expert_override,
                )
            if not is_omni and ((valid_knots and knot_steps <= 8) or (not valid_knots and 0 < steps < 10)):
                _add_conflict(
                    conflicts,
                    cid="native_too_few_steps",
                    layer="L3",
                    severity="error",
                    hard=False,
                    message=f"无加速 LoRA 原生去噪仅跑 {knot_steps or steps} 步（疑似残留 6 步 Pika 曲线）无法收敛，建议用 CZX 15步或原生 25步。",
                    fix_label="切为原生 25步 + TeaCache",
                    fix_patch={"sampler": "euler", "knots": "", "steps": 25, "step_cache": "tea", "cfg": 1.0},
                    expert_override=expert_override,
                )

    if valid_knots and steps > 0:
        _add_conflict(
            conflicts,
            cid="knots_overrides_steps",
            layer="L3",
            severity="info",
            hard=False,
            message=f"已填写手动 Sigmas（{knot_steps} 步），其优先级高于步数框（{steps} 步），执行时以 Sigmas 为准。",
        )

    return conflicts, valid_knots


def _parse_window_blend(raw: str) -> tuple[str, str]:
    """Validate `auto | average | pin[:carry] | warmup[:steps[:carry]]` for tela v0.5.1."""
    val = (raw or "auto").strip().lower()
    if not val:
        return "auto", ""
    parts = val.split(":")
    mode = parts[0]
    if mode in ("auto", "average"):
        if len(parts) > 1:
            return "auto", f"`--window-blend {mode}` 不接收额外冒号参数。"
        return mode, ""
    if mode == "pin":
        if len(parts) > 2:
            return "auto", "pin 模式格式应为 `pin` 或 `pin:<carry帧数|full|auto>`。"
        if len(parts) == 2 and parts[1]:
            c = parts[1]
            if c not in ("auto", "full"):
                if not c.isdigit() or int(c) < 5:
                    return "auto", "`pin:<carry>` 的 carry 帧数必须 >= 5（或填 auto / full）。"
        return val, ""
    if mode == "warmup":
        if len(parts) > 3:
            return "auto", "warmup 模式格式应为 `warmup[:steps[:carry]]`（例如 `warmup` 或 `warmup:4:5`）。"
        if len(parts) >= 2 and parts[1] and parts[1] != "auto":
            if not parts[1].isdigit() or int(parts[1]) < 1:
                return "auto", "`warmup:<steps>` 的顺序步数必须 >= 1（若需 0 步请改用 average）。"
        if len(parts) == 3 and parts[2] and parts[2] != "auto":
            if not parts[2].isdigit() or int(parts[2]) < 5:
                return "auto", "`warmup:<steps>:<carry>` 的 carry 帧数必须 >= 5（或留空）。"
        return val, ""
    return "auto", f"不支持的接缝融合策略：{raw}（可选 auto / average / pin / warmup）。"


def _build_mask_cli_spec(mask_path: str, *, invert: bool = False, grow: int = 0, feather: int = 0) -> str:
    mp = (mask_path or "").strip()
    if not mp:
        return ""
    spec = mp
    if invert:
        spec += ":invert"
    g = int(grow or 0)
    if g > 0:
        spec += f":grow={g}"
    f = int(feather or 0)
    if f > 0:
        spec += f":feather={f}"
    return spec


def _parse_refmod_entries(raw_items: list[Any], *, scan_refmods: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    meta_by_name: dict[str, dict[str, Any]] = {}
    for r in (scan_refmods or []):
        if not isinstance(r, dict):
            continue
        for key in (
            str(r.get("name") or ""),
            str(r.get("rel_stem") or ""),
            Path(str(r.get("filename") or "")).stem,
        ):
            k_low = key.strip().replace("\\", "/").lower()
            if k_low and k_low not in meta_by_name:
                meta_by_name[k_low] = r
    entries: list[dict[str, Any]] = []
    for item in raw_items or []:
        name = ""
        strength = 1.0
        copies = 1
        if isinstance(item, dict):
            name = str(item.get("name") or item.get("path") or "").strip()
            try:
                strength = float(item.get("strength") if item.get("strength") is not None else 1.0)
            except (TypeError, ValueError):
                strength = 1.0
            try:
                copies = int(item.get("copies") if item.get("copies") is not None else 1)
            except (TypeError, ValueError):
                copies = 1
        elif isinstance(item, str) and item.strip():
            raw_s = item.strip()
            tail_start = max(raw_s.rfind("/"), raw_s.rfind("\\")) + 1
            tail = raw_s[tail_start:]
            pieces = tail.split(":")
            name = raw_s[:tail_start] + pieces[0]
            if len(pieces) >= 2 and pieces[1]:
                try:
                    strength = float(pieces[1])
                except ValueError:
                    strength = 1.0
            if len(pieces) >= 3 and pieces[2]:
                try:
                    copies = int(pieces[2])
                except ValueError:
                    copies = 1
        name = name.strip()
        if not name or name.lower() in ("none", "off"):
            continue
        strength = max(0.0, min(1.0, strength))
        copies = max(1, min(10, copies))
        cli_name = name
        rel_key = name.replace("\\", "/").lower()
        if rel_key.endswith(".safetensors"):
            rel_key = rel_key[:-12]
        stem_low = Path(name).stem.lower()
        rm_info = meta_by_name.get(rel_key) or meta_by_name.get(stem_low, {})
        has_visual = bool(rm_info.get("has_visual", True))
        if rm_info:
            abs_p = str(rm_info.get("abs_path") or "").strip()
            if abs_p and (rm_info.get("from_fallback") or ("/" in str(rm_info.get("filename") or ""))):
                cli_name = abs_p.replace("\\", "/")
            elif rm_info.get("name"):
                cli_name = str(rm_info["name"])
        spec = cli_name
        if copies != 1:
            spec = f"{cli_name}:{strength:g}:{copies}"
        elif abs(strength - 1.0) > 1e-6:
            spec = f"{cli_name}:{strength:g}"
        entries.append({"name": name, "spec": spec, "has_visual": has_visual})
    return entries


def _normalize_shots_payload(
    raw_shots: list[dict[str, Any]],
    *,
    shots_follow_first: bool = True,
    scan_refmods: list[dict[str, Any]] | None = None,
    global_refmod_specs: list[str] | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    normalized: list[dict[str, Any]] = []
    errors: list[str] = []
    first_cfg: float | None = None
    any_shot_refmod = False
    for idx, sh in enumerate(raw_shots or [], 1):
        if not isinstance(sh, dict):
            errors.append(f"第 {idx} 镜格式必须是对象。")
            continue
        prompt = str(sh.get("prompt") or "").strip()
        if not prompt:
            errors.append(f"第 {idx} 镜缺少提示词 prompt。")
            continue
        obj: dict[str, Any] = {"prompt": prompt}
        if str(sh.get("prompt_neg") or "").strip():
            obj["prompt_neg"] = str(sh.get("prompt_neg") or "").strip()
        if sh.get("frames") is not None and str(sh.get("frames")).strip():
            try:
                fval = int(sh.get("frames"))
            except (TypeError, ValueError):
                fval = 0
            if fval < 5:
                errors.append(f"第 {idx} 镜 frames 必须 >= 5。")
            else:
                obj["frames"] = fval
        else:
            try:
                sec = float(sh.get("seconds") if sh.get("seconds") is not None else 5.0)
            except (TypeError, ValueError):
                sec = 0.0
            if sec <= 0 or not math.isfinite(sec):
                errors.append(f"第 {idx} 镜时长 seconds 必须大于 0。")
            elif sec > 120.0:
                # render_spec.cpp: 'seconds' must be in (0, 120]
                errors.append(f"第 {idx} 镜时长 seconds 不能超过 120 秒（当前 {sec:g}s）。")
            else:
                obj["seconds"] = sec
        if sh.get("seed") is not None and str(sh.get("seed")).strip() != "":
            try:
                obj["seed"] = int(sh.get("seed"))
            except (TypeError, ValueError):
                errors.append(f"第 {idx} 镜种子 seed 格式无效。")
        if sh.get("cfg") is not None and str(sh.get("cfg")).strip() != "":
            try:
                cval = float(sh.get("cfg"))
                if not math.isfinite(cval):
                    raise ValueError("non-finite")
            except (TypeError, ValueError):
                errors.append(f"第 {idx} 镜 CFG 数值无效。")
                cval = None
            if cval is not None:
                if idx == 1:
                    first_cfg = cval
                obj["cfg"] = first_cfg if (shots_follow_first and first_cfg is not None) else cval
        elif shots_follow_first and idx > 1 and first_cfg is not None:
            obj["cfg"] = first_cfg
        if sh.get("chain") is not None:
            obj["chain"] = bool(sh.get("chain"))
        if str(sh.get("first_frame") or "").strip():
            obj["first_frame"] = str(sh.get("first_frame") or "").strip()
        if str(sh.get("last_frame") or "").strip():
            obj["last_frame"] = str(sh.get("last_frame") or "").strip()
        rm = sh.get("refmod") if sh.get("refmod") is not None else sh.get("refmods")
        if isinstance(rm, list):
            rms = [e["spec"] for e in _parse_refmod_entries(rm, scan_refmods=scan_refmods)]
            if rms:
                obj["refmod"] = rms
                any_shot_refmod = True
        elif isinstance(rm, str) and rm.strip().lower() in ("none", "off"):
            # Explicit per-shot reset (idempotent across re-normalization rounds).
            obj["refmod"] = "none"
            any_shot_refmod = True
        elif isinstance(rm, str) and rm.strip():
            rms = [
                e["spec"]
                for e in _parse_refmod_entries([x.strip() for x in rm.split(",") if x.strip()], scan_refmods=scan_refmods)
            ]
            if rms:
                obj["refmod"] = rms
                any_shot_refmod = True
        rf = sh.get("ref")
        if isinstance(rf, list):
            rfs = [str(x).strip() for x in rf if str(x).strip()]
            if rfs:
                obj["ref"] = rfs
        elif isinstance(rf, str) and rf.strip():
            obj["ref"] = rf.strip()
        # Preserve per-shot sampling overrides verbatim (each key is a valid per-shot
        # spec field in render_spec.cpp); shot-1 sampling already flows through
        # follow_first handling in compile_video_plan.
        for str_key in ("lora", "sampler", "knots"):
            str_v = sh.get(str_key)
            if str_v is not None and str(str_v).strip():
                obj[str_key] = str(str_v).strip()
        # `--shift` requires `video/audio` (two positive floats) — normalize a bare
        # scalar to "X/3" and reject invalid pairs instead of crashing h3/options.cpp.
        shift_raw = str(sh.get("shift") or "").strip() if sh.get("shift") is not None else ""
        if shift_raw:
            if "/" not in shift_raw:
                try:
                    shift_scalar = float(shift_raw)
                except ValueError:
                    shift_scalar = 0.0
                if shift_scalar > 0 and math.isfinite(shift_scalar):
                    obj["shift"] = f"{shift_scalar:g}/3"
                else:
                    errors.append(f"第 {idx} 镜 shift 数值无效。")
            else:
                shift_a_str, _, shift_b_str = shift_raw.partition("/")
                try:
                    shift_a = float(shift_a_str)
                    shift_b = float(shift_b_str)
                except ValueError:
                    shift_a = shift_b = 0.0
                if (
                    shift_a > 0
                    and shift_b > 0
                    and math.isfinite(shift_a)
                    and math.isfinite(shift_b)
                ):
                    obj["shift"] = shift_raw
                else:
                    errors.append(f"第 {idx} 镜 shift 数值无效。")
        if sh.get("steps") is not None and str(sh.get("steps")).strip() != "":
            try:
                steps_val = int(sh.get("steps"))
            except (TypeError, ValueError):
                steps_val = None
                errors.append(f"第 {idx} 镜 steps 数值无效。")
            if steps_val is not None:
                if steps_val < 1:
                    errors.append(f"第 {idx} 镜 steps 必须大于 0。")
                else:
                    obj["steps"] = steps_val
        normalized.append(obj)
    # render.cpp keeps engine option state across shots: once any shot sets a refmod,
    # later shots without one would silently inherit it. Reset explicitly (fall back
    # to the global refmod list when one is attached to the whole storyboard).
    if any_shot_refmod:
        fallback_specs = [str(s) for s in (global_refmod_specs or []) if str(s).strip()]
        for obj in normalized:
            if not obj.get("refmod"):
                obj["refmod"] = list(fallback_specs) if fallback_specs else "none"
    return normalized, errors


def _build_upscaler_cli_spec(
    *,
    upscaler: str,
    scale: float,
    quant: str,
    detail: float,
    interval: int,
    color_fix: str,
    batch_size: int,
    overlap: int,
    tile: int,
    tile_overlap: int,
    noise: float,
    seed: int,
    scan: dict[str, Any],
    models_dir: str,
    doc: dict[str, Any],
    conflicts: list[dict[str, Any]],
    is_standalone: bool = False,
) -> tuple[str, str]:
    """Builds validated `--upscaler` CLI spec for RelayVSR / SeedVR2 (chained or standalone)."""
    raw = (upscaler or "off").strip()
    low = raw.lower()
    if not raw or low in ("off", "none"):
        return "", ""
    tela_ver = str(doc.get("tela_version") or "")
    caps = doc.get("tela_caps") if isinstance(doc.get("tela_caps"), dict) else compute_tela_capabilities(tela_ver, probe_cli=True)
    if not caps.get("upscaler"):
        _add_conflict(
            conflicts,
            cid="upscaler_requires_0519",
            layer="L0",
            severity="error",
            hard=True,
            message=f"内置超分 (`--upscaler` RelayVSR / SeedVR2) 需 tela main / v0.5.19+（当前为 tela {tela_ver or '未知'}），请先升级 bin/tela.exe。",
            fix_label="关闭超分" if not is_standalone else "",
            fix_patch={"upscaler": "off"} if not is_standalone else None,
        )

    is_relay = low in ("relayvsr", "relayvsr-x2", "relayvsr-x4") or "relayvsr" in low
    fam = "relayvsr" if is_relay else "seedvr2"
    sc_in = float(scale if scale and scale > 0 else 2.0)
    want_relay_x4 = is_relay and (
        "x4" in low or "_4x" in low or (low == "relayvsr" and abs(sc_in - 4.0) < 1e-3)
    )
    up_list = scan.get("available_upscalers") or []
    matched_entry: dict[str, Any] = {}
    for u in up_list:
        fn = str(u.get("filename") or "")
        if not fn:
            continue
        fn_low = fn.lower()
        if raw.lower() == fn_low or raw.lower() == Path(fn).name.lower():
            matched_entry = u
            break
    if matched_entry and str(matched_entry.get("family") or "").lower() == "relayvsr":
        if int(matched_entry.get("scale_factor") or 2) == 4 or "x4" in str(matched_entry.get("filename") or "").lower():
            want_relay_x4 = True
    if want_relay_x4 and not caps.get("relayvsr_x4"):
        _add_conflict(
            conflicts,
            cid="relayvsr_x4_requires_0520",
            layer="L0",
            severity="error",
            hard=True,
            message=f"RelayVSR ×4 超分权重需 tela v0.5.20+（当前为 tela {tela_ver or '未知'}），请先升级引擎或改用 RelayVSR ×2。",
            fix_label="改用 RelayVSR ×2",
            fix_patch={"upscaler": "off"} if not is_standalone else {"upscaler": "relayvsr-x2", "scale": 2.0},
        )
    if not matched_entry:
        # Prefer exact family+variant (e.g. relayvsr-x4 -> scale_factor 4, seedvr2-3b -> 3b, seedvr2-7b -> 7b).
        for u in up_list:
            ufam = str(u.get("family") or "").lower()
            uvar = str(u.get("variant") or "").lower()
            fn_low = str(u.get("filename") or "").lower()
            usc = int(u.get("scale_factor") or (4 if "x4" in fn_low else 2))
            if is_relay and ufam == "relayvsr":
                if want_relay_x4 and usc == 4:
                    matched_entry = u
                    break
                if (not want_relay_x4) and usc == 2:
                    matched_entry = u
                    break
            if low == "seedvr2-3b" and ufam == "seedvr2" and uvar == "3b":
                matched_entry = u
                break
            if low == "seedvr2-7b" and ufam == "seedvr2" and uvar == "7b":
                matched_entry = u
                break
        if not matched_entry and low == "seedvr2":
            for pref_var in ("3b", "7b", ""):
                for u in up_list:
                    ufam = str(u.get("family") or "").lower()
                    uvar = str(u.get("variant") or "").lower()
                    if ufam == "seedvr2" and (not pref_var or uvar == pref_var):
                        matched_entry = u
                        break
                if matched_entry:
                    break
        if not matched_entry and not is_relay:
            for u in up_list:
                fn_low = str(u.get("filename") or "").lower()
                if low != "seedvr2" and low in fn_low:
                    matched_entry = u
                    break

    if matched_entry:
        if matched_entry.get("from_fallback") or ("/" in str(matched_entry.get("filename") or "")):
            base_token = str(matched_entry.get("abs_path") or matched_entry["filename"]).replace("\\", "/")
        else:
            base_token = str(matched_entry["filename"]).replace("\\", "/")
    else:
        if want_relay_x4:
            base_token = "relayvsr-x4"
        elif low in ("relayvsr", "relayvsr-x2", "seedvr2", "seedvr2-3b", "seedvr2-7b"):
            base_token = low
        else:
            base_token = raw.replace("\\", "/")

    vae_cat_id = "relayvsr_x4_vae" if want_relay_x4 else ("relayvsr_x2_vae" if is_relay else "seedvr2_ema_vae")
    vae_nested = _resolve_nested_catalog_vae(scan, vae_cat_id, models_dir)
    matched_vae_entry = None
    want_vae_sc = 4 if want_relay_x4 else 2
    for ve in scan.get("available_upscaler_vaes") or []:
        if str(ve.get("family") or "").lower() != fam:
            continue
        if is_relay:
            ve_fn_low = str(ve.get("filename") or "").lower()
            ve_sc = int(ve.get("scale_factor") or (4 if "x4" in ve_fn_low else 2))
            if ve_sc != want_vae_sc:
                continue
        matched_vae_entry = ve
        if not vae_nested and ve.get("abs_path"):
            fname_v = str(ve.get("filename") or "")
            try:
                in_top_vae = bool(models_dir) and Path(str(ve["abs_path"])).parent.resolve() == (Path(models_dir) / "vae").resolve()
            except OSError:
                in_top_vae = "/" not in fname_v
            if not in_top_vae:
                vae_nested = str(ve["abs_path"])
        break

    has_up_ckpt = bool(matched_entry) or (bool(raw) and Path(raw).is_file())
    if caps.get("upscaler") and not has_up_ckpt:
        pkg_label = "RelayVSR ×4" if want_relay_x4 else ("RelayVSR ×2" if is_relay else ("SeedVR2 7B Sharp" if "7b" in low else "SeedVR2 3B"))
        _add_conflict(
            conflicts,
            cid="upscaler_ckpt_missing",
            layer="L1",
            severity="error",
            hard=True,
            message=f"未检测到 `{pkg_label}` 超分模型权重，请先在「模型管家」一键下载配套超分包。",
            fix_label="关闭超分" if not is_standalone else "",
            fix_patch={"upscaler": "off"} if not is_standalone else None,
        )
    elif caps.get("upscaler") and not matched_vae_entry and not vae_nested:
        vae_label = "RelayVSR ×4 Flash VAE" if want_relay_x4 else ("RelayVSR ×2 Flash VAE" if is_relay else "SeedVR2 3D EMA VAE")
        _add_conflict(
            conflicts,
            cid="upscaler_vae_missing",
            layer="L1",
            severity="error",
            hard=True,
            message=f"已检测到超分模型，但缺少配套 `{vae_label}`，请在「模型管家」补全对应 VAE。",
            fix_label="关闭超分" if not is_standalone else "",
            fix_patch={"upscaler": "off"} if not is_standalone else None,
        )

    parts = [base_token]

    sc = sc_in
    if is_relay:
        eff_relay_scale = 4.0 if want_relay_x4 else 2.0
        if (not want_relay_x4) and abs(sc - 2.0) > 1e-3:
            _add_conflict(
                conflicts,
                cid="relayvsr_scale_x2_only",
                layer="L3",
                severity="warn",
                hard=False,
                message="RelayVSR ×2 权重固定为 2× 放大，已自动对齐为 x2（若需 4× 请选用 RelayVSR ×4）。",
                fix_label="倍率对齐 2×",
                fix_patch={"scale": 2.0, "upscaler_scale": 2.0},
            )
        elif want_relay_x4 and abs(sc - 4.0) > 1e-3 and abs(sc - 2.0) > 1e-3:
            _add_conflict(
                conflicts,
                cid="relayvsr_scale_x4_only",
                layer="L3",
                severity="warn",
                hard=False,
                message="RelayVSR ×4 权重固定为 4× 放大，已自动对齐为 x4。",
                fix_label="倍率对齐 4×",
                fix_patch={"scale": 4.0, "upscaler_scale": 4.0},
            )
        sc = eff_relay_scale
    else:
        if sc <= 0.0 or sc > 8.0:
            _add_conflict(
                conflicts,
                cid="upscaler_scale_range",
                layer="L3",
                severity="error",
                hard=True,
                message="SeedVR2 超分倍率必须在 (0, 8] 范围内。",
                fix_label="设为 2×",
                fix_patch={"scale": 2.0, "upscaler_scale": 2.0},
            )
            sc = 2.0
        elif abs(sc - 2.0) > 1e-3:
            parts.append(f"x{sc:g}")

    q_low = (quant or "int8").strip().lower()
    if q_low == "bf16":
        no_bf16 = bool(matched_entry) and (
            str(matched_entry.get("precision") or "").lower() == "int8"
            or not matched_entry.get("supports_bf16_optout")
        )
        if not matched_entry and "int8" in str(base_token).lower():
            no_bf16 = True
        if no_bf16:
            _add_conflict(
                conflicts,
                cid="upscaler_prequant_no_bf16",
                layer="L3",
                severity="error",
                hard=True,
                message="预压制 INT8 超分权重不支持 `:quant=bf16` 回退。",
                fix_label="切回 INT8",
                fix_patch={"quant": "int8", "upscaler_quant": "int8"},
            )
        else:
            parts.append("quant=bf16")

    if vae_nested:
        parts.append(f"vae={vae_nested.replace(chr(92), '/')}")

    det = float(1.0 if detail is None else detail)
    if is_relay:
        det_clamped = max(0.0, min(1.0, det))
        if abs(det_clamped - 1.0) > 1e-3:
            parts.append(f"detail={det_clamped:g}")
        iv = int(interval if interval is not None else 15)
        if iv >= 1 and iv != 15:
            parts.append(f"interval={iv}")
    else:
        # SeedVR2 tela defaults (seedvr2/options.h): temporal_overlap=2,
        # tile_overlap=64, noise_scale=1.0, tile=0 (auto). Emit only deltas.
        cf = (color_fix or "lab").strip().lower()
        if cf in ("wavelet", "adain", "off"):
            parts.append(f"color-fix={cf}")
        if int(batch_size or 0) > 0:
            bval = max(1, int(batch_size))
            if (bval - 1) % 4 != 0:
                bval = ((bval - 1) // 4 + 1) * 4 + 1
            parts.append(f"batch={bval}")
        ov_val = int(overlap) if overlap is not None else 2
        if ov_val != 2:
            parts.append(f"overlap={max(0, ov_val)}")
        t_val = int(tile or 0)
        if t_val != 0:
            if t_val < 64 or (t_val % 16) != 0:
                snapped_tile = max(64, ((max(1, t_val) + 15) // 16) * 16)
                _add_conflict(
                    conflicts,
                    cid="upscaler_tile_snapped",
                    layer="L3",
                    severity="warn",
                    hard=False,
                    message=f"SeedVR2 空域分块 tile 必须为 0（自动）或 ≥64 且为 16 的倍数，已自动对齐为 {snapped_tile}。",
                    fix_label=f"tile 对齐 {snapped_tile}",
                    fix_patch=({"tile": snapped_tile, "upscaler_tile": snapped_tile} if not is_standalone else {"tile": snapped_tile}),
                )
                t_val = snapped_tile
            parts.append(f"tile={t_val}")
            tov_val = int(tile_overlap) if tile_overlap is not None else 64
            if tov_val < 0 or (tov_val % 8) != 0:
                snapped_tov = max(0, (tov_val // 8) * 8)
                _add_conflict(
                    conflicts,
                    cid="upscaler_tile_overlap_snapped",
                    layer="L3",
                    severity="warn",
                    hard=False,
                    message=f"SeedVR2 分块重叠 tile-overlap 必须为 ≥0 且为 8 的倍数，已自动对齐为 {snapped_tov}。",
                    fix_label=f"tile-overlap 对齐 {snapped_tov}",
                    fix_patch={"tile_overlap": snapped_tov},
                )
                tov_val = snapped_tov
            parts.append(f"tile-overlap={tov_val}")
        ns_val = float(noise if noise is not None else 1.0)
        if abs(ns_val - 1.0) > 1e-3:
            parts.append(f"noise={max(0.0, min(2.0, ns_val)):g}")

    if is_standalone and not is_relay and int(seed if seed is not None else -1) >= 0:
        parts.append(f"seed={int(seed)}")

    return ":".join(parts), fam


def _has_audio_slice_suffix(audio_arg: str) -> bool:
    """Checks if `--audio` spec ends in `:START-END` range (rejected by `--latent-upscaler`)."""
    val = (audio_arg or "").strip()
    if not val or val.lower() in ("none", "generate", "forced"):
        return False
    return bool(re.search(r":[0-9]+(?:\.[0-9]+)?-[0-9]+(?:\.[0-9]+)?$", val))


def _infer_default_total_steps(
    effective_ckpt: str,
    effective_lora: str,
    sampler: str = "auto",
    lora_family: str = "",
    *,
    is_remake: bool = False,
) -> int:
    """Infers expected total diffusion step count for auto-aligning SelfLift `S1+S2`."""
    if is_remake:
        return 6
    ck_low = (effective_ckpt or "").lower()
    lr_low = (effective_lora or "").lower()
    sp_low = (sampler or "").lower()
    fam = (lora_family or "").lower()
    if "anyflow2" in lr_low or fam == "anyflow2" or sp_low == "piflow" or "dwd" in lr_low:
        return 4
    if "lightx2v" in lr_low or fam == "lightx2v" or "fasth3" in ck_low:
        return 8
    if "pika" in lr_low or fam == "pika" or "ref2va" in lr_low:
        return 6
    if lr_low in ("", "none"):
        return 25
    return 0


def _auto_split_latent_steps(total_steps: int) -> tuple[int, int]:
    """Allocates high-noise low-res (`S1`) and low-noise high-res (`S2`) steps cleanly."""
    t = int(total_steps or 0)
    if t < 2:
        return 2, 1
    preset_splits = {
        2: (1, 1),
        3: (2, 1),
        4: (3, 1),
        5: (3, 2),
        6: (4, 2),
        8: (6, 2),
        15: (10, 5),
        25: (17, 8),
    }
    if t in preset_splits:
        return preset_splits[t]
    s2 = max(1, int(round(t * 0.3)))
    s1 = max(1, t - s2)
    return s1, s2


def _compute_pipeline_stage_sizes(
    base_size: str,
    *,
    latent_upscaler_spec: str = "",
    latent_scale: float = 2.0,
    upscaler_spec: str = "",
    upscaler_scale: float = 2.0,
    upscaler_family: str = "",
) -> dict[str, Any]:
    """Computes `base -> stage2 (latent) -> final (pixel)` resolutions in strict execution order."""
    m = re.match(r"^(\d+)x(\d+)$", str(base_size or "").strip(), re.IGNORECASE)
    if not m:
        return {
            "base_size": base_size,
            "stage2_size": base_size,
            "final_size": base_size,
            "final_w": 0,
            "final_h": 0,
        }
    bw, bh = int(m.group(1)), int(m.group(2))
    s2w, s2h = bw, bh
    if latent_upscaler_spec:
        m_lsz = re.search(r":size=(\d+)x(\d+)", latent_upscaler_spec, re.I)
        if m_lsz:
            s2w, s2h = int(m_lsz.group(1)), int(m_lsz.group(2))
        else:
            lsc = max(1.0, float(latent_scale or 2.0))
            s2w = max(1, int(round(bw * lsc)))
            s2h = max(1, int(round(bh * lsc)))
    stage2_size = f"{s2w}x{s2h}"

    fw, fh = s2w, s2h
    if upscaler_spec:
        is_relay = upscaler_family == "relayvsr" or "relayvsr" in upscaler_spec.lower()
        is_relay_x4 = is_relay and (
            "x4" in upscaler_spec.lower()
            or "_4x" in upscaler_spec.lower()
            or abs(float(upscaler_scale or 2.0) - 4.0) < 1e-3
        )
        psc = (4.0 if is_relay_x4 else 2.0) if is_relay else max(0.5, float(upscaler_scale or 2.0))
        fw = max(1, int(round(s2w * psc)))
        fh = max(1, int(round(s2h * psc)))
    final_size = f"{fw}x{fh}"
    return {
        "base_size": base_size,
        "stage2_size": stage2_size,
        "final_size": final_size,
        "final_w": fw,
        "final_h": fh,
    }


def _build_chained_post_upscale_cmd(
    *,
    stage2_in_str: str,
    final_out_str: str,
    upscaler_spec: str,
    models_args: list[str],
    doc: dict[str, Any],
    cfg: dict[str, Any],
    vram_budget: str,
    ram_flags: list[str],
    gpu_limit: int,
    crf: int,
    pix_fmt: str,
) -> list[str]:
    """Builds Pass 2 standalone pixel upscaler command executed after Pass 1 latent upscaling."""
    cmd: list[str] = [
        str(TELA_EXE),
        "render",
        *_device_cli_flags(doc, cfg),
        "-i",
        stage2_in_str,
        "--upscaler",
        upscaler_spec,
        *models_args,
    ]
    if vram_budget:
        cmd += ["--vram-budget", vram_budget]
    cmd += ram_flags
    if gpu_limit >= 10:
        cmd += ["--gpu-limit", f"{gpu_limit}%"]
    crf_val = max(0, min(51, int(crf)))
    if crf_val != 16:
        cmd += ["--crf", str(crf_val)]
    pf = (pix_fmt or "yuv420p").strip().lower()
    if pf in ("yuv420p", "yuv444p") and pf != "yuv420p":
        cmd += ["--pix-fmt", pf]
    cmd += ["--preview", "on", "-o", final_out_str]
    return cmd


def _build_latent_upscaler_cli_spec(
    *,
    latent_upscaler: str,
    mode: str,
    s1: int,
    s2: int,
    split_sigma: float | None,
    denoise: float,
    scale: float,
    size: str,
    scan: dict[str, Any],
    doc: dict[str, Any],
    conflicts: list[dict[str, Any]],
    submode: str = "standard",
    eff_steps: int = 0,
    valid_knots: str = "",
    default_total_steps: int = 0,
    has_dwd: bool = False,
    has_pixel_upscaler: bool = False,
    is_remake: bool = False,
    denoise_val: float = 1.0,
    audio_arg: str = "",
) -> tuple[str, dict[str, Any]]:
    """Builds validated `--latent-upscaler` CLI spec (`split`, `refine`, or `upscale_only`, tela v0.5.20+)."""
    raw = (latent_upscaler or "off").strip()
    low = raw.lower()
    if not raw or low in ("off", "none"):
        return "", {"scale": 1.0, "size": "", "mode": "split", "s1": 0, "s2": 0}

    tela_ver = str(doc.get("tela_version") or "")
    caps = doc.get("tela_caps") if isinstance(doc.get("tela_caps"), dict) else compute_tela_capabilities(tela_ver, probe_cli=True)
    if not caps.get("latent_upscaler"):
        _add_conflict(
            conflicts,
            cid="latent_upscaler_requires_0520",
            layer="L0",
            severity="error",
            hard=True,
            message=f"H3 二段潜空间超分 (`--latent-upscaler`) 需 tela v0.5.20+（当前为 tela {tela_ver or '未知'}）。",
            fix_label="关闭潜空间超分",
            fix_patch={"latent_upscaler": "off"},
        )

    lu_list = scan.get("available_latent_upscalers") or []
    matched: dict[str, Any] = {}
    want_lms = low in ("lms_v01", "lms-v01", "lms")
    want_3dconv = low in ("3d_conv_v1", "3dconv_v1", "3d-conv-v1")
    for u in lu_list:
        fn = str(u.get("filename") or "")
        if not fn:
            continue
        if low == fn.lower() or low == Path(fn).name.lower():
            matched = u
            break
    if not matched and want_lms:
        for u in lu_list:
            if str(u.get("variant") or "").lower() == "lms_v01" or "lms" in str(u.get("filename") or "").lower():
                matched = u
                break
    elif not matched and want_3dconv:
        for u in lu_list:
            if str(u.get("variant") or "").lower() == "3d_conv_v1" or "lms" not in str(u.get("filename") or "").lower():
                matched = u
                break
    elif not matched and low in ("auto", "default", "3dconv", "3d-conv") and lu_list:
        matched = lu_list[0]
    if matched:
        if matched.get("from_fallback") or ("/" in str(matched.get("filename") or "")):
            base_tok = str(matched.get("abs_path") or matched["filename"]).replace("\\", "/")
        else:
            base_tok = str(matched["filename"]).replace("\\", "/")
    else:
        base_tok = raw.replace("\\", "/")
        if caps.get("latent_upscaler") and not Path(raw).is_file():
            if want_lms:
                miss_msg = "未检测到 H3 LMS v0.1 锐度潜空间二采模型，请在「模型管家」下载对应权重（`models/latent_upscale_models/`）。"
            elif want_3dconv:
                miss_msg = "未检测到 H3 3D-Conv v1 潜空间二采模型，请在「模型管家」下载对应权重（`models/latent_upscale_models/`）。"
            else:
                miss_msg = "未检测到 H3 3D-Conv Latent Upscaler 模型，请在「模型管家」下载对应权重（`models/latent_upscale_models/`）。"
            _add_conflict(
                conflicts,
                cid="latent_upscaler_ckpt_missing",
                layer="L1",
                severity="error",
                hard=True,
                message=miss_msg,
                fix_label="关闭潜空间超分",
                fix_patch={"latent_upscaler": "off"},
            )

    if is_remake:
        _add_conflict(
            conflicts,
            cid="latent_upscaler_remake_mutex",
            layer="L3",
            severity="error",
            hard=True,
            message="`--latent-upscaler` 暂不支持 Viggle `--remake` 换人引擎。",
            fix_label="关闭潜空间超分",
            fix_patch={"latent_upscaler": "off"},
        )
    if submode == "shots":
        _add_conflict(
            conflicts,
            cid="latent_upscaler_shots_mutex",
            layer="L3",
            severity="error",
            hard=True,
            message="`--latent-upscaler` 暂不支持故事板连拍 (`--shots`)。",
            fix_label="关闭潜空间超分",
            fix_patch={"latent_upscaler": "off"},
        )
    if _has_audio_slice_suffix(audio_arg):
        _add_conflict(
            conflicts,
            cid="latent_upscaler_audio_slice_mutex",
            layer="L3",
            severity="error",
            hard=True,
            message="`--latent-upscaler` 与分段裁切音轨 (`--audio ...:START-END`) 互斥。",
            fix_label="切为 AI 生成音频",
            fix_patch={"audio_mode": "generate"},
        )

    lu_mode = (mode or "split").strip().lower()
    if lu_mode == "denoise":
        lu_mode = "refine"
    if lu_mode not in ("split", "refine", "upscale_only"):
        lu_mode = "split"
    parts = [base_tok]
    v_s1 = 0
    v_s2 = 0
    if lu_mode == "split":
        raw_s1 = int(s1 if s1 is not None else 0)
        raw_s2 = int(s2 if s2 is not None else 0)
        k_steps = (len(valid_knots.split(",")) - 1) if valid_knots else 0
        inferred_total = k_steps if k_steps >= 2 else (int(eff_steps) if eff_steps and int(eff_steps) >= 2 else int(default_total_steps or 0))
        if raw_s1 < 0 or raw_s2 < 0 or ((raw_s1 == 0) != (raw_s2 == 0) and inferred_total < 2):
            _add_conflict(
                conflicts,
                cid="latent_upscaler_invalid_steps",
                layer="L3",
                severity="error",
                hard=True,
                message="潜空间 Split 模式的一段步数 S1 与二段步数 S2 必须均为正整数，或双留空以自动对齐步数。",
                fix_label="恢复自动步数对齐",
                fix_patch={"latent_upscaler_s1": 0, "latent_upscaler_s2": 0},
            )
            v_s1, v_s2 = _auto_split_latent_steps(inferred_total)
        elif raw_s1 == 0 and raw_s2 == 0:
            v_s1, v_s2 = _auto_split_latent_steps(inferred_total)
        elif raw_s1 == 0:
            v_s2 = raw_s2
            v_s1 = max(1, inferred_total - v_s2)
        elif raw_s2 == 0:
            v_s1 = raw_s1
            v_s2 = max(1, inferred_total - v_s1)
        else:
            v_s1, v_s2 = raw_s1, raw_s2
        if submode == "inpaint" and float(denoise_val if denoise_val is not None else 1.0) < 1.0 - 1e-4:
            _add_conflict(
                conflicts,
                cid="latent_upscaler_split_denoise_mutex",
                layer="L3",
                severity="error",
                hard=True,
                message="潜空间 Split 模式要求 `--denoise` 为 1.0（局部重绘请改用先整段后精修 `refine` 模式）。",
                fix_label="切换先全生成后精修",
                fix_patch={"latent_upscaler_mode": "refine"},
            )
        total_split = v_s1 + v_s2
        if raw_s1 > 0 and raw_s2 > 0:
            if valid_knots:
                if k_steps != total_split:
                    _add_conflict(
                        conflicts,
                        cid="latent_upscaler_split_steps_mismatch",
                        layer="L3",
                        severity="error",
                        hard=True,
                        message=f"潜空间 Split ({v_s1}+{v_s2}={total_split} 步) 与当前自定义 Sigmas ({k_steps} 步) 步数不一致；Split 模式需清零 Sigmas 或将节点数对齐为 {total_split}+1。",
                        fix_label="清空 Sigmas 自动调度",
                        fix_patch={"knots": "", "steps": 0},
                    )
            elif eff_steps and int(eff_steps) > 0 and int(eff_steps) != total_split:
                _add_conflict(
                    conflicts,
                    cid="latent_upscaler_split_steps_mismatch",
                    layer="L3",
                    severity="error",
                    hard=True,
                    message=f"潜空间 Split 步数 S1+S2 ({v_s1}+{v_s2}={total_split}) 与采样步数 (`--steps {int(eff_steps)}`) 不一致。",
                    fix_label=f"步数设为 {total_split}",
                    fix_patch={"steps": total_split},
                )
        parts.append(f"{v_s1}+{v_s2}")
        if split_sigma is not None:
            ss = float(split_sigma)
            if not (0.0 < ss < 1.0):
                _add_conflict(
                    conflicts,
                    cid="latent_upscaler_invalid_split_sigma",
                    layer="L3",
                    severity="error",
                    hard=True,
                    message="Split 分界噪声 `split=<sigma>` 必须在 (0, 1) 范围内。",
                    fix_label="清空手动阈值",
                    fix_patch={"latent_upscaler_split_sigma": None},
                )
            else:
                parts.append(f"split={ss:g}")
    elif lu_mode == "refine":
        dn = float(denoise if denoise is not None else 0.45)
        if not (0.0 < dn <= 1.0):
            _add_conflict(
                conflicts,
                cid="latent_upscaler_invalid_denoise",
                layer="L3",
                severity="error",
                hard=True,
                message="后段潜空间精修强度 `denoise` 必须在 (0, 1] 范围内（建议 0.35~0.55）。",
                fix_label="设为 0.45",
                fix_patch={"latent_upscaler_denoise": 0.45},
            )
            dn = 0.45
        parts.append(f"denoise={dn:g}")
    else:
        # upscale_only mode: no :<S1>+<S2> and no :denoise=; upstream rejects --dwd-adapter here
        if has_dwd:
            _add_conflict(
                conflicts,
                cid="latent_upscaler_upscale_only_dwd_mutex",
                layer="L3",
                severity="error",
                hard=True,
                message="纯潜空间直放 (`upscale_only` 模式) 与 pi-H3 DWD 适配器互斥，请改用 Split 模式或关闭 DWD。",
                fix_label="切回 Split 模式",
                fix_patch={"latent_upscaler_mode": "split"},
            )

    sz_raw = (size or "").strip().lower()
    sc_val = float(scale if scale and scale > 0 else 2.0)
    if sz_raw:
        m_sz = re.fullmatch(r"(\d+)x(\d+)", sz_raw)
        sz_w = int(m_sz.group(1)) if m_sz else 0
        sz_h = int(m_sz.group(2)) if m_sz else 0
        if not m_sz or sz_w <= 0 or sz_h <= 0 or (sz_w % 32) != 0 or (sz_h % 32) != 0:
            _add_conflict(
                conflicts,
                cid="latent_upscaler_invalid_size",
                layer="L3",
                severity="error",
                hard=True,
                message=f"潜空间超分目标分辨率 `{sz_raw}` 无效，宽高必须为正整数且均为 32 的倍数（示例 `1920x1088`）。",
                fix_label="改用 2× 倍率",
                fix_patch={"latent_upscaler_size": ""},
            )
        else:
            parts.append(f"size={sz_raw}")
    else:
        if sc_val <= 1.0 or sc_val > 4.0:
            _add_conflict(
                conflicts,
                cid="latent_upscaler_invalid_scale",
                layer="L3",
                severity="error",
                hard=True,
                message="潜空间超分倍率必须在 (1, 4] 范围内（常用 2×）。",
                fix_label="设为 2×",
                fix_patch={"latent_upscaler_scale": 2.0},
            )
            sc_val = 2.0
        elif abs(sc_val - 2.0) > 1e-3:
            parts.append(f"x{sc_val:g}")

    return ":".join(parts), {
        "scale": sc_val,
        "size": sz_raw,
        "mode": lu_mode,
        "s1": v_s1,
        "s2": v_s2,
    }


def _build_controlnet_cli_args(
    *,
    controlnet: str,
    control_media: str,
    strength: float,
    start: float,
    end: float,
    scan: dict[str, Any],
    doc: dict[str, Any],
    conflicts: list[dict[str, Any]],
    is_preview: bool,
    effective_ckpt: str,
    dit_quant: str,
    lora_mode: str,
    extra_loras: list[dict[str, Any]] | None,
    step_cache: str,
    ref_cache: str,
    eff_ref_tokens: str,
    use_window: bool,
    submode: str,
    is_remake: bool,
) -> tuple[str, str]:
    """Builds validated `--controlnet` + `--control` args for MiniMax-H3 Fun ControlNet (tela v0.5.20+)."""
    cn_raw = (controlnet or "off").strip()
    cn_low = cn_raw.lower()
    media_raw = (control_media or "").strip()
    if cn_low in ("", "off", "none") and not media_raw:
        return "", ""

    tela_ver = str(doc.get("tela_version") or "")
    caps = doc.get("tela_caps") if isinstance(doc.get("tela_caps"), dict) else compute_tela_capabilities(tela_ver, probe_cli=True)
    if not caps.get("controlnet"):
        _add_conflict(
            conflicts,
            cid="controlnet_requires_0520",
            layer="L0",
            severity="error",
            hard=True,
            message=f"H3 结构控制 (`--controlnet` + `--control`) 需 tela v0.5.20+（当前为 tela {tela_ver or '未知'}）。",
            fix_label="关闭 ControlNet",
            fix_patch={"controlnet": "off", "control_media": ""},
        )

    cn_list = scan.get("available_controlnets") or []
    matched: dict[str, Any] = {}
    if cn_low not in ("", "off", "none", "auto", "default", "union", "union-v2"):
        for c in cn_list:
            fn = str(c.get("filename") or "")
            if fn and (cn_low == fn.lower() or cn_low == Path(fn).name.lower()):
                matched = c
                break
    elif cn_list:
        ranked = sorted(
            cn_list,
            key=lambda x: (
                0 if x.get("compatible", True) else 1,
                0 if str(x.get("variant") or "") == "union_v2" else 1,
                0 if str(x.get("precision") or "") == "int8" else 1,
            ),
        )
        matched = ranked[0]

    if matched:
        if matched.get("compatible") is False:
            _add_conflict(
                conflicts,
                cid="controlnet_incompatible_ckpt",
                layer="L0",
                severity="error",
                hard=True,
                message=f"ControlNet 权重 `{matched.get('filename')}` 缺少官方 `adaln_basis` / 裁剪结构，不支持当前 H3 管线。",
                fix_label="关闭 ControlNet",
                fix_patch={"controlnet": "off", "control_media": ""},
            )
        if matched.get("from_fallback") or ("/" in str(matched.get("filename") or "")):
            cn_tok = str(matched.get("abs_path") or matched["filename"]).replace("\\", "/")
        else:
            cn_tok = str(matched["filename"]).replace("\\", "/")
    else:
        cn_tok = "" if cn_low in ("", "off", "none", "auto", "default", "union", "union-v2") else cn_raw.replace("\\", "/")
        if caps.get("controlnet") and not (cn_tok and Path(cn_tok).is_file()):
            _add_conflict(
                conflicts,
                cid="controlnet_ckpt_missing",
                layer="L1",
                severity="error",
                hard=True,
                message="未检测到 H3 Fun ControlNet-Union v2 权重（`models/model_patches/`），请先在「模型管家」下载。",
                fix_label="关闭 ControlNet",
                fix_patch={"controlnet": "off"},
            )
        if not cn_tok:
            cn_tok = "auto"

    if not media_raw and not is_preview:
        _add_conflict(
            conflicts,
            cid="controlnet_media_missing",
            layer="L1",
            severity="error",
            hard=True,
            message="已启用 ControlNet，但未上传骨骼/深度/Canny 控制参考媒体 (`--control`)。",
        )

    ckpt_prec = infer_ckpt_precision(effective_ckpt)
    dq = (dit_quant or "auto").strip().lower()
    if ckpt_prec in ("int4", "nvfp4", "nvfp4a8") or dq in ("int4", "w4a4", "w4a8", "nvfp4", "nvfp4a8"):
        _add_conflict(
            conflicts,
            cid="controlnet_dit_precision_incompatible",
            layer="L2",
            severity="error",
            hard=True,
            message=f"H3 ControlNet 目前仅支持 INT8 / BF16 底座（当前主模型/量化为 `{dq if dq != 'auto' else ckpt_prec}`，不支持 INT4/NVFP4）。",
            fix_label="自动选 INT8 底座",
            fix_patch={"checkpoint": "auto", "dit_quant": "auto"},
        )

    if is_remake:
        _add_conflict(
            conflicts,
            cid="controlnet_remake_mutex",
            layer="L3",
            severity="error",
            hard=True,
            message="ControlNet 不支持 Viggle `--remake` 模式，请切回 Ref2VA / H3 引擎。",
            fix_label="关闭 ControlNet",
            fix_patch={"controlnet": "off", "control_media": ""},
        )
    if submode == "inpaint":
        _add_conflict(
            conflicts,
            cid="controlnet_inpaint_mutex",
            layer="L3",
            severity="error",
            hard=True,
            message="ControlNet 与局部重绘 (`--canvas`/`--mask`/`--facefix`) 引擎级互斥。",
            fix_label="关闭 ControlNet",
            fix_patch={"controlnet": "off", "control_media": ""},
        )
    if use_window:
        _add_conflict(
            conflicts,
            cid="controlnet_window_mutex",
            layer="L4",
            severity="error",
            hard=True,
            message="ControlNet 暂不支持长视频分窗 (MultiDiffusion)，请将时长/分辨率控制在单次直出范围，或关闭分窗。",
            fix_label="关闭分窗 (单次直出)",
            fix_patch={"window_mode": "off"},
        )
    if (step_cache or "off").strip().lower() != "off":
        _add_conflict(
            conflicts,
            cid="controlnet_step_cache_mutex",
            layer="L3",
            severity="error",
            hard=True,
            message="ControlNet 与步间缓存 (`--step-cache`) 互斥，请关闭步间缓存。",
            fix_label="关闭步间缓存",
            fix_patch={"step_cache": "off"},
        )
    if (ref_cache or "off").strip().lower() != "off":
        _add_conflict(
            conflicts,
            cid="controlnet_ref_cache_mutex",
            layer="L3",
            severity="error",
            hard=True,
            message="ControlNet 与参考注意力缓存 (`--ref-cache`) 互斥。",
            fix_label="关闭参考缓存",
            fix_patch={"ref_cache": "off"},
        )
    if eff_ref_tokens == "codec":
        _add_conflict(
            conflicts,
            cid="controlnet_codec_mutex",
            layer="L3",
            severity="error",
            hard=True,
            message="ControlNet 与 CodecOPSD (`--ref-tokens codec` / `:ref` LoRA) 互斥，请改回 `full`。",
            fix_label="参考 Token 切回 full",
            fix_patch={"ref_tokens": "full", "use_codecopsd": False},
        )
    elif (eff_ref_tokens or "").startswith("pcrg"):
        _add_conflict(
            conflicts,
            cid="controlnet_pcrg_mutex",
            layer="L3",
            severity="error",
            hard=True,
            message="ControlNet 与 PCRG 参考压缩 (`--ref-tokens pcrg`) 互斥，请改回 `full`。",
            fix_label="参考 Token 切回 full",
            fix_patch={"ref_tokens": "full"},
        )
    if (lora_mode or "auto").strip().lower() == "ref" or any(
        str(ex.get("mode") or "").strip().lower() == "ref" for ex in (extra_loras or [])
    ):
        _add_conflict(
            conflicts,
            cid="controlnet_ref_lora_mutex",
            layer="L3",
            severity="error",
            hard=True,
            message="ControlNet 与 `:ref` LoRA 注入模式互斥，请改用 `auto` 或 `branch`。",
            fix_label="LoRA 注入切回自动",
            fix_patch={"lora_mode": "auto"},
        )

    st = float(strength if strength is not None else 1.0)
    s0 = float(start if start is not None else 0.0)
    s1 = float(end if end is not None else 1.0)
    if not (0.0 < st <= 2.0):
        _add_conflict(
            conflicts,
            cid="controlnet_invalid_strength",
            layer="L3",
            severity="error",
            hard=True,
            message="ControlNet 控制强度应在 (0, 2] 范围内。",
            fix_label="设为 1.0",
            fix_patch={"controlnet_strength": 1.0},
        )
        st = 1.0
    if not (0.0 <= s0 <= s1 <= 1.0):
        _add_conflict(
            conflicts,
            cid="controlnet_invalid_range",
            layer="L3",
            severity="error",
            hard=True,
            message="ControlNet 生效区间 `[start, end]` 必须满足 `0.0 ≤ start ≤ end ≤ 1.0`。",
            fix_label="重置区间 0~1",
            fix_patch={"controlnet_start": 0.0, "controlnet_end": 1.0},
        )
        s0, s1 = 0.0, 1.0

    if abs(s0) > 1e-4 or abs(s1 - 1.0) > 1e-4:
        cn_spec = f"{cn_tok}:{st:g}:{s0:g}:{s1:g}"
    elif abs(st - 1.0) > 1e-4:
        cn_spec = f"{cn_tok}:{st:g}"
    else:
        cn_spec = cn_tok
    ctrl_spec = media_raw or "<control_media>"
    return cn_spec, ctrl_spec


def _parse_dial_entries(
    raw_dials: list[Any] | None,
    *,
    scan: dict[str, Any],
    doc: dict[str, Any],
    conflicts: list[dict[str, Any]],
) -> list[str]:
    """Parses & validates H3 Steering Vector `--dial <name|path>[:strength[:hold]]` entries (tela v0.5.20+)."""
    items = raw_dials or []
    if not items:
        return []
    tela_ver = str(doc.get("tela_version") or "")
    caps = doc.get("tela_caps") if isinstance(doc.get("tela_caps"), dict) else compute_tela_capabilities(tela_ver, probe_cli=True)
    dial_list = scan.get("available_dials") or []
    specs: list[str] = []

    for raw_it in items:
        hold = False
        strength = 1.0
        raw_name = ""
        if isinstance(raw_it, dict):
            raw_name = str(raw_it.get("file") or raw_it.get("name") or raw_it.get("path") or "").strip()
            try:
                strength = float(raw_it.get("strength", 1.0) if raw_it.get("strength") is not None else 1.0)
            except (TypeError, ValueError):
                strength = 1.0
            hold = bool(raw_it.get("hold", False))
        else:
            s = str(raw_it or "").strip()
            if not s:
                continue
            head = s[2:] if (len(s) >= 2 and s[1] == ":" and s[0].isalpha()) else s
            parts_s = head.split(":")
            raw_name = (s[:2] + parts_s[0]) if head is not s else parts_s[0]
            for mod_tok in parts_s[1:]:
                low_m = mod_tok.strip().lower()
                if low_m == "hold":
                    hold = True
                elif low_m:
                    try:
                        strength = float(low_m)
                    except ValueError:
                        pass
        if not raw_name or raw_name.lower() in ("off", "none"):
            continue

        matched: dict[str, Any] = {}
        name_low = raw_name.lower()
        for d in dial_list:
            fn = str(d.get("filename") or "")
            if fn and (name_low == fn.lower() or name_low == Path(fn).name.lower() or name_low == Path(fn).stem.lower()):
                matched = d
                break
        if matched:
            if matched.get("from_fallback") or ("/" in str(matched.get("filename") or "")):
                cli_tok = str(matched.get("abs_path") or matched["filename"]).replace("\\", "/")
            else:
                cli_tok = str(matched["filename"]).replace("\\", "/")
        else:
            cli_tok = raw_name.replace("\\", "/")
            if caps.get("dial") and not Path(raw_name).is_file():
                _add_conflict(
                    conflicts,
                    cid="dial_ckpt_missing",
                    layer="L1",
                    severity="error",
                    hard=True,
                    message=f"未找到特征方向向量 (Dial) 文件：`{raw_name}`（请放在 models/dials/ 或 models/loras/dials/）。",
                    fix_label="清空 Dial",
                    fix_patch={"dials": []},
                )

        if not math.isfinite(strength) or strength < -5.0 or strength > 5.0:
            _add_conflict(
                conflicts,
                cid="dial_invalid_strength",
                layer="L3",
                severity="warn",
                hard=False,
                message=f"Dial `{Path(cli_tok).name}` 强度 {strength:g} 超出常见范围 [-5, 5]。",
            )
        spec = cli_tok
        if hold or abs(strength - 1.0) > 1e-4:
            spec += f":{strength:g}"
        if hold:
            spec += ":hold"
        specs.append(spec)

    if specs and not caps.get("dial"):
        _add_conflict(
            conflicts,
            cid="dial_requires_0520",
            layer="L0",
            severity="error",
            hard=True,
            message=f"概念特征向量 (`--dial`) 需 tela v0.5.20+（当前为 tela {tela_ver or '未知'}）。",
            fix_label="清空 Dial",
            fix_patch={"dials": []},
        )
    return specs


def _validate_and_format_ref_list(
    raw_items: list[str],
    *,
    conflicts: list[dict[str, Any]],
    tela_caps: dict[str, Any],
    tela_ver: str,
    allow_window: bool = True,
    is_remake: bool = False,
    default_size_fn: Any = None,
) -> list[str]:
    """Validates `:match` / `:max` / `:w<spec>` / `:prompt` modifiers and formats `--ref` specs."""
    existing_ids = {c["id"] for c in conflicts}
    out_specs: list[str] = []
    mv_win_supported = bool(tela_caps.get("multiref_window_scope", tela_version_at_least(tela_ver, (0, 5, 5))))

    for idx, it in enumerate(raw_items):
        parsed = _parse_ref_item_modifiers(it)
        clean_p = parsed["path"]
        if not clean_p:
            continue
        sz_sp = parsed["size_spec"]
        w_sp = parsed["win_spec"]
        prompt_only = bool(parsed["prompt_only"])

        if parsed["size_conflict"] and "ref_size_modifier_conflict" not in existing_ids:
            existing_ids.add("ref_size_modifier_conflict")
            _add_conflict(
                conflicts,
                cid="ref_size_modifier_conflict",
                layer="L3",
                severity="error",
                hard=True,
                message=f"参考项 `{Path(clean_p).name}` 不能同时设置多个分辨率/自适应后缀（如 `:match` 与 `:0.5mp` 互斥）。",
            )

        is_aud = _is_audio_path(clean_p)
        is_vid = _is_video_path(clean_p)
        if is_aud:
            bad_mod = sz_sp or w_sp or (":prompt" if prompt_only else "")
            if bad_mod:
                _add_conflict(
                    conflicts,
                    cid="audio_ref_scope_stripped",
                    layer="L3",
                    severity="warn",
                    hard=False,
                    message=f"音频参考 `{Path(clean_p).name}` 仅支持裸路径，不支持 `{bad_mod}` 后缀，已自动去除。",
                )
            out_specs.append(clean_p)
            continue

        if sz_sp in ("match", "max"):
            if is_vid and "ref_match_max_image_only" not in existing_ids:
                existing_ids.add("ref_match_max_image_only")
                _add_conflict(
                    conflicts,
                    cid="ref_match_max_image_only",
                    layer="L3",
                    severity="error",
                    hard=True,
                    message=f"自适应分辨率后缀 `:{sz_sp}` 仅适用于图片参考，视频参考请使用固定分辨率或像素上限。",
                )
            elif not tela_caps.get("ref_match_max") and "ref_match_max_requires_0520" not in existing_ids:
                existing_ids.add("ref_match_max_requires_0520")
                _add_conflict(
                    conflicts,
                    cid="ref_match_max_requires_0520",
                    layer="L0",
                    severity="error",
                    hard=True,
                    message=f"参考项自适应分辨率 `:{sz_sp}` 需 tela v0.5.20+（当前为 tela {tela_ver or '未知'}）。",
                )

        if prompt_only:
            if not tela_caps.get("ref_prompt_only") and "ref_prompt_only_requires_0520" not in existing_ids:
                existing_ids.add("ref_prompt_only_requires_0520")
                _add_conflict(
                    conflicts,
                    cid="ref_prompt_only_requires_0520",
                    layer="L0",
                    severity="error",
                    hard=True,
                    message=f"纯提示词参考模式 `:prompt`（不送入潜空间）需 tela v0.5.20+（当前为 tela {tela_ver or '未知'}）。",
                )
            elif is_remake and "ref_prompt_remake_mutex" not in existing_ids:
                existing_ids.add("ref_prompt_remake_mutex")
                _add_conflict(
                    conflicts,
                    cid="ref_prompt_remake_mutex",
                    layer="L3",
                    severity="error",
                    hard=True,
                    message="Viggle `--remake` 模式禁止在 `--ref` 中使用 `:prompt` 后缀。",
                )

        if w_sp:
            if not allow_window:
                w_sp = ""
            elif not parsed["win_valid"] and "invalid_ref_window_scope" not in existing_ids:
                existing_ids.add("invalid_ref_window_scope")
                _add_conflict(
                    conflicts,
                    cid="invalid_ref_window_scope",
                    layer="L3",
                    severity="error",
                    hard=True,
                    message=f"窗口作用域 `:w` 格式无效：`{w_sp}`（示例 `:w0`、`:w0-2`、`:w0,2`）。",
                )
            elif not mv_win_supported and "ref_window_scope_requires_055" not in existing_ids:
                existing_ids.add("ref_window_scope_requires_055")
                _add_conflict(
                    conflicts,
                    cid="ref_window_scope_requires_055",
                    layer="L0",
                    severity="error",
                    hard=True,
                    message=f"参考项作用域 `:{w_sp}` 需 tela v0.5.5+（当前为 tela {tela_ver}）。",
                )

        default_sz = ""
        if (not is_vid) and default_size_fn is not None:
            default_sz = str(default_size_fn(idx) or "")
        out_specs.append(
            _format_ref_spec_with_modifiers(
                clean_p,
                size_spec=sz_sp or default_sz,
                win_spec=w_sp,
                prompt_only=prompt_only,
            )
        )
    return out_specs


def compile_video_plan(
    req: "VideoGenReq",
    cfg: dict[str, Any],
    doc: dict[str, Any],
    *,
    out_path_str: str = "outputs/videos/preview.mp4",
    prompt_arg: str = "@prompt.txt",
    neg_prompt_arg: str = "",
    shots_arg: str = "@storyboard.json",
    audio_resolved: str = "",
    is_preview: bool = False,
) -> dict[str, Any]:
    """Single source of truth for Video generation (L0 -> L6 priority compiler + preview + execution)."""
    models_dir = cfg.get("models_dir", "")
    extra_roots = _fallback_model_roots(cfg, doc)
    target_size = resolve_video_size(req.aspect, req.mp, req.size)
    tw, th = [int(x) for x in target_size.split("x")]
    frames = seconds_to_h3_frames(req.seconds)
    gpu_cc = int(doc.get("gpu_cc") or 0)
    vram_gb = float(doc.get("vram_total_gb") or 0.0)
    vram_free_gb = float(doc.get("vram_free_gb") or 0.0)
    commit_avail_gb = float(doc.get("commit_avail_gb") or 0.0)
    policy = cfg.get("vram_policy", "auto")
    text_quant = _normalize_text_quant(str(cfg.get("text_quant") or "auto"))
    text_int4 = bool(cfg.get("text_int4", False) or text_quant == "int4")
    gpu_limit = _normalize_gpu_limit(req.gpu_limit if req.gpu_limit is not None else cfg.get("gpu_limit"))

    submode = (req.video_submode or "standard").strip().lower()
    if submode not in ("standard", "multiref", "fl2va", "inpaint", "shots"):
        submode = "standard"

    tela_ver = str(doc.get("tela_version") or "")
    mv_win_supported = tela_version_at_least(tela_ver, (0, 5, 5))
    max_aud_refs = 16 if mv_win_supported else 1

    items = [x.strip() for x in req.ref_items if x.strip()]
    if submode == "multiref":
        img_refs = [x for x in items if not _is_video_path(x) and not _is_audio_path(x)][:9]
        vid_refs = [x for x in items if _is_video_path(x)][:16]
        aud_refs = [x for x in items if _is_audio_path(x)][:max_aud_refs]
    elif submode == "inpaint":
        img_refs = [x for x in items if not _is_video_path(x) and not _is_audio_path(x)][:6]
        if not img_refs and req.ref_image.strip():
            img_refs = [req.ref_image.strip()]
        vid_refs = [x for x in items if _is_video_path(x)][:1]
        aud_refs = [x for x in items if _is_audio_path(x)][:1]
    elif submode == "standard":
        img_refs = [req.ref_image.strip()] if req.ref_image.strip() else []
        vid_refs = []
        aud_refs = []
    else:
        img_refs = []
        vid_refs = []
        aud_refs = []

    scan_vid = scan_models_directory(
        Path(models_dir) if models_dir else None,
        gpu_cc=gpu_cc,
        extra_roots=extra_roots,
        tela_version=tela_ver,
    )
    refmod_entries = _parse_refmod_entries(req.refmods, scan_refmods=scan_vid.get("available_refmods"))

    follow_first = bool(getattr(req, "shots_follow_first", True))
    req_lora_in = req.lora
    req_sampler_in = req.sampler
    req_steps_in = int(req.steps or 0)
    req_knots_in = req.knots
    req_shift_in = req.shift
    req_cfg_in = float(req.cfg if req.cfg is not None else 1.0)
    raw_shots_list = req.shots if isinstance(req.shots, list) else []
    if submode == "shots" and follow_first and raw_shots_list and isinstance(raw_shots_list[0], dict):
        sh0 = raw_shots_list[0]
        if (not req_lora_in or req_lora_in == "auto") and str(sh0.get("lora") or "").strip():
            req_lora_in = str(sh0["lora"]).strip()
        if (not req_sampler_in or req_sampler_in == "auto") and str(sh0.get("sampler") or "").strip():
            req_sampler_in = str(sh0["sampler"]).strip()
        if req_steps_in <= 0 and sh0.get("steps") is not None and str(sh0.get("steps")).strip():
            try:
                req_steps_in = int(sh0["steps"])
            except (TypeError, ValueError):
                pass
        if not req_knots_in.strip() and str(sh0.get("knots") or "").strip():
            req_knots_in = str(sh0["knots"]).strip()
        if not req_shift_in.strip() and str(sh0.get("shift") or "").strip():
            req_shift_in = str(sh0["shift"]).strip()
        if abs(req_cfg_in - 1.0) < 1e-6 and sh0.get("cfg") is not None and str(sh0.get("cfg")).strip():
            try:
                req_cfg_in = float(sh0["cfg"])
            except (TypeError, ValueError):
                pass

    is_pure_t2v = submode == "standard" and not img_refs and not items and not refmod_entries
    if submode == "inpaint":
        prefer_role = "ref2va"
    elif submode == "shots":
        shot_has_frames = bool(
            req.first_frame.strip()
            or req.last_frame.strip()
            or any(isinstance(sh, dict) and (str(sh.get("first_frame") or "").strip() or str(sh.get("last_frame") or "").strip()) for sh in raw_shots_list)
        )
        shot_has_refs = bool(
            refmod_entries
            or any(isinstance(sh, dict) and (sh.get("refmod") or sh.get("refmods") or sh.get("ref")) for sh in raw_shots_list)
        )
        prefer_role = "ref2va" if (shot_has_refs and not shot_has_frames) else "fl2va"
    elif submode == "fl2va" or is_pure_t2v:
        prefer_role = "fl2va"
    else:
        prefer_role = "ref2va"

    resolved_dwd = resolve_dwd_adapter(
        models_dir,
        req.dwd_adapter,
        gpu_cc=gpu_cc,
        extra_roots=extra_roots,
        tela_version=tela_ver,
    )
    has_dwd = bool(resolved_dwd)
    has_cn_vid = (
        (getattr(req, "controlnet", "off") or "off").strip().lower() not in ("", "off", "none")
        or bool((getattr(req, "control_media", "") or "").strip())
    )
    prefer_prec = "int8" if (has_dwd or has_cn_vid) else ""

    effective_ckpt, effective_lora = resolve_auto_checkpoint_and_lora(
        models_dir,
        req.checkpoint,
        req_lora_in,
        prefer_role,
        gpu_cc=gpu_cc,
        prefer_precision=prefer_prec,
        allow_missing_for_preview=is_preview,
        extra_roots=extra_roots,
        tela_version=tela_ver,
        allow_same_family_role_map=(submode == "shots" and follow_first),
        require_pruned_adaln=has_dwd or has_cn_vid,
    )
    vid_extra_loras = _normalize_extra_loras(
        getattr(req, "extra_loras", None),
        legacy_lora2=req.lora2,
        legacy_lora2_strength=req.lora2_strength,
        default_mode=req.lora_mode,
        primary_lora=effective_lora,
    )
    for ex in vid_extra_loras:
        ex["cli_file"] = resolve_model_cli_spec(ex["file"], scan_vid.get("available_loras", []))

    conflicts, valid_knots = _validate_l0_l2_l3_common(
        task_kind="video",
        submode=submode,
        effective_ckpt=effective_ckpt,
        effective_lora=effective_lora,
        lora2_file=req.lora2,
        extra_loras=vid_extra_loras,
        lora_mode=req.lora_mode,
        dwd_adapter=resolved_dwd,
        dit_quant=req.dit_quant,
        text_quant=text_quant,
        attn_quant=req.attn_quant,
        vae_dec_quant=req.vae_dec_quant,
        ref_cache=req.ref_cache,
        sampler=req_sampler_in,
        steps=req_steps_in,
        knots_raw=req_knots_in,
        shift=req_shift_in,
        cfg=req_cfg_in,
        step_cache=req.step_cache,
        gpu_cc=gpu_cc,
        tela_version=tela_ver,
        models_dir=models_dir,
        expert_override=bool(req.expert_override),
        tela_caps=doc.get("tela_caps") if isinstance(doc.get("tela_caps"), dict) else None,
    )

    if (req.aspect or "").strip().lower() == "custom" and (tw * th) / 1_000_000.0 > 2.2:
        _add_conflict(
            conflicts,
            cid="custom_size_high_mp",
            layer="L3",
            severity="warn",
            hard=False,
            message=f"自定义分辨率 {tw}×{th} ({(tw * th) / 1_000_000.0:.2f} MP) 超出视频官方 2.0MP 上限，显存需求与耗时将明显上升。",
            fix_label="切回 16:9",
            fix_patch={"aspect": "16:9"},
            expert_override=bool(req.expert_override),
        )

    if req.dwd_adapter and req.dwd_adapter.strip().lower() == "auto_pih3" and not resolved_dwd:
        _add_conflict(
            conflicts,
            cid="dwd_not_installed",
            layer="L2",
            severity="error",
            hard=True,
            message="本机未安装 pi-H3 1.5 4步 DWD 适配器，请先在「模型管家」下载，或切换其它流派。",
            fix_label="关闭 DWD 切回 LightX2V 8步",
            fix_patch={"recipe_id": "builtin_lightx2v8"},
        )

    # L1/L4: v0.5.1–v0.5.8 submode, multi-video, multi-audio (<Audio 1..16>), :w<spec>, inpaint & shots validation
    all_vid_refs = [x for x in items if _is_video_path(x)] if submode == "multiref" else vid_refs
    all_aud_refs = [x for x in items if _is_audio_path(x)] if submode == "multiref" else aud_refs
    if submode == "multiref":
        if not is_preview and not items and not refmod_entries:
            _add_conflict(conflicts, cid="multiref_empty", layer="L1", severity="error", hard=True, message="多参模式下请至少添加 1 个参考素材或 RefMod 模块。")
        bad_aac = [x for x in items if Path(_split_ref_item_spec(x)[0]).suffix.lower() == ".aac"]
        if bad_aac:
            _add_conflict(conflicts, cid="bad_aac", layer="L1", severity="error", hard=True, message="Tela 不支持裸 .aac 音频，请转换为 .wav / .mp3 / .m4a / .flac / .ogg。")
        if len(all_vid_refs) > 16:
            _add_conflict(conflicts, cid="too_many_videos", layer="L1", severity="error", hard=True, message="多视频参考上限为 16 个（k_max_guides=16），请减少参考视频数量。")
        if len(all_aud_refs) > max_aud_refs:
            msg_aud = f"多参模式最多支持 {max_aud_refs} 个参考音频。" if max_aud_refs > 1 else "多参模式最多支持 1 个参考音频（升级 tela v0.5.5+ 可解锁 16 路）。"
            _add_conflict(conflicts, cid="too_many_audios", layer="L1", severity="error", hard=True, message=msg_aud)
        for it in items:
            _, _, wspec, wvalid = _split_ref_item_spec(it)
            if wspec:
                if not wvalid:
                    _add_conflict(conflicts, cid="invalid_ref_window_scope", layer="L3", severity="error", hard=True, message=f"窗口作用域 `:w` 格式无效：`{wspec}`（示例 `:w0`、`:w0-2`、`:w0,2`）。")
                    break
                if not mv_win_supported:
                    _add_conflict(conflicts, cid="ref_window_scope_requires_055", layer="L0", severity="error", hard=True, message=f"参考项作用域 `:{wspec}` 需 tela v0.5.5+（当前为 tela {tela_ver}）。")
                    break
    if len(all_vid_refs) > 1 and not tela_version_at_least(tela_ver, (0, 5, 0)):
        _add_conflict(
            conflicts,
            cid="multi_video_requires_050",
            layer="L0",
            severity="error",
            hard=True,
            message=f"多视频合拍 (<Video 1..{len(all_vid_refs)}>) 需 tela v0.5.0+（当前为 tela {tela_ver}）。",
        )

    if submode == "fl2va" and not is_preview and not req.first_frame.strip() and not req.last_frame.strip():
        _add_conflict(conflicts, cid="fl2va_empty", layer="L1", severity="error", hard=True, message="首尾帧模式下请至少上传一张『起始首帧图』或『结束尾帧图』。")

    canvas_p = (req.canvas_path or "").strip()

    mask_p = (req.mask_path or "").strip()
    denoise_val = float(req.denoise if req.denoise is not None else 0.85)
    if submode == "inpaint":
        if not tela_version_at_least(tela_ver, (0, 5, 0)):
            _add_conflict(conflicts, cid="inpaint_requires_050", layer="L0", severity="error", hard=True, message=f"局部重绘 (--canvas) 需 tela v0.5.0+（当前为 tela {tela_ver}）。")
        if not canvas_p and not is_preview:
            _add_conflict(conflicts, cid="inpaint_canvas_missing", layer="L1", severity="error", hard=True, message="局部重绘模式必须上传『原视频底板 (--canvas)』。")
        if req.facefix and not mask_p and not is_preview:
            _add_conflict(conflicts, cid="facefix_mask_missing", layer="L1", severity="error", hard=True, message="启用高清局部精修 (--facefix) 必须上传『黑白遮罩 (--mask)』。")
        if not (0.0 < denoise_val <= 1.0):
            _add_conflict(conflicts, cid="invalid_denoise", layer="L3", severity="error", hard=True, message="重绘强度 (`--denoise`) 必须在 (0, 1] 范围内。", fix_label="设为 0.85", fix_patch={"denoise": 0.85})
        if infer_ckpt_role(effective_ckpt) == "image":
            _add_conflict(conflicts, cid="inpaint_requires_ref2va", layer="L3", severity="error", hard=False, message="局部重绘需配合 Ref2VA / FL2VA 底座，不能使用 PDD 静帧底座。", fix_label="切回自动底座", fix_patch={"checkpoint": "auto", "lora": "auto"}, expert_override=bool(req.expert_override))

    norm_shots: list[dict[str, Any]] = []
    if submode == "shots":
        if not tela_version_at_least(tela_ver, (0, 5, 0)):
            _add_conflict(conflicts, cid="shots_requires_050", layer="L0", severity="error", hard=True, message=f"故事板连拍 (`--shots`) 需 tela v0.5.0+（当前为 tela {tela_ver}）。")
        norm_shots, shot_errs = _normalize_shots_payload(
            req.shots,
            shots_follow_first=follow_first,
            scan_refmods=scan_vid.get("available_refmods"),
            global_refmod_specs=[rm["spec"] for rm in refmod_entries],
        )
        if shot_errs and (not is_preview or any("prompt" not in e for e in shot_errs)):
            _add_conflict(conflicts, cid="invalid_shots", layer="L1", severity="error", hard=True, message="故事板参数错误：" + "；".join(shot_errs[:2]))
        elif not norm_shots and not is_preview:
            _add_conflict(conflicts, cid="shots_empty", layer="L1", severity="error", hard=True, message="故事板模式请至少添加 1 个分镜条目。")
        if not tela_version_at_least(tela_ver, (0, 5, 13)):
            for s_idx, sh in enumerate(norm_shots, 1):
                if not sh.get("ref"):
                    continue
                has_ff_conflict = bool(
                    sh.get("first_frame")
                    or sh.get("last_frame")
                    or (s_idx == 1 and req.first_frame.strip())
                    or (s_idx == len(norm_shots) and req.last_frame.strip())
                    or (s_idx > 1 and sh.get("chain") is not False)
                )
                if has_ff_conflict:
                    _add_conflict(
                        conflicts,
                        cid="shot_ref_frame_mutex",
                        layer="L3",
                        severity="error",
                        hard=True,
                        message=f"第 {s_idx} 镜同时使用了 ref 与首尾帧或承接上一镜（tela v0.5.13+ 可混用），请取消首尾帧并设 chain 为 false 或升级引擎。",
                    )
                    break

    if refmod_entries and not tela_version_at_least(tela_ver, (0, 5, 0)):
        _add_conflict(conflicts, cid="refmod_requires_050", layer="L0", severity="error", hard=True, message=f"`--refmod` 潜空间模块需 tela v0.5.0+（当前为 tela {tela_ver}）。")

    if gpu_limit >= 10 and not tela_version_at_least(tela_ver, (0, 4, 25)):
        _add_conflict(conflicts, cid="gpu_limit_requires_0425", layer="L0", severity="warn", hard=False, message=f"GPU 功耗限流 (`--gpu-limit`) 需 tela v0.4.25+，当前引擎 {tela_ver} 将不识别该参数。")

    spark_off = (req.spark_mode or "auto").strip().lower() == "off" or (
        (req.spark_mode or "auto").strip().lower() == "auto" and policy == "quality"
    )
    eff_cfg = req_cfg_in
    raw_wf = int(req.window_frames or 141)
    raw_wo = int(req.window_overlap or 39)
    eff_win_mode = "off" if ((len(all_vid_refs) > 1 and not mv_win_supported) or submode in ("inpaint", "shots")) and req.window_mode == "auto" else req.window_mode
    prompt_beats = 1 if submode in ("inpaint", "shots") or (len(all_vid_refs) > 1 and not mv_win_supported) else count_prompt_window_beats(req.prompt)
    resolved_vid_te_name = (
        req.text_encoder
        if req.text_encoder and req.text_encoder.strip() not in ("", "auto")
        else str(((scan_vid.get("available_text_encoders") or [{}])[0]).get("filename") or "")
    )
    vplan = evaluate_vram_and_window(
        vram_total_gb=vram_gb,
        vram_free_gb=vram_free_gb,
        commit_avail_gb=commit_avail_gb,
        ckpt_precision=infer_ckpt_precision(effective_ckpt),
        dit_quant=req.dit_quant,
        width=tw,
        height=th,
        frames=frames,
        is_image=False,
        is_swap=False,
        has_video_ref=bool(vid_refs),
        ref_img_count=len(img_refs),
        cfg=eff_cfg,
        spark_off=spark_off,
        spark_warmup=req.spark_warmup,
        has_dwd=has_dwd,
        window_mode=eff_win_mode,
        window_frames=raw_wf,
        window_overlap=raw_wo,
        vram_policy=policy,
        text_int4=text_int4,
        text_quant=text_quant,
        text_encoder=resolved_vid_te_name,
        prompt_beats=prompt_beats,
        vram_budget_mode=str(cfg.get("vram_budget_mode") or "recommended"),
        vram_budget_custom_gb=float(cfg.get("vram_budget_custom_gb") or 0.0),
        tela_version=tela_ver,
    )

    use_window = bool(vplan["use_window"])
    wf = int(vplan["window_frames"])
    wo = int(vplan["window_overlap"])
    actual_windows = int(vplan.get("actual_windows") or 1)

    if use_window and len(all_vid_refs) > 1 and not mv_win_supported:
        _add_conflict(
            conflicts,
            cid="multi_video_window_mutex",
            layer="L4",
            severity="error",
            hard=True,
            message="多视频参考 (>1) 在 tela <0.5.5 底层禁止启用分窗滑窗 (`--window-frames`)；升级至 v0.5.5+ 后自动放行。",
            fix_label="关闭分窗 (单次直出)",
            fix_patch={"window_mode": "off"},
        )
    if use_window and submode == "shots":
        use_window = False
        vplan["use_window"] = False
        actual_windows = 1

    valid_w_blend, w_blend_err = _parse_window_blend(req.window_blend)
    eff_sampler = _resolve_effective_sampler(req_sampler_in, effective_lora, resolved_dwd, effective_ckpt, bool(valid_knots))
    if use_window and w_blend_err:
        _add_conflict(
            conflicts,
            cid="invalid_window_blend",
            layer="L4",
            severity="error",
            hard=True,
            message=w_blend_err,
            fix_label="切回自动融合",
            fix_patch={"window_blend": "auto"},
        )
    elif use_window and eff_sampler in MULTISTEP_SAMPLERS and (
        valid_w_blend == "average"
        or valid_w_blend.startswith("warmup")
        or (valid_w_blend == "auto" and bool(vid_refs))
    ):
        _add_conflict(
            conflicts,
            cid="multistep_window_blend_pin_only",
            layer="L4",
            severity="error",
            hard=True,
            message=f"多步求解采样器 `{eff_sampler}` 在分窗渲染下仅支持 `--window-blend pin`（平均/warmup 会破坏跨窗积分历史）。",
            fix_label="接缝策略切为 pin",
            fix_patch={"window_blend": "pin"},
        )
    elif use_window and valid_w_blend.startswith("warmup") and not tela_version_at_least(tela_ver, (0, 4, 23)):
        _add_conflict(
            conflicts,
            cid="warmup_blend_requires_0423",
            layer="L0",
            severity="warn",
            hard=False,
            message=f"`--window-blend {valid_w_blend}` 需 tela v0.4.23+，当前 {tela_ver} 建议升级引擎或改用 `pin` / `auto`。",
            fix_label="改用 pin 锁定接缝",
            fix_patch={"window_blend": "pin"},
        )

    if req.window_mode == "manual" and (raw_wf != wf or raw_wo != wo):
        _add_conflict(
            conflicts,
            cid="window_phase_snapped",
            layer="L4",
            severity="warn",
            hard=False,
            message=f"手动滑窗参数已自动对齐 MiniMax-H3 17k+5 相位网格：{raw_wf}/{raw_wo} → {wf}/{wo} 帧（防引擎 phase 报错）。",
            fix_label=f"对齐为 {wf}/{wo}",
            fix_patch={"window_frames": wf, "window_overlap": wo},
        )

    if use_window and (eff_cfg > 1.0 or has_dwd):
        if req.window_mode == "manual":
            if has_dwd:
                _add_conflict(
                    conflicts,
                    cid="window_dwd_mutex",
                    layer="L4",
                    severity="error",
                    hard=True,
                    message="长视频分窗 (MultiDiffusion) 与 pi-H3 DWD 适配器引擎级互斥。",
                    fix_label="关闭分窗 (单次直出)",
                    fix_patch={"window_mode": "off"},
                )
            if eff_cfg > 1.0:
                _add_conflict(
                    conflicts,
                    cid="window_cfg_mutex",
                    layer="L4",
                    severity="error",
                    hard=True,
                    message="长视频分窗 (MultiDiffusion) 不支持 CFG > 1.0，必须将 CFG 设为 1.0 或关闭分窗。",
                    fix_label="CFG 归 1.0",
                    fix_patch={"cfg": 1.0},
                )
        else:
            if eff_cfg > 1.0:
                eff_cfg = 1.0
                _add_conflict(
                    conflicts,
                    cid="auto_window_cfg_downgrade",
                    layer="L4",
                    severity="warn",
                    hard=False,
                    message="按 || 分窗渲染不支持 CFG > 1.0，执行时已自动降回 CFG=1.0。",
                    fix_label="同步 CFG=1.0",
                    fix_patch={"cfg": 1.0},
                )
            if has_dwd:
                use_window = False
                vplan["use_window"] = False
                actual_windows = 1

    # Prompt-beat vs Window consistency foolproofing
    if req.window_mode == "auto" and prompt_beats >= 2 and has_dwd:
        _add_conflict(
            conflicts,
            cid="dwd_ignores_prompt_beats",
            layer="L4",
            severity="warn",
            hard=False,
            message=f"提示词包含 {prompt_beats} 段 || 分窗符，但 pi-H3 DWD 模式不支持分窗，将整段一次直出；如需按段分窗请切换 LightX2V / Pika / CZX 流派。",
            fix_label="切回 LightX2V 8步",
            fix_patch={"recipe_id": "builtin_lightx2v8"},
        )
    elif req.window_mode == "off" and prompt_beats >= 2:
        _add_conflict(
            conflicts,
            cid="single_pass_with_prompt_beats",
            layer="L4",
            severity="warn",
            hard=False,
            message=f"提示词包含 {prompt_beats} 段 || 分窗符，但当前选择了「强制单次直出」，不会按 || 分窗；如需分段接力请切回「智能模式」。",
            fix_label="切回智能模式",
            fix_patch={"window_mode": "auto"},
        )
    elif use_window and actual_windows >= 2 and prompt_beats <= 1:
        _add_conflict(
            conflicts,
            cid="window_without_prompt_beats",
            layer="L4",
            severity="warn",
            hard=False,
            message=f"当前手动滑窗会把视频拆成 {actual_windows} 个窗口，但提示词未用 || 分段——所有窗口都会演同一段剧情导致画面重复！建议切回「智能模式（单次整段直出）」，或在提示词中用 || 写出 {actual_windows} 段剧情。",
            fix_label="切回智能整段直出",
            fix_patch={"window_mode": "auto"},
        )
    if use_window and prompt_beats >= 2 and actual_windows != prompt_beats:
        ideal_wf, ideal_wo = compute_window_for_beats(frames, prompt_beats, wo)
        ideal_cnt = count_h3_windows(frames, ideal_wf, ideal_wo)
        if ideal_cnt == prompt_beats:
            _add_conflict(
                conflicts,
                cid="window_beat_count_mismatch",
                layer="L4",
                severity="warn",
                hard=False,
                message=f"提示词共有 {prompt_beats} 段 || 剧情，但当前滑窗 ({wf}/{wo}f) 会拆成 {actual_windows} 个窗口，段数不匹配。",
                fix_label=f"对齐为 {prompt_beats} 窗 ({ideal_wf}/{ideal_wo}f)",
                fix_patch={"window_frames": ideal_wf, "window_overlap": ideal_wo},
            )
        else:
            _add_conflict(
                conflicts,
                cid="window_beat_count_mismatch",
                layer="L4",
                severity="warn",
                hard=False,
                message=f"当前时长 {frames}f（{frames/24.0:.1f}s）最多拆出 {actual_windows} 个窗口（单窗下限 73f），但提示词写了 {prompt_beats} 段 ||，请拉长视频时长或合并部分 || 分段。",
            )
    elif not use_window and frames / 24.0 > MAX_SAFE_SINGLE_PASS_SECONDS:
        pass  # Evaluated uniformly via _analyze_video_window_safety guards below

    if submode != "shots" and (req.prompt or "").strip():
        for dwarn in _lint_prompt_density(req.prompt, cfg=eff_cfg, is_viggle_edit=False):
            _add_conflict(
                conflicts,
                cid="prompt_density_warn",
                layer="L3",
                severity="warn",
                hard=False,
                message=dwarn,
                expert_override=bool(req.expert_override),
            )

    wsafe = _analyze_video_window_safety(req, cfg, vplan, frames, tw, th, use_window, vram_gb)
    dur_s = wsafe["dur"]
    rec_beats = recommend_long_video_beats(dur_s)
    vplan["est_tela_single_pass_gb"] = wsafe["est_tela_sp_gb"]
    vplan["effective_cli_budget_gb"] = wsafe["eff_cli_budget_gb"]
    vplan["single_pass_locked"] = bool(wsafe["single_pass_lock_wf"] > 0)
    vplan["single_pass_lock_wf"] = wsafe["single_pass_lock_wf"]
    vplan["recommended_beats"] = rec_beats

    if not wsafe["is_shots"] and not wsafe["is_inpaint"]:
        if dur_s > MAX_SAFE_SINGLE_PASS_SECONDS:
            if wsafe["has_multi_video"] and not mv_win_supported:
                _add_conflict(
                    conflicts,
                    cid="multi_video_long_duration_risk",
                    layer="L4",
                    severity="warn",
                    hard=False,
                    message=f"当前为多视频参考且时长达 {dur_s:.1f}s，tela <0.5.5 禁止多视频滑窗，超过 22 秒极易爆显存或重演，建议降至 20 秒以内或改用故事板。",
                    fix_label="降回 20s 安全时长",
                    fix_patch={"seconds": 20},
                )
            elif wsafe["prompt_beats"] <= 1 and not wsafe["has_explicit_wf_flag"]:
                _add_conflict(
                    conflicts,
                    cid="long_video_requires_prompt_beats",
                    layer="L4",
                    severity="error",
                    hard=True,
                    message=f"当前时长 {dur_s:.1f}s 已超 22 秒单段上限且未用 || 分段，直接生成会触发重复动作或爆显存！请至少拆为 {rec_beats} 段 || 或切换故事板。",
                    fix_label="AI 按时长自动拆 || 分段",
                    fix_patch={"ai_split_beats": rec_beats},
                )
                vplan["level"] = "err"
                vplan["summary"] = f"长视频（{dur_s:.1f}s）需先用 || 拆分为多段剧情，避免触发引擎重复执行单句提示词。"
            elif use_window and wf > HARD_SINGLE_WINDOW_FRAMES:
                _add_conflict(
                    conflicts,
                    cid="window_per_beat_too_long",
                    layer="L4",
                    severity="error",
                    hard=True,
                    message=f"当前 {dur_s:.1f}s 仅拆了 {wsafe['prompt_beats']} 段 ||，单窗长达 {wf/24.0:.1f}s（超过 22 秒上限），仍会重演或爆显存。请扩写为至少 {rec_beats} 段 ||。",
                    fix_label="AI 按时长自动拆 || 分段",
                    fix_patch={"ai_split_beats": rec_beats},
                )
                vplan["level"] = "err"
                vplan["summary"] = f"当前 || 分段过少导致单窗达 {wf/24.0:.1f}s，请增加分段避免重演或爆显存。"
            elif use_window and wf > 362:
                _add_conflict(
                    conflicts,
                    cid="window_per_beat_advisory",
                    layer="L4",
                    severity="warn",
                    hard=False,
                    message=f"当前单窗时长约 {wf/24.0:.1f}s（最佳为 6~10 秒），建议扩写到 {rec_beats} 段 || 以获得更连贯的动作演变与更低显存占用。",
                    fix_label="AI 按时长自动拆 || 分段",
                    fix_patch={"ai_split_beats": rec_beats},
                )
        elif not use_window and not wsafe["can_lock_single_pass"] and wsafe["tela_would_auto_window"] and not vplan.get("stream_floor_tight"):
            auto_beats = max(2, count_h3_windows(frames, 141, 39))
            _add_conflict(
                conflicts,
                cid="tela_auto_window_risk",
                layer="L5",
                severity="warn",
                hard=False,
                message=(
                    f"当前 {dur_s:.1f}s（含 {wsafe['img_cnt']} 张参考图）引擎负载约 {wsafe['est_tela_sp_gb']}G，"
                    f"已高于 {wsafe['eff_cli_budget_gb']:g}G 预算，直接单句运行会触发内部切窗导致剧情重复！请先降分辨率或改用 || 分段。"
                ),
                fix_label="AI 按时长自动拆 || 分段",
                fix_patch={"ai_split_beats": auto_beats},
            )
            if vplan.get("level") == "ok":
                vplan["level"] = "warn"
                vplan["summary"] = f"单次负载（~{wsafe['est_tela_sp_gb']}G）超出 {wsafe['eff_cli_budget_gb']:g}G 预算，可能触发自动分窗导致剧情重复，建议降分辨率或拆 ||。"

    # Spark warmup / dense high-load warning
    mp_sec = (tw * th / 1_000_000.0) * (frames / 24.0)
    if mp_sec >= 6.0 and (spark_off or (req.spark_warmup is not None and req.spark_warmup >= 0.1)):
        _add_conflict(
            conflicts,
            cid="high_load_dense_attn",
            layer="L4",
            severity="warn",
            hard=False,
            message=f"高像素长视频 ({tw}×{th} · {frames}帧) 下关闭 Spark 或开启 spark-warmup={req.spark_warmup} 会让前几步走 O(N²) 稠密注意力，显著推高显存与耗时。",
            fix_label="清空 warmup 走全稀疏加速",
            fix_patch={"spark_mode": "on", "spark_warmup": None},
        )

    # L5: Small-GPU resident=0 activation floor guard (warns before Tela is forced into internal windowing or OOM!)
    if vplan.get("stream_floor_tight"):
        cur_mp = (tw * th) / 1_000_000.0
        target_mp = "0.4" if vram_gb <= 7.0 else "0.5"
        fix_kw = (
            {"fix_label": f"降到 {target_mp} MP 安全档", "fix_patch": {"mp": target_mp}}
            if cur_mp > float(target_mp) + 0.08
            else {}
        )
        _add_conflict(
            conflicts,
            cid="small_vram_single_pass_tight",
            layer="L5",
            severity="warn",
            hard=False,
            message=(
                f"当前 {vram_gb:.0f}G 显存按块流式预算为 {vplan['vram_budget']}，即使 50 层全部流式卸载，"
                f"{cur_mp:.2f}MP × {frames/24.0:.1f}s 的单次激活显存仍约需 ~{vplan['est_stream_floor_gb']}G"
                "（超出预算，可能触发引擎内部强切窗导致剧情重复或爆显存）。建议降低像素档位、换用 INT4 底座，或在提示词用 || 写多段。"
            ),
            **fix_kw,
        )

    # Audio arg resolution (multi-video forced needs standalone audio; inpaint keeps canvas audio when available)
    audio_arg = audio_resolved.strip() if audio_resolved.strip() else (req.audio_mode or "generate")
    if not audio_resolved.strip():
        if audio_arg == "custom_file":
            audio_arg = req.audio_file.strip() if req.audio_file.strip() else "generate"
        elif audio_arg == "forced":
            if submode == "inpaint" and canvas_p:
                audio_arg = canvas_p
            elif len(aud_refs) >= 2:
                audio_arg = "generate"
                _add_conflict(
                    conflicts,
                    cid="multi_audio_forced_conflict",
                    layer="L1",
                    severity="warn",
                    hard=False,
                    message=f"检测到 {len(aud_refs)} 路独立人声参考 (<Audio 1..{len(aud_refs)}>)，引擎禁止与 `--audio forced` 混用，已自动切换为 AI 混合立体声 (`generate`)。",
                    fix_label="切为 AI 生成立体声",
                    fix_patch={"audio_mode": "generate"},
                )
            elif len(vid_refs) > 1 and not (aud_refs or req.audio_file.strip()):
                audio_arg = "generate"
                _add_conflict(
                    conflicts,
                    cid="multi_video_forced_audio_fallback",
                    layer="L1",
                    severity="warn",
                    hard=False,
                    message="多视频参考时 `--audio forced` 必须配合独立音轨，已自动切换为 AI 同步音频 (`generate`)。",
                )
            elif not vid_refs and not aud_refs:
                audio_arg = "generate"
        elif submode == "inpaint" and audio_arg == "auto":
            audio_arg = canvas_p or "generate"
        elif len(aud_refs) >= 2 and audio_arg not in ("generate", "none"):
            audio_arg = "generate"

    # Build real command (resolve nested ComfyUI subfolders directly without creating hardlinks)
    cli_ckpt = resolve_model_cli_spec(effective_ckpt, scan_vid.get("available_dit", []))
    cli_lora = resolve_model_cli_spec(effective_lora, scan_vid.get("available_loras", []))
    cli_lora2 = resolve_model_cli_spec(req.lora2, scan_vid.get("available_loras", [])) if req.lora2.strip() else ""
    cli_dwd = resolve_model_cli_spec(resolved_dwd, scan_vid.get("available_dwd_adapters", [])) if resolved_dwd else ""
    cli_te = (
        resolve_model_cli_spec(req.text_encoder, scan_vid.get("available_text_encoders", []))
        if req.text_encoder and req.text_encoder.strip() not in ("", "auto")
        else _resolve_auto_text_encoder_cli(scan_vid, models_dir, text_quant, text_int4)
    )
    cli_vvae = _resolve_effective_video_vae_cli(scan_vid, models_dir)
    cli_avae = _resolve_nested_catalog_vae(scan_vid, "audio_vae_fp32", models_dir)
    tela_caps_vid = doc.get("tela_caps") if isinstance(doc.get("tela_caps"), dict) else compute_tela_capabilities(tela_ver, probe_cli=True)
    ram_flags_vid = compute_ram_budget_flags(
        cfg,
        ram_budget_supported=bool(tela_caps_vid.get("ram_budget", False)),
        spill_dir_supported=bool(tela_caps_vid.get("spill_dir", False)),
    )

    srr_vid = (getattr(req, "spark_reblock_reuse", "on") or "on").strip().lower()
    if srr_vid == "off" and not tela_caps_vid.get("spark_reblock_reuse"):
        _add_conflict(
            conflicts,
            cid="spark_reblock_reuse_requires_0520",
            layer="L0",
            severity="warn",
            hard=False,
            message=f"`--spark-reblock-reuse off` 需 tela v0.5.20+（当前为 tela {tela_ver or '未知'}），本次将忽略该开关。",
            fix_label="切回自动复用 (on)",
            fix_patch={"spark_reblock_reuse": "on"},
        )

    flags = select_quant_and_lora_flags(
        effective_ckpt,
        effective_lora,
        vram_gb,
        policy,
        gpu_cc=gpu_cc,
        text_int4=text_int4,
        text_quant=text_quant,
        gpu_limit=gpu_limit,
        dit_quant=req.dit_quant,
        attn_quant=req.attn_quant,
        vae_enc_quant=req.vae_enc_quant,
        vae_dec_quant=req.vae_dec_quant,
        cuda_graph=req.cuda_graph,
        ref_vlm_drop=req.ref_vlm_drop,
        ref_cache=req.ref_cache,
        lora_strength=req.lora_strength,
        lora_mode=req.lora_mode,
        lora2_file=req.lora2,
        lora2_strength=req.lora2_strength,
        extra_loras=vid_extra_loras,
        dwd_adapter=resolved_dwd,
        steps=req_steps_in,
        sampler=req_sampler_in,
        cfg=eff_cfg,
        shift=req_shift_in,
        knots=valid_knots,
        spark_mode=req.spark_mode,
        spark_tau=req.spark_tau,
        spark_warmup=req.spark_warmup,
        spark_min_rows=req.spark_min_rows,
        spark_topk=req.spark_topk,
        step_cache=req.step_cache,
        step_cache_thresh=req.step_cache_thresh,
        text_encoder=req.text_encoder,
        is_video=True,
        explicit_vram_budget=vplan["vram_budget"],
        cli_lora_file=cli_lora,
        cli_lora2_file=cli_lora2,
        cli_dwd_adapter=cli_dwd,
        cli_text_encoder=cli_te,
        cli_video_vae=cli_vvae,
        cli_audio_vae=cli_avae,
        skip_auto_vram_cap=not bool(vplan["vram_budget"]),
        ram_budget_flags=ram_flags_vid,
        spark_reblock_reuse=srr_vid,
        tela_caps=tela_caps_vid,
    )

    # P0-3: when ComfyUI fallback roots exist, omit `--models` so tela keeps discovering
    # them (TELA_MODELS in _tela_runtime_env still pins the primary root).
    vid_models_args: list[str] = (
        [] if extra_roots else ["--models", models_dir]
    )

    # P0-2: tela inpaint auto-derives full_frames = ((count-5)/17)*17+5 from the canvas
    # and hard-crashes when an explicit `--frames` exceeds it (e.g. 24fps 5.0s -> 124f
    # vs a 120-frame canvas). Omit `--frames` by default and only keep it when the user
    # explicitly requested a duration strictly shorter than the auto-aligned length.
    emit_frames_flag = submode != "inpaint"
    eff_frames = frames
    if submode == "inpaint":
        canvas_frame_count = 0
        if canvas_p and Path(canvas_p).is_file():
            canvas_meta = probe_media_file(Path(canvas_p))
            canvas_frame_count = int(canvas_meta.get("nb_frames") or 0)
            if canvas_frame_count <= 0:
                canvas_dur = float(canvas_meta.get("duration") or 0.0)
                canvas_fps = float(canvas_meta.get("fps") or 0.0)
                if canvas_dur > 0 and canvas_fps > 0:
                    canvas_frame_count = int(round(canvas_dur * canvas_fps))
        if canvas_frame_count >= 5:
            auto_canvas_frames = ((canvas_frame_count - 5) // 17) * 17 + 5
            if frames < auto_canvas_frames:
                emit_frames_flag = True  # user explicitly chose a shorter duration
            else:
                emit_frames_flag = False
                eff_frames = auto_canvas_frames
                if frames > canvas_frame_count:
                    _add_conflict(
                        conflicts,
                        cid="inpaint_frames_auto_aligned",
                        layer="L3",
                        severity="info",
                        hard=False,
                        message=(
                            f"重绘底板约 {canvas_frame_count} 帧（{canvas_frame_count / 24.0:.1f}s），"
                            f"已交由 tela 引擎自动对齐为 {auto_canvas_frames} 帧，避免 `inpaint: canvas has {canvas_frame_count} frames, {frames} needed` 崩溃。"
                        ),
                    )
        else:
            # Canvas missing or unprobeable -> let tela auto-adapt to the real length.
            emit_frames_flag = False

    cmd = [
        str(TELA_EXE),
        "render",
        *_device_cli_flags(doc, cfg),
        *vid_models_args,
        "--checkpoint",
        cli_ckpt,
        *flags,
        "--size",
        target_size,
        *(["--frames", str(eff_frames)] if emit_frames_flag else []),
        "--audio",
        audio_arg,
        "--crf",
        str(max(0, min(51, int(req.crf if req.crf is not None else 16)))),
        "--pix-fmt",
        req.pix_fmt if req.pix_fmt in ("yuv420p", "yuv444p") else "yuv420p",
        "--seed",
        str(req.seed),
    ]

    if eff_cfg > 1.0 and neg_prompt_arg:
        cmd += ["--prompt-neg", neg_prompt_arg]

    if use_window:
        w_rope = req.window_rope if req.window_rope in ("local", "global") else "local"
        cmd += ["--window-frames", str(wf), "--window-overlap", str(wo), "--window-rope", w_rope, "--window-blend", valid_w_blend]
    elif wsafe.get("single_pass_lock_wf", 0) > 0:
        cmd += ["--window-frames", str(wsafe["single_pass_lock_wf"])]

    for rm in refmod_entries:
        cmd += ["--refmod", rm["spec"]]

    if submode == "fl2va":
        if req.first_frame.strip():
            cmd += ["--first-frame", req.first_frame.strip()]
        if req.last_frame.strip():
            cmd += ["--last-frame", req.last_frame.strip()]
    elif submode == "inpaint":
        cmd += ["--canvas", canvas_p or "<canvas_video>"]
        mask_spec = _build_mask_cli_spec(mask_p, invert=req.mask_invert, grow=req.mask_grow, feather=req.mask_feather)
        if mask_spec:
            cmd += ["--mask", mask_spec]
        cmd += ["--denoise", f"{denoise_val:g}"]
        dd = (req.diff_diffusion or "auto").strip().lower()
        if dd in ("auto", "on", "off") and (dd != "auto" or mask_spec):
            cmd += ["--diff-diffusion", dd]
        if req.facefix:
            cmd += ["--facefix"]
        if img_refs:
            mp_cap = "0.92mp" if len(img_refs) <= 2 else "0.5mp"
            for rspec in _validate_and_format_ref_list(
                img_refs,
                conflicts=conflicts,
                tela_caps=tela_caps_vid,
                tela_ver=tela_ver,
                allow_window=True,
                default_size_fn=lambda _: mp_cap,
            ):
                cmd += ["--ref", rspec]
        for rspec in _validate_and_format_ref_list(
            vid_refs + aud_refs,
            conflicts=conflicts,
            tela_caps=tela_caps_vid,
            tela_ver=tela_ver,
            allow_window=True,
        ):
            cmd += ["--ref", rspec]
    elif submode == "multiref":
        ordered = img_refs + vid_refs + aud_refs
        mp_cap = "0.92mp" if len(img_refs) <= 2 else "0.5mp"
        for rspec in _validate_and_format_ref_list(
            ordered,
            conflicts=conflicts,
            tela_caps=tela_caps_vid,
            tela_ver=tela_ver,
            allow_window=True,
            default_size_fn=lambda _: mp_cap,
        ):
            cmd += ["--ref", rspec]
    elif submode == "shots":
        if req.first_frame.strip():
            cmd += ["--first-frame", req.first_frame.strip()]
        if req.last_frame.strip():
            cmd += ["--last-frame", req.last_frame.strip()]
        cmd += ["--shots", shots_arg]
    else:
        if img_refs:
            for rspec in _validate_and_format_ref_list(
                img_refs[:1],
                conflicts=conflicts,
                tela_caps=tela_caps_vid,
                tela_ver=tela_ver,
                allow_window=True,
                default_size_fn=lambda _: "0.92mp",
            ):
                cmd += ["--ref", rspec]

    extra_tokens = parse_extra_cli_args(req.extra_args)
    conflicts.extend(_audit_extra_cli_args(extra_tokens, gpu_cc, tela_version=tela_ver))
    upscaler_spec, upscaler_fam = _build_upscaler_cli_spec(
        upscaler=getattr(req, "upscaler", "off"),
        scale=float(getattr(req, "upscaler_scale", 2.0) or 2.0),
        quant=str(getattr(req, "upscaler_quant", "int8") or "int8"),
        detail=float(getattr(req, "upscaler_detail", 1.0) if getattr(req, "upscaler_detail", None) is not None else 1.0),
        interval=int(getattr(req, "upscaler_interval", 15) if getattr(req, "upscaler_interval", None) is not None else 15),
        color_fix=str(getattr(req, "upscaler_color_fix", "lab") or "lab"),
        batch_size=0,
        overlap=2,
        tile=int(getattr(req, "upscaler_tile", 0) or 0),
        tile_overlap=64,
        noise=1.0,
        seed=-1,
        scan=scan_vid,
        models_dir=models_dir,
        doc=doc,
        conflicts=conflicts,
    )
    if submode == "shots" and len(norm_shots) > 1 and upscaler_spec and not tela_caps_vid.get("shots_upscaler_fixed"):
        _add_conflict(
            conflicts,
            cid="shots_chained_upscaler_compound",
            layer="L3",
            severity="error",
            hard=True,
            message="多镜故事板模式 (`--shots`) 在引擎中会逐镜迭代输出分辨率，直接串联 `--upscaler` 会导致后续镜头被连续倍增 (2×→4×→8×)；请先以 1× 渲染合并成片，再点舞台下方「→ 2× 超分」。",
            fix_label="关闭串联超分",
            fix_patch={"upscaler": "off"},
        )
    vid_default_steps = _infer_default_total_steps(
        effective_ckpt,
        effective_lora,
        req_sampler_in,
        infer_lora_family(effective_lora),
    )
    lu_spec, lu_meta = _build_latent_upscaler_cli_spec(
        latent_upscaler=getattr(req, "latent_upscaler", "off"),
        mode=str(getattr(req, "latent_upscaler_mode", "split") or "split"),
        s1=int(getattr(req, "latent_upscaler_s1", 0) or 0),
        s2=int(getattr(req, "latent_upscaler_s2", 0) or 0),
        split_sigma=getattr(req, "latent_upscaler_split_sigma", None),
        denoise=float(getattr(req, "latent_upscaler_denoise", 0.45) if getattr(req, "latent_upscaler_denoise", None) is not None else 0.45),
        scale=float(getattr(req, "latent_upscaler_scale", 2.0) or 2.0),
        size=str(getattr(req, "latent_upscaler_size", "") or ""),
        scan=scan_vid,
        doc=doc,
        conflicts=conflicts,
        submode=submode,
        eff_steps=req_steps_in,
        valid_knots=valid_knots,
        default_total_steps=vid_default_steps,
        has_dwd=has_dwd,
        has_pixel_upscaler=bool(upscaler_spec),
        is_remake=False,
        denoise_val=denoise_val,
        audio_arg=audio_arg,
    )
    chained_two_pass = bool(lu_spec and upscaler_spec)
    if upscaler_spec and not chained_two_pass:
        cmd += ["--upscaler", upscaler_spec]
    if lu_spec:
        cmd += ["--latent-upscaler", lu_spec]
    cn_spec, ctrl_spec = _build_controlnet_cli_args(
        controlnet=getattr(req, "controlnet", "off"),
        control_media=getattr(req, "control_media", ""),
        strength=float(getattr(req, "controlnet_strength", 1.0) if getattr(req, "controlnet_strength", None) is not None else 1.0),
        start=float(getattr(req, "controlnet_start", 0.0) if getattr(req, "controlnet_start", None) is not None else 0.0),
        end=float(getattr(req, "controlnet_end", 1.0) if getattr(req, "controlnet_end", None) is not None else 1.0),
        scan=scan_vid,
        doc=doc,
        conflicts=conflicts,
        is_preview=is_preview,
        effective_ckpt=effective_ckpt,
        dit_quant=req.dit_quant,
        lora_mode=req.lora_mode,
        extra_loras=vid_extra_loras,
        step_cache=req.step_cache,
        ref_cache=req.ref_cache,
        eff_ref_tokens="full",
        use_window=use_window,
        submode=submode,
        is_remake=False,
    )
    if cn_spec:
        cmd += ["--controlnet", cn_spec]
    if ctrl_spec:
        cmd += ["--control", ctrl_spec]
    dial_specs = _parse_dial_entries(getattr(req, "dials", None), scan=scan_vid, doc=doc, conflicts=conflicts)
    for ds in dial_specs:
        cmd += ["--dial", ds]
    cmd += extra_tokens
    if "--preview" not in cmd:
        cmd += ["--preview", "on"]
    if submode != "shots":
        cmd += ["--prompt", prompt_arg]

    stage_sizes = _compute_pipeline_stage_sizes(
        target_size,
        latent_upscaler_spec=lu_spec,
        latent_scale=float(lu_meta.get("scale") or 2.0),
        upscaler_spec=upscaler_spec,
        upscaler_scale=float(getattr(req, "upscaler_scale", 2.0) or 2.0),
        upscaler_family=upscaler_fam,
    )
    post_upscale_cmd: list[str] = []
    stage2_tmp_path = ""
    if chained_two_pass:
        if max(stage_sizes["final_w"], stage_sizes["final_h"]) > 3840:
            _add_conflict(
                conflicts,
                cid="chained_lu_upscaler_highres_warn",
                layer="L5",
                severity="warn",
                hard=False,
                message=f"同时开启潜空间二采与像素超分后最终分辨率达 {stage_sizes['final_size']}（超过 4K），显存占用与耗时较高，建议原画布选择 0.5MP 或 480p 起步。",
            )
        if is_preview:
            stage2_tmp_path = "<stage2_latent_out.mp4>"
        else:
            _out_p = Path(out_path_str)
            stage2_tmp_path = str(_out_p.with_name(f"{_out_p.stem}_stage2_tmp{_out_p.suffix or '.mp4'}"))
        cmd += ["-o", stage2_tmp_path]
        post_upscale_cmd = _build_chained_post_upscale_cmd(
            stage2_in_str=stage2_tmp_path,
            final_out_str=out_path_str,
            upscaler_spec=upscaler_spec,
            models_args=vid_models_args,
            doc=doc,
            cfg=cfg,
            vram_budget=vplan["vram_budget"],
            ram_flags=ram_flags_vid,
            gpu_limit=gpu_limit,
            crf=int(req.crf if req.crf is not None else 16),
            pix_fmt=str(req.pix_fmt or "yuv420p"),
        )
        cmd_display_vid = (
            f"# [阶段 1/2 · 一采 + 潜空间二采 (SelfLift) → {stage_sizes['stage2_size']}]\n"
            f"{_format_cmd_display(cmd)}\n"
            f"# [阶段 2/2 · 像素后处理超分 → {stage_sizes['final_size']}]\n"
            f"{_format_cmd_display(post_upscale_cmd)}"
        )
    else:
        cmd += ["-o", out_path_str]
        cmd_display_vid = _format_cmd_display(cmd)

    model_conflicts: list[dict[str, Any]] = []
    _add_model_readiness(model_conflicts, scan_vid, req, effective_ckpt, prefer_role, effective_lora)
    has_hard_errors = any(c["severity"] == "error" and c["hard"] for c in conflicts)
    has_errors = any(c["severity"] == "error" for c in conflicts)
    has_warnings = any(c["severity"] == "warn" for c in conflicts)

    return {
        "ok": not has_errors,
        "cmd": cmd,
        "post_upscale_cmd": post_upscale_cmd,
        "stage2_tmp_path": stage2_tmp_path,
        "cmd_display": cmd_display_vid,
        "effective": {
            "checkpoint": effective_ckpt,
            "ckpt_role": infer_ckpt_role(effective_ckpt),
            "ckpt_precision": infer_ckpt_precision(effective_ckpt),
            "lora": effective_lora,
            "lora_family": infer_lora_family(effective_lora),
            "extra_loras": [{"file": x["file"], "strength": x["strength"], "mode": x["mode"]} for x in vid_extra_loras],
            "dwd_adapter": resolved_dwd,
            "video_submode": submode,
            "shots_count": len(norm_shots),
            "shots_follow_first": follow_first,
            "refmods": [rm["spec"] for rm in refmod_entries],
            "size": target_size,
            "stage2_size": stage_sizes["stage2_size"],
            "final_size": stage_sizes["final_size"],
            "chained_post_upscaler": chained_two_pass,
            "frames": eff_frames,
            "cfg": eff_cfg,
            "use_window": use_window,
            "window_frames": wf,
            "window_overlap": wo,
            "prompt_beats": prompt_beats,
            "actual_windows": actual_windows,
            "vram_budget": vplan["vram_budget"],
            "audio_arg": audio_arg,
            "ref_cache": req.ref_cache,
            "attn_quant": req.attn_quant,
            "spark_reblock_reuse": srr_vid,
            "upscaler": upscaler_spec,
            "upscaler_family": upscaler_fam,
            "latent_upscaler": lu_spec,
            "latent_upscaler_scale": float(lu_meta.get("scale") or 2.0) if lu_spec else 1.0,
            "controlnet": cn_spec,
            "control": ctrl_spec,
            "dials": dial_specs,
            "gpu_limit": gpu_limit,
            "gpu_device": int(doc.get("gpu_device") or 0),
            "gpu_count": int(doc.get("gpu_count") or 1),
        },
        "vram_plan": vplan,
        "conflicts": conflicts,
        "model_conflicts": model_conflicts,
        "has_errors": has_errors,
        "has_hard_errors": has_hard_errors,
        "has_warnings": has_warnings,
    }


def compile_swap_plan(
    req: "SwapGenReq",
    cfg: dict[str, Any],
    doc: dict[str, Any],
    *,
    target_size: str = "",
    clip_dur: float = 0.0,
    final_audio: str = "",
    guide_input_path_str: str = "<guide_video>",
    out_path_str: str = "outputs/swaps/preview.mp4",
    prompt_arg: str = "@prompt.txt",
    neg_prompt_arg: str = "",
    is_preview: bool = False,
) -> dict[str, Any]:
    """Single source of truth for Video Swap (L0 -> L6 priority compiler + preview + execution)."""
    models_dir = cfg.get("models_dir", "")
    extra_roots = _fallback_model_roots(cfg, doc)
    gpu_cc = int(doc.get("gpu_cc") or 0)
    tela_ver = str(doc.get("tela_version") or "")
    vram_gb = float(doc.get("vram_total_gb") or 0.0)
    vram_free_gb = float(doc.get("vram_free_gb") or 0.0)
    commit_avail_gb = float(doc.get("commit_avail_gb") or 0.0)
    policy = cfg.get("vram_policy", "auto")
    text_quant = _normalize_text_quant(str(cfg.get("text_quant") or "auto"))
    text_int4 = bool(cfg.get("text_int4", False) or text_quant == "int4")
    gpu_limit = _normalize_gpu_limit(req.gpu_limit if req.gpu_limit is not None else cfg.get("gpu_limit"))

    swap_engine = (req.swap_engine or "ref2va").strip().lower()
    if swap_engine not in ("ref2va", "viggle_swap", "viggle_edit"):
        swap_engine = "ref2va"
    is_remake = swap_engine in ("viggle_swap", "viggle_edit")

    if not target_size:
        asp_raw = (req.aspect or "").strip().lower()
        if asp_raw == "custom":
            target_size = resolve_video_size("custom", req.mp, req.size)
        else:
            asp = req.aspect if req.aspect and asp_raw != "auto" else "9:16"
            default_mp = "0.57" if is_remake else "0.98"
            target_size = resolve_video_size(asp, req.mp or default_mp, "")
    tw, th = [int(x) for x in target_size.split("x")]
    if clip_dur <= 0:
        clip_dur = 5.0 if req.duration_mode == "preview_5s" else 15.0
    frames = max(1, int(round(clip_dur * 24.0))) if is_remake else seconds_to_h3_frames(clip_dur)

    prefer_role = "remake_edit" if swap_engine == "viggle_edit" else ("remake_swap" if swap_engine == "viggle_swap" else "ref2va")
    has_cn_swap = (
        (getattr(req, "controlnet", "off") or "off").strip().lower() not in ("", "off", "none")
        or bool((getattr(req, "control_media", "") or "").strip())
    )
    final_ckpt, final_lora = resolve_auto_checkpoint_and_lora(
        models_dir,
        req.checkpoint,
        "none" if is_remake else req.lora,
        prefer_role,
        gpu_cc=gpu_cc,
        prefer_precision=("int8" if has_cn_swap and not is_remake else ""),
        allow_missing_for_preview=is_preview,
        extra_roots=extra_roots,
        tela_version=tela_ver,
        require_pruned_adaln=has_cn_swap and not is_remake,
    )

    scan_rm = scan_models_directory(
        Path(models_dir) if models_dir else None,
        gpu_cc=gpu_cc,
        extra_roots=extra_roots,
        tela_version=tela_ver,
    ) if models_dir else {}
    swap_extra_loras = (
        []
        if is_remake
        else _normalize_extra_loras(
            getattr(req, "extra_loras", None),
            legacy_lora2=req.lora2,
            legacy_lora2_strength=req.lora2_strength,
            default_mode=req.lora_mode,
            primary_lora=final_lora,
        )
    )
    for ex in swap_extra_loras:
        ex["cli_file"] = resolve_model_cli_spec(ex["file"], scan_rm.get("available_loras", []))

    conflicts, valid_knots = _validate_l0_l2_l3_common(
        task_kind="swap",
        submode=swap_engine,
        effective_ckpt=final_ckpt,
        effective_lora=final_lora,
        lora2_file="" if is_remake else req.lora2,
        extra_loras=swap_extra_loras,
        lora_mode=req.lora_mode,
        dwd_adapter="",
        dit_quant=req.dit_quant,
        text_quant=text_quant,
        attn_quant=req.attn_quant,
        vae_dec_quant=req.vae_dec_quant,
        ref_cache=req.ref_cache,
        swap_engine=swap_engine,
        sampler="euler" if is_remake else req.sampler,
        steps=0 if is_remake else req.steps,
        knots_raw=req.knots,
        shift="" if is_remake else req.shift,
        cfg=1.0 if is_remake else float(req.cfg or 1.0),
        step_cache="off" if is_remake else req.step_cache,
        gpu_cc=gpu_cc,
        tela_version=tela_ver,
        models_dir=models_dir,
        expert_override=bool(req.expert_override),
        tela_caps=doc.get("tela_caps") if isinstance(doc.get("tela_caps"), dict) else None,
    )

    if (req.aspect or "").strip().lower() == "custom" and (tw * th) / 1_000_000.0 > 2.2:
        _add_conflict(
            conflicts,
            cid="custom_size_high_mp",
            layer="L3",
            severity="warn",
            hard=False,
            message=f"自定义换人分辨率 {tw}×{th} ({(tw * th) / 1_000_000.0:.2f} MP) 超出视频官方 2.0MP 上限，显存占用将升高。",
            fix_label="切回自动比例",
            fix_patch={"aspect": "auto"},
            expert_override=bool(req.expert_override),
        )

    extra_imgs = [p.strip() for p in req.extra_ref_images if p.strip()][:6]
    role_raw = (req.role_image or "").strip()
    has_role_raw = bool(role_raw)
    raw_ref_imgs = (1 if (has_role_raw and role_raw != "<role_image>") else 0) + len(extra_imgs)
    if is_preview and role_raw == "<role_image>":
        raw_ref_imgs = 1 + len(extra_imgs)

    refmod_entries = _parse_refmod_entries(req.refmods, scan_refmods=scan_rm.get("available_refmods"))
    visual_refmods = sum(1 for rm in refmod_entries if rm["has_visual"])
    total_ref_imgs = raw_ref_imgs + visual_refmods

    if refmod_entries and not tela_version_at_least(tela_ver, (0, 5, 0)):
        _add_conflict(conflicts, cid="refmod_requires_050", layer="L0", severity="error", hard=True, message=f"`--refmod` 潜空间模块需 tela v0.5.0+（当前为 tela {tela_ver}）。")
    if gpu_limit >= 10 and not tela_version_at_least(tela_ver, (0, 4, 25)):
        _add_conflict(conflicts, cid="gpu_limit_requires_0425", layer="L0", severity="warn", hard=False, message=f"GPU 功耗限流 (`--gpu-limit`) 需 tela v0.4.25+，当前引擎 {tela_ver} 将不识别该参数。")

    if not is_preview and (raw_ref_imgs + visual_refmods) == 0:
        _add_conflict(
            conflicts,
            cid="swap_ref_missing",
            layer="L1",
            severity="error",
            hard=True,
            message="请上传至少 1 张角色参考图（或在 v0.5.1+ 中挂载视觉 RefMod 模块）。",
        )

    # Check Viggle Remake model availability & `--pins` validation (supports `none` placeholders on tela >= 0.5.5)
    pins_list: list[int | str] = []
    numeric_pins: list[int] = []
    pins_csv = ""
    eff_keyframe_until = max(0.0, min(1.0, float(req.keyframe_until if req.keyframe_until is not None else 0.9)))
    if is_remake:
        if models_dir:
            has_match = any(d["filename"] == final_ckpt for d in scan_rm.get("available_dit", []))
            if not has_match:
                _add_conflict(
                    conflicts,
                    cid="viggle_remake_ckpt_missing",
                    layer="L1",
                    severity="error",
                    hard=True,
                    message=f"本机未安装 Viggle Remake 底座 `{final_ckpt}`，请先在「模型管家」下载（已有 11.8G INT4 轻量版）。",
                    fix_label="切回 Ref2VA 经典换人",
                    fix_patch={"swap_engine": "ref2va", "checkpoint": "auto"},
                )
        pins_list, pins_err = parse_and_validate_pins(req.pins)
        numeric_pins = [x for x in pins_list if isinstance(x, int)]
        has_none_pin = any(x == "none" for x in pins_list)
        # Viggle Remake renders on the 17k+5 grid: tela validates pins against
        # full_frames = ((count - 5) / 17) * 17 + 5 (geometry.cpp), not the raw clip count.
        remake_frames = ((max(5, frames) - 5) // 17) * 17 + 5 if frames > 0 else 0
        if pins_err:
            _add_conflict(
                conflicts,
                cid="invalid_pins",
                layer="L3",
                severity="error",
                hard=True,
                message=pins_err,
                fix_label="清空关键帧号",
                fix_patch={"pins": ""},
            )
        elif pins_list and not numeric_pins:
            # All entries are `none`: nothing anchors any reference sheet -> engine error.
            _add_conflict(
                conflicts,
                cid="pins_all_none",
                layer="L3",
                severity="error",
                hard=True,
                message="关键帧号不能全部为 none（至少 1 项需为数字帧号），否则没有任何参考图被锚定。",
                fix_label="清空关键帧号",
                fix_patch={"pins": ""},
            )
        elif pins_list:
            pins_csv = ",".join(str(x) for x in pins_list)
            if has_none_pin and not tela_version_at_least(tela_ver, (0, 5, 5)):
                _add_conflict(
                    conflicts,
                    cid="pins_none_requires_055",
                    layer="L0",
                    severity="error",
                    hard=True,
                    message=f"在 `--pins` 中使用 `none` 跳过单张锁帧需 tela v0.5.5+（当前为 tela {tela_ver}）。",
                    fix_label="清空关键帧号",
                    fix_patch={"pins": ""},
                )
            elif len(pins_list) != raw_ref_imgs:
                _add_conflict(
                    conflicts,
                    cid="pins_count_mismatch",
                    layer="L3",
                    severity="error",
                    hard=True,
                    message=f"关键帧号 (--pins {pins_csv}) 共有 {len(pins_list)} 个，但原始参考图共 {raw_ref_imgs} 张（注：RefMod 不占用 --pins 名额）；每张原始图需对应 1 项帧号或 none。",
                    fix_label="清空关键帧号",
                    fix_patch={"pins": ""},
                )
            elif numeric_pins and remake_frames > 0 and max(numeric_pins) >= remake_frames:
                fix_kw = (
                    {"fix_label": "切为完整原视频", "fix_patch": {"duration_mode": "full"}}
                    if req.duration_mode == "preview_5s"
                    else {"fix_label": "清空关键帧号", "fix_patch": {"pins": ""}}
                )
                _add_conflict(
                    conflicts,
                    cid="pins_out_of_range",
                    layer="L3",
                    severity="error",
                    hard=True,
                    message=f"关键帧号 {max(numeric_pins)} 超出当前片段对齐后总帧数（约 {remake_frames} 帧，合法范围 0..{max(0, remake_frames - 1)}）。",
                    **fix_kw,
                )
        elif swap_engine == "viggle_edit":
            _add_conflict(
                conflicts,
                cid="viggle_edit_recommend_pins",
                layer="L3",
                severity="info",
                hard=False,
                message="Viggle 视频编辑模式通常配合 `--pins`（如 0、12,190 或 none,0）锚定关键帧；留空则按非锚定模式参考。",
            )
        if numeric_pins and eff_keyframe_until > 0.0 and (req.ref_cache or "off").strip().lower() not in ("", "off"):
            _add_conflict(
                conflicts,
                cid="remake_pins_ref_cache_disabled",
                layer="L4",
                severity="info",
                hard=False,
                message="Viggle Remake 启用动态关键帧释放 (`--pins` + `keyframe-until > 0`) 时会自动跳过 `--ref-cache` 以确保画面稳定。",
            )

    spark_off = (req.spark_mode or "auto").strip().lower() == "off" or (
        not is_remake and (req.spark_mode or "auto").strip().lower() == "auto" and policy == "quality"
    )
    eff_cfg = 1.0 if is_remake else float(req.cfg or 1.0)
    raw_wf = int(req.window_frames or 141)
    raw_wo = int(req.window_overlap or 39)

    resolved_swap_te_name = (
        req.text_encoder
        if req.text_encoder and req.text_encoder.strip() not in ("", "auto")
        else str(((scan_rm.get("available_text_encoders") or [{}])[0]).get("filename") or "")
    )
    vplan = evaluate_vram_and_window(
        vram_total_gb=vram_gb,
        vram_free_gb=vram_free_gb,
        commit_avail_gb=commit_avail_gb,
        ckpt_precision=infer_ckpt_precision(final_ckpt),
        dit_quant=req.dit_quant,
        width=tw,
        height=th,
        frames=frames,
        is_image=False,
        is_swap=True,
        has_video_ref=True,
        ref_img_count=total_ref_imgs,
        cfg=eff_cfg,
        spark_off=spark_off,
        spark_warmup=req.spark_warmup,
        has_dwd=False,
        window_mode="off" if is_remake else req.window_mode,
        window_frames=raw_wf,
        window_overlap=raw_wo,
        vram_policy=policy,
        text_int4=text_int4,
        text_quant=text_quant,
        text_encoder=resolved_swap_te_name,
        vram_budget_mode=str(cfg.get("vram_budget_mode") or "recommended"),
        vram_budget_custom_gb=float(cfg.get("vram_budget_custom_gb") or 0.0),
        tela_version=tela_ver,
    )

    use_window = bool(vplan["use_window"])
    wf = int(vplan["window_frames"])
    wo = int(vplan["window_overlap"])
    valid_w_blend, w_blend_err = _parse_window_blend(req.window_blend)
    eff_swap_sampler = "euler" if is_remake else _resolve_effective_sampler(req.sampler, final_lora, "", final_ckpt, bool(valid_knots))
    # Hard engine mutexes (pack.cpp): windowed MultiDiffusion rejects keyframe-until
    # release with numeric pins, and silently ignores --ref-mask.
    if use_window and is_remake and numeric_pins and eff_keyframe_until > 0.0:
        _add_conflict(
            conflicts,
            cid="window_keyframe_until_mutex",
            layer="L4",
            severity="error",
            hard=True,
            message="分窗换人与动态关键帧释放（--pins + keyframe-until > 0）引擎级互斥；请将 keyframe-until 归 0 或关闭分窗。",
            fix_label="keyframe-until 归 0",
            fix_patch={"keyframe_until": 0.0},
        )
    if use_window and (req.ref_mask or "").strip():
        _add_conflict(
            conflicts,
            cid="window_refmask_disabled",
            layer="L4",
            severity="warn",
            hard=False,
            message="长视频分窗换人下 `--ref-mask` 会被引擎忽略（pack.cpp），本次执行已自动跳过参考遮罩。",
            fix_label="清空参考遮罩",
            fix_patch={"ref_mask": ""},
        )
    if use_window and w_blend_err:
        _add_conflict(
            conflicts,
            cid="invalid_window_blend",
            layer="L4",
            severity="error",
            hard=True,
            message=w_blend_err,
            fix_label="切回自动融合",
            fix_patch={"window_blend": "auto"},
        )
    elif use_window and eff_swap_sampler in MULTISTEP_SAMPLERS and valid_w_blend != "pin" and not valid_w_blend.startswith("pin:"):
        _add_conflict(
            conflicts,
            cid="multistep_window_blend_pin_only",
            layer="L4",
            severity="error",
            hard=True,
            message=f"多步求解采样器 `{eff_swap_sampler}` 在分窗换人下仅支持 `--window-blend pin`。",
            fix_label="接缝策略切为 pin",
            fix_patch={"window_blend": "pin"},
        )

    if req.window_mode == "manual" and (raw_wf != wf or raw_wo != wo):
        _add_conflict(
            conflicts,
            cid="window_phase_snapped",
            layer="L4",
            severity="warn",
            hard=False,
            message=f"换人手动滑窗已自动对齐 17k+5 网格：{raw_wf}/{raw_wo} → {wf}/{wo} 帧。",
            fix_label=f"对齐为 {wf}/{wo}",
            fix_patch={"window_frames": wf, "window_overlap": wo},
        )

    if use_window and eff_cfg > 1.0:
        if req.window_mode == "manual":
            _add_conflict(
                conflicts,
                cid="window_cfg_mutex",
                layer="L4",
                severity="error",
                hard=True,
                message="长视频分窗换人不支持 CFG > 1.0。",
                fix_label="CFG 归 1.0",
                fix_patch={"cfg": 1.0},
            )
        else:
            eff_cfg = 1.0
            _add_conflict(
                conflicts,
                cid="auto_window_cfg_downgrade",
                layer="L4",
                severity="warn",
                hard=False,
                message="长视频自动分窗不支持 CFG > 1.0，已自动降回 CFG=1.0。",
                fix_label="同步 CFG=1.0",
                fix_patch={"cfg": 1.0},
            )

    # Hard engine rule (tela.dll): windowed MultiDiffusion & Viggle Remake reject codec/pcrg ref_tokens!
    rtok = (req.ref_tokens or "full").strip().lower()
    want_codec = (not is_remake) and (req.use_codecopsd or rtok == "codec")
    want_pcrg = (not is_remake) and rtok.startswith("pcrg")
    eff_ref_tokens = "full"
    codec_file = Path(models_dir) / "loras" / "codecopsd_minimax_h3_ref2va.safetensors" if models_dir else Path()
    codec_scanned = any(
        Path(str(l.get("filename") or "")).name.lower() == "codecopsd_minimax_h3_ref2va.safetensors"
        for l in (scan_rm.get("available_loras") or [])
    )
    if want_codec or want_pcrg:
        if use_window:
            _add_conflict(
                conflicts,
                cid="window_reftokens_mutex",
                layer="L4",
                severity="warn",
                hard=False,
                message="长视频分窗与参考 Token 裁剪（CodecOPSD / PCRG）引擎级互斥，执行时将自动回退全量参考 Token (full)。",
                fix_label="切回 full 参考 Token",
                fix_patch={"ref_tokens": "full"},
            )
            eff_ref_tokens = "full"
        elif want_codec:
            if doc.get("codec_gazer") is False:
                _add_conflict(
                    conflicts,
                    cid="codecopsd_no_gazer",
                    layer="L0",
                    severity="warn",
                    hard=False,
                    message="当前 tela 引擎未启用 CodecOPSD 码流分析器 (codec_gazer=false)，已自动回退 full；建议改用 `--ref-cache auto` 获取 1.45× 加速。",
                    fix_label="改用 DnA 参考缓存 (auto)",
                    fix_patch={"ref_tokens": "full", "ref_cache": "auto"},
                )
                eff_ref_tokens = "full"
            elif codec_scanned or codec_file.is_file():
                eff_ref_tokens = "codec"
            else:
                _add_conflict(
                    conflicts,
                    cid="codecopsd_missing",
                    layer="L3",
                    severity="warn",
                    hard=False,
                    message="未安装 codecopsd_minimax_h3_ref2va.safetensors，将回退全量参考 Token (full)。",
                    fix_label="切回 full",
                    fix_patch={"ref_tokens": "full"},
                )
                eff_ref_tokens = "full"
        elif want_pcrg:
            # options.cpp: exactly `pcrg[:drop[:sigma]]` with <=2 params, finite floats,
            # 0 < drop < 1 and 0 <= sigma <= 1. Anything else (bad prefix like "pcrgfoo",
            # extra colons, nan/inf) must hit the hard error branch and fall back to full.
            pcrg_ok = False
            pcrg_parts = rtok.split(":")
            if pcrg_parts[0] == "pcrg" and len(pcrg_parts) <= 3:
                try:
                    pcrg_drop = float(pcrg_parts[1]) if len(pcrg_parts) >= 2 and pcrg_parts[1].strip() else 0.70
                    pcrg_sigma = float(pcrg_parts[2]) if len(pcrg_parts) >= 3 and pcrg_parts[2].strip() else 0.40
                    pcrg_ok = (
                        math.isfinite(pcrg_drop)
                        and math.isfinite(pcrg_sigma)
                        and 0.0 < pcrg_drop < 1.0
                        and 0.0 <= pcrg_sigma <= 1.0
                    )
                except (TypeError, ValueError):
                    pcrg_ok = False
            if pcrg_ok:
                eff_ref_tokens = rtok
            else:
                _add_conflict(
                    conflicts,
                    cid="pcrg_invalid_params",
                    layer="L3",
                    severity="error",
                    hard=True,
                    message=f"`--ref-tokens {rtok}` 参数无效：drop 必须在 (0, 1) 内、sigma 必须在 [0, 1] 内（示例 pcrg:0.7:0.4）。",
                    fix_label="切回 full",
                    fix_patch={"ref_tokens": "full"},
                )
                eff_ref_tokens = "full"

    if vplan["anti_wddm_triggered"] and req.window_mode == "off" and frames > wf and eff_cfg <= 1.0:
        _add_conflict(
            conflicts,
            cid="forced_single_pass_wddm_guard",
            layer="L5",
            severity="warn",
            hard=False,
            message=f"换人强制单次直出峰值约 {vplan['est_single_pass_gb']}G 超出安全显存 {vplan['safe_budget_gb']}G，已注入 `--vram-budget {vplan['vram_budget']}` 防 WDDM 假死。",
            fix_label="切回自动滑窗",
            fix_patch={"window_mode": "auto"},
        )
    if vplan.get("stream_floor_tight"):
        cur_mp = (tw * th) / 1_000_000.0
        target_mp = "0.4" if vram_gb <= 7.0 else "0.5"
        fix_kw = (
            {"fix_label": f"降到 {target_mp} MP 安全档", "fix_patch": {"mp": target_mp}}
            if cur_mp > float(target_mp) + 0.08
            else {}
        )
        _add_conflict(
            conflicts,
            cid="small_vram_single_pass_tight",
            layer="L5",
            severity="warn",
            hard=False,
            message=(
                f"当前 {vram_gb:.0f}G 显存按块流式预算为 {vplan['vram_budget']}，"
                f"即使 50 层全流式卸载，换人单次激活仍约需 ~{vplan['est_stream_floor_gb']}G，建议降低分辨率档位。"
            ),
            **fix_kw,
        )

    if (req.custom_prompt or "").strip():
        for dwarn in _lint_prompt_density(req.custom_prompt, cfg=eff_cfg, is_viggle_edit=(swap_engine == "viggle_edit")):
            _add_conflict(
                conflicts,
                cid="prompt_density_warn",
                layer="L3",
                severity="warn",
                hard=False,
                message=dwarn,
                expert_override=bool(req.expert_override),
            )

    cli_swap_ckpt = resolve_model_cli_spec(final_ckpt, scan_rm.get("available_dit", []))
    cli_swap_lora = resolve_model_cli_spec(final_lora, scan_rm.get("available_loras", []))
    cli_swap_lora2 = resolve_model_cli_spec(req.lora2, scan_rm.get("available_loras", [])) if (not is_remake and req.lora2.strip()) else ""
    cli_swap_te = (
        resolve_model_cli_spec(req.text_encoder, scan_rm.get("available_text_encoders", []))
        if req.text_encoder and req.text_encoder.strip() not in ("", "auto")
        else _resolve_auto_text_encoder_cli(scan_rm, models_dir, text_quant, text_int4)
    )
    cli_swap_vvae = _resolve_effective_video_vae_cli(scan_rm, models_dir)
    cli_swap_avae = _resolve_nested_catalog_vae(scan_rm, "audio_vae_fp32", models_dir)
    tela_caps_swap = doc.get("tela_caps") if isinstance(doc.get("tela_caps"), dict) else compute_tela_capabilities(tela_ver, probe_cli=True)
    ram_flags_swap = compute_ram_budget_flags(
        cfg,
        ram_budget_supported=bool(tela_caps_swap.get("ram_budget", False)),
        spill_dir_supported=bool(tela_caps_swap.get("spill_dir", False)),
    )
    srr_swap = (getattr(req, "spark_reblock_reuse", "on") or "on").strip().lower()
    if srr_swap == "off" and not tela_caps_swap.get("spark_reblock_reuse"):
        _add_conflict(
            conflicts,
            cid="spark_reblock_reuse_requires_0520",
            layer="L0",
            severity="warn",
            hard=False,
            message=f"`--spark-reblock-reuse off` 需 tela v0.5.20+（当前为 tela {tela_ver or '未知'}），本次将忽略该开关。",
            fix_label="切回自动复用 (on)",
            fix_patch={"spark_reblock_reuse": "on"},
        )

    flags = select_quant_and_lora_flags(
        final_ckpt,
        final_lora,
        vram_gb,
        policy,
        gpu_cc=gpu_cc,
        text_int4=text_int4,
        text_quant=text_quant,
        gpu_limit=gpu_limit,
        dit_quant=req.dit_quant,
        attn_quant=req.attn_quant,
        vae_enc_quant=req.vae_enc_quant,
        vae_dec_quant=req.vae_dec_quant,
        cuda_graph=req.cuda_graph,
        ref_vlm_drop=req.ref_vlm_drop,
        ref_cache=req.ref_cache,
        remake_mode=swap_engine if is_remake else "",
        pins_csv=pins_csv,
        keyframe_until=eff_keyframe_until,
        lora_strength=req.lora_strength,
        lora_mode=req.lora_mode,
        lora2_file=req.lora2,
        lora2_strength=req.lora2_strength,
        extra_loras=swap_extra_loras,
        steps=req.steps,
        sampler=req.sampler,
        cfg=eff_cfg,
        shift=req.shift,
        knots=valid_knots,
        spark_mode=req.spark_mode,
        spark_tau=req.spark_tau,
        spark_warmup=req.spark_warmup,
        spark_min_rows=req.spark_min_rows,
        step_cache=req.step_cache,
        step_cache_thresh=req.step_cache_thresh,
        text_encoder=req.text_encoder,
        is_video=True,
        explicit_vram_budget=vplan["vram_budget"],
        cli_lora_file=cli_swap_lora,
        cli_lora2_file=cli_swap_lora2,
        cli_text_encoder=cli_swap_te,
        cli_video_vae=cli_swap_vvae,
        cli_audio_vae=cli_swap_avae,
        skip_auto_vram_cap=not bool(vplan["vram_budget"]),
        ram_budget_flags=ram_flags_swap,
        spark_reblock_reuse=srr_swap,
        tela_caps=tela_caps_swap,
    )

    # P0-3: keep ComfyUI fallback discovery alive by omitting `--models` when
    # fallback roots exist (TELA_MODELS env still pins the primary root).
    swap_models_args: list[str] = (
        [] if extra_roots else ["--models", models_dir]
    )
    cmd = [
        str(TELA_EXE),
        "render",
        *_device_cli_flags(doc, cfg),
        *swap_models_args,
        "--checkpoint",
        cli_swap_ckpt,
        *flags,
    ]
    if eff_ref_tokens == "codec":
        codec_lora = resolve_model_cli_spec("codecopsd_minimax_h3_ref2va.safetensors", scan_rm.get("available_loras", []))
        cmd += ["--lora", f"{codec_lora.replace(chr(92), '/')}:1.0:ref", "--ref-tokens", "codec"]
    elif eff_ref_tokens.startswith("pcrg"):
        cmd += ["--ref-tokens", eff_ref_tokens]

    if req.ref_mask and req.ref_mask.strip() and not use_window:
        # pack.cpp: windowed renders silently drop --ref-mask; only emit it when it applies.
        cmd += ["--ref-mask", req.ref_mask.strip()]

    img_cap = "0.92mp" if not extra_imgs else "0.6mp"
    role_ref = req.role_image.strip()
    out_mp = round((tw * th) / 1_000_000.0, 2)
    guide_mp = _resolve_guide_mp(
        req.guide_mp,
        req.char_type,
        is_remake=is_remake,
        has_pins=bool(pins_csv),
        output_mp=out_mp,
    )
    guide_ref_spec = f"{guide_input_path_str}:{guide_mp}mp" if guide_mp else guide_input_path_str
    eff_audio = final_audio or ("forced" if req.audio_mode in ("auto", "forced", "") else req.audio_mode)

    for rm in refmod_entries:
        cmd += ["--refmod", rm["spec"]]

    swap_raw_refs = ([role_ref] if role_ref else []) + extra_imgs
    if is_remake:
        # Official Viggle Remake `--remake on`: guide first, then optional raw PNG sheets (0 raw sheets OK if visual RefMod present)
        cmd += ["--ref", guide_ref_spec]
        for rspec in _validate_and_format_ref_list(
            swap_raw_refs,
            conflicts=conflicts,
            tela_caps=tela_caps_swap,
            tela_ver=tela_ver,
            allow_window=False,
            is_remake=True,
        ):
            cmd += ["--ref", rspec]
    else:
        for rspec in _validate_and_format_ref_list(
            swap_raw_refs,
            conflicts=conflicts,
            tela_caps=tela_caps_swap,
            tela_ver=tela_ver,
            allow_window=True,
            is_remake=False,
            default_size_fn=(lambda idx: img_cap if (role_ref and idx == 0) else "0.5mp"),
        ):
            cmd += ["--ref", rspec]
        cmd += ["--ref", guide_ref_spec]

    cmd += [
        "--size",
        target_size,
        "--audio",
        eff_audio,
        "--crf",
        str(max(0, min(51, int(req.crf if req.crf is not None else 16)))),
        "--pix-fmt",
        req.pix_fmt if req.pix_fmt in ("yuv420p", "yuv444p") else "yuv420p",
        "--seed",
        str(req.seed),
    ]

    if eff_cfg > 1.0 and neg_prompt_arg:
        cmd += ["--prompt-neg", neg_prompt_arg]

    if use_window:
        w_rope = req.window_rope if req.window_rope in ("local", "global") else "local"
        cmd += ["--window-frames", str(wf), "--window-overlap", str(wo), "--window-rope", w_rope, "--window-blend", valid_w_blend]
    elif (
        (req.window_mode or "auto").strip().lower() == "off"
        and frames > 22
        and (frames / 24.0) <= MAX_SAFE_SINGLE_PASS_SECONDS
        and not vplan.get("stream_floor_tight")
        and not vplan.get("commit_tight")
        and not any(tok == "--window-frames" for tok in parse_extra_cli_args(req.extra_args))
        and resolve_effective_vram_budget_gb(vram_gb, policy, vplan.get("vram_budget", "")) > 0
    ):
        cmd += ["--window-frames", str(ceil_h3_window_frames(frames))]

    extra_tokens = parse_extra_cli_args(req.extra_args)
    conflicts.extend(_audit_extra_cli_args(extra_tokens, gpu_cc, tela_version=tela_ver))
    upscaler_spec, upscaler_fam = _build_upscaler_cli_spec(
        upscaler=getattr(req, "upscaler", "off"),
        scale=float(getattr(req, "upscaler_scale", 2.0) or 2.0),
        quant=str(getattr(req, "upscaler_quant", "int8") or "int8"),
        detail=float(getattr(req, "upscaler_detail", 1.0) if getattr(req, "upscaler_detail", None) is not None else 1.0),
        interval=int(getattr(req, "upscaler_interval", 15) if getattr(req, "upscaler_interval", None) is not None else 15),
        color_fix=str(getattr(req, "upscaler_color_fix", "lab") or "lab"),
        batch_size=0,
        overlap=2,
        tile=int(getattr(req, "upscaler_tile", 0) or 0),
        tile_overlap=64,
        noise=1.0,
        seed=-1,
        scan=scan_rm,
        models_dir=models_dir,
        doc=doc,
        conflicts=conflicts,
    )
    swap_default_steps = _infer_default_total_steps(
        final_ckpt,
        final_lora,
        req.sampler,
        infer_lora_family(final_lora),
        is_remake=is_remake,
    )
    lu_spec_sw, lu_meta_sw = _build_latent_upscaler_cli_spec(
        latent_upscaler=getattr(req, "latent_upscaler", "off"),
        mode=str(getattr(req, "latent_upscaler_mode", "split") or "split"),
        s1=int(getattr(req, "latent_upscaler_s1", 0) or 0),
        s2=int(getattr(req, "latent_upscaler_s2", 0) or 0),
        split_sigma=getattr(req, "latent_upscaler_split_sigma", None),
        denoise=float(getattr(req, "latent_upscaler_denoise", 0.45) if getattr(req, "latent_upscaler_denoise", None) is not None else 0.45),
        scale=float(getattr(req, "latent_upscaler_scale", 2.0) or 2.0),
        size=str(getattr(req, "latent_upscaler_size", "") or ""),
        scan=scan_rm,
        doc=doc,
        conflicts=conflicts,
        submode=swap_engine,
        eff_steps=0 if is_remake else int(req.steps or 0),
        valid_knots=valid_knots,
        default_total_steps=swap_default_steps,
        has_dwd=False,
        has_pixel_upscaler=bool(upscaler_spec),
        is_remake=is_remake,
        denoise_val=1.0,
        audio_arg=eff_audio,
    )
    chained_two_pass_sw = bool(lu_spec_sw and upscaler_spec)
    if upscaler_spec and not chained_two_pass_sw:
        cmd += ["--upscaler", upscaler_spec]
    if lu_spec_sw:
        cmd += ["--latent-upscaler", lu_spec_sw]
    cn_spec_sw, ctrl_spec_sw = _build_controlnet_cli_args(
        controlnet=getattr(req, "controlnet", "off"),
        control_media=getattr(req, "control_media", ""),
        strength=float(getattr(req, "controlnet_strength", 1.0) if getattr(req, "controlnet_strength", None) is not None else 1.0),
        start=float(getattr(req, "controlnet_start", 0.0) if getattr(req, "controlnet_start", None) is not None else 0.0),
        end=float(getattr(req, "controlnet_end", 1.0) if getattr(req, "controlnet_end", None) is not None else 1.0),
        scan=scan_rm,
        doc=doc,
        conflicts=conflicts,
        is_preview=is_preview,
        effective_ckpt=final_ckpt,
        dit_quant=req.dit_quant,
        lora_mode=req.lora_mode,
        extra_loras=swap_extra_loras,
        step_cache="off" if is_remake else req.step_cache,
        ref_cache=req.ref_cache,
        eff_ref_tokens=eff_ref_tokens,
        use_window=use_window,
        submode=swap_engine,
        is_remake=is_remake,
    )
    if cn_spec_sw:
        cmd += ["--controlnet", cn_spec_sw]
    if ctrl_spec_sw:
        cmd += ["--control", ctrl_spec_sw]
    dial_specs_sw = _parse_dial_entries(getattr(req, "dials", None), scan=scan_rm, doc=doc, conflicts=conflicts)
    for ds in dial_specs_sw:
        cmd += ["--dial", ds]
    cmd += extra_tokens
    if "--preview" not in cmd:
        cmd += ["--preview", "on"]
    cmd += ["--prompt", prompt_arg]

    stage_sizes_sw = _compute_pipeline_stage_sizes(
        target_size,
        latent_upscaler_spec=lu_spec_sw,
        latent_scale=float(lu_meta_sw.get("scale") or 2.0),
        upscaler_spec=upscaler_spec,
        upscaler_scale=float(getattr(req, "upscaler_scale", 2.0) or 2.0),
        upscaler_family=upscaler_fam,
    )
    post_upscale_cmd_sw: list[str] = []
    stage2_tmp_path_sw = ""
    if chained_two_pass_sw:
        if max(stage_sizes_sw["final_w"], stage_sizes_sw["final_h"]) > 3840:
            _add_conflict(
                conflicts,
                cid="chained_lu_upscaler_highres_warn",
                layer="L5",
                severity="warn",
                hard=False,
                message=f"同时开启潜空间二采与像素超分后最终分辨率达 {stage_sizes_sw['final_size']}（超过 4K），显存占用与耗时较高，建议原画布选择 0.5MP 或 480p 起步。",
            )
        if is_preview:
            stage2_tmp_path_sw = "<stage2_latent_out.mp4>"
        else:
            _out_sw = Path(out_path_str)
            stage2_tmp_path_sw = str(_out_sw.with_name(f"{_out_sw.stem}_stage2_tmp{_out_sw.suffix or '.mp4'}"))
        cmd += ["-o", stage2_tmp_path_sw]
        post_upscale_cmd_sw = _build_chained_post_upscale_cmd(
            stage2_in_str=stage2_tmp_path_sw,
            final_out_str=out_path_str,
            upscaler_spec=upscaler_spec,
            models_args=swap_models_args,
            doc=doc,
            cfg=cfg,
            vram_budget=vplan["vram_budget"],
            ram_flags=ram_flags_swap,
            gpu_limit=gpu_limit,
            crf=int(req.crf if req.crf is not None else 16),
            pix_fmt=str(req.pix_fmt or "yuv420p"),
        )
        cmd_display_sw = (
            f"# [阶段 1/2 · 一采 + 潜空间二采 (SelfLift) → {stage_sizes_sw['stage2_size']}]\n"
            f"{_format_cmd_display(cmd)}\n"
            f"# [阶段 2/2 · 像素后处理超分 → {stage_sizes_sw['final_size']}]\n"
            f"{_format_cmd_display(post_upscale_cmd_sw)}"
        )
    else:
        cmd += ["-o", out_path_str]
        cmd_display_sw = _format_cmd_display(cmd)

    model_conflicts: list[dict[str, Any]] = []
    _add_model_readiness(model_conflicts, scan_rm, req, final_ckpt, prefer_role, final_lora, use_second_lora=not is_remake)
    has_hard_errors = any(c["severity"] == "error" and c["hard"] for c in conflicts)
    has_errors = any(c["severity"] == "error" for c in conflicts)
    has_warnings = any(c["severity"] == "warn" for c in conflicts)

    return {
        "ok": not has_errors,
        "cmd": cmd,
        "post_upscale_cmd": post_upscale_cmd_sw,
        "stage2_tmp_path": stage2_tmp_path_sw,
        "cmd_display": cmd_display_sw,
        "effective": {
            "checkpoint": final_ckpt,
            "ckpt_role": infer_ckpt_role(final_ckpt),
            "ckpt_precision": infer_ckpt_precision(final_ckpt),
            "lora": final_lora,
            "lora_family": infer_lora_family(final_lora),
            "extra_loras": [{"file": x["file"], "strength": x["strength"], "mode": x["mode"]} for x in swap_extra_loras],
            "size": target_size,
            "stage2_size": stage_sizes_sw["stage2_size"],
            "final_size": stage_sizes_sw["final_size"],
            "chained_post_upscaler": chained_two_pass_sw,
            "frames": frames,
            "cfg": eff_cfg,
            "use_window": use_window,
            "window_frames": wf,
            "window_overlap": wo,
            "vram_budget": vplan["vram_budget"],
            "ref_tokens": eff_ref_tokens,
            "ref_cache": req.ref_cache,
            "attn_quant": req.attn_quant,
            "spark_reblock_reuse": srr_swap,
            "swap_engine": swap_engine,
            "refmods": [rm["spec"] for rm in refmod_entries],
            "pins": pins_csv,
            "keyframe_until": eff_keyframe_until if (is_remake and pins_csv) else 0.0,
            "guide_mp": guide_mp,
            "upscaler": upscaler_spec,
            "upscaler_family": upscaler_fam,
            "latent_upscaler": lu_spec_sw,
            "latent_upscaler_scale": float(lu_meta_sw.get("scale") or 2.0) if lu_spec_sw else 1.0,
            "controlnet": cn_spec_sw,
            "control": ctrl_spec_sw,
            "dials": dial_specs_sw,
            "gpu_limit": gpu_limit,
            "gpu_device": int(doc.get("gpu_device") or 0),
            "gpu_count": int(doc.get("gpu_count") or 1),
        },
        "vram_plan": vplan,
        "conflicts": conflicts,
        "model_conflicts": model_conflicts,
        "has_errors": has_errors,
        "has_hard_errors": has_hard_errors,
        "has_warnings": has_warnings,
    }


def compile_image_plan(
    req: "ImageGenReq",
    cfg: dict[str, Any],
    doc: dict[str, Any],
    *,
    out_path_str: str = "outputs/images/preview.png",
    prompt_arg: str = "@prompt.txt",
    neg_prompt_arg: str = "",
    is_preview: bool = False,
) -> dict[str, Any]:
    """Single source of truth for Still Image generation & Inpaint (L0 -> L6 priority compiler)."""
    models_dir = cfg.get("models_dir", "")
    extra_roots = _fallback_model_roots(cfg, doc)
    size = resolve_image_size(req.aspect, req.megapixels, req.size)
    tw, th = [int(x) for x in size.split("x")]
    gpu_cc = int(doc.get("gpu_cc") or 0)
    tela_ver = str(doc.get("tela_version") or "")
    vram_gb = float(doc.get("vram_total_gb") or 0.0)
    vram_free_gb = float(doc.get("vram_free_gb") or 0.0)
    commit_avail_gb = float(doc.get("commit_avail_gb") or 0.0)
    policy = cfg.get("vram_policy", "auto")
    text_quant = _normalize_text_quant(str(cfg.get("text_quant") or "auto"))
    text_int4 = bool(cfg.get("text_int4", False) or text_quant == "int4")
    gpu_limit = _normalize_gpu_limit(req.gpu_limit if req.gpu_limit is not None else cfg.get("gpu_limit"))

    submode = (req.image_submode or "standard").strip().lower()
    if submode not in ("standard", "inpaint"):
        submode = "standard"
    canvas_p = (req.canvas_path or "").strip()
    if canvas_p and submode != "inpaint":
        submode = "inpaint"
    is_inpaint = submode == "inpaint"
    prefer_role = "ref2va" if is_inpaint else "image"

    scan_img = scan_models_directory(
        Path(models_dir) if models_dir else None,
        gpu_cc=gpu_cc,
        extra_roots=extra_roots,
        tela_version=tela_ver,
    )
    final_ckpt, final_lora = resolve_auto_checkpoint_and_lora(
        models_dir,
        req.checkpoint,
        req.lora,
        prefer_role,
        gpu_cc=gpu_cc,
        allow_missing_for_preview=is_preview,
        extra_roots=extra_roots,
        tela_version=tela_ver,
    )
    img_vae = (req.image_vae or "auto").strip()
    refs = [r.strip() for r in req.ref_images if r.strip()]
    if not refs and req.ref_image.strip():
        refs = [req.ref_image.strip()]
    refs = refs[:9]
    refmod_entries = _parse_refmod_entries(req.refmods, scan_refmods=scan_img.get("available_refmods"))

    img_extra_loras = _normalize_extra_loras(
        getattr(req, "extra_loras", None),
        legacy_lora2=req.lora2,
        legacy_lora2_strength=req.lora2_strength,
        default_mode=req.lora_mode,
        primary_lora=final_lora,
    )
    for ex in img_extra_loras:
        ex["cli_file"] = resolve_model_cli_spec(ex["file"], scan_img.get("available_loras", []))

    conflicts, valid_knots = _validate_l0_l2_l3_common(
        task_kind="image",
        submode=submode,
        effective_ckpt=final_ckpt,
        effective_lora=final_lora,
        lora2_file=req.lora2,
        extra_loras=img_extra_loras,
        lora_mode=req.lora_mode,
        dwd_adapter="",
        dit_quant=req.dit_quant,
        text_quant=text_quant,
        attn_quant=req.attn_quant,
        vae_dec_quant="int8",
        sampler=req.sampler,
        steps=req.steps,
        knots_raw=req.knots,
        shift=req.shift,
        cfg=float(req.cfg or 1.0),
        step_cache="off",
        gpu_cc=gpu_cc,
        tela_version=tela_ver,
        models_dir=models_dir,
        expert_override=bool(req.expert_override),
        tela_caps=doc.get("tela_caps") if isinstance(doc.get("tela_caps"), dict) else None,
    )

    if (req.aspect or "").strip().lower() == "custom" and (tw * th) / 1_000_000.0 > 16.8:
        _add_conflict(
            conflicts,
            cid="custom_size_high_mp",
            layer="L3",
            severity="warn",
            hard=False,
            message=f"自定义生图分辨率 {tw}×{th} ({(tw * th) / 1_000_000.0:.1f} MP) 超出 16MP 推荐区间，请留意显存与编码内存。",
            fix_label="切回 9:16",
            fix_patch={"aspect": "9:16"},
            expert_override=bool(req.expert_override),
        )

    mask_p = (req.mask_path or "").strip()
    denoise_val = float(req.denoise if req.denoise is not None else 0.75)
    if is_inpaint:
        if not tela_version_at_least(tela_ver, (0, 5, 0)):
            _add_conflict(conflicts, cid="inpaint_requires_050", layer="L0", severity="error", hard=True, message=f"静帧局部重绘 (`--canvas`) 需 tela v0.5.0+（当前为 tela {tela_ver}）。")
        if not canvas_p and not is_preview:
            _add_conflict(conflicts, cid="inpaint_canvas_missing", layer="L1", severity="error", hard=True, message="静帧局部重绘模式请上传『待修改原图 (--canvas)』。")
        if req.facefix and not mask_p and not is_preview:
            _add_conflict(conflicts, cid="facefix_mask_missing", layer="L1", severity="error", hard=True, message="启用高清人脸/局部精修 (`--facefix`) 必须上传『黑白遮罩 (--mask)』。")
        if not (0.0 < denoise_val <= 1.0):
            _add_conflict(conflicts, cid="invalid_denoise", layer="L3", severity="error", hard=True, message="重绘强度 (`--denoise`) 必须在 (0, 1] 范围内。", fix_label="设为 0.75", fix_patch={"denoise": 0.75})
        if infer_ckpt_role(final_ckpt) == "image":
            _add_conflict(conflicts, cid="inpaint_image_requires_ref2va", layer="L3", severity="error", hard=False, message="静帧局部重绘 / FaceFix 需使用 `Ref2VA` 底座 + Pika LoRA，不能用 PDD H3-Image 底座。", fix_label="切回自动 Ref2VA 底座", fix_patch={"checkpoint": "auto", "lora": "auto"}, expert_override=bool(req.expert_override))

    if refmod_entries and not tela_version_at_least(tela_ver, (0, 5, 0)):
        _add_conflict(conflicts, cid="refmod_requires_050", layer="L0", severity="error", hard=True, message=f"`--refmod` 潜空间模块需 tela v0.5.0+（当前为 tela {tela_ver}）。")
    if gpu_limit >= 10 and not tela_version_at_least(tela_ver, (0, 4, 25)):
        _add_conflict(conflicts, cid="gpu_limit_requires_0425", layer="L0", severity="warn", hard=False, message=f"GPU 功耗限流 (`--gpu-limit`) 需 tela v0.4.25+。")

    resolved_img_te_name = (
        req.text_encoder
        if req.text_encoder and req.text_encoder.strip() not in ("", "auto")
        else str(((scan_img.get("available_text_encoders") or [{}])[0]).get("filename") or "")
    )
    vplan = evaluate_vram_and_window(
        vram_total_gb=vram_gb,
        vram_free_gb=vram_free_gb,
        commit_avail_gb=commit_avail_gb,
        ckpt_precision=infer_ckpt_precision(final_ckpt),
        dit_quant=req.dit_quant,
        width=tw,
        height=th,
        frames=1,
        is_image=True,
        is_swap=False,
        has_video_ref=False,
        ref_img_count=len(refs),
        cfg=float(req.cfg or 1.0),
        spark_off=False,
        spark_warmup=None,
        has_dwd=False,
        window_mode="off",
        window_frames=141,
        window_overlap=39,
        vram_policy=policy,
        text_int4=text_int4,
        text_quant=text_quant,
        text_encoder=resolved_img_te_name,
        vram_budget_mode=str(cfg.get("vram_budget_mode") or "recommended"),
        vram_budget_custom_gb=float(cfg.get("vram_budget_custom_gb") or 0.0),
        tela_version=tela_ver,
    )

    cli_img_ckpt = resolve_model_cli_spec(final_ckpt, scan_img.get("available_dit", []))
    cli_img_lora = resolve_model_cli_spec(final_lora, scan_img.get("available_loras", []))
    cli_img_lora2 = resolve_model_cli_spec(req.lora2, scan_img.get("available_loras", [])) if req.lora2.strip() else ""
    img_vaes = scan_img.get("available_image_vaes", [])
    if img_vae in ("", "auto") and img_vaes:
        top_ivae = img_vaes[0]
        if top_ivae.get("from_fallback") or ("/" in str(top_ivae.get("filename") or "")):
            cli_img_vae = str(top_ivae.get("abs_path") or top_ivae["filename"])
        else:
            cli_img_vae = "auto"
    else:
        cli_img_vae = resolve_model_cli_spec(img_vae, img_vaes)
    cli_img_te = (
        resolve_model_cli_spec(req.text_encoder, scan_img.get("available_text_encoders", []))
        if req.text_encoder and req.text_encoder.strip() not in ("", "auto")
        else _resolve_auto_text_encoder_cli(scan_img, models_dir, text_quant, text_int4)
    )
    cli_img_vvae = _resolve_effective_video_vae_cli(scan_img, models_dir)
    cli_img_avae = _resolve_nested_catalog_vae(scan_img, "audio_vae_fp32", models_dir)
    tela_caps_img = doc.get("tela_caps") if isinstance(doc.get("tela_caps"), dict) else compute_tela_capabilities(tela_ver, probe_cli=True)
    ram_flags_img = compute_ram_budget_flags(
        cfg,
        ram_budget_supported=bool(tela_caps_img.get("ram_budget", False)),
        spill_dir_supported=bool(tela_caps_img.get("spill_dir", False)),
    )

    flags = select_quant_and_lora_flags(
        final_ckpt,
        final_lora,
        vram_gb,
        policy,
        gpu_cc=gpu_cc,
        text_int4=text_int4,
        text_quant=text_quant,
        gpu_limit=gpu_limit,
        dit_quant=req.dit_quant,
        attn_quant=req.attn_quant,
        cuda_graph=req.cuda_graph,
        lora_strength=req.lora_strength,
        lora_mode=req.lora_mode,
        lora2_file=req.lora2,
        lora2_strength=req.lora2_strength,
        extra_loras=img_extra_loras,
        steps=req.steps,
        sampler=req.sampler,
        cfg=float(req.cfg or 1.0),
        shift=req.shift,
        knots=valid_knots,
        text_encoder=req.text_encoder,
        is_video=False,
        explicit_vram_budget=vplan["vram_budget"],
        cli_lora_file=cli_img_lora,
        cli_lora2_file=cli_img_lora2,
        cli_text_encoder=cli_img_te,
        cli_video_vae=cli_img_vvae,
        cli_audio_vae=cli_img_avae,
        skip_auto_vram_cap=not bool(vplan["vram_budget"]),
        ram_budget_flags=ram_flags_img,
        tela_caps=tela_caps_img,
    )

    # P0-3: omit `--models` when ComfyUI fallback roots exist (see compile_video_plan).
    img_models_args: list[str] = (
        [] if extra_roots else ["--models", models_dir]
    )
    cmd = [
        str(TELA_EXE),
        "render",
        *_device_cli_flags(doc, cfg),
        *img_models_args,
        "--checkpoint",
        cli_img_ckpt,
        "--image-vae",
        cli_img_vae,
        *flags,
        "--size",
        size,
        "--frames",
        "1",
        "--audio",
        "none",
        "--seed",
        str(req.seed),
    ]
    if float(req.cfg or 1.0) > 1.0 and neg_prompt_arg:
        cmd += ["--prompt-neg", neg_prompt_arg]
    for rm in refmod_entries:
        cmd += ["--refmod", rm["spec"]]
    if is_inpaint:
        cmd += ["--canvas", canvas_p or "<canvas_image>"]
        mask_spec = _build_mask_cli_spec(mask_p, invert=req.mask_invert, grow=req.mask_grow, feather=req.mask_feather)
        if mask_spec:
            cmd += ["--mask", mask_spec]
        cmd += ["--denoise", f"{denoise_val:g}"]
        dd = (req.diff_diffusion or "auto").strip().lower()
        if dd in ("auto", "on", "off") and (dd != "auto" or mask_spec):
            cmd += ["--diff-diffusion", dd]
        if req.facefix:
            cmd += ["--facefix"]
    if refs:
        mp_cap = "0.92mp" if len(refs) <= 2 else "0.5mp"
        for rspec in _validate_and_format_ref_list(
            refs,
            conflicts=conflicts,
            tela_caps=tela_caps_img,
            tela_ver=tela_ver,
            allow_window=False,
            is_remake=False,
            default_size_fn=lambda _: mp_cap,
        ):
            cmd += ["--ref", rspec]

    extra_tokens = parse_extra_cli_args(req.extra_args)
    conflicts.extend(_audit_extra_cli_args(extra_tokens, gpu_cc, tela_version=tela_ver))
    upscaler_spec, upscaler_fam = _build_upscaler_cli_spec(
        upscaler=getattr(req, "upscaler", "off"),
        scale=float(getattr(req, "upscaler_scale", 2.0) or 2.0),
        quant=str(getattr(req, "upscaler_quant", "int8") or "int8"),
        detail=float(getattr(req, "upscaler_detail", 1.0) if getattr(req, "upscaler_detail", None) is not None else 1.0),
        interval=int(getattr(req, "upscaler_interval", 15) if getattr(req, "upscaler_interval", None) is not None else 15),
        color_fix=str(getattr(req, "upscaler_color_fix", "lab") or "lab"),
        batch_size=0,
        overlap=2,
        tile=int(getattr(req, "upscaler_tile", 0) or 0),
        tile_overlap=64,
        noise=1.0,
        seed=-1,
        scan=scan_img,
        models_dir=models_dir,
        doc=doc,
        conflicts=conflicts,
    )
    if upscaler_spec:
        cmd += ["--upscaler", upscaler_spec]
    dial_specs_img = _parse_dial_entries(getattr(req, "dials", None), scan=scan_img, doc=doc, conflicts=conflicts)
    for ds in dial_specs_img:
        cmd += ["--dial", ds]
    cmd += extra_tokens
    if "--preview" not in cmd:
        cmd += ["--preview", "on"]
    cmd += ["--prompt", prompt_arg, "-o", out_path_str]

    model_conflicts: list[dict[str, Any]] = []
    _add_model_readiness(model_conflicts, scan_img, req, final_ckpt, prefer_role, final_lora,
                         use_image_vae=infer_ckpt_role(final_ckpt) == "image")
    has_hard_errors = any(c["severity"] == "error" and c["hard"] for c in conflicts)
    has_errors = any(c["severity"] == "error" for c in conflicts)
    has_warnings = any(c["severity"] == "warn" for c in conflicts)

    return {
        "ok": not has_errors,
        "cmd": cmd,
        "cmd_display": _format_cmd_display(cmd),
        "effective": {
            "checkpoint": final_ckpt,
            "ckpt_role": infer_ckpt_role(final_ckpt),
            "ckpt_precision": infer_ckpt_precision(final_ckpt),
            "lora": final_lora,
            "lora_family": infer_lora_family(final_lora),
            "extra_loras": [{"file": x["file"], "strength": x["strength"], "mode": x["mode"]} for x in img_extra_loras],
            "image_submode": submode,
            "upscaler": upscaler_spec,
            "upscaler_family": upscaler_fam,
            "dials": dial_specs_img,
            "refmods": [rm["spec"] for rm in refmod_entries],
            "size": size,
            "frames": 1,
            "cfg": float(req.cfg or 1.0),
            "use_window": False,
            "vram_budget": vplan["vram_budget"],
            "gpu_limit": gpu_limit,
            "gpu_device": int(doc.get("gpu_device") or 0),
            "gpu_count": int(doc.get("gpu_count") or 1),
        },
        "vram_plan": vplan,
        "conflicts": conflicts,
        "model_conflicts": model_conflicts,
        "has_errors": has_errors,
        "has_hard_errors": has_hard_errors,
        "has_warnings": has_warnings,
    }


def compile_upscale_plan(
    req: "UpscaleReq",
    cfg: dict[str, Any],
    doc: dict[str, Any],
    *,
    out_path_str: str = "<auto>",
    is_preview: bool = False,
) -> dict[str, Any]:
    """Builds validated standalone `--upscaler` CLI plan (RelayVSR / SeedVR2) without `--checkpoint` or `--prompt`."""
    models_dir = cfg.get("models_dir", "")
    gpu_cc = int(doc.get("gpu_cc") or 0)
    vram_gb = float(doc.get("vram_total_gb") or 0.0)
    vram_free_gb = float(doc.get("vram_free_gb") or 0.0)
    tela_ver = str(doc.get("tela_version") or "")
    policy = cfg.get("vram_policy", "auto")
    gpu_limit = int(req.gpu_limit if req.gpu_limit is not None else cfg.get("gpu_limit", 0) or 0)
    if gpu_limit != 0:
        gpu_limit = _normalize_gpu_limit(gpu_limit)

    up_extra_roots = _fallback_model_roots(cfg, doc)
    scan_up = scan_models_directory(
        Path(models_dir) if models_dir else None,
        gpu_cc=gpu_cc,
        extra_roots=up_extra_roots,
        tela_version=tela_ver,
    )
    caps_up = doc.get("tela_caps") if isinstance(doc.get("tela_caps"), dict) else compute_tela_capabilities(tela_ver, probe_cli=True)
    conflicts: list[dict[str, Any]] = []
    turing_up_ok = _is_gpu_cc_supported(75, tela_version=tela_ver, tela_caps=caps_up)
    if gpu_cc > 0 and not _is_gpu_cc_supported(gpu_cc, tela_version=tela_ver, tela_caps=caps_up):
        min_sm = "75" if turing_up_ok else "86"
        _add_conflict(
            conflicts,
            cid="gpu_unsupported",
            layer="L0",
            severity="error",
            hard=True,
            message=f"当前显卡架构 sm_{gpu_cc} 不受当前 Tela 内核支持（需 sm_{min_sm}+）。",
        )
    elif 75 <= gpu_cc < 86:
        _add_conflict(
            conflicts,
            cid="gpu_turing_sm75_advisory",
            layer="L0",
            severity="warn",
            hard=False,
            message=(
                f"当前显卡为 Turing 架构 (sm_{gpu_cc})：tela v0.5.20 已新增 Turing 编译与运行时兼容，"
                "但 GitHub 官方预编译发布包仅含 sm_86/89/120，运行 Turing 需使用含 sm_75 的自编译 tela.exe。"
            ),
        )

    in_raw = (req.input_path or "").strip()
    if not in_raw and not is_preview:
        _add_conflict(
            conflicts,
            cid="upscale_input_missing",
            layer="L1",
            severity="error",
            hard=True,
            message="请先选择要超分的输入视频或图片文件。",
        )
    elif in_raw and not is_preview and not Path(in_raw).is_file():
        _add_conflict(
            conflicts,
            cid="upscale_input_not_found",
            layer="L1",
            severity="error",
            hard=True,
            message=f"找不到输入文件：{in_raw}",
        )

    up_choice = (req.upscaler or "relayvsr").strip()
    if up_choice.lower() in ("", "off", "none"):
        up_choice = "relayvsr"
    upscaler_spec, upscaler_fam = _build_upscaler_cli_spec(
        upscaler=up_choice,
        scale=float(req.scale or 2.0),
        quant=str(req.quant or "int8"),
        detail=float(1.0 if req.detail is None else req.detail),
        interval=int(req.interval if req.interval is not None else 15),
        color_fix=str(req.color_fix or "lab"),
        batch_size=int(req.batch_size or 0),
        overlap=int(req.overlap or 0),
        tile=int(req.tile or 0),
        tile_overlap=int(req.tile_overlap or 0),
        noise=float(req.noise or 0.0),
        seed=int(req.seed if req.seed is not None else -1),
        scan=scan_up,
        models_dir=models_dir,
        doc=doc,
        conflicts=conflicts,
        is_standalone=True,
    )

    safe_vram_gb = compute_safe_vram_gb(vram_total_gb=vram_gb, vram_free_gb=vram_free_gb)
    is_relay_x4 = upscaler_fam == "relayvsr" and (
        "x4" in (upscaler_spec or up_choice).lower()
        or "_4x" in (upscaler_spec or up_choice).lower()
        or abs(float(req.scale or 2.0) - 4.0) < 1e-3
    )
    eff_scale = 4.0 if is_relay_x4 else (2.0 if upscaler_fam == "relayvsr" else float(req.scale or 2.0))
    est_gb = 4.5 if is_relay_x4 else (3.0 if upscaler_fam == "relayvsr" else (18.4 if "7b" in (upscaler_spec or up_choice).lower() else 12.0))
    vram_budget, vram_budget_gb, _, resolved_bmode = _compute_streaming_budget(
        vram_gb,
        safe_vram_gb,
        policy,
        est_gb,
        vram_free_gb=vram_free_gb,
        vram_budget_mode=str(cfg.get("vram_budget_mode") or "recommended"),
        vram_budget_custom_gb=float(cfg.get("vram_budget_custom_gb") or 0.0),
        tela_version=tela_ver,
    )
    ram_flags_up = compute_ram_budget_flags(
        cfg,
        ram_budget_supported=bool(caps_up.get("ram_budget", False)),
        spill_dir_supported=bool(caps_up.get("spill_dir", False)),
    )

    in_arg = in_raw or "<input_media>"
    is_vid_in = bool(in_raw and _is_video_path(in_raw))
    # P0-3: omit `--models` when ComfyUI fallback roots exist (see compile_video_plan).
    up_models_args: list[str] = (
        [] if up_extra_roots else ["--models", models_dir]
    )
    cmd: list[str] = [
        str(TELA_EXE),
        "render",
        *_device_cli_flags(doc, cfg),
        "-i",
        in_arg,
        "--upscaler",
        upscaler_spec or up_choice,
        *up_models_args,
    ]
    if vram_budget:
        cmd += ["--vram-budget", vram_budget]
    cmd += ram_flags_up
    if gpu_limit >= 10:
        cmd += ["--gpu-limit", f"{gpu_limit}%"]
    if is_vid_in or not in_raw:
        crf_val = max(0, min(51, int(req.crf if req.crf is not None else 16)))
        pix_fmt_val = (req.pix_fmt or "yuv420p").strip().lower()
        if crf_val != 16:
            cmd += ["--crf", str(crf_val)]
        if pix_fmt_val in ("yuv420p", "yuv444p") and pix_fmt_val != "yuv420p":
            cmd += ["--pix-fmt", pix_fmt_val]

    extra_tokens = parse_extra_cli_args(req.extra_args)
    conflicts.extend(_audit_extra_cli_args(extra_tokens, gpu_cc, tela_version=tela_ver))
    cmd += extra_tokens
    if "--preview" not in cmd:
        cmd += ["--preview", "on"]
    cmd += ["-o", out_path_str]

    mode_cn = {"low": "最低保守", "recommended": "推荐安全", "high": "最高激进", "custom": "手动自定义"}.get(resolved_bmode, "推荐安全")
    summary = (
        f"独立原生超分 ({upscaler_fam or 'upscaler'} · {eff_scale:g}×)"
        + (f" · 显存安全线 {vram_budget} ({mode_cn})" if vram_budget else " · 显存全常驻模式")
    )
    has_hard_errors = any(c["severity"] == "error" and c["hard"] for c in conflicts)
    has_errors = any(c["severity"] == "error" for c in conflicts)
    has_warnings = any(c["severity"] == "warn" for c in conflicts)

    return {
        "ok": not has_errors,
        "cmd": cmd,
        "cmd_display": _format_cmd_display(cmd),
        "effective": {
            "upscaler": upscaler_spec or up_choice,
            "upscaler_family": upscaler_fam,
            "scale": eff_scale,
            "vram_budget": vram_budget,
            "gpu_limit": gpu_limit,
            "gpu_device": int(doc.get("gpu_device") or 0),
            "gpu_count": int(doc.get("gpu_count") or 1),
        },
        "vram_plan": {
            "level": "ok",
            "summary": summary,
            "vram_total_gb": vram_gb,
            "vram_free_gb": vram_free_gb,
            "safe_budget_gb": safe_vram_gb,
            "vram_budget": vram_budget,
            "vram_budget_gb": vram_budget_gb,
            "vram_budget_mode": resolved_bmode,
            "commit_tight": False,
            "use_window": False,
        },
        "conflicts": conflicts,
        "has_errors": has_errors,
        "has_hard_errors": has_hard_errors,
        "has_warnings": has_warnings,
    }


# ==============================================================================
# ComfyUI High-Value Parameter Extractor (API JSON + UI Workflow JSON)
# ==============================================================================
def _snap_aspect(raw_aspect: str) -> str:
    low = (raw_aspect or "").lower()
    for asp in ("21:9", "16:9", "9:16", "4:3", "3:4", "1:1"):
        if asp in low:
            return asp
    return "16:9"


def _snap_mp(raw_mp: float) -> str:
    choices = [0.4, 0.5, 0.7, 0.98, 1.5, 2.0]
    best = min(choices, key=lambda c: abs(c - raw_mp))
    return f"{best:g}"


def _parse_comfy_workflow_json(raw_json: str, models_dir: str = "", gpu_cc: int = 0) -> dict[str, Any]:
    """Extracts ONLY quality-impacting H3 parameters from a ComfyUI API or UI workflow JSON.
    Ignores second-pass latent upscaling, tiny preview VAE (taeh3), VHS muxers, and UI glue nodes.
    """
    try:
        doc = json.loads(raw_json)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"JSON 格式无效，请确认粘贴了完整的 ComfyUI 工作流 JSON：{exc}") from exc

    if not isinstance(doc, dict):
        raise HTTPException(status_code=400, detail="ComfyUI JSON 根节点必须是对象")

    # Normalize BOTH API-format {id: {class_type, inputs, _meta}} AND UI-format {nodes: [...]}
    nodes: dict[str, dict[str, Any]] = {}
    if isinstance(doc.get("nodes"), list):
        for n in doc["nodes"]:
            if not isinstance(n, dict):
                continue
            nid = str(n.get("id", len(nodes)))
            ctype = str(n.get("type") or "")
            wvals = n.get("widgets_values") if isinstance(n.get("widgets_values"), list) else []
            title = str(n.get("title") or ctype)
            inputs: dict[str, Any] = {}
            # Map common UI widget positions to semantic keys
            if ctype == "ManualSigmas" and wvals:
                inputs["sigmas"] = wvals[0]
            elif ctype == "BlockSparseAttention" and len(wvals) >= 5:
                inputs["selection"] = wvals[0]
                inputs["selection.tau"] = wvals[1]
                inputs["start_percent"] = wvals[2]
                inputs["end_percent"] = wvals[3]
                if len(wvals) >= 6:
                    inputs["min_tokens"] = wvals[5]
            elif ctype == "KSamplerSelect" and wvals:
                inputs["sampler_name"] = wvals[0]
            elif ctype == "UNETLoader" and wvals:
                inputs["unet_name"] = wvals[0]
            elif ctype == "CLIPLoader" and wvals:
                inputs["clip_name"] = wvals[0]
            elif ctype in ("LoraLoader", "LoraLoaderModelOnly") and len(wvals) >= 2:
                inputs["lora_name"] = wvals[0]
                inputs["strength_model"] = wvals[1]
            elif ctype == "ResolutionSelector" and len(wvals) >= 2:
                inputs["aspect_ratio"] = wvals[0]
                inputs["megapixels"] = wvals[1]
            elif ctype in ("PrimitiveFloat", "PrimitiveInt") and wvals:
                inputs["value"] = wvals[0]
            elif ctype == "RandomNoise" and wvals:
                inputs["noise_seed"] = wvals[0]
            elif ctype in ("PrimitiveStringMultiline", "CLIPTextEncode") and wvals:
                inputs["value"] = wvals[0]
            elif ctype in ("ModelSamplingAuraFlow", "ModelSamplingSD3") and wvals:
                inputs["shift"] = wvals[0]
            elif ctype == "CFGGuider" and wvals:
                inputs["cfg"] = wvals[0]
            nodes[nid] = {"class_type": ctype, "inputs": inputs, "_meta": {"title": title}}
    else:
        for nid, node in doc.items():
            if isinstance(node, dict) and node.get("class_type"):
                nodes[str(nid)] = node

    if not nodes:
        raise HTTPException(status_code=400, detail="未在 JSON 中识别到有效的 ComfyUI 节点。")

    extracted: dict[str, Any] = {
        "prefer_role": "fl2va",
        "lora": "none",
        "lora_strength": 1.0,
        "sampler": "euler",
        "steps": 15,
        "cfg": 1.0,
        "shift": "",
        "knots": "",
        "spark_mode": "on",
        "spark_tau": None,
        "spark_warmup": None,
        "spark_min_rows": None,
        "step_cache": "off",
        "step_cache_thresh": 0.15,
        "aspect": "16:9",
        "mp": "0.5",
        "seconds": 15,
        "text_encoder": "",
        "seed": -1,
    }
    highlights: list[dict[str, str]] = []
    mapped_notes: list[str] = []
    ignored_notes: list[str] = []
    suggested_name = "导入的 ComfyUI 配方"
    extracted_prompt = ""

    scan = scan_models_directory(Path(models_dir) if models_dir else None, gpu_cc=gpu_cc, tela_version=get_tela_version())
    installed_tes: dict[str, str] = {}
    for t in scan.get("available_text_encoders", []):
        fn = str(t.get("filename") or "")
        if fn:
            installed_tes[fn.lower()] = fn
            installed_tes.setdefault(Path(fn).name.lower(), fn)
    installed_loras: dict[str, str] = {}
    for l in scan.get("available_loras", []):
        fn = str(l.get("filename") or "")
        if fn:
            installed_loras[fn.lower()] = fn
            installed_loras.setdefault(Path(fn).name.lower(), fn)

    def _resolve_scalar(val: Any) -> Any:
        if isinstance(val, list) and len(val) >= 1 and str(val[0]) in nodes:
            src = nodes[str(val[0])]
            s_in = src.get("inputs") or {}
            if "value" in s_in:
                return _resolve_scalar(s_in["value"])
            if "values.a" in s_in:
                return _resolve_scalar(s_in["values.a"])
        return val

    # 1. ManualSigmas (pick primary first-pass starting >= 0.90; ignore 2nd-pass denoise sigmas!)
    sigma_candidates: list[tuple[float, str, str]] = []
    for nid, n in nodes.items():
        if n.get("class_type") == "ManualSigmas":
            raw_s = str((n.get("inputs") or {}).get("sigmas") or "").strip()
            title = str((n.get("_meta") or {}).get("title") or f"节点#{nid}")
            try:
                norm_s = validate_knots_csv(raw_s)
                first_v = float(norm_s.split(",")[0])
                sigma_candidates.append((first_v, norm_s, title))
            except Exception:
                pass
    if sigma_candidates:
        sigma_candidates.sort(key=lambda x: x[0], reverse=True)
        top_first, top_knots, top_title = sigma_candidates[0]
        extracted["knots"] = top_knots
        extracted["steps"] = len(top_knots.split(",")) - 1
        if top_title and top_title != "ManualSigmas":
            suggested_name = top_title.replace("{", "(").replace("}", ")")
        highlights.append({
            "key": "手动 Sigmas (--knots)",
            "value": f"{extracted['steps']} 步渐进曲线 ({top_knots[:42]}{'...' if len(top_knots) > 42 else ''})",
        })
        for fval, _, tname in sigma_candidates[1:]:
            ignored_notes.append(f"已忽略二采/重绘曲线「{tname}」(起始 σ={fval:g}，Tela 单次直出无需二采)")

    # 2. BlockSparseAttention -> Spark params
    for nid, n in nodes.items():
        if n.get("class_type") == "BlockSparseAttention":
            inp = n.get("inputs") or {}
            tau = inp.get("selection.tau")
            warmup = inp.get("start_percent")
            min_tok = inp.get("min_tokens")
            extracted["spark_mode"] = "on"
            if tau is not None:
                extracted["spark_tau"] = float(tau)
            if warmup is not None:
                extracted["spark_warmup"] = float(warmup)
            if min_tok is not None:
                extracted["spark_min_rows"] = int(min_tok)
            highlights.append({
                "key": "Spark 稀疏注意力",
                "value": f"开启 · tau={extracted['spark_tau']} · warmup={extracted['spark_warmup']} · min_rows={extracted['spark_min_rows']}",
            })
            break

    # 3. Sampler & Guider (BasicGuider vs CFGGuider)
    for nid, n in nodes.items():
        ct = n.get("class_type")
        inp = n.get("inputs") or {}
        if ct == "KSamplerSelect":
            raw_samp = str(inp.get("sampler_name") or "").lower()
            if raw_samp in VALID_SAMPLERS:
                extracted["sampler"] = raw_samp
                highlights.append({"key": "采样器", "value": raw_samp})
            elif raw_samp:
                extracted["sampler"] = "euler"
                mapped_notes.append(f"采样器 `{raw_samp}` 已自动映射为 Tela 原生 `euler`（配合同款 Sigmas 曲线还原节奏）")
                highlights.append({"key": "采样器 (已映射)", "value": f"{raw_samp} -> euler"})
        elif ct == "BasicGuider":
            extracted["cfg"] = 1.0
            highlights.append({"key": "CFG 引导", "value": "1.0 (无负面引导，单次前向)"})
        elif ct == "CFGGuider":
            cval = _resolve_scalar(inp.get("cfg"))
            if isinstance(cval, (int, float)):
                extracted["cfg"] = round(float(cval), 2)
                highlights.append({"key": "CFG 引导", "value": f"{extracted['cfg']}"})
        elif ct in ("ModelSamplingAuraFlow", "ModelSamplingSD3"):
            sval = _resolve_scalar(inp.get("shift"))
            if isinstance(sval, (int, float)) and float(sval) > 0:
                # ComfyUI exposes a single float; tela `--shift` wants `video/audio`,
                # so carry it over as "<video>/<audio=3>".
                extracted["shift"] = f"{float(sval):g}/3"
                highlights.append({"key": "Shift 偏移", "value": extracted["shift"]})

    # 4. UNETLoader & LoRA & CLIPLoader
    for nid, n in nodes.items():
        ct = n.get("class_type")
        inp = n.get("inputs") or {}
        if ct == "UNETLoader":
            uname = str(inp.get("unet_name") or "")
            ulow = uname.lower()
            if "ref2va" in ulow or "singularity" in ulow:
                extracted["prefer_role"] = "ref2va"
            elif "image" in ulow:
                extracted["prefer_role"] = "image"
            else:
                extracted["prefer_role"] = "fl2va"
            if "fp8" in ulow:
                mapped_notes.append(
                    f"工作流主模型 `{Path(uname).name}` 为 FP8 格式，已自动映射为本机同系列 {extracted['prefer_role'].upper()} 模型 (NVFP4/INT4/INT8)"
                )
            highlights.append({"key": "底座路线", "value": extracted["prefer_role"].upper()})
        elif ct in ("LoraLoader", "LoraLoaderModelOnly"):
            raw_l = str(inp.get("lora_name") or "").replace("\\", "/").strip()
            lname = Path(raw_l).name
            lstr = inp.get("strength_model", 1.0)
            try:
                lstr_val = round(float(lstr), 2)
            except Exception:
                lstr_val = 1.0
            if lname and lstr_val > 0.0:
                matched_l = installed_loras.get(raw_l.lower()) or installed_loras.get(lname.lower())
                if matched_l:
                    extracted["lora"] = matched_l
                else:
                    # Never silently attach an auto distillation LoRA onto a 10+ step native Sigmas workflow!
                    extracted["lora"] = "none" if (extracted.get("knots") and extracted.get("steps", 0) >= 10) else "auto"
                    mapped_notes.append(f"工作流引用 LoRA `{lname}` 本机未安装，已设为 {extracted['lora']}")
                extracted["lora_strength"] = lstr_val
                highlights.append({"key": "加速 LoRA", "value": f"{lname} (强度 {extracted['lora_strength']})"})
            elif lname and lstr_val <= 0.0:
                ignored_notes.append(f"已忽略强度为 0 的旁路 LoRA `{lname}`")
        elif ct == "CLIPLoader":
            raw_c = str(inp.get("clip_name") or "").replace("\\", "/").strip()
            cname = Path(raw_c).name
            if cname:
                matched_te = installed_tes.get(raw_c.lower()) or installed_tes.get(cname.lower())
                if matched_te:
                    extracted["text_encoder"] = matched_te
                    highlights.append({"key": "文本编码器", "value": f"{cname} (本机已就绪)"})
                else:
                    extracted["text_encoder"] = ""
                    mapped_notes.append(f"工作流使用了 `{cname}`，本机暂未安装该变体，将使用默认 Qwen3-VL 编码器")

    # 5. Resolution, Duration, Seed & optional Prompt
    for nid, n in nodes.items():
        ct = n.get("class_type")
        inp = n.get("inputs") or {}
        title = str((n.get("_meta") or {}).get("title") or "")
        if ct == "ResolutionSelector":
            asp = _snap_aspect(str(inp.get("aspect_ratio") or "16:9"))
            try:
                mp_val = float(inp.get("megapixels") or 0.5)
            except Exception:
                mp_val = 0.5
            snapped_mp = _snap_mp(mp_val)
            extracted["aspect"] = asp
            extracted["mp"] = snapped_mp
            highlights.append({
                "key": "推荐画幅与像素",
                "value": f"{asp} · {snapped_mp} MP ({resolve_video_size(asp, snapped_mp)})",
            })
        elif ct == "MiniMaxH3ReferenceToVideo":
            len_val = _resolve_scalar(inp.get("length"))
            if isinstance(len_val, (int, float)):
                # If linked from PrimitiveFloat seconds, len_val is seconds (<= 180); if frames, divide by 24
                sec_est = int(round(len_val)) if len_val <= 180 else int(round(len_val / 24.0))
                if sec_est >= 2:
                    extracted["seconds"] = sec_est
                    highlights.append({"key": "推荐时长", "value": f"{sec_est} 秒 ({seconds_to_h3_frames(sec_est)} 帧)"})
        elif ct == "PrimitiveFloat" and ("时长" in title or "sec" in title.lower() or "duration" in title.lower()):
            v = inp.get("value")
            if isinstance(v, (int, float)) and 1 <= v <= 300:
                extracted["seconds"] = int(round(v))
        elif ct == "RandomNoise":
            sv = inp.get("noise_seed")
            if isinstance(sv, int):
                extracted["seed"] = sv
        elif ct == "PrimitiveStringMultiline" and not extracted_prompt:
            val = str(inp.get("value") or "").strip()
            if len(val) > 10:
                extracted_prompt = val

        # Record cleanly skipped non-Tela ComfyUI nodes
        if ct in ("ModelPreviewOverrideKJ", "ModelAttentionBackend", "VHS_VideoCombine", "LatentUpscale", "LatentUpscaleBy"):
            ignored_notes.append(f"已忽略 ComfyUI 专属节点 `{ct}` ({title})")
        elif "忽略" in ct or "Reroute" in ct:
            pass

    if not any(h["key"].startswith("加速 LoRA") for h in highlights):
        highlights.append({"key": "加速 LoRA", "value": "无 LoRA (原生满血去噪)"})

    return {
        "ok": True,
        "suggested_name": suggested_name,
        "params": extracted,
        "extracted_prompt": extracted_prompt,
        "highlights": highlights,
        "mapped": mapped_notes,
        "ignored": ignored_notes[:8],
    }


# ==============================================================================
# API Request Models
# ==============================================================================
class ComfySetupReq(BaseModel):
    path: str


class NewbieSetupReq(BaseModel):
    path: str


class DownloadBundleReq(BaseModel):
    path: str = ""
    precision: str = "auto"  # auto | nvfp4 | int4 | int8
    playstyles: list[str] = ["swap"]  # swap | image | video


class DownloadReq(BaseModel):
    model_ids: list[str]


class QuantizeReq(BaseModel):
    src_checkpoint: str
    format: str = "int4"  # int4 | nvfp4
    dst_filename: str = ""
    category: str = "diffusion_models"  # diffusion_models | text_encoders


class RefModBuildReq(BaseModel):
    name: str
    ref_items: list[str] = []
    mask_path: str = ""
    concept: str = "character"  # character | object | scene | motion | audio
    description: str = ""
    retention: str = "fully_preserved"
    dtype: str = "bf16"  # bf16 | f16 | f32
    ref_size_mode: str = "1mp"  # 1mp | match | max


class DeleteRefModReq(BaseModel):
    name: str


class SettingsReq(BaseModel):
    models_dir: str | None = None
    gpu_device: int | None = None
    vram_policy: str | None = None
    vram_budget_mode: str | None = None  # recommended | low | high | custom
    vram_budget_custom_gb: float | None = None
    ram_budget_mode: str | None = None  # auto | custom
    ram_budget_custom_gb: float | None = None
    spill_dir: str | None = None
    text_quant: str | None = None  # auto | int8 | int4 | w4a8 | nvfp4 | nvfp4a8
    text_int4: bool | None = None
    gpu_limit: int | None = None  # 0=off | 10..100
    comfyui_fallback: bool | None = None
    extra_models_dirs: list[str] | None = None
    user_ui_mode: str | None = None
    llm_api_base: str | None = None
    llm_api_key: str | None = None
    clear_llm_key: bool = False
    llm_model: str | None = None
    llm_auto_analyze: bool | None = None
    auto_check_update: bool | None = None
    update_mirror: str | None = None
    skipped_update_version: str | None = None
    mcp_lan_enabled: bool | None = None
    mcp_lan_port: int | None = None
    expert_override_default: bool | None = None


class UpdatePrepareReq(BaseModel):
    mirror: str | None = None


class UpdateRollbackReq(BaseModel):
    backup_name: str = ""


class UpdateSkipReq(BaseModel):
    version: str = ""


class LlmTestReq(BaseModel):
    llm_api_base: str = ""
    llm_api_key: str = ""
    llm_model: str = ""


class LlmModelsReq(BaseModel):
    llm_api_base: str = ""
    llm_api_key: str = ""


class AnalyzeMediaReq(BaseModel):
    role_image: str = ""
    guide_video: str = ""


class AiWritePromptReq(BaseModel):
    mode: str = "image"  # image | video_standard | video_multiref | video_fl2va
    images: list[str] = []
    frame_role: str = ""
    other_refs: list[str] = []
    user_text: str = ""
    seconds: float = 5.0
    window_beats: int = 1
    image_submode: str = "standard"
    facefix: bool = False
    aspect: str = ""


class PolishPromptReq(BaseModel):
    mode: str  # image | video_base | video_standard | video_multiref | video_fl2va | swap | viggle_edit
    raw_text: str
    has_ref_image: bool = False
    frame_role: str = ""
    image_count: int = 0
    image_submode: str = "standard"
    facefix: bool = False
    aspect: str = ""
    blur_mode: str = "none"
    keep_bg: bool = True
    char_type: str = "realistic"
    prompt_style: str = "concise"
    is_turnaround: bool = False
    extra_ref_count: int = 0
    target_desc: str = ""
    seconds: float = 5.0
    window_beats: int = 1


class SwapWatchReq(BaseModel):
    role_image: str = ""
    guide_video: str = ""
    extra_images: list[str] = []
    prompt_style: str = "h3_6section"
    swap_engine: str = "ref2va"
    keep_bg: bool = True
    keep_audio: bool = True
    blur_mode: str = "none"
    seconds: float = 0.0
    notes: str = ""


class DetectCutsReq(BaseModel):
    video_path: str = ""
    threshold: float = 0.30


class ComfyParseReq(BaseModel):
    raw_json: str


class SaveRecipeReq(BaseModel):
    id: str = ""
    name: str
    desc: str = ""
    badge: str = "已保存配方"
    source: str = "custom"
    params: dict[str, Any]


class PromptItemReq(BaseModel):
    kind: str = "video"  # video | swap | image
    text: str = ""
    title: str = ""


class ImageGenReq(BaseModel):
    image_submode: str = "standard"  # standard | inpaint
    checkpoint: str = "auto"
    lora: str = "none"
    lora_strength: float = 1.0
    lora_mode: str = "auto"
    lora2: str = ""
    lora2_strength: float = 1.0
    extra_loras: list[dict[str, Any]] = []
    image_vae: str = "auto"  # auto | off | <filename>
    text_encoder: str = ""
    dit_quant: str = "auto"
    attn_quant: str = "auto"
    cuda_graph: str = "auto"
    prompt: str = ""
    prompt_neg: str = ""
    keep_raw_prompt: bool = False
    aspect: str = "9:16"
    megapixels: str = "4mp"
    size: str = ""
    ref_image: str = ""
    ref_images: list[str] = []
    canvas_path: str = ""
    mask_path: str = ""
    mask_invert: bool = False
    mask_grow: int = 0
    mask_feather: int = 0
    denoise: float = 0.75
    diff_diffusion: str = "auto"
    facefix: bool = False
    color_match: str = "off"  # off | reinhard
    refmods: list[Any] = []
    gpu_limit: int | None = None
    sampler: str = "auto"
    steps: int = 0
    cfg: float = 1.0
    shift: str = ""
    knots: str = ""
    seed: int = -1
    out_name: str = ""
    batch_count: int = 1
    batch_seed_mode: str = "random"  # random | increment | same
    upscaler: str = "off"
    upscaler_scale: float = 2.0
    upscaler_quant: str = "int8"
    upscaler_detail: float = 1.0
    upscaler_interval: int = 15
    upscaler_color_fix: str = "lab"
    upscaler_tile: int = 0
    dials: list[Any] = []
    extra_args: str = ""
    expert_override: bool = False


class VideoGenReq(BaseModel):
    checkpoint: str = "auto"
    lora: str = "auto"
    lora_strength: float = 1.0
    lora_mode: str = "auto"
    lora2: str = ""
    lora2_strength: float = 1.0
    extra_loras: list[dict[str, Any]] = []
    dwd_adapter: str = ""
    text_encoder: str = ""
    dit_quant: str = "auto"
    attn_quant: str = "auto"
    vae_enc_quant: str = "auto"
    vae_dec_quant: str = "auto"
    cuda_graph: str = "auto"
    ref_vlm_drop: str = "auto"
    ref_cache: str = "off"  # off | auto | dna
    crf: int = 16
    pix_fmt: str = "yuv420p"
    prompt: str = ""
    prompt_neg: str = ""
    keep_raw_prompt: bool = False
    video_submode: str = "standard"  # standard | multiref | fl2va | inpaint | shots
    ref_image: str = ""
    ref_items: list[str] = []
    first_frame: str = ""
    last_frame: str = ""
    audio_file: str = ""
    canvas_path: str = ""
    mask_path: str = ""
    mask_invert: bool = False
    mask_grow: int = 0
    mask_feather: int = 0
    denoise: float = 0.85
    diff_diffusion: str = "auto"
    facefix: bool = False
    color_match: str = "off"  # off | reinhard
    refmods: list[Any] = []
    shots: list[dict[str, Any]] = []
    shots_follow_first: bool = True
    shots_split_export: bool = False
    gpu_limit: int | None = None
    aspect: str = "16:9"
    mp: str = "0.98"
    size: str = ""  # Optional fallback; aspect + mp takes priority when valid
    seconds: float = 5.0
    sampler: str = "auto"
    steps: int = 0
    cfg: float = 1.0
    shift: str = ""
    knots: str = ""
    spark_mode: str = "auto"  # auto | on | off
    spark_tau: float | None = None
    spark_warmup: float | None = None
    spark_min_rows: int | None = None
    spark_topk: float | None = None
    spark_reblock_reuse: str = "on"  # on | off
    step_cache: str = "off"  # off | tea | taylor | reuse | reuse+tea
    step_cache_thresh: float | None = None
    window_mode: str = "auto"  # auto | off | manual
    window_frames: int = 141
    window_overlap: int = 39
    window_blend: str = "auto"  # auto | pin[:carry] | average | warmup[:steps[:carry]]
    window_rope: str = "local"  # local | global
    audio_mode: str = "generate"  # generate | forced | custom_file | none
    seed: int = -1
    out_name: str = ""
    batch_count: int = 1
    batch_seed_mode: str = "random"  # random | increment | same
    upscaler: str = "off"
    upscaler_scale: float = 2.0
    upscaler_quant: str = "int8"
    upscaler_detail: float = 1.0
    upscaler_interval: int = 15
    upscaler_color_fix: str = "lab"
    upscaler_tile: int = 0
    latent_upscaler: str = "off"
    latent_upscaler_mode: str = "split"  # split | refine | upscale_only
    latent_upscaler_s1: int = 0
    latent_upscaler_s2: int = 0
    latent_upscaler_split_sigma: float | None = None
    latent_upscaler_denoise: float = 0.45
    latent_upscaler_scale: float = 2.0
    latent_upscaler_size: str = ""
    controlnet: str = "off"
    control_media: str = ""
    controlnet_strength: float = 1.0
    controlnet_start: float = 0.0
    controlnet_end: float = 1.0
    dials: list[Any] = []
    extra_args: str = ""
    expert_override: bool = False


class SwapGenReq(BaseModel):
    swap_engine: str = "ref2va"  # ref2va | viggle_swap | viggle_edit
    checkpoint: str = "auto"
    lora: str = "auto"
    lora_strength: float = 1.0
    lora_mode: str = "auto"
    lora2: str = ""
    lora2_strength: float = 1.0
    extra_loras: list[dict[str, Any]] = []
    text_encoder: str = ""
    dit_quant: str = "auto"
    attn_quant: str = "auto"
    vae_enc_quant: str = "auto"
    vae_dec_quant: str = "auto"
    cuda_graph: str = "auto"
    ref_vlm_drop: str = "auto"
    ref_cache: str = "off"  # off | auto | dna
    pins: str = ""
    keyframe_until: float = 0.9
    crf: int = 16
    pix_fmt: str = "yuv420p"
    use_codecopsd: bool = False
    ref_tokens: str = "full"  # full | codec | pcrg
    ref_mask: str = ""
    role_image: str = ""
    extra_ref_images: list[str] = []
    refmods: list[Any] = []
    gpu_limit: int | None = None
    guide_video: str
    role_desc: str = ""
    target_desc: str = ""
    custom_prompt: str = ""
    prompt_neg: str = ""
    char_type: str = "realistic"
    prompt_style: str = "concise"
    is_turnaround: bool = False
    keep_bg: bool = True
    blur_mode: str = "none"  # none | head_only | full_body
    guide_mp: str = "auto"
    duration_mode: str = "preview_5s"  # preview_5s | full
    start_sec: float = 0.0
    aspect: str = "auto"
    mp: str = "0.98"
    size: str = "auto"
    sampler: str = "auto"
    steps: int = 0
    cfg: float = 1.0
    shift: str = ""
    knots: str = ""
    spark_mode: str = "auto"
    spark_tau: float | None = None
    spark_warmup: float | None = None
    spark_min_rows: int | None = None
    spark_reblock_reuse: str = "on"
    step_cache: str = "off"
    step_cache_thresh: float | None = None
    window_mode: str = "auto"
    window_frames: int = 141
    window_overlap: int = 39
    window_blend: str = "auto"
    window_rope: str = "local"
    audio_mode: str = "auto"
    seed: int = -1
    out_name: str = ""
    batch_count: int = 1
    batch_seed_mode: str = "random"  # random | increment | same
    upscaler: str = "off"
    upscaler_scale: float = 2.0
    upscaler_quant: str = "int8"
    upscaler_detail: float = 1.0
    upscaler_interval: int = 15
    upscaler_color_fix: str = "lab"
    upscaler_tile: int = 0
    latent_upscaler: str = "off"
    latent_upscaler_mode: str = "split"
    latent_upscaler_s1: int = 0
    latent_upscaler_s2: int = 0
    latent_upscaler_split_sigma: float | None = None
    latent_upscaler_denoise: float = 0.45
    latent_upscaler_scale: float = 2.0
    latent_upscaler_size: str = ""
    controlnet: str = "off"
    control_media: str = ""
    controlnet_strength: float = 1.0
    controlnet_start: float = 0.0
    controlnet_end: float = 1.0
    dials: list[Any] = []
    extra_args: str = ""
    expert_override: bool = False


class UpscaleReq(BaseModel):
    input_path: str = ""
    upscaler: str = "relayvsr"  # relayvsr | relayvsr-x2 | seedvr2-3b | seedvr2-7b | <filename>
    scale: float = 2.0
    quant: str = "int8"  # int8 | bf16
    detail: float = 1.0
    interval: int = 15
    color_fix: str = "lab"  # lab | wavelet | adain | off
    batch_size: int = 0
    overlap: int = 2  # SeedVR2 temporal_overlap default (seedvr2/options.h)
    tile: int = 0
    tile_overlap: int = 64  # SeedVR2 tile_overlap default
    noise: float = 1.0  # SeedVR2 noise_scale default
    crf: int = 16
    pix_fmt: str = "yuv420p"
    seed: int = -1
    out_name: str = ""
    batch_count: int = 1
    batch_seed_mode: str = "random"
    gpu_limit: int | None = None
    extra_args: str = ""


class PreviewCmdReq(BaseModel):
    task: str = "video"  # video | swap | image | upscale
    mode: str = "pro"  # beginner | pro
    fresh: bool = False  # True for final pre-flight check right before launch
    params: dict[str, Any] = {}


class DeleteGalleryReq(BaseModel):
    kind: str
    name: str
    rel: str = ""


class ExtractLastFrameReq(BaseModel):
    kind: str = "video"  # video | swap | upscale
    rel: str = ""
    name: str = ""


class StoryboardConcatReq(BaseModel):
    clips: list[str] = []
    out_name: str = ""
    reencode: bool = False


class QueuePauseReq(BaseModel):
    paused: bool = False


class QueueReorderReq(BaseModel):
    direction: str = "up"  # up | down | top


class TaskIdsReq(BaseModel):
    ids: list[str] = []


class TaskClearReq(BaseModel):
    confirm: bool = False


class McpConfigReq(BaseModel):
    enabled: bool | None = None
    port: int | None = None


class McpFirewallReq(BaseModel):
    enable: bool = True
    port: int | None = None


class StorageDedupReq(BaseModel):
    scope: str = "uploads"  # uploads | outputs | all
    dry_run: bool = False


_HW_LOCK = threading.Lock()
_CPU_LAST: dict[str, tuple[int, int, int]] = {}
_GPU_LIVE_CACHE: dict[int, tuple[float, dict[str, Any]]] = {}
_LAST_RUN: dict[str, Any] = {}


def _cpu_percent() -> float:
    """Samples host CPU utilization via psutil or Windows GetSystemTimes delta."""
    try:
        import psutil  # type: ignore
        return round(float(psutil.cpu_percent(interval=None)), 1)
    except Exception:
        pass
    if os.name != "nt":
        return 0.0
    try:
        import ctypes
        from ctypes import wintypes

        class _FILETIME(ctypes.Structure):
            _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]

        idle, kern, user = _FILETIME(), _FILETIME(), _FILETIME()
        if ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kern), ctypes.byref(user)):
            i = (idle.dwHighDateTime << 32) | idle.dwLowDateTime
            k = (kern.dwHighDateTime << 32) | kern.dwLowDateTime
            u = (user.dwHighDateTime << 32) | user.dwLowDateTime
            with _HW_LOCK:
                prev = _CPU_LAST.get("v")
                _CPU_LAST["v"] = (i, k, u)
            if prev:
                total = (k - prev[1]) + (u - prev[2])
                if total > 0:
                    return round(max(0.0, min(100.0, (total - (i - prev[0])) * 100.0 / total)), 1)
    except Exception:
        pass
    return 0.0


def _gpu_live(device: int = 0) -> dict[str, Any]:
    """Queries live GPU utilization/VRAM/temperature with a 1-second per-device cache."""
    dev = max(0, int(device or 0))
    now = time.monotonic()
    with _HW_LOCK:
        cached = _GPU_LIVE_CACHE.get(dev)
        if cached and (now - cached[0]) < 1.0:
            return dict(cached[1])
    out: dict[str, Any] = {
        "ok": False,
        "device": dev,
        "util": None,
        "mem_used_gb": None,
        "mem_total_gb": None,
        "temp": None,
        "power": None,
        "power_limit": None,
    }
    smi = _find_nvidia_smi()
    if smi:
        try:
            proc = subprocess.run(
                [
                    smi,
                    "-i",
                    str(dev),
                    "--query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw,power.limit",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=4,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            lines = (proc.stdout or "").strip().splitlines()
            parts = [x.strip() for x in lines[0].split(",")] if lines else []
            if len(parts) >= 4:
                def _num(v: str) -> float | None:
                    try:
                        val = float(v)
                        return round(val, 1) if math.isfinite(val) else None
                    except Exception:
                        return None

                u_mib = _num(parts[1])
                t_mib = _num(parts[2])
                out.update({
                    "ok": True,
                    "util": _num(parts[0]),
                    "mem_used_gb": round(u_mib / 1024.0, 2) if u_mib is not None else None,
                    "mem_total_gb": round(t_mib / 1024.0, 1) if t_mib is not None else None,
                    "temp": _num(parts[3]),
                    "power": _num(parts[4]) if len(parts) > 4 else None,
                    "power_limit": _num(parts[5]) if len(parts) > 5 else None,
                })
        except Exception:
            pass
    with _HW_LOCK:
        _GPU_LIVE_CACHE[dev] = (now, dict(out))
    return out


def _record_last_run(
    kind: str,
    *,
    checkpoint: str = "",
    lora: str = "",
    size: str = "",
    frames: int = 0,
    duration: float = 0.0,
    quant: str = "",
    shots: int = 1,
    name: str = "",
) -> None:
    rec = {
        "kind": kind,
        "checkpoint": Path(checkpoint).stem if checkpoint else "",
        "lora": Path(lora).stem if lora and lora not in ("auto", "none") else "",
        "size": size,
        "frames": int(frames or 0),
        "duration": round(float(duration or 0.0), 1),
        "quant": quant,
        "shots": max(1, int(shots or 1)),
        "name": name,
        "at": datetime.datetime.now().strftime("%H:%M:%S"),
    }
    with _HW_LOCK:
        _LAST_RUN.clear()
        _LAST_RUN.update(rec)


def _load_last_run_from_meta() -> dict[str, Any]:
    newest_t = 0.0
    newest_p: Path | None = None
    for sub in ("swaps", "videos", "images", "upscales"):
        sub_dir = OUTPUT_DIR / sub
        if not sub_dir.is_dir():
            continue
        for mp in sub_dir.glob("*.meta.json"):
            try:
                mt = float(mp.stat().st_mtime)
                if mt > newest_t:
                    newest_t = mt
                    newest_p = mp
            except OSError:
                continue
    if newest_p is None:
        return {}
    try:
        obj = json.loads(_read_text_with_fallback(newest_p))
    except Exception:
        return {}
    if not isinstance(obj, dict):
        return {}
    dur = float(obj.get("duration") or obj.get("seconds") or 0.0)
    frames = int(obj.get("frames") or (round(dur * 24) if dur > 0 else 0))
    return {
        "kind": str(obj.get("kind") or ""),
        "checkpoint": Path(str(obj.get("checkpoint") or "")).stem if obj.get("checkpoint") else "",
        "lora": Path(str(obj.get("lora") or "")).stem if obj.get("lora") not in (None, "", "auto", "none") else "",
        "size": str(obj.get("size") or ""),
        "frames": frames,
        "duration": round(dur, 1),
        "shots": max(1, int(obj.get("shots_count") or 1)),
        "name": newest_p.stem.replace(".meta", ""),
        "at": str(obj.get("created_at") or "")[-8:],
    }


def _run_fingerprint(cfg: dict[str, Any]) -> dict[str, Any]:
    with _HW_LOCK:
        if not _LAST_RUN:
            loaded = _load_last_run_from_meta()
            if loaded:
                _LAST_RUN.update(loaded)
        info = dict(_LAST_RUN)
    with _DOCTOR_CACHE_LOCK:
        doc_ver = str((_DOCTOR_CACHE.get("data") or {}).get("tela_version") or "").strip()
    bits: list[str] = []
    if doc_ver:
        bits.append(f"tela {doc_ver}")
    tq = str(cfg.get("text_quant") or "").upper()
    if tq and tq != "AUTO":
        bits.append(f"text={tq}")
    if info.get("lora"):
        bits.append(str(info["lora"])[:18])
    if info.get("size"):
        bits.append(str(info["size"]))
    if info.get("frames"):
        bits.append(f"{info['frames']}帧")
    shots_n = int(info.get("shots") or 1)
    if shots_n > 1:
        bits.append(f"{shots_n}镜")
    detail = " · ".join(x for x in (info.get("checkpoint"), info.get("name"), info.get("at")) if x)
    return {
        "text": " · ".join(bits) if bits else "就绪",
        "detail": detail,
        "has_run": bool(info),
    }


# ==============================================================================
# Core Routes: Status, Hardware Telemetry, Tasks, Logs, Recipes, Settings
# ==============================================================================
@app.get("/", response_class=HTMLResponse)
def index_page() -> FileResponse:
    return FileResponse(STUDIO_DIR / "static" / "index.html")


@app.get("/api/hw")
def api_hw() -> dict[str, Any]:
    """Lightweight 3-second telemetry endpoint for the top hardware & run-fingerprint strip."""
    cfg = load_config()
    dev = get_active_gpu_device(cfg)
    gpu = _gpu_live(device=dev)
    cpu_pct = _cpu_percent()
    mem = get_host_memory_info()
    ram_tot = float(mem.get("ram_total_gb") or 0.0)
    ram_avail = float(mem.get("ram_avail_gb") or 0.0)
    ram_used = round(max(0.0, ram_tot - ram_avail), 1)
    ram_pct = round(ram_used * 100.0 / ram_tot, 1) if ram_tot > 0 else 0.0
    return {
        "ok": True,
        "gpu": gpu,
        "cpu": {"pct": cpu_pct},
        "ram": {"used_gb": ram_used, "total_gb": ram_tot, "pct": ram_pct},
        "task": {
            "running": bool(TASKS.running),
            "title": TASKS.title or "",
            "progress": TASKS.progress_text or "",
        },
        "run": _run_fingerprint(cfg),
    }


def detect_shot_cuts(video_path: Path, ffmpeg: str, threshold: float = 0.30) -> list[float]:
    """Detects hard scene cuts using FFmpeg scene-change filter; avoids flash false positives."""
    if not ffmpeg or not video_path.is_file():
        return []
    th = max(0.05, min(0.95, float(threshold or 0.30)))
    try:
        proc = subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-nostats",
                "-i",
                str(video_path),
                "-vf",
                f"select='gt(scene,{th:g})',showinfo",
                "-an",
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        txt = (proc.stderr or "") + "\n" + (proc.stdout or "")
    except Exception:
        return []
    hits = [float(m.group(1)) for m in re.finditer(r"pts_time:\s*([0-9.]+)", txt)]
    cuts: list[float] = []
    for t in sorted(hits):
        if t <= 0.05:
            continue
        if not cuts or (t - cuts[-1]) > 0.30:
            cuts.append(round(t, 3))
    return cuts


def plan_shot_segments(duration: float, cuts: list[float], fps: float = 24.0) -> list[dict[str, Any]]:
    """Splits a video duration along cut points, merges <22f tails, and snaps each shot to 17k+5."""
    dur = float(duration or 0.0)
    if dur <= 0:
        return []
    fps_val = float(fps or 24.0)
    bounds = sorted({0.0, *[c for c in cuts if 0.05 < float(c) < dur - 0.05], dur})
    merged: list[list[float]] = [[bounds[i], bounds[i + 1]] for i in range(len(bounds) - 1)]
    changed = True
    while changed and len(merged) > 1:
        changed = False
        for idx in range(len(merged) - 1, -1, -1):
            span = merged[idx][1] - merged[idx][0]
            if int(round(span * fps_val)) >= 22:
                continue
            if idx > 0:
                merged[idx - 1][1] = merged[idx][1]
            else:
                merged[idx + 1][0] = merged[idx][0]
            merged.pop(idx)
            changed = True
            break

    out: list[dict[str, Any]] = []
    for idx, (st_s, en_s) in enumerate(merged, 1):
        avail_f = max(5, int(round((en_s - st_s) * fps_val)))
        floor_f = 17 * max(1, (avail_f - 5) // 17) + 5 if avail_f > 5 else 5
        ceil_f = 17 * max(1, -(-(avail_f - 5) // 17)) + 5
        target_f = floor_f if abs(floor_f - avail_f) <= abs(ceil_f - avail_f) else ceil_f
        out.append({
            "index": idx,
            "start_sec": round(st_s, 2),
            "end_sec": round(en_s, 2),
            "duration": round(en_s - st_s, 2),
            "target_frames": int(target_f),
            "avail_frames": int(avail_f),
        })
    return out


@app.post("/api/video/detect-cuts")
def api_video_detect_cuts(req: DetectCutsReq) -> dict[str, Any]:
    if not req.video_path.strip():
        raise HTTPException(status_code=400, detail="请先上传或选择视频文件")
    vpath = _ensure_upload_path(req.video_path)
    ffmpeg = find_tool("ffmpeg")
    if not ffmpeg:
        raise HTTPException(status_code=400, detail="识别视频切镜需要 FFmpeg，请先在『模型管家』配置完整版 FFmpeg。")
    meta = probe_media_file(vpath)
    dur = float(meta.get("duration") or 0.0)
    fps = float(meta.get("fps") or 24.0) or 24.0
    if dur <= 0:
        raise HTTPException(status_code=400, detail="无法读取视频时长，请检查视频文件完整性。")
    cuts = detect_shot_cuts(vpath, ffmpeg, threshold=req.threshold)
    segments = plan_shot_segments(dur, cuts, fps=fps)
    return {
        "ok": True,
        "duration": round(dur, 2),
        "fps": round(fps, 2),
        "cuts": cuts,
        "segments": segments,
    }


@app.get("/api/status")
def api_status() -> dict[str, Any]:
    cfg = load_config()
    models_path = Path(cfg["models_dir"]) if cfg.get("models_dir") else None
    cuda_info = check_cuda_runtime_details()
    gpus = enumerate_nvidia_gpus()
    active_dev = get_active_gpu_device(cfg, gpus=gpus)
    drv_info = inspect_nvidia_driver(device=active_dev)
    ffmpeg_caps = probe_ffmpeg_capabilities()
    ffmpeg_path = ffmpeg_caps["ffmpeg_path"]
    ffprobe_path = ffmpeg_caps["ffprobe_path"]
    doctor = run_tela_doctor(cfg.get("models_dir", ""), device=active_dev)
    scan = scan_models_directory(
        models_path,
        gpu_cc=doctor.get("gpu_cc", 0),
        extra_roots=_fallback_model_roots(cfg, doctor),
        tela_version=str(doctor.get("tela_version") or ""),
    )
    extra_roots_summary: list[dict[str, Any]] = []
    for ep in cfg.get("extra_models_dirs") or []:
        ep_p = Path(ep)
        if ep_p.is_dir():
            sub_scan = scan_models_directory(
                ep_p,
                gpu_cc=doctor.get("gpu_cc", 0),
                tela_version=str(doctor.get("tela_version") or ""),
            )
            extra_roots_summary.append({
                "path": ep,
                "exists": True,
                "installed_count": sum(bool(item["installed"]) for item in sub_scan["catalog"]),
                "checkpoint_count": len(sub_scan["available_dit"]),
            })
        else:
            extra_roots_summary.append({
                "path": ep,
                "exists": False,
                "installed_count": 0,
                "checkpoint_count": 0,
            })
    scan["extra_roots_summary"] = extra_roots_summary
    if models_path:
        for item in scan["catalog"]:
            if item["installed"]:
                continue
            temp = models_path / "_studio_dl_tmp"
            item["has_download_cache"] = (
                bool(item.get("hf_path") and (temp / item["hf_path"]).is_file())
                or bool(item.get("ms_path") and (temp / "modelscope" / item["id"] / item["ms_path"]).is_file())
            )
    # Never leak API key plaintext unnecessarily while indicating configured status
    safe_cfg = dict(cfg)
    safe_cfg["gpu_device"] = active_dev
    safe_cfg["has_llm_key"] = bool((cfg.get("llm_api_key") or "").strip())
    safe_cfg["llm_api_key"] = ""
    safe_cfg["mcp_lan_token"] = ""
    return {
        "version": STUDIO_VERSION,
        "config": safe_cfg,
        "llm_enabled": _llm_configured(cfg),
        "video_size_map": VIDEO_SIZE_MAP,
        "image_size_map": {f"{a}|{m}": sz for (a, m), sz in IMAGE_SIZE_MAP.items()},
        "env": {
            "root_dir": str(ROOT_DIR),
            "ram_total_gb": doctor["ram_total_gb"],
            "ram_avail_gb": doctor["ram_avail_gb"],
            "commit_total_gb": doctor["commit_total_gb"],
            "commit_avail_gb": doctor["commit_avail_gb"],
            "pagefile_gb": doctor["pagefile_gb"],
            "tela_exe_ok": TELA_EXE.is_file(),
            "tela_path": str(TELA_EXE),
            "cublas_ok": cuda_info["ok"],
            "cuda_toolkit": cuda_info.get("toolkit", "cu12"),
            "cuda_missing_dlls": cuda_info["missing_dlls"],
            "driver": drv_info,
            "gpus": gpus,
            "active_gpu_device": active_dev,
            "cuda_visible_devices": os.environ.get("CUDA_VISIBLE_DEVICES", "").strip(),
            "ffmpeg_ok": bool(ffmpeg_caps["ok"]),
            "ffmpeg_path": ffmpeg_path,
            "ffprobe_path": ffprobe_path,
            "ffmpeg_version": ffmpeg_caps["version"],
            "ffmpeg_full_build": ffmpeg_caps["is_full_build"],
            "ffmpeg_in_path": ffmpeg_caps["in_user_path"],
            "ffmpeg_needs_upgrade": ffmpeg_caps["needs_upgrade"],
            "ffmpeg_has_libx264": ffmpeg_caps["has_libx264"],
            "doctor": doctor,
            "vram_presets": compute_vram_budget_presets(
                float(doctor.get("vram_total_gb") or 0.0),
                float(doctor.get("vram_free_gb") or 0.0),
                tela_version=str(doctor.get("tela_version") or ""),
            ),
            "drives": list_windows_drives(),
        },
        "models": scan,
        "update": _build_update_local_meta(cfg, doctor),
        "queue": QUEUE_CTRL.snapshot(),
        "mcp": _build_mcp_status(cfg),
        "task": {
            "running": TASKS.running,
            "task_type": TASKS.task_type,
            "title": TASKS.title,
            "progress_text": TASKS.progress_text,
            "elapsed_sec": TASKS.elapsed_sec,
            "elapsed_text": fmt_elapsed(TASKS.elapsed_sec) if TASKS.elapsed_sec else "",
            "last_error": TASKS.last_error,
            "last_result": TASKS.last_result,
            "download_items": TASKS.download_snapshot(),
        },
    }


@app.post("/api/preview-cmd")
def api_preview_cmd(req: PreviewCmdReq) -> dict[str, Any]:
    """Single source of truth preview + L0-L6 conflict & anti-WDDM VRAM diagnostics."""
    cfg = load_config()
    models_dir = cfg.get("models_dir", "")
    doc = run_tela_doctor(models_dir) if req.fresh else get_cached_doctor(models_dir, max_age=8.0)
    return _preview_render_plan(req, cfg, doc)


def _preview_render_plan(req: PreviewCmdReq, cfg: dict[str, Any], doc: dict[str, Any]) -> dict[str, Any]:
    raw = dict(req.params or {})
    task_kind = (req.task or "video").strip().lower()
    if task_kind == "video":
        raw.setdefault("prompt", "")
        vreq = VideoGenReq(**{k: v for k, v in raw.items() if k in VideoGenReq.model_fields})
        plan = compile_video_plan(vreq, cfg, doc, is_preview=True)
    elif task_kind == "swap":
        if not str(raw.get("role_image") or "").strip() and not (raw.get("refmods") or []):
            raw["role_image"] = "<role_image>"
        raw.setdefault("guide_video", "<guide_video>")
        clip_dur = float(raw.pop("clip_duration", 0.0) or 0.0)
        sreq = SwapGenReq(**{k: v for k, v in raw.items() if k in SwapGenReq.model_fields})
        plan = compile_swap_plan(sreq, cfg, doc, clip_dur=clip_dur, is_preview=True)
    elif task_kind == "upscale":
        ureq = UpscaleReq(**{k: v for k, v in raw.items() if k in UpscaleReq.model_fields})
        plan = compile_upscale_plan(ureq, cfg, doc, is_preview=True)
    else:
        raw.setdefault("prompt", "")
        ireq = ImageGenReq(**{k: v for k, v in raw.items() if k in ImageGenReq.model_fields})
        plan = compile_image_plan(ireq, cfg, doc, is_preview=True)
    plan.pop("cmd", None)
    plan.pop("post_upscale_cmd", None)
    plan.pop("stage2_tmp_path", None)
    plan["readiness"] = _plan_readiness(plan, task_kind)
    return plan


@app.get("/api/task")
def api_task_state() -> dict[str, Any]:
    return {
        "running": TASKS.running,
        "task_type": TASKS.task_type,
        "title": TASKS.title,
        "progress_text": TASKS.progress_text,
        "elapsed_sec": TASKS.elapsed_sec,
        "elapsed_text": fmt_elapsed(TASKS.elapsed_sec) if TASKS.elapsed_sec else "",
        "last_error": TASKS.last_error,
        "last_result": TASKS.last_result,
        "download_items": TASKS.download_snapshot(),
        "queue": QUEUE_CTRL.snapshot(),
    }


@app.post("/api/task/cancel")
def api_task_cancel() -> dict[str, Any]:
    TASKS.cancel()
    return {"ok": True}


@app.get("/api/logs/full")
def api_logs_full() -> dict[str, Any]:
    with TASKS.lock:
        lines = list(TASKS.history)
    return {"lines": lines, "log_file": str(DEBUG_LOG_FILE)}


@app.get("/api/logs/stream")
async def api_logs_stream() -> StreamingResponse:
    q: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=500)
    with TASKS.lock:
        hist_slice = list(TASKS.history)[-450:]
        hud_lines_snap = list(TASKS.hud_lines)
        hud_status_snap = TASKS.hud_status
    # Replay only the latest 450 log lines so live HUD frames/status are never evicted by queue.Full
    for old_line in hist_slice:
        try:
            q.put_nowait({"line": old_line})
        except queue.Full:
            break
    if hud_lines_snap:
        try:
            q.put_nowait({"hud_lines": hud_lines_snap})
        except queue.Full:
            pass
    if hud_status_snap:
        try:
            q.put_nowait({"hud_status": hud_status_snap})
        except queue.Full:
            pass
    TASKS.subscribers.append(q)

    async def event_gen():
        try:
            while True:
                try:
                    ev = q.get_nowait()
                    yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
                except queue.Empty:
                    yield ": ping\n\n"
                    await asyncio.sleep(0.15)
        finally:
            if q in TASKS.subscribers:
                TASKS.subscribers.remove(q)

    return StreamingResponse(event_gen(), media_type="text/event-stream")


@app.get("/api/prompts")
def api_list_prompts(kind: str = "") -> dict[str, Any]:
    return list_prompts_payload(kind)


@app.post("/api/prompts/temp")
def api_record_temp_prompt(req: PromptItemReq) -> dict[str, Any]:
    item = record_session_prompt(req.kind, req.text)
    payload = list_prompts_payload()
    return {"ok": True, "item": item, **payload}


@app.delete("/api/prompts/temp/{prompt_id}")
def api_delete_temp_prompt(prompt_id: str) -> dict[str, Any]:
    with _SESSION_PROMPTS_LOCK:
        _SESSION_PROMPTS[:] = [p for p in _SESSION_PROMPTS if p.get("id") != prompt_id]
    return {"ok": True, **list_prompts_payload()}


@app.post("/api/prompts/saved")
def api_save_prompt(req: PromptItemReq) -> dict[str, Any]:
    kind = (req.kind or "").strip().lower()
    text = (req.text or "").strip()
    if kind not in _VALID_PROMPT_KINDS:
        raise HTTPException(status_code=400, detail="无效的提示词类型")
    if not text:
        raise HTTPException(status_code=400, detail="请先输入提示词内容")
    saved = load_saved_prompts()
    now_str = datetime.datetime.now().strftime("%m-%d %H:%M")
    existing = next((p for p in saved if p["kind"] == kind and p["text"] == text), None)
    if existing:
        if req.title.strip():
            existing["title"] = req.title.strip()[:48]
        existing["saved_at"] = now_str
        saved = [existing] + [p for p in saved if p["id"] != existing["id"]]
        entry = existing
    else:
        entry = {
            "id": f"prm_{int(time.time() * 1000)}_{uuid.uuid4().hex[:4]}",
            "kind": kind,
            "title": (req.title or "").strip()[:48] or _prompt_short_title(text),
            "text": text,
            "saved_at": now_str,
        }
        saved.insert(0, entry)
    save_saved_prompts(saved)
    return {"ok": True, "item": entry, **list_prompts_payload()}


@app.delete("/api/prompts/saved/{prompt_id}")
def api_delete_saved_prompt(prompt_id: str) -> dict[str, Any]:
    saved = [p for p in load_saved_prompts() if p.get("id") != prompt_id]
    save_saved_prompts(saved)
    return {"ok": True, **list_prompts_payload()}


@app.get("/api/recipes")
def api_list_recipes() -> dict[str, Any]:
    return {"recipes": BUILTIN_RECIPES + load_user_recipes()}


@app.post("/api/recipes")
def api_save_recipe(req: SaveRecipeReq) -> dict[str, Any]:
    name = req.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="请填写配方名称")
    knots_raw = str(req.params.get("knots") or "").strip()
    if knots_raw:
        try:
            req.params["knots"] = validate_knots_csv(knots_raw)
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    user_list = load_user_recipes()
    rid = req.id.strip() or f"custom_{int(time.time() * 1000)}"
    if any(b["id"] == rid for b in BUILTIN_RECIPES):
        rid = f"custom_{int(time.time() * 1000)}"
    entry = {
        "id": rid,
        "name": name,
        "builtin": False,
        "badge": req.badge.strip() or "已保存配方",
        "source": req.source or "custom",
        "desc": req.desc.strip() or "用户自定义/工作流导入采样配方",
        "saved_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "params": req.params,
    }
    user_list = [r for r in user_list if r.get("id") != rid]
    user_list.insert(0, entry)
    save_user_recipes(user_list)
    return {"ok": True, "recipe": entry, "recipes": BUILTIN_RECIPES + user_list}


@app.delete("/api/recipes/{recipe_id}")
def api_delete_recipe(recipe_id: str) -> dict[str, Any]:
    if any(b["id"] == recipe_id for b in BUILTIN_RECIPES):
        raise HTTPException(status_code=400, detail="内置官方配方不可删除")
    user_list = load_user_recipes()
    new_list = [r for r in user_list if r.get("id") != recipe_id]
    save_user_recipes(new_list)
    return {"ok": True, "recipes": BUILTIN_RECIPES + new_list}


@app.post("/api/recipes/parse-comfy")
def api_parse_comfy_recipe(req: ComfyParseReq) -> dict[str, Any]:
    cfg = load_config()
    doc = run_tela_doctor(cfg.get("models_dir", ""))
    return _parse_comfy_workflow_json(req.raw_json, cfg.get("models_dir", ""), gpu_cc=doc.get("gpu_cc", 0))


@app.post("/api/pick-folder")
def api_pick_folder(request: Request) -> dict[str, str]:
    if os.name != "nt":
        title = message("请选择文件夹", request_language(request.headers.get("accept-language", "")))
        for cmd in (
            ["zenity", "--file-selection", "--directory", f"--title={title}"],
            ["kdialog", "--getexistingdirectory", str(Path.home()), f"--title={title}"],
        ):
            if not shutil.which(cmd[0]):
                continue
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
                if proc.returncode == 0:
                    return {"path": (proc.stdout or "").strip()}
            except (OSError, subprocess.TimeoutExpired):
                continue
        return {"path": ""}
    title = message("请选择文件夹", request_language(request.headers.get("accept-language", ""))).replace("'", "''")
    ps_script = (
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
        "Add-Type -AssemblyName System.Windows.Forms; "
        "$f = New-Object System.Windows.Forms.FolderBrowserDialog; "
        f"$f.Description = '{title}'; "
        "$f.ShowNewFolderButton = $true; "
        "if ($f.ShowDialog() -eq 'OK') { [Console]::Out.Write($f.SelectedPath) }"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Sta", "-Command", ps_script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        return {"path": (proc.stdout or "").strip()}
    except Exception:
        return {"path": ""}


def _resolve_comfy_models_dir(raw_path: str) -> Path:
    p = Path(raw_path.strip().strip('"'))
    if (p / "diffusion_models").is_dir() or (p / "vae").is_dir() or p.name.lower() == "models":
        return p
    if (p / "models").is_dir():
        return p / "models"
    if (p / "ComfyUI" / "models").is_dir():
        return p / "ComfyUI" / "models"
    return p


@app.post("/api/scan-model-directory")
def api_scan_model_directory(req: ComfySetupReq) -> dict[str, Any]:
    if not req.path.strip().strip('"').strip():
        raise HTTPException(status_code=400, detail="请先选择或输入模型目录路径")
    models_dir = _resolve_comfy_models_dir(req.path)
    if not models_dir.is_dir():
        raise HTTPException(status_code=400, detail=f"找不到目录：{models_dir}")
    cfg = load_config()
    doc = get_cached_doctor(cfg.get("models_dir", ""))
    scan = scan_models_directory(
        models_dir,
        gpu_cc=doc.get("gpu_cc", 0),
        tela_version=str(doc.get("tela_version") or ""),
    )
    return {
        "models_dir": str(models_dir),
        "installed_count": sum(bool(item["installed"]) for item in scan["catalog"]),
        "checkpoint_count": len(scan["available_dit"]),
    }


@app.post("/api/setup-comfyui")
def api_setup_comfyui(req: ComfySetupReq) -> dict[str, Any]:
    if not req.path.strip():
        raise HTTPException(status_code=400, detail="请先选择或输入 ComfyUI 目录路径")
    models_dir = _resolve_comfy_models_dir(req.path)
    if not models_dir.is_dir():
        raise HTTPException(status_code=400, detail=f"找不到目录：{models_dir}")

    for sub in ("diffusion_models", "text_encoders", "vae", "loras"):
        (models_dir / sub).mkdir(parents=True, exist_ok=True)

    # Read-only ComfyUI scan (#16): do NOT mutate ComfyUI folders with hardlinks; pass nested paths directly to tela.
    set_persistent_env_models(str(models_dir))
    cfg = load_config()
    cfg["onboarding_done"] = True
    cfg["user_mode"] = "comfyui"
    cfg["models_dir"] = str(models_dir)
    save_config(cfg)
    inject_nvidia_cuda_paths()
    doc = run_tela_doctor(str(models_dir))

    return {
        "ok": True,
        "models_dir": str(models_dir),
        "linked_count": 0,
        "linked_files": [],
        "scan": scan_models_directory(
            models_dir,
            gpu_cc=doc.get("gpu_cc", 0),
            tela_version=str(doc.get("tela_version") or ""),
        ),
    }


@app.post("/api/setup-newbie")
def api_setup_newbie(req: NewbieSetupReq) -> dict[str, Any]:
    raw = req.path.strip().strip('"')
    if not raw:
        raise HTTPException(status_code=400, detail="请选择模型存放文件夹路径")
    models_dir = Path(raw)
    try:
        for sub in ("diffusion_models", "text_encoders", "vae", "loras"):
            (models_dir / sub).mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise HTTPException(status_code=400, detail=f"无法创建目录 {models_dir}：{exc}") from exc

    set_persistent_env_models(str(models_dir))
    cfg = load_config()
    cfg["onboarding_done"] = True
    cfg["user_mode"] = "newbie"
    cfg["models_dir"] = str(models_dir)
    save_config(cfg)
    doc = run_tela_doctor(str(models_dir))
    return {
        "ok": True,
        "models_dir": str(models_dir),
        "scan": scan_models_directory(
            models_dir,
            gpu_cc=doc.get("gpu_cc", 0),
            tela_version=str(doc.get("tela_version") or ""),
        ),
    }


@app.post("/api/settings")
def api_save_settings(req: SettingsReq) -> dict[str, Any]:
    cfg = load_config()
    if req.models_dir is not None and req.models_dir.strip():
        mdir = _resolve_comfy_models_dir(req.models_dir)
        prev_mdir = str(cfg.get("models_dir") or "").strip()
        if str(mdir) != prev_mdir or not mdir.is_dir():
            try:
                for sub in ("diffusion_models", "text_encoders", "vae", "loras", "refmods"):
                    (mdir / sub).mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise HTTPException(status_code=400, detail=f"无法创建或访问模型目录 {mdir}：{exc}") from exc
        set_persistent_env_models(str(mdir))
        cfg["models_dir"] = str(mdir)
    if req.gpu_device is not None:
        cfg["gpu_device"] = max(0, int(req.gpu_device))
        _invalidate_gpu_caches()
    if req.vram_policy is not None:
        raw_pol = str(req.vram_policy).strip().lower()
        if raw_pol not in ("auto", "quality", "speed", "low_vram"):
            raise HTTPException(status_code=400, detail="无效的显存策略 (vram_policy)")
        cfg["vram_policy"] = raw_pol
    if req.vram_budget_mode is not None:
        raw_bm = str(req.vram_budget_mode).strip().lower()
        if raw_bm not in ("recommended", "low", "high", "custom"):
            raise HTTPException(status_code=400, detail="无效的显存预算档位 (vram_budget_mode)")
        cfg["vram_budget_mode"] = raw_bm
    if req.vram_budget_custom_gb is not None:
        try:
            cus_v = float(req.vram_budget_custom_gb)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="自定义显存上限必须是有效数字") from exc
        if not math.isfinite(cus_v) or cus_v < 0:
            raise HTTPException(status_code=400, detail="自定义显存上限不能为负数或无穷大")
        if cus_v > 0:
            cfg["vram_budget_custom_gb"] = round(cus_v, 1)
    if cfg.get("vram_budget_mode") == "custom":
        cus_saved = float(cfg.get("vram_budget_custom_gb") or 0.0)
        doc_lim = get_cached_doctor(cfg.get("models_dir", ""), max_age=30.0, device=cfg.get("gpu_device"))
        vram_tot_lim = float(doc_lim.get("vram_total_gb") or 0.0)
        presets = compute_vram_budget_presets(
            vram_tot_lim,
            float(doc_lim.get("vram_free_gb") or 0.0),
            tela_version=str(doc_lim.get("tela_version") or ""),
        )
        min_g = float(presets["min_custom_gb"])
        max_g = float(presets["max_custom_gb"]) if vram_tot_lim > 0 else 96.0
        if cus_saved < min_g or (max_g > 0 and cus_saved > max_g):
            if req.vram_budget_custom_gb is not None or req.vram_budget_mode is not None:
                # User is actively editing the budget -> surface a hard validation error.
                raise HTTPException(
                    status_code=400,
                    detail=f"自定义显存上限必须在 {min_g:g} ~ {max_g:g} GB 之间（当前为 {cus_saved:g} GB）。",
                )
            # Unrelated save (e.g. GPU switch): clamp the stale budget into the new
            # GPU's bounds instead of blocking the whole settings save with HTTP 400.
            cfg["vram_budget_custom_gb"] = round(max(min_g, min(max_g, cus_saved)), 1)
    if req.ram_budget_mode is not None:
        raw_rm = str(req.ram_budget_mode).strip().lower()
        if raw_rm not in ("auto", "custom"):
            raise HTTPException(status_code=400, detail="无效的系统内存预算模式 (ram_budget_mode)")
        cfg["ram_budget_mode"] = raw_rm
    if req.ram_budget_custom_gb is not None:
        try:
            cus_r = float(req.ram_budget_custom_gb)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="自定义系统内存上限必须是有效数字") from exc
        if not math.isfinite(cus_r) or cus_r < 0:
            raise HTTPException(status_code=400, detail="自定义系统内存上限不能为负数或无穷大")
        if cus_r > 0:
            cfg["ram_budget_custom_gb"] = round(cus_r, 1)
    if cfg.get("ram_budget_mode") == "custom":
        ram_saved = float(cfg.get("ram_budget_custom_gb") or 0.0)
        host_mem = get_host_memory_info()
        ram_tot = float(host_mem.get("ram_total_gb") or 0.0)
        max_r = max(128.0, round(ram_tot * 2.0, 1)) if ram_tot > 0 else 1024.0
        if ram_saved < 4.0 or ram_saved > max_r:
            if req.ram_budget_custom_gb is not None or req.ram_budget_mode is not None:
                # User is actively editing the RAM budget -> surface a hard validation error.
                raise HTTPException(
                    status_code=400,
                    detail=f"自定义系统内存上限必须在 4 ~ {max_r:g} GB 之间（当前为 {ram_saved:g} GB）。",
                )
            # Unrelated save (e.g. GPU switch): clamp the stale RAM budget into bounds
            # instead of blocking the whole settings save with HTTP 400.
            cfg["ram_budget_custom_gb"] = round(max(4.0, min(max_r, ram_saved)), 1)
    if req.spill_dir is not None:
        sdir = req.spill_dir.strip().strip('"')
        if sdir:
            sp = Path(sdir)
            try:
                sp.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise HTTPException(status_code=400, detail=f"无法创建内存溢出目录 {sp}：{exc}") from exc
        cfg["spill_dir"] = sdir
    if req.text_quant is not None:
        cfg["text_quant"] = _normalize_text_quant(req.text_quant)
        cfg["text_int4"] = cfg["text_quant"] == "int4"
    elif req.text_int4 is not None:
        cfg["text_int4"] = bool(req.text_int4)
        cfg["text_quant"] = "int4" if cfg["text_int4"] else "auto"
    if req.gpu_limit is not None:
        cfg["gpu_limit"] = _normalize_gpu_limit(req.gpu_limit)
    if req.comfyui_fallback is not None:
        cfg["comfyui_fallback"] = bool(req.comfyui_fallback)
        _invalidate_gpu_caches()
    if req.extra_models_dirs is not None:
        norm_extra_dirs: list[str] = []
        prim_key = _norm_model_dir_key(str(cfg.get("models_dir") or ""))
        seen_ed: set[str] = set()
        for raw_ed in req.extra_models_dirs:
            s_ed = str(raw_ed or "").strip().strip('"').strip()
            if not s_ed:
                continue
            ed_p = _resolve_comfy_models_dir(s_ed)
            if not ed_p.is_dir():
                raise HTTPException(status_code=400, detail=f"找不到附加模型目录：{ed_p}")
            ed_str = str(ed_p)
            ed_k = _norm_model_dir_key(ed_str)
            if ed_k == prim_key or ed_k in seen_ed:
                continue
            seen_ed.add(ed_k)
            norm_extra_dirs.append(ed_str)
        if norm_extra_dirs != (cfg.get("extra_models_dirs") or []):
            _invalidate_gpu_caches()
        cfg["extra_models_dirs"] = norm_extra_dirs
    if req.user_ui_mode in ("beginner", "pro"):
        cfg["user_ui_mode"] = req.user_ui_mode
    if req.llm_api_base is not None:
        cfg["llm_api_base"] = req.llm_api_base.strip()
    if req.clear_llm_key:
        cfg["llm_api_key"] = ""
    elif req.llm_api_key is not None and req.llm_api_key.strip():
        cfg["llm_api_key"] = req.llm_api_key.strip()
    if req.llm_model is not None:
        cfg["llm_model"] = req.llm_model.strip()
    if req.llm_auto_analyze is not None:
        cfg["llm_auto_analyze"] = bool(req.llm_auto_analyze)
    if req.auto_check_update is not None:
        cfg["auto_check_update"] = bool(req.auto_check_update)
    if req.update_mirror is not None:
        try:
            cfg["update_mirror"] = normalize_update_mirror(req.update_mirror)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    if req.skipped_update_version is not None:
        cfg["skipped_update_version"] = req.skipped_update_version.strip().lstrip("vV")[:32]
    if req.expert_override_default is not None:
        cfg["expert_override_default"] = bool(req.expert_override_default)
    mcp_touched = False
    if req.mcp_lan_port is not None:
        port_val = int(req.mcp_lan_port)
        if not (1024 <= port_val <= 65535):
            raise HTTPException(status_code=400, detail="端口号必须在 1024-65535 之间")
        if int(cfg.get("mcp_lan_port") or DEFAULT_MCP_PORT) != port_val:
            cfg["mcp_lan_port"] = port_val
            mcp_touched = True
    if req.mcp_lan_enabled is not None:
        want_mcp = bool(req.mcp_lan_enabled)
        if bool(cfg.get("mcp_lan_enabled")) != want_mcp:
            cfg["mcp_lan_enabled"] = want_mcp
            mcp_touched = True
    if cfg.get("mcp_lan_enabled") and not str(cfg.get("mcp_lan_token") or "").strip():
        cfg["mcp_lan_token"] = generate_mcp_token()
    save_config(cfg)
    mcp_res = _sync_mcp_server_from_config(cfg) if mcp_touched else _build_mcp_status(cfg)
    safe_cfg = dict(cfg)
    safe_cfg["has_llm_key"] = bool((cfg.get("llm_api_key") or "").strip())
    safe_cfg["llm_api_key"] = ""
    safe_cfg["mcp_lan_token"] = ""
    return {"ok": True, "config": safe_cfg, "mcp": mcp_res}


# ==============================================================================
# Tela Studio Self-Updater & Compatible Tela Engine Metadata (Plan A)
# ==============================================================================
def _build_update_local_meta(cfg: dict[str, Any], doctor: dict[str, Any] | None = None) -> dict[str, Any]:
    paths = get_update_paths(ROOT_DIR)
    cached = load_cached_check(ROOT_DIR, max_age_sec=0)
    last_res = read_last_result(ROOT_DIR)
    unseen_res = last_res if (last_res and not last_res.get("seen")) else None
    git_managed = is_git_repo(ROOT_DIR)
    supervised = os.environ.get("TELA_SUPERVISED") == "1"
    pending_apply = paths["pending_file"].is_file()
    local_tela = (doctor or {}).get("tela_version") if isinstance(doctor, dict) else get_tela_version()
    tela_exists = (doctor or {}).get("tela_exists") if isinstance(doctor, dict) else TELA_EXE.is_file()
    min_tela = (
        str(cached.get("min_tela_version") or RECOMMENDED_TELA_VERSION)
        if (cached and cached.get("update_available"))
        else RECOMMENDED_TELA_VERSION
    )
    best_tela = (
        str(cached.get("best_tela_version") or BEST_TELA_VERSION)
        if (cached and cached.get("update_available"))
        else BEST_TELA_VERSION
    )
    tela_compat = evaluate_tela_compatibility(
        str(local_tela or ""),
        bool(tela_exists),
        min_tela_version=min_tela,
        best_tela_version=best_tela,
    )
    return {
        "current_version": STUDIO_VERSION,
        "git_managed": git_managed,
        "supervised": supervised,
        "pending_apply": pending_apply,
        "auto_check_update": cfg.get("auto_check_update", True) is not False,
        "update_mirror": cfg.get("update_mirror", ""),
        "skipped_update_version": cfg.get("skipped_update_version", ""),
        "backups": list_backups(ROOT_DIR),
        "unseen_result": unseen_res,
        "tela_compat": tela_compat,
        "releases_url": GITHUB_RELEASES_URL,
        "tela_releases_url": TELA_RELEASES_URL,
    }


def _enrich_update_check_response(
    raw: dict[str, Any],
    cfg: dict[str, Any],
) -> dict[str, Any]:
    res = dict(raw)
    git_managed = is_git_repo(ROOT_DIR)
    supervised = os.environ.get("TELA_SUPERVISED") == "1"
    skipped_ver = str(cfg.get("skipped_update_version") or "").strip().lstrip("vV")
    latest_ver = str(res.get("latest_version") or "").strip().lstrip("vV")
    update_avail = bool(res.get("update_available"))
    has_sha = bool(res.get("has_verified_sha256"))
    has_asset = bool(res.get("asset_url"))

    local_tela = get_tela_version()
    tela_exists = TELA_EXE.is_file()
    min_tela = str(res.get("min_tela_version") or RECOMMENDED_TELA_VERSION)
    best_tela = str(res.get("best_tela_version") or BEST_TELA_VERSION)
    if not update_avail:
        min_tela = RECOMMENDED_TELA_VERSION
        best_tela = BEST_TELA_VERSION

    res["current_version"] = STUDIO_VERSION
    res["git_managed"] = git_managed
    res["supervised"] = supervised
    res["skipped"] = bool(update_avail and skipped_ver and latest_ver == skipped_ver)
    res["can_self_update"] = bool(update_avail and not git_managed and has_sha and has_asset)
    if update_avail and git_managed:
        res["block_reason"] = "检测到当前目录为 Git 仓库，请使用 git pull 更新，避免覆盖本地代码库。"
    elif update_avail and not has_asset:
        res["block_reason"] = "该版本未附带标准 Release 压缩包，请前往 GitHub Releases 手动下载。"
    elif update_avail and not has_sha:
        res["block_reason"] = "缺少官方 SHA-256 校验值，已拒绝自动覆盖，请前往 GitHub Releases 手动核对下载。"
    else:
        res["block_reason"] = ""
    res["pending_apply"] = get_update_paths(ROOT_DIR)["pending_file"].is_file()
    res["backups"] = list_backups(ROOT_DIR)
    res["tela_compat"] = evaluate_tela_compatibility(
        local_tela,
        tela_exists,
        min_tela_version=min_tela,
        best_tela_version=best_tela,
    )
    return res


@app.get("/api/update/status")
def api_update_status() -> dict[str, Any]:
    cfg = load_config()
    meta = _build_update_local_meta(cfg)
    cached = load_cached_check(ROOT_DIR, max_age_sec=0)
    if cached and cached.get("current_version") == STUDIO_VERSION:
        meta["last_check"] = _enrich_update_check_response(cached, cfg)
    else:
        meta["last_check"] = None
    return meta


@app.get("/api/update/check")
def api_update_check(force: bool = False) -> dict[str, Any]:
    cfg = load_config()
    mirror = str(cfg.get("update_mirror") or "")
    if not force:
        cached = load_cached_check(ROOT_DIR)
        if cached and cached.get("ok") and cached.get("current_version") == STUDIO_VERSION:
            return _enrich_update_check_response(cached, cfg)
    res = check_remote_release(
        current_version=STUDIO_VERSION,
        default_min_tela=RECOMMENDED_TELA_VERSION,
        default_best_tela=BEST_TELA_VERSION,
        mirror=mirror,
        timeout=8.0,
    )
    if res.get("ok"):
        save_cached_check(ROOT_DIR, res)
    return _enrich_update_check_response(res, cfg)


def _worker_prepare_studio_update(mirror_override: str | None) -> dict[str, Any]:
    if is_git_repo(ROOT_DIR):
        raise RuntimeError("检测到当前目录为 Git 仓库，请使用 git pull 更新，避免覆盖本地代码库。")

    cfg = load_config()
    mirror = normalize_update_mirror(
        mirror_override if mirror_override is not None else str(cfg.get("update_mirror") or "")
    )
    TASKS.log("→ 正在核对 GitHub 最新正式版元数据与官方 SHA-256 校验值...")
    info = check_remote_release(
        current_version=STUDIO_VERSION,
        default_min_tela=RECOMMENDED_TELA_VERSION,
        default_best_tela=BEST_TELA_VERSION,
        mirror=mirror,
        timeout=12.0,
    )
    if not info.get("ok"):
        raise RuntimeError(info.get("error") or "暂时无法连接 GitHub 获取更新信息。")
    if not info.get("update_available"):
        TASKS.log(f"✓ 当前已是最新版本 v{STUDIO_VERSION}，无需更新。")
        return {
            "kind": "update",
            "ready_to_restart": False,
            "already_latest": True,
            "from_version": STUDIO_VERSION,
            "to_version": info.get("latest_version") or STUDIO_VERSION,
        }
    if not info.get("asset_url") or not info.get("asset_name"):
        raise RuntimeError("最新版本缺少标准 Release 压缩包，请前往 GitHub 手动下载。")
    if not info.get("has_verified_sha256"):
        raise RuntimeError("缺少官方 SHA-256 校验值，已拒绝自动覆盖，请前往 GitHub Releases 手动核对下载。")

    latest_ver = str(info["latest_version"])
    expected_sha = str(info["expected_sha256"])
    paths = get_update_paths(ROOT_DIR)
    archive_path = paths["updates_dir"] / Path(str(info["asset_name"])).name

    download_release_archive(
        str(info["asset_url"]),
        archive_path,
        mirror=mirror,
        log_cb=TASKS.log,
        cancel_cb=lambda: TASKS.cancel_flag,
    )

    TASKS.log(f"→ 正在校验压缩包 SHA-256 与白名单路径安全 ({expected_sha[:12]}…)...")
    validate_update_archive(archive_path, expected_sha256=expected_sha, require_core_files=True)
    TASKS.log("  ✓ SHA-256 与白名单路径校验通过！")

    TASKS.log(f"→ 正在备份当前版本 v{STUDIO_VERSION}（不触碰配置文件、模型与输出作品）...")
    backup_zip = create_backup(ROOT_DIR, STUDIO_VERSION)
    TASKS.log(f"  ✓ 旧版备份已保存：{backup_zip.name}")

    TASKS.log("→ 正在安全解压到更新暂存区...")
    pending = stage_archive_for_apply(
        ROOT_DIR,
        archive_path,
        action="apply_update",
        from_version=STUDIO_VERSION,
        to_version=latest_ver,
        backup_zip=backup_zip,
        expected_sha256=expected_sha,
    )
    TASKS.log(f"✓ 更新包 v{latest_ver} 已校验并准备就绪，即将安全重启应用更新...")
    return {
        "kind": "update",
        "ready_to_restart": True,
        "from_version": STUDIO_VERSION,
        "to_version": latest_ver,
        "backup_name": backup_zip.name,
        "file_count": pending["file_count"],
        "requirements_changed": pending["requirements_changed"],
        "supervised": os.environ.get("TELA_SUPERVISED") == "1",
    }


@app.post("/api/update/prepare")
def api_update_prepare(req: UpdatePrepareReq | None = None) -> dict[str, Any]:
    if TASKS.running or QUEUE_CTRL.is_any_busy():
        raise HTTPException(status_code=409, detail="当前有任务正在运行，请等待完成后再更新。")
    if is_git_repo(ROOT_DIR):
        raise HTTPException(
            status_code=400,
            detail="检测到当前目录为 Git 仓库，请使用 git pull 更新，避免覆盖本地代码库。",
        )
    mirror_override = req.mirror if req is not None else None
    if mirror_override is not None:
        try:
            normalize_update_mirror(mirror_override)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    TASKS.start_task(
        "update",
        "下载并校验 Tela Studio 新版本",
        _worker_prepare_studio_update,
        mirror_override,
    )
    return {"ok": True}


@app.post("/api/update/rollback")
def api_update_rollback(req: UpdateRollbackReq) -> dict[str, Any]:
    if TASKS.running or QUEUE_CTRL.is_any_busy():
        raise HTTPException(status_code=409, detail="当前有任务正在运行，请等待完成后再回滚。")
    if is_git_repo(ROOT_DIR):
        raise HTTPException(
            status_code=400,
            detail="检测到当前目录为 Git 仓库，请直接使用 git 命令切换版本。",
        )
    raw_name = Path((req.backup_name or "").strip()).name
    if not raw_name or not BACKUP_NAME_RE.match(raw_name):
        raise HTTPException(status_code=400, detail="备份文件名无效。")
    paths = get_update_paths(ROOT_DIR)
    backup_path = (paths["backups_dir"] / raw_name).resolve()
    if not backup_path.is_file() or not backup_path.is_relative_to(paths["backups_dir"].resolve()):
        raise HTTPException(status_code=404, detail="找不到指定的历史版本备份。")

    m = BACKUP_NAME_RE.match(raw_name)
    target_ver = m.group(1) if m else "0.0.0"
    try:
        safety_backup = create_backup(ROOT_DIR, STUDIO_VERSION, protect={backup_path.name})
        pending = stage_archive_for_apply(
            ROOT_DIR,
            backup_path,
            action="rollback",
            from_version=STUDIO_VERSION,
            to_version=target_ver,
            backup_zip=safety_backup,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"准备回滚包失败：{exc}") from exc

    return {
        "ok": True,
        "ready_to_restart": True,
        "from_version": STUDIO_VERSION,
        "to_version": target_ver,
        "file_count": pending["file_count"],
        "supervised": os.environ.get("TELA_SUPERVISED") == "1",
    }


def _schedule_server_exit(exit_code: int, delay_sec: float = 0.35) -> None:
    global _EXIT_CODE_OVERRIDE
    _EXIT_CODE_OVERRIDE = int(exit_code)

    def _trigger() -> None:
        time.sleep(delay_sec)
        try:
            MCP_SERVER.stop()
        except Exception:
            pass
        srv = _UVICORN_SERVER
        if srv is not None:
            srv.should_exit = True
            time.sleep(5.0)
        try:
            sys.stdout.flush()
            sys.stderr.flush()
        except Exception:
            pass
        os._exit(int(exit_code))

    threading.Thread(target=_trigger, daemon=True).start()


@app.post("/api/update/restart")
def api_update_restart() -> dict[str, Any]:
    if TASKS.running or QUEUE_CTRL.is_any_busy() or QUEUE_CTRL.snapshot().get("pending_count", 0) > 0:
        raise HTTPException(status_code=409, detail="当前有任务正在运行，请等待完成后再重启应用更新。")
    paths = get_update_paths(ROOT_DIR)
    if not paths["pending_file"].is_file():
        raise HTTPException(status_code=400, detail="没有已校验就绪的待应用更新。")

    supervised = os.environ.get("TELA_SUPERVISED") == "1"
    if supervised:
        _schedule_server_exit(UPDATE_RESTART_EXIT_CODE, delay_sec=0.35)
        return {
            "ok": True,
            "restarting": True,
            "supervised": True,
            "message": "正在应用更新并重启 Tela Studio，页面将自动刷新...",
        }

    # Unsupervised launch (e.g. `python -m studio.app` directly): apply files safely right now, then stop.
    res = apply_pending_update(ROOT_DIR, skip_pip=False)
    if not res.get("ok"):
        raise HTTPException(status_code=500, detail=res.get("error") or "应用更新失败。")
    _schedule_server_exit(0, delay_sec=0.45)
    return {
        "ok": True,
        "restarting": False,
        "supervised": False,
        "applied": True,
        "to_version": res.get("to_version") or "",
        "message": "更新已安装完成，请重新启动 Tela Studio 后刷新页面。",
    }


@app.post("/api/update/skip")
def api_update_skip(req: UpdateSkipReq) -> dict[str, Any]:
    cfg = load_config()
    cfg["skipped_update_version"] = (req.version or "").strip().lstrip("vV")[:32]
    save_config(cfg)
    return {"ok": True, "skipped_update_version": cfg["skipped_update_version"]}


@app.post("/api/update/ack-result")
def api_update_ack_result() -> dict[str, Any]:
    mark_last_result_seen(ROOT_DIR)
    return {"ok": True}


# ==============================================================================
# Environment Auto-Fixers (Official CUDA 12 pip/PATH + Portable FFmpeg)
# ==============================================================================
def _local_ai_search_roots() -> list[Path]:
    roots: list[Path] = []
    for p in (
        os.environ.get("CONDA_PREFIX", ""),
        str(Path(sys.executable).resolve().parent),
        r"C:\AIGC",
        r"D:\AIGC",
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs"),
        os.path.join(os.environ.get("USERPROFILE", ""), "anaconda3"),
        os.path.join(os.environ.get("USERPROFILE", ""), "miniconda3"),
        r"C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA",
    ):
        if p and Path(p).is_dir():
            roots.append(Path(p))
    return roots


def _try_borrow_ffmpeg_from_paths(extra_roots: list[Path]) -> bool:
    if os.name != "nt":
        return probe_ffmpeg_capabilities()["ok"]
    caps = probe_ffmpeg_capabilities()
    if caps["ok"] and caps["has_libx264"]:
        return True
    for r in extra_roots:
        if not r or not r.is_dir():
            continue
        try:
            candidates = list(r.rglob("ffmpeg.exe"))
        except OSError:
            candidates = []
        for cand_ff in candidates:
            cand_probe = cand_ff.with_name("ffprobe.exe")
            if not cand_probe.is_file():
                continue
            ok_v, _ = _probe_exe_output(str(cand_ff), ["-version"])
            ok_e, enc_out = _probe_exe_output(str(cand_ff), ["-hide_banner", "-encoders"])
            ok_p, _ = _probe_exe_output(str(cand_probe), ["-version"])
            if not (ok_v and ok_p and ok_e and "libx264" in enc_out):
                continue
            tmp_ff = BIN_DIR / "ffmpeg.exe.tmp_borrow"
            tmp_fp = BIN_DIR / "ffprobe.exe.tmp_borrow"
            try:
                shutil.copy2(str(cand_ff), str(tmp_ff))
                shutil.copy2(str(cand_probe), str(tmp_fp))
                # Verify standalone portability in BIN_DIR (catches DLL-dependent non-static builds)
                ok_standalone, enc_standalone = _probe_exe_output(str(tmp_ff), ["-hide_banner", "-encoders"])
                ok_probe_standalone, _ = _probe_exe_output(str(tmp_fp), ["-version"])
                if ok_standalone and ok_probe_standalone and "libx264" in enc_standalone:
                    os.replace(str(tmp_ff), str(BIN_DIR / "ffmpeg.exe"))
                    os.replace(str(tmp_fp), str(BIN_DIR / "ffprobe.exe"))
                    return True
            finally:
                for leftover in (tmp_ff, tmp_fp):
                    if leftover.exists():
                        try:
                            leftover.unlink()
                        except OSError:
                            pass
    return False


def _pip_install_with_pypi_fallback(
    pkgs: list[str],
    *,
    desc: str,
    only_binary: bool = False,
    upgrade: bool = False,
) -> int:
    """Installs pip packages trying Tsinghua PyPI mirror first and falling back to official PyPI."""
    base_cmd = [sys.executable, "-m", "pip", "install"]
    if upgrade:
        base_cmd.append("-U")
    if only_binary:
        base_cmd.append("--only-binary=:all:")
    base_cmd.extend(pkgs)
    rc = TASKS.run_cmd([*base_cmd, "-i", "https://pypi.tuna.tsinghua.edu.cn/simple"])
    if rc != 0:
        TASKS.log(f"⚠ {desc} 清华源失败，切换官方 PyPI 源 (https://pypi.org/simple) 重试...")
        rc = TASKS.run_cmd([*base_cmd, "-i", "https://pypi.org/simple"])
    return rc


def _worker_fix_cublas() -> dict[str, Any]:
    details = check_cuda_runtime_details()
    if details["ok"]:
        tk = str(details.get("toolkit") or "cu12").upper()
        TASKS.log(f"✓ {tk} 核心运行库 (cudart / cublas / cublasLt) 已就绪！")
        return {"ok": True, "source": "already_installed"}

    missing = details["missing_dlls"]
    is_cu13 = details.get("toolkit") == "cu13"
    pkgs: list[str] = []
    if is_cu13:
        if "cudart64_13.dll" in missing:
            pkgs.append("nvidia-cuda-runtime-cu13")
        if "cublasLt64_13.dll" in missing:
            pkgs.append("nvidia-cublas-cu13")
        tk_label = "CUDA 13"
    else:
        if "cudart64_12.dll" in missing:
            pkgs.append("nvidia-cuda-runtime-cu12")
        if "cublas64_12.dll" in missing or "cublasLt64_12.dll" in missing:
            pkgs.append("nvidia-cublas-cu12")
        tk_label = "CUDA 12"

    TASKS.log(f"⬇ 正在通过 pip 安装 NVIDIA 官方 {tk_label} 运行库包 ({', '.join(pkgs)})...")
    rc = _pip_install_with_pypi_fallback(pkgs, desc=f"{tk_label} 运行库", only_binary=True)
    if rc != 0:
        raise RuntimeError(f"自动安装 {tk_label} 运行库失败，请检查网络连接或手动安装 NVIDIA {tk_label} Toolkit。")

    importlib.invalidate_caches()
    injected = inject_nvidia_cuda_paths()
    if not check_cuda_runtime_details()["ok"]:
        raise RuntimeError(f"安装已完成但仍未检测到 {tk_label} DLL，请重启程序后重试。")

    TASKS.log(f"✓ {tk_label} 运行库已就位：{', '.join(str(p) for p in injected)}")
    return {"ok": True, "packages": pkgs, "paths": [str(p) for p in injected]}


@app.post("/api/fix-cublas")
def api_fix_cublas() -> dict[str, Any]:
    TASKS.start_task("env_fix", "自动补齐 CUDA 运行库", _worker_fix_cublas)
    return {"ok": True}


def _download_file_stream(url: str, dst: Path, label: str, *, min_bytes: int = 10 * 1024 * 1024) -> bool:
    tmp = dst.with_suffix(dst.suffix + ".part")
    try:
        headers = {"User-Agent": "Tela-Studio/0.4"}
        with requests.get(url, stream=True, timeout=30, headers=headers) as resp:
            if not resp.ok:
                TASKS.log(f"  ⚠ 源返回状态 {resp.status_code} ({label})")
                return False
            total_bytes = int(resp.headers.get("content-length") or 0)
            done_bytes = 0
            last_report_mb = -10
            with open(tmp, "wb") as f:
                for chunk in resp.iter_content(chunk_size=1024 * 512):
                    if TASKS.cancel_flag:
                        raise RuntimeError("任务已取消")
                    if not chunk:
                        continue
                    f.write(chunk)
                    done_bytes += len(chunk)
                    done_mb = int(done_bytes / (1024 * 1024))
                    if done_mb - last_report_mb >= 10:
                        last_report_mb = done_mb
                        if total_bytes > 0:
                            TASKS.log(f"  → 正在下载 {label}: {done_mb} MB / {total_bytes // (1024 * 1024)} MB")
                        else:
                            TASKS.log(f"  → 正在下载 {label}: {done_mb} MB")
        if tmp.is_file() and tmp.stat().st_size >= min_bytes:
            if dst.exists():
                dst.unlink()
            tmp.replace(dst)
            return True
    except RuntimeError:
        raise
    except Exception as exc:
        TASKS.log(f"  ⚠ 镜像直连提示 ({label}): {exc}")
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    return False


FFMPEG_FULL_WINDOWS_SOURCES: tuple[tuple[str, str], ...] = (
    (
        "gh-proxy 镜像 (BtbN Full GPL)",
        "https://gh-proxy.com/https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip",
    ),
    (
        "GitHub 官方 (BtbN Full GPL)",
        "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip",
    ),
    (
        "Gyan.dev 官方 (FFmpeg Release Essentials)",
        "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip",
    ),
)


def _extract_ffmpeg_zip_to_bin(zip_path: Path, bin_dir: Path) -> bool:
    """Safely extract ffmpeg.exe, ffprobe.exe (and optional ffplay.exe) from an official zip archive."""
    wanted = ("ffmpeg.exe", "ffprobe.exe", "ffplay.exe")
    staged: dict[str, Path] = {}
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            members: dict[str, zipfile.ZipInfo] = {}
            for info in zf.infolist():
                if info.is_dir():
                    continue
                norm_name = info.filename.replace("\\", "/")
                if norm_name.startswith("/") or ".." in Path(norm_name).parts:
                    continue
                base = Path(norm_name).name.lower()
                if base in wanted and (base not in members or "/bin/" in norm_name.lower()):
                    members[base] = info
            if "ffmpeg.exe" not in members or "ffprobe.exe" not in members:
                return False
            bin_dir.mkdir(parents=True, exist_ok=True)
            for base, info in members.items():
                tmp_exe = bin_dir / f"{base}.new"
                with zf.open(info, "r") as src, open(tmp_exe, "wb") as dst:
                    shutil.copyfileobj(src, dst, length=1024 * 1024)
                staged[base] = tmp_exe

        ok_enc, enc_out = _probe_exe_output(str(staged["ffmpeg.exe"]), ["-hide_banner", "-encoders"])
        ok_probe, _ = _probe_exe_output(str(staged["ffprobe.exe"]), ["-version"])
        if not (ok_enc and ok_probe and "libx264" in enc_out):
            return False

        for base, tmp_exe in staged.items():
            os.replace(str(tmp_exe), str(bin_dir / base))
        return True
    finally:
        for tmp_exe in staged.values():
            if tmp_exe.exists():
                try:
                    tmp_exe.unlink()
                except OSError:
                    pass


def _worker_fix_ffmpeg(force_upgrade: bool = False) -> dict[str, Any]:
    caps = probe_ffmpeg_capabilities()
    if not force_upgrade and caps["ok"] and caps["has_libx264"] and caps["ffprobe_path"]:
        ff_dir = Path(caps["ffmpeg_path"]).resolve().parent
        path_added = add_dir_to_persistent_windows_path(ff_dir)
        TASKS.log(
            f"✓ FFmpeg 与 FFprobe 已就绪 ({caps['version'] or ff_dir})"
            + ("，并已确认写入系统用户 PATH。" if path_added else "。")
        )
        return {"ok": True, **probe_ffmpeg_capabilities()}

    if not force_upgrade and _try_borrow_ffmpeg_from_paths(_local_ai_search_roots()):
        add_dir_to_persistent_windows_path(BIN_DIR)
        caps_after = probe_ffmpeg_capabilities()
        TASKS.log(f"✓ 已从本机现有环境自动关联完整 FFmpeg，并写入用户 PATH：{BIN_DIR}")
        return {"ok": True, **caps_after}

    if os.name == "nt":
        archive_path = BIN_DIR / "ffmpeg_latest_win64.zip"
        try:
            for src_label, url in FFMPEG_FULL_WINDOWS_SOURCES:
                TASKS.log(f"⬇ 正在下载最新完整版 FFmpeg ({src_label})...")
                if _download_file_stream(url, archive_path, src_label, min_bytes=20 * 1024 * 1024):
                    TASKS.log("⚙ 正在解压校验 ffmpeg.exe / ffprobe.exe / libx264 编码器...")
                    if _extract_ffmpeg_zip_to_bin(archive_path, BIN_DIR):
                        add_dir_to_persistent_windows_path(BIN_DIR)
                        caps_new = probe_ffmpeg_capabilities()
                        TASKS.log(f"✓ 最新完整版 FFmpeg 安装完成 ({caps_new['version']})，并已自动写入 Windows 用户 PATH！")
                        return {"ok": True, **caps_new}
                    TASKS.log("  ⚠ 解压校验未通过，尝试下一镜像源...")
        finally:
            if archive_path.exists():
                try:
                    archive_path.unlink()
                except OSError:
                    pass

    if os.name != "nt":
        raise RuntimeError(
            "未找到可用的完整 FFmpeg/ffprobe。请通过系统包管理器安装含 libx264/libx265 的版本"
            "（Ubuntu/Debian: sudo apt install ffmpeg），并确认其所在目录在 PATH 中。"
        )

    TASKS.log("尝试调用 winget 兜底安装 FFmpeg ...")
    rc = TASKS.run_cmd([
        "winget",
        "install",
        "--id",
        "Gyan.FFmpeg",
        "-e",
        "--accept-source-agreements",
        "--accept-package-agreements",
    ])
    refresh_windows_path()
    caps_winget = probe_ffmpeg_capabilities()
    if rc == 0 or caps_winget["ok"]:
        if caps_winget.get("ffmpeg_path"):
            add_dir_to_persistent_windows_path(Path(caps_winget["ffmpeg_path"]).resolve().parent)
        caps_final = probe_ffmpeg_capabilities()
        if caps_final["ok"]:
            TASKS.log(f"✓ FFmpeg 安装就绪并已加入 PATH：{caps_final['ffmpeg_path']}")
            return {"ok": True, **caps_final}
    raise RuntimeError("自动配置完整版 FFmpeg 未成功，请检查网络连接后重试。")


@app.post("/api/fix-ffmpeg")
def api_fix_ffmpeg(force: bool = Query(default=False)) -> dict[str, Any]:
    title = "升级最新完整版 FFmpeg 并写入 PATH" if force else "自动配置完整版 FFmpeg 与 PATH"
    TASKS.start_task("env_fix", title, lambda: _worker_fix_ffmpeg(force_upgrade=force))
    return {"ok": True}


def _worker_fix_all_env() -> dict[str, Any]:
    _worker_fix_cublas()
    _worker_fix_ffmpeg()
    return {"ok": True}


@app.post("/api/fix-all-env")
def api_fix_all_env() -> dict[str, Any]:
    TASKS.start_task("env_fix", "一键自动补齐 CUDA 12 运行库与 FFmpeg", _worker_fix_all_env)
    return {"ok": True}


# ==============================================================================
# Smart Dual-Source Model Downloader + Header Completeness Verification
# ==============================================================================
def _ensure_download_sdks() -> None:
    missing: list[str] = []
    for mod, pkg in (("modelscope", "modelscope"), ("huggingface_hub", "huggingface_hub")):
        try:
            __import__(mod)
        except ImportError:
            missing.append(pkg)
    if missing:
        TASKS.log(f"▶ 正在准备下载引擎 ({', '.join(missing)}) ...")
        rc = _pip_install_with_pypi_fallback(missing, desc="下载 SDK", only_binary=False, upgrade=True)
        if rc != 0:
            raise RuntimeError(f"安装下载组件 ({', '.join(missing)}) 失败：清华源与官方 PyPI 均未成功，请检查网络连接/系统代理后重试。")


def _is_valid_downloaded_model(file_path: Path, category: str, gpu_cc: int = 0) -> bool:
    min_bytes = 16 if category == "dials" else 5 * 1024 * 1024
    if not file_path.is_file() or file_path.stat().st_size < min_bytes:
        return False
    if category == "diffusion_models":
        return bool(inspect_safetensors_header(file_path, gpu_cc=gpu_cc).get("valid"))
    if category == "text_encoders":
        allow_amp = tela_version_at_least(get_tela_version(), (0, 5, 11))
        return bool(inspect_text_encoder_header(file_path, gpu_cc=gpu_cc, allow_ampere_nvfp4=allow_amp).get("valid"))
    if category == "latent_upscale_models":
        return bool(inspect_latent_upscaler_header(file_path).get("valid"))
    if category == "model_patches":
        return bool(inspect_controlnet_header(file_path).get("valid"))
    if category == "dials":
        return bool(inspect_dial_header(file_path).get("valid"))
    hdr, _ = _read_safetensors_header(file_path)
    return hdr is not None


def _worker_download_models(model_ids: list[str], models_dir: Path, gpu_cc: int = 0) -> dict[str, Any]:
    catalog_by_id = {m["id"]: m for m in MODEL_CATALOG}
    targets = [catalog_by_id[mid] for mid in dict.fromkeys(model_ids) if mid in catalog_by_id]
    with TASKS.lock:
        TASKS.download_items = [
            {"id": item["id"], "name": item["name"], "state": "pending", "source": "",
             "models_dir": str(models_dir)}
            for item in targets
        ]
    if not check_cuda_runtime_details()["ok"]:
        TASKS.log("▶ [前置自检 1/2] 检测到缺少 CUDA 12 运行库，正在自动补齐...")
        _worker_fix_cublas()
    if not (find_tool("ffmpeg") and find_tool("ffprobe")):
        TASKS.log("▶ [前置自检 2/2] 检测到缺少 FFmpeg，正在自动配齐...")
        _worker_fix_ffmpeg()
    if not model_ids:
        TASKS.log("✓ 所选模型已全部齐备！")
        return {"ok": True, "completed": []}
    if not targets:
        raise RuntimeError("未选择有效的模型项")
    _ensure_download_sdks()

    total = len(targets)
    completed: list[str] = []
    tmp_dl = models_dir / "_studio_dl_tmp"

    for idx, item in enumerate(targets, start=1):
        if TASKS.cancel_flag:
            break
        cat_dir = models_dir / item["category"]
        cat_dir.mkdir(parents=True, exist_ok=True)
        final_dst = cat_dir / item["filename"]

        if _is_valid_downloaded_model(final_dst, item["category"], gpu_cc=gpu_cc):
            TASKS.log(f"[{idx}/{total}] ✓ 校验完整，自动跳过：{item['name']} ({item['filename']})")
            TASKS.set_download_item(item["id"], state="installed")
            completed.append(item["filename"])
            continue
        elif final_dst.is_file():
            TASKS.log(f"[{idx}/{total}] ⚠ 检测到不完整残缺文件，将重新下载：{item['filename']}")

        TASKS.log(f"[{idx}/{total}] ⬇ 准备下载：{item['name']} (约 {item['size_gb']} GB)")
        TASKS.set_download_item(item["id"], state="downloading")
        downloaded_ok = False

        # Priority 1: ModelScope Domestic Aliyun CDN
        if item.get("ms_repo") and item.get("ms_path"):
            TASKS.log(f"  → 优先连接阿里云 ModelScope 源：{item['ms_repo']} ...")
            TASKS.set_download_item(item["id"], source="ModelScope")
            ms_script = (
                "import sys, traceback, logging\n"
                "logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')\n"
                "try:\n"
                "    from modelscope.hub.file_download import model_file_download\n"
                "    p = model_file_download(model_id=sys.argv[1], file_path=sys.argv[2], local_dir=sys.argv[3])\n"
                "    print('MS_DOWNLOADED_PATH=' + str(p), flush=True)\n"
                "except Exception:\n"
                "    traceback.print_exc()\n"
                "    sys.exit(1)"
            )
            stage_dir = tmp_dl / "modelscope" / item["id"]
            stage_dir.mkdir(parents=True, exist_ok=True)
            rc = TASKS.run_cmd([
                sys.executable, "-u", "-c", ms_script, item["ms_repo"], item["ms_path"], str(stage_dir)
            ])
            cand_in_stage = stage_dir / item["ms_path"]
            if TASKS.cancel_flag:
                raise RuntimeError("下载任务已取消")
            if rc == 0:
                TASKS.set_download_item(item["id"], state="verifying")
                if _is_valid_downloaded_model(cand_in_stage, item["category"], gpu_cc=gpu_cc):
                    if TASKS.cancel_flag:
                        raise RuntimeError("下载任务已取消")
                    os.replace(cand_in_stage, final_dst)
                    downloaded_ok = True
            if not downloaded_ok:
                TASKS.set_download_item(item["id"], state="downloading")
                TASKS.log("  ⚠ ModelScope 源未完成，切换至 HF-Mirror 国内镜像源兜底...")

        # Priority 2 & 3: HF-Mirror then Direct HuggingFace Hub with HF_HUB_DISABLE_XET=1
        if not downloaded_ok and item.get("hf_repo") and item.get("hf_path"):
            tmp_dl.mkdir(parents=True, exist_ok=True)
            hf_script = (
                "import os, sys, traceback\n"
                "os.environ['HF_HUB_DISABLE_XET'] = '1'\n"
                "try:\n"
                "    from huggingface_hub import hf_hub_download\n"
                "    p = hf_hub_download(repo_id=sys.argv[1], filename=sys.argv[2], local_dir=sys.argv[3])\n"
                "    print('HF_DOWNLOADED_PATH=' + str(p), flush=True)\n"
                "except Exception:\n"
                "    traceback.print_exc()\n"
                "    sys.exit(1)"
            )
            for ep_label, ep_url in (("HF-Mirror 镜像", "https://hf-mirror.com"), ("HuggingFace 官方源", "https://huggingface.co")):
                if downloaded_ok or TASKS.cancel_flag:
                    break
                TASKS.log(f"  → 连接 {ep_label} ({ep_url})：{item['hf_repo']} ...")
                TASKS.set_download_item(item["id"], source=ep_label)
                rc = TASKS.run_cmd(
                    [sys.executable, "-u", "-c", hf_script, item["hf_repo"], item["hf_path"], str(tmp_dl)],
                    env={"HF_HUB_DISABLE_XET": "1", "HF_ENDPOINT": ep_url},
                )
                staged_file = tmp_dl / item["hf_path"]
                if rc == 0 and not TASKS.cancel_flag:
                    TASKS.set_download_item(item["id"], state="verifying")
                    if _is_valid_downloaded_model(staged_file, item["category"], gpu_cc=gpu_cc):
                        if TASKS.cancel_flag:
                            raise RuntimeError("下载任务已取消")
                        os.replace(staged_file, final_dst)
                    else:
                        TASKS.set_download_item(item["id"], state="downloading")
                        continue
                    downloaded_ok = _is_valid_downloaded_model(final_dst, item["category"], gpu_cc=gpu_cc)

        if not downloaded_ok:
            if TASKS.cancel_flag:
                raise RuntimeError("下载任务已取消")
            TASKS.set_download_item(item["id"], state="failed")
            raise RuntimeError(
                f"下载失败或文件校验未通过：{item['name']} ({item['filename']})。"
                "如遇 SSL/代理连接错误，请检查系统代理或取消勾选 SSL 拦截后再点击重试（支持断点续传）。"
            )

        TASKS.set_download_item(item["id"], state="installed")
        TASKS.log(f"  ✓ 下载并校验就位：{final_dst}")
        completed.append(item["filename"])

    return {"ok": True, "completed": completed}


@app.post("/api/download-models")
def api_download_models(req: DownloadReq) -> dict[str, Any]:
    cfg = load_config()
    if not cfg.get("models_dir"):
        raise HTTPException(status_code=400, detail="请先完成模型存放目录设置")
    mdir = Path(cfg["models_dir"])
    doc = run_tela_doctor(str(mdir))
    TASKS.start_task(
        "download",
        f"环境自检 + 智能双源下载 ({len(req.model_ids)} 项模型)",
        _worker_download_models,
        req.model_ids,
        mdir,
        doc.get("gpu_cc", 0),
    )
    return {"ok": True}


@app.post("/api/download-bundle")
def api_download_bundle(req: DownloadBundleReq) -> dict[str, Any]:
    cfg = load_config()
    raw = req.path.strip().strip('"') or cfg.get("models_dir", "")
    if not raw:
        raise HTTPException(status_code=400, detail="请先选择模型存放目录")
    models_dir = Path(raw)
    try:
        for sub in ("diffusion_models", "text_encoders", "vae", "loras"):
            (models_dir / sub).mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise HTTPException(status_code=400, detail=f"无法创建目录 {models_dir}：{exc}") from exc

    set_persistent_env_models(str(models_dir))
    cfg["onboarding_done"] = True
    cfg["models_dir"] = str(models_dir)
    save_config(cfg)

    doc = run_tela_doctor(str(models_dir))
    gpu_cc = doc.get("gpu_cc", 0)
    prec = req.precision
    if prec == "auto":
        prec = doc.get("recommended_precision", "int4")

    target_ids = build_bundle_model_ids(prec, req.playstyles, gpu_cc=gpu_cc)
    scan = scan_models_directory(
        models_dir,
        gpu_cc=gpu_cc,
        extra_roots=_fallback_model_roots(cfg, doc),
        tela_version=str(doc.get("tela_version") or ""),
    )
    installed_map = {c["id"]: c["installed"] for c in scan["catalog"]}
    missing_ids = [mid for mid in target_ids if not installed_map.get(mid, False)]

    TASKS.start_task(
        "download",
        f"一键配齐 ({prec.upper()} · {len(missing_ids)} 项待下载)",
        _worker_download_models,
        missing_ids,
        models_dir,
        gpu_cc,
    )
    return {"ok": True, "models_dir": str(models_dir), "precision": prec, "queued_models": len(missing_ids), "model_ids": missing_ids}


# ==============================================================================
# Local INT4 / NVFP4 Quantizer
# ==============================================================================
def _auto_quant_dst_name(src_ckpt: str, fmt: str) -> str:
    stem = Path(src_ckpt).stem
    stem = re.sub(r"[_-]?(int8|bf16|convrot|pruned)$", "", stem, flags=re.I)
    return f"{stem}-local-{fmt}.safetensors"


def _worker_quantize(
    models_dir: Path,
    src_ckpt: str,
    fmt: str,
    dst_name: str,
    gpu_device: int = 0,
    gpu_count: int = 1,
    category: str = "diffusion_models",
    extra_roots: list[Path] | None = None,
    cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cat_sub = "text_encoders" if category == "text_encoders" else "diffusion_models"
    base_dir = (models_dir / cat_sub).resolve()
    raw_src = (src_ckpt or "").strip()
    if not raw_src or Path(raw_src).is_absolute():
        raise RuntimeError(f"非法的源模型路径：{src_ckpt}")
    src_path = (base_dir / raw_src).resolve()
    if not src_path.is_relative_to(base_dir) or not src_path.is_file():
        src_path_fallback: Path | None = None
        if extra_roots:
            scan_q = scan_models_directory(models_dir, extra_roots=extra_roots)
            pool = scan_q.get("available_text_encoders", []) if cat_sub == "text_encoders" else scan_q.get("available_dit", [])
            req_norm = raw_src.replace("\\", "/").lower()
            for entry in pool:
                fn = str(entry.get("filename") or "").replace("\\", "/").lower()
                if fn == req_norm or Path(fn).name.lower() == Path(req_norm).name:
                    cand = Path(str(entry.get("abs_path") or ""))
                    if cand.is_file():
                        src_path_fallback = cand
                        break
        if src_path_fallback is None:
            raise RuntimeError(f"找不到源模型：{src_path}")
        src_path = src_path_fallback
    qfmt = "nvfp4" if fmt.lower().strip() == "nvfp4" else "int4"
    final_name = Path((dst_name or "").strip() or _auto_quant_dst_name(src_ckpt, qfmt)).name
    if not final_name or final_name in (".", ".."):
        raise RuntimeError("非法的目标模型文件名")
    if not final_name.endswith(".safetensors"):
        final_name += ".safetensors"
    dst_dir = (models_dir / cat_sub).resolve()
    dst_dir.mkdir(parents=True, exist_ok=True)
    dst_path = (dst_dir / final_name).resolve()
    if not dst_path.is_relative_to(dst_dir):
        raise RuntimeError(f"非法的目标模型路径：{final_name}")
    dev_flags = ["--device", str(max(0, int(gpu_device)))] if (gpu_device > 0 or gpu_count > 1) else []
    cmd = [
        str(TELA_EXE),
        "quantize",
        *dev_flags,
        "--models",
        str(models_dir),
        "--in",
        str(src_path),
        "--format",
        qfmt,
        "-o",
        str(dst_path),
    ]
    TASKS.log(f"执行本机 {qfmt.upper()} 权重压制 ({cat_sub})：{src_ckpt} -> {final_name}")
    rc = TASKS.run_cmd(cmd, env=_tela_runtime_env(cfg if isinstance(cfg, dict) else load_config()))
    if rc != 0 or not dst_path.is_file():
        raise RuntimeError(f"本机压制 {qfmt.upper()} 未成功：{TASKS.last_tela_error() or '请查看实时日志'}")
    return {"ok": True, "output_model": final_name, "format": qfmt, "category": cat_sub}


@app.post("/api/quantize")
@app.post("/api/quantize-int4")
def api_quantize(req: QuantizeReq) -> dict[str, Any]:
    cfg = load_config()
    if not cfg.get("models_dir"):
        raise HTTPException(status_code=400, detail="尚未配置模型目录")
    qfmt = "nvfp4" if (req.format or "").lower().strip() == "nvfp4" else "int4"
    cat = "text_encoders" if (req.category or "").strip().lower() == "text_encoders" else "diffusion_models"
    doc = run_tela_doctor(cfg["models_dir"])
    if qfmt == "nvfp4" and doc["gpu_cc"] > 0 and doc["gpu_cc"] < 120:
        raise HTTPException(status_code=400, detail=f"NVFP4 仅支持 RTX 50 系 (sm_120+)，当前显卡为 sm_{doc['gpu_cc']}，请选择 INT4。")
    dst_name = req.dst_filename.strip() or _auto_quant_dst_name(req.src_checkpoint, qfmt)
    TASKS.start_task(
        "quantize",
        f"本机压制 {qfmt.upper()} 权重 ({dst_name})",
        _worker_quantize,
        Path(cfg["models_dir"]),
        req.src_checkpoint,
        qfmt,
        dst_name,
        int(doc.get("gpu_device") or 0),
        int(doc.get("gpu_count") or 1),
        cat,
        _fallback_model_roots(cfg, doc),
        cfg,
    )
    return {"ok": True, "dst_filename": dst_name, "category": cat}


def _worker_build_refmod(req: RefModBuildReq, cfg: dict[str, Any], doc: dict[str, Any]) -> dict[str, Any]:
    models_dir = Path(cfg["models_dir"])
    refmod_dir = (models_dir / "refmods").resolve()
    refmod_dir.mkdir(parents=True, exist_ok=True)
    raw_clean = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", (req.name or "").strip()).strip(". ")
    stem = raw_clean[:-12].strip(". ") if raw_clean.lower().endswith(".safetensors") else raw_clean
    if not stem or stem in (".", "..") or ".." in stem:
        raise RuntimeError("请填写有效的 RefMod 模块名称（不能包含路径分隔符或特殊非法字符）。")
    out_file = (refmod_dir / f"{stem}.safetensors").resolve()
    if not out_file.is_relative_to(refmod_dir):
        raise RuntimeError("无效的 RefMod 输出路径。")

    items = [x.strip() for x in (req.ref_items or []) if x.strip()]
    if not items:
        raise RuntimeError("请至少选择 1 个参考图像、视频或音频来编译 RefMod。")
    for it in items:
        if not Path(it).is_file():
            raise RuntimeError(f"找不到参考素材：{it}")

    gpu_cc = int(doc.get("gpu_cc") or 0)
    tela_ver = str(doc.get("tela_version") or "")
    extra_roots_rm = _fallback_model_roots(cfg, doc)
    scan_rm = scan_models_directory(
        models_dir,
        gpu_cc=gpu_cc,
        extra_roots=extra_roots_rm,
        tela_version=tela_ver,
    )
    text_quant_rm = _normalize_text_quant(str(cfg.get("text_quant") or "auto"))
    text_int4_rm = bool(cfg.get("text_int4", False) or text_quant_rm == "int4")
    eff_tq_rm = "int4" if (text_quant_rm == "auto" and text_int4_rm) else text_quant_rm
    cli_te = _resolve_auto_text_encoder_cli(scan_rm, str(models_dir), text_quant_rm, text_int4_rm)
    cli_vvae = _resolve_effective_video_vae_cli(scan_rm, str(models_dir))
    cli_avae = _resolve_nested_catalog_vae(scan_rm, "audio_vae_fp32", str(models_dir))
    caps_rm = doc.get("tela_caps") if isinstance(doc.get("tela_caps"), dict) else compute_tela_capabilities(tela_ver, probe_cli=True)
    ram_flags_rm = compute_ram_budget_flags(
        cfg,
        ram_budget_supported=bool(caps_rm.get("ram_budget", False)),
        spill_dir_supported=bool(caps_rm.get("spill_dir", False)),
    )
    # P0-3: omit `--models` when ComfyUI fallback roots exist so tela keeps discovering
    # them (TELA_MODELS from _tela_runtime_env still pins the primary root).
    models_args_rm: list[str] = (
        [] if extra_roots_rm else ["--models", str(models_dir)]
    )
    # Honor the configured VRAM budget mode (custom / low / high) like the render compilers.
    vram_gb_rm = float(doc.get("vram_total_gb") or 0.0)
    vram_free_rm = float(doc.get("vram_free_gb") or 0.0)
    policy_rm = str(cfg.get("vram_policy") or "auto")
    vram_budget_rm, _, _, _ = _compute_streaming_budget(
        vram_gb_rm,
        compute_safe_vram_gb(vram_total_gb=vram_gb_rm, vram_free_gb=vram_free_rm),
        policy_rm,
        est_active_gb=12.0,
        vram_free_gb=vram_free_rm,
        vram_budget_mode=str(cfg.get("vram_budget_mode") or "recommended"),
        vram_budget_custom_gb=float(cfg.get("vram_budget_custom_gb") or 0.0),
        tela_version=tela_ver,
    )

    cmd = [
        str(TELA_EXE),
        "refmod",
        *_device_cli_flags(doc, cfg),
        *models_args_rm,
    ]
    if cli_te:
        cmd += ["--text-encoder", cli_te]
    if eff_tq_rm != "auto":
        cmd += ["--quant", f"text={eff_tq_rm}"]
    if cli_vvae:
        cmd += ["--video-vae", cli_vvae]
    if cli_avae:
        cmd += ["--audio-vae", cli_avae]
    # `tela refmod` parses budgets via model::parse (refmod_build.cpp) — forward the
    # same VRAM/RAM safety knobs the render compilers inject.
    cmd += compute_vram_budget_flags(
        vram_gb_rm,
        policy_rm,
        explicit_budget=vram_budget_rm,
        skip_auto_cap=not bool(vram_budget_rm),
    )
    cmd += ram_flags_rm
    rm_sz_mode = (getattr(req, "ref_size_mode", "1mp") or "1mp").strip().lower()
    if rm_sz_mode in ("match", "max") and not caps_rm.get("ref_match_max"):
        rm_sz_mode = "1mp"
    elif rm_sz_mode not in ("1mp", "match", "max"):
        rm_sz_mode = "1mp"
    for it in items:
        if _is_video_path(it) or _is_audio_path(it):
            cmd += ["--ref", it]
        else:
            cmd += ["--ref", f"{it}:{rm_sz_mode}"]
    if req.mask_path and req.mask_path.strip():
        cmd += ["--mask", req.mask_path.strip()]
    concept = (req.concept or "").strip().lower()
    if concept in ("character", "object", "scene", "motion", "audio"):
        cmd += ["--concept", concept]
    if req.description and req.description.strip():
        cmd += ["--description", req.description.strip()]
    retention = (req.retention or "").strip()
    if retention:
        cmd += ["--retention", retention]
    dtype = (req.dtype or "bf16").strip().lower()
    if dtype in ("f32", "f16", "bf16"):
        cmd += ["--dtype", dtype]
    cmd += ["--name", stem, "-o", stem]

    TASKS.log(f"正在预编码 RefMod 潜空间模块：{stem} (素材={len(items)}) ...")
    rc = TASKS.run_cmd(cmd, env=_tela_runtime_env(cfg))
    if rc != 0 or not out_file.is_file():
        raise RuntimeError(f"编译 RefMod 失败：{TASKS.last_tela_error() or '请查看实时日志'}")
    return {"ok": True, "kind": "refmod", "refmod_name": stem, "filename": out_file.name}


@app.post("/api/refmod")
def api_build_refmod(req: RefModBuildReq) -> dict[str, Any]:
    cfg = load_config()
    if not cfg.get("models_dir"):
        raise HTTPException(status_code=400, detail="尚未配置模型目录")
    doc = run_tela_doctor(cfg["models_dir"])
    if not tela_version_at_least(str(doc.get("tela_version") or ""), (0, 5, 0)):
        raise HTTPException(status_code=400, detail="构建 RefMod 潜空间模块需 tela v0.5.0+。")
    if not [x for x in (req.ref_items or []) if x.strip()]:
        raise HTTPException(status_code=400, detail="请至少选择 1 个参考素材。")
    TASKS.start_task(
        "refmod",
        f"编译 RefMod 模块 ({req.name.strip()})",
        _worker_build_refmod,
        req,
        cfg,
        doc,
    )
    return {"ok": True}


def _delete_refmod_file(refmod_name: str, cfg: dict[str, Any]) -> dict[str, Any]:
    """Safely deletes a compiled RefMod `.safetensors` file owned by `models_dir/refmods`."""
    models_dir_str = str(cfg.get("models_dir") or "").strip()
    if not models_dir_str:
        raise HTTPException(status_code=400, detail="尚未配置模型目录")
    raw = (refmod_name or "").strip().split(":", 1)[0].strip()
    if (
        not raw
        or raw.lower() in ("none", "off")
        or ".." in raw
        or "/" in raw
        or "\\" in raw
        or Path(raw).is_absolute()
    ):
        raise HTTPException(status_code=400, detail="无效的 RefMod 模块名称")
    stem = raw[:-12] if raw.lower().endswith(".safetensors") else raw
    if not stem:
        raise HTTPException(status_code=400, detail="无效的 RefMod 模块名称")

    refmod_root = (Path(models_dir_str) / "refmods").resolve()
    direct_target = (refmod_root / f"{stem}.safetensors").resolve()
    target: Path | None = None
    if direct_target.is_relative_to(refmod_root) and direct_target.is_file():
        target = direct_target
    elif refmod_root.is_dir():
        for cand in refmod_root.rglob("*.safetensors"):
            if cand.stem.lower() == stem.lower():
                cand_res = cand.resolve()
                if cand_res.is_relative_to(refmod_root) and cand_res.is_file():
                    target = cand_res
                    break

    if target is None:
        # Check whether it exists only in a read-only external ComfyUI root
        doc = get_cached_doctor(models_dir_str, max_age=30.0)
        scan_rm = scan_models_directory(
            Path(models_dir_str),
            gpu_cc=doc.get("gpu_cc", 0),
            extra_roots=_fallback_model_roots(cfg, doc),
            tela_version=str(doc.get("tela_version") or ""),
        )
        fb_hit = next(
            (r for r in (scan_rm.get("available_refmods") or []) if str(r.get("name") or "").lower() == stem.lower()),
            None,
        )
        if fb_hit and fb_hit.get("from_fallback"):
            raise HTTPException(
                status_code=400,
                detail=f"该 RefMod 位于外部只读模型目录（ComfyUI / 附加模型目录）中，为保护您的外部模型库，请手工删除：{fb_hit.get('abs_path', '')}",
            )
        raise HTTPException(status_code=404, detail=f"找不到 RefMod 模块：{stem}")

    try:
        target.unlink()
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"删除 RefMod 失败：{exc}") from exc
    return {"ok": True, "name": target.stem, "deleted": target.name, "path": str(target)}


@app.delete("/api/refmods/{refmod_name}")
def api_delete_refmod(refmod_name: str) -> dict[str, Any]:
    return _delete_refmod_file(refmod_name, load_config())


@app.post("/api/refmods/delete")
def api_delete_refmod_post(req: DeleteRefModReq) -> dict[str, Any]:
    return _delete_refmod_file(req.name, load_config())


# ==============================================================================
# File Upload, Output Sidecar Metadata, Gallery & LLM Assistants
# ==============================================================================
_UPLOAD_INDEX_LOCK = threading.Lock()


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1048576)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _load_upload_hash_index(uploads_dir: Path) -> dict[str, str]:
    idx_file = uploads_dir / ".sha256_index.json"
    if not idx_file.is_file():
        return {}
    try:
        raw = json.loads(_read_text_utf8_or_gbk(idx_file))
        if isinstance(raw, dict):
            return {str(k): str(v) for k, v in raw.items() if k and v}
    except Exception:
        pass
    return {}


def _save_upload_hash_index(uploads_dir: Path, idx: dict[str, str]) -> None:
    uploads_dir.mkdir(parents=True, exist_ok=True)
    _atomic_write_json(uploads_dir / ".sha256_index.json", idx)


def _find_or_register_upload_by_hash(
    uploads_dir: Path,
    digest: str,
    ext: str,
    byte_size: int,
) -> Path | None:
    """Reuses an existing file in `uploads_dir` matching the exact SHA-256 and extension."""
    idx_changed = False
    idx = _load_upload_hash_index(uploads_dir)
    mapped_name = idx.get(digest, "")
    if mapped_name:
        cand = uploads_dir / Path(mapped_name).name
        if cand.is_file() and cand.suffix.lower() == ext and cand.stat().st_size == byte_size:
            if _file_sha256(cand) == digest:
                return cand
        idx.pop(digest, None)
        idx_changed = True

    # Lazy check for legacy pre-index uploads sharing exact size & extension
    if uploads_dir.is_dir():
        cands = sorted(
            (p for p in uploads_dir.iterdir() if p.is_file() and not p.name.startswith(".") and p.suffix.lower() == ext),
            key=lambda p: (p.stat().st_mtime, len(p.name), p.name),
        )
        for cand in cands:
            try:
                if cand.stat().st_size != byte_size:
                    continue
                cand_hash = _file_sha256(cand)
            except OSError:
                continue
            if cand_hash and cand_hash not in idx:
                idx[cand_hash] = cand.name
                idx_changed = True
            if cand_hash == digest:
                _save_upload_hash_index(uploads_dir, idx)
                return cand
    if idx_changed:
        _save_upload_hash_index(uploads_dir, idx)
    return None


@app.post("/api/upload")
async def api_upload_file(file: UploadFile = File(...)) -> dict[str, Any]:
    raw_ext = Path(file.filename or "upload.bin").suffix.lower()
    ext = re.sub(r"[^a-z0-9.]", "", raw_ext)
    if not ext or not ext.startswith("."):
        ext = ".bin"
    if ext == ".aac":
        raise HTTPException(status_code=400, detail="Tela 暂不支持裸 .aac 音频文件，请转换为 .wav / .mp3 / .m4a / .flac / .ogg 后上传。")

    content = await file.read()
    digest = hashlib.sha256(content).hexdigest()
    uploads_dir = OUTPUT_DIR / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)

    deduplicated = False
    with _UPLOAD_INDEX_LOCK:
        existing = _find_or_register_upload_by_hash(uploads_dir, digest, ext, len(content))
        if existing is not None:
            dst = existing
            out_name = existing.name
            deduplicated = True
        else:
            safe_stem = re.sub(r"[^a-zA-Z0-9_-]", "_", Path(file.filename or "media").stem).strip("_")[:40] or "media"
            ts = datetime.datetime.now().strftime("%m%d_%H%M%S")
            nonce = uuid.uuid4().hex[:6]
            out_name = f"{ts}_{nonce}_{safe_stem}{ext}"
            dst = uploads_dir / out_name
            dst.write_bytes(content)
            idx = _load_upload_hash_index(uploads_dir)
            idx[digest] = out_name
            _save_upload_hash_index(uploads_dir, idx)

    if ext in (".mp4", ".mov", ".mkv", ".webm", ".avi"):
        media_type = "video"
        meta = probe_media_file(dst)
    elif ext in (".wav", ".mp3", ".m4a", ".flac", ".ogg"):
        media_type = "audio"
        meta = probe_media_file(dst)
    else:
        media_type = "image"
        meta = probe_media_file(dst)
    return {
        "ok": True,
        "path": str(dst),
        "url": f"/outputs/uploads/{out_name}",
        "filename": out_name,
        "orig_name": file.filename or out_name,
        "media_type": media_type,
        "meta": meta,
        "deduplicated": deduplicated,
        "sha256": digest,
    }


def _collect_active_queue_paths() -> set[str]:
    """Collects normalized filesystem paths referenced by active or pending queue jobs."""
    refs: set[str] = set()

    def _walk(val: Any) -> None:
        if isinstance(val, str):
            s = val.strip()
            if s and ("\\" in s or "/" in s):
                try:
                    refs.add(os.path.normcase(str(Path(s).resolve())))
                except OSError:
                    pass
        elif isinstance(val, dict):
            for v in val.values():
                _walk(v)
        elif isinstance(val, (list, tuple)):
            for v in val:
                _walk(v)

    with QUEUE_CTRL._lock:
        entries = ([QUEUE_CTRL.active] if QUEUE_CTRL.active else []) + list(QUEUE_CTRL.pending)
        for ent in entries:
            if isinstance(ent, dict):
                _walk(ent.get("params"))
                _walk(ent.get("_args"))
    return refs


def _scan_bucket_duplicates(
    files: list[Path],
    bucket: str,
    *,
    active_paths: set[str],
) -> tuple[list[dict[str, Any]], int, int]:
    """Finds exact-SHA-256 duplicates in a file list after fast file-size grouping."""
    by_size: dict[int, list[Path]] = {}
    for fp in files:
        try:
            st = fp.stat()
            if st.st_size <= 0:
                continue
            by_size.setdefault(int(st.st_size), []).append(fp)
        except OSError:
            continue

    groups: list[dict[str, Any]] = []
    dup_count = 0
    reclaim_bytes = 0
    for sz, size_group in by_size.items():
        if len(size_group) < 2:
            continue
        by_hash: dict[str, list[Path]] = {}
        for fp in size_group:
            try:
                h = _file_sha256(fp)
                by_hash.setdefault(h, []).append(fp)
            except OSError:
                continue
        for h, hfiles in by_hash.items():
            if len(hfiles) < 2:
                continue

            def _keep_sort_key(p: Path) -> tuple[int, int, float, int, str]:
                p_norm = os.path.normcase(str(p.resolve()))
                is_active = 0 if p_norm in active_paths else 1
                has_meta = 0 if (bucket == "outputs" and p.with_suffix(".meta.json").is_file()) else 1
                try:
                    mtime = float(p.stat().st_mtime)
                except OSError:
                    mtime = 0.0
                return (is_active, has_meta, mtime, len(p.name), p.name.lower())

            ordered = sorted(hfiles, key=_keep_sort_key)
            keeper = ordered[0]
            dups = ordered[1:]
            dup_count += len(dups)
            reclaim_bytes += sz * len(dups)
            groups.append({
                "bucket": bucket,
                "sha256": h,
                "size_bytes": sz,
                "keep": str(keeper),
                "duplicates": [str(d) for d in dups],
            })
    return groups, dup_count, reclaim_bytes


def _scan_duplicate_storage(scope: str = "all") -> dict[str, Any]:
    sc = (scope or "all").strip().lower()
    if sc not in ("uploads", "outputs", "all"):
        raise HTTPException(status_code=400, detail="无效的去重范围 (scope 须为 uploads / outputs / all)")
    active_paths = _collect_active_queue_paths()

    groups: list[dict[str, Any]] = []
    up_dups = 0
    up_bytes = 0
    out_dups = 0
    out_bytes = 0

    if sc in ("uploads", "all"):
        uploads_dir = OUTPUT_DIR / "uploads"
        up_files = (
            [p for p in uploads_dir.iterdir() if p.is_file() and not p.name.startswith(".")]
            if uploads_dir.is_dir()
            else []
        )
        ug, up_dups, up_bytes = _scan_bucket_duplicates(up_files, "uploads", active_paths=active_paths)
        groups.extend(ug)

    if sc in ("outputs", "all"):
        out_files: list[Path] = []
        for sub in ("images", "videos", "swaps", "upscales"):
            sub_dir = OUTPUT_DIR / sub
            if not sub_dir.is_dir():
                continue
            for p in sub_dir.rglob("*"):
                if not p.is_file():
                    continue
                low_name = p.name.lower()
                if p.name.startswith(".") or low_name.endswith(".meta.json") or low_name.endswith("_orig_ref.mp4"):
                    continue
                out_files.append(p)
        og, out_dups, out_bytes = _scan_bucket_duplicates(out_files, "outputs", active_paths=active_paths)
        groups.extend(og)

    return {
        "ok": True,
        "scope": sc,
        "uploads_duplicates": up_dups,
        "uploads_reclaim_bytes": up_bytes,
        "outputs_duplicates": out_dups,
        "outputs_reclaim_bytes": out_bytes,
        "total_duplicates": up_dups + out_dups,
        "total_reclaim_bytes": up_bytes + out_bytes,
        "groups": groups,
    }


@app.get("/api/storage/duplicates")
def api_storage_duplicates(scope: str = "all") -> dict[str, Any]:
    return _scan_duplicate_storage(scope)


@app.post("/api/storage/deduplicate")
def api_storage_deduplicate(req: StorageDedupReq) -> dict[str, Any]:
    sc = (req.scope or "uploads").strip().lower()
    scan = _scan_duplicate_storage(sc)
    if req.dry_run:
        return {
            "ok": True,
            "scope": sc,
            "dry_run": True,
            "deleted_count": 0,
            "freed_bytes": 0,
            "skipped_active": 0,
            "deleted_files": [],
            "scan": scan,
        }

    active_paths = _collect_active_queue_paths()
    deleted_files: list[str] = []
    deleted_uploads: set[str] = set()
    freed_bytes = 0
    skipped_active = 0

    for grp in scan["groups"]:
        keep_p = Path(grp["keep"])
        exp_hash = grp["sha256"]
        if not keep_p.is_file():
            continue
        try:
            if _file_sha256(keep_p) != exp_hash:
                continue
        except OSError:
            continue
        for dup_raw in grp["duplicates"]:
            dup_p = Path(dup_raw)
            if not dup_p.is_file():
                continue
            if os.path.normcase(str(dup_p.resolve())) in active_paths:
                skipped_active += 1
                continue
            try:
                if _file_sha256(dup_p) != exp_hash:
                    continue
                sz = int(dup_p.stat().st_size)
                dup_p.unlink()
                deleted_files.append(str(dup_p))
                freed_bytes += sz
                if grp["bucket"] == "uploads":
                    deleted_uploads.add(dup_p.name)
                elif grp["bucket"] == "outputs":
                    meta_p = dup_p.with_suffix(".meta.json")
                    if meta_p.is_file():
                        meta_p.unlink(missing_ok=True)
                    orig_ref = dup_p.with_name(f"{dup_p.stem}_orig_ref.mp4")
                    if orig_ref.is_file():
                        orig_ref.unlink(missing_ok=True)
            except OSError:
                continue

    if deleted_uploads:
        uploads_dir = OUTPUT_DIR / "uploads"
        with _UPLOAD_INDEX_LOCK:
            idx = _load_upload_hash_index(uploads_dir)
            cleaned_idx = {h: fn for h, fn in idx.items() if fn not in deleted_uploads and (uploads_dir / fn).is_file()}
            if cleaned_idx != idx:
                _save_upload_hash_index(uploads_dir, cleaned_idx)

    return {
        "ok": True,
        "scope": sc,
        "dry_run": False,
        "deleted_count": len(deleted_files),
        "freed_bytes": freed_bytes,
        "skipped_active": skipped_active,
        "deleted_files": deleted_files,
    }


def _resolve_actual_output_size(
    out_path: Path,
    fallback_size: str,
    upscaler_spec: str,
    scale: float = 2.0,
    upscaler_family: str = "",
    latent_upscaler_spec: str = "",
    latent_scale: float = 2.0,
) -> str:
    """Resolves actual final output `WxH` dimensions when chained `--upscaler` or `--latent-upscaler` ran."""
    if not upscaler_spec and not latent_upscaler_spec:
        return fallback_size
    try:
        info = probe_media_file(out_path)
        w = int(info.get("width") or 0)
        h = int(info.get("height") or 0)
        if w > 0 and h > 0:
            return f"{w}x{h}"
    except Exception:
        pass
    return _compute_pipeline_stage_sizes(
        fallback_size,
        latent_upscaler_spec=latent_upscaler_spec,
        latent_scale=latent_scale,
        upscaler_spec=upscaler_spec,
        upscaler_scale=scale,
        upscaler_family=upscaler_family,
    )["final_size"]


def _write_output_meta(out_path: Path, payload: dict[str, Any]) -> None:
    try:
        meta_path = out_path.with_suffix(".meta.json")
        meta_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


@app.get("/api/gallery")
def api_gallery(kind: str = "") -> dict[str, Any]:
    want = (kind or "").strip().lower()
    per_kind_limit = 40 if want in ("swap", "video", "image", "upscale") else 24
    items: list[dict[str, Any]] = []
    for folder, item_kind in (("swaps", "swap"), ("videos", "video"), ("images", "image"), ("upscales", "upscale")):
        if want in ("swap", "video", "image", "upscale") and item_kind != want:
            continue
        d = OUTPUT_DIR / folder
        if not d.is_dir():
            continue
        folder_items: list[dict[str, Any]] = []
        base_resolved = d.resolve()
        for p in d.rglob("*"):
            if not p.is_file() or p.suffix.lower() not in (".png", ".jpg", ".webp", ".mp4"):
                continue
            if p.name.endswith("_orig_ref.mp4") or _SEG_TMP_RE.search(p.name):
                continue
            try:
                rel_posix = p.resolve().relative_to(base_resolved).as_posix()
            except (ValueError, OSError):
                continue
            sub = "" if p.parent == d else p.parent.relative_to(d).as_posix() + "/"
            orig_pair = p.parent / f"{p.stem}_orig_ref.mp4"
            meta_file = p.with_suffix(".meta.json")
            meta_obj: dict[str, Any] = {}
            if meta_file.is_file():
                try:
                    meta_obj = json.loads(meta_file.read_text(encoding="utf-8"))
                except Exception:
                    meta_obj = {}
            gw, gh = 0, 0
            params_meta = meta_obj.get("params") if isinstance(meta_obj.get("params"), dict) else {}
            raw_sz = str(params_meta.get("size") or meta_obj.get("size") or "")
            if "x" in raw_sz.lower():
                try:
                    p_w, p_h = raw_sz.lower().split("x", 1)
                    gw, gh = int(p_w.strip()), int(p_h.strip())
                except (TypeError, ValueError):
                    gw, gh = 0, 0
            if (gw <= 0 or gh <= 0) and p.suffix.lower() in _IMAGE_EXTS:
                iw, ih, irot = _probe_image_dimensions(p)
                if iw > 0 and ih > 0:
                    gw, gh = (ih, iw) if irot in (90, 270) else (iw, ih)
            if gw <= 0 or gh <= 0:
                m_sz = _MEDIA_SIZE_TAG_RE.search(p.stem)
                if m_sz:
                    gw, gh = int(m_sz.group(1)), int(m_sz.group(2))
            if gw > 0 and gh > 0:
                g_aspect, _, g_orient = _classify_aspect_for_dimensions(gw, gh)
            else:
                g_aspect = str(params_meta.get("aspect") or ("9:16" if item_kind == "image" else "16:9"))
                g_orient = "portrait" if g_aspect in ("9:16", "3:4") else ("square" if g_aspect == "1:1" else "landscape")
            folder_items.append({
                "kind": item_kind,
                "name": p.name,
                "rel": rel_posix,
                "path": str(p),
                "url": f"/outputs/{folder}/{rel_posix}",
                "orig_url": f"/outputs/{folder}/{sub}{orig_pair.name}" if orig_pair.is_file() else "",
                "mtime": p.stat().st_mtime,
                "time_str": datetime.datetime.fromtimestamp(p.stat().st_mtime).strftime("%m-%d %H:%M"),
                "size_mb": round(p.stat().st_size / (1024**2), 2),
                "width": gw,
                "height": gh,
                "aspect": g_aspect,
                "orientation": g_orient,
                "meta": meta_obj,
            })
        folder_items.sort(key=lambda x: x["mtime"], reverse=True)
        items.extend(folder_items[:per_kind_limit])
    items.sort(key=lambda x: x["mtime"], reverse=True)
    return {"items": items}


@app.post("/api/gallery/delete")
def api_gallery_delete(req: DeleteGalleryReq) -> dict[str, Any]:
    folder_map = {"swap": "swaps", "video": "videos", "image": "images", "upscale": "upscales"}
    folder = folder_map.get(req.kind)
    if not folder:
        raise HTTPException(status_code=400, detail="无效的作品类型")
    rel_target = (req.rel or req.name or "").strip()
    if not rel_target or ".." in rel_target or rel_target.startswith(("/", "\\")) or Path(rel_target).is_absolute():
        raise HTTPException(status_code=400, detail="无效的文件名")
    base_dir = (OUTPUT_DIR / folder).resolve()
    target = (base_dir / rel_target).resolve()
    if not target.is_relative_to(base_dir) or target == base_dir or not target.is_file():
        raise HTTPException(status_code=404, detail="找不到指定作品文件")
    deleted: list[str] = []
    try:
        target.unlink()
        deleted.append(target.name)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"删除文件失败：{exc}") from exc
    meta_sidecar = target.with_suffix(".meta.json")
    if meta_sidecar.is_file():
        meta_sidecar.unlink(missing_ok=True)
    if req.kind == "swap":
        orig_pair = (target.parent / f"{target.stem}_orig_ref.mp4").resolve()
        if orig_pair.is_relative_to(base_dir) and orig_pair.is_file():
            orig_pair.unlink(missing_ok=True)
            deleted.append(orig_pair.name)
    return {"ok": True, "deleted": deleted}


@app.post("/api/open-folder")
def api_open_folder() -> dict[str, Any]:
    if os.name == "nt":
        subprocess.Popen(["explorer", str(OUTPUT_DIR)])
    return {"ok": True, "path": str(OUTPUT_DIR)}


def _llm_is_local(base_url: str) -> bool:
    try:
        host = (urlparse(base_url.strip()).hostname or "").lower()
    except Exception:
        return False
    return host in ("localhost", "127.0.0.1", "0.0.0.0", "::1") or host.endswith(".local")


def _llm_configured(cfg: dict[str, Any]) -> bool:
    base = (cfg.get("llm_api_base") or "").strip()
    key = (cfg.get("llm_api_key") or "").strip()
    return bool(base) and (bool(key) or _llm_is_local(base))


def _llm_chat_url(base_url: str) -> str:
    url = base_url.strip().rstrip("/")
    if not url.endswith("/chat/completions"):
        url = url + "/chat/completions"
    return url


def _llm_models_url(base_url: str) -> str:
    url = base_url.strip().rstrip("/")
    if url.endswith("/chat/completions"):
        url = url[: -len("/chat/completions")]
    if not url.endswith("/models"):
        url = url + "/models"
    return url


def _post_chat_completion(url: str, *, headers: dict[str, str], payload: dict[str, Any], timeout: int | float) -> requests.Response:
    """Adapt once per rejected option (max_completion_tokens / temperature); other errors return unchanged."""
    body = dict(payload)
    if (
        urlparse(url).hostname == "api.openai.com"
        and "max_tokens" in body
        and re.match(r"^(?:gpt-[5-9]|o[1-9])(?:[.-]|$)", str(body.get("model", "")))
    ):
        body["max_completion_tokens"] = body.pop("max_tokens")
    while True:
        response = requests.post(url, headers=headers, json=body, timeout=timeout)
        if response.status_code != 400:
            return response
        try:
            data = response.json()
        except ValueError:
            return response
        error = data.get("error") if isinstance(data, dict) else None
        if not isinstance(error, dict):
            return response
        param = error.get("param")
        message_text = str(error.get("message", "")).lower()
        if param == "max_tokens" and param in body and "max_completion_tokens" in message_text:
            body["max_completion_tokens"] = body.pop(param)
        elif param == "temperature" and param in body and (
            error.get("code") in ("unsupported_parameter", "unsupported_value")
            or "not supported" in message_text
            or "does not support" in message_text
        ):
            body.pop(param)
        else:
            return response


def _llm_headers(api_key: str) -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    k = api_key.strip()
    if k:
        headers["Authorization"] = f"Bearer {k}"
    return headers


def _extract_llm_content(data: dict[str, Any]) -> str:
    choices = data.get("choices") or []
    if not choices:
        return ""
    msg = choices[0].get("message") or {}
    content = msg.get("content")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = [str(p.get("text", "")) for p in content if isinstance(p, dict) and p.get("type") == "text"]
        return "\n".join(parts).strip()
    return ""


def _parse_llm_json(raw: str) -> dict[str, Any]:
    txt = re.sub(r"<think>.*?</think>", "", raw or "", flags=re.S | re.I).strip()
    m_fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", txt, flags=re.S | re.I)
    if m_fence:
        txt = m_fence.group(1).strip()
    else:
        s_idx = txt.find("{")
        e_idx = txt.rfind("}")
        if s_idx != -1 and e_idx > s_idx:
            txt = txt[s_idx : e_idx + 1]
    obj = json.loads(txt)
    if not isinstance(obj, dict):
        raise ValueError("JSON root is not an object")
    return obj


def _ensure_upload_path(raw_path: str) -> Path:
    """Allows uploaded media as well as outputs/images|videos|swaps|upscales for seamless cross-panel handoff."""
    p = Path(raw_path.strip()).resolve()
    allowed_roots = [
        (OUTPUT_DIR / "uploads").resolve(),
        (OUTPUT_DIR / "images").resolve(),
        (OUTPUT_DIR / "videos").resolve(),
        (OUTPUT_DIR / "swaps").resolve(),
        (OUTPUT_DIR / "upscales").resolve(),
    ]
    if not any(_is_within(p, r) for r in allowed_roots):
        raise HTTPException(status_code=400, detail="仅支持当前工作台已上传或已生成的素材文件")
    if not p.is_file():
        raise HTTPException(status_code=404, detail="找不到指定的素材文件，请重新上传")
    return p


def _is_within(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def _image_to_data_uri(img_path: Path, max_side: int = 1024) -> str:
    ffmpeg = find_tool("ffmpeg")
    ext = img_path.suffix.lower()
    need_resize = bool(ffmpeg) and (img_path.stat().st_size > 900_000 or ext not in (".jpg", ".jpeg", ".png", ".webp"))
    if need_resize:
        tmp_jpg = OUTPUT_DIR / "cache" / f"_vlm_{os.getpid()}_{int(time.time() * 1000)}.jpg"
        try:
            proc = subprocess.run(
                [
                    ffmpeg, "-y", "-v", "error", "-i", str(img_path),
                    "-vf", f"scale='if(gt(iw,ih),min({max_side},iw),-2)':'if(gt(iw,ih),-2,min({max_side},ih))'",
                    "-q:v", "4", "-frames:v", "1", str(tmp_jpg),
                ],
                capture_output=True,
                timeout=15,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            if proc.returncode == 0 and tmp_jpg.is_file() and tmp_jpg.stat().st_size > 0:
                return "data:image/jpeg;base64," + base64.b64encode(tmp_jpg.read_bytes()).decode("ascii")
        except Exception:
            pass
        finally:
            tmp_jpg.unlink(missing_ok=True)
    mime = mimetypes.guess_type(str(img_path))[0] or "image/jpeg"
    if not mime.startswith("image/"):
        mime = "image/jpeg"
    return f"data:{mime};base64," + base64.b64encode(img_path.read_bytes()).decode("ascii")


_FRAME_LABEL_FONTS = (
    "C:/Windows/Fonts/consola.ttf",
    "C:/Windows/Fonts/arial.ttf",
    "C:/Windows/Fonts/msyh.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
)


def _frame_label_font() -> str:
    for p in _FRAME_LABEL_FONTS:
        if Path(p).is_file():
            return p.replace("\\", "/").replace(":", "\\:")
    return ""


def _shot_frame_stamps(duration: float) -> list[float]:
    """Samples adaptive time-ordered frame stamps across a guide clip (1 / 6 / 9 / 12 frames)."""
    dur = float(duration or 0.0)
    if dur <= 1.5:
        return [0.0]
    n = 6 if dur <= 5.0 else (9 if dur <= 15.0 else 12)
    return [max(0.0, dur * (0.02 + 0.96 * i / max(1, n - 1))) for i in range(n)]


def _video_frames_to_data_uri(video_path: Path) -> str:
    """Renders a time-ordered contact-sheet grid from source video with optional timestamp labels."""
    ffmpeg = find_tool("ffmpeg")
    if not ffmpeg:
        raise HTTPException(status_code=400, detail="抽取视频画面需要 FFmpeg，请先在顶部『模型管家』一键配置。")
    meta = probe_media_file(video_path)
    width, height = int(meta.get("width") or 0), int(meta.get("height") or 0)
    portrait = height > width
    full_dur = float(meta.get("duration") or 0.0)
    stamps = _shot_frame_stamps(full_dur)
    n = len(stamps)
    cols = 3 if n <= 9 else 4
    rows = (n + cols - 1) // cols
    if portrait:
        cell_w, cell_h = (288, 512) if cols == 3 else (216, 384)
    else:
        cell_w, cell_h = (448, 252) if cols == 3 else (336, 189)
    bar, head = 24, 42
    fs = 14 if cell_w >= 288 else 11
    inputs: list[str] = []
    for ts in stamps:
        inputs += ["-ss", f"{ts:.2f}", "-i", str(video_path)]
    fit = (
        f"scale={cell_w}:{cell_h}:force_original_aspect_ratio=decrease,"
        f"pad={cell_w}:{cell_h}:(ow-iw)/2:(oh-ih)/2,setsar=1"
    )
    font = _frame_label_font()

    def _build_graph(with_labels: bool) -> str:
        parts: list[str] = []
        for idx, ts in enumerate(stamps):
            cell = f"[{idx}:v]{fit}"
            if with_labels and font:
                cell += (
                    f",pad={cell_w}:{cell_h + bar}:0:{bar}:color=0x141414"
                    f",drawtext=fontfile='{font}':text='{idx + 1}/{n} t={ts:.1f}s':x=6:y=5:fontsize={fs}:fontcolor=white"
                )
            parts.append(cell + f"[f{idx}];")
        graph = "".join(parts) + "".join(f"[f{idx}]" for idx in range(n))
        cell_h_eff = cell_h + (bar if (with_labels and font) else 0)
        if n > 1:
            layout = "|".join(f"{(i % cols) * cell_w}_{(i // cols) * cell_h_eff}" for i in range(n))
            graph += f"xstack=inputs={n}:layout={layout}:fill=0x141414"
        else:
            graph = graph.rstrip(";")
        if with_labels and font:
            total_w = cols * cell_w
            total_h = rows * cell_h_eff + head
            graph += (
                f",pad={total_w}:{total_h}:0:{head}:color=0x0b0b0b,"
                f"drawtext=fontfile='{font}':text='SAME VIDEO - SAME PERSON - TIME ORDER L->R TOP->DOWN':"
                f"x=8:y=12:fontsize=12:fontcolor=0x9fe8ff"
            )
        return graph

    tmp_jpg = OUTPUT_DIR / "cache" / f"_vlm_{os.getpid()}_{int(time.time() * 1000)}.jpg"
    try:
        proc = None
        for attempt in (("labels", "plain") if font else ("plain",)):
            graph = _build_graph(attempt == "labels")
            proc = subprocess.run(
                [ffmpeg, "-y", "-v", "error", *inputs, "-filter_complex", graph, "-q:v", "2", "-frames:v", "1", str(tmp_jpg)],
                capture_output=True,
                timeout=45,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            if proc.returncode == 0 and tmp_jpg.is_file() and tmp_jpg.stat().st_size > 0:
                return "data:image/jpeg;base64," + base64.b64encode(tmp_jpg.read_bytes()).decode("ascii")
        raise HTTPException(status_code=500, detail="从原视频抽取画面失败，请确认视频文件完整。")
    finally:
        tmp_jpg.unlink(missing_ok=True)


_LINT_NEG_RE = re.compile(
    r"(?<![\w-])(never|not|no|without|cannot|can't|don't|do not|avoid|must not|"
    r"不要|不许|禁止|不能|不得|切勿|千万别)(?![\w-])",
    re.I,
)
_LINT_APPEAR_RE = re.compile(
    r"(face|hair|hairstyle|skin|complexion|garment|garments|clothing|outfit|costume|dress|robe|"
    r"accessories|accessory|blouse|skirt|apron|sleeve|collar|necklace|shoe|shoes)",
    re.I,
)
_LINT_SECTION_RE = re.compile(
    r"(subject_definitions|summary|retention_analysis|detailed_description|integrated_multimodal_description|"
    r"overall_soundscape|non_diegetic_music)\s*[:：]",
    re.I,
)
_LINT_ANCHOR_RE = re.compile(
    r"(?i)(appearance\s+is\s+decided\s+by\s+<picture\s*\d+>\s*alone[:：]?[^.]*\.?|"
    r"face,\s*hair,\s*skin,\s*body\s+proportions[^.]*\.?|"
    r"rebuilt\s+from\s+<picture\s*\d+>[^.]*\.?)"
)
_PERF_LEAK_RE = re.compile(
    r"\b(?:mannequin|dummy|white model|gray model|grey model|original performer|source actor|"
    r"白模|灰模|假人|木偶|原演员)\b",
    re.I,
)


def _scrub_performer(text: str) -> str:
    """Removes leaked source-performer/mannequin sentences from candidate descriptions."""
    if not text or not text.strip():
        return ""
    parts = re.split(r"(?<=[.!?。！？])\s+", text.strip())
    kept = [s.strip() for s in parts if s.strip() and not _PERF_LEAK_RE.search(s)]
    return " ".join(kept).strip()


def _inline_phrase(text: str) -> str:
    s = re.sub(r"\s+", " ", (text or "").strip()).rstrip(".,;:")
    return (s[0].lower() + s[1:]) if len(s) > 1 and s[0].isupper() and not s[:2].isupper() else s


def _strip_lint_anchor(s: str) -> str:
    return _LINT_ANCHOR_RE.sub(" ", s or "")


def _lint_prompt_density(
    text: str,
    *,
    cfg: float = 1.0,
    is_viggle_edit: bool = False,
) -> list[str]:
    """Non-blocking slot-density check respecting CFG<=1 positivity and Viggle edit exclusion."""
    body = (text or "").strip()
    if not body:
        return []
    warns: list[str] = []
    if float(cfg or 1.0) <= 1.0:
        scan = body
        for safe in ("without any rewrite", "without modifying", "are not retained", "is not retained", "remain intact", "no rewrite"):
            scan = re.sub(re.escape(safe), " ", scan, flags=re.I)
        negs = [m.group(1) for m in _LINT_NEG_RE.finditer(scan) if m.group(1).strip().upper() not in ("N/A", "NA")]
        if negs:
            uniq = sorted({n.lower() for n in negs})
            warns.append(
                f"提示词密度体检：检测到 {len(negs)} 处否定表述（{'、'.join(uniq[:5])}）。在 CFG≤1 时引擎易将否定词反向执行，建议改用正向限定（如 only / exactly as in <Picture N>）。"
            )
    if is_viggle_edit:
        return warns

    dd = ""
    m = re.search(r"(?:detailed_description|integrated_multimodal_description)\s*[:：]", body, re.I)
    if m:
        tail = body[m.end():]
        m2 = re.search(r"\n\s*(?:overall_soundscape|non_diegetic_music)\s*[:：]", tail, re.I)
        dd = tail[:m2.start()] if m2 else tail
    per_shot = 0
    for line in dd.splitlines():
        if re.match(r"\s*\[?\s*Shot\s*\d+\]?", line, re.I) and _LINT_APPEAR_RE.search(_strip_lint_anchor(line)):
            per_shot += 1
    if per_shot >= 2:
        warns.append(
            f"提示词密度体检：{per_shot} 个分镜段重复描写脸型/服装外观，易引发人物稀释；外观只写在 subject_definitions 一处即可。"
        )
    marks = list(_LINT_SECTION_RE.finditer(body))
    appear_segs = 0
    for idx, mk in enumerate(marks):
        end = marks[idx + 1].start() if idx + 1 < len(marks) else len(body)
        if _LINT_APPEAR_RE.search(_strip_lint_anchor(body[mk.end():end])):
            appear_segs += 1
    if appear_segs >= 4:
        warns.append(
            f"提示词密度体检：外观描写分散在 {appear_segs} 个区块，长镜头后半段易丢失服装细节，建议集中到 subject_definitions。"
        )
    return warns


def _split_watch_meta(raw: str) -> tuple[dict[str, Any], str]:
    text = (raw or "").strip()
    meta: dict[str, Any] = {}
    lines = text.splitlines()
    if lines:
        first = lines[0].strip()
        m = re.match(r"^(?:META\s*[:：]?\s*)(\{.*\})\s*$", first, re.I)
        if m:
            try:
                parsed = json.loads(m.group(1))
                if isinstance(parsed, dict):
                    meta = parsed
            except Exception:
                pass
            text = "\n".join(lines[1:]).strip()
    return meta, text


def _looks_turnaround(img_path: Path) -> bool:
    try:
        from PIL import Image
        with Image.open(img_path) as im:
            w, h = im.size
        return w > 0 and h > 0 and (w / h) >= 2.2
    except Exception:
        return False


def _six_analysis_json(raw: str) -> dict[str, Any] | None:
    cleaned = _clean_model_output(raw)
    _, rest = _split_watch_meta(cleaned)
    cand = rest or cleaned
    try:
        obj = json.loads(cand)
        if isinstance(obj, dict) and ("shots" in obj or "cast" in obj or "scene" in obj):
            return obj
    except Exception:
        pass
    m = re.search(r"\{[\s\S]*\}", cand)
    if m:
        try:
            obj = json.loads(m.group(0))
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    return None


def _parse_six_analysis_text(raw: str) -> dict[str, Any]:
    an: dict[str, Any] = {"cast": [], "shots": []}
    for line in _clean_model_output(raw).splitlines():
        s = line.strip()
        if not s:
            continue
        if re.match(r"^style\s*:", s, re.I):
            an["style"] = re.split(r":", s, 1)[1].strip()
        elif re.match(r"^scene\s*:", s, re.I):
            an["scene"] = re.split(r":", s, 1)[1].strip()
        elif re.match(r"^soundscape\s*:", s, re.I):
            an["soundscape"] = re.split(r":", s, 1)[1].strip()
        elif re.match(r"^music\s*:", s, re.I):
            an["music"] = re.split(r":", s, 1)[1].strip()
        elif m := re.match(r"^cast\s*(\d+)\s*:\s*(.+)$", s, re.I):
            an["cast"].append({"pic": int(m.group(1)), "desc": m.group(2).strip()})
        elif m := re.match(r"^shot\s*\d+\s*:\s*(.+)$", s, re.I):
            an["shots"].append({"action": m.group(1).strip()})
    return an


def _compose_six_section(
    an: dict[str, Any],
    pic_count: int,
    *,
    keep_bg: bool = True,
    keep_audio: bool = True,
    char_type: str = "realistic",
    is_turnaround: bool = False,
) -> str:
    """Programmatically assembles an official 6-section Ref2VA swap prompt from structured analysis."""
    desc_by_pic: dict[int, str] = {}
    for item in (an.get("cast") or []):
        if not isinstance(item, dict):
            continue
        try:
            idx = int(item.get("pic"))
        except Exception:
            continue
        d = _scrub_performer(str(item.get("desc") or "").strip())
        if d:
            desc_by_pic[idx] = d if d.endswith(".") else f"{d}."
    n_cast = max([pic_count] + list(desc_by_pic.keys()))
    subs = [f"<Subject {i}>" for i in range(1, n_cast + 1)]

    style = _inline_phrase(_scrub_performer(str(an.get("style") or ""))) or "the same visual style as <Video 1>"
    scene = _inline_phrase(str(an.get("scene") or ""))
    soundscape = _scrub_performer(_inline_phrase(str(an.get("soundscape") or "")))
    music_raw = re.sub(r"\s+", " ", str(an.get("music") or "").strip())
    music = "N/A" if (not music_raw or re.match(r"^n\s*/?\s*a\b", music_raw, re.I)) else _inline_phrase(music_raw)

    prop_note = (
        " Preserve original compact 3D cartoon head-to-body proportions."
        if char_type == "cartoon_3d"
        else (" Keep authentic anime styling and proportions." if char_type == "anime" else "")
    )
    turn_note = " Render only ONE unified character from the multi-view sheet." if is_turnaround else ""
    env_phrase = "scene, background, lighting, props, framing, lens and camera movement" if keep_bg else "framing, lens, camera movement and motion timing"

    out: list[str] = ["subject_definitions:"]
    for i in range(1, n_cast + 1):
        desc = desc_by_pic.get(i) or f"the character shown in <Picture {i}>."
        out.append(
            f"<Subject {i}> is the character from <Picture {i}>. {desc} "
            f"Appearance is decided by <Picture {i}> alone: face, hair, skin, body proportions, garments and accessories "
            f"are rebuilt exclusively from <Picture {i}> across every frame.{prop_note}{turn_note}"
        )
    out.append(
        "<Video 1> is the source reference video supplying motion and camera trajectory, in which performers are replaced by "
        + ", ".join(subs)
        + " matching each corresponding reference image."
    )
    if keep_audio:
        out.append("<Audio 1> is the original audio track of <Video 1> reused continuously.")

    out += [
        "",
        "summary:",
        f"[video editing + reference generation{' + audio reuse' if keep_audio else ''}] "
        f"The target video is an edited version of <Video 1>. Replace the source performer(s) with {', '.join(subs)} "
        f"from frame 1 through the final frame; the {env_phrase} follow <Video 1>.",
        "",
        "retention_analysis:",
    ]
    for i in range(1, n_cast + 1):
        out.append(
            f"<Subject {i}> (every shot): fully_preserved - the face, hair, skin, body proportions, outfit and accessories from <Picture {i}>."
        )
    out.append(
        f"<Video 1> ({env_phrase}): {'fully_preserved' if keep_bg else 'weak_reference'} - layout, timing and motion trajectory follow <Video 1>."
    )
    if keep_audio:
        out.append("<Audio 1>: fully_copy - the original synchronized audio of <Video 1> is preserved intact.")

    out += ["", "detailed_description:"]
    stage_txt = (
        f"the setting follows {scene}"
        if (keep_bg and scene)
        else ("the setting matches <Video 1>" if keep_bg else "the motion staging follows <Video 1>")
    )
    out.append(
        f"The target video features {style}. {', '.join(subs)} appear from the opening frame onwards, "
        f"consistent in wide shots and close-ups alike; {stage_txt}."
    )
    shots = [s for s in (an.get("shots") or []) if isinstance(s, dict)][:4]
    if not shots:
        shots = [{"framing": "The same framing as <Video 1>", "camera": "matching camera movement", "action": "performing the action sequence from <Video 1>", "sound": ""}]
    for idx, sh in enumerate(shots, 1):
        segs = [
            str(sh.get("framing") or "").strip(),
            str(sh.get("camera") or "").strip(),
            _scrub_performer(str(sh.get("action") or "").strip()),
        ]
        body = ". ".join(x.rstrip(".") for x in segs if x) or "The performance follows <Video 1>"
        snd = str(sh.get("sound") or "").strip()
        out.append(f"[Shot {idx}] {body}." + (f" {snd}" if snd else ""))
    if keep_audio:
        out.append("The synchronized original audio of <Audio 1> continues uninterrupted.")

    out += [
        "",
        "overall_soundscape:",
        soundscape or ("The original audio of <Audio 1> and natural room ambience match <Video 1>." if keep_audio else "Natural physical motion sounds and ambient atmosphere."),
        "",
        "non_diegetic_music:",
        music,
    ]
    return "\n".join(out).strip()


@app.post("/api/swap/watch-prompt")
def api_swap_watch_prompt(req: SwapWatchReq) -> dict[str, Any]:
    """One-click analyze-then-assemble swap prompt generator from reference images + video grid."""
    if (req.swap_engine or "").strip().lower() == "viggle_edit":
        raise HTTPException(status_code=400, detail="Viggle 视频编辑模式不使用人物替换看片写词，请改用『AI 写词 / 扩写』。")
    cfg = load_config()
    if not _llm_configured(cfg):
        raise HTTPException(status_code=400, detail="尚未配置大模型接口，请到右上角『设置』填写支持看图的模型。")
    if not req.role_image.strip():
        raise HTTPException(status_code=400, detail="请先上传目标人物参考图。")
    if not req.guide_video.strip():
        raise HTTPException(status_code=400, detail="请先上传原动作视频，看片写词需要视频画面。")
    model_name = (cfg.get("llm_model") or "").strip()
    if not model_name:
        raise HTTPException(status_code=400, detail="请先在『设置』填写支持看图的模型名称。")

    role_path = _ensure_upload_path(req.role_image)
    vid_path = _ensure_upload_path(req.guide_video)
    extra_paths = [_ensure_upload_path(x) for x in req.extra_images[:6] if str(x).strip()]
    pic_count = 1 + len(extra_paths)

    content: list[dict[str, Any]] = [
        {"type": "text", "text": "<Picture 1> (New replacement character reference):"},
        {"type": "image_url", "image_url": {"url": _image_to_data_uri(role_path, max_side=640)}},
    ]
    for i, ep in enumerate(extra_paths, 2):
        content.append({"type": "text", "text": f"<Picture {i}> (Supplementary character/outfit reference):"})
        content.append({"type": "image_url", "image_url": {"url": _image_to_data_uri(ep, max_side=640)}})
    content.append({"type": "text", "text": "<Video 1> sampled frame grid (chronological L->R top->bottom):"})
    content.append({"type": "image_url", "image_url": {"url": _video_frames_to_data_uri(vid_path)}})
    if (req.notes or "").strip():
        content.append({"type": "text", "text": f"Additional user notes: {req.notes.strip()}"})

    style_mode = (req.prompt_style or "h3_6section").strip().lower()
    if style_mode == "h3_6section":
        sys_prompt = (
            "You analyze character-swap assets for MiniMax-H3 Ref2VA and return STRICT JSON only (no markdown fences).\n"
            f"Images supplied: <Picture 1..{pic_count}> = replacement character(s); last image = <Video 1> sampled frame grid.\n"
            "CRITICAL: Describe character appearance ONLY from <Picture N>, and NEVER describe the original source performer's appearance or clothing inside scene/shots.\n"
            "Use positive wording only (avoid 'never/not/no/without').\n"
            'Return JSON with keys:\n'
            '- "char_type": "realistic" | "cartoon_3d" | "anime"\n'
            '- "is_turnaround": boolean (true only if <Picture 1> is a multi-view turnaround sheet)\n'
            '- "target_desc": short phrase identifying who to replace in multi-person shots, or "" for solo shots\n'
            '- "style": concise visual look phrase (e.g. "live-action photorealistic footage")\n'
            '- "scene": setting and lighting description of <Video 1>\n'
            '- "cast": [{"pic": 1, "desc": "25-40 word English description of visible face, hair, outfit and accessories in <Picture 1>"}]\n'
            '- "shots": [{"framing": "...", "camera": "...", "action": "motion and timing in <Video 1> without naming original performer traits", "sound": "..."}]\n'
            '- "soundscape": concise ambient sound description\n'
            '- "music": "N/A"'
        )
    else:
        multi_rule = (
            f"You have <Picture 1..{pic_count}>."
            if pic_count > 1
            else "CRITICAL: Only ONE reference image <Picture 1> exists; describe only <Subject 1> / <Picture 1> and use ZERO <Picture 2> tags."
        )
        sys_prompt = (
            "Write a concise single-paragraph English prompt for MiniMax-H3 character swap. Use positive wording only.\n"
            + multi_rule
            + "\nOutput line 1 strictly as: META "
            + '{"char_type":"realistic|cartoon_3d|anime","is_turnaround":false,"target_desc":""}\n'
            + "Then blank line and ONE concise prompt starting with 'Replace ... in <Video 1> with the character from <Picture 1>, ...', "
            + "describing <Picture 1>'s visible outfit/hair and <Video 1>'s motion/setting without describing the source actor's clothes."
        )

    try:
        resp = _post_chat_completion(
            _llm_chat_url(cfg["llm_api_base"]),
            headers=_llm_headers(cfg.get("llm_api_key", "")),
            payload={
                "model": model_name,
                "messages": [{"role": "system", "content": sys_prompt}, {"role": "user", "content": content}],
                "temperature": 0.25,
                "max_tokens": 3000,
            },
            timeout=90,
        )
    except requests.exceptions.Timeout as exc:
        raise HTTPException(status_code=504, detail="看片写词超时（90秒），请重试。") from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"调用大模型接口失败：{exc}") from exc
    if not resp.ok:
        raise _vision_error(resp, model_name)

    raw_out = _clean_model_output(_extract_llm_content(resp.json()))
    if not raw_out:
        raise HTTPException(status_code=502, detail="视觉模型返回了空内容，请重试。")

    meta_out: dict[str, Any] = {"char_type": "realistic", "is_turnaround": _looks_turnaround(role_path), "target_desc": ""}
    if style_mode == "h3_6section":
        an = _six_analysis_json(raw_out) or _parse_six_analysis_text(raw_out)
        if an.get("char_type") in ("realistic", "cartoon_3d", "anime"):
            meta_out["char_type"] = an["char_type"]
        if isinstance(an.get("is_turnaround"), bool):
            meta_out["is_turnaround"] = an["is_turnaround"] or meta_out["is_turnaround"]
        if isinstance(an.get("target_desc"), str):
            meta_out["target_desc"] = re.sub(r"^(the|a|an)\s+", "", an["target_desc"].strip(), flags=re.I)
        final_prompt = _compose_six_section(
            an,
            pic_count,
            keep_bg=bool(req.keep_bg),
            keep_audio=bool(req.keep_audio),
            char_type=meta_out["char_type"],
            is_turnaround=bool(meta_out["is_turnaround"]),
        )
    else:
        parsed_meta, clean_body = _split_watch_meta(raw_out)
        if parsed_meta.get("char_type") in ("realistic", "cartoon_3d", "anime"):
            meta_out["char_type"] = parsed_meta["char_type"]
        if isinstance(parsed_meta.get("is_turnaround"), bool):
            meta_out["is_turnaround"] = parsed_meta["is_turnaround"] or meta_out["is_turnaround"]
        if isinstance(parsed_meta.get("target_desc"), str):
            meta_out["target_desc"] = re.sub(r"^(the|a|an)\s+", "", parsed_meta["target_desc"].strip(), flags=re.I)
        final_prompt = clean_body

    lint_warnings = _lint_prompt_density(final_prompt, cfg=1.0, is_viggle_edit=False)
    return {
        "ok": True,
        "prompt": final_prompt,
        "meta": meta_out,
        "lint_warnings": lint_warnings,
        "model": model_name,
    }


_VISION_MODEL_HINT = "请到右上角『设置』换成支持看图的模型（如 qwen-vl-max、glm-4.5v、gpt-4o-mini）。"


def _vision_error(resp: requests.Response, model_name: str) -> HTTPException:
    snippet = resp.text[:200].strip()
    if resp.status_code in (400, 404, 422):
        return HTTPException(
            status_code=400,
            detail=f"当前模型「{model_name}」不支持看图或名称有误。{_VISION_MODEL_HINT}（返回 {resp.status_code}：{snippet}）",
        )
    return HTTPException(status_code=502, detail=f"视觉模型返回错误 ({resp.status_code})：{snippet}")


@app.post("/api/llm/test")
def api_llm_test(req: LlmTestReq) -> dict[str, Any]:
    cfg = load_config()
    base = (req.llm_api_base or cfg.get("llm_api_base") or "").strip()
    key = (req.llm_api_key if req.llm_api_key != "" else (cfg.get("llm_api_key") or "")).strip()
    model = (req.llm_model or cfg.get("llm_model") or "").strip()
    if not base:
        raise HTTPException(status_code=400, detail="请先填写接口地址（Base URL）")
    if not key and not _llm_is_local(base):
        raise HTTPException(status_code=400, detail="请填写 API Key（本地 Ollama / LM Studio 可留空）")
    if not model:
        raise HTTPException(status_code=400, detail="请先填写模型名称")

    t0 = time.monotonic()
    try:
        resp = _post_chat_completion(
            _llm_chat_url(base),
            headers=_llm_headers(key),
            payload={"model": model, "messages": [{"role": "user", "content": "Reply with OK only."}], "max_tokens": 64, "temperature": 0},
            timeout=30,
        )
    except requests.exceptions.Timeout as exc:
        raise HTTPException(status_code=504, detail="连接超时（30秒），请检查网络或接口地址。") from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"无法连接到接口：{exc}") from exc

    latency_ms = int((time.monotonic() - t0) * 1000)
    if resp.status_code == 401:
        raise HTTPException(status_code=502, detail="鉴权失败 (401)：API Key 无效或已过期。")
    if resp.status_code == 404:
        raise HTTPException(status_code=502, detail="路径或模型不存在 (404)：请检查 Base URL 和模型名。")
    if not resp.ok:
        raise HTTPException(status_code=502, detail=f"接口返回错误 ({resp.status_code})：{resp.text[:200].strip()}")
    try:
        data = resp.json()
    except Exception as exc:
        raise HTTPException(status_code=502, detail="接口返回的不是有效 JSON。") from exc
    return {"ok": True, "model": data.get("model") or model, "reply": _extract_llm_content(data)[:60], "latency_ms": latency_ms}


@app.post("/api/llm/models")
def api_llm_models(req: LlmModelsReq) -> dict[str, Any]:
    cfg = load_config()
    base = (req.llm_api_base or cfg.get("llm_api_base") or "").strip()
    key = (req.llm_api_key if req.llm_api_key != "" else (cfg.get("llm_api_key") or "")).strip()
    if not base:
        raise HTTPException(status_code=400, detail="请先填写接口地址（Base URL）")
    if not key and not _llm_is_local(base):
        raise HTTPException(status_code=400, detail="请先填写 API Key")
    try:
        resp = requests.get(_llm_models_url(base), headers=_llm_headers(key), timeout=15)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"拉取模型列表失败：{exc}") from exc
    if not resp.ok:
        raise HTTPException(status_code=502, detail=f"该服务商不支持拉取模型列表 ({resp.status_code})，请手动填写模型名称。")
    try:
        data = resp.json()
        raw_items = data.get("data") if isinstance(data, dict) else (data if isinstance(data, list) else [])
        ids = {str(m.get("id") or m.get("name") or "").strip() for m in raw_items if isinstance(m, dict)}
        models = sorted(i for i in ids if i)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"解析模型列表失败：{exc}") from exc
    return {"ok": True, "models": models[:300]}


@app.post("/api/analyze-media")
def api_analyze_media(req: AnalyzeMediaReq) -> dict[str, Any]:
    cfg = load_config()
    if not _llm_configured(cfg):
        raise HTTPException(status_code=400, detail="尚未配置大模型接口，请到右上角『设置』填写支持看图的模型。")
    model_name = (cfg.get("llm_model") or "").strip()
    has_role = bool(req.role_image.strip())
    has_video = bool(req.guide_video.strip())
    if not model_name:
        raise HTTPException(status_code=400, detail="请先在『设置』填写模型名称。")
    if not has_role and not has_video:
        raise HTTPException(status_code=400, detail="请先上传角色参考图或原动作视频。")

    strict = "Return STRICT JSON only — no markdown fences, no commentary. "
    if has_role:
        path = _ensure_upload_path(req.role_image)
        image_uri = _image_to_data_uri(path)
        sys_prompt = (
            "You help fill in a character-swap form for a video generation model. The image is the reference of the NEW "
            "character that will replace a person in a video. " + strict +
            "Keys:\n"
            '- "role_desc": concise English description (20-40 words) of the visible traits that distinguish this character: '
            "gender and age impression, hair or headwear, every clothing layer with its color, notable accessories, body type. "
            "For cartoons, mascots or anime also give proportions and rendering style. "
            "Only describe what is visible; do not describe the background; do not write tags like <Picture 1>.\n"
            '- "char_type": "realistic", "cartoon_3d" or "anime".\n'
            '- "is_turnaround": true only if the image is a multi-view character sheet showing the same character several times.\n'
            '- "crop_warning": if the image looks like an uncropped phone screenshot, a short Chinese tip; otherwise "".'
        )
        user_content: Any = [
            {"type": "text", "text": "Describe the character in this reference image."},
            {"type": "image_url", "image_url": {"url": image_uri}},
        ]
    else:
        path = _ensure_upload_path(req.guide_video)
        image_uri = _video_frames_to_data_uri(path)
        sys_prompt = (
            "You help fill in a character-swap form. The image shows frames from the SOURCE video where ONE person will be replaced. "
            + strict +
            "Keys:\n"
            '- "target_desc": an English phrase, without a leading article, singling out the person to replace (clothing, colors, position). '
            'If only one person appears, return "".\n'
            '- "shot_note": one short Chinese sentence (40 chars max) naming who you picked, or "单人镜头，替换对象留空即可".'
        )
        user_content = [
            {"type": "text", "text": "Who in these source-video frames should be replaced?"},
            {"type": "image_url", "image_url": {"url": image_uri}},
        ]

    try:
        resp = _post_chat_completion(
            _llm_chat_url(cfg["llm_api_base"]),
            headers=_llm_headers(cfg.get("llm_api_key", "")),
            payload={
                "model": model_name,
                "messages": [
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": user_content},
                ],
                "temperature": 0.2,
                "max_tokens": 1200,
            },
            timeout=60,
        )
    except requests.exceptions.Timeout as exc:
        raise HTTPException(status_code=504, detail="看图识别超时（60秒），请重试。") from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"调用大模型接口失败：{exc}") from exc
    if not resp.ok:
        raise _vision_error(resp, model_name)

    raw_text = _extract_llm_content(resp.json())
    try:
        parsed = _parse_llm_json(raw_text)
    except Exception as exc:
        raise HTTPException(status_code=502, detail="模型返回内容不是有效 JSON，请重试或更换视觉模型。") from exc

    if has_role:
        char_type = str(parsed.get("char_type") or "").strip().lower()
        return {
            "ok": True,
            "model": model_name,
            "role_desc": str(parsed.get("role_desc") or "").strip(),
            "char_type": char_type if char_type in ("realistic", "cartoon_3d", "anime") else "realistic",
            "is_turnaround": str(parsed.get("is_turnaround")).strip().lower() in ("true", "1", "yes"),
            "crop_warning": str(parsed.get("crop_warning") or "").strip(),
        }
    target_desc = str(parsed.get("target_desc") or "").strip()
    return {
        "ok": True,
        "model": model_name,
        "target_desc": re.sub(r"^(the|a|an)\s+", "", target_desc, flags=re.I) if target_desc else "",
        "shot_note": str(parsed.get("shot_note") or "").strip(),
    }


def _clean_model_output(text: str) -> str:
    t = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S | re.I).strip()
    t = re.sub(r"^```[a-zA-Z]*\s*", "", t)
    t = re.sub(r"\s*```\s*$", "", t)
    return t.strip()


def _build_h3_video_prompt_rules(seconds: float, req_beats: int, *, is_multiref: bool = False) -> str:
    """Official MiniMax-H3 (sfumato-ai/tela) prompt rules: duration pacing, [Shot N], verbatim <d> dialogue, N/A music, and strict || beat control."""
    sec_val = max(1.0, float(seconds or 5.0))
    eff_sec = seconds_to_h3_frames(sec_val) / 24.0
    body_field = "detailed_description" if is_multiref else "integrated_multimodal_description"
    if req_beats >= 2:
        beat_dur = sec_val / float(req_beats)
        window_rule = (
            f"Multi-window rule: output EXACTLY {req_beats} sequential window prompts separated by ' || ' "
            f"(~{beat_dur:.1f}s each). Each beat must be a complete self-contained prompt block continuing seamlessly "
            "from where the previous beat ended—NEVER repeat events or scenes from earlier beats."
        )
    else:
        window_rule = (
            f"Single-pass rule: output ONE continuous prompt for the entire {sec_val:g}s video. "
            "Do NOT insert '||' separators and do NOT split the prompt into separate windows."
        )
    return (
        f"Target duration: {sec_val:g}s (actual {eff_sec:.2f}s at 24fps). Pace camera motion, physical actions, and dialogue naturally for this exact duration without repeating scenes. "
        f"Start {body_field} with '[Shot 1]' stating the visual style and opening framing (no timestamp on Shot 1). "
        f"If an intra-clip scene cut happens, write '[Shot 2] At 00:xx.xxx, the camera cuts to ...' with a strictly increasing timestamp within {eff_sec:.2f}s. "
        "Dialogue rule: assign stable speaker IDs like (S1), (S2) and format spoken lines as: (S1) says: <d>[Language] verbatim line</d> "
        "(e.g., <d>[Chinese] 报警！</d> or <d>[English] Wait!</d>). Keep spoken dialogue ONLY in its original language verbatim—"
        "NEVER translate it, NEVER append parenthetical English translations like (\"Call the police!\"), and NEVER repeat the line. "
        "overall_soundscape: 1–3 concise English sentences for ambient sound and physical foley only (do not repeat dialogue). "
        "non_diegetic_music: write 'N/A' UNLESS the user explicitly requests background music / BGM / score. "
        + window_rule
    )


def _execute_h3_skill_chat(
    *,
    cfg: dict[str, Any],
    model_name: str,
    route: H3SkillRoute,
    task_instruction: str,
    runtime_rules: str,
    user_content: Any,
    eff_sec: float,
    req_beats: int,
    timeout: int,
    use_vision_error: bool = False,
) -> tuple[str, dict[str, Any]]:
    """Run an H3 prompt generation/rewrite using the bundled official skill with validation + 1 retry."""
    try:
        sys_prompt = build_h3_system_prompt(
            route=route,
            task_instruction=task_instruction,
            runtime_rules=runtime_rules,
            eff_sec=eff_sec,
            req_beats=req_beats,
        )
    except H3SkillError as exc:
        raise HTTPException(
            status_code=500,
            detail=f"MiniMax-H3 官方写词规范缺失或不可读取：{exc}",
        ) from exc

    url = _llm_chat_url(cfg["llm_api_base"])
    headers = _llm_headers(cfg.get("llm_api_key", ""))
    base_messages = [
        {"role": "system", "content": sys_prompt},
        {"role": "user", "content": user_content},
    ]

    def _call(messages: list[dict[str, Any]]) -> str:
        try:
            resp = _post_chat_completion(
                url,
                headers=headers,
                payload={
                    "model": model_name,
                    "messages": messages,
                    "temperature": H3_TEMPERATURE,
                    "max_tokens": H3_MAX_TOKENS,
                },
                timeout=timeout,
            )
        except requests.exceptions.Timeout as exc:
            raise HTTPException(status_code=504, detail=f"AI 写词超时（{timeout}秒），请重试。") from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"调用大模型接口失败：{exc}") from exc
        if not resp.ok:
            if use_vision_error:
                raise _vision_error(resp, model_name)
            raise HTTPException(
                status_code=502,
                detail=f"大模型接口返回错误 ({resp.status_code}): {resp.text[:160]}",
            )
        return _extract_llm_content(resp.json())

    raw_out = _call(base_messages)
    validation = validate_h3_prompt_output(
        raw_out,
        route=route,
        eff_sec=eff_sec,
        req_beats=req_beats,
    )

    if not validation["ok"]:
        initial_errors = list(validation["errors"])
        repair_msg = build_h3_repair_instruction(
            initial_errors,
            route=route,
            eff_sec=eff_sec,
            req_beats=req_beats,
        )
        retry_messages = base_messages + [
            {"role": "assistant", "content": raw_out or ""},
            {"role": "user", "content": repair_msg},
        ]
        try:
            retry_raw = _call(retry_messages)
        except HTTPException:
            retry_raw = ""
        if retry_raw and retry_raw.strip():
            raw_out = retry_raw
            validation = validate_h3_prompt_output(
                raw_out,
                route=route,
                eff_sec=eff_sec,
                req_beats=req_beats,
            )
        validation["retried"] = True
        validation["initial_errors"] = initial_errors

    cleaned = _clean_model_output(raw_out)
    if not cleaned:
        raise HTTPException(status_code=502, detail="模型返回了空内容，请重试。")
    return cleaned, validation


def _build_h3_image_system_prompt(
    *,
    image_count: int = 0,
    pics: str = "",
    image_submode: str = "standard",
    facefix: bool = False,
    aspect: str = "",
    notes_line: str = "",
    is_vision: bool = False,
) -> str:
    """Build MiniMax-H3-Image-PE aligned plain-text prompt instructions for still-image modes."""
    sub = (image_submode or "standard").strip().lower()
    cnt = max(0, int(image_count or 0))
    pics_str = (pics or ", ".join(f"<Picture {i}>" for i in range(1, cnt + 1))).strip()
    aspect_clean = (aspect or "").strip()

    parts = [
        "You are an expert still-image prompt engineer for sfumato-ai/tela MiniMax-H3-Image, following MiniMax-H3-Image-PE still-image caption principles.",
        "Describe ONE finished, visually inspectable still image in fluent, concrete English rather than meta editing commands.",
        "For photographs, portraits, or depicted scenes: specify subject identity, explicit camera-relative orientation "
        "(front-facing, back-facing, left/right profile, front/rear three-quarter), readable pose and hand-to-object contact, "
        "garment fabric weave, environment, directional lighting, optical lens depth, and natural skin or material texture.",
        "For design or communication artifacts (posters, character cards, product sheets, infographics, UI screens, covers, packaging): "
        "organize reading-order layout slots (headline, hero visual, supporting callouts or labels, palette, intentional negative space) with concrete visible content.",
        "Preserve all requested visible text (Chinese, English, numbers, formulas, punctuation, casing) verbatim inside quotes and state where it sits on the surface.",
        "Respect exact requested subject count and left/right/depth spatial layout; use positive visual wording (avoid negative tokens such as no, never, or without under CFG=1.0).",
        "Avoid quality-tag spam such as 'masterpiece, 8k' and avoid writing raw pixel dimensions.",
    ]

    if sub == "inpaint" and facefix:
        parts.append(
            "Submode — FaceFix inpainting: focus on high-fidelity facial restoration inside the masked area (crisp eyes, authentic skin pores, natural expression), "
            "seamlessly matching surrounding skin tone, directional lighting, and fine grain."
            + (f" Preserve any explicitly cited references ({pics_str}) cleanly." if cnt > 0 and pics_str else "")
        )
    elif sub == "inpaint":
        ref_clause = f" Reference {pics_str} only for newly synthesized details inside the masked area." if cnt > 0 and pics_str else ""
        parts.append(
            "Submode — Still-image masked inpainting: describe the target completed appearance inside the masked area "
            "so it blends seamlessly with surrounding perspective, lighting, color grading, and grain." + ref_clause
        )
    elif cnt > 0:
        parts.append(
            f"Submode — Reference-guided still generation: attached references are {pics_str}. "
            "Cite these exact <Picture N> tags accurately and avoid inventing unattached <Picture M> tags; "
            "if a reference is a multi-view turnaround sheet, specify rendering only one unified character."
        )
    else:
        parts.append(
            "Submode — Text-to-Image still generation: expand into a rich completed English still-image caption "
            "(60-180 words, or longer when detailing posters, infographics, or character sheets)"
            + (", keeping any user-written <Picture N> tags intact." if not is_vision else ".")
        )

    if aspect_clean and aspect_clean.lower() not in ("auto", "custom"):
        parts.append(f"Compose naturally for a {aspect_clean} canvas without writing pixel dimensions into the caption.")

    if notes_line and notes_line.strip():
        parts.append(notes_line.strip())

    parts.append(
        "STRICT OUTPUT: Output ONLY ONE plain-text still-image English caption. "
        "Never wrap in JSON objects or Markdown code fences, omit explanations, and never output video section headers such as "
        "integrated_multimodal_description:, overall_soundscape:, non_diegetic_music:, or subject_definitions:."
    )
    return " ".join(parts)


@app.post("/api/ai-write-prompt")
def api_ai_write_prompt(req: AiWritePromptReq) -> dict[str, Any]:
    cfg = load_config()
    if not _llm_configured(cfg):
        raise HTTPException(status_code=400, detail="尚未配置大模型接口，请到右上角『设置』填写支持看图的模型。")
    model_name = (cfg.get("llm_model") or "").strip()
    if not model_name:
        raise HTTPException(status_code=400, detail="请先在『设置』填写模型名称。")
    if req.mode not in ("image", "video_standard", "video_multiref", "video_fl2va"):
        raise HTTPException(status_code=400, detail=f"无效的写词模式：{req.mode}")
    image_uris = [_image_to_data_uri(_ensure_upload_path(p)) for p in req.images[:9] if p.strip()]
    if not image_uris:
        raise HTTPException(status_code=400, detail="没有参考图时请先写几句草稿，再点「AI 扩写」。")

    pics = ", ".join(f"<Picture {i}>" for i in range(1, len(image_uris) + 1))
    unseen = [t.strip() for t in req.other_refs if re.fullmatch(r"<(?:Video|Audio) \d+>", t.strip())]
    notes = (req.user_text or "").strip()
    sec_val = max(1.0, float(req.seconds or 5.0))
    eff_sec = seconds_to_h3_frames(sec_val) / 24.0
    req_beats = _detect_requested_window_beats(notes, sec_val, req.window_beats)
    notes_line = (
        f" The user's notes: \"{notes[:1200]}\". Use them for scene, action, mood and spoken lines."
        if notes
        else " The user wrote no notes: choose a natural scene and action fitting the pictures."
    )
    unseen_line = (
        " Also reference unseen attachments: " + ", ".join(unseen) + "."
        if unseen
        else ""
    )

    content: list[dict[str, Any]] = [{"type": "text", "text": (f"Notes: {notes}" if notes else "No notes.") + " Write the prompt."}]
    for i, uri in enumerate(image_uris, 1):
        content.append({"type": "text", "text": f"<Picture {i}>:"})
        content.append({"type": "image_url", "image_url": {"url": uri}})

    route = resolve_h3_skill_route(
        mode=req.mode,
        image_count=len(image_uris),
        frame_role=req.frame_role,
    )
    if route is not None:
        rules = _build_h3_video_prompt_rules(sec_val, req_beats, is_multiref=route.is_multiref)
        if route.h3_input_mode == "Ref2VA":
            task_instruction = (
                f"Generate a complete MiniMax-H3 Ref2VA prompt from attached reference images ({pics}). "
                f"Keep all <Picture N>, <Subject N>, <Video N>, and <Audio N> tags consistent.{unseen_line}{notes_line}"
            )
        elif route.h3_input_mode == "FL2VA":
            task_instruction = (
                f"Generate a complete MiniMax-H3 FL2VA prompt connecting first frame <Picture 1> to last frame <Picture 2> "
                f"with a smooth, continuous physical path.{notes_line}"
            )
        elif route.h3_input_mode == "L2VA":
            task_instruction = (
                "Generate a complete MiniMax-H3 L2VA prompt where <Picture 1> is the final frame. "
                f"Infer a plausible opening state and converge smoothly onto <Picture 1> at the end.{notes_line}"
            )
        else:
            task_instruction = (
                "Generate a complete MiniMax-H3 I2VA prompt where <Picture 1> is the starting frame. "
                f"Anchor [Shot 1] on the subjects, clothing, composition, and scene in <Picture 1> before moving forward.{notes_line}"
            )
        out, validation = _execute_h3_skill_chat(
            cfg=cfg,
            model_name=model_name,
            route=route,
            task_instruction=task_instruction,
            runtime_rules=rules,
            user_content=content,
            eff_sec=eff_sec,
            req_beats=req_beats,
            timeout=90,
            use_vision_error=True,
        )
        return {
            "ok": True,
            "prompt": out,
            "model": model_name,
            "window_beats": req_beats,
            "skill_id": route.skill_id,
            "h3_input_mode": route.h3_input_mode,
            "h3_guide": route.h3_guide,
            "h3_validation": validation,
        }

    # Non-H3-video mode: H3-Image still-image prompt (does NOT load H3 video skill)
    sys_prompt = _build_h3_image_system_prompt(
        image_count=len(image_uris),
        pics=pics,
        image_submode=req.image_submode,
        facefix=req.facefix,
        aspect=req.aspect,
        notes_line=notes_line,
        is_vision=True,
    )

    try:
        resp = _post_chat_completion(
            _llm_chat_url(cfg["llm_api_base"]),
            headers=_llm_headers(cfg.get("llm_api_key", "")),
            payload={
                "model": model_name,
                "messages": [{"role": "system", "content": sys_prompt}, {"role": "user", "content": content}],
                "temperature": 0.35,
                "max_tokens": 3000,
            },
            timeout=90,
        )
    except requests.exceptions.Timeout as exc:
        raise HTTPException(status_code=504, detail="AI 写词超时（90秒），请重试。") from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"调用大模型接口失败：{exc}") from exc
    if not resp.ok:
        raise _vision_error(resp, model_name)

    out = _clean_model_output(_extract_llm_content(resp.json()))
    if not out:
        raise HTTPException(status_code=502, detail="模型返回了空内容，请重试。")
    return {"ok": True, "prompt": out, "model": model_name, "window_beats": req_beats}


@app.post("/api/polish-prompt")
def api_polish_prompt(req: PolishPromptReq) -> dict[str, Any]:
    cfg = load_config()
    text = req.raw_text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="请先输入画面或角色要点，再调用 AI 扩写")
    if not _llm_configured(cfg):
        raise HTTPException(status_code=400, detail="尚未在右上角『设置』配置大模型接口；无 AI 接口时可直接手写或使用模板。")

    model_name = (cfg.get("llm_model") or "deepseek-chat").strip() or "deepseek-chat"
    base_url = _llm_chat_url(cfg["llm_api_base"])
    sec_val = max(1.0, float(req.seconds or 5.0))
    eff_sec = seconds_to_h3_frames(sec_val) / 24.0
    req_beats = _detect_requested_window_beats(text, sec_val, req.window_beats)

    route = resolve_h3_skill_route(
        mode=req.mode,
        prompt_style=req.prompt_style,
        image_count=req.image_count,
        frame_role=req.frame_role,
        has_ref_image=req.has_ref_image,
    )

    if route is not None:
        rules = _build_h3_video_prompt_rules(sec_val, req_beats, is_multiref=route.is_multiref)
        if req.mode == "swap":
            target_raw = req.target_desc.strip()
            if target_raw:
                target_subject = f"the blurred {target_raw}" if req.blur_mode != "none" else f"the {target_raw}"
            else:
                target_subject = "the blurred person" if req.blur_mode != "none" else "the main person"
            turnaround_hint = (
                "<Picture 1> is a multi-view character sheet of ONE character; render only ONE character. "
                if req.is_turnaround
                else ""
            )
            extra_hint = (
                f"Reference additional details from {', '.join(f'<Picture {i}>' for i in range(2, req.extra_ref_count + 2))}. "
                if req.extra_ref_count > 0
                else ""
            )
            type_hint = {
                "cartoon_3d": "The character is a 3D cartoon/chibi mascot: preserve original head-to-body ratio and compact cartoon proportions. ",
                "anime": "The character is a stylized anime character: keep anime facial proportions, hair, outfit and shading. ",
            }.get(req.char_type, "The character is a realistic human: keep concrete face, hair and clothing fabric traits. ")
            bg_clause = (
                "Preserve the scene background, camera motion, and lighting from <Video 1>."
                if req.keep_bg
                else "Preserve the motion rhythm and camera movement from <Video 1>."
            )
            task_instruction = (
                "Rewrite the user's character-swap draft into a complete MiniMax-H3 Ref2VA 6-section video-editing prompt. "
                f"{type_hint}{turnaround_hint}{extra_hint}"
                f"Replace {target_subject} in <Video 1> with <Subject 1> from <Picture 1>. {bg_clause}"
            )
        elif route.h3_input_mode == "Ref2VA":
            task_instruction = (
                "Rewrite the user's multi-reference video draft into a complete MiniMax-H3 Ref2VA 6-section prompt. "
                "Keep all <Picture N>, <Video N>, <Audio N>, and <Subject N> tags consistent."
            )
        elif route.h3_input_mode == "FL2VA":
            task_instruction = (
                "Rewrite the user's draft into a complete MiniMax-H3 FL2VA prompt connecting first frame <Picture 1> "
                "to last frame <Picture 2> along a continuous physical path."
            )
        elif route.h3_input_mode == "L2VA":
            task_instruction = (
                "Rewrite the user's draft into a complete MiniMax-H3 L2VA prompt where <Picture 1> is the final frame, "
                "inferring a plausible opening state and landing smoothly on <Picture 1>."
            )
        elif route.h3_input_mode == "I2VA":
            task_instruction = (
                "Rewrite the user's draft into a complete MiniMax-H3 I2VA prompt anchored on <Picture 1> as the starting frame, "
                "preserving any <Picture N> tags verbatim."
            )
        else:
            task_instruction = (
                "Rewrite the user's draft into a complete MiniMax-H3 T2VA prompt with concrete camera moves, "
                "continuous physical actions, and synchronized sound."
            )

        out, validation = _execute_h3_skill_chat(
            cfg=cfg,
            model_name=model_name,
            route=route,
            task_instruction=task_instruction,
            runtime_rules=rules,
            user_content=text,
            eff_sec=eff_sec,
            req_beats=req_beats,
            timeout=90,
            use_vision_error=False,
        )
        return {
            "prompt": out,
            "engine": "llm",
            "window_beats": req_beats,
            "skill_id": route.skill_id,
            "h3_input_mode": route.h3_input_mode,
            "h3_guide": route.h3_guide,
            "h3_validation": validation,
        }

    # Non-H3-video modes: concise swap, viggle_edit, and H3-Image (never load H3 video skill)
    if req.mode == "swap":
        target_raw = req.target_desc.strip()
        if target_raw:
            target_subject = f"the blurred {target_raw}" if req.blur_mode != "none" else f"the {target_raw}"
        else:
            target_subject = "the blurred person" if req.blur_mode != "none" else "the main person"
        turnaround_hint = (
            "<Picture 1> is a multi-view character sheet of ONE character; render only ONE character. "
            if req.is_turnaround
            else ""
        )
        extra_hint = (
            f"Reference additional details from {', '.join(f'<Picture {i}>' for i in range(2, req.extra_ref_count + 2))}. "
            if req.extra_ref_count > 0
            else ""
        )
        type_hint = {
            "cartoon_3d": "The character is a 3D cartoon/chibi mascot: preserve original head-to-body ratio and compact cartoon proportions. ",
            "anime": "The character is a stylized anime character: keep anime facial proportions, hair, outfit and shading. ",
        }.get(req.char_type, "The character is a realistic human: keep concrete face, hair and clothing fabric traits. ")
        bg_clause = (
            "Preserve the scene background, camera motion, and lighting from <Video 1>."
            if req.keep_bg
            else "Preserve the motion rhythm and camera movement from <Video 1>."
        )
        sys_prompt = (
            "You are the official prompt engineer for sfumato-ai/tela character swap. "
            f"{type_hint}{turnaround_hint}{extra_hint}"
            f"Start with 'Replace {target_subject} in <Video 1> with the character from <Picture 1>', repeating the same actions. {bg_clause} Output ONLY the prompt."
        )
    elif req.mode == "viggle_edit":
        extra_hint = (
            f"Reference additional details from {', '.join(f'<Picture {i}>' for i in range(2, req.extra_ref_count + 2))}. "
            if req.extra_ref_count > 0
            else ""
        )
        sys_prompt = (
            "You are a video editing prompt engineer for Viggle Remake (sfumato-ai/tela). "
            f"{extra_hint}Rewrite the user's video edit instruction into a clear, concise English instruction "
            "describing the exact visual edit while preserving camera motion, lighting consistency, and any <Picture N> / <Video 1> tags. "
            "Output ONLY the prompt text with no markdown fences."
        )
    else:
        img_cnt = max(0, int(req.image_count or (1 if req.has_ref_image else 0)))
        img_pics = ", ".join(f"<Picture {i}>" for i in range(1, img_cnt + 1))
        sys_prompt = _build_h3_image_system_prompt(
            image_count=img_cnt,
            pics=img_pics,
            image_submode=req.image_submode,
            facefix=req.facefix,
            aspect=req.aspect,
            is_vision=False,
        )

    payload: dict[str, Any] = {
        "model": model_name,
        "messages": [{"role": "system", "content": sys_prompt}, {"role": "user", "content": text}],
        "temperature": 0.35,
    }
    if req.mode == "image":
        payload["max_tokens"] = 1500

    try:
        resp = _post_chat_completion(
            base_url,
            headers=_llm_headers(cfg.get("llm_api_key", "")),
            payload=payload,
            timeout=60,
        )
        if not resp.ok:
            raise HTTPException(status_code=502, detail=f"大模型接口返回错误 ({resp.status_code}): {resp.text[:160]}")
        return {"prompt": _clean_model_output(_extract_llm_content(resp.json())), "engine": "llm", "window_beats": req_beats}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"调用大模型 API 失败: {exc}") from exc


# ==============================================================================
# Three Generation Pipelines: Image, Video+Audio, and Character Swap
# ==============================================================================
def _safe_tela_io_dir() -> Path:
    """Returns an ASCII-safe temp/cache folder for CLI args passed to tela.exe on Windows."""
    cache_dir = OUTPUT_DIR / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    if os.name != "nt" or str(cache_dir).isascii():
        return cache_dir
    short_cache = _win_short_path(str(cache_dir))
    if short_cache and short_cache.isascii():
        return Path(short_cache)
    for cand in (
        Path(tempfile.gettempdir()) / "tela_studio_io",
        Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "tela_studio_io",
        Path(cache_dir.drive + "\\tela_studio_io") if cache_dir.drive else Path(r"C:\tela_studio_io"),
    ):
        cand_short = _win_short_path(str(cand)) if not str(cand).isascii() else str(cand)
        if cand_short and cand_short.isascii():
            try:
                Path(cand_short).mkdir(parents=True, exist_ok=True)
                return Path(cand_short)
            except OSError:
                continue
    return cache_dir


def _prepare_render_out_path(out_path: Path) -> tuple[Path, bool]:
    """Stages -o to an ASCII temp filename on Windows when out_path contains non-ASCII characters."""
    if os.name != "nt" or str(out_path).isascii():
        return out_path, False
    stage_dir = _safe_tela_io_dir()
    ext = out_path.suffix or ".mp4"
    stage_path = stage_dir / f"stage_{datetime.datetime.now().strftime('%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}{ext}"
    return stage_path, True


def _finalize_render_out_path(tela_target: Path, final_out_path: Path, staged: bool) -> None:
    if not staged:
        return
    if not tela_target.is_file():
        return
    final_out_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        shutil.move(str(tela_target), str(final_out_path))
    except OSError:
        shutil.copy2(str(tela_target), str(final_out_path))
        tela_target.unlink(missing_ok=True)


def _write_utf8_prompt_file(prefix: str, prompt_text: str) -> Path:
    ts = datetime.datetime.now().strftime("%m%d_%H%M%S_%f")
    pfile = _safe_tela_io_dir() / f"{prefix}_{ts}_{uuid.uuid4().hex[:6]}_prompt.txt"
    clean = (prompt_text or "").lstrip("\ufeff").replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n").strip()
    pfile.write_text(clean, encoding="utf-8", newline="\n")
    TASKS.log(f"[PROMPT UTF-8] {clean[:500]}")
    return pfile


def _stage_tela_input_path(raw_path: str, staged_files: list[Path], prefix: str = "in") -> str:
    """Ensures an existing input file path passed to tela.exe is ASCII-safe on Chinese GBK Windows.

    Prefers Windows 8.3 short paths (zero copy); falls back to a zero-space NTFS hardlink
    (or copy across volumes) inside `_safe_tela_io_dir()` when 8.3 names are disabled.
    """
    val = (raw_path or "").strip()
    if os.name != "nt" or not val or val.isascii():
        return raw_path
    short_p = _win_short_path(val)
    if short_p and short_p.isascii():
        return short_p
    src = Path(val)
    if not src.is_file():
        return raw_path
    ext = re.sub(r"[^a-zA-Z0-9.]", "", src.suffix) or ".bin"
    if not ext.startswith("."):
        ext = ".bin"
    stage_dir = _safe_tela_io_dir()
    dst = stage_dir / f"{prefix}_{uuid.uuid4().hex[:10]}{ext}"
    try:
        os.link(str(src), str(dst))
    except OSError:
        try:
            shutil.copy2(str(src), str(dst))
        except OSError:
            return raw_path
    staged_files.append(dst)
    return str(dst)


def _stage_tela_ref_spec(spec: str, staged_files: list[Path]) -> str:
    parsed = _parse_ref_item_modifiers(spec)
    clean_p = parsed["path"]
    if not clean_p or clean_p.isascii():
        return spec
    staged = _stage_tela_input_path(clean_p, staged_files, prefix="ref")
    if staged == clean_p:
        return spec
    return _format_ref_spec_with_modifiers(
        staged,
        size_spec=parsed["size_spec"],
        win_spec=parsed["win_spec"],
        prompt_only=bool(parsed["prompt_only"]),
    )


def _stage_tela_colon_spec(spec: str, staged_files: list[Path], *, prefix: str) -> str:
    """Stages `<path_or_alias>[:suffix...]` when the head path is a non-ASCII local file."""
    val = (spec or "").strip()
    if not val or val.isascii():
        return spec
    head = val[2:] if (len(val) >= 2 and val[1] == ":" and val[0].isalpha()) else val
    colon_idx = head.find(":")
    if colon_idx >= 0:
        split_at = colon_idx + (2 if head is not val else 0)
        base = val[:split_at]
        suffix = val[split_at:]
    else:
        base = val
        suffix = ""
    if not base or base.isascii():
        return spec
    staged = _stage_tela_input_path(base, staged_files, prefix=prefix)
    if staged == base:
        return spec
    return f"{staged}{suffix}"


def _stage_tela_mask_spec(spec: str, staged_files: list[Path]) -> str:
    val = (spec or "").strip()
    if not val or val.isascii():
        return spec
    m = re.search(r"((?::(?:invert|grow=\d+|feather=\d+))+)$", val, re.I)
    suffix = m.group(1) if m else ""
    base = val[: m.start()] if m else val
    staged = _stage_tela_input_path(base, staged_files, prefix="mask")
    return f"{staged}{suffix}"


def _stage_tela_audio_spec(spec: str, staged_files: list[Path]) -> str:
    val = (spec or "").strip()
    if not val or val.lower() in ("forced", "generate", "none") or val.isascii():
        return spec
    m = re.search(r"(:[0-9]+(?:\.[0-9]+)?-[0-9]+(?:\.[0-9]+)?)$", val)
    suffix = m.group(1) if m else ""
    base = val[: m.start()] if m else val
    staged = _stage_tela_input_path(base, staged_files, prefix="aud")
    return f"{staged}{suffix}"


def _stage_tela_cmd_for_windows(cmd: list[str]) -> tuple[list[str], list[Path]]:
    """Normalizes non-ASCII Windows CLI args for `tela.exe` (handles GBK/CP936 engines <= v0.5.18)."""
    if os.name != "nt" or not cmd:
        return list(cmd), []
    exe_name = Path(str(cmd[0])).name.lower()
    if exe_name not in ("tela.exe", "tela"):
        return list(cmd), []

    out = list(cmd)
    staged_files: list[Path] = []
    i = 1
    while i < len(out):
        flag = out[i]
        if i + 1 >= len(out):
            break
        val = out[i + 1]
        if flag in ("--models", "--spill-dir"):
            if val and not val.isascii():
                out[i + 1] = _win_short_path(val) or val
            i += 2
        elif flag in ("-i", "--input", "--first-frame", "--last-frame", "--canvas", "--in"):
            out[i + 1] = _stage_tela_input_path(val, staged_files, prefix="in")
            i += 2
        elif flag == "--ref":
            out[i + 1] = _stage_tela_ref_spec(val, staged_files)
            i += 2
        elif flag == "--mask":
            out[i + 1] = _stage_tela_mask_spec(val, staged_files)
            i += 2
        elif flag == "--audio":
            out[i + 1] = _stage_tela_audio_spec(val, staged_files)
            i += 2
        elif flag == "--control":
            out[i + 1] = _stage_tela_input_path(val, staged_files, prefix="ctrl")
            i += 2
        elif flag == "--controlnet":
            out[i + 1] = _stage_tela_colon_spec(val, staged_files, prefix="cn")
            i += 2
        elif flag == "--latent-upscaler":
            out[i + 1] = _stage_tela_colon_spec(val, staged_files, prefix="lup")
            i += 2
        elif flag == "--dial":
            out[i + 1] = _stage_tela_colon_spec(val, staged_files, prefix="dial")
            i += 2
        elif flag in ("--prompt", "--prompt-neg"):
            if val and not val.startswith("@") and not val.isascii():
                pfile = _write_utf8_prompt_file("cli_prompt", val)
                staged_files.append(pfile)
                out[i + 1] = f"@{pfile}"
            i += 2
        else:
            i += 1
    return out, staged_files


def _prepare_shots_for_tela(
    norm_shots: list[dict[str, Any]],
    *,
    force_windows_compat: bool | None = None,
) -> tuple[list[dict[str, Any]], list[Path]]:
    """Makes storyboard `shots.json` safe on Chinese GBK Windows (`tela <= 0.5.18` & `>= 0.5.19`).

    Older `tela.exe` builds probe inline `shots[*].prompt` strings via `std::filesystem::is_regular_file`
    under Windows CP_ACP (GBK), throwing `No mapping for the Unicode character exists in the target
    multi-byte code page.` on UTF-8 Chinese/fullwidth prompts. Writing non-ASCII shot prompts to
    pure-ASCII `@file` UTF-8 paths bypasses bare-string path probing on all `tela` versions.
    """
    use_win = (os.name == "nt") if force_windows_compat is None else bool(force_windows_compat)
    prepared: list[dict[str, Any]] = []
    staged_files: list[Path] = []
    for idx, sh in enumerate(norm_shots or [], 1):
        obj = dict(sh)
        if use_win:
            for pkey in ("prompt", "prompt_neg"):
                pval = obj.get(pkey)
                if isinstance(pval, str) and pval.strip() and not pval.strip().startswith("@") and not pval.isascii():
                    pfile = _write_utf8_prompt_file(f"shot{idx}_{pkey}", pval)
                    staged_files.append(pfile)
                    obj[pkey] = f"@{pfile}"
            for fkey in ("first_frame", "last_frame"):
                fval = obj.get(fkey)
                if isinstance(fval, str) and fval.strip() and not fval.isascii():
                    obj[fkey] = _stage_tela_input_path(fval, staged_files, prefix=f"shot{idx}_{fkey}")
            rval = obj.get("ref")
            if isinstance(rval, str) and rval.strip() and not rval.isascii():
                obj["ref"] = _stage_tela_ref_spec(rval, staged_files)
            elif isinstance(rval, list):
                obj["ref"] = [
                    _stage_tela_ref_spec(x, staged_files) if isinstance(x, str) and not x.isascii() else x
                    for x in rval
                ]
        prepared.append(obj)
    return prepared, staged_files


_COMPLETE_PROMPT_RE = re.compile(
    r"<Video\s+\d+>|<Audio\s+\d+>|^\s*(subject_definitions:|integrated_multimodal_description:|For the target video|How the reference pictures align|#\s*H3|##\s*【)",
    re.IGNORECASE | re.MULTILINE,
)
_SWAP_WRAP_HEAD = "replace the "
_SWAP_WRAP_MID = " in <video 1> with a single character ("


def _is_complete_prompt(text: str) -> bool:
    return bool(_COMPLETE_PROMPT_RE.search(text or ""))


def _build_swap_prompt(
    *,
    role_desc: str,
    target_desc: str = "",
    char_type: str = "realistic",
    prompt_style: str = "concise",
    is_turnaround: bool = False,
    keep_bg: bool = True,
    blur_mode: str = "none",
    keep_audio: bool = True,
    extra_count: int = 0,
) -> str:
    desc = role_desc.strip()
    has_desc = bool(desc)
    if not has_desc:
        desc = "the character"
    target_raw = target_desc.strip()
    blurred = blur_mode != "none"
    if target_raw:
        target_short = f"the blurred {target_raw}" if blurred else f"the {target_raw}"
    else:
        target_short = "the blurred person" if blurred else "the main person"
    lead = {"cartoon_3d": "the 3D cartoon character", "anime": "the anime character"}.get(char_type, "the character")
    turnaround_note = (
        " (which is a multi-view character turnaround sheet of a single character; render only ONE character)"
        if is_turnaround
        else ""
    )
    extra_tags = ", ".join(f"<Picture {i}>" for i in range(2, extra_count + 2))
    extra_clause = f", incorporating details from {extra_tags}," if extra_tags else ","

    if char_type == "cartoon_3d":
        retained = (
            "the 3D cartoon design, head-to-body proportions, limb length, surface texture and expression style "
            "from <Picture 1> are retained, without stretching into human proportions"
        )
        motion_tail = " onto its original compact cartoon body"
    elif char_type == "anime":
        retained = "the anime character design, facial style, hair, outfit and stylized proportions from <Picture 1> are retained"
        motion_tail = ""
    else:
        retained = "the face, hairstyle and outfit from <Picture 1> are retained"
        motion_tail = ""
    others = "other people, scene background, camera movement and lighting" if keep_bg else "other people and camera movement"

    if prompt_style == "h3_6section":
        lines = ["subject_definitions:", f"<Subject 1> is {lead} {desc} from <Picture 1>{turnaround_note}."]
        lines += [
            f"<Picture {i}> provides supplementary outfit/prop/scene details for <Subject 1>."
            for i in range(2, extra_count + 2)
        ]
        lines += [
            f"<Subject 2> is {target_short} in <Video 1>, the one being replaced.",
            f"<Subject 3> is everything else in <Video 1>: the {others}.",
            "<Video 1> is the source video for the target video edit.",
        ]
        if keep_audio:
            lines.append("<Audio 1> is the synchronized audio track of <Video 1> and is reused in the target video.")
        compact_note = ", keeping its whole compact cartoon body in proportion" if char_type == "cartoon_3d" else ""
        lines += [
            "",
            "summary:",
            f"[video editing + reference generation{' + audio reuse' if keep_audio else ''}] The target video is an edited "
            "version of <Video 1>. <Subject 2> is fully replaced by <Subject 1>, who stands in the same position and "
            "performs the same actions. Everything else in <Subject 3> stays as it is in <Video 1>.",
            "",
            "retention_analysis:",
            f"<Subject 1> (appears in [Shot 1]): fully_preserved - {retained}.",
            "<Subject 2> (position, actions and blocking): attribute_transfer - the exact position, posture, movements "
            f"and timing of <Subject 2> are transferred onto <Subject 1>{motion_tail}.",
            f"<Subject 3> (appears in [Shot 1]): fully_preserved - the {others} stay exactly as in <Video 1>.",
        ]
        if keep_audio:
            lines.append("<Audio 1>: fully_copy - <Audio 1> is reused 1:1 as the target video's complete final audio track.")
        lines += [
            "",
            "detailed_description:",
            f"[Shot 1] In the same framing as <Video 1>, <Subject 1> ({desc}) stands exactly where {target_short} stood "
            f"and repeats the same actions with the same timing{compact_note}{extra_clause} {target_short} is fully "
            f"replaced by <Subject 1>. The {others} stay exactly as in <Video 1>.",
            "",
            "overall_soundscape:",
            "The audio of <Audio 1> continues unchanged throughout the video." if keep_audio else "Natural ambient sound matching the scene.",
            "",
            "non_diegetic_music:",
            "N/A",
        ]
        return "\n".join(lines)

    if not has_desc:
        return (
            f"Replace {target_short} in <Video 1> with the character shown in <Picture 1>{turnaround_note}{extra_clause} "
            f"strictly keeping the exact face, hairstyle, skin tone, and clothing from <Picture 1> consistent in every frame, "
            f"repeating the same actions and timing, and keeping the {others} from <Video 1>."
        )

    return (
        f"Replace {target_short} in <Video 1> with a single character ({desc}) from <Picture 1>{turnaround_note}, "
        f"with {retained} consistently in every frame{extra_clause} repeating the same actions and timing, keeping the {others} from <Video 1>."
    )


def _unwrap_nested_swap_prompt(prompt: str) -> str:
    text = (prompt or "").strip()
    low = text.lower()
    if not low.startswith(_SWAP_WRAP_HEAD):
        return text
    mid = low.find(_SWAP_WRAP_MID)
    if mid == -1:
        return text
    open_idx = mid + len(_SWAP_WRAP_MID) - 1
    depth = 0
    close_idx = -1
    for i in range(open_idx, len(text)):
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth -= 1
            if depth == 0:
                close_idx = i
                break
    if close_idx == -1 or not text[close_idx + 1 :].lstrip().lower().startswith("from <picture 1>"):
        return text
    inner = text[open_idx + 1 : close_idx].strip()
    return inner if _is_complete_prompt(inner) else text


def _is_video_path(p: str) -> bool:
    clean_p = _parse_ref_item_modifiers(p)["path"]
    return Path(clean_p).suffix.lower() in (".mp4", ".mov", ".mkv", ".webm", ".avi")


def _is_audio_path(p: str) -> bool:
    clean_p = _parse_ref_item_modifiers(p)["path"]
    return Path(clean_p).suffix.lower() in (".wav", ".mp3", ".m4a", ".flac", ".ogg")


GUIDE_MP_CARTOON = "0.46"


def _resolve_guide_mp(
    guide_mp: str,
    char_type: str,
    *,
    is_remake: bool = False,
    has_pins: bool = False,
    output_mp: float = 0.98,
) -> str:
    val = (guide_mp or "auto").strip().lower()
    if val in ("1:1", "full", "native"):
        return "" if is_remake else f"{max(0.23, min(2.0, output_mp)):g}"
    if val in ("", "auto"):
        if is_remake:
            return "" if (has_pins or output_mp <= 0.45) else "0.28"
        val = GUIDE_MP_CARTOON if char_type == "cartoon_3d" else "0.23"
    val = val[:-2] if val.endswith("mp") else val
    try:
        num = float(val)
    except ValueError as exc:
        raise ValueError(f"参考视频精细度必须是数字（如 0.46）：{guide_mp!r}") from exc
    if not (0.05 <= num <= 4.0):
        raise ValueError(f"参考视频精细度超出合理范围 (0.05~4)：{guide_mp!r}")
    if is_remake:
        return f"{num:g}"
    return "" if abs(num - 0.23) < 1e-6 else f"{num:g}"


def _raise_if_plan_blocked(plan: dict[str, Any]) -> None:
    conflicts = plan.get("conflicts", []) + plan.get("model_conflicts", [])
    errs = [c["message"] for c in conflicts if c.get("severity") == "error"]
    if errs:
        raise RuntimeError("参数冲突拦截（防呆保护）：" + "；".join(errs))
    for c in plan.get("conflicts", []):
        if c.get("severity") == "warn":
            TASKS.log(f"⚠ [{c['layer']}] {c['message']}")
    vp = plan.get("vram_plan") or {}
    if vp.get("summary"):
        TASKS.log(f"▶ 显存调度：{vp['summary']}")


def _refresh_doc_if_queued_stale(cfg: dict[str, Any], doc: dict[str, Any]) -> dict[str, Any]:
    if isinstance(doc, dict) and doc.get("_stale_while_busy"):
        return run_tela_doctor(cfg.get("models_dir", ""), device=doc.get("gpu_device"))
    return doc


def _color_match_image(out_path: Path, src_path: Path, mode: str) -> bool:
    """Matches output RGB per-channel mean/std to the reference source image (Reinhard statistical transfer)."""
    if (mode or "off").strip().lower() not in ("reinhard", "mean"):
        return False
    if not out_path.is_file() or not src_path.is_file():
        return False
    try:
        from PIL import Image, ImageStat

        resampling = getattr(Image, "Resampling", Image).LANCZOS
        with Image.open(out_path) as im:
            has_alpha = im.mode == "RGBA"
            alpha = im.getchannel("A") if has_alpha else None
            out_rgb = im.convert("RGB")
            out_w, out_h = out_rgb.size
        with Image.open(src_path) as sm:
            ref_rgb = sm.convert("RGB").resize((out_w, out_h), resampling)

        try:
            import numpy as np  # type: ignore

            out_np = np.asarray(out_rgb).astype(np.float32)
            ref_np = np.asarray(ref_rgb).astype(np.float32)
            for c in range(3):
                o = out_np[..., c]
                r = ref_np[..., c]
                o_std = float(o.std()) + 1e-6
                r_std = float(r.std()) + 1e-6
                out_np[..., c] = (o - float(o.mean())) / o_std * r_std + float(r.mean())
            np.clip(out_np, 0, 255, out=out_np)
            matched = Image.fromarray(out_np.astype(np.uint8), mode="RGB")
        except ImportError:
            o_stat = ImageStat.Stat(out_rgb)
            r_stat = ImageStat.Stat(ref_rgb)
            bands = out_rgb.split()
            out_bands = []
            for ch_idx, band in enumerate(bands):
                om, osd = float(o_stat.mean[ch_idx]), max(1e-6, float(o_stat.stddev[ch_idx]))
                rm, rsd = float(r_stat.mean[ch_idx]), max(1e-6, float(r_stat.stddev[ch_idx]))
                scale = rsd / osd
                lut = [max(0, min(255, int(round((v - om) * scale + rm)))) for v in range(256)]
                out_bands.append(band.point(lut))
            matched = Image.merge("RGB", out_bands)

        if alpha is not None:
            matched = matched.convert("RGBA")
            matched.putalpha(alpha)
        matched.save(out_path, format="PNG")
        return True
    except Exception as exc:  # noqa: BLE001
        try:
            TASKS.log(f"色彩还原跳过（{mode}）：{exc}")
        except Exception:
            pass
        return False


def _resolve_runtime_seed(seed: int | None, *, avoid: set[int] | None = None) -> int:
    """Resolve a runtime seed: preserve explicit >= 0 seeds, or roll a 31-bit OS CSPRNG seed for < 0."""
    s = int(seed if seed is not None else -1)
    if s >= 0:
        return s
    for _ in range(16):
        cand = secrets.randbelow(2_147_483_647) + 1
        if not avoid or cand not in avoid:
            return cand
    return secrets.randbelow(2_147_483_647) + 1


def _worker_gen_image(
    req: ImageGenReq,
    cfg: dict[str, Any],
    doc: dict[str, Any],
    requested_seed: int | None = None,
) -> dict[str, Any]:
    doc = _refresh_doc_if_queued_stale(cfg, doc)
    raw_req_seed = int(req.seed if req.seed is not None else -1)
    orig_seed = raw_req_seed if requested_seed is None else int(requested_seed)
    actual_seed = _resolve_runtime_seed(raw_req_seed)
    run_req = req.model_copy(update={"seed": actual_seed}) if actual_seed != raw_req_seed else req
    size = resolve_image_size(req.aspect, req.megapixels, req.size)
    ts = datetime.datetime.now().strftime("%m%d_%H%M%S")
    auto_name = f"img_{ts}_{size}.png"
    img_root = OUTPUT_DIR / "images"
    out_path = resolve_out_path(img_root, req.out_name, auto_name, ".png")
    out_rel = out_path.resolve().relative_to(img_root.resolve()).as_posix()
    out_url = outputs_url(out_path, OUTPUT_DIR) or f"/outputs/images/{out_rel}"

    refs = [r.strip() for r in req.ref_images if r.strip()]
    if not refs and req.ref_image.strip():
        refs = [req.ref_image.strip()]
    refs = refs[:9]

    prompt = req.prompt.strip()
    if not prompt and (req.image_submode or "").strip().lower() == "inpaint" and req.facefix:
        prompt = "Restore crisp natural facial details matching surrounding skin tone and lighting"
    if refs and not req.keep_raw_prompt and "<Picture" not in prompt and not _is_complete_prompt(prompt):
        if len(refs) == 1:
            prompt = f"Portrait of the character from <Picture 1>, {prompt}"
        else:
            pic_tags = " and ".join(f"<Picture {i}>" for i in range(1, len(refs) + 1))
            prompt = f"Compose scene combining {pic_tags}: {prompt}"

    pfile = _write_utf8_prompt_file("img", prompt)
    neg_arg = ""
    if float(req.cfg or 1.0) > 1.0 and req.prompt_neg.strip():
        neg_file = _write_utf8_prompt_file("img_neg", req.prompt_neg)
        neg_arg = f"@{neg_file}"

    tela_out_path, is_staged = _prepare_render_out_path(out_path)
    plan = compile_image_plan(
        run_req,
        cfg,
        doc,
        out_path_str=str(tela_out_path),
        prompt_arg=f"@{pfile}",
        neg_prompt_arg=neg_arg,
        is_preview=False,
    )
    _raise_if_plan_blocked(plan)

    eff = plan["effective"]
    final_ckpt = eff["checkpoint"]
    final_lora = eff["lora"]
    is_h3_img = "image" in final_ckpt.lower()
    if is_h3_img:
        TASKS.log(f"执行超清生图 ({size}, 命中原生 H3-Image 底座: {final_ckpt}, 参考图={len(refs)}) ...")
    elif (req.image_submode or "standard").strip().lower() == "inpaint":
        TASKS.log(f"执行静帧局部重绘 / FaceFix ({size}, 底座: {final_ckpt}, denoise={req.denoise:g}) ...")
    else:
        TASKS.log(f"执行超清生图 ({size}, 底座: {final_ckpt}, 参考图={len(refs)}) ...")
    TASKS.log(f"实际随机种子：{actual_seed}" if orig_seed < 0 else f"固定种子：{actual_seed}")
    try:
        rc = TASKS.run_cmd(plan["cmd"], env=_tela_runtime_env(cfg), capture_tela_hud=True)
        if rc == 0:
            _finalize_render_out_path(tela_out_path, out_path, is_staged)
    finally:
        if is_staged:
            tela_out_path.unlink(missing_ok=True)
    if rc != 0 or not out_path.is_file():
        raise RuntimeError(f"生图失败：{TASKS.last_tela_error() or '请点击上方日志查看详情'}")

    cm_mode = (getattr(req, "color_match", "off") or "off").strip().lower()
    if cm_mode in ("reinhard", "mean"):
        cm_src_raw = (req.canvas_path or "").strip() if ((req.image_submode or "").strip().lower() == "inpaint" and (req.canvas_path or "").strip()) else (refs[0] if refs else "")
        if cm_src_raw and _color_match_image(out_path, Path(cm_src_raw), cm_mode):
            TASKS.log(f"已应用源图色彩还原 ({cm_mode})。")

    actual_size = _resolve_actual_output_size(
        out_path,
        size,
        str(eff.get("upscaler") or ""),
        float(getattr(req, "upscaler_scale", 2.0) or 2.0),
        str(eff.get("upscaler_family") or ""),
    )
    _write_output_meta(out_path, {
        "kind": "image",
        "created_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "checkpoint": final_ckpt,
        "lora": final_lora,
        "used_h3_image_dit": is_h3_img,
        "size": actual_size,
        "base_size": size,
        "upscaler": str(eff.get("upscaler") or ""),
        "upscaler_family": str(eff.get("upscaler_family") or ""),
        "dials": list(eff.get("dials") or []),
        "aspect": req.aspect,
        "megapixels": req.megapixels,
        "color_match": cm_mode,
        "seed": actual_seed,
        "requested_seed": orig_seed,
        "prompt": req.prompt.strip(),
        "params": {**req.model_dump(), "seed": orig_seed},
    })
    _record_last_run("image", checkpoint=final_ckpt, lora=final_lora, size=actual_size, quant=str(cfg.get("text_quant") or ""), name=out_path.stem)
    return {
        "kind": "image",
        "path": str(out_path),
        "url": out_url,
        "name": out_path.name,
        "rel": out_rel,
        "output_rel": out_rel,
        "size": actual_size,
        "used_h3_image_dit": is_h3_img,
        "seed": actual_seed,
    }


def _split_storyboard_video_by_shots(
    video_path: Path,
    norm_shots: list[dict[str, Any]],
    ffmpeg_bin: str,
    base_meta: dict[str, Any],
) -> list[dict[str, Any]]:
    """Split a merged storyboard MP4 into per-shot clip files along exact cumulative 24fps frame boundaries."""
    if not video_path.is_file() or not norm_shots or len(norm_shots) < 2:
        return []
    if not ffmpeg_bin:
        TASKS.log("⚠ 未检测到 FFmpeg，已跳过故事板单镜拆分导出。")
        return []
    vid_root = (OUTPUT_DIR / "videos").resolve()
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    clips: list[dict[str, Any]] = []
    offset_frames = 0
    for idx, sh in enumerate(norm_shots, 1):
        sh_frames = int(sh.get("frames") or seconds_to_h3_frames(float(sh.get("seconds") or 5.0)))
        sh_frames = max(5, sh_frames)
        start_sec = offset_frames / 24.0
        dur_sec = sh_frames / 24.0
        offset_frames += sh_frames
        clip_path = resolve_out_path(
            video_path.parent,
            f"{video_path.stem}_shot{idx:02d}",
            f"{video_path.stem}_shot{idx:02d}.mp4",
            ".mp4",
        )
        cmd = [
            ffmpeg_bin,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            f"{start_sec:.4f}",
            "-i",
            str(video_path),
            "-t",
            f"{dur_sec:.4f}",
            "-c:v",
            "libx264",
            "-crf",
            "16",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-movflags",
            "+faststart",
            str(clip_path),
        ]
        try:
            proc = subprocess.run(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=180,
                creationflags=creationflags,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            clip_path.unlink(missing_ok=True)
            TASKS.log(f"⚠ 故事板第 {idx} 镜拆分失败：{exc}")
            continue
        if proc.returncode != 0 or not clip_path.is_file() or clip_path.stat().st_size <= 0:
            clip_path.unlink(missing_ok=True)
            err_txt = _decode_text_bytes(proc.stderr or b"").strip()[:120]
            TASKS.log(f"⚠ 故事板第 {idx} 镜拆分未生成有效文件：{err_txt or f'exit {proc.returncode}'}")
            continue
        try:
            rel_posix = clip_path.resolve().relative_to(vid_root).as_posix()
        except (ValueError, OSError):
            rel_posix = clip_path.name
        clip_url = outputs_url(clip_path, OUTPUT_DIR) or f"/outputs/videos/{rel_posix}"
        _write_output_meta(clip_path, {
            "kind": "video",
            "created_at": datetime.datetime.now().isoformat(timespec="seconds"),
            "checkpoint": base_meta.get("checkpoint", ""),
            "lora": base_meta.get("lora", ""),
            "size": base_meta.get("size", ""),
            "seconds": round(dur_sec, 2),
            "frames": sh_frames,
            "prompt": str(sh.get("prompt") or ""),
            "parent_storyboard": video_path.name,
            "shot_index": idx,
        })
        clips.append({
            "shot_index": idx,
            "name": clip_path.name,
            "rel": rel_posix,
            "url": clip_url,
            "path": str(clip_path),
            "seconds": round(dur_sec, 2),
            "frames": sh_frames,
        })
    if clips:
        TASKS.log(f"✓ 故事板已自动拆分为 {len(clips)} 个单镜文件。")
    return clips


def _worker_gen_video(
    req: VideoGenReq,
    cfg: dict[str, Any],
    doc: dict[str, Any],
    requested_seed: int | None = None,
) -> dict[str, Any]:
    doc = _refresh_doc_if_queued_stale(cfg, doc)
    raw_req_seed = int(req.seed if req.seed is not None else -1)
    orig_seed = raw_req_seed if requested_seed is None else int(requested_seed)
    actual_seed = _resolve_runtime_seed(raw_req_seed)
    run_req = req.model_copy(update={"seed": actual_seed}) if actual_seed != raw_req_seed else req

    target_size = resolve_video_size(req.aspect, req.mp, req.size)
    frames = seconds_to_h3_frames(req.seconds)
    sec_tag = f"{req.seconds:g}"
    ts = datetime.datetime.now().strftime("%m%d_%H%M%S")
    auto_name = f"vid_{ts}_{sec_tag}s_{target_size}.mp4"
    vid_root = OUTPUT_DIR / "videos"
    out_path = resolve_out_path(vid_root, req.out_name, auto_name, ".mp4")
    out_rel = out_path.resolve().relative_to(vid_root.resolve()).as_posix()
    out_url = outputs_url(out_path, OUTPUT_DIR) or f"/outputs/videos/{out_rel}"

    submode = (req.video_submode or "standard").strip().lower()
    items = [x.strip() for x in req.ref_items if x.strip()]
    canvas_p = (req.canvas_path or "").strip()

    # Audio resolution with multi-video, inpaint canvas, and short-video forced-audio protection
    eff_req = run_req
    audio_resolved = ""
    if req.audio_mode == "custom_file":
        if req.audio_file.strip() and Path(req.audio_file.strip()).is_file():
            if Path(req.audio_file.strip()).suffix.lower() == ".aac":
                raise RuntimeError("外挂音轨不支持 .aac，请换用 .wav / .mp3 / .m4a / .flac / .ogg。")
        else:
            eff_req = eff_req.model_copy(update={"audio_mode": "generate"})
    elif submode == "inpaint" and req.audio_mode in ("auto", "forced"):
        if canvas_p and Path(canvas_p).is_file() and probe_media_file(Path(canvas_p)).get("has_audio"):
            audio_resolved = canvas_p
        else:
            eff_req = eff_req.model_copy(update={"audio_mode": "generate"})
            TASKS.log("提示：重绘底板无音轨，已自动切换为 AI 同步音频 (generate)。")
    elif req.audio_mode == "forced":
        cand_vids = [_split_ref_item_spec(p)[0] for p in items if _is_video_path(p)]
        cand_auds = [_split_ref_item_spec(p)[0] for p in items if _is_audio_path(p)]
        if len(cand_auds) >= 2:
            TASKS.log(f"提示：多音频参考 (<Audio 1..{len(cand_auds)}>) 不支持 --audio forced，已自动切换为 AI 混合立体声 (generate)。")
            eff_req = eff_req.model_copy(update={"audio_mode": "generate"})
        elif len(cand_vids) > 1 and not cand_auds:
            TASKS.log("提示：多视频参考下未指定独立音轨，已自动切换为 AI 同步音频 (generate)。")
            eff_req = eff_req.model_copy(update={"audio_mode": "generate"})
        elif cand_vids:
            vmeta = probe_media_file(Path(cand_vids[0]))
            if not vmeta.get("has_audio"):
                TASKS.log("提示：参考视频无音轨，已自动切换为 AI 同步立体声 (generate)。")
                eff_req = eff_req.model_copy(update={"audio_mode": "generate"})
            elif vmeta.get("duration", 0.0) > 0 and vmeta["duration"] + 1.5 < req.seconds:
                TASKS.log(f"提示：参考视频时长 ({vmeta['duration']:.1f}s) 短于目标时长 ({req.seconds}s)，已自动切换为 AI 音频生成 (generate) 避免截断。")
                eff_req = eff_req.model_copy(update={"audio_mode": "generate"})
        elif not cand_auds:
            TASKS.log("提示：未检测到参考视频音轨，已自动切换为 AI 同步立体声 (generate)。")
            eff_req = eff_req.model_copy(update={"audio_mode": "generate"})

    prompt = req.prompt.strip()
    if submode == "multiref":
        img_refs = [x for x in items if not _is_video_path(x) and not _is_audio_path(x)][:9]
        vid_refs = [x for x in items if _is_video_path(x)][:16]
        aud_refs = [x for x in items if _is_audio_path(x)][:16]
        if not req.keep_raw_prompt and "<Picture" not in prompt and "<Video" not in prompt and "<Audio" not in prompt and not _is_complete_prompt(prompt):
            tags = [f"<Picture {i}>" for i in range(1, len(img_refs) + 1)]
            tags += [f"<Video {i}>" for i in range(1, len(vid_refs) + 1)]
            tags += [f"<Audio {i}>" for i in range(1, len(aud_refs) + 1)]
            prompt = f"Using multimodal references ({', '.join(tags)}): {prompt}"
    elif submode == "standard" and req.ref_image.strip():
        if not req.keep_raw_prompt and "<Picture 1>" not in prompt and not _is_complete_prompt(prompt):
            prompt = f"Animate <Picture 1>: {prompt}"

    shots_arg = "@storyboard.json"
    prompt_arg = "@prompt.txt"
    norm_shots: list[dict[str, Any]] = []
    shot_staged_files: list[Path] = []
    stage2_tmp_p: Path | None = None
    tela_out_path: Path | None = None
    is_staged = False
    inpaint_temp_files: list[Path] = []
    inpaint_trim_target = 0
    ffmpeg_inp = find_tool("ffmpeg") if (submode == "inpaint" and canvas_p and Path(canvas_p).is_file() and _is_video_path(canvas_p)) else ""
    rc = -1
    eff: dict[str, Any] = {}
    effective_ckpt = ""
    effective_lora = ""
    try:
        if ffmpeg_inp:
            cmeta = probe_media_file(Path(canvas_p))
            orig_cf = int(cmeta.get("nb_frames") or 0)
            if orig_cf <= 0 and float(cmeta.get("duration") or 0.0) > 0:
                orig_cf = int(round(float(cmeta["duration"]) * float(cmeta.get("fps") or 24.0)))
            grid_cf, pad_cf = _calc_h3_tail_pad_frames(orig_cf)
            floor_cf = (grid_cf - 17) if pad_cf > 0 else orig_cf
            if pad_cf > 0 and frames >= floor_cf:
                canvas_fps = float(cmeta.get("fps") or 24.0)
                padded_canvas = _safe_tela_io_dir() / f"inpaint_canvas_{ts}_{uuid.uuid4().hex[:6]}.mp4"
                if _pad_video_tail_frames(
                    ffmpeg_inp,
                    Path(canvas_p),
                    padded_canvas,
                    orig_frames=orig_cf,
                    pad_frames=pad_cf,
                    has_audio=bool(cmeta.get("has_audio")),
                    crf=18,
                    fps=canvas_fps,
                    preserve_fps=True,
                ):
                    inpaint_temp_files.append(padded_canvas)
                    updates: dict[str, Any] = {"canvas_path": str(padded_canvas)}
                    if audio_resolved == canvas_p:
                        audio_resolved = str(padded_canvas)
                    mask_raw_p = (eff_req.mask_path or "").strip()
                    if mask_raw_p and Path(mask_raw_p).is_file() and _is_video_path(mask_raw_p):
                        padded_mask = _safe_tela_io_dir() / f"inpaint_mask_{ts}_{uuid.uuid4().hex[:6]}.mp4"
                        if _pad_video_tail_frames(
                            ffmpeg_inp,
                            Path(mask_raw_p),
                            padded_mask,
                            orig_frames=orig_cf,
                            pad_frames=pad_cf,
                            has_audio=False,
                            crf=18,
                            fps=canvas_fps,
                            preserve_fps=True,
                        ):
                            inpaint_temp_files.append(padded_mask)
                            updates["mask_path"] = str(padded_mask)
                    eff_req = eff_req.model_copy(update=updates)
                    inpaint_trim_target = orig_cf
                    TASKS.log(
                        f"重绘底板 {orig_cf} 帧 ({orig_cf / 24.0:.2f}s) 已临时尾帧补齐 +{pad_cf} 帧至 {grid_cf} 帧防引擎截短，渲染后将裁回精确 {orig_cf} 帧。"
                    )

        if submode == "shots":
            follow_first = bool(getattr(req, "shots_follow_first", True))
            models_dir_v = cfg.get("models_dir", "")
            scan_vid_w = scan_models_directory(
                Path(models_dir_v) if models_dir_v else None,
                gpu_cc=int(doc.get("gpu_cc") or 0),
                extra_roots=_fallback_model_roots(cfg, doc),
                tela_version=str(doc.get("tela_version") or ""),
            )
            norm_shots, shot_errs = _normalize_shots_payload(
                req.shots,
                shots_follow_first=follow_first,
                scan_refmods=scan_vid_w.get("available_refmods"),
                global_refmod_specs=[
                    rm["spec"]
                    for rm in _parse_refmod_entries(req.refmods, scan_refmods=scan_vid_w.get("available_refmods"))
                ],
            )
            if shot_errs or not norm_shots:
                raise RuntimeError("故事板参数无效：" + ("；".join(shot_errs) if shot_errs else "至少需要 1 个分镜"))
            prepared_shots, shot_staged_files = _prepare_shots_for_tela(norm_shots)
            shot_used_seeds: set[int] = {actual_seed}
            for s_idx, sh_obj in enumerate(prepared_shots):
                sh_raw_seed = sh_obj.get("seed")
                if sh_raw_seed is not None and str(sh_raw_seed).strip() != "":
                    if int(sh_raw_seed) < 0:
                        sh_seed = actual_seed if s_idx == 0 else _resolve_runtime_seed(-1, avoid=shot_used_seeds)
                        sh_obj["seed"] = sh_seed
                        shot_used_seeds.add(sh_seed)
                    else:
                        shot_used_seeds.add(int(sh_raw_seed))
                elif orig_seed < 0:
                    sh_seed = actual_seed if s_idx == 0 else _resolve_runtime_seed(-1, avoid=shot_used_seeds)
                    sh_obj["seed"] = sh_seed
                    shot_used_seeds.add(sh_seed)
            shots_file = _safe_tela_io_dir() / f"vid_{ts}_{uuid.uuid4().hex[:6]}_shots.json"
            shots_file.write_text(
                json.dumps({"shots": prepared_shots}, ensure_ascii=True, indent=2),
                encoding="utf-8",
                newline="\n",
            )
            shots_arg = f"@{shots_file}"
            TASKS.log(f"[SHOTS JSON] 已生成 {len(norm_shots)} 镜连续故事板（跟随第1镜={follow_first}）：{shots_file.name}")
        else:
            pfile = _write_utf8_prompt_file("vid", prompt)
            prompt_arg = f"@{pfile}"

        eff_cfg_val = float(req.cfg or 1.0)
        if submode == "shots" and bool(getattr(req, "shots_follow_first", True)) and abs(eff_cfg_val - 1.0) < 1e-6:
            raw_sh0 = req.shots[0] if isinstance(req.shots, list) and req.shots and isinstance(req.shots[0], dict) else {}
            try:
                if raw_sh0.get("cfg") is not None and str(raw_sh0.get("cfg")).strip() != "":
                    eff_cfg_val = float(raw_sh0["cfg"])
            except (TypeError, ValueError):
                pass

        neg_arg = ""
        if eff_cfg_val > 1.0 and req.prompt_neg.strip():
            neg_file = _write_utf8_prompt_file("vid_neg", req.prompt_neg)
            neg_arg = f"@{neg_file}"

        tela_out_path, is_staged = _prepare_render_out_path(out_path)
        plan = compile_video_plan(
            eff_req,
            cfg,
            doc,
            out_path_str=str(tela_out_path),
            prompt_arg=prompt_arg,
            neg_prompt_arg=neg_arg,
            shots_arg=shots_arg,
            audio_resolved=audio_resolved,
            is_preview=False,
        )
        _raise_if_plan_blocked(plan)

        eff = plan["effective"]
        effective_ckpt = eff["checkpoint"]
        effective_lora = eff["lora"]
        if eff["use_window"]:
            TASKS.log(f"▶ 启用长视频 Context Window 分窗渲染 (窗口={eff['window_frames']}帧, 重叠={eff['window_overlap']}帧)")

        TASKS.log(f"执行视频渲染 (子模式={submode}, 底座={effective_ckpt}, 尺寸={target_size}, 目标={req.seconds:g}秒 → 对齐 {frames}帧/{frames/24.0:.2f}秒) ...")
        TASKS.log(f"实际随机种子：{actual_seed}" if orig_seed < 0 else f"固定种子：{actual_seed}")
        post_upscale_cmd = plan.get("post_upscale_cmd") or []
        stage2_tmp_p = Path(plan["stage2_tmp_path"]) if (post_upscale_cmd and plan.get("stage2_tmp_path")) else None
        runtime_env = _tela_runtime_env(cfg)
        if post_upscale_cmd and stage2_tmp_p is not None:
            TASKS.log(f"▶ [阶段 1/2] 正在执行一采 + 潜空间二采 (SelfLift → {eff.get('stage2_size', '')}) ...")
            rc = TASKS.run_cmd(plan["cmd"], env=runtime_env, capture_tela_hud=True)
            if rc == 0 and stage2_tmp_p.is_file():
                TASKS.log(f"▶ [阶段 2/2] 二采完成（显存已释放），接力执行像素后处理超分 (→ {eff.get('final_size', '')}) ...")
                rc = TASKS.run_cmd(post_upscale_cmd, env=runtime_env, capture_tela_hud=True)
        else:
            rc = TASKS.run_cmd(plan["cmd"], env=runtime_env, capture_tela_hud=True)
        if rc == 0:
            _finalize_render_out_path(tela_out_path, out_path, is_staged)
    finally:
        if stage2_tmp_p is not None:
            stage2_tmp_p.unlink(missing_ok=True)
        if is_staged and tela_out_path is not None:
            tela_out_path.unlink(missing_ok=True)
        for sf in (*shot_staged_files, *inpaint_temp_files):
            try:
                sf.unlink(missing_ok=True)
            except OSError:
                pass
    if rc != 0 or not out_path.is_file():
        raise RuntimeError(f"视频生成失败：{TASKS.last_tela_error() or '请点击上方日志查看详情'}")

    if inpaint_trim_target > 0 and ffmpeg_inp:
        raw_out_meta = probe_media_file(out_path)
        raw_f = int(raw_out_meta.get("nb_frames") or 0)
        if raw_f <= 0 and float(raw_out_meta.get("duration") or 0.0) > 0:
            raw_f = int(round(float(raw_out_meta["duration"]) * float(raw_out_meta.get("fps") or 24.0)))
        if raw_f > inpaint_trim_target:
            if _trim_video_to_exact_frames(
                ffmpeg_inp,
                out_path,
                inpaint_trim_target,
                crf=int(req.crf if req.crf is not None else 16),
                pix_fmt=req.pix_fmt,
            ):
                TASKS.log(
                    f"已裁去临时补齐的 {raw_f - inpaint_trim_target} 帧尾帧，成片精确对齐底板 {inpaint_trim_target} 帧 ({inpaint_trim_target / 24.0:.2f}s)。"
                )

    actual_size = _resolve_actual_output_size(
        out_path,
        target_size,
        str(eff.get("upscaler") or ""),
        float(getattr(req, "upscaler_scale", 2.0) or 2.0),
        str(eff.get("upscaler_family") or ""),
        latent_upscaler_spec=str(eff.get("latent_upscaler") or ""),
        latent_scale=float(eff.get("latent_upscaler_scale") or 2.0),
    )
    # Record accurate effective duration: inpaint auto-aligns to the canvas frame
    # count, storyboards sum every shot's frames/seconds.
    meta_frames = int(eff.get("frames") or frames) if submode == "inpaint" else frames
    meta_seconds = float(req.seconds)
    if submode == "inpaint":
        final_inp_meta = probe_media_file(out_path)
        probed_f = int(final_inp_meta.get("nb_frames") or 0)
        probed_d = float(final_inp_meta.get("duration") or 0.0)
        if probed_f > 0:
            meta_frames = probed_f
        elif inpaint_trim_target > 0:
            meta_frames = inpaint_trim_target
        if probed_d > 0:
            meta_seconds = round(probed_d, 2)
        elif meta_frames > 0:
            meta_seconds = round(meta_frames / 24.0, 2)
    meta_extra: dict[str, Any] = {}
    if submode == "shots" and norm_shots:
        total_sec = 0.0
        total_frames = 0
        for sh in norm_shots:
            if sh.get("frames"):
                total_frames += int(sh["frames"])
                total_sec += int(sh["frames"]) / 24.0
            else:
                sh_sec = float(sh.get("seconds") or 0.0)
                total_sec += sh_sec
                total_frames += seconds_to_h3_frames(sh_sec)
        meta_frames = total_frames
        meta_seconds = round(total_sec, 2)
        split_clips: list[dict[str, Any]] = []
        if bool(getattr(req, "shots_split_export", False)) and len(norm_shots) >= 2:
            split_clips = _split_storyboard_video_by_shots(
                out_path,
                norm_shots,
                find_tool("ffmpeg"),
                {"checkpoint": effective_ckpt, "lora": effective_lora, "size": actual_size},
            )
        meta_extra = {
            "shots_count": len(norm_shots),
            "shots_total_seconds": round(total_sec, 2),
            "shots_total_frames": total_frames,
            "shots_prompts": [str(sh.get("prompt") or "") for sh in norm_shots],
            "prompt": " || ".join(str(sh.get("prompt") or "") for sh in norm_shots),
            **({"split_clips": split_clips} if split_clips else {}),
        }
    _write_output_meta(out_path, {
        "kind": "video",
        "created_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "checkpoint": effective_ckpt,
        "lora": effective_lora,
        "size": actual_size,
        "base_size": target_size,
        "upscaler": str(eff.get("upscaler") or ""),
        "upscaler_family": str(eff.get("upscaler_family") or ""),
        "latent_upscaler": str(eff.get("latent_upscaler") or ""),
        "controlnet": str(eff.get("controlnet") or ""),
        "dials": list(eff.get("dials") or []),
        "seconds": meta_seconds,
        "frames": meta_frames,
        "seed": actual_seed,
        "requested_seed": orig_seed,
        "prompt": req.prompt.strip(),
        "params": {**req.model_dump(), "seed": orig_seed},
        **meta_extra,
    })
    res_vid: dict[str, Any] = {
        "kind": "video",
        "path": str(out_path),
        "url": out_url,
        "name": out_path.name,
        "rel": out_rel,
        "output_rel": out_rel,
        "size": actual_size,
        "seconds": meta_seconds if submode == "inpaint" else req.seconds,
        "seed": actual_seed,
    }
    if meta_extra.get("split_clips"):
        res_vid["split_clips"] = meta_extra["split_clips"]
    _record_last_run(
        "video",
        checkpoint=effective_ckpt,
        lora=effective_lora,
        size=actual_size,
        frames=meta_frames,
        duration=meta_seconds,
        quant=str(cfg.get("text_quant") or ""),
        shots=len(norm_shots) if submode == "shots" else 1,
        name=out_path.stem,
    )
    return res_vid


def _worker_gen_swap(
    req: SwapGenReq,
    cfg: dict[str, Any],
    doc: dict[str, Any],
    requested_seed: int | None = None,
) -> dict[str, Any]:
    doc = _refresh_doc_if_queued_stale(cfg, doc)
    raw_req_seed = int(req.seed if req.seed is not None else -1)
    orig_seed = raw_req_seed if requested_seed is None else int(requested_seed)
    actual_seed = _resolve_runtime_seed(raw_req_seed)
    run_req = req.model_copy(update={"seed": actual_seed}) if actual_seed != raw_req_seed else req

    ffmpeg = find_tool("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("未检测到 FFmpeg，请先在顶部『模型管家』一键配置 FFmpeg。")

    role_raw = (req.role_image or "").strip()
    role_p = Path(role_raw) if role_raw else None
    guide_p = Path(req.guide_video.strip())
    scan_rm_pre = scan_models_directory(
        Path(cfg["models_dir"]) if cfg.get("models_dir") else None,
        gpu_cc=int(doc.get("gpu_cc") or 0),
        extra_roots=_fallback_model_roots(cfg, doc),
        tela_version=str(doc.get("tela_version") or ""),
    ) if cfg.get("models_dir") else {}
    has_visual_refmod = any(
        rm.get("has_visual")
        for rm in _parse_refmod_entries(req.refmods, scan_refmods=scan_rm_pre.get("available_refmods"))
    )
    if role_raw:
        if not role_p or not role_p.is_file():
            raise RuntimeError(f"找不到角色参考图：{role_raw}")
    elif not has_visual_refmod:
        raise RuntimeError("请上传角色参考图（或在 v0.5.1+ 中挂载视觉 RefMod 模块）。")
    if not guide_p.is_file():
        raise RuntimeError(f"找不到原动作视频：{guide_p}")

    meta = probe_media_file(guide_p)
    if (req.aspect or "").strip().lower() == "custom":
        target_size = resolve_video_size("custom", req.mp, req.size)
    elif req.aspect and req.aspect != "auto":
        target_size = resolve_video_size(req.aspect, req.mp, meta["suggested_size"])
    elif req.size and req.size != "auto" and "x" in req.size:
        ws, hs = req.size.split("x", 1)
        target_size = f"{align32(int(ws))}x{align32(int(hs))}"
    else:
        target_size = resolve_video_size(meta["suggested_aspect"], req.mp or "0.98", meta["suggested_size"])
    tw, th = [int(x) for x in target_size.split("x")]

    # Pre-flight validation BEFORE spending time on FFmpeg preprocessing!
    if req.duration_mode == "preview_5s":
        raw_est_f = min(124, max(5, int(meta.get("nb_frames") or round(float(meta.get("duration") or 5.0) * 24.0))))
        est_grid_f, _ = _calc_h3_tail_pad_frames(raw_est_f)
        est_dur = max(5.17, round(est_grid_f / 24.0, 2))
    else:
        raw_est_f = int(meta.get("nb_frames") or round(float(meta.get("duration") or 15.0) * 24.0))
        est_grid_f, _ = _calc_h3_tail_pad_frames(raw_est_f) if raw_est_f >= 5 else (0, 0)
        est_dur = round(est_grid_f / 24.0, 2) if est_grid_f > 0 else float(meta.get("duration") or 15.0)
    pre_plan = compile_swap_plan(run_req, cfg, doc, target_size=target_size, clip_dur=est_dur, is_preview=False)
    if pre_plan["has_errors"]:
        _raise_if_plan_blocked(pre_plan)

    ts = datetime.datetime.now().strftime("%m%d_%H%M%S")
    stem = f"swap_{ts}_{'5s' if req.duration_mode == 'preview_5s' else 'full'}"
    swap_root = OUTPUT_DIR / "swaps"
    out_path = resolve_out_path(swap_root, req.out_name, f"{stem}.mp4", ".mp4")
    out_rel = out_path.resolve().relative_to(swap_root.resolve()).as_posix()
    out_url = outputs_url(out_path, OUTPUT_DIR) or f"/outputs/swaps/{out_rel}"
    orig_ref_path = out_path.with_name(f"{out_path.stem}_orig_ref.mp4")
    orig_url = outputs_url(orig_ref_path, OUTPUT_DIR)
    guide_input_path = _safe_tela_io_dir() / f"guide_{ts}_{uuid.uuid4().hex[:6]}_in.mp4"

    in_time_args: list[str] = []
    out_time_args: list[str] = []
    if req.duration_mode == "preview_5s":
        start_s = max(0.0, float(req.start_sec))
        src_dur = float(meta.get("duration") or 0.0)
        if src_dur > 0:
            if src_dur <= 5.5:
                if start_s > 0.0:
                    TASKS.log(f"原视频总长 {src_dur:.2f}s，已自动从 0.0s 起完整取段（忽略起始秒 {start_s:.1f}s）。")
                start_s = 0.0
            elif start_s + 5.17 > src_dur:
                clamped_s = max(0.0, round(src_dur - 5.20, 2))
                TASKS.log(f"起始秒 {start_s:.1f}s 剩余时长不足 5 秒，已自动前移至 {clamped_s:.2f}s。")
                start_s = clamped_s
        if start_s > 0:
            in_time_args = ["-ss", f"{start_s:.2f}"]
        out_time_args = ["-frames:v", "124", "-t", "5.18"]

    crop_fit = f"scale={tw}:{th}:force_original_aspect_ratio=increase,crop={tw}:{th},setsar=1"

    TASKS.log("第 1/2 步：正在使用 FFmpeg 无变形居中裁切并对齐 24fps 帧率...")
    rc_orig = TASKS.run_cmd([
        ffmpeg, "-y", *in_time_args, "-i", str(guide_p),
        "-r", "24", "-vf", crop_fit, *out_time_args,
        "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
        str(orig_ref_path),
    ])
    if rc_orig != 0 or not orig_ref_path.is_file():
        raise RuntimeError("FFmpeg 预处理原视频失败。")

    # From here on, orig_ref_path / guide_input_path are temp artifacts owned by this
    # worker: on ANY failure (blur step, plan validation, tela run) unlink them so no
    # orphaned .mp4 lingers under outputs/swaps or the tela io cache. On success
    # orig_ref_path survives because it is served as the comparison `orig_url`.
    orig_frames = 0
    pad_frames = 0
    try:
        orig_meta = probe_media_file(orig_ref_path)
        orig_frames = int(orig_meta.get("nb_frames") or 0)
        if orig_frames <= 0 and float(orig_meta.get("duration") or 0.0) > 0:
            orig_frames = int(round(float(orig_meta["duration"]) * 24.0))
        grid_frames, pad_frames = _calc_h3_tail_pad_frames(orig_frames)
        orig_has_audio = bool(orig_meta.get("has_audio"))

        if req.blur_mode == "none":
            if pad_frames > 0:
                TASKS.log(
                    f"原片段 {orig_frames} 帧 ({orig_frames / 24.0:.2f}s) 不足 17k+5 网格，已临时尾帧补齐 +{pad_frames} 帧至 {grid_frames} 帧防引擎截短，渲染后将裁回精确 {orig_frames} 帧。"
                )
                if not _pad_video_tail_frames(
                    ffmpeg,
                    orig_ref_path,
                    guide_input_path,
                    orig_frames=orig_frames,
                    pad_frames=pad_frames,
                    has_audio=orig_has_audio,
                    crf=18,
                ):
                    raise RuntimeError("FFmpeg 尾帧补齐预处理原视频失败。")
            else:
                shutil.copy2(str(orig_ref_path), str(guide_input_path))
        else:
            if req.blur_mode == "full_body":
                blur_vf = "split[main][tmp];[tmp]crop=iw*0.68:ih*0.76:iw*0.16:ih*0.10,avgblur=22[blur];[main][blur]overlay=W*0.16:H*0.10"
            else:
                blur_vf = "split[main][tmp];[tmp]crop=iw*0.56:ih*0.42:iw*0.22:ih*0.08,avgblur=26[blur];[main][blur]overlay=W*0.22:H*0.08"
            if pad_frames > 0:
                TASKS.log(
                    f"原片段 {orig_frames} 帧 ({orig_frames / 24.0:.2f}s) 不足 17k+5 网格，已临时尾帧补齐 +{pad_frames} 帧至 {grid_frames} 帧防引擎截短，渲染后将裁回精确 {orig_frames} 帧。"
                )
                if not _pad_video_tail_frames(
                    ffmpeg,
                    orig_ref_path,
                    guide_input_path,
                    orig_frames=orig_frames,
                    pad_frames=pad_frames,
                    has_audio=orig_has_audio,
                    vf_prefix=blur_vf,
                    crf=18,
                ):
                    raise RuntimeError("FFmpeg 模糊预处理原视频失败。")
            else:
                rc_ff = TASKS.run_cmd([
                    ffmpeg, "-y", "-i", str(orig_ref_path),
                    "-r", "24", "-vf", blur_vf,
                    "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
                    str(guide_input_path),
                ])
                if rc_ff != 0 or not guide_input_path.is_file():
                    raise RuntimeError("FFmpeg 模糊预处理原视频失败。")

        in_meta = probe_media_file(guide_input_path)
        if req.audio_mode in ("auto", "forced"):
            if in_meta["has_audio"]:
                final_audio = "forced"
            else:
                final_audio = "generate"
                TASKS.log("提示：原动作视频不含音轨，已自动切换为 AI 同步配音 (generate)。")
        else:
            final_audio = req.audio_mode

        extra_imgs = [Path(p.strip()) for p in req.extra_ref_images if p.strip() and Path(p.strip()).is_file()][:6]

        custom_prompt = _unwrap_nested_swap_prompt(req.custom_prompt)
        is_viggle_edit = (req.swap_engine or "ref2va").strip().lower() == "viggle_edit"
        if custom_prompt.strip():
            final_prompt = custom_prompt.strip()
        elif is_viggle_edit:
            final_prompt = (req.role_desc or req.target_desc or "Edit the video according to the reference keyframes.").strip()
        elif _is_complete_prompt(req.role_desc):
            final_prompt = req.role_desc.strip()
        else:
            final_prompt = _build_swap_prompt(
                role_desc=req.role_desc,
                target_desc=req.target_desc,
                char_type=req.char_type,
                prompt_style=req.prompt_style,
                is_turnaround=req.is_turnaround,
                keep_bg=req.keep_bg,
                blur_mode=req.blur_mode,
                keep_audio=final_audio == "forced",
                extra_count=len(extra_imgs),
            )

        clip_dur = float(in_meta.get("duration") or (5.17 if req.duration_mode == "preview_5s" else 15.0))
        pfile = _write_utf8_prompt_file("swap", final_prompt)
        neg_arg = ""
        if float(req.cfg or 1.0) > 1.0 and req.prompt_neg.strip():
            neg_file = _write_utf8_prompt_file("swap_neg", req.prompt_neg)
            neg_arg = f"@{neg_file}"

        tela_out_path, is_staged = _prepare_render_out_path(out_path)
        plan = compile_swap_plan(
            run_req,
            cfg,
            doc,
            target_size=target_size,
            clip_dur=clip_dur,
            final_audio=final_audio,
            guide_input_path_str=str(guide_input_path),
            out_path_str=str(tela_out_path),
            prompt_arg=f"@{pfile}",
            neg_prompt_arg=neg_arg,
            is_preview=False,
        )
        _raise_if_plan_blocked(plan)

        eff = plan["effective"]
        final_ckpt = eff["checkpoint"]
        final_lora = eff["lora"]
        if eff["guide_mp"]:
            TASKS.log(f"参考视频精细度：guide_megapixels={eff['guide_mp']} (默认 0.23)")
        if eff["use_window"]:
            TASKS.log(f"▶ 启用长视频分窗换人 (时长={clip_dur:.1f}s, 窗口={eff['window_frames']}帧, 重叠={eff['window_overlap']}帧)")

        eng_tag = "Viggle 视频编辑" if is_viggle_edit else ("Viggle 换人" if (req.swap_engine or "").strip().lower() == "viggle_swap" else "Tela 角色替换")
        TASKS.log(f"第 2/2 步：启动 {eng_tag} ({target_size}, 片段={clip_dur:.1f}s) ...")
        TASKS.log(f"实际随机种子：{actual_seed}" if orig_seed < 0 else f"固定种子：{actual_seed}")
        post_upscale_cmd_sw = plan.get("post_upscale_cmd") or []
        stage2_tmp_sw = Path(plan["stage2_tmp_path"]) if (post_upscale_cmd_sw and plan.get("stage2_tmp_path")) else None
        rc = -1
        try:
            runtime_env = _tela_runtime_env(cfg)
            if post_upscale_cmd_sw and stage2_tmp_sw is not None:
                TASKS.log(f"▶ [阶段 1/2] 正在执行换人一采 + 潜空间二采 (SelfLift → {eff.get('stage2_size', '')}) ...")
                rc = TASKS.run_cmd(plan["cmd"], env=runtime_env, capture_tela_hud=True)
                if rc == 0 and stage2_tmp_sw.is_file():
                    TASKS.log(f"▶ [阶段 2/2] 二采完成（显存已释放），接力执行像素后处理超分 (→ {eff.get('final_size', '')}) ...")
                    rc = TASKS.run_cmd(post_upscale_cmd_sw, env=runtime_env, capture_tela_hud=True)
            else:
                rc = TASKS.run_cmd(plan["cmd"], env=runtime_env, capture_tela_hud=True)
            if rc == 0:
                _finalize_render_out_path(tela_out_path, out_path, is_staged)
        finally:
            if stage2_tmp_sw is not None:
                stage2_tmp_sw.unlink(missing_ok=True)
            if is_staged:
                tela_out_path.unlink(missing_ok=True)
            guide_input_path.unlink(missing_ok=True)
        if rc != 0 or not out_path.is_file():
            raise RuntimeError(f"换人渲染失败：{TASKS.last_tela_error() or '请点击上方日志查看详情'}")
    except BaseException:
        orig_ref_path.unlink(missing_ok=True)
        guide_input_path.unlink(missing_ok=True)
        raise

    if pad_frames > 0 and orig_frames > 0:
        raw_out_meta = probe_media_file(out_path)
        raw_out_frames = int(raw_out_meta.get("nb_frames") or 0)
        if raw_out_frames <= 0 and float(raw_out_meta.get("duration") or 0.0) > 0:
            raw_out_frames = int(round(float(raw_out_meta["duration"]) * 24.0))
        if raw_out_frames > orig_frames:
            if _trim_video_to_exact_frames(
                ffmpeg,
                out_path,
                orig_frames,
                crf=int(req.crf if req.crf is not None else 16),
                pix_fmt=req.pix_fmt,
            ):
                TASKS.log(
                    f"已裁去临时补齐的 {raw_out_frames - orig_frames} 帧尾帧，成片精确对齐原片段 {orig_frames} 帧 ({orig_frames / 24.0:.2f}s)。"
                )

    final_meta = probe_media_file(out_path)
    final_frames = int(final_meta.get("nb_frames") or 0)
    if final_frames <= 0 and float(final_meta.get("duration") or 0.0) > 0:
        final_frames = int(round(float(final_meta["duration"]) * 24.0))
    if final_frames <= 0:
        final_frames = orig_frames if orig_frames > 0 else int(round(clip_dur * 24.0))
    final_dur = float(final_meta.get("duration") or 0.0)
    if final_dur <= 0:
        final_dur = (orig_frames / 24.0) if orig_frames > 0 else clip_dur

    actual_size = _resolve_actual_output_size(
        out_path,
        target_size,
        str(eff.get("upscaler") or ""),
        float(getattr(req, "upscaler_scale", 2.0) or 2.0),
        str(eff.get("upscaler_family") or ""),
        latent_upscaler_spec=str(eff.get("latent_upscaler") or ""),
        latent_scale=float(eff.get("latent_upscaler_scale") or 2.0),
    )
    _write_output_meta(out_path, {
        "kind": "swap",
        "created_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "checkpoint": final_ckpt,
        "lora": final_lora,
        "size": actual_size,
        "base_size": target_size,
        "upscaler": str(eff.get("upscaler") or ""),
        "upscaler_family": str(eff.get("upscaler_family") or ""),
        "latent_upscaler": str(eff.get("latent_upscaler") or ""),
        "controlnet": str(eff.get("controlnet") or ""),
        "dials": list(eff.get("dials") or []),
        "duration": round(final_dur, 2),
        "frames": final_frames,
        "seed": actual_seed,
        "requested_seed": orig_seed,
        "prompt": final_prompt,
        "params": {**req.model_dump(), "seed": orig_seed},
    })
    _record_last_run(
        "swap",
        checkpoint=final_ckpt,
        lora=final_lora,
        size=actual_size,
        frames=final_frames,
        duration=round(final_dur, 2),
        quant=str(cfg.get("text_quant") or ""),
        name=out_path.stem,
    )
    return {
        "kind": "swap",
        "path": str(out_path),
        "url": out_url,
        "orig_url": orig_url if orig_ref_path.is_file() else "",
        "name": out_path.name,
        "rel": out_rel,
        "output_rel": out_rel,
        "size": actual_size,
        "seed": actual_seed,
    }


def _worker_gen_upscale(
    req: UpscaleReq,
    cfg: dict[str, Any],
    doc: dict[str, Any],
    requested_seed: int | None = None,
) -> dict[str, Any]:
    doc = _refresh_doc_if_queued_stale(cfg, doc)
    raw_req_seed = int(req.seed if req.seed is not None else -1)
    orig_seed = raw_req_seed if requested_seed is None else int(requested_seed)
    actual_seed = _resolve_runtime_seed(raw_req_seed)
    run_req = req.model_copy(update={"seed": actual_seed}) if actual_seed != raw_req_seed else req

    in_p = Path((req.input_path or "").strip())
    if not in_p.is_file():
        raise RuntimeError(f"找不到输入文件：{req.input_path}")
    is_vid = _is_video_path(str(in_p))
    ext = ".mp4" if is_vid else ".png"
    ts = datetime.datetime.now().strftime("%m%d_%H%M%S")
    is_relay = "relay" in (req.upscaler or "").lower()
    eng_tag = "relayvsr" if is_relay else "seedvr2"
    auto_name = f"up_{eng_tag}_{ts}_{float(req.scale or 2.0):g}x{ext}"
    up_root = OUTPUT_DIR / "upscales"
    out_path = resolve_out_path(up_root, req.out_name, auto_name, ext)
    out_rel = out_path.resolve().relative_to(up_root.resolve()).as_posix()
    out_url = outputs_url(out_path, OUTPUT_DIR) or f"/outputs/upscales/{out_rel}"

    tela_out_path, is_staged = _prepare_render_out_path(out_path)
    plan = compile_upscale_plan(run_req, cfg, doc, out_path_str=str(tela_out_path), is_preview=False)
    _raise_if_plan_blocked(plan)

    eff = plan["effective"]
    TASKS.log(f"执行高清超分 ({eff['upscaler_family'] or req.upscaler}, {float(req.scale or 2.0):g}×, 输入={in_p.name}) ...")
    if not is_relay:
        TASKS.log(f"实际随机种子：{actual_seed}" if orig_seed < 0 else f"固定种子：{actual_seed}")
    rc = -1
    try:
        rc = TASKS.run_cmd(plan["cmd"], env=_tela_runtime_env(cfg), capture_tela_hud=True)
        if rc == 0:
            _finalize_render_out_path(tela_out_path, out_path, is_staged)
    finally:
        if is_staged:
            tela_out_path.unlink(missing_ok=True)
    if rc != 0 or not out_path.is_file():
        raise RuntimeError(f"高清超分失败：{TASKS.last_tela_error() or '请点击上方日志查看详情'}")

    out_size = ""
    if is_vid:
        ometa = probe_media_file(out_path)
        if ometa.get("width") and ometa.get("height"):
            out_size = f"{ometa['width']}x{ometa['height']}"
    else:
        iw, ih, _ = _probe_image_dimensions(out_path)
        if iw > 0 and ih > 0:
            out_size = f"{iw}x{ih}"

    _write_output_meta(out_path, {
        "kind": "upscale",
        "created_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "upscaler": eff["upscaler"],
        "upscaler_family": eff["upscaler_family"],
        "scale": float(req.scale or 2.0),
        "size": out_size,
        "seed": actual_seed,
        "requested_seed": orig_seed,
        "params": {**req.model_dump(), "seed": orig_seed},
    })
    return {
        "kind": "upscale",
        "path": str(out_path),
        "url": out_url,
        "name": out_path.name,
        "rel": out_rel,
        "output_rel": out_rel,
        "size": out_size,
        "seed": actual_seed,
    }


# ==============================================================================
# Batch Queue, Persisted History, Last-Frame Extraction & Hardened LAN MCP
# ==============================================================================
def _get_doc_for_enqueue(cfg: dict[str, Any]) -> dict[str, Any]:
    mdir = cfg.get("models_dir", "")
    if QUEUE_CTRL.is_any_busy() or TASKS.running:
        doc = dict(get_cached_doctor(mdir, max_age=30.0))
        doc["_stale_while_busy"] = True
        return doc
    return run_tela_doctor(mdir)


def _render_task_base_title(kind: str, req: Any) -> str:
    if kind == "image":
        if (getattr(req, "image_submode", "standard") or "standard").strip().lower() == "inpaint":
            return "局部重绘 / FaceFix 图像"
        return "生成超清图像"
    if kind == "upscale":
        eng = "RelayVSR" if "relay" in str(getattr(req, "upscaler", "")).lower() else "SeedVR2"
        sc = float(getattr(req, "scale", 2.0) or 2.0)
        return f"高清超分 ({eng} {sc:g}×)"
    if kind == "video":
        vsub = (getattr(req, "video_submode", "standard") or "standard").strip().lower()
        if vsub == "shots":
            return f"多镜头故事板连拍 ({len(getattr(req, 'shots', None) or [])}镜)"
        if vsub == "inpaint":
            return f"视频局部重绘 ({req.seconds:g}秒)"
        frames = seconds_to_h3_frames(req.seconds)
        return f"生成 {req.seconds:g} 秒 ({frames}帧) 有声视频"
    eng = (getattr(req, "swap_engine", "ref2va") or "ref2va").strip().lower()
    prefix = "Viggle 视频编辑" if eng == "viggle_edit" else ("Viggle 换人" if eng == "viggle_swap" else "视频换人")
    return f"{prefix} (5秒试片)" if getattr(req, "duration_mode", "preview_5s") == "preview_5s" else f"{prefix} (全长输出)"


def _enqueue_render_batch(
    kind: str,
    req: ImageGenReq | VideoGenReq | SwapGenReq | UpscaleReq,
    cfg: dict[str, Any],
    doc: dict[str, Any],
    source: str = "webui",
) -> dict[str, Any]:
    worker_map = {
        "image": _worker_gen_image,
        "video": _worker_gen_video,
        "swap": _worker_gen_swap,
        "upscale": _worker_gen_upscale,
    }
    worker_fn = worker_map[kind]
    if source == "webui":
        readiness = _preview_render_plan(PreviewCmdReq(task=kind, params=req.model_dump()), cfg, doc)["readiness"]
        if not readiness["ready"]:
            raise HTTPException(status_code=400, detail="；".join(readiness["reasons"]))
    orig_requested_seed = int(req.seed if req.seed is not None else -1)
    seeds = expand_batch_seeds(orig_requested_seed, int(req.batch_count or 1), str(req.batch_seed_mode or "random"))
    total = len(seeds)
    batch_group = uuid.uuid4().hex[:8] if total > 1 else ""
    base_title = _render_task_base_title(kind, req)
    prompt_preview = (
        getattr(req, "prompt", "")
        or getattr(req, "custom_prompt", "")
        or getattr(req, "role_desc", "")
        or (Path(str(getattr(req, "input_path", "") or "")).name if kind == "upscale" else "")
        or ""
    ).strip()

    batch_specs: list[dict[str, Any]] = []
    used_seeds: set[int] = set()
    for idx, seed_val in enumerate(seeds, 1):
        actual_seed = _resolve_runtime_seed(seed_val, avoid=used_seeds)
        used_seeds.add(actual_seed)
        item_req = req.model_copy(
            deep=True,
            update={
                "seed": actual_seed,
                "batch_count": 1,
                "batch_seed_mode": req.batch_seed_mode,
            },
        )
        reuse_params = {**item_req.model_dump(mode="json"), "seed": orig_requested_seed}
        title = base_title
        if total > 1:
            seed_tag = f"seed={actual_seed}"
            title = f"{base_title} [{idx}/{total} · {seed_tag}]"
        batch_specs.append({
            "kind": kind,
            "title": title,
            "target_fn": worker_fn,
            "target_args": (item_req, cfg, doc, orig_requested_seed),
            "params": reuse_params,
            "prompt": prompt_preview,
            "out_name": str(item_req.out_name or ""),
            "seed": actual_seed,
            "seed_mode": str(req.batch_seed_mode or "random"),
            "batch_group": batch_group,
            "batch_index": idx,
            "batch_total": total,
        })

    try:
        queued_tasks = QUEUE_CTRL.enqueue_render_batch(batch_specs, source=source)
    except RuntimeError as exc:
        if source == "webui":
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        raise

    return {
        "ok": True,
        "queued": len(queued_tasks),
        "tasks": queued_tasks,
        "queue": QUEUE_CTRL.snapshot(),
    }


@app.post("/api/generate/image")
def api_gen_image(req: ImageGenReq) -> dict[str, Any]:
    cfg = load_config()
    if not cfg.get("models_dir"):
        raise HTTPException(status_code=400, detail="请先配置模型目录")
    record_session_prompt("image", req.prompt)
    doc = _get_doc_for_enqueue(cfg)
    return _enqueue_render_batch("image", req, cfg, doc, source="webui")


@app.post("/api/generate/video")
def api_gen_video(req: VideoGenReq) -> dict[str, Any]:
    cfg = load_config()
    if not cfg.get("models_dir"):
        raise HTTPException(status_code=400, detail="请先配置模型目录")
    record_session_prompt("video", req.prompt)
    doc = _get_doc_for_enqueue(cfg)
    return _enqueue_render_batch("video", req, cfg, doc, source="webui")


@app.post("/api/generate/swap")
def api_gen_swap(req: SwapGenReq) -> dict[str, Any]:
    cfg = load_config()
    if not cfg.get("models_dir"):
        raise HTTPException(status_code=400, detail="请先配置模型目录")
    if (req.custom_prompt or "").strip():
        record_session_prompt("swap", req.custom_prompt)
    doc = _get_doc_for_enqueue(cfg)
    return _enqueue_render_batch("swap", req, cfg, doc, source="webui")


@app.post("/api/generate/upscale")
def api_gen_upscale(req: UpscaleReq) -> dict[str, Any]:
    cfg = load_config()
    if not cfg.get("models_dir"):
        raise HTTPException(status_code=400, detail="请先配置模型目录")
    doc = _get_doc_for_enqueue(cfg)
    return _enqueue_render_batch("upscale", req, cfg, doc, source="webui")


@app.post("/api/extract-last-frame")
def api_extract_last_frame(req: ExtractLastFrameReq) -> dict[str, Any]:
    ffmpeg_bin = find_tool("ffmpeg")
    if not ffmpeg_bin:
        raise HTTPException(status_code=400, detail="未检测到 FFmpeg，请先在顶部『模型管家』一键配置 FFmpeg。")
    rel_target = (req.rel or req.name or "").strip()
    try:
        return extract_video_last_frame(
            OUTPUT_DIR,
            UPLOAD_DIR,
            req.kind,
            rel_target,
            ffmpeg_bin=ffmpeg_bin,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/storyboard/concat")
def api_storyboard_concat(req: StoryboardConcatReq) -> dict[str, Any]:
    clips_raw = [str(c or "").strip() for c in (req.clips or []) if str(c or "").strip()]
    if len(clips_raw) < 2:
        raise HTTPException(status_code=400, detail="请至少选择 2 个已生成的分镜视频再进行拼接")
    ffmpeg_bin = find_tool("ffmpeg")
    if not ffmpeg_bin:
        raise HTTPException(status_code=400, detail="未检测到 FFmpeg，请先在顶部『模型管家』一键配置 FFmpeg。")

    resolved_clips: list[Path] = []
    for raw_c in clips_raw:
        p = _ensure_upload_path(raw_c)
        if p.suffix.lower() not in _VIDEO_EXTS:
            raise HTTPException(status_code=400, detail=f"仅支持拼接视频文件：{p.name}")
        resolved_clips.append(p)

    vid_root = OUTPUT_DIR / "videos"
    ts = datetime.datetime.now().strftime("%m%d_%H%M%S")
    out_path = resolve_out_path(vid_root, req.out_name, f"storyboard_concat_{ts}.mp4", ".mp4")
    out_rel = out_path.resolve().relative_to(vid_root.resolve()).as_posix()
    out_url = outputs_url(out_path, OUTPUT_DIR) or f"/outputs/videos/{out_rel}"

    concat_list = _safe_tela_io_dir() / f"concat_{ts}_{uuid.uuid4().hex[:6]}.txt"
    lines = []
    for cp in resolved_clips:
        escaped = str(cp.resolve()).replace("\\", "/").replace("'", "'\\''")
        lines.append(f"file '{escaped}'")
    concat_list.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        used_reencode = bool(req.reencode)
        ok = False
        err_msg = ""
        if not req.reencode:
            copy_cmd = [
                ffmpeg_bin,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_list),
                "-c",
                "copy",
                "-movflags",
                "+faststart",
                str(out_path),
            ]
            proc = subprocess.run(
                copy_cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=180,
                creationflags=creationflags,
            )
            ok = proc.returncode == 0 and out_path.is_file() and out_path.stat().st_size > 0
            if not ok:
                out_path.unlink(missing_ok=True)
                err_msg = _decode_text_bytes(proc.stderr or b"").strip()

        if not ok:
            used_reencode = True
            enc_cmd = [
                ffmpeg_bin,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_list),
                "-c:v",
                "libx264",
                "-crf",
                "16",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-movflags",
                "+faststart",
                str(out_path),
            ]
            proc2 = subprocess.run(
                enc_cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=300,
                creationflags=creationflags,
            )
            ok = proc2.returncode == 0 and out_path.is_file() and out_path.stat().st_size > 0
            if not ok:
                out_path.unlink(missing_ok=True)
                err2 = _decode_text_bytes(proc2.stderr or b"").strip()
                raise HTTPException(
                    status_code=500,
                    detail=f"分镜拼接失败：{(err2 or err_msg or f'exit {proc2.returncode}')[:200]}",
                )
    finally:
        concat_list.unlink(missing_ok=True)

    meta_probe = probe_media_file(out_path)
    sz_str = f"{meta_probe['width']}x{meta_probe['height']}" if (meta_probe.get("width") and meta_probe.get("height")) else ""
    _write_output_meta(out_path, {
        "kind": "video",
        "created_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "storyboard_concat": True,
        "reencoded": used_reencode,
        "source_clips": [p.name for p in resolved_clips],
        "size": sz_str,
        "seconds": float(meta_probe.get("duration") or 0.0),
    })
    return {
        "ok": True,
        "kind": "video",
        "path": str(out_path),
        "url": out_url,
        "name": out_path.name,
        "rel": out_rel,
        "output_rel": out_rel,
        "size": sz_str,
        "seconds": float(meta_probe.get("duration") or 0.0),
        "clip_count": len(resolved_clips),
        "reencoded": used_reencode,
    }


@app.get("/api/queue")
def api_get_queue() -> dict[str, Any]:
    return QUEUE_CTRL.snapshot()


@app.post("/api/queue/pause")
def api_queue_pause(req: QueuePauseReq) -> dict[str, Any]:
    paused = QUEUE_CTRL.set_paused(bool(req.paused))
    return {"ok": True, "paused": paused, "queue": QUEUE_CTRL.snapshot()}


@app.post("/api/queue/{task_id}/reorder")
def api_queue_reorder(task_id: str, req: QueueReorderReq) -> dict[str, Any]:
    moved = QUEUE_CTRL.reorder_pending(task_id, req.direction)
    return {"ok": moved, "queue": QUEUE_CTRL.snapshot()}


@app.delete("/api/queue/{task_id}")
def api_queue_remove(task_id: str) -> dict[str, Any]:
    snap = QUEUE_CTRL.snapshot()
    active = snap.get("active")
    if active and active.get("id") == task_id:
        TASKS.cancel()
        return {"ok": True, "action": "canceling_active", "queue": QUEUE_CTRL.snapshot()}
    removed = QUEUE_CTRL.remove_pending(task_id)
    if removed is None:
        raise HTTPException(status_code=404, detail="队列中找不到指定任务")
    return {"ok": True, "action": "removed_pending", "task": removed, "queue": QUEUE_CTRL.snapshot()}


@app.post("/api/queue/clear")
def api_queue_clear() -> dict[str, Any]:
    cleared = QUEUE_CTRL.clear_pending()
    return {"ok": True, "cleared": cleared, "queue": QUEUE_CTRL.snapshot()}


@app.get("/api/history")
def api_get_history(kind: str = "", status: str = "", search: str = "", limit: int = 200) -> dict[str, Any]:
    items = TASK_HISTORY.list_items(kind=kind, status=status, search=search, limit=min(max(1, limit), 500))
    return {"items": items, "total": TASK_HISTORY.count()}


@app.get("/api/history/{task_id}")
def api_get_history_detail(task_id: str) -> dict[str, Any]:
    item = QUEUE_CTRL.get_task(task_id, sanitize_paths=False)
    if item is None:
        raise HTTPException(status_code=404, detail="找不到指定任务记录")
    return {"ok": True, "task": item}


@app.post("/api/history/{task_id}/rerun")
def api_history_rerun(task_id: str) -> dict[str, Any]:
    item = QUEUE_CTRL.get_task(task_id, sanitize_paths=False)
    if item is None:
        raise HTTPException(status_code=404, detail="找不到指定任务记录")
    kind = str(item.get("kind") or "").strip().lower()
    raw_params = item.get("params")
    if kind not in ("image", "video", "swap", "upscale") or not isinstance(raw_params, dict):
        raise HTTPException(status_code=400, detail="该历史记录缺少可重跑参数")
    cfg = load_config()
    if not cfg.get("models_dir"):
        raise HTTPException(status_code=400, detail="请先配置模型目录")
    doc = _get_doc_for_enqueue(cfg)
    if kind == "image":
        req_obj: ImageGenReq | VideoGenReq | SwapGenReq | UpscaleReq = ImageGenReq(
            **{k: v for k, v in raw_params.items() if k in ImageGenReq.model_fields}
        )
    elif kind == "video":
        req_obj = VideoGenReq(**{k: v for k, v in raw_params.items() if k in VideoGenReq.model_fields})
    elif kind == "upscale":
        req_obj = UpscaleReq(**{k: v for k, v in raw_params.items() if k in UpscaleReq.model_fields})
    else:
        req_obj = SwapGenReq(**{k: v for k, v in raw_params.items() if k in SwapGenReq.model_fields})
    return _enqueue_render_batch(kind, req_obj, cfg, doc, source="webui")


@app.delete("/api/history/{task_id}")
def api_history_delete_one(task_id: str) -> dict[str, Any]:
    deleted = TASK_HISTORY.delete_one(task_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="找不到指定任务记录")
    return {"ok": True, "total": TASK_HISTORY.count()}


@app.post("/api/history/delete-many")
def api_history_delete_many(req: TaskIdsReq) -> dict[str, Any]:
    removed = TASK_HISTORY.delete_many(req.ids)
    return {"ok": True, "deleted": removed, "total": TASK_HISTORY.count()}


@app.post("/api/history/clear")
def api_history_clear(req: TaskClearReq) -> dict[str, Any]:
    if not req.confirm:
        raise HTTPException(status_code=400, detail="清空历史任务需要二次确认")
    removed = TASK_HISTORY.clear()
    return {"ok": True, "cleared": removed, "total": 0}


def _build_mcp_bridge() -> McpBridge:
    def _resolve_id(mid: str) -> str:
        return str(resolve_opaque_media_id(mid, UPLOAD_DIR, OUTPUT_DIR))

    def _get_caps() -> dict[str, Any]:
        cfg = load_config()
        models_dir = cfg.get("models_dir", "")
        doc = get_cached_doctor(models_dir, max_age=10.0)
        scan = scan_models_directory(
            Path(models_dir) if models_dir else None,
            gpu_cc=doc.get("gpu_cc", 0),
            extra_roots=_fallback_model_roots(cfg, doc),
            tela_version=str(doc.get("tela_version") or ""),
        )
        q = QUEUE_CTRL.snapshot(sanitize_paths=True)
        return {
            "studio_version": STUDIO_VERSION,
            "gpu_name": doc.get("gpu_name", ""),
            "gpu_cc": doc.get("gpu_cc", 0),
            "vram_total_gb": doc.get("vram_total_gb", 0.0),
            "vram_free_gb": doc.get("vram_free_gb", 0.0),
            "tela_version": doc.get("tela_version", ""),
            "tela_caps": doc.get("tela_caps") or {},
            "ready_for_image": bool(scan.get("ready_for_image")),
            "ready_for_video": bool(scan.get("ready_for_video")),
            "ready_for_swap": bool(scan.get("ready_for_swap")),
            "ready_for_upscale": bool(scan.get("ready_for_upscale")),
            "ready_for_relayvsr": bool(scan.get("ready_for_relayvsr")),
            "ready_for_seedvr2_3b": bool(scan.get("ready_for_seedvr2_3b")),
            "ready_for_seedvr2_7b": bool(scan.get("ready_for_seedvr2_7b")),
            "has_h3_image_dit": bool(scan.get("has_h3_image_dit")),
            "has_viggle_remake_swap": bool(scan.get("has_viggle_remake_swap")),
            "has_viggle_remake_edit": bool(scan.get("has_viggle_remake_edit")),
            "checkpoints": [d.get("filename", "") for d in (scan.get("available_dit") or []) if d.get("filename")],
            "upscalers": [u.get("filename", "") for u in (scan.get("available_upscalers") or []) if u.get("filename")],
            "text_encoders": [t.get("filename", "") for t in (scan.get("available_text_encoders") or []) if t.get("filename")],
            "loras": [l.get("filename", "") for l in (scan.get("available_loras") or []) if l.get("filename")],
            "refmods": [r.get("name", "") for r in (scan.get("available_refmods") or []) if r.get("name")],
            "queue_active": q.get("active") is not None,
            "queue_pending_count": q.get("pending_count", 0),
            "queue_paused": bool(q.get("paused")),
        }

    def _submit_image(args: dict[str, Any]) -> dict[str, Any]:
        cfg = load_config()
        if not cfg.get("models_dir"):
            raise RuntimeError("请先在宿主机 Tela Studio 配置模型目录")
        doc = _get_doc_for_enqueue(cfg)
        refs = [_resolve_id(mid) for mid in (args.get("ref_media_ids") or [])[:9]]
        canvas_p = _resolve_id(str(args["canvas_media_id"])) if args.get("canvas_media_id") else ""
        mask_p = _resolve_id(str(args["mask_media_id"])) if args.get("mask_media_id") else ""
        req = ImageGenReq(
            image_submode="inpaint" if canvas_p or args.get("submode") == "inpaint" else "standard",
            prompt=str(args.get("prompt") or "").strip(),
            aspect=str(args.get("aspect") or "9:16"),
            megapixels=str(args.get("megapixels") or "4mp"),
            size=str(args.get("size") or ""),
            checkpoint=str(args.get("checkpoint") or "auto"),
            lora=str(args.get("lora") or "none"),
            lora_strength=float(args.get("lora_strength") if args.get("lora_strength") is not None else 1.0),
            steps=int(args.get("steps") or 0),
            cfg=float(args.get("cfg") if args.get("cfg") is not None else 1.0),
            seed=int(args.get("seed") if args.get("seed") is not None else -1),
            out_name=str(args.get("out_name") or ""),
            batch_count=int(args.get("count") or 1),
            batch_seed_mode=str(args.get("seed_mode") or "random"),
            ref_images=refs,
            canvas_path=canvas_p,
            mask_path=mask_p,
            mask_invert=bool(args.get("mask_invert", False)),
            mask_grow=int(args.get("mask_grow") or 0),
            mask_feather=int(args.get("mask_feather") or 0),
            denoise=float(args.get("denoise") if args.get("denoise") is not None else 0.75),
            diff_diffusion=str(args.get("diff_diffusion") or "auto"),
            facefix=bool(args.get("facefix", False)),
            color_match=str(args.get("color_match") or "off"),
            refmods=list(args.get("refmods") or []),
            gpu_limit=int(args["gpu_limit"]) if args.get("gpu_limit") is not None else None,
            extra_args="",
        )
        res = _enqueue_render_batch("image", req, cfg, doc, source="mcp")
        return {
            "ok": True,
            "queued": res["queued"],
            "task_ids": [t["id"] for t in res["tasks"]],
        }

    def _submit_video(args: dict[str, Any]) -> dict[str, Any]:
        cfg = load_config()
        if not cfg.get("models_dir"):
            raise RuntimeError("请先在宿主机 Tela Studio 配置模型目录")
        doc = _get_doc_for_enqueue(cfg)
        submode_raw = str(args.get("submode") or "single").strip().lower()
        submode = "standard" if submode_raw == "single" else submode_raw
        if submode not in ("standard", "multiref", "fl2va", "inpaint", "shots"):
            submode = "standard"
        single_p = _resolve_id(args["single_media_id"]) if args.get("single_media_id") else ""
        first_p = _resolve_id(args["first_media_id"]) if args.get("first_media_id") else ""
        last_p = _resolve_id(args["last_media_id"]) if args.get("last_media_id") else ""
        canvas_p = _resolve_id(str(args["canvas_media_id"])) if args.get("canvas_media_id") else ""
        mask_p = _resolve_id(str(args["mask_media_id"])) if args.get("mask_media_id") else ""
        ref_items = [_resolve_id(mid) for mid in (args.get("ref_media_ids") or [])[:26]]
        req = VideoGenReq(
            prompt=str(args.get("prompt") or "").strip(),
            video_submode=submode,
            aspect=str(args.get("aspect") or "16:9"),
            mp=str(args.get("megapixels") or "0.98"),
            size=str(args.get("size") or ""),
            seconds=float(args.get("seconds") if args.get("seconds") is not None else 5.0),
            checkpoint=str(args.get("checkpoint") or "auto"),
            lora=str(args.get("lora") or "auto"),
            lora_strength=float(args.get("lora_strength") if args.get("lora_strength") is not None else 1.0),
            steps=int(args.get("steps") or 0),
            cfg=float(args.get("cfg") if args.get("cfg") is not None else 1.0),
            seed=int(args.get("seed") if args.get("seed") is not None else -1),
            out_name=str(args.get("out_name") or ""),
            batch_count=int(args.get("count") or 1),
            batch_seed_mode=str(args.get("seed_mode") or "random"),
            ref_image=single_p,
            first_frame=first_p,
            last_frame=last_p,
            ref_items=ref_items,
            canvas_path=canvas_p,
            mask_path=mask_p,
            mask_invert=bool(args.get("mask_invert", False)),
            mask_grow=int(args.get("mask_grow") or 0),
            mask_feather=int(args.get("mask_feather") or 0),
            denoise=float(args.get("denoise") if args.get("denoise") is not None else 0.85),
            diff_diffusion=str(args.get("diff_diffusion") or "auto"),
            facefix=bool(args.get("facefix", False)),
            color_match=str(args.get("color_match") or "off"),
            refmods=list(args.get("refmods") or []),
            window_blend=str(args.get("window_blend") or "auto"),
            gpu_limit=int(args["gpu_limit"]) if args.get("gpu_limit") is not None else None,
            extra_args="",
        )
        res = _enqueue_render_batch("video", req, cfg, doc, source="mcp")
        return {
            "ok": True,
            "queued": res["queued"],
            "task_ids": [t["id"] for t in res["tasks"]],
        }

    def _submit_swap(args: dict[str, Any]) -> dict[str, Any]:
        cfg = load_config()
        if not cfg.get("models_dir"):
            raise RuntimeError("请先在宿主机 Tela Studio 配置模型目录")
        doc = _get_doc_for_enqueue(cfg)
        role_p = _resolve_id(str(args["role_media_id"])) if str(args.get("role_media_id") or "").strip() else ""
        vid_p = _resolve_id(str(args.get("video_media_id") or ""))
        extra_p = [_resolve_id(mid) for mid in (args.get("extra_media_ids") or [])[:6]]
        req = SwapGenReq(
            swap_engine=str(args.get("swap_engine") or "ref2va"),
            role_image=role_p,
            guide_video=vid_p,
            extra_ref_images=extra_p,
            refmods=list(args.get("refmods") or []),
            target_desc=str(args.get("target_desc") or ""),
            role_desc=str(args.get("role_desc") or ""),
            custom_prompt=str(args.get("custom_prompt") or ""),
            aspect=str(args.get("aspect") or "auto"),
            mp=str(args.get("megapixels") or "0.98"),
            size=str(args.get("size") or "auto"),
            duration_mode=str(args.get("duration_mode") or "preview_5s"),
            start_sec=float(args.get("start_sec") if args.get("start_sec") is not None else 0.0),
            seed=int(args.get("seed") if args.get("seed") is not None else -1),
            out_name=str(args.get("out_name") or ""),
            batch_count=int(args.get("count") or 1),
            batch_seed_mode=str(args.get("seed_mode") or "random"),
            pins=str(args.get("pins") or ""),
            keyframe_until=float(args.get("keyframe_until") if args.get("keyframe_until") is not None else 0.9),
            window_blend=str(args.get("window_blend") or "auto"),
            gpu_limit=int(args["gpu_limit"]) if args.get("gpu_limit") is not None else None,
            extra_args="",
        )
        res = _enqueue_render_batch("swap", req, cfg, doc, source="mcp")
        return {
            "ok": True,
            "queued": res["queued"],
            "task_ids": [t["id"] for t in res["tasks"]],
        }

    def _extract_last(kind: str, rel: str) -> dict[str, Any]:
        ffmpeg_bin = find_tool("ffmpeg")
        if not ffmpeg_bin:
            raise RuntimeError("宿主机未检测到 FFmpeg")
        res = extract_video_last_frame(OUTPUT_DIR, UPLOAD_DIR, kind, rel, ffmpeg_bin=ffmpeg_bin)
        return {
            "ok": True,
            "media_id": f"upload:{res['name']}",
            "name": res["name"],
            "width": res["width"],
            "height": res["height"],
        }

    def _get_status(task_id: str) -> dict[str, Any] | None:
        it = QUEUE_CTRL.get_task(task_id, sanitize_paths=True)
        if not it:
            return None
        kind = str(it.get("kind") or "")
        out_rel = str(it.get("output_rel") or it.get("output_name") or "")
        if it.get("status") == "done" and kind in KIND_TO_FOLDER and out_rel:
            it["output_id"] = f"{kind}:{out_rel}"
            it["artifact_path"] = f"/artifacts/{kind}/{out_rel}"
        return it

    def _cancel(task_id: str) -> dict[str, Any]:
        snap = QUEUE_CTRL.snapshot(sanitize_paths=True)
        active = snap.get("active")
        if active and active.get("id") == task_id:
            TASKS.cancel()
            return {"ok": True, "task_id": task_id, "action": "canceling_active"}
        removed = QUEUE_CTRL.remove_pending(task_id)
        if removed is not None:
            return {"ok": True, "task_id": task_id, "action": "removed_pending"}
        raise ValueError("队列中找不到指定任务")

    def _list_hist(kind: str, status: str, limit: int) -> list[dict[str, Any]]:
        raw = TASK_HISTORY.list_items(kind=kind, status=status, limit=min(max(1, limit), 100))
        sanitized: list[dict[str, Any]] = []
        for it in raw:
            pub = BatchQueueController.public_task(it, include_params=False, sanitize_paths=True)
            k = str(pub.get("kind") or "")
            out_rel = str(pub.get("output_rel") or pub.get("output_name") or "")
            if pub.get("status") == "done" and k in KIND_TO_FOLDER and out_rel:
                pub["output_id"] = f"{k}:{out_rel}"
                pub["artifact_path"] = f"/artifacts/{k}/{out_rel}"
            sanitized.append(pub)
        return sanitized

    return McpBridge(
        studio_version=STUDIO_VERSION,
        output_dir=OUTPUT_DIR,
        upload_dir=UPLOAD_DIR,
        get_capabilities=_get_caps,
        submit_image=_submit_image,
        submit_video=_submit_video,
        submit_swap=_submit_swap,
        extract_last_frame=_extract_last,
        list_queue=lambda: QUEUE_CTRL.snapshot(sanitize_paths=True),
        get_task_status=_get_status,
        cancel_task=_cancel,
        list_history=_list_hist,
    )


def _build_mcp_status(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    c = cfg if cfg is not None else load_config()
    st = MCP_SERVER.status()
    port = int(c.get("mcp_lan_port") or DEFAULT_MCP_PORT)
    token = str(c.get("mcp_lan_token") or "")
    enabled = bool(c.get("mcp_lan_enabled"))
    if not st["running"]:
        st["port"] = port
        local_url = f"http://127.0.0.1:{port}/mcp"
        lan_urls = [u.replace(f":{MCP_SERVER.status()['port']}/", f":{port}/") for u in st["lan_urls"]]
        st["local_url"] = local_url
        st["lan_urls"] = lan_urls
        primary_url = lan_urls[0] if lan_urls else local_url
        st["client_config_json"] = json.dumps(
            {
                "mcpServers": {
                    "tela-studio": {
                        "url": primary_url,
                        "headers": {"Authorization": f"Bearer {token or '<YOUR_MCP_TOKEN>'}"},
                    }
                }
            },
            ensure_ascii=False,
            indent=2,
        )
    return {
        **st,
        "enabled": enabled,
        "token": token,
        "has_token": bool(token),
    }


def _sync_mcp_server_from_config(cfg: dict[str, Any]) -> dict[str, Any]:
    enabled = bool(cfg.get("mcp_lan_enabled"))
    port = int(cfg.get("mcp_lan_port") or DEFAULT_MCP_PORT)
    if not enabled:
        MCP_SERVER.stop()
        return _build_mcp_status(cfg)
    token = str(cfg.get("mcp_lan_token") or "").strip()
    if not token:
        token = generate_mcp_token()
        cfg["mcp_lan_token"] = token
        save_config(cfg)
    res = MCP_SERVER.start(_build_mcp_bridge(), port, token)
    if not res.get("ok"):
        cfg["mcp_lan_enabled"] = False
        save_config(cfg)
    return _build_mcp_status(cfg)


@app.get("/api/mcp/status")
def api_mcp_status() -> dict[str, Any]:
    return _build_mcp_status()


@app.post("/api/mcp/config")
def api_mcp_config(req: McpConfigReq) -> dict[str, Any]:
    cfg = load_config()
    if req.port is not None:
        port_val = int(req.port)
        if not (1024 <= port_val <= 65535):
            raise HTTPException(status_code=400, detail="端口号必须在 1024-65535 之间")
        cfg["mcp_lan_port"] = port_val
    if req.enabled is not None:
        cfg["mcp_lan_enabled"] = bool(req.enabled)
    if cfg.get("mcp_lan_enabled") and not str(cfg.get("mcp_lan_token") or "").strip():
        cfg["mcp_lan_token"] = generate_mcp_token()
    save_config(cfg)
    want_enabled = bool(cfg.get("mcp_lan_enabled"))
    st = _sync_mcp_server_from_config(cfg)
    if want_enabled and not st.get("running"):
        raise HTTPException(status_code=500, detail=st.get("last_error") or "启动局域网 MCP 服务失败")
    return {"ok": True, "mcp": st}


@app.post("/api/mcp/rotate-token")
def api_mcp_rotate_token() -> dict[str, Any]:
    cfg = load_config()
    new_token = generate_mcp_token()
    cfg["mcp_lan_token"] = new_token
    save_config(cfg)
    MCP_SERVER.update_token(new_token)
    return {"ok": True, "mcp": _build_mcp_status(cfg)}


@app.post("/api/mcp/firewall")
def api_mcp_firewall(req: McpFirewallReq) -> dict[str, Any]:
    cfg = load_config()
    port = int(req.port if req.port is not None else (cfg.get("mcp_lan_port") or DEFAULT_MCP_PORT))
    res = configure_lan_firewall_rule(port, enable=bool(req.enable))
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("message") or "配置防火墙失败")
    return res


# ==============================================================================
# Standalone Window Launcher & Entrypoint
# ==============================================================================
def _can_bind_listen_port(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def _find_free_port(preferred: int = 17860) -> int:
    for port in range(preferred, preferred + 30):
        if _can_bind_listen_port(port):
            return port
    return preferred


def _resolve_listen_port() -> int:
    raw = (os.environ.get("TELA_PORT") or "").strip()
    if raw.isdigit():
        pinned = int(raw)
        if 1024 <= pinned <= 65535:
            # During supervised restart, wait briefly for the previous worker socket to close
            deadline = time.monotonic() + 3.5
            while time.monotonic() < deadline:
                if _can_bind_listen_port(pinned):
                    return pinned
                time.sleep(0.15)
            return _find_free_port(pinned)
    return _find_free_port(17860)


def _open_app_window(url: str) -> None:
    time.sleep(1.2)
    if os.name == "nt":
        browser_candidates = [
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / r"Microsoft\Edge\Application\msedge.exe",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / r"Microsoft\Edge\Application\msedge.exe",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / r"Google\Chrome\Application\chrome.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / r"Google\Chrome\Application\chrome.exe",
        ]
        for b in browser_candidates:
            if b.is_file():
                try:
                    subprocess.Popen([str(b), f"--app={url}", "--window-size=1400,920"])
                    return
                except Exception:
                    pass
    webbrowser.open(url)


def main() -> None:
    global _UVICORN_SERVER
    import uvicorn

    _configure_utf8_stdio()
    port = _resolve_listen_port()
    url = f"http://127.0.0.1:{port}"
    cfg = load_config()
    mcp_st = _sync_mcp_server_from_config(cfg) if cfg.get("mcp_lan_enabled") else None
    print(f"\n========================================================")
    print(f"  Tela Studio v{STUDIO_VERSION} {message('console.started')} / {message('console.started', 'en')}: {url}")
    if mcp_st and mcp_st.get("running"):
        for lu in (mcp_st.get("lan_urls") or [mcp_st.get("local_url")]):
            print(f"  [LAN MCP] {lu} (Bearer Token Auth)")
    print(f"  ({message('console.keep_open')} / {message('console.keep_open', 'en')})")
    print(f"========================================================\n")
    if os.environ.get("TELA_NO_BROWSER") != "1":
        threading.Thread(target=_open_app_window, args=(url,), daemon=True).start()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    _UVICORN_SERVER = server
    try:
        server.run()
    finally:
        try:
            MCP_SERVER.stop()
        except Exception:
            pass
    if _EXIT_CODE_OVERRIDE:
        sys.exit(_EXIT_CODE_OVERRIDE)


if __name__ == "__main__":
    main()
