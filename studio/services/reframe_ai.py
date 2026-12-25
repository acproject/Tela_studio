# -*- coding: utf-8 -*-
"""AI Vision auto-recognition & dual-stage prompt compiler for native Reframe Outpaint / Erase / Replace."""

from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import tempfile
from typing import Any

from fastapi import HTTPException
from PIL import Image, ImageDraw

from studio.compilers.media_grid import probe_media_file, seconds_to_h3_frames
from studio.core.config_store import load_config
from studio.core.context import app_attr
from studio.core.hardware_doctor import find_tool
from studio.h3_prompt_skill import resolve_h3_skill_route, validate_h3_prompt_output
from studio.schemas import ReframeAnalyzeReq, ReframePolishReq
from studio.services.comfy_llm import (
    _clean_model_output,
    _image_to_data_uri,
    _invoke_llm_chat,
    _llm_configured,
    _parse_llm_json,
)
from studio.services.local_ai_agent import normalize_llm_provider
from studio.services.reframe_prep import (
    FLAT_GREY_RGB,
    build_first_frame_edit_prompt,
    build_reframe_ref2va_prompt,
    compute_outpaint_placement,
    extract_source_frame0,
    rasterize_erase_regions_mask,
    resolve_reframe_target_size,
)
from studio.services.reframe_service import _normalize_regions_for_prep

_FORBIDDEN_FF_HEADERS: tuple[str, ...] = (
    "subject_definitions:",
    "integrated_multimodal_description:",
    "retention_analysis:",
    "detailed_description:",
    "overall_soundscape:",
    "non_diegetic_music:",
)

_FORBIDDEN_META_PHRASES: tuple[str, ...] = (
    "right half",
    "left half",
    "side-by-side",
    "side by side",
    "red-highlighted",
    "red highlighted",
    "red-shaded",
    "red shaded",
    "red overlay",
    "red mask",
    "red area",
    "red region",
    "cyan border",
    "cyan dashed",
    "analysis board",
)

_META_STRIP_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(p) for p in _FORBIDDEN_META_PHRASES) + r")\b",
    re.I,
)


def _has_meta_leak(text: str) -> bool:
    low = (text or "").lower()
    return any(p in low for p in _FORBIDDEN_META_PHRASES)


def _strip_meta_phrases(text: str) -> str:
    cleaned = _META_STRIP_RE.sub("", text or "")
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" ,;:-")
    return cleaned

_DEFAULT_SCENE_EN = "a continuous realistic live-action scene matching the original video"


def _draw_dashed_rect(
    draw: ImageDraw.ImageDraw,
    box: tuple[int, int, int, int],
    color: tuple[int, int, int],
    dash: int = 8,
    gap: int = 5,
    width: int = 2,
) -> None:
    x0, y0, x1, y1 = box
    for x in range(x0, x1, dash + gap):
        draw.line([(x, y0), (min(x + dash, x1), y0)], fill=color, width=width)
        draw.line([(x, y1), (min(x + dash, x1), y1)], fill=color, width=width)
    for y in range(y0, y1, dash + gap):
        draw.line([(x0, y), (x0, min(y + dash, y1))], fill=color, width=width)
        draw.line([(x1, y), (x1, min(y + dash, y1))], fill=color, width=width)


def _scale_regions_to_target(
    regions: list[dict[str, Any]],
    src_w: int,
    src_h: int,
    target_w: int,
    target_h: int,
) -> list[dict[str, Any]]:
    sx = target_w / float(max(1, src_w))
    sy = target_h / float(max(1, src_h))
    s_avg = (sx + sy) / 2.0
    out: list[dict[str, Any]] = []
    for raw in _normalize_regions_for_prep(regions):
        item = dict(raw)
        if "brush_size" in item and item["brush_size"] is not None:
            item["brush_size"] = max(2.0, float(item["brush_size"]) * s_avg)
        elif "radius" in item and item["radius"] is not None:
            item["radius"] = max(1.0, float(item["radius"]) * s_avg)
        if "points" in item and item["points"]:
            item["points"] = [
                [float(p[0]) * sx, float(p[1]) * sy]
                for p in item["points"]
                if isinstance(p, (list, tuple)) and len(p) >= 2
            ]
            if not item["points"]:
                continue
        elif all(k in item for k in ("x0", "y0", "x1", "y1")):
            item["x0"] = float(item["x0"]) * sx
            item["x1"] = float(item["x1"]) * sx
            item["y0"] = float(item["y0"]) * sy
            item["y1"] = float(item["y1"]) * sy
        elif all(k in item for k in ("x", "y", "w", "h")):
            item["x"] = float(item["x"]) * sx
            item["w"] = float(item["w"]) * sx
            item["y"] = float(item["y"]) * sy
            item["h"] = float(item["h"]) * sy
        else:
            continue
        out.append(item)
    return out


