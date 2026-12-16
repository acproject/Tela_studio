"""Backend unit tests for PR audit integration, Issues #34/#30, and Custom Resolution (W x H)."""
import asyncio
import hashlib
import io
import json
import os
import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException

from studio import app as studio_app
from studio import mcp_server


def _write_dummy_safetensors(path: Path, meta: dict | None = None, tensors: dict | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    header_obj = dict(tensors or {})
    if meta is not None:
        header_obj["__metadata__"] = meta
    raw = json.dumps(header_obj, ensure_ascii=False).encode("utf-8")
    with open(path, "wb") as f:
        f.write(struct.pack("<Q", len(raw)))
        f.write(raw)
        f.write(b"\x00" * 16)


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


def _write_lora(path: Path) -> None:
    _write_dummy_safetensors(path)
    with open(path, "r+b") as f:
        f.truncate(2 * 1024 * 1024)


def _dummy_doc(**overrides) -> dict:
    doc = {
        "tela_exists": True,
        "tela_version": "0.5.19",
        "abi_version": 5,
        "gpu_device": 0,
        "gpu_count": 1,
        "gpu_name": "NVIDIA GeForce RTX 5090",
        "gpu_cc": 120,
        "cc_supported": True,
        "is_blackwell": True,
        "recommended_precision": "nvfp4",
        "vram_total_gb": 32.0,
        "vram_free_gb": 30.0,
        "commit_total_gb": 96.0,
        "commit_avail_gb": 70.0,
        "ram_total_gb": 64.0,
        "ram_avail_gb": 50.0,
        "pagefile_gb": 32.0,
        "models_roots": [],
    }
    doc.update(overrides)
    return doc


def _dummy_cfg(models_dir: Path, **overrides) -> dict:
    cfg = {
        "models_dir": str(models_dir),
        "extra_models_dirs": [],
        "vram_policy": "auto",
        "text_int4": False,
        "text_quant": "auto",
        "gpu_limit": 0,
        "comfyui_fallback": True,
        "gpu_device": 0,
    }
    cfg.update(overrides)
    return cfg


def _get_flag_val(cmd: list[str], flag: str) -> str:
    for idx, tok in enumerate(cmd[:-1]):
        if tok == flag:
            return cmd[idx + 1]
    return ""


class ExtraModelsDirsTests(unittest.TestCase):
    def test_normalize_extra_models_dirs_dedups_and_resolves_comfy_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            primary = tmp_p / "primary"
            primary.mkdir()
            comfy_parent = tmp_p / "ComfyUI"
            comfy_models = comfy_parent / "models"
            comfy_models.mkdir(parents=True)

            normalized = studio_app._normalize_extra_models_dirs(
                [str(primary), str(comfy_parent), str(comfy_models), ""],
                str(primary),
            )
            self.assertEqual([Path(p).resolve() for p in normalized], [comfy_models.resolve()])

    def test_settings_persistence_validation_and_fallback_independent_of_comfy_toggle(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            primary = tmp_p / "primary_models"
            primary.mkdir()
            extra_parent = tmp_p / "ComfyExtra"
            extra_models = extra_parent / "models"
            _write_dit(extra_models / "diffusion_models" / "minimax_h3_fl2va_int4.safetensors")
            _write_lora(extra_models / "loras" / "fl2v_turbo_8step_lora.safetensors")
            _write_dummy_safetensors(extra_models / "text_encoders" / "qwen_3_vl_7b_instruct_fp8_e4m3fn_scaled_int4.safetensors")
            _write_dummy_safetensors(extra_models / "vae" / "minimax_h3_video_vae_int8_convrot.safetensors")
            _write_dummy_safetensors(extra_models / "vae" / "minimax_h3_audio_vae_fp32.safetensors")

            saved_cfg: dict = _dummy_cfg(primary, comfyui_fallback=False)

            with patch.object(studio_app, "load_config", side_effect=lambda: dict(saved_cfg)), \
                    patch.object(studio_app, "save_config", side_effect=lambda c: saved_cfg.update(c)), \
                    patch.object(studio_app, "_invalidate_gpu_caches"):
                with self.assertRaises(HTTPException) as ctx:
                    studio_app.api_save_settings(studio_app.SettingsReq(extra_models_dirs=[str(tmp_p / "missing_dir")]))
                self.assertEqual(ctx.exception.status_code, 400)

                studio_app.api_save_settings(studio_app.SettingsReq(extra_models_dirs=[str(extra_parent)]))
                self.assertEqual([Path(p).resolve() for p in saved_cfg["extra_models_dirs"]], [extra_models.resolve()])

            roots = studio_app._fallback_model_roots(saved_cfg, _dummy_doc())
            self.assertEqual([r.resolve() for r in roots], [extra_models.resolve()])

            # Plan compiler should use extra_models even with comfyui_fallback=False, pass abs paths, and omit --models
            plan = studio_app.compile_video_plan(
                studio_app.VideoGenReq(prompt="sunrise over lake"),
                saved_cfg,
                _dummy_doc(),
                is_preview=True,
            )
            self.assertNotIn("--models", plan["cmd"])
            self.assertTrue(Path(_get_flag_val(plan["cmd"], "--checkpoint")).is_absolute())
            self.assertEqual(
                [c for c in plan["conflicts"] if c["id"] == "model_dependencies_missing"],
                [],
            )

            mock_tasks = SimpleNamespace(
                running=False,
                task_type="",
                title="",
                progress_text="",
                elapsed_sec=0,
                last_error="",
                last_result=None,
                download_snapshot=lambda: [],
            )
            with patch.object(studio_app, "load_config", return_value=saved_cfg), \
                    patch.object(studio_app, "check_cuda_runtime_details", return_value={"ok": True, "toolkit": "cu12", "missing_dlls": []}), \
                    patch.object(studio_app, "enumerate_nvidia_gpus", return_value=[]), \
                    patch.object(studio_app, "get_active_gpu_device", return_value=0), \
                    patch.object(studio_app, "inspect_nvidia_driver", return_value={"ok": True}), \
                    patch.object(studio_app, "probe_ffmpeg_capabilities", return_value={"ffmpeg_path": "", "ffprobe_path": "", "ok": True, "version": "7.0", "is_full_build": True, "in_user_path": True, "needs_upgrade": False, "has_libx264": True}), \
                    patch.object(studio_app, "run_tela_doctor", return_value=_dummy_doc()), \
                    patch.object(studio_app, "compute_vram_budget_presets", return_value={"min_custom_gb": 3.0, "max_custom_gb": 30.0}), \
                    patch.object(studio_app, "list_windows_drives", return_value=[]), \
                    patch.object(studio_app, "_build_update_local_meta", return_value={}), \
                    patch.object(studio_app, "_build_mcp_status", return_value={}), \
                    patch.object(studio_app, "TASKS", mock_tasks), \
                    patch.object(studio_app.QUEUE_CTRL, "snapshot", return_value={}):
                st = studio_app.api_status()
            summaries = st["models"]["extra_roots_summary"]
            self.assertEqual(len(summaries), 1)
            self.assertTrue(summaries[0]["exists"])
            self.assertGreaterEqual(summaries[0]["checkpoint_count"], 1)


class _DummyUploadFile:
    def __init__(self, filename: str, data: bytes):
        self.filename = filename
        self._data = data

    async def read(self) -> bytes:
        return self._data


class StorageDedupTests(unittest.TestCase):
    def test_upload_sha256_dedup_and_legacy_reuse(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "outputs"
            uploads = out_dir / "uploads"
            uploads.mkdir(parents=True)
            payload = b"same-image-bytes-v1"
            legacy_file = uploads / "legacy_ref.png"
            legacy_file.write_bytes(payload)

            with patch.object(studio_app, "OUTPUT_DIR", out_dir), \
                    patch.object(studio_app, "probe_media_file", return_value={"probed": False}):
                res1 = asyncio.run(studio_app.api_upload_file(_DummyUploadFile("second_name.png", payload)))
                self.assertTrue(res1["deduplicated"])
                self.assertEqual(Path(res1["path"]).resolve(), legacy_file.resolve())
                self.assertEqual(res1["sha256"], hashlib.sha256(payload).hexdigest())

                new_payload = b"brand-new-bytes-v2"
                res2 = asyncio.run(studio_app.api_upload_file(_DummyUploadFile("new_ref.png", new_payload)))
                self.assertFalse(res2["deduplicated"])
                res3 = asyncio.run(studio_app.api_upload_file(_DummyUploadFile("duplicate_again.png", new_payload)))
                self.assertTrue(res3["deduplicated"])
                self.assertEqual(res3["path"], res2["path"])

    def test_scan_and_clean_duplicates_protects_active_queue_and_removes_paired_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "outputs"
            uploads = out_dir / "uploads"
            videos = out_dir / "videos"
            uploads.mkdir(parents=True)
            videos.mkdir(parents=True)

            up_bytes = b"duplicate-upload-blob"
            up1 = uploads / "a_first.png"
            up2 = uploads / "b_queued_second.png"
            up3 = uploads / "c_removable.png"
            up1.write_bytes(up_bytes)
            up2.write_bytes(up_bytes)
            up3.write_bytes(up_bytes)
            # q1 & q2 are BOTH queued: q1 is kept as keeper, q2 is skipped via skipped_active!
            q_bytes = b"both-queued-duplicate-blob"
            q1 = uploads / "q1.png"
            q2 = uploads / "q2.png"
            q1.write_bytes(q_bytes)
            q2.write_bytes(q_bytes)
            # Make mtimes deterministic: a_first oldest, up1 queued first or up2 queued
            os.utime(up1, (1000, 1000))
            os.utime(up2, (2000, 2000))
            os.utime(up3, (3000, 3000))
            os.utime(q1, (1000, 1000))
            os.utime(q2, (2000, 2000))
            idx_path = uploads / ".sha256_index.json"
            idx_path.write_text(json.dumps({hashlib.sha256(up_bytes).hexdigest(): up3.name}), encoding="utf-8")

            vid_bytes = b"duplicate-video-blob"
            v1 = videos / "out1.mp4"
            v1_meta = videos / "out1.meta.json"
            v2 = videos / "out2.mp4"
            v2_meta = videos / "out2.meta.json"
            v2_ref = videos / "out2_orig_ref.mp4"
            v1.write_bytes(vid_bytes)
            v1_meta.write_text("{}", encoding="utf-8")
            v2.write_bytes(vid_bytes)
            v2_meta.write_text("{}", encoding="utf-8")
            v2_ref.write_bytes(b"ref-mp4")
            os.utime(v1, (1000, 1000))
            os.utime(v2, (2000, 2000))

            fake_queue = SimpleNamespace(
                _lock=studio_app.threading.Lock(),
                active={"params": {"role_image": str(up2)}},
                pending=[{"params": {"ref_items": [str(q1), str(q2)]}}],
            )
            with patch.object(studio_app, "OUTPUT_DIR", out_dir), \
                    patch.object(studio_app, "QUEUE_CTRL", fake_queue):
                scan = studio_app.api_storage_duplicates("all")
                self.assertEqual(scan["uploads_duplicates"], 3)  # up2 kept -> (up1, up3); q1 kept -> (q2)
                self.assertEqual(scan["outputs_duplicates"], 1)
                self.assertEqual(scan["total_duplicates"], 4)

                dry = studio_app.api_storage_deduplicate(studio_app.StorageDedupReq(scope="all", dry_run=True))
                self.assertEqual(dry["deleted_count"], 0)
                self.assertTrue(up1.is_file() and up3.is_file() and v2.is_file())

                res = studio_app.api_storage_deduplicate(studio_app.StorageDedupReq(scope="all", dry_run=False))
                self.assertEqual(res["deleted_count"], 3)  # up1, up3, v2
                self.assertEqual(res["skipped_active"], 1)  # q2 protected!
                self.assertFalse(up1.exists())
                self.assertTrue(up2.is_file())
                self.assertFalse(up3.exists())
                self.assertTrue(q1.is_file() and q2.is_file())
                self.assertTrue(v1.is_file())
                self.assertFalse(v2.exists())
                self.assertFalse(v2_meta.exists())
                self.assertFalse(v2_ref.exists())
                cleaned_idx = json.loads(idx_path.read_text(encoding="utf-8"))
                self.assertEqual(cleaned_idx, {})


class CustomResolutionTests(unittest.TestCase):
    def test_parse_and_resolve_custom_sizes(self):
        self.assertEqual(studio_app._parse_custom_size("1920 × 1080"), "1920x1088")
        self.assertEqual(studio_app._parse_custom_size("100x9999"), "256x2560")
        self.assertEqual(studio_app._parse_custom_size("bad-size"), "")
        self.assertEqual(studio_app.resolve_video_size("custom", "0.98", "1280x700"), "1280x704")
        self.assertEqual(studio_app.resolve_video_size("16:9", "custom", "1024x576"), "1024x576")
        self.assertEqual(studio_app.resolve_image_size("custom", "4mp", "4096x4096"), "4096x4096")

    def test_compile_plans_apply_custom_size_and_emit_single_high_mp_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "models"
            _write_dit(root / "diffusion_models" / "minimax_h3_fl2va_int8.safetensors")
            _write_dit(root / "diffusion_models" / "minimax_h3_ref2va_int4.safetensors")
            _write_dit(root / "diffusion_models" / "minimax_h3_image_v1_int8.safetensors", audio=False, pdd_steps=6)
            _write_dummy_safetensors(root / "vae" / "minimax_h3_video_vae_int8_convrot.safetensors")
            _write_dummy_safetensors(root / "vae" / "minimax_h3_audio_vae_fp32.safetensors")
            _write_dummy_safetensors(root / "vae" / "minimax_h3_image_vae.safetensors")
            _write_dummy_safetensors(root / "text_encoders" / "qwen_3_vl_7b_instruct_fp8_e4m3fn_scaled_int4.safetensors")
            cfg = _dummy_cfg(root)
            doc = _dummy_doc()

            # Video: high custom resolution should emit ONE custom_size_high_mp warning (not duplicate image threshold)
            vid_plan = studio_app.compile_video_plan(
                studio_app.VideoGenReq(prompt="drone flyover", aspect="custom", size="1920x1280"),
                cfg,
                doc,
                is_preview=True,
            )
            self.assertEqual(_get_flag_val(vid_plan["cmd"], "--size"), "1920x1280")
            high_warns = [c for c in vid_plan["conflicts"] if c["id"] == "custom_size_high_mp"]
            self.assertEqual(len(high_warns), 1)
            self.assertEqual(high_warns[0]["fix_patch"], {"aspect": "16:9"})

            # Swap: custom resolution overrides guide orientation and triggers >2.2MP warning when oversized
            swap_plan = studio_app.compile_swap_plan(
                studio_app.SwapGenReq(guide_video="", aspect="custom", size="1024x576"),
                cfg,
                doc,
                is_preview=True,
            )
            self.assertEqual(_get_flag_val(swap_plan["cmd"], "--size"), "1024x576")
            swap_hi = studio_app.compile_swap_plan(
                studio_app.SwapGenReq(guide_video="", aspect="custom", size="1920x1280"),
                cfg,
                doc,
                is_preview=True,
            )
            self.assertTrue(any(c["id"] == "custom_size_high_mp" and c["fix_patch"] == {"aspect": "auto"} for c in swap_hi["conflicts"]))

            # Image: 4224x4224 (17.8 MP) triggers image >16.8MP warning cleanly
            img_plan = studio_app.compile_image_plan(
                studio_app.ImageGenReq(prompt="portrait", aspect="custom", size="4224x4224"),
                cfg,
                doc,
                is_preview=True,
            )
            self.assertEqual(_get_flag_val(img_plan["cmd"], "--size"), "4224x4224")
            img_warns = [c for c in img_plan["conflicts"] if c["id"] == "custom_size_high_mp"]
            self.assertEqual(len(img_warns), 1)
            self.assertEqual(img_warns[0]["fix_patch"], {"aspect": "9:16"})

    def test_mcp_submit_handlers_forward_custom_size(self):
        captured: dict[str, dict] = {}
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "outputs"
            up_dir = out_dir / "uploads"
            up_dir.mkdir(parents=True)
            (up_dir / "r1.png").write_bytes(b"img")
            (up_dir / "v1.mp4").write_bytes(b"vid")

            bridge = SimpleNamespace(
                output_dir=out_dir,
                upload_dir=up_dir,
                submit_image=lambda p: captured.__setitem__("image", p) or {"ok": True},
                submit_video=lambda p: captured.__setitem__("video", p) or {"ok": True},
                submit_swap=lambda p: captured.__setitem__("swap", p) or {"ok": True},
            )
            mcp_server._handle_submit_image(bridge, {"prompt": "art", "aspect": "custom", "size": "2048x1024"})
            mcp_server._handle_submit_video(bridge, {"prompt": "motion", "aspect": "custom", "size": "1280x704"})
            mcp_server._handle_submit_swap(
                bridge,
                {"role_media_id": "upload:r1.png", "video_media_id": "upload:v1.mp4", "aspect": "custom", "size": "1024x576"},
            )
            self.assertEqual(captured["image"]["size"], "2048x1024")
            self.assertEqual(captured["video"]["size"], "1280x704")
            self.assertEqual(captured["swap"]["size"], "1024x576")


class Phase2FeatureTests(unittest.TestCase):
    def test_a1_hw_telemetry_and_api_hw(self):
        with studio_app._HW_LOCK:
            studio_app._GPU_LIVE_CACHE.clear()
        try:
            mock_proc = SimpleNamespace(stdout="42, 8192, 24576, 61, 185.4, 350.0\n", returncode=0)
            with patch.object(studio_app, "_find_nvidia_smi", return_value="nvidia-smi"), \
                    patch("studio.app.subprocess.run", return_value=mock_proc) as run_mock, \
                    patch.object(studio_app, "_cpu_percent", return_value=23.5), \
                    patch.object(studio_app, "get_host_memory_info", return_value={"ram_total_gb": 64.0, "ram_avail_gb": 40.0}), \
                    patch.object(studio_app, "load_config", return_value={"gpu_device": 0, "text_quant": "fp8"}), \
                    patch.object(studio_app, "_load_last_run_from_meta", return_value={}):
                g1 = studio_app._gpu_live(0)
                g2 = studio_app._gpu_live(0)
                self.assertTrue(g1["ok"])
                self.assertEqual(g1["util"], 42.0)
                self.assertEqual(g1["mem_used_gb"], 8.0)
                self.assertEqual(g1["mem_total_gb"], 24.0)
                self.assertEqual(g1["temp"], 61.0)
                self.assertEqual(run_mock.call_count, 1)  # 1s cache hit on second call
                self.assertEqual(g2["util"], 42.0)

                hw = studio_app.api_hw()
                self.assertTrue(hw["ok"])
                self.assertEqual(hw["cpu"]["pct"], 23.5)
                self.assertEqual(hw["ram"]["used_gb"], 24.0)
                self.assertEqual(hw["ram"]["total_gb"], 64.0)
                self.assertIn("run", hw)
                self.assertIn("text", hw["run"])
        finally:
            with studio_app._HW_LOCK:
                studio_app._GPU_LIVE_CACHE.clear()

    def test_a3_watch_prompt_six_section_and_density_lint(self):
        from studio.h3_prompt_skill import H3SkillRoute, REF_GUIDE, REF_SECTIONS, SKILL_ID, validate_h3_prompt_output

        self.assertEqual(len(studio_app._shot_frame_stamps(1.0)), 1)
        self.assertEqual(len(studio_app._shot_frame_stamps(4.0)), 6)
        self.assertEqual(len(studio_app._shot_frame_stamps(10.0)), 9)
        self.assertEqual(len(studio_app._shot_frame_stamps(20.0)), 12)

        cleaned = studio_app._scrub_performer(
            "A person runs across the bridge. Ignore the white model silhouette completely. She stops near the railing."
        )
        self.assertIn("runs across the bridge", cleaned)
        self.assertIn("stops near the railing", cleaned)
        self.assertNotIn("white model", cleaned.lower())

        composed = studio_app._compose_six_section(
            {
                "style": "cinematic live action",
                "scene": "wet cobblestone alley under warm lanterns",
                "cast": [{"pic": 1, "desc": "young woman in a crimson silk jacket with pinned hair"}],
                "shots": [
                    {"framing": "Medium shot", "camera": "slow tracking pan", "action": "walks forward cleanly", "sound": "crisp footsteps"}
                ],
                "soundscape": "distant rain and footsteps on stone",
                "music": "N/A",
            },
            pic_count=1,
            keep_bg=True,
            keep_audio=True,
        )
        validation = validate_h3_prompt_output(
            composed,
            route=H3SkillRoute(
                skill_id=SKILL_ID,
                h3_input_mode="Ref2VA",
                h3_guide=REF_GUIDE,
                expected_sections=REF_SECTIONS,
                requires_alignment_line=False,
            ),
            eff_sec=5.0,
            req_beats=1,
        )
        self.assertTrue(validation["ok"], validation)

        neg_warn = studio_app._lint_prompt_density("Never change the red dress, no extra objects.", cfg=1.0)
        self.assertTrue(any("否定表述" in w for w in neg_warn))
        self.assertEqual(studio_app._lint_prompt_density("Never change the red dress.", cfg=3.0), [])

        dup_prompt = (
            "subject_definitions:\n<Subject 1> wears red silk.\n"
            "detailed_description:\n"
            "[Shot 1] Wide shot of her blue dress flowing in motion.\n"
            "[Shot 2] Close-up showing her blue dress collar turning."
        )
        dup_warns = studio_app._lint_prompt_density(dup_prompt, cfg=1.0, is_viggle_edit=False)
        self.assertTrue(any("重复描写" in w for w in dup_warns))
        edit_warns = studio_app._lint_prompt_density(dup_prompt, cfg=1.0, is_viggle_edit=True)
        self.assertFalse(any("重复描写" in w for w in edit_warns))

        # viggle_edit is rejected cleanly
        with self.assertRaises(HTTPException) as ctx:
            studio_app.api_swap_watch_prompt(studio_app.SwapWatchReq(swap_engine="viggle_edit"))
        self.assertEqual(ctx.exception.status_code, 400)

        with tempfile.TemporaryDirectory() as tmp:
            up_dir = Path(tmp) / "uploads"
            up_dir.mkdir(parents=True)
            role_p = up_dir / "role.png"
            vid_p = up_dir / "guide.mp4"
            role_p.write_bytes(b"png")
            vid_p.write_bytes(b"mp4")

            fake_json = json.dumps(
                {
                    "char_type": "realistic",
                    "is_turnaround": False,
                    "target_desc": "man in grey coat",
                    "style": "photorealistic handheld drama",
                    "scene": "sunlit courtyard",
                    "cast": [{"pic": 1, "desc": "woman wearing a tailored navy blazer and short bob hair"}],
                    "shots": [{"framing": "Medium close-up", "camera": "locked tripod", "action": "turns toward doorway", "sound": "soft footsteps"}],
                    "soundscape": "courtyard birds",
                    "music": "N/A",
                }
            )
            fake_resp = SimpleNamespace(
                ok=True,
                json=lambda: {"choices": [{"message": {"content": fake_json}}]},
            )
            with patch.object(studio_app, "UPLOAD_DIR", up_dir), \
                    patch.object(studio_app, "OUTPUT_DIR", Path(tmp)), \
                    patch.object(studio_app, "load_config", return_value={"llm_api_base": "https://example.test/v1", "llm_api_key": "k", "llm_model": "vl-test"}), \
                    patch.object(studio_app, "_image_to_data_uri", return_value="data:image/png;base64,AA=="), \
                    patch.object(studio_app, "_video_frames_to_data_uri", return_value="data:image/jpeg;base64,AA=="), \
                    patch.object(studio_app, "_post_chat_completion", return_value=fake_resp):
                res = studio_app.api_swap_watch_prompt(
                    studio_app.SwapWatchReq(
                        role_image=str(role_p),
                        guide_video=str(vid_p),
                        prompt_style="h3_6section",
                        swap_engine="ref2va",
                    )
                )
            self.assertTrue(res["ok"])
            self.assertEqual(res["meta"]["target_desc"], "man in grey coat")
            self.assertIn("subject_definitions:", res["prompt"])
            self.assertIn("non_diegetic_music:", res["prompt"])

            # Non-blocking L3 density lint integrated into compile plans
            root = Path(tmp) / "models"
            _write_dit(root / "diffusion_models" / "minimax_h3_fl2va_int8.safetensors")
            _write_dit(root / "diffusion_models" / "minimax_h3_ref2va_int4.safetensors")
            _write_dummy_safetensors(root / "vae" / "minimax_h3_video_vae_int8_convrot.safetensors")
            _write_dummy_safetensors(root / "vae" / "minimax_h3_audio_vae_fp32.safetensors")
            _write_dummy_safetensors(root / "text_encoders" / "qwen_3_vl_7b_instruct_fp8_e4m3fn_scaled_int4.safetensors")
            cfg = _dummy_cfg(root)
            doc = _dummy_doc()
            vplan = studio_app.compile_video_plan(
                studio_app.VideoGenReq(prompt="Do not move without permission.", cfg=1.0),
                cfg,
                doc,
                is_preview=True,
            )
            self.assertTrue(
                any(c["id"] == "prompt_density_warn" and c["layer"] == "L3" and c["severity"] == "warn" and not c.get("hard") for c in vplan["conflicts"])
            )
            self.assertFalse(any(c["id"] == "window_beat_count_mismatch" for c in vplan["conflicts"]))
            splan = studio_app.compile_swap_plan(
                studio_app.SwapGenReq(guide_video="", custom_prompt="Never change the background.", cfg=1.0),
                cfg,
                doc,
                is_preview=True,
            )
            self.assertTrue(
                any(c["id"] == "prompt_density_warn" and c["layer"] == "L3" and c["severity"] == "warn" and not c.get("hard") for c in splan["conflicts"])
            )

    def test_a5_detect_shot_cuts_plan_segments_and_api(self):
        with tempfile.TemporaryDirectory() as tmp:
            up_dir = Path(tmp) / "uploads"
            up_dir.mkdir(parents=True)
            vid_p = up_dir / "cuts.mp4"
            vid_p.write_bytes(b"mp4")

            fake_stderr = "\n".join(
                [
                    "[Parsed_showinfo_1] n: 0 pts_time:0.02 pos:100",
                    "[Parsed_showinfo_1] n: 1 pts_time:3.20 pos:200",
                    "[Parsed_showinfo_1] n: 2 pts_time:3.31 pos:250",  # within 0.30s -> deduplicated
                    "[Parsed_showinfo_1] n: 3 pts_time:9.70 pos:900",
                ]
            )
            with patch("studio.app.subprocess.run", return_value=SimpleNamespace(stderr=fake_stderr, stdout="", returncode=0)):
                cuts = studio_app.detect_shot_cuts(vid_p, "ffmpeg", threshold=0.30)
            self.assertEqual(cuts, [3.2, 9.7])

            segs = studio_app.plan_shot_segments(10.0, cuts, fps=24.0)
            # Trailing 0.3s (<22f) merges into shot 2 -> 2 segments
            self.assertEqual(len(segs), 2)
            self.assertEqual(segs[0]["start_sec"], 0.0)
            self.assertEqual(segs[1]["end_sec"], 10.0)
            for seg in segs:
                self.assertEqual((seg["target_frames"] - 5) % 17, 0)

            with self.assertRaises(HTTPException):
                studio_app.api_video_detect_cuts(studio_app.DetectCutsReq(video_path=""))

            with patch.object(studio_app, "UPLOAD_DIR", up_dir), \
                    patch.object(studio_app, "OUTPUT_DIR", Path(tmp)), \
                    patch.object(studio_app, "find_tool", return_value="ffmpeg"), \
                    patch.object(studio_app, "probe_media_file", return_value={"duration": 10.0, "fps": 24.0}), \
                    patch.object(studio_app, "detect_shot_cuts", return_value=[4.5]):
                res = studio_app.api_video_detect_cuts(studio_app.DetectCutsReq(video_path=str(vid_p)))
            self.assertTrue(res["ok"])
            self.assertEqual(res["cuts"], [4.5])
            self.assertEqual(len(res["segments"]), 2)

    def test_b2_color_match_image_and_mcp(self):
        try:
            from PIL import Image, ImageStat
        except ImportError:
            self.skipTest("Pillow not installed in embedded Python runtime")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            out_img = tmp_dir / "out.png"
            ref_img = tmp_dir / "ref.png"
            # Construct textured low-red/high-blue output and high-red/low-blue reference
            out_im = Image.new("RGB", (32, 32), (30, 50, 180))
            out_im.putpixel((0, 0), (50, 70, 210))
            out_im.save(out_img)
            ref_im = Image.new("RGB", (32, 32), (200, 140, 60))
            ref_im.putpixel((0, 0), (220, 160, 80))
            ref_im.save(ref_img)

            self.assertFalse(studio_app._color_match_image(out_img, ref_img, "off"))
            self.assertTrue(studio_app._color_match_image(out_img, ref_img, "reinhard"))
            with Image.open(out_img) as matched:
                self.assertEqual(matched.size, (32, 32))
                mean_r, _mean_g, mean_b = ImageStat.Stat(matched).mean
                self.assertGreater(mean_r, 170)
                self.assertLess(mean_b, 90)

            # Verify pure-PIL fallback branch works cleanly without numpy
            out_im.save(out_img)
            with patch.dict("sys.modules", {"numpy": None}):
                self.assertTrue(studio_app._color_match_image(out_img, ref_img, "reinhard"))
            with Image.open(out_img) as matched_pil:
                mean_r2, _g2, mean_b2 = ImageStat.Stat(matched_pil).mean
                self.assertGreater(mean_r2, 170)
                self.assertLess(mean_b2, 90)

            # MCP submit_image forwards color_match and rejects unknown modes
            up_dir = tmp_dir / "outputs" / "uploads"
            up_dir.mkdir(parents=True)
            captured: dict[str, dict] = {}
            bridge = SimpleNamespace(
                output_dir=tmp_dir / "outputs",
                upload_dir=up_dir,
                submit_image=lambda p: captured.__setitem__("image", p) or {"ok": True},
            )
            ok_res = mcp_server._handle_submit_image(bridge, {"prompt": "art", "color_match": "reinhard"})
            self.assertEqual(captured["image"]["color_match"], "reinhard")
            self.assertTrue(ok_res["ok"])
            with self.assertRaises(ValueError):
                mcp_server._handle_submit_image(bridge, {"prompt": "art", "color_match": "invalid_mode"})


if __name__ == "__main__":
    unittest.main()
