# -*- coding: utf-8 -*-
"""Comprehensive regression tests for Tela Studio v0.5.3 backend features (Tasks 1-8)."""

from __future__ import annotations

import json
import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

from studio import app as studio_app
from studio import compilers, runtime, schemas, services
from studio.compilers import media_grid, pipelines
from studio.services import comfy_llm, generation_runner, media_gallery


def _write_dummy_safetensors(path: Path, meta: dict | None = None, tensors: dict | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    header_obj = dict(tensors or {})
    if meta is not None:
        header_obj["__metadata__"] = meta
    max_end = 0
    for k, val in header_obj.items():
        if k == "__metadata__" or not isinstance(val, dict):
            continue
        offs = val.get("data_offsets")
        if isinstance(offs, list) and len(offs) == 2 and isinstance(offs[1], int):
            max_end = max(max_end, offs[1])
    raw = json.dumps(header_obj, ensure_ascii=False).encode("utf-8")
    pad = max(max_end, 16)
    with open(path, "wb") as f:
        f.write(struct.pack("<Q", len(raw)))
        f.write(raw)
        f.write(b"\x00" * pad)


def _write_dit(path: Path, *, audio: bool = True, pdd_steps: int = 0) -> None:
    tensors = {
        "adaln_t_table": {"dtype": "BF16", "shape": [1], "data_offsets": [0, 2]},
        "blocks.0.qweight": {"dtype": "I8", "shape": [1], "data_offsets": [0, 1]},
    }
    if audio:
        tensors["audio_proj.weight"] = {"dtype": "BF16", "shape": [1], "data_offsets": [0, 2]}
    meta = {"pdd_steps": str(pdd_steps)} if pdd_steps > 0 else None
    _write_dummy_safetensors(path, meta=meta, tensors=tensors)
    with open(path, "r+b") as f:
        f.truncate(12 * 1024 * 1024)


def _write_support_models(mdir: Path) -> None:
    te = mdir / "text_encoders" / "qwen3vl_32b_minimax_h3_int8_convrot.safetensors"
    _write_dummy_safetensors(te, tensors={"model.layers.0.qweight": {"dtype": "I8", "shape": [1], "data_offsets": [0, 1]}})
    with open(te, "r+b") as f:
        f.truncate(105 * 1024 * 1024)

    vvae = mdir / "vae" / "minimax_h3_video_vae_int8_convrot.safetensors"
    _write_dummy_safetensors(vvae, tensors={"encoder.conv_in.weight": {"dtype": "BF16", "shape": [1], "data_offsets": [0, 2]}})
    with open(vvae, "r+b") as f:
        f.truncate(6 * 1024 * 1024)

    avae = mdir / "vae" / "minimax_h3_audio_vae_fp32.safetensors"
    _write_dummy_safetensors(avae, tensors={"decoder.conv.weight": {"dtype": "F32", "shape": [1], "data_offsets": [0, 4]}})
    with open(avae, "r+b") as f:
        f.truncate(6 * 1024 * 1024)

    ivae = mdir / "vae" / "minimax_h3_image_vae_fp16.safetensors"
    _write_dummy_safetensors(ivae, tensors={"encoder.conv_in.weight": {"dtype": "BF16", "shape": [1], "data_offsets": [0, 2]}})
    with open(ivae, "r+b") as f:
        f.truncate(6 * 1024 * 1024)


def _dummy_doc() -> dict:
    return {
        "tela_exists": True,
        "tela_version": "0.5.22",
        "abi_version": 5,
        "gpu_device": 0,
        "gpu_count": 1,
        "gpu_name": "NVIDIA GeForce RTX 4090",
        "gpu_cc": 89,
        "cc_supported": True,
        "is_blackwell": False,
        "recommended_precision": "int8",
        "vram_total_gb": 24.0,
        "vram_free_gb": 22.0,
        "system_ram_gb": 64.0,
        "cublas_ok": True,
        "ffmpeg_ok": True,
        "ffprobe_ok": True,
        "tela_caps": {
            "upscaler": True,
            "ram_budget": True,
            "spill_dir": True,
            "res_2s": True,
            "swiglu_quant": True,
            "audio_window": True,
            "relayvsr_x4": True,
            "latent_upscaler": True,
            "selflift": True,
            "controlnet": True,
            "dial": True,
            "ref_match_max": True,
            "ref_prompt_only": True,
            "spark_reblock_reuse": True,
            "turing_sm75": True,
            "shots_upscaler_fixed": True,
            "vae_video_dec_fp16": True,
            "text_w4a16": True,
            "preview_taeh3": True,
            "quantize_v2_mixed": True,
        },
    }


def _dummy_cfg(mdir: Path) -> dict:
    return {
        "models_dir": str(mdir),
        "comfyui_fallback": False,
        "extra_models_dirs": [],
        "vram_policy": "auto",
        "vram_budget_mode": "recommended",
        "text_quant": "auto",
        "preview_mode": "auto",
    }


def _flag_val(cmd: list[str], flag: str) -> str:
    idx = cmd.index(flag)
    return cmd[idx + 1]


class V053ImageResolutionAndSparkTests(unittest.TestCase):
    def test_7_mp_tiers_all_32_aligned_and_spark_threshold(self):
        tiers = ("1mp", "2mp", "4mp", "6mp", "8mp", "12mp", "16mp")
        aspects = ("9:16", "3:4", "4:3", "16:9", "21:9", "1:1")
        for mp in tiers:
            for asp in aspects:
                self.assertIn((asp, mp), media_grid.IMAGE_SIZE_MAP)
                sz = media_grid.resolve_image_size(asp, mp)
                self.assertEqual(sz, media_grid.IMAGE_SIZE_MAP[(asp, mp)])
                self.assertEqual(media_grid.resolve_image_size(asp, mp.upper()), sz)
                w, h = [int(x) for x in sz.split("x")]
                self.assertEqual((w % 32, h % 32), (0, 0), f"Not 32-aligned: {(asp, mp)} -> {sz}")
                self.assertLessEqual(w * h, 16_820_000)

        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "models"
            _write_support_models(mdir)
            _write_dit(mdir / "diffusion_models" / "minimax_h3_image_v1_int8.safetensors", audio=False, pdd_steps=6)
            cfg = _dummy_cfg(mdir)
            doc = _dummy_doc()

            # <= 6MP: no --spark on
            for mp in ("1mp", "2mp", "4mp", "6mp"):
                plan = studio_app.compile_image_plan(
                    studio_app.ImageGenReq(prompt="scenic valley", aspect="16:9", megapixels=mp),
                    cfg,
                    doc,
                    is_preview=True,
                )
                self.assertNotIn("--spark", plan["cmd"], mp)

            # >= 8MP: --spark on emitted cleanly
            for mp in ("8mp", "12mp", "16mp"):
                plan = studio_app.compile_image_plan(
                    studio_app.ImageGenReq(prompt="scenic valley", aspect="16:9", megapixels=mp),
                    cfg,
                    doc,
                    is_preview=True,
                )
                self.assertIn("--spark", plan["cmd"], mp)
                self.assertEqual(_flag_val(plan["cmd"], "--spark"), "on")

            # Large custom size >= 7.5MP enables --spark on; explicit --spark off overrides cleanly
            plan_cust = studio_app.compile_image_plan(
                studio_app.ImageGenReq(prompt="scenic valley", aspect="custom", size="3072x3072"),
                cfg,
                doc,
                is_preview=True,
            )
            self.assertEqual(_flag_val(plan_cust["cmd"], "--spark"), "on")

            plan_override = studio_app.compile_image_plan(
                studio_app.ImageGenReq(prompt="scenic valley", aspect="16:9", megapixels="16mp", extra_args="--spark off"),
                cfg,
                doc,
                is_preview=True,
            )
            self.assertEqual(_flag_val(plan_override["cmd"], "--spark"), "off")


class V053BakedFastCheckpointTests(unittest.TestCase):
    def test_baked_fast_ckpt_helpers_and_no_lora_exemption(self):
        self.assertTrue(media_grid._infer_is_baked_fast_ckpt("minimax_h3_fl2va_6step_turbo.safetensors"))
        self.assertEqual(media_grid._infer_baked_fast_default_steps("minimax_h3_fl2va_6step_turbo.safetensors"), 6)
        self.assertTrue(media_grid._infer_is_baked_fast_ckpt("minimax_h3_ref2va_4step_distill.safetensors"))
        self.assertEqual(media_grid._infer_baked_fast_default_steps("minimax_h3_ref2va_4step_distill.safetensors"), 4)
        self.assertTrue(media_grid._infer_is_baked_fast_ckpt("minimax_h3_fl2va_turbo_int8.safetensors"))
        self.assertEqual(media_grid._infer_baked_fast_default_steps("minimax_h3_fl2va_turbo_int8.safetensors"), 8)
        self.assertTrue(media_grid._infer_is_baked_fast_ckpt("minimax_h3_ref2va_pika_int8.safetensors"))
        self.assertEqual(media_grid._infer_baked_fast_default_steps("minimax_h3_ref2va_pika_int8.safetensors"), 6)
        self.assertFalse(media_grid._infer_is_baked_fast_ckpt("minimax_h3_image_v1_int4.safetensors"))
        self.assertFalse(media_grid._infer_is_baked_fast_ckpt("minimax_h3_fl2va_pruned_int8_convrot.safetensors"))

        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "models"
            _write_support_models(mdir)
            _write_dit(mdir / "diffusion_models" / "minimax_h3_fl2va_6step_turbo.safetensors")
            _write_dit(mdir / "diffusion_models" / "minimax_h3_ref2va_4step_distill.safetensors")
            _write_dit(mdir / "diffusion_models" / "minimax_h3_fl2va_8step_turbo.safetensors")
            cfg = _dummy_cfg(mdir)
            doc = _dummy_doc()

            # Auto steps without LoRA emit 6 / 4 / 8 + --cfg 1.0, and zero native_too_few_steps error
            for ckpt, exp_steps in (
                ("minimax_h3_fl2va_6step_turbo.safetensors", 6),
                ("minimax_h3_ref2va_4step_distill.safetensors", 4),
                ("minimax_h3_fl2va_8step_turbo.safetensors", 8),
            ):
                p_auto = studio_app.compile_video_plan(
                    studio_app.VideoGenReq(checkpoint=ckpt, lora="none", prompt="Running fox"),
                    cfg,
                    doc,
                    is_preview=True,
                )
                self.assertFalse(p_auto["has_errors"], (ckpt, p_auto["conflicts"]))
                self.assertEqual(_flag_val(p_auto["cmd"], "--steps"), str(exp_steps))
                self.assertEqual(_flag_val(p_auto["cmd"], "--cfg"), "1.0")

                p_explicit = studio_app.compile_video_plan(
                    studio_app.VideoGenReq(checkpoint=ckpt, lora="none", steps=exp_steps, prompt="Running fox"),
                    cfg,
                    doc,
                    is_preview=True,
                )
                self.assertFalse(
                    any(c["id"] == "native_too_few_steps" for c in p_explicit["conflicts"]),
                    p_explicit["conflicts"],
                )


class V053SourceSizeFollowTests(unittest.TestCase):
    def test_grid_size_for_source_and_independent_modes(self):
        # Exact 32-multiple preserved without resizing
        self.assertEqual(pipelines._grid_size_for_source(1024, 1536), (1024, 1536))
        # Non-32 source upscaled to nearest grid without downscaling
        gw, gh = pipelines._grid_size_for_source(1000, 1500)
        self.assertEqual((gw % 32, gh % 32), (0, 0))
        self.assertGreaterEqual(gw, 1000)
        self.assertGreaterEqual(gh, 1500)
        # > 16.82MP source safely clamped under ceiling while preserving aspect
        cw, ch = pipelines._grid_size_for_source(6000, 4000)
        self.assertEqual((cw % 32, ch % 32), (0, 0))
        self.assertLessEqual(cw * ch, 16_820_000)
        self.assertAlmostEqual(cw / ch, 1.5, delta=0.05)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mdir = root / "models"
            _write_support_models(mdir)
            _write_dit(mdir / "diffusion_models" / "minimax_h3_image_v1_int8.safetensors", audio=False, pdd_steps=6)
            cfg = _dummy_cfg(mdir)
            doc = _dummy_doc()

            ref_img = root / "portrait_1000x1500.png"
            Image.new("RGB", (1000, 1500), (120, 80, 60)).save(ref_img)
            canvas_img = root / "canvas_1920x1080.png"
            Image.new("RGB", (1920, 1080), (40, 90, 140)).save(canvas_img)

            # Missing reference with aspect="source" or mp="source" -> L1 hard conflict
            p_missing = studio_app.compile_image_plan(
                studio_app.ImageGenReq(prompt="test", aspect="source", megapixels="source"),
                cfg,
                doc,
                is_preview=True,
            )
            c_miss = next((c for c in p_missing["conflicts"] if c["id"] == "source_size_requires_ref"), None)
            self.assertIsNotNone(c_miss)
            self.assertTrue(c_miss["hard"])
            self.assertEqual(c_miss["layer"], "L1")

            # Both source -> grid size + resize_back_to_source=True + source_size recorded
            p_both = studio_app.compile_image_plan(
                studio_app.ImageGenReq(
                    prompt="test",
                    aspect="source",
                    megapixels="source",
                    ref_images=[f"{ref_img}:0.92mp"],
                ),
                cfg,
                doc,
                is_preview=True,
            )
            self.assertFalse(p_both["has_errors"], p_both["conflicts"])
            self.assertEqual(p_both["effective"]["source_size"], "1000x1500")
            self.assertTrue(p_both["effective"]["resize_back_to_source"])

            # Only aspect=source + mp=4mp -> 32-aligned at ~4MP, resize_back_to_source=False
            p_asp = studio_app.compile_image_plan(
                studio_app.ImageGenReq(prompt="test", aspect="原图", megapixels="4mp", ref_image=str(ref_img)),
                cfg,
                doc,
                is_preview=True,
            )
            aw, ah = [int(x) for x in p_asp["effective"]["size"].split("x")]
            self.assertEqual((aw % 32, ah % 32), (0, 0))
            self.assertAlmostEqual(aw / ah, 1000.0 / 1500.0, delta=0.05)
            self.assertAlmostEqual((aw * ah) / 1_000_000.0, 4.0, delta=0.5)
            self.assertFalse(p_asp["effective"]["resize_back_to_source"])

            # Only mp=source + aspect=16:9 -> 32-aligned 16:9 at ~1.5MP, resize_back_to_source=False
            p_mp = studio_app.compile_image_plan(
                studio_app.ImageGenReq(prompt="test", aspect="16:9", megapixels="original", ref_image=str(ref_img)),
                cfg,
                doc,
                is_preview=True,
            )
            mw, mh = [int(x) for x in p_mp["effective"]["size"].split("x")]
            self.assertEqual((mw % 32, mh % 32), (0, 0))
            self.assertAlmostEqual(mw / mh, 16.0 / 9.0, delta=0.08)
            self.assertAlmostEqual((mw * mh) / 1_000_000.0, 1.5, delta=0.3)
            self.assertFalse(p_mp["effective"]["resize_back_to_source"])

            # canvas_path takes precedence over ref_images
            req_cv = studio_app.ImageGenReq(prompt="test", canvas_path=str(canvas_img), ref_image=str(ref_img))
            self.assertEqual(pipelines._source_reference_dimensions(req_cv), (1920, 1080))

    def test_worker_gen_image_resizes_back_with_lanczos(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out_dir = root / "outputs"
            mdir = root / "models"
            _write_support_models(mdir)
            _write_dit(mdir / "diffusion_models" / "minimax_h3_image_v1_int8.safetensors", audio=False, pdd_steps=6)
            ref_img = root / "src_1000x1500.png"
            Image.new("RGB", (1000, 1500), (200, 100, 50)).save(ref_img)

            def _fake_exec(plan, cfg, tela_out, final_out, is_staged, **kw):
                w, h = [int(x) for x in plan["effective"]["size"].split("x")]
                final_out.parent.mkdir(parents=True, exist_ok=True)
                Image.new("RGB", (w, h), (90, 180, 110)).save(final_out)
                return 0

            tm = runtime.TaskManager()
            with (
                patch.object(studio_app, "OUTPUT_DIR", out_dir),
                patch.object(studio_app, "TASKS", tm),
                patch.object(studio_app, "enforce_task_integrity_or_raise", return_value=None),
                patch.object(generation_runner, "_execute_planned_tela_cmds", side_effect=_fake_exec),
            ):
                res = generation_runner._worker_gen_image(
                    studio_app.ImageGenReq(
                        prompt="sunlit street",
                        aspect="source",
                        megapixels="source",
                        ref_image=str(ref_img),
                        out_name="source_test",
                    ),
                    _dummy_cfg(mdir),
                    _dummy_doc(),
                )
            self.assertEqual(res["size"], "1000x1500")
            out_file = Path(res["path"])
            with Image.open(out_file) as final_im:
                self.assertEqual(final_im.size, (1000, 1500))
            meta = json.loads(out_file.with_suffix(".meta.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["source_size"], "1000x1500")
            self.assertTrue(meta["resized_to_source"])
            self.assertTrue(any("已按原图像素输出" in ln for ln in tm.history))


class V053LlmPromptRulesTests(unittest.TestCase):
    def test_image_caption_language_rule_and_video_dialogue_rule(self):
        rule_zh = comfy_llm._image_caption_language_rule("zh-CN")
        rule_tw = comfy_llm._image_caption_language_rule("zh-TW")
        rule_en = comfy_llm._image_caption_language_rule("en")
        self.assertIn("SAME language", rule_zh)
        self.assertIn("Simplified Chinese", rule_zh)
        self.assertIn("Traditional Chinese", rule_tw)
        self.assertIn("English", rule_en)
        self.assertIs(studio_app._image_caption_language_rule, comfy_llm._image_caption_language_rule)

        # Video dialogue rule must NOT invent dialogue when none is requested
        vrules = comfy_llm._build_h3_video_prompt_rules(5.0, 1)
        self.assertIn("(S1) says: <d>[Language] verbatim line</d>", vrules)
        self.assertIn("omit <d>", vrules)
        self.assertIn("one speaker per shot", vrules)
        self.assertIn("NEVER translate", vrules)

        # run_ai_write_prompt and run_polish_prompt (image mode) append same-language rule
        captured: list[dict] = []

        def _fake_post(url, headers, payload, timeout=90):
            captured.append(payload)
            return SimpleNamespace(
                ok=True,
                status_code=200,
                text="",
                json=lambda: {"choices": [{"message": {"content": "柔和日光下的肖像摄影。"}}]},
            )

        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td)
            up_dir = out_dir / "uploads"
            up_dir.mkdir(parents=True)
            p1 = up_dir / "ref.png"
            Image.new("RGB", (64, 64), (10, 20, 30)).save(p1)

            with (
                patch.object(studio_app, "OUTPUT_DIR", out_dir),
                patch.object(studio_app, "load_config", return_value={"llm_api_base": "https://ex.test/v1", "llm_api_key": "k", "llm_model": "m"}),
                patch.object(studio_app, "_post_chat_completion", side_effect=_fake_post),
            ):
                comfy_llm.run_ai_write_prompt(
                    schemas.AiWritePromptReq(mode="image", images=[str(p1)], user_text="胶片人像", language="zh-CN")
                )
                comfy_llm.run_polish_prompt(
                    schemas.PolishPromptReq(mode="image", raw_text="胶片人像")
                )
        self.assertEqual(len(captured), 2)
        self.assertIn("SAME language", captured[0]["messages"][0]["content"])
        self.assertIn("Simplified Chinese", captured[0]["messages"][0]["content"])
        self.assertIn("SAME language", captured[1]["messages"][0]["content"])


class V053StepDescAndElapsedLogTests(unittest.TestCase):
    def test_step_desc_from_cmd_and_task_elapsed_logs(self):
        self.assertEqual(pipelines._step_desc_from_cmd(["tela", "render", "--steps", "8"]), "8步")
        self.assertEqual(pipelines._step_desc_from_cmd(["tela", "render", "--knots", media_grid.PIKA_6STEP_KNOTS]), "6步(Sigmas)")
        self.assertEqual(pipelines._step_desc_from_cmd(["tela", "render", "--frames", "1"]), "自动步")

        tm = runtime.TaskManager()
        with tempfile.TemporaryDirectory() as td:
            dbg = Path(td) / "debug.log"
            with patch.object(studio_app, "DEBUG_LOG_FILE", dbg):
                res_q = tm.run_queued_render({"id": "t1", "kind": "video", "title": "测试视频 (8步)", "_fn": lambda: {"ok": True}, "_args": ()})
                self.assertEqual(res_q["status"], "done")
                self.assertTrue(any("✅ 任务完成：测试视频 (8步)（总耗时 " in ln for ln in tm.history), list(tm.history))

                # Also verify start_task maintenance wrapper completion log
                done_ev = []

                def _maint():
                    done_ev.append(True)
                    return {"ok": True}

                with patch.object(studio_app, "QUEUE_CTRL", None):
                    tm.start_task("maintenance", "维护测试", _maint)
                    import time as _t
                    for _ in range(50):
                        if not tm.running and done_ev:
                            break
                        _t.sleep(0.02)
                self.assertTrue(any("✅ 任务完成：维护测试（总耗时 " in ln for ln in tm.history), list(tm.history))

        # Queued video task title includes step count when available
        title = generation_runner._render_task_base_title("video", schemas.VideoGenReq(seconds=5.0), step_desc="8步")
        self.assertIn("8步", title)

        # _worker_gen_video render log includes `· {_step_desc}`
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            out_dir = root / "outputs"
            mdir = root / "models"
            _write_support_models(mdir)
            _write_dit(mdir / "diffusion_models" / "minimax_h3_fl2va_pruned_int8_convrot.safetensors")
            lora_p = mdir / "loras" / "fl2v_turbo_8step.safetensors"
            _write_dummy_safetensors(lora_p, tensors={"blocks.0.attn.lora_down.weight": {"dtype": "BF16", "shape": [2, 2], "data_offsets": [0, 8]}})
            with open(lora_p, "r+b") as f:
                f.truncate(2 * 1024 * 1024)

            def _fake_vid_exec(plan, cfg, tela_out, final_out, is_staged, **kw):
                final_out.parent.mkdir(parents=True, exist_ok=True)
                final_out.write_bytes(b"MP4VIDEO")
                return 0

            tm_v = runtime.TaskManager()
            with (
                patch.object(studio_app, "OUTPUT_DIR", out_dir),
                patch.object(studio_app, "TASKS", tm_v),
                patch.object(studio_app, "enforce_task_integrity_or_raise", return_value=None),
                patch.object(generation_runner, "_execute_planned_tela_cmds", side_effect=_fake_vid_exec),
            ):
                generation_runner._worker_gen_video(
                    studio_app.VideoGenReq(prompt="A fox runs through sunlit grass", out_name="step_log_vid"),
                    _dummy_cfg(mdir),
                    _dummy_doc(),
                )
            self.assertTrue(any("· 8步)" in ln for ln in tm_v.history), list(tm_v.history))


class V053UpscaleSourceEndpointTests(unittest.TestCase):
    def test_gallery_source_url_and_security_traversal(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            out_dir = root / "outputs"
            up_dir = out_dir / "upscales"
            in_inside_dir = out_dir / "images"
            ext_dir = root / "external_media"
            up_dir.mkdir(parents=True)
            in_inside_dir.mkdir(parents=True)
            ext_dir.mkdir(parents=True)

            inside_src = in_inside_dir / "orig_in.png"
            ext_src = ext_dir / "external_clip.mp4"
            bad_ext_src = ext_dir / "secret.txt"
            Image.new("RGB", (32, 32), (1, 2, 3)).save(inside_src)
            ext_src.write_bytes(b"MP4DATA")
            bad_ext_src.write_text("SECRET", encoding="utf-8")

            up_inside = up_dir / "up_inside.png"
            Image.new("RGB", (64, 64), (1, 2, 3)).save(up_inside)
            up_inside.with_suffix(".meta.json").write_text(
                json.dumps({"kind": "upscale", "params": {"input_path": str(inside_src)}}),
                encoding="utf-8",
            )

            up_ext = up_dir / "up_ext.mp4"
            up_ext.write_bytes(b"UPMP4")
            up_ext.with_suffix(".meta.json").write_text(
                json.dumps({"kind": "upscale", "params": {"input_path": str(ext_src)}}),
                encoding="utf-8",
            )

            up_bad_ext = up_dir / "up_bad_suffix.mp4"
            up_bad_ext.write_bytes(b"UPMP4")
            up_bad_ext.with_suffix(".meta.json").write_text(
                json.dumps({"kind": "upscale", "params": {"input_path": str(bad_ext_src)}}),
                encoding="utf-8",
            )

            client = TestClient(studio_app.app)
            with patch.object(studio_app, "OUTPUT_DIR", out_dir):
                gal = client.get("/api/gallery?kind=upscale").json()
                by_name = {it["name"]: it for it in gal["items"]}
                self.assertEqual(by_name["up_inside.png"]["source_url"], "/outputs/images/orig_in.png")
                self.assertEqual(by_name["up_inside.png"]["source_name"], "orig_in.png")
                self.assertEqual(by_name["up_ext.mp4"]["source_url"], "/api/upscale-source?rel=up_ext.mp4")
                self.assertEqual(by_name["up_ext.mp4"]["source_name"], "external_clip.mp4")
                self.assertNotIn("source_url", by_name["up_bad_suffix.mp4"])

                # Valid external source serves 200
                r_ok = client.get("/api/upscale-source", params={"rel": "up_ext.mp4"})
                self.assertEqual(r_ok.status_code, 200)
                self.assertEqual(r_ok.content, b"MP4DATA")

                # Disallowed suffix blocked with 400
                r_suffix = client.get("/api/upscale-source", params={"rel": "up_bad_suffix.mp4"})
                self.assertEqual(r_suffix.status_code, 400)

                # Path traversal / absolute / missing blocked cleanly
                for bad_rel in ("", "../images/orig_in.png", "%2e%2e/images/orig_in.png", "/etc/passwd", "C:\\Windows\\win.ini"):
                    r_bad = client.get("/api/upscale-source", params={"rel": bad_rel})
                    self.assertEqual(r_bad.status_code, 400, bad_rel)
                r_404 = client.get("/api/upscale-source", params={"rel": "does_not_exist.mp4"})
                self.assertEqual(r_404.status_code, 404)

                # Upscale file missing .meta.json returns 404
                no_meta = up_dir / "no_meta.png"
                Image.new("RGB", (32, 32), (1, 2, 3)).save(no_meta)
                r_nometa = client.get("/api/upscale-source", params={"rel": "no_meta.png"})
                self.assertEqual(r_nometa.status_code, 404)

                # Nested relative path inside upscales/ works cleanly
                sub_up = up_dir / "nested" / "sub_ext.mp4"
                sub_up.parent.mkdir(parents=True, exist_ok=True)
                sub_up.write_bytes(b"SUBMP4")
                sub_up.with_suffix(".meta.json").write_text(
                    json.dumps({"kind": "upscale", "params": {"input_path": str(ext_src)}}),
                    encoding="utf-8",
                )
                r_sub = client.get("/api/upscale-source", params={"rel": "nested/sub_ext.mp4"})
                self.assertEqual(r_sub.status_code, 200)
                self.assertEqual(r_sub.content, b"MP4DATA")


if __name__ == "__main__":
    unittest.main()
