# -*- coding: utf-8 -*-
"""Comprehensive regression tests for v0.5.2 RSA-2048 integrity guard, License v1.1, and tela v0.5.22 adaptation."""

from __future__ import annotations

import json
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import studio.app as studio_app
from studio import model_registry, updater
from studio.core import integrity_guard
from tools import build_release, sign_integrity


def _write_minimal_safetensors(path: Path, header: dict, min_bytes: int = 0) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw_hdr = json.dumps(header, ensure_ascii=False).encode("utf-8")
    pad = (8 - (len(raw_hdr) % 8)) % 8
    raw_hdr = raw_hdr + (b" " * pad)
    path.write_bytes(struct.pack("<Q", len(raw_hdr)) + raw_hdr + b"\x00" * 64)
    if min_bytes > 0:
        with open(path, "r+b") as f:
            f.truncate(min_bytes)


def _write_0522_models_tree(
    mdir: Path,
    *,
    with_video_vae_fp16: bool = False,
    with_int4_te: bool = True,
    with_int8_te: bool = True,
    with_taeh3: bool = False,
    taeh3_subdir: str = "vae_approx",
    taeh3_filename: str = "taeh3_decoder_int8.safetensors",
) -> None:
    _write_minimal_safetensors(
        mdir / "diffusion_models" / "minimax-h3-ref2va-int4.safetensors",
        {
            "adaln_t_table": {"dtype": "BF16", "shape": [1], "data_offsets": [0, 2]},
            "blocks.0.qweight": {"dtype": "I8", "shape": [256, 256], "data_offsets": [0, 32]},
            "audio_proj.weight": {"dtype": "BF16", "shape": [256], "data_offsets": [32, 64]},
        },
        min_bytes=12 * 1024 * 1024,
    )
    if with_int4_te:
        _write_minimal_safetensors(
            mdir / "text_encoders" / "qwen3vl_32b_minimax_h3_int4.safetensors",
            {
                "model.layers.0.self_attn.q_proj.weight": {"dtype": "U8", "shape": [256, 256], "data_offsets": [0, 32]},
                "model.layers.0.self_attn.q_proj.scales": {"dtype": "BF16", "shape": [256], "data_offsets": [32, 64]},
            },
            min_bytes=105 * 1024 * 1024,
        )
    if with_int8_te:
        _write_minimal_safetensors(
            mdir / "text_encoders" / "qwen3vl_32b_minimax_h3_int8.safetensors",
            {
                "model.layers.0.self_attn.q_proj.weight": {"dtype": "I8", "shape": [256, 256], "data_offsets": [0, 32]},
                "model.layers.0.self_attn.q_proj.weight_scale": {"dtype": "BF16", "shape": [256], "data_offsets": [32, 64]},
            },
            min_bytes=105 * 1024 * 1024,
        )
    _write_minimal_safetensors(
        mdir / "vae" / "minimax_h3_video_vae_int8_convrot.safetensors",
        {"conv.weight": {"dtype": "I8", "shape": [16, 16], "data_offsets": [0, 32]}},
        min_bytes=6 * 1024 * 1024,
    )
    if with_video_vae_fp16:
        _write_minimal_safetensors(
            mdir / "vae" / "minimax_h3_video_vae_fp16.safetensors",
            {"conv.weight": {"dtype": "F16", "shape": [16, 16], "data_offsets": [0, 32]}},
            min_bytes=6 * 1024 * 1024,
        )
    _write_minimal_safetensors(
        mdir / "vae" / "minimax_h3_audio_vae_fp32.safetensors",
        {"conv.weight": {"dtype": "F32", "shape": [16, 16], "data_offsets": [0, 32]}},
        min_bytes=6 * 1024 * 1024,
    )
    _write_minimal_safetensors(
        mdir / "vae" / "ostris_h3_image_vae_fp16.safetensors",
        {"conv.weight": {"dtype": "F16", "shape": [16, 16], "data_offsets": [0, 32]}},
        min_bytes=6 * 1024 * 1024,
    )
    if with_taeh3:
        _write_minimal_safetensors(
            mdir / taeh3_subdir / taeh3_filename,
            {"dec.weight": {"dtype": "I8", "shape": [16, 16], "data_offsets": [0, 32]}},
            min_bytes=2 * 1024 * 1024,
        )


def _doc(ver: str = "0.5.22", gpu_cc: int = 89, **overrides) -> dict:
    base = {
        "ok": True,
        "tela_version": ver,
        "gpu_cc": gpu_cc,
        "gpu_name": "NVIDIA RTX 4090" if gpu_cc == 89 else "NVIDIA RTX 5090",
        "gpu_device": 0,
        "gpu_count": 1,
        "vram_total_gb": 24.0,
        "vram_free_gb": 22.0,
        "ram_total_gb": 64.0,
        "ram_avail_gb": 50.0,
        "commit_total_gb": 96.0,
        "commit_avail_gb": 80.0,
        "tela_caps": studio_app.compute_tela_capabilities(ver, probe_cli=False),
    }
    base.update(overrides)
    return base


