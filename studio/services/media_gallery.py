# -*- coding: utf-8 -*-
"""Live hardware telemetry, render plan preview, upload deduplication, gallery, and media post-processing."""

from __future__ import annotations

import ctypes
import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading
import time
from typing import Any
from urllib.parse import quote, unquote
import uuid

from fastapi import HTTPException, UploadFile
from fastapi.responses import FileResponse

from studio.compilers.media_grid import (
    IMAGE_SIZE_MAP,
    VIDEO_SIZE_MAP,
    _IMAGE_EXTS,
    _MEDIA_SIZE_TAG_RE,
    _VIDEO_EXTS,
    _classify_aspect_for_dimensions,
    _probe_image_dimensions,
    detect_shot_cuts,
    plan_shot_segments,
    probe_media_file,
)
from studio.compilers.pipelines import (
    compile_image_plan,
    compile_swap_plan,
    compile_upscale_plan,
    compile_video_plan,
)
from studio.compilers.solver_guards import _plan_readiness, compute_vram_budget_presets
from studio.compilers.specs_features import _compute_pipeline_stage_sizes
from studio.core.config_store import _fallback_model_roots, load_config
from studio.core.context import (
    DEFAULT_CONTEXT,
    OUTPUT_DIR,
    ROOT_DIR,
    STUDIO_DIR,
    STUDIO_VERSION,
    TELA_EXE,
    UPLOAD_DIR,
    _SEG_TMP_RE,
    _decode_text_bytes,
    _read_text_utf8_or_gbk,
    app_attr,
)
from studio.core.config_store import _atomic_write_json
from studio.core.hardware_doctor import (
    _DOCTOR_CACHE,
    _DOCTOR_CACHE_LOCK,
    _find_nvidia_smi,
    check_cuda_runtime_details,
    enumerate_nvidia_gpus,
    find_tool,
    get_active_gpu_device,
    get_host_memory_info,
    inspect_nvidia_driver,
    list_windows_drives,
    probe_ffmpeg_capabilities,
    run_tela_doctor,
    _win_short_path,
)
from studio.core.integrity_guard import BOOT_ID, OFFICIAL_AUTHOR_INFO, verify_studio_integrity
from studio.model_registry import scan_models_directory
from studio.runtime import fmt_elapsed
from studio.schemas import (
    DeleteGalleryReq,
    DetectCutsReq,
    ExtractLastFrameReq,
    GalleryStarReq,
    ImageGenReq,
    PreviewCmdReq,
    StorageDedupReq,
    StoryboardConcatReq,
    SwapGenReq,
    UpscaleReq,
    VideoGenReq,
)
from studio.services.auto_shutdown import AUTO_SHUTDOWN
from studio.services.comfy_llm import _ensure_upload_path, _llm_configured
from studio.services.completion_notify import COMPLETION_NOTIFY
from studio.task_queue import extract_video_last_frame, outputs_url, resolve_out_path


