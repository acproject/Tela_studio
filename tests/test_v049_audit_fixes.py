"""Regression tests for the v0.4.9 audit fix batch (P0/P1/P2 fix brief).

Covers:
- P0-1  Video custom-duration UI state machine (via a node-driven JS harness)
- P0-2  Inpaint `--frames` auto-alignment to the canvas length
- P0-3  ComfyUI fallback model discovery (TELA_MODELS / --models omission)
- P0-4  Nested video VAE `--video-vae-decode` ordering
- P0-5  Global text_quant filename resolution (`--text-encoder`)
- P0-6  Upscale artifacts plumbing (task_queue / mcp_server / app / index.html)
- P1-1  `--pins` bounds, all-none, windowed mutexes
- P1-2  Multi-ref audio `--ref` suffix stripping
- P1-3  SeedVR2 modifier defaults & snapping, F32 weights, standalone conflict patch
- P1-4  Storyboard per-shot fidelity, seconds cap, refmod reset, worker meta
- P1-5  ComfyUI `--shift` normalization to `X/3`
- P1-6  applyFixPatch coverage incl. standalone upscaler conflict gating
- P1-7  compute_tela_capabilities fallback sites pass probe_cli=True
- P1-8  Settings VRAM clamp on GPU switch, numeric coercion
- P1-9  RefMod metadata scanner (nested refmod_meta JSON)
- P2-1  `--cuda-graph auto` explicit emission
- P2-2  `_worker_quantize` env forwarding
- P2-3  `tela refmod` budget forwarding
- P2-4  `_worker_gen_swap` temp-file cleanup on failure
- P2-5  CodecOPSD scan resolution & pcrg range validation
- P2-6  Text encoder BF16 classification / full key scan
- P2-7  updater REQUIRED_CORE_FILES
- P2-8  MCP `seconds` bound 600
- P2-9  Frontend polish static assertions
"""
import json
import re
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from studio import app as studio_app
from tests._source_helpers import (
    read_backend_py_corpus,
    read_frontend_corpus,
    read_frontend_executable_script,
)
from studio import model_registry, task_queue, updater
from studio import mcp_server

ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# Shared fixtures (mirrors tests/test_v051_features.py helpers)
# ---------------------------------------------------------------------------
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


def _write_dit_safetensors(path: Path, *, audio: bool = True, pdd_steps: int = 0) -> None:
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


def _write_lora_safetensors(path: Path, tensors: dict | None = None) -> None:
    _write_dummy_safetensors(path, tensors=tensors)
    with open(path, "r+b") as f:
        f.truncate(2 * 1024 * 1024)


def _write_text_encoder(path: Path, tensors: dict) -> None:
    _write_dummy_safetensors(path, tensors=tensors)
    # scan_models_directory ignores <100MB text encoder stubs
    with open(path, "r+b") as f:
        f.truncate(105 * 1024 * 1024)


def _write_seedvr2_ckpt(path: Path, dim: int, dtype: str) -> None:
    _write_dummy_safetensors(path, tensors={
        "vid_in.proj.weight": {"dtype": dtype, "shape": [dim], "data_offsets": [0, 2]},
        "positive_conditioning": {"dtype": dtype, "shape": [1], "data_offsets": [0, 2]},
        "negative_conditioning": {"dtype": dtype, "shape": [1], "data_offsets": [0, 2]},
        f"blocks.0.attn.proj_qkv.{'vid' if dim < 3000 else 'all'}.weight": {"dtype": dtype, "shape": [1, 1], "data_offsets": [0, 1]},
    })
    with open(path, "r+b") as f:
        f.truncate(12 * 1024 * 1024)


def _write_upscaler_vae(path: Path) -> None:
    _write_dummy_safetensors(path, tensors={
        "encoder.conv_in.weight": {"dtype": "F16", "shape": [1], "data_offsets": [0, 2]},
    })


