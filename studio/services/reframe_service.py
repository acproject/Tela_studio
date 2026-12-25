# -*- coding: utf-8 -*-
"""Service layer for native Reframe Outpaint & Object Erase preview and H3-Image first-frame completion."""

from __future__ import annotations

import datetime
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
from typing import Any, Callable
import uuid

from fastapi import HTTPException
from PIL import Image

from studio.compilers.media_grid import probe_media_file
from studio.compilers.pipelines import compile_image_plan
from studio.core.config_store import _fallback_model_roots, _tela_runtime_env, load_config
from studio.core.context import (
    ANSI_RE,
    BIN_DIR,
    OUTPUT_DIR,
    app_attr,
    ensure_tela_library_path,
    no_window_flags,
    tela_working_dir,
)
from studio.core.hardware_doctor import find_tool, get_cached_doctor, inject_nvidia_cuda_paths
from studio.model_registry import scan_models_directory
from studio.schemas import ImageGenReq, ReframeFirstFrameReq, ReframeFrame0Req, ReframePrepareReq
from studio.services.reframe_prep import (
    _find_media_binary,
    align_h3_frames,
    build_first_frame_edit_prompt,
    build_h3_first_frame_canvas,
    build_reframe_ref2va_prompt,
    composite_first_frame_lock,
    extract_source_frame0,
    prepare_reframe_assets,
    resolve_reframe_target_size,
)
from studio.task_queue import outputs_url


def _reframe_preview_root() -> Path:
    out_dir = Path(app_attr("OUTPUT_DIR", OUTPUT_DIR))
    d = out_dir / "reframe_previews"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _normalize_canvas_path(raw_path: str) -> Path:
    cleaned = (raw_path or "").strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail="请先上传原视频底板")
    p = Path(cleaned)
    if not p.is_file():
        raise HTTPException(status_code=404, detail="找不到原视频文件")
    return p


def run_reframe_frame0_service(req: ReframeFrame0Req) -> dict[str, Any]:
    """Extracts frame 0 PNG and metadata from an uploaded source video for Reframe interactive UI."""
    src = _normalize_canvas_path(req.canvas_path)
    find_fn = app_attr("find_tool", find_tool)
    ffmpeg_bin = find_fn("ffmpeg")
    if not ffmpeg_bin:
        raise HTTPException(status_code=500, detail="未检测到 FFmpeg")
    probe_fn = app_attr("probe_media_file", probe_media_file)
    meta = probe_fn(src)
    st = src.stat()
    digest = hashlib.sha1(f"{src.resolve()}|{st.st_size}|{st.st_mtime_ns}".encode("utf-8")).hexdigest()[:12]
    out_png = _reframe_preview_root() / f"f0_{digest}.png"
    if not out_png.is_file():
        extract_source_frame0(ffmpeg_bin, src, out_png)

    out_dir = Path(app_attr("OUTPUT_DIR", OUTPUT_DIR))
    fps = float(meta.get("fps") or 24.0)
    nb_frames = int(meta.get("nb_frames") or 0)
    dur = float(meta.get("duration") or 0.0)
    if nb_frames <= 0 and dur > 0 and fps > 0:
        nb_frames = int(round(dur * fps))
    aligned_f = align_h3_frames(max(5, nb_frames), mode="floor") if nb_frames >= 5 else 5
    return {
        "ok": True,
        "frame0_path": str(out_png),
        "frame0_url": outputs_url(out_png, out_dir),
        "width": int(meta.get("width") or 0),
        "height": int(meta.get("height") or 0),
        "fps": round(fps, 3),
        "nb_frames": nb_frames,
        "aligned_frames": aligned_f,
        "duration": round(dur, 3),
        "has_audio": bool(meta.get("has_audio")),
        "suggested_aspect": str(meta.get("suggested_aspect") or "16:9"),
    }


