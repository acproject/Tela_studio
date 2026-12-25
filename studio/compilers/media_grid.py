# -*- coding: utf-8 -*-
"""Media probing, cut detection, 32-aligned resolution grids, 17k+5 frame grids, and knots/ref helpers."""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
import re
import shlex
import struct
import subprocess
from typing import Any
import uuid

from studio.core.context import app_attr
from studio.core.hardware_doctor import find_tool, resolve_effective_vram_budget_gb

# Official 32-multiple video resolution ladder (0.1 ~ 2.0 MP, including draft 0.1 MP, Viggle Remake 480p & 0.57 MP)
VIDEO_SIZE_MAP: dict[str, dict[str, str]] = {
    "0.1": {"16:9": "448x256", "21:9": "512x224", "9:16": "256x448", "4:3": "384x288", "3:4": "288x384", "1:1": "320x320"},
    "0.38": {"16:9": "832x480", "21:9": "928x416", "9:16": "480x832", "4:3": "704x544", "3:4": "544x704", "1:1": "608x608"},
    "0.4": {"16:9": "832x480", "21:9": "960x416", "9:16": "480x832", "4:3": "736x544", "3:4": "544x736", "1:1": "640x640"},
    "0.5": {"16:9": "928x544", "21:9": "1088x448", "9:16": "544x928", "4:3": "832x608", "3:4": "608x832", "1:1": "704x704"},
    "0.57": {"16:9": "1024x576", "21:9": "1120x480", "9:16": "576x1024", "4:3": "864x640", "3:4": "640x864", "1:1": "768x768"},
    "0.7": {"16:9": "1120x640", "21:9": "1280x544", "9:16": "640x1120", "4:3": "960x736", "3:4": "736x960", "1:1": "832x832"},
    "0.98": {"16:9": "1312x736", "21:9": "1504x640", "9:16": "736x1312", "4:3": "1152x864", "3:4": "864x1152", "1:1": "992x992"},
    "1.5": {"16:9": "1632x928", "21:9": "1856x800", "9:16": "928x1632", "4:3": "1408x1056", "3:4": "1056x1408", "1:1": "1216x1216"},
    "2.0": {"16:9": "1888x1056", "21:9": "2144x928", "9:16": "1056x1888", "4:3": "1632x1216", "3:4": "1216x1632", "1:1": "1408x1408"},
}

