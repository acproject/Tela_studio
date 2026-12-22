# -*- coding: utf-8 -*-
"""Regression and unit tests for Tela Studio v0.5.4 features, tela v0.5.24 adaptation, and community fixes."""

from __future__ import annotations

import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import studio.app as studio_app
from studio import model_registry, schemas
from studio.compilers import specs_features
from studio.core import config_store, context as core_context, hardware_doctor
from studio.services import comfy_llm


def _write_safetensors(path: Path, header: dict, min_bytes: int = 2 * 1024 * 1024) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(header, ensure_ascii=False).encode("utf-8")
    pad = (8 - (len(raw) % 8)) % 8
    raw += b" " * pad
    path.write_bytes(struct.pack("<Q", len(raw)) + raw + b"\x00" * 64)
    if min_bytes > 0:
        with open(path, "r+b") as fh:
            fh.truncate(min_bytes)


def _setup_mock_models(mdir: Path, *, with_taomate_lu: bool = False, with_taomate_adapter: bool = False) -> None:
    _write_safetensors(
        mdir / "diffusion_models" / "minimax-h3-ref2va-int8.safetensors",
        {
            "adaln_t_table": {"dtype": "BF16", "shape": [1], "data_offsets": [0, 2]},
            "blocks.0.qweight": {"dtype": "I8", "shape": [16, 16], "data_offsets": [0, 16]},
            "audio_proj.weight": {"dtype": "BF16", "shape": [16], "data_offsets": [16, 32]},
        },
        min_bytes=12 * 1024 * 1024,
    )
    _write_safetensors(
        mdir / "diffusion_models" / "minimax-h3-fl2va-int8.safetensors",
        {
            "adaln_t_table": {"dtype": "BF16", "shape": [1], "data_offsets": [0, 2]},
            "blocks.0.qweight": {"dtype": "I8", "shape": [16, 16], "data_offsets": [0, 16]},
            "audio_proj.weight": {"dtype": "BF16", "shape": [16], "data_offsets": [16, 32]},
        },
        min_bytes=12 * 1024 * 1024,
    )
    _write_safetensors(
        mdir / "diffusion_models" / "minimax-h3-image-bf16.safetensors",
        {
            "adaln_t_table": {"dtype": "BF16", "shape": [1], "data_offsets": [0, 2]},
            "blocks.0.weight": {"dtype": "BF16", "shape": [16, 16], "data_offsets": [0, 16]},
        },
        min_bytes=12 * 1024 * 1024,
    )
    _write_safetensors(
        mdir / "diffusion_models" / "viggle-remake-h3-int8.safetensors",
        {
            "adaln_t_table": {"dtype": "BF16", "shape": [1], "data_offsets": [0, 2]},
            "blocks.0.qweight": {"dtype": "I8", "shape": [16, 16], "data_offsets": [0, 16]},
            "audio_proj.weight": {"dtype": "BF16", "shape": [16], "data_offsets": [16, 32]},
        },
        min_bytes=12 * 1024 * 1024,
    )
    _write_safetensors(
        mdir / "vae" / "minimax_h3_video_vae_int8_convrot.safetensors",
        {"conv.weight": {"dtype": "I8", "shape": [16, 16], "data_offsets": [0, 32]}},
        min_bytes=6 * 1024 * 1024,
    )
    _write_safetensors(
        mdir / "vae" / "minimax_h3_audio_vae_fp32.safetensors",
        {"conv.weight": {"dtype": "F32", "shape": [16, 16], "data_offsets": [0, 32]}},
        min_bytes=6 * 1024 * 1024,
    )
    _write_safetensors(
        mdir / "vae" / "ostris_h3_image_vae_fp16.safetensors",
        {"conv.weight": {"dtype": "F16", "shape": [16, 16], "data_offsets": [0, 32]}},
        min_bytes=6 * 1024 * 1024,
    )
    _write_safetensors(
        mdir / "text_encoders" / "qwen3vl_32b_minimax_h3_int8.safetensors",
        {
            "model.layers.0.self_attn.q_proj.weight": {"dtype": "I8", "shape": [16, 16], "data_offsets": [0, 16]},
            "model.layers.0.self_attn.q_proj.weight_scale": {"dtype": "BF16", "shape": [16], "data_offsets": [16, 32]},
        },
        min_bytes=105 * 1024 * 1024,
    )
    _write_safetensors(
        mdir / "loras" / "pi_h3_1_5_4step_dwd_adapter_int8_convrot.safetensors",
        {"dwd_pixel_refiner.weight": {"dtype": "I8", "shape": [16, 16], "data_offsets": [0, 16]}},
        min_bytes=2 * 1024 * 1024,
    )
    if with_taomate_lu:
        _write_safetensors(
            mdir / "latent_upscale_models" / "taomate_refvsr_upsampler.safetensors",
            {"upsampler.blocks.0.weight": {"dtype": "BF16", "shape": [64, 24, 3, 3, 3], "data_offsets": [0, 32]}},
            min_bytes=2 * 1024 * 1024,
        )
    if with_taomate_adapter:
        _write_safetensors(
            mdir / "loras" / "taomate_refvsr_adapter.safetensors",
            {"blocks.0.ref_proj.lora_A.weight": {"dtype": "BF16", "shape": [16, 16], "data_offsets": [0, 32]}},
            min_bytes=2 * 1024 * 1024,
        )


