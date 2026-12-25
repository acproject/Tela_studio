import json
import os
import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from studio import app as studio_app
from studio import model_registry
from studio.core import context as core_context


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


def _write_base_models(models_dir: Path, *, include_unpruned: bool = False, pruned: bool = True) -> None:
    """Writes minimal valid DiT, text encoder, video VAE, audio VAE stubs for v0.5.21 plan compilation."""
    if pruned:
        dit = models_dir / "diffusion_models" / "minimax_h3_fl2va_pruned_int8_convrot.safetensors"
        _write_dummy_safetensors(
            dit,
            tensors={
                "adaln_t_table": {"dtype": "BF16", "shape": [1], "data_offsets": [0, 2]},
                "blocks.0.qweight": {"dtype": "I8", "shape": [1], "data_offsets": [0, 1]},
                "audio_proj.weight": {"dtype": "BF16", "shape": [1], "data_offsets": [0, 2]},
            },
        )
        with open(dit, "r+b") as f:
            f.truncate(12 * 1024 * 1024)

    if include_unpruned:
        for role_name in ("fl2va", "ref2va"):
            udit = models_dir / "diffusion_models" / f"minimax_h3_{role_name}_int8_convrot.safetensors"
            _write_dummy_safetensors(
                udit,
                tensors={
                    "time_embedder.mlp.0.weight": {"dtype": "BF16", "shape": [1], "data_offsets": [0, 2]},
                    "blocks.0.weight": {"dtype": "I8", "shape": [1], "data_offsets": [0, 1]},
                    "audio_proj.weight": {"dtype": "BF16", "shape": [1], "data_offsets": [0, 2]},
                },
            )
            with open(udit, "r+b") as f:
                f.truncate(12 * 1024 * 1024)

    te = models_dir / "text_encoders" / "qwen3vl_32b_minimax_h3_int8_convrot.safetensors"
    _write_dummy_safetensors(
        te,
        tensors={"model.layers.0.qweight": {"dtype": "I8", "shape": [1], "data_offsets": [0, 1]}},
    )
    with open(te, "r+b") as f:
        f.truncate(105 * 1024 * 1024)

    vae = models_dir / "vae" / "minimax_h3_video_vae_int8_convrot.safetensors"
    _write_dummy_safetensors(
        vae,
        tensors={"encoder.conv_in.weight": {"dtype": "BF16", "shape": [1], "data_offsets": [0, 2]}},
    )
    with open(vae, "r+b") as f:
        f.truncate(6 * 1024 * 1024)

    avae = models_dir / "vae" / "minimax_h3_audio_vae_fp32.safetensors"
    _write_dummy_safetensors(
        avae,
        tensors={"audio.weight": {"dtype": "F32", "shape": [1], "data_offsets": [0, 4]}},
    )
    with open(avae, "r+b") as f:
        f.truncate(6 * 1024 * 1024)


def _write_controlnet_stub(path: Path) -> None:
    tensors: dict = {
        "control_proj_in.weight": {"dtype": "I8", "shape": [5376, 96], "data_offsets": [0, 2]},
    }
    for i in range(10):
        tensors[f"control_blocks.{i}.adaln_proj.linear.weight"] = {"dtype": "BF16", "shape": [96768, 8], "data_offsets": [0, 2]}
        tensors[f"control_blocks.{i}.after_proj.weight"] = {"dtype": "BF16", "shape": [5376, 5376], "data_offsets": [0, 2]}
        tensors[f"control_blocks.{i}.before_proj.weight"] = {"dtype": "BF16", "shape": [5376, 5376], "data_offsets": [0, 2]}
        tensors[f"control_blocks.{i}.attn.qkv_proj.weight"] = {"dtype": "I8", "shape": [16128, 5376], "data_offsets": [0, 1]}
        tensors[f"control_blocks.{i}.attn.q_norm.weight"] = {"dtype": "BF16", "shape": [128], "data_offsets": [0, 2]}
        tensors[f"control_blocks.{i}.mlp.fc1.weight"] = {"dtype": "I8", "shape": [14336, 5376], "data_offsets": [0, 1]}
    meta = {
        "minimax_h3_fun_controlnet": "adaln_basis",
        "control_blocks_places": json.dumps(list(range(0, 50, 5))),
    }
    _write_dummy_safetensors(path, meta=meta, tensors=tensors)
    with open(path, "r+b") as f:
        f.truncate(12 * 1024 * 1024)


def _write_latent_upscaler_stub(path: Path) -> None:
    ch = 128
    tensors = {
        "conv_in.weight": {"dtype": "BF16", "shape": [ch, 24, 3, 3, 3], "data_offsets": [0, 2]},
        "conv_in.bias": {"dtype": "BF16", "shape": [ch], "data_offsets": [0, 2]},
        "in_blocks.0.emb_layers.1.weight": {"dtype": "BF16", "shape": [ch, ch], "data_offsets": [0, 2]},
        "in_blocks.1.dwconv.weight": {"dtype": "BF16", "shape": [ch, 1, 3, 3, 3], "data_offsets": [0, 2]},
        "conv_out.weight": {"dtype": "BF16", "shape": [24, ch, 3, 3, 3], "data_offsets": [0, 2]},
        "conv_out.bias": {"dtype": "BF16", "shape": [24], "data_offsets": [0, 2]},
        "embed.0.weight": {"dtype": "BF16", "shape": [ch, 256], "data_offsets": [0, 2]},
        "embed.0.bias": {"dtype": "BF16", "shape": [ch], "data_offsets": [0, 2]},
        "embed.2.weight": {"dtype": "BF16", "shape": [ch, ch], "data_offsets": [0, 2]},
        "embed.2.bias": {"dtype": "BF16", "shape": [ch], "data_offsets": [0, 2]},
        "norm_out.weight": {"dtype": "BF16", "shape": [ch], "data_offsets": [0, 2]},
        "norm_out.bias": {"dtype": "BF16", "shape": [ch], "data_offsets": [0, 2]},
    }
    _write_dummy_safetensors(path, tensors=tensors)
    with open(path, "r+b") as f:
        f.truncate(6 * 1024 * 1024)