# ==============================================================================
# Live Hardware / CPU Telemetry & Run-Fingerprint Tracking
# ==============================================================================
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
    os_mod = app_attr("os", os)
    if os_mod.name != "nt":
        return 0.0
    try:
        from ctypes import wintypes

        class _FILETIME(ctypes.Structure):
            _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]

        idle, kern, user = _FILETIME(), _FILETIME(), _FILETIME()
        if ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kern), ctypes.byref(user)):
            i = (idle.dwHighDateTime << 32) | idle.dwLowDateTime
            k = (kern.dwHighDateTime << 32) | kern.dwLowDateTime
            u = (user.dwHighDateTime << 32) | user.dwLowDateTime
            hw_lock = app_attr("_HW_LOCK", _HW_LOCK)
            cpu_last = app_attr("_CPU_LAST", _CPU_LAST)
            with hw_lock:
                prev = cpu_last.get("v")
                cpu_last["v"] = (i, k, u)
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
    hw_lock = app_attr("_HW_LOCK", _HW_LOCK)
    gpu_cache = app_attr("_GPU_LIVE_CACHE", _GPU_LIVE_CACHE)
    with hw_lock:
        cached = gpu_cache.get(dev)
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
    smi = app_attr("_find_nvidia_smi", _find_nvidia_smi)()
    sub_mod = app_attr("subprocess", subprocess)
    os_mod = app_attr("os", os)
    if smi:
        try:
            proc = sub_mod.run(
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
                creationflags=sub_mod.CREATE_NO_WINDOW if os_mod.name == "nt" else 0,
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
    with hw_lock:
        gpu_cache[dev] = (now, dict(out))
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
    hw_lock = app_attr("_HW_LOCK", _HW_LOCK)
    last_run = app_attr("_LAST_RUN", _LAST_RUN)
    with hw_lock:
        last_run.clear()
        last_run.update(rec)


def _load_last_run_from_meta() -> dict[str, Any]:
    out_dir = Path(app_attr("OUTPUT_DIR", OUTPUT_DIR))
    newest_t = 0.0
    newest_p: Path | None = None
    for sub in ("swaps", "videos", "images", "upscales"):
        sub_dir = out_dir / sub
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
        obj = json.loads(_read_text_utf8_or_gbk(newest_p))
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
    hw_lock = app_attr("_HW_LOCK", _HW_LOCK)
    last_run = app_attr("_LAST_RUN", _LAST_RUN)
    load_meta_fn = app_attr("_load_last_run_from_meta", _load_last_run_from_meta)
    doc_lock = app_attr("_DOCTOR_CACHE_LOCK", _DOCTOR_CACHE_LOCK)
    doc_cache = app_attr("_DOCTOR_CACHE", _DOCTOR_CACHE)
    with hw_lock:
        if not last_run:
            loaded = load_meta_fn()
            if loaded:
                last_run.update(loaded)
        info = dict(last_run)
    with doc_lock:
        doc_ver = str((doc_cache.get("data") or {}).get("tela_version") or "").strip()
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


def _preview_render_plan(req: PreviewCmdReq, cfg: dict[str, Any], doc: dict[str, Any]) -> dict[str, Any]:
    raw = dict(req.params or {})
    task_kind = (req.task or "video").strip().lower()
    if task_kind == "video":
        raw.setdefault("prompt", "")
        vreq = VideoGenReq(**{k: v for k, v in raw.items() if k in VideoGenReq.model_fields})
        plan = app_attr("compile_video_plan", compile_video_plan)(vreq, cfg, doc, is_preview=True)
    elif task_kind == "swap":
        if not str(raw.get("role_image") or "").strip() and not (raw.get("refmods") or []):
            raw["role_image"] = "<role_image>"
        raw.setdefault("guide_video", "<guide_video>")
        clip_dur = float(raw.pop("clip_duration", 0.0) or 0.0)
        sreq = SwapGenReq(**{k: v for k, v in raw.items() if k in SwapGenReq.model_fields})
        plan = app_attr("compile_swap_plan", compile_swap_plan)(sreq, cfg, doc, clip_dur=clip_dur, is_preview=True)
    elif task_kind == "upscale":
        ureq = UpscaleReq(**{k: v for k, v in raw.items() if k in UpscaleReq.model_fields})
        plan = app_attr("compile_upscale_plan", compile_upscale_plan)(ureq, cfg, doc, is_preview=True)
    else:
        raw.setdefault("prompt", "")
        ireq = ImageGenReq(**{k: v for k, v in raw.items() if k in ImageGenReq.model_fields})
        plan = app_attr("compile_image_plan", compile_image_plan)(ireq, cfg, doc, is_preview=True)
    plan.pop("cmd", None)
    plan.pop("post_upscale_cmd", None)
    plan.pop("stage2_tmp_path", None)
    plan["readiness"] = app_attr("_plan_readiness", _plan_readiness)(plan, task_kind)
    return plan


# ==============================================================================
# Safe ASCII Staging Dir, Upload Deduplication & Storage Cleaner
# ==============================================================================
def _safe_tela_io_dir() -> Path:
    """Returns an ASCII-safe temp/cache folder for CLI args passed to tela.exe on Windows."""
    out_dir = Path(app_attr("OUTPUT_DIR", OUTPUT_DIR))
    os_mod = app_attr("os", os)
    short_fn = app_attr("_win_short_path", _win_short_path)
    cache_dir = out_dir / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    if os_mod.name != "nt" or str(cache_dir).isascii():
        return cache_dir
    short_cache = short_fn(str(cache_dir))
    if short_cache and short_cache.isascii():
        return Path(short_cache)
    for cand in (
        Path(tempfile.gettempdir()) / "tela_studio_io",
        Path(os_mod.environ.get("ProgramData", r"C:\ProgramData")) / "tela_studio_io",
        Path(cache_dir.drive + "\\tela_studio_io") if cache_dir.drive else Path(r"C:\tela_studio_io"),
    ):
        cand_short = short_fn(str(cand)) if not str(cand).isascii() else str(cand)
        if cand_short and cand_short.isascii():
            try:
                Path(cand_short).mkdir(parents=True, exist_ok=True)
                return Path(cand_short)
            except OSError:
                continue
    return cache_dir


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


def _collect_active_queue_paths() -> set[str]:
    """Collects normalized filesystem paths referenced by active or pending queue jobs."""
    refs: set[str] = set()
    os_mod = app_attr("os", os)
    queue_ctrl = app_attr("QUEUE_CTRL", None)
    if queue_ctrl is None:
        return refs

    def _walk(val: Any) -> None:
        if isinstance(val, str):
            s = val.strip()
            if s and ("\\" in s or "/" in s):
                try:
                    refs.add(os_mod.path.normcase(str(Path(s).resolve())))
                except OSError:
                    pass
        elif isinstance(val, dict):
            for v in val.values():
                _walk(v)
        elif isinstance(val, (list, tuple)):
            for v in val:
                _walk(v)

    with queue_ctrl._lock:
        entries = ([queue_ctrl.active] if queue_ctrl.active else []) + list(queue_ctrl.pending)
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
    os_mod = app_attr("os", os)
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
                p_norm = os_mod.path.normcase(str(p.resolve()))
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
    active_paths = app_attr("_collect_active_queue_paths", _collect_active_queue_paths)()
    out_dir = Path(app_attr("OUTPUT_DIR", OUTPUT_DIR))

    groups: list[dict[str, Any]] = []
    up_dups = 0
    up_bytes = 0
    out_dups = 0
    out_bytes = 0

    if sc in ("uploads", "all"):
        uploads_dir = out_dir / "uploads"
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
            sub_dir = out_dir / sub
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


# ==============================================================================
# Output Sidecar Metadata, Color Transfer & Storyboard Splitting
# ==============================================================================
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
        info = app_attr("probe_media_file", probe_media_file)(out_path)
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


# ==============================================================================
# Lightweight Thumbnail Cache (/api/thumb) & Gallery Stars / Elapsed Helpers
# ==============================================================================
_THUMB_CACHE_MAX_FILES = 1500
_THUMB_ALLOWED_BUCKETS = ("swaps", "videos", "images", "upscales", "uploads")
_UPSCALE_SOURCE_EXTS = frozenset({
    ".png", ".jpg", ".jpeg", ".webp", ".bmp",
    ".mp4", ".mov", ".mkv", ".webm", ".avi",
})
_THUMB_LOCKS_GUARD = threading.Lock()
_THUMB_KEY_LOCKS: dict[str, threading.Lock] = {}

_GALLERY_STARS_LOCK = threading.Lock()


def _thumb_cache_dir() -> Path:
    out_dir = Path(app_attr("OUTPUT_DIR", OUTPUT_DIR))
    d = out_dir / "cache" / "thumbs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _thumb_url_for_output(output_url: str, width: int = 360, version: int | float | None = None) -> str:
    raw = str(output_url or "").strip()
    if not raw.startswith("/outputs/"):
        return ""
    url = f"/api/thumb?src={quote(raw, safe='')}&w={int(width)}"
    if version is not None and int(version) > 0:
        url += f"&v={int(version)}"
    return url


def _resolve_thumb_source(src: str) -> Path:
    """Validates thumbnail source path strictly within allowed OUTPUT_DIR buckets."""
    raw = unquote(str(src or "").strip())
    if not raw or "\x00" in raw:
        raise HTTPException(status_code=400, detail="无效的缩略图路径")

    out_root = Path(app_attr("OUTPUT_DIR", OUTPUT_DIR)).resolve()
    norm = raw.replace("\\", "/")

    if norm.startswith("/outputs/"):
        rel = norm[len("/outputs/") :].lstrip("/")
    elif norm.startswith("/") or re.match(r"^[A-Za-z]:", norm) or Path(raw).is_absolute():
        cand = Path(raw).resolve()
        if not cand.is_relative_to(out_root) or cand == out_root:
            raise HTTPException(status_code=400, detail="不允许访问该路径")
        rel = cand.relative_to(out_root).as_posix()
    else:
        rel = norm.lstrip("/")

    if not rel:
        raise HTTPException(status_code=400, detail="无效的缩略图路径")

    parts = [p for p in rel.split("/") if p != ""]
    if len(parts) < 2:
        raise HTTPException(status_code=400, detail="无效的缩略图路径")
    for seg in parts:
        low_seg = seg.lower()
        if seg in (".", "..") or low_seg in ("cache", "_tmp"):
            raise HTTPException(status_code=400, detail="不允许访问该路径")

    bucket = parts[0].lower()
    if bucket not in _THUMB_ALLOWED_BUCKETS:
        raise HTTPException(status_code=400, detail="不允许访问该路径")

    bucket_dir = (out_root / bucket).resolve()
    target = (bucket_dir / "/".join(parts[1:])).resolve()
    if not target.is_relative_to(bucket_dir) or target == bucket_dir or not target.is_relative_to(out_root):
        raise HTTPException(status_code=400, detail="不允许访问该路径")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="找不到源文件")
    return target


