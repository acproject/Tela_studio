# -*- coding: utf-8 -*-
"""Output naming, video last-frame extraction, batch seed expansion,
persisted task history, and two-list serial batch queue controller for Tela Studio.

Pure Python standard library implementation (no third-party dependencies).
"""

from __future__ import annotations

import copy
import datetime
import json
import os
from pathlib import Path
import random
import re
import secrets
import struct
import subprocess
import threading
import time
from typing import Any, Callable
from urllib.parse import quote, unquote
import uuid

KIND_TO_FOLDER: dict[str, str] = {
    "image": "images",
    "video": "videos",
    "swap": "swaps",
    "upscale": "upscales",
}

VALID_RENDER_KINDS: tuple[str, ...] = ("image", "video", "swap", "upscale")
VALID_SEED_MODES: tuple[str, ...] = ("random", "increment", "same")

_DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:")
_ILLEGAL_WIN_CHARS_RE = re.compile(r'[<>:"|?*\x00-\x1f]')
_WIN_RESERVED_NAMES: frozenset[str] = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)

_SENSITIVE_PATH_KEYS: frozenset[str] = frozenset(
    {
        "path",
        "role_path",
        "video_path",
        "single_path",
        "first_path",
        "last_path",
        "audio_path",
        "audio_file",
        "multi_items",
        "ref_images",
        "ref_items",
        "extra_refs",
        "ref_mask",
        "canvas_path",
        "mask_path",
        "input_path",
        "output_path",
        "preserved_stage1_path",
        "params",
    }
)


def _format_elapsed(sec: float) -> str:
    """Format elapsed seconds into a compact human-readable string."""
    try:
        val = max(0.0, float(sec))
    except (TypeError, ValueError):
        return "-"
    if val < 60:
        return f"{val:.1f} 秒"
    total = int(round(val))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h} 小时 {m:02d} 分"
    return f"{m} 分 {s:02d} 秒"


# ==============================================================================
# 1. Output Filename & Subfolder Sanitization
# ==============================================================================
def clean_out_rel(raw: str) -> str:
    """Sanitize a user-provided relative output path (supporting optional subfolders).

    - Strips leading Windows drive prefixes (e.g. ``C:``).
    - Splits on ``/`` and ``\\``.
    - Replaces illegal Windows filename characters (``<>:"|?*`` and ``0x00-0x1f``) with ``_``.
    - Strips surrounding whitespace and trailing dots from each segment.
    - Drops empty, ``.``, and ``..`` segments to prevent directory traversal.
    - Joins remaining segments with ``/``.
    """
    text = (raw or "").strip(" \t\r\n")
    if not text:
        return ""
    text = _DRIVE_PREFIX_RE.sub("", text)
    segments: list[str] = []
    for part in re.split(r"[\\/]+", text):
        seg = part.strip(" \t\r\n")
        if not seg or seg in (".", ".."):
            continue
        seg = _ILLEGAL_WIN_CHARS_RE.sub("_", seg)
        seg = seg.strip().rstrip(". ").strip()
        if not seg or seg in (".", ".."):
            continue
        segments.append(seg)
    return "/".join(segments)


def resolve_out_path(base_dir: Path, raw_name: str, auto_name: str, ext: str) -> Path:
    """Resolve a safe output path under ``base_dir`` with collision auto-incrementing.

    - Uses :func:`clean_out_rel` on ``raw_name``; falls back to ``auto_name`` if empty.
    - Strips matching ``ext`` (case-insensitive) from the filename stem; falls back if stem is empty.
    - Ensures the resolved target path stays strictly inside ``base_dir.resolve()``.
    - Auto-increments ``{stem}_1{ext}``, ``{stem}_2{ext}``, ... if the target already exists
      (for both custom filenames and auto-generated fallback filenames).
    - Creates parent directories before returning the target :class:`Path`.
    """
    base_path = Path(base_dir)
    ext_norm = ext if not ext or ext.startswith(".") else f".{ext}"

    def _split_stem(leaf_name: str) -> str:
        if ext_norm and leaf_name.lower().endswith(ext_norm.lower()):
            return leaf_name[: -len(ext_norm)].strip().rstrip(". ").strip()
        return leaf_name.strip().rstrip(". ").strip()

    rel = clean_out_rel(raw_name)
    parent_parts: list[str] = []
    if not rel:
        stem = _split_stem(auto_name) or "output"
    else:
        parts = rel.split("/")
        parent_parts = [f"_{p}" if p.upper() in _WIN_RESERVED_NAMES else p for p in parts[:-1]]
        stem = _split_stem(parts[-1])
        if not stem or stem in (".", ".."):
            parent_parts = []
            stem = _split_stem(auto_name) or "output"

    if stem.upper() in _WIN_RESERVED_NAMES:
        stem = f"_{stem}"

    target_dir = base_path.joinpath(*parent_parts) if parent_parts else base_path
    target = target_dir / f"{stem}{ext_norm}"

    base_resolved = base_path.resolve()
    target_resolved = target.resolve()
    if not target_resolved.is_relative_to(base_resolved) or target_resolved == base_resolved:
        raise ValueError(f"输出路径越界，必须位于输出目录内：{raw_name}")

    candidate = target
    idx = 1
    while candidate.exists():
        candidate = target_dir / f"{stem}_{idx}{ext_norm}"
        idx += 1

    cand_resolved = candidate.resolve()
    if not cand_resolved.is_relative_to(base_resolved) or cand_resolved == base_resolved:
        raise ValueError(f"输出路径越界，必须位于输出目录内：{raw_name}")

    candidate.parent.mkdir(parents=True, exist_ok=True)
    return candidate