def _doc(ver: str = "0.5.21", gpu_cc: int = 89, **overrides) -> dict:
    d = {
        "tela_exists": True,
        "tela_version": ver,
        "tela_caps": studio_app.compute_tela_capabilities(ver, probe_cli=False),
        "abi_version": 5,
        "gpu_device": 0,
        "gpu_count": 1,
        "gpu_name": "NVIDIA GeForce RTX 4090" if gpu_cc >= 89 else "NVIDIA GeForce RTX 2080 Ti",
        "gpu_cc": gpu_cc,
        "cc_supported": studio_app._is_gpu_cc_supported(gpu_cc, tela_version=ver),
        "kernel_image_ok": True,
        "kernel_image_error": "",
        "cuda_architectures": "86,89,120",
        "is_blackwell": gpu_cc >= 120,
        "recommended_precision": "int4" if gpu_cc < 120 else "nvfp4",
        "vram_total_gb": 24.0,
        "vram_free_gb": 22.0,
        "commit_total_gb": 96.0,
        "commit_avail_gb": 70.0,
        "ram_total_gb": 64.0,
        "ram_avail_gb": 50.0,
        "models_roots": [],
    }
    d.update(overrides)
    return d


def _cfg(models_dir: Path, **overrides) -> dict:
    c = {
        "models_dir": str(models_dir),
        "vram_policy": "auto",
        "text_int4": False,
        "text_quant": "auto",
        "gpu_limit": 0,
        "comfyui_fallback": True,
        "gpu_device": 0,
    }
    c.update(overrides)
    return c


class VersionCapsAndDoctorV0521Tests(unittest.TestCase):
    def test_best_version_and_v0521_capabilities_matrix(self):
        self.assertEqual(studio_app.BEST_TELA_VERSION, "0.5.26")
        self.assertEqual(core_context.BEST_TELA_VERSION, "0.5.26")

        caps_20 = studio_app.compute_tela_capabilities("0.5.20", probe_cli=False)
        caps_21 = studio_app.compute_tela_capabilities("0.5.21", probe_cli=False)
        caps_dev = studio_app.compute_tela_capabilities("0.5.20-dev", probe_cli=False)

        v0521_flags = (
            "dub",
            "extend",
            "guidance",
            "slg",
            "refiner_residency",
            "metadata",
            "unpruned_adaln",
        )
        for flag in v0521_flags:
            self.assertFalse(caps_20[flag], f"0.5.20 should not advertise {flag}")
            self.assertTrue(caps_21[flag], f"0.5.21 should advertise {flag}")
            self.assertTrue(caps_dev[flag], f"0.5.20-dev should advertise {flag}")

        if studio_app.TELA_EXE.is_file():
            live_ver = studio_app.get_tela_version()
            parsed_live = studio_app.parse_semver(live_ver)
            self.assertIsNotNone(parsed_live, f"Unexpected bin/tela.exe version: {live_ver}")
            self.assertGreaterEqual(
                parsed_live,
                (0, 5, 21),
                f"Unexpected bin/tela.exe version: {live_ver}",
            )
            live_caps = studio_app.compute_tela_capabilities(live_ver, probe_cli=True)
            for flag in v0521_flags:
                self.assertTrue(live_caps[flag], f"Live tela.exe should advertise {flag}")

    def test_run_tela_doctor_parses_cuda_arch_and_kernel_image_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "models"
            fake_payload = {
                "abi_version": 5,
                "build": {
                    "cuda_toolkit": "13.4",
                    "cuda_architectures": "86,89,120",
                    "l2_hints": True,
                },
                "gpu": {
                    "name": "NVIDIA GeForce RTX 2080 Ti",
                    "cc": 75,
                    "support": "unsupported",
                    "kernel_image_ok": False,
                    "kernel_image_error": "no kernel image is available for execution on sm_75",
                    "vram_total_mb": 11264,
                    "vram_free_mb": 10752,
                },
                "host": {"os": "windows"},
                "media": {"codec_gazer": False},
            }
            fake_proc = unittest.mock.MagicMock(returncode=0, stdout=json.dumps(fake_payload), stderr="")
            fake_exe = Path(tmp) / "tela.exe"
            fake_exe.write_bytes(b"")
            with patch.object(studio_app, "_probe_tela_cli_capabilities", return_value={k: True for k in (
                "upscaler", "ram_budget", "spill_dir", "res_2s", "swiglu_quant", "audio_window",
                "relayvsr_x4", "latent_upscaler", "selflift", "controlnet", "dial",
                "ref_match_max", "ref_prompt_only", "spark_reblock_reuse",
                "dub", "extend", "guidance", "slg", "refiner_residency", "metadata",
            )}), patch.object(studio_app, "TELA_EXE", fake_exe), \
                 patch.object(studio_app, "get_tela_version", return_value="0.5.21"), \
                 patch.object(studio_app, "check_cublas_installed", return_value=True), \
                 patch.object(studio_app, "inject_nvidia_cuda_paths"), \
                 patch("studio.app.subprocess.run", return_value=fake_proc):
                doc = studio_app.run_tela_doctor(str(mdir))
            self.assertEqual(doc["cuda_architectures"], "86,89,120")
            self.assertFalse(doc["kernel_image_ok"])
            self.assertIn("sm_75", doc["kernel_image_error"])
            self.assertFalse(doc["cc_supported"])