def _normalize_regions_for_prep(regions: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for raw in regions or []:
        if not isinstance(raw, dict):
            continue
        item = dict(raw)
        if "x1" in item and "x2" in item and "y1" in item and "y2" in item and "x0" not in item:
            item["x0"] = item.pop("x1")
            item["y0"] = item.pop("y1")
            item["x1"] = item.pop("x2")
            item["y1"] = item.pop("y2")
        out.append(item)
    return out


def run_reframe_prepare_service(
    req: ReframePrepareReq,
    *,
    work_dir: Path | None = None,
) -> dict[str, Any]:
    """Generates flat-grey rough_cut, lossless 32x32x(1+4+4) mask, guide video, and frame-0 previews."""
    src = _normalize_canvas_path(req.canvas_path)
    mode = (req.mode or "outpaint").strip().lower()
    if mode not in ("outpaint", "erase"):
        raise HTTPException(status_code=400, detail="不支持的 Reframe 模式")

    regions_norm = _normalize_regions_for_prep(req.regions)
    if mode == "erase" and not regions_norm:
        raise HTTPException(status_code=400, detail="请先在画面上框选或涂抹要消除的区域")

    replace_ref_raw = (getattr(req, "replace_ref_image", "") or "").strip()
    replace_ref_p: Path | None = None
    if mode == "erase" and replace_ref_raw:
        cand_rep = Path(replace_ref_raw)
        if not cand_rep.is_file():
            raise HTTPException(status_code=404, detail="找不到替换参考图文件")
        replace_ref_p = cand_rep

    find_fn = app_attr("find_tool", find_tool)
    ffmpeg_bin = find_fn("ffmpeg")
    if not ffmpeg_bin:
        raise HTTPException(status_code=500, detail="未检测到 FFmpeg")

    probe_fn = app_attr("probe_media_file", probe_media_file)
    meta = probe_fn(src)
    src_w = int(meta.get("width") or 0)
    src_h = int(meta.get("height") or 0)
    if src_w <= 0 or src_h <= 0:
        raise HTTPException(status_code=400, detail="无法读取源视频宽高")

    tw, th = resolve_reframe_target_size(mode, src_w, src_h, req.target_aspect, req.mp, req.size)
    max_f = 0
    if float(req.seconds or 0.0) > 0.0:
        max_f = max(5, int(round(float(req.seconds) * 24.0)))
    blend_band = max(0, min(64, int(req.mask_blend_band if req.mask_blend_band is not None else 24)))

    if work_dir is None:
        ts = datetime.datetime.now().strftime("%m%d_%H%M%S")
        work_dir = _reframe_preview_root() / f"prep_{ts}_{uuid.uuid4().hex[:6]}"
    work_dir.mkdir(parents=True, exist_ok=True)

    try:
        prep = prepare_reframe_assets(
            src,
            work_dir,
            mode=mode,
            target_size=f"{tw}x{th}",
            max_frames=max_f,
            anchor_x=float(req.anchor_x if req.anchor_x is not None else 0.5),
            anchor_y=float(req.anchor_y if req.anchor_y is not None else 0.5),
            zoom=max(0.2, min(4.0, float(req.zoom if req.zoom is not None else 1.0))),
            erase_regions=regions_norm if mode == "erase" else None,
            edge_feather_px=0,
            mask_blend_band_px=blend_band,
            mask_format="mov_png",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="擦除后未保留有效重绘区域，请重新涂抹或框选") from exc
    source_f0 = work_dir / "source_f0.png"
    extract_source_frame0(ffmpeg_bin, src, source_f0)

    scene_txt = (req.scene_desc or "").strip() or (
        "a continuous realistic live-action scene matching the original video"
    )
    target_txt = (req.target_desc or "").strip()
    suggested_prompt = build_reframe_ref2va_prompt(
        mode=mode,
        scene_description=scene_txt,
        target_description=target_txt,
        has_picture_ref=True,
        has_replace_ref=bool(replace_ref_p),
    )

    out_dir = Path(app_attr("OUTPUT_DIR", OUTPUT_DIR))
    rough_f0 = Path(prep["rough_cut_f0"])
    mask_f0 = Path(prep["aligned_mask_f0"])
    return {
        "ok": True,
        "mode": mode,
        "work_dir": str(work_dir),
        "target_size": prep["target_size"],
        "target_width": int(prep["target_w"]),
        "target_height": int(prep["target_h"]),
        "aligned_frames": int(prep["num_frames"]),
        "fps": int(prep["fps"]),
        "has_audio": bool(prep["has_audio"]),
        "rough_cut_path": prep["rough_cut"],
        "aligned_mask_path": prep["aligned_mask"],
        "video1_guide_path": prep["video1_guide"],
        "rough_cut_f0_path": str(rough_f0),
        "aligned_mask_f0_path": str(mask_f0),
        "source_f0_path": str(source_f0),
        "rough_cut_f0_url": outputs_url(rough_f0, out_dir),
        "aligned_mask_f0_url": outputs_url(mask_f0, out_dir),
        "source_f0_url": outputs_url(source_f0, out_dir),
        "suggested_prompt": suggested_prompt,
        "regions_blockified": prep.get("placement", {}).get("erase_rects", []),
        "has_freehand": bool(prep.get("placement", {}).get("has_freehand")),
        "replace_ref_image": str(replace_ref_p) if replace_ref_p else "",
        "has_replace_ref": bool(replace_ref_p),
        "scene_desc": scene_txt,
        "target_desc": target_txt,
        "rough_cut_mp4": prep["rough_cut"],
        "aligned_mask_mov": prep["aligned_mask"],
        "video1_guide_mp4": prep["video1_guide"],
    }


def _inject_media_tools_env(env: dict[str, str], *, os_mod: Any = os) -> None:
    """Ensures TELA_FFMPEG/TELA_FFPROBE are populated and their parent dirs are on PATH."""
    find_fn = app_attr("find_tool", find_tool)
    dirs_to_prepend: list[str] = []
    for tool_name, env_key in (("ffmpeg", "TELA_FFMPEG"), ("ffprobe", "TELA_FFPROBE")):
        resolved = ""
        try:
            resolved = str(find_fn(tool_name) or "").strip()
        except Exception:
            resolved = ""
        if not resolved:
            try:
                resolved = str(_find_media_binary(tool_name) or "").strip()
            except FileNotFoundError:
                resolved = ""
        if not resolved:
            continue
        if not env.get(env_key):
            env[env_key] = resolved
        parent_dir = str(Path(resolved).parent)
        if parent_dir:
            dirs_to_prepend.append(parent_dir)

    if not dirs_to_prepend:
        return
    path_key = "PATH"
    cur_path = env.get(path_key, "")
    cur_parts = [p for p in cur_path.split(os_mod.pathsep) if p]
    is_nt = getattr(os_mod, "name", os.name) == "nt"
    norm = (lambda s: s.rstrip("\\/").lower()) if is_nt else (lambda s: s.rstrip("/"))
    existing = {norm(p) for p in cur_parts}
    prepend: list[str] = []
    for d in dirs_to_prepend:
        nd = norm(d)
        if nd and nd not in existing:
            existing.add(nd)
            prepend.append(d)
    if prepend:
        env[path_key] = os_mod.pathsep.join(prepend + cur_parts)


def _build_reframe_tela_env(cfg: dict[str, Any], *, tela_exe: Path | None = None) -> dict[str, str]:
    """Builds a full merged subprocess environment for captured tela.exe calls."""
    os_mod = app_attr("os", os)
    app_attr("inject_nvidia_cuda_paths", inject_nvidia_cuda_paths)()
    merged_env = dict(os_mod.environ)
    if getattr(os_mod, "name", os.name) != "nt":
        app_attr("ensure_tela_library_path", ensure_tela_library_path)(
            tela_exe=tela_exe,
            env=merged_env,
            os_name=os_mod.name,
        )
    deltas = app_attr("_tela_runtime_env", _tela_runtime_env)(cfg)
    if isinstance(deltas, dict):
        for k, v in deltas.items():
            if v == "":
                merged_env.pop(k, None)
            else:
                merged_env[k] = v
    merged_env["PYTHONUNBUFFERED"] = "1"
    merged_env["PYTHONUTF8"] = "1"
    merged_env["PYTHONIOENCODING"] = "utf-8"
    merged_env["NO_COLOR"] = "1"
    merged_env.pop("TELA_PREVIEW_PROTO", None)
    _inject_media_tools_env(merged_env, os_mod=os_mod)
    return merged_env


def _disable_cli_preview(cmd: list[str]) -> list[str]:
    """Rewrites --preview <mode> to --preview off for captured subprocess calls."""
    out: list[str] = []
    i = 0
    n = len(cmd)
    while i < n:
        tok = cmd[i]
        if tok == "--preview" and i + 1 < n:
            out.extend(["--preview", "off"])
            i += 2
            continue
        if tok.startswith("--preview="):
            out.append("--preview=off")
            i += 1
            continue
        out.append(tok)
        i += 1
    return out


_PREVIEW_BLOCK_CHARS = frozenset("█▀▄░▓")


def _extract_tela_error_tail(stdout: str, stderr: str, returncode: int) -> str:
    """Extracts the actual tela error line while stripping ANSI codes and preview bars."""
    raw_txt = (stderr or "") + "\n" + (stdout or "")
    clean_txt = ANSI_RE.sub("", raw_txt).replace("\r", "\n")
    lines = [ln.strip() for ln in clean_txt.splitlines() if ln.strip()]
    for ln in reversed(lines):
        if "[tela:perf]" in ln:
            continue
        m = re.search(r"(?:^|\s)tela:\s*(.+)$", ln)
        if m:
            err = m.group(1).strip()
            return f"tela: {err}"[-320:]
    meaningful = [
        ln for ln in lines
        if sum(1 for c in ln if c in _PREVIEW_BLOCK_CHARS) * 2 <= len(ln)
    ]
    if meaningful:
        return " | ".join(meaningful[-3:])[-320:]
    return f"exit={returncode}"


def run_reframe_first_frame_completion(
    prep_info: dict[str, Any],
    cfg: dict[str, Any],
    doc: dict[str, Any],
    *,
    seed: int = 42,
    steps: int = 6,
    allow_skip_if_missing: bool = False,
    replace_ref_image: str = "",
    custom_first_frame_prompt: str = "",
    log_fn: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Runs H3-Image on rough_cut frame 0 (plus optional <Picture 2> replacement ref) and applies erase pixel-lock."""
    models_dir = str(cfg.get("models_dir") or "").strip()
    extra_roots = app_attr("_fallback_model_roots", _fallback_model_roots)(cfg, doc)
    gpu_cc = int(doc.get("gpu_cc") or 0)
    tela_ver = str(doc.get("tela_version") or "")
    scan = app_attr("scan_models_directory", scan_models_directory)(
        Path(models_dir) if models_dir else None,
        gpu_cc=gpu_cc,
        extra_roots=extra_roots,
        tela_version=tela_ver,
    )
    has_img_dit = bool(scan.get("has_h3_image_dit")) or any(
        str(d.get("role") or "").lower() == "image" for d in (scan.get("available_dit") or [])
    )
    if not has_img_dit:
        if allow_skip_if_missing:
            return {"skipped": True, "reason": "no_h3_image_dit", "first_frame_path": ""}
        raise RuntimeError("未检测到 H3-Image 首帧补全底座，请先在「模型管家」下载")

    mode = str(prep_info.get("mode") or "outpaint").strip().lower()
    work_dir = Path(str(prep_info["work_dir"]))
    tw = int(prep_info["target_width"])
    th = int(prep_info["target_height"])
    rough_f0 = Path(str(prep_info["rough_cut_f0_path"]))
    mask_f0 = Path(str(prep_info["aligned_mask_f0_path"]))
    source_f0 = Path(str(prep_info["source_f0_path"]))
    raw_out = work_dir / "picture_1_raw.png"
    final_out = work_dir / "picture_1.png"

    rep_raw = (replace_ref_image or str(prep_info.get("replace_ref_image") or "")).strip()
    staged_ref: Path | None = None
    if mode == "erase" and rep_raw and Path(rep_raw).is_file():
        rep_src = Path(rep_raw)
        with Image.open(rep_src) as rep_im:
            has_alpha = rep_im.mode in ("RGBA", "LA", "PA") or "transparency" in rep_im.info
            if has_alpha:
                rgba = rep_im.convert("RGBA")
                flat_bg = Image.new("RGB", rgba.size, (245, 245, 245))
                flat_bg.paste(rgba, mask=rgba.split()[3])
                staged_ref = work_dir / "replace_ref.png"
                flat_bg.save(staged_ref, format="PNG")
            else:
                rep_ext = rep_src.suffix.lower() or ".png"
                staged_ref = work_dir / f"replace_ref{rep_ext}"
                if rep_src.resolve() != staged_ref.resolve():
                    shutil.copy2(rep_src, staged_ref)

    scene_txt = str(prep_info.get("scene_desc") or "a continuous realistic live-action scene").strip()
    target_txt = str(prep_info.get("target_desc") or "").strip()
    custom_ff = (custom_first_frame_prompt or "").strip()
    ff_prompt = custom_ff if custom_ff else build_first_frame_edit_prompt(
        mode=mode,
        scene_description=scene_txt,
        target_description=target_txt,
        has_replace_ref=bool(staged_ref),
    )
    prompt_file = work_dir / "first_frame_prompt.txt"
    prompt_file.write_text(ff_prompt, encoding="utf-8", newline="\n")

    if mode == "erase" and source_f0.is_file() and mask_f0.is_file():
        h3_canvas_f0 = work_dir / "h3_edit_canvas_f0.png"
        build_h3_first_frame_canvas(source_f0, mask_f0, h3_canvas_f0)
        canvas_ref_p = h3_canvas_f0
    else:
        canvas_ref_p = rough_f0
    img_refs = [f"{canvas_ref_p}:match"] + ([str(staged_ref)] if staged_ref is not None else [])
    img_req = ImageGenReq(
        image_submode="standard",
        checkpoint="auto",
        lora="none",
        prompt=ff_prompt,
        keep_raw_prompt=True,
        ref_images=img_refs,
        aspect="custom",
        size=f"{tw}x{th}",
        steps=max(1, min(20, int(steps or 6))),
        cfg=1.0,
        seed=int(seed if seed >= 0 else 42),
    )
    plan = app_attr("compile_image_plan", compile_image_plan)(
        img_req,
        cfg,
        doc,
        out_path_str=str(raw_out),
        prompt_arg=f"@{prompt_file}",
        is_preview=False,
    )
    if plan.get("has_errors"):
        errs = [c.get("message") or "" for c in (plan.get("conflicts") or []) if c.get("severity") == "error"]
        raise RuntimeError("首帧补全参数错误：" + "；".join(errs[:2]))

    cmd = _disable_cli_preview(list(plan["cmd"]))
    tela_exe_p = Path(cmd[0]) if cmd else None
    merged_env = _build_reframe_tela_env(cfg, tela_exe=tela_exe_p)
    work_cwd = app_attr("tela_working_dir", tela_working_dir)(
        tela_exe=tela_exe_p,
        bin_dir=app_attr("BIN_DIR", BIN_DIR),
    )
    stage_fn = app_attr("_stage_tela_cmd_for_windows")
    if stage_fn is None:
        try:
            from studio.services.generation_runner import _stage_tela_cmd_for_windows as stage_fn
        except ImportError:
            stage_fn = None
    if stage_fn is not None:
        exec_cmd, staged_files = stage_fn(cmd)
    else:
        exec_cmd, staged_files = list(cmd), []
    t0 = time.monotonic()
    if log_fn:
        log_fn(f"正在调用 H3-Image 补全首帧 ({tw}x{th}) ...")
    try:
        proc = subprocess.run(
            exec_cmd,
            cwd=str(work_cwd),
            env=merged_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
            creationflags=no_window_flags(),
        )
    finally:
        for sf in staged_files:
            try:
                Path(sf).unlink(missing_ok=True)
            except OSError:
                pass
    if proc.returncode != 0 or not raw_out.is_file():
        tail = _extract_tela_error_tail(proc.stdout or "", proc.stderr or "", proc.returncode)
        raise RuntimeError(f"H3-Image 首帧补全失败：{tail}")

    elapsed = round(time.monotonic() - t0, 2)
    if mode == "erase" and source_f0.is_file():
        composite_first_frame_lock(
            raw_out,
            rough_f0,
            mask_f0,
            final_out,
            feather_px=12,
            source_f0_png=source_f0,
        )
    else:
        shutil.copy2(raw_out, final_out)

    out_dir = Path(app_attr("OUTPUT_DIR", OUTPUT_DIR))
    return {
        "skipped": False,
        "first_frame_path": str(final_out),
        "first_frame_url": outputs_url(final_out, out_dir),
        "elapsed_sec": elapsed,
        "checkpoint": str((plan.get("effective") or {}).get("checkpoint") or ""),
    }


def run_reframe_first_frame_service(req: ReframeFirstFrameReq) -> dict[str, Any]:
    """Prepares Reframe assets and generates an interactive H3-Image frame-0 preview."""
    tasks = app_attr("TASKS", None)
    if tasks is not None and getattr(tasks, "running", False):
        raise HTTPException(status_code=409, detail="当前有渲染任务正在占用显卡，请稍后再生成首帧预览")
    cfg = app_attr("load_config", load_config)()
    if not cfg.get("models_dir"):
        raise HTTPException(status_code=400, detail="请先配置模型目录")
    doc = app_attr("get_cached_doctor", get_cached_doctor)(cfg.get("models_dir", ""), max_age=8.0)

    prep_info = run_reframe_prepare_service(req)
    try:
        ff_res = run_reframe_first_frame_completion(
            prep_info,
            cfg,
            doc,
            seed=req.seed,
            steps=req.steps,
            allow_skip_if_missing=False,
            custom_first_frame_prompt=getattr(req, "first_frame_prompt", "") or "",
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {
        **prep_info,
        **ff_res,
    }


__all__ = [
    "run_reframe_first_frame_completion",
    "run_reframe_first_frame_service",
    "run_reframe_frame0_service",
    "run_reframe_prepare_service",
]