def outputs_url(out_path: Path, output_dir: Path) -> str:
    """Return percent-encoded ``/outputs/<relative-posix-path>`` if inside ``output_dir``, else ``""``."""
    try:
        rel = Path(out_path).resolve().relative_to(Path(output_dir).resolve()).as_posix()
    except (ValueError, OSError):
        return ""
    if not rel or rel == ".":
        return ""
    return "/outputs/" + "/".join(quote(seg, safe="") for seg in rel.split("/"))


# ==============================================================================
# 2. Video Last-Frame Extraction (Issue #6)
# ==============================================================================
def _read_png_dimensions(png_path: Path) -> tuple[int, int]:
    """Read width and height from a PNG file's IHDR header (bytes 16..24)."""
    try:
        with Path(png_path).open("rb") as fh:
            header = fh.read(24)
        if len(header) < 24 or header[:8] != b"\x89PNG\r\n\x1a\n" or header[12:16] != b"IHDR":
            return (0, 0)
        width, height = struct.unpack(">II", header[16:24])
        return (int(width), int(height))
    except OSError:
        return (0, 0)


def extract_video_last_frame(
    output_dir: Path,
    upload_dir: Path,
    kind: str,
    rel_or_name: str,
    ffmpeg_bin: str = "ffmpeg",
) -> dict[str, Any]:
    """Extract the final frame of a generated video/swap/upscale clip as a PNG in ``upload_dir``.

    Runs a fast two-stage FFmpeg extraction:
    1. Tail seek (``-sseof -1.0``) + ``reverse`` + ``-frames:v 1``
    2. Full-clip ``reverse`` + ``-frames:v 1`` fallback for very short clips or seek errors.
    """
    kind_norm = (kind or "").strip().lower()
    if kind_norm not in ("video", "swap", "upscale"):
        raise ValueError("仅支持从视频、换人或超分成片提取尾帧")

    raw = (rel_or_name or "").strip()
    if (
        not raw
        or "\x00" in raw
        or ".." in raw
        or raw.startswith(("/", "\\"))
        or bool(_DRIVE_PREFIX_RE.match(raw))
        or Path(raw).is_absolute()
    ):
        raise ValueError("无效的视频文件名")
    if Path(raw).suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
        raise ValueError("仅支持从视频成片提取尾帧，图片产物无尾帧")

    folder_dir = (Path(output_dir) / KIND_TO_FOLDER[kind_norm]).resolve()
    target = (folder_dir / raw).resolve()
    if not target.is_relative_to(folder_dir) or target == folder_dir:
        raise ValueError("无效的视频文件名")
    if not target.is_file():
        raise FileNotFoundError("找不到指定的视频文件")

    up_dir = Path(upload_dir)
    up_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.datetime.now().strftime("%m%d_%H%M%S")
    nonce = uuid.uuid4().hex[:6]
    out_png = up_dir / f"lastframe_{ts}_{nonce}.png"

    stage1_cmd = [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-sseof",
        "-1.0",
        "-i",
        str(target),
        "-vf",
        "reverse",
        "-frames:v",
        "1",
        str(out_png),
    ]
    stage2_cmd = [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(target),
        "-vf",
        "reverse",
        "-frames:v",
        "1",
        str(out_png),
    ]

    def _run_stage(cmd: list[str]) -> bool:
        try:
            proc = subprocess.run(cmd, timeout=45, capture_output=True)
        except (OSError, subprocess.SubprocessError):
            return False
        return proc.returncode == 0 and out_png.is_file() and out_png.stat().st_size > 0

    ok = _run_stage(stage1_cmd)
    if not ok:
        out_png.unlink(missing_ok=True)
        ok = _run_stage(stage2_cmd)

    if not ok:
        out_png.unlink(missing_ok=True)
        raise RuntimeError("提取视频尾帧失败，请确认本机 FFmpeg 可用且视频文件完整")

    width, height = _read_png_dimensions(out_png)
    out_url = outputs_url(out_png, output_dir) or f"/outputs/uploads/{quote(out_png.name, safe='')}"
    return {
        "ok": True,
        "path": str(out_png),
        "url": out_url,
        "name": out_png.name,
        "width": width,
        "height": height,
        "source_kind": kind_norm,
        "source_name": target.name,
        "source_rel": target.relative_to(folder_dir).as_posix(),
    }