def _cfg(mdir: Path, **overrides) -> dict:
    base = {
        **config_store.DEFAULT_CONFIG,
        "models_dir": str(mdir),
        "vram_policy": "auto",
        "vram_budget_mode": "recommended",
    }
    base.update(overrides)
    return base


def _doc(ver: str = "0.5.24", **overrides) -> dict:
    base = {
        "tela_exists": True,
        "tela_version": ver,
        "tela_caps": hardware_doctor.compute_tela_capabilities(ver, probe_cli=False),
        "gpu_cc": 89,
        "cc_supported": True,
        "vram_total_gb": 24.0,
        "vram_free_gb": 22.0,
        "commit_avail_gb": 64.0,
        "ram_total_gb": 64.0,
        "gpu_device": 0,
        "gpu_count": 1,
    }
    base.update(overrides)
    return base


class VersionAndCapabilitiesV054Tests(unittest.TestCase):
    def test_version_constants_and_0523_0524_capabilities_matrix(self):
        self.assertEqual(studio_app.STUDIO_VERSION, "0.5.7")
        self.assertEqual(core_context.STUDIO_VERSION, "0.5.7")
        self.assertEqual(studio_app.BEST_TELA_VERSION, "0.5.25")
        self.assertEqual(core_context.BEST_TELA_VERSION, "0.5.25")

        caps_22 = hardware_doctor.compute_tela_capabilities("0.5.22", probe_cli=False)
        caps_23 = hardware_doctor.compute_tela_capabilities("0.5.23", probe_cli=False)
        caps_24 = hardware_doctor.compute_tela_capabilities("0.5.24", probe_cli=False)

        for key in ("spectral", "spectral_speed", "step_cache_liteca", "taomate_refvsr", "video_codec_nvenc"):
            self.assertFalse(caps_22[key], key)

        self.assertTrue(caps_23["spectral"])
        for key in ("spectral_speed", "step_cache_liteca", "taomate_refvsr", "video_codec_nvenc"):
            self.assertFalse(caps_23[key], key)

        for key in ("spectral", "spectral_speed", "step_cache_liteca", "taomate_refvsr", "video_codec_nvenc"):
            self.assertTrue(caps_24[key], key)

    def test_cli_probe_detects_v0524_flags(self):
        with tempfile.TemporaryDirectory() as td:
            fake_exe = Path(td) / ("tela.exe" if os.name == "nt" else "tela")
            fake_exe.write_bytes(b"TELA")

            def _fake_sub(cmd, **kw):
                sub = cmd[1] if len(cmd) > 1 else ""
                if sub == "render":
                    txt = (
                        "--spectral off|on|speed "
                        "--step-cache off|tea|taylor|reuse|reuse+tea|liteca "
                        "--latent-upscaler taomate_refvsr "
                        "--video-codec libx264|auto|h264_nvenc"
                    )
                else:
                    txt = ""
                return type("Proc", (), {"stdout": txt, "stderr": "", "returncode": 0})()

            with (
                patch.object(studio_app, "TELA_EXE", fake_exe),
                patch.object(studio_app, "BIN_DIR", Path(td)),
                patch.object(studio_app, "_CLI_CAPS_CACHE", {"sig": None, "caps": None}),
                patch.object(studio_app, "check_cublas_installed", return_value=True),
                patch.object(studio_app, "inject_nvidia_cuda_paths"),
                patch.object(studio_app.subprocess, "run", side_effect=_fake_sub),
            ):
                caps = hardware_doctor.compute_tela_capabilities("0.5.21-custom", probe_cli=True)
            for key in ("spectral", "spectral_speed", "step_cache_liteca", "taomate_refvsr", "video_codec_nvenc"):
                self.assertTrue(caps[key], key)