def _render_reframe_annotated_png(
    src_video: Path,
    mode: str,
    *,
    target_aspect: str = "16:9",
    mp: str = "0.98",
    size: str = "",
    anchor_x: float = 0.5,
    anchor_y: float = 0.5,
    zoom: float = 1.0,
    regions: list[dict[str, Any]] | None = None,
    work_dir: Path,
) -> Path:
    """Renders an annotated frame-0 PNG showing exact flat-grey outpaint borders or red-shaded erase mask."""
    ffmpeg_bin = app_attr("find_tool", find_tool)("ffmpeg")
    if not ffmpeg_bin:
        raise HTTPException(status_code=500, detail="未检测到 FFmpeg")
    meta = app_attr("probe_media_file", probe_media_file)(src_video)
    src_w = int(meta.get("width") or 0)
    src_h = int(meta.get("height") or 0)
    if src_w <= 0 or src_h <= 0:
        raise HTTPException(status_code=400, detail="无法读取源视频宽高")

    f0_png = work_dir / "source_f0.png"
    extract_source_frame0(ffmpeg_bin, src_video, f0_png)
    frame_im = Image.open(f0_png).convert("RGB")
    src_w, src_h = frame_im.size
    tw, th = resolve_reframe_target_size(mode, src_w, src_h, target_aspect, mp, size)
    out_png = work_dir / "annotated_reframe.png"

    if mode == "outpaint":
        placement = compute_outpaint_placement(
            src_w, src_h, tw, th, anchor_x=anchor_x, anchor_y=anchor_y, zoom=zoom
        )
        canvas = Image.new("RGB", (tw, th), FLAT_GREY_RGB)
        resized = frame_im.resize(
            (placement["inner_w"], placement["inner_h"]),
            Image.Resampling.LANCZOS,
        )
        ox, oy = placement["ox"], placement["oy"]
        canvas.paste(resized, (ox, oy))
        draw = ImageDraw.Draw(canvas)
        _draw_dashed_rect(
            draw,
            (ox, oy, min(tw - 1, ox + placement["inner_w"] - 1), min(th - 1, oy + placement["inner_h"] - 1)),
            (56, 189, 248),
        )
        if max(canvas.size) > 1024:
            canvas.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
        canvas.save(out_png)
        return out_png

    # Erase / Replace side-by-side: Left = original frame 0, Right = frame 0 with translucent red mask overlay.
    orig_resized = frame_im.resize((tw, th), Image.Resampling.LANCZOS)
    scaled_regs = _scale_regions_to_target(list(regions or []), src_w, src_h, tw, th)
    mask_l = (
        rasterize_erase_regions_mask(scaled_regs, tw, th, erase_pad_px=16)
        if scaled_regs
        else Image.new("L", (tw, th), 0)
    )
    right_rgba = orig_resized.convert("RGBA")
    red_ov = Image.new("RGBA", (tw, th), (239, 68, 68, 0))
    red_ov.putalpha(mask_l.point(lambda v: 130 if v >= 128 else 0))
    right_rgb = Image.alpha_composite(right_rgba, red_ov).convert("RGB")

    panel_scale = min(1.0, 500.0 / float(max(1, tw)), 640.0 / float(max(1, th)))
    pw = max(64, int(round(tw * panel_scale)))
    ph = max(64, int(round(th * panel_scale)))
    left_p = orig_resized.resize((pw, ph), Image.Resampling.LANCZOS)
    right_p = right_rgb.resize((pw, ph), Image.Resampling.LANCZOS)
    gap = 12
    board = Image.new("RGB", (pw * 2 + gap, ph), (24, 30, 42))
    board.paste(left_p, (0, 0))
    board.paste(right_p, (pw + gap, 0))
    board.save(out_png)
    return out_png


