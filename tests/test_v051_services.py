# -*- coding: utf-8 -*-
"""Unit & integration tests for v0.5.1 backend services, schemas, and routes:
- PR #50: /api/thumb thumbnail cache & gallery/upload thumb_url
- PR #52: /api/gallery/star, starred_only filter, elapsed_sec backfill, delete cleanup
- PR #51 + PR #52: Unified CompletionNotify (chime + Windows Toast anti-clash) & AutoShutdown
- Issue #53 + PR #51: Swap <Picture 2..7> role tags, swap_scene_note & _snap_mp(0.1)
"""

from __future__ import annotations

import base64
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch
import wave

from fastapi.testclient import TestClient

try:
    from PIL import Image
except ImportError:  # pragma: no cover - embedded Python bundle may omit Pillow
    Image = None


def _write_test_jpeg(path: Path, size: tuple[int, int] = (200, 120), color: tuple[int, int, int] = (10, 20, 30)) -> None:
    if Image is not None:
        Image.new("RGB", size, color).save(path, format="JPEG")
        return
    path.write_bytes(b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9")


def _png_bytes(size: tuple[int, int] = (640, 480), color: tuple[int, int, int] = (50, 100, 150)) -> bytes:
    if Image is not None:
        buf = BytesIO()
        Image.new("RGB", size, color).save(buf, format="PNG")
        return buf.getvalue()
    return base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+X2dIAAAAASUVORK5CYII="
    )

from studio import app as studio_app
from studio import schemas
from studio.core import config_store
from studio.services import auto_shutdown as sd_mod
from studio.services import comfy_llm, generation_runner, media_gallery
from studio.services import completion_notify as cn_mod
from studio.task_queue import BatchQueueController, TaskHistoryStore


class ThumbnailCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        self.td = TemporaryDirectory()
        self.out_dir = Path(self.td.name) / "outputs"
        for sub in ("swaps", "videos", "images", "upscales", "uploads", "cache"):
            (self.out_dir / sub).mkdir(parents=True, exist_ok=True)
        self.client = TestClient(studio_app.app)

    def tearDown(self) -> None:
        self.td.cleanup()

    def test_resolve_thumb_source_rejects_traversal_cache_tmp_and_outside_paths(self) -> None:
        (self.out_dir / "images" / "ok.png").write_bytes(b"img")
        (self.out_dir / "cache" / "secret.jpg").write_bytes(b"c")
        (self.out_dir / "images" / "_tmp").mkdir(parents=True, exist_ok=True)
        (self.out_dir / "images" / "_tmp" / "tmp.png").write_bytes(b"t")

        with patch.object(studio_app, "OUTPUT_DIR", self.out_dir):
            # Accepted paths: /outputs/<bucket>/<rel> and <bucket>/<rel>
            p1 = media_gallery._resolve_thumb_source("/outputs/images/ok.png")
            p2 = media_gallery._resolve_thumb_source("images/ok.png")
            self.assertEqual(p1, (self.out_dir / "images" / "ok.png").resolve())
            self.assertEqual(p2, p1)

            bad_cases = (
                "",
                "../studio_config.json",
                "/outputs/../studio_config.json",
                "/outputs/images/../cache/secret.jpg",
                "/outputs/cache/thumbs/abc.jpg",
                "cache/secret.jpg",
                "/outputs/images/_tmp/tmp.png",
                "images/_tmp/tmp.png",
                "/etc/passwd",
                r"C:\Windows\System32\drivers\etc\hosts",
                "/outputs/unknown_bucket/ok.png",
                "images",
            )
            for bad in bad_cases:
                resp = self.client.get("/api/thumb", params={"src": bad})
                self.assertEqual(resp.status_code, 400, f"expected 400 for {bad!r}, got {resp.status_code}")

            resp_missing = self.client.get("/api/thumb", params={"src": "/outputs/images/missing.png"})
            self.assertEqual(resp_missing.status_code, 404)

    @unittest.skipIf(Image is None, "Pillow not installed")
    def test_thumb_image_caching_pillow_and_cache_control(self) -> None:
        img_path = self.out_dir / "images" / "hero_4k.png"
        Image.new("RGBA", (1600, 900), (220, 90, 50, 255)).save(img_path, format="PNG")

        with patch.object(studio_app, "OUTPUT_DIR", self.out_dir):
            r1 = self.client.get("/api/thumb", params={"src": "/outputs/images/hero_4k.png", "w": 360, "v": "1"})
            self.assertEqual(r1.status_code, 200)
            self.assertEqual(r1.headers.get("content-type"), "image/jpeg")
            self.assertEqual(r1.headers.get("cache-control"), "public, max-age=86400")

            thumbs = list((self.out_dir / "cache" / "thumbs").glob("*.jpg"))
            self.assertEqual(len(thumbs), 1)
            with Image.open(thumbs[0]) as th:
                self.assertLessEqual(max(th.size), 360)
                self.assertEqual(th.mode, "RGB")

            # Cache hit skips regeneration
            with patch.object(studio_app, "_generate_thumb_jpeg", side_effect=AssertionError("must use cached thumb")):
                r2 = self.client.get("/api/thumb", params={"src": "images/hero_4k.png", "w": 360, "v": "1"})
                self.assertEqual(r2.status_code, 200)
                self.assertEqual(r2.content, r1.content)

            # Width clamping [96, 960]
            r_small = self.client.get("/api/thumb", params={"src": "images/hero_4k.png", "w": 16})
            self.assertEqual(r_small.status_code, 200)
            r_large = self.client.get("/api/thumb", params={"src": "images/hero_4k.png", "w": 2400})
            self.assertEqual(r_large.status_code, 200)

    def test_thumb_image_ffmpeg_fallback(self) -> None:
        # Pillow failure (or missing Pillow) falls back gracefully to ffmpeg
        broken_img = self.out_dir / "images" / "fallback_test.png"
        broken_img.write_bytes(b"not-a-pillow-image")
        ff_calls: list[list[str]] = []

        def fake_ff_run(cmd, **kw):
            ff_calls.append(list(cmd))
            _write_test_jpeg(Path(cmd[-1]), (200, 120), (10, 20, 30))
            return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

        with patch.object(studio_app, "OUTPUT_DIR", self.out_dir), \
             patch.object(studio_app, "find_tool", return_value="ffmpeg.exe"), \
             patch("studio.services.media_gallery.subprocess.run", side_effect=fake_ff_run):
            r_fb = self.client.get("/api/thumb", params={"src": "/outputs/images/fallback_test.png", "w": 320})
        self.assertEqual(r_fb.status_code, 200)
        self.assertEqual(len(ff_calls), 1)
        self.assertIn("-frames:v", ff_calls[0])

    def test_thumb_video_extraction_seek_fallback_and_pruning(self) -> None:
        vid_path = self.out_dir / "videos" / "clip.mp4"
        vid_path.write_bytes(b"mp4-dummy")
        ff_calls: list[list[str]] = []

        def fake_vid_ff(cmd, **kw):
            ff_calls.append(list(cmd))
            out_file = Path(cmd[-1])
            if "-ss" in cmd and cmd[cmd.index("-ss") + 1] == "0.1":
                # Simulate <0.1s clip failing at 0.1s seek -> fallback to 0
                return SimpleNamespace(returncode=1, stdout=b"", stderr=b"empty")
            _write_test_jpeg(out_file, (320, 180), (40, 80, 160))
            return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

        with patch.object(studio_app, "OUTPUT_DIR", self.out_dir), \
             patch.object(studio_app, "find_tool", return_value="ffmpeg.exe"), \
             patch("studio.services.media_gallery.subprocess.run", side_effect=fake_vid_ff):
            resp = self.client.get("/api/thumb", params={"src": "/outputs/videos/clip.mp4", "w": 320})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("content-type"), "image/jpeg")
        self.assertEqual(len(ff_calls), 2)
        self.assertIn("0.1", ff_calls[0])
        self.assertIn("0", ff_calls[1])
        self.assertIn("scale='min(320,iw)':-2", ff_calls[1])

        # Verify cache pruning above 1500 files
        cache_dir = self.out_dir / "cache" / "thumbs"
        for i in range(1505):
            f = cache_dir / f"old_{i:04d}.jpg"
            f.write_bytes(b"x")
            os.utime(f, (1000 + i, 1000 + i))
        media_gallery._prune_thumb_cache_if_needed(cache_dir)
        remaining = list(cache_dir.glob("*.jpg"))
        self.assertLessEqual(len(remaining), 1500)
        self.assertFalse((cache_dir / "old_0000.jpg").exists())
        self.assertTrue((cache_dir / "old_1504.jpg").exists())

    def test_upload_and_gallery_include_thumb_url(self) -> None:
        raw_png = _png_bytes((640, 480), (50, 100, 150))
        with patch.object(studio_app, "OUTPUT_DIR", self.out_dir):
            up = self.client.post("/api/upload", files={"file": ("sample.png", raw_png, "image/png")})
            self.assertEqual(up.status_code, 200)
            up_data = up.json()
            self.assertIn("thumb_url", up_data)
            self.assertTrue(up_data["thumb_url"].startswith("/api/thumb?src="))

            # Gallery items also get thumb_url
            (self.out_dir / "images" / "gal_demo.png").write_bytes(raw_png)
            gal = self.client.get("/api/gallery?kind=image").json()
            self.assertEqual(len(gal["items"]), 1)
            self.assertTrue(gal["items"][0]["thumb_url"].startswith("/api/thumb?src="))