class SpectralTracingTests(unittest.TestCase):
    def test_spectral_emission_gates_samplers_and_mutexes(self):
        with tempfile.TemporaryDirectory() as td:
            mdir = Path(td) / "models"
            _setup_mock_models(mdir)
            cfg = _cfg(mdir)

            # Valid Video spectral=speed on 0.5.24
            req_ok = schemas.VideoGenReq(
                prompt="A woman walks along the street",
                checkpoint="minimax-h3-fl2va-int8.safetensors",
                lora="none",
                sampler="euler",
                steps=16,
                spectral="speed",
            )
            plan_ok = studio_app.compile_video_plan(req_ok, cfg, _doc("0.5.24"), is_preview=True)
            self.assertIn("--spectral", plan_ok["cmd"])
            self.assertEqual(plan_ok["cmd"][plan_ok["cmd"].index("--spectral") + 1], "speed")
            self.assertEqual(plan_ok["effective"]["spectral"], "speed")

            # Valid Swap spectral=on with default keyframe_until=0.9 under ref2va (should NOT false-trigger pins mutex!)
            req_sw = schemas.SwapGenReq(
                guide_video="guide.mp4",
                role_image="role.png",
                swap_engine="ref2va",
                checkpoint="minimax-h3-ref2va-int8.safetensors",
                lora="none",
                sampler="dpmpp_2m",
                steps=20,
                spectral="on",
            )
            plan_sw = studio_app.compile_swap_plan(req_sw, cfg, _doc("0.5.24"), is_preview=True)
            self.assertFalse(any(c["id"] == "spectral_feature_mutex" for c in plan_sw["conflicts"]), plan_sw["conflicts"])
            self.assertIn("--spectral", plan_sw["cmd"])
            self.assertEqual(plan_sw["effective"]["spectral"], "on")

            # Image maps spectral=speed -> on and exposes effective.spectral
            req_img = schemas.ImageGenReq(
                prompt="Studio portrait",
                checkpoint="minimax-h3-image-bf16.safetensors",
                lora="none",
                spectral="speed",
            )
            plan_img = studio_app.compile_image_plan(req_img, cfg, _doc("0.5.24"), is_preview=True)
            self.assertIn("--spectral", plan_img["cmd"])
            self.assertEqual(plan_img["cmd"][plan_img["cmd"].index("--spectral") + 1], "on")
            self.assertEqual(plan_img["effective"]["spectral"], "on")

            # Expert suffix permitted only when expert_override=True
            norm_no_exp, _ = specs_features._normalize_spectral_spec("speed:0.35", expert_override=False)
            norm_exp, _ = specs_features._normalize_spectral_spec("speed:0.35", expert_override=True)
            self.assertEqual(norm_no_exp, "speed")
            self.assertEqual(norm_exp, "speed:0.35")

            # Version gate on 0.5.22 -> spectral_requires_0523
            plan_22 = studio_app.compile_video_plan(req_ok, cfg, _doc("0.5.22"), is_preview=True)
            c_22 = next((c for c in plan_22["conflicts"] if c["id"] == "spectral_requires_0523"), None)
            self.assertIsNotNone(c_22)
            self.assertTrue(c_22["hard"])
            self.assertEqual(c_22["layer"], "L0")
            self.assertEqual(c_22["fix_patch"], {"spectral": "off"})
            self.assertNotIn("--spectral", plan_22["cmd"])

            # Soft downgrade speed -> on on 0.5.23
            plan_23 = studio_app.compile_video_plan(req_ok, cfg, _doc("0.5.23"), is_preview=True)
            c_23 = next((c for c in plan_23["conflicts"] if c["id"] == "spectral_speed_downgraded_0523"), None)
            self.assertIsNotNone(c_23)
            self.assertFalse(c_23["hard"])
            self.assertEqual(plan_23["cmd"][plan_23["cmd"].index("--spectral") + 1], "on")
            self.assertEqual(plan_23["effective"]["spectral"], "on")

            # Incompatible samplers -> L2 hard spectral_sampler_incompatible
            for bad_samp in ("er_sde", "res_2s", "euler_ancestral", "dpmpp_2m_sde", "dpmpp_3m_sde"):
                req_bad_s = schemas.VideoGenReq(
                    prompt="Test",
                    checkpoint="minimax-h3-fl2va-int8.safetensors",
                    lora="none",
                    sampler=bad_samp,
                    steps=20,
                    spectral="on",
                )
                p_bad = studio_app.compile_video_plan(req_bad_s, cfg, _doc("0.5.24"), is_preview=True)
                c_s = next((c for c in p_bad["conflicts"] if c["id"] == "spectral_sampler_incompatible"), None)
                self.assertIsNotNone(c_s, bad_samp)
                self.assertTrue(c_s["hard"])
                self.assertEqual(c_s["layer"], "L2")
                self.assertEqual(c_s["fix_patch"], {"spectral": "off"})
                self.assertNotIn("--spectral", p_bad["cmd"])

            # Mutual exclusions (use_window, guidance, slg, inpaint, remake, pins)
            mutex_cases = [
                schemas.VideoGenReq(
                    prompt="Beat 1 || Beat 2",
                    seconds=8.0,
                    checkpoint="minimax-h3-fl2va-int8.safetensors",
                    lora="none",
                    spectral="on",
                ),
                schemas.VideoGenReq(
                    prompt="Test",
                    checkpoint="minimax-h3-fl2va-int8.safetensors",
                    lora="none",
                    cfg=2.0,
                    guidance="apg:1.0",
                    spectral="on",
                ),
                schemas.VideoGenReq(
                    prompt="Test",
                    checkpoint="minimax-h3-fl2va-int8.safetensors",
                    lora="none",
                    slg="10:0.1-0.6",
                    spectral="on",
                ),
                schemas.VideoGenReq(
                    prompt="Edit",
                    video_submode="inpaint",
                    canvas_path="canvas.mp4",
                    checkpoint="minimax-h3-ref2va-int8.safetensors",
                    lora="none",
                    spectral="on",
                ),
            ]
            for mreq in mutex_cases:
                pm = studio_app.compile_video_plan(mreq, cfg, _doc("0.5.24"), is_preview=True)
                cm = next((c for c in pm["conflicts"] if c["id"] == "spectral_feature_mutex"), None)
                self.assertIsNotNone(cm, pm["conflicts"])
                self.assertEqual(cm["layer"], "L3")
                self.assertTrue(cm["hard"])
                self.assertEqual(cm["fix_patch"], {"spectral": "off"})
                self.assertNotIn("--spectral", pm["cmd"])

            # Swap remake & pins mutual exclusions
            req_rm = schemas.SwapGenReq(
                guide_video="guide.mp4",
                swap_engine="viggle_swap",
                checkpoint="viggle-remake-h3-int8.safetensors",
                lora="none",
                pins="0",
                spectral="on",
            )
            prm = studio_app.compile_swap_plan(req_rm, cfg, _doc("0.5.24"), is_preview=True)
            self.assertTrue(any(c["id"] == "spectral_feature_mutex" and c["hard"] for c in prm["conflicts"]))
            self.assertNotIn("--spectral", prm["cmd"])