def _validate_and_guard_reframe_prompts(
    parsed: dict[str, Any],
    *,
    mode: str,
    has_picture_ref: bool,
    has_replace_ref: bool,
    eff_sec: float,
) -> tuple[str, str, str, str, str, dict[str, Any]]:
    scene_desc = " ".join(str(parsed.get("scene_desc") or "").split()).strip() or _DEFAULT_SCENE_EN
    target_desc = " ".join(str(parsed.get("target_desc") or "").split()).strip()
    if _has_meta_leak(target_desc):
        target_desc = _strip_meta_phrases(target_desc)
    summary_zh = " ".join(str(parsed.get("summary_zh") or "").split()).strip()

    ff_prompt = str(parsed.get("first_frame_prompt") or "").strip()
    ff_low = ff_prompt.lower()
    ff_invalid = (
        not ff_prompt
        or "<picture 1>" not in ff_low
        or (has_replace_ref and "<picture 2>" not in ff_low)
        or any(hdr in ff_low for hdr in _FORBIDDEN_FF_HEADERS)
        or _has_meta_leak(ff_prompt)
    )
    ff_repaired = False
    if ff_invalid:
        ff_prompt = build_first_frame_edit_prompt(
            mode=mode,
            scene_description=scene_desc,
            target_description=target_desc,
            has_replace_ref=has_replace_ref,
        )
        ff_repaired = True

    route = resolve_h3_skill_route(mode="video_multiref")
    vid_prompt = str(parsed.get("video_prompt") or "").strip()
    val = validate_h3_prompt_output(vid_prompt, route=route, eff_sec=eff_sec, req_beats=1)
    vid_low = vid_prompt.lower()
    tag_errors: list[str] = []
    if "<video 1>" not in vid_low:
        tag_errors.append("Missing required <Video 1> reference tag.")
    if (has_picture_ref or has_replace_ref) and "<picture 1>" not in vid_low:
        tag_errors.append("Missing required <Picture 1> reference tag.")
    if has_picture_ref and has_replace_ref and "<picture 2>" not in vid_low:
        tag_errors.append("Missing required <Picture 2> reference tag.")
    if _has_meta_leak(vid_prompt):
        tag_errors.append("Forbidden analysis-board meta phrase leaked into video prompt.")

    if not val.get("ok") or tag_errors:
        vid_prompt = build_reframe_ref2va_prompt(
            mode=mode,
            scene_description=scene_desc,
            target_description=target_desc,
            has_picture_ref=has_picture_ref,
            has_replace_ref=has_replace_ref,
        )
        repaired_val = validate_h3_prompt_output(vid_prompt, route=route, eff_sec=eff_sec, req_beats=1)
        val = {
            **repaired_val,
            "retried": True,
            "repaired": True,
            "first_frame_repaired": ff_repaired,
        }
    else:
        val = {**val, "repaired": False, "first_frame_repaired": ff_repaired}

    return scene_desc, target_desc, ff_prompt, vid_prompt, summary_zh, val


