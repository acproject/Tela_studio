# -*- coding: utf-8 -*-
"""Regression tests for v0.5.1 Windows ESM MIME boot, PR #47, PR #48, PR #51, and release whitelists."""

from __future__ import annotations

import json
import mimetypes
import os
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import textwrap
import unittest
from unittest.mock import patch
import zipfile

from fastapi.testclient import TestClient

from studio import app as studio_app
from studio import updater
from studio.catalog import headers as cat_headers
from studio.catalog import scanner as cat_scanner
from studio.compilers import media_grid
from tools import build_release


def _write_safetensors(
    path: Path,
    *,
    tensors: dict | None = None,
    meta: dict | None = None,
    truncate_bytes: int = 0,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    header_obj: dict = dict(tensors or {})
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
    if truncate_bytes > 0:
        with open(path, "r+b") as f:
            cur_sz = f.seek(0, os.SEEK_END)
            if truncate_bytes > cur_sz:
                f.truncate(truncate_bytes)


class WindowsBootAndMimeTests(unittest.TestCase):
    def test_forced_mime_overrides_poisoned_windows_registry_map(self):
        client = TestClient(studio_app.app)
        orig = {ext: mimetypes.types_map.get(ext) for ext in (".js", ".mjs", ".css")}
        try:
            # Simulate Windows HKEY_CLASSES_ROOT\.js\Content Type = text/plain poisoning
            mimetypes.types_map[".js"] = "text/plain"
            mimetypes.types_map[".mjs"] = "text/plain"
            mimetypes.types_map[".css"] = "text/plain"

            js_resp = client.get("/static/js/main.js")
            self.assertEqual(js_resp.status_code, 200)
            self.assertEqual(js_resp.headers.get("content-type"), "text/javascript; charset=utf-8")
            self.assertEqual(js_resp.headers.get("cache-control"), "no-cache")

            css_resp = client.get("/static/i18n.css")
            self.assertEqual(css_resp.status_code, 200)
            self.assertEqual(css_resp.headers.get("content-type"), "text/css; charset=utf-8")
            self.assertEqual(css_resp.headers.get("cache-control"), "no-cache")
        finally:
            for ext, prev in orig.items():
                if prev is None:
                    mimetypes.types_map.pop(ext, None)
                else:
                    mimetypes.types_map[ext] = prev

        # Verify app-startup mimetypes registrations include .mjs, .svg, .json, .wav
        self.assertEqual(mimetypes.guess_type("probe.js")[0], "text/javascript")
        self.assertEqual(mimetypes.guess_type("probe.mjs")[0], "text/javascript")
        self.assertEqual(mimetypes.guess_type("probe.css")[0], "text/css")
        self.assertEqual(mimetypes.guess_type("probe.svg")[0], "image/svg+xml")
        self.assertEqual(mimetypes.guess_type("probe.json")[0], "application/json")
        self.assertEqual(mimetypes.guess_type("probe.wav")[0], "audio/wav")

    def test_direct_app_py_execution_inserts_repo_root_into_sys_path(self):
        repo_root = Path(__file__).resolve().parents[1]
        app_path = repo_root / "studio" / "app.py"
        snippet = textwrap.dedent(
            f"""
            import os, runpy, sys
            from pathlib import Path
            from unittest.mock import patch
            import uvicorn

            repo_norm = os.path.normcase({repr(str(repo_root))})
            sys.path = [p for p in sys.path if p and os.path.normcase(str(Path(p).resolve())) != repo_norm]
            os.environ["TELA_NO_BROWSER"] = "1"
            with patch.object(uvicorn.Server, "run", return_value=None):
                runpy.run_path({repr(str(app_path))}, run_name="__main__")

            assert os.path.normcase(str(Path(sys.path[0]).resolve())) == repo_norm, sys.path[:3]
            """
        )
        env = os.environ.copy()
        env.pop("PYTHONPATH", None)
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        proc = subprocess.run(
            [sys.executable, "-c", snippet],
            cwd=str(repo_root / "studio"),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"Direct app.py boot failed (rc={proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
        )


class PR47HeaderCompatTests(unittest.TestCase):
    def test_kohya_h3_lora_accepted_without_h3_in_filename(self):
        with TemporaryDirectory() as td:
            # No "h3" or "minimax" in filename; key at index >80 (within [:200]) still recognized
            tensors = {
                f"lora_unet_blocks_{i}_attn_qkv_proj.lora_down.weight": {
                    "dtype": "BF16",
                    "shape": [4, 4],
                    "data_offsets": [0, 32],
                }
                for i in range(40)
            }
            tensors["lora_unet_diffusion_model_blocks_41_mlp_fc1.lora_up.weight"] = {
                "dtype": "BF16",
                "shape": [4, 4],
                "data_offsets": [0, 32],
            }
            tensors["lora_unet_audio_patch_proj.alpha"] = {
                "dtype": "BF16",
                "shape": [1],
                "data_offsets": [0, 2],
            }
            lora_path = Path(td) / "cyberpunk_style_v2.safetensors"
            _write_safetensors(lora_path, tensors=tensors)

            keys = list(tensors.keys())
            self.assertFalse(cat_headers.is_non_h3_safetensors(lora_path.name.lower(), keys))
            res = cat_headers.inspect_h3_lora_header(lora_path)
            self.assertTrue(res["is_h3_family"], res)
            self.assertTrue(res["valid_tela_lora"], res)
            self.assertEqual(res["role"], "any")

            # Also verify a matching key placed at index 150 (beyond [:80], inside [:200]) works
            padded_keys = [f"misc_tensor_{i}.lora_down.weight" for i in range(150)] + [
                "lora_unet_blocks_3_attn_out_proj.lora_down.weight"
            ]
            self.assertFalse(cat_headers.is_non_h3_safetensors("mystery_style.safetensors", padded_keys))

    def test_sdxl_and_flux_loras_rejected(self):
        with TemporaryDirectory() as td:
            sdxl_path = Path(td) / "anime_style.safetensors"
            sdxl_tensors = {
                "lora_unet_down_blocks_0_attentions_0_transformer_blocks_0_attn1_to_q.lora_down.weight": {
                    "dtype": "BF16",
                    "shape": [4, 4],
                    "data_offsets": [0, 32],
                },
                "lora_te1_text_model_encoder_layers_0_self_attn_q_proj.lora_down.weight": {
                    "dtype": "BF16",
                    "shape": [4, 4],
                    "data_offsets": [0, 32],
                },
            }
            _write_safetensors(sdxl_path, tensors=sdxl_tensors)
            self.assertTrue(cat_headers.is_non_h3_safetensors(sdxl_path.name.lower(), list(sdxl_tensors.keys())))
            sdxl_res = cat_headers.inspect_h3_lora_header(sdxl_path)
            self.assertFalse(sdxl_res["is_h3_family"])
            self.assertFalse(sdxl_res["valid_tela_lora"])

            flux_path = Path(td) / "cinematic_portrait.safetensors"
            flux_tensors = {
                "lora_unet_double_blocks_0_img_attn_qkv.lora_down.weight": {
                    "dtype": "BF16",
                    "shape": [4, 4],
                    "data_offsets": [0, 32],
                },
                "double_blocks.0.img_attn.qkv.lora_A.weight": {
                    "dtype": "BF16",
                    "shape": [4, 4],
                    "data_offsets": [0, 32],
                },
            }
            _write_safetensors(flux_path, tensors=flux_tensors)
            self.assertTrue(cat_headers.is_non_h3_safetensors(flux_path.name.lower(), list(flux_tensors.keys())))
            flux_res = cat_headers.inspect_h3_lora_header(flux_path)
            self.assertFalse(flux_res["is_h3_family"])
            self.assertFalse(flux_res["valid_tela_lora"])

    def test_comfyui_grouped_w4_w6_weight_s_rel_text_encoder_rejected(self):
        with TemporaryDirectory() as td:
            for fname in (
                "qwen3vl_32b_minimax_h3_w4_grouped.safetensors",
                "qwen3vl_32b_minimax_h3_int4_comfy.safetensors",
            ):
                te_path = Path(td) / fname
                _write_safetensors(
                    te_path,
                    tensors={
                        "model.layers.0.self_attn.q_proj.weight": {"dtype": "U8", "shape": [4, 4], "data_offsets": [0, 16]},
                        "model.layers.0.self_attn.q_proj.weight_s_rel": {"dtype": "F16", "shape": [4, 1], "data_offsets": [0, 8]},
                        "model.norm.weight": {"dtype": "BF16", "shape": [4], "data_offsets": [0, 8]},
                    },
                )
                res = cat_headers.inspect_text_encoder_header(te_path, gpu_cc=120)
                self.assertTrue(res["is_h3"], res)
                self.assertFalse(res["valid"], res)
                self.assertEqual(res["precision"], "w4_grouped", res)
                self.assertIn("weight_s_rel", res["reason"])


class PR48FlatFolderScannerTests(unittest.TestCase):
    def test_flat_root_detection_and_cat_base_mapping(self):
        with TemporaryDirectory() as td:
            flat_dir = Path(td) / "flat"
            flat_dir.mkdir()
            (flat_dir / "random_subdir").mkdir()
            self.assertTrue(cat_scanner._is_flat_model_root(flat_dir))
            self.assertEqual(cat_scanner._cat_base(flat_dir, "diffusion_models"), flat_dir)
            self.assertEqual(cat_scanner._cat_base(flat_dir, "upscale_models"), flat_dir)
            self.assertEqual(cat_scanner._cat_base(flat_dir, "vae"), flat_dir)
            self.assertEqual(cat_scanner._cat_base(flat_dir, "loras"), flat_dir)
            self.assertEqual(cat_scanner._cat_base(flat_dir, "text_encoders"), flat_dir)
            self.assertEqual(cat_scanner._cat_base(flat_dir, "refmods"), flat_dir / "refmods")

            structured_dir = Path(td) / "structured"
            (structured_dir / "diffusion_models").mkdir(parents=True)
            self.assertFalse(cat_scanner._is_flat_model_root(structured_dir))
            self.assertEqual(cat_scanner._cat_base(structured_dir, "diffusion_models"), structured_dir / "diffusion_models")
            self.assertEqual(cat_scanner._cat_base(structured_dir, "upscale_models"), structured_dir / "upscale_models")

    def test_flat_extra_folder_scans_dit_te_vae_lora_upscaler_and_skips_gt_8gb_lora_read(self):
        with TemporaryDirectory() as td:
            primary = Path(td) / "primary_models"
            (primary / "diffusion_models").mkdir(parents=True)

            flat_extra = Path(td) / "flat_extra_models"
            flat_extra.mkdir()

            # 1. DiT (>10MB)
            dit_path = flat_extra / "minimax-h3-fl2va-int4.safetensors"
            _write_safetensors(
                dit_path,
                tensors={
                    "adaln_t_table": {"dtype": "BF16", "shape": [1], "data_offsets": [0, 2]},
                    "blocks.0.qweight": {"dtype": "I8", "shape": [1], "data_offsets": [0, 1]},
                    "audio_proj.weight": {"dtype": "BF16", "shape": [1], "data_offsets": [0, 2]},
                },
                truncate_bytes=12 * 1024 * 1024,
            )

            # 2. Text Encoder (>=100MB)
            te_path = flat_extra / "qwen3vl_32b_minimax_h3_int4.safetensors"
            _write_safetensors(
                te_path,
                tensors={
                    "model.layers.0.self_attn.q_proj.qweight": {"dtype": "I8", "shape": [1], "data_offsets": [0, 1]},
                },
                truncate_bytes=105 * 1024 * 1024,
            )

            # 3. VAEs (video/audio/image + nested SeedVR2 EMA VAE for Step 5b)
            _write_safetensors(
                flat_extra / "minimax_h3_video_vae_int8_convrot.safetensors",
                tensors={"encoder.conv_in.weight": {"dtype": "I8", "shape": [1], "data_offsets": [0, 1]}},
                truncate_bytes=12 * 1024 * 1024,
            )
            _write_safetensors(
                flat_extra / "minimax_h3_audio_vae_fp32.safetensors",
                tensors={"decoder.weight": {"dtype": "F32", "shape": [1], "data_offsets": [0, 4]}},
                truncate_bytes=2 * 1024 * 1024,
            )
            _write_safetensors(
                flat_extra / "ostris_h3_image_vae_fp16.safetensors",
                tensors={"decoder.conv_in.weight": {"dtype": "F16", "shape": [1], "data_offsets": [0, 2]}},
                truncate_bytes=12 * 1024 * 1024,
            )
            _write_safetensors(
                flat_extra / "nested_vaes" / "seedvr2_ema_vae_fp16.safetensors",
                tensors={"decoder.conv_in.weight": {"dtype": "F16", "shape": [1], "data_offsets": [0, 2]}},
                truncate_bytes=2 * 1024 * 1024,
            )

            # 4. Kohya H3 LoRA (>1MB, no "h3" in filename)
            lora_path = flat_extra / "cyberpunk_kohya_style.safetensors"
            _write_safetensors(
                lora_path,
                tensors={
                    "lora_unet_blocks_0_attn_qkv_proj.lora_down.weight": {"dtype": "BF16", "shape": [4, 4], "data_offsets": [0, 32]},
                    "lora_unet_blocks_0_attn_qkv_proj.lora_up.weight": {"dtype": "BF16", "shape": [4, 4], "data_offsets": [0, 32]},
                },
                truncate_bytes=2 * 1024 * 1024,
            )

            # 5. Upscaler in nested subfolder under flat root (specifically tests Step 5b relative_to)
            up_path = flat_extra / "nested_up" / "relayvsr_x2_int8.safetensors"
            _write_safetensors(
                up_path,
                tensors={
                    "lq_proj_in.conv1.weight": {"dtype": "BF16", "shape": [16, 192, 3, 3], "data_offsets": [0, 2]},
                    "positive_conditioning": {"dtype": "BF16", "shape": [1], "data_offsets": [0, 2]},
                    "patch_embedding.weight": {"dtype": "BF16", "shape": [1], "data_offsets": [0, 2]},
                    "blocks.0.self_attn.q.weight": {"dtype": "I8", "shape": [1], "data_offsets": [0, 1]},
                },
                truncate_bytes=12 * 1024 * 1024,
            )

            # 6. >8GB file (sparse): Step 3 must skip it BEFORE calling inspect_h3_lora_header
            huge_path = flat_extra / "huge_9gb_h3_checkpoint.safetensors"
            _write_safetensors(
                huge_path,
                tensors={
                    "adaln_t_table": {"dtype": "BF16", "shape": [1], "data_offsets": [0, 2]},
                    "blocks.0.qweight": {"dtype": "I8", "shape": [1], "data_offsets": [0, 1]},
                    "audio_proj.weight": {"dtype": "BF16", "shape": [1], "data_offsets": [0, 2]},
                },
                truncate_bytes=9 * 1024**3,
            )

            lora_inspected_paths: list[Path] = []
            real_lora_fn = cat_scanner.inspect_h3_lora_header
            iter_calls: list[Path] = []
            real_iter_fn = cat_scanner._iter_category_safetensors

            def spy_lora(p: Path) -> dict:
                lora_inspected_paths.append(p)
                return real_lora_fn(p)

            def spy_iter(cat_dir: Path) -> list[Path]:
                iter_calls.append(cat_dir)
                return real_iter_fn(cat_dir)

            with patch.object(cat_scanner, "inspect_h3_lora_header", side_effect=spy_lora), \
                 patch.object(cat_scanner, "_iter_category_safetensors", side_effect=spy_iter):
                scan = cat_scanner.scan_models_directory(primary, gpu_cc=89, extra_roots=[flat_extra])

            # Flat root must be rglob-walked ONCE per scan!
            flat_iter_hits = [p for p in iter_calls if os.path.normcase(str(p)) == os.path.normcase(str(flat_extra))]
            self.assertEqual(len(flat_iter_hits), 1, f"Flat root walked {len(flat_iter_hits)} times: {flat_iter_hits}")

            # >8GB file must NEVER be sent to inspect_h3_lora_header
            self.assertNotIn(huge_path, lora_inspected_paths)

            dit_names = {d["filename"] for d in scan["available_dit"]}
            self.assertIn("minimax-h3-fl2va-int4.safetensors", dit_names)
            self.assertIn("huge_9gb_h3_checkpoint.safetensors", dit_names)

            te_names = {t["filename"] for t in scan["available_text_encoders"]}
            self.assertIn("qwen3vl_32b_minimax_h3_int4.safetensors", te_names)

            vae_names = {v["filename"] for v in scan["available_image_vaes"]}
            self.assertIn("ostris_h3_image_vae_fp16.safetensors", vae_names)

            lora_names = {l["filename"] for l in scan["available_loras"]}
            self.assertIn("cyberpunk_kohya_style.safetensors", lora_names)

            up_names = {u["filename"] for u in scan["available_upscalers"]}
            self.assertIn("nested_up/relayvsr_x2_int8.safetensors", up_names)

            up_vae_names = {v["filename"] for v in scan["available_upscaler_vaes"]}
            self.assertIn("nested_vaes/seedvr2_ema_vae_fp16.safetensors", up_vae_names)

            self.assertTrue(scan["ready_for_video"])
            self.assertEqual(scan["incompatible_dit"], [], f"Unexpected incompatible entries: {scan['incompatible_dit']}")


class PR51DraftResolutionTests(unittest.TestCase):
    def test_0_1_mp_preset_first_and_all_6_aspects_32_aligned(self):
        keys = list(media_grid.VIDEO_SIZE_MAP.keys())
        self.assertEqual(keys[0], "0.1")
        expected = {
            "16:9": "448x256",
            "21:9": "512x224",
            "9:16": "256x448",
            "4:3": "384x288",
            "3:4": "288x384",
            "1:1": "320x320",
        }
        self.assertEqual(media_grid.VIDEO_SIZE_MAP["0.1"], expected)
        for aspect, size in expected.items():
            self.assertEqual(media_grid.resolve_video_size(aspect, "0.1"), size)
            self.assertEqual(media_grid.resolve_video_size(aspect, "0.1MP"), size)
            w, h = [int(x) for x in size.split("x")]
            self.assertEqual((w % 32, h % 32), (0, 0))


class ReleaseWhitelistTests(unittest.TestCase):
    def test_gallery_stars_ignored_and_forbidden_and_wav_core_files_accepted(self):
        repo_root = Path(__file__).resolve().parents[1]
        gitignore_lines = {
            ln.strip()
            for ln in (repo_root / ".gitignore").read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.strip().startswith("#")
        }
        self.assertIn("studio_gallery_stars.json", gitignore_lines)
        self.assertIn("studio_gallery_stars.json", updater.FORBIDDEN_TOP_FILES)
        self.assertFalse(updater.is_allowed_update_relpath("studio_gallery_stars.json"))

        self.assertNotIn(".wav", updater.EXCLUDED_SUFFIXES)
        self.assertNotIn(".wav", build_release.EXCLUDED_SUFFIXES)
        self.assertTrue(updater.is_allowed_update_relpath("studio/static/video_done.wav"))

        for rel in (
            "studio/services/auto_shutdown.py",
            "studio/services/completion_notify.py",
            "studio/static/video_done.wav",
        ):
            self.assertIn(rel, updater.REQUIRED_CORE_FILES)
            self.assertIn(rel, build_release.REQUIRED_IN_ZIP)

        # Verify collect_release_files & validate_update_archive allow .wav and reject studio_gallery_stars.json
        from studio.core.integrity_guard import PROTECTED_RELATIVE_PATHS

        protected_set = set(PROTECTED_RELATIVE_PATHS) | {"studio/integrity_manifest.json"}
        with TemporaryDirectory() as td:
            fake_root = Path(td) / "repo"
            fake_root.mkdir()
            for req in dict.fromkeys(tuple(build_release.REQUIRED_IN_ZIP) + tuple(protected_set)):
                fp = fake_root / req
                fp.parent.mkdir(parents=True, exist_ok=True)
                if req == "studio/app.py":
                    fp.write_bytes(b'STUDIO_VERSION = "0.5.3"\nRECOMMENDED_TELA_VERSION = "0.5.1"\nBEST_TELA_VERSION = "0.5.22"\n')
                elif req in protected_set and (repo_root / req).is_file():
                    fp.write_bytes((repo_root / req).read_bytes())
                else:
                    fp.write_bytes(b"RIFFDATA")
            entries = build_release.collect_release_files(fake_root)
            arc_names = {arc for _, arc in entries}
            self.assertIn("studio/static/video_done.wav", arc_names)

            built_zip = Path(td) / "test-release.zip"
            build_release.build_zip(fake_root, built_zip)
            val = updater.validate_update_archive(built_zip, require_core_files=True)
            self.assertIn("studio/static/video_done.wav", val["files"])

            leaked_zip = Path(td) / "leaked.zip"
            with zipfile.ZipFile(built_zip, "r") as zin, zipfile.ZipFile(leaked_zip, "w") as zout:
                for item in zin.infolist():
                    zout.writestr(item, zin.read(item.filename))
                zout.writestr("studio_gallery_stars.json", b'{"starred": []}')
            with self.assertRaises(ValueError):
                updater.validate_update_archive(leaked_zip, require_core_files=True)


if __name__ == "__main__":
    unittest.main()