class UnprunedCheckpointV0521Tests(unittest.TestCase):
    def test_unpruned_header_and_directory_scan_gate_and_controlnet_dwd_mutex(self):
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "models"
            _write_base_models(mdir, include_unpruned=True, pruned=False)
            _write_controlnet_stub(mdir / "model_patches" / "minimax_h3_fun_controlnet_v2_pruned_int8.safetensors")
            dwd_p = mdir / "loras" / "pi_h3_1_5_4step_dwd_adapter.safetensors"
            _write_dummy_safetensors(
                dwd_p,
                tensors={"dwd_pixel_refiner.weight": {"dtype": "BF16", "shape": [1], "data_offsets": [0, 2]}},
            )
            with open(dwd_p, "r+b") as f:
                f.truncate(2 * 1024 * 1024)

            unpruned_fl2va = mdir / "diffusion_models" / "minimax_h3_fl2va_int8_convrot.safetensors"
            h_old = model_registry.inspect_safetensors_header(unpruned_fl2va, gpu_cc=89, allow_unpruned_adaln=False)
            self.assertTrue(h_old["is_unpruned_adaln"])
            self.assertFalse(h_old["is_tela_compatible"])
            self.assertIn("v0.5.21+", h_old["reason"])

            h_new = model_registry.inspect_safetensors_header(unpruned_fl2va, gpu_cc=89, allow_unpruned_adaln=True)
            self.assertTrue(h_new["is_unpruned_adaln"])
            self.assertTrue(h_new["is_tela_compatible"])
            self.assertEqual(h_new["precision"], "int8")

            # Also verify BF16 unpruned Comfy-Org checkpoint
            unpruned_bf16 = mdir / "diffusion_models" / "minimax_h3_fl2va_bf16.safetensors"
            _write_dummy_safetensors(
                unpruned_bf16,
                tensors={
                    "time_embedder.mlp.0.weight": {"dtype": "BF16", "shape": [1], "data_offsets": [0, 2]},
                    "blocks.0.weight": {"dtype": "BF16", "shape": [1], "data_offsets": [0, 2]},
                    "audio_proj.weight": {"dtype": "BF16", "shape": [1], "data_offsets": [0, 2]},
                },
            )
            with open(unpruned_bf16, "r+b") as f:
                f.truncate(12 * 1024 * 1024)

            scan_20 = model_registry.scan_models_directory(mdir, gpu_cc=89, tela_version="0.5.20")
            self.assertEqual(len(scan_20["available_dit"]), 0)
            self.assertTrue(any(d.get("is_unpruned") for d in scan_20["incompatible_dit"]))

            scan_21 = model_registry.scan_models_directory(mdir, gpu_cc=89, tela_version="0.5.21")
            self.assertGreaterEqual(len(scan_21["available_dit"]), 3)
            self.assertTrue(all(d.get("is_unpruned") is True for d in scan_21["available_dit"]))

            cfg = _cfg(mdir)
            doc21 = _doc("0.5.21")
            ctrl_vid = Path(tmp) / "pose.mp4"
            ctrl_vid.write_bytes(b"mp4")

            # Normal video plan succeeds with unpruned checkpoint
            ok_plan = studio_app.compile_video_plan(
                studio_app.VideoGenReq(prompt="A quiet riverside walk", lora="none"),
                cfg,
                doc21,
                is_preview=True,
            )
            self.assertTrue(ok_plan["ok"], ok_plan["conflicts"])

            # ControlNet + unpruned checkpoint -> L3 hard mutex
            cn_bad = studio_app.compile_video_plan(
                studio_app.VideoGenReq(
                    prompt="Dancer under neon lights",
                    controlnet="auto",
                    control_media=str(ctrl_vid),
                    lora="none",
                ),
                cfg,
                doc21,
                is_preview=True,
            )
            cn_cids = {c["id"]: c for c in cn_bad["conflicts"]}
            self.assertIn("unpruned_ckpt_controlnet_dwd_mutex", cn_cids)
            self.assertTrue(cn_cids["unpruned_ckpt_controlnet_dwd_mutex"]["hard"])
            self.assertEqual(cn_cids["unpruned_ckpt_controlnet_dwd_mutex"]["layer"], "L3")
            self.assertEqual(
                cn_cids["unpruned_ckpt_controlnet_dwd_mutex"]["fix_patch"],
                {"controlnet": "off", "dwd_adapter": ""},
            )

            # DWD + unpruned checkpoint -> L3 hard mutex
            dwd_bad = studio_app.compile_video_plan(
                studio_app.VideoGenReq(
                    prompt="Fast 4-step scene",
                    dwd_adapter="auto_pih3",
                    lora="none",
                ),
                cfg,
                doc21,
                is_preview=True,
            )
            self.assertIn("unpruned_ckpt_controlnet_dwd_mutex", {c["id"] for c in dwd_bad["conflicts"]})

            # Swap + ControlNet + unpruned ref2va -> L3 hard mutex
            swap_cn_bad = studio_app.compile_swap_plan(
                studio_app.SwapGenReq(
                    role_image="<role_image>",
                    guide_video="<guide_video>",
                    controlnet="auto",
                    control_media=str(ctrl_vid),
                    lora="none",
                ),
                cfg,
                doc21,
                is_preview=True,
            )
            self.assertIn("unpruned_ckpt_controlnet_dwd_mutex", {c["id"] for c in swap_cn_bad["conflicts"]})