class GalleryStarAndElapsedTests(unittest.TestCase):
    def test_star_toggle_filter_elapsed_backfill_and_delete_cleanup(self) -> None:
        with TemporaryDirectory() as td:
            root = Path(td)
            out = root / "outputs"
            for sub in ("swaps", "videos", "images", "upscales"):
                (out / sub).mkdir(parents=True)
            v1 = out / "videos" / "vid_a.mp4"
            v2 = out / "videos" / "vid_b.mp4"
            v1.write_bytes(b"mp4-a")
            v2.write_bytes(b"mp4-b")
            (out / "videos" / "vid_a.meta.json").write_text(
                json.dumps({"kind": "video", "created_at": "2026-12-15T07:00:00", "size": "1280x544"}),
                encoding="utf-8",
            )
            hist_store = TaskHistoryStore(root / "studio_task_history.json", max_items=20)
            hist_store.prepend({
                "id": "h1",
                "kind": "video",
                "status": "done",
                "output_path": str(v1),
                "output_name": "vid_a.mp4",
                "output_rel": "vid_a.mp4",
                "elapsed_sec": 312.5,
                "elapsed_text": "5 分 12 秒",
            })

            client = TestClient(studio_app.app)
            with patch.object(studio_app, "ROOT_DIR", root), \
                 patch.object(studio_app, "OUTPUT_DIR", out), \
                 patch.object(studio_app, "TASK_HISTORY", hist_store):
                gal0 = client.get("/api/gallery?kind=video").json()
                by_name = {it["name"]: it for it in gal0["items"]}
                self.assertFalse(by_name["vid_a.mp4"]["starred"])
                self.assertAlmostEqual(by_name["vid_a.mp4"]["elapsed_sec"], 312.5, places=1)
                self.assertEqual(by_name["vid_a.mp4"]["elapsed_text"], "5 分 12 秒")

                # Security checks
                self.assertEqual(
                    client.post("/api/gallery/star", json={"kind": "video", "rel": "../vid_a.mp4"}).status_code,
                    400,
                )
                self.assertEqual(
                    client.post("/api/gallery/star", json={"kind": "bogus", "rel": "vid_a.mp4"}).status_code,
                    400,
                )
                self.assertEqual(
                    client.post("/api/gallery/star", json={"kind": "video", "rel": "missing.mp4"}).status_code,
                    404,
                )

                # Toggle star ON (without explicit starred bool)
                st_on = client.post("/api/gallery/star", json={"kind": "video", "rel": "vid_a.mp4"}).json()
                self.assertTrue(st_on["ok"])
                self.assertTrue(st_on["starred"])

                stars_file = root / "studio_gallery_stars.json"
                self.assertTrue(stars_file.is_file())
                stars_json = json.loads(stars_file.read_text(encoding="utf-8"))
                self.assertIn("video:vid_a.mp4", stars_json)

                # starred_only=True filters gallery
                gal_starred = client.get("/api/gallery?kind=video&starred_only=true").json()
                self.assertEqual([x["name"] for x in gal_starred["items"]], ["vid_a.mp4"])

                # Deleting item removes star entry automatically
                del_resp = client.post(
                    "/api/gallery/delete",
                    json={"kind": "video", "name": "vid_a.mp4", "rel": "vid_a.mp4"},
                )
                self.assertEqual(del_resp.status_code, 200)
                stars_after = json.loads(stars_file.read_text(encoding="utf-8"))
                self.assertEqual(stars_after, {})


