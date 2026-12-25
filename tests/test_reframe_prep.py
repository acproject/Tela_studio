# -*- coding: utf-8 -*-
"""Unit tests for clean-room reframe_prep module."""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio.services.reframe_prep import (  # noqa: E402
    PIKA_6STEP_KNOTS,
    _make_erase_grey_overlay_rgba,
    _make_outpaint_alpha_mask,
    align_h3_frames,
    align_mask_grid_h3,
    align_single_mask_spatial_32,
    blockify_erase_regions,
    build_first_frame_edit_prompt,
    build_h3_temporal_groups,
    build_reframe_ref2va_prompt,
    composite_first_frame_lock,
    compute_outpaint_placement,
)


class TestReframePrep(unittest.TestCase):
    def test_align_h3_frames(self) -> None:
        self.assertEqual(align_h3_frames(1), 5)
        self.assertEqual(align_h3_frames(5), 5)
        self.assertEqual(align_h3_frames(123, mode="floor"), 107)
        self.assertEqual(align_h3_frames(124, mode="floor"), 124)
        self.assertEqual(align_h3_frames(123, mode="ceil"), 124)
        self.assertEqual(align_h3_frames(120, mode="nearest"), 124)
        self.assertEqual(align_h3_frames(73, mode="floor"), 73)
        self.assertEqual(align_h3_frames(90, mode="floor"), 90)

    def test_build_h3_temporal_groups(self) -> None:
        self.assertEqual(build_h3_temporal_groups(1), [(0, 1)])
        self.assertEqual(build_h3_temporal_groups(5), [(0, 1), (1, 5)])
        self.assertEqual(build_h3_temporal_groups(9), [(0, 1), (1, 5), (5, 9)])
        groups_124 = build_h3_temporal_groups(124)
        self.assertEqual(groups_124[0], (0, 1))
        self.assertEqual(groups_124[1], (1, 5))
        self.assertEqual(groups_124[-1], (121, 124))
        # Contiguous full coverage with zero gaps or overlaps.
        cursor = 0
        for start, end in groups_124:
            self.assertEqual(start, cursor)
            self.assertGreater(end, start)
            if start > 0:
                self.assertLessEqual(end - start, 4)
            cursor = end
        self.assertEqual(cursor, 124)

    def test_align_mask_grid_h3_spatial_and_temporal_promotion(self) -> None:
        w, h = 64, 64
        frames = [bytearray(w * h) for _ in range(9)]
        # Put a single pixel inside cell (cx=1, cy=1) on frame index 3 (group [1, 5)).
        frames[3][40 * w + 50] = 128

        aligned = align_mask_grid_h3(frames, w, h)
        self.assertEqual(len(aligned), 9)

        # Frame 0 (isolated group [0, 1)) stays completely black.
        self.assertEqual(max(aligned[0]), 0)
        # Frames 5..8 (group [5, 9)) stay completely black.
        for fi in range(5, 9):
            self.assertEqual(max(aligned[fi]), 0)
        # Frames 1..4 (group [1, 5)) promote entire bottom-right 32x32 cell to 255, other 3 cells 0.
        for fi in range(1, 5):
            buf = aligned[fi]
            for y in range(h):
                for x in range(w):
                    expected = 255 if (x >= 32 and y >= 32) else 0
                    self.assertEqual(buf[y * w + x], expected, f"Mismatch at f={fi}, x={x}, y={y}")

    def test_align_mask_grid_h3_rejects_unaligned_size(self) -> None:
        with self.assertRaises(ValueError):
            align_mask_grid_h3([bytes(30 * 32)], 30, 32)

    def test_blockify_erase_regions_strokes_and_boxes(self) -> None:
        # Irregular freehand stroke becomes one padded 32px-snapped axis-aligned rectangle.
        rects = blockify_erase_regions(
            [{"points": [[45, 70], [82, 110], [60, 95]], "brush_size": 10}],
            width=736,
            height=1312,
            pad_px=16,
            snap_32=True,
        )
        self.assertEqual(len(rects), 1)
        x0, y0, x1, y1 = rects[0]
        # 45 - 21 = 24 -> 0; 70 - 21 = 49 -> 32; 82 + 21 = 103 -> 128; 110 + 21 = 131 -> 160
        self.assertEqual((x0, y0, x1, y1), (0, 32, 128, 160))
        for coord in rects[0]:
            self.assertEqual(coord % 32, 0)

        # Box dict {x, y, w, h}
        box_rects = blockify_erase_regions(
            [{"x": 100, "y": 440, "w": 60, "h": 90}],
            width=736,
            height=1312,
            pad_px=16,
            snap_32=True,
        )
        self.assertEqual(box_rects, [(64, 416, 192, 576)])

    def test_compute_outpaint_placement_ratios(self) -> None:
        cases = [
            (736, 1312, 1312, 736),   # 9:16 -> 16:9
            (1312, 736, 736, 1312),   # 16:9 -> 9:16
            (1312, 736, 992, 992),    # 16:9 -> 1:1
            (1312, 736, 1504, 640),   # 16:9 -> 21:9
            (1312, 736, 1152, 864),   # 16:9 -> 4:3
            (736, 1312, 864, 1152),   # 9:16 -> 3:4
        ]
        for sw, sh, tw, th in cases:
            p = compute_outpaint_placement(sw, sh, tw, th)
            self.assertEqual(p["ox"] % 2, 0)
            self.assertEqual(p["oy"] % 2, 0)
            self.assertEqual(p["inner_w"] % 2, 0)
            self.assertEqual(p["inner_h"] % 2, 0)
            self.assertEqual(p["pad_left"] + p["inner_w"] + p["pad_right"], tw)
            self.assertEqual(p["pad_top"] + p["inner_h"] + p["pad_bottom"], th)
            self.assertGreaterEqual(p["pad_left"], 0)
            self.assertGreaterEqual(p["pad_top"], 0)

    def test_composite_first_frame_lock_preserves_unmasked_pixels(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            rough = Image.new("RGB", (64, 64), (10, 20, 30))
            comp = Image.new("RGB", (64, 64), (200, 210, 220))
            mask = Image.new("L", (64, 64), 0)
            for y in range(64):
                for x in range(32, 64):
                    mask.putpixel((x, y), 255)
            rough.save(d / "r.png")
            comp.save(d / "c.png")
            mask.save(d / "m.png")

            # Without source_f0_png, never feather into flat grey rough_cut (strict binary boundary).
            composite_first_frame_lock(d / "c.png", d / "r.png", d / "m.png", d / "out.png", feather_px=6)
            out = Image.open(d / "out.png").convert("RGB")
            # Left half (unmasked) is 100% locked to original pixel.
            self.assertEqual(out.getpixel((0, 0)), (10, 20, 30))
            self.assertEqual(out.getpixel((31, 32)), (10, 20, 30))
            # Even boundary pixel inside mask takes completed pixel (no grey halo leak).
            self.assertEqual(out.getpixel((32, 32)), (200, 210, 220))
            self.assertEqual(out.getpixel((60, 32)), (200, 210, 220))

            # With un-greyed source_f0_png, soft feather inside mask blends smoothly into true source.
            src_clean = Image.new("RGB", (64, 64), (10, 20, 30))
            src_clean.save(d / "src.png")
            rough_grey = Image.new("RGB", (64, 64), (128, 128, 128))
            rough_grey.save(d / "r_grey.png")
            composite_first_frame_lock(
                d / "c.png", d / "r_grey.png", d / "m.png", d / "out_src.png", feather_px=8, source_f0_png=d / "src.png"
            )
            out_src = Image.open(d / "out_src.png").convert("RGB")
            self.assertEqual(out_src.getpixel((31, 32)), (10, 20, 30))
            # Boundary pixel blends between src (10) and comp (200), NOT flat grey (128).
            r_mid = out_src.getpixel((32, 32))[0]
            self.assertGreater(r_mid, 10)
            self.assertLess(r_mid, 200)
            self.assertEqual(out_src.getpixel((60, 32)), (200, 210, 220))

    def test_prompts_have_required_six_sections(self) -> None:
        expected_headers = [
            "subject_definitions:",
            "summary:",
            "retention_analysis:",
            "detailed_description:",
            "overall_soundscape:",
            "non_diegetic_music:",
        ]
        for mode in ("outpaint", "erase"):
            prompt = build_reframe_ref2va_prompt(mode=mode, scene_description="a dancer on a dark theater stage")
            positions = [prompt.index(h) for h in expected_headers]
            self.assertEqual(positions, sorted(positions))
            self.assertIn("<Picture 1>", prompt)
            self.assertIn("<Video 1>", prompt)

            ff_prompt = build_first_frame_edit_prompt(mode=mode, scene_description="a dancer on a dark theater stage")
            self.assertIn("<Picture 1>", ff_prompt)

    def test_erase_overlay_inward_feather_never_leaks_outside_rect(self) -> None:
        w, h = 256, 256
        rect = (0, 64, 128, 192)
        overlay = _make_erase_grey_overlay_rgba(w, h, [rect], edge_feather_px=6)
        alpha = overlay.getchannel("A")
        px = alpha.tobytes()
        for y in range(h):
            for x in range(w):
                inside = (rect[0] <= x < rect[2]) and (rect[1] <= y < rect[3])
                if not inside:
                    self.assertEqual(px[y * w + x], 0, f"Grey alpha leaked outside rect at ({x}, {y})")
        # Interior center remains solid flat grey.
        self.assertEqual(alpha.getpixel((64, 128)), 255)
        # Left edge touches canvas border (x=0), so it stays solid at x=0, y=128.
        self.assertEqual(alpha.getpixel((0, 128)), 255)
        # Right interior boundary (x=127) feathers inward below 255 while x=128 is strictly 0.
        self.assertLess(alpha.getpixel((127, 128)), 255)
        self.assertEqual(alpha.getpixel((128, 128)), 0)

    def test_outpaint_mask_covers_all_feathered_border_pixels(self) -> None:
        # Case where ox lands exactly on a 32px boundary (ox=64, iw=128, target=256x128).
        keep = _make_outpaint_alpha_mask(256, 128, 64, 0, 128, 128, edge_feather_px=6)
        redraw = keep.point(lambda v: 255 if v < 255 else 0)
        aligned = align_single_mask_spatial_32(redraw)
        k_px = keep.tobytes()
        a_px = aligned.tobytes()
        for idx, kval in enumerate(k_px):
            if kval < 255:
                self.assertEqual(a_px[idx], 255, f"Feathered pixel {idx} not covered by aligned_mask")
        # Deep center remains protected (0).
        self.assertEqual(aligned.getpixel((128, 64)), 0)

    def test_strict_flat_grey_no_feather_and_outward_blend_band(self) -> None:
        w, h = 256, 256
        rect = (64, 64, 160, 160)
        # edge_feather_px=0 -> strictly binary alpha (0 or 255), zero semi-grey edge pixels.
        ov = _make_erase_grey_overlay_rgba(w, h, [rect], edge_feather_px=0)
        alpha_vals = set(ov.getchannel("A").tobytes())
        self.assertEqual(alpha_vals, {0, 255})

        # Outward blend band of 24px guarantees real-pixel buffer inside white mask before 32x32 align.
        band = 24
        m_img = Image.new("L", (w, h), 0)
        from PIL import ImageDraw
        ex0, ey0 = max(0, rect[0] - band), max(0, rect[1] - band)
        ex1, ey1 = min(w, rect[2] + band), min(h, rect[3] + band)
        ImageDraw.Draw(m_img).rectangle([ex0, ey0, ex1 - 1, ey1 - 1], fill=255)
        aligned = align_single_mask_spatial_32(m_img)
        # 64-24=40 -> 32; 160+24=184 -> 192. Every pixel within 24px outside rect is white (255).
        self.assertEqual(aligned.getpixel((rect[0] - band, 100)), 255)
        self.assertEqual(aligned.getpixel((rect[2] + band - 1, 100)), 255)
        self.assertEqual(aligned.getpixel((100, rect[1] - band)), 255)
        self.assertEqual(aligned.getpixel((100, rect[3] + band - 1)), 255)
        # Outside snapped cells remains protected (0).
        self.assertEqual(aligned.getpixel((31, 100)), 0)
        self.assertEqual(aligned.getpixel((192, 100)), 0)

    def test_pika_6step_knots_schedule(self) -> None:
        vals = [float(x) for x in PIKA_6STEP_KNOTS.split(",")]
        self.assertEqual(len(vals), 7)
        self.assertEqual(vals[0], 1.0)
        self.assertEqual(vals[-1], 0.0)
        for a, b in zip(vals, vals[1:]):
            self.assertGreater(a, b)


class ReframeStudioIntegrationTests(unittest.TestCase):
    def _make_mock_models_dir(self, base: Path, *, include_reframe: bool = True, include_pika: bool = True, include_relayvsr: bool = False) -> Path:
        import json as _json
        import struct as _struct

        def write_st(path: Path, header: dict, min_size: int = 0) -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            hb = _json.dumps(header).encode("utf-8")
            with open(path, "wb") as f:
                f.write(_struct.pack("<Q", len(hb)))
                f.write(hb)
                payload_len = max(1024, min_size - 8 - len(hb))
                f.write(b"\x00" * payload_len)

        write_st(base / "diffusion_models" / "minimax_h3_ref2va_pruned_int8_convrot.safetensors", {
            "adaln_t_table": {"dtype": "F32", "shape": [1], "data_offsets": [0, 4]},
            "blocks.40.attn_qkv_proj.weight": {"dtype": "I8", "shape": [1], "data_offsets": [4, 5]},
            "audio_proj.weight": {"dtype": "BF16", "shape": [1], "data_offsets": [5, 7]},
        })
        write_st(base / "text_encoders" / "qwen3vl_32b_minimax_h3_int4.safetensors", {
            "model.layers.0.mlp.weight": {"dtype": "U8", "shape": [1], "data_offsets": [0, 1]},
        })
        write_st(base / "vae" / "minimax_h3_video_vae_int8_convrot.safetensors", {
            "encoder.conv_in.weight": {"dtype": "BF16", "shape": [1], "data_offsets": [0, 2]},
        })
        write_st(base / "vae" / "minimax_h3_audio_vae_fp32.safetensors", {
            "conv_in.weight": {"dtype": "F32", "shape": [1], "data_offsets": [0, 4]},
        })
        if include_reframe:
            write_st(base / "loras" / "ReFrameVideo-H3-LoRA-v1.safetensors", {
                "lora_unet_blocks_0_attn_qkv_proj.alpha": {"dtype": "F32", "shape": [], "data_offsets": [0, 4]},
                "lora_unet_blocks_0_attn_qkv_proj.lora_down.weight": {"dtype": "BF16", "shape": [8, 8], "data_offsets": [4, 132]},
                "lora_unet_blocks_0_attn_qkv_proj.lora_up.weight": {"dtype": "BF16", "shape": [8, 8], "data_offsets": [132, 260]},
            }, min_size=1024 * 1024 + 4096)
        if include_pika:
            write_st(base / "loras" / "pika_h3_flex_ref2va_v1_bf16.safetensors", {
                "lora_unet_blocks_0_attn_qkv_proj.alpha": {"dtype": "F32", "shape": [], "data_offsets": [0, 4]},
                "lora_unet_blocks_0_attn_qkv_proj.lora_down.weight": {"dtype": "BF16", "shape": [8, 8], "data_offsets": [4, 132]},
                "lora_unet_blocks_0_attn_qkv_proj.lora_up.weight": {"dtype": "BF16", "shape": [8, 8], "data_offsets": [132, 260]},
            }, min_size=1024 * 1024 + 4096)
        if include_relayvsr:
            write_st(base / "upscale_models" / "relayvsr_x2_int8_convrot.safetensors", {
                "blocks.0.attn.qkv.weight": {"dtype": "I8", "shape": [1], "data_offsets": [0, 1]},
                "scale_factor": {"dtype": "F32", "shape": [1], "data_offsets": [1, 5]},
            })
        return base

    def test_catalog_entry_and_lora_role_classification(self) -> None:
        from studio.catalog.definitions import H3_FILENAME_HINTS, MODEL_CATALOG, build_bundle_model_ids
        from studio.catalog.headers import inspect_h3_lora_header

        self.assertIn("reframe", H3_FILENAME_HINTS)
        entry = next((x for x in MODEL_CATALOG if x["id"] == "lora_reframe_h3_v1"), None)
        self.assertIsNotNone(entry)
        self.assertEqual(entry["filename"], "ReFrameVideo-H3-LoRA-v1.safetensors")
        self.assertEqual(entry["size_gb"], 0.56)
        self.assertEqual(entry["role"], "ref2va")
        self.assertEqual(entry["ms_repo"], "VoidEclipseAI/ReFrameVideo-LoRA")
        self.assertEqual(entry["hf_repo"], "VoidEclipseAI/MiniMax-H3-ReFrame-VideoInpainting-LoRA")

        bundle = build_bundle_model_ids("int4", ["reframe"], gpu_cc=89)
        self.assertIn("lora_reframe_h3_v1", bundle)
        self.assertIn("lora_pika_ref2va_6step", bundle)

        with tempfile.TemporaryDirectory() as td:
            mroot = self._make_mock_models_dir(Path(td))
            info = inspect_h3_lora_header(mroot / "loras" / "ReFrameVideo-H3-LoRA-v1.safetensors")
            self.assertTrue(info["valid_tela_lora"])
            self.assertEqual(info["role"], "ref2va")

    def test_builtin_recipes_include_reframe_v2(self) -> None:
        from studio.core.config_store import BUILTIN_RECIPES

        by_id = {r["id"]: r for r in BUILTIN_RECIPES}
        for rid, mode in (("builtin_reframe_outpaint", "outpaint"), ("builtin_reframe_erase", "erase")):
            self.assertIn(rid, by_id)
            rec = by_id[rid]
            self.assertEqual(rec["schema_version"], 2)
            self.assertEqual(rec["target_task"], "video")
            self.assertEqual(rec["category"], "modes")
            self.assertEqual(rec["params"]["video_submode"], "inpaint")
            self.assertEqual(rec["params"]["reframe_mode"], mode)
            self.assertEqual(rec["params"]["sampler"], "res_multistep")
            self.assertEqual(rec["params"]["knots"], PIKA_6STEP_KNOTS)
            self.assertEqual(rec["params"]["diff_diffusion"], "off")
            self.assertEqual(rec["params"]["denoise"], 1.0)
            self.assertIn("lora_reframe_h3_v1", rec["required_models"])

    def test_compile_video_plan_reframe_outpaint_erase_and_missing_lora(self) -> None:
        from studio.compilers.media_grid import validate_knots_csv
        from studio.compilers.pipelines import compile_video_plan
        from studio.schemas import VideoGenReq

        doc = {
            "gpu_name": "Mock RTX 5090",
            "gpu_cc": 120,
            "vram_total_gb": 32.0,
            "vram_free_gb": 28.0,
            "commit_avail_gb": 64.0,
            "tela_version": "0.5.24",
            "tela_caps": {"res_multistep": True, "preview_taeh3": False},
        }
        with tempfile.TemporaryDirectory() as td:
            mroot = self._make_mock_models_dir(Path(td) / "full")
            cfg = {"models_dir": str(mroot), "vram_policy": "auto", "text_quant": "auto"}
            for mode in ("outpaint", "erase"):
                req = VideoGenReq(
                    video_submode="inpaint",
                    reframe_mode=mode,
                    reframe_target_aspect="16:9",
                    reframe_auto_first_frame=True,
                    prompt="",
                    spark_mode="on",
                    upscaler="off",
                    audio_mode="forced",
                )
                plan = compile_video_plan(req, cfg, doc, is_preview=True)
                cmd = plan["cmd"]
                cmd_str = " ".join(cmd)
                self.assertEqual(plan["effective"]["reframe_mode"], mode)
                self.assertIn("ReFrameVideo-H3-LoRA-v1.safetensors:1:branch", cmd_str)
                self.assertIn("pika_h3_flex_ref2va_v1_bf16.safetensors:1:branch", cmd_str)
                self.assertIn("--sampler res_multistep", cmd_str)
                self.assertIn("--cfg 1.0", cmd_str)
                self.assertIn(f"--knots {validate_knots_csv(PIKA_6STEP_KNOTS)}", cmd_str)
                self.assertIn("--denoise 1", cmd_str)
                self.assertIn("--diff-diffusion off", cmd_str)
                self.assertIn("--ref <picture_1.png>:match", cmd_str)
                self.assertIn("--ref <video1_guide.mp4>", cmd_str)
                self.assertIn("--spark on", cmd_str)
                self.assertFalse(any(c["id"] == "reframe_lora_missing" for c in plan["conflicts"]))
                self.assertFalse(plan["has_errors"], f"Unexpected errors: {plan['conflicts']}")

            mroot_missing = self._make_mock_models_dir(Path(td) / "no_rf", include_reframe=False)
            req_miss = VideoGenReq(video_submode="inpaint", reframe_mode="outpaint", prompt="")
            plan_miss = compile_video_plan(req_miss, {"models_dir": str(mroot_missing)}, doc, is_preview=True)
            self.assertTrue(any(c["id"] == "reframe_lora_missing" and c["hard"] for c in plan_miss["conflicts"]))

    def test_reframe_endpoints_frame0_prepare_and_preview_cmd(self) -> None:
        import subprocess
        from unittest.mock import patch
        from fastapi.testclient import TestClient
        import studio.app as studio_app
        from studio.services.reframe_prep import _find_media_binary

        try:
            ffmpeg_bin = _find_media_binary("ffmpeg")
        except FileNotFoundError:
            self.skipTest("ffmpeg unavailable")

        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            src_mp4 = td_p / "tiny_src.mp4"
            subprocess.run(
                [
                    ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
                    "-f", "lavfi", "-i", "color=c=0x224466:s=128x224:r=24:d=0.4",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(src_mp4),
                ],
                check=True,
            )
            client = TestClient(studio_app.app)
            with patch("studio.services.reframe_service.OUTPUT_DIR", td_p / "outputs"), \
                 patch.object(studio_app, "OUTPUT_DIR", td_p / "outputs"):
                r0 = client.post("/api/reframe/frame0", json={"canvas_path": str(src_mp4)})
                self.assertEqual(r0.status_code, 200, r0.text)
                j0 = r0.json()
                self.assertTrue(j0["ok"])
                self.assertEqual(j0["width"], 128)
                self.assertEqual(j0["height"], 224)

                rp = client.post("/api/reframe/prepare", json={
                    "canvas_path": str(src_mp4),
                    "mode": "erase",
                    "regions": [{"x1": 10, "y1": 20, "x2": 60, "y2": 80, "start_frame": 0, "end_frame": 4}],
                })
                self.assertEqual(rp.status_code, 200, rp.text)
                jp = rp.json()
                self.assertTrue(jp["ok"])
                self.assertTrue(Path(jp["rough_cut_path"]).is_file())
                self.assertTrue(Path(jp["aligned_mask_path"]).is_file())
                self.assertTrue(Path(jp["video1_guide_path"]).is_file())
                self.assertIn("subject_definitions:", jp["suggested_prompt"])

            rpv = client.post("/api/preview-cmd", json={
                "task": "video",
                "mode": "pro",
                "params": {
                    "video_submode": "inpaint",
                    "reframe_mode": "outpaint",
                    "reframe_target_aspect": "16:9",
                    "prompt": "",
                },
            })
            self.assertEqual(rpv.status_code, 200, rpv.text)
            jpv = rpv.json()
            self.assertEqual(jpv["effective"]["reframe_mode"], "outpaint")
            self.assertIn("res_multistep", jpv["cmd_display"])

    def test_freehand_brush_eraser_and_dilation(self) -> None:
        from studio.services.reframe_prep import (
            _dilate_binary_mask_l,
            align_single_mask_spatial_32,
            rasterize_erase_regions_mask,
        )

        w, h = 256, 256
        diag_brush = {"shape": "brush", "points": [[32, 32], [224, 224]], "brush_size": 24, "blockify": False}
        free_mask = rasterize_erase_regions_mask([diag_brush], w, h, erase_pad_px=16)
        self.assertEqual(free_mask.getpixel((128, 128)), 255)
        self.assertEqual(free_mask.getpixel((224, 32)), 0)
        self.assertEqual(free_mask.getpixel((32, 224)), 0)

        rect_mask = rasterize_erase_regions_mask([{**diag_brush, "blockify": True}], w, h, erase_pad_px=16)
        self.assertEqual(rect_mask.getpixel((224, 32)), 255)

        free_aligned = align_single_mask_spatial_32(free_mask)
        rect_aligned = align_single_mask_spatial_32(rect_mask)
        free_white = sum(1 for v in free_aligned.tobytes() if v == 255)
        rect_white = sum(1 for v in rect_aligned.tobytes() if v == 255)
        self.assertLess(free_white, rect_white)

        # Eraser carves back protected center pixels cleanly.
        erased_mask = rasterize_erase_regions_mask(
            [diag_brush, {"shape": "eraser", "points": [[128, 128]], "brush_size": 40}],
            w,
            h,
        )
        self.assertEqual(erased_mask.getpixel((128, 128)), 0)
        self.assertEqual(erased_mask.getpixel((40, 40)), 255)

        # Dilation expands uniformly outward by radius_px without wrap-around.
        dot = Image.new("L", (128, 128), 0)
        dot.putpixel((64, 64), 255)
        dil = _dilate_binary_mask_l(dot, 24)
        self.assertEqual(dil.getpixel((64 - 24, 64)), 255)
        self.assertEqual(dil.getpixel((64 + 24, 64)), 255)
        self.assertEqual(dil.getpixel((64, 64 - 24)), 255)
        self.assertEqual(dil.getpixel((64, 64 + 24)), 255)
        self.assertEqual(dil.getpixel((64 - 25, 64)), 0)
        self.assertEqual(dil.getpixel((0, 0)), 0)

    def test_erase_brush_loop_fills_enclosed_holes_and_preserves_eraser(self) -> None:
        from studio.services.reframe_prep import rasterize_erase_regions_mask

        w, h = 256, 256
        closed_loop = {
            "shape": "brush",
            "points": [[60, 60], [190, 60], [190, 190], [60, 190], [60, 60]],
            "brush_size": 16,
            "blockify": False,
        }
        filled = rasterize_erase_regions_mask([closed_loop], w, h, fill_holes=True)
        # Enclosed center becomes solid 255 while border-connected exterior stays 0.
        self.assertEqual(filled.getpixel((125, 125)), 255)
        self.assertEqual(filled.getpixel((10, 10)), 0)

        # Post-brush eraser stroke still carves holes cleanly out of the filled region.
        carved = rasterize_erase_regions_mask(
            [closed_loop, {"shape": "eraser", "points": [[125, 125]], "brush_size": 28}],
            w,
            h,
            fill_holes=True,
        )
        self.assertEqual(carved.getpixel((125, 125)), 0)
        self.assertEqual(carved.getpixel((85, 85)), 255)
        self.assertEqual(carved.getpixel((10, 10)), 0)

    def test_replace_ref_prompts_and_h3_validation(self) -> None:
        from studio.h3_prompt_skill import resolve_h3_skill_route, validate_h3_prompt_output

        route = resolve_h3_skill_route(mode="video_multiref")
        ff = build_first_frame_edit_prompt(
            mode="erase",
            scene_description="a warm wooden cafe table",
            target_description="red aluminum soda can on the right",
            has_replace_ref=True,
        )
        self.assertIn("<Picture 1>", ff)
        self.assertIn("<Picture 2>", ff)
        self.assertNotIn("Do NOT redraw any person", ff)

        vid_with_p1 = build_reframe_ref2va_prompt(
            mode="erase",
            scene_description="a warm wooden cafe table",
            target_description="red aluminum soda can on the right",
            has_picture_ref=True,
            has_replace_ref=True,
        )
        self.assertTrue(validate_h3_prompt_output(vid_with_p1, route=route, eff_sec=5.0, req_beats=1)["ok"])
        for tag in ("<Picture 1>", "<Picture 2>", "<Video 1>", "<Subject 1>", "<Subject 2>"):
            self.assertIn(tag, vid_with_p1)
        self.assertNotIn("No unwanted person", vid_with_p1)

        vid_no_p1 = build_reframe_ref2va_prompt(
            mode="erase",
            scene_description="a warm wooden cafe table",
            target_description="red aluminum soda can on the right",
            has_picture_ref=False,
            has_replace_ref=True,
        )
        self.assertTrue(validate_h3_prompt_output(vid_no_p1, route=route, eff_sec=5.0, req_beats=1)["ok"])
        self.assertIn("<Picture 1>", vid_no_p1)
        self.assertIn("<Video 1>", vid_no_p1)
        self.assertNotIn("<Picture 2>", vid_no_p1)

    def test_compile_video_plan_reframe_with_replace_image(self) -> None:
        from studio.compilers.pipelines import compile_video_plan
        from studio.schemas import VideoGenReq

        doc = {
            "gpu_name": "Mock RTX 5090",
            "gpu_cc": 120,
            "vram_total_gb": 32.0,
            "vram_free_gb": 28.0,
            "commit_avail_gb": 64.0,
            "tela_version": "0.5.24",
            "tela_caps": {"res_multistep": True, "preview_taeh3": False},
        }
        with tempfile.TemporaryDirectory() as td:
            mroot = self._make_mock_models_dir(Path(td))
            req = VideoGenReq(
                video_submode="inpaint",
                reframe_mode="erase",
                reframe_auto_first_frame=True,
                reframe_replace_image="C:/mock/soda.png",
                prompt="",
            )
            plan = compile_video_plan(req, {"models_dir": str(mroot)}, doc, is_preview=True)
            cmd_str = " ".join(plan["cmd"])
            self.assertIn("--ref <picture_1.png>:match", cmd_str)
            self.assertIn("--ref C:/mock/soda.png", cmd_str)
            self.assertIn("--ref <video1_guide.mp4>", cmd_str)
            self.assertLess(cmd_str.index("<picture_1.png>:match"), cmd_str.index("C:/mock/soda.png"))
            self.assertLess(cmd_str.index("C:/mock/soda.png"), cmd_str.index("<video1_guide.mp4>"))

    def test_first_frame_completion_with_replace_ref_passes_two_refs(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import patch
        from studio.services.reframe_service import run_reframe_first_frame_completion

        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            Image.new("RGB", (64, 64), (128, 128, 128)).save(d / "rough_cut_f0.png")
            Image.new("RGB", (64, 64), (20, 40, 60)).save(d / "source_f0.png")
            mask_im = Image.new("L", (64, 64), 0)
            mask_im.paste(Image.new("L", (32, 32), 255), (0, 0))
            mask_im.save(d / "aligned_mask_f0.png")
            rep_img = d / "中文替换图.png"
            rgba_rep = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
            rgba_rep.paste(Image.new("RGBA", (32, 32), (220, 30, 30, 255)), (16, 16))
            rgba_rep.save(rep_img)

            prep_info = {
                "mode": "erase",
                "work_dir": str(d),
                "target_width": 64,
                "target_height": 64,
                "rough_cut_f0_path": str(d / "rough_cut_f0.png"),
                "aligned_mask_f0_path": str(d / "aligned_mask_f0.png"),
                "source_f0_path": str(d / "source_f0.png"),
                "replace_ref_image": str(rep_img),
                "scene_desc": "cafe desk",
                "target_desc": "red cup",
            }
            captured_req = {}

            def fake_compile(img_req, cfg, doc, **kwargs):
                captured_req["ref_images"] = list(img_req.ref_images)
                captured_req["prompt"] = img_req.prompt
                return {"has_errors": False, "cmd": ["tela.exe"], "effective": {"checkpoint": "h3_img"}}

            def fake_run(*args, **kwargs):
                Image.new("RGB", (64, 64), (180, 50, 50)).save(d / "picture_1_raw.png")
                return SimpleNamespace(returncode=0, stdout="", stderr="")

            import studio.app as studio_app
            with patch.object(studio_app, "scan_models_directory", return_value={"has_h3_image_dit": True, "available_dit": []}), \
                 patch.object(studio_app, "compile_image_plan", side_effect=fake_compile), \
                 patch("studio.services.reframe_service.scan_models_directory", return_value={"has_h3_image_dit": True, "available_dit": []}), \
                 patch("studio.services.reframe_service.compile_image_plan", side_effect=fake_compile), \
                 patch("studio.services.reframe_service.OUTPUT_DIR", d), \
                 patch.object(studio_app, "OUTPUT_DIR", d), \
                 patch("studio.services.reframe_service.subprocess.run", side_effect=fake_run):
                res = run_reframe_first_frame_completion(prep_info, {"models_dir": str(d)}, {"gpu_cc": 120})
            self.assertFalse(res["skipped"])
            self.assertEqual(len(captured_req["ref_images"]), 2)
            self.assertTrue(captured_req["ref_images"][0].endswith("h3_edit_canvas_f0.png:match"))
            self.assertTrue(captured_req["ref_images"][1].endswith("replace_ref.png"))
            self.assertIn("<Picture 2>", captured_req["prompt"])
            h3_canvas = Image.open(d / "h3_edit_canvas_f0.png").convert("RGB")
            self.assertEqual(h3_canvas.getpixel((8, 8)), (128, 128, 128))
            self.assertEqual(h3_canvas.getpixel((56, 56)), (20, 40, 60))
            staged_rep = Image.open(d / "replace_ref.png")
            self.assertEqual(staged_rep.mode, "RGB")
            self.assertEqual(staged_rep.getpixel((2, 2)), (245, 245, 245))
            self.assertEqual(staged_rep.getpixel((32, 32)), (220, 30, 30))

    def test_reframe_ai_endpoints_and_fallback_repair(self) -> None:
        import json as _json
        import subprocess
        from unittest.mock import patch
        from fastapi.testclient import TestClient
        import studio.app as studio_app
        from studio.services.reframe_prep import _find_media_binary

        try:
            ffmpeg_bin = _find_media_binary("ffmpeg")
        except FileNotFoundError:
            self.skipTest("ffmpeg unavailable")

        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            src_mp4 = td_p / "tiny_src.mp4"
            rep_png = td_p / "rep.png"
            Image.new("RGB", (64, 64), (200, 40, 40)).save(rep_png)
            subprocess.run(
                [
                    ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
                    "-f", "lavfi", "-i", "color=c=0x224466:s=128x128:r=24:d=0.4",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(src_mp4),
                ],
                check=True,
            )
            client = TestClient(studio_app.app)
            fake_cfg = {"llm_provider": "api", "llm_api_base": "http://127.0.0.1:1234/v1", "llm_api_key": "k", "llm_model": "vision-m"}
            good_payload = _json.dumps({
                "scene_desc": "dim blue stage",
                "target_desc": "red cup from reference",
                "first_frame_prompt": "Integrate <Picture 2> seamlessly into the flat grey masked region of <Picture 1> matching lighting and perspective.",
                "video_prompt": build_reframe_ref2va_prompt(
                    mode="erase", scene_description="dim blue stage", target_description="red cup", has_picture_ref=True, has_replace_ref=True
                ),
                "summary_zh": "已识别替换物并编译双词",
            })
            bad_payload = _json.dumps({
                "scene_desc": "dim blue stage",
                "target_desc": "empty blue stage floor",
                "first_frame_prompt": "subject_definitions:\nleaked video header",
                "video_prompt": "broken video prompt without headers",
                "summary_zh": "已校准格式",
            })

            with patch.object(studio_app, "load_config", return_value=fake_cfg), \
                 patch.object(studio_app, "_llm_configured", return_value=True), \
                 patch.object(studio_app, "_invoke_llm_chat", return_value=(good_payload, "vision-m")):
                ra = client.post("/api/reframe/ai-analyze", json={
                    "canvas_path": str(src_mp4),
                    "mode": "erase",
                    "regions": [{"shape": "brush", "points": [[20, 20], [80, 80]], "brush_size": 16}],
                    "replace_ref_image": str(rep_png),
                    "has_picture_ref": True,
                })
                self.assertEqual(ra.status_code, 200, ra.text)
                ja = ra.json()
                self.assertTrue(ja["ok"])
                self.assertTrue(ja["has_replace_ref"])
                self.assertTrue(ja["h3_validation"]["ok"])
                self.assertIn("<Picture 2>", ja["first_frame_prompt"])
                self.assertIn("<Picture 2>", ja["video_prompt"])

            with patch.object(studio_app, "load_config", return_value=fake_cfg), \
                 patch.object(studio_app, "_llm_configured", return_value=True), \
                 patch.object(studio_app, "_invoke_llm_chat", return_value=(bad_payload, "vision-m")):
                rp = client.post("/api/reframe/ai-polish", json={
                    "canvas_path": str(src_mp4),
                    "mode": "erase",
                    "scene_desc": "蓝色舞台",
                    "target_desc": "改成空地板",
                    "has_picture_ref": True,
                })
                self.assertEqual(rp.status_code, 200, rp.text)
                jp = rp.json()
                self.assertTrue(jp["ok"])
                self.assertTrue(jp["h3_validation"]["ok"])
                self.assertTrue(jp["h3_validation"]["repaired"])
                self.assertTrue(jp["h3_validation"]["first_frame_repaired"])
                self.assertNotIn("subject_definitions:", jp["first_frame_prompt"])

            leak_payload = _json.dumps({
                "scene_desc": "peach orchard behind woman in white hanfu",
                "target_desc": "colorful inflatable tube men in the red-highlighted area",
                "first_frame_prompt": "Edit the right half of <Picture 1> by placing <Picture 2> into the red-highlighted masked regions.",
                "video_prompt": build_reframe_ref2va_prompt(
                    mode="erase",
                    scene_description="peach orchard",
                    target_description="colorful inflatable tube men on the right half",
                    has_picture_ref=True,
                    has_replace_ref=True,
                ),
                "summary_zh": "含拼图元词测试",
            })
            with patch.object(studio_app, "load_config", return_value=fake_cfg), \
                 patch.object(studio_app, "_llm_configured", return_value=True), \
                 patch.object(studio_app, "_invoke_llm_chat", return_value=(leak_payload, "vision-m")):
                rl = client.post("/api/reframe/ai-analyze", json={
                    "canvas_path": str(src_mp4),
                    "mode": "erase",
                    "regions": [{"shape": "brush", "points": [[20, 20], [80, 80]], "brush_size": 16}],
                    "replace_ref_image": str(rep_png),
                    "has_picture_ref": True,
                })
                self.assertEqual(rl.status_code, 200, rl.text)
                jl = rl.json()
                self.assertTrue(jl["ok"])
                self.assertTrue(jl["h3_validation"]["repaired"])
                self.assertTrue(jl["h3_validation"]["first_frame_repaired"])
                for bad_tok in ("right half", "red-highlighted", "side-by-side"):
                    self.assertNotIn(bad_tok, jl["first_frame_prompt"].lower())
                    self.assertNotIn(bad_tok, jl["video_prompt"].lower())
                    self.assertNotIn(bad_tok, jl["target_desc"].lower())

            # All-erased mask returns HTTP 400 cleanly.
            with patch("studio.services.reframe_service.OUTPUT_DIR", td_p / "outputs"), \
                 patch.object(studio_app, "OUTPUT_DIR", td_p / "outputs"):
                r_empty = client.post("/api/reframe/prepare", json={
                    "canvas_path": str(src_mp4),
                    "mode": "erase",
                    "regions": [
                        {"shape": "brush", "points": [[60, 60]], "brush_size": 12},
                        {"shape": "eraser", "points": [[60, 60]], "brush_size": 40},
                    ],
                })
                self.assertEqual(r_empty.status_code, 400)

    def test_first_frame_completion_merges_full_env_and_strips_ansi_error(self) -> None:
        import os
        from types import SimpleNamespace
        from unittest.mock import patch
        import studio.app as studio_app
        from studio.services.reframe_service import run_reframe_first_frame_completion

        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            tool_dir = d / "media_tools"
            tool_dir.mkdir()
            fake_ffmpeg = tool_dir / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
            fake_ffprobe = tool_dir / ("ffprobe.exe" if os.name == "nt" else "ffprobe")
            fake_ffmpeg.write_bytes(b"")
            fake_ffprobe.write_bytes(b"")

            Image.new("RGB", (64, 64), (128, 128, 128)).save(d / "rough_cut_f0.png")
            Image.new("RGB", (64, 64), (20, 40, 60)).save(d / "source_f0.png")
            Image.new("L", (64, 64), 255).save(d / "aligned_mask_f0.png")
            prep_info = {
                "mode": "outpaint",
                "work_dir": str(d),
                "target_width": 64,
                "target_height": 64,
                "rough_cut_f0_path": str(d / "rough_cut_f0.png"),
                "aligned_mask_f0_path": str(d / "aligned_mask_f0.png"),
                "source_f0_path": str(d / "source_f0.png"),
                "scene_desc": "quiet hall",
                "target_desc": "",
            }

            captured_env: dict[str, str] = {}
            captured_cmd: list[str] = []

            def fake_find(name: str, **_kw):
                if name == "ffmpeg":
                    return str(fake_ffmpeg)
                if name == "ffprobe":
                    return str(fake_ffprobe)
                return ""

            def fake_run_ok(cmd, **kwargs):
                captured_cmd.clear()
                captured_cmd.extend(cmd)
                captured_env.clear()
                captured_env.update(kwargs.get("env") or {})
                Image.new("RGB", (64, 64), (90, 90, 90)).save(d / "picture_1_raw.png")
                return SimpleNamespace(returncode=0, stdout="", stderr="")

            def fake_run_fail(*args, **kwargs):
                bar = "\u2580" * 40
                raw_err = (
                    f"\x1b[38;2;244;239;231m{bar}\x1b[0m  -> picture_1_raw.png  (enc -- · dit -- · dec --)\n"
                    f"\x1b[38;2;244;239;231m{bar}\x1b[0m\n"
                    f"\x1b[38;2;132;127;122m{bar}\x1b[0m\x1b[K\n"
                    "\x1b[Ktela: tokenizer not found: pass --tokenizer <dir> pointing to qwen2-tokenizer"
                )
                return SimpleNamespace(returncode=1, stdout="", stderr=raw_err)

            def fake_compile(*_args, **_kwargs):
                return {"has_errors": False, "cmd": ["tela.exe", "render", "--preview", "on"], "effective": {"checkpoint": "h3_img"}}

            with patch.dict(os.environ, {"REFRAME_TEST_SENTINEL": "keep-me", "TELA_PREVIEW_PROTO": "ansi"}, clear=False):
                os.environ.pop("TELA_FFMPEG", None)
                os.environ.pop("TELA_FFPROBE", None)
                with patch.object(studio_app, "scan_models_directory", return_value={"has_h3_image_dit": True, "available_dit": []}), \
                     patch.object(studio_app, "compile_image_plan", side_effect=fake_compile), \
                     patch.object(studio_app, "find_tool", side_effect=fake_find), \
                     patch.object(studio_app, "inject_nvidia_cuda_paths", return_value=[]), \
                     patch.object(studio_app, "OUTPUT_DIR", d), \
                     patch("studio.services.reframe_service.scan_models_directory", return_value={"has_h3_image_dit": True, "available_dit": []}), \
                     patch("studio.services.reframe_service.compile_image_plan", side_effect=fake_compile), \
                     patch("studio.services.reframe_service.find_tool", side_effect=fake_find), \
                     patch("studio.services.reframe_service.inject_nvidia_cuda_paths", return_value=[]), \
                     patch("studio.services.reframe_service.OUTPUT_DIR", d), \
                     patch("studio.services.reframe_service.subprocess.run", side_effect=fake_run_ok):
                    res = run_reframe_first_frame_completion(prep_info, {"models_dir": str(d)}, {"gpu_cc": 120})
                self.assertFalse(res["skipped"])
                self.assertIn("--preview", captured_cmd)
                self.assertEqual(captured_cmd[captured_cmd.index("--preview") + 1], "off")
                self.assertEqual(captured_env.get("REFRAME_TEST_SENTINEL"), "keep-me")
                self.assertEqual(captured_env.get("NO_COLOR"), "1")
                self.assertNotIn("TELA_PREVIEW_PROTO", captured_env)
                self.assertEqual(captured_env.get("TELA_FFMPEG"), str(fake_ffmpeg))
                self.assertEqual(captured_env.get("TELA_FFPROBE"), str(fake_ffprobe))
                path_parts = [p for p in captured_env.get("PATH", "").split(os.pathsep) if p]
                self.assertIn(str(tool_dir), path_parts)
                self.assertEqual(path_parts[0], str(tool_dir))

                with patch.object(studio_app, "scan_models_directory", return_value={"has_h3_image_dit": True, "available_dit": []}), \
                     patch.object(studio_app, "compile_image_plan", side_effect=fake_compile), \
                     patch.object(studio_app, "find_tool", side_effect=fake_find), \
                     patch.object(studio_app, "inject_nvidia_cuda_paths", return_value=[]), \
                     patch.object(studio_app, "OUTPUT_DIR", d), \
                     patch("studio.services.reframe_service.scan_models_directory", return_value={"has_h3_image_dit": True, "available_dit": []}), \
                     patch("studio.services.reframe_service.compile_image_plan", side_effect=fake_compile), \
                     patch("studio.services.reframe_service.find_tool", side_effect=fake_find), \
                     patch("studio.services.reframe_service.inject_nvidia_cuda_paths", return_value=[]), \
                     patch("studio.services.reframe_service.OUTPUT_DIR", d), \
                     patch("studio.services.reframe_service.subprocess.run", side_effect=fake_run_fail):
                    with self.assertRaises(RuntimeError) as ctx:
                        run_reframe_first_frame_completion(prep_info, {"models_dir": str(d)}, {"gpu_cc": 120})
                msg = str(ctx.exception)
                self.assertIn("tela: tokenizer not found", msg)
                self.assertNotIn("\u2580", msg)
                self.assertNotIn("\x1b", msg)

    def test_task_manager_run_cmd_sets_tela_ffprobe_env(self) -> None:
        import io
        import os
        from unittest.mock import patch
        import studio.app as studio_app
        from studio.runtime import TaskManager

        with tempfile.TemporaryDirectory() as td:
            tool_dir = Path(td) / "bin_tools"
            tool_dir.mkdir()
            fake_ffmpeg = tool_dir / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
            fake_ffprobe = tool_dir / ("ffprobe.exe" if os.name == "nt" else "ffprobe")
            fake_ffmpeg.write_bytes(b"")
            fake_ffprobe.write_bytes(b"")

            captured_env: dict[str, str] = {}

            class _FakeProc:
                def __init__(self) -> None:
                    self.stdout = io.StringIO("")

                def poll(self):
                    return 0

                def wait(self):
                    return 0

                def terminate(self):
                    return None

            def fake_popen(_cmd, **kwargs):
                captured_env.clear()
                captured_env.update(kwargs.get("env") or {})
                return _FakeProc()

            def fake_find(name: str, **_kw):
                if name == "ffmpeg":
                    return str(fake_ffmpeg)
                if name == "ffprobe":
                    return str(fake_ffprobe)
                return ""

            mgr = TaskManager()
            with patch.dict(os.environ, {"TM_SENTINEL": "alive"}, clear=False):
                os.environ.pop("TELA_FFMPEG", None)
                os.environ.pop("TELA_FFPROBE", None)
                with patch.object(studio_app, "find_tool", side_effect=fake_find), \
                     patch.object(studio_app, "inject_nvidia_cuda_paths", return_value=[]), \
                     patch.object(studio_app, "subprocess") as mock_sub:
                    mock_sub.PIPE = -1
                    mock_sub.STDOUT = -2
                    mock_sub.CREATE_NO_WINDOW = 0x08000000
                    mock_sub.Popen.side_effect = fake_popen
                    with patch("studio.runtime.find_tool", side_effect=fake_find), \
                         patch("studio.runtime.inject_nvidia_cuda_paths", return_value=[]):
                        rc = mgr.run_cmd(["tela.exe", "--version"], env={"TELA_MODELS": "X"})
            self.assertEqual(rc, 0)
            self.assertEqual(captured_env.get("TM_SENTINEL"), "alive")
            self.assertEqual(captured_env.get("TELA_MODELS"), "X")
            self.assertEqual(captured_env.get("TELA_FFMPEG"), str(fake_ffmpeg))
            self.assertEqual(captured_env.get("TELA_FFPROBE"), str(fake_ffprobe))
            path_parts = [p for p in captured_env.get("PATH", "").split(os.pathsep) if p]
            self.assertIn(str(tool_dir), path_parts)
            self.assertEqual(path_parts[0], str(tool_dir))


if __name__ == "__main__":
    unittest.main()