def _build_reframe_system_prompt(
    *,
    mode: str,
    has_picture_ref: bool,
    has_replace_ref: bool,
    is_polish: bool,
) -> str:
    no_meta_rule = (
        "CRITICAL ANTI-LEAK RULE: NEVER mention 'left half', 'right half', 'side-by-side', 'red', "
        "'red-highlighted', 'red overlay', 'red mask', 'cyan', or 'analysis board' anywhere in scene_desc, "
        "target_desc, first_frame_prompt, or video_prompt. Those colors and split layouts exist ONLY in your preview image."
    )
    if mode == "outpaint":
        task_rule = (
            "Task: ASPECT-RATIO OUTPAINTING. The flat neutral grey RGB(128,128,128) borders around the original "
            "frame must be seamlessly extended. Describe the exact camera lighting, white balance, spotlight tint, "
            "architecture, floor, and background textures continuing smoothly across those borders. "
            "Do NOT warm, orange-shift, brighten, or re-grade the original scene. "
            + no_meta_rule
        )
        pic_contract = (
            "In video_prompt: <Picture 1> is the completed opening keyframe anchor; <Video 1> is the rough-cut guide video."
            if has_picture_ref
            else "In video_prompt: <Video 1> is the rough-cut guide video (no <Picture 1> anchor)."
        )
    elif has_replace_ref:
        task_rule = (
            "Task: LOCAL OBJECT/REGION REPLACEMENT USING A REFERENCE IMAGE. "
            "Analyze the replacement subject's concrete physical traits (shape, material, color, finish, visible text/logo) "
            "and describe ONE finished photorealistic still image (MiniMax-H3-Image-PE principles) where ALL original objects, "
            "trees, foliage, clutter, and background inside <Picture 1>'s solid flat neutral grey RGB(128,128,128) masked region "
            "have been COMPLETELY removed and replaced with natural in-scene integration of the subject(s) from <Picture 2>. "
            "Ignore any white, transparent, or grey-white checkerboard studio background in <Picture 2>. "
            "If <Picture 2> depicts a multi-item lineup or collage, place a natural count with varied poses, realistic scale, "
            "depth, ambient lighting, contact shadows, atmospheric depth of field, and natural film grain instead of copy-pasting "
            "an identical row into every patch. Use positive wording; do NOT write anti-object instructions like 'do not redraw any object'. "
            + no_meta_rule
        )
        pic_contract = (
            "In first_frame_prompt: <Picture 1> is ONE single full-frame canvas whose editable region is solid flat neutral grey RGB(128,128,128); "
            "<Picture 2> is the replacement reference image. "
            "In video_prompt: <Picture 1> is the completed fused opening keyframe, <Picture 2> is the replacement reference image, "
            "<Video 1> is the rough-cut guide video, <Subject 1> is the replacement item from <Picture 2>, <Subject 2> is the untouched original scene."
            if has_picture_ref
            else "In first_frame_prompt: <Picture 1> is ONE single full-frame canvas whose editable region is solid flat neutral grey RGB(128,128,128); "
            "<Picture 2> is the replacement reference image. "
            "In video_prompt: <Picture 1> is the replacement reference image, <Video 1> is the rough-cut guide video, "
            "<Subject 1> is the replacement item from <Picture 1>, <Subject 2> is the untouched original scene."
        )
    else:
        task_rule = (
            "Task: PURE OBJECT ERASE & BACKGROUND RESCUE. "
            "Use the preview overlay ONLY to see WHERE to edit and infer the clean background that belongs BEHIND it "
            "(wall texture, floor tiles, empty seats, railings, foliage, bokeh); in your output prompts refer strictly to "
            "<Picture 1>'s solid flat neutral grey masked region (never mentioning red). "
            "CRITICAL: NEVER name or describe the removed person, clutter, or unwanted object inside target_desc, "
            "first_frame_prompt, or video_prompt — describe ONLY the clean unoccupied background that replaces it. "
            + no_meta_rule
        )
        pic_contract = (
            "In video_prompt: <Picture 1> is the clean completed opening keyframe anchor; <Video 1> is the rough-cut guide video."
            if has_picture_ref
            else "In video_prompt: <Video 1> is the rough-cut guide video (no <Picture 1> anchor)."
        )

    role_line = (
        "You translate and expand the user's Chinese or English ReFrame instructions into TWO strictly formatted English prompts."
        if is_polish
        else "You analyze ReFrame editing images and auto-fill TWO strictly formatted English prompts plus concise field descriptions."
    )
    return (
        f"{role_line}\n"
        f"{task_rule}\n"
        f"{pic_contract}\n"
        "Return STRICT JSON ONLY (no markdown fences, no commentary) with exact keys:\n"
        '- "scene_desc": concise English phrase describing overall camera view, environment, lighting, and color tone.\n'
        '- "target_desc": concise English phrase describing ONLY what fills the extended border / erased background / replacement spot.\n'
        '- "first_frame_prompt": ONE plain-text English paragraph for H3-Image still editing (MUST cite <Picture 1>'
        + (" and <Picture 2>" if has_replace_ref else "")
        + "; MUST NOT include any video section header like subject_definitions:, summary:, retention_analysis:, detailed_description:, overall_soundscape:, or non_diegetic_music:).\n"
        '- "video_prompt": complete MiniMax-H3 Ref2VA English prompt using these EXACT lowercase section headers in order, each on its own line:\n'
        "  subject_definitions:\n  summary:\n  retention_analysis:\n  detailed_description:\n  overall_soundscape:\n  non_diegetic_music:\n"
        "  Keep positive visual wording suitable for CFG=1.0 and preserve original audio timing.\n"
        '- "summary_zh": one concise Chinese summary sentence (under 40 chars) explaining what was detected/compiled.'
    )