class LiteCaStepCacheTests(unittest.TestCase):
    def test_liteca_cli_gating_no_thresh_and_bypass_warning(self):
        with tempfile.TemporaryDirectory() as td:
            mdir = Path(td) / "models"
            _setup_mock_models(mdir)
            cfg = _cfg(mdir)

            # Valid LiteCa (>=10 steps + euler) omits --step-cache-thresh even when set
            req_ok = schemas.VideoGenReq(
                prompt="Test",
                checkpoint="minimax-h3-fl2va-int8.safetensors",
                lora="none",
                sampler="euler",
                steps=25,
                step_cache="liteca",
                step_cache_thresh=0.25,
            )
            p_ok = studio_app.compile_video_plan(req_ok, cfg, _doc("0.5.24"), is_preview=True)
            self.assertIn("--step-cache", p_ok["cmd"])
            self.assertEqual(p_ok["cmd"][p_ok["cmd"].index("--step-cache") + 1], "liteca")
            self.assertNotIn("--step-cache-thresh", p_ok["cmd"])
            self.assertFalse(any(c["id"] in ("liteca_requires_0524", "liteca_auto_bypass_warn") for c in p_ok["conflicts"]))

            # Version gate on 0.5.23
            p_23 = studio_app.compile_video_plan(req_ok, cfg, _doc("0.5.23"), is_preview=True)
            c_23 = next((c for c in p_23["conflicts"] if c["id"] == "liteca_requires_0524"), None)
            self.assertIsNotNone(c_23)
            self.assertTrue(c_23["hard"])
            self.assertEqual(c_23["layer"], "L0")
            self.assertEqual(c_23["fix_patch"], {"step_cache": "tea"})
            self.assertNotIn("--step-cache", p_23["cmd"])

            # Low steps (<10) or unsupported sampler -> liteca_auto_bypass_warn (non-blocking)
            req_warn = schemas.VideoGenReq(
                prompt="Test",
                checkpoint="minimax-h3-fl2va-int8.safetensors",
                lora="none",
                sampler="er_sde",
                steps=25,
                step_cache="liteca",
            )
            p_warn = studio_app.compile_video_plan(req_warn, cfg, _doc("0.5.24"), is_preview=True)
            c_w = next((c for c in p_warn["conflicts"] if c["id"] == "liteca_auto_bypass_warn"), None)
            self.assertIsNotNone(c_w)
            self.assertFalse(c_w["hard"])
            self.assertEqual(c_w["layer"], "L3")

            req_short = schemas.VideoGenReq(
                prompt="Test",
                checkpoint="minimax-h3-fl2va-int8.safetensors",
                lora="none",
                sampler="euler",
                steps=8,
                step_cache="liteca",
            )
            p_short = studio_app.compile_video_plan(req_short, cfg, _doc("0.5.24"), is_preview=True)
            self.assertTrue(any(c["id"] == "liteca_auto_bypass_warn" and not c["hard"] for c in p_short["conflicts"]))


