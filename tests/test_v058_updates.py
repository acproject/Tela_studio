# -*- coding: utf-8 -*-
"""Regression tests for v0.5.26 baseline, manual tela_bin_dir, Save As/Reveal, and Issues #96/#97/#99."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio import app as studio_app
from studio.compilers import pipelines, solver_guards
from studio.core import config_store, context as core_context, hardware_doctor
from studio.routes import workspace_routes
from studio.schemas import RevealFileReq, SaveAsMediaReq, SettingsReq, VideoGenReq
from studio.services import generation_runner, model_env_ops


class V058UpdatesTests(unittest.TestCase):
    def test_best_tela_version_and_0526_capabilities(self) -> None:
        self.assertEqual(studio_app.STUDIO_VERSION, "0.5.9")
        self.assertEqual(core_context.STUDIO_VERSION, "0.5.9")
        self.assertEqual(studio_app.BEST_TELA_VERSION, "0.5.26")
        self.assertEqual(core_context.BEST_TELA_VERSION, "0.5.26")
        caps_24 = hardware_doctor.compute_tela_capabilities("0.5.24", probe_cli=False)
        caps_26 = hardware_doctor.compute_tela_capabilities("0.5.26", probe_cli=False)
        self.assertFalse(caps_24["relayvsr_streaming"])
        self.assertTrue(caps_26["relayvsr_streaming"])
        self.assertTrue(caps_26["serve_waitfree_preview"])
        self.assertTrue(caps_26["serve_start_free"])
        self.assertTrue(caps_26["serve_idle_unload"])

    def test_tela_bin_dir_save_validate_and_reset(self) -> None:
        orig_exe = core_context.TELA_EXE
        orig_bin = core_context.BIN_DIR
        orig_tbd = getattr(core_context, "TELA_BIN_DIR", orig_bin)
        with tempfile.TemporaryDirectory() as td:
            custom_dir = Path(td) / "my_tela"
            custom_dir.mkdir(parents=True)
            exe_name = "tela.exe" if os.name == "nt" else "tela"
            fake_exe = custom_dir / exe_name
            fake_exe.write_bytes(b"MZ" if os.name == "nt" else b"#!/bin/sh\n")
            empty_dir = Path(td) / "empty"
            empty_dir.mkdir()
            fake_cfg: dict = {"models_dir": td}
            saved_cfgs: list[dict] = []
            # Isolate from machine PATH: inject_nvidia_cuda_paths may prepend the
            # active tela dir, letting shutil.which("tela") succeed for unrelated
            # directories and mask the empty-dir validation.
            old_path = os.environ.get("PATH", "")
            if os.name != "nt":
                os.environ["PATH"] = "/usr/bin:/bin"
            try:
                with (
                    patch.object(studio_app, "load_config", lambda: dict(fake_cfg)),
                    patch.object(studio_app, "save_config", lambda c: saved_cfgs.append(dict(c))),
                    patch.object(studio_app, "_invalidate_gpu_caches", lambda: None),
                    patch.object(model_env_ops, "load_config", lambda: dict(fake_cfg)),
                    patch.object(model_env_ops, "save_config", lambda c: saved_cfgs.append(dict(c))),
                ):
                    with self.assertRaises(HTTPException) as ctx:
                        model_env_ops.save_settings_service(SettingsReq(tela_bin_dir=str(empty_dir)))
                    self.assertEqual(ctx.exception.status_code, 400)

                    # File path normalizes to parent directory
                    model_env_ops.save_settings_service(SettingsReq(tela_bin_dir=str(fake_exe)))
                    self.assertEqual(saved_cfgs[-1]["tela_bin_dir"], str(custom_dir))
                    self.assertEqual(core_context.TELA_EXE, fake_exe)
                    self.assertEqual(core_context.BIN_DIR, orig_bin)

                    # Empty string resets back to built-in bin/
                    model_env_ops.save_settings_service(SettingsReq(tela_bin_dir=""))
                    self.assertEqual(saved_cfgs[-1]["tela_bin_dir"], "")
                    self.assertEqual(core_context.TELA_EXE.parent, orig_bin)
            finally:
                if os.name != "nt":
                    os.environ["PATH"] = old_path
                core_context.apply_tela_bin_dir("" if orig_tbd == orig_bin else str(orig_tbd))
                core_context.TELA_EXE = orig_exe

    def test_media_save_as_download_reveal_and_traversal_guard(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "outputs"
            vid_dir = out_dir / "videos"
            vid_dir.mkdir(parents=True)
            sample = vid_dir / "demo #1 clip.mp4"
            sample.write_bytes(b"fake-mp4-data")
            dest = Path(td) / "saved" / "picked.mp4"

            with patch.object(studio_app, "OUTPUT_DIR", out_dir):
                client = TestClient(studio_app.app)
                # Traversal rejected
                r_bad = client.get("/api/media/download", params={"url": "/outputs/../../etc/passwd"})
                self.assertEqual(r_bad.status_code, 400)

                # Attachment download works with encoded URL (# and spaces)
                r_dl = client.get("/api/media/download", params={"url": "/outputs/videos/demo%20%231%20clip.mp4"})
                self.assertEqual(r_dl.status_code, 200)
                self.assertIn("attachment", r_dl.headers.get("content-disposition", "").lower())
                self.assertEqual(r_dl.content, b"fake-mp4-data")

                # Save As copies file when native dialog returns destination
                with patch.object(workspace_routes, "_pick_native_save_path", return_value=(True, str(dest))):
                    r_sa = client.post(
                        "/api/media/save-as",
                        json={"kind": "video", "rel": "demo #1 clip.mp4", "url": "/outputs/videos/demo%20%231%20clip.mp4"},
                    )
                self.assertEqual(r_sa.status_code, 200)
                body = r_sa.json()
                self.assertTrue(body["ok"])
                self.assertFalse(body["canceled"])
                self.assertEqual(dest.read_bytes(), b"fake-mp4-data")

                # Save As cancel is a clean no-op
                with patch.object(workspace_routes, "_pick_native_save_path", return_value=(True, "")):
                    r_cancel = client.post("/api/media/save-as", json={"kind": "video", "rel": "demo #1 clip.mp4"})
                self.assertTrue(r_cancel.json()["canceled"])

                # Save As headless fallback returns attachment URL
                with patch.object(workspace_routes, "_pick_native_save_path", return_value=(False, "")):
                    r_fb = client.post("/api/media/save-as", json={"kind": "video", "rel": "demo #1 clip.mp4"})
                self.assertTrue(r_fb.json()["fallback_download"])
                self.assertIn("/api/media/download", r_fb.json()["download_url"])

                # Reveal invokes platform file manager
                popen_mock = MagicMock()
                with patch.object(studio_app, "subprocess", MagicMock(Popen=popen_mock)):
                    r_rev = client.post("/api/media/reveal", json={"kind": "video", "rel": "demo #1 clip.mp4"})
                self.assertEqual(r_rev.status_code, 200)
                self.assertTrue(popen_mock.called)

    def test_issue_96_commit_tight_and_ram_budget_warning(self) -> None:
        # When text_int4 is already enabled, commit_tight must NOT tell user to enable text=int4
        plan_4bit = solver_guards.evaluate_vram_and_window(
            vram_total_gb=12.0,
            vram_free_gb=10.5,
            commit_avail_gb=10.0,
            ckpt_precision="int8",
            dit_quant="int8",
            width=1280,
            height=720,
            frames=121,
            is_image=False,
            is_swap=False,
            has_video_ref=False,
            ref_img_count=0,
            cfg=1.0,
            spark_off=False,
            spark_warmup=None,
            has_dwd=False,
            window_mode="auto",
            window_frames=141,
            window_overlap=39,
            vram_policy="auto",
            text_int4=True,
            text_quant="int4",
        )
        self.assertTrue(plan_4bit["commit_tight"])
        self.assertIn("已启用 4-bit 文本编码", plan_4bit["summary"])
        self.assertNotIn("开启 text=int4", plan_4bit["summary"])

        # ram_budget_custom_gb near physical RAM emits warning
        conflicts: list[dict] = []
        solver_guards._audit_host_ram_budget_guard(
            conflicts,
            {"ram_budget_mode": "custom", "ram_budget_custom_gb": 32.0, "vram_budget_mode": "high"},
            {"ram_total_gb": 31.9},
        )
        ids = {c["id"] for c in conflicts}
        self.assertIn("ram_budget_near_physical_limit", ids)
        msg = next(c["message"] for c in conflicts if c["id"] == "ram_budget_near_physical_limit")
        self.assertIn("TDR", msg)

    def test_issue_97_relayvsr_streaming_bypass_and_modes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "long.mp4"
            src.write_bytes(b"mp4")
            out = Path(td) / "out.mp4"
            cmd = ["tela.exe", "upscale", "--model", "relayvsr-x4", "-i", str(src), "-o", str(out)]
            fake_tasks = MagicMock()
            fake_tasks.run_cmd.return_value = 0

            with (
                patch.dict(os.environ, {"TELA_RELAYVSR_CHUNK_SEC": ""}, clear=False),
                patch.object(generation_runner, "probe_media_file", return_value={"duration": 90.0, "fps": 24.0}),
                patch.object(generation_runner, "find_tool", return_value="ffmpeg"),
            ):
                # auto + tela>=0.5.26 -> single-pass native streaming (no ffmpeg split)
                rc = generation_runner._run_tela_cmd_with_relayvsr_chunking(
                    cmd, tasks=fake_tasks, runtime_env={}, tela_caps={"relayvsr_streaming": True}, chunk_mode="auto"
                )
                self.assertEqual(rc, 0)
                fake_tasks.run_cmd.assert_called_once()
                self.assertTrue(any("原生 O(1) 流式" in str(c.args[0]) for c in fake_tasks.log.call_args_list))

                # off mode always bypasses splitting even on legacy tela
                fake_tasks.run_cmd.reset_mock()
                rc_off = generation_runner._run_tela_cmd_with_relayvsr_chunking(
                    cmd, tasks=fake_tasks, runtime_env={}, tela_caps={"relayvsr_streaming": False}, chunk_mode="off"
                )
                self.assertEqual(rc_off, 0)
                fake_tasks.run_cmd.assert_called_once()

    def test_issue_99_single_shot_preserves_ref_in_compiler(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ref1 = Path(td) / "r1.png"
            ref2 = Path(td) / "r2.png"
            ff = Path(td) / "f0.png"
            for p in (ref1, ref2, ff):
                p.write_bytes(b"png")
            req = VideoGenReq(
                video_submode="shots",
                shots_follow_first=False,
                ref_items=[str(ref1)],
                shots=[{"prompt": "shot 1 action", "seconds": 5, "chain": False, "first_frame": str(ff), "ref": [str(ref2)]}],
            )
            doc = {
                "tela_exists": True,
                "tela_version": "0.5.26",
                "gpu_name": "RTX 5090",
                "gpu_cc": 120,
                "cc_supported": True,
                "vram_total_gb": 32.0,
                "vram_free_gb": 30.0,
                "ram_total_gb": 64.0,
                "commit_avail_gb": 60.0,
                "tela_caps": hardware_doctor.compute_tela_capabilities("0.5.26", probe_cli=False),
            }
            fake_scan = {
                "available_dit": [{"filename": "minimax_h3_ref2va_pruned_int8_convrot.safetensors", "role": "ref2va", "precision": "int8", "abs_path": "r.safetensors"}],
                "available_loras": [],
                "available_text_encoders": [{"filename": "qwen3vl_32b_minimax_h3_int4.safetensors", "precision": "int4", "abs_path": "te.safetensors"}],
                "available_video_vaes": [{"filename": "minimax_h3_video_vae_int8_convrot.safetensors", "abs_path": "v.safetensors"}],
                "available_audio_vaes": [{"filename": "minimax_h3_audio_vae_fp32.safetensors", "abs_path": "a.safetensors"}],
                "available_refmods": [],
                "available_upscalers": [],
                "available_latent_upscalers": [],
                "available_controlnets": [],
                "available_dwd_adapters": [],
            }
            with patch.object(pipelines, "scan_models_directory", return_value=fake_scan):
                plan = pipelines.compile_video_plan(req, {"models_dir": td}, doc, out_path_str=str(Path(td) / "o.mp4"), is_preview=True)
            self.assertEqual(plan["effective"]["shots_count"], 1)
            self.assertIn("--shots", plan["cmd"])
            self.assertIn("--ref", plan["cmd"])
            self.assertIn("@storyboard.json", plan["cmd"])

    def test_four_segment_hotfix_semver_and_backup_regex(self) -> None:
        from studio import canvas_patch_updater, updater

        self.assertEqual(updater.parse_semver("0.5.8"), (0, 5, 8))
        self.assertEqual(updater.parse_semver("0.5.8.0"), (0, 5, 8))
        self.assertEqual(updater.parse_semver("0.5.8.1"), (0, 5, 8, 1))
        self.assertEqual(updater.compare_versions("0.5.8", "0.5.8.1"), -1)
        self.assertEqual(updater.compare_versions("0.5.8.1", "0.5.9"), -1)
        self.assertEqual(updater.compare_versions("0.5.8.1", "0.5.8.1"), 0)
        self.assertEqual(canvas_patch_updater._parse_semver("0.5.8.1"), (0, 5, 8, 1))
        m = updater.BACKUP_NAME_RE.match("backup_v0.5.8.1_20261223_110000.zip")
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1), "0.5.8.1")


if __name__ == "__main__":
    unittest.main()