def _cfg(mdir: Path, **overrides) -> dict:
    cfg = {
        "models_dir": str(mdir),
        "extra_models_dirs": [],
        "gpu_device": 0,
        "vram_policy": "auto",
        "vram_budget_mode": "recommended",
        "vram_budget_custom_gb": 0.0,
        "ram_budget_mode": "auto",
        "ram_budget_custom_gb": 0.0,
        "spill_dir": "",
        "text_quant": "auto",
        "text_int4": False,
        "gpu_limit": 0,
        "comfyui_fallback": False,
        "preview_mode": "auto",
    }
    cfg.update(overrides)
    return cfg


def _copy_protected_sandbox(dst_root: Path) -> dict[str, Any]:
    for rel in integrity_guard.PROTECTED_RELATIVE_PATHS:
        src = ROOT / rel
        dst = dst_root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(src.read_bytes())
    manifest_src = ROOT / "studio" / "integrity_manifest.json"
    manifest_dst = dst_root / "studio" / "integrity_manifest.json"
    manifest_dst.parent.mkdir(parents=True, exist_ok=True)
    manifest_data = json.loads(manifest_src.read_text(encoding="utf-8"))
    manifest_dst.write_text(json.dumps(manifest_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest_data


class _FakeUrlopenResp:
    def __init__(self, data: bytes) -> None:
        self._data = data

    def read(self) -> bytes:
        return self._data

    def __enter__(self) -> "_FakeUrlopenResp":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        return None


class LicenseAndIntegrityGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        integrity_guard.clear_integrity_cache()

    def tearDown(self) -> None:
        integrity_guard.clear_integrity_cache()

    def test_license_v11_and_protected_path_contract(self):
        root_lic = (ROOT / "LICENSE").read_text(encoding="utf-8")
        studio_lic = (ROOT / "studio" / "STUDIO_LICENSE.txt").read_text(encoding="utf-8")
        for txt in (root_lic, studio_lic):
            self.assertIn("Source-Available Community License, Version 1.1", txt)
            self.assertIn("Copyright (c) 2026 Shawll (panxxpan)", txt)
            self.assertIn("https://github.com/panxxpan/Tela-H3-Studio", txt)
            self.assertIn("Strict Non-Resale & No Paid Bundles Clause", txt)
            self.assertIn("Attribution & Anti-Resale Notice Integrity Clause", txt)
        self.assertNotIn("LICENSE", integrity_guard.PROTECTED_RELATIVE_PATHS)
        self.assertIn("studio/STUDIO_LICENSE.txt", integrity_guard.PROTECTED_RELATIVE_PATHS)
        self.assertIn("studio/core/integrity_guard.py", integrity_guard.PROTECTED_RELATIVE_PATHS)
        self.assertIn("studio/static/assets/author_avatar.png", integrity_guard.PROTECTED_RELATIVE_PATHS)
        self.assertNotIn("启动Tela创作中台.sh", integrity_guard.PROTECTED_RELATIVE_PATHS)
        self.assertIn("studio/bootstrap.sh", integrity_guard.PROTECTED_RELATIVE_PATHS)
        self.assertEqual(len(integrity_guard.PROTECTED_RELATIVE_PATHS), 10)
        self.assertNotIn(".png", integrity_guard.TEXT_HASH_EXTENSIONS)
        self.assertEqual(integrity_guard.OFFICIAL_AUTHOR_INFO["avatar_url"], "/static/assets/author_avatar.png")
        self.assertEqual(integrity_guard.OFFICIAL_AUTHOR_INFO["bilibili_url"], "https://space.bilibili.com/89585027")
        self.assertEqual(integrity_guard.OFFICIAL_AUTHOR_INFO["bilibili_charge_url"], "https://space.bilibili.com/89585027")
        self.assertEqual(integrity_guard.OFFICIAL_AUTHOR_INFO["xiaohongshu_url"], "https://xhslink.com/o/1JMscTuyXQg")
        self.assertEqual(integrity_guard.OFFICIAL_AUTHOR_INFO["repo_url"], "https://github.com/panxxpan/Tela-H3-Studio")
        self.assertEqual(integrity_guard.OFFICIAL_AUTHOR_INFO["x_url"], "https://x.com/Shawllpan")

    def test_rsa2048_signature_and_crlf_canonical_hashing(self):
        manifest = json.loads((ROOT / "studio" / "integrity_manifest.json").read_text(encoding="utf-8"))
        ok, reason = integrity_guard.verify_manifest_signature(manifest)
        self.assertTrue(ok, reason)
        self.assertEqual(len(integrity_guard.PUBLIC_MODULUS_N_HEX), 512)
        self.assertNotEqual(set(integrity_guard.PUBLIC_MODULUS_N_HEX), {"0"})

        # 1-char tamper in manifest files invalidates RSA signature
        bad_manifest = json.loads(json.dumps(manifest))
        bad_manifest["files"]["studio/static/js/main.js"] = "f" * 64
        ok_bad, _ = integrity_guard.verify_manifest_signature(bad_manifest)
        self.assertFalse(ok_bad)

        # CRLF vs LF canonical equivalence for text files
        with tempfile.TemporaryDirectory() as td:
            f_lf = Path(td) / "sample.py"
            f_crlf = Path(td) / "sample_win.py"
            f_lf.write_bytes(b"a = 1\nb = 2\n")
            f_crlf.write_bytes(b"a = 1\r\nb = 2\r\n")
            self.assertEqual(
                integrity_guard.compute_protected_file_sha256(f_lf),
                integrity_guard.compute_protected_file_sha256(f_crlf),
            )
            f_crlf.write_bytes(b"a = 1\r\nb = 3\r\n")
            self.assertNotEqual(
                integrity_guard.compute_protected_file_sha256(f_lf),
                integrity_guard.compute_protected_file_sha256(f_crlf),
            )

        # Pure-stdlib sign + verify roundtrip with ephemeral keypair
        ephem = sign_integrity.generate_rsa2048_keypair()
        self.assertEqual(len(ephem["n_hex"]), 512)
        test_m = {
            "schema": integrity_guard.INTEGRITY_MANIFEST_SCHEMA,
            "version": studio_app.STUDIO_VERSION,
            "notice_sha256": integrity_guard.compute_notice_sha256(),
            "files": {"run_tela.py": "a" * 64},
        }
        test_m["signature_hex"] = sign_integrity.sign_rsassa_pkcs1_v15_sha256(
            integrity_guard.build_manifest_canonical_bytes(test_m),
            ephem["n_hex"],
            ephem["d_hex"],
        )
        ok_ephem, _ = integrity_guard.verify_manifest_signature(test_m, public_n_hex=ephem["n_hex"])
        self.assertTrue(ok_ephem)

    def test_stage1_local_offline_passes_and_stage2_remote_branches(self):
        # Live repo passes Stage 1 cleanly without touching network
        with patch("urllib.request.urlopen", side_effect=AssertionError("Stage 1 must stay offline")):
            res_live = integrity_guard.verify_studio_integrity(trigger="startup")
        self.assertTrue(res_live["ok"], res_live)
        self.assertEqual(res_live["stage"], "local")
        self.assertFalse(res_live["remote_checked"])

        # Even if force_remote=True is requested offline, valid local RSA+SHA-256 still passes cleanly
        with patch("urllib.request.urlopen", side_effect=OSError("offline")):
            res_live_offline_remote = integrity_guard.verify_studio_integrity(trigger="manual", force_remote=True)
        self.assertTrue(res_live_offline_remote["ok"], res_live_offline_remote)
        self.assertEqual(res_live_offline_remote["stage"], "local")
        self.assertTrue(res_live_offline_remote["local_ok"])
        self.assertTrue(res_live_offline_remote["remote_checked"])
        self.assertIs(res_live_offline_remote["network_ok"], False)
        self.assertEqual(res_live_offline_remote["tampered_files"], [])

        with tempfile.TemporaryDirectory() as td:
            sandbox = Path(td) / "studio_box"
            official_manifest = _copy_protected_sandbox(sandbox)
            official_bytes = json.dumps(official_manifest, ensure_ascii=False).encode("utf-8")

            # Case A: Missing local manifest + valid remote manifest -> auto-recovers cache & passes
            (sandbox / "studio" / "integrity_manifest.json").unlink()
            with patch("urllib.request.urlopen", return_value=_FakeUrlopenResp(official_bytes)):
                res_a = integrity_guard.verify_studio_integrity(root_dir=sandbox, trigger="status")
            self.assertTrue(res_a["ok"], res_a)
            self.assertEqual(res_a["stage"], "remote_verified")
            self.assertTrue(res_a["network_ok"])
            self.assertTrue((sandbox / "studio" / "integrity_manifest.json").is_file())

            # Case B: Tampered main.js + valid remote manifest -> rejected with refund alarm
            (sandbox / "studio" / "static" / "js" / "main.js").write_text("// hacked by reseller\n", encoding="utf-8")
            integrity_guard.clear_integrity_cache()
            with patch("urllib.request.urlopen", return_value=_FakeUrlopenResp(official_bytes)):
                res_b = integrity_guard.verify_studio_integrity(root_dir=sandbox, trigger="status")
            self.assertFalse(res_b["ok"])
            self.assertEqual(res_b["stage"], "remote_rejected")
            self.assertEqual(res_b["reason"], "tampered_confirmed_by_remote")
            self.assertIn("studio/static/js/main.js", res_b["tampered_files"])
            self.assertIn("仅退款", res_b["alarm_message"])
            self.assertNotIn("SHA-256", res_b["alarm_message"])
            self.assertNotIn("RSA-2048", res_b["alarm_message"])

            # Case B2: 30s status cache avoids re-hitting network; manual bypasses cache
            with patch("urllib.request.urlopen", side_effect=AssertionError("Should use 30s cache for status")) as _m:
                res_cached = integrity_guard.verify_studio_integrity(root_dir=sandbox, trigger="status")
                self.assertEqual(res_cached["stage"], "remote_rejected")
            with patch("urllib.request.urlopen", return_value=_FakeUrlopenResp(official_bytes)) as mock_open:
                res_manual = integrity_guard.verify_studio_integrity(root_dir=sandbox, trigger="manual", force_remote=True)
                self.assertEqual(res_manual["stage"], "remote_rejected")
                self.assertGreaterEqual(mock_open.call_count, 1)

            # Case C: Tampered local + spoofed/unsigned remote manifest -> rejected as untrusted
            forged_manifest = json.loads(json.dumps(official_manifest))
            forged_manifest["files"]["studio/static/js/main.js"] = integrity_guard.compute_protected_file_sha256(
                sandbox / "studio" / "static" / "js" / "main.js"
            )
            forged_manifest["signature_hex"] = "0" * 512
            forged_bytes = json.dumps(forged_manifest).encode("utf-8")
            integrity_guard.clear_integrity_cache()
            with patch("urllib.request.urlopen", return_value=_FakeUrlopenResp(forged_bytes)):
                res_c = integrity_guard.verify_studio_integrity(root_dir=sandbox, trigger="manual", force_remote=True)
            self.assertFalse(res_c["ok"])
            self.assertEqual(res_c["stage"], "remote_unreachable")
            self.assertEqual(res_c["reason"], "untrusted_remote_manifest")

            # Case D: Tampered local + offline -> remote_unreachable
            integrity_guard.clear_integrity_cache()
            with patch("urllib.request.urlopen", side_effect=OSError("offline")):
                res_d = integrity_guard.verify_studio_integrity(root_dir=sandbox, trigger="task")
            self.assertFalse(res_d["ok"])
            self.assertEqual(res_d["stage"], "remote_unreachable")
            self.assertEqual(res_d["reason"], "local_failed_and_offline")
            self.assertFalse(res_d["network_ok"])
            self.assertIn("仅退款", res_d["alarm_message"])
            self.assertNotIn("SHA-256", res_d["alarm_message"])
            self.assertNotIn("RSA-2048", res_d["alarm_message"])

        # Candidate URL ordering puts explicit user mirror first
        urls = integrity_guard.build_remote_manifest_urls("0.5.2", update_mirror="https://my-proxy.example")
        self.assertTrue(urls[0].startswith("https://my-proxy.example/https://github.com/"))
        self.assertTrue(any("ghfast.top" in u for u in urls))
        self.assertTrue(any("/main/studio/integrity_manifest.json" in u for u in urls))

    def test_status_endpoints_403_task_gate_and_worker_abort(self):
        client = TestClient(studio_app.app)
        st = client.get("/api/status").json()
        self.assertEqual(st["version"], "0.5.9")
        self.assertEqual(st["boot_id"], integrity_guard.BOOT_ID)
        self.assertEqual(st["official_notice"]["repo"], "panxxpan/Tela-H3-Studio")
        self.assertIn("sponsor_qr_url", st)
        self.assertNotIn("sponsor_qr_url", integrity_guard.OFFICIAL_AUTHOR_INFO)
        self.assertTrue(st["integrity"]["ok"])

        from studio.services.media_gallery import _resolve_sponsor_qr_url

        with tempfile.TemporaryDirectory() as td_qr:
            fake_studio = Path(td_qr) / "studio"
            assets_dir = fake_studio / "static" / "assets"
            assets_dir.mkdir(parents=True, exist_ok=True)
            self.assertEqual(_resolve_sponsor_qr_url(fake_studio), "")
            (assets_dir / "sponsor_qr.webp").write_bytes(b"RIFFWEBP")
            self.assertTrue(_resolve_sponsor_qr_url(fake_studio).startswith("/static/assets/sponsor_qr.webp?m="))
            (assets_dir / "sponsor_qr.jpg").write_bytes(b"JPEG")
            self.assertTrue(_resolve_sponsor_qr_url(fake_studio).startswith("/static/assets/sponsor_qr.jpg?m="))
            (assets_dir / "sponsor_qr.png").write_bytes(b"PNG")
            self.assertTrue(_resolve_sponsor_qr_url(fake_studio).startswith("/static/assets/sponsor_qr.png?m="))

        ist = client.get("/api/integrity/status").json()
        self.assertTrue(ist["ok"])

        with patch("urllib.request.urlopen", side_effect=AssertionError("Local valid files must not hit network when force_remote=False")):
            r_local_verify = client.post("/api/integrity/verify", json={"force_remote": False})
            self.assertEqual(r_local_verify.status_code, 200)
            self.assertTrue(r_local_verify.json()["ok"])
            self.assertEqual(r_local_verify.json()["stage"], "local")

        with patch.object(
            studio_app,
            "verify_studio_integrity",
            return_value={
                "ok": False,
                "stage": "remote_unreachable",
                "reason": "local_failed_and_offline",
                "tampered_files": ["studio/static/js/main.js"],
                "alarm_message": "检测到篡改，请申请【仅退款】！",
            },
        ):
            r_verify = client.post("/api/integrity/verify", json={"force_remote": True})
            self.assertEqual(r_verify.status_code, 200)
            self.assertFalse(r_verify.json()["ok"])

            with patch.object(studio_app, "_enqueue_render_batch", side_effect=AssertionError("Must not enqueue when tampered")):
                for endpoint, body in (
                    ("/api/generate/video", {"prompt": "test"}),
                    ("/api/generate/image", {"prompt": "test"}),
                    ("/api/generate/swap", {"guide_video": "a.mp4", "ref_image": "b.png"}),
                    ("/api/generate/upscale", {"input_path": "a.mp4"}),
                    ("/api/extract-last-frame", {"video_path": "a.mp4"}),
                    ("/api/storyboard/concat", {"clips": ["a.mp4", "b.mp4"]}),
                    ("/api/history/fakeid/rerun", {}),
                    ("/api/swap/watch-prompt", {"guide_video": "a.mp4", "ref_image": "b.png"}),
                    ("/api/analyze-media", {"path": "a.png"}),
                    ("/api/ai-write-prompt", {"mode": "t2va", "idea": "a cat"}),
                    ("/api/polish-prompt", {"mode": "image", "raw_text": "a cat"}),
                ):
                    resp = client.post(endpoint, json=body)
                    self.assertEqual(resp.status_code, 403, f"{endpoint} returned {resp.status_code}: {resp.text}")
                    detail = resp.json()["detail"]
                    self.assertEqual(detail["code"], "integrity_failed")
                    self.assertIn("仅退款", detail["message"])

            # Direct worker & execution gate abort before spawning tela.exe
            with tempfile.TemporaryDirectory() as td:
                mdir = Path(td) / "models"
                with patch.object(studio_app.TASKS, "run_cmd", side_effect=AssertionError("Must not launch tela.exe")):
                    with self.assertRaises(RuntimeError) as ctx_err:
                        studio_app._worker_gen_video(studio_app.VideoGenReq(prompt="cat"), _cfg(mdir), _doc())
                    self.assertIn("仅退款", str(ctx_err.exception))

                    with self.assertRaises(RuntimeError) as ctx_exec:
                        from studio.services import generation_runner

                        generation_runner._execute_planned_tela_cmds({"cmd": ["tela.exe"]}, _cfg(mdir), Path(td) / "a.mp4", Path(td) / "a.mp4", False)
                    self.assertIn("仅退款", str(ctx_exec.exception))

    def test_updater_and_build_release_block_private_keys(self):
        self.assertFalse(updater.is_allowed_update_relpath(".keys/studio_integrity_private.json"))
        self.assertFalse(updater.is_allowed_update_relpath("studio/foo.private.json"))
        self.assertIn(".keys/", updater.FORBIDDEN_DIR_PREFIXES)
        self.assertIn("studio/STUDIO_LICENSE.txt", updater.REQUIRED_CORE_FILES)
        self.assertIn("studio/integrity_manifest.json", updater.REQUIRED_CORE_FILES)
        self.assertIn("studio/core/integrity_guard.py", updater.REQUIRED_CORE_FILES)
        self.assertIn("studio/static/assets/author_avatar.png", updater.REQUIRED_CORE_FILES)
        self.assertIn("studio/static/assets/author_avatar.png", build_release.REQUIRED_IN_ZIP)

        # Binary tamper detection on author_avatar.png triggers remote/offline rejection
        with tempfile.TemporaryDirectory() as td_bin:
            sb = Path(td_bin) / "bin_box"
            _copy_protected_sandbox(sb)
            av_path = sb / "studio" / "static" / "assets" / "author_avatar.png"
            av_bytes = bytearray(av_path.read_bytes())
            av_bytes[-1] ^= 0xFF
            av_path.write_bytes(bytes(av_bytes))
            integrity_guard.clear_integrity_cache()
            with patch("urllib.request.urlopen", side_effect=OSError("offline")):
                res_av = integrity_guard.verify_studio_integrity(root_dir=sb, trigger="task")
            self.assertFalse(res_av["ok"])
            self.assertIn("studio/static/assets/author_avatar.png", res_av["tampered_files"])

        with tempfile.TemporaryDirectory() as td:
            out_zip = Path(td) / f"Tela-H3-Studio-v{studio_app.STUDIO_VERSION}.zip"
            built = build_release.build_zip(ROOT, out_zip)
            self.assertTrue((built.parent / "integrity-manifest.json").is_file())
            val = updater.validate_update_archive(built, require_core_files=True)
            self.assertFalse(any(p.startswith(".keys/") or p.endswith(".private.json") for p in val["files"]))


class Tela0522EngineAdaptationTests(unittest.TestCase):
    def test_v0522_capabilities_and_cli_probe(self):
        self.assertEqual(studio_app.STUDIO_VERSION, "0.5.9")
        self.assertEqual(studio_app.BEST_TELA_VERSION, "0.5.26")

        caps_21 = studio_app.compute_tela_capabilities("0.5.21", probe_cli=False)
        caps_22 = studio_app.compute_tela_capabilities("0.5.22", probe_cli=False)
        caps_dev = studio_app.compute_tela_capabilities("0.5.21-dev", probe_cli=False)
        for flag in ("vae_video_dec_fp16", "text_w4a16", "preview_taeh3", "quantize_v2_mixed"):
            self.assertFalse(caps_21[flag], f"0.5.21 should not advertise {flag}")
            self.assertTrue(caps_22[flag], f"0.5.22 should advertise {flag}")
            self.assertTrue(caps_dev[flag], f"0.5.21-dev should advertise {flag}")

        with tempfile.TemporaryDirectory() as td:
            fake_exe = Path(td) / "tela.exe"
            fake_exe.write_bytes(b"MZ")

            def _fake_sub(cmd, **kw):
                sub = cmd[1] if len(cmd) > 1 else ""
                if sub == "render":
                    txt = "--quant vae-video-dec=int8|int8:bf16|int4|fp16 text=w4a16 --preview on:fps=24"
                else:
                    txt = "--keep-int8-blocks --av-lambda 0.5"
                return type("P", (), {"stdout": txt, "stderr": ""})()

            with (
                patch.object(studio_app, "TELA_EXE", fake_exe),
                patch.object(studio_app, "_CLI_CAPS_CACHE", {"sig": None, "caps": None}),
                patch.object(studio_app, "check_cublas_installed", return_value=True),
                patch.object(studio_app, "inject_nvidia_cuda_paths"),
                patch.object(studio_app.subprocess, "run", side_effect=_fake_sub),
            ):
                caps_live = studio_app.compute_tela_capabilities("0.5.21", probe_cli=True)
            for flag in ("vae_video_dec_fp16", "text_w4a16", "preview_taeh3", "quantize_v2_mixed"):
                self.assertTrue(caps_live[flag], flag)

    def test_taeh3_catalog_scanner_vae_fallback_and_extra_roots(self):
        entry = next((m for m in model_registry.MODEL_CATALOG if m["id"] == "taeh3_preview_int8"), None)
        self.assertIsNotNone(entry)
        self.assertEqual(entry["category"], "vae_approx")

        with tempfile.TemporaryDirectory() as td:
            mdir = Path(td) / "models"
            _write_0522_models_tree(mdir, with_taeh3=False)
            scan_none = model_registry.scan_models_directory(mdir, gpu_cc=89, tela_version="0.5.22")
            self.assertFalse(scan_none["has_preview_taeh3"])

            # Primary vae_approx/
            _write_0522_models_tree(mdir, with_taeh3=True, taeh3_subdir="vae_approx")
            scan_direct = model_registry.scan_models_directory(mdir, gpu_cc=89, tela_version="0.5.22")
            self.assertTrue(scan_direct["has_preview_taeh3"])
            self.assertFalse(scan_direct["preview_taeh3_from_fallback"])

        with tempfile.TemporaryDirectory() as td:
            # Primary vae/ alt filename
            mdir = Path(td) / "models"
            _write_0522_models_tree(mdir, with_taeh3=True, taeh3_subdir="vae", taeh3_filename="taeh3.safetensors")
            scan_vae_dir = model_registry.scan_models_directory(mdir, gpu_cc=89, tela_version="0.5.22")
            self.assertTrue(scan_vae_dir["has_preview_taeh3"])
            self.assertFalse(scan_vae_dir["preview_taeh3_from_fallback"])

        with tempfile.TemporaryDirectory() as td:
            # Extra fallback root -> preview_taeh3_from_fallback=True
            mdir = Path(td) / "models"
            fb = Path(td) / "comfy_models"
            _write_0522_models_tree(mdir, with_taeh3=False)
            _write_minimal_safetensors(fb / "vae_approx" / "taeh3_decoder_int8.safetensors", {"dec.weight": {"dtype": "I8", "shape": [16, 16], "data_offsets": [0, 32]}})
            scan_fb = model_registry.scan_models_directory(mdir, gpu_cc=89, extra_roots=[fb], tela_version="0.5.22")
            self.assertTrue(scan_fb["has_preview_taeh3"])
            self.assertTrue(scan_fb["preview_taeh3_from_fallback"])
            self.assertIn("taeh3_decoder_int8.safetensors", scan_fb["preview_taeh3_path"])

    def test_text_w4a16_and_int4_fail_fast_guards(self):
        with tempfile.TemporaryDirectory() as td:
            mdir = Path(td) / "models"
            # Only INT8 text encoder installed, missing INT4 prebuilt
            _write_0522_models_tree(mdir, with_int4_te=False, with_int8_te=True)

            # text=w4a16 on 0.5.22 routes cleanly to INT8 encoder without conflicts
            req = studio_app.VideoGenReq(prompt="A fox runs cleanly")
            p_w4a16 = studio_app.compile_video_plan(req, _cfg(mdir, text_quant="w4a16"), _doc("0.5.22"), is_preview=True)
            self.assertFalse(any(c["hard"] for c in p_w4a16["conflicts"]), p_w4a16["conflicts"])
            joined = " ".join(p_w4a16["cmd"])
            self.assertIn("--quant text=w4a16", joined)
            self.assertIn("qwen3vl_32b_minimax_h3_int8.safetensors", joined)

            # text=w4a16 on 0.5.21 emits hard L0 conflict
            p_old = studio_app.compile_video_plan(req, _cfg(mdir, text_quant="w4a16"), _doc("0.5.21"), is_preview=True)
            cids_old = {c["id"] for c in p_old["conflicts"]}
            self.assertIn("text_w4a16_requires_0522", cids_old)

            # text=int4 on 0.5.22 without prebuilt INT4 emits hard conflict text_int4_missing_prebuilt_0522
            p_missing_int4 = studio_app.compile_video_plan(req, _cfg(mdir, text_quant="int4"), _doc("0.5.22"), is_preview=True)
            cids_int4 = {c["id"] for c in p_missing_int4["conflicts"]}
            self.assertIn("text_int4_missing_prebuilt_0522", cids_int4)

            # Installing INT4 satisfies the guard
            _write_0522_models_tree(mdir, with_int4_te=True, with_int8_te=True)
            p_ok_int4 = studio_app.compile_video_plan(req, _cfg(mdir, text_quant="int4"), _doc("0.5.22"), is_preview=True)
            cids_ok = {c["id"] for c in p_ok_int4["conflicts"]}
            self.assertNotIn("text_int4_missing_prebuilt_0522", cids_ok)

    def test_vae_video_dec_fp16_cli_and_guards(self):
        with tempfile.TemporaryDirectory() as td:
            mdir = Path(td) / "models"
            _write_0522_models_tree(mdir, with_video_vae_fp16=False)
            req = studio_app.VideoGenReq(prompt="ocean waves", vae_dec_quant="fp16")

            # Missing video_vae_fp16 on 0.5.22 -> conflict + readiness false
            p_miss = studio_app.compile_video_plan(req, _cfg(mdir), _doc("0.5.22"), is_preview=True)
            self.assertIn("vae_dec_fp16_missing_weights", {c["id"] for c in p_miss["conflicts"]})
            self.assertFalse(studio_app._plan_readiness(p_miss, "video")["ready"])

            # On 0.5.21 -> version requirement conflict
            p_old = studio_app.compile_video_plan(req, _cfg(mdir), _doc("0.5.21"), is_preview=True)
            self.assertIn("vae_dec_fp16_requires_0522", {c["id"] for c in p_old["conflicts"]})

            # Install FP16 VAE in primary vae/ -> emits --quant vae-video-dec=fp16 without int8 --video-vae-decode
            _write_0522_models_tree(mdir, with_video_vae_fp16=True)
            p_ok = studio_app.compile_video_plan(req, _cfg(mdir), _doc("0.5.22"), is_preview=True)
            self.assertNotIn("vae_dec_fp16_missing_weights", {c["id"] for c in p_ok["conflicts"]})
            cmd_str = " ".join(p_ok["cmd"])
            self.assertIn("--quant vae-video-dec=fp16", cmd_str)
            self.assertNotIn("minimax_h3_video_vae_int8_convrot.safetensors", cmd_str)

        # Nested/fallback video_vae_fp16 must put --video-vae-decode BEFORE --quant vae-video-dec=fp16
        with tempfile.TemporaryDirectory() as td:
            mdir = Path(td) / "models"
            fb = Path(td) / "fb"
            _write_0522_models_tree(mdir, with_video_vae_fp16=False)
            _write_minimal_safetensors(fb / "vae" / "minimax_h3_video_vae_fp16.safetensors", {"conv.weight": {"dtype": "F16", "shape": [16, 16], "data_offsets": [0, 32]}})
            req = studio_app.VideoGenReq(prompt="ocean waves", vae_dec_quant="fp16")
            p_fb = studio_app.compile_video_plan(
                req,
                _cfg(mdir, extra_models_dirs=[str(fb)]),
                _doc("0.5.22"),
                is_preview=True,
            )
            cmd = p_fb["cmd"]
            dec_flag_idx = cmd.index("--video-vae-decode")
            q_idx = next(i for i in range(len(cmd) - 1) if cmd[i] == "--quant" and cmd[i + 1] == "vae-video-dec=fp16")
            self.assertLess(dec_flag_idx, q_idx)
            self.assertIn("minimax_h3_video_vae_fp16.safetensors", cmd[dec_flag_idx + 1])

    def test_unified_preview_modes_domestic_fallback_and_non_ascii_staging(self):
        with tempfile.TemporaryDirectory() as td:
            mdir = Path(td) / "models"
            _write_0522_models_tree(mdir, with_taeh3=False)
            vreq = studio_app.VideoGenReq(prompt="fox walking")
            ireq = studio_app.ImageGenReq(prompt="fox portrait")

            # 0.5.22 + auto + NO taeh3 -> linear (prevents HuggingFace hang in China)
            pv_lin = studio_app.compile_video_plan(vreq, _cfg(mdir, preview_mode="auto"), _doc("0.5.22"), is_preview=True)
            self.assertEqual(pv_lin["cmd"][pv_lin["cmd"].index("--preview") + 1], "linear")

            # 0.5.21 + auto -> on; 0.5.21 + off -> off
            pv_21 = studio_app.compile_video_plan(vreq, _cfg(mdir, preview_mode="auto"), _doc("0.5.21"), is_preview=True)
            self.assertEqual(pv_21["cmd"][pv_21["cmd"].index("--preview") + 1], "on")
            pv_21_off = studio_app.compile_video_plan(vreq, _cfg(mdir, preview_mode="off"), _doc("0.5.21"), is_preview=True)
            self.assertEqual(pv_21_off["cmd"][pv_21_off["cmd"].index("--preview") + 1], "off")

            # Install taeh3 in primary vae_approx -> video uses on:fps=12, image uses on (no :fps=)
            _write_0522_models_tree(mdir, with_taeh3=True)
            pv_tae = studio_app.compile_video_plan(vreq, _cfg(mdir, preview_mode="auto"), _doc("0.5.22"), is_preview=True)
            self.assertEqual(pv_tae["cmd"][pv_tae["cmd"].index("--preview") + 1], "on:fps=12")
            pi_tae = studio_app.compile_image_plan(ireq, _cfg(mdir, preview_mode="auto"), _doc("0.5.22"), is_preview=True)
            self.assertEqual(pi_tae["cmd"][pi_tae["cmd"].index("--preview") + 1], "on")

            # Fallback taeh3 + taeh3_24 -> <abs_path>:fps=24
            (mdir / "vae_approx" / "taeh3_decoder_int8.safetensors").unlink(missing_ok=True)
            fb = Path(td) / "fb_tae"
            _write_minimal_safetensors(fb / "vae_approx" / "taeh3_decoder_int8.safetensors", {"dec.weight": {"dtype": "I8", "shape": [16, 16], "data_offsets": [0, 32]}})
            pv_fb24 = studio_app.compile_video_plan(
                vreq,
                _cfg(mdir, extra_models_dirs=[str(fb)], preview_mode="taeh3_24"),
                _doc("0.5.22"),
                is_preview=True,
            )
            pv_val = pv_fb24["cmd"][pv_fb24["cmd"].index("--preview") + 1]
            self.assertTrue(pv_val.endswith(":fps=24"))
            self.assertIn("taeh3_decoder_int8.safetensors", pv_val)

            # Non-ASCII --preview staging on Windows
            cn_dir = Path(td) / "中文模型"
            cn_tae = cn_dir / "taeh3_decoder_int8.safetensors"
            _write_minimal_safetensors(cn_tae, {"dec.weight": {"dtype": "I8", "shape": [16, 16], "data_offsets": [0, 32]}})
            out_dir = Path(td) / "outputs"
            out_dir.mkdir(parents=True, exist_ok=True)
            fake_os = SimpleNamespace(name="nt", link=os.link, environ=os.environ)
            with (
                patch.object(studio_app, "OUTPUT_DIR", out_dir),
                patch.object(studio_app, "os", fake_os),
            ):
                staged_cmd, staged_files = studio_app._stage_tela_cmd_for_windows(
                    ["tela.exe", "render", "--preview", f"{cn_tae}:fps=12"]
                )
            try:
                prv_val = staged_cmd[staged_cmd.index("--preview") + 1]
                self.assertTrue(prv_val.isascii())
                self.assertTrue(prv_val.endswith(":fps=12"))
            finally:
                for sf in staged_files:
                    sf.unlink(missing_ok=True)

            # SettingsReq preview_mode persistence & validation
            cfg_file = Path(td) / "studio_config.json"
            with patch.object(studio_app, "CONFIG_FILE", cfg_file):
                studio_app.save_config(studio_app.load_config())
                studio_app.save_settings_service(studio_app.SettingsReq(preview_mode="taeh3_24"))
                self.assertEqual(studio_app.load_config()["preview_mode"], "taeh3_24")
                with self.assertRaises(HTTPException) as bad_pm:
                    studio_app.save_settings_service(studio_app.SettingsReq(preview_mode="invalid_mode"))
                self.assertEqual(bad_pm.exception.status_code, 400)

    def test_quantize_v2_mixed_flags_forwarded_on_0522(self):
        with tempfile.TemporaryDirectory() as td:
            mdir = Path(td) / "models"
            src_ckpt = mdir / "diffusion_models" / "minimax-h3-base.safetensors"
            _write_minimal_safetensors(src_ckpt, {"w": {"dtype": "BF16", "shape": [16, 16], "data_offsets": [0, 32]}})
            dst_ckpt = mdir / "diffusion_models" / "minimax-h3-base-local-int4.safetensors"

            captured_cmds: list[list[str]] = []

            def _fake_run_cmd(cmd, **kw):
                captured_cmds.append(list(cmd))
                _write_minimal_safetensors(dst_ckpt, {"w": {"dtype": "I8", "shape": [16, 16], "data_offsets": [0, 32]}})
                return 0

            with (
                patch.object(studio_app.TASKS, "run_cmd", side_effect=_fake_run_cmd),
                patch.object(studio_app.TASKS, "log"),
                patch.object(studio_app, "get_tela_version", return_value="0.5.22"),
            ):
                studio_app._worker_quantize(
                    mdir,
                    "minimax-h3-base.safetensors",
                    "int4",
                    "minimax-h3-base-local-int4.safetensors",
                    av_lambda=0.35,
                    keep_int8_blocks="0-3,40",
                )
            self.assertEqual(len(captured_cmds), 1)
            c22 = captured_cmds[0]
            self.assertIn("--av-lambda", c22)
            self.assertEqual(c22[c22.index("--av-lambda") + 1], "0.35")
            self.assertIn("--keep-int8-blocks", c22)
            self.assertEqual(c22[c22.index("--keep-int8-blocks") + 1], "0-3,40")

            captured_cmds.clear()
            with (
                patch.object(studio_app.TASKS, "run_cmd", side_effect=_fake_run_cmd),
                patch.object(studio_app.TASKS, "log"),
                patch.object(studio_app, "get_tela_version", return_value="0.5.21"),
            ):
                studio_app._worker_quantize(
                    mdir,
                    "minimax-h3-base.safetensors",
                    "int4",
                    "minimax-h3-base-local-int4.safetensors",
                    av_lambda=0.35,
                    keep_int8_blocks="0-3,40",
                )
            self.assertNotIn("--av-lambda", captured_cmds[0])
            self.assertNotIn("--keep-int8-blocks", captured_cmds[0])


if __name__ == "__main__":
    unittest.main()