class NvencVideoCodecTests(unittest.TestCase):
    def test_video_codec_settings_and_compiler_flags(self):
        with tempfile.TemporaryDirectory() as td:
            mdir = Path(td) / "models"
            _setup_mock_models(mdir)
            cfg_file = Path(td) / "studio_config.json"

            with (
                patch.object(studio_app, "CONFIG_FILE", cfg_file),
                patch.object(studio_app, "save_config", wraps=config_store.save_config),
            ):
                res = studio_app.save_settings_service(
                    schemas.SettingsReq(video_codec="h264_nvenc", video_preset="p6")
                )
                self.assertTrue(res["ok"])
                self.assertEqual(res["config"]["video_codec"], "h264_nvenc")
                self.assertEqual(res["config"]["video_preset"], "p6")

                with self.assertRaises(HTTPException):
                    studio_app.save_settings_service(schemas.SettingsReq(video_codec="bogus_codec"))
                with self.assertRaises(HTTPException):
                    studio_app.save_settings_service(schemas.SettingsReq(video_preset="bad_preset"))

            # Flag builder behavior
            caps_24 = {"video_codec_nvenc": True}
            caps_23 = {"video_codec_nvenc": False}
            self.assertEqual(studio_app._build_video_codec_flags({"video_codec": "h264_nvenc"}, caps_23), [])
            self.assertEqual(
                studio_app._build_video_codec_flags({"video_codec": "h264_nvenc", "video_preset": ""}, caps_24),
                ["--video-codec", "h264_nvenc", "--video-preset", "p4"],
            )
            self.assertEqual(
                studio_app._build_video_codec_flags({"video_codec": "libx264", "video_preset": "slow"}, caps_24),
                ["--video-preset", "slow"],
            )
            self.assertEqual(
                studio_app._build_video_codec_flags({"video_codec": "auto", "video_preset": "p5"}, caps_24),
                ["--video-codec", "auto", "--video-preset", "p5"],
            )

            cfg_nv = _cfg(mdir, video_codec="h264_nvenc", video_preset="")
            # Video & Swap emit NVENC flags
            pv = studio_app.compile_video_plan(
                schemas.VideoGenReq(prompt="A", checkpoint="minimax-h3-fl2va-int8.safetensors", lora="none"),
                cfg_nv,
                _doc("0.5.24"),
                is_preview=True,
            )
            self.assertIn("--video-codec", pv["cmd"])
            self.assertEqual(pv["cmd"][pv["cmd"].index("--video-preset") + 1], "p4")

            psw = studio_app.compile_swap_plan(
                schemas.SwapGenReq(guide_video="g.mp4", role_image="r.png", checkpoint="minimax-h3-ref2va-int8.safetensors", lora="none"),
                cfg_nv,
                _doc("0.5.24"),
                is_preview=True,
            )
            self.assertIn("--video-codec", psw["cmd"])

            # Still image & still image upscale NEVER emit --video-codec
            pi = studio_app.compile_image_plan(
                schemas.ImageGenReq(prompt="P", checkpoint="minimax-h3-image-bf16.safetensors", lora="none"),
                cfg_nv,
                _doc("0.5.24"),
                is_preview=True,
            )
            self.assertNotIn("--video-codec", pi["cmd"])
            self.assertNotIn("--video-preset", pi["cmd"])

            pup_png = studio_app.compile_upscale_plan(
                schemas.UpscaleReq(input_path="still.png"),
                cfg_nv,
                _doc("0.5.24"),
                out_path_str="outputs/upscales/still.png",
                is_preview=True,
            )
            self.assertNotIn("--video-codec", pup_png["cmd"])

            pup_mp4 = studio_app.compile_upscale_plan(
                schemas.UpscaleReq(input_path="clip.mp4"),
                cfg_nv,
                _doc("0.5.24"),
                out_path_str="outputs/upscales/clip.mp4",
                is_preview=True,
            )
            self.assertIn("--video-codec", pup_mp4["cmd"])
            self.assertIn("--video-preset", pup_mp4["cmd"])