def _resolve_llm_model_and_cfg() -> tuple[dict[str, Any], str]:
    cfg = app_attr("load_config", load_config)()
    if not app_attr("_llm_configured", _llm_configured)(cfg):
        raise HTTPException(
            status_code=400,
            detail="尚未配置大模型接口，请先到右上角『设置』填写支持看图的模型。",
        )
    is_local_agent = normalize_llm_provider(cfg.get("llm_provider")) == "local_agent"
    model_name = (
        (cfg.get("llm_local_agent_model") if is_local_agent else cfg.get("llm_model")) or ""
    ).strip()
    if not is_local_agent and not model_name:
        raise HTTPException(status_code=400, detail="请先在『设置』填写模型名称。")
    return cfg, model_name


def _exec_reframe_llm(
    *,
    mode: str,
    canvas_path: str,
    replace_ref_image: str,
    target_aspect: str,
    mp: str,
    size: str,
    anchor_x: float,
    anchor_y: float,
    zoom: float,
    regions: list[dict[str, Any]],
    scene_desc: str,
    target_desc: str,
    user_note: str,
    seconds: float,
    has_picture_ref: bool,
    is_polish: bool,
) -> dict[str, Any]:
    cfg, model_name = _resolve_llm_model_and_cfg()
    m = (mode or "outpaint").strip().lower()
    if m not in ("outpaint", "erase"):
        raise HTTPException(status_code=400, detail="不支持的 Reframe 模式")

    src_p = Path(canvas_path.strip()) if (canvas_path or "").strip() else None
    rep_p = Path(replace_ref_image.strip()) if (replace_ref_image or "").strip() else None
    if replace_ref_image.strip() and (rep_p is None or not rep_p.is_file()):
        raise HTTPException(status_code=404, detail="找不到替换参考图文件")
    has_replace = bool(m == "erase" and rep_p is not None and rep_p.is_file())

    if not is_polish and (src_p is None or not src_p.is_file()):
        raise HTTPException(status_code=400, detail="请先上传原视频底板")
    if is_polish and not any(
        s.strip() for s in (scene_desc, target_desc, user_note, canvas_path, replace_ref_image)
    ):
        raise HTTPException(status_code=400, detail="请先填写场景/替换描述，或上传原视频底板")

    eff_sec = seconds_to_h3_frames(max(1.0, float(seconds or 5.0))) / 24.0
    sys_prompt = _build_reframe_system_prompt(
        mode=m,
        has_picture_ref=bool(has_picture_ref),
        has_replace_ref=has_replace,
        is_polish=is_polish,
    )

    text_lines = [f"Mode: {m}"]
    if scene_desc.strip():
        text_lines.append(f"Current scene_desc: {scene_desc.strip()}")
    if target_desc.strip():
        text_lines.append(f"Current target_desc: {target_desc.strip()}")
    if user_note.strip():
        text_lines.append(f"User instructions: {user_note.strip()}")
    if m == "outpaint":
        text_lines.append(f"Target aspect: {target_aspect or '16:9'}, anchor=({anchor_x:.2f},{anchor_y:.2f}), zoom={zoom:.2f}")
    text_lines.append("Return strict JSON matching the requested schema.")
    text_block = "\n".join(text_lines)

    img_uri_fn = app_attr("_image_to_data_uri", _image_to_data_uri)
    invoke_fn = app_attr("_invoke_llm_chat", _invoke_llm_chat)
    tmp_dir = Path(tempfile.mkdtemp(prefix="tela_rf_ai_"))
    try:
        user_content: list[dict[str, Any]] = [{"type": "text", "text": text_block}]
        has_images = False
        if src_p is not None and src_p.is_file():
            ann_png = _render_reframe_annotated_png(
                src_p,
                m,
                target_aspect=target_aspect,
                mp=mp,
                size=size,
                anchor_x=anchor_x,
                anchor_y=anchor_y,
                zoom=zoom,
                regions=regions,
                work_dir=tmp_dir,
            )
            label = (
                "Analysis preview ONLY (source frame on flat grey outpaint canvas with cyan guide border; NEVER mention 'cyan' in your output):"
                if m == "outpaint"
                else "Analysis preview ONLY (LEFT = untouched original frame; RIGHT = translucent red overlay showing the exact target area to edit). "
                "NEVER mention 'left half', 'right half', 'side-by-side', or 'red' in your output; downstream <Picture 1> is ONE single full-frame image whose editable region is filled with solid flat neutral grey RGB(128,128,128):"
            )
            user_content.append({"type": "text", "text": label})
            user_content.append({"type": "image_url", "image_url": {"url": img_uri_fn(ann_png, max_side=1024)}})
            has_images = True
        if has_replace and rep_p is not None:
            user_content.append({"type": "text", "text": "Replacement subject image (passed downstream as <Picture 2> to H3-Image; ignore any white/transparent/checkerboard backdrop):"})
            user_content.append({"type": "image_url", "image_url": {"url": img_uri_fn(rep_p, max_side=768)}})
            has_images = True

        try:
            raw_text, used_model = invoke_fn(
                cfg,
                messages=[
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": user_content if has_images else text_block},
                ],
                model_name=model_name,
                temperature=0.25,
                max_tokens=2600,
                timeout=90,
                use_vision_error=has_images,
                timeout_detail="ReFrame AI 识别超时（90秒），请重试。",
            )
        except HTTPException:
            if is_polish and has_images and (scene_desc.strip() or target_desc.strip() or user_note.strip()):
                raw_text, used_model = invoke_fn(
                    cfg,
                    messages=[
                        {"role": "system", "content": sys_prompt},
                        {"role": "user", "content": text_block},
                    ],
                    model_name=model_name,
                    temperature=0.25,
                    max_tokens=2600,
                    timeout=90,
                    use_vision_error=False,
                    timeout_detail="ReFrame AI 扩写超时（90秒），请重试。",
                )
            else:
                raise
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    cleaned = _clean_model_output(raw_text)
    if not cleaned:
        raise HTTPException(status_code=502, detail="模型返回了空内容，请重试。")
    try:
        parsed = _parse_llm_json(cleaned)
    except (ValueError, json.JSONDecodeError, TypeError) as exc:
        raise HTTPException(status_code=502, detail="模型返回内容不是有效 JSON，请重试或更换视觉模型。") from exc

    sc_out, tg_out, ff_out, vid_out, sum_zh, val = _validate_and_guard_reframe_prompts(
        parsed,
        mode=m,
        has_picture_ref=bool(has_picture_ref),
        has_replace_ref=has_replace,
        eff_sec=eff_sec,
    )
    return {
        "ok": True,
        "model": used_model,
        "scene_desc": sc_out,
        "target_desc": tg_out,
        "first_frame_prompt": ff_out,
        "video_prompt": vid_out,
        "summary_zh": sum_zh,
        "h3_validation": val,
        "has_replace_ref": has_replace,
    }


