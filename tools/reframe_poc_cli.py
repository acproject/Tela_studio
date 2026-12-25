# -*- coding: utf-8 -*-
"""Standalone Step-1 PoC CLI runner for Tela Studio native Reframe (Outpaint & Erase).

Orchestrates:
  1. Clean-room FFmpeg + Pillow preprocessing (rough_cut.mp4, video1_guide.mp4, aligned_mask.mp4)
  2. H3-Image first-frame completion + pixel-locked picture_1.png
  3. tela.exe 6-step Ref2VA inpaint pass with dual LoRAs (:branch) + --diff-diffusion off
  4. ffprobe verification + 4-frame comparison strip (rough_cut / aligned_mask / output)
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio.services.reframe_prep import (  # noqa: E402
    PIKA_6STEP_KNOTS,
    _find_media_binary,
    build_first_frame_edit_prompt,
    build_reframe_ref2va_prompt,
    composite_first_frame_lock,
    prepare_reframe_assets,
    probe_video_stream,
)


def _run_step(cmd: list[str], label: str, env: dict[str, str] | None = None) -> float:
    print(f"\n[{label}] Running:\n  " + " ".join(f'"{c}"' if " " in c else c for c in cmd), flush=True)
    t0 = time.perf_counter()
    proc = subprocess.run(cmd, env=env, check=False)
    dt = time.perf_counter() - t0
    print(f"[{label}] Exit code={proc.returncode} elapsed={dt:.1f}s", flush=True)
    if proc.returncode != 0:
        raise RuntimeError(f"{label} failed with exit code {proc.returncode}")
    return dt


def _extract_frame(ffmpeg_bin: str, video_path: Path, frame_idx: int) -> Image.Image:
    tmp_png = video_path.parent / f"_cmp_{video_path.stem}_{frame_idx}.png"
    res = subprocess.run(
        [
            ffmpeg_bin,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(video_path),
            "-vf",
            f"select=eq(n\\,{frame_idx})",
            "-frames:v",
            "1",
            str(tmp_png),
        ],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0 or not tmp_png.is_file():
        raise RuntimeError(f"Failed extracting frame {frame_idx} from {video_path}: {res.stderr}")
    img = Image.open(tmp_png).convert("RGB")
    tmp_png.unlink(missing_ok=True)
    return img


def build_comparison_strip(
    rough_cut: Path,
    aligned_mask: Path,
    output_video: Path,
    out_png: Path,
    *,
    frame_indices: tuple[int, ...] = (0, 40, 80, 120),
) -> Path:
    """Exports a 3-row x N-col visual QA strip (rough_cut / aligned_mask / output)."""
    ffmpeg_bin = _find_media_binary("ffmpeg")
    rows = [
        ("rough_cut", rough_cut),
        ("aligned_mask", aligned_mask),
        ("output", output_video),
    ]
    sample0 = _extract_frame(ffmpeg_bin, output_video, 0)
    sw, sh = sample0.size
    thumb_w = 480
    thumb_h = max(120, int(round(thumb_w * (sh / float(sw)))))
    label_h = 26
    pad = 8
    cols = len(frame_indices)
    sheet_w = pad + cols * (thumb_w + pad)
    sheet_h = pad + len(rows) * (label_h + thumb_h + pad)
    sheet = Image.new("RGB", (sheet_w, sheet_h), (24, 24, 28))
    draw = ImageDraw.Draw(sheet)

    for r_idx, (r_name, v_path) in enumerate(rows):
        y_lbl = pad + r_idx * (label_h + thumb_h + pad)
        y_img = y_lbl + label_h
        for c_idx, fi in enumerate(frame_indices):
            x = pad + c_idx * (thumb_w + pad)
            img = _extract_frame(ffmpeg_bin, v_path, fi).resize((thumb_w, thumb_h), Image.Resampling.LANCZOS)
            sheet.paste(img, (x, y_img))
            draw.text((x + 6, y_lbl + 6), f"{r_name}  |  frame {fi}", fill=(235, 235, 240))

    sheet.save(out_png)
    return out_png


def check_mask_binary_integrity(aligned_mask_mp4: Path, frame_indices: tuple[int, ...] = (0, 20, 60, 120)) -> dict:
    """Decodes sample frames from aligned_mask.mp4 to confirm crisp low/high binary contrast."""
    ffmpeg_bin = _find_media_binary("ffmpeg")
    stats = {}
    for fi in frame_indices:
        img = _extract_frame(ffmpeg_bin, aligned_mask_mp4, fi).convert("L")
        px = img.tobytes()
        n = len(px)
        low = sum(1 for v in px if v <= 20)
        high = sum(1 for v in px if v >= 235)
        mid = n - low - high
        stats[f"f{fi}"] = {
            "total": n,
            "black_pct": round(100.0 * low / n, 2),
            "white_pct": round(100.0 * high / n, 2),
            "mid_pct": round(100.0 * mid / n, 2),
        }
    return stats


def main() -> int:
    parser = argparse.ArgumentParser(description="Tela Studio Clean-Room Reframe Step-1 PoC CLI")
    parser.add_argument("--src", required=True, help="Source video path")
    parser.add_argument("--out-dir", required=True, help="Working/output directory")
    parser.add_argument("--mode", choices=("outpaint", "erase"), required=True)
    parser.add_argument("--target-size", default="", help="Target 32px-aligned WxH or aspect")
    parser.add_argument("--regions-json", default="", help="JSON string of erase regions")
    parser.add_argument("--scene", required=True, help="English scene description for prompts")
    parser.add_argument("--target-desc", default="", help="English description of border/fill")
    parser.add_argument("--audio-desc", default="synchronized original ambient and music audio")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--max-frames", type=int, default=124)
    parser.add_argument("--edge-feather", type=int, default=0)
    parser.add_argument("--mask-blend-band", type=int, default=24)
    parser.add_argument("--mask-format", choices=("mov_png", "mp4"), default="mov_png")
    parser.add_argument("--erase-pad", type=int, default=16)
    parser.add_argument("--lock-feather", type=int, default=8)
    parser.add_argument("--sampler", default="res_multistep")
    parser.add_argument("--knots", default=PIKA_6STEP_KNOTS)
    parser.add_argument("--diff-diffusion", choices=("off", "on", "auto"), default="off")
    parser.add_argument("--tela-exe", default=r"C:\AIGC\MinimaxH3-tela\bin\tela.exe")
    parser.add_argument("--models-dir", default=r"C:\AIGC\ComfyUI_windows_portable\ComfyUI\models")
    parser.add_argument("--text-encoder", default="qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors")
    parser.add_argument("--image-ckpt", default="minimax_h3_image_pruned_bf16.safetensors")
    parser.add_argument("--video-ckpt", default="minimax_h3_ref2va_pruned_int8_convrot.safetensors")
    parser.add_argument("--reframe-lora", default="ReFrameVideo-H3-LoRA-v1.safetensors")
    parser.add_argument("--pika-lora", default="pika_h3_flex_ref2va_v1_bf16.safetensors")
    parser.add_argument("--stage", choices=("prep", "image", "video", "verify", "all"), default="all")
    parser.add_argument("--out-name", default="reframe_out.mp4")
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["TELA_MODELS"] = args.models_dir
    env["TELA_OVERWRITE"] = "1"

    meta_path = out_dir / "prep_meta.json"
    if args.stage in ("prep", "all"):
        regions = json.loads(args.regions_json) if args.regions_json else None
        meta = prepare_reframe_assets(
            Path(args.src),
            out_dir,
            mode=args.mode,
            target_size=args.target_size,
            max_frames=args.max_frames,
            erase_regions=regions,
            erase_pad_px=args.erase_pad,
            edge_feather_px=args.edge_feather,
            mask_blend_band_px=args.mask_blend_band,
            mask_format=args.mask_format,
        )
        p_img = build_first_frame_edit_prompt(
            mode=args.mode,
            scene_description=args.scene,
            target_description=args.target_desc,
        )
        p_vid = build_reframe_ref2va_prompt(
            mode=args.mode,
            scene_description=args.scene,
            target_description=args.target_desc,
            audio_description=args.audio_desc,
        )
        (out_dir / "first_frame_prompt.txt").write_text(p_img, encoding="utf-8")
        (out_dir / "ref2va_6block_prompt.txt").write_text(p_vid, encoding="utf-8")
        max_fi = max(0, meta["num_frames"] - 4)
        sample_idxs = tuple(sorted({0, min(20, max_fi), min(60, max_fi), max_fi}))
        mask_stats = check_mask_binary_integrity(Path(meta["aligned_mask"]), sample_idxs)
        print("PREP OK:", json.dumps({"meta": meta, "mask_integrity": mask_stats}, ensure_ascii=False, indent=2))
    else:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))

    target_size = meta["target_size"]
    rough_f0 = Path(meta["rough_cut_f0"])
    mask_f0 = Path(meta["aligned_mask_f0"])
    pic1_raw = out_dir / "picture_1_raw.png"
    pic1_locked = out_dir / "picture_1.png"
    out_video = out_dir / args.out_name
    timings: dict[str, float] = {}

    if args.stage in ("image", "all"):
        img_cmd = [
            args.tela_exe,
            "render",
            "--models",
            args.models_dir,
            "--checkpoint",
            args.image_ckpt,
            "--quant",
            "dit=int8",
            "--image-vae",
            "auto",
            "--text-encoder",
            args.text_encoder,
            "--ref",
            f"{rough_f0}:match",
            "--size",
            target_size,
            "--frames",
            "1",
            "--audio",
            "none",
            "--steps",
            "6",
            "--cfg",
            "1.0",
            "--seed",
            str(args.seed),
            "--prompt",
            f"@{out_dir / 'first_frame_prompt.txt'}",
            "-o",
            str(pic1_raw),
        ]
        timings["h3_image_sec"] = round(_run_step(img_cmd, "H3-Image First Frame", env=env), 2)
        if args.mode == "erase":
            src_f0_tmp = out_dir / "_src_f0_clean.png"
            from studio.services.reframe_prep import _extract_frame_png
            _extract_frame_png(_find_media_binary("ffmpeg"), Path(args.src), 0, src_f0_tmp)
            composite_first_frame_lock(
                pic1_raw, rough_f0, mask_f0, pic1_locked, feather_px=max(0, args.lock_feather), source_f0_png=src_f0_tmp
            )
            src_f0_tmp.unlink(missing_ok=True)
        else:
            # For outpaint, H3-Image harmonizes the full frame seamlessly; keep un-seamed anchor.
            import shutil
            shutil.copy2(pic1_raw, pic1_locked)
        print(f"[PixelLock] Saved {pic1_locked}")
        if args.stage == "all":
            # Allow Windows WDDM to release H3-Image VRAM before Ref2VA preflight.
            time.sleep(3.0)

    if args.stage in ("video", "all"):
        if not pic1_locked.is_file():
            raise FileNotFoundError(f"Missing locked first frame: {pic1_locked}")
        vid_cmd = [
            args.tela_exe,
            "render",
            "--models",
            args.models_dir,
            "--checkpoint",
            args.video_ckpt,
            "--quant",
            "dit=int8",
            "--quant",
            "vae-video-dec=int8",
            "--text-encoder",
            args.text_encoder,
            "--lora",
            f"{args.reframe_lora}:1.0:branch",
            "--lora",
            f"{args.pika_lora}:1.0:branch",
            "--canvas",
            meta["rough_cut"],
            "--mask",
            meta["aligned_mask"],
            "--denoise",
            "1.0",
            "--diff-diffusion",
            args.diff_diffusion,
            "--ref",
            f"{pic1_locked}:match",
            "--ref",
            meta["video1_guide"],
            "--size",
            target_size,
            "--sampler",
            args.sampler,
            *(["--knots", args.knots] if (args.knots or "").strip() else ["--steps", "6"]),
            "--cfg",
            "1.0",
            "--audio",
            meta["rough_cut"],
            "--crf",
            "16",
            "--pix-fmt",
            "yuv420p",
            "--seed",
            str(args.seed),
            "--prompt",
            f"@{out_dir / 'ref2va_6block_prompt.txt'}",
            "-o",
            str(out_video),
        ]
        timings["ref2va_video_sec"] = round(_run_step(vid_cmd, "Ref2VA 6-Step Inpaint", env=env), 2)

    if args.stage in ("verify", "all"):
        probe = probe_video_stream(out_video)
        n = meta["num_frames"]
        idxs = (0, min(40, n - 1), min(80, n - 1), min(120, n - 1))
        strip_path = out_dir / "comparison_strip.png"
        build_comparison_strip(
            Path(meta["rough_cut"]),
            Path(meta["aligned_mask"]),
            out_video,
            strip_path,
            frame_indices=idxs,
        )
        report = {
            "output_video": str(out_video),
            "ffprobe": probe,
            "comparison_strip": str(strip_path),
            "timings_sec": timings,
            "frame_indices": list(idxs),
        }
        (out_dir / "verify_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print("VERIFY OK:", json.dumps(report, ensure_ascii=False, indent=2))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