class TaoMateRefVsrTests(unittest.TestCase):
    def test_catalog_scan_and_cli_compilation(self):
        ids = {x["id"]: x for x in model_registry.MODEL_CATALOG}
        self.assertIn("latent_upscaler_taomate_refvsr", ids)
        self.assertIn("lora_taomate_refvsr_adapter", ids)
        self.assertEqual(ids["latent_upscaler_taomate_refvsr"]["group"], "advanced")
        self.assertEqual(ids["lora_taomate_refvsr_adapter"]["group"], "advanced")
        self.assertIn("taomate", model_registry.H3_FILENAME_HINTS)
        self.assertIn("refvsr", model_registry.H3_FILENAME_HINTS)

        with tempfile.TemporaryDirectory() as td:
            mdir = Path(td) / "models"
            _setup_mock_models(mdir, with_taomate_lu=True, with_taomate_adapter=False)
            scan_no_adp = model_registry.scan_models_directory(mdir, gpu_cc=89, tela_version="0.5.24")
            lu_vars = {u["filename"]: u["variant"] for u in scan_no_adp["available_latent_upscalers"]}
            self.assertEqual(lu_vars.get("taomate_refvsr_upsampler.safetensors"), "taomate_refvsr")

            # Missing adapter warns cleanly; no S1+S2 syntax; explicit :denoise= :steps= :x2
            req = schemas.VideoGenReq(
                prompt="Scenic mountain",
                checkpoint="minimax-h3-fl2va-int8.safetensors",
                lora="none",
                latent_upscaler="taomate_refvsr_upsampler.safetensors",
                latent_upscaler_mode="refine",
                latent_upscaler_denoise=0.45,
                latent_upscaler_steps=2,
                latent_upscaler_scale=2.0,
            )
            p_no_adp = studio_app.compile_video_plan(req, _cfg(mdir), _doc("0.5.24"), is_preview=True)
            lu_spec = p_no_adp["effective"]["latent_upscaler"]
            self.assertIn("taomate_refvsr_upsampler.safetensors", lu_spec)
            self.assertIn(":denoise=0.45", lu_spec)
            self.assertIn(":steps=2", lu_spec)
            self.assertTrue(lu_spec.endswith(":x2"), lu_spec)
            self.assertNotIn("+", lu_spec)
            self.assertTrue(p_no_adp["latent_upscaler_meta"]["is_taomate_refvsr"])
            self.assertTrue(any(c["id"] == "taomate_adapter_missing" for c in p_no_adp["conflicts"]))

            # Version gate on 0.5.23 -> taomate_requires_0524
            p_23 = studio_app.compile_video_plan(req, _cfg(mdir), _doc("0.5.23"), is_preview=True)
            self.assertTrue(any(c["id"] == "taomate_requires_0524" and c["hard"] for c in p_23["conflicts"]))

            # Mount adapter LoRA -> clears taomate_adapter_missing
            _setup_mock_models(mdir, with_taomate_lu=True, with_taomate_adapter=True)
            req_adp = schemas.VideoGenReq(
                prompt="Scenic mountain",
                checkpoint="minimax-h3-ref2va-int8.safetensors",
                lora="taomate_refvsr_adapter.safetensors",
                latent_upscaler="taomate_refvsr_upsampler.safetensors",
                latent_upscaler_mode="upscale_only",
                latent_upscaler_steps=1,
                latent_upscaler_size="1920x1088",
            )
            p_adp = studio_app.compile_video_plan(req_adp, _cfg(mdir), _doc("0.5.24"), is_preview=True)
            self.assertFalse(any(c["id"] == "taomate_adapter_missing" for c in p_adp["conflicts"]))
            self.assertIn(":steps=1", p_adp["effective"]["latent_upscaler"])
            self.assertIn(":size=1920x1088", p_adp["effective"]["latent_upscaler"])