def _dummy_doc(**overrides) -> dict:
    doc = {
        "tela_exists": True,
        "tela_version": "0.5.1",
        "abi_version": 4,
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


def _full_model_dir(mdir: Path) -> None:
    """Minimal fully-populated models dir (ref2va DIT + encoders + VAEs)."""
    _write_dit_safetensors(mdir / "diffusion_models" / "minimax_h3_ref2va_pruned_int4_awq.safetensors")
    _write_text_encoder(
        mdir / "text_encoders" / "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors",
        tensors={"model.layers.0.weight_scale_2": {"dtype": "F16", "shape": [1], "data_offsets": [0, 2]}},
    )
    _write_dummy_safetensors(mdir / "vae" / "minimax_h3_video_vae_int8_convrot.safetensors")
    _write_dummy_safetensors(mdir / "vae" / "minimax_h3_audio_vae_fp32.safetensors")
    _write_dummy_safetensors(mdir / "vae" / "ostris_h3_image_vae_fp16.safetensors")


# ---------------------------------------------------------------------------
# Frontend harness (node-driven)
# ---------------------------------------------------------------------------
HARNESS_PRELUDE = r'''
const __els = new Map();
function __el(id) {
  if (!__els.has(id)) {
    const el = {
      id: String(id), value: '', textContent: '', innerHTML: '', className: '', checked: false, disabled: false, style: {}, dataset: {}, options: [],
      classList: (() => { const s = new Set(); return {
        add: (...c) => c.forEach(x => s.add(x)),
        remove: (...c) => c.forEach(x => s.delete(x)),
        toggle: (c, f) => { const on = f === undefined ? !s.has(c) : !!f; if (on) s.add(c); else s.delete(c); return on; },
        contains: (c) => s.has(c) }; })(),
      querySelector: () => null, querySelectorAll: () => [],
      appendChild: (c) => c, remove: () => {}, focus: () => {}, select: () => {}, click: () => {},
      addEventListener: () => {}, removeEventListener: () => {},
      getBoundingClientRect: () => ({ top: 0, left: 0, width: 0, height: 0 }),
      closest: () => null, contains: () => false, prepend: () => {}, insertBefore: () => {},
    };
    __els.set(id, el);
  }
  return __els.get(id);
}
const document = {
  getElementById: (id) => __el(id),
  querySelector: () => null, querySelectorAll: () => [],
  createElement: (t) => __el('__anon_' + t + '_' + Math.random().toString(36).slice(2)),
  createTextNode: (t) => ({ textContent: t }),
  addEventListener: () => {}, removeEventListener: () => {},
  body: __el('body'), documentElement: __el('html'), activeElement: null, hidden: false,
};
const window = { addEventListener: () => {}, removeEventListener: () => {}, location: { href: 'http://localhost/' }, matchMedia: () => ({ matches: false, addEventListener: () => {} }) };
const localStorage = { _d: {}, getItem(k){ return (k in this._d) ? this._d[k] : null; }, setItem(k,v){ this._d[k]=String(v); }, removeItem(k){ delete this._d[k]; } };
const sessionStorage = { _d: {}, getItem(k){ return (k in this._d) ? this._d[k] : null; }, setItem(k,v){ this._d[k]=String(v); } };
const I18n = { ready: Promise.resolve(), text: (t) => t, protect: (t) => t, sourceText: (el) => (el && el.textContent) || '', apply: () => {} };
const navigator = { language: 'zh-CN', userAgent: 'node-harness' };
function assertTrue(cond, msg) { if (!cond) throw new Error('ASSERT FAIL: ' + msg); }
'''


def _run_frontend_harness(driver_js: str) -> None:
    node = shutil.which("node")
    if not node:
        raise unittest.SkipTest("node runtime not available for frontend harness")
    main_script = read_frontend_executable_script(ROOT)
    # Async-capable wrapper: driver failures (sync or rejected promise) exit non-zero.
    code = (
        HARNESS_PRELUDE + "\n" + main_script
        + "\n;(async () => { await (" + driver_js + ")(); })()"
        + ".catch((e) => { console.error(e); process.exit(1); });\n"
    )
    with tempfile.TemporaryDirectory() as td:
        harness = Path(td) / "harness.cjs"
        harness.write_text(code, encoding="utf-8")
        proc = subprocess.run(
            [node, str(harness)],
            capture_output=True,
            text=True,
            timeout=120,
            cwd=str(td),
        )
    assert proc.returncode == 0, f"frontend harness failed:\n{proc.stderr[-4000:]}"
    assert "JS-HARNESS-OK" in proc.stdout, proc.stdout[-2000:]


class FrontendHarnessTests(unittest.TestCase):
    def test_p01_custom_duration_state_machine(self):
        _run_frontend_harness(r'''
() => {
  task = 'video';
  state.video.seconds = 5;
  state.video.durCustomMode = false;
  onVidDurPreset('p', 'custom');
  assertTrue(state.video.durCustomMode === true, 'custom mode flag set');
  assertTrue(document.getElementById('bVidDurPreset').value === 'custom', 'b select custom');
  assertTrue(document.getElementById('pVidDurPreset').value === 'custom', 'p select custom');
  assertTrue(!document.getElementById('bVidCustomSecWrap').classList.contains('hidden'), 'b wrap visible');
  assertTrue(!document.getElementById('pVidCustomSecRow').classList.contains('hidden'), 'p row visible');
  assertTrue(Number(document.getElementById('pVidCustomSec').value) === 5, 'input initialized to current 5s');

  syncVidField('seconds', 3.5, { keepCustom: true });
  assertTrue(state.video.seconds === 3.5, 'seconds 3.5');
  assertTrue(document.getElementById('bVidDurPreset').value === 'custom', 'still custom after 3.5');

  syncVidField('seconds', 5, { keepCustom: true });
  assertTrue(document.getElementById('bVidDurPreset').value === 'custom', 'preset-equal value stays custom');
  assertTrue(!document.getElementById('bVidCustomSecWrap').classList.contains('hidden'), 'wrap stays visible');

  syncVidField('seconds', NaN, { keepCustom: true });
  assertTrue(state.video.seconds === 5, 'NaN mid-edit keeps last valid seconds');
  assertTrue(!document.getElementById('bVidCustomSecWrap').classList.contains('hidden'), 'wrap open on NaN');

  onVidDurPreset('p', '20');
  assertTrue(state.video.durCustomMode === false, 'custom mode cleared');
  assertTrue(state.video.seconds === 20, 'seconds 20');
  assertTrue(document.getElementById('bVidCustomSecWrap').classList.contains('hidden'), 'wrap hidden');
  assertTrue(document.getElementById('bVidDurPreset').value === '20', 'select snapped to 20');

  // Programmatic restore of a non-preset duration opens custom mode via fix patches/meta
  state.video.durCustomMode = false;
  onVidDurPreset('p', 'custom');
  syncVidField('seconds', 15.5, { keepCustom: true });
  assertTrue(state.video.seconds === 15.5, 'restored 15.5');
  assertTrue(document.getElementById('bVidDurPreset').value === 'custom', 'restored non-preset is custom');
  console.log('JS-HARNESS-OK');
}
''')

    def test_p14_and_p18_build_task_payload_fixes(self):
        _run_frontend_harness(r'''
() => {
  // ===== P1-4.1: per-shot overrides survive buildTaskPayload =====
  task = 'video'; mode = 'beginner';
  state.video.submode = 'shots';
  state.video.shotsMode = 'frames';
  state.video.shots = [{
    prompt: 'shot one', seconds: 5, chain: true,
    frames: 57, seed: 42, cfg: 2.5, prompt_neg: 'neg', lora: 'my.safetensors',
    sampler: 'euler', steps: 8, knots: '1.0,0.5,0.0', shift: '6/3', ref: 'r.png',
  }];
  const body = buildTaskPayload(false);
  const s = body.shots[0];
  assertTrue(s.frames === 57, 'frames preserved');
  assertTrue(s.seed === 42, 'seed preserved');
  assertTrue(s.cfg === 2.5, 'cfg preserved');
  assertTrue(s.prompt_neg === 'neg', 'prompt_neg preserved');
  assertTrue(s.lora === 'my.safetensors', 'lora preserved');
  assertTrue(s.sampler === 'euler', 'sampler preserved');
  assertTrue(s.steps === 8, 'steps preserved');
  assertTrue(s.knots === '1.0,0.5,0.0', 'knots preserved');
  assertTrue(s.shift === '6/3', 'shift preserved');
  assertTrue(s.ref === 'r.png', 'ref preserved');

  // ===== P1-8.2: inpaint must not leak hidden multiref refs =====
  state.video.submode = 'inpaint';
  state.video.multiItems = [{ path: 'hidden.mp4', url: '/x', name: 'h' }];
  const body2 = buildTaskPayload(false);
  assertTrue(Array.isArray(body2.ref_items) && body2.ref_items.length === 0, 'inpaint ref_items empty');
  state.video.multiItems = [];

  // ===== P1-8.4: numOr keeps 0 (raw Number()||fallback dropped it) =====
  mode = 'pro';
  state.video.submode = 'standard';
  document.getElementById('pvLora2Str').value = '0';
  const body3 = buildTaskPayload(false);
  assertTrue(body3.lora2_strength === 0, 'lora2_strength 0 preserved, got ' + body3.lora2_strength);
  // Integer rounding before submit
  document.getElementById('pvWinF').value = '141.6';
  const body4 = buildTaskPayload(false);
  assertTrue(body4.window_frames === 142, 'window_frames rounded, got ' + body4.window_frames);

  // ===== P1-3: standalone upscale state defaults + payload =====
  task = 'upscale';
  assertTrue(state.upscale.overlap === 2, 'upscale overlap default 2');
  assertTrue(state.upscale.tileOverlap === 64, 'upscale tileOverlap default 64');
  assertTrue(state.upscale.noise === 1.0, 'upscale noise default 1.0');
  const up = buildTaskPayload(false);
  assertTrue(up.overlap === 2 && up.tile_overlap === 64 && up.noise === 1, 'payload carries tela defaults');
  console.log('JS-HARNESS-OK');
}
''')

    def test_p06e_history_upscale_handoff_and_p29_polish(self):
        html = read_frontend_corpus(ROOT)
        # P0-6.5: history pane resolves output_path with legacy result.path fallback
        self.assertIn("it.output_path || it.result?.path", html)
        # P2-9: pauseAllStageVideos covers the upscale stage video
        self.assertIn("'vidUpOut'", html)
        # P2-9: toggleAllPkgs covers SeedVR2 7B
        self.assertIn("'upscale_seedvr2_7b'", html)
        # P2-9: hardware summary accounts for upscale readiness
        self.assertIn("models.ready_for_upscale", html)
        # P2-9: shots JSON import dialog is localized
        self.assertIn("prompt(I18n.text(", html)
        # P1-6: applyFixPatch tracks AI-prompt failure so the success toast can't mask it
        self.assertIn("aiVidPromptFailed", html)
        # P0-1: custom-sec inputs pass keepCustom
        self.assertEqual(html.count("syncVidField('seconds', parseFloat(this.value), { keepCustom: true })"), 2)


# ---------------------------------------------------------------------------
# P0-2: inpaint --frames auto-alignment
# ---------------------------------------------------------------------------
class P02InpaintFramesTests(unittest.TestCase):
    def test_inpaint_omits_frames_when_canvas_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "models"
            _full_model_dir(mdir)
            cfg = _dummy_cfg(mdir)
            doc = _dummy_doc()
            req = studio_app.VideoGenReq(
                video_submode="inpaint",
                canvas_path="base.mp4",  # not on disk
                prompt="fix face",
                window_mode="off",
            )
            plan = studio_app.compile_video_plan(req, cfg, doc, is_preview=True)
            self.assertNotIn("--frames", plan["cmd"])

    def test_inpaint_auto_aligns_frames_to_canvas(self):
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "models"
            _full_model_dir(mdir)
            canvas = Path(tmp) / "canvas.mp4"
            canvas.write_bytes(b"mp4")
            cfg = _dummy_cfg(mdir)
            doc = _dummy_doc()

            # 24fps 5.0s canvas = 120 frames; default 5s request maps to 124f > 120
            with patch.object(studio_app, "probe_media_file", return_value={
                "width": 720, "height": 1280, "duration": 5.0, "fps": 24.0,
                "nb_frames": 120, "has_audio": True,
            }):
                req = studio_app.VideoGenReq(
                    video_submode="inpaint", canvas_path=str(canvas),
                    mask_path="mask.png", prompt="fix", window_mode="off",
                )
                plan = studio_app.compile_video_plan(req, cfg, doc, is_preview=True)
            self.assertFalse(plan["has_errors"], plan["conflicts"])
            self.assertNotIn("--frames", plan["cmd"])
            # tela auto: ((120 - 5) // 17) * 17 + 5 = 107
            self.assertEqual(plan["effective"]["frames"], 107)
            self.assertTrue(any(c["id"] == "inpaint_frames_auto_aligned" for c in plan["conflicts"]))

            # Explicitly shorter duration keeps --frames
            with patch.object(studio_app, "probe_media_file", return_value={
                "width": 720, "height": 1280, "duration": 8.33, "fps": 24.0,
                "nb_frames": 200, "has_audio": True,
            }):
                req_short = studio_app.VideoGenReq(
                    video_submode="inpaint", canvas_path=str(canvas),
                    seconds=2.5, prompt="fix", window_mode="off",
                )
                plan_short = studio_app.compile_video_plan(req_short, cfg, doc, is_preview=True)
            self.assertIn("--frames", plan_short["cmd"])
            # seconds_to_h3_frames(2.5) = 17*3+5 = 56 (kept because it is shorter than the canvas)
            self.assertEqual(plan_short["cmd"][plan_short["cmd"].index("--frames") + 1], "56")


# ---------------------------------------------------------------------------
# P0-3: ComfyUI fallback model discovery
# ---------------------------------------------------------------------------
class P03ComfyFallbackTests(unittest.TestCase):
    def test_runtime_env_sets_tela_models_without_disabling_comfyui(self):
        env = studio_app._tela_runtime_env({"comfyui_fallback": True, "models_dir": r"C:\models"})
        self.assertIn("TELA_MODELS", env)
        self.assertNotIn("COMFYUI_MODELS", env)
        env_off = studio_app._tela_runtime_env({"comfyui_fallback": False, "models_dir": r"C:\models"})
        self.assertEqual(env_off.get("COMFYUI_MODELS"), "off")
        env_bare = studio_app._tela_runtime_env({"comfyui_fallback": True})
        self.assertNotIn("TELA_MODELS", env_bare)

    def test_fallback_model_roots_exclude_tela_explicit_and_own_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            own = Path(tmp) / "own"
            (own / "text_encoders").mkdir(parents=True)
            fb = Path(tmp) / "comfy"
            (fb / "text_encoders").mkdir(parents=True)
            cfg = {"comfyui_fallback": True, "models_dir": str(own)}
            doc = {"models_roots": [
                {"path": str(own), "exists": True, "source": "tela"},
                {"path": str(own), "exists": True, "source": "explicit"},
                {"path": str(own), "exists": True, "source": "comfyui"},  # same dir, different label
                {"path": str(fb), "exists": True, "source": "comfyui"},
                {"path": str(Path(tmp) / "missing"), "exists": False, "source": "comfyui"},
            ]}
            roots = studio_app._fallback_model_roots(cfg, doc)
            self.assertEqual(roots, [fb])

    def test_doctor_probe_omits_models_flag_when_fallback_enabled(self):
        captured: dict = {}

        def fake_run(cmd, **kwargs):
            captured["cmd"] = list(cmd)
            captured["env"] = dict(kwargs.get("env") or {})
            return SimpleNamespace(stdout='{"tela_version": "0.5.18"}', stderr="")

        fake_exe = SimpleNamespace(is_file=lambda: True)
        with patch.object(studio_app, "TELA_EXE", fake_exe), \
             patch.object(studio_app, "check_cublas_installed", return_value=True), \
             patch.object(studio_app, "inject_nvidia_cuda_paths", return_value=[]), \
             patch.object(studio_app.subprocess, "run", side_effect=fake_run):
            studio_app._probe_tela_doctor_json(r"C:\models", device=0, comfyui_fallback=True)
        self.assertNotIn("--models", captured["cmd"])
        self.assertEqual(captured["env"].get("TELA_MODELS"), r"C:\models")

        with patch.object(studio_app, "TELA_EXE", fake_exe), \
             patch.object(studio_app, "check_cublas_installed", return_value=True), \
             patch.object(studio_app, "inject_nvidia_cuda_paths", return_value=[]), \
             patch.object(studio_app.subprocess, "run", side_effect=fake_run):
            studio_app._probe_tela_doctor_json(r"C:\models", device=0, comfyui_fallback=False)
        self.assertIn("--models", captured["cmd"])

    def test_compile_plans_omit_models_when_fallback_roots_exist(self):
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "models"
            _full_model_dir(mdir)
            fb = Path(tmp) / "comfy_fb"
            (fb / "text_encoders").mkdir(parents=True)
            doc = _dummy_doc(models_roots=[{"path": str(fb), "exists": True, "source": "comfyui"}])
            cfg = _dummy_cfg(mdir)
            plan = studio_app.compile_video_plan(studio_app.VideoGenReq(prompt="x"), cfg, doc, is_preview=True)
            self.assertNotIn("--models", plan["cmd"])

            img_plan = studio_app.compile_image_plan(studio_app.ImageGenReq(prompt="x"), cfg, doc, is_preview=True)
            self.assertNotIn("--models", img_plan["cmd"])

            swap_plan = studio_app.compile_swap_plan(
                studio_app.SwapGenReq(role_image="role.png", guide_video="g.mp4"),
                cfg, doc, clip_dur=5.0, is_preview=True,
            )
            self.assertNotIn("--models", swap_plan["cmd"])

            in_vid = Path(tmp) / "clip.mp4"
            in_vid.write_bytes(b"mp4")
            up_plan = studio_app.compile_upscale_plan(
                studio_app.UpscaleReq(input_path=str(in_vid)), cfg, doc,
            )
            self.assertNotIn("--models", up_plan["cmd"])

            # Without fallback roots the flag stays (explicit root pinning)
            doc_no_fb = _dummy_doc(models_roots=[])
            plan2 = studio_app.compile_video_plan(studio_app.VideoGenReq(prompt="x"), cfg, doc_no_fb, is_preview=True)
            self.assertIn("--models", plan2["cmd"])


# ---------------------------------------------------------------------------
# P0-4 + P2-1 + P1-5: select_quant_and_lora_flags
# ---------------------------------------------------------------------------
class QuantFlagOrderingTests(unittest.TestCase):
    def test_p04_video_vae_decode_emitted_before_quant(self):
        flags = studio_app.select_quant_and_lora_flags(
            "minimax_h3_ref2va_pruned_int8_awq.safetensors", "none", 24.0, "auto",
            cli_video_vae="C:/nested/dir/minimax_h3_video_vae_int8_convrot.safetensors",
            is_video=True,
        )
        self.assertIn("--video-vae", flags)
        self.assertIn("--video-vae-decode", flags)
        i_vvd = flags.index("--video-vae-decode")
        i_quant = flags.index("vae-video-dec=int8")
        self.assertLess(i_vvd, i_quant, "options.cpp resets video_vae_decode when the quant flag parses first")
        self.assertEqual(
            flags[flags.index("--video-vae-decode") + 1],
            "C:/nested/dir/minimax_h3_video_vae_int8_convrot.safetensors",
        )

    def test_p21_cuda_graph_auto_emitted(self):
        flags = studio_app.select_quant_and_lora_flags(
            "ckpt.safetensors", "none", 24.0, "auto", cuda_graph="auto", is_video=True,
        )
        self.assertEqual(flags[flags.index("--cuda-graph") + 1], "auto")
        flags_on = studio_app.select_quant_and_lora_flags(
            "ckpt.safetensors", "none", 24.0, "auto", cuda_graph="on", is_video=True,
        )
        self.assertEqual(flags_on[flags_on.index("--cuda-graph") + 1], "on")

    def test_p15_scalar_shift_normalized(self):
        flags = studio_app.select_quant_and_lora_flags(
            "ckpt.safetensors", "none", 24.0, "auto", shift="6", is_video=True,
        )
        self.assertEqual(flags[flags.index("--shift") + 1], "6/3")
        flags_pair = studio_app.select_quant_and_lora_flags(
            "ckpt.safetensors", "none", 24.0, "auto", shift="6/3", is_video=True,
        )
        self.assertEqual(flags_pair[flags_pair.index("--shift") + 1], "6/3")

    def test_p15_comfy_shift_extracted_as_pair(self):
        wf = json.dumps({"1": {
            "class_type": "ModelSamplingAuraFlow",
            "inputs": {"shift": 6},
            "_meta": {"title": "shift node"},
        }})
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "models"
            mdir.mkdir()
            parsed = studio_app._parse_comfy_workflow_json(wf, str(mdir), 120)
        self.assertEqual(parsed["params"]["shift"], "6/3")


# ---------------------------------------------------------------------------
# P0-5: global text_quant resolves matching installed encoder
# ---------------------------------------------------------------------------
class P05TextQuantEncoderTests(unittest.TestCase):
    def test_nvfp4_quant_resolves_awq_encoder(self):
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "models"
            _full_model_dir(mdir)
            cfg = _dummy_cfg(mdir, text_quant="nvfp4")
            doc = _dummy_doc()  # Blackwell sm_120
            plan = studio_app.compile_video_plan(
                studio_app.VideoGenReq(prompt="hello"), cfg, doc, is_preview=True,
            )
            cmd = plan["cmd"]
            self.assertIn("--text-encoder", cmd)
            self.assertEqual(cmd[cmd.index("--text-encoder") + 1], "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors")

    def test_int4_quant_resolves_w4a8_encoder(self):
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "models"
            _write_dit_safetensors(mdir / "diffusion_models" / "minimax_h3_ref2va_pruned_int4_awq.safetensors")
            _write_text_encoder(
                mdir / "text_encoders" / "qwen3vl_32b_minimax_h3_int4.safetensors",
                tensors={"model.layers.0.qweight": {"dtype": "I8", "shape": [1, 1], "data_offsets": [0, 1]}},
            )
            _write_dummy_safetensors(mdir / "vae" / "minimax_h3_video_vae_int8_convrot.safetensors")
            _write_dummy_safetensors(mdir / "vae" / "minimax_h3_audio_vae_fp32.safetensors")
            cfg = _dummy_cfg(mdir, text_quant="int4")
            doc = _dummy_doc()
            plan = studio_app.compile_image_plan(
                studio_app.ImageGenReq(prompt="cat"), cfg, doc, is_preview=True,
            )
            cmd = plan["cmd"]
            self.assertIn("--text-encoder", cmd)
            self.assertEqual(cmd[cmd.index("--text-encoder") + 1], "qwen3vl_32b_minimax_h3_int4.safetensors")

    def test_auto_quant_keeps_nested_only_resolution(self):
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "models"
            _full_model_dir(mdir)
            cfg = _dummy_cfg(mdir)  # text_quant auto
            doc = _dummy_doc()
            plan = studio_app.compile_video_plan(
                studio_app.VideoGenReq(prompt="hello"), cfg, doc, is_preview=True,
            )
            # Top-level encoder + auto quant -> tela finds the file by itself
            self.assertNotIn("--text-encoder", plan["cmd"])


# ---------------------------------------------------------------------------
# P0-6: upscale artifacts plumbing
# ---------------------------------------------------------------------------
class P06UpscaleArtifactsTests(unittest.TestCase):
    def test_output_path_stored_and_sanitized(self):
        ctrl = task_queue.BatchQueueController(
            task_queue.TaskHistoryStore(Path(tempfile.mkdtemp()) / "h.json"),
            run_render_item=lambda item: {
                "status": "done",
                "result": {"kind": "upscale", "path": r"C:\secret\outputs\upscales\up.mp4",
                           "url": "/outputs/upscales/up.mp4", "name": "up.mp4"},
            },
        )
        ctrl.enqueue_render("upscale", "t", lambda item: None)
        ctrl.wait_idle(timeout=10)
        raw = ctrl.history_store.list_items(limit=5)[0]
        self.assertEqual(raw.get("output_path"), r"C:\secret\outputs\upscales\up.mp4")
        san = task_queue.public_task(raw, include_params=True, sanitize_paths=True)
        self.assertNotIn("output_path", san)
        for key in ("input_path", "canvas_path", "mask_path", "ref_items", "audio_file", "ref_mask"):
            self.assertIn(key, task_queue._SENSITIVE_PATH_KEYS)

    def test_extract_last_frame_allows_upscale_kind(self):
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "outputs"
            up_dir = out_dir / "uploads"
            (out_dir / "upscales").mkdir(parents=True)
            (out_dir / "upscales" / "up.mp4").write_bytes(b"mp4")
            with patch.object(task_queue.subprocess, "run") as fake:
                fake.side_effect = lambda cmd, **kw: (
                    Path(cmd[-1]).write_bytes(b"\x89PNG\r\n\x1a\n"),
                    SimpleNamespace(returncode=0),
                )[1]
                with patch.object(task_queue, "_read_png_dimensions", return_value=(64, 64)):
                    res = task_queue.extract_video_last_frame(out_dir, up_dir, "upscale", "up.mp4")
            self.assertEqual(res["source_kind"], "upscale")
            self.assertTrue(res["path"].startswith(str(up_dir)))

    def test_mcp_server_accepts_upscale_media_ids(self):
        self.assertEqual(mcp_server.KIND_FOLDER_MAP.get("upscale"), "upscales")
        self.assertIn("upscale", mcp_server._HISTORY_KINDS)
        kind, rel = mcp_server._parse_opaque_media_id("upscale:sub/up.mp4")
        self.assertEqual((kind, rel), ("upscale", "sub/up.mp4"))
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "outputs"
            up_dir = out_dir / "uploads"
            (out_dir / "upscales" / "nested").mkdir(parents=True)
            target = out_dir / "upscales" / "nested" / "up.mp4"
            target.write_bytes(b"mp4")
            (out_dir / "upscales" / "up.mp4").write_bytes(b"mp4")
            resolved = mcp_server.resolve_opaque_media_id("upscale:nested/up.mp4", up_dir, out_dir)
            self.assertEqual(resolved, target)
            bridge = SimpleNamespace(
                upload_dir=up_dir, output_dir=out_dir,
                extract_last_frame=lambda kind, rel: {"ok": True, "url": "/outputs/uploads/x.png"},
            )
            res = mcp_server._handle_extract_last_frame(bridge, {"output_id": "upscale:up.mp4"})
            self.assertTrue(res["ok"])

    def test_ensure_upload_path_allows_upscale_outputs(self):
        with tempfile.TemporaryDirectory() as td:
            out_root = Path(td)
            up_file = out_root / "outputs" / "upscales" / "up.mp4"
            up_file.parent.mkdir(parents=True)
            up_file.write_bytes(b"mp4")
            with patch.object(studio_app, "OUTPUT_DIR", out_root / "outputs"):
                resolved = studio_app._ensure_upload_path(str(up_file))
            self.assertEqual(resolved, up_file.resolve())


# ---------------------------------------------------------------------------
# P1-1: pins validation & windowed mutexes
# ---------------------------------------------------------------------------
class P11PinsTests(unittest.TestCase):
    def _plan(self, req: "studio_app.SwapGenReq", **kw):
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "models"
            _write_dit_safetensors(mdir / "diffusion_models" / "viggle-remake-swap-int4.safetensors")
            _write_text_encoder(
                mdir / "text_encoders" / "qwen3vl_32b_minimax_h3_int4.safetensors",
                tensors={"model.layers.0.qweight": {"dtype": "I8", "shape": [1, 1], "data_offsets": [0, 1]}},
            )
            _write_dummy_safetensors(mdir / "vae" / "minimax_h3_video_vae_int8_convrot.safetensors")
            _write_dummy_safetensors(mdir / "vae" / "minimax_h3_audio_vae_fp32.safetensors")
            cfg = _dummy_cfg(mdir)
            doc = _dummy_doc(tela_version="0.5.18")
            return studio_app.compile_swap_plan(req, cfg, doc, target_size="720x1280", clip_dur=5.0, is_preview=True)

    def test_pins_bounds_use_17k5_grid(self):
        # 5s clip = 120 raw frames -> aligned remake_frames = 107
        plan = self._plan(studio_app.SwapGenReq(
            swap_engine="viggle_swap", role_image="pin.png", guide_video="g.mp4", pins="107",
        ))
        self.assertTrue(any(c["id"] == "pins_out_of_range" and c["hard"] for c in plan["conflicts"]), plan["conflicts"])
        plan_ok = self._plan(studio_app.SwapGenReq(
            swap_engine="viggle_swap", role_image="pin.png", guide_video="g.mp4", pins="106",
        ))
        self.assertFalse(any(c["id"] == "pins_out_of_range" for c in plan_ok["conflicts"]), plan_ok["conflicts"])

    def test_pins_all_none_hard_error_without_flag(self):
        plan = self._plan(studio_app.SwapGenReq(
            swap_engine="viggle_swap",
            role_image="a.png",
            guide_video="g.mp4",
            pins="none,none",
            extra_ref_images=["b.png"],
        ))
        self.assertTrue(any(c["id"] == "pins_all_none" and c["hard"] for c in plan["conflicts"]), plan["conflicts"])
        self.assertNotIn("--pins", plan["cmd"])

    def test_window_keyframe_until_mutex_and_refmask_skip(self):
        fake_vplan = {
            "use_window": True, "window_frames": 141, "window_overlap": 39,
            "vram_budget": "8gb", "anti_wddm_triggered": False,
            "est_single_pass_gb": 10.0, "safe_budget_gb": 8.0, "stream_floor_tight": False,
        }
        with patch.object(studio_app, "evaluate_vram_and_window", return_value=fake_vplan):
            plan = self._plan(studio_app.SwapGenReq(
                swap_engine="viggle_swap", role_image="a.png", guide_video="g.mp4",
                pins="10", keyframe_until=0.5, ref_mask="m.png", window_mode="manual",
            ))
        self.assertTrue(any(c["id"] == "window_keyframe_until_mutex" and c["hard"] for c in plan["conflicts"]), plan["conflicts"])
        self.assertTrue(any(c["id"] == "window_refmask_disabled" for c in plan["conflicts"]), plan["conflicts"])
        self.assertNotIn("--ref-mask", plan["cmd"])


# ---------------------------------------------------------------------------
# P1-2: multiref audio suffix stripping
# ---------------------------------------------------------------------------
class P12AudioRefSuffixTests(unittest.TestCase):
    def test_audio_ref_suffix_stripped(self):
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "models"
            _full_model_dir(mdir)
            cfg = _dummy_cfg(mdir)
            doc = _dummy_doc(tela_version="0.5.18")
            req = studio_app.VideoGenReq(
                video_submode="multiref",
                ref_items=["song.mp3:0.5mp", "clip.mp4:0.5mp", "hero.png"],
                prompt="mix <Audio 1> <Video 1> <Picture 1>",
            )
            plan = studio_app.compile_video_plan(req, cfg, doc, is_preview=True)
            cmd = plan["cmd"]
            refs = [cmd[i + 1] for i, t in enumerate(cmd) if t == "--ref"]
            self.assertIn("song.mp3", refs)
            self.assertNotIn("song.mp3:0.5mp", refs)
            self.assertIn("clip.mp4:0.5mp", refs)
            self.assertTrue(any(c["id"] == "audio_ref_scope_stripped" for c in plan["conflicts"]))


# ---------------------------------------------------------------------------
# P1-3: SeedVR2 modifiers / F32 / standalone gating
# ---------------------------------------------------------------------------
class P13SeedVr2ModifierTests(unittest.TestCase):
    def test_upscale_req_defaults_match_tela(self):
        req = studio_app.UpscaleReq()
        self.assertEqual(req.overlap, 2)
        self.assertEqual(req.tile_overlap, 64)
        self.assertEqual(req.noise, 1.0)

    def _build_spec(self, **kw):
        conflicts: list = []
        spec, fam = studio_app._build_upscaler_cli_spec(
            upscaler=kw.pop("upscaler", "seedvr2-3b"),
            scale=kw.pop("scale", 2.0),
            quant=kw.pop("quant", "int8"),
            detail=1.0, interval=15, color_fix="lab",
            batch_size=kw.pop("batch_size", 0),
            overlap=kw.pop("overlap", 2),
            tile=kw.pop("tile", 0),
            tile_overlap=kw.pop("tile_overlap", 64),
            noise=kw.pop("noise", 1.0),
            seed=kw.pop("seed", -1),
            scan=kw.pop("scan", {}), models_dir="", doc=_dummy_doc(tela_version="0.5.19"),
            conflicts=conflicts, **kw,
        )
        return spec, fam, conflicts

    def test_overlap_zero_and_noise_zero_are_emitted(self):
        spec, _, _ = self._build_spec(overlap=0, noise=0.0)
        self.assertIn(":overlap=0", spec)
        self.assertIn(":noise=0", spec)

    def test_defaults_emit_no_modifier_tokens(self):
        spec, _, _ = self._build_spec(overlap=2, tile_overlap=64, noise=1.0)
        self.assertNotIn("overlap=", spec)
        self.assertNotIn("tile-overlap=", spec)
        self.assertNotIn("noise=", spec)

    def test_tile_snapping_and_tile_overlap_zero(self):
        spec, _, conflicts = self._build_spec(tile=100, tile_overlap=0)
        self.assertIn(":tile=112", spec)  # snapped to next multiple of 16 >= 64
        self.assertIn(":tile-overlap=0", spec)
        self.assertTrue(any(c["id"] == "upscaler_tile_snapped" for c in conflicts))

    def test_tile_overlap_snaps_to_multiple_of_8(self):
        spec, _, conflicts = self._build_spec(tile=128, tile_overlap=60)
        self.assertIn(":tile-overlap=56", spec)
        self.assertTrue(any(c["id"] == "upscaler_tile_overlap_snapped" for c in conflicts))

    def test_bf16_uses_registry_precision_not_filename_heuristic(self):
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "models"
            # FP16 weights in a file whose name does NOT contain "int8"
            _write_seedvr2_ckpt(mdir / "diffusion_models" / "seedvr2_3b_fp16.safetensors", 2048, "F16")
            scan = model_registry.scan_models_directory(mdir, gpu_cc=120, tela_version="0.5.19")
            spec, _, conflicts = self._build_spec(upscaler="seedvr2-3b", quant="bf16", scan=scan)
            self.assertIn(":quant=bf16", spec)
            self.assertFalse(any(c["id"] == "upscaler_prequant_no_bf16" for c in conflicts))
            # INT8 weights (registry precision) reject bf16 even without "int8" in name
            mdir2 = Path(tmp) / "m2"
            _write_seedvr2_ckpt(mdir2 / "diffusion_models" / "seedvr2_3b_conv.safetensors", 2048, "I8")
            scan2 = model_registry.scan_models_directory(mdir2, gpu_cc=120, tela_version="0.5.19")
            _, _, conflicts2 = self._build_spec(upscaler="seedvr2-3b", quant="bf16", scan=scan2)
            self.assertTrue(any(c["id"] == "upscaler_prequant_no_bf16" for c in conflicts2))

    def test_f32_seedvr2_supports_bf16_optout(self):
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "models"
            f32 = mdir / "diffusion_models" / "seedvr2_3b_f32.safetensors"
            _write_seedvr2_ckpt(f32, 2048, "F32")
            scan = model_registry.scan_models_directory(mdir, gpu_cc=120, tela_version="0.5.19")
            entry = next(u for u in scan["available_upscalers"] if "f32" in u["filename"])
            self.assertEqual(entry["precision"], "bf16")
            self.assertTrue(entry["supports_bf16_optout"])

    def test_upscaler_requires_0519_standalone_has_no_fix_patch(self):
        conflicts: list = []
        studio_app._build_upscaler_cli_spec(
            upscaler="seedvr2-3b", scale=2.0, quant="int8", detail=1.0, interval=15,
            color_fix="lab", batch_size=0, overlap=2, tile=0, tile_overlap=64, noise=1.0, seed=-1,
            scan={}, models_dir="",
            doc=_dummy_doc(tela_version="0.5.18", tela_caps={"upscaler": False}),
            conflicts=conflicts, is_standalone=True,
        )
        hit = next(c for c in conflicts if c["id"] == "upscaler_requires_0519")
        self.assertEqual(hit["fix_label"], "")
        self.assertFalse(hit["fix_patch"])


# ---------------------------------------------------------------------------
# P1-4: storyboard payload normalization & worker meta
# ---------------------------------------------------------------------------
class P14StoryboardTests(unittest.TestCase):
    def test_seconds_cap_and_per_shot_fidelity(self):
        norm, errs = studio_app._normalize_shots_payload([
            {"prompt": "ok", "seconds": 121.0},
            {"prompt": "fine", "seconds": 5.0, "frames": 57, "seed": 9, "cfg": 2.0,
             "prompt_neg": "n", "lora": "l.safetensors", "sampler": "euler", "steps": 6,
             "knots": "1.0,0.0", "shift": "3/3"},
        ])
        self.assertTrue(any("120" in e for e in errs), errs)
        fine = norm[1]
        self.assertEqual(fine["frames"], 57)
        self.assertEqual(fine["seed"], 9)
        self.assertEqual(fine["cfg"], 2.0)
        self.assertEqual(fine["prompt_neg"], "n")
        self.assertEqual(fine["lora"], "l.safetensors")
        self.assertEqual(fine["sampler"], "euler")
        self.assertEqual(fine["steps"], 6)
        self.assertEqual(fine["knots"], "1.0,0.0")
        self.assertEqual(fine["shift"], "3/3")

    def test_refmod_reset_and_global_fallback(self):
        norm, errs = studio_app._normalize_shots_payload([
            {"prompt": "one", "seconds": 3.0, "refmod": ["alice:0.9"]},
            {"prompt": "two", "seconds": 3.0},
            {"prompt": "three", "seconds": 3.0},
        ])
        self.assertEqual(errs, [])
        self.assertEqual(norm[1]["refmod"], "none")
        self.assertEqual(norm[2]["refmod"], "none")

        norm_g, _ = studio_app._normalize_shots_payload(
            [{"prompt": "one", "seconds": 3.0, "refmod": ["alice:0.9"]}, {"prompt": "two", "seconds": 3.0}],
            global_refmod_specs=["global_mod:1.0"],
        )
        self.assertEqual(norm_g[1]["refmod"], ["global_mod:1.0"])

    def test_worker_records_storyboard_totals(self):
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "models"
            _full_model_dir(mdir)
            out_root = Path(tmp) / "outputs"

            def fake_run_cmd(cmd, env=None, capture_tela_hud=False):
                out_p = Path(cmd[cmd.index("-o") + 1])
                out_p.write_bytes(b"mp4")
                return 0

            req = studio_app.VideoGenReq(
                video_submode="shots",
                shots=[{"prompt": "s one", "seconds": 3.0}, {"prompt": "s two", "seconds": 4.0}],
                window_mode="off",
            )
            with patch.object(studio_app.TASKS, "run_cmd", side_effect=fake_run_cmd), \
                 patch.object(studio_app.TASKS, "log"), \
                 patch.object(studio_app, "OUTPUT_DIR", out_root), \
                 patch.object(studio_app, "_refresh_doc_if_queued_stale", side_effect=lambda cfg, doc: doc), \
                 patch.object(studio_app, "_resolve_actual_output_size", return_value="720x1280"):
                res = studio_app._worker_gen_video(req, _dummy_cfg(mdir), _dummy_doc(tela_version="0.5.18"))
            meta = json.loads(Path(res["path"]).with_suffix(".meta.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["shots_count"], 2)
            # seconds_to_h3_frames(3)=73, (4)=90
            self.assertEqual(meta["shots_total_frames"], 163)
            self.assertEqual(meta["frames"], 163)
            self.assertAlmostEqual(meta["shots_total_seconds"], 7.0, places=6)
            self.assertEqual(meta["shots_prompts"], ["s one", "s two"])


# ---------------------------------------------------------------------------
# P1-7: capability fallback probing
# ---------------------------------------------------------------------------
class P17CapabilityProbeTests(unittest.TestCase):
    def test_all_fallback_capability_calls_probe_cli(self):
        src = read_backend_py_corpus(ROOT)
        fallbacks = re.findall(r"else compute_tela_capabilities\(tela_ver[^)]*\)", src)
        self.assertGreaterEqual(len(fallbacks), 5)
        for frag in fallbacks:
            self.assertIn("probe_cli=True", frag, frag)


# ---------------------------------------------------------------------------
# P1-8: settings VRAM clamp on unrelated saves
# ---------------------------------------------------------------------------
class P18SettingsClampTests(unittest.TestCase):
    def test_gpu_switch_clamps_stale_custom_vram_budget(self):
        base_cfg = {
            "models_dir": r"C:\m", "gpu_device": 0,
            "vram_policy": "auto", "vram_budget_mode": "custom", "vram_budget_custom_gb": 30.0,
            "ram_budget_mode": "auto", "ram_budget_custom_gb": 0.0,
            "comfyui_fallback": True, "mcp_lan_enabled": False, "mcp_lan_port": 17890,
            "mcp_lan_token": "tok", "text_quant": "auto",
        }
        saved: dict = {}

        def fake_save(cfg):
            saved.update(cfg)

        doc = _dummy_doc(vram_total_gb=16.0, vram_free_gb=15.0)
        presets = {"min_custom_gb": 4.0, "max_custom_gb": 12.0}
        with patch.object(studio_app, "load_config", return_value=dict(base_cfg)), \
             patch.object(studio_app, "save_config", side_effect=fake_save), \
             patch.object(studio_app, "_invalidate_gpu_caches"), \
             patch.object(studio_app, "get_cached_doctor", return_value=doc), \
             patch.object(studio_app, "compute_vram_budget_presets", return_value=presets), \
             patch.object(studio_app, "get_host_memory_info", return_value={"ram_total_gb": 64.0}), \
             patch.object(studio_app, "_build_mcp_status", return_value={"running": False}):
            res = studio_app.api_save_settings(studio_app.SettingsReq(gpu_device=1))
        self.assertTrue(res["ok"])
        self.assertLessEqual(saved["vram_budget_custom_gb"], 12.0)
        self.assertGreaterEqual(saved["vram_budget_custom_gb"], 4.0)
        self.assertEqual(saved["gpu_device"], 1)

        # Actively editing the budget still returns HTTP 400
        with patch.object(studio_app, "load_config", return_value=dict(base_cfg)), \
             patch.object(studio_app, "save_config", side_effect=fake_save), \
             patch.object(studio_app, "get_cached_doctor", return_value=doc), \
             patch.object(studio_app, "compute_vram_budget_presets", return_value=presets), \
             patch.object(studio_app, "get_host_memory_info", return_value={"ram_total_gb": 64.0}):
            with self.assertRaises(studio_app.HTTPException) as ctx:
                studio_app.api_save_settings(studio_app.SettingsReq(vram_budget_custom_gb=30.0))
            self.assertEqual(ctx.exception.status_code, 400)


# ---------------------------------------------------------------------------
# P1-9: RefMod metadata scanner
# ---------------------------------------------------------------------------
class P19RefmodMetaTests(unittest.TestCase):
    def test_nested_refmod_meta_json_parsed(self):
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "models"
            _write_dummy_safetensors(
                mdir / "refmods" / "alice_pack.safetensors",
                meta={
                    "refmod_meta": json.dumps({
                        "concept": "character", "retention": "strongly_retained",
                        "name": "Alice 模块", "description": "红色连衣裙角色",
                    }),
                },
                tensors={"visual_latent_0": {"dtype": "F16", "shape": [1], "data_offsets": [0, 2]}},
            )
            scan = model_registry.scan_models_directory(mdir)
            entry = scan["available_refmods"][0]
            self.assertEqual(entry["concept"], "character")
            self.assertEqual(entry["retention"], "strongly_retained")
            self.assertEqual(entry["label"], "Alice 模块")
            self.assertEqual(entry["description"], "红色连衣裙角色")

    def test_audio_refmod_meta_and_legacy_top_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "models"
            _write_dummy_safetensors(
                mdir / "refmods" / "voice_mod.safetensors",
                meta={
                    "audio_refmod_meta": json.dumps({"concept": "audio", "name": "Voices"}),
                },
                tensors={"audio_latent_0": {"dtype": "F16", "shape": [1], "data_offsets": [0, 2]}},
            )
            _write_dummy_safetensors(
                mdir / "refmods" / "legacy_mod.safetensors",
                meta={"concept": "scene", "retention": "light", "name": "Legacy"},
                tensors={"latent_0": {"dtype": "F16", "shape": [1], "data_offsets": [0, 2]}},
            )
            scan = model_registry.scan_models_directory(mdir)
            by_name = {r["name"]: r for r in scan["available_refmods"]}
            self.assertEqual(by_name["voice_mod"]["concept"], "audio")
            self.assertEqual(by_name["voice_mod"]["label"], "Voices")
            self.assertTrue(by_name["voice_mod"]["has_audio"])
            self.assertEqual(by_name["legacy_mod"]["concept"], "scene")
            self.assertEqual(by_name["legacy_mod"]["label"], "Legacy")


# ---------------------------------------------------------------------------
# P2-2 / P2-3: worker env & refmod budgets
# ---------------------------------------------------------------------------
class P22P23WorkerEnvTests(unittest.TestCase):
    def test_worker_quantize_forwards_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "models"
            src = mdir / "diffusion_models" / "src.safetensors"
            _write_dummy_safetensors(src)
            captured: dict = {}

            def fake_run_cmd(cmd, env=None, **kw):
                captured["cmd"] = list(cmd)
                captured["env"] = dict(env or {})
                Path(cmd[cmd.index("-o") + 1]).write_bytes(b"x")
                return 0

            cfg = _dummy_cfg(mdir)
            with patch.object(studio_app.TASKS, "run_cmd", side_effect=fake_run_cmd), \
                 patch.object(studio_app.TASKS, "log"):
                res = studio_app._worker_quantize(
                    mdir, "src.safetensors", "int4", "dst.safetensors", cfg=cfg,
                )
            self.assertTrue(res["ok"])
            self.assertIn("TELA_MODELS", captured["env"])
            self.assertNotIn("COMFYUI_MODELS", captured["env"])

    def test_worker_build_refmod_forwards_budgets(self):
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "models"
            ref_img = Path(tmp) / "alice.png"
            ref_img.write_bytes(b"\x89PNG\r\n")
            _write_text_encoder(
                mdir / "text_encoders" / "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors",
                tensors={"model.layers.0.weight_scale_2": {"dtype": "F16", "shape": [1], "data_offsets": [0, 2]}},
            )
            recorded: list = []

            def fake_run_cmd(cmd, **kwargs):
                recorded.append(list(cmd))
                _write_dummy_safetensors(mdir / "refmods" / "alice_pack.safetensors")
                return 0

            req = studio_app.RefModBuildReq(name="alice_pack", ref_items=[str(ref_img)])
            caps_doc = _dummy_doc(tela_version="0.5.19", tela_caps={
                "upscaler": True, "ram_budget": True, "spill_dir": True, "res_2s": True,
            })
            # Round-2 D5: custom VRAM budget mode honored + text_quant pinned.
            cfg = _dummy_cfg(
                mdir,
                vram_budget_mode="custom", vram_budget_custom_gb=8.0,
                ram_budget_mode="custom", ram_budget_custom_gb=24.0,
                text_quant="nvfp4",
            )
            with patch.object(studio_app.TASKS, "run_cmd", side_effect=fake_run_cmd), \
                 patch.object(studio_app.TASKS, "log"):
                studio_app._worker_build_refmod(req, cfg, caps_doc)
            self.assertIn("--vram-budget", recorded[0])
            self.assertEqual(recorded[0][recorded[0].index("--vram-budget") + 1], "8gb")
            self.assertIn("--ram-budget", recorded[0])
            self.assertIn("--text-encoder", recorded[0])
            self.assertEqual(
                recorded[0][recorded[0].index("--text-encoder") + 1],
                "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors",
            )
            self.assertIn("--quant", recorded[0])
            self.assertEqual(recorded[0][recorded[0].index("--quant") + 1], "text=nvfp4")

            # Older tela without ram budget support omits the ram flags
            recorded.clear()
            old_doc = _dummy_doc(tela_version="0.5.1", tela_caps={
                "upscaler": False, "ram_budget": False, "spill_dir": False, "res_2s": False,
            })
            with patch.object(studio_app.TASKS, "run_cmd", side_effect=fake_run_cmd), \
                 patch.object(studio_app.TASKS, "log"):
                studio_app._worker_build_refmod(req, cfg, old_doc)
            self.assertNotIn("--ram-budget", recorded[0])

    def test_worker_build_refmod_omits_models_with_comfy_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "models"
            ref_img = Path(tmp) / "alice.png"
            ref_img.write_bytes(b"\x89PNG\r\n")
            fb = Path(tmp) / "comfy_fb"
            (fb / "text_encoders").mkdir(parents=True)
            recorded: list = []

            def fake_run_cmd(cmd, **kwargs):
                recorded.append(list(cmd))
                _write_dummy_safetensors(mdir / "refmods" / "alice_pack.safetensors")
                return 0

            req = studio_app.RefModBuildReq(name="alice_pack", ref_items=[str(ref_img)])
            doc_fb = _dummy_doc(tela_version="0.5.19", models_roots=[
                {"path": str(fb), "exists": True, "source": "comfyui"},
            ])
            cfg = _dummy_cfg(mdir)
            with patch.object(studio_app.TASKS, "run_cmd", side_effect=fake_run_cmd), \
                 patch.object(studio_app.TASKS, "log"):
                studio_app._worker_build_refmod(req, cfg, doc_fb)
            self.assertNotIn("--models", recorded[0])

            # Without fallback roots the explicit root pin stays
            recorded.clear()
            with patch.object(studio_app.TASKS, "run_cmd", side_effect=fake_run_cmd), \
                 patch.object(studio_app.TASKS, "log"):
                studio_app._worker_build_refmod(req, cfg, _dummy_doc(tela_version="0.5.19"))
            self.assertIn("--models", recorded[0])


# ---------------------------------------------------------------------------
# P2-4: swap worker temp cleanup
# ---------------------------------------------------------------------------
class P24SwapTempCleanupTests(unittest.TestCase):
    def test_blur_failure_unlinks_temp_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mdir = root / "models"
            _full_model_dir(mdir)
            guide = root / "dance.mp4"
            guide.write_bytes(b"mp4")
            role = root / "role.png"
            role.write_bytes(b"png")
            out_root = root / "outputs"
            orig_created = root / "marker"

            def fake_run_cmd(cmd, env=None, capture_tela_hud=False):
                if str(orig_created) in " ".join(cmd):
                    return 0  # unreachable marker guard
                dst = cmd[-1]
                if "blur" not in " ".join(cmd):
                    # First preprocessing call: create the orig ref file
                    if str(dst).endswith("_orig_ref.mp4"):
                        Path(dst).write_bytes(b"mp4")
                        return 0
                return 1  # blur step fails

            req = studio_app.SwapGenReq(
                role_image=str(role), guide_video=str(guide), blur_mode="head_only",
            )
            with patch.object(studio_app, "find_tool", return_value="ffmpeg"), \
                 patch.object(studio_app, "OUTPUT_DIR", out_root), \
                 patch.object(studio_app, "_refresh_doc_if_queued_stale", side_effect=lambda cfg, doc: doc), \
                 patch.object(studio_app.TASKS, "run_cmd", side_effect=fake_run_cmd), \
                 patch.object(studio_app.TASKS, "log"):
                with self.assertRaises(RuntimeError):
                    studio_app._worker_gen_swap(req, _dummy_cfg(mdir), _dummy_doc())
            swaps = list((out_root / "swaps").rglob("*_orig_ref.mp4")) if (out_root / "swaps").exists() else []
            self.assertEqual(swaps, [], "orig_ref temp must be unlinked on failure")
            cache_files = list((out_root / "cache").rglob("guide_*_in.mp4")) if (out_root / "cache").exists() else []
            self.assertEqual(cache_files, [], "guide input temp must be unlinked on failure")


# ---------------------------------------------------------------------------
# P2-5: CodecOPSD scan resolution & pcrg validation
# ---------------------------------------------------------------------------
class P25CodecAndPcrgTests(unittest.TestCase):
    def _swap_plan(self, mdir: Path, ref_tokens: str, use_codecopsd: bool = False):
        cfg = _dummy_cfg(mdir)
        doc = _dummy_doc(tela_version="0.5.18")
        req = studio_app.SwapGenReq(
            role_image="role.png", guide_video="g.mp4",
            ref_tokens=ref_tokens, use_codecopsd=use_codecopsd,
        )
        return studio_app.compile_swap_plan(req, cfg, doc, target_size="720x1280", clip_dur=5.0, is_preview=True)

    def test_codecopsd_resolved_from_scan(self):
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "models"
            _full_model_dir(mdir)
            # codecopsd only as a scanned nested lora (root loras/codecopsd... absent)
            _write_lora_safetensors(mdir / "loras" / "codecopsd_minimax_h3_ref2va.safetensors")
            plan = self._swap_plan(mdir, "codec")
            self.assertEqual(plan["effective"]["ref_tokens"], "codec")
            self.assertIn("--ref-tokens", plan["cmd"])
            self.assertTrue(
                any("codecopsd_minimax_h3_ref2va.safetensors" in tok and tok.endswith(":1.0:ref")
                    for tok in plan["cmd"]),
                plan["cmd"],
            )

    def test_pcrg_range_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "models"
            _full_model_dir(mdir)
            plan_bad = self._swap_plan(mdir, "pcrg:1.5")
            self.assertTrue(any(c["id"] == "pcrg_invalid_params" and c["hard"] for c in plan_bad["conflicts"]))
            self.assertEqual(plan_bad["effective"]["ref_tokens"], "full")

            plan_bad_sigma = self._swap_plan(mdir, "pcrg:0.7:1.4")
            self.assertTrue(any(c["id"] == "pcrg_invalid_params" for c in plan_bad_sigma["conflicts"]))

            plan_ok = self._swap_plan(mdir, "pcrg:0.7:0.4")
            self.assertFalse(any(c["id"] == "pcrg_invalid_params" for c in plan_ok["conflicts"]))
            self.assertEqual(plan_ok["effective"]["ref_tokens"], "pcrg:0.7:0.4")
            self.assertIn("pcrg:0.7:0.4", plan_ok["cmd"])


# ---------------------------------------------------------------------------
# P2-6: text encoder header inspection
# ---------------------------------------------------------------------------
class P26TextEncoderHeaderTests(unittest.TestCase):
    def test_bf16_encoder_classified_as_bf16(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "qwen3vl_32b_minimax_h3_bf16.safetensors"
            _write_dummy_safetensors(p, tensors={
                "model.layers.0.weight": {"dtype": "BF16", "shape": [1], "data_offsets": [0, 2]},
            })
            res = model_registry.inspect_text_encoder_header(p, gpu_cc=120)
            self.assertTrue(res["valid"])
            self.assertEqual(res["precision"], "bf16")

    def test_full_key_scan_beyond_first_150(self):
        with tempfile.TemporaryDirectory() as tmp:
            tensors = {f"pad.{i}.weight": {"dtype": "BF16", "shape": [1], "data_offsets": [0, 2]} for i in range(200)}
            tensors["model.layers.999.weight_scale_2"] = {"dtype": "F16", "shape": [1], "data_offsets": [0, 2]}
            p = Path(tmp) / "qwen3vl_32b_minimax_h3_custom.safetensors"
            _write_dummy_safetensors(p, tensors=tensors)
            res = model_registry.inspect_text_encoder_header(p, gpu_cc=120)
            self.assertTrue(res["valid"])
            self.assertEqual(res["precision"], "nvfp4")


# ---------------------------------------------------------------------------
# P2-7 / P2-8: updater core files & MCP seconds bound
# ---------------------------------------------------------------------------
class P27P28MiscTests(unittest.TestCase):
    def test_required_core_files_include_queue_and_mcp(self):
        self.assertIn("studio/task_queue.py", updater.REQUIRED_CORE_FILES)
        self.assertIn("studio/mcp_server.py", updater.REQUIRED_CORE_FILES)

    def test_mcp_seconds_bound_600(self):
        schema = next(t for t in mcp_server.MCP_TOOL_SCHEMAS if t["name"] == "submit_video")
        seconds_prop = json.dumps(schema["inputSchema"]["properties"]["seconds"], ensure_ascii=False)
        self.assertIn("600", seconds_prop)
        self.assertEqual(mcp_server._optional_float({"seconds": 300.0}, "seconds", 1.0, 600.0), 300.0)
        with self.assertRaises(ValueError):
            mcp_server._optional_float({"seconds": 601.0}, "seconds", 1.0, 600.0)


# ---------------------------------------------------------------------------
# Round-2 review defects (#1-#9; #10 is the CRLF hygiene pass)
# ---------------------------------------------------------------------------
class Round2DefectTests(unittest.TestCase):
    # ---- Defect #1: text_quant / legacy text_int4 precedence ----
    def test_d1_pinned_quant_beats_higher_priority_mismatched_encoder(self):
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "models"
            # tela 0.5.12 unlocks NVFP4_AWQ on Ampere and the scan ranks it ABOVE
            # int8, so the nested awq encoder wins under the old nested-default
            # resolution even though the user pinned text_quant=int8.
            nested_awq = mdir / "text_encoders" / "sub" / "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors"
            _write_text_encoder(
                nested_awq,
                tensors={"model.layers.0.weight_scale_2": {"dtype": "F16", "shape": [1], "data_offsets": [0, 2]}},
            )
            top_int8 = mdir / "text_encoders" / "qwen3vl_32b_minimax_h3_int8_convrot.safetensors"
            _write_text_encoder(
                top_int8,
                tensors={"model.layers.0.w": {"dtype": "I8", "shape": [1], "data_offsets": [0, 1]}},
            )
            scan = model_registry.scan_models_directory(mdir, gpu_cc=89, tela_version="0.5.12")
            order = [t["filename"] for t in scan["available_text_encoders"]]
            self.assertEqual(order[0], "sub/qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors")
            # The nested-default path resolves the mismatched awq encoder...
            self.assertEqual(
                studio_app._resolve_default_nested_text_encoder(scan, str(mdir)),
                str(nested_awq),
            )
            # ...but the pinned quant must take precedence and pick the int8 encoder.
            resolved = studio_app._resolve_auto_text_encoder_cli(scan, str(mdir), "int8", False)
            self.assertEqual(resolved, "qwen3vl_32b_minimax_h3_int8_convrot.safetensors")
            # auto (nothing pinned) keeps the plain nested-default resolution.
            self.assertEqual(
                studio_app._resolve_auto_text_encoder_cli(scan, str(mdir), "auto", False),
                str(nested_awq),
            )

    def test_d1_plan_level_precedence_and_legacy_text_int4(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Blackwell order ranks nested awq above the top-level int8 the user pinned.
            mdir = Path(tmp) / "models"
            _write_dit_safetensors(mdir / "diffusion_models" / "minimax_h3_ref2va_pruned_int4_awq.safetensors")
            _write_text_encoder(
                mdir / "text_encoders" / "sub" / "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors",
                tensors={"model.layers.0.weight_scale_2": {"dtype": "F16", "shape": [1], "data_offsets": [0, 2]}},
            )
            _write_text_encoder(
                mdir / "text_encoders" / "qwen3vl_32b_minimax_h3_int8_convrot.safetensors",
                tensors={"model.layers.0.w": {"dtype": "I8", "shape": [1], "data_offsets": [0, 1]}},
            )
            _write_dummy_safetensors(mdir / "vae" / "minimax_h3_video_vae_int8_convrot.safetensors")
            _write_dummy_safetensors(mdir / "vae" / "minimax_h3_audio_vae_fp32.safetensors")
            doc = _dummy_doc()  # sm_120
            cfg = _dummy_cfg(mdir, text_quant="int8")
            plan = studio_app.compile_video_plan(
                studio_app.VideoGenReq(prompt="hello"), cfg, doc, is_preview=True,
            )
            cmd = plan["cmd"]
            self.assertIn("--text-encoder", cmd)
            self.assertEqual(cmd[cmd.index("--text-encoder") + 1], "qwen3vl_32b_minimax_h3_int8_convrot.safetensors")
            self.assertNotIn("sub/qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors", cmd)

            # Legacy text_quant="auto" + text_int4=True resolves the w4a8/int4 encoder
            mdir2 = Path(tmp) / "m2"
            _write_dit_safetensors(mdir2 / "diffusion_models" / "minimax_h3_ref2va_pruned_int4_awq.safetensors")
            _write_text_encoder(
                mdir2 / "text_encoders" / "qwen3vl_32b_minimax_h3_int4.safetensors",
                tensors={"model.layers.0.qweight": {"dtype": "I8", "shape": [1, 1], "data_offsets": [0, 1]}},
            )
            _write_dummy_safetensors(mdir2 / "vae" / "minimax_h3_video_vae_int8_convrot.safetensors")
            _write_dummy_safetensors(mdir2 / "vae" / "minimax_h3_audio_vae_fp32.safetensors")
            cfg2 = _dummy_cfg(mdir2, text_quant="auto", text_int4=True)
            plan2 = studio_app.compile_video_plan(
                studio_app.VideoGenReq(prompt="hello"), cfg2, doc, is_preview=True,
            )
            cmd2 = plan2["cmd"]
            self.assertIn("--text-encoder", cmd2)
            self.assertEqual(cmd2[cmd2.index("--text-encoder") + 1], "qwen3vl_32b_minimax_h3_int4.safetensors")

    # ---- Defect #2: CodecOPSD nested subfolder resolution ----
    def test_d2_nested_codecopsd_detected(self):
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "models"
            _full_model_dir(mdir)
            _write_lora_safetensors(
                mdir / "loras" / "sub" / "codecopsd_minimax_h3_ref2va.safetensors",
                tensors={"model.layers.0.lora_A.weight": {"dtype": "BF16", "shape": [1, 1], "data_offsets": [0, 2]}},
            )
            cfg = _dummy_cfg(mdir)
            doc = _dummy_doc(tela_version="0.5.18")
            req = studio_app.SwapGenReq(
                role_image="role.png", guide_video="g.mp4", ref_tokens="codec",
            )
            plan = studio_app.compile_swap_plan(req, cfg, doc, target_size="720x1280", clip_dur=5.0, is_preview=True)
            self.assertEqual(plan["effective"]["ref_tokens"], "codec")
            cmd = plan["cmd"]
            self.assertIn("--ref-tokens", cmd)
            self.assertEqual(cmd[cmd.index("--ref-tokens") + 1], "codec")
            lora_specs = [cmd[i + 1] for i, t in enumerate(cmd) if t == "--lora"]
            self.assertTrue(
                any("codecopsd_minimax_h3_ref2va.safetensors" in s and s.endswith(":1.0:ref") for s in lora_specs),
                lora_specs,
            )
            # The nested subfolder path must be handed to tela explicitly.
            self.assertTrue(any("sub" in s and "codecopsd" in s for s in lora_specs), lora_specs)

    # ---- Defect #3: pcrg strict validation ----
    def test_d3_malformed_pcrg_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "models"
            _full_model_dir(mdir)
            cfg = _dummy_cfg(mdir)
            doc = _dummy_doc(tela_version="0.5.18")

            for bad in ("pcrgfoo", "pcrg:0.7:0.4:999", "pcrg:nan"):
                req = studio_app.SwapGenReq(role_image="role.png", guide_video="g.mp4", ref_tokens=bad)
                plan = studio_app.compile_swap_plan(
                    req, cfg, doc, target_size="720x1280", clip_dur=5.0, is_preview=True,
                )
                self.assertTrue(
                    any(c["id"] == "pcrg_invalid_params" and c["hard"] for c in plan["conflicts"]),
                    f"{bad}: {plan['conflicts']}",
                )
                self.assertFalse(plan["ok"], bad)
                self.assertEqual(plan["effective"]["ref_tokens"], "full")

            # Sanity: the canonical form still passes
            req_ok = studio_app.SwapGenReq(role_image="role.png", guide_video="g.mp4", ref_tokens="pcrg:0.7:0.4")
            plan_ok = studio_app.compile_swap_plan(
                req_ok, cfg, doc, target_size="720x1280", clip_dur=5.0, is_preview=True,
            )
            self.assertFalse(any(c["id"] == "pcrg_invalid_params" for c in plan_ok["conflicts"]))
            self.assertEqual(plan_ok["effective"]["ref_tokens"], "pcrg:0.7:0.4")

    # ---- Defect #4: BF16 classification across all dtypes ----
    def test_d4_bf16_encoder_with_f32_tensors(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "qwen3vl_32b_minimax_h3_bf16.safetensors"
            _write_dummy_safetensors(p, tensors={
                "model.layers.0.weight": {"dtype": "BF16", "shape": [1], "data_offsets": [0, 2]},
                "model.norm.rms_scale": {"dtype": "F32", "shape": [1], "data_offsets": [0, 2]},
            })
            res = model_registry.inspect_text_encoder_header(p, gpu_cc=120)
            self.assertTrue(res["valid"])
            self.assertEqual(res["precision"], "bf16")

    def test_d4_int8_encoder_with_leading_bf16_tensors(self):
        with tempfile.TemporaryDirectory() as tmp:
            tensors: dict = {f"vision.b{i}.weight": {"dtype": "BF16", "shape": [1], "data_offsets": [0, 2]} for i in range(100)}
            tensors["model.layers.0.qkv.weight"] = {"dtype": "I8", "shape": [1], "data_offsets": [0, 1]}
            p = Path(tmp) / "qwen3vl_32b_minimax_h3_custom.safetensors"
            _write_dummy_safetensors(p, tensors=tensors)
            res = model_registry.inspect_text_encoder_header(p, gpu_cc=120)
            self.assertTrue(res["valid"])
            self.assertEqual(res["precision"], "int8")

    # ---- Defect #6: per-shot shift normalization & steps bound ----
    def test_d6_shot_shift_normalized_and_steps_validated(self):
        norm, errs = studio_app._normalize_shots_payload([
            {"prompt": "a", "seconds": 3.0, "shift": "6", "steps": 4},
            {"prompt": "b", "seconds": 3.0, "shift": "3/3", "steps": 2},
        ])
        self.assertEqual(errs, [])
        self.assertEqual(norm[0]["shift"], "6/3")
        self.assertEqual(norm[1]["shift"], "3/3")

        for bad_shot in ({"shift": "abc"}, {"shift": "0"}, {"shift": "-2/3"}, {"shift": "3/0"}, {"steps": 0}, {"steps": -1}):
            _, errs_bad = studio_app._normalize_shots_payload([
                {"prompt": "x", "seconds": 3.0, **bad_shot},
            ])
            self.assertTrue(any("shift" in e or "steps" in e for e in errs_bad), bad_shot)

    # ---- Defect #7: RAM budget clamp on unrelated saves ----
    def test_d7_ram_budget_clamped_on_unrelated_save(self):
        base_cfg = {
            "models_dir": r"C:\m", "gpu_device": 0,
            "vram_policy": "auto", "vram_budget_mode": "recommended", "vram_budget_custom_gb": 0.0,
            "ram_budget_mode": "custom", "ram_budget_custom_gb": 2.0,  # below the 4GB floor
            "comfyui_fallback": True, "mcp_lan_enabled": False, "mcp_lan_port": 17890,
            "mcp_lan_token": "tok", "text_quant": "auto",
        }
        saved: dict = {}

        def fake_save(cfg):
            saved.update(cfg)

        with patch.object(studio_app, "load_config", return_value=dict(base_cfg)), \
             patch.object(studio_app, "save_config", side_effect=fake_save), \
             patch.object(studio_app, "_invalidate_gpu_caches"), \
             patch.object(studio_app, "get_host_memory_info", return_value={"ram_total_gb": 64.0}), \
             patch.object(studio_app, "_build_mcp_status", return_value={"running": False}):
            res = studio_app.api_save_settings(studio_app.SettingsReq(user_ui_mode="pro"))
        self.assertTrue(res["ok"])
        self.assertEqual(saved["ram_budget_custom_gb"], 4.0)  # clamped into [4, max]
        self.assertEqual(saved["user_ui_mode"], "pro")

        with patch.object(studio_app, "load_config", return_value=dict(base_cfg)), \
             patch.object(studio_app, "save_config", side_effect=fake_save), \
             patch.object(studio_app, "get_host_memory_info", return_value={"ram_total_gb": 64.0}):
            with self.assertRaises(studio_app.HTTPException) as ctx:
                studio_app.api_save_settings(studio_app.SettingsReq(ram_budget_custom_gb=2.0))
            self.assertEqual(ctx.exception.status_code, 400)

    # ---- Defect #8: onSwitchGpuDevice rollback after onchange mutation ----
    def test_d8_gpu_switch_rollback_reverts_mutated_selects(self):
        _run_frontend_harness(r'''
() => {
  appStatus = { env: { active_gpu_device: 1, doctor: { gpu_device: 1, gpu_name: 'RTX A' } } };
  // onchange has ALREADY mutated the selects to the failed device before the handler runs
  document.getElementById('cfgGpuSel').value = '2';
  document.getElementById('mgrGpuSel').value = '2';
  apiJson = async () => { throw new Error('switch failed'); };
  return onSwitchGpuDevice('2').then(() => {
    assertTrue(document.getElementById('cfgGpuSel').value === '1', 'cfgGpuSel reverted to active device, got ' + document.getElementById('cfgGpuSel').value);
    assertTrue(document.getElementById('mgrGpuSel').value === '1', 'mgrGpuSel reverted to active device, got ' + document.getElementById('mgrGpuSel').value);
    console.log('JS-HARNESS-OK');
  });
}
''')

    # ---- Defect #9: standalone upscale preflight chips ----
    def test_d9_preflight_standalone_upscale_chips(self):
        _run_frontend_harness(r'''
() => {
  task = 'upscale';
  openPreflightModal({
    effective: {
      upscaler: 'relayvsr_x2_int8_convrot.safetensors', upscaler_family: 'relayvsr',
      scale: 2, gpu_device: 0, gpu_count: 1, gpu_limit: 0, vram_budget: '8gb',
    },
    vram_plan: { level: 'ok', summary: 'ok' },
    conflicts: [], has_errors: false, has_warnings: false,
  });
  const html = document.getElementById('pfSnap').innerHTML;
  assertTrue(html.includes('独立超分:'), 'standalone chip present: ' + html);
  assertTrue(html.includes('2×'), 'scale chip present: ' + html);
  assertTrue(!html.includes('底座:'), 'no DiT chip on standalone upscale');
  assertTrue(!html.includes('LoRA:'), 'no LoRA chip on standalone upscale');
  assertTrue(!html.includes('画布:'), 'no canvas chip on standalone upscale');
  assertTrue(!html.includes('(串联)'), 'no chained-upscaler chip on standalone upscale');

  // Generation tasks keep the full chip set (incl. the chained (串联) chip)
  task = 'video';
  openPreflightModal({
    effective: {
      checkpoint: 'minimax_h3_ref2va_int4.safetensors', lora: 'none', size: '1312x736', frames: 124,
      upscaler: 'relayvsr_x2_int8_convrot.safetensors', upscaler_family: 'relayvsr',
      gpu_device: 0, gpu_count: 1, gpu_limit: 0, use_window: false, vram_budget: '8gb',
    },
    vram_plan: { level: 'ok', summary: 'ok' },
    conflicts: [], has_errors: false, has_warnings: false,
  });
  const html2 = document.getElementById('pfSnap').innerHTML;
  assertTrue(html2.includes('底座:'), 'render chips keep DiT');
  assertTrue(html2.includes('(串联)'), 'render chips keep chained upscaler');
  console.log('JS-HARNESS-OK');
}
''')


if __name__ == "__main__":
    unittest.main()
