# -*- coding: utf-8 -*-
"""Clean-room FFmpeg + Pillow preprocessing for Tela Studio native Reframe / Outpaint & Erase.

Zero PyTorch / ComfyUI dependency. All geometry, temporal mask alignment, flat-grey
compositing, first-frame pixel lock, and Ref2VA 6-section prompt builders are authored
clean-room from mathematical and MiniMax-H3 tensor grid specifications:
  - Spatial grid alignment: 32x32 pixels
  - Frame count grid: 17k + 5 (24 fps)
  - Temporal latent grouping: 1 + 4 + 4 + ... (frame 0 isolated, then groups of 4)
  - Flat grey fill value for editable/empty regions: RGB(128, 128, 128)
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
import shutil
import subprocess
from typing import Any, Sequence

from PIL import Image, ImageChops, ImageDraw, ImageFilter

FLAT_GREY_RGB: tuple[int, int, int] = (128, 128, 128)
FLAT_GREY_HEX: str = "0x808080"
H3_SPATIAL_BLOCK: int = 32
DEFAULT_FPS: int = 24
DEFAULT_GUIDE_WIDTH: int = 768
PIKA_6STEP_KNOTS: str = "1.0,0.972973,0.923077,0.8,0.571429,0.333333,0.0"

REFRAME_ASPECT_SIZES: dict[str, str] = {
    "16:9": "1312x736",
    "9:16": "736x1312",
    "1:1": "992x992",
    "21:9": "1504x640",
    "4:3": "1152x864",
    "3:4": "864x1152",
}


def _round_even(val: float, minimum: int = 2) -> int:
    n = int(round(val / 2.0)) * 2
    return max(minimum, n)


def _align32_nearest(val: float, minimum: int = 32) -> int:
    return max(minimum, int(round(val / float(H3_SPATIAL_BLOCK))) * H3_SPATIAL_BLOCK)


def _find_media_binary(name: str) -> str:
    if os.name != "nt":
        # find_tool validates the binary runs and prefers distro builds over
        # broken /usr/local/bin or editor-bundled stripped PATH entries.
        from studio.core.hardware_doctor import find_tool

        validated = find_tool(name)
        if validated:
            return validated
    found = shutil.which(name)
    if found:
        return found
    if os.name == "nt":
        candidates = (
            Path(r"C:\AIGC\ComfyUI_windows_portable\ffmpeg\bin") / f"{name}.exe",
            Path(r"C:\AIGC\ffmpeg-8.0.1-full_build-shared\bin") / f"{name}.exe",
        )
        for cand in candidates:
            if cand.is_file():
                return str(cand)
    raise FileNotFoundError(f"Required media binary not found: {name}")


def _subprocess_flags() -> int:
    return subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def probe_video_stream(video_path: Path, ffprobe_bin: str | None = None) -> dict[str, Any]:
    """Probes dimensions, frame count, fps, duration, and audio presence via ffprobe."""
    ffprobe = ffprobe_bin or _find_media_binary("ffprobe")
    proc = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(video_path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
        creationflags=_subprocess_flags(),
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed for {video_path}: {proc.stderr.strip()}")
    data = json.loads(proc.stdout or "{}")
    info: dict[str, Any] = {
        "width": 0,
        "height": 0,
        "fps": 24.0,
        "nb_frames": 0,
        "duration": 0.0,
        "has_audio": False,
        "audio_codec": "",
        "audio_sample_rate": 0,
        "audio_channels": 0,
    }
    for st in data.get("streams") or []:
        ctype = st.get("codec_type")
        if ctype == "video" and info["width"] == 0:
            vw = int(st.get("width") or 0)
            vh = int(st.get("height") or 0)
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
            info["width"] = vw
            info["height"] = vh
            try:
                info["nb_frames"] = int(st.get("nb_frames") or 0)
            except (TypeError, ValueError):
                info["nb_frames"] = 0
            r_fps = str(st.get("r_frame_rate") or "24/1")
            if "/" in r_fps:
                num, den = r_fps.split("/", 1)
                try:
                    fden = float(den)
                    if fden > 0:
                        info["fps"] = float(num) / fden
                except ValueError:
                    pass
        elif ctype == "audio" and not info["has_audio"]:
            info["has_audio"] = True
            info["audio_codec"] = str(st.get("codec_name") or "")
            try:
                info["audio_sample_rate"] = int(st.get("sample_rate") or 0)
            except (TypeError, ValueError):
                info["audio_sample_rate"] = 0
            try:
                info["audio_channels"] = int(st.get("channels") or 0)
            except (TypeError, ValueError):
                info["audio_channels"] = 0
    dur = (data.get("format") or {}).get("duration")
    if dur:
        try:
            info["duration"] = float(dur)
        except ValueError:
            pass
    if info["nb_frames"] <= 0 and info["duration"] > 0 and info["fps"] > 0:
        info["nb_frames"] = int(round(info["duration"] * info["fps"]))
    return info


def align_h3_frames(nb_frames: int, *, mode: str = "floor") -> int:
    """Aligns frame count onto MiniMax-H3's ``17k + 5`` temporal grid (minimum 5)."""
    n = max(5, int(nb_frames or 5))
    rem = (n - 5) / 17.0
    if mode == "ceil":
        k = max(0, int(math.ceil(rem)))
    elif mode == "nearest":
        k = max(0, int(round(rem)))
    else:
        k = max(0, int(math.floor(rem)))
    return 17 * k + 5


def build_h3_temporal_groups(num_frames: int) -> list[tuple[int, int]]:
    """Returns MiniMax-H3 ``1 + 4 + 4 + ...`` temporal latent group intervals ``[start, end)``."""
    n = int(num_frames)
    if n <= 0:
        raise ValueError(f"num_frames must be positive, got {num_frames}")
    groups: list[tuple[int, int]] = [(0, 1)]
    idx = 1
    while idx < n:
        end = min(n, idx + 4)
        groups.append((idx, end))
        idx = end
    return groups


def align_mask_grid_h3(
    per_frame_masks: Sequence[bytes | bytearray],
    width: int,
    height: int,
    *,
    threshold: int = 1,
) -> list[bytes]:
    """Aligns per-frame binary masks to H3 ``32x32`` spatial cells x ``1+4+4...`` temporal groups.

    Within each temporal group ``[g_start, g_end)`` and each ``32x32`` spatial cell,
    if ANY pixel across ANY frame in the group is ``>= threshold``, the entire cell
    is set to ``255`` for every frame in that group; otherwise ``0``.
    """
    if width <= 0 or height <= 0:
        raise ValueError(f"Invalid mask dimensions: {width}x{height}")
    if width % H3_SPATIAL_BLOCK != 0 or height % H3_SPATIAL_BLOCK != 0:
        raise ValueError(
            f"Mask dimensions must be multiples of {H3_SPATIAL_BLOCK}, got {width}x{height}"
        )
    num_frames = len(per_frame_masks)
    if num_frames == 0:
        return []
    expected_len = width * height
    for i, buf in enumerate(per_frame_masks):
        if len(buf) != expected_len:
            raise ValueError(
                f"Frame {i} mask length mismatch: expected {expected_len}, got {len(buf)}"
            )

    cells_x = width // H3_SPATIAL_BLOCK
    cells_y = height // H3_SPATIAL_BLOCK
    white_row = b"\xff" * H3_SPATIAL_BLOCK
    black_row = b"\x00" * H3_SPATIAL_BLOCK
    thresh = max(1, int(threshold))

    groups = build_h3_temporal_groups(num_frames)
    out: list[bytes] = [b""] * num_frames

    for g_start, g_end in groups:
        # Compute cell occupancy across all frames in this temporal group.
        active = [[False] * cells_x for _ in range(cells_y)]
        for fi in range(g_start, g_end):
            buf = per_frame_masks[fi]
            for cy in range(cells_y):
                row_active = active[cy]
                y0 = cy * H3_SPATIAL_BLOCK
                y1 = y0 + H3_SPATIAL_BLOCK
                for cx in range(cells_x):
                    if row_active[cx]:
                        continue
                    x0 = cx * H3_SPATIAL_BLOCK
                    x1 = x0 + H3_SPATIAL_BLOCK
                    hit = False
                    for y in range(y0, y1):
                        base = y * width
                        row_slice = buf[base + x0 : base + x1]
                        if max(row_slice) >= thresh:
                            hit = True
                            break
                    if hit:
                        row_active[cx] = True

        # Materialize one aligned frame buffer shared by every frame in the group.
        frame_buf = bytearray(expected_len)
        for cy in range(cells_y):
            row_active = active[cy]
            y0 = cy * H3_SPATIAL_BLOCK
            y1 = y0 + H3_SPATIAL_BLOCK
            packed_row = b"".join(white_row if row_active[cx] else black_row for cx in range(cells_x))
            for y in range(y0, y1):
                base = y * width
                frame_buf[base : base + width] = packed_row
        immutable = bytes(frame_buf)
        for fi in range(g_start, g_end):
            out[fi] = immutable

    return out