class CompletionNotifyTests(unittest.TestCase):
    def test_video_done_wav_is_valid_16bit_pcm_chime(self) -> None:
        wav_path = Path(__file__).resolve().parents[1] / "studio" / "static" / "video_done.wav"
        self.assertTrue(wav_path.is_file())
        with wave.open(str(wav_path), "rb") as wf:
            self.assertEqual(wf.getnchannels(), 1)
            self.assertEqual(wf.getsampwidth(), 2)
            self.assertGreaterEqual(wf.getframerate(), 22050)
            self.assertGreater(wf.getnframes(), 10000)

    def test_toast_xml_anti_clash_silent_and_escaping(self) -> None:
        xml_silent = cn_mod.build_windows_toast_xml('Done <1> & "2"', ["Line <A>"], duration="long", silent=True)
        self.assertIn('duration="long"', xml_silent)
        self.assertIn("&lt;1&gt; &amp; \"2\"", xml_silent)
        self.assertIn('<audio silent="true"/>', xml_silent)
        self.assertNotIn("Notification.Default", xml_silent)

        xml_loud = cn_mod.build_windows_toast_xml("Done", ["Body"], duration="long", silent=False)
        self.assertNotIn('silent="true"', xml_loud)
        self.assertIn("Notification.Default", xml_loud)

    def test_unified_chime_toast_anti_clash_and_manual_cancel_suppression(self) -> None:
        wav_path = Path(__file__).resolve().parents[1] / "studio" / "static" / "video_done.wav"
        mock_winsound = MagicMock()
        mock_winsound.SND_FILENAME = 1
        mock_winsound.SND_NODEFAULT = 2
        ps_cmds: list[list[str]] = []

        def fake_sub_run(cmd, **kw):
            ps_cmds.append(list(cmd))
            return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

        ctrl = cn_mod.CompletionNotifyController(
            on_change=None,
            on_log=None,
            platform_name="nt",
            sound_path=wav_path,
            async_dispatch=False,
        )

        # 1. Manual cancel with 0 done & 0 failed MUST stay completely silent & send NO toast
        with patch.dict(sys.modules, {"winsound": mock_winsound}), \
             patch("studio.services.completion_notify.subprocess.run", side_effect=fake_sub_run):
            res_cancel = ctrl.on_task_finished(
                {"id": "c1", "kind": "video", "status": "canceled", "title": "V0", "elapsed_sec": 3.0},
                {"active": None, "pending_count": 0, "paused": False, "system_busy": False},
                cfg={"queue_notify_desktop": True, "queue_notify_sound": True},
            )
        self.assertIsNone(res_cancel)
        mock_winsound.PlaySound.assert_not_called()
        self.assertEqual(ps_cmds, [])

        # 2. Multi-task cycle: task 1 done while pending_count=1 -> wait; task 2 done & drains -> fire BOTH with <audio silent="true"/>
        with patch.dict(sys.modules, {"winsound": mock_winsound}), \
             patch("studio.services.completion_notify.ensure_windows_aumid", return_value="TelaStudio.Desktop"), \
             patch("studio.services.completion_notify.subprocess.run", side_effect=fake_sub_run):
            mid = ctrl.on_task_finished(
                {"id": "t1", "kind": "image", "status": "done", "title": "Img 1", "elapsed_sec": 12.0},
                {"active": None, "pending_count": 1, "paused": False, "system_busy": False},
                cfg={"queue_notify_desktop": True, "queue_notify_sound": True},
            )
            self.assertIsNone(mid)
            end = ctrl.on_task_finished(
                {"id": "t2", "kind": "video", "status": "done", "title": "Vid 2", "elapsed_sec": 48.0},
                {"active": None, "pending_count": 0, "paused": False, "system_busy": False},
                cfg={"queue_notify_desktop": True, "queue_notify_sound": True},
            )
            # Wait briefly for chime executor
            ctrl._sound_executor.submit(lambda: None).result(timeout=2.0)

        self.assertIsNotNone(end)
        self.assertEqual(end["last_done_count"], 2)
        self.assertEqual(end["last_failed_count"], 0)
        self.assertEqual(end["last_elapsed_sec"], 60.0)
        self.assertEqual(end["last_kind"], "video")
        self.assertEqual(end["last_task_title"], "Vid 2")
        mock_winsound.PlaySound.assert_called_once()
        self.assertEqual(mock_winsound.PlaySound.call_args.args[1], 1 | 2)

        self.assertEqual(len(ps_cmds), 1)
        self.assertIn("-NoProfile", ps_cmds[0])
        self.assertIn("-NonInteractive", ps_cmds[0])
        self.assertIn("-EncodedCommand", ps_cmds[0])
        enc_idx = ps_cmds[0].index("-EncodedCommand") + 1
        ps_decoded = base64.b64decode(ps_cmds[0][enc_idx]).decode("utf-16-le")
        # Extract XML base64 from PS script and verify silent="true" anti-clash
        import re as _re
        m_xml = _re.search(r"FromBase64String\('([A-Za-z0-9+/=]+)'\)", ps_decoded)
        self.assertIsNotNone(m_xml)
        toast_xml = base64.b64decode(m_xml.group(1)).decode("utf-8")
        self.assertIn('<audio silent="true"/>', toast_xml)

    def test_settings_persistence_and_notify_test_endpoint(self) -> None:
        with TemporaryDirectory() as td:
            cfg_file = Path(td) / "studio_config.json"
            client = TestClient(studio_app.app)
            with patch.object(studio_app, "CONFIG_FILE", cfg_file):
                cfg0 = config_store.load_config()
                self.assertFalse(cfg0["queue_notify_desktop"])
                self.assertTrue(cfg0["queue_notify_sound"])

                resp = client.post(
                    "/api/settings",
                    json={"queue_notify_desktop": True, "queue_notify_sound": False},
                )
                self.assertEqual(resp.status_code, 200)
                data = resp.json()
                self.assertTrue(data["config"]["queue_notify_desktop"])
                self.assertFalse(data["config"]["queue_notify_sound"])

                reloaded = config_store.load_config()
                self.assertTrue(reloaded["queue_notify_desktop"])
                self.assertFalse(reloaded["queue_notify_sound"])

        sent_tests: list[str] = []
        fake_notify = SimpleNamespace(send_test=lambda kind="both": sent_tests.append(kind) or {"ok": True, "kind": kind})
        with patch.object(studio_app, "COMPLETION_NOTIFY", fake_notify):
            r_both = client.post("/api/notify/test")
            self.assertEqual(r_both.status_code, 200)
            r_sound = client.post("/api/notify/test", json={"kind": "sound"})
            self.assertEqual(r_sound.status_code, 200)
            r_desk = client.post("/api/notify/test?kind=desktop")
            self.assertEqual(r_desk.status_code, 200)
        self.assertEqual(sent_tests, ["both", "sound", "desktop"])


