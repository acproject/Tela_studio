# -*- coding: utf-8 -*-
"""Regression and unit tests for Tela Studio v0.5.5 features and architecture contracts."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import studio.app as studio_app
from studio import canvas_patch_updater, schemas
from studio.compilers import specs_features
from studio.core import config_store, context as core_context, hardware_doctor
from studio.services import generation_runner


def _write_safetensors(path: Path, header: dict, min_bytes: int = 2 * 1024 * 1024) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(header, ensure_ascii=False).encode("utf-8")
    pad = (8 - (len(raw) % 8)) % 8
    raw += b" " * pad
    path.write_bytes(struct.pack("<Q", len(raw)) + raw + b"\x00" * 64)
    if min_bytes > 0:
        with open(path, "r+b") as fh:
            fh.truncate(min_bytes)


def _setup_mock_models(mdir: Path) -> None:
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


class _FakeOsProxy:
    """Proxies real `os` attributes while overriding `.name` for cross-platform tests."""

    def __init__(self, name: str) -> None:
        self.name = name

    def __getattr__(self, item: str):
        return getattr(os, item)


def _has_metadata_flag(tokens: list[str], value: str) -> bool:
    for idx, tok in enumerate(tokens):
        if tok == "--metadata" and idx + 1 < len(tokens) and tokens[idx + 1] == value:
            return True
    return False


class VersionV055Tests(unittest.TestCase):
    def test_studio_version_is_055(self):
        self.assertEqual(studio_app.STUDIO_VERSION, "0.5.9")
        self.assertEqual(core_context.STUDIO_VERSION, "0.5.9")


class WindowsFfmpegAutoSidecarTests(unittest.TestCase):
    def test_long_prompt_and_shots_auto_sidecar_on_windows_video_and_swap(self):
        long_prompt = "A cinematic handheld tracking shot through neon mist. " * 140  # > 7000 chars
        self.assertGreaterEqual(
            specs_features._estimate_windows_ffmpeg_metadata_chars(SimpleNamespace(prompt=long_prompt)),
            specs_features.WIN_FFMPEG_EMBED_SAFE_CHARS,
        )
        long_shots = [
            {"prompt": ("Wide dolly over misty peaks at dawn. " * 30).strip(), "seconds": 2.5}
            for _ in range(6)
        ]
        self.assertGreaterEqual(
            specs_features._estimate_windows_ffmpeg_metadata_chars(SimpleNamespace(shots=long_shots)),
            specs_features.WIN_FFMPEG_EMBED_SAFE_CHARS,
        )

        with tempfile.TemporaryDirectory() as td:
            mdir = Path(td) / "models"
            _setup_mock_models(mdir)
            cfg = _cfg(mdir)
            doc = _doc("0.5.24")

            with patch.object(studio_app, "os", _FakeOsProxy("nt")):
                # 1. Video with long prompt on Windows
                req_vid = schemas.VideoGenReq(
                    prompt=long_prompt,
                    checkpoint="minimax-h3-fl2va-int8.safetensors",
                    lora="none",
                    sampler="euler",
                    steps=20,
                    mp="0.4",
                    seconds=5.0,
                )
                plan_vid = studio_app.compile_video_plan(req_vid, cfg, doc, is_preview=True)
                self.assertTrue(_has_metadata_flag(plan_vid["cmd"], "sidecar"), plan_vid["cmd"])
                self.assertEqual(plan_vid["effective"]["metadata_mode"], "sidecar")
                c_vid = [c for c in plan_vid["conflicts"] if c["id"] == "win_ffmpeg_metadata_auto_sidecar"]
                self.assertEqual(len(c_vid), 1, plan_vid["conflicts"])
                self.assertEqual(c_vid[0]["layer"], "L2")
                self.assertEqual(c_vid[0]["severity"], "info")
                self.assertFalse(c_vid[0]["hard"])
                self.assertFalse(plan_vid["has_warnings"], plan_vid["conflicts"])
                self.assertFalse(plan_vid["has_errors"], plan_vid["conflicts"])
                self.assertTrue(plan_vid["ok"])

                # 2. Video storyboard shots with long shots list on Windows
                req_shots = schemas.VideoGenReq(
                    video_submode="shots",
                    shots=long_shots,
                    checkpoint="minimax-h3-fl2va-int8.safetensors",
                    lora="none",
                    sampler="euler",
                    steps=20,
                    mp="0.4",
                    seconds=5.0,
                )
                plan_shots = studio_app.compile_video_plan(req_shots, cfg, doc, is_preview=True)
                self.assertTrue(_has_metadata_flag(plan_shots["cmd"], "sidecar"), plan_shots["cmd"])
                self.assertEqual(plan_shots["effective"]["metadata_mode"], "sidecar")
                c_shots = [c for c in plan_shots["conflicts"] if c["id"] == "win_ffmpeg_metadata_auto_sidecar"]
                self.assertEqual(len(c_shots), 1, plan_shots["conflicts"])
                self.assertEqual(c_shots[0]["layer"], "L2")
                self.assertEqual(c_shots[0]["severity"], "info")
                self.assertFalse(c_shots[0]["hard"])
                self.assertFalse(plan_shots["has_warnings"], plan_shots["conflicts"])
                self.assertFalse(plan_shots["has_errors"], plan_shots["conflicts"])

                # 3. Swap with long prompt_neg on Windows
                req_swap = schemas.SwapGenReq(
                    guide_video="guide.mp4",
                    role_image="role.png",
                    swap_engine="ref2va",
                    checkpoint="minimax-h3-ref2va-int8.safetensors",
                    lora="none",
                    sampler="euler",
                    steps=20,
                    mp="0.4",
                    duration_mode="preview_5s",
                    prompt_neg=long_prompt,
                )
                plan_swap = studio_app.compile_swap_plan(req_swap, cfg, doc, is_preview=True)
                self.assertTrue(_has_metadata_flag(plan_swap["cmd"], "sidecar"), plan_swap["cmd"])
                self.assertEqual(plan_swap["effective"]["metadata_mode"], "sidecar")
                c_swap = [c for c in plan_swap["conflicts"] if c["id"] == "win_ffmpeg_metadata_auto_sidecar"]
                self.assertEqual(len(c_swap), 1, plan_swap["conflicts"])
                self.assertEqual(c_swap[0]["layer"], "L2")
                self.assertEqual(c_swap[0]["severity"], "info")
                self.assertFalse(c_swap[0]["hard"])
                self.assertFalse(plan_swap["has_warnings"], plan_swap["conflicts"])
                self.assertFalse(plan_swap["has_errors"], plan_swap["conflicts"])

        # 4. Direct helper contract with explicit is_windows=True for swap/video
        for kind in ("video", "swap"):
            conflicts: list[dict] = []
            flags, eff = specs_features._build_v0521_inference_flags(
                SimpleNamespace(prompt=long_prompt, metadata_mode="embed"),
                cfg={},
                doc=doc,
                conflicts=conflicts,
                tela_caps=doc["tela_caps"],
                eff_cfg=1.0,
                task_kind=kind,
                is_windows=True,
            )
            self.assertEqual(flags, ["--metadata", "sidecar"])
            self.assertEqual(eff["metadata_mode"], "sidecar")
            self.assertEqual(len(conflicts), 1)
            self.assertEqual(conflicts[0]["id"], "win_ffmpeg_metadata_auto_sidecar")
            self.assertEqual(conflicts[0]["layer"], "L2")
            self.assertEqual(conflicts[0]["severity"], "info")

    def test_auto_sidecar_skips_short_prompt_image_non_windows_and_explicit_none(self):
        long_prompt = "B" * 6200
        short_prompt = "A quiet riverside morning."

        with tempfile.TemporaryDirectory() as td:
            mdir = Path(td) / "models"
            _setup_mock_models(mdir)
            cfg = _cfg(mdir)
            doc = _doc("0.5.24")

            # Short prompt on Windows -> stays embed, no --metadata flag, no info conflict
            with patch.object(studio_app, "os", _FakeOsProxy("nt")):
                plan_short = studio_app.compile_video_plan(
                    schemas.VideoGenReq(
                        prompt=short_prompt,
                        checkpoint="minimax-h3-fl2va-int8.safetensors",
                        lora="none",
                        sampler="euler",
                        steps=20,
                        mp="0.4",
                    ),
                    cfg,
                    doc,
                    is_preview=True,
                )
                self.assertEqual(plan_short["effective"]["metadata_mode"], "embed")
                self.assertNotIn("--metadata", plan_short["cmd"])
                self.assertFalse(any(c["id"] == "win_ffmpeg_metadata_auto_sidecar" for c in plan_short["conflicts"]))

                # Image task even with long prompt on Windows -> stays embed
                plan_img = studio_app.compile_image_plan(
                    schemas.ImageGenReq(
                        prompt=long_prompt,
                        checkpoint="minimax-h3-image-bf16.safetensors",
                        lora="none",
                        sampler="euler",
                        steps=20,
                    ),
                    cfg,
                    doc,
                    is_preview=True,
                )
                self.assertEqual(plan_img["effective"]["metadata_mode"], "embed")
                self.assertNotIn("--metadata", plan_img["cmd"])
                self.assertFalse(any(c["id"] == "win_ffmpeg_metadata_auto_sidecar" for c in plan_img["conflicts"]))

                # Explicit metadata_mode="none" on Windows with long prompt -> keeps none, no override
                plan_none = studio_app.compile_video_plan(
                    schemas.VideoGenReq(
                        prompt=long_prompt,
                        checkpoint="minimax-h3-fl2va-int8.safetensors",
                        lora="none",
                        sampler="euler",
                        steps=20,
                        mp="0.4",
                        metadata_mode="none",
                    ),
                    cfg,
                    doc,
                    is_preview=True,
                )
                self.assertEqual(plan_none["effective"]["metadata_mode"], "none")
                self.assertTrue(_has_metadata_flag(plan_none["cmd"], "none"), plan_none["cmd"])
                self.assertFalse(_has_metadata_flag(plan_none["cmd"], "sidecar"), plan_none["cmd"])
                self.assertFalse(any(c["id"] == "win_ffmpeg_metadata_auto_sidecar" for c in plan_none["conflicts"]))

            # Non-Windows (is_windows=False) even with long prompt -> stays embed
            with patch.object(studio_app, "os", _FakeOsProxy("posix")):
                plan_posix = studio_app.compile_video_plan(
                    schemas.VideoGenReq(
                        prompt=long_prompt,
                        checkpoint="minimax-h3-fl2va-int8.safetensors",
                        lora="none",
                        sampler="euler",
                        steps=20,
                        mp="0.4",
                    ),
                    cfg,
                    doc,
                    is_preview=True,
                )
                self.assertEqual(plan_posix["effective"]["metadata_mode"], "embed")
                self.assertNotIn("--metadata", plan_posix["cmd"])
                self.assertFalse(any(c["id"] == "win_ffmpeg_metadata_auto_sidecar" for c in plan_posix["conflicts"]))

        # Direct helper checks for is_windows=False, image, and metadata_mode="none"
        for kw in (
            {"task_kind": "video", "is_windows": False, "prompt": long_prompt, "metadata_mode": "embed"},
            {"task_kind": "image", "is_windows": True, "prompt": long_prompt, "metadata_mode": "embed"},
            {"task_kind": "video", "is_windows": True, "prompt": short_prompt, "metadata_mode": "embed"},
        ):
            conflicts_case: list[dict] = []
            flags_case, eff_case = specs_features._build_v0521_inference_flags(
                SimpleNamespace(prompt=kw["prompt"], metadata_mode=kw["metadata_mode"]),
                cfg={},
                doc=doc,
                conflicts=conflicts_case,
                tela_caps=doc["tela_caps"],
                eff_cfg=1.0,
                task_kind=kw["task_kind"],
                is_windows=kw["is_windows"],
            )
            self.assertEqual(flags_case, [], kw)
            self.assertEqual(eff_case["metadata_mode"], "embed", kw)
            self.assertEqual(conflicts_case, [], kw)

        conflicts_none: list[dict] = []
        flags_none, eff_none = specs_features._build_v0521_inference_flags(
            SimpleNamespace(prompt=long_prompt, metadata_mode="none"),
            cfg={},
            doc=doc,
            conflicts=conflicts_none,
            tela_caps=doc["tela_caps"],
            eff_cfg=1.0,
            task_kind="video",
            is_windows=True,
        )
        self.assertEqual(flags_none, ["--metadata", "none"])
        self.assertEqual(eff_none["metadata_mode"], "none")
        self.assertEqual(conflicts_none, [])

    def test_finalize_render_out_path_moves_sidecars_without_touching_meta_json(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            stage_dir = root / "stage"
            out_dir = root / "outputs"
            stage_dir.mkdir()
            out_dir.mkdir()

            tela_target = stage_dir / "stage_001.mp4"
            final_out = out_dir / "中文成片_final.mp4"
            sc_media = Path(f"{tela_target}.json")
            sc_stem = tela_target.with_suffix(".json")
            stage_meta = tela_target.with_suffix(".meta.json")

            tela_target.write_bytes(b"MP4DATA")
            sc_media.write_text('{"kind":"media_json"}', encoding="utf-8")
            sc_stem.write_text('{"kind":"stem_json"}', encoding="utf-8")
            stage_meta.write_text('{"kind":"studio_meta"}', encoding="utf-8")

            generation_runner._finalize_render_out_path(tela_target, final_out, staged=True)

            self.assertTrue(final_out.is_file())
            self.assertFalse(tela_target.exists())
            self.assertTrue(Path(f"{final_out}.json").is_file())
            self.assertEqual(Path(f"{final_out}.json").read_text(encoding="utf-8"), '{"kind":"media_json"}')
            self.assertTrue(final_out.with_suffix(".json").is_file())
            self.assertEqual(final_out.with_suffix(".json").read_text(encoding="utf-8"), '{"kind":"stem_json"}')
            self.assertFalse(sc_media.exists())
            self.assertFalse(sc_stem.exists())
            # .meta.json must not be moved or deleted
            self.assertTrue(stage_meta.is_file())
            self.assertFalse(final_out.with_suffix(".meta.json").exists())

    def test_execute_planned_tela_cmds_cleans_stage2_sidecars_and_preserves_meta_json(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            stage_dir = root / "stage"
            out_dir = root / "outputs"
            stage_dir.mkdir()
            out_dir.mkdir()

            stage2_tmp = stage_dir / "stage2_tmp.mp4"
            tela_out = stage_dir / "staged_final.mp4"
            final_out = out_dir / "最终输出.mp4"

            stage2_meta = stage2_tmp.with_suffix(".meta.json")
            stage2_meta.write_text('{"keep":"stage2_meta"}', encoding="utf-8")
            final_meta = final_out.with_suffix(".meta.json")
            final_meta.write_text('{"keep":"final_meta"}', encoding="utf-8")

            calls: list[list[str]] = []

            class _FakeTasks:
                def log(self, _msg: str) -> None:
                    pass

                def run_cmd(self, cmd: list[str], **_kw) -> int:
                    calls.append(list(cmd))
                    if cmd == ["stage1"]:
                        stage2_tmp.write_bytes(b"STAGE1")
                        Path(f"{stage2_tmp}.json").write_text('{"s1":"media"}', encoding="utf-8")
                        stage2_tmp.with_suffix(".json").write_text('{"s1":"stem"}', encoding="utf-8")
                    elif cmd == ["stage2"]:
                        tela_out.write_bytes(b"STAGE2")
                        Path(f"{tela_out}.json").write_text('{"s2":"media"}', encoding="utf-8")
                        tela_out.with_suffix(".json").write_text('{"s2":"stem"}', encoding="utf-8")
                    return 0

            plan = {
                "cmd": ["stage1"],
                "post_upscale_cmd": ["stage2"],
                "stage2_tmp_path": str(stage2_tmp),
            }
            with (
                patch.object(studio_app, "enforce_task_integrity_or_raise", return_value=None),
                patch.object(studio_app, "TASKS", _FakeTasks()),
                patch.object(studio_app, "_tela_runtime_env", return_value={}),
                patch.object(generation_runner, "_verify_stage2_output_media", return_value=("verified", "")),
            ):
                rc = generation_runner._execute_planned_tela_cmds(
                    plan,
                    {},
                    tela_out,
                    final_out,
                    is_staged=True,
                )

            self.assertEqual(rc, 0)
            self.assertEqual(calls, [["stage1"], ["stage2"]])
            # stage2_tmp media and its .json sidecars must be cleaned up
            self.assertFalse(stage2_tmp.exists())
            self.assertFalse(Path(f"{stage2_tmp}.json").exists())
            self.assertFalse(stage2_tmp.with_suffix(".json").exists())
            # .meta.json must be preserved
            self.assertTrue(stage2_meta.is_file())
            self.assertTrue(final_meta.is_file())
            # Final output and its staged .json sidecars are moved cleanly; staging source sidecars cleaned
            self.assertTrue(final_out.is_file())
            self.assertTrue(Path(f"{final_out}.json").is_file())
            self.assertTrue(final_out.with_suffix(".json").is_file())
            self.assertFalse(tela_out.exists())
            self.assertFalse(Path(f"{tela_out}.json").exists())
            self.assertFalse(tela_out.with_suffix(".json").exists())


class ArchitectureAndUiContractsV055Tests(unittest.TestCase):
    def test_pr81_and_pr79_static_contracts(self):
        main_js = (ROOT / "studio" / "static" / "js" / "main.js").read_text(encoding="utf-8")
        self.assertIn("globalThis.__telaState = state;", main_js)

        canvas_css = (ROOT / "studio" / "static" / "canvas" / "tela-canvas.css").read_text(encoding="utf-8")
        self.assertIn("#telaCanvasOverlay", canvas_css)
        self.assertRegex(canvas_css, r"#telaCanvasOverlay\s*\{[^}]*color-scheme\s*:\s*dark")
        self.assertRegex(
            canvas_css,
            r"#telaCanvasOverlay\s+input[^\{]*#telaCanvasOverlay\s+textarea[^\{]*#telaCanvasOverlay\s+select\s*\{[^}]*color-scheme\s*:\s*dark[^}]*background-color\s*:\s*#111827",
        )

    def test_issue77_css_and_js_line_count_contracts(self):
        comp_css = (ROOT / "studio" / "static" / "css" / "components.css").read_text(encoding="utf-8")

        ss_menu_m = re.search(r"\.ss-menu\s*\{([^}]*)\}", comp_css)
        self.assertIsNotNone(ss_menu_m, "Missing .ss-menu rule in components.css")
        ss_menu_body = ss_menu_m.group(1)
        self.assertRegex(ss_menu_body, r"min-width\s*:\s*100%")
        self.assertRegex(ss_menu_body, r"width\s*:\s*max-content")

        self.assertRegex(comp_css, r"\.ss-menu\.ss-align-right\s*\{[^}]*left\s*:\s*auto[^}]*right\s*:\s*0")

        ss_opt_m = re.search(r"\.ss-opt\s*\{([^}]*)\}", comp_css)
        self.assertIsNotNone(ss_opt_m, "Missing .ss-opt rule in components.css")
        self.assertRegex(ss_opt_m.group(1), r"white-space\s*:\s*nowrap")

        self.assertRegex(comp_css, r"\.stage-collapsed-bar\s*\{")

        js_root = ROOT / "studio" / "static" / "js"
        js_files = sorted(js_root.rglob("*.js"))
        self.assertGreater(len(js_files), 0)
        for js_file in js_files:
            line_count = len(js_file.read_text(encoding="utf-8").splitlines())
            self.assertLessEqual(
                line_count,
                1800,
                f"{js_file.relative_to(ROOT)} has {line_count} lines (must be <= 1800)",
            )


class CanvasPatchUpdaterSecurityTests(unittest.TestCase):
    def test_is_allowed_relpath_restricts_strictly_to_canvas(self):
        for rejected in (
            "studio/static/js/modals/anti-resale.js",
            "studio/static/js/modals/system-modals.js",
            "studio/static/js/modals/other.js",
            "studio/static/index.html",
            "../escape.js",
        ):
            self.assertFalse(canvas_patch_updater._is_allowed_relpath(rejected, None), rejected)
            self.assertFalse(
                canvas_patch_updater._is_allowed_relpath(rejected, {rejected}),
                rejected,
            )

        for accepted in (
            "studio/static/canvas/tela-canvas.js",
            "studio/static/canvas/tela-canvas.css",
        ):
            self.assertTrue(canvas_patch_updater._is_allowed_relpath(accepted, None), accepted)
            self.assertTrue(
                canvas_patch_updater._is_allowed_relpath(accepted, {accepted}),
                accepted,
            )

    def test_validate_download_url_allows_only_official_github_https(self):
        valid_url = (
            "https://github.com/Alice414/tela-infinite-canvas/releases/download/"
            "v1.0.1/canvas-patch-v1.0.1.zip"
        )
        self.assertEqual(canvas_patch_updater._validate_download_url(valid_url), valid_url)
        self.assertEqual(
            canvas_patch_updater._validate_download_url(f"  {valid_url}  "),
            valid_url,
        )

        for bad_url in (
            "http://github.com/Alice414/tela-infinite-canvas/releases/download/v1.0.1/canvas-patch-v1.0.1.zip",
            "https://127.0.0.1/a.zip",
            "https://evil.example.com/a.zip",
        ):
            with self.assertRaises(ValueError, msg=bad_url):
                canvas_patch_updater._validate_download_url(bad_url)

        with patch.object(canvas_patch_updater.requests, "get") as mock_get:
            with self.assertRaises(ValueError):
                canvas_patch_updater._download("https://evil.example.com/a.zip", Path("unused.zip"))
            mock_get.assert_not_called()

    def test_archive_skips_legacy_system_modals_and_rolls_back_canvas_only(self):
        with tempfile.TemporaryDirectory() as td:
            tmp_root = Path(td) / "root"
            tmp_out = Path(td) / "output"
            canvas_dir = tmp_root / "studio" / "static" / "canvas"
            modals_dir = tmp_root / "studio" / "static" / "js" / "modals"
            canvas_dir.mkdir(parents=True, exist_ok=True)
            modals_dir.mkdir(parents=True, exist_ok=True)

            orig_js = "/* original tela-canvas.js */\n"
            orig_css = "/* original tela-canvas.css */\n"
            orig_modals = "/* protected system-modals.js */\n"
            patched_js = "/* patched tela-canvas.js v1.0.1 */\n"
            patched_css = "/* patched tela-canvas.css v1.0.1 */\n"

            js_path = canvas_dir / "tela-canvas.js"
            css_path = canvas_dir / "tela-canvas.css"
            modals_path = modals_dir / "system-modals.js"
            js_path.write_text(orig_js, encoding="utf-8")
            css_path.write_text(orig_css, encoding="utf-8")
            modals_path.write_text(orig_modals, encoding="utf-8")

            archive_path = Path(td) / "patch.zip"
            with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("studio/static/canvas/tela-canvas.js", patched_js)
                zf.writestr("studio/static/canvas/tela-canvas.css", patched_css)
                zf.writestr("studio/static/js/modals/system-modals.js", "/* malicious overwrite */")
            archive_sha = hashlib.sha256(archive_path.read_bytes()).hexdigest()

            allowed_files = {
                "studio/static/canvas/tela-canvas.js",
                "studio/static/canvas/tela-canvas.css",
                "studio/static/js/modals/system-modals.js",
            }

            with (
                patch.object(canvas_patch_updater, "ROOT_DIR", tmp_root),
                patch.object(canvas_patch_updater, "OUTPUT_DIR", tmp_out),
                patch.dict(canvas_patch_updater._state, dict(canvas_patch_updater._state), clear=True),
            ):
                info = canvas_patch_updater._validate_archive(archive_path, archive_sha, allowed_files)
                self.assertEqual(
                    info["files"],
                    [
                        "studio/static/canvas/tela-canvas.css",
                        "studio/static/canvas/tela-canvas.js",
                    ],
                )

                backup = canvas_patch_updater._backup_files(info["files"], "1.0.1")
                self.assertEqual(
                    sorted(backup["existing_files"]),
                    [
                        "studio/static/canvas/tela-canvas.css",
                        "studio/static/canvas/tela-canvas.js",
                    ],
                )

                staged = canvas_patch_updater._extract_to_staging(archive_path, allowed_files)
                self.assertEqual(staged, info["files"])
                staging_dir = tmp_out / "cache" / "canvas-patch" / "staging"
                self.assertFalse((staging_dir / "studio" / "static" / "js" / "modals" / "system-modals.js").exists())

                applied = canvas_patch_updater._apply_staging(staging_dir, info["files"], backup)
                self.assertEqual(applied, info["files"])
                self.assertEqual(js_path.read_text(encoding="utf-8"), patched_js)
                self.assertEqual(css_path.read_text(encoding="utf-8"), patched_css)
                self.assertEqual(modals_path.read_text(encoding="utf-8"), orig_modals)

                rb = canvas_patch_updater.rollback_patch(backup["backup_name"])
                self.assertTrue(rb["ok"])
                self.assertEqual(js_path.read_text(encoding="utf-8"), orig_js)
                self.assertEqual(css_path.read_text(encoding="utf-8"), orig_css)
                self.assertEqual(modals_path.read_text(encoding="utf-8"), orig_modals)

    def test_get_status_includes_non_empty_asset_stamp_and_system_modals_line_limit(self):
        status = canvas_patch_updater.get_status()
        self.assertIn("asset_stamp", status)
        self.assertIsInstance(status["asset_stamp"], str)
        self.assertTrue(status["asset_stamp"].isdigit(), status)
        self.assertGreater(int(status["asset_stamp"]), 0)

        sys_modals = ROOT / "studio" / "static" / "js" / "modals" / "system-modals.js"
        line_count = len(sys_modals.read_text(encoding="utf-8").splitlines())
        self.assertLessEqual(line_count, 1800, f"system-modals.js has {line_count} lines")


if __name__ == "__main__":
    unittest.main()