def align_single_mask_spatial_32(mask_img: Image.Image, *, threshold: int = 1) -> Image.Image:
    """Fast 32x32 spatial-cell alignment for a single 2D grayscale mask image."""
    gray = mask_img.convert("L")
    w, h = gray.size
    if w % H3_SPATIAL_BLOCK != 0 or h % H3_SPATIAL_BLOCK != 0:
        raise ValueError(f"Mask image must be divisible by {H3_SPATIAL_BLOCK}, got {w}x{h}")
    raw = gray.tobytes()
    aligned = align_mask_grid_h3([raw], w, h, threshold=threshold)[0]
    return Image.frombytes("L", (w, h), aligned)


def blockify_erase_regions(
    regions: Sequence[dict[str, Any]],
    width: int,
    height: int,
    *,
    pad_px: int = 16,
    snap_32: bool = True,
) -> list[tuple[int, int, int, int]]:
    """Converts boxes or freehand brush strokes into clean axis-aligned rectangles.

    Blockifying prevents human/object silhouettes from leaking into the flat-grey
    fill and prompting the diffusion model to redraw the erased subject's outline.
    """
    if width <= 0 or height <= 0:
        raise ValueError(f"Invalid canvas dimensions: {width}x{height}")
    rects: list[tuple[int, int, int, int]] = []
    base_pad = max(0, int(pad_px))

    for reg in regions:
        if not isinstance(reg, dict):
            continue
        extra_r = 0
        if "brush_size" in reg and reg["brush_size"] is not None:
            extra_r = max(extra_r, int(math.ceil(float(reg["brush_size"]) / 2.0)))
        elif "radius" in reg and reg["radius"] is not None:
            extra_r = max(extra_r, int(math.ceil(float(reg["radius"]))))
        pad = base_pad + extra_r

        if "points" in reg and reg["points"]:
            xs = [float(pt[0]) for pt in reg["points"]]
            ys = [float(pt[1]) for pt in reg["points"]]
            x0, x1 = min(xs), max(xs)
            y0, y1 = min(ys), max(ys)
        elif all(k in reg for k in ("x0", "y0", "x1", "y1")):
            x0 = float(min(reg["x0"], reg["x1"]))
            x1 = float(max(reg["x0"], reg["x1"]))
            y0 = float(min(reg["y0"], reg["y1"]))
            y1 = float(max(reg["y0"], reg["y1"]))
        elif all(k in reg for k in ("x", "y", "w", "h")):
            x0 = float(reg["x"])
            y0 = float(reg["y"])
            x1 = x0 + float(reg["w"])
            y1 = y0 + float(reg["h"])
        else:
            raise ValueError(f"Unsupported erase region format: {reg!r}")

        rx0 = max(0, int(math.floor(x0 - pad)))
        ry0 = max(0, int(math.floor(y0 - pad)))
        rx1 = min(width, int(math.ceil(x1 + pad)))
        ry1 = min(height, int(math.ceil(y1 + pad)))

        if snap_32:
            rx0 = (rx0 // H3_SPATIAL_BLOCK) * H3_SPATIAL_BLOCK
            ry0 = (ry0 // H3_SPATIAL_BLOCK) * H3_SPATIAL_BLOCK
            rx1 = min(width, int(math.ceil(rx1 / float(H3_SPATIAL_BLOCK))) * H3_SPATIAL_BLOCK)
            ry1 = min(height, int(math.ceil(ry1 / float(H3_SPATIAL_BLOCK))) * H3_SPATIAL_BLOCK)

        if rx1 > rx0 and ry1 > ry0:
            rects.append((rx0, ry0, rx1, ry1))
    return rects


def compute_outpaint_placement(
    src_w: int,
    src_h: int,
    target_w: int,
    target_h: int,
    *,
    anchor_x: float = 0.5,
    anchor_y: float = 0.5,
    zoom: float = 1.0,
) -> dict[str, Any]:
    """Computes source scale and placement inside a 32px-aligned outpaint canvas."""
    if src_w <= 0 or src_h <= 0:
        raise ValueError(f"Invalid source size: {src_w}x{src_h}")
    if target_w <= 0 or target_h <= 0 or target_w % H3_SPATIAL_BLOCK != 0 or target_h % H3_SPATIAL_BLOCK != 0:
        raise ValueError(f"Target size must be positive multiples of {H3_SPATIAL_BLOCK}: {target_w}x{target_h}")

    z = max(0.2, min(1.0, float(zoom)))
    ax = max(0.0, min(1.0, float(anchor_x)))
    ay = max(0.0, min(1.0, float(anchor_y)))

    fit_scale = min(target_w / float(src_w), target_h / float(src_h)) * z
    inner_w = min(target_w, _round_even(src_w * fit_scale))
    inner_h = min(target_h, _round_even(src_h * fit_scale))

    max_ox = max(0, target_w - inner_w)
    max_oy = max(0, target_h - inner_h)
    ox = _round_even(max_ox * ax, minimum=0) if max_ox > 0 else 0
    oy = _round_even(max_oy * ay, minimum=0) if max_oy > 0 else 0
    ox = min(ox, max_ox)
    oy = min(oy, max_oy)

    return {
        "src_w": int(src_w),
        "src_h": int(src_h),
        "target_w": int(target_w),
        "target_h": int(target_h),
        "inner_w": int(inner_w),
        "inner_h": int(inner_h),
        "ox": int(ox),
        "oy": int(oy),
        "pad_left": int(ox),
        "pad_top": int(oy),
        "pad_right": int(target_w - (ox + inner_w)),
        "pad_bottom": int(target_h - (oy + inner_h)),
    }


def _make_outpaint_alpha_mask(
    target_w: int,
    target_h: int,
    ox: int,
    oy: int,
    inner_w: int,
    inner_h: int,
    edge_feather_px: int,
) -> Image.Image:
    """Returns an ``L`` alpha mask (255 = keep original video, 0 = flat grey fill) with subtle edge fade."""
    mask = Image.new("L", (target_w, target_h), 0)
    draw = ImageDraw.Draw(mask)
    draw.rectangle([ox, oy, ox + inner_w - 1, oy + inner_h - 1], fill=255)
    fpx = max(0, int(edge_feather_px))
    if fpx > 0:
        # Feather strictly inside the borders that actually touch grey outpaint padding.
        x0 = ox + fpx if ox > 0 else ox
        y0 = oy + fpx if oy > 0 else oy
        x1 = ox + inner_w - 1 - fpx if (ox + inner_w) < target_w else ox + inner_w - 1
        y1 = oy + inner_h - 1 - fpx if (oy + inner_h) < target_h else oy + inner_h - 1
        if x1 > x0 and y1 > y0:
            inner = Image.new("L", (target_w, target_h), 0)
            ImageDraw.Draw(inner).rectangle([x0, y0, x1, y1], fill=255)
            blurred = inner.filter(ImageFilter.GaussianBlur(radius=max(1.0, fpx / 2.0)))
            mask = ImageChops.multiply(mask, blurred)
    return mask


def _make_erase_grey_overlay_rgba(
    width: int,
    height: int,
    rects: Sequence[tuple[int, int, int, int]],
    edge_feather_px: int,
) -> Image.Image:
    """Returns an RGBA overlay with flat grey RGB(128,128,128) strictly inside ``rects``.

    Any edge feathering is applied strictly INWARD so ``alpha == 0`` is guaranteed for
    every pixel outside ``rects`` and no flat-grey tint ever leaks into protected
    ``aligned_mask == 0`` cells.
    """
    box_mask = Image.new("L", (width, height), 0)
    box_draw = ImageDraw.Draw(box_mask)
    for rx0, ry0, rx1, ry1 in rects:
        box_draw.rectangle([rx0, ry0, rx1 - 1, ry1 - 1], fill=255)

    fpx = max(0, int(edge_feather_px))
    if fpx > 0:
        inner_mask = Image.new("L", (width, height), 0)
        inner_draw = ImageDraw.Draw(inner_mask)
        for rx0, ry0, rx1, ry1 in rects:
            # Inset only edges that do NOT touch the canvas border.
            ix0 = rx0 + fpx if rx0 > 0 else rx0
            iy0 = ry0 + fpx if ry0 > 0 else ry0
            ix1 = rx1 - fpx if rx1 < width else rx1
            iy1 = ry1 - fpx if ry1 < height else ry1
            if ix1 > ix0 and iy1 > iy0:
                inner_draw.rectangle([ix0, iy0, ix1 - 1, iy1 - 1], fill=255)
        blurred = inner_mask.filter(ImageFilter.GaussianBlur(radius=max(1.0, fpx / 2.0)))
        alpha = ImageChops.multiply(box_mask, blurred)
    else:
        alpha = box_mask

    overlay = Image.new("RGBA", (width, height), (*FLAT_GREY_RGB, 0))
    overlay.putalpha(alpha)
    return overlay


def _dilate_binary_mask_l(mask_img: Image.Image, radius_px: int) -> Image.Image:
    """Expands white (255) pixels outward by ``radius_px`` (Chebyshev norm, no wrap-around)."""
    binary = mask_img.convert("L").point(lambda v: 255 if v >= 128 else 0)
    rem = max(0, int(radius_px))
    while rem > 0:
        step = min(4, rem)
        binary = binary.filter(ImageFilter.MaxFilter(size=step * 2 + 1))
        rem -= step
    return binary


def _draw_polyline_on_mask(
    draw: ImageDraw.ImageDraw,
    points: Sequence[Sequence[float]],
    diameter_px: float,
    fill: int,
) -> None:
    """Draws a round-capped polyline (or single dot) onto a grayscale ``L`` mask."""
    pts: list[tuple[float, float]] = []
    for raw_pt in points:
        if isinstance(raw_pt, (list, tuple)) and len(raw_pt) >= 2:
            pts.append((float(raw_pt[0]), float(raw_pt[1])))
    if not pts:
        return
    diam = max(2.0, float(diameter_px))
    r = diam / 2.0
    if len(pts) >= 2:
        draw.line(pts, fill=fill, width=max(1, int(round(diam))), joint="curve")
    for x, y in pts:
        draw.ellipse([x - r, y - r, x + r, y + r], fill=fill)


def _make_erase_grey_overlay_from_mask(mask_l: Image.Image, edge_feather_px: int = 0) -> Image.Image:
    """Returns RGBA flat grey RGB(128,128,128) strictly inside ``mask_l >= 128``."""
    box_mask = mask_l.convert("L").point(lambda v: 255 if v >= 128 else 0)
    fpx = max(0, int(edge_feather_px))
    if fpx > 0:
        eroded = box_mask
        rem = fpx
        while rem > 0:
            step = min(4, rem)
            eroded = eroded.filter(ImageFilter.MinFilter(size=step * 2 + 1))
            rem -= step
        blurred = eroded.filter(ImageFilter.GaussianBlur(radius=max(1.0, fpx / 2.0)))
        alpha = ImageChops.multiply(box_mask, blurred)
    else:
        alpha = box_mask
    overlay = Image.new("RGBA", box_mask.size, (*FLAT_GREY_RGB, 0))
    overlay.putalpha(alpha)
    return overlay


def _fill_mask_holes_l(mask_l: Image.Image) -> Image.Image:
    """Fills enclosed interior holes inside a binary L mask via border flood-fill."""
    binary = mask_l.convert("L").point(lambda v: 255 if v >= 128 else 0)
    w, h = binary.size
    if w <= 0 or h <= 0:
        return binary
    padded = Image.new("L", (w + 2, h + 2), 0)
    padded.paste(binary, (1, 1))
    ImageDraw.floodfill(padded, (0, 0), 128)
    cropped = padded.crop((1, 1, w + 1, h + 1))
    return cropped.point(lambda v: 0 if v == 128 else 255)


def _rasterize_erase_regions_to_mask(
    items: Sequence[dict[str, Any]],
    width: int,
    height: int,
    *,
    erase_pad_px: int = 16,
    fill_holes: bool = True,
) -> Image.Image:
    """Replays ordered ``rect`` / freehand ``brush`` / ``eraser`` items into a binary ``L`` mask."""
    mask = Image.new("L", (width, height), 0)
    draw = ImageDraw.Draw(mask)
    dirty_additive = False
    for item in items:
        if not isinstance(item, dict):
            continue
        shape = str(item.get("shape") or "").strip().lower()
        pts = item.get("points")
        raw_bs = item.get("brush_size")
        if raw_bs is None and item.get("radius") is not None:
            raw_bs = float(item["radius"]) * 2.0
        brush_sz = float(raw_bs if raw_bs is not None else 36.0)
        if shape == "eraser":
            if fill_holes and dirty_additive:
                mask = _fill_mask_holes_l(mask)
                draw = ImageDraw.Draw(mask)
                dirty_additive = False
            if pts:
                _draw_polyline_on_mask(draw, pts, brush_sz, fill=0)
            continue
        if shape == "brush" and not bool(item.get("blockify", False)) and pts:
            _draw_polyline_on_mask(draw, pts, brush_sz, fill=255)
            dirty_additive = True
            continue
        # Box mode: explicit rect, blockified brush, or legacy region without shape.
        box = blockify_erase_regions([item], width, height, pad_px=erase_pad_px, snap_32=False)
        if box:
            bx0, by0, bx1, by1 = box[0]
            bx0 = max(0, (bx0 // 2) * 2)
            by0 = max(0, (by0 // 2) * 2)
            bx1 = min(width, ((bx1 + 1) // 2) * 2)
            by1 = min(height, ((by1 + 1) // 2) * 2)
            if bx1 > bx0 and by1 > by0:
                draw.rectangle([bx0, by0, bx1 - 1, by1 - 1], fill=255)
                dirty_additive = True
    if fill_holes and dirty_additive:
        mask = _fill_mask_holes_l(mask)
    return mask


rasterize_erase_regions_mask = _rasterize_erase_regions_to_mask


def _encode_aligned_mask_video(
    ffmpeg_bin: str,
    aligned_frames: Sequence[bytes],
    width: int,
    height: int,
    out_path: Path,
    *,
    fps: int = DEFAULT_FPS,
    mask_format: str = "mov_png",
    crf: int = 8,
) -> None:
    """Encodes strict binary 0/255 H3-aligned grayscale frames.

    Default ``mov_png`` uses lossless PNG-in-MOV (``-c:v png -pix_fmt gray``) per
    ReFrameVideo LoRA official guidance so ``255`` remains strictly ``255``.
    ``mp4`` falls back to near-lossless H.264 if an engine reader rejects PNG-in-MOV.
    """
    fmt = (mask_format or "mov_png").strip().lower()
    if fmt == "mov_png":
        codec_args = ["-c:v", "png", "-pix_fmt", "gray"]
    else:
        codec_args = [
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            str(max(0, min(18, int(crf)))),
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
        ]
    cmd = [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "gray",
        "-s",
        f"{width}x{height}",
        "-r",
        str(fps),
        "-i",
        "-",
        "-frames:v",
        str(len(aligned_frames)),
        *codec_args,
        str(out_path),
    ]
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=_subprocess_flags(),
    )
    assert proc.stdin is not None
    try:
        for buf in aligned_frames:
            proc.stdin.write(buf)
        proc.stdin.close()
    except BrokenPipeError:
        pass
    stderr = proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else ""
    rc = proc.wait()
    if rc != 0:
        raise RuntimeError(f"FFmpeg aligned_mask encoding failed (rc={rc}): {stderr.strip()}")


_encode_aligned_mask_mp4 = _encode_aligned_mask_video


def _extract_frame_png(ffmpeg_bin: str, video_path: Path, frame_idx: int, out_png: Path) -> None:
    cmd = [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(video_path),
        "-vf",
        f"select=eq(n\\,{max(0, int(frame_idx))})",
        "-frames:v",
        "1",
        str(out_png),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, creationflags=_subprocess_flags())
    if res.returncode != 0 or not out_png.is_file():
        raise RuntimeError(f"Failed extracting frame {frame_idx} from {video_path}: {res.stderr.strip()}")


def _parse_size_str(size_str: str) -> tuple[int, int]:
    cleaned = size_str.strip().lower()
    if cleaned in REFRAME_ASPECT_SIZES:
        cleaned = REFRAME_ASPECT_SIZES[cleaned]
    if "x" not in cleaned:
        raise ValueError(f"Invalid size specification: {size_str!r}")
    w_s, h_s = cleaned.split("x", 1)
    return int(w_s.strip()), int(h_s.strip())


def prepare_reframe_assets(
    src_video: Path,
    out_dir: Path,
    *,
    mode: str,
    target_size: str = "",
    start_sec: float = 0.0,
    max_frames: int = 124,
    anchor_x: float = 0.5,
    anchor_y: float = 0.5,
    zoom: float = 1.0,
    erase_regions: Sequence[dict[str, Any]] | None = None,
    erase_pad_px: int = 16,
    edge_feather_px: int = 0,
    mask_blend_band_px: int = 24,
    mask_format: str = "mov_png",
    guide_width: int = DEFAULT_GUIDE_WIDTH,
    fps: int = DEFAULT_FPS,
) -> dict[str, Any]:
    """Generates ``rough_cut.mp4``, ``video1_guide.mp4``, lossless ``aligned_mask.mov`` (or ``.mp4``), and frame-0 PNGs.

    Follows the official ReFrameVideo-H3-LoRA input contract:
      - ``rough_cut.mp4``: empty/erased areas are strictly flat ``RGB(128,128,128)`` (no grey feathering by default).
      - Redraw mask: expands empty/erased regions outward by ``mask_blend_band_px`` untouched real pixels
        BEFORE snapping onto H3's ``32x32`` spatial x ``1+4+4...`` temporal grid.
      - Lossless mask storage (PNG-in-MOV by default) so ``255`` stays ``255``.
      - ``video1_guide.mp4``: never upscaled; downscaled with ``flags=area`` to prevent Lanczos ringing on flat-grey jumps.
    """
    src = Path(src_video)
    if not src.is_file():
        raise FileNotFoundError(f"Source video not found: {src}")
    mode_norm = mode.strip().lower()
    if mode_norm not in ("outpaint", "erase"):
        raise ValueError(f"Unsupported mode: {mode!r} (expected 'outpaint' or 'erase')")

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    ffmpeg_bin = _find_media_binary("ffmpeg")
    ffprobe_bin = _find_media_binary("ffprobe")
    meta = probe_video_stream(src, ffprobe_bin=ffprobe_bin)

    src_w, src_h = meta["width"], meta["height"]
    if src_w <= 0 or src_h <= 0:
        raise RuntimeError(f"Could not determine video dimensions for {src}")

    if mode_norm == "outpaint":
        if target_size:
            target_w, target_h = _parse_size_str(target_size)
        else:
            target_w, target_h = _parse_size_str("16:9" if src_h > src_w else "9:16")
        if target_w % H3_SPATIAL_BLOCK != 0 or target_h % H3_SPATIAL_BLOCK != 0:
            raise ValueError(
                f"Outpaint target size must be divisible by {H3_SPATIAL_BLOCK}, got {target_w}x{target_h}"
            )
    else:
        if target_size:
            target_w, target_h = _parse_size_str(target_size)
        else:
            target_w = _align32_nearest(src_w)
            target_h = _align32_nearest(src_h)

    avail_sec = max(0.0, meta["duration"] - max(0.0, float(start_sec)))
    avail_frames = int(round(avail_sec * fps)) if meta["duration"] > 0 else meta["nb_frames"]
    capped_frames = min(avail_frames, int(max_frames)) if max_frames > 0 else avail_frames
    if capped_frames < 5:
        raise ValueError(f"Not enough frames ({capped_frames}) for MiniMax-H3 (minimum 5)")
    num_frames = align_h3_frames(capped_frames, mode="floor")
    dur_sec = num_frames / float(fps)

    rough_cut = out / "rough_cut.mp4"
    guide_mp4 = out / "video1_guide.mp4"
    mask_fmt = (mask_format or "mov_png").strip().lower()
    if mask_fmt not in ("mov_png", "mp4"):
        raise ValueError(f"Unsupported mask_format: {mask_format!r} (expected 'mov_png' or 'mp4')")
    aligned_mask_path = out / ("aligned_mask.mov" if mask_fmt == "mov_png" else "aligned_mask.mp4")
    rough_f0_png = out / "rough_cut_f0.png"
    mask_f0_png = out / "aligned_mask_f0.png"
    tmp_dir = out / "_prep_tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    blend_band = max(0, int(mask_blend_band_px))
    fpx = max(0, int(edge_feather_px))

    audio_args = (
        ["-af", "apad", "-t", f"{dur_sec + 0.005:.6f}", "-c:a", "aac", "-b:a", "192k"]
        if meta["has_audio"]
        else ["-an"]
    )
    ss_args = ["-ss", f"{max(0.0, float(start_sec)):.3f}"] if start_sec > 0 else []

    if mode_norm == "outpaint":
        placement = compute_outpaint_placement(
            src_w, src_h, target_w, target_h, anchor_x=anchor_x, anchor_y=anchor_y, zoom=zoom
        )
        ox, oy = placement["ox"], placement["oy"]
        iw, ih = placement["inner_w"], placement["inner_h"]

        # Build flat-grey rough_cut.mp4: crisp edge by default (edge_feather_px=0).
        if fpx > 0:
            keep_mask_img = _make_outpaint_alpha_mask(target_w, target_h, ox, oy, iw, ih, fpx)
            keep_mask_png = tmp_dir / "keep_alpha.png"
            keep_mask_img.save(keep_mask_png)
            filter_complex = (
                f"color=c={FLAT_GREY_HEX}:s={target_w}x{target_h}:r={fps}[bg];"
                f"[0:v]fps={fps},scale={iw}:{ih}:flags=lanczos,format=rgba[fg_raw];"
                f"[1:v]format=gray[ka];"
                f"[fg_raw]pad={target_w}:{target_h}:{ox}:{oy}:color=0x80808000[fg_pad];"
                f"[fg_pad][ka]alphamerge[fg_a];"
                f"[bg][fg_a]overlay=0:0:shortest=0:format=auto,format=yuv420p[vout]"
            )
            extra_inputs = ["-loop", "1", "-i", str(keep_mask_png)]
        else:
            keep_mask_img = _make_outpaint_alpha_mask(target_w, target_h, ox, oy, iw, ih, 0)
            filter_complex = (
                f"color=c={FLAT_GREY_HEX}:s={target_w}x{target_h}:r={fps}[bg];"
                f"[0:v]fps={fps},scale={iw}:{ih}:flags=lanczos[fg];"
                f"[bg][fg]overlay={ox}:{oy}:shortest=0,format=yuv420p[vout]"
            )
            extra_inputs = []

        cmd = [
            ffmpeg_bin,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            *ss_args,
            "-i",
            str(src),
            *extra_inputs,
            "-filter_complex",
            filter_complex,
            "-map",
            "[vout]",
            *(["-map", "0:a:0"] if meta["has_audio"] else []),
            "-frames:v",
            str(num_frames),
            "-t",
            f"{dur_sec + 0.005:.6f}",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "12",
            "-pix_fmt",
            "yuv420p",
            *audio_args,
            "-movflags",
            "+faststart",
            str(rough_cut),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, creationflags=_subprocess_flags())
        if res.returncode != 0:
            raise RuntimeError(f"FFmpeg outpaint rough_cut failed: {res.stderr.strip()}")

        # Redraw mask covers all grey/feathered pixels PLUS an outward blend band of untouched
        # original video pixels on every border touching grey padding, BEFORE 32x32 snapping.
        redraw_f = keep_mask_img.point(lambda v: 255 if v < 255 else 0)
        b_l = blend_band if ox > 0 else 0
        b_t = blend_band if oy > 0 else 0
        b_r = blend_band if (ox + iw) < target_w else 0
        b_b = blend_band if (oy + ih) < target_h else 0
        ix0 = min(target_w, ox + b_l)
        iy0 = min(target_h, oy + b_t)
        ix1 = max(ix0, ox + iw - b_r)
        iy1 = max(iy0, oy + ih - b_b)
        band_redraw = Image.new("L", (target_w, target_h), 255)
        if ix1 > ix0 and iy1 > iy0:
            ImageDraw.Draw(band_redraw).rectangle([ix0, iy0, ix1 - 1, iy1 - 1], fill=0)
        redraw_combined = ImageChops.lighter(redraw_f, band_redraw)
        aligned_f = align_single_mask_spatial_32(redraw_combined)
        aligned_buf = aligned_f.tobytes()
        aligned_frames = [aligned_buf] * num_frames
        resolved_rects: list[tuple[int, int, int, int]] = []
    else:
        raw_regions = list(erase_regions or [])
        if not raw_regions:
            raise ValueError("erase mode requires at least one erase region")
        scale_x = target_w / float(src_w)
        scale_y = target_h / float(src_h)
        scale_avg = (scale_x + scale_y) / 2.0

        # Normalize optional temporal frame spans & scale coordinates to target canvas.
        # Tuple: (scaled_item_dict, start_frame_inclusive, end_frame_inclusive)
        scoped_items: list[tuple[dict[str, Any], int, int]] = []
        resolved_rects: list[tuple[int, int, int, int]] = []
        for reg in raw_regions:
            if not isinstance(reg, dict):
                continue
            sf = max(0, int(reg.get("start_frame", 0) or 0))
            ef_raw = reg.get("end_frame", None)
            ef = (num_frames - 1) if ef_raw is None else min(num_frames - 1, int(ef_raw))
            if ef < sf:
                continue
            scaled_reg = dict(reg)
            shape = str(scaled_reg.get("shape") or "").strip().lower()
            if "brush_size" in scaled_reg and scaled_reg["brush_size"] is not None:
                scaled_reg["brush_size"] = max(2.0, float(scaled_reg["brush_size"]) * scale_avg)
            elif "radius" in scaled_reg and scaled_reg["radius"] is not None:
                scaled_reg["radius"] = max(1.0, float(scaled_reg["radius"]) * scale_avg)
            if "points" in scaled_reg and scaled_reg["points"]:
                scaled_reg["points"] = [
                    [float(p[0]) * scale_x, float(p[1]) * scale_y]
                    for p in scaled_reg["points"]
                    if isinstance(p, (list, tuple)) and len(p) >= 2
                ]
                if not scaled_reg["points"]:
                    continue
            elif all(k in scaled_reg for k in ("x0", "y0", "x1", "y1")):
                scaled_reg["x0"] = float(scaled_reg["x0"]) * scale_x
                scaled_reg["x1"] = float(scaled_reg["x1"]) * scale_x
                scaled_reg["y0"] = float(scaled_reg["y0"]) * scale_y
                scaled_reg["y1"] = float(scaled_reg["y1"]) * scale_y
            elif all(k in scaled_reg for k in ("x", "y", "w", "h")):
                scaled_reg["x"] = float(scaled_reg["x"]) * scale_x
                scaled_reg["w"] = float(scaled_reg["w"]) * scale_x
                scaled_reg["y"] = float(scaled_reg["y"]) * scale_y
                scaled_reg["h"] = float(scaled_reg["h"]) * scale_y
            else:
                continue
            scoped_items.append((scaled_reg, sf, ef))
            if shape != "eraser":
                pad_for_box = 0 if (shape == "brush" and not bool(scaled_reg.get("blockify", False))) else erase_pad_px
                box = blockify_erase_regions([scaled_reg], target_w, target_h, pad_px=pad_for_box, snap_32=False)
                if box:
                    bx0, by0, bx1, by1 = box[0]
                    bx0 = max(0, (bx0 // 2) * 2)
                    by0 = max(0, (by0 // 2) * 2)
                    bx1 = min(target_w, ((bx1 + 1) // 2) * 2)
                    by1 = min(target_h, ((by1 + 1) // 2) * 2)
                    if bx1 > bx0 and by1 > by0:
                        resolved_rects.append((bx0, by0, bx1, by1))

        if not scoped_items:
            raise ValueError("No valid erase regions remained after temporal clipping")

        # Partition [0, num_frames) into contiguous runs with identical active region indices.
        runs: list[tuple[int, int, tuple[int, ...]]] = []
        frame_active_tuples: list[tuple[int, ...]] = []
        for fi in range(num_frames):
            act = tuple(idx for idx, (_, sf, ef) in enumerate(scoped_items) if sf <= fi <= ef)
            frame_active_tuples.append(act)
            if runs and runs[-1][2] == act:
                runs[-1] = (runs[-1][0], fi, act)
            else:
                runs.append((fi, fi, act))

        mask_cache: dict[tuple[int, ...], tuple[Image.Image, bytes]] = {}
        empty_frame_bytes = bytes(target_w * target_h)
        has_any_active = False
        for act in set(frame_active_tuples):
            if not act:
                continue
            act_items = [scoped_items[i][0] for i in act]
            base_mask = _rasterize_erase_regions_to_mask(
                act_items, target_w, target_h, erase_pad_px=erase_pad_px
            )
            if base_mask.getbbox() is not None:
                has_any_active = True
                dilated = _dilate_binary_mask_l(base_mask, blend_band) if blend_band > 0 else base_mask
                mask_cache[act] = (base_mask, dilated.tobytes())
            else:
                mask_cache[act] = (base_mask, empty_frame_bytes)

        if not has_any_active:
            raise ValueError("No active erase pixels remained after temporal clipping and eraser strokes")

        has_freehand = any(
            str(it.get("shape") or "").strip().lower() == "brush" and not bool(it.get("blockify", False))
            for it, _, _ in scoped_items
        )
        placement = {
            "src_w": src_w,
            "src_h": src_h,
            "target_w": target_w,
            "target_h": target_h,
            "mask_blend_band_px": blend_band,
            "erase_rects": [list(r) for r in resolved_rects],
            "has_freehand": has_freehand,
            "region_count": len(scoped_items),
        }

        # Compose rough_cut.mp4 with strictly opaque flat-grey RGB(128,128,128) masks (edge_feather_px=0 default).
        inputs: list[str] = [*ss_args, "-i", str(src)]
        filter_parts: list[str] = [
            f"[0:v]fps={fps},scale={target_w}:{target_h}:flags=lanczos,format=rgba[v0]"
        ]
        prev_label = "v0"
        ov_idx = 0
        for seg_s, seg_e, act in runs:
            if not act:
                continue
            base_mask, _ = mask_cache[act]
            if base_mask.getbbox() is None:
                continue
            ov_img = _make_erase_grey_overlay_from_mask(base_mask, fpx)
            ov_png = tmp_dir / f"erase_overlay_{ov_idx}.png"
            ov_img.save(ov_png)
            inputs += ["-loop", "1", "-i", str(ov_png)]
            in_lbl = f"[{ov_idx + 1}:v]"
            out_lbl = f"v{ov_idx + 1}"
            enable_expr = (
                f":enable='between(n\\,{seg_s}\\,{seg_e})'"
                if not (seg_s == 0 and seg_e >= num_frames - 1)
                else ""
            )
            filter_parts.append(
                f"[{prev_label}]{in_lbl}overlay=0:0:shortest=0:format=auto{enable_expr}[{out_lbl}]"
            )
            prev_label = out_lbl
            ov_idx += 1
        filter_parts.append(f"[{prev_label}]format=yuv420p[vout]")

        cmd = [
            ffmpeg_bin,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            *inputs,
            "-filter_complex",
            ";".join(filter_parts),
            "-map",
            "[vout]",
            *(["-map", "0:a:0"] if meta["has_audio"] else []),
            "-frames:v",
            str(num_frames),
            "-t",
            f"{dur_sec + 0.005:.6f}",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "12",
            "-pix_fmt",
            "yuv420p",
            *audio_args,
            "-movflags",
            "+faststart",
            str(rough_cut),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, creationflags=_subprocess_flags())
        if res.returncode != 0:
            raise RuntimeError(f"FFmpeg erase rough_cut failed: {res.stderr.strip()}")

        per_frame_raw = [
            mask_cache[act][1] if act else empty_frame_bytes
            for act in frame_active_tuples
        ]
        aligned_frames = align_mask_grid_h3(per_frame_raw, target_w, target_h)

    # Encode lossless aligned_mask.mov (or .mp4) and zero-ringing video1_guide.mp4.
    _encode_aligned_mask_video(
        ffmpeg_bin, aligned_frames, target_w, target_h, aligned_mask_path, fps=fps, mask_format=mask_fmt
    )

    if target_w <= guide_width:
        guide_w, guide_h = target_w, target_h
        guide_vf = "format=yuv420p"
    else:
        guide_w = _round_even(guide_width)
        guide_h = _round_even(guide_width * (target_h / float(target_w)))
        guide_vf = f"scale={guide_w}:{guide_h}:flags=area,format=yuv420p"
    guide_cmd = [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(rough_cut),
        "-vf",
        guide_vf,
        "-frames:v",
        str(num_frames),
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "14",
        "-pix_fmt",
        "yuv420p",
        "-an",
        "-movflags",
        "+faststart",
        str(guide_mp4),
    ]
    g_res = subprocess.run(guide_cmd, capture_output=True, text=True, creationflags=_subprocess_flags())
    if g_res.returncode != 0:
        raise RuntimeError(f"FFmpeg video1_guide failed: {g_res.stderr.strip()}")

    _extract_frame_png(ffmpeg_bin, rough_cut, 0, rough_f0_png)
    Image.frombytes("L", (target_w, target_h), aligned_frames[0]).save(mask_f0_png)

    # Save metadata manifest for reproducibility.
    summary = {
        "mode": mode_norm,
        "source_video": str(src),
        "target_size": f"{target_w}x{target_h}",
        "target_w": target_w,
        "target_h": target_h,
        "guide_size": f"{guide_w}x{guide_h}",
        "fps": fps,
        "num_frames": num_frames,
        "duration_sec": round(dur_sec, 4),
        "has_audio": meta["has_audio"],
        "edge_feather_px": fpx,
        "mask_blend_band_px": blend_band,
        "mask_format": mask_fmt,
        "placement": placement,
        "rough_cut": str(rough_cut),
        "video1_guide": str(guide_mp4),
        "aligned_mask": str(aligned_mask_path),
        "rough_cut_f0": str(rough_f0_png),
        "aligned_mask_f0": str(mask_f0_png),
    }
    (out / "prep_meta.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


def composite_first_frame_lock(
    completed_png: Path,
    rough_f0_png: Path,
    mask_f0_png: Path,
    out_png: Path,
    *,
    feather_px: int = 8,
    source_f0_png: Path | None = None,
) -> Path:
    """Locks unmasked (``mask == 0``) original pixels onto H3-Image completed frame ``picture_1.png``.

    When ``source_f0_png`` is provided (strongly recommended over ``rough_f0_png``),
    the protected region is sourced from the clean un-greyed original frame so
    feathering never leaks flat-grey rough-cut fill back into the border.
    """
    base_path = Path(source_f0_png) if source_f0_png is not None else Path(rough_f0_png)
    base = Image.open(base_path).convert("RGB")
    comp = Image.open(completed_png).convert("RGB")
    if comp.size != base.size:
        comp = comp.resize(base.size, Image.Resampling.LANCZOS)
    mask = Image.open(mask_f0_png).convert("L")
    if mask.size != base.size:
        mask = mask.resize(base.size, Image.Resampling.NEAREST)

    # Strict binary mask: 255 = allow generated fill, 0 = lock original frame-0 pixel.
    binary = mask.point(lambda v: 255 if v >= 128 else 0)
    fpx = max(0, int(feather_px))
    if fpx > 0 and source_f0_png is not None:
        # Safe to blur strictly inside the mask only when locking against un-greyed source pixels.
        blurred = binary.filter(ImageFilter.GaussianBlur(radius=max(1.0, fpx / 2.0)))
        blend_alpha = ImageChops.multiply(binary, blurred)
    else:
        # Never feather into a flat-grey rough cut (would introduce a grey halo border).
        blend_alpha = binary

    locked = Image.composite(comp, base, blend_alpha)
    out = Path(out_png)
    out.parent.mkdir(parents=True, exist_ok=True)
    locked.save(out)
    return out


def build_h3_first_frame_canvas(
    source_f0_png: Path,
    aligned_mask_f0_png: Path,
    out_png: Path,
) -> Path:
    """Composites solid flat grey RGB(128,128,128) strictly over aligned mask>=128 pixels."""
    mask = Image.open(aligned_mask_f0_png).convert("L").point(lambda v: 255 if v >= 128 else 0)
    src_im = Image.open(source_f0_png).convert("RGB")
    if src_im.size != mask.size:
        src_im = src_im.resize(mask.size, Image.Resampling.LANCZOS)
    grey = Image.new("RGB", mask.size, FLAT_GREY_RGB)
    canvas = Image.composite(grey, src_im, mask)
    out = Path(out_png)
    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out)
    return out


def build_first_frame_edit_prompt(
    *,
    mode: str,
    scene_description: str,
    target_description: str = "",
    has_replace_ref: bool = False,
) -> str:
    """Builds a concise clean-room English H3-Image prompt for flat-grey frame-0 completion."""
    m = mode.strip().lower()
    scene = scene_description.strip()
    target = target_description.strip()
    if m == "outpaint":
        return (
            "Seamlessly outpaint and complete the flat neutral grey empty regions on the borders of "
            "<Picture 1> into a single continuous, photorealistic live-action frame. "
            f"Scene context: {scene}. "
            + (f"Extended border details: {target}. " if target else "")
            + "Keep the original central video region completely unchanged in composition, subject identity, "
            "perspective, lighting, shadows, grain, and exact white balance. "
            "Match the EXACT existing color temperature, spotlight tint, shadow hue, wall darkness, and exposure "
            "of the original central region seamlessly—do NOT warm, orange-shift, brighten, or re-grade the scene. "
            "Extend repeating architecture, background elements, and floor surfaces naturally across both sides "
            "with zero visible seams, zero grey borders, and zero added text or watermarks."
        )
    if has_replace_ref:
        detail_clause = f" Replacement integration details: {target}." if target else ""
        return (
            "A single finished photorealistic still image derived from <Picture 1>, where 100% of the solid flat "
            "neutral grey RGB(128,128,128) masked region has been completely cleared of all prior objects, trees, "
            "foliage, and background and replaced with natural in-scene integration of the physical subject(s) "
            "from <Picture 2>. "
            f"Scene context: {scene}.{detail_clause} "
            "Ignore any white, transparent, or grey-white checkerboard studio background in <Picture 2>; "
            "if <Picture 2> shows a multi-item lineup or collage, arrange a natural count with varied poses, "
            "realistic scale, and depth inside the grey masked area rather than copy-pasting an identical row. "
            "Match exact 3D perspective, eye-level horizon, ambient directional lighting, contact shadows grounded "
            "on the real surface, atmospheric depth of field, white balance, and natural film grain of the untouched "
            "regions of <Picture 1>. Preserve the authentic colors, materials, and identifying details of <Picture 2> "
            "while leaving every unmasked pixel of <Picture 1> completely intact with clean natural boundaries and "
            "zero remaining flat grey fill."
        )
    return (
        "Edit <Picture 1> by seamlessly filling the flat neutral grey rectangular masked area with "
        "photorealistic background content that continues the surrounding scene naturally. "
        f"Scene context: {scene}. "
        + (f"Remove and replace with: {target}. " if target else "")
        + "Do NOT redraw any person, silhouette, shadow, or clutter inside the flat grey area. "
        "Keep every unmasked region, the main subject, lighting, perspective, and film grain completely "
        "unchanged with zero visible seams and zero grey residue."
    )


def extract_source_frame0(ffmpeg_bin: str, source_video: Path, out_png: Path) -> Path:
    """Extracts frame 0 of ``source_video`` cleanly as PNG without altering resolution."""
    out = Path(out_png)
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(source_video),
        "-frames:v",
        "1",
        str(out),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, creationflags=_subprocess_flags())
    if res.returncode != 0 or not out.is_file():
        raise RuntimeError(f"Failed extracting frame 0 from {source_video}: {res.stderr.strip()}")
    return out


def resolve_reframe_target_size(
    mode: str,
    src_w: int,
    src_h: int,
    target_aspect: str = "16:9",
    mp: str = "0.98",
    custom_size: str = "",
) -> tuple[int, int]:
    """Resolves a 32px-aligned ``(width, height)`` canvas for Reframe outpaint or erase."""
    from studio.compilers.media_grid import align32, resolve_video_size

    mode_norm = (mode or "outpaint").strip().lower()
    if mode_norm == "erase":
        if custom_size and "x" in custom_size.lower():
            cw, ch = _parse_size_str(custom_size)
            return align32(cw), align32(ch)
        return align32(max(32, int(src_w or 736))), align32(max(32, int(src_h or 736)))
    asp = (target_aspect or "16:9").strip().lower()
    if asp == "custom" and custom_size and "x" in custom_size.lower():
        cw, ch = _parse_size_str(custom_size)
        return align32(cw), align32(ch)
    sz_str = resolve_video_size(asp if asp else "16:9", mp or "0.98", custom_size or "")
    cw, ch = _parse_size_str(sz_str)
    return align32(cw), align32(ch)


def build_reframe_ref2va_prompt(
    *,
    mode: str,
    scene_description: str,
    target_description: str = "",
    audio_description: str = "synchronized original ambient and music audio from the source video",
    has_picture_ref: bool = True,
    has_replace_ref: bool = False,
) -> str:
    """Builds a compliant 6-section English Ref2VA prompt referencing ``<Video 1>`` (and ``<Picture 1/2>``)."""
    m = mode.strip().lower()
    scene = scene_description.strip()
    target = target_description.strip()
    audio = audio_description.strip()

    if m == "outpaint":
        fill_desc = (
            target
            if target
            else "continuous left and right background architecture, seating rows, lighting fixtures, and stage floor extending naturally from the central frame"
        )
        if not has_picture_ref:
            return (
                "subject_definitions:\n"
                "<Video 1> is the rough-cut editing guide video showing the original centered live-action footage surrounded by flat grey areas to be filled.\n"
                "<Subject 1> is the primary foreground performer and original central scene preserved from <Video 1>.\n"
                "\n"
                "summary:\n"
                "A photorealistic aspect-ratio outpainting video edit that converts <Video 1> into a full-frame live-action video, "
                "seamlessly generating matching background scenery across all flat grey regions while preserving <Subject 1>, camera perspective, and temporal motion exactly.\n"
                "\n"
                "retention_analysis:\n"
                "The original centered performance footage of <Subject 1> in <Video 1> is fully preserved with identical body motion, clothing, lighting, and timing. "
                "All flat grey padding regions in <Video 1> are completely replaced with stable, coherent live-action background imagery matching exact white balance and lighting.\n"
                "\n"
                "detailed_description:\n"
                f"[Shot 1] The locked-off realistic live-action camera shows {scene}. "
                f"The central performer and original action follow <Video 1> frame-for-frame, while the newly outpainted border areas render {fill_desc}. "
                "Every extended structure, shadow falloff, subtle depth of field, specular light reflection, and natural film grain matches the central video continuously "
                "with zero seam lines, zero flickering, zero morphing, and zero remaining grey borders across the entire clip.\n"
                "\n"
                "overall_soundscape:\n"
                f"Preserve the {audio} naturally synchronized to the action.\n"
                "\n"
                "non_diegetic_music:\n"
                "Maintain the original background music and soundtrack balance without introducing new musical elements."
            )
        return (
            "subject_definitions:\n"
            f"<Picture 1> is the completed full-frame opening keyframe anchor showing the seamlessly outpainted scene: {scene}.\n"
            "<Video 1> is the rough-cut editing guide video showing the original centered live-action footage surrounded by flat grey areas to be filled.\n"
            "<Subject 1> is the primary foreground performer and original central scene preserved from <Video 1>.\n"
            "\n"
            "summary:\n"
            "A photorealistic aspect-ratio outpainting video edit that converts <Video 1> into a full widescreen frame anchored to <Picture 1>, "
            "seamlessly generating matching background scenery across all flat grey regions while preserving <Subject 1>, camera perspective, and temporal motion exactly.\n"
            "\n"
            "retention_analysis:\n"
            "The original centered performance footage of <Subject 1> in <Video 1> is fully preserved with identical body motion, clothing, lighting, and timing. "
            "<Picture 1> provides the exact opening spatial layout, textures, and color temperature for the extended border regions. "
            "All flat grey padding regions in <Video 1> are completely replaced with stable, coherent live-action background imagery.\n"
            "\n"
            "detailed_description:\n"
            f"[Shot 1] Opening directly from the exact composition of <Picture 1>, the locked-off realistic live-action camera shows {scene}. "
            f"The central performer and original action follow <Video 1> frame-for-frame, while the newly outpainted side areas render {fill_desc}. "
            "Every extended structure, shadow falloff, subtle depth of field, specular light reflection, and natural film grain matches the central video continuously "
            "with zero seam lines, zero flickering, zero morphing, and zero remaining grey borders across the entire clip.\n"
            "\n"
            "overall_soundscape:\n"
            f"Preserve the {audio} naturally synchronized to the action.\n"
            "\n"
            "non_diegetic_music:\n"
            "Maintain the original background music and soundtrack balance without introducing new musical elements."
        )

    if has_replace_ref:
        rep_desc = (
            target
            if target
            else "the exact replacement object or visual element from the reference image seamlessly integrated with matching perspective, scale, and lighting"
        )
        if not has_picture_ref:
            return (
                "subject_definitions:\n"
                "<Picture 1> is the reference image supplying the replacement element to place inside the masked region.\n"
                "<Video 1> is the rough-cut editing guide video showing the original live-action footage with a flat grey masked region.\n"
                f"<Subject 1> is the replacement element defined by <Picture 1>: {rep_desc}.\n"
                "<Subject 2> is the main original scene, lighting, camera motion, and all unmasked subjects preserved from <Video 1>.\n"
                "\n"
                "summary:\n"
                "A photorealistic local object-replacement video edit that fills the flat grey masked area in <Video 1> "
                "with <Subject 1> matching <Picture 1> consistently across every frame while keeping <Subject 2> unchanged.\n"
                "\n"
                "retention_analysis:\n"
                "<Subject 1> (appears in [Shot 1]): fully_preserved - exact appearance, materials, colors, and visible markings from <Picture 1>.\n"
                "<Subject 2> (appears in [Shot 1]): fully_preserved - all unmasked areas, subjects, camera motion, lighting, and shadows from <Video 1>.\n"
                "\n"
                "detailed_description:\n"
                f"[Shot 1] The steady live-action camera presents {scene}. "
                f"Inside the flat grey masked region of <Video 1>, <Subject 1> ({rep_desc}) appears firmly grounded in matching perspective, "
                "contact shadows, ambient lighting, lens blur, and subtle film grain, while <Subject 2> continues identically to <Video 1> "
                "with cohesive blended edges and stable frame-to-frame appearance.\n"
                "\n"
                "overall_soundscape:\n"
                f"Preserve the {audio} naturally synchronized to the action.\n"
                "\n"
                "non_diegetic_music:\n"
                "Maintain the original soundtrack balance without adding extra sound effects or music."
            )
        return (
            "subject_definitions:\n"
            f"<Picture 1> is the completed opening keyframe anchor showing the replacement from <Picture 2> already seamlessly integrated into the scene: {scene}.\n"
            "<Picture 2> is the reference image supplying the exact identity, shape, materials, colors, and visible details of the replacement element.\n"
            "<Video 1> is the rough-cut editing guide video showing the original live-action footage with a flat grey masked region.\n"
            f"<Subject 1> is the replacement element from <Picture 2> anchored in <Picture 1>: {rep_desc}.\n"
            "<Subject 2> is the main original scene, lighting, camera motion, and all unmasked subjects preserved from <Video 1>.\n"
            "\n"
            "summary:\n"
            "A photorealistic local object-replacement video edit that fills the flat grey masked area in <Video 1> "
            "with <Subject 1> anchored to <Picture 1> and <Picture 2>, keeping <Subject 2> unchanged across the clip.\n"
            "\n"
            "retention_analysis:\n"
            "<Subject 1> (appears in [Shot 1]): fully_preserved - exact identity, textures, colors, and markings from <Picture 2> aligned to <Picture 1>.\n"
            "<Subject 2> (appears in [Shot 1]): fully_preserved - all unmasked areas, subjects, camera motion, lighting, and shadows from <Video 1>.\n"
            "<Picture 1> locks the opening spatial placement, perspective, contact shadows, and lighting integration inside the masked region.\n"
            "\n"
            "detailed_description:\n"
            f"[Shot 1] Opening seamlessly from <Picture 1>, the steady live-action camera presents {scene}. "
            f"Inside the flat grey masked region of <Video 1>, <Subject 1> ({rep_desc}) remains sharply consistent with <Picture 2> "
            "and <Picture 1> in perspective, scale, contact shadows, specular reflections, depth of field, and natural film grain, "
            "while <Subject 2> continues identically to <Video 1> with clean blended boundaries across the full duration.\n"
            "\n"
            "overall_soundscape:\n"
            f"Preserve the {audio} naturally synchronized to the action.\n"
            "\n"
            "non_diegetic_music:\n"
            "Maintain the original soundtrack balance without adding extra sound effects or music."
        )

    fill_desc = (
        target
        if target
        else "unoccupied matching background structure, empty theater seats, wall paneling, and ambient dim lighting"
    )
    if not has_picture_ref:
        return (
            "subject_definitions:\n"
            "<Video 1> is the rough-cut editing guide video showing the original live-action footage with a flat grey rectangular block masking the area to be erased.\n"
            "<Subject 1> is the main foreground performer and all unmasked surrounding scene content preserved from <Video 1>.\n"
            "\n"
            "summary:\n"
            "A photorealistic object-removal and rescue video edit that replaces the flat grey masked block in <Video 1> with clean, temporally stable background imagery: "
            f"{fill_desc}.\n"
            "\n"
            "retention_analysis:\n"
            "<Subject 1> and every unmasked area from <Video 1> are strictly preserved frame-for-frame with identical motion, appearance, shadows, and lighting. "
            "No unwanted person, silhouette, shadow, or object reappears inside the masked area.\n"
            "\n"
            "detailed_description:\n"
            f"[Shot 1] The steady live-action camera presents {scene}. "
            f"While <Subject 1> performs identically to <Video 1>, the flat grey rectangular masked region is continuously replaced with {fill_desc}, "
            "matching the perspective, repeating geometry, lighting falloff, soft background blur, and subtle film noise of the adjacent original pixels. "
            "There are no visible patch boundaries, no ghost silhouettes, no flickering textures, and no remaining grey fill across the full duration.\n"
            "\n"
            "overall_soundscape:\n"
            f"Preserve the {audio} naturally synchronized to the action.\n"
            "\n"
            "non_diegetic_music:\n"
            "Maintain the original soundtrack balance without adding extra sound effects or music."
        )
    return (
        "subject_definitions:\n"
        f"<Picture 1> is the clean completed opening keyframe anchor with the unwanted element removed and filled with natural background: {scene}.\n"
        "<Video 1> is the rough-cut editing guide video showing the original live-action footage with a flat grey rectangular block masking the area to be erased.\n"
        "<Subject 1> is the main foreground performer and all unmasked surrounding scene content preserved from <Video 1>.\n"
        "\n"
        "summary:\n"
        "A photorealistic object-removal and rescue video edit that replaces the flat grey masked block in <Video 1> with clean, temporally stable background imagery "
        f"consistent with <Picture 1>: {fill_desc}.\n"
        "\n"
        "retention_analysis:\n"
        "<Subject 1> and every unmasked area from <Video 1> are strictly preserved frame-for-frame with identical motion, appearance, shadows, and lighting. "
        "<Picture 1> locks the clean background geometry and color tone inside the erased region. "
        "No unwanted person, silhouette, shadow, or object reappears inside the masked area.\n"
        "\n"
        "detailed_description:\n"
        f"[Shot 1] Starting cleanly from <Picture 1>, the steady live-action camera presents {scene}. "
        f"While <Subject 1> performs identically to <Video 1>, the flat grey rectangular masked region is continuously replaced with {fill_desc}, "
        "matching the perspective, repeating geometry, lighting falloff, soft background blur, and subtle film noise of the adjacent original pixels. "
        "There are no visible patch boundaries, no ghost silhouettes, no flickering textures, and no remaining grey fill across the full duration.\n"
        "\n"
        "overall_soundscape:\n"
        f"Preserve the {audio} naturally synchronized to the action.\n"
        "\n"
        "non_diegetic_music:\n"
        "Maintain the original soundtrack balance without adding extra sound effects or music."
    )