def _prune_thumb_cache_if_needed(cache_dir: Path) -> None:
    try:
        files = [p for p in cache_dir.iterdir() if p.is_file() and p.suffix.lower() == ".jpg"]
        if len(files) <= _THUMB_CACHE_MAX_FILES:
            return
        files.sort(key=lambda p: p.stat().st_mtime)
        prune_count = min(len(files), len(files) - _THUMB_CACHE_MAX_FILES + 200)
        for old in files[:prune_count]:
            old.unlink(missing_ok=True)
    except OSError:
        pass


def _generate_thumb_jpeg(target: Path, dst_path: Path, max_side: int) -> bool:
    ext = target.suffix.lower()
    os_mod = app_attr("os", os)
    sub_mod = app_attr("subprocess", subprocess)
    tmp_path = dst_path.with_name(f".{dst_path.stem}.{os_mod.getpid()}.{threading.get_ident()}.tmp.jpg")
    try:
        if ext in _IMAGE_EXTS:
            try:
                from PIL import Image, ImageOps

                resampling = getattr(Image, "Resampling", Image).LANCZOS
                with Image.open(target) as im:
                    im = ImageOps.exif_transpose(im)
                    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
                        bg = Image.new("RGB", im.size, (15, 23, 42))
                        rgba = im.convert("RGBA")
                        bg.paste(rgba, mask=rgba.split()[-1])
                        out_im = bg
                    else:
                        out_im = im.convert("RGB")
                    out_im.thumbnail((max_side, max_side), resampling)
                    out_im.save(tmp_path, format="JPEG", quality=82, optimize=True)
                if tmp_path.is_file() and tmp_path.stat().st_size > 0:
                    os_mod.replace(tmp_path, dst_path)
                    return True
            except Exception:
                tmp_path.unlink(missing_ok=True)

        if ext in _VIDEO_EXTS or ext in _IMAGE_EXTS:
            ffmpeg = app_attr("find_tool", find_tool)("ffmpeg")
            if not ffmpeg:
                return False
            vf = f"scale='min({max_side},iw)':-2"
            creationflags = getattr(sub_mod, "CREATE_NO_WINDOW", 0) if os_mod.name == "nt" else 0
            seeks = ("0.1", "0") if ext in _VIDEO_EXTS else ("",)
            for ss in seeks:
                cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y"]
                if ss:
                    cmd += ["-ss", ss]
                cmd += [
                    "-i",
                    str(target),
                    "-frames:v",
                    "1",
                    "-vf",
                    vf,
                    "-q:v",
                    "4",
                    str(tmp_path),
                ]
                try:
                    proc = sub_mod.run(
                        cmd,
                        capture_output=True,
                        timeout=12,
                        creationflags=creationflags,
                    )
                    if proc.returncode == 0 and tmp_path.is_file() and tmp_path.stat().st_size > 0:
                        os_mod.replace(tmp_path, dst_path)
                        return True
                except Exception:
                    pass
                tmp_path.unlink(missing_ok=True)
        return False
    finally:
        tmp_path.unlink(missing_ok=True)


def generate_media_thumbnail_service(src: str, w: int = 360, v: str = "") -> FileResponse:
    """Generates and caches a JPEG thumbnail for an image/video in OUTPUT_DIR."""
    del v  # Cache-busting query token included in URL
    width = max(96, min(960, int(w or 360)))
    target = app_attr("_resolve_thumb_source", _resolve_thumb_source)(src)
    ext = target.suffix.lower()
    if ext not in _IMAGE_EXTS and ext not in _VIDEO_EXTS:
        raise HTTPException(status_code=400, detail="不支持生成缩略图的文件类型")

    out_root = Path(app_attr("OUTPUT_DIR", OUTPUT_DIR)).resolve()
    rel_posix = target.relative_to(out_root).as_posix()
    st = target.stat()
    key_seed = f"{rel_posix}|{st.st_mtime_ns}|{st.st_size}|{width}"
    cache_key = hashlib.sha1(key_seed.encode("utf-8", errors="replace")).hexdigest()[:24]
    cache_dir = _thumb_cache_dir()
    cache_path = cache_dir / f"{cache_key}.jpg"
    headers = {"Cache-Control": "public, max-age=86400"}

    if cache_path.is_file() and cache_path.stat().st_size > 0:
        return FileResponse(cache_path, media_type="image/jpeg", headers=headers)

    with _THUMB_LOCKS_GUARD:
        if len(_THUMB_KEY_LOCKS) > 512:
            _THUMB_KEY_LOCKS.clear()
        key_lock = _THUMB_KEY_LOCKS.setdefault(cache_key, threading.Lock())
    with key_lock:
        if not (cache_path.is_file() and cache_path.stat().st_size > 0):
            gen_fn = app_attr("_generate_thumb_jpeg", _generate_thumb_jpeg)
            ok = gen_fn(target, cache_path, width)
            if ok:
                _prune_thumb_cache_if_needed(cache_dir)
            elif ext in _IMAGE_EXTS:
                return FileResponse(target, headers=headers)
            else:
                raise HTTPException(status_code=404, detail="无法生成视频缩略图")
    return FileResponse(cache_path, media_type="image/jpeg", headers=headers)


def _current_task_elapsed() -> tuple[float, str]:
    sec = 0.0
    tasks = app_attr("TASKS", None)
    if tasks is not None:
        try:
            if getattr(tasks, "started_at", 0.0) > 0:
                sec = round(max(0.0, time.monotonic() - float(tasks.started_at)), 1)
            elif getattr(tasks, "elapsed_sec", 0.0) > 0:
                sec = round(float(tasks.elapsed_sec), 1)
        except Exception:
            sec = 0.0
    fmt_fn = app_attr("fmt_elapsed", fmt_elapsed)
    return sec, (fmt_fn(sec) if sec > 0 else "")


def _gallery_stars_file() -> Path:
    override = app_attr("GALLERY_STARS_FILE", None)
    if override is not None:
        return Path(override)
    return Path(app_attr("ROOT_DIR", ROOT_DIR)) / "studio_gallery_stars.json"


def _gallery_star_key(kind: str, rel_posix: str) -> str:
    return f"{(kind or '').strip().lower()}:{(rel_posix or '').strip().lstrip('/')}"


