# -*- coding: utf-8 -*-
"""PR #63 (Issue #61): ref2v_turbo LoRA recognition & hybrid base auto-selection tests."""

from __future__ import annotations

import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studio import app as studio_app
from studio.compilers import media_grid, solver_guards, specs_features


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


def _write_dit(path: Path) -> None:
    _write_dummy_safetensors(
        path,
        tensors={
            "adaln_t_table": {"dtype": "BF16", "shape": [1], "data_offsets": [0, 2]},
            "blocks.0.qweight": {"dtype": "I8", "shape": [1], "data_offsets": [0, 1]},
            "audio_proj.weight": {"dtype": "BF16", "shape": [1], "data_offsets": [0, 2]},
        },
    )
    with open(path, "r+b") as f:
        f.truncate(12 * 1024 * 1024)


def _write_lora(path: Path) -> None:
    _write_dummy_safetensors(
        path,
        tensors={"blocks.0.attn.lora_down.weight": {"dtype": "BF16", "shape": [2, 2], "data_offsets": [0, 8]}},
    )
    with open(path, "r+b") as f:
        f.truncate(2 * 1024 * 1024)


def _write_support_models(mdir: Path) -> None:
    _write_dummy_safetensors(
        mdir / "text_encoders" / "qwen3vl_32b_minimax_h3_int8_convrot.safetensors",
        tensors={"model.layers.0.qweight": {"dtype": "I8", "shape": [1], "data_offsets": [0, 1]}},
    )
    with open(mdir / "text_encoders" / "qwen3vl_32b_minimax_h3_int8_convrot.safetensors", "r+b") as f:
        f.truncate(105 * 1024 * 1024)
    _write_dummy_safetensors(
        mdir / "vae" / "minimax_h3_video_vae_int8_convrot.safetensors",
        tensors={"encoder.conv_in.weight": {"dtype": "BF16", "shape": [1], "data_offsets": [0, 2]}},
    )
    with open(mdir / "vae" / "minimax_h3_video_vae_int8_convrot.safetensors", "r+b") as f:
        f.truncate(6 * 1024 * 1024)
    _write_dummy_safetensors(
        mdir / "vae" / "minimax_h3_audio_vae_fp32.safetensors",
        tensors={"decoder.conv.weight": {"dtype": "F32", "shape": [1], "data_offsets": [0, 4]}},
    )
    with open(mdir / "vae" / "minimax_h3_audio_vae_fp32.safetensors", "r+b") as f:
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