# ==============================================================================
# 3. Batch Seed Expansion
# ==============================================================================
def expand_batch_seeds(base_seed: int, count: int, seed_mode: str = "random") -> list[int]:
    """Expand a base seed into a batch of 1..10 seeds according to ``seed_mode``.

    Supported modes:
    - ``"random"``: independent random seeds (``-1`` for each item when ``count > 1``)
    - ``"increment"``: consecutive seeds starting at ``base_seed`` (or a random start if ``< 0``)
    - ``"same"``: identical seed repeated ``count`` times (picking one random seed if ``base_seed < 0``)
    """
    n = max(1, min(10, int(count)))
    mode = (seed_mode or "random").strip().lower()
    if mode not in VALID_SEED_MODES:
        mode = "random"

    seed_val = int(base_seed)
    if n == 1:
        return [seed_val]

    if mode == "same":
        shared = seed_val if seed_val >= 0 else (secrets.randbelow(2_000_000_000) + 1)
        return [shared] * n

    if mode == "increment":
        start = seed_val if seed_val >= 0 else (secrets.randbelow(2_000_000_000) + 1)
        return [start + i for i in range(n)]

    return [-1] * n


# ==============================================================================
# 4. Persisted History Store
# ==============================================================================
def _strip_private_keys(obj: Any) -> Any:
    """Recursively copy ``obj`` while stripping dictionary keys starting with ``_``."""
    if isinstance(obj, dict):
        return {
            k: _strip_private_keys(v)
            for k, v in obj.items()
            if not (isinstance(k, str) and k.startswith("_"))
        }
    if isinstance(obj, list):
        return [_strip_private_keys(v) for v in obj]
    if isinstance(obj, tuple):
        return [_strip_private_keys(v) for v in obj]
    return copy.deepcopy(obj)