class CommunityFixesTests(unittest.TestCase):
    def test_issue_72_and_74_ffmpeg_contact_sheet_script_even_dims(self):
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "outputs"
            out_dir.mkdir()
            vid = Path(td) / "sample.mp4"
            vid.write_bytes(b"MP4")
            captured_cmds: list[list[str]] = []

            def _fake_sub(cmd, **kw):
                captured_cmds.append(list(cmd))
                out_jpg = Path(cmd[-1])
                out_jpg.write_bytes(b"\xff\xd8\xff\xd9")
                return type("Proc", (), {"returncode": 0, "stderr": b""})()

            with (
                patch.object(studio_app, "OUTPUT_DIR", out_dir),
                patch.object(studio_app, "find_tool", return_value="ffmpeg"),
                patch.object(studio_app, "probe_media_file", return_value={"width": 1920, "height": 1080, "duration": 20.0}),
                patch.object(comfy_llm, "_frame_label_font", return_value=""),
                patch.object(studio_app.subprocess, "run", side_effect=_fake_sub),
            ):
                uri = comfy_llm._video_frames_to_data_uri(vid)

            self.assertTrue(uri.startswith("data:image/jpeg;base64,"))
            self.assertEqual(len(captured_cmds), 1)
            cmd = captured_cmds[0]
            self.assertIn("-filter_complex_script", cmd)
            self.assertNotIn("-filter_complex", cmd)
            fc_files = list((out_dir / "cache").glob("_vlm_fc_*.txt"))
            self.assertEqual(fc_files, [])

            # Inspect generated graph by simulating OSError on fc_file write
            captured_cmds.clear()
            with (
                patch.object(studio_app, "OUTPUT_DIR", out_dir),
                patch.object(studio_app, "find_tool", return_value="ffmpeg"),
                patch.object(studio_app, "probe_media_file", return_value={"width": 1920, "height": 1080, "duration": 20.0}),
                patch.object(comfy_llm, "_frame_label_font", return_value=""),
                patch.object(Path, "write_text", side_effect=OSError("readonly")),
                patch.object(studio_app.subprocess, "run", side_effect=_fake_sub),
            ):
                comfy_llm._video_frames_to_data_uri(vid)
            self.assertIn("-filter_complex", captured_cmds[0])
            graph_txt = captured_cmds[0][captured_cmds[0].index("-filter_complex") + 1]
            self.assertIn("352:198", graph_txt)
            self.assertIn("force_divisible_by=2", graph_txt)

            # FFmpeg failure bubbles concise stderr tail
            with (
                patch.object(studio_app, "OUTPUT_DIR", out_dir),
                patch.object(studio_app, "find_tool", return_value="ffmpeg"),
                patch.object(studio_app, "probe_media_file", return_value={"width": 1920, "height": 1080, "duration": 20.0}),
                patch.object(comfy_llm, "_frame_label_font", return_value=""),
                patch.object(
                    studio_app.subprocess,
                    "run",
                    return_value=type("Proc", (), {"returncode": 1, "stderr": b"Error configuring complex filters\nInvalid argument"})(),
                ),
            ):
                with self.assertRaises(HTTPException) as ctx:
                    comfy_llm._video_frames_to_data_uri(vid)
            self.assertIn("rc=1", str(ctx.exception.detail))
            self.assertIn("Invalid argument", str(ctx.exception.detail))

            # FFmpeg >= 8 rejects -filter_complex_script -> falls back to -/filter_complex seamlessly
            seen_ff9: list[list[str]] = []

            def _fake_ff9(cmd, **kw):
                seen_ff9.append(list(cmd))
                if "-filter_complex_script" in cmd:
                    return type("Proc", (), {"returncode": 1, "stderr": b"Unrecognized option 'filter_complex_script'"})()
                Path(cmd[-1]).write_bytes(b"\xff\xd8\xff\xd9")
                return type("Proc", (), {"returncode": 0, "stderr": b""})()

            with (
                patch.object(studio_app, "OUTPUT_DIR", out_dir),
                patch.object(studio_app, "find_tool", return_value="ffmpeg"),
                patch.object(studio_app, "probe_media_file", return_value={"width": 1920, "height": 1080, "duration": 20.0}),
                patch.object(comfy_llm, "_frame_label_font", return_value=""),
                patch.object(studio_app.subprocess, "run", side_effect=_fake_ff9),
            ):
                uri_ff9 = comfy_llm._video_frames_to_data_uri(vid)
            self.assertTrue(uri_ff9.startswith("data:image/jpeg;base64,"))
            self.assertEqual(len(seen_ff9), 2)
            self.assertIn("-filter_complex_script", seen_ff9[0])
            self.assertIn("-/filter_complex", seen_ff9[1])

    def test_issue_66_multiref_with_first_last_frame(self):
        with tempfile.TemporaryDirectory() as td:
            mdir = Path(td) / "models"
            _setup_mock_models(mdir)
            req = schemas.VideoGenReq(
                prompt="Smooth transition",
                video_submode="multiref",
                checkpoint="minimax-h3-fl2va-int8.safetensors",
                lora="none",
                first_frame="start.png",
                last_frame="end.png",
            )
            plan = studio_app.compile_video_plan(req, _cfg(mdir), _doc("0.5.24"), is_preview=False)
            self.assertFalse(any(c["id"] == "multiref_empty" for c in plan["conflicts"]))
            self.assertFalse(any(c["id"] == "multiref_submode_fl2va_ckpt" for c in plan["conflicts"]))
            self.assertIn("--first-frame", plan["cmd"])
            self.assertEqual(plan["cmd"][plan["cmd"].index("--first-frame") + 1], "start.png")
            self.assertIn("--last-frame", plan["cmd"])
            self.assertEqual(plan["cmd"][plan["cmd"].index("--last-frame") + 1], "end.png")

            # Without keyframes + fl2va ckpt -> gentle non-blocking info note
            req_nokf = schemas.VideoGenReq(
                prompt="Multi ref",
                video_submode="multiref",
                checkpoint="minimax-h3-fl2va-int8.safetensors",
                lora="none",
                ref_items=["p1.png"],
            )
            plan_nokf = studio_app.compile_video_plan(req_nokf, _cfg(mdir), _doc("0.5.24"), is_preview=True)
            c_info = next((c for c in plan_nokf["conflicts"] if c["id"] == "multiref_submode_fl2va_ckpt"), None)
            self.assertIsNotNone(c_info)
            self.assertEqual(c_info["severity"], "info")
            self.assertFalse(c_info["hard"])

    def test_issue_71_unlimited_vram_budget_emits_zero_flag(self):
        with tempfile.TemporaryDirectory() as td:
            mdir = Path(td) / "models"
            _setup_mock_models(mdir)
            cfg_unlim = _cfg(mdir, vram_policy="low_vram", vram_budget_mode="unlimited")
            doc_small = _doc("0.5.24", vram_total_gb=8.0, vram_free_gb=6.0)

            pv = studio_app.compile_video_plan(
                schemas.VideoGenReq(prompt="A", checkpoint="minimax-h3-fl2va-int8.safetensors", lora="none"),
                cfg_unlim,
                doc_small,
                is_preview=True,
            )
            self.assertNotIn("--vram-budget", pv["cmd"])
            self.assertEqual(pv["vram_plan"]["vram_budget_mode"], "unlimited")

            psw = studio_app.compile_swap_plan(
                schemas.SwapGenReq(guide_video="g.mp4", role_image="r.png", checkpoint="minimax-h3-ref2va-int8.safetensors", lora="none"),
                cfg_unlim,
                doc_small,
                is_preview=True,
            )
            self.assertNotIn("--vram-budget", psw["cmd"])

            pi = studio_app.compile_image_plan(
                schemas.ImageGenReq(prompt="P", checkpoint="minimax-h3-image-bf16.safetensors", lora="none"),
                cfg_unlim,
                doc_small,
                is_preview=True,
            )
            self.assertNotIn("--vram-budget", pi["cmd"])

            pup = studio_app.compile_upscale_plan(
                schemas.UpscaleReq(input_path="clip.mp4"),
                cfg_unlim,
                doc_small,
                is_preview=True,
            )
            self.assertNotIn("--vram-budget", pup["cmd"])

    def test_issue_70_bg_extra_ref_anti_subject2(self):
        self.assertEqual(comfy_llm._extract_bg_pic_indices(["outfit", "bg", "prop"]), [3])
        self.assertEqual(comfy_llm._extract_bg_pic_indices(["bg"]), [2])

        composed = comfy_llm._compose_six_section(
            {
                "style": "cinematic",
                "scene": "old room",
                "scene_bg": "sunny stone courtyard with ivy arches",
                "cast": [
                    {"pic": 1, "desc": "Woman in red coat"},
                    {"pic": 2, "desc": "Spurious bystander"},
                ],
                "shots": [{"framing": "Medium", "camera": "Static", "action": "walks forward", "sound": ""}],
            },
            pic_count=2,
            extra_ref_roles=["bg"],
        )
        self.assertIn("<Subject 1>", composed)
        self.assertNotIn("<Subject 2>", composed)
        self.assertNotIn("Spurious bystander", composed)
        self.assertIn("<Picture 2> is an environment and background reference, not a character:", composed)
        self.assertIn("Replace the background in <Video 1> with <Picture 2>.", composed)
        self.assertIn("<Picture 2> (environment, architecture, lighting and color palette): fully_preserved", composed)

        with tempfile.TemporaryDirectory() as td:
            up_dir = Path(td) / "uploads"
            up_dir.mkdir()
            role_img = up_dir / "role.png"
            bg_img = up_dir / "bg.png"
            guide_vid = up_dir / "guide.mp4"
            role_img.write_bytes(b"PNG")
            bg_img.write_bytes(b"PNG")
            guide_vid.write_bytes(b"MP4")

            seen_payloads: list[dict] = []

            def _fake_post(url, headers=None, payload=None, timeout=90):
                seen_payloads.append(payload)
                fake_json = {
                    "choices": [{
                        "message": {
                            "content": json.dumps({
                                "char_type": "realistic",
                                "is_turnaround": False,
                                "target_desc": "",
                                "style": "live-action",
                                "scene": "studio",
                                "scene_bg": "neon rainy alley",
                                "cast": [{"pic": 1, "desc": "Jacket person"}],
                                "shots": [{"framing": "Wide", "camera": "Pan", "action": "walks", "sound": ""}],
                                "soundscape": "rain",
                                "music": "N/A",
                            })
                        }
                    }]
                }
                return type("Resp", (), {"ok": True, "status_code": 200, "json": lambda self=None: fake_json})()

            with (
                patch.object(studio_app, "UPLOAD_DIR", up_dir),
                patch.object(studio_app, "OUTPUT_DIR", Path(td)),
                patch.object(studio_app, "load_config", return_value={"llm_api_base": "https://api.example/v1", "llm_api_key": "k", "llm_model": "m"}),
                patch.object(studio_app, "_image_to_data_uri", return_value="data:image/png;base64,AA=="),
                patch.object(studio_app, "_video_frames_to_data_uri", return_value="data:image/jpeg;base64,AA=="),
                patch.object(studio_app, "_post_chat_completion", side_effect=_fake_post),
            ):
                res = studio_app.run_swap_watch_prompt(
                    schemas.SwapWatchReq(
                        role_image=str(role_img),
                        extra_images=[str(bg_img)],
                        extra_ref_roles=["bg"],
                        guide_video=str(guide_vid),
                    )
                )
            sys_txt = seen_payloads[0]["messages"][0]["content"]
            user_parts = " ".join(c["text"] for c in seen_payloads[0]["messages"][1]["content"] if c["type"] == "text")
            self.assertIn("ENVIRONMENT / BACKGROUND REFERENCE ONLY", user_parts)
            self.assertIn('"scene_bg"', sys_txt)
            self.assertIn("ZERO <Subject 2>", sys_txt)
            self.assertNotIn("<Subject 2>", res["prompt"])
            self.assertIn("Replace the background in <Video 1> with <Picture 2>.", res["prompt"])


if __name__ == "__main__":
    unittest.main()
