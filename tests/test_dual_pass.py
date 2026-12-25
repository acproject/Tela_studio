# -*- coding: utf-8 -*-
"""Tests for generic same-resolution dual-pass handoff (--stop-after-step -> --canvas + --resume-step)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from studio import app as studio_app
from studio.compilers.media_grid import infer_lora_family
from studio.compilers.pipelines import compile_swap_plan, compile_video_plan
from studio.core.integrity_guard import verify_studio_integrity
from studio.schemas import SwapGenReq, VideoGenReq
from studio.services.generation_runner import _execute_planned_tela_cmds, _stage_tela_cmd_for_windows


ACTION_KNOTS = "1.0,0.996,0.990,0.981,0.968,0.951,0.929,0.912,0.857,0.761,0.666,0.569,0.453,0.32,0.16,0.0"
DRAMA10_KNOTS = "1.0,0.998,0.972973,0.953,0.923077,0.822,0.666667,0.470588,0.260870,0.157143,0.0"

FAKE_SCAN = {
    "available_dit": [
        {"filename": "minimax_h3_fl2va_pruned_int8_convrot.safetensors", "role": "fl2va", "precision": "int8"},
        {"filename": "minimax_h3_ref2va_pruned_int8_convrot.safetensors", "role": "ref2va", "precision": "int8"},
    ],
    "available_loras": [
        {"filename": "pika_h3_flex_turbo_8step_hd_fl2va.safetensors", "role": "fl2va"},
        {"filename": "pika_h3_flex_fl2va_v1_bf16.safetensors", "role": "fl2va"},
        {"filename": "pika_h3_flex_turbo_8step_hd_ref2va.safetensors", "role": "ref2va"},
        {"filename": "pika_h3_flex_ref2va_v1_bf16.safetensors", "role": "ref2va"},
        {"filename": "dmad_minimax_h3_8step_full_critic_comfyui.safetensors", "role": "any"},
        {"filename": "dmad_minimax_h3_4step_full_critic_comfyui.safetensors", "role": "any"},
        {"filename": "H3_Combat_V2.safetensors", "role": "any"},
        {"filename": "H3_COMBAT_V3.safetensors", "role": "any"},
        {"filename": "Motion_Repair_V2.safetensors", "role": "any"},
    ],
    "available_text_encoders": [],
    "available_dwd_adapters": [],
    "available_latent_upscalers": [{"filename": "minimax_h3_latent_upscaler_3d_conv_v1_bf16.safetensors", "variant": "3d_conv_v1"}],
    "available_upscalers": [{"filename": "relayvsr_x2_int8_convrot.safetensors", "family": "relayvsr"}],
    "available_upscaler_vaes": [{"filename": "relayvsr_x2_vae_fp16.safetensors", "family": "relayvsr", "scale_factor": 2}],
    "available_refmods": [],
    "catalog": [
        {"id": "relayvsr_x2_dit", "installed": True, "filename": "relayvsr_x2_int8_convrot.safetensors"},
        {"id": "relayvsr_x2_vae", "installed": True, "filename": "relayvsr_x2_vae_fp16.safetensors"},
    ],
}

FAKE_DOC = {
    "gpu_name": "RTX 5090",
    "gpu_cc": 120,
    "vram_total_gb": 31.8,
    "vram_free_gb": 30.0,
    "commit_avail_gb": 60.0,
    "tela_version": "0.5.24",
    "capabilities": {
        "selflift": True,
        "latent_upscaler": True,
        "upscaler": True,
        "spectral": True,
        "spectral_speed": True,
        "vae_video_dec_fp16": True,
        "spark_reblock_reuse": True,
    },
}


class DualPassTests(unittest.TestCase):
    def _cfg(self) -> dict:
        return {"models_dir": "C:/fake/models", "vram_policy": "auto", "text_quant": "auto", "gpu_limit": 0}

    def test_dmad_family_recognized(self):
        self.assertEqual(infer_lora_family("dmad_minimax_h3_8step_full_critic_comfyui.safetensors"), "dmad")
        self.assertEqual(infer_lora_family("dmad_minimax_h3_4step_full_critic_comfyui.safetensors"), "dmad")

    def test_video_dual_pass_fl2va_and_ref2va_compiles_paired_commands(self):
        with patch("studio.app.scan_models_directory", return_value=FAKE_SCAN):
            # FL2VA with Pika 8+6, pixel upscaler (should move to Pass 2), latent upscaler & spectral (should suppress)
            req = VideoGenReq(
                video_submode="standard",
                prompt="A martial arts duel in ink wash style",
                aspect="16:9",
                mp="0.5",
                seconds=5,
                seed=42,
                lora="auto_pika_8step",
                lora_strength=0.30,
                extra_loras=[{"file": "H3_Combat_V2.safetensors", "strength": 0.65, "mode": "auto"}],
                sampler="er_sde",
                shift="12/3",
                knots=ACTION_KNOTS,
                spark_mode="on",
                spark_tau=1.3,
                spark_warmup=0.2,
                spark_min_rows=12288,
                latent_upscaler="3d_conv_v1",
                upscaler="relayvsr",
                spectral="on",
                dual_pass_enabled=True,
                dual_pass_split_step=12,
                dual_pass_sampler="euler",
                dual_pass_spark_mode="off",
                dual_pass_lora="auto_pika",
                dual_pass_lora_strength=0.65,
                dual_pass_extra_loras=[{"file": "H3_COMBAT_V3.safetensors", "strength": 0.50, "mode": "auto"}],
            )
            plan = compile_video_plan(req, self._cfg(), FAKE_DOC, out_path_str="outputs/videos/action.mp4", is_preview=False)
            self.assertTrue(plan["ok"], plan["conflicts"])
            p1 = plan["cmd"]
            p2 = plan["dual_pass_cmd"]
            lat = plan["dual_pass_latent_path"]
            self.assertTrue(lat.endswith("action_p1_latent.safetensors"))
            self.assertIn("--stop-after-step", p1)
            self.assertEqual(p1[p1.index("--stop-after-step") + 1], "12")
            self.assertEqual(p1[p1.index("--window-frames") + 1], "0")
            self.assertNotIn("--upscaler", p1)
            self.assertNotIn("--latent-upscaler", p1)
            self.assertNotIn("--spectral", p1)
            self.assertEqual(p1[p1.index("-o") + 1], lat)
            self.assertIn("pika_h3_flex_turbo_8step_hd_fl2va.safetensors:0.3", " ".join(p1))
            # Pass 2 assertions
            self.assertIn("--canvas", p2)
            self.assertEqual(p2[p2.index("--canvas") + 1], lat)
            self.assertEqual(p2[p2.index("--resume-step") + 1], "12")
            self.assertEqual(p2[p2.index("--denoise") + 1], "1.0")
            self.assertEqual(p2[p2.index("--window-frames") + 1], "0")
            self.assertEqual(p2[p2.index("--sampler") + 1], "euler")
            self.assertEqual(p2[p2.index("--spark") + 1], "off")
            self.assertIn("--upscaler", p2)
            self.assertIn("pika_h3_flex_fl2va_v1_bf16.safetensors:0.65", " ".join(p2))
            self.assertIn("H3_COMBAT_V3.safetensors:0.5", " ".join(p2))
            self.assertEqual(p2[p2.index("-o") + 1], "outputs/videos/action.mp4")
            self.assertEqual(plan["post_upscale_cmd"], [])
            # Verify L3 single-pass conflict was suppressed
            cids = {c["id"] for c in plan["conflicts"]}
            self.assertNotIn("pika_sampling_conflict", cids)
            self.assertIn("dual_pass_disables_latent_upscaler", cids)
            self.assertIn("dual_pass_disables_spectral", cids)
            self.assertTrue(plan["effective"]["dual_pass_enabled"])
            self.assertAlmostEqual(plan["effective"]["dual_pass_sigma"], 0.453, places=4)

            # Ref2VA multiref resolves ref2va Pika LoRAs for BOTH Pass 1 and Pass 2
            req_ref = req.model_copy(update={"video_submode": "multiref", "ref_items": ["pic1.jpg", "pic2.jpg"], "latent_upscaler": "off", "upscaler": "off", "spectral": "off"})
            plan_ref = compile_video_plan(req_ref, self._cfg(), FAKE_DOC, out_path_str="outputs/videos/ref.mp4", is_preview=True)
            self.assertTrue(plan_ref["ok"], plan_ref["conflicts"])
            self.assertIn("pika_h3_flex_turbo_8step_hd_ref2va.safetensors:0.3", " ".join(plan_ref["cmd"]))
            self.assertIn("pika_h3_flex_ref2va_v1_bf16.safetensors:0.65", " ".join(plan_ref["dual_pass_cmd"]))

    def test_dual_pass_validation_errors(self):
        with patch("studio.app.scan_models_directory", return_value=FAKE_SCAN):
            # Missing selflift capability
            old_doc = {**FAKE_DOC, "tela_version": "0.4.0", "capabilities": {**FAKE_DOC["capabilities"], "selflift": False}}
            req = VideoGenReq(prompt="test", knots=DRAMA10_KNOTS, dual_pass_enabled=True, dual_pass_split_step=4)
            p_old = compile_video_plan(req, self._cfg(), old_doc, is_preview=True)
            self.assertFalse(p_old["ok"])
            self.assertIn("dual_pass_requires_selflift", {c["id"] for c in p_old["conflicts"]})
            # Invalid split_step
            req_bad = VideoGenReq(prompt="test", knots=DRAMA10_KNOTS, dual_pass_enabled=True, dual_pass_split_step=10)
            p_bad = compile_video_plan(req_bad, self._cfg(), FAKE_DOC, is_preview=True)
            self.assertFalse(p_bad["ok"])
            self.assertIn("dual_pass_invalid_split_step", {c["id"] for c in p_bad["conflicts"]})

    def test_swap_ref2va_dual_pass(self):
        with patch("studio.app.scan_models_directory", return_value=FAKE_SCAN):
            req = SwapGenReq(
                swap_engine="ref2va",
                role_image="<role_image>",
                guide_video="<guide_video>",
                lora="auto_dmad_8step",
                lora_strength=0.31,
                sampler="er_sde",
                shift="12/3",
                knots=DRAMA10_KNOTS,
                dual_pass_enabled=True,
                dual_pass_split_step=4,
                dual_pass_sampler="lcm",
                dual_pass_spark_mode="off",
                dual_pass_lora="auto_dmad_4step",
                dual_pass_lora_strength=1.0,
            )
            plan = compile_swap_plan(req, self._cfg(), FAKE_DOC, is_preview=True, guide_input_path_str="<guide_video>", clip_dur=5.0)
            self.assertTrue(plan["ok"], plan["conflicts"])
            self.assertIn("dmad_minimax_h3_8step_full_critic_comfyui.safetensors:0.31", " ".join(plan["cmd"]))
            self.assertIn("dmad_minimax_h3_4step_full_critic_comfyui.safetensors:1", " ".join(plan["dual_pass_cmd"]))
            self.assertEqual(plan["dual_pass_cmd"][plan["dual_pass_cmd"].index("--sampler") + 1], "lcm")

    def test_runner_executes_dual_pass_and_cleans_temp_latent(self):
        with TemporaryDirectory() as td:
            lat = Path(td) / "out_p1_latent.safetensors"
            out = Path(td) / "out.mp4"
            calls: list[list[str]] = []

            class FakeTasks:
                def log(self, msg: str) -> None:
                    pass

                def run_cmd(self, cmd: list[str], env=None, capture_tela_hud=False) -> int:
                    calls.append(list(cmd))
                    if "--stop-after-step" in cmd:
                        lat.write_bytes(b"latent")
                    else:
                        out.write_bytes(b"mp4")
                    return 0

            plan = {
                "cmd": ["tela.exe", "render", "--stop-after-step", "4", "-o", str(lat)],
                "dual_pass_cmd": ["tela.exe", "render", "--canvas", str(lat), "--resume-step", "4", "-o", str(out)],
                "dual_pass_latent_path": str(lat),
                "effective": {"dual_pass_split_step": 4, "dual_pass_sigma": 0.923077, "dual_pass_sampler": "lcm", "dual_pass_spark_mode": "off"},
            }
            with patch("studio.services.generation_runner.app_attr", side_effect=lambda name, default=None: FakeTasks() if name == "TASKS" else default), \
                 patch("studio.services.generation_runner._enforce_worker_integrity"):
                rc = _execute_planned_tela_cmds(plan, self._cfg(), out, out, False)
            self.assertEqual(rc, 0)
            self.assertEqual(len(calls), 2)
            self.assertFalse(lat.exists())
            self.assertTrue(out.is_file())

    def test_windows_staging_handles_non_ascii_lora_flag(self):
        with TemporaryDirectory() as td:
            lora_dir = Path(td) / "中文LoRA目录"
            lora_dir.mkdir()
            lora_f = lora_dir / "H3电影感V2.0.safetensors"
            lora_f.write_bytes(b"abc")
            cmd = ["tela.exe", "render", "--lora", f"{lora_f}:0.5:fold"]
            # Patch studio.app (app_attr source) instead of the global os module:
            # patching os.name globally turns pathlib into WindowsPath on POSIX.
            fake_os = SimpleNamespace(name="nt", link=os.link, environ=os.environ)
            with patch.object(studio_app, "os", fake_os), \
                 patch.object(studio_app, "_win_short_path", return_value=""), \
                 patch.object(studio_app, "_safe_tela_io_dir", return_value=Path(td)):
                staged_cmd, staged_files = _stage_tela_cmd_for_windows(cmd)
            try:
                self.assertTrue(staged_cmd[3].isascii(), staged_cmd[3])
                self.assertTrue(staged_cmd[3].endswith(":0.5:fold"), staged_cmd[3])
                self.assertEqual(len(staged_files), 1)
            finally:
                for sf in staged_files:
                    sf.unlink(missing_ok=True)

    def test_comfy_importer_parses_split_and_stitched_dual_pass(self):
        with TemporaryDirectory() as td:
            # Case A: SplitSigmas
            wf_split = json.dumps({
                "1": {"class_type": "ManualSigmas", "_meta": {"title": "Action 15"}, "inputs": {"sigmas": ACTION_KNOTS}},
                "2": {"class_type": "SplitSigmas", "inputs": {"step": 12, "sigmas": ["1", 0]}},
                "3": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "er_sde"}},
                "4": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler"}},
            })
            res_a = studio_app._parse_comfy_workflow_json(wf_split, td, 120)
            self.assertTrue(res_a["params"]["dual_pass_enabled"])
            self.assertEqual(res_a["params"]["dual_pass_split_step"], 12)
            self.assertEqual(res_a["params"]["sampler"], "er_sde")
            self.assertEqual(res_a["params"]["dual_pass_sampler"], "euler")

            # Case B: Stitched dual ManualSigmas + DisableNoise
            wf_stitched = json.dumps({
                "1": {"class_type": "ManualSigmas", "_meta": {"title": "Drama P1"}, "inputs": {"sigmas": "1.0, 0.998, 0.972973, 0.953, 0.923077"}},
                "2": {"class_type": "ManualSigmas", "_meta": {"title": "Drama P2"}, "inputs": {"sigmas": "0.923077, 0.822, 0.666667, 0.470588, 0.260870, 0.157143, 0.0"}},
                "3": {"class_type": "DisableNoise", "inputs": {}},
                "4": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "er_sde"}},
                "5": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "lcm"}},
            })
            res_b = studio_app._parse_comfy_workflow_json(wf_stitched, td, 120)
            self.assertTrue(res_b["params"]["dual_pass_enabled"])
            self.assertEqual(res_b["params"]["dual_pass_split_step"], 4)
            self.assertEqual(res_b["params"]["steps"], 10)
            self.assertEqual(res_b["params"]["dual_pass_sampler"], "lcm")

    def test_no_builtin_acheng_presets_and_integrity_ok(self):
        client = TestClient(studio_app.app)
        recs = client.get("/api/recipes").json().get("recipes") or []
        builtins = [r for r in recs if r.get("builtin")]
        for b in builtins:
            blob = json.dumps(b, ensure_ascii=False).lower()
            self.assertNotIn("acheng", blob)
            self.assertNotIn("dmad", blob)
            self.assertFalse(b.get("params", {}).get("dual_pass_enabled", False))
        pw_src = (Path(__file__).resolve().parents[1] / "studio" / "static" / "js" / "workspaces" / "preset-workshop.js").read_text(encoding="utf-8")
        cards_block = pw_src.split("const _PW_SCENE_CARDS =", 1)[1].split("const _PW_EXTRA_TASK_CARDS =", 1)[0]
        self.assertNotIn("acheng", cards_block.lower())
        self.assertNotIn("dmad", cards_block.lower())
        st = verify_studio_integrity(trigger="startup")
        self.assertTrue(st.get("ok"), st)

    def test_recipe_dual_pass_roundtrip(self):
        client = TestClient(studio_app.app)
        with TemporaryDirectory() as td:
            rf = Path(td) / "recipes.json"
            with patch.object(studio_app, "RECIPES_FILE", rf):
                resp = client.post("/api/recipes", json={
                    "name": "Dual Pass Test Card",
                    "schema_version": 2,
                    "target_task": "video",
                    "slots": {"dual_pass": {"enabled": True, "split_step": 12, "pass2_sampler": "euler", "pass2_spark_mode": "off", "pass2_lora": "auto_pika", "pass2_lora_strength": 0.65, "pass2_extra_loras": []}},
                    "params": {"knots": ACTION_KNOTS, "dual_pass_enabled": True, "dual_pass_split_step": 12, "dual_pass_sampler": "euler", "dual_pass_spark_mode": "off", "dual_pass_lora": "auto_pika", "dual_pass_lora_strength": 0.65, "dual_pass_extra_loras": []},
                })
                self.assertEqual(resp.status_code, 200, resp.text)
                rec = resp.json()["recipe"]
                self.assertTrue(rec["slots"]["dual_pass"]["enabled"])
                self.assertEqual(rec["params"]["dual_pass_split_step"], 12)


if __name__ == "__main__":
    unittest.main()