class TaskHistoryStore:
    """Thread-safe JSON-backed store for finished render task history."""

    def __init__(self, history_file: Path, max_items: int = 500) -> None:
        self.history_file = Path(history_file)
        self.max_items = max(1, int(max_items))
        self._lock = threading.Lock()
        self._dirty: bool = False
        self._last_save_error: str = ""
        self._items: list[dict[str, Any]] = self._load_from_disk()

    @property
    def dirty(self) -> bool:
        with self._lock:
            return self._dirty

    @property
    def last_save_error(self) -> str:
        with self._lock:
            return self._last_save_error

    def _load_from_disk(self) -> list[dict[str, Any]]:
        if not self.history_file.is_file():
            return []
        try:
            raw = json.loads(self.history_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, ValueError):
            return []
        if not isinstance(raw, list):
            return []
        return [dict(item) for item in raw if isinstance(item, dict)][: self.max_items]

    def _save_locked(self) -> None:
        self.history_file.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.history_file.with_name(self.history_file.name + ".tmp")
        payload = json.dumps(self._items, ensure_ascii=False, indent=2)
        tmp_path.write_text(payload, encoding="utf-8")
        os.replace(tmp_path, self.history_file)

    def prepend(self, item: dict[str, Any]) -> None:
        cleaned = _strip_private_keys(item)
        if not isinstance(cleaned, dict):
            return
        with self._lock:
            self._items.insert(0, cleaned)
            if len(self._items) > self.max_items:
                self._items = self._items[: self.max_items]
            self._dirty = True
            try:
                self._save_locked()
            except OSError as exc:
                self._last_save_error = str(exc)
                raise
            self._dirty = False
            self._last_save_error = ""

    def flush(self) -> tuple[bool, str]:
        with self._lock:
            if not self._dirty:
                return True, ""
            try:
                self._save_locked()
            except OSError as exc:
                self._last_save_error = str(exc)
                return False, str(exc)
            self._dirty = False
            self._last_save_error = ""
            return True, ""

    def list_items(
        self,
        kind: str = "",
        status: str = "",
        search: str = "",
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        want_kind = (kind or "").strip().lower()
        status_aliases = {"error": "failed", "cancelled": "canceled"}
        want_status = status_aliases.get((status or "").strip().lower(), (status or "").strip().lower())
        want_search = (search or "").strip().lower()
        lim = max(0, int(limit))
        if lim == 0:
            return []

        with self._lock:
            out: list[dict[str, Any]] = []
            for item in self._items:
                if want_kind and str(item.get("kind") or "").strip().lower() != want_kind:
                    continue
                if want_status and str(item.get("status") or "").strip().lower() != want_status:
                    continue
                if want_search:
                    haystack = " ".join(
                        str(item.get(field) or "")
                        for field in ("title", "prompt", "output_name", "output_rel", "out_name")
                    ).lower()
                    if want_search not in haystack:
                        continue
                out.append(copy.deepcopy(item))
                if len(out) >= lim:
                    break
            return out

    def get(self, task_id: str) -> dict[str, Any] | None:
        target_id = str(task_id or "")
        if not target_id:
            return None
        with self._lock:
            for item in self._items:
                if str(item.get("id") or "") == target_id:
                    return copy.deepcopy(item)
        return None

    def delete_one(self, task_id: str) -> bool:
        target_id = str(task_id or "")
        if not target_id:
            return False
        with self._lock:
            before = len(self._items)
            self._items = [it for it in self._items if str(it.get("id") or "") != target_id]
            if len(self._items) < before:
                self._dirty = True
                try:
                    self._save_locked()
                except OSError as exc:
                    self._last_save_error = str(exc)
                    raise
                self._dirty = False
                self._last_save_error = ""
                return True
        return False

    def delete_many(self, task_ids: list[str]) -> int:
        id_set = {str(tid) for tid in task_ids if tid}
        if not id_set:
            return 0
        with self._lock:
            before = len(self._items)
            self._items = [it for it in self._items if str(it.get("id") or "") not in id_set]
            removed = before - len(self._items)
            if removed > 0:
                self._dirty = True
                try:
                    self._save_locked()
                except OSError as exc:
                    self._last_save_error = str(exc)
                    raise
                self._dirty = False
                self._last_save_error = ""
            return removed

    def clear(self) -> int:
        with self._lock:
            removed = len(self._items)
            if removed > 0:
                self._items.clear()
                self._dirty = True
                try:
                    self._save_locked()
                except OSError as exc:
                    self._last_save_error = str(exc)
                    raise
                self._dirty = False
                self._last_save_error = ""
            return removed

    def count(self) -> int:
        with self._lock:
            return len(self._items)


# ==============================================================================
# 5. Two-List Batch Queue Controller & Public Projection
# ==============================================================================
def _sanitize_value(obj: Any, *, include_params: bool, sanitize_paths: bool) -> Any:
    if isinstance(obj, dict):
        cleaned: dict[str, Any] = {}
        for k, v in obj.items():
            if isinstance(k, str):
                if k.startswith("_"):
                    continue
                if not include_params and k == "params":
                    continue
                if sanitize_paths and k in _SENSITIVE_PATH_KEYS:
                    continue
            cleaned[k] = _sanitize_value(v, include_params=include_params, sanitize_paths=sanitize_paths)
        return cleaned
    if isinstance(obj, list):
        return [_sanitize_value(v, include_params=include_params, sanitize_paths=sanitize_paths) for v in obj]
    if isinstance(obj, tuple):
        return [_sanitize_value(v, include_params=include_params, sanitize_paths=sanitize_paths) for v in obj]
    return copy.deepcopy(obj)


def public_task(
    item: dict[str, Any],
    include_params: bool = True,
    sanitize_paths: bool = False,
) -> dict[str, Any]:
    """Return a JSON-safe public projection of a task dict.

    - Always removes private runtime keys prefixed with ``_`` (e.g. ``_fn``, ``_args``).
    - Removes ``params`` when ``include_params=False``.
    - Removes all host-path fields (including nested ``result.path`` and ``params``)
      when ``sanitize_paths=True`` for LAN/MCP safety.
    """
    return _sanitize_value(
        item,
        include_params=(include_params and not sanitize_paths),
        sanitize_paths=sanitize_paths,
    )


class BatchQueueController:
    """Thread-safe serial GPU batch queue separating active/pending renders,
    persisted history, and exclusive system maintenance tasks.
    """

    public_task = staticmethod(public_task)

    def __init__(
        self,
        history_store: TaskHistoryStore,
        run_render_item: Callable[[dict[str, Any]], dict[str, Any]],
        on_queue_change: Callable[[dict[str, Any]], None] | None = None,
        max_remote_pending: int = 20,
    ) -> None:
        self.history_store = history_store
        self._run_render_item = run_render_item
        self._on_queue_change = on_queue_change
        self.max_remote_pending = max(1, int(max_remote_pending))

        self._lock = threading.Lock()
        self.active: dict[str, Any] | None = None
        self.pending: list[dict[str, Any]] = []
        self.paused: bool = False
        self.system_busy: bool = False
        self.system_title: str = ""
        self.last_completed: dict[str, Any] | None = None
        self._completion_seq: int = 0
        self._history_save_error: str = ""

        self._worker_running: bool = False
        self._worker_thread: threading.Thread | None = None
        self._worker_gen: int = 0
        self._idle_event = threading.Event()
        self._idle_event.set()
        self._last_id_base: str = ""
        self._id_seq: int = 0

    def _notify(self, snap: dict[str, Any]) -> None:
        cb = self._on_queue_change
        if cb is None:
            return
        try:
            cb(snap)
        except Exception:
            pass

    def _next_task_id_locked(self) -> str:
        base = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        existing = {str(it.get("id") or "") for it in self.pending}
        if self.active is not None:
            existing.add(str(self.active.get("id") or ""))

        if base == self._last_id_base:
            self._id_seq += 1
            candidate = f"{base}_{self._id_seq}"
        else:
            self._last_id_base = base
            self._id_seq = 0
            candidate = base

        while candidate in existing:
            self._id_seq += 1
            candidate = f"{base}_{self._id_seq}"
        return candidate

    def _snapshot_locked(self, sanitize_paths: bool = False) -> dict[str, Any]:
        active_pub = (
            public_task(self.active, include_params=not sanitize_paths, sanitize_paths=sanitize_paths)
            if self.active is not None
            else None
        )
        pending_pub = [
            public_task(it, include_params=not sanitize_paths, sanitize_paths=sanitize_paths)
            for it in self.pending
        ]
        pending_count = len(pending_pub)
        return {
            "paused": self.paused,
            "system_busy": self.system_busy,
            "system_title": self.system_title,
            "active": active_pub,
            "pending": pending_pub,
            "pending_count": pending_count,
            "total_queued": (1 if active_pub is not None else 0) + pending_count,
            "history_count": self.history_store.count(),
            "history_dirty": bool(getattr(self.history_store, "dirty", False)),
            "history_save_error": self._history_save_error,
            "completion_seq": self._completion_seq,
            "last_completed": (
                public_task(self.last_completed, include_params=False, sanitize_paths=sanitize_paths)
                if self.last_completed is not None
                else None
            ),
        }

    def _maybe_start_worker_locked(self) -> None:
        if self._worker_running or self.paused or self.system_busy or not self.pending:
            return
        self._worker_running = True
        self._worker_gen += 1
        gen = self._worker_gen
        self._idle_event.clear()
        thread = threading.Thread(
            target=self._pump_loop,
            args=(gen,),
            name="tela-batch-queue",
            daemon=True,
        )
        self._worker_thread = thread
        thread.start()

    def _apply_outcome_locked(
        self,
        item: dict[str, Any],
        outcome: dict[str, Any],
        fallback_elapsed: float,
    ) -> None:
        raw_status = str(outcome.get("status") or "").strip().lower()
        if raw_status not in ("done", "failed", "canceled"):
            raw_status = "failed" if outcome.get("error") else "done"

        item["status"] = raw_status
        item["error"] = str(outcome.get("error") or "")
        item["finished_at"] = datetime.datetime.now().isoformat(timespec="seconds")

        res = outcome.get("result")
        item["result"] = copy.deepcopy(res) if isinstance(res, dict) else res

        if outcome.get("elapsed_sec") is not None:
            try:
                elapsed_sec = round(float(outcome["elapsed_sec"]), 1)
            except (TypeError, ValueError):
                elapsed_sec = fallback_elapsed
        else:
            elapsed_sec = fallback_elapsed
        item["elapsed_sec"] = elapsed_sec

        elapsed_text = str(outcome.get("elapsed_text") or "").strip() or _format_elapsed(elapsed_sec)
        item["elapsed_text"] = elapsed_text

        progress_text = str(outcome.get("progress_text") or "").strip()
        if not progress_text:
            if raw_status == "done":
                progress_text = f"总耗时 {elapsed_text}"
            elif raw_status == "canceled":
                progress_text = f"总耗时 {elapsed_text} · 已取消"
            else:
                progress_text = f"总耗时 {elapsed_text} · 失败"
        item["progress_text"] = progress_text

        res_dict = res if isinstance(res, dict) else {}
        result_url = str(outcome.get("result_url") or res_dict.get("url") or res_dict.get("result_url") or "")
        orig_url = str(outcome.get("orig_url") or res_dict.get("orig_url") or "")
        output_rel = str(outcome.get("output_rel") or res_dict.get("output_rel") or res_dict.get("rel") or "")
        output_name = str(outcome.get("output_name") or res_dict.get("name") or res_dict.get("output_name") or "")

        if not output_rel and result_url.startswith("/outputs/"):
            folder = KIND_TO_FOLDER.get(str(item.get("kind") or ""), "")
            prefix = f"/outputs/{folder}/" if folder else "/outputs/"
            if result_url.startswith(prefix):
                output_rel = unquote(result_url[len(prefix) :])
        if not output_name and output_rel:
            output_name = Path(output_rel).name
        if not output_rel and output_name:
            output_rel = output_name

        item["result_url"] = result_url
        item["orig_url"] = orig_url
        item["output_name"] = output_name
        item["output_rel"] = output_rel
        # Persist the host output path so the WebUI history pane can hand the artifact
        # straight into standalone upscaling (stripped again for LAN/MCP consumers
        # via public_task(..., sanitize_paths=True) -> _SENSITIVE_PATH_KEYS).
        item["output_path"] = str(res_dict.get("path") or "")
        ps1 = outcome.get("preserved_stage1") or res_dict.get("preserved_stage1")
        if isinstance(ps1, dict) and (ps1.get("path") or ps1.get("name")):
            item["preserved_stage1_path"] = str(ps1.get("path") or "")
            item["preserved_stage1_url"] = str(ps1.get("url") or "")
            item["preserved_stage1_name"] = str(ps1.get("name") or "")
        s2_status = str(outcome.get("stage2_verify_status") or res_dict.get("stage2_verify_status") or "").strip()
        s2_warn = str(outcome.get("stage2_verify_warning") or res_dict.get("stage2_verify_warning") or "").strip()
        if s2_status:
            item["stage2_verify_status"] = s2_status
        if s2_warn:
            item["stage2_verify_warning"] = s2_warn

    def retry_history_flush(self) -> tuple[bool, str]:
        flush_fn = getattr(self.history_store, "flush", None)
        if not callable(flush_fn):
            return True, ""
        ok, err = flush_fn()
        with self._lock:
            self._history_save_error = "" if ok else f"任务历史写入失败：{err}"
            snap = self._snapshot_locked()
        self._notify(snap)
        return ok, err

    def _pump_loop(self, worker_gen: int | None = None) -> None:
        me = threading.current_thread()
        prior_in_pump = False
        exited_cleanly = False

        def _is_owner_locked() -> bool:
            return (
                self._worker_thread is me
                and (worker_gen is None or self._worker_gen == worker_gen)
            ) or (worker_gen is None and self._worker_thread is None)

        try:
            while True:
                with self._lock:
                    if self.paused or self.system_busy or not self.pending:
                        if _is_owner_locked():
                            self.active = None
                            self._worker_running = False
                            self._worker_thread = None
                            self._idle_event.set()
                        exited_cleanly = True
                        return
                    item = self.pending.pop(0)
                    item["_pump_continuing"] = prior_in_pump
                    item["status"] = "running"
                    item["started_at"] = datetime.datetime.now().isoformat(timespec="seconds")
                    item["progress_text"] = "正在启动..."
                    self.active = item
                    snap_start = self._snapshot_locked()
                self._notify(snap_start)

                t0 = time.monotonic()
                try:
                    raw_outcome = self._run_render_item(item)
                    if isinstance(raw_outcome, dict):
                        outcome = raw_outcome
                    else:
                        outcome = {"status": "done", "result": raw_outcome}
                except Exception as exc:
                    outcome = {"status": "failed", "error": str(exc), "result": None}
                elapsed = round(time.monotonic() - t0, 1)

                with self._lock:
                    self._apply_outcome_locked(item, outcome, elapsed)
                    completed_full = public_task(item, include_params=True, sanitize_paths=False)
                    completed_brief = public_task(item, include_params=False, sanitize_paths=False)
                    self._completion_seq += 1
                    self.last_completed = completed_brief
                    self.active = None

                hist_err = ""
                try:
                    self.history_store.prepend(completed_full)
                except Exception as exc:
                    hist_err = f"任务历史写入失败：{exc}"

                with self._lock:
                    self._history_save_error = hist_err
                    snap_done = self._snapshot_locked()
                prior_in_pump = True
                self._notify(snap_done)
        finally:
            if not exited_cleanly:
                with self._lock:
                    if _is_owner_locked():
                        self.active = None
                        self._worker_running = False
                        self._worker_thread = None
                        if self.pending and not self.paused and not self.system_busy:
                            self._maybe_start_worker_locked()
                        else:
                            self._idle_event.set()

    def acquire_system_task(self, title: str) -> None:
        """Acquire exclusive lock for a system maintenance task (download/fix_env/quantize/update)."""
        with self._lock:
            if self.system_busy:
                raise RuntimeError(f"当前正在执行系统维护任务：{self.system_title}，请等待完成后再试")
            if self.active is not None:
                active_title = str(self.active.get("title") or "渲染任务")
                raise RuntimeError(f"当前正在执行渲染任务：{active_title}，请等待完成后再执行系统任务")
            self.system_busy = True
            self.system_title = str(title or "系统维护任务")
            snap = self._snapshot_locked()
        self._notify(snap)

    def release_system_task(self) -> None:
        """Release exclusive system maintenance lock and resume pending renders if unpaused."""
        with self._lock:
            self.system_busy = False
            self.system_title = ""
            self._maybe_start_worker_locked()
            snap = self._snapshot_locked()
        self._notify(snap)

    def is_render_busy(self) -> bool:
        with self._lock:
            return self.active is not None

    def is_any_busy(self) -> bool:
        with self._lock:
            return self.active is not None or self.system_busy

    def enqueue_render(
        self,
        kind: str,
        title: str,
        target_fn: Callable[..., Any],
        target_args: tuple[Any, ...] = (),
        params: dict[str, Any] | None = None,
        prompt: str = "",
        out_name: str = "",
        seed: int = -1,
        seed_mode: str = "random",
        batch_group: str = "",
        batch_index: int = 1,
        batch_total: int = 1,
        source: str = "webui",
        batch_base_seed: int | None = None,
    ) -> dict[str, Any]:
        kind_norm = (kind or "").strip().lower()
        if kind_norm not in VALID_RENDER_KINDS:
            raise ValueError(f"不支持的渲染任务类型：{kind}")

        seed_mode_norm = (seed_mode or "random").strip().lower()
        if seed_mode_norm not in VALID_SEED_MODES:
            seed_mode_norm = "random"

        source_norm = (source or "webui").strip().lower() or "webui"

        with self._lock:
            if self.system_busy:
                raise RuntimeError("当前正在执行系统维护任务，请完成后再提交渲染任务")
            if source_norm == "mcp":
                remote_pending = sum(1 for it in self.pending if it.get("source") == "mcp")
                if remote_pending >= self.max_remote_pending:
                    raise RuntimeError("远程队列已达上限，请等待现有任务完成")

            task_id = self._next_task_id_locked()
            now_iso = datetime.datetime.now().isoformat(timespec="seconds")
            entry: dict[str, Any] = {
                "id": task_id,
                "kind": kind_norm,
                "title": str(title or ""),
                "status": "queued",
                "source": source_norm,
                "prompt": str(prompt or ""),
                "out_name": str(out_name or ""),
                "seed": int(seed),
                "seed_mode": seed_mode_norm,
                "batch_base_seed": int(seed) if batch_base_seed is None else int(batch_base_seed),
                "batch_group": str(batch_group or ""),
                "batch_index": int(batch_index),
                "batch_total": int(batch_total),
                "params": copy.deepcopy(params) if isinstance(params, dict) else {},
                "created_at": now_iso,
                "started_at": "",
                "finished_at": "",
                "elapsed_sec": 0.0,
                "elapsed_text": "",
                "progress_text": "排队等待中...",
                "result": None,
                "result_url": "",
                "orig_url": "",
                "output_name": "",
                "output_rel": "",
                "error": "",
                "_fn": target_fn,
                "_args": tuple(target_args),
            }
            self.pending.append(entry)
            pub = public_task(entry, include_params=True, sanitize_paths=False)
            self._maybe_start_worker_locked()
            snap = self._snapshot_locked()
        self._notify(snap)
        return pub

    def enqueue_render_batch(
        self,
        items: list[dict[str, Any]],
        *,
        source: str = "webui",
    ) -> list[dict[str, Any]]:
        """Atomically validates queue capacity for an entire batch before enqueuing any item."""
        if not items:
            return []
        source_norm = (source or "webui").strip().lower() or "webui"
        pubs: list[dict[str, Any]] = []
        with self._lock:
            if self.system_busy:
                raise RuntimeError("当前正在执行系统维护任务，请完成后再提交渲染任务")
            if source_norm == "mcp":
                remote_pending = sum(1 for it in self.pending if it.get("source") == "mcp")
                if remote_pending + len(items) > self.max_remote_pending:
                    raise RuntimeError("远程队列容量不足（单批超出上限），请等待现有任务完成")
            now_iso = datetime.datetime.now().isoformat(timespec="seconds")
            for spec in items:
                kind_norm = str(spec.get("kind") or "").strip().lower()
                if kind_norm not in VALID_RENDER_KINDS:
                    raise ValueError(f"不支持的渲染任务类型：{kind_norm}")
                seed_mode_norm = str(spec.get("seed_mode") or "random").strip().lower()
                if seed_mode_norm not in VALID_SEED_MODES:
                    seed_mode_norm = "random"
                entry: dict[str, Any] = {
                    "id": self._next_task_id_locked(),
                    "kind": kind_norm,
                    "title": str(spec.get("title") or ""),
                    "status": "queued",
                    "source": source_norm,
                    "prompt": str(spec.get("prompt") or ""),
                    "out_name": str(spec.get("out_name") or ""),
                    "seed": int(spec.get("seed") if spec.get("seed") is not None else -1),
                    "seed_mode": seed_mode_norm,
                    "batch_base_seed": (
                        int(spec["batch_base_seed"])
                        if spec.get("batch_base_seed") is not None
                        else int(spec.get("seed") if spec.get("seed") is not None else -1)
                    ),
                    "batch_group": str(spec.get("batch_group") or ""),
                    "batch_index": int(spec.get("batch_index") or 1),
                    "batch_total": int(spec.get("batch_total") or 1),
                    "params": copy.deepcopy(spec["params"]) if isinstance(spec.get("params"), dict) else {},
                    "created_at": now_iso,
                    "started_at": "",
                    "finished_at": "",
                    "elapsed_sec": 0.0,
                    "elapsed_text": "",
                    "progress_text": "排队等待中...",
                    "result": None,
                    "result_url": "",
                    "orig_url": "",
                    "output_name": "",
                    "output_rel": "",
                    "error": "",
                    "_fn": spec["target_fn"],
                    "_args": tuple(spec.get("target_args") or ()),
                }
                self.pending.append(entry)
                pubs.append(public_task(entry, include_params=True, sanitize_paths=False))
            self._maybe_start_worker_locked()
            snap = self._snapshot_locked()
        self._notify(snap)
        return pubs

    def reorder_pending(self, task_id: str, direction: str) -> bool:
        dir_norm = (direction or "").strip().lower()
        if dir_norm not in ("up", "down", "top"):
            return False
        target_id = str(task_id or "")
        with self._lock:
            idx = next((i for i, it in enumerate(self.pending) if str(it.get("id") or "") == target_id), -1)
            if idx < 0:
                return False
            if dir_norm == "up":
                if idx == 0:
                    return False
                self.pending[idx - 1], self.pending[idx] = self.pending[idx], self.pending[idx - 1]
            elif dir_norm == "down":
                if idx >= len(self.pending) - 1:
                    return False
                self.pending[idx], self.pending[idx + 1] = self.pending[idx + 1], self.pending[idx]
            elif dir_norm == "top":
                if idx == 0:
                    return False
                item = self.pending.pop(idx)
                self.pending.insert(0, item)
            snap = self._snapshot_locked()
        self._notify(snap)
        return True

    def remove_pending(self, task_id: str) -> dict[str, Any] | None:
        target_id = str(task_id or "")
        with self._lock:
            idx = next((i for i, it in enumerate(self.pending) if str(it.get("id") or "") == target_id), -1)
            if idx < 0:
                return None
            removed = self.pending.pop(idx)
            removed["status"] = "canceled"
            removed["finished_at"] = datetime.datetime.now().isoformat(timespec="seconds")
            removed["progress_text"] = "已从队列移除"
            pub = public_task(removed, include_params=True, sanitize_paths=False)
            snap = self._snapshot_locked()
        self._notify(snap)
        return pub

    def clear_pending(self) -> int:
        with self._lock:
            count = len(self.pending)
            if count == 0:
                return 0
            self.pending.clear()
            snap = self._snapshot_locked()
        self._notify(snap)
        return count

    def set_paused(self, paused: bool) -> bool:
        with self._lock:
            self.paused = bool(paused)
            if not self.paused:
                self._maybe_start_worker_locked()
            cur_paused = self.paused
            snap = self._snapshot_locked()
        self._notify(snap)
        return cur_paused

    def update_active_progress(self, progress_text: str) -> None:
        with self._lock:
            if self.active is not None:
                self.active["progress_text"] = str(progress_text or "")

    def snapshot(self, sanitize_paths: bool = False) -> dict[str, Any]:
        with self._lock:
            return self._snapshot_locked(sanitize_paths=sanitize_paths)

    def get_task(self, task_id: str, sanitize_paths: bool = False) -> dict[str, Any] | None:
        target_id = str(task_id or "")
        if not target_id:
            return None
        with self._lock:
            if self.active is not None and str(self.active.get("id") or "") == target_id:
                return public_task(
                    self.active,
                    include_params=not sanitize_paths,
                    sanitize_paths=sanitize_paths,
                )
            for it in self.pending:
                if str(it.get("id") or "") == target_id:
                    return public_task(
                        it,
                        include_params=not sanitize_paths,
                        sanitize_paths=sanitize_paths,
                    )
        hist = self.history_store.get(target_id)
        if hist is not None:
            return public_task(
                hist,
                include_params=not sanitize_paths,
                sanitize_paths=sanitize_paths,
            )
        return None

    def wait_idle(self, timeout: float | None = None) -> bool:
        """Wait until the background render pump becomes idle (useful for tests/shutdown)."""
        return self._idle_event.wait(timeout=timeout)


__all__ = [
    "KIND_TO_FOLDER",
    "VALID_RENDER_KINDS",
    "VALID_SEED_MODES",
    "clean_out_rel",
    "resolve_out_path",
    "outputs_url",
    "_read_png_dimensions",
    "extract_video_last_frame",
    "expand_batch_seeds",
    "TaskHistoryStore",
    "public_task",
    "BatchQueueController",
]
