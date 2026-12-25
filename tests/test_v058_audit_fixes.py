# -*- coding: utf-8 -*-
"""Comprehensive regression tests for all 16 items in docs/AUDIT-v0.5.8.zh-CN.md."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio import app as studio_app
from studio.compilers.media_grid import probe_media_file
from studio.core import context as core_context
from studio.routes import canvas_routes
from studio.schemas import SettingsReq, VideoGenReq
from studio.services import auto_shutdown as sd_mod
from studio.services import generation_runner, media_gallery, model_env_ops
from studio.task_queue import BatchQueueController, TaskHistoryStore, outputs_url, public_task


def _ff_bin(name: str) -> str:
    from studio.core.hardware_doctor import find_tool

    return find_tool(name) or ""


def _make_synthetic_video(
    out_path: Path,
    *,
    video_sec: float,
    fps: int = 24,
    audio_secs: tuple[float, ...] = (),
    size: str = "160x96",
) -> None:
    ffmpeg = _ff_bin("ffmpeg")
    if not ffmpeg:
        raise unittest.SkipTest("ffmpeg not installed")
    cmd = [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", f"color=c=blue:s={size}:r={fps}:d={video_sec}",
    ]
    for idx, asec in enumerate(audio_secs):
        freq = 440 + idx * 220
        cmd.extend(["-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=44100:duration={asec}"])
    cmd.extend(["-map", "0:v:0"])
    for idx in range(len(audio_secs)):
        cmd.extend(["-map", f"{idx + 1}:a:0"])
    cmd.extend(["-c:v", "libx264", "-preset", "ultrafast", "-crf", "28", "-pix_fmt", "yuv420p"])
    if audio_secs:
        cmd.extend(["-c:a", "aac", "-b:a", "64k"])
    cmd.append(str(out_path))
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg synthetic gen failed: {proc.stderr}")


def _ffprobe_streams(path: Path) -> dict:
    ffprobe = _ff_bin("ffprobe")
    proc = subprocess.run(
        [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        capture_output=True, text=True, timeout=30,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed: {proc.stderr}")
    return json.loads(proc.stdout or "{}")


class AuditV058BackendTests(unittest.TestCase):
    # ------------------------------------------------------------------
    # #01 (P0): Cold-start with default, custom, and reset tela_bin_dir
    # ------------------------------------------------------------------
    def test_01_cold_start_with_custom_tela_bin_dir(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            repo_copy = td_p / "repo"
            shutil.copytree(
                ROOT / "studio",
                repo_copy / "studio",
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )
            exe_name = "tela.exe" if os.name == "nt" else "tela"
            (repo_copy / "bin").mkdir(parents=True, exist_ok=True)
            # Stub in repo bin/ so default/reset resolution wins over any
            # machine-level TELA_BIN or ~/workspace build-scan discovery.
            (repo_copy / "bin" / exe_name).write_bytes(b"stub")
            custom_bin = td_p / "custom_tela"
            custom_bin.mkdir()
            custom_exe = custom_bin / exe_name
            custom_exe.write_bytes(b"stub")

            cfg_file = repo_copy / "studio_config.json"
            probe_code = "import json, studio.app as a; print(json.dumps({'exe': str(a.TELA_EXE), 'bin': str(a.TELA_BIN_DIR)}))"

            for label, tbd_val, expected_exe in (
                ("default", "", (repo_copy / "bin" / exe_name).resolve()),
                ("custom", str(custom_bin), custom_exe.resolve()),
                ("reset", "", (repo_copy / "bin" / exe_name).resolve()),
            ):
                cfg_file.write_text(json.dumps({"tela_bin_dir": tbd_val}), encoding="utf-8")
                env = dict(os.environ)
                env["PYTHONPATH"] = str(repo_copy)
                # TELA_BIN env overrides config-driven defaults; drop it so the
                # copied-repo cold start resolves from its own bin/ layout.
                env.pop("TELA_BIN", None)
                env.pop("TELA_EXE", None)
                env.pop("TELA_ROOT", None)
                proc = subprocess.run(
                    [sys.executable, "-B", "-c", probe_code],
                    cwd=str(repo_copy),
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                self.assertEqual(proc.returncode, 0, f"{label} startup failed: {proc.stderr}")
                info = json.loads(proc.stdout.strip().splitlines()[-1])
                self.assertEqual(Path(info["exe"]).resolve(), expected_exe, f"{label} mismatch: {info}")

    # ------------------------------------------------------------------
    # #09 (P2): Transactional settings save (no partial runtime mutation)
    # ------------------------------------------------------------------
    def test_09_save_settings_atomic_on_validation_and_write_error(self) -> None:
        orig_exe = core_context.TELA_EXE
        orig_tbd = getattr(core_context, "TELA_BIN_DIR", core_context.BIN_DIR)
        with tempfile.TemporaryDirectory() as td:
            custom_bin = Path(td) / "new_tela"
            custom_bin.mkdir()
            exe_name = "tela.exe" if os.name == "nt" else "tela"
            (custom_bin / exe_name).write_bytes(b"dummy")
            disk_cfg = {"tela_bin_dir": "", "vram_policy": "auto", "models_dir": ""}
            writes: list[dict] = []

            def fake_save(cfg: dict) -> None:
                writes.append(dict(cfg))

            with (
                patch.object(studio_app, "load_config", return_value=dict(disk_cfg)),
                patch.object(studio_app, "save_config", side_effect=fake_save),
                patch.object(studio_app, "_invalidate_gpu_caches"),
            ):
                # Invalid vram_policy combined with valid tela_bin_dir -> 400, no disk write, no runtime switch
                with self.assertRaises(HTTPException) as ctx_err:
                    model_env_ops.save_settings_service(
                        SettingsReq(tela_bin_dir=str(custom_bin), vram_policy="bogus_policy")
                    )
                self.assertEqual(ctx_err.exception.status_code, 400)
                self.assertEqual(writes, [])
                self.assertEqual(core_context.TELA_EXE, orig_exe)
                self.assertEqual(getattr(core_context, "TELA_BIN_DIR", None), orig_tbd)

            # save_config raises OSError -> HTTP 500, no runtime switch either
            with (
                patch.object(studio_app, "load_config", return_value=dict(disk_cfg)),
                patch.object(studio_app, "save_config", side_effect=OSError("disk full")),
                patch.object(studio_app, "_invalidate_gpu_caches"),
            ):
                with self.assertRaises(HTTPException) as ctx_err:
                    model_env_ops.save_settings_service(SettingsReq(tela_bin_dir=str(custom_bin)))
                self.assertEqual(ctx_err.exception.status_code, 500)
                self.assertIsInstance(ctx_err.exception.__cause__, OSError)
                self.assertIn("保存配置文件失败", str(ctx_err.exception.detail))
                self.assertEqual(core_context.TELA_EXE, orig_exe)
                self.assertEqual(getattr(core_context, "TELA_BIN_DIR", None), orig_tbd)

    # ------------------------------------------------------------------
    # #02 (P1) & #13 (P2): Real FFmpeg audio capping & forced keyframes
    # ------------------------------------------------------------------
    def test_02_and_13_real_ffmpeg_relayvsr_chunking_audio_and_keyframes(self) -> None:
        if not _ff_bin("ffmpeg") or not _ff_bin("ffprobe"):
            self.skipTest("ffmpeg/ffprobe required")

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)

            class CopyTasks:
                def __init__(self) -> None:
                    self.logs: list[str] = []
                    self.cmds: list[list[str]] = []
                    self.seg_frames: list[int] = []

                def log(self, msg: str) -> None:
                    self.logs.append(msg)

                def run_cmd(self, cmd, **kwargs) -> int:
                    self.cmds.append(list(cmd))
                    src = Path(cmd[cmd.index("-i") + 1])
                    dst = Path(cmd[cmd.index("-o") + 1])
                    info = _ffprobe_streams(src)
                    v = next(s for s in info["streams"] if s["codec_type"] == "video")
                    self.seg_frames.append(int(v.get("nb_frames") or 0))
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dst)
                    return 0

            # #02: short audio (4s) vs 18s@24fps video; long audio (25s); no audio; dual audio (4s + 24s)
            cases = [
                ("short_audio", 18.0, (4.0,), 4.0),
                ("long_audio", 18.0, (25.0,), 18.0),
                ("no_audio", 18.0, (), None),
                ("dual_audio", 18.0, (4.0, 24.0), 18.0),
            ]
            for name, vsec, asecs, max_aud_expected in cases:
                in_p = root / f"{name}.mp4"
                out_p = root / f"{name}_out.mp4"
                _make_synthetic_video(in_p, video_sec=vsec, fps=24, audio_secs=asecs)
                tasks = CopyTasks()
                cmd = ["tela.exe", "upscale", "-i", str(in_p), "--upscaler", "relayvsr:2", "-o", str(out_p)]
                with (
                    patch.object(studio_app, "find_tool", side_effect=_ff_bin),
                    patch.object(studio_app, "probe_media_file", side_effect=probe_media_file),
                    patch("studio.services.generation_runner._safe_tela_io_dir", return_value=root),
                ):
                    rc = generation_runner._run_tela_cmd_with_relayvsr_chunking(
                        cmd,
                        tasks=tasks,
                        runtime_env={},
                        tela_caps={"relayvsr_streaming": False},
                        chunk_mode="custom",
                        chunk_sec_override=5.0,
                        overlap_frames=0,
                    )
                self.assertEqual(rc, 0, f"{name} failed: {tasks.logs}")
                info = _ffprobe_streams(out_p)
                v_st = next(s for s in info["streams"] if s["codec_type"] == "video")
                a_sts = [s for s in info["streams"] if s["codec_type"] == "audio"]
                self.assertEqual(int(v_st["nb_frames"]), 432, f"{name} video frames truncated: {v_st}")
                self.assertAlmostEqual(float(v_st["duration"]), 18.0, delta=0.25, msg=name)
                self.assertEqual(len(a_sts), len(asecs), f"{name} audio stream count mismatch")
                if max_aud_expected is not None:
                    a_durs = [float(a["duration"]) for a in a_sts]
                    if name == "short_audio":
                        self.assertAlmostEqual(a_durs[0], 4.0, delta=0.25)
                    elif name == "long_audio":
                        self.assertLessEqual(a_durs[0], 18.3)
                    elif name == "dual_audio":
                        self.assertAlmostEqual(a_durs[0], 4.0, delta=0.25)
                        self.assertLessEqual(a_durs[1], 18.3)

            # #13: 8s & 16s solid-color 24fps, 5s chunk, 0 overlap -> exact cuts (120+72, 120+120+120+24)
            for sec, expected_segs in ((8.0, [120, 72]), (16.0, [120, 120, 120, 24])):
                in_p = root / f"solid_{int(sec)}s.mp4"
                out_p = root / f"solid_{int(sec)}s_out.mp4"
                _make_synthetic_video(in_p, video_sec=sec, fps=24)
                tasks = CopyTasks()
                cmd = ["tela.exe", "upscale", "-i", str(in_p), "--upscaler", "relayvsr:2", "-o", str(out_p)]
                with (
                    patch.object(studio_app, "find_tool", side_effect=_ff_bin),
                    patch.object(studio_app, "probe_media_file", side_effect=probe_media_file),
                    patch("studio.services.generation_runner._safe_tela_io_dir", return_value=root),
                ):
                    rc = generation_runner._run_tela_cmd_with_relayvsr_chunking(
                        cmd,
                        tasks=tasks,
                        runtime_env={},
                        tela_caps={"relayvsr_streaming": False},
                        chunk_mode="custom",
                        chunk_sec_override=5.0,
                        overlap_frames=0,
                    )
                self.assertEqual(rc, 0, tasks.logs)
                self.assertEqual(tasks.seg_frames, expected_segs, f"{sec}s segment frames mismatch: {tasks.seg_frames}")
                out_info = _ffprobe_streams(out_p)
                out_v = next(s for s in out_info["streams"] if s["codec_type"] == "video")
                self.assertEqual(int(out_v["nb_frames"]), sum(expected_segs))

            # #13: non-zero overlap (4 frames) on 12s@24fps -> 288 total frames preserved
            in_ov = root / "ov_12s.mp4"
            out_ov = root / "ov_12s_out.mp4"
            _make_synthetic_video(in_ov, video_sec=12.0, fps=24)
            tasks_ov = CopyTasks()
            cmd_ov = ["tela.exe", "upscale", "-i", str(in_ov), "--upscaler", "relayvsr:2", "-o", str(out_ov)]
            with (
                patch.object(studio_app, "find_tool", side_effect=_ff_bin),
                patch.object(studio_app, "probe_media_file", side_effect=probe_media_file),
                patch("studio.services.generation_runner._safe_tela_io_dir", return_value=root),
            ):
                rc_ov = generation_runner._run_tela_cmd_with_relayvsr_chunking(
                    cmd_ov,
                    tasks=tasks_ov,
                    runtime_env={},
                    tela_caps={"relayvsr_streaming": False},
                    chunk_mode="custom",
                    chunk_sec_override=5.0,
                    overlap_frames=4,
                )
            self.assertEqual(rc_ov, 0, tasks_ov.logs)
            self.assertEqual(tasks_ov.seg_frames, [120, 124, 52])
            out_ov_info = _ffprobe_streams(out_ov)
            out_ov_v = next(s for s in out_ov_info["streams"] if s["codec_type"] == "video")
            self.assertEqual(int(out_ov_v["nb_frames"]), 288)

            # #13: custom split failure aborts instead of silent single-pass fallback
            bad_p = root / "bad_split.mp4"
            bad_out = root / "bad_split_out.mp4"
            bad_p.write_bytes(b"not-a-real-video")
            tasks_bad = CopyTasks()
            cmd_bad = ["tela.exe", "upscale", "-i", str(bad_p), "--upscaler", "relayvsr:2", "-o", str(bad_out)]
            with (
                patch.object(studio_app, "find_tool", side_effect=_ff_bin),
                patch.object(studio_app, "probe_media_file", return_value={"duration": 18.0, "video_duration": 18.0, "fps": 24.0, "nb_frames": 432}),
                patch("studio.services.generation_runner._safe_tela_io_dir", return_value=root),
            ):
                rc_bad = generation_runner._run_tela_cmd_with_relayvsr_chunking(
                    cmd_bad,
                    tasks=tasks_bad,
                    runtime_env={},
                    tela_caps={"relayvsr_streaming": False},
                    chunk_mode="custom",
                    chunk_sec_override=5.0,
                    overlap_frames=0,
                )
            self.assertEqual(rc_bad, 1)
            self.assertEqual(tasks_bad.cmds, [])
            self.assertTrue(any("已中止以避免静默退回整段执行" in line for line in tasks_bad.logs))

    # ------------------------------------------------------------------
    # #03 (P1): Stage-1 preservation on OSError, missing/empty out, collision
    # ------------------------------------------------------------------
    def test_03_stage1_preservation_oserror_missing_empty_and_collision(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            out_dir = root / "outputs"
            out_dir.mkdir()
            out_path = out_dir / "clip.mp4"
            existing_saved = out_dir / "clip_stage1_saved.mp4"
            existing_saved.write_bytes(b"OLD-PRECIOUS")

            for mode in ("oserror", "missing_out", "empty_out"):
                stage2_tmp = root / f"stage2_{mode}.mp4"
                stage2_tmp.with_suffix(".meta.json").write_text('{"s":1}', encoding="utf-8")
                stage2_tmp.with_suffix(".json").write_text('{"sidecar":1}', encoding="utf-8")
                logs: list[str] = []

                class FakeTasks:
                    def log(self, m: str) -> None:
                        logs.append(m)

                    def run_cmd(self, cmd, **kw):
                        if cmd == ["stage1"]:
                            stage2_tmp.write_bytes(f"STAGE1-{mode}".encode())
                            return 0
                        if mode == "oserror":
                            raise OSError("simulated stage2 crash")
                        if mode == "empty_out":
                            out_path.write_bytes(b"")
                        return 0

                plan = {"cmd": ["stage1"], "post_upscale_cmd": ["stage2"], "stage2_tmp_path": str(stage2_tmp)}
                with (
                    patch.object(studio_app, "TASKS", FakeTasks()),
                    patch("studio.services.generation_runner._enforce_worker_integrity"),
                ):
                    if mode == "oserror":
                        with self.assertRaises(OSError):
                            generation_runner._execute_planned_tela_cmds(plan, {}, out_path, out_path, False)
                    else:
                        rc = generation_runner._execute_planned_tela_cmds(plan, {}, out_path, out_path, False)
                        self.assertNotEqual(rc, 0, f"{mode} must not return 0")
                out_path.unlink(missing_ok=True)
                preserved = Path(plan["_preserved_stage1_path"])
                self.assertTrue(preserved.is_file(), f"{mode} missing preserved artifact")
                self.assertNotEqual(preserved, existing_saved)
                self.assertEqual(existing_saved.read_bytes(), b"OLD-PRECIOUS")
                self.assertEqual(preserved.read_bytes(), f"STAGE1-{mode}".encode())
                self.assertTrue(preserved.with_suffix(".meta.json").is_file())
                self.assertTrue(preserved.with_suffix(".json").is_file())
                self.assertFalse(stage2_tmp.exists())

            # History persistence & sanitization for preserved_stage1_path
            hist = TaskHistoryStore(root / "hist.json")
            saved_p = out_dir / "clip_stage1_saved_1.mp4"
            with patch.object(studio_app, "OUTPUT_DIR", out_dir):
                with self.assertRaises(RuntimeError) as ctx_exc:
                    generation_runner._attach_preserved_stage1_and_raise(
                        "video",
                        {"_preserved_stage1_path": str(saved_p)},
                        VideoGenReq(prompt="hello"),
                        {"checkpoint": "c", "lora": "l", "size": "1280x736"},
                        42,
                        42,
                        "hello",
                        "视频生成失败：boom",
                    )
            ps1_attr = getattr(ctx_exc.exception, "preserved_stage1")
            self.assertEqual(ps1_attr["name"], saved_p.name)
            tm = studio_app.TaskManager()
            with patch.object(studio_app, "OUTPUT_DIR", out_dir):
                def _fail_worker():
                    raise ctx_exc.exception
                ctrl = BatchQueueController(hist, tm.run_queued_render)
                ctrl.enqueue_render("video", "s1 test", _fail_worker)
                self.assertTrue(ctrl.wait_idle(timeout=5.0))
            rec = hist.list_items()[0]
            self.assertEqual(rec["preserved_stage1_path"], str(saved_p))
            self.assertEqual(rec["preserved_stage1_name"], saved_p.name)
            sanitized = public_task(rec, include_params=False, sanitize_paths=True)
            self.assertNotIn("preserved_stage1_path", sanitized)
            self.assertEqual(sanitized["preserved_stage1_name"], saved_p.name)

    # ------------------------------------------------------------------
    # #04 (P1): Auto-shutdown cancel failure truthfulness & retry
    # ------------------------------------------------------------------
    def test_04_auto_shutdown_cancel_failure_and_retry(self) -> None:
        allow_cancel = [False]
        logs: list[str] = []
        ctrl = sd_mod.AutoShutdownController(
            enabled=True,
            delay_sec=180,
            on_change=None,
            on_log=logs.append,
            exec_shutdown=lambda sec: (True, ""),
            exec_cancel=lambda: (True, "") if allow_cancel[0] else (False, "Access denied"),
            now_fn=lambda: 1000.0,
            platform_name="nt",
        )
        ctrl.on_task_finished(
            {"id": "1", "status": "done", "title": "done"},
            {"active": None, "pending_count": 0, "paused": False, "system_busy": False},
        )
        self.assertTrue(ctrl.snapshot()["countdown_active"])

        client = TestClient(studio_app.app)
        with patch.object(studio_app, "AUTO_SHUTDOWN", ctrl):
            # Disarming switch disables future auto-shutdown, keeps countdown_active=True
            r_arm = client.post("/api/queue/auto-shutdown", json={"enabled": False, "delay_sec": 180}).json()
            self.assertFalse(r_arm["ok"])
            self.assertFalse(r_arm["auto_shutdown"]["enabled"])
            self.assertTrue(r_arm["auto_shutdown"]["countdown_active"])
            self.assertTrue(r_arm["auto_shutdown"]["cancel_failed"])
            self.assertIn("Access denied", r_arm["error"])

            # Cancel endpoint also returns ok=False and keeps countdown_active=True
            r_can = client.post("/api/queue/auto-shutdown/cancel", json={"disable": True}).json()
            self.assertFalse(r_can["ok"])
            self.assertTrue(r_can["auto_shutdown"]["countdown_active"])
            self.assertTrue(r_can["auto_shutdown"]["cancel_failed"])

            # Enqueue auto-cancel logs warning, never success
            ctrl.on_queue_enqueue()
            self.assertTrue(ctrl.snapshot()["countdown_active"])
            self.assertTrue(any("失败" in m for m in logs))
            self.assertFalse(any("已自动取消定时关机" in m for m in logs))

            # Retry once OS allows cancel -> clears countdown cleanly
            allow_cancel[0] = True
            r_ok = client.post("/api/queue/auto-shutdown/cancel", json={"disable": True}).json()
            self.assertTrue(r_ok["ok"])
            self.assertFalse(r_ok["auto_shutdown"]["countdown_active"])
            self.assertFalse(r_ok["auto_shutdown"]["cancel_failed"])

    # ------------------------------------------------------------------
    # #05 (P1): History write failure must not stall batch queue
    # ------------------------------------------------------------------
    def test_05_queue_continues_when_history_save_fails(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            hist = TaskHistoryStore(Path(td) / "hist.json", max_items=20)
            ran: list[str] = []
            snaps: list[dict] = []

            def run_item(it: dict) -> dict:
                ran.append(it["title"])
                return {"status": "done", "result": {"url": f"/outputs/videos/{it['title']}.mp4"}}

            ctrl = BatchQueueController(hist, run_item, on_queue_change=snaps.append)
            ctrl.set_paused(True)
            ctrl.enqueue_render("video", "A", lambda: None)
            ctrl.enqueue_render("video", "B", lambda: None)

            fail_save = [True]
            orig_save = hist._save_locked

            def flaky_save() -> None:
                if fail_save[0]:
                    raise OSError("history disk locked")
                orig_save()

            with patch.object(hist, "_save_locked", side_effect=flaky_save):
                ctrl.set_paused(False)
                self.assertTrue(ctrl.wait_idle(timeout=5.0))
                ctrl.enqueue_render("video", "C", lambda: None)
                self.assertTrue(ctrl.wait_idle(timeout=5.0))

            self.assertEqual(ran, ["A", "B", "C"])
            self.assertIsNone(ctrl.snapshot()["active"])
            self.assertTrue(hist.dirty)
            self.assertTrue(any("history disk locked" in str(s.get("history_save_error") or "") for s in snaps))
            self.assertEqual([x["title"] for x in hist.list_items()], ["C", "B", "A"])

            # Recovery flush persists all 3 records without re-running A
            fail_save[0] = False
            ok, err = ctrl.retry_history_flush()
            self.assertTrue(ok, err)
            self.assertFalse(hist.dirty)
            self.assertEqual(ctrl.snapshot()["history_save_error"], "")
            reloaded = TaskHistoryStore(Path(td) / "hist.json")
            self.assertEqual([x["title"] for x in reloaded.list_items()], ["C", "B", "A"])

    # ------------------------------------------------------------------
    # #10 (P2): Increment / Same / Random batch seed rerun fidelity
    # ------------------------------------------------------------------
    def test_10_batch_seed_modes_and_rerun_history_task(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            hist = TaskHistoryStore(Path(td) / "hist.json", max_items=50)
            captured_seeds: list[int] = []

            def fake_worker(req, cfg, doc, orig_seed):
                captured_seeds.append(int(req.seed))
                return {"url": f"/outputs/videos/s_{req.seed}.mp4", "path": str(Path(td) / f"s_{req.seed}.mp4")}

            ctrl = BatchQueueController(hist, lambda it: {"status": "done", "result": it["_fn"](*it["_args"])})
            dummy_cfg = {"models_dir": td}
            dummy_doc = {"tela_exists": True}
            fake_spec = generation_runner.GenerationTaskSpec(
                kind="video",
                request_model=VideoGenReq,
                compiler=lambda *a, **k: {},
                worker=fake_worker,
                output_folder="videos",
            )
            with (
                patch.object(studio_app, "QUEUE_CTRL", ctrl),
                patch.object(studio_app, "TASK_HISTORY", hist),
                patch.object(studio_app, "load_config", return_value=dummy_cfg),
                patch.object(studio_app, "enforce_task_integrity_or_raise"),
                patch.object(studio_app, "_get_doc_for_enqueue", return_value=dummy_doc),
                patch.dict(generation_runner.TASK_REGISTRY, {"video": fake_spec}),
                patch.object(generation_runner, "app_attr", side_effect=lambda name, default=None: {
                    "QUEUE_CTRL": ctrl,
                    "load_config": lambda: dummy_cfg,
                    "enforce_task_integrity_or_raise": lambda *a, **k: None,
                    "_get_doc_for_enqueue": lambda c: dummy_doc,
                    "_worker_gen_video": fake_worker,
                    "_preview_render_plan": lambda *a, **k: {"readiness": {"ready": True, "reasons": []}, "effective": {}},
                    "AUTO_SHUTDOWN": None,
                }.get(name, default)),
            ):
                # Increment: 100, 101, 102
                res_inc = generation_runner._enqueue_render_batch(
                    "video",
                    VideoGenReq(prompt="inc", seed=100, batch_count=3, batch_seed_mode="increment"),
                    dummy_cfg,
                    dummy_doc,
                    source="mcp",
                )
                self.assertTrue(ctrl.wait_idle(timeout=5.0))
                self.assertEqual([t["params"]["seed"] for t in res_inc["tasks"]], [100, 101, 102])
                self.assertEqual([t["batch_base_seed"] for t in res_inc["tasks"]], [100, 100, 100])
                third_id = res_inc["tasks"][2]["id"]
                rerun_inc = generation_runner.rerun_history_task(third_id)
                self.assertTrue(ctrl.wait_idle(timeout=5.0))
                self.assertEqual(rerun_inc["tasks"][0]["seed"], 102)
                self.assertEqual(rerun_inc["tasks"][0]["params"]["seed"], 102)

                # Same: 200, 200, 200
                res_same = generation_runner._enqueue_render_batch(
                    "video",
                    VideoGenReq(prompt="same", seed=200, batch_count=3, batch_seed_mode="same"),
                    dummy_cfg,
                    dummy_doc,
                    source="mcp",
                )
                self.assertTrue(ctrl.wait_idle(timeout=5.0))
                self.assertEqual([t["params"]["seed"] for t in res_same["tasks"]], [200, 200, 200])

                # Random: preserves -1 in params.seed
                res_rnd = generation_runner._enqueue_render_batch(
                    "video",
                    VideoGenReq(prompt="rnd", seed=-1, batch_count=3, batch_seed_mode="random"),
                    dummy_cfg,
                    dummy_doc,
                    source="mcp",
                )
                self.assertTrue(ctrl.wait_idle(timeout=5.0))
                self.assertEqual([t["params"]["seed"] for t in res_rnd["tasks"]], [-1, -1, -1])

    # ------------------------------------------------------------------
    # #11 (P2): Filenames & parent directories containing '#' and Chinese
    # ------------------------------------------------------------------
    def test_11_hash_spaces_unicode_in_urls_and_canvas_export(self) -> None:
        with tempfile.TemporaryDirectory(prefix="tela #dir ") as td:
            root = Path(td)
            out_dir = root / "outputs"
            vid_dir = out_dir / "videos" / "子目录 #1"
            up_dir = out_dir / "uploads"
            dest_dir = root / "exports"
            vid_dir.mkdir(parents=True)
            up_dir.mkdir(parents=True)
            dest_dir.mkdir(parents=True)

            clip = vid_dir / "测试 #1.mp4"
            clip.write_bytes(b"HASHMP4")
            ref_png = up_dir / "图 #2.png"
            ref_png.write_bytes(b"HASHPNG")

            encoded_url = outputs_url(clip, out_dir)
            self.assertIn("%23", encoded_url)
            self.assertIn("%20", encoded_url)
            self.assertNotIn("#", encoded_url)

            # Verify local absolute path, encoded URL, and traversal blocking
            with (
                patch.object(studio_app, "OUTPUT_DIR", out_dir),
                patch.object(studio_app, "UPLOAD_DIR", up_dir),
                patch.object(studio_app, "ROOT_DIR", root),
            ):
                resolved_abs = canvas_routes._resolve_allowed_file(str(clip))
                self.assertEqual(resolved_abs, clip.resolve())
                resolved_url = canvas_routes._resolve_allowed_file(encoded_url)
                self.assertEqual(resolved_url, clip.resolve())
                resolved_rel = canvas_routes._resolve_allowed_file("", kind="video", rel="子目录 #1/测试 #1.mp4")
                self.assertEqual(resolved_rel, clip.resolve())
                with self.assertRaises(HTTPException) as ctx_block:
                    canvas_routes._resolve_allowed_file("/outputs/videos/../../studio_config.json")
                self.assertEqual(ctx_block.exception.status_code, 403)

                # Gallery URL encoding for upscale source_url too
                from fastapi.staticfiles import StaticFiles
                from fastapi import FastAPI
                mini_app = FastAPI()
                mini_app.mount("/outputs", StaticFiles(directory=str(out_dir)), name="outputs")
                mini_app.include_router(canvas_routes.router)
                client = TestClient(mini_app)

                self.assertEqual(client.get(encoded_url).status_code, 200)
                r_single = client.post(
                    "/canvas/export-assets",
                    json={
                        "files": [{"kind": "video", "rel": "", "name": clip.name, "path": str(clip)}],
                        "destination": str(dest_dir / "single.mp4"),
                        "destination_type": "file",
                    },
                )
                self.assertEqual(r_single.status_code, 200, r_single.text)
                self.assertEqual((dest_dir / "single.mp4").read_bytes(), b"HASHMP4")

                r_batch = client.post(
                    "/canvas/export-assets",
                    json={
                        "files": [
                            {"kind": "video", "rel": "", "name": clip.name, "path": encoded_url},
                            {"kind": "image", "rel": "", "name": ref_png.name, "path": str(ref_png)},
                        ],
                        "destination": str(dest_dir),
                        "destination_type": "folder",
                    },
                )
                self.assertEqual(r_batch.status_code, 200, r_batch.text)
                self.assertEqual(r_batch.json()["count"], 2)

    # ------------------------------------------------------------------
    # Review R1 (P1): Worker exit race & abnormal exception recovery
    # ------------------------------------------------------------------
    def test_r1_queue_worker_exit_race_and_exception_recovery(self) -> None:
        import inspect

        gate = threading.Event()
        release = threading.Event()
        b_started = threading.Event()
        c_started = threading.Event()
        release_bc = threading.Event()
        run_order: list[str] = []

        src, start_line = inspect.getsourcelines(BatchQueueController._pump_loop)
        finally_line = start_line + next(i for i, s in enumerate(src) if s.strip() == "finally:") + 1

        def trace_fn(frame, event, arg):
            if (
                event == "line"
                and frame.f_code is BatchQueueController._pump_loop.__code__
                and frame.f_lineno == finally_line
                and not gate.is_set()
            ):
                gate.set()
                release.wait(3.0)
            return trace_fn

        def render_task(name: str) -> dict:
            run_order.append(name)
            if name == "B":
                b_started.set()
                release_bc.wait(4.0)
            elif name == "C":
                c_started.set()
                release_bc.wait(4.0)
            return {"url": f"/outputs/videos/{name}.mp4"}

        with tempfile.TemporaryDirectory() as td:
            tm = studio_app.TaskManager()
            hist = TaskHistoryStore(Path(td) / "hist.json")
            ctrl = BatchQueueController(hist, tm.run_queued_render)
            with patch.object(studio_app, "DEBUG_LOG_FILE", Path(td) / "debug.txt"):
                threading.settrace(trace_fn)
                try:
                    ctrl.enqueue_render("video", "A", lambda: render_task("A"))
                    t_a = ctrl._worker_thread
                    self.assertTrue(gate.wait(2.0), "worker A did not pause at finally")

                    ctrl.enqueue_render("video", "B", lambda: render_task("B"))
                    t_b = ctrl._worker_thread
                    self.assertTrue(b_started.wait(2.0), "worker B did not start")
                    self.assertEqual(ctrl.snapshot()["active"]["title"], "B")

                    # Release worker A's finally while B is blocked running
                    release.set()
                    t_a.join(timeout=2.0)

                    self.assertEqual(ctrl.snapshot()["active"]["title"], "B")
                    self.assertTrue(ctrl._worker_running)
                    self.assertFalse(ctrl.wait_idle(timeout=0.05))
                    self.assertTrue(t_b.is_alive())

                    # Enqueue C -> must NOT run until B finishes
                    ctrl.enqueue_render("video", "C", lambda: render_task("C"))
                    self.assertFalse(c_started.wait(0.25), "C started concurrently while B was still active")

                    release_bc.set()
                    self.assertTrue(ctrl.wait_idle(timeout=4.0))
                finally:
                    release.set()
                    release_bc.set()
                    threading.settrace(None)
            self.assertEqual(run_order, ["A", "B", "C"])

        # Abnormal exit (BaseException) in worker must clean up and restart pending item
        with tempfile.TemporaryDirectory() as td:
            hist2 = TaskHistoryStore(Path(td) / "hist2.json")
            calls2: list[str] = []
            boom_once = [True]

            def flaky_notify(snap: dict) -> None:
                if boom_once[0] and snap.get("active", {}) and snap["active"].get("title") == "X":
                    boom_once[0] = False
                    raise KeyboardInterrupt("simulated fatal worker interrupt")

            def run_item2(it: dict) -> dict:
                calls2.append(it["title"])
                return {"status": "done", "result": {}}

            ctrl2 = BatchQueueController(hist2, run_item2, on_queue_change=flaky_notify)
            suppressed: list[str] = []
            orig_excepthook = threading.excepthook

            def _quiet_hook(args) -> None:
                if args.exc_type is KeyboardInterrupt and "simulated fatal worker interrupt" in str(args.exc_value):
                    suppressed.append(str(args.exc_value))
                    return
                orig_excepthook(args)

            threading.excepthook = _quiet_hook
            try:
                ctrl2.set_paused(True)
                ctrl2.enqueue_render("video", "X", lambda: None)
                ctrl2.enqueue_render("video", "Y", lambda: None)
                ctrl2.set_paused(False)
                self.assertTrue(ctrl2.wait_idle(timeout=4.0))
            finally:
                threading.excepthook = orig_excepthook
            self.assertEqual(len(suppressed), 1)
            self.assertEqual(calls2, ["Y"])
            self.assertIsNone(ctrl2.snapshot()["active"])

    # ------------------------------------------------------------------
    # Review R3 (P1): Corrupt or truncated Stage-2 output preserves Stage-1
    # ------------------------------------------------------------------
    def test_r3_stage2_corrupt_and_truncated_output_preserves_stage1(self) -> None:
        if not _ff_bin("ffmpeg") or not _ff_bin("ffprobe"):
            self.skipTest("ffmpeg/ffprobe required")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src_18s = root / "src18.mp4"
            _make_synthetic_video(src_18s, video_sec=18.0, fps=24)
            short_2s = root / "short2.mp4"
            _make_synthetic_video(short_2s, video_sec=2.0, fps=24)

            for case in ("corrupt", "truncated", "valid"):
                stage2_tmp = root / f"{case}_stage2_tmp.mp4"
                out_path = root / f"{case}_out.mp4"
                logs: list[str] = []

                class FakeTasks:
                    def log(self, m: str) -> None:
                        logs.append(m)

                    def run_cmd(self, cmd, **kw):
                        if cmd == ["stage1"]:
                            shutil.copyfile(src_18s, stage2_tmp)
                            return 0
                        if case == "corrupt":
                            out_path.write_bytes(b"incomplete")
                        elif case == "truncated":
                            shutil.copyfile(short_2s, out_path)
                        else:
                            shutil.copyfile(src_18s, out_path)
                        return 0

                plan = {"cmd": ["stage1"], "post_upscale_cmd": ["stage2"], "stage2_tmp_path": str(stage2_tmp)}
                with (
                    patch.object(studio_app, "TASKS", FakeTasks()),
                    patch("studio.services.generation_runner._enforce_worker_integrity"),
                ):
                    rc = generation_runner._execute_planned_tela_cmds(plan, {}, out_path, out_path, False)

                if case in ("corrupt", "truncated"):
                    self.assertNotEqual(rc, 0, f"{case} output must fail verification; logs={logs}")
                    self.assertFalse(out_path.exists(), f"{case} invalid output should be removed")
                    preserved = Path(plan.get("_preserved_stage1_path") or "")
                    self.assertTrue(preserved.is_file(), f"{case} must preserve stage1; logs={logs}")
                    self.assertEqual(preserved.stat().st_size, src_18s.stat().st_size)
                    self.assertTrue(any("阶段 2 成片落盘校验失败" in m for m in logs))
                else:
                    self.assertEqual(rc, 0, f"valid output should succeed; logs={logs}")
                    self.assertTrue(out_path.is_file())
                    self.assertFalse(stage2_tmp.exists())
                    self.assertNotIn("_preserved_stage1_path", plan)

    # ------------------------------------------------------------------
    # Review R4 (P2): Auto-shutdown separates schedule error from toggle op
    # ------------------------------------------------------------------
    def test_r4_auto_shutdown_separates_schedule_error_from_toggle_result(self) -> None:
        ctrl = sd_mod.AutoShutdownController(
            enabled=True,
            delay_sec=180,
            on_change=None,
            on_log=None,
            exec_shutdown=lambda sec: (False, "shutdown denied"),
            exec_cancel=lambda: (True, ""),
            now_fn=lambda: 1000.0,
            platform_name="nt",
        )
        ctrl.on_task_finished(
            {"id": "1", "status": "done", "title": "done"},
            {"active": None, "pending_count": 0, "paused": False, "system_busy": False},
        )
        snap0 = ctrl.snapshot()
        self.assertFalse(snap0["countdown_active"])
        self.assertFalse(snap0["cancel_failed"])
        self.assertEqual(snap0["schedule_error"], "shutdown denied")

        client = TestClient(studio_app.app)
        with patch.object(studio_app, "AUTO_SHUTDOWN", ctrl):
            r_off = client.post("/api/queue/auto-shutdown", json={"enabled": False, "delay_sec": 180}).json()
            self.assertTrue(r_off["ok"], r_off)
            self.assertEqual(r_off["error"], "")
            self.assertFalse(r_off["auto_shutdown"]["enabled"])
            self.assertFalse(r_off["auto_shutdown"]["cancel_failed"])
            self.assertEqual(r_off["auto_shutdown"]["schedule_error"], "shutdown denied")

            r_on = client.post("/api/queue/auto-shutdown", json={"enabled": True, "delay_sec": 180}).json()
            self.assertTrue(r_on["ok"], r_on)
            self.assertEqual(r_on["error"], "")
            self.assertTrue(r_on["auto_shutdown"]["enabled"])
            self.assertFalse(r_on["auto_shutdown"]["cancel_failed"])

    # ------------------------------------------------------------------
    # Review R5 (P2): Env models persisted last and rolled back on failure
    # ------------------------------------------------------------------
    def test_r5_save_settings_reorders_env_models_and_rolls_back(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            old_dir = root / "old_models"
            new_dir = root / "new_models"
            old_dir.mkdir()
            new_dir.mkdir()
            cfg_state = {"models_dir": str(old_dir), "tela_bin_dir": ""}
            fake_bin = root / "bin"
            fake_bin.mkdir()
            (fake_bin / ("tela.exe" if os.name == "nt" else "tela")).write_bytes(b"bin")
            applied_tbd: list[str] = []
            env_calls: list[str] = []

            def fake_persist(val: str) -> None:
                env_calls.append(val)
                os.environ["TELA_MODELS"] = val

            def fake_apply_tbd(val: str) -> None:
                applied_tbd.append(val)
                if val == str(fake_bin):
                    raise RuntimeError("tela switch failed")

            with (
                patch.dict(os.environ, {"TELA_MODELS": str(old_dir)}, clear=False),
                patch.object(studio_app, "load_config", side_effect=lambda: dict(cfg_state)),
                patch.object(studio_app, "save_config", side_effect=lambda c: cfg_state.update(c)),
                patch.object(studio_app, "set_persistent_env_models", side_effect=fake_persist),
                patch.object(studio_app, "apply_tela_bin_dir", side_effect=fake_apply_tbd),
            ):
                with self.assertRaises(RuntimeError):
                    model_env_ops.save_settings_service(
                        SettingsReq(models_dir=str(new_dir), tela_bin_dir=str(fake_bin))
                    )
                self.assertEqual(env_calls, [], "must not write TELA_MODELS before tela_bin_dir switch succeeds")
                self.assertEqual(os.environ.get("TELA_MODELS"), str(old_dir))
                self.assertEqual(cfg_state["models_dir"], str(old_dir))

            # If persist itself mutates env and raises: restore prior value when existed, and delete when unset
            def persist_then_fail(val: str) -> None:
                os.environ["TELA_MODELS"] = val
                raise RuntimeError("registry write error")

            with (
                patch.dict(os.environ, {"TELA_MODELS": str(old_dir)}, clear=False),
                patch.object(studio_app, "load_config", side_effect=lambda: dict(cfg_state)),
                patch.object(studio_app, "save_config", side_effect=lambda c: cfg_state.update(c)),
                patch.object(studio_app, "set_persistent_env_models", side_effect=persist_then_fail),
            ):
                with self.assertRaises(RuntimeError):
                    model_env_ops.save_settings_service(SettingsReq(models_dir=str(new_dir)))
                self.assertEqual(os.environ.get("TELA_MODELS"), str(old_dir))
                self.assertEqual(cfg_state["models_dir"], str(old_dir))

            with (
                patch.dict(os.environ, {}, clear=False),
                patch.object(studio_app, "load_config", side_effect=lambda: dict(cfg_state)),
                patch.object(studio_app, "save_config", side_effect=lambda c: cfg_state.update(c)),
                patch.object(studio_app, "set_persistent_env_models", side_effect=persist_then_fail),
            ):
                os.environ.pop("TELA_MODELS", None)
                with self.assertRaises(RuntimeError):
                    model_env_ops.save_settings_service(SettingsReq(models_dir=str(new_dir)))
                self.assertNotIn("TELA_MODELS", os.environ)
                self.assertEqual(cfg_state["models_dir"], str(old_dir))

    # ------------------------------------------------------------------
    # Review R6 (P3): Custom RelayVSR 5% tail tolerance logs honestly
    # ------------------------------------------------------------------
    def test_r6_custom_chunk_5pct_tolerance_logs_honestly(self) -> None:
        if not _ff_bin("ffmpeg") or not _ff_bin("ffprobe"):
            self.skipTest("ffmpeg/ffprobe required")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = root / "clip_5_2.mp4"
            out = root / "out_5_2.mp4"
            _make_synthetic_video(src, video_sec=5.208, fps=24)
            logs: list[str] = []

            class CopyTask:
                def log(self, m: str) -> None:
                    logs.append(m)

                def run_cmd(self, cmd, **kw):
                    shutil.copyfile(cmd[cmd.index("-i") + 1], cmd[cmd.index("-o") + 1])
                    return 0

            cmd = ["tela.exe", "upscale", "-i", str(src), "--upscaler", "relayvsr:2", "-o", str(out)]
            with (
                patch.object(studio_app, "find_tool", side_effect=_ff_bin),
                patch.object(studio_app, "probe_media_file", side_effect=probe_media_file),
                patch("studio.services.generation_runner._safe_tela_io_dir", return_value=root),
            ):
                rc = generation_runner._run_tela_cmd_with_relayvsr_chunking(
                    cmd,
                    tasks=CopyTask(),
                    runtime_env={},
                    tela_caps={"relayvsr_streaming": False},
                    chunk_mode="custom",
                    chunk_sec_override=5.0,
                    overlap_frames=0,
                )
            self.assertEqual(rc, 0)
            self.assertFalse(any("不超过自定义分段时长" in m for m in logs), logs)
            self.assertTrue(any("5% 尾段容差" in m for m in logs), logs)

    # ------------------------------------------------------------------
    # Round-3 R3 (P1): Faststart half-truncation, probe fail, missing/timeout ffprobe
    # ------------------------------------------------------------------
    def test_round3_r3_stage2_truncation_unprobed_and_unverified(self) -> None:
        ffmpeg = _ff_bin("ffmpeg")
        ffprobe = _ff_bin("ffprobe")
        if not ffmpeg or not ffprobe:
            self.skipTest("ffmpeg/ffprobe required")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            raw_18s = root / "raw18.mp4"
            fast_18s = root / "fast18.mp4"
            half_18s = root / "half18.mp4"
            _make_synthetic_video(raw_18s, video_sec=18.0, fps=24, audio_secs=(4.0,))
            subprocess.run(
                [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(raw_18s), "-c", "copy", "-movflags", "+faststart", str(fast_18s)],
                check=True,
            )
            fs_bytes = fast_18s.read_bytes()
            half_18s.write_bytes(fs_bytes[: len(fs_bytes) // 2])

            def _run_case(name: str, *, s2_writer, extra_patches=()):
                stage2_tmp = root / f"{name}_stage2_tmp.mp4"
                out_path = root / f"{name}_out.mp4"
                logs: list[str] = []

                class FakeTasks:
                    def log(self, m: str) -> None:
                        logs.append(m)

                    def run_cmd(self, cmd, **kw):
                        if cmd == ["stage1"]:
                            shutil.copyfile(fast_18s, stage2_tmp)
                            return 0
                        s2_writer(out_path)
                        return 0

                plan = {"cmd": ["stage1"], "post_upscale_cmd": ["stage2"], "stage2_tmp_path": str(stage2_tmp)}
                from contextlib import ExitStack

                with ExitStack() as stack:
                    stack.enter_context(patch.object(studio_app, "TASKS", FakeTasks()))
                    stack.enter_context(patch("studio.services.generation_runner._enforce_worker_integrity"))
                    for p_ctx in extra_patches:
                        stack.enter_context(p_ctx)
                    rc = generation_runner._execute_planned_tela_cmds(plan, {}, out_path, out_path, False)
                return rc, plan, out_path, stage2_tmp, logs

            # 1) Normal full MP4 -> rc=0, verified, Stage-1 deleted
            rc, plan, out_p, s1_tmp, logs = _run_case("ok", s2_writer=lambda p: shutil.copyfile(fast_18s, p))
            self.assertEqual(rc, 0, logs)
            self.assertEqual(plan.get("_stage2_verify_status"), "verified")
            self.assertTrue(out_p.is_file())
            self.assertFalse(s1_tmp.exists())
            self.assertNotIn("_preserved_stage1_path", plan)

            # 2) Faststart MP4 truncated to half bytes -> rc=1, bad out removed, Stage-1 preserved
            rc, plan, out_p, s1_tmp, logs = _run_case("half", s2_writer=lambda p: shutil.copyfile(half_18s, p))
            self.assertNotEqual(rc, 0, logs)
            self.assertEqual(plan.get("_stage2_verify_status"), "invalid")
            self.assertFalse(out_p.exists())
            self.assertTrue(Path(plan.get("_preserved_stage1_path") or "").is_file(), logs)

            # 3) Stage-1 probe fails + Stage-2 non-empty corrupt -> invalid, Stage-1 preserved
            rc, plan, out_p, s1_tmp, logs = _run_case(
                "s1_unprobed_bad",
                s2_writer=lambda p: p.write_bytes(b"incomplete"),
                extra_patches=(patch.object(studio_app, "probe_media_file", return_value={"probed": False}),),
            )
            self.assertNotEqual(rc, 0, logs)
            self.assertEqual(plan.get("_stage2_verify_status"), "invalid")
            self.assertFalse(out_p.exists())
            self.assertTrue(Path(plan.get("_preserved_stage1_path") or "").is_file(), logs)

            # 4) ffprobe missing + Stage-2 non-empty corrupt -> invalid via header check, Stage-1 preserved
            rc, plan, out_p, s1_tmp, logs = _run_case(
                "no_ffprobe_bad",
                s2_writer=lambda p: p.write_bytes(b"incomplete"),
                extra_patches=(patch.object(studio_app, "find_tool", return_value=""),),
            )
            self.assertNotEqual(rc, 0, logs)
            self.assertEqual(plan.get("_stage2_verify_status"), "invalid")
            self.assertFalse(out_p.exists())
            self.assertTrue(Path(plan.get("_preserved_stage1_path") or "").is_file(), logs)

            # 5) ffprobe missing + valid header MP4 -> unverified, rc=0, BOTH out and Stage-1 preserved
            rc, plan, out_p, s1_tmp, logs = _run_case(
                "no_ffprobe_ok",
                s2_writer=lambda p: shutil.copyfile(fast_18s, p),
                extra_patches=(patch.object(studio_app, "find_tool", return_value=""),),
            )
            self.assertEqual(rc, 0, logs)
            self.assertEqual(plan.get("_stage2_verify_status"), "unverified")
            self.assertTrue(out_p.is_file())
            self.assertTrue(Path(plan.get("_preserved_stage1_path") or "").is_file(), logs)

            # 6) ffprobe TimeoutExpired -> unverified, rc=0, BOTH out and Stage-1 preserved
            def _timeout_run(*a, **kw):
                raise subprocess.TimeoutExpired(cmd=a[0], timeout=60)

            rc, plan, out_p, s1_tmp, logs = _run_case(
                "ffprobe_timeout",
                s2_writer=lambda p: shutil.copyfile(fast_18s, p),
                extra_patches=(patch("studio.services.generation_runner.subprocess.run", side_effect=_timeout_run),),
            )
            self.assertEqual(rc, 0, logs)
            self.assertEqual(plan.get("_stage2_verify_status"), "unverified")
            self.assertTrue(out_p.is_file())
            self.assertTrue(Path(plan.get("_preserved_stage1_path") or "").is_file(), logs)

            # 7) History store reads preserved_stage1 from res_dict even on rc=0 unverified
            hist = TaskHistoryStore(root / "hist_unv.json")
            ctrl = BatchQueueController(
                hist,
                lambda it: {
                    "status": "done",
                    "result": {
                        "url": "/outputs/videos/out.mp4",
                        "preserved_stage1": {"path": str(root / "out_stage1_saved.mp4"), "url": "/outputs/videos/out_stage1_saved.mp4", "name": "out_stage1_saved.mp4"},
                    },
                },
            )
            ctrl.enqueue_render("video", "unv", lambda: None)
            self.assertTrue(ctrl.wait_idle(timeout=4.0))
            rec = hist.list_items()[0]
            self.assertEqual(rec["preserved_stage1_name"], "out_stage1_saved.mp4")

    # ------------------------------------------------------------------
    # Round-3 R2 (P1): Backend validates reused dual-pass 12-step payloads
    # ------------------------------------------------------------------
    def test_round3_r2_backend_accepts_reused_12step_dual_pass_payload(self) -> None:
        from studio.compilers.pipelines import _resolve_and_validate_dual_pass

        for split in (4, 8):
            req = VideoGenReq(
                prompt="reused dp",
                video_submode="standard",
                steps=12,
                knots="",
                dual_pass_enabled=True,
                dual_pass_split_step=split,
                dual_pass_sampler="euler",
            )
            conflicts: list[dict] = []
            info = _resolve_and_validate_dual_pass(
                req,
                task_kind="video",
                submode="standard",
                effective_ckpt="h3_ref2va.safetensors",
                valid_knots="",
                req_steps_in=12,
                has_dwd=False,
                is_remake=False,
                is_dub=False,
                tela_caps={"selflift": True},
                scan={"available_loras": []},
                conflicts=conflicts,
            )
            self.assertEqual(conflicts, [], conflicts)
            self.assertTrue(info["active"])
            self.assertEqual(info["total_steps"], 12)
            self.assertEqual(info["split_step"], split)

    # ------------------------------------------------------------------
    # Round-3 R5 (P2): Real set_persistent_env_models surfaces winreg error & rolls back independently
    # ------------------------------------------------------------------
    def test_round3_r5_windows_registry_failure_and_independent_rollback(self) -> None:
        import types
        from studio.core import hardware_doctor

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            old_dir = root / "old_models"
            new_dir = root / "new_models"
            old_dir.mkdir()
            new_dir.mkdir()
            cfg_state = {"models_dir": str(old_dir), "tela_bin_dir": ""}
            reg_store: dict[str, str] = {"TELA_MODELS": "C:/reg_old"}
            write_attempts: list[str] = []
            deny_write = [True]

            class _FakeKey:
                def __enter__(self):
                    return self

                def __exit__(self, *exc):
                    return False

            fake_winreg = types.SimpleNamespace(
                HKEY_CURRENT_USER=1,
                REG_SZ=1,
                OpenKey=lambda *_a, **_kw: _FakeKey(),
                CreateKey=lambda *_a, **_kw: _FakeKey(),
                QueryValueEx=lambda _k, name: (reg_store[name], 1) if name in reg_store else (_ for _ in ()).throw(FileNotFoundError(name)),
                SetValueEx=lambda _k, name, _r, _t, val: (
                    write_attempts.append(val)
                    or (_ for _ in ()).throw(PermissionError("access denied"))
                    if deny_write[0]
                    else reg_store.__setitem__(name, val)
                ),
                DeleteValue=lambda _k, name: reg_store.pop(name) if name in reg_store else (_ for _ in ()).throw(FileNotFoundError(name)),
            )

            class _FakeOs:
                name = "nt"
                environ = {"TELA_MODELS": "C:/proc_old"}
                path = os.path

            with (
                patch.dict(sys.modules, {"winreg": fake_winreg}),
                patch.object(studio_app, "os", _FakeOs),
                patch.object(studio_app, "load_config", side_effect=lambda: dict(cfg_state)),
                patch.object(studio_app, "save_config", side_effect=lambda c: cfg_state.update(c)),
            ):
                with self.assertRaises(HTTPException) as ctx_err:
                    model_env_ops.save_settings_service(SettingsReq(models_dir=str(new_dir)))
                self.assertEqual(ctx_err.exception.status_code, 500)
                self.assertIn("TELA_MODELS", str(ctx_err.exception.detail))
                self.assertEqual(write_attempts, [str(new_dir)])
                self.assertEqual(cfg_state["models_dir"], str(old_dir))
                self.assertEqual(_FakeOs.environ["TELA_MODELS"], "C:/proc_old")
                self.assertEqual(reg_store["TELA_MODELS"], "C:/reg_old")

                # Independent rollback restores differing process vs registry values
                deny_write[0] = False
                hardware_doctor.set_persistent_env_models(str(new_dir))
                self.assertEqual(_FakeOs.environ["TELA_MODELS"], str(new_dir))
                self.assertEqual(reg_store["TELA_MODELS"], str(new_dir))
                hardware_doctor.restore_persistent_env_models(
                    "C:/proc_old",
                    True,
                    touch_process=True,
                    touch_registry=True,
                    reg_prev_val="C:/reg_old",
                    reg_existed=True,
                )
                self.assertEqual(_FakeOs.environ["TELA_MODELS"], "C:/proc_old")
                self.assertEqual(reg_store["TELA_MODELS"], "C:/reg_old")

                # Deletion when originally absent in registry while present in process
                hardware_doctor.restore_persistent_env_models(
                    "C:/proc_old",
                    True,
                    touch_process=True,
                    touch_registry=True,
                    reg_prev_val=None,
                    reg_existed=False,
                )
                self.assertEqual(_FakeOs.environ["TELA_MODELS"], "C:/proc_old")
                self.assertNotIn("TELA_MODELS", reg_store)

    # ------------------------------------------------------------------
    # Round-4 P1: Stage-2 verifies decoded frame coverage & accepts valid VFR
    # ------------------------------------------------------------------
    def test_round4_p1_stage2_first_keyframe_loss_vfr_and_cfr(self) -> None:
        ffmpeg = _ff_bin("ffmpeg")
        ffprobe = _ff_bin("ffprobe")
        if not ffmpeg or not ffprobe:
            self.skipTest("ffmpeg/ffprobe required")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            base18 = root / "base18.mp4"
            firstloss = root / "firstloss.mp4"
            p1 = root / "vfr_p1.mp4"
            p2 = root / "vfr_p2.mp4"
            vfr18 = root / "vfr18.mp4"
            subprocess.run(
                [
                    ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                    "-f", "lavfi", "-i", "testsrc2=size=128x96:rate=24:duration=18",
                    "-c:v", "libx264", "-g", "216", "-keyint_min", "216", "-sc_threshold", "0",
                    str(base18),
                ],
                check=True,
            )
            subprocess.run(
                [
                    ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                    "-i", str(base18), "-c:v", "copy", "-bsf:v", r"noise=drop=key*lt(pts\,1)",
                    str(firstloss),
                ],
                check=True,
            )
            subprocess.run(
                [
                    ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                    "-f", "lavfi", "-i", "testsrc2=size=128x96:rate=30:duration=9",
                    "-c:v", "libx264", "-video_track_timescale", "90000",
                    str(p1),
                ],
                check=True,
            )
            subprocess.run(
                [
                    ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                    "-f", "lavfi", "-i", "testsrc2=size=128x96:rate=15:duration=9",
                    "-c:v", "libx264", "-video_track_timescale", "90000",
                    str(p2),
                ],
                check=True,
            )
            concat_txt = root / "vfr_list.txt"
            concat_txt.write_text(f"file '{p1.as_posix()}'\nfile '{p2.as_posix()}'\n", encoding="utf-8")
            subprocess.run(
                [
                    ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                    "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c", "copy",
                    str(vfr18),
                ],
                check=True,
            )

            def _run_pair(name: str, s1_src: Path, s2_src: Path):
                stage2_tmp = root / f"{name}_stage2_tmp.mp4"
                out_path = root / f"{name}_out.mp4"
                logs: list[str] = []

                class FakeTasks:
                    def log(self, m: str) -> None:
                        logs.append(m)

                    def run_cmd(self, cmd, **kw):
                        if cmd == ["stage1"]:
                            shutil.copyfile(s1_src, stage2_tmp)
                            return 0
                        shutil.copyfile(s2_src, out_path)
                        return 0

                plan = {"cmd": ["stage1"], "post_upscale_cmd": ["stage2"], "stage2_tmp_path": str(stage2_tmp)}
                with (
                    patch.object(studio_app, "TASKS", FakeTasks()),
                    patch("studio.services.generation_runner._enforce_worker_integrity"),
                ):
                    rc = generation_runner._execute_planned_tela_cmds(plan, {}, out_path, out_path, False)
                return rc, plan, out_path, stage2_tmp, logs

            # (a) Complete CFR 18s -> verified, Stage-1 cleaned
            rc_ok, plan_ok, out_ok, s1_ok, logs_ok = _run_pair("cfr_ok", base18, base18)
            self.assertEqual(rc_ok, 0, logs_ok)
            self.assertEqual(plan_ok.get("_stage2_verify_status"), "verified")
            self.assertTrue(out_ok.is_file())
            self.assertFalse(s1_ok.exists())
            self.assertNotIn("_preserved_stage1_path", plan_ok)

            # (b) Missing first keyframe (431 packets, 216 decodable frames starting at 9s) -> invalid, Stage-1 preserved byte-identical
            rc_fl, plan_fl, out_fl, _s1_fl, logs_fl = _run_pair("firstloss", base18, firstloss)
            self.assertNotEqual(rc_fl, 0, logs_fl)
            self.assertEqual(plan_fl.get("_stage2_verify_status"), "invalid")
            self.assertFalse(out_fl.exists())
            saved_fl = Path(plan_fl.get("_preserved_stage1_path") or "")
            self.assertTrue(saved_fl.is_file(), logs_fl)
            self.assertEqual(saved_fl.read_bytes(), base18.read_bytes())

            # (c) Complete VFR (9s @ 30fps + 9s @ 15fps = 405 frames, ~17.93s) -> verified, Stage-1 cleaned
            rc_vfr, plan_vfr, out_vfr, s1_vfr, logs_vfr = _run_pair("vfr_ok", vfr18, vfr18)
            self.assertEqual(rc_vfr, 0, logs_vfr)
            self.assertEqual(plan_vfr.get("_stage2_verify_status"), "verified")
            self.assertTrue(out_vfr.is_file())
            self.assertFalse(s1_vfr.exists())
            self.assertNotIn("_preserved_stage1_path", plan_vfr)

    # ------------------------------------------------------------------
    # Round-4 P3: unverified log wording matches rc=0 & history persists fields
    # ------------------------------------------------------------------
    def test_round4_p3_unverified_log_consistency_and_history_fields(self) -> None:
        if not _ff_bin("ffmpeg"):
            self.skipTest("ffmpeg required")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            base = root / "base.mp4"
            _make_synthetic_video(base, video_sec=6.0, fps=24)
            stage2_tmp = root / "s2_tmp.mp4"
            out_path = root / "out.mp4"
            logs: list[str] = []

            class FakeTasks:
                def log(self, m: str) -> None:
                    logs.append(m)

                def run_cmd(self, cmd, **kw):
                    if cmd == ["stage1"]:
                        shutil.copyfile(base, stage2_tmp)
                        return 0
                    shutil.copyfile(base, out_path)
                    return 0

            plan = {"cmd": ["stage1"], "post_upscale_cmd": ["stage2"], "stage2_tmp_path": str(stage2_tmp)}
            with (
                patch.object(studio_app, "TASKS", FakeTasks()),
                patch.object(studio_app, "find_tool", return_value=""),
                patch("studio.services.generation_runner._enforce_worker_integrity"),
            ):
                rc = generation_runner._execute_planned_tela_cmds(plan, {}, out_path, out_path, False)
            self.assertEqual(rc, 0, logs)
            self.assertEqual(plan.get("_stage2_verify_status"), "unverified")
            self.assertTrue(out_path.is_file())
            saved_p = Path(plan.get("_preserved_stage1_path") or "")
            self.assertTrue(saved_p.is_file(), logs)
            self.assertFalse(any("像素超分失败" in m for m in logs), logs)
            self.assertTrue(any("未通过自动完整性校验" in m for m in logs), logs)

            # History persists status, warning, and preserved Stage-1 metadata; LAN sanitizer strips host path only
            from studio.task_queue import public_task

            hist = TaskHistoryStore(root / "hist_r4.json")
            ctrl = BatchQueueController(
                hist,
                lambda it: {
                    "status": "done",
                    "result": {
                        "url": "/outputs/videos/out.mp4",
                        "stage2_verify_status": "unverified",
                        "stage2_verify_warning": "未找到 ffprobe，无法校验视频流完整性",
                        "preserved_stage1": {
                            "path": str(saved_p),
                            "url": f"/outputs/videos/{saved_p.name}",
                            "name": saved_p.name,
                        },
                    },
                },
            )
            ctrl.enqueue_render("video", "unv_r4", lambda: None)
            self.assertTrue(ctrl.wait_idle(timeout=4.0))
            rec = hist.list_items()[0]
            self.assertEqual(rec["stage2_verify_status"], "unverified")
            self.assertEqual(rec["stage2_verify_warning"], "未找到 ffprobe，无法校验视频流完整性")
            self.assertEqual(rec["preserved_stage1_name"], saved_p.name)
            self.assertEqual(rec["preserved_stage1_url"], f"/outputs/videos/{saved_p.name}")
            self.assertEqual(rec["preserved_stage1_path"], str(saved_p))

            sanitized = public_task(rec, sanitize_paths=True)
            self.assertNotIn("preserved_stage1_path", sanitized)
            self.assertEqual(sanitized["stage2_verify_status"], "unverified")
            self.assertEqual(sanitized["stage2_verify_warning"], "未找到 ffprobe，无法校验视频流完整性")
            self.assertEqual(sanitized["preserved_stage1_url"], f"/outputs/videos/{saved_p.name}")
            self.assertEqual(sanitized["preserved_stage1_name"], saved_p.name)

    # ------------------------------------------------------------------
    # Round-4 P2: Windows TELA_MODELS process-first ordering & incomplete rollback notice
    # ------------------------------------------------------------------
    def test_round4_p2_windows_tela_models_atomic_order_and_incomplete_rollback(self) -> None:
        import types

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            old_dir = root / "old_models"
            new_dir = root / "new_models"
            old_dir.mkdir()
            new_dir.mkdir()

            def _make_fakes(*, initial_reg: str | None = "C:/reg_old"):
                cfg_state = {"models_dir": str(old_dir), "tela_bin_dir": ""}
                reg_store: dict[str, str] = {} if initial_reg is None else {"TELA_MODELS": initial_reg}
                write_attempts: list[str] = []
                hooks = {
                    "fail_env_new": False,
                    "fail_reg_set": False,
                    "fail_key_exit": False,
                    "fail_rb_reg": False,
                    "fail_rb_cfg": False,
                }

                class _FakeEnviron(dict):
                    def __setitem__(self, key, value):
                        if key == "TELA_MODELS" and value == str(new_dir) and hooks["fail_env_new"]:
                            raise OSError("process env write failed")
                        super().__setitem__(key, value)

                class _FakeKey:
                    def __init__(self, *, is_create: bool = False):
                        self._is_create = is_create

                    def __enter__(self):
                        return self

                    def __exit__(self, exc_type, _exc, _tb):
                        if self._is_create and exc_type is None and hooks["fail_key_exit"]:
                            hooks["fail_key_exit"] = False
                            raise OSError("registry close failed")
                        return False

                def _set_val(_k, name, _r, _t, val):
                    write_attempts.append(val)
                    if hooks["fail_reg_set"] and val == str(new_dir):
                        raise PermissionError("access denied")
                    if hooks["fail_rb_reg"] and val != str(new_dir):
                        raise PermissionError("registry restore denied")
                    reg_store[name] = val

                def _del_val(_k, name):
                    if hooks["fail_rb_reg"]:
                        raise PermissionError("registry delete denied")
                    if name not in reg_store:
                        raise FileNotFoundError(name)
                    reg_store.pop(name)

                fake_winreg = types.SimpleNamespace(
                    HKEY_CURRENT_USER=1,
                    REG_SZ=1,
                    OpenKey=lambda *_a, **_kw: _FakeKey(is_create=False),
                    CreateKey=lambda *_a, **_kw: _FakeKey(is_create=True),
                    QueryValueEx=lambda _k, name: (reg_store[name], 1) if name in reg_store else (_ for _ in ()).throw(FileNotFoundError(name)),
                    SetValueEx=_set_val,
                    DeleteValue=_del_val,
                )

                class _FakeOs:
                    name = "nt"
                    environ = _FakeEnviron({"TELA_MODELS": "C:/proc_old"})
                    path = os.path

                def _save_cfg(c):
                    if hooks["fail_rb_cfg"] and c.get("models_dir") == str(old_dir):
                        raise OSError("config restore denied")
                    cfg_state.update(c)

                return cfg_state, reg_store, write_attempts, hooks, fake_winreg, _FakeOs, _save_cfg

            # 1) Success
            cfg_s, reg_s, writes_s, _h, wr, fos, sc = _make_fakes()
            with (
                patch.dict(sys.modules, {"winreg": wr}),
                patch.object(studio_app, "os", fos),
                patch.object(studio_app, "load_config", side_effect=lambda: dict(cfg_s)),
                patch.object(studio_app, "save_config", side_effect=sc),
            ):
                res = model_env_ops.save_settings_service(SettingsReq(models_dir=str(new_dir)))
            self.assertTrue(res["ok"])
            self.assertEqual(cfg_s["models_dir"], str(new_dir))
            self.assertEqual(fos.environ["TELA_MODELS"], str(new_dir))
            self.assertEqual(reg_s["TELA_MODELS"], str(new_dir))
            self.assertEqual(writes_s, [str(new_dir)])

            # 2) Step-1 process env write fails -> registry NEVER touched
            cfg_s, reg_s, writes_s, h, wr, fos, sc = _make_fakes()
            h["fail_env_new"] = True
            with (
                patch.dict(sys.modules, {"winreg": wr}),
                patch.object(studio_app, "os", fos),
                patch.object(studio_app, "load_config", side_effect=lambda: dict(cfg_s)),
                patch.object(studio_app, "save_config", side_effect=sc),
            ):
                with self.assertRaises(HTTPException) as ctx_err:
                    model_env_ops.save_settings_service(SettingsReq(models_dir=str(new_dir)))
            self.assertEqual(ctx_err.exception.status_code, 500)
            self.assertEqual(writes_s, [])
            self.assertEqual(cfg_s["models_dir"], str(old_dir))
            self.assertEqual(fos.environ["TELA_MODELS"], "C:/proc_old")
            self.assertEqual(reg_s["TELA_MODELS"], "C:/reg_old")
            self.assertIn("已回滚设置", str(ctx_err.exception.detail))

            # 3) Step-2 registry SetValueEx denied -> process env & config rolled back
            cfg_s, reg_s, writes_s, h, wr, fos, sc = _make_fakes()
            h["fail_reg_set"] = True
            with (
                patch.dict(sys.modules, {"winreg": wr}),
                patch.object(studio_app, "os", fos),
                patch.object(studio_app, "load_config", side_effect=lambda: dict(cfg_s)),
                patch.object(studio_app, "save_config", side_effect=sc),
            ):
                with self.assertRaises(HTTPException) as ctx_err:
                    model_env_ops.save_settings_service(SettingsReq(models_dir=str(new_dir)))
            self.assertEqual(ctx_err.exception.status_code, 500)
            self.assertEqual(writes_s, [str(new_dir)])
            self.assertEqual(cfg_s["models_dir"], str(old_dir))
            self.assertEqual(fos.environ["TELA_MODELS"], "C:/proc_old")
            self.assertEqual(reg_s["TELA_MODELS"], "C:/reg_old")

            # 4a) SetValueEx succeeds then CreateKey.__exit__ fails (existing reg value restored)
            cfg_s, reg_s, writes_s, h, wr, fos, sc = _make_fakes(initial_reg="C:/reg_old")
            h["fail_key_exit"] = True
            with (
                patch.dict(sys.modules, {"winreg": wr}),
                patch.object(studio_app, "os", fos),
                patch.object(studio_app, "load_config", side_effect=lambda: dict(cfg_s)),
                patch.object(studio_app, "save_config", side_effect=sc),
            ):
                with self.assertRaises(HTTPException) as ctx_err:
                    model_env_ops.save_settings_service(SettingsReq(models_dir=str(new_dir)))
            self.assertEqual(ctx_err.exception.status_code, 500)
            self.assertEqual(cfg_s["models_dir"], str(old_dir))
            self.assertEqual(fos.environ["TELA_MODELS"], "C:/proc_old")
            self.assertEqual(reg_s["TELA_MODELS"], "C:/reg_old")
            self.assertIn("已回滚设置", str(ctx_err.exception.detail))

            # 4b) SetValueEx succeeds then CreateKey.__exit__ fails (originally absent reg key deleted)
            cfg_s, reg_s, writes_s, h, wr, fos, sc = _make_fakes(initial_reg=None)
            h["fail_key_exit"] = True
            with (
                patch.dict(sys.modules, {"winreg": wr}),
                patch.object(studio_app, "os", fos),
                patch.object(studio_app, "load_config", side_effect=lambda: dict(cfg_s)),
                patch.object(studio_app, "save_config", side_effect=sc),
            ):
                with self.assertRaises(HTTPException) as ctx_err:
                    model_env_ops.save_settings_service(SettingsReq(models_dir=str(new_dir)))
            self.assertEqual(ctx_err.exception.status_code, 500)
            self.assertEqual(cfg_s["models_dir"], str(old_dir))
            self.assertEqual(fos.environ["TELA_MODELS"], "C:/proc_old")
            self.assertNotIn("TELA_MODELS", reg_s)

            # 5) Incomplete rollback reports exact unrecovered items
            cfg_s, reg_s, writes_s, h, wr, fos, sc = _make_fakes(initial_reg="C:/reg_old")
            h["fail_key_exit"] = True
            h["fail_rb_reg"] = True
            h["fail_rb_cfg"] = True
            with (
                patch.dict(sys.modules, {"winreg": wr}),
                patch.object(studio_app, "os", fos),
                patch.object(studio_app, "load_config", side_effect=lambda: dict(cfg_s)),
                patch.object(studio_app, "save_config", side_effect=sc),
            ):
                with self.assertRaises(HTTPException) as ctx_err:
                    model_env_ops.save_settings_service(SettingsReq(models_dir=str(new_dir)))
            detail = str(ctx_err.exception.detail)
            self.assertEqual(ctx_err.exception.status_code, 500)
            self.assertIn("回滚未完全恢复", detail)
            self.assertIn("配置文件", detail)
            self.assertIn("Windows 注册表 TELA_MODELS", detail)

    # ------------------------------------------------------------------
    # Round-4 P2: Backend resolves seedvr2-3b vs relayvsr distinctly without conflicts
    # ------------------------------------------------------------------
    def test_round4_p2_backend_upscaler_resolution_seedvr2_vs_relayvsr(self) -> None:
        from studio.compilers.specs_features import _build_upscaler_cli_spec

        scan = {
            "available_upscalers": [
                {"filename": "relayvsr_x2.safetensors", "family": "relayvsr", "scale_factor": 2},
                {"filename": "seedvr2_3b.safetensors", "family": "seedvr2", "variant": "3b"},
            ],
            "available_upscaler_vaes": [
                {"filename": "relayvsr_x2_vae.safetensors", "family": "relayvsr", "scale_factor": 2},
                {"filename": "seedvr2_ema_vae.safetensors", "family": "seedvr2"},
            ],
        }
        doc = {"tela_version": "0.5.20", "tela_caps": {"upscaler": True, "relayvsr_x4": True}}

        c_s: list[dict] = []
        spec_s, fam_s = _build_upscaler_cli_spec(
            upscaler="seedvr2-3b",
            scale=2.0,
            quant="",
            detail=1.0,
            interval=0,
            color_fix="none",
            batch_size=0,
            overlap=0,
            tile=0,
            tile_overlap=0,
            noise=0.0,
            seed=42,
            scan=scan,
            models_dir="",
            doc=doc,
            conflicts=c_s,
        )
        self.assertEqual(c_s, [], c_s)
        self.assertEqual(fam_s, "seedvr2")
        self.assertIn("seedvr2_3b.safetensors", spec_s)

        c_r: list[dict] = []
        spec_r, fam_r = _build_upscaler_cli_spec(
            upscaler="relayvsr",
            scale=2.0,
            quant="",
            detail=1.0,
            interval=0,
            color_fix="none",
            batch_size=0,
            overlap=0,
            tile=0,
            tile_overlap=0,
            noise=0.0,
            seed=42,
            scan=scan,
            models_dir="",
            doc=doc,
            conflicts=c_r,
        )
        self.assertEqual(c_r, [], c_r)
        self.assertEqual(fam_r, "relayvsr")
        self.assertIn("relayvsr_x2.safetensors", spec_r)

    # ------------------------------------------------------------------
    # Round-5 P1: Stage-2 verifies audio track preservation against Stage-1
    # ------------------------------------------------------------------
    def test_round5_p1_stage2_audio_preservation_short_audio_and_missing(self) -> None:
        ffmpeg = _ff_bin("ffmpeg")
        ffprobe = _ff_bin("ffprobe")
        if not ffmpeg or not ffprobe:
            self.skipTest("ffmpeg/ffprobe required")

        def _make_av(dst: Path, *, size: str, v_sec: float, a_sec: float | None) -> None:
            cmd = [
                ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                "-f", "lavfi", "-i", f"testsrc2=size={size}:rate=24:duration={v_sec}",
            ]
            if a_sec is not None:
                cmd += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={a_sec}"]
            cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p"]
            if a_sec is not None:
                cmd += ["-c:a", "aac"]
            else:
                cmd += ["-an"]
            cmd.append(str(dst))
            subprocess.run(cmd, check=True)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            s1_a18 = root / "s1_a18.mp4"
            s2_a18 = root / "s2_a18.mp4"
            s2_a3 = root / "s2_a3.mp4"
            s2_noa = root / "s2_noa.mp4"
            s1_noa = root / "s1_noa.mp4"
            s1_short3 = root / "s1_short3.mp4"
            _make_av(s1_a18, size="128x96", v_sec=18.0, a_sec=18.0)
            _make_av(s2_a18, size="256x192", v_sec=18.0, a_sec=18.0)
            _make_av(s2_a3, size="256x192", v_sec=18.0, a_sec=3.0)
            _make_av(s2_noa, size="256x192", v_sec=18.0, a_sec=None)
            _make_av(s1_noa, size="128x96", v_sec=18.0, a_sec=None)
            _make_av(s1_short3, size="128x96", v_sec=18.0, a_sec=3.0)

            cases = [
                ("a18_to_a18", s1_a18, s2_a18, True),
                ("a18_to_a3", s1_a18, s2_a3, False),
                ("a18_to_noa", s1_a18, s2_noa, False),
                ("noa_to_noa", s1_noa, s2_noa, True),
                ("short3_to_short3", s1_short3, s2_a3, True),
            ]
            for name, s1_src, s2_src, expect_ok in cases:
                stage2_tmp = root / f"{name}_stage2_tmp.mp4"
                out_path = root / f"{name}_out.mp4"
                logs: list[str] = []

                class FakeTasks:
                    def log(self, m: str) -> None:
                        logs.append(m)

                    def run_cmd(self, cmd, **kw):
                        if cmd == ["stage1"]:
                            shutil.copyfile(s1_src, stage2_tmp)
                            return 0
                        shutil.copyfile(s2_src, out_path)
                        return 0

                plan = {"cmd": ["stage1"], "post_upscale_cmd": ["stage2"], "stage2_tmp_path": str(stage2_tmp)}
                with (
                    patch.object(studio_app, "TASKS", FakeTasks()),
                    patch("studio.services.generation_runner._enforce_worker_integrity"),
                ):
                    rc = generation_runner._execute_planned_tela_cmds(plan, {}, out_path, out_path, False)

                if expect_ok:
                    self.assertEqual(rc, 0, f"{name} should pass; logs={logs}")
                    self.assertEqual(plan.get("_stage2_verify_status"), "verified", name)
                    self.assertTrue(out_path.is_file(), name)
                    self.assertFalse(stage2_tmp.exists(), name)
                    self.assertNotIn("_preserved_stage1_path", plan, name)
                else:
                    self.assertNotEqual(rc, 0, f"{name} must reject audio loss/truncation; logs={logs}")
                    self.assertEqual(plan.get("_stage2_verify_status"), "invalid", name)
                    self.assertFalse(out_path.exists(), name)
                    saved_p = Path(plan.get("_preserved_stage1_path") or "")
                    self.assertTrue(saved_p.is_file(), f"{name} must preserve Stage-1; logs={logs}")
                    self.assertEqual(saved_p.read_bytes(), s1_src.read_bytes(), name)

    # ------------------------------------------------------------------
    # Round-5 P2: Onboarding & bundle endpoints share atomic config-first rollback
    # ------------------------------------------------------------------
    def test_round5_p2_onboarding_and_bundle_atomic_config_env_rollback(self) -> None:
        import types

        client = TestClient(studio_app.app)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            old_dir = root / "old_models"
            new_dir = root / "new_models"
            cfg_file = root / "studio_config.json"
            old_dir.mkdir()
            new_dir.mkdir()
            endpoints = [
                ("/api/setup-comfyui", {"path": str(new_dir)}),
                ("/api/setup-newbie", {"path": str(new_dir)}),
                ("/api/download-bundle", {"path": str(new_dir), "precision": "int4", "playstyles": ["video"]}),
            ]

            def _make_env(*, initial_proc: str | None = "C:/proc_old", initial_reg: str | None = "C:/reg_old"):
                cfg_file.write_text(
                    json.dumps({"models_dir": str(old_dir), "onboarding_done": False}, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                reg_store: dict[str, str] = {} if initial_reg is None else {"TELA_MODELS": initial_reg}
                write_attempts: list[str] = []
                start_calls: list[str] = []
                hooks = {"fail_cfg_replace": False, "fail_env_new": False, "fail_reg_set": False}

                class _FakeEnviron(dict):
                    def __setitem__(self, key, value):
                        if key == "TELA_MODELS" and value == str(new_dir) and hooks["fail_env_new"]:
                            raise OSError("process env write failed")
                        super().__setitem__(key, value)

                class _FakeKey:
                    def __enter__(self):
                        return self

                    def __exit__(self, *exc):
                        return False

                def _set_val(_k, name, _r, _t, val):
                    write_attempts.append(val)
                    if hooks["fail_reg_set"] and val == str(new_dir):
                        raise PermissionError("access denied")
                    reg_store[name] = val

                def _del_val(_k, name):
                    if name not in reg_store:
                        raise FileNotFoundError(name)
                    reg_store.pop(name)

                fake_winreg = types.SimpleNamespace(
                    HKEY_CURRENT_USER=1,
                    REG_SZ=1,
                    OpenKey=lambda *_a, **_kw: _FakeKey(),
                    CreateKey=lambda *_a, **_kw: _FakeKey(),
                    QueryValueEx=lambda _k, name: (reg_store[name], 1) if name in reg_store else (_ for _ in ()).throw(FileNotFoundError(name)),
                    SetValueEx=_set_val,
                    DeleteValue=_del_val,
                )

                env_init = {} if initial_proc is None else {"TELA_MODELS": initial_proc}

                class _FakeOs:
                    name = "nt"
                    environ = _FakeEnviron(env_init)
                    path = os.path
                    getpid = staticmethod(os.getpid)

                orig_replace = Path.replace

                def _guarded_replace(self_p, target):
                    if hooks["fail_cfg_replace"] and Path(target).resolve() == cfg_file.resolve():
                        raise PermissionError("config replace denied")
                    return orig_replace(self_p, target)

                fake_tasks = types.SimpleNamespace(
                    start_task=lambda _kind, title, *_a: start_calls.append(title),
                )
                return reg_store, write_attempts, start_calls, hooks, fake_winreg, _FakeOs, _guarded_replace, fake_tasks

            fake_doc = {"gpu_cc": 89, "tela_version": "0.5.20", "recommended_precision": "int4"}
            fake_scan = {"catalog": [], "available_dit": []}

            for ep, payload in endpoints:
                for initial_proc, initial_reg in (("C:/proc_old", "C:/reg_old"), (None, None)):
                    # 1) Config replace PermissionError -> neither process env nor registry touched
                    reg_s, writes_s, starts_s, h, wr, fos, rp, ftasks = _make_env(initial_proc=initial_proc, initial_reg=initial_reg)
                    h["fail_cfg_replace"] = True
                    with (
                        patch.dict(sys.modules, {"winreg": wr}),
                        patch.object(studio_app, "os", fos),
                        patch.object(studio_app, "CONFIG_FILE", cfg_file),
                        patch.object(Path, "replace", rp),
                        patch.object(studio_app, "run_tela_doctor", return_value=fake_doc),
                        patch.object(studio_app, "scan_models_directory", return_value=fake_scan),
                        patch.object(studio_app, "inject_nvidia_cuda_paths"),
                        patch.object(studio_app, "TASKS", ftasks),
                    ):
                        resp = client.post(ep, json=payload)
                    self.assertEqual(resp.status_code, 500, f"{ep} {resp.text}")
                    disk_cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
                    self.assertEqual(disk_cfg["models_dir"], str(old_dir), ep)
                    self.assertEqual(fos.environ.get("TELA_MODELS"), initial_proc, ep)
                    self.assertEqual(reg_s.get("TELA_MODELS"), initial_reg, ep)
                    self.assertEqual(writes_s, [], ep)
                    self.assertEqual(starts_s, [], ep)

                # 2) Process env OSError -> disk config rolled back, registry untouched
                reg_s, writes_s, starts_s, h, wr, fos, rp, ftasks = _make_env()
                h["fail_env_new"] = True
                with (
                    patch.dict(sys.modules, {"winreg": wr}),
                    patch.object(studio_app, "os", fos),
                    patch.object(studio_app, "CONFIG_FILE", cfg_file),
                    patch.object(studio_app, "run_tela_doctor", return_value=fake_doc),
                    patch.object(studio_app, "scan_models_directory", return_value=fake_scan),
                    patch.object(studio_app, "inject_nvidia_cuda_paths"),
                    patch.object(studio_app, "TASKS", ftasks),
                ):
                    resp = client.post(ep, json=payload)
                self.assertEqual(resp.status_code, 500, f"{ep} {resp.text}")
                self.assertEqual(json.loads(cfg_file.read_text(encoding="utf-8"))["models_dir"], str(old_dir), ep)
                self.assertEqual(fos.environ.get("TELA_MODELS"), "C:/proc_old", ep)
                self.assertEqual(reg_s.get("TELA_MODELS"), "C:/reg_old", ep)
                self.assertEqual(writes_s, [], ep)
                self.assertEqual(starts_s, [], ep)

                # 3) Registry PermissionError -> disk config & process env rolled back (including originally unset)
                for initial_proc in ("C:/proc_old", None):
                    reg_s, writes_s, starts_s, h, wr, fos, rp, ftasks = _make_env(initial_proc=initial_proc, initial_reg="C:/reg_old")
                    h["fail_reg_set"] = True
                    with (
                        patch.dict(sys.modules, {"winreg": wr}),
                        patch.object(studio_app, "os", fos),
                        patch.object(studio_app, "CONFIG_FILE", cfg_file),
                        patch.object(studio_app, "run_tela_doctor", return_value=fake_doc),
                        patch.object(studio_app, "scan_models_directory", return_value=fake_scan),
                        patch.object(studio_app, "inject_nvidia_cuda_paths"),
                        patch.object(studio_app, "TASKS", ftasks),
                    ):
                        resp = client.post(ep, json=payload)
                    self.assertEqual(resp.status_code, 500, f"{ep} {resp.text}")
                    self.assertEqual(json.loads(cfg_file.read_text(encoding="utf-8"))["models_dir"], str(old_dir), ep)
                    if initial_proc is None:
                        self.assertNotIn("TELA_MODELS", fos.environ, ep)
                    else:
                        self.assertEqual(fos.environ.get("TELA_MODELS"), initial_proc, ep)
                    self.assertEqual(reg_s.get("TELA_MODELS"), "C:/reg_old", ep)
                    self.assertEqual(writes_s, [str(new_dir)], ep)
                    self.assertEqual(starts_s, [], ep)

                # 4) Success -> all three updated
                reg_s, writes_s, starts_s, _h, wr, fos, rp, ftasks = _make_env()
                with (
                    patch.dict(sys.modules, {"winreg": wr}),
                    patch.object(studio_app, "os", fos),
                    patch.object(studio_app, "CONFIG_FILE", cfg_file),
                    patch.object(studio_app, "run_tela_doctor", return_value=fake_doc),
                    patch.object(studio_app, "scan_models_directory", return_value=fake_scan),
                    patch.object(studio_app, "inject_nvidia_cuda_paths"),
                    patch.object(studio_app, "TASKS", ftasks),
                ):
                    resp = client.post(ep, json=payload)
                self.assertEqual(resp.status_code, 200, f"{ep} {resp.text}")
                self.assertEqual(json.loads(cfg_file.read_text(encoding="utf-8"))["models_dir"], str(new_dir), ep)
                self.assertEqual(fos.environ.get("TELA_MODELS"), str(new_dir), ep)
                self.assertEqual(reg_s.get("TELA_MODELS"), str(new_dir), ep)
                self.assertEqual(writes_s, [str(new_dir)], ep)
                if ep == "/api/download-bundle":
                    self.assertEqual(len(starts_s), 1)

    # ------------------------------------------------------------------
    # Round-5 P3: Manual cancel in Stage-2 logs accurately & exposes Stage-1 in history
    # ------------------------------------------------------------------
    def test_round5_p3_stage2_manual_cancel_log_and_history_preservation(self) -> None:
        ffmpeg = _ff_bin("ffmpeg")
        if not ffmpeg:
            self.skipTest("ffmpeg required")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            out_dir = root / "outputs"
            vid_dir = out_dir / "videos"
            vid_dir.mkdir(parents=True)
            src = root / "src_av.mp4"
            _make_synthetic_video(src, video_sec=4.0, fps=24, audio_secs=(4.0,))

            tm = studio_app.TaskManager()
            hist = TaskHistoryStore(root / "hist_cancel.json")
            ctrl = BatchQueueController(hist, tm.run_queued_render)
            req = VideoGenReq(prompt="cancel test")
            eff = {"checkpoint": "h3", "lora": "", "size": "128x96"}
            captured_logs: list[str] = []

            def _run_job(cancel_in_stage: int) -> dict:
                stage2_tmp = vid_dir / f"c{cancel_in_stage}_stage2_tmp.mp4"
                out_path = vid_dir / f"c{cancel_in_stage}_out.mp4"
                plan = {"cmd": ["stage1"], "post_upscale_cmd": ["stage2"], "stage2_tmp_path": str(stage2_tmp)}
                orig_log = tm.log
                orig_run_cmd = tm.run_cmd

                def _spy_log(msg: str) -> None:
                    captured_logs.append(msg)
                    orig_log(msg)

                def _fake_run_cmd(cmd, **kw):
                    if cmd == ["stage1"]:
                        if cancel_in_stage == 1:
                            tm.cancel()
                            return -1
                        shutil.copyfile(src, stage2_tmp)
                        return 0
                    tm.cancel()
                    return -1

                with (
                    patch.object(tm, "log", side_effect=_spy_log),
                    patch.object(tm, "run_cmd", side_effect=_fake_run_cmd),
                    patch.object(studio_app, "TASKS", tm),
                    patch.object(studio_app, "OUTPUT_DIR", out_dir),
                    patch("studio.services.generation_runner._enforce_worker_integrity"),
                ):
                    rc = generation_runner._execute_planned_tela_cmds(plan, {}, out_path, out_path, False)
                    if rc != 0:
                        generation_runner._attach_preserved_stage1_and_raise(
                            "video", plan, req, eff, 42, 42, req.prompt, "任务已手动取消"
                        )
                return {"url": outputs_url(out_path, out_dir)}

            with (
                patch.object(studio_app, "DEBUG_LOG_FILE", root / "debug.txt"),
                patch.object(studio_app, "TASK_HISTORY", hist),
                patch.object(studio_app, "QUEUE_CTRL", ctrl),
            ):
                ctrl.enqueue_render("video", "cancel_s2", lambda: _run_job(2))
                self.assertTrue(ctrl.wait_idle(timeout=5.0))
                s2_logs = list(captured_logs)
                captured_logs.clear()

                ctrl.enqueue_render("video", "cancel_s1", lambda: _run_job(1))
                self.assertTrue(ctrl.wait_idle(timeout=5.0))

                client = TestClient(studio_app.app)
                api_items = {it["title"]: it for it in client.get("/api/history").json()["items"]}

            self.assertTrue(any("阶段 2 像素超分已取消" in m for m in s2_logs), s2_logs)
            self.assertFalse(any("像素超分失败" in m for m in s2_logs), s2_logs)

            reloaded = {it["title"]: it for it in TaskHistoryStore(root / "hist_cancel.json").list_items()}
            for store_map in (reloaded, api_items):
                c2 = store_map["cancel_s2"]
                self.assertEqual(c2["status"], "canceled")
                self.assertTrue(Path(c2["preserved_stage1_path"]).is_file())
                self.assertEqual(Path(c2["preserved_stage1_path"]).read_bytes(), src.read_bytes())
                self.assertTrue(c2["preserved_stage1_url"].startswith("/outputs/videos/"))
                self.assertTrue(c2["preserved_stage1_name"])

                c1 = store_map["cancel_s1"]
                self.assertEqual(c1["status"], "canceled")
                self.assertFalse(c1.get("preserved_stage1_path"))
                self.assertFalse(c1.get("preserved_stage1_url"))
                self.assertFalse(c1.get("preserved_stage1_name"))

    # ------------------------------------------------------------------
    # Round-6 P1: Real compiled standalone upscale RelayVSR chunking across all 4 paths
    # ------------------------------------------------------------------
    def test_round6_p1_real_compiled_upscale_relayvsr_chunking_all_four_paths(self) -> None:
        from studio.schemas import UpscaleReq

        ffmpeg = _ff_bin("ffmpeg")
        ffprobe = _ff_bin("ffprobe")
        if not ffmpeg or not ffprobe:
            self.skipTest("ffmpeg/ffprobe required")

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            out_dir = root / "outputs"
            out_dir.mkdir()
            src18 = root / "src18.mp4"
            src50 = root / "src50.mp4"
            _make_synthetic_video(src18, video_sec=18.0, fps=24, audio_secs=(18.0,))
            _make_synthetic_video(src50, video_sec=50.0, fps=24, audio_secs=(50.0,))

            fake_scan = {
                "available_upscalers": [
                    {"filename": "relayvsr_x2.safetensors", "family": "relayvsr", "scale_factor": 2},
                ],
                "available_upscaler_vaes": [
                    {"filename": "relayvsr_x2_vae.safetensors", "family": "relayvsr", "scale_factor": 2},
                ],
            }
            cfg = {"models_dir": str(root), "vram_budget_mode": "recommended", "preview_mode": "off"}

            def _run_upscale_case(
                *,
                src: Path,
                out_name: str,
                tela_ver: str,
                streaming: bool,
                chunk_mode: str,
                chunk_sec: float,
                overlap: int,
            ):
                doc = {
                    "tela_exists": True,
                    "tela_version": tela_ver,
                    "tela_caps": {"upscaler": True, "relayvsr_x4": True, "relayvsr_streaming": streaming},
                    "gpu_cc": 89,
                    "vram_total_gb": 24.0,
                    "vram_free_gb": 20.0,
                    "gpu_device": 0,
                    "gpu_count": 1,
                }
                req = UpscaleReq(
                    input_path=str(src),
                    upscaler="relayvsr",
                    scale=2.0,
                    out_name=out_name,
                    relayvsr_chunk_mode=chunk_mode,
                    relayvsr_chunk_sec=chunk_sec,
                    relayvsr_chunk_overlap_frames=overlap,
                )
                in_frames_seen: list[int] = []
                logs: list[str] = []
                seen_cmds: list[list[str]] = []

                class _FakeTasks:
                    def log(self, m: str) -> None:
                        logs.append(m)

                    def last_tela_error(self) -> str:
                        return ""

                    def run_cmd(self, cmd, **kw):
                        seen_cmds.append(list(cmd))
                        in_p = Path(cmd[cmd.index("-i") + 1])
                        out_p = Path(cmd[cmd.index("-o") + 1])
                        in_frames_seen.append(int(probe_media_file(in_p).get("nb_frames") or 0))
                        out_p.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(in_p, out_p)
                        return 0

                with (
                    patch.object(studio_app, "OUTPUT_DIR", out_dir),
                    patch.object(studio_app, "TASKS", _FakeTasks()),
                    patch.object(studio_app, "find_tool", side_effect=_ff_bin),
                    patch.object(studio_app, "probe_media_file", side_effect=probe_media_file),
                    patch.object(studio_app, "scan_models_directory", return_value=fake_scan),
                    patch("studio.services.generation_runner._enforce_worker_integrity"),
                    patch("studio.services.generation_runner._safe_tela_io_dir", return_value=root),
                    patch("studio.services.generation_runner._write_output_meta"),
                    patch("studio.services.generation_runner._refresh_doc_if_queued_stale", side_effect=lambda _c, d: d),
                ):
                    res = generation_runner._worker_gen_upscale(req, cfg, doc, requested_seed=42)
                out_meta = probe_media_file(Path(res["path"]))
                return in_frames_seen, seen_cmds, out_meta, logs

            # 1) Manual 5s, overlap 0 on 0.5.20 (real compiled `render` cmd) -> 4 calls [120, 120, 120, 72]
            fr1, cmds1, m1, logs1 = _run_upscale_case(
                src=src18, out_name="m_0520.mp4", tela_ver="0.5.20", streaming=False,
                chunk_mode="custom", chunk_sec=5.0, overlap=0,
            )
            self.assertEqual(cmds1[0][1], "render", cmds1[0])
            self.assertEqual(fr1, [120, 120, 120, 72], logs1)
            self.assertEqual(m1["nb_frames"], 432, m1)
            self.assertTrue(m1["has_audio"], m1)
            self.assertGreaterEqual(m1["duration"], 17.5, m1)

            # 2) Manual 5s, overlap 4 on 0.5.26 -> 4 calls [120, 124, 124, 76], deduped to 432
            fr2, cmds2, m2, logs2 = _run_upscale_case(
                src=src18, out_name="m_0526_ov4.mp4", tela_ver="0.5.26", streaming=True,
                chunk_mode="custom", chunk_sec=5.0, overlap=4,
            )
            self.assertEqual(cmds2[0][1], "render", cmds2[0])
            self.assertEqual(fr2, [120, 124, 124, 76], logs2)
            self.assertEqual(m2["nb_frames"], 432, m2)
            self.assertTrue(m2["has_audio"], m2)
            self.assertGreaterEqual(m2["duration"], 17.5, m2)

            # 3) Off mode -> single pass [432]
            fr3, _cmds3, m3, logs3 = _run_upscale_case(
                src=src18, out_name="m_off.mp4", tela_ver="0.5.20", streaming=False,
                chunk_mode="off", chunk_sec=5.0, overlap=0,
            )
            self.assertEqual(fr3, [432], logs3)
            self.assertEqual(m3["nb_frames"], 432, m3)
            self.assertTrue(m3["has_audio"], m3)

            # 4) Legacy auto chunking on 0.5.20 for 50s video -> 2 segments summing to 1200 frames + audio
            fr4, _cmds4, m4, logs4 = _run_upscale_case(
                src=src50, out_name="auto_0520.mp4", tela_ver="0.5.20", streaming=False,
                chunk_mode="auto", chunk_sec=30.0, overlap=0,
            )
            self.assertGreaterEqual(len(fr4), 2, f"expected legacy auto chunking; fr={fr4} logs={logs4}")
            self.assertEqual(m4["nb_frames"], 1200, m4)
            self.assertTrue(m4["has_audio"], m4)
            self.assertGreaterEqual(m4["duration"], 49.5, m4)

            # 5) Modern native O(1) streaming on 0.5.26 for 50s video -> single pass [1200]
            fr5, _cmds5, m5, logs5 = _run_upscale_case(
                src=src50, out_name="auto_0526.mp4", tela_ver="0.5.26", streaming=True,
                chunk_mode="auto", chunk_sec=30.0, overlap=0,
            )
            self.assertEqual(fr5, [1200], logs5)
            self.assertTrue(any("原生 O(1) 流式 RelayVSR" in m for m in logs5), logs5)
            self.assertEqual(m5["nb_frames"], 1200, m5)

            # 6) Guard: generation `render` command with checkpoint/prompt is NEVER mistaken for standalone upscale
            gen_cmd = [
                "tela.exe", "render", "--checkpoint", "h3.safetensors",
                "-i", str(src18), "-p", "@prompt.txt", "--upscaler", "relayvsr:2", "-o", str(out_dir / "g.mp4"),
            ]
            self.assertEqual(generation_runner._locate_relayvsr_io_indices(gen_cmd), (False, -1, -1))
            unannotated_up_cmd = [
                "tela.exe", "render", "-i", str(src18), "--upscaler", "relayvsr:2", "-o", str(out_dir / "u.mp4"),
            ]
            self.assertEqual(generation_runner._locate_relayvsr_io_indices(unannotated_up_cmd), (True, 3, 7))

    # ------------------------------------------------------------------
    # Round-6 multi-audio protection: verify ALL audio streams in Stage-2
    # ------------------------------------------------------------------
    def test_round6_multi_audio_stage2_verification(self) -> None:
        from studio.compilers.solver_guards import _build_chained_post_upscale_cmd

        ffmpeg = _ff_bin("ffmpeg")
        ffprobe = _ff_bin("ffprobe")
        if not ffmpeg or not ffprobe:
            self.skipTest("ffmpeg/ffprobe required")

        def _make_multi_av(dst: Path, *, size: str, v_sec: float, a_durs: tuple[float, ...]) -> None:
            cmd = [
                ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                "-f", "lavfi", "-i", f"testsrc2=size={size}:rate=24:duration={v_sec}",
            ]
            for idx, ad in enumerate(a_durs):
                cmd += ["-f", "lavfi", "-i", f"sine=frequency={440 + idx * 220}:duration={ad}"]
            cmd += ["-map", "0:v"]
            for idx in range(len(a_durs)):
                cmd += ["-map", f"{idx + 1}:a"]
            cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p"]
            if a_durs:
                cmd += ["-c:a", "aac"]
            else:
                cmd += ["-an"]
            cmd.append(str(dst))
            subprocess.run(cmd, check=True)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            s1_18_18 = root / "s1_18_18.mp4"
            s2_18_18 = root / "s2_18_18.mp4"
            s2_18_only = root / "s2_18_only.mp4"
            s2_18_3 = root / "s2_18_3.mp4"
            s1_18_3 = root / "s1_18_3.mp4"
            s2_noa = root / "s2_noa.mp4"
            _make_multi_av(s1_18_18, size="128x96", v_sec=18.0, a_durs=(18.0, 18.0))
            _make_multi_av(s2_18_18, size="256x192", v_sec=18.0, a_durs=(18.0, 18.0))
            _make_multi_av(s2_18_only, size="256x192", v_sec=18.0, a_durs=(18.0,))
            _make_multi_av(s2_18_3, size="256x192", v_sec=18.0, a_durs=(18.0, 3.0))
            _make_multi_av(s1_18_3, size="128x96", v_sec=18.0, a_durs=(18.0, 3.0))
            _make_multi_av(s2_noa, size="256x192", v_sec=18.0, a_durs=())

            cases = [
                ("keep_both_18", s1_18_18, s2_18_18, True, False),
                ("drop_track2", s1_18_18, s2_18_only, False, False),
                ("truncate_track2", s1_18_18, s2_18_3, False, False),
                ("short_track2_match", s1_18_3, s2_18_3, True, False),
                ("explicit_no_audio", s1_18_18, s2_noa, True, True),
            ]
            for name, s1_src, s2_src, expect_ok, no_audio_flag in cases:
                stage2_tmp = root / f"{name}_stage2_tmp.mp4"
                out_path = root / f"{name}_out.mp4"
                post_cmd = _build_chained_post_upscale_cmd(
                    stage2_in_str=str(stage2_tmp),
                    final_out_str=str(out_path),
                    upscaler_spec="relayvsr:2",
                    models_args=[],
                    doc={},
                    cfg={},
                    vram_budget="",
                    ram_flags=[],
                    gpu_limit=0,
                    crf=16,
                    pix_fmt="yuv420p",
                )
                if no_audio_flag:
                    post_cmd.append("--no-audio")
                logs: list[str] = []

                class _FakeTasks:
                    def log(self, m: str) -> None:
                        logs.append(m)

                    def run_cmd(self, cmd, **kw):
                        if cmd == ["stage1"]:
                            shutil.copyfile(s1_src, stage2_tmp)
                            return 0
                        shutil.copyfile(s2_src, out_path)
                        return 0

                plan = {
                    "cmd": ["stage1"],
                    "post_upscale_cmd": post_cmd,
                    "stage2_tmp_path": str(stage2_tmp),
                }
                with (
                    patch.object(studio_app, "TASKS", _FakeTasks()),
                    patch("studio.services.generation_runner._enforce_worker_integrity"),
                ):
                    rc = generation_runner._execute_planned_tela_cmds(plan, {}, out_path, out_path, False)

                if expect_ok:
                    self.assertEqual(rc, 0, f"{name} should pass; logs={logs}")
                    self.assertEqual(plan.get("_stage2_verify_status"), "verified", name)
                    self.assertTrue(out_path.is_file(), name)
                    self.assertFalse(stage2_tmp.exists(), name)
                else:
                    self.assertNotEqual(rc, 0, f"{name} must fail; logs={logs}")
                    self.assertEqual(plan.get("_stage2_verify_status"), "invalid", name)
                    self.assertFalse(out_path.exists(), name)
                    saved_p = Path(plan.get("_preserved_stage1_path") or "")
                    self.assertTrue(saved_p.is_file(), f"{name} must preserve Stage-1; logs={logs}")
                    self.assertEqual(saved_p.read_bytes(), s1_src.read_bytes(), name)

    # ------------------------------------------------------------------
    # Round-7 P2: Legacy chunked Stage-2 with audio longer than video (50s v + 57s a)
    # ------------------------------------------------------------------
    def test_round7_p2_legacy_chunked_stage2_long_audio_intersection(self) -> None:
        from studio.compilers.solver_guards import _build_chained_post_upscale_cmd
        from studio.core.hardware_doctor import compute_tela_capabilities

        ffmpeg = _ff_bin("ffmpeg")
        ffprobe = _ff_bin("ffprobe")
        if not ffmpeg or not ffprobe:
            self.skipTest("ffmpeg/ffprobe required")

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            s1_src = root / "s1_v50_a57.mp4"
            subprocess.run(
                [
                    ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                    "-f", "lavfi", "-i", "testsrc2=size=128x96:rate=24:duration=50",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=57",
                    "-map", "0:v", "-map", "1:a",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                    str(s1_src),
                ],
                check=True,
            )

            # 1) Legacy 0.5.20 auto chunking -> mux caps audio to ~50s -> MUST pass & clean stage1
            stage2_tmp_ok = root / "ok_stage2_tmp.mp4"
            out_ok = root / "ok_out.mp4"
            post_cmd_ok = _build_chained_post_upscale_cmd(
                stage2_in_str=str(stage2_tmp_ok),
                final_out_str=str(out_ok),
                upscaler_spec="relayvsr:2",
                models_args=[],
                doc={},
                cfg={},
                vram_budget="",
                ram_flags=[],
                gpu_limit=0,
                crf=16,
                pix_fmt="yuv420p",
            )
            seen_frames: list[int] = []
            logs_ok: list[str] = []

            class _FakeLegacyTasks:
                def log(self, m: str) -> None:
                    logs_ok.append(m)

                def run_cmd(self, cmd, **kw):
                    if cmd == ["stage1"]:
                        shutil.copyfile(s1_src, stage2_tmp_ok)
                        return 0
                    in_f = Path(cmd[cmd.index("-i") + 1])
                    out_f = Path(cmd[cmd.index("-o") + 1])
                    m = studio_app.probe_media_file(in_f)
                    seen_frames.append(int(m.get("nb_frames") or 0))
                    subprocess.run(
                        [
                            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                            "-i", str(in_f), "-vf", "scale=256:192",
                            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-an",
                            str(out_f),
                        ],
                        check=True,
                    )
                    return 0

            plan_ok = {
                "cmd": ["stage1"],
                "post_upscale_cmd": post_cmd_ok,
                "post_upscale_meta": {"is_standalone": True, "is_relayvsr": True},
                "stage2_tmp_path": str(stage2_tmp_ok),
                "effective": {"tela_version": "0.5.20"},
            }
            caps_0520 = compute_tela_capabilities("0.5.20", probe_cli=False)
            with (
                patch.object(studio_app, "TASKS", _FakeLegacyTasks()),
                patch("studio.services.generation_runner._enforce_worker_integrity"),
            ):
                rc_ok = generation_runner._execute_planned_tela_cmds(
                    plan_ok, {}, out_ok, out_ok, False, tela_caps=caps_0520, relayvsr_chunk_mode="auto"
                )
            self.assertEqual(rc_ok, 0, f"legacy chunked 50s+57s must pass; logs={logs_ok}")
            self.assertEqual(seen_frames, [720, 480], logs_ok)
            self.assertEqual(plan_ok.get("_stage2_verify_status"), "verified", logs_ok)
            self.assertTrue(out_ok.is_file(), logs_ok)
            self.assertFalse(stage2_tmp_ok.exists(), logs_ok)

            # 2) Same 50s+57s input but output audio truncated to 40s under chunked cap=50s -> MUST fail & preserve stage1
            out_trunc40 = root / "trunc40_out.mp4"
            subprocess.run(
                [
                    ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                    "-f", "lavfi", "-i", "testsrc2=size=256x192:rate=24:duration=50",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=40",
                    "-map", "0:v", "-map", "1:a",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                    str(out_trunc40),
                ],
                check=True,
            )
            st_trunc, err_trunc = generation_runner._verify_stage2_output_media(
                out_trunc40, s1_src, expect_audio=True, audio_cap_sec=50.0
            )
            self.assertEqual(st_trunc, "invalid", f"40s audio under 50s cap must be rejected: {err_trunc}")

            # Also verify full executor rejects 40s truncated audio and preserves Stage-1 byte-for-byte
            stage2_tmp_bad = root / "bad_stage2_tmp.mp4"
            out_bad = root / "bad_out.mp4"
            post_cmd_bad = _build_chained_post_upscale_cmd(
                stage2_in_str=str(stage2_tmp_bad),
                final_out_str=str(out_bad),
                upscaler_spec="relayvsr:2",
                models_args=[],
                doc={},
                cfg={},
                vram_budget="",
                ram_flags=[],
                gpu_limit=0,
                crf=16,
                pix_fmt="yuv420p",
            )
            logs_bad: list[str] = []

            class _FakeBadTasks:
                def log(self, m: str) -> None:
                    logs_bad.append(m)

                def run_cmd(self, cmd, **kw):
                    if cmd == ["stage1"]:
                        shutil.copyfile(s1_src, stage2_tmp_bad)
                        return 0
                    return 0

            def _fake_chunked_trunc(cmd, **kw):
                chunk_info = kw.get("chunk_exec_info")
                if chunk_info is not None:
                    chunk_info["chunked"] = True
                    chunk_info["audio_cap_sec"] = 50.0
                shutil.copyfile(out_trunc40, out_bad)
                return 0

            plan_bad = {
                "cmd": ["stage1"],
                "post_upscale_cmd": post_cmd_bad,
                "post_upscale_meta": {"is_standalone": True, "is_relayvsr": True},
                "stage2_tmp_path": str(stage2_tmp_bad),
                "effective": {"tela_version": "0.5.20"},
            }
            with (
                patch.object(studio_app, "TASKS", _FakeBadTasks()),
                patch("studio.services.generation_runner._enforce_worker_integrity"),
                patch("studio.services.generation_runner._run_tela_cmd_with_relayvsr_chunking", side_effect=_fake_chunked_trunc),
            ):
                rc_bad = generation_runner._execute_planned_tela_cmds(
                    plan_bad, {}, out_bad, out_bad, False, tela_caps=caps_0520, relayvsr_chunk_mode="auto"
                )
            self.assertNotEqual(rc_bad, 0, f"40s truncated audio must fail; logs={logs_bad}")
            self.assertEqual(plan_bad.get("_stage2_verify_status"), "invalid", logs_bad)
            self.assertFalse(out_bad.exists(), logs_bad)
            saved_p = Path(plan_bad.get("_preserved_stage1_path") or "")
            self.assertTrue(saved_p.is_file(), f"Stage-1 must be preserved; logs={logs_bad}")
            self.assertEqual(saved_p.read_bytes(), s1_src.read_bytes())


if __name__ == "__main__":
    unittest.main()
