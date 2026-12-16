"""Unit tests for Tela Studio v0.4.15 features and community issue fixes."""
from __future__ import annotations

import builtins
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from studio import app as studio_app
from studio import model_registry
from studio import updater
from tests.test_v0520_adaptation import _cfg, _doc, _write_base_models, _write_dummy_safetensors, _write_latent_upscaler_stub

ROOT = Path(__file__).resolve().parents[1]


def _write_h3_dit_stub(path: Path) -> None:
    _write_dummy_safetensors(
        path,
        tensors={
            "adaln_t_table": {"dtype": "BF16", "shape": [1], "data_offsets": [0, 2]},
            "blocks.0.qweight": {"dtype": "I8", "shape": [1], "data_offsets": [0, 1]},
            "audio_proj.weight": {"dtype": "BF16", "shape": [1], "data_offsets": [0, 2]},
        },
    )
    with open(path, "r+b") as f:
        f.truncate(11 * 1024 * 1024)


class Issue35PillowDependencyTests(unittest.TestCase):
    def test_requirements_and_bootstrap_declare_pillow(self):
        req = (ROOT / "requirements.txt").read_text(encoding="utf-8")
        ps1 = (ROOT / "studio/bootstrap.ps1").read_text(encoding="utf-8")
        self.assertIn("pillow>=10.0.0", req)
        self.assertIn("import fastapi, uvicorn, multipart, requests, PIL", ps1)
        self.assertIn("pillow>=10.0.0", ps1)

    def test_color_match_missing_pillow_logs_clear_hint(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            out_p = tdir / "out.png"
            src_p = tdir / "src.png"
            out_p.write_bytes(b"PNG")
            src_p.write_bytes(b"PNG")
            real_import = builtins.__import__

            def fake_import(name, globals=None, locals=None, fromlist=(), level=0):
                if name == "PIL" or name.startswith("PIL."):
                    raise ImportError("No module named 'PIL'")
                return real_import(name, globals, locals, fromlist, level)

            logs: list[str] = []
            with patch("builtins.__import__", side_effect=fake_import):
                with patch.object(studio_app.TASKS, "log", side_effect=logs.append):
                    ok = studio_app._color_match_image(out_p, src_p, "reinhard")
            self.assertFalse(ok)
            self.assertTrue(any("Pillow" in m and "pip install pillow" in m for m in logs), logs)


class Issue37UnetAndCheckpointsScanTests(unittest.TestCase):
    def test_scan_unet_and_checkpoints_dedup_and_abs_path_resolution(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prim = root / "primary_models"
            comfy = root / "comfy_models"
            _write_base_models(prim)
            shared_name = "minimax_h3_fl2va_pruned_int8_convrot.safetensors"
            unet_dup = comfy / "unet" / shared_name
            unet_uniq = comfy / "unet" / "custom_h3_ref2va_int8.safetensors"
            ckpt_uniq = comfy / "checkpoints" / "subdir" / "comfy_fl2va_bf16.safetensors"
            _write_h3_dit_stub(unet_dup)
            _write_h3_dit_stub(unet_uniq)
            _write_h3_dit_stub(ckpt_uniq)

            scan = model_registry.scan_models_directory(
                prim,
                gpu_cc=89,
                extra_roots=[comfy],
                tela_version="0.5.20",
            )
            by_abs = {Path(d["abs_path"]).resolve(): d for d in scan["available_dit"]}
            self.assertIn(unet_dup.resolve(), by_abs)
            self.assertIn(unet_uniq.resolve(), by_abs)
            self.assertIn(ckpt_uniq.resolve(), by_abs)
            self.assertEqual(by_abs[unet_dup.resolve()]["folder"], "unet")
            self.assertEqual(by_abs[unet_dup.resolve()]["filename"], f"unet/{shared_name}")
            self.assertEqual(by_abs[unet_uniq.resolve()]["folder"], "unet")
            self.assertEqual(by_abs[ckpt_uniq.resolve()]["folder"], "checkpoints")

            # Also verifies primary-only unet/ checkpoints folder returns abs_path (since tela.exe searches diffusion_models/)
            prim_unet = prim / "unet" / "local_unet_ref2va_int8.safetensors"
            _write_h3_dit_stub(prim_unet)
            scan_prim = model_registry.scan_models_directory(prim, gpu_cc=89, tela_version="0.5.20")
            rec_prim = next(d for d in scan_prim["available_dit"] if Path(d["abs_path"]).resolve() == prim_unet.resolve())
            self.assertEqual(rec_prim["folder"], "unet")
            spec = model_registry.resolve_model_cli_spec(rec_prim["filename"], scan_prim["available_dit"])
            self.assertTrue(os.path.isabs(spec), spec)
            self.assertEqual(Path(spec).resolve(), prim_unet.resolve())


class Issue38And40FaviconAndGalleryTests(unittest.TestCase):
    def test_favicon_served_and_registered_in_release_contracts(self):
        fav = ROOT / "studio/static/favicon.svg"
        self.assertTrue(fav.is_file())
        svg = fav.read_text(encoding="utf-8")
        self.assertIn("<svg", svg)
        self.assertIn("studio/static/favicon.svg", updater.REQUIRED_CORE_FILES)

        client = TestClient(studio_app.app)
        resp = client.get("/favicon.ico")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("image/svg+xml", resp.headers.get("content-type", ""))
        self.assertIn(b"<svg", resp.content)

    def test_static_assets_emit_no_cache_header(self):
        client = TestClient(studio_app.app)
        resp = client.get("/static/i18n.js")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("cache-control"), "no-cache")

    def test_gallery_removes_24_cap_and_supports_pagination(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "outputs"
            vid_dir = out_dir / "videos"
            vid_dir.mkdir(parents=True)
            for idx in range(30):
                fp = vid_dir / f"clip_{idx:02d}_1312x736.mp4"
                fp.write_bytes(b"MP4")
                os.utime(fp, (1_700_000_000 + idx, 1_700_000_000 + idx))

            client = TestClient(studio_app.app)
            with patch.object(studio_app, "OUTPUT_DIR", out_dir):
                full_resp = client.get("/api/gallery")
                self.assertEqual(full_resp.status_code, 200)
                full_data = full_resp.json()
                self.assertEqual(len(full_data["items"]), 30)
                self.assertEqual(full_data["total"], 30)
                self.assertEqual(full_data["items"][0]["name"], "clip_29_1312x736.mp4")

                p2 = client.get("/api/gallery?kind=video&page=2&page_size=12").json()
                self.assertEqual(p2["page"], 2)
                self.assertEqual(p2["page_size"], 12)
                self.assertEqual(p2["total"], 30)
                self.assertEqual(p2["total_pages"], 3)
                self.assertTrue(p2["has_more"])
                self.assertEqual(len(p2["items"]), 12)

                p3 = client.get("/api/gallery?kind=video&page=3&page_size=12").json()
                self.assertFalse(p3["has_more"])
                self.assertEqual(len(p3["items"]), 6)


class Issue394144PlanCompilerTests(unittest.TestCase):
    def test_vram_policy_summary_surfaces_effective_flags(self):
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "models"
            _write_base_models(mdir)
            cfg = _cfg(mdir)
            cfg["gpu_limit"] = 85

            doc_small = _doc("0.5.20")
            doc_small["vram_total_gb"] = 8.0
            doc_small["vram_free_gb"] = 7.2
            p_vid = studio_app.compile_video_plan(
                studio_app.VideoGenReq(prompt="A quiet garden", lora="none"),
                cfg,
                doc_small,
                is_preview=True,
            )
            vp = p_vid["vram_plan"]
            self.assertIn("--vram-budget 6gb", vp["active_policy_flags"])
            self.assertIn("--qkv-chunk auto", vp["active_policy_flags"])
            self.assertIn("--preload-codecs off", vp["active_policy_flags"])
            self.assertIn("--gpu-limit 85%", vp["active_policy_flags"])
            self.assertIn("--vram-budget 6gb", vp["active_policy_summary"])

            doc_big = _doc("0.5.20")
            doc_big["vram_total_gb"] = 32.0
            doc_big["vram_free_gb"] = 30.0
            p_img = studio_app.compile_image_plan(
                studio_app.ImageGenReq(prompt="Portrait"),
                cfg,
                doc_big,
                is_preview=True,
            )
            self.assertIn("全量显存调度", p_img["vram_plan"]["active_policy_summary"])
            self.assertIn("--qkv-chunk auto", p_img["vram_plan"]["active_policy_summary"])

    def test_shots_latent_upscaler_split_window_guard_and_refine_steps(self):
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "models"
            _write_base_models(mdir)
            _write_latent_upscaler_stub(mdir / "latent_upscale_models" / "minimax_h3_latent_upscaler_3d_conv_v1_bf16.safetensors")
            cfg = _cfg(mdir)
            doc20 = _doc("0.5.20")
            doc19 = _doc("0.5.19")

            shots_req = studio_app.VideoGenReq(
                video_submode="shots",
                shots=[{"prompt": "Shot 1"}, {"prompt": "Shot 2"}],
                latent_upscaler="3d_conv_v1",
                latent_upscaler_mode="split",
                lora="none",
            )
            p_shots_20 = studio_app.compile_video_plan(shots_req, cfg, doc20, is_preview=True)
            self.assertNotIn("latent_upscaler_shots_mutex", {c["id"] for c in p_shots_20["conflicts"]})
            self.assertIn("--shots", p_shots_20["cmd"])
            self.assertIn("--latent-upscaler", p_shots_20["cmd"])

            p_shots_19 = studio_app.compile_video_plan(shots_req, cfg, doc19, is_preview=True)
            self.assertIn("latent_upscaler_shots_mutex", {c["id"] for c in p_shots_19["conflicts"]})

            # split + active context windowing hits L3 error with 1-click switch to refine
            win_split = studio_app.compile_video_plan(
                studio_app.VideoGenReq(
                    prompt="Long story window test",
                    seconds=60,
                    window_mode="manual",
                    window_frames=141,
                    window_overlap=39,
                    latent_upscaler="3d_conv_v1",
                    latent_upscaler_mode="split",
                    lora="none",
                ),
                cfg,
                doc20,
                is_preview=True,
            )
            c_sw = next((c for c in win_split["conflicts"] if c["id"] == "latent_upscaler_split_window_mutex"), None)
            self.assertIsNotNone(c_sw)
            self.assertEqual(c_sw["fix_patch"], {"latent_upscaler_mode": "refine"})

            # Single-pass short render on 8GB GPU with split omits single_pass_lock_wf --window-frames
            doc8 = _doc("0.5.20")
            doc8["vram_total_gb"] = 8.0
            doc8["vram_free_gb"] = 7.2
            sp_split = studio_app.compile_video_plan(
                studio_app.VideoGenReq(
                    prompt="Short 5s video",
                    seconds=5,
                    window_mode="auto",
                    latent_upscaler="3d_conv_v1",
                    latent_upscaler_mode="split",
                    lora="none",
                ),
                cfg,
                doc8,
                is_preview=True,
            )
            self.assertNotIn("--window-frames", sp_split["cmd"])
            self.assertNotIn("latent_upscaler_split_window_mutex", {c["id"] for c in sp_split["conflicts"]})

            # refine computes exact Pass-2 stage steps: max(min(steps, 4), ceil(steps * denoise))
            p_ref8 = studio_app.compile_video_plan(
                studio_app.VideoGenReq(
                    prompt="Refine test",
                    steps=20,
                    latent_upscaler="3d_conv_v1",
                    latent_upscaler_mode="refine",
                    latent_upscaler_denoise=0.45,
                    lora="none",
                ),
                cfg,
                doc20,
                is_preview=True,
            )
            self.assertEqual(p_ref8["latent_upscaler_meta"]["refine_base_steps"], 20)
            self.assertEqual(p_ref8["latent_upscaler_meta"]["refine_stage2_steps"], 9)

            p_ref_floor = studio_app.compile_video_plan(
                studio_app.VideoGenReq(
                    prompt="Refine floor test",
                    steps=8,
                    latent_upscaler="3d_conv_v1",
                    latent_upscaler_mode="refine",
                    latent_upscaler_denoise=0.25,
                    lora="none",
                ),
                cfg,
                doc20,
                is_preview=True,
            )
            self.assertEqual(p_ref_floor["latent_upscaler_meta"]["refine_stage2_steps"], 4)

    def test_storyboard_global_and_per_shot_raw_refs_emit_ref_and_route_ref2va(self):
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "models"
            _write_base_models(mdir)
            ref2va = mdir / "diffusion_models" / "minimax_h3_ref2va_pruned_int8_convrot.safetensors"
            _write_h3_dit_stub(ref2va)
            cfg = _cfg(mdir)
            doc20 = _doc("0.5.20")

            g_ref = Path(tmp) / "hero.png"
            s_ref = Path(tmp) / "prop.png"
            g_ref.write_bytes(b"PNG")
            s_ref.write_bytes(b"PNG")

            plan = studio_app.compile_video_plan(
                studio_app.VideoGenReq(
                    video_submode="shots",
                    ref_items=[str(g_ref)],
                    shots=[{"prompt": "<Picture 1> walks forward", "ref": [str(s_ref)], "chain": True}],
                    lora="none",
                ),
                cfg,
                doc20,
                is_preview=True,
            )
            self.assertEqual(plan["effective"]["ckpt_role"], "ref2va")
            self.assertIn("--shots", plan["cmd"])
            self.assertIn("--ref", plan["cmd"])
            ref_idx = plan["cmd"].index("--ref")
            self.assertTrue(plan["cmd"][ref_idx + 1].startswith(str(g_ref)))


if __name__ == "__main__":
    unittest.main()
