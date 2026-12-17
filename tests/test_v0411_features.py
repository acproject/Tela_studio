"""Backend unit tests for Tela Studio v0.4.11 features (#23, #13, #26, version sync)."""
import json
import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from studio import app as studio_app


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
        "models_roots": [],
    }
    doc.update(overrides)
    return doc


def _dummy_cfg(models_dir: Path, **overrides) -> dict:
    cfg = {
        "models_dir": str(models_dir),
        "vram_policy": "auto",
        "text_int4": False,
        "text_quant": "auto",
        "gpu_limit": 0,
        "comfyui_fallback": True,
        "gpu_device": 0,
    }
    cfg.update(overrides)
    return cfg


def _get_lora_flags(cmd: list[str]) -> list[str]:
    out: list[str] = []
    for idx, tok in enumerate(cmd[:-1]):
        if tok == "--lora":
            out.append(cmd[idx + 1])
    return out


class V0411FeatureTests(unittest.TestCase):
    def test_multi_lora_normalization_stacking_and_guards(self):
        # 1. Helper folds legacy lora2, deduplicates against primary & repeats, preserves order
        norm = studio_app._normalize_extra_loras(
            [
                {"file": "prim.safetensors", "strength": 0.9, "mode": "branch"},
                {"file": "styleA.safetensors", "strength": 0.7, "mode": "branch"},
                {"file": "styleB.safetensors", "strength": 0.4, "mode": "ref"},
                {"file": "styleA.safetensors", "strength": 0.5, "mode": "auto"},
            ],
            legacy_lora2="legacy2.safetensors",
            legacy_lora2_strength=0.6,
            primary_lora="prim.safetensors",
        )
        self.assertEqual(
            norm,
            [
                {"file": "legacy2.safetensors", "strength": 0.6, "mode": "auto"},
                {"file": "styleA.safetensors", "strength": 0.7, "mode": "branch"},
                {"file": "styleB.safetensors", "strength": 0.4, "mode": "ref"},
            ],
        )

        # 2. Emit repeated --lora flags across Video, Swap, and Image pipelines (3+ LoRAs)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "models"
            _write_dit(root / "diffusion_models" / "minimax_h3_fl2va_int8.safetensors")
            _write_dit(root / "diffusion_models" / "minimax_h3_ref2va_int4.safetensors")
            _write_dit(root / "diffusion_models" / "minimax_h3_image_v1_int8.safetensors", audio=False, pdd_steps=6)
            _write_dummy_safetensors(root / "vae" / "minimax_h3_video_vae_int8_convrot.safetensors")
            _write_dummy_safetensors(root / "vae" / "minimax_h3_audio_vae_fp32.safetensors")
            _write_dummy_safetensors(root / "vae" / "minimax_h3_image_vae.safetensors")
            _write_lora(root / "loras" / "prim_style.safetensors")
            _write_lora(root / "loras" / "style_a.safetensors")
            _write_lora(root / "loras" / "style_b.safetensors")
            _write_lora(root / "loras" / "fl2v_turbo_8step_lora.safetensors")
            _write_lora(root / "loras" / "anyflow2_fl2va_lora.safetensors")

            cfg = _dummy_cfg(root)
            doc = _dummy_doc()

            extra = [
                {"file": "style_a.safetensors", "strength": 0.65, "mode": "branch"},
                {"file": "style_b.safetensors", "strength": 0.45, "mode": "auto"},
            ]

            vid_plan = studio_app.compile_video_plan(
                studio_app.VideoGenReq(
                    prompt="A cinematic crane shot",
                    lora="prim_style.safetensors",
                    lora_strength=0.9,
                    lora_mode="branch",
                    extra_loras=extra,
                ),
                cfg,
                doc,
                is_preview=True,
            )
            vid_loras = _get_lora_flags(vid_plan["cmd"])
            self.assertEqual(len(vid_loras), 3)
            self.assertEqual(len(vid_plan["effective"]["extra_loras"]), 2)
            self.assertEqual(vid_loras[0], "prim_style.safetensors:0.9:branch")
            self.assertEqual(vid_loras[1], "style_a.safetensors:0.65:branch")
            self.assertEqual(vid_loras[2], "style_b.safetensors:0.45:branch")

            vid_plan_auto = studio_app.compile_video_plan(
                studio_app.VideoGenReq(
                    prompt="A cinematic crane shot",
                    lora="prim_style.safetensors",
                    lora_strength=0.9,
                    lora_mode="auto",
                    extra_loras=[{"file": "style_b.safetensors", "strength": 0.45, "mode": "auto"}],
                ),
                cfg,
                doc,
                is_preview=True,
            )
            self.assertEqual(_get_lora_flags(vid_plan_auto["cmd"])[1], "style_b.safetensors:0.45")

            swap_plan = studio_app.compile_swap_plan(
                studio_app.SwapGenReq(
                    role_image="role.png",
                    guide_video="guide.mp4",
                    lora="prim_style.safetensors",
                    lora_strength=0.8,
                    extra_loras=extra,
                ),
                cfg,
                doc,
                is_preview=True,
            )
            swap_loras = _get_lora_flags(swap_plan["cmd"])
            self.assertEqual(len(swap_loras), 3)
            self.assertTrue(swap_loras[1].startswith("style_a.safetensors:0.65"))

            img_plan = studio_app.compile_image_plan(
                studio_app.ImageGenReq(
                    prompt="editorial portrait",
                    lora="prim_style.safetensors",
                    lora_strength=0.75,
                    extra_loras=extra,
                ),
                cfg,
                doc,
                is_preview=True,
            )
            img_loras = _get_lora_flags(img_plan["cmd"])
            self.assertEqual(len(img_loras), 3)
            self.assertTrue(img_loras[2].startswith("style_b.safetensors:0.45"))

            # 3. Lowbit fold guard + multi_accel_lora_stack L3 guard
            lowbit_fold_plan = studio_app.compile_swap_plan(
                studio_app.SwapGenReq(
                    checkpoint="minimax_h3_ref2va_int4.safetensors",
                    role_image="role.png",
                    guide_video="guide.mp4",
                    lora="prim_style.safetensors",
                    extra_loras=[{"file": "style_a.safetensors", "strength": 0.5, "mode": "fold"}],
                ),
                cfg,
                doc,
                is_preview=True,
            )
            fold_cids = {c["id"] for c in lowbit_fold_plan["conflicts"]}
            self.assertIn("lowbit_lora_fold", fold_cids)

            accel_stack_plan = studio_app.compile_video_plan(
                studio_app.VideoGenReq(
                    prompt="fast test",
                    lora="fl2v_turbo_8step_lora.safetensors",
                    extra_loras=[{"file": "anyflow2_fl2va_lora.safetensors", "strength": 0.8, "mode": "auto"}],
                ),
                cfg,
                doc,
                is_preview=True,
            )
            accel_cids = {c["id"]: c for c in accel_stack_plan["conflicts"]}
            self.assertIn("multi_accel_lora_stack", accel_cids)
            self.assertEqual(accel_cids["multi_accel_lora_stack"]["severity"], "error")

            accel_expert_plan = studio_app.compile_video_plan(
                studio_app.VideoGenReq(
                    prompt="fast test",
                    lora="fl2v_turbo_8step_lora.safetensors",
                    extra_loras=[{"file": "anyflow2_fl2va_lora.safetensors", "strength": 0.8, "mode": "auto"}],
                    expert_override=True,
                ),
                cfg,
                doc,
                is_preview=True,
            )
            accel_exp_cids = {c["id"]: c for c in accel_expert_plan["conflicts"]}
            self.assertIn("multi_accel_lora_stack", accel_exp_cids)
            self.assertEqual(accel_exp_cids["multi_accel_lora_stack"]["severity"], "warn")

    def test_scheduler_knots_and_expert_override_persistence(self):
        for preset in ("linear", "simple", "sgm_uniform", "karras", "beta"):
            csv = studio_app.generate_scheduler_knots(preset, steps=20, shift=3.0)
            self.assertEqual(studio_app.validate_knots_csv(csv), csv, preset)
            vals = [float(x) for x in csv.split(",")]
            self.assertEqual(len(vals), 21, preset)
            self.assertEqual(vals[0], 1.0, preset)
            self.assertEqual(vals[-1], 0.0, preset)
            for idx in range(1, len(vals)):
                self.assertLess(vals[idx], vals[idx - 1], f"{preset} idx={idx}")

        with self.assertRaises(ValueError):
            studio_app.generate_scheduler_knots("unknown_preset")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_file = root / "studio_config.json"
            doc_24 = _dummy_doc(vram_total_gb=24.0, vram_free_gb=22.0)
            host_64 = {"ram_total_gb": 64.0, "ram_avail_gb": 48.0, "commit_total_gb": 96.0, "commit_avail_gb": 70.0, "pagefile_gb": 32.0}
            with patch.object(studio_app, "CONFIG_FILE", cfg_file), \
                 patch.object(studio_app, "get_cached_doctor", return_value=doc_24), \
                 patch.object(studio_app, "get_host_memory_info", return_value=host_64), \
                 patch.object(studio_app, "_sync_mcp_server_from_config", return_value={"running": False}), \
                 patch.object(studio_app, "_build_mcp_status", return_value={"running": False}):
                res_on = studio_app.api_save_settings(studio_app.SettingsReq(expert_override_default=True))
                self.assertTrue(res_on["config"]["expert_override_default"])
                self.assertTrue(studio_app.load_config()["expert_override_default"])

                res_off = studio_app.api_save_settings(studio_app.SettingsReq(expert_override_default=False))
                self.assertFalse(res_off["config"]["expert_override_default"])
                self.assertFalse(studio_app.load_config()["expert_override_default"])

    def test_storyboard_split_by_shots_and_concat_endpoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_root = Path(tmp) / "outputs"
            vid_dir = out_root / "videos"
            vid_dir.mkdir(parents=True, exist_ok=True)
            merged_mp4 = vid_dir / "story_merged.mp4"
            merged_mp4.write_bytes(b"fake-merged-mp4")

            norm_shots = [
                {"prompt": "Shot 1 open", "seconds": 3.0, "frames": 73},
                {"prompt": "Shot 2 close", "seconds": 4.0, "frames": 97},
            ]

            def fake_run_split(cmd, **kwargs):
                Path(cmd[-1]).write_bytes(b"fake-shot-clip")
                return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

            with patch.object(studio_app, "OUTPUT_DIR", out_root), \
                 patch.object(studio_app.subprocess, "run", side_effect=fake_run_split):
                clips = studio_app._split_storyboard_video_by_shots(
                    merged_mp4,
                    norm_shots,
                    "ffmpeg",
                    {"checkpoint": "minimax_h3_fl2va_int8.safetensors", "lora": "none", "size": "1280x720"},
                )
                self.assertEqual(len(clips), 2)
                for idx, clip in enumerate(clips, 1):
                    clip_p = Path(clip["path"])
                    self.assertTrue(clip_p.is_file())
                    meta_p = clip_p.with_suffix(".meta.json")
                    self.assertTrue(meta_p.is_file())
                    meta = json.loads(meta_p.read_text(encoding="utf-8"))
                    self.assertEqual(meta["parent_storyboard"], "story_merged.mp4")
                    self.assertEqual(meta["shot_index"], idx)
                    self.assertEqual(meta["prompt"], norm_shots[idx - 1]["prompt"])
                    self.assertEqual(meta["frames"], norm_shots[idx - 1]["frames"])

                # Concat endpoint validation & execution
                with self.assertRaises(studio_app.HTTPException) as exc_short:
                    studio_app.api_storyboard_concat(studio_app.StoryboardConcatReq(clips=[clips[0]["path"]]))
                self.assertEqual(exc_short.exception.status_code, 400)

                outside_file = Path(tmp) / "outside.mp4"
                outside_file.write_bytes(b"outside")
                with patch.object(studio_app, "find_tool", return_value="ffmpeg"):
                    with self.assertRaises(studio_app.HTTPException) as exc_out:
                        studio_app.api_storyboard_concat(
                            studio_app.StoryboardConcatReq(clips=[clips[0]["path"], str(outside_file)])
                        )
                    self.assertEqual(exc_out.exception.status_code, 400)

                with patch.object(studio_app, "find_tool", return_value="ffmpeg"), \
                     patch.object(studio_app, "probe_media_file", return_value={"width": 1280, "height": 720, "duration": 7.0}), \
                     patch.object(studio_app.subprocess, "run", side_effect=fake_run_split):
                    res_copy = studio_app.api_storyboard_concat(
                        studio_app.StoryboardConcatReq(
                            clips=[clips[0]["path"], clips[1]["path"]],
                            out_name="concat_stream",
                        )
                    )
                    self.assertTrue(res_copy["ok"])
                    self.assertFalse(res_copy["reencoded"])
                    self.assertEqual(res_copy["clip_count"], 2)
                    self.assertTrue(Path(res_copy["path"]).is_file())

                call_counter = {"n": 0}

                def fake_run_fallback(cmd, **kwargs):
                    call_counter["n"] += 1
                    if call_counter["n"] == 1:
                        return SimpleNamespace(returncode=1, stdout=b"", stderr=b"dts mismatch")
                    Path(cmd[-1]).write_bytes(b"fake-reencoded-mp4")
                    return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

                with patch.object(studio_app, "find_tool", return_value="ffmpeg"), \
                     patch.object(studio_app, "probe_media_file", return_value={"width": 1280, "height": 720, "duration": 7.0}), \
                     patch.object(studio_app.subprocess, "run", side_effect=fake_run_fallback):
                    res_re = studio_app.api_storyboard_concat(
                        studio_app.StoryboardConcatReq(
                            clips=[clips[0]["path"], clips[1]["path"]],
                            out_name="concat_reenc",
                        )
                    )
                    self.assertTrue(res_re["ok"])
                    self.assertTrue(res_re["reencoded"])
                    self.assertTrue(Path(res_re["path"]).is_file())

    def test_v0411_version_sync_and_license(self):
        root = Path(__file__).resolve().parents[1]
        self.assertEqual(studio_app.STUDIO_VERSION, "0.5.3")
        self.assertEqual(studio_app.BEST_TELA_VERSION, "0.5.22")
        lic = root / "LICENSE"
        self.assertTrue(lic.is_file())
        self.assertIn("Source-Available Community License", lic.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