class AutoShutdownTests(unittest.TestCase):
    def test_arm_drain_1190_retry_manual_cancel_and_cancel_endpoint(self) -> None:
        cmds: list[list[str]] = []

        def fake_run(cmd, **kw):
            cmds.append(list(cmd))
            if cmd[:2] == ["shutdown", "/s"] and sum(1 for c in cmds if c[:2] == ["shutdown", "/s"]) == 1:
                return SimpleNamespace(returncode=1190, stdout=b"", stderr=b"already scheduled")
            if cmd[:2] == ["shutdown", "/a"]:
                return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")
            return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

        now = [1000.0]
        ctrl = sd_mod.AutoShutdownController(
            enabled=False,
            delay_sec=180,
            on_change=None,
            on_log=None,
            now_fn=lambda: now[0],
            platform_name="nt",
        )
        client = TestClient(studio_app.app)

        with patch("studio.services.auto_shutdown.subprocess.run", side_effect=fake_run), \
             patch.object(studio_app, "AUTO_SHUTDOWN", ctrl):
            # 1. GET & POST /api/queue/auto-shutdown (arm with clamp test)
            g0 = client.get("/api/queue/auto-shutdown").json()
            self.assertFalse(g0["enabled"])
            self.assertFalse(g0["countdown_active"])

            p_arm = client.post("/api/queue/auto-shutdown", json={"enabled": True, "delay_sec": 300}).json()
            self.assertTrue(p_arm["ok"])
            self.assertTrue(p_arm["auto_shutdown"]["enabled"])
            self.assertEqual(p_arm["auto_shutdown"]["delay_sec"], 300)

            # 2. Manual cancel stops queue -> MUST NOT trigger shutdown
            res_manual = ctrl.on_task_finished(
                {"id": "t0", "status": "canceled", "title": "Stopped", "error": "任务已手动取消"},
                {"active": None, "pending_count": 0, "paused": False, "system_busy": False},
            )
            self.assertIsNone(res_manual)
            self.assertFalse(ctrl.snapshot()["countdown_active"])
            self.assertEqual(cmds, [])

            # 3. Queue drain with completed task -> issues shutdown /s /t 300 /c ... with 1190 retry
            res_done = ctrl.on_task_finished(
                {"id": "t1", "status": "done", "title": "Clip 1", "error": ""},
                {"active": None, "pending_count": 0, "paused": False, "system_busy": False},
            )
            self.assertIsNotNone(res_done)
            self.assertTrue(res_done["countdown_active"])
            self.assertEqual(res_done["reason"], "completed")
            self.assertEqual(res_done["remaining_sec"], 300)
            self.assertEqual([c[:2] for c in cmds], [["shutdown", "/s"], ["shutdown", "/a"], ["shutdown", "/s"]])
            self.assertIn(sd_mod.WINDOWS_SHUTDOWN_COMMENT, cmds[0])

            # 4. Status, /api/task, and /api/queue expose auto_shutdown live countdown
            now[0] += 45.0
            task_state = client.get("/api/task").json()
            self.assertTrue(task_state["auto_shutdown"]["countdown_active"])
            self.assertEqual(task_state["auto_shutdown"]["remaining_sec"], 255)
            q_state = client.get("/api/queue").json()
            self.assertTrue(q_state["auto_shutdown"]["countdown_active"])

            # 5. POST /api/queue/auto-shutdown/cancel issues shutdown /a & disarms enabled=False, countdown_active=False
            c_resp = client.post("/api/queue/auto-shutdown/cancel").json()
            self.assertTrue(c_resp["ok"])
            self.assertFalse(c_resp["auto_shutdown"]["enabled"])
            self.assertFalse(c_resp["auto_shutdown"]["countdown_active"])
            self.assertIsNone(c_resp["auto_shutdown"]["shutdown_at_epoch"])
            self.assertEqual(cmds[-1], ["shutdown", "/a"])

    def test_enqueue_auto_cancels_active_shutdown_and_broadcast_hook_integration(self) -> None:
        with TemporaryDirectory() as td:
            hist_store = TaskHistoryStore(Path(td) / "hist.json", max_items=20)
            shutdown_calls: list[int] = []
            cancel_calls: list[int] = []
            sd_ctrl = sd_mod.AutoShutdownController(
                enabled=True,
                delay_sec=120,
                on_change=None,
                on_log=None,
                exec_shutdown=lambda sec: (shutdown_calls.append(sec) or True, ""),
                exec_cancel=lambda: (cancel_calls.append(1) or True, ""),
                platform_name="nt",
            )
            sent_toasts: list[tuple[str, list[str], bool]] = []
            played_sounds: list[Path] = []
            notify_ctrl = cn_mod.CompletionNotifyController(
                on_change=None,
                on_log=None,
                exec_notify=lambda title, lines, silent: (sent_toasts.append((title, lines, silent)) or True, ""),
                exec_sound=lambda wav: played_sounds.append(wav) or True,
                platform_name="nt",
                async_dispatch=False,
            )
            local_tasks = studio_app.TaskManager()
            ctrl = BatchQueueController(
                hist_store,
                local_tasks.run_queued_render,
                on_queue_change=generation_runner._broadcast_queue_change,
            )

            prev_seq = generation_runner._LAST_BROADCAST_COMP_SEQ
            try:
                with patch.object(studio_app, "TASKS", local_tasks), \
                     patch.object(studio_app, "AUTO_SHUTDOWN", sd_ctrl), \
                     patch.object(studio_app, "COMPLETION_NOTIFY", notify_ctrl), \
                     patch.object(studio_app, "load_config", return_value={"queue_notify_desktop": True, "queue_notify_sound": True}), \
                     patch.object(local_tasks, "log"):
                    ctrl.enqueue_render("video", "Render 1", lambda: {"path": "a.mp4"}, ())
                    self.assertTrue(ctrl.wait_idle(timeout=5.0))
                    self.assertEqual(shutdown_calls, [120])
                    self.assertTrue(sd_ctrl.snapshot()["countdown_active"])
                    self.assertEqual(len(played_sounds), 1)
                    self.assertEqual(len(sent_toasts), 1)
                    self.assertTrue(sent_toasts[0][2])  # silent=True when sound also enabled

                    # Enqueuing another item while countdown is active auto-cancels pending shutdown!
                    ctrl.enqueue_render("video", "Render 2", lambda: {"path": "b.mp4"}, ())
                    self.assertGreaterEqual(len(cancel_calls), 1)
                    self.assertTrue(ctrl.wait_idle(timeout=5.0))
                    self.assertEqual(len(shutdown_calls), 2)
            finally:
                generation_runner._LAST_BROADCAST_COMP_SEQ = prev_seq
                generation_runner._sync_last_broadcast_comp_seq(prev_seq)