def _load_gallery_stars() -> dict[str, str]:
    stars_file = _gallery_stars_file()
    with _GALLERY_STARS_LOCK:
        if not stars_file.is_file():
            return {}
        try:
            raw = json.loads(_read_text_utf8_or_gbk(stars_file))
            if isinstance(raw, dict):
                return {str(k): str(v) for k, v in raw.items() if k}
            if isinstance(raw, list):
                return {str(k): "" for k in raw if k}
        except Exception:
            pass
        return {}


def _save_gallery_stars_locked(stars: dict[str, str]) -> None:
    stars_file = _gallery_stars_file()
    os_mod = app_attr("os", os)
    try:
        stars_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = stars_file.with_name(f"{stars_file.name}.{os_mod.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(stars, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(stars_file)
    except OSError:
        pass


def _history_elapsed_lookup() -> dict[tuple[str, str], tuple[float, str]]:
    out: dict[tuple[str, str], tuple[float, str]] = {}
    task_history = app_attr("TASK_HISTORY", None)
    if task_history is None:
        return out
    try:
        hist_items = task_history.list_items(limit=500)
    except Exception:
        return out
    fmt_fn = app_attr("fmt_elapsed", fmt_elapsed)
    for it in hist_items:
        kind = str(it.get("kind") or "").strip().lower()
        try:
            sec = float(it.get("elapsed_sec") or 0.0)
        except (TypeError, ValueError):
            sec = 0.0
        txt = str(it.get("elapsed_text") or "").strip() or (fmt_fn(sec) if sec > 0 else "")
        if not kind or (sec <= 0 and not txt):
            continue
        raw_out_path = str(it.get("output_path") or (it.get("result") or {}).get("path") or "").strip()
        norm_out_path = ""
        if raw_out_path:
            try:
                norm_out_path = os.path.normcase(str(Path(raw_out_path).resolve()))
            except OSError:
                norm_out_path = raw_out_path.replace("\\", "/")
        for fname in (
            norm_out_path,
            str(it.get("output_rel") or "").strip().replace("\\", "/").lstrip("/"),
            str(it.get("output_name") or "").strip(),
        ):
            if fname and (kind, fname) not in out:
                out[(kind, fname)] = (sec, txt)
    return out


def _color_match_image(out_path: Path, src_path: Path, mode: str) -> bool:
    """Matches output RGB per-channel mean/std to the reference source image (Reinhard statistical transfer)."""
    if (mode or "off").strip().lower() not in ("reinhard", "mean"):
        return False
    if not out_path.is_file() or not src_path.is_file():
        return False
    tasks = app_attr("TASKS", None)
    try:
        from PIL import Image, ImageStat
    except ImportError:
        try:
            if tasks is not None:
                tasks.log("色彩还原跳过：缺少 Pillow 依赖，请执行 pip install pillow>=10.0.0")
        except Exception:
            pass
        return False

    try:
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
            if tasks is not None:
                tasks.log(f"色彩还原跳过（{mode}）：{exc}")
        except Exception:
            pass
        return False


def _split_storyboard_video_by_shots(
    video_path: Path,
    norm_shots: list[dict[str, Any]],
    ffmpeg_bin: str,
    base_meta: dict[str, Any],
) -> list[dict[str, Any]]:
    """Split a merged storyboard MP4 into per-shot clip files along exact cumulative 24fps frame boundaries."""
    from studio.compilers.media_grid import seconds_to_h3_frames

    tasks = app_attr("TASKS", None)
    out_dir = Path(app_attr("OUTPUT_DIR", OUTPUT_DIR))
    sub_mod = app_attr("subprocess", subprocess)
    os_mod = app_attr("os", os)
    write_meta_fn = app_attr("_write_output_meta", _write_output_meta)

    if not video_path.is_file() or not norm_shots or len(norm_shots) < 2:
        return []
    if not ffmpeg_bin:
        if tasks is not None:
            tasks.log("⚠ 未检测到 FFmpeg，已跳过故事板单镜拆分导出。")
        return []
    vid_root = (out_dir / "videos").resolve()
    creationflags = getattr(sub_mod, "CREATE_NO_WINDOW", 0) if os_mod.name == "nt" else 0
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
            proc = sub_mod.run(
                cmd,
                stdout=sub_mod.PIPE,
                stderr=sub_mod.PIPE,
                timeout=180,
                creationflags=creationflags,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            clip_path.unlink(missing_ok=True)
            if tasks is not None:
                tasks.log(f"⚠ 故事板第 {idx} 镜拆分失败：{exc}")
            continue
        if proc.returncode != 0 or not clip_path.is_file() or clip_path.stat().st_size <= 0:
            clip_path.unlink(missing_ok=True)
            err_txt = _decode_text_bytes(proc.stderr or b"").strip()[:120]
            if tasks is not None:
                tasks.log(f"⚠ 故事板第 {idx} 镜拆分未生成有效文件：{err_txt or f'exit {proc.returncode}'}")
            continue
        try:
            rel_posix = clip_path.resolve().relative_to(vid_root).as_posix()
        except (ValueError, OSError):
            rel_posix = clip_path.name
        clip_url = outputs_url(clip_path, out_dir) or (
            "/outputs/videos/" + "/".join(quote(seg, safe="") for seg in rel_posix.split("/"))
        )
        write_meta_fn(clip_path, {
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
    if clips and tasks is not None:
        tasks.log(f"✓ 故事板已自动拆分为 {len(clips)} 个单镜文件。")
    return clips


# ==============================================================================
# Route Service Implementations
# ==============================================================================
def get_hw_telemetry() -> dict[str, Any]:
    """Lightweight 3-second telemetry endpoint for the top hardware & run-fingerprint strip."""
    cfg = app_attr("load_config", load_config)()
    dev = app_attr("get_active_gpu_device", get_active_gpu_device)(cfg)
    gpu = app_attr("_gpu_live", _gpu_live)(device=dev)
    cpu_pct = app_attr("_cpu_percent", _cpu_percent)()
    mem = app_attr("get_host_memory_info", get_host_memory_info)()
    ram_tot = float(mem.get("ram_total_gb") or 0.0)
    ram_avail = float(mem.get("ram_avail_gb") or 0.0)
    ram_used = round(max(0.0, ram_tot - ram_avail), 1)
    ram_pct = round(ram_used * 100.0 / ram_tot, 1) if ram_tot > 0 else 0.0
    tasks = app_attr("TASKS", None)
    return {
        "ok": True,
        "gpu": gpu,
        "cpu": {"pct": cpu_pct},
        "ram": {"used_gb": ram_used, "total_gb": ram_tot, "pct": ram_pct},
        "task": {
            "running": bool(tasks.running) if tasks is not None else False,
            "title": (tasks.title or "") if tasks is not None else "",
            "progress": (tasks.progress_text or "") if tasks is not None else "",
        },
        "run": app_attr("_run_fingerprint", _run_fingerprint)(cfg),
    }


def detect_video_cuts_service(req: DetectCutsReq) -> dict[str, Any]:
    if not req.video_path.strip():
        raise HTTPException(status_code=400, detail="请先上传或选择视频文件")
    vpath = app_attr("_ensure_upload_path", _ensure_upload_path)(req.video_path)
    ffmpeg = app_attr("find_tool", find_tool)("ffmpeg")
    if not ffmpeg:
        raise HTTPException(status_code=400, detail="识别视频切镜需要 FFmpeg，请先在『模型管家』配置完整版 FFmpeg。")
    meta = app_attr("probe_media_file", probe_media_file)(vpath)
    dur = float(meta.get("duration") or 0.0)
    fps = float(meta.get("fps") or 24.0) or 24.0
    if dur <= 0:
        raise HTTPException(status_code=400, detail="无法读取视频时长，请检查视频文件完整性。")
    cuts = app_attr("detect_shot_cuts", detect_shot_cuts)(vpath, ffmpeg, threshold=req.threshold)
    segments = app_attr("plan_shot_segments", plan_shot_segments)(dur, cuts, fps=fps)
    return {
        "ok": True,
        "duration": round(dur, 2),
        "fps": round(fps, 2),
        "cuts": cuts,
        "segments": segments,
    }


def _resolve_sponsor_qr_url(studio_dir: Path) -> str:
    """Finds an optional sponsor QR image (png/jpg/jpeg/webp) without mutating OFFICIAL_AUTHOR_INFO."""
    assets_dir = studio_dir / "static" / "assets"
    for name in ("sponsor_qr.png", "sponsor_qr.jpg", "sponsor_qr.jpeg", "sponsor_qr.webp"):
        fp = assets_dir / name
        if fp.is_file():
            try:
                mtime = int(fp.stat().st_mtime)
            except OSError:
                mtime = 0
            return f"/static/assets/{fp.name}?m={mtime}"
    return ""


def get_studio_status() -> dict[str, Any]:
    cfg = app_attr("load_config", load_config)()
    models_path = Path(cfg["models_dir"]) if cfg.get("models_dir") else None
    cuda_info = app_attr("check_cuda_runtime_details", check_cuda_runtime_details)()
    gpus = app_attr("enumerate_nvidia_gpus", enumerate_nvidia_gpus)()
    active_dev = app_attr("get_active_gpu_device", get_active_gpu_device)(cfg, gpus=gpus)
    drv_info = app_attr("inspect_nvidia_driver", inspect_nvidia_driver)(device=active_dev)
    ffmpeg_caps = app_attr("probe_ffmpeg_capabilities", probe_ffmpeg_capabilities)()
    ffmpeg_path = ffmpeg_caps["ffmpeg_path"]
    ffprobe_path = ffmpeg_caps["ffprobe_path"]
    doctor = app_attr("run_tela_doctor", run_tela_doctor)(cfg.get("models_dir", ""), device=active_dev)
    fb_roots_fn = app_attr("_fallback_model_roots", _fallback_model_roots)
    scan_fn = app_attr("scan_models_directory", scan_models_directory)
    scan = scan_fn(
        models_path,
        gpu_cc=doctor.get("gpu_cc", 0),
        extra_roots=fb_roots_fn(cfg, doctor),
        tela_version=str(doctor.get("tela_version") or ""),
    )
    extra_roots_summary: list[dict[str, Any]] = []
    for ep in cfg.get("extra_models_dirs") or []:
        ep_p = Path(ep)
        if ep_p.is_dir():
            sub_scan = scan_fn(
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

    update_meta_fn = app_attr("_build_update_local_meta", None)
    if update_meta_fn is None:
        from studio.services.model_env_ops import _build_update_local_meta as update_meta_fn
    mcp_status_fn = app_attr("_build_mcp_status", None)
    if mcp_status_fn is None:
        from studio.services.model_env_ops import _build_mcp_status as mcp_status_fn

    tasks = app_attr("TASKS", None)
    queue_ctrl = app_attr("QUEUE_CTRL", None)
    auto_sd = app_attr("AUTO_SHUTDOWN", AUTO_SHUTDOWN)
    comp_notify = app_attr("COMPLETION_NOTIFY", COMPLETION_NOTIFY)
    os_mod = app_attr("os", os)
    root_dir = app_attr("ROOT_DIR", ROOT_DIR)
    tela_exe = Path(app_attr("TELA_EXE", TELA_EXE))
    studio_ver = app_attr("STUDIO_VERSION", STUDIO_VERSION)
    fmt_fn = app_attr("fmt_elapsed", fmt_elapsed)
    elapsed_sec = tasks.elapsed_sec if tasks is not None else 0.0

    return {
        "version": studio_ver,
        "boot_id": app_attr("BOOT_ID", BOOT_ID),
        "official_notice": dict(OFFICIAL_AUTHOR_INFO),
        "sponsor_qr_url": _resolve_sponsor_qr_url(Path(app_attr("STUDIO_DIR", STUDIO_DIR))),
        "integrity": app_attr("verify_studio_integrity", verify_studio_integrity)(trigger="status"),
        "config": safe_cfg,
        "llm_enabled": app_attr("_llm_configured", _llm_configured)(cfg),
        "video_size_map": VIDEO_SIZE_MAP,
        "image_size_map": {f"{a}|{m}": sz for (a, m), sz in IMAGE_SIZE_MAP.items()},
        "env": {
            "root_dir": str(root_dir),
            "ram_total_gb": doctor["ram_total_gb"],
            "ram_avail_gb": doctor["ram_avail_gb"],
            "commit_total_gb": doctor["commit_total_gb"],
            "commit_avail_gb": doctor["commit_avail_gb"],
            "pagefile_gb": doctor["pagefile_gb"],
            "tela_exe_ok": tela_exe.is_file(),
            "effective_tela_exe": str(tela_exe),
            "effective_tela_dir": str(tela_exe.parent),
            "default_bin_dir": str(app_attr("BIN_DIR", DEFAULT_CONTEXT.BIN_DIR)),
            "cublas_ok": cuda_info["ok"],
            "cuda_toolkit": cuda_info.get("toolkit", "cu12"),
            "cuda_missing_dlls": cuda_info["missing_dlls"],
            "driver": drv_info,
            "gpus": gpus,
            "active_gpu_device": active_dev,
            "cuda_visible_devices": os_mod.environ.get("CUDA_VISIBLE_DEVICES", "").strip(),
            "ffmpeg_ok": bool(ffmpeg_caps["ok"]),
            "ffmpeg_path": ffmpeg_path,
            "ffprobe_path": ffprobe_path,
            "ffmpeg_version": ffmpeg_caps["version"],
            "ffmpeg_full_build": ffmpeg_caps["is_full_build"],
            "ffmpeg_in_path": ffmpeg_caps["in_user_path"],
            "ffmpeg_needs_upgrade": ffmpeg_caps["needs_upgrade"],
            "ffmpeg_has_libx264": ffmpeg_caps["has_libx264"],
            "doctor": doctor,
            "vram_presets": app_attr("compute_vram_budget_presets", compute_vram_budget_presets)(
                float(doctor.get("vram_total_gb") or 0.0),
                float(doctor.get("vram_free_gb") or 0.0),
                tela_version=str(doctor.get("tela_version") or ""),
            ),
            "drives": app_attr("list_windows_drives", list_windows_drives)(),
        },
        "models": scan,
        "update": update_meta_fn(cfg, doctor),
        "queue": queue_ctrl.snapshot() if queue_ctrl is not None else {},
        "auto_shutdown": auto_sd.snapshot() if auto_sd is not None else {},
        "notify": comp_notify.snapshot() if comp_notify is not None else {},
        "mcp": mcp_status_fn(cfg),
        "task": {
            "running": tasks.running if tasks is not None else False,
            "task_type": tasks.task_type if tasks is not None else "",
            "title": tasks.title if tasks is not None else "",
            "progress_text": tasks.progress_text if tasks is not None else "",
            "elapsed_sec": elapsed_sec,
            "elapsed_text": fmt_fn(elapsed_sec) if elapsed_sec else "",
            "last_error": tasks.last_error if tasks is not None else "",
            "last_result": tasks.last_result if tasks is not None else None,
            "download_items": tasks.download_snapshot() if tasks is not None else [],
        },
    }


async def upload_media_file(file: UploadFile) -> dict[str, Any]:
    raw_ext = Path(file.filename or "upload.bin").suffix.lower()
    ext = re.sub(r"[^a-z0-9.]", "", raw_ext)
    if not ext or not ext.startswith("."):
        ext = ".bin"
    if ext == ".aac":
        raise HTTPException(status_code=400, detail="Tela 暂不支持裸 .aac 音频文件，请转换为 .wav / .mp3 / .m4a / .flac / .ogg 后上传。")

    content = await file.read()
    digest = hashlib.sha256(content).hexdigest()
    out_dir = Path(app_attr("OUTPUT_DIR", OUTPUT_DIR))
    uploads_dir = out_dir / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    idx_lock = app_attr("_UPLOAD_INDEX_LOCK", _UPLOAD_INDEX_LOCK)
    probe_fn = app_attr("probe_media_file", probe_media_file)

    deduplicated = False
    with idx_lock:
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
        meta = probe_fn(dst)
    elif ext in (".wav", ".mp3", ".m4a", ".flac", ".ogg"):
        media_type = "audio"
        meta = probe_fn(dst)
    else:
        media_type = "image"
        meta = probe_fn(dst)
    item_url = outputs_url(dst, Path(app_attr("OUTPUT_DIR", OUTPUT_DIR))) or f"/outputs/uploads/{quote(out_name, safe='')}"
    thumb_url = (
        _thumb_url_for_output(item_url, width=360, version=int(dst.stat().st_mtime))
        if media_type in ("image", "video")
        else ""
    )
    return {
        "ok": True,
        "path": str(dst),
        "url": item_url,
        "thumb_url": thumb_url,
        "filename": out_name,
        "orig_name": file.filename or out_name,
        "media_type": media_type,
        "meta": meta,
        "deduplicated": deduplicated,
        "sha256": digest,
    }


def deduplicate_storage_service(req: StorageDedupReq) -> dict[str, Any]:
    sc = (req.scope or "uploads").strip().lower()
    scan = app_attr("_scan_duplicate_storage", _scan_duplicate_storage)(sc)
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

    active_paths = app_attr("_collect_active_queue_paths", _collect_active_queue_paths)()
    out_dir = Path(app_attr("OUTPUT_DIR", OUTPUT_DIR))
    os_mod = app_attr("os", os)
    idx_lock = app_attr("_UPLOAD_INDEX_LOCK", _UPLOAD_INDEX_LOCK)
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
            if os_mod.path.normcase(str(dup_p.resolve())) in active_paths:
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
        uploads_dir = out_dir / "uploads"
        with idx_lock:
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


def list_gallery_items(
    kind: str = "",
    page: int = 0,
    page_size: int = 0,
    limit: int = 0,
    starred_only: bool = False,
) -> dict[str, Any]:
    out_dir = Path(app_attr("OUTPUT_DIR", OUTPUT_DIR))
    want = (kind or "").strip().lower()
    per_kind_limit = max(1, min(500, int(limit))) if limit and int(limit) > 0 else 500
    stars_map = _load_gallery_stars()
    hist_elapsed = _history_elapsed_lookup()
    fmt_fn = app_attr("fmt_elapsed", fmt_elapsed)
    items: list[dict[str, Any]] = []
    for folder, item_kind in (("swaps", "swap"), ("videos", "video"), ("images", "image"), ("upscales", "upscale")):
        if want in ("swap", "video", "image", "upscale") and item_kind != want:
            continue
        d = out_dir / folder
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
                p_resolved = p.resolve()
                rel_posix = p_resolved.relative_to(base_resolved).as_posix()
            except (ValueError, OSError):
                continue
            is_starred = _gallery_star_key(item_kind, rel_posix) in stars_map
            if starred_only and not is_starred:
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
            try:
                el_sec = float(meta_obj.get("elapsed_sec") or 0.0)
            except (TypeError, ValueError):
                el_sec = 0.0
            el_txt = str(meta_obj.get("elapsed_text") or "").strip()
            if el_sec <= 0 and not el_txt:
                norm_p = os.path.normcase(str(p_resolved))
                matched_el = (
                    hist_elapsed.get((item_kind, norm_p))
                    or hist_elapsed.get((item_kind, rel_posix))
                    or hist_elapsed.get((item_kind, p.name))
                )
                if matched_el:
                    el_sec, el_txt = matched_el
                    if isinstance(meta_obj, dict):
                        meta_obj = {**meta_obj, "elapsed_sec": el_sec, "elapsed_text": el_txt}
            elif el_sec > 0 and not el_txt:
                el_txt = fmt_fn(el_sec)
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
            st_stat = p.stat()
            item_url = f"/outputs/{quote(folder)}/" + "/".join(quote(seg) for seg in rel_posix.split("/"))
            created_iso = str(
                meta_obj.get("created_at")
                or datetime.datetime.fromtimestamp(st_stat.st_mtime).isoformat(timespec="seconds")
            )
            orig_rel_posix = f"{sub}{orig_pair.name}"
            item_entry: dict[str, Any] = {
                "kind": item_kind,
                "name": p.name,
                "rel": rel_posix,
                "path": str(p),
                "url": item_url,
                "thumb_url": _thumb_url_for_output(item_url, width=360, version=int(st_stat.st_mtime)),
                "orig_url": (f"/outputs/{quote(folder)}/" + "/".join(quote(seg) for seg in orig_rel_posix.split("/"))) if orig_pair.is_file() else "",
                "mtime": st_stat.st_mtime,
                "time_str": datetime.datetime.fromtimestamp(st_stat.st_mtime).strftime("%m-%d %H:%M"),
                "created_at": created_iso,
                "elapsed_sec": el_sec,
                "elapsed_text": el_txt,
                "starred": is_starred,
                "size_mb": round(st_stat.st_size / (1024**2), 2),
                "width": gw,
                "height": gh,
                "aspect": g_aspect,
                "orientation": g_orient,
                "meta": meta_obj,
            }
            if item_kind == "upscale":
                raw_in = str(params_meta.get("input_path") or "").strip()
                if raw_in:
                    try:
                        src_p = Path(raw_in).resolve()
                        if src_p.is_file() and src_p.suffix.lower() in _UPSCALE_SOURCE_EXTS:
                            out_resolved = out_dir.resolve()
                            if src_p.is_relative_to(out_resolved):
                                item_entry["source_url"] = outputs_url(src_p, out_resolved)
                            else:
                                item_entry["source_url"] = f"/api/upscale-source?rel={quote(rel_posix)}"
                            item_entry["source_name"] = src_p.name
                    except (OSError, ValueError):
                        pass
            folder_items.append(item_entry)
        folder_items.sort(key=lambda x: x["mtime"], reverse=True)
        items.extend(folder_items[:per_kind_limit])
    items.sort(key=lambda x: x["mtime"], reverse=True)
    items = items[:500]
    total = len(items)
    if page >= 1 and page_size >= 1:
        ps = max(1, min(100, int(page_size)))
        total_pages = max(1, math.ceil(total / ps))
        cur_page = min(int(page), total_pages)
        start = (cur_page - 1) * ps
        return {
            "items": items[start : start + ps],
            "page": cur_page,
            "page_size": ps,
            "total": total,
            "total_pages": total_pages,
            "has_more": cur_page < total_pages,
        }
    return {"items": items, "total": total}


def upscale_source_file(rel: str = "") -> Path:
    """Safely resolves the original pre-upscale source media recorded in an upscale item's .meta.json."""
    out_dir = Path(app_attr("OUTPUT_DIR", OUTPUT_DIR))
    rel_target = unquote(str(rel or "")).strip()
    if (
        not rel_target
        or "\x00" in rel_target
        or ".." in Path(rel_target).parts
        or ".." in rel_target
        or rel_target.startswith(("/", "\\"))
        or bool(re.match(r"^[A-Za-z]:", rel_target))
        or Path(rel_target).is_absolute()
    ):
        raise HTTPException(status_code=400, detail="无效的超分文件路径")
    upscale_dir = (out_dir / "upscales").resolve()
    target = (upscale_dir / rel_target).resolve()
    if not target.is_relative_to(upscale_dir) or target == upscale_dir:
        raise HTTPException(status_code=400, detail="超分文件路径越界")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="找不到指定超分作品")
    meta_file = target.with_suffix(".meta.json")
    if not meta_file.is_file():
        raise HTTPException(status_code=404, detail="该超分作品缺少元数据记录")
    try:
        meta_obj = json.loads(meta_file.read_text(encoding="utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=400, detail="无法读取超分元数据") from exc
    params_meta = meta_obj.get("params") if isinstance(meta_obj.get("params"), dict) else {}
    raw_in = str(params_meta.get("input_path") or "").strip()
    if not raw_in:
        raise HTTPException(status_code=404, detail="元数据未记录超分原文件")
    src = Path(raw_in).resolve()
    if src.suffix.lower() not in _UPSCALE_SOURCE_EXTS:
        raise HTTPException(status_code=400, detail="不支持的原文件类型")
    if not src.is_file():
        raise HTTPException(status_code=404, detail="原文件已移动或删除")
    return src


def delete_gallery_item(req: DeleteGalleryReq) -> dict[str, Any]:
    out_dir = Path(app_attr("OUTPUT_DIR", OUTPUT_DIR))
    folder_map = {"swap": "swaps", "video": "videos", "image": "images", "upscale": "upscales"}
    folder = folder_map.get(req.kind)
    if not folder:
        raise HTTPException(status_code=400, detail="无效的作品类型")
    rel_target = (req.rel or req.name or "").strip()
    if not rel_target or ".." in rel_target or rel_target.startswith(("/", "\\")) or Path(rel_target).is_absolute():
        raise HTTPException(status_code=400, detail="无效的文件名")
    base_dir = (out_dir / folder).resolve()
    target = (base_dir / rel_target).resolve()
    if not target.is_relative_to(base_dir) or target == base_dir:
        raise HTTPException(status_code=400, detail="无效的文件名")
    if not target.is_file():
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
    try:
        del_rel_posix = target.relative_to(base_dir).as_posix()
        star_k = _gallery_star_key(req.kind, del_rel_posix)
        stars_file = _gallery_stars_file()
        with _GALLERY_STARS_LOCK:
            if stars_file.is_file():
                try:
                    raw = json.loads(_read_text_utf8_or_gbk(stars_file))
                    stars = {str(k): str(v) for k, v in raw.items() if k} if isinstance(raw, dict) else {}
                except Exception:
                    stars = {}
                if star_k in stars:
                    stars.pop(star_k, None)
                    _save_gallery_stars_locked(stars)
    except Exception:
        pass
    return {"ok": True, "deleted": deleted}


def toggle_gallery_star_service(req: GalleryStarReq) -> dict[str, Any]:
    """Toggles or explicitly sets the starred state for a gallery artifact."""
    out_dir = Path(app_attr("OUTPUT_DIR", OUTPUT_DIR))
    folder_map = {"swap": "swaps", "video": "videos", "image": "images", "upscale": "upscales"}
    kind_norm = (req.kind or "").strip().lower()
    folder = folder_map.get(kind_norm)
    if not folder:
        raise HTTPException(status_code=400, detail="无效的作品类型")
    rel_target = (req.rel or req.name or "").strip()
    if (
        not rel_target
        or "\x00" in rel_target
        or ".." in Path(rel_target).parts
        or ".." in rel_target
        or rel_target.startswith(("/", "\\"))
        or bool(re.match(r"^[A-Za-z]:", rel_target))
        or Path(rel_target).is_absolute()
    ):
        raise HTTPException(status_code=400, detail="无效的文件名")
    base_dir = (out_dir / folder).resolve()
    target = (base_dir / rel_target).resolve()
    if not target.is_relative_to(base_dir) or target == base_dir:
        raise HTTPException(status_code=400, detail="无效的文件名")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="找不到指定作品文件")
    rel_posix = target.relative_to(base_dir).as_posix()
    star_k = _gallery_star_key(kind_norm, rel_posix)
    stars_file = _gallery_stars_file()
    with _GALLERY_STARS_LOCK:
        stars: dict[str, str] = {}
        if stars_file.is_file():
            try:
                raw = json.loads(_read_text_utf8_or_gbk(stars_file))
                if isinstance(raw, dict):
                    stars = {str(k): str(v) for k, v in raw.items() if k}
                elif isinstance(raw, list):
                    stars = {str(k): "" for k in raw if k}
            except Exception:
                stars = {}
        currently = star_k in stars
        new_state = (not currently) if req.starred is None else bool(req.starred)
        if new_state:
            stars[star_k] = datetime.datetime.now().isoformat(timespec="seconds")
        else:
            stars.pop(star_k, None)
        _save_gallery_stars_locked(stars)
    return {"ok": True, "kind": kind_norm, "rel": rel_posix, "starred": new_state}


def extract_last_frame_service(req: ExtractLastFrameReq) -> dict[str, Any]:
    ffmpeg_bin = app_attr("find_tool", find_tool)("ffmpeg")
    if not ffmpeg_bin:
        raise HTTPException(status_code=400, detail="未检测到 FFmpeg，请先在顶部『模型管家』一键配置 FFmpeg。")
    out_dir = Path(app_attr("OUTPUT_DIR", OUTPUT_DIR))
    up_dir = Path(app_attr("UPLOAD_DIR", UPLOAD_DIR))
    extract_fn = app_attr("extract_video_last_frame", extract_video_last_frame)
    rel_target = (req.rel or req.name or "").strip()
    try:
        return extract_fn(
            out_dir,
            up_dir,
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


def concat_storyboard_service(req: StoryboardConcatReq) -> dict[str, Any]:
    clips_raw = [str(c or "").strip() for c in (req.clips or []) if str(c or "").strip()]
    if len(clips_raw) < 2:
        raise HTTPException(status_code=400, detail="请至少选择 2 个已生成的分镜视频再进行拼接")
    ffmpeg_bin = app_attr("find_tool", find_tool)("ffmpeg")
    if not ffmpeg_bin:
        raise HTTPException(status_code=400, detail="未检测到 FFmpeg，请先在顶部『模型管家』一键配置 FFmpeg。")

    ensure_fn = app_attr("_ensure_upload_path", _ensure_upload_path)
    resolved_clips: list[Path] = []
    for raw_c in clips_raw:
        p = ensure_fn(raw_c)
        if p.suffix.lower() not in _VIDEO_EXTS:
            raise HTTPException(status_code=400, detail=f"仅支持拼接视频文件：{p.name}")
        resolved_clips.append(p)

    out_dir = Path(app_attr("OUTPUT_DIR", OUTPUT_DIR))
    vid_root = out_dir / "videos"
    ts = datetime.datetime.now().strftime("%m%d_%H%M%S")
    out_path = resolve_out_path(vid_root, req.out_name, f"storyboard_concat_{ts}.mp4", ".mp4")
    out_rel = out_path.resolve().relative_to(vid_root.resolve()).as_posix()
    out_url = outputs_url(out_path, out_dir) or (
        "/outputs/videos/" + "/".join(quote(seg, safe="") for seg in out_rel.split("/"))
    )

    safe_io_fn = app_attr("_safe_tela_io_dir", _safe_tela_io_dir)
    concat_list = safe_io_fn() / f"concat_{ts}_{uuid.uuid4().hex[:6]}.txt"
    lines = []
    for cp in resolved_clips:
        escaped = str(cp.resolve()).replace("\\", "/").replace("'", "'\\''")
        lines.append(f"file '{escaped}'")
    concat_list.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")

    sub_mod = app_attr("subprocess", subprocess)
    os_mod = app_attr("os", os)
    creationflags = getattr(sub_mod, "CREATE_NO_WINDOW", 0) if os_mod.name == "nt" else 0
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
            proc = sub_mod.run(
                copy_cmd,
                stdout=sub_mod.PIPE,
                stderr=sub_mod.PIPE,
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
            proc2 = sub_mod.run(
                enc_cmd,
                stdout=sub_mod.PIPE,
                stderr=sub_mod.PIPE,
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

    meta_probe = app_attr("probe_media_file", probe_media_file)(out_path)
    sz_str = f"{meta_probe['width']}x{meta_probe['height']}" if (meta_probe.get("width") and meta_probe.get("height")) else ""
    app_attr("_write_output_meta", _write_output_meta)(out_path, {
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


__all__ = [
    "_CPU_LAST",
    "_GALLERY_STARS_LOCK",
    "_GPU_LIVE_CACHE",
    "_HW_LOCK",
    "_LAST_RUN",
    "_THUMB_ALLOWED_BUCKETS",
    "_THUMB_CACHE_MAX_FILES",
    "_THUMB_KEY_LOCKS",
    "_THUMB_LOCKS_GUARD",
    "_UPLOAD_INDEX_LOCK",
    "_UPSCALE_SOURCE_EXTS",
    "_collect_active_queue_paths",
    "_color_match_image",
    "_cpu_percent",
    "_current_task_elapsed",
    "_file_sha256",
    "_find_or_register_upload_by_hash",
    "_gallery_star_key",
    "_gallery_stars_file",
    "_generate_thumb_jpeg",
    "_gpu_live",
    "_history_elapsed_lookup",
    "_load_gallery_stars",
    "_load_last_run_from_meta",
    "_load_upload_hash_index",
    "_preview_render_plan",
    "_prune_thumb_cache_if_needed",
    "_record_last_run",
    "_resolve_actual_output_size",
    "_resolve_thumb_source",
    "_run_fingerprint",
    "_safe_tela_io_dir",
    "_save_upload_hash_index",
    "_scan_bucket_duplicates",
    "_scan_duplicate_storage",
    "_split_storyboard_video_by_shots",
    "_thumb_cache_dir",
    "_thumb_url_for_output",
    "_write_output_meta",
    "concat_storyboard_service",
    "deduplicate_storage_service",
    "delete_gallery_item",
    "detect_video_cuts_service",
    "extract_last_frame_service",
    "generate_media_thumbnail_service",
    "get_hw_telemetry",
    "get_studio_status",
    "list_gallery_items",
    "toggle_gallery_star_service",
    "upload_media_file",
    "upscale_source_file",
]