# Corrected standard still-image resolution grid (true 9:16, 3:4, 4:3, 16:9, 21:9, 1:1 from 1MP up to 16MP)
IMAGE_SIZE_MAP: dict[tuple[str, str], str] = {
    ("9:16", "1mp"): "736x1312",
    ("9:16", "2mp"): "1088x1920",
    ("9:16", "4mp"): "1536x2720",
    ("9:16", "6mp"): "1856x3296",
    ("9:16", "8mp"): "2144x3808",
    ("9:16", "12mp"): "2592x4608",
    ("9:16", "16mp"): "3072x5440",
    ("3:4", "1mp"): "864x1152",
    ("3:4", "2mp"): "1248x1664",
    ("3:4", "4mp"): "1728x2304",
    ("3:4", "6mp"): "2112x2816",
    ("3:4", "8mp"): "2432x3264",
    ("3:4", "12mp"): "3008x4000",
    ("3:4", "16mp"): "3456x4608",
    ("4:3", "1mp"): "1152x864",
    ("4:3", "2mp"): "1664x1248",
    ("4:3", "4mp"): "2304x1728",
    ("4:3", "6mp"): "2816x2112",
    ("4:3", "8mp"): "3264x2432",
    ("4:3", "12mp"): "4000x3008",
    ("4:3", "16mp"): "4608x3456",
    ("16:9", "1mp"): "1312x736",
    ("16:9", "2mp"): "1920x1088",
    ("16:9", "4mp"): "2560x1440",
    ("16:9", "6mp"): "3296x1856",
    ("16:9", "8mp"): "3840x2176",
    ("16:9", "12mp"): "4608x2592",
    ("16:9", "16mp"): "5120x2880",
    ("21:9", "1mp"): "1536x672",
    ("21:9", "2mp"): "2176x928",
    ("21:9", "4mp"): "3040x1312",
    ("21:9", "6mp"): "3744x1600",
    ("21:9", "8mp"): "4320x1856",
    ("21:9", "12mp"): "5280x2272",
    ("21:9", "16mp"): "6112x2624",
    ("1:1", "1mp"): "1024x1024",
    ("1:1", "2mp"): "1408x1408",
    ("1:1", "4mp"): "2048x2048",
    ("1:1", "6mp"): "2464x2464",
    ("1:1", "8mp"): "2816x2816",
    ("1:1", "12mp"): "3456x3456",
    ("1:1", "16mp"): "4096x4096",
}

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
    ffprobe = app_attr("find_tool", find_tool)("ffprobe")
    subproc_mod = app_attr("subprocess", subprocess)
    os_mod = app_attr("os", os)
    res: dict[str, Any] = {
        "width": 0,
        "height": 0,
        "rotation": 0,
        "probed": False,
        "orientation": "unknown",
        "duration": 0.0,
        "video_duration": 0.0,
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
        proc = subproc_mod.run(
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
            creationflags=subproc_mod.CREATE_NO_WINDOW if os_mod.name == "nt" else 0,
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
                raw_st_dur = st.get("duration")
                if raw_st_dur is not None:
                    try:
                        st_dur_val = float(raw_st_dur)
                        if st_dur_val > 0:
                            res["video_duration"] = round(st_dur_val, 3)
                    except (TypeError, ValueError):
                        pass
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
        if res["video_duration"] <= 0:
            if res["nb_frames"] > 0 and res["fps"] > 0:
                res["video_duration"] = round(float(res["nb_frames"]) / float(res["fps"]), 3)
            elif res["duration"] > 0:
                res["video_duration"] = float(res["duration"])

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


def detect_shot_cuts(video_path: Path, ffmpeg: str, threshold: float = 0.30) -> list[float]:
    """Detects hard scene cuts using FFmpeg scene-change filter; avoids flash false positives."""
    if not ffmpeg or not video_path.is_file():
        return []
    subproc_mod = app_attr("subprocess", subprocess)
    os_mod = app_attr("os", os)
    th = max(0.05, min(0.95, float(threshold or 0.30)))
    try:
        proc = subproc_mod.run(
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
            creationflags=subproc_mod.CREATE_NO_WINDOW if os_mod.name == "nt" else 0,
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
    tasks = app_attr("TASKS")
    rc = tasks.run_cmd(cmd) if tasks is not None else -1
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
    os_mod = app_attr("os", os)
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
        tasks = app_attr("TASKS")
        rc = tasks.run_cmd(cmd) if tasks is not None else -1
        if rc == 0 and tmp_trim.is_file():
            os_mod.replace(str(tmp_trim), str(video_path))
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


_BAKED_FAST_CKPT_TAGS: tuple[str, ...] = (
    "fasth3",
    "fast_h3",
    "fast-h3",
    "pdd",
    "turbo",
    "pika",
    "4step",
    "4_step",
    "4-step",
    "6step",
    "6_step",
    "6-step",
    "8step",
    "8_step",
    "8-step",
    "distill",
    "anyflow",
    "pi15",
)


def _infer_is_baked_fast_ckpt(ckpt: str) -> bool:
    """Matches tela v0.5.22 k_fast_tags for baked distilled/turbo video checkpoints (excluding H3-Image)."""
    low = (ckpt or "").strip().lower()
    if not low or "image" in low:
        return False
    return any(tag in low for tag in _BAKED_FAST_CKPT_TAGS)


def _infer_baked_fast_default_steps(ckpt: str) -> int:
    """Infers default step count (4 / 6 / 8) for baked distilled/turbo checkpoints."""
    low = (ckpt or "").strip().lower()
    if any(t in low for t in ("4step", "4_step", "4-step", "anyflow", "pi15")):
        return 4
    if any(t in low for t in ("6step", "6_step", "6-step")):
        return 6
    if any(t in low for t in ("8step", "8_step", "8-step")):
        return 8
    if any(t in low for t in ("pika", "pdd")):
        return 6
    return 8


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


def _is_video_path(p: str) -> bool:
    clean_p = _parse_ref_item_modifiers(p)["path"]
    return Path(clean_p).suffix.lower() in (".mp4", ".mov", ".mkv", ".webm", ".avi")


def _is_audio_path(p: str) -> bool:
    clean_p = _parse_ref_item_modifiers(p)["path"]
    return Path(clean_p).suffix.lower() in (".wav", ".mp3", ".m4a", ".flac", ".ogg")


_H3_REF2V_TURBO4_LEGACY = "ref2v_turbo_4step_v0.1"
_H3_TURBO_ACCEL_RE = re.compile(r"(?:ref2v|fl2v)[_-]turbo(?:[_-](?:fusion|\w+))?[_-]\d+step")


def _is_lightx2v_lora(lora: str) -> bool:
    low = (lora or "").strip().lower()
    if not low or low in ("none", "auto"):
        return False
    return (
        "lightx2v" in low
        or _H3_REF2V_TURBO4_LEGACY in low
        or bool(_H3_TURBO_ACCEL_RE.search(low))
    )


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
    if "dmad" in low:
        return "dmad"
    if _is_lightx2v_lora(low):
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
VALID_STEP_CACHES = ("off", "tea", "taylor", "reuse", "reuse+tea", "reuse+taylor", "liteca")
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
    if "ref2v" in low:
        return "ref2va"
    if "fl2v" in low or ("anyflow" in low and "t2v" in low):
        return "fl2va"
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
    """Resolves official aspect x MP (0.1/0.38/0.4/0.5/0.57/0.7/0.98/1.5/2.0) or custom WxH to exact 32-multiple size."""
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
    """Resolves official still image aspect x MP (1mp..16mp) or custom WxH to 32-aligned WxH."""
    asp_key = (aspect or "9:16").strip()
    mp_key = (megapixels or "4mp").strip().lower()
    if mp_key.isdigit() and f"{mp_key}mp" in ("1mp", "2mp", "4mp", "6mp", "8mp", "12mp", "16mp"):
        mp_key = f"{mp_key}mp"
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
    is_dub = submode == "dub" or bool((getattr(req, "dub_video", "") or "").strip())
    ref_items = [str(it).strip() for it in (getattr(req, "ref_items", None) or []) if str(it).strip()]
    vid_cnt = sum(1 for it in ref_items if _is_video_path(it))
    aud_cnt = sum(1 for it in ref_items if _is_audio_path(it))
    if submode == "multiref":
        img_cnt = (
            max(0, len(ref_items) - vid_cnt - aud_cnt)
            + int(bool((getattr(req, "first_frame", "") or "").strip()))
            + int(bool((getattr(req, "last_frame", "") or "").strip()))
        )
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
    is_unlimited = (
        str(cfg.get("vram_budget_mode") or "").strip().lower() == "unlimited"
        or str(vplan.get("vram_budget_mode") or "").strip().lower() == "unlimited"
    )
    eff_cli_budget_gb = app_attr("resolve_effective_vram_budget_gb", resolve_effective_vram_budget_gb)(
        vram_gb,
        policy,
        "" if is_unlimited else vplan.get("vram_budget", ""),
        skip_auto_cap=is_unlimited,
    )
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
        and not is_dub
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
        "is_dub": is_dub,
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


__all__ = [
    "CZX_15STEP_KNOTS",
    "HARD_SINGLE_WINDOW_FRAMES",
    "IMAGE_SIZE_MAP",
    "MAX_RECOMMENDED_WINDOW_FRAMES",
    "MAX_SAFE_SINGLE_PASS_SECONDS",
    "MULTISTEP_SAMPLERS",
    "NATIVE_SAMPLERS",
    "PIKA_6STEP_KNOTS",
    "VALID_SAMPLERS",
    "VALID_STEP_CACHES",
    "VIDEO_SIZE_MAP",
    "VIGGLE_EDIT_KNOTS",
    "VIGGLE_SWAP_KNOTS",
    "_ACCEL_LORA_FAMILIES",
    "_BAKED_FAST_CKPT_TAGS",
    "_H3_REF2V_TURBO4_LEGACY",
    "_H3_TURBO_ACCEL_RE",
    "_IMAGE_EXTS",
    "_MEDIA_SIZE_TAG_RE",
    "_PIN_NONE_TOKENS",
    "_SHOT_LABEL_RE",
    "_VIDEO_EXTS",
    "_WIN_LABEL_RE",
    "_analyze_video_window_safety",
    "_calc_h3_tail_pad_frames",
    "_classify_aspect_for_dimensions",
    "_detect_requested_window_beats",
    "_format_ref_spec_with_modifiers",
    "_infer_baked_fast_default_steps",
    "_infer_is_baked_fast_ckpt",
    "_infer_is_fasth3_omni",
    "_is_audio_path",
    "_is_lightx2v_lora",
    "_is_video_path",
    "_pad_video_tail_frames",
    "_parse_custom_size",
    "_parse_jpeg_exif_orientation",
    "_parse_ref_item_modifiers",
    "_probe_image_dimensions",
    "_split_ref_item_spec",
    "_trim_video_to_exact_frames",
    "align32",
    "ceil_h3_window_frames",
    "compute_window_for_beats",
    "count_h3_windows",
    "count_prompt_window_beats",
    "detect_shot_cuts",
    "estimate_tela_single_pass_gb",
    "generate_scheduler_knots",
    "infer_ckpt_precision",
    "infer_ckpt_role",
    "infer_lora_family",
    "infer_lora_role",
    "is_accel_lora",
    "parse_and_validate_pins",
    "parse_extra_cli_args",
    "plan_shot_segments",
    "probe_media_file",
    "recommend_long_video_beats",
    "resolve_image_size",
    "resolve_video_size",
    "seconds_to_h3_frames",
    "snap_h3_window_frames",
    "snap_h3_window_overlap",
    "validate_knots_csv",
]