def run_reframe_ai_analyze(req: ReframeAnalyzeReq) -> dict[str, Any]:
    """Vision auto-recognition for ReFrame Outpaint / Erase / Replace-with-Image."""
    return _exec_reframe_llm(
        mode=req.mode,
        canvas_path=req.canvas_path,
        replace_ref_image=req.replace_ref_image,
        target_aspect=req.target_aspect,
        mp=req.mp,
        size=req.size,
        anchor_x=req.anchor_x,
        anchor_y=req.anchor_y,
        zoom=req.zoom,
        regions=req.regions,
        scene_desc="",
        target_desc="",
        user_note=req.user_note,
        seconds=req.seconds,
        has_picture_ref=req.has_picture_ref,
        is_polish=False,
    )


def run_reframe_ai_polish(req: ReframePolishReq) -> dict[str, Any]:
    """Translates/expands user notes (Chinese or English) into compliant H3-Image + Ref2VA dual prompts."""
    return _exec_reframe_llm(
        mode=req.mode,
        canvas_path=req.canvas_path,
        replace_ref_image=req.replace_ref_image,
        target_aspect=req.target_aspect,
        mp=req.mp,
        size=req.size,
        anchor_x=req.anchor_x,
        anchor_y=req.anchor_y,
        zoom=req.zoom,
        regions=req.regions,
        scene_desc=req.scene_desc,
        target_desc=req.target_desc,
        user_note=req.user_note,
        seconds=req.seconds,
        has_picture_ref=req.has_picture_ref,
        is_polish=True,
    )


__all__ = [
    "_render_reframe_annotated_png",
    "_validate_and_guard_reframe_prompts",
    "run_reframe_ai_analyze",
    "run_reframe_ai_polish",
]