class Ref2vTurboRecognitionTests(unittest.TestCase):
    def test_turbo_lora_family_role_and_is_accel(self):
        cases = [
            ("minimax_h3_ref2v_turbo_8step_v1.0.safetensors", "lightx2v", "ref2va", True),
            ("ref2v_turbo_8step.safetensors", "lightx2v", "ref2va", True),
            ("ref2v_turbo_4step.safetensors", "lightx2v", "ref2va", True),
            ("ref2v_turbo_4step_v0.1.safetensors", "lightx2v", "ref2va", True),
            ("ref2v_turbo_fusion_4step.safetensors", "lightx2v", "ref2va", True),
            ("ref2v-turbo-fusion-4step.safetensors", "lightx2v", "ref2va", True),
            ("minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors", "lightx2v", "fl2va", True),
            ("fl2v_turbo_4step.safetensors", "lightx2v", "fl2va", True),
            # Hybrid name containing both fl2v and ref2v must resolve to ref2va consistently
            ("fl2v_ref2v_turbo_8step.safetensors", "lightx2v", "ref2va", True),
            # Non-accel style LoRAs must NOT be treated as accel
            ("my_anime_style_lora.safetensors", "style", "any", False),
            ("ref2v_cinematic_film_style.safetensors", "style", "ref2va", False),
        ]
        for fname, exp_fam, exp_role, exp_accel in cases:
            self.assertEqual(media_grid.infer_lora_family(fname), exp_fam, fname)
            self.assertEqual(media_grid.infer_lora_role(fname), exp_role, fname)
            self.assertEqual(media_grid.is_accel_lora(fname), exp_accel, fname)
            self.assertIs(studio_app._is_lightx2v_lora, media_grid._is_lightx2v_lora)

    def test_hybrid_and_pure_ref2va_auto_selection(self):
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "models"
            _write_support_models(mdir)
            _write_dit(mdir / "diffusion_models" / "minimax_h3_hybrid_fl2va_ref2va_int8.safetensors")
            _write_lora(mdir / "loras" / "minimax_h3_fl2v_turbo_8step_v1.0.safetensors")
            _write_lora(mdir / "loras" / "pika_h3_flex_ref2v_lora.safetensors")
            _write_lora(mdir / "loras" / "minimax_h3_ref2v_turbo_8step_v1.0.safetensors")

            # Hybrid base in video (prefer_role="fl2va") must pick ref2v_turbo_8step, NOT fl2v_turbo_8step or none
            ckpt, lora = specs_features.resolve_auto_checkpoint_and_lora(
                str(mdir), "auto", "auto", "fl2va", gpu_cc=89, tela_version="0.5.22"
            )
            self.assertEqual(ckpt, "minimax_h3_hybrid_fl2va_ref2va_int8.safetensors")
            self.assertEqual(lora, "minimax_h3_ref2v_turbo_8step_v1.0.safetensors")

            # Pure Ref2VA base (without "hybrid") in video (prefer_role="fl2va") keeps final_lora="none"
            with tempfile.TemporaryDirectory() as tmp2:
                mdir2 = Path(tmp2) / "models"
                _write_support_models(mdir2)
                _write_dit(mdir2 / "diffusion_models" / "minimax_h3_ref2va_pruned_int8_convrot.safetensors")
                _write_lora(mdir2 / "loras" / "pika_h3_flex_ref2v_lora.safetensors")
                _write_lora(mdir2 / "loras" / "minimax_h3_ref2v_turbo_8step_v1.0.safetensors")

                ckpt_v, lora_v = specs_features.resolve_auto_checkpoint_and_lora(
                    str(mdir2), "auto", "auto", "fl2va", gpu_cc=89, tela_version="0.5.22"
                )
                self.assertEqual(ckpt_v, "minimax_h3_ref2va_pruned_int8_convrot.safetensors")
                self.assertEqual(lora_v, "none")

                # Pure Ref2VA base in swap/ref2va (prefer_role="ref2va") prefers ref2v_turbo_8step over pika
                ckpt_r, lora_r = specs_features.resolve_auto_checkpoint_and_lora(
                    str(mdir2), "auto", "auto", "ref2va", gpu_cc=89, tela_version="0.5.22"
                )
                self.assertEqual(ckpt_r, "minimax_h3_ref2va_pruned_int8_convrot.safetensors")
                self.assertEqual(lora_r, "minimax_h3_ref2v_turbo_8step_v1.0.safetensors")

    def test_4step_vs_8step_flags_and_solver_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "models"
            _write_support_models(mdir)
            _write_dit(mdir / "diffusion_models" / "minimax_h3_ref2va_pruned_int8_convrot.safetensors")
            _write_lora(mdir / "loras" / "ref2v_turbo_4step_v0.1.safetensors")
            _write_lora(mdir / "loras" / "ref2v_turbo_fusion_4step.safetensors")
            _write_lora(mdir / "loras" / "ref2v_turbo_8step.safetensors")

            cfg = _dummy_cfg(mdir)
            doc = _dummy_doc()

            # 4-step legacy & fusion emit --steps 4, --sampler euler, --shift 6/3 with zero conflicts
            for lora_4 in ("ref2v_turbo_4step_v0.1.safetensors", "ref2v_turbo_fusion_4step.safetensors"):
                plan = studio_app.compile_swap_plan(
                    studio_app.SwapGenReq(role_image="role.png", guide_video="guide.mp4", lora=lora_4),
                    cfg,
                    doc,
                    clip_dur=5.0,
                    target_size="720x1280",
                    is_preview=True,
                )
                self.assertFalse(plan["has_errors"], (lora_4, plan["conflicts"]))
                self.assertEqual(_flag_val(plan["cmd"], "--steps"), "4")
                self.assertEqual(_flag_val(plan["cmd"], "--sampler"), "euler")
                self.assertEqual(_flag_val(plan["cmd"], "--shift"), "6/3")
                self.assertEqual(plan["effective"]["step_desc"], "4步")

                # Wrong step count (8) on 4-step LoRA triggers 4-step fix_patch
                bad_plan = studio_app.compile_swap_plan(
                    studio_app.SwapGenReq(role_image="role.png", guide_video="guide.mp4", lora=lora_4, steps=8),
                    cfg,
                    doc,
                    clip_dur=5.0,
                    target_size="720x1280",
                    is_preview=True,
                )
                lx_c = next((c for c in bad_plan["conflicts"] if c["id"] == "lightx2v_sampling_conflict"), None)
                self.assertIsNotNone(lx_c)
                self.assertEqual(lx_c["fix_patch"]["steps"], 4)
                self.assertIn("4", lx_c["fix_label"])
                self.assertIn("4 步", lx_c["message"])

            # 8-step ref2v_turbo emits --steps 8 and aligns to 8
            plan8 = studio_app.compile_video_plan(
                studio_app.VideoGenReq(
                    video_submode="multiref",
                    ref_items=["role.png"],
                    lora="ref2v_turbo_8step.safetensors",
                    prompt="A woman smiling at camera",
                ),
                cfg,
                doc,
                is_preview=True,
            )
            self.assertFalse(plan8["has_errors"], plan8["conflicts"])
            self.assertEqual(_flag_val(plan8["cmd"], "--steps"), "8")
            self.assertEqual(plan8["effective"]["step_desc"], "8步")

            bad8 = studio_app.compile_video_plan(
                studio_app.VideoGenReq(
                    video_submode="multiref",
                    ref_items=["role.png"],
                    lora="ref2v_turbo_8step.safetensors",
                    steps=4,
                    prompt="A woman smiling at camera",
                ),
                cfg,
                doc,
                is_preview=True,
            )
            lx8 = next((c for c in bad8["conflicts"] if c["id"] == "lightx2v_sampling_conflict"), None)
            self.assertIsNotNone(lx8)
            self.assertEqual(lx8["fix_patch"]["steps"], 8)


if __name__ == "__main__":
    unittest.main()