class DubAndExtendV0521Tests(unittest.TestCase):
    def test_dub_plan_guards_geometry_inheritance_and_lossless_worker(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mdir = root / "models"
            _write_base_models(mdir)
            _write_latent_upscaler_stub(mdir / "latent_upscale_models" / "minimax_h3_latent_upscaler_3d_conv_v1_bf16.safetensors")
            _write_controlnet_stub(mdir / "model_patches" / "minimax_h3_fun_controlnet_v2_pruned_int8.safetensors")
            dub_src = root / "source_clip.mp4"
            dub_src.write_bytes(b"mp4-src")
            cfg = _cfg(mdir)
            doc21 = _doc("0.5.21")

            # Preview with empty dub_video uses <dub_video> placeholder cleanly
            prev_empty = studio_app.compile_video_plan(
                studio_app.VideoGenReq(video_submode="dub", prompt="Footsteps and wind", lora="none"),
                cfg,
                doc21,
                is_preview=True,
            )
            self.assertTrue(prev_empty["ok"], prev_empty["conflicts"])
            self.assertEqual(prev_empty["cmd"][prev_empty["cmd"].index("--dub") + 1], "<dub_video>")
            self.assertNotIn("--size", prev_empty["cmd"])
            self.assertNotIn("--frames", prev_empty["cmd"])

            # Non-preview with empty dub_video emits dub_missing_video
            sub_empty = studio_app.compile_video_plan(
                studio_app.VideoGenReq(video_submode="dub", prompt="Footsteps", lora="none"),
                cfg,
                doc21,
                is_preview=False,
            )
            self.assertIn("dub_missing_video", {c["id"] for c in sub_empty["conflicts"]})

            # L1 gate on 0.5.20
            gate_20 = studio_app.compile_video_plan(
                studio_app.VideoGenReq(video_submode="dub", dub_video=str(dub_src), prompt="Footsteps", lora="none"),
                cfg,
                _doc("0.5.20"),
                is_preview=True,
            )
            c_gate = next(c for c in gate_20["conflicts"] if c["id"] == "dub_requires_tela_0521")
            self.assertEqual(c_gate["layer"], "L1")
            self.assertTrue(c_gate["hard"])

            # L3 audio_mode none/forced and video modifier mutexes
            for bad_audio in ("none", "forced"):
                bad_aud = studio_app.compile_video_plan(
                    studio_app.VideoGenReq(
                        video_submode="dub",
                        dub_video=str(dub_src),
                        audio_mode=bad_audio,
                        prompt="Dubbing audio",
                        lora="none",
                    ),
                    cfg,
                    doc21,
                    is_preview=True,
                )
                c_aud = next(c for c in bad_aud["conflicts"] if c["id"] == "dub_invalid_audio_mode")
                self.assertEqual(c_aud["layer"], "L3")
                self.assertTrue(c_aud["hard"])
                self.assertEqual(c_aud["fix_patch"], {"audio_mode": "generate"})

            bad_mods = studio_app.compile_video_plan(
                studio_app.VideoGenReq(
                    video_submode="dub",
                    dub_video=str(dub_src),
                    latent_upscaler="auto",
                    upscaler="relayvsr",
                    controlnet="auto",
                    dwd_adapter="dwd.safetensors",
                    prompt="Dubbing audio",
                    lora="none",
                ),
                cfg,
                doc21,
                is_preview=True,
            )
            c_mod = next(c for c in bad_mods["conflicts"] if c["id"] == "dub_video_mod_mutex")
            self.assertEqual(c_mod["layer"], "L3")
            self.assertTrue(c_mod["hard"])
            self.assertEqual(c_mod["fix_patch"]["latent_upscaler"], "off")
            self.assertEqual(c_mod["fix_patch"]["upscaler"], "off")
            self.assertEqual(c_mod["fix_patch"]["controlnet"], "off")
            self.assertEqual(c_mod["fix_patch"]["dwd_adapter"], "")

            # Probing dub_video inherits width/height/frames for display & metadata and skips 22s beat error
            probe_data = {"width": 1280, "height": 720, "duration": 30.0, "fps": 24.0, "nb_frames": 720, "has_audio": False}
            with patch.object(studio_app, "probe_media_file", return_value=probe_data):
                probed_plan = studio_app.compile_video_plan(
                    studio_app.VideoGenReq(
                        video_submode="dub",
                        dub_video=str(dub_src),
                        prompt="Long 30s documentary narration",
                        lora="none",
                    ),
                    cfg,
                    doc21,
                    is_preview=False,
                )
            self.assertTrue(probed_plan["ok"], probed_plan["conflicts"])
            self.assertEqual(probed_plan["effective"]["size"], "1280x720")
            self.assertEqual(probed_plan["effective"]["frames"], 720)
            self.assertNotIn("--size", probed_plan["cmd"])
            self.assertNotIn("--frames", probed_plan["cmd"])
            self.assertNotIn("--window-frames", probed_plan["cmd"])

            # Lossless worker skips _trim_video_to_exact_frames and _pad_video_tail_frames completely
            out_dir = root / "outputs"
            out_dir.mkdir(parents=True, exist_ok=True)
            recorded_cmds: list[list[str]] = []

            def fake_run_cmd(cmd, env=None, capture_tela_hud=False):
                recorded_cmds.append(list(cmd))
                dst = Path(cmd[cmd.index("-o") + 1])
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(b"lossless-dub-mp4")
                return 0

            with patch.object(studio_app, "OUTPUT_DIR", out_dir), \
                 patch.object(studio_app, "_refresh_doc_if_queued_stale", return_value=doc21), \
                 patch.object(studio_app, "_tela_runtime_env", return_value={}), \
                 patch.object(studio_app, "find_tool", return_value="ffmpeg"), \
                 patch.object(studio_app, "probe_media_file", return_value=probe_data), \
                 patch.object(studio_app, "_trim_video_to_exact_frames") as mock_trim, \
                 patch.object(studio_app, "_pad_video_tail_frames") as mock_pad, \
                 patch.object(studio_app.TASKS, "run_cmd", side_effect=fake_run_cmd), \
                 patch.object(studio_app.TASKS, "log"):
                res_dub = studio_app._worker_gen_video(
                    studio_app.VideoGenReq(
                        video_submode="dub",
                        dub_video=str(dub_src),
                        prompt="Atmospheric rain and soft piano",
                        lora="none",
                    ),
                    cfg,
                    doc21,
                )
            mock_trim.assert_not_called()
            mock_pad.assert_not_called()
            self.assertEqual(len(recorded_cmds), 1)
            self.assertIn("--dub", recorded_cmds[0])
            self.assertEqual(res_dub["size"], "1280x720")
            self.assertEqual(res_dub["seconds"], 30.0)
            meta = json.loads(Path(res_dub["path"]).with_suffix(".meta.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["frames"], 720)
            self.assertEqual(meta["seconds"], 30.0)

    def test_extend_cli_spec_geometry_inheritance_and_mutexes(self):
        self.assertEqual(
            studio_app._build_extend_cli_spec(
                "C:\\clips\\intro.mp4",
                extend_frames=39,
                extend_at=-22,
                extend_no_audio=True,
                extend_soft=True,
            ),
            "C:\\clips\\intro.mp4:39:at=-22:no-audio:soft",
        )
        self.assertEqual(
            studio_app._build_extend_cli_spec("clip.mp4", extend_frames=0, extend_at=0),
            "clip.mp4:at=0",
        )
        self.assertEqual(
            studio_app._build_extend_cli_spec("clip.mp4", extend_frames=0, extend_at=None),
            "clip.mp4",
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mdir = root / "models"
            _write_base_models(mdir)
            _write_latent_upscaler_stub(mdir / "latent_upscale_models" / "minimax_h3_latent_upscaler_3d_conv_v1_bf16.safetensors")
            clip = root / "prev_clip.mp4"
            clip.write_bytes(b"mp4")
            cfg = _cfg(mdir)
            doc21 = _doc("0.5.21")

            # Preview empty extend_clip uses <extend_clip> placeholder
            prev_empty = studio_app.compile_video_plan(
                studio_app.VideoGenReq(video_submode="extend", extend_frames=22, extend_soft=True, prompt="Keep walking", lora="none"),
                cfg,
                doc21,
                is_preview=True,
            )
            self.assertTrue(prev_empty["ok"], prev_empty["conflicts"])
            self.assertEqual(prev_empty["cmd"][prev_empty["cmd"].index("--extend") + 1], "<extend_clip>:22:soft")

            # Non-preview empty extend_clip fails with extend_missing_clip
            sub_empty = studio_app.compile_video_plan(
                studio_app.VideoGenReq(video_submode="extend", prompt="Keep walking", lora="none"),
                cfg,
                doc21,
                is_preview=False,
            )
            self.assertIn("extend_missing_clip", {c["id"] for c in sub_empty["conflicts"]})

            # L1 gate on 0.5.20
            gate_20 = studio_app.compile_video_plan(
                studio_app.VideoGenReq(video_submode="extend", extend_clip=str(clip), prompt="Keep walking", lora="none"),
                cfg,
                _doc("0.5.20"),
                is_preview=True,
            )
            c_gate = next(c for c in gate_20["conflicts"] if c["id"] == "extend_requires_tela_0521")
            self.assertEqual(c_gate["layer"], "L1")
            self.assertTrue(c_gate["hard"])

            # Inherit align32 geometry when aspect == "auto"
            with patch.object(
                studio_app,
                "probe_media_file",
                return_value={"width": 1280, "height": 720, "duration": 4.0, "fps": 24.0, "nb_frames": 96},
            ):
                geom_plan = studio_app.compile_video_plan(
                    studio_app.VideoGenReq(
                        video_submode="extend",
                        extend_clip=str(clip),
                        extend_frames=39,
                        extend_at=-39,
                        aspect="auto",
                        prompt="Camera smoothly pans right",
                        lora="none",
                    ),
                    cfg,
                    doc21,
                    is_preview=False,
                )
            self.assertTrue(geom_plan["ok"], geom_plan["conflicts"])
            self.assertEqual(geom_plan["effective"]["size"], "1280x704")
            self.assertEqual(geom_plan["cmd"][geom_plan["cmd"].index("--size") + 1], "1280x704")
            self.assertEqual(geom_plan["cmd"][geom_plan["cmd"].index("--extend") + 1], f"{clip}:39:at=-39")

            # Mutex with --dub
            dub_ext = studio_app.compile_video_plan(
                studio_app.VideoGenReq(
                    video_submode="extend",
                    extend_clip=str(clip),
                    dub_video=str(clip),
                    prompt="Test",
                    lora="none",
                ),
                cfg,
                doc21,
                is_preview=True,
            )
            self.assertIn("extend_dub_mutex", {c["id"] for c in dub_ext["conflicts"]})

            # Hard mask bridge mutex with --latent-upscaler (when extend_soft=False)
            hard_lu = studio_app.compile_video_plan(
                studio_app.VideoGenReq(
                    video_submode="extend",
                    extend_clip=str(clip),
                    extend_soft=False,
                    latent_upscaler="auto",
                    prompt="Test",
                    lora="none",
                ),
                cfg,
                doc21,
                is_preview=True,
            )
            c_hm = next(c for c in hard_lu["conflicts"] if c["id"] == "extend_hard_mask_mutex")
            self.assertEqual(c_hm["layer"], "L3")
            self.assertTrue(c_hm["hard"])
            self.assertEqual(c_hm["fix_patch"], {"extend_soft": True})

            # With extend_soft=True, --latent-upscaler is allowed
            soft_lu = studio_app.compile_video_plan(
                studio_app.VideoGenReq(
                    video_submode="extend",
                    extend_clip=str(clip),
                    extend_soft=True,
                    latent_upscaler="auto",
                    prompt="Test",
                    lora="none",
                ),
                cfg,
                doc21,
                is_preview=True,
            )
            self.assertNotIn("extend_hard_mask_mutex", {c["id"] for c in soft_lu["conflicts"]})


class GuidanceSlgRefinerMetadataV0521Tests(unittest.TestCase):
    def test_guidance_and_slg_across_video_swap_image_and_guards(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mdir = root / "models"
            _write_base_models(mdir)
            _write_controlnet_stub(mdir / "model_patches" / "minimax_h3_fun_controlnet_v2_pruned_int8.safetensors")
            ctrl_vid = root / "pose.mp4"
            ctrl_vid.write_bytes(b"mp4")
            cfg = _cfg(mdir)
            doc21 = _doc("0.5.21")
            doc20 = _doc("0.5.20")

            # Valid across video, swap, image
            v_ok = studio_app.compile_video_plan(
                studio_app.VideoGenReq(
                    prompt="Golden hour street",
                    cfg=3.5,
                    guidance="zero-star,tcfg,norm=1.0",
                    slg="7,8,9:scale=2.5:range=0.1..0.5",
                    lora="none",
                ),
                cfg,
                doc21,
                is_preview=True,
            )
            self.assertTrue(v_ok["ok"], v_ok["conflicts"])
            self.assertEqual(v_ok["cmd"][v_ok["cmd"].index("--guidance") + 1], "zero-star,tcfg,norm=1.0")
            self.assertEqual(v_ok["cmd"][v_ok["cmd"].index("--slg") + 1], "7,8,9:scale=2.5:range=0.1..0.5")

            s_ok = studio_app.compile_swap_plan(
                studio_app.SwapGenReq(
                    role_image="<role_image>",
                    guide_video="<guide_video>",
                    cfg=2.5,
                    guidance="apg",
                    slg="7,8",
                    lora="none",
                ),
                cfg,
                doc21,
                is_preview=True,
            )
            self.assertTrue(s_ok["ok"], s_ok["conflicts"])
            self.assertEqual(s_ok["cmd"][s_ok["cmd"].index("--guidance") + 1], "apg")
            self.assertEqual(s_ok["cmd"][s_ok["cmd"].index("--slg") + 1], "7,8")

            i_ok = studio_app.compile_image_plan(
                studio_app.ImageGenReq(
                    prompt="Studio portrait",
                    cfg=4.0,
                    guidance="zero-star:zero-init",
                    slg="10,11:scale=1.5",
                    lora="none",
                ),
                cfg,
                doc21,
                is_preview=True,
            )
            self.assertTrue(i_ok["ok"], i_ok["conflicts"])
            self.assertEqual(i_ok["cmd"][i_ok["cmd"].index("--guidance") + 1], "zero-star:zero-init")
            self.assertEqual(i_ok["cmd"][i_ok["cmd"].index("--slg") + 1], "10,11:scale=1.5")

            # "off" / "linear" omitted cleanly without error even at CFG=1.0
            v_lin = studio_app.compile_video_plan(
                studio_app.VideoGenReq(prompt="Linear baseline", cfg=1.0, guidance="linear", slg="off", lora="none"),
                cfg,
                doc21,
                is_preview=True,
            )
            self.assertTrue(v_lin["ok"], v_lin["conflicts"])
            self.assertNotIn("--guidance", v_lin["cmd"])
            self.assertNotIn("--slg", v_lin["cmd"])

            # L1 < 0.5.21 gate
            v_old = studio_app.compile_video_plan(
                studio_app.VideoGenReq(prompt="Test", cfg=3.0, guidance="zero-star", slg="7,8", lora="none"),
                cfg,
                doc20,
                is_preview=True,
            )
            cids_old = {c["id"]: c for c in v_old["conflicts"]}
            self.assertIn("guidance_requires_tela_0521", cids_old)
            self.assertIn("slg_requires_tela_0521", cids_old)
            self.assertEqual(cids_old["guidance_requires_tela_0521"]["layer"], "L1")
            self.assertEqual(cids_old["slg_requires_tela_0521"]["layer"], "L1")

            # L3 guidance_requires_cfg_gt1
            v_cfg1 = studio_app.compile_video_plan(
                studio_app.VideoGenReq(prompt="Test", cfg=1.0, guidance="zero-star", lora="none"),
                cfg,
                doc21,
                is_preview=True,
            )
            c_cfg1 = next(c for c in v_cfg1["conflicts"] if c["id"] == "guidance_requires_cfg_gt1")
            self.assertEqual(c_cfg1["layer"], "L3")
            self.assertTrue(c_cfg1["hard"])
            self.assertEqual(c_cfg1["fix_patch"], {"guidance": "off"})

            # L3 guidance_window_mutex
            v_win = studio_app.compile_video_plan(
                studio_app.VideoGenReq(
                    prompt="Test",
                    cfg=3.0,
                    guidance="zero-star",
                    slg="7,8",
                    window_mode="manual",
                    lora="none",
                ),
                cfg,
                doc21,
                is_preview=True,
            )
            c_win = next(c for c in v_win["conflicts"] if c["id"] == "guidance_window_mutex")
            self.assertEqual(c_win["layer"], "L3")
            self.assertTrue(c_win["hard"])
            self.assertEqual(c_win["fix_patch"], {"guidance": "off", "slg": ""})

            # L3 slg_controlnet_mutex
            v_cn = studio_app.compile_video_plan(
                studio_app.VideoGenReq(
                    prompt="Test",
                    controlnet="auto",
                    control_media=str(ctrl_vid),
                    slg="7,8,9",
                    lora="none",
                ),
                cfg,
                doc21,
                is_preview=True,
            )
            c_cn = next(c for c in v_cn["conflicts"] if c["id"] == "slg_controlnet_mutex")
            self.assertEqual(c_cn["layer"], "L3")
            self.assertTrue(c_cn["hard"])
            self.assertEqual(c_cn["fix_patch"], {"slg": ""})

    def test_refiner_residency_and_metadata_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "models"
            _write_base_models(mdir)
            cfg = _cfg(mdir)
            doc21 = _doc("0.5.21")
            doc20 = _doc("0.5.20")

            # Default embed omits --metadata; auto omits --refiner-residency
            p_def = studio_app.compile_video_plan(
                studio_app.VideoGenReq(prompt="Baseline", lora="none"),
                cfg,
                doc21,
                is_preview=True,
            )
            self.assertNotIn("--refiner-residency", p_def["cmd"])
            self.assertNotIn("--metadata", p_def["cmd"])

            # 0.5.21 emits --refiner-residency host, enriches vram_plan policy, and reduces est VRAM by ~1.2 GB
            p_host = studio_app.compile_video_plan(
                studio_app.VideoGenReq(
                    prompt="Host residency test",
                    refiner_residency="host",
                    metadata_mode="sidecar",
                    lora="none",
                ),
                cfg,
                doc21,
                is_preview=True,
            )
            self.assertTrue(p_host["ok"], p_host["conflicts"])
            self.assertEqual(p_host["cmd"][p_host["cmd"].index("--refiner-residency") + 1], "host")
            self.assertEqual(p_host["cmd"][p_host["cmd"].index("--metadata") + 1], "sidecar")
            self.assertIn("--refiner-residency host", p_host["vram_plan"]["active_policy_flags"])
            self.assertIn("--refiner-residency host", p_host["vram_plan"]["active_policy_summary"])
            self.assertAlmostEqual(
                p_def["vram_plan"]["resident_weight_gb"] - p_host["vram_plan"]["resident_weight_gb"],
                1.2,
                places=1,
            )

            # Metadata none on image plan
            p_img_none = studio_app.compile_image_plan(
                studio_app.ImageGenReq(prompt="Clean export", metadata_mode="none", lora="none"),
                cfg,
                doc21,
                is_preview=True,
            )
            self.assertEqual(p_img_none["cmd"][p_img_none["cmd"].index("--metadata") + 1], "none")

            # Low custom RAM budget <= 2.0 GB triggers refiner_host_low_ram_budget
            cfg_low_ram = _cfg(mdir, ram_budget_mode="custom", ram_budget_custom_gb=2.0)
            p_low_ram = studio_app.compile_video_plan(
                studio_app.VideoGenReq(prompt="Test", refiner_residency="host", lora="none"),
                cfg_low_ram,
                doc21,
                is_preview=True,
            )
            c_ram = next(c for c in p_low_ram["conflicts"] if c["id"] == "refiner_host_low_ram_budget")
            self.assertEqual(c_ram["layer"], "L3")
            self.assertEqual(c_ram["fix_patch"], {"refiner_residency": "auto"})

            # < 0.5.21 emits L2 warning and ignores both flags
            p_old = studio_app.compile_video_plan(
                studio_app.VideoGenReq(
                    prompt="Old engine",
                    refiner_residency="host",
                    metadata_mode="none",
                    lora="none",
                ),
                cfg,
                doc20,
                is_preview=True,
            )
            self.assertNotIn("--refiner-residency", p_old["cmd"])
            self.assertNotIn("--metadata", p_old["cmd"])
            w_res = next(c for c in p_old["conflicts"] if c["id"] == "refiner_residency_requires_0521")
            w_meta = next(c for c in p_old["conflicts"] if c["id"] == "metadata_mode_requires_0521")
            self.assertEqual(w_res["layer"], "L2")
            self.assertEqual(w_res["severity"], "warn")
            self.assertEqual(w_meta["layer"], "L2")
            self.assertEqual(w_meta["severity"], "warn")


class WindowsStagingAndEndpointV0521Tests(unittest.TestCase):
    def test_windows_staging_for_dub_extend_and_from_and_guarded_flags(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "中文目录"
            root.mkdir(parents=True, exist_ok=True)
            dub_f = root / "配音原片.mp4"
            ext_f = root / "前续镜头.mp4"
            from_f = root / "配方信息.png"
            for f in (dub_f, ext_f, from_f):
                f.write_bytes(b"stub")

            cmd = [
                "tela.exe",
                "render",
                "--dub", str(dub_f),
                "--extend", f"{ext_f}:39:at=-22:no-audio:soft",
                "--from", str(from_f),
            ]
            # Patch the app's OS facade, not the global os module: on POSIX a global
            # os.name="nt" also makes pathlib instantiate WindowsPath.
            fake_os = SimpleNamespace(name="nt", link=os.link, environ=os.environ)
            with patch.object(studio_app, "os", fake_os):
                staged_cmd, temp_files = studio_app._stage_tela_cmd_for_windows(cmd)
            try:
                dub_arg = staged_cmd[staged_cmd.index("--dub") + 1]
                ext_arg = staged_cmd[staged_cmd.index("--extend") + 1]
                from_arg = staged_cmd[staged_cmd.index("--from") + 1]
                self.assertTrue(dub_arg.isascii() and Path(dub_arg).is_file(), dub_arg)
                self.assertTrue(ext_arg.isascii() and ext_arg.endswith(":39:at=-22:no-audio:soft"), ext_arg)
                ext_base = ext_arg[: ext_arg.index(":39:at=-22:no-audio:soft")]
                self.assertTrue(Path(ext_base).is_file(), ext_base)
                self.assertTrue(from_arg.isascii() and Path(from_arg).is_file(), from_arg)
            finally:
                for tf in temp_files:
                    try:
                        tf.unlink(missing_ok=True)
                    except OSError:
                        pass

        # Verify new flags are audited in _GUARDED_CLI_FLAGS
        issues = studio_app._audit_extra_cli_args(
            ["--dub", "a.mp4", "--extend", "b.mp4", "--guidance", "apg", "--slg", "7,8", "--refiner-residency", "host", "--metadata", "none", "--from", "c.png"],
            gpu_cc=89,
            tela_version="0.5.21",
        )
        ovr = next(i for i in issues if i["id"] == "extra_args_override")
        for flag in ("--dub", "--extend", "--guidance", "--slg", "--refiner-residency", "--metadata", "--from"):
            self.assertIn(flag, ovr["message"])

    def test_preview_cmd_endpoint_with_v0521_params(self):
        from fastapi.testclient import TestClient

        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "models"
            _write_base_models(mdir)
            fake_tela = Path(tmp) / "tela.exe"
            fake_tela.write_bytes(b"stub")
            client = TestClient(studio_app.app)
            cfg = _cfg(mdir)
            doc21 = _doc("0.5.21")
            with patch.object(studio_app, "load_config", return_value=cfg), \
                 patch.object(studio_app, "get_cached_doctor", return_value=doc21), \
                 patch.object(studio_app, "TELA_EXE", fake_tela), \
                 patch.object(studio_app, "check_cublas_installed", return_value=True):
                resp = client.post(
                    "/api/preview-cmd",
                    json={
                        "task": "video",
                        "params": {
                            "video_submode": "extend",
                            "extend_frames": 39,
                            "extend_at": -22,
                            "extend_soft": True,
                            "cfg": 3.0,
                            "guidance": "zero-star",
                            "slg": "7,8,9:scale=2.0",
                            "refiner_residency": "host",
                            "metadata_mode": "sidecar",
                            "prompt": "Continue smoothly into dusk",
                            "lora": "none",
                        },
                    },
                )
            self.assertEqual(resp.status_code, 200, resp.text)
            data = resp.json()
            self.assertTrue(data["ok"], data.get("conflicts"))
            self.assertIn("--extend", data["cmd_display"])
            self.assertIn(":39:at=-22:soft", data["cmd_display"])
            self.assertIn("--guidance zero-star", data["cmd_display"])
            self.assertIn("--slg 7,8,9:scale=2.0", data["cmd_display"])
            self.assertIn("--refiner-residency host", data["cmd_display"])
            self.assertIn("--metadata sidecar", data["cmd_display"])
            self.assertTrue(data["readiness"]["ready"], data["readiness"])


if __name__ == "__main__":
    unittest.main()