class Issue53SwapRolesAndSnapMpTests(unittest.TestCase):
    def test_snap_mp_supports_0_1_draft(self) -> None:
        self.assertEqual(comfy_llm._snap_mp(0.1), "0.1")
        self.assertEqual(comfy_llm._snap_mp(0.12), "0.1")
        self.assertEqual(comfy_llm._snap_mp(0.38), "0.4")

    def test_extra_ref_roles_and_swap_scene_note_in_build_swap_prompt_and_worker(self) -> None:
        self.assertIn("outfit, clothing", comfy_llm.describe_extra_ref_role("outfit"))
        self.assertIn("handheld or interactive prop", comfy_llm.describe_extra_ref_role("prop"))
        self.assertIn("background environment", comfy_llm.describe_extra_ref_role("bg"))
        self.assertIn("graphic symbol", comfy_llm.describe_extra_ref_role("symbol"))
        self.assertIn("facial/hair identity", comfy_llm.describe_extra_ref_role("face"))
        self.assertIn("supplementary outfit/prop/scene", comfy_llm.describe_extra_ref_role("other"))
        self.assertEqual(comfy_llm.describe_extra_ref_role("手持发光长剑"), "supplementary reference (手持发光长剑)")

        p_6sec = generation_runner._build_swap_prompt(
            role_desc="a cyberpunk courier",
            prompt_style="h3_6section",
            extra_count=3,
            extra_ref_roles=["outfit", "prop", "手持发光长剑"],
            swap_scene_note="Keep low-angle rain reflections and fast push-in camera.",
        )
        self.assertIn("<Picture 2> provides outfit, clothing, and wearable styling details for <Subject 1>.", p_6sec)
        self.assertIn("<Picture 3> provides handheld or interactive prop/object details.", p_6sec)
        self.assertIn("<Picture 4> provides supplementary reference (手持发光长剑).", p_6sec)
        self.assertIn("Keep low-angle rain reflections and fast push-in camera", p_6sec)

        p_concise = generation_runner._build_swap_prompt(
            role_desc="a cyberpunk courier",
            prompt_style="concise",
            extra_count=2,
            extra_ref_roles=["bg", "symbol"],
            swap_scene_note="Neon alley fog",
        )
        self.assertIn("<Picture 2> (background environment, set, and lighting reference)", p_concise)
        self.assertIn("<Picture 3> (graphic symbol, emblem, logo, or visual motif element)", p_concise)
        self.assertIn("Neon alley fog", p_concise)

        # Schema backward compatibility + defaults
        sreq = schemas.SwapGenReq(guide_video="g.mp4")
        self.assertEqual(sreq.extra_ref_roles, [])
        self.assertEqual(sreq.swap_scene_note, "")

        # Worker persists extra_ref_roles & swap_scene_note in .meta.json and aligns roles with valid extra_ref_images
        with TemporaryDirectory() as td:
            root = Path(td)
            out_dir = root / "outputs"
            (out_dir / "swaps").mkdir(parents=True)
            role_p = root / "role.png"
            ext1 = root / "ext1.png"
            ext2 = root / "ext2.png"
            guide_p = root / "guide.mp4"
            role_p.write_bytes(b"png")
            ext1.write_bytes(b"png")
            ext2.write_bytes(b"png")
            guide_p.write_bytes(b"mp4")

            local_tasks = studio_app.TaskManager()

            def fake_run_cmd(cmd, **kw):
                if "-o" in cmd:
                    Path(cmd[cmd.index("-o") + 1]).write_bytes(b"out-mp4")
                else:
                    Path(cmd[-1]).write_bytes(b"prep-mp4")
                return 0

            def fake_compile_swap(req_obj, cfg_arg, doc_arg, *, out_path_str="", **kw):
                return {
                    "ok": True,
                    "cmd": ["tela.exe", "render", "-o", out_path_str],
                    "effective": {
                        "checkpoint": "ref2va.safetensors",
                        "lora": "none",
                        "guide_mp": "0.23",
                        "use_window": False,
                    },
                    "vram_plan": {"summary": "ok"},
                    "conflicts": [],
                    "has_errors": False,
                    "has_warnings": False,
                }

            req_sw = schemas.SwapGenReq(
                role_image=str(role_p),
                guide_video=str(guide_p),
                extra_ref_images=[str(ext1), "", str(ext2)],
                extra_ref_roles=["outfit", "bg", "prop"],
                swap_scene_note="Low-angle shot with drifting fog.",
                prompt_style="h3_6section",
            )
            fake_probe = {
                "width": 1280,
                "height": 720,
                "duration": 5.0,
                "fps": 24.0,
                "nb_frames": 120,
                "has_audio": True,
                "suggested_aspect": "16:9",
                "suggested_size": "1280x720",
            }
            with patch.object(studio_app, "OUTPUT_DIR", out_dir), \
                 patch.object(studio_app, "TASKS", local_tasks), \
                 patch.object(studio_app, "find_tool", return_value="ffmpeg.exe"), \
                 patch.object(studio_app, "probe_media_file", return_value=fake_probe), \
                 patch.object(studio_app, "compile_swap_plan", side_effect=fake_compile_swap), \
                 patch.object(local_tasks, "run_cmd", side_effect=fake_run_cmd), \
                 patch.object(local_tasks, "log"):
                sw_res = generation_runner._worker_gen_swap(req_sw, {"models_dir": ""}, {"gpu_cc": 120}, requested_seed=42)

            meta_path = Path(sw_res["path"]).with_suffix(".meta.json")
            self.assertTrue(meta_path.is_file())
            meta_json = json.loads(meta_path.read_text(encoding="utf-8"))
            self.assertIn("<Picture 2> provides outfit, clothing", meta_json["prompt"])
            self.assertIn("<Picture 3> provides handheld or interactive prop", meta_json["prompt"])
            self.assertIn("Low-angle shot with drifting fog.", meta_json["prompt"])
            self.assertEqual(meta_json["params"]["extra_ref_roles"], ["outfit", "bg", "prop"])
            self.assertEqual(meta_json["params"]["swap_scene_note"], "Low-angle shot with drifting fog.")

    def test_llm_swap_watch_and_polish_receive_roles_and_scene_note(self) -> None:
        captured: list[dict] = []

        def fake_post(url, headers, payload, timeout=90):
            captured.append(payload)
            return SimpleNamespace(
                ok=True,
                status_code=200,
                text="",
                json=lambda: {
                    "choices": [{
                        "message": {
                            "content": json.dumps({
                                "char_type": "realistic",
                                "is_turnaround": False,
                                "target_desc": "",
                                "style": "live-action",
                                "scene": "rainy street",
                                "cast": [{"pic": 1, "desc": "warrior in dark coat"}],
                                "shots": [{"framing": "Medium", "camera": "tracking", "action": "raises blade", "sound": "rain"}],
                                "soundscape": "steady rain",
                                "music": "N/A",
                            })
                        }
                    }]
                },
            )

        with TemporaryDirectory() as td:
            out_dir = Path(td)
            up_dir = out_dir / "uploads"
            up_dir.mkdir(parents=True)
            role_p = up_dir / "role.png"
            extra_p = up_dir / "sword.png"
            vid_p = up_dir / "guide.mp4"
            role_p.write_bytes(b"png")
            extra_p.write_bytes(b"png")
            vid_p.write_bytes(b"mp4")

            with patch.object(studio_app, "OUTPUT_DIR", out_dir), \
                 patch.object(studio_app, "load_config", return_value={"llm_api_base": "https://example.test/v1", "llm_api_key": "k", "llm_model": "vl-test"}), \
                 patch.object(studio_app, "_image_to_data_uri", return_value="data:image/png;base64,AA=="), \
                 patch.object(studio_app, "_video_frames_to_data_uri", return_value="data:image/jpeg;base64,AA=="), \
                 patch.object(studio_app, "_post_chat_completion", side_effect=fake_post):
                res_watch = comfy_llm.run_swap_watch_prompt(
                    schemas.SwapWatchReq(
                        role_image=str(role_p),
                        guide_video=str(vid_p),
                        extra_images=[str(extra_p)],
                        extra_ref_roles=["手持发光长剑"],
                        swap_scene_note="Keep sparks flying off the blade",
                        prompt_style="h3_6section",
                    )
                )
            self.assertTrue(res_watch["ok"])
            self.assertIn("supplementary reference (手持发光长剑)", res_watch["prompt"])
            self.assertIn("Keep sparks flying off the blade", res_watch["prompt"])
            watch_user_txt = " ".join(
                part.get("text", "") for part in captured[0]["messages"][1]["content"] if part.get("type") == "text"
            )
            self.assertIn("手持发光长剑", watch_user_txt)
            self.assertIn("Keep sparks flying off the blade", watch_user_txt)

        # Polish prompt (concise + h3_6section)
        polish_calls: list[dict] = []

        def fake_polish_post(url, headers, payload, timeout=90):
            polish_calls.append(payload)
            return SimpleNamespace(
                ok=True,
                status_code=200,
                text="",
                json=lambda: {"choices": [{"message": {"content": "Replace the main person in <Video 1>..."}}]},
            )

        with patch.object(studio_app, "load_config", return_value={"llm_api_base": "https://example.test/v1", "llm_api_key": "k", "llm_model": "gpt-test"}), \
             patch.object(studio_app, "_post_chat_completion", side_effect=fake_polish_post):
            comfy_llm.run_polish_prompt(
                schemas.PolishPromptReq(
                    mode="swap",
                    prompt_style="concise",
                    raw_text="cyberpunk samurai",
                    extra_ref_count=2,
                    extra_ref_roles=["prop", "bg"],
                    swap_scene_note="Dramatic backlight through mist",
                )
            )
        self.assertEqual(len(polish_calls), 1)
        sys_txt = polish_calls[0]["messages"][0]["content"]
        self.assertIn("handheld or interactive prop/object details", sys_txt)
        self.assertIn("ENVIRONMENT / BACKGROUND REFERENCE ONLY", sys_txt)
        self.assertIn("ZERO <Subject 2>", sys_txt)
        self.assertIn("Dramatic backlight through mist", sys_txt)


if __name__ == "__main__":
    unittest.main()
