# -*- coding: utf-8 -*-
"""Unit tests for studio.task_queue (output sanitization, video last-frame
extraction, batch seed expansion, persisted task history, and serial batch queue).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import struct
import subprocess
from tempfile import TemporaryDirectory
import threading
import time
from typing import Any
import unittest
from unittest.mock import patch

from studio.task_queue import (
    KIND_TO_FOLDER,
    VALID_SEED_MODES,
    BatchQueueController,
    TaskHistoryStore,
    _read_png_dimensions,
    clean_out_rel,
    expand_batch_seeds,
    extract_video_last_frame,
    outputs_url,
    public_task,
    resolve_out_path,
)


def _make_minimal_png(width: int, height: int) -> bytes:
    """Build a minimal valid PNG header with IHDR width/height bytes."""
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr_len = struct.pack(">I", 13)
    ihdr_type = b"IHDR"
    ihdr_data = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    ihdr_crc = b"\x00\x00\x00\x00"
    return sig + ihdr_len + ihdr_type + ihdr_data + ihdr_crc


class OutputNamingTests(unittest.TestCase):
    def test_clean_out_rel_sanitizes_subfolders_drive_chars_dots_and_traversal(self) -> None:
        self.assertEqual(clean_out_rel(""), "")
        self.assertEqual(clean_out_rel("   / . / .. \\  "), "")
        self.assertEqual(clean_out_rel(r"C:\ep01\shot_01.png"), "ep01/shot_01.png")
        self.assertEqual(clean_out_rel("D:/scenes//cut_02\\final.mp4"), "scenes/cut_02/final.mp4")
        self.assertEqual(clean_out_rel("../../etc/passwd"), "etc/passwd")
        self.assertEqual(clean_out_rel("ep01/../sub/./clip"), "ep01/sub/clip")
        self.assertEqual(
            clean_out_rel('ep01/a<b>c:d"e|f?g*h\x01\x1f..  '),
            "ep01/a_b_c_d_e_f_g_h__",
        )
        self.assertEqual(clean_out_rel("  my folder.. / shot 01... "), "my folder/shot 01")

    def test_resolve_out_path_subfolders_ext_stripping_and_increments(self) -> None:
        with TemporaryDirectory() as td:
            base = Path(td) / "images"

            # Empty / traversal-only falls back to auto_name
            p_empty = resolve_out_path(base, "", "img_auto.png", ".png")
            self.assertEqual(p_empty, base / "img_auto.png")
            self.assertTrue(base.is_dir())

            p_trav_only = resolve_out_path(base, "../../..", "img_auto.png", ".png")
            self.assertEqual(p_trav_only, base / "img_auto.png")

            # Empty stem after stripping extension falls back to auto_name
            p_ext_only = resolve_out_path(base, "ep01/.PNG", "img_auto.png", ".png")
            self.assertEqual(p_ext_only, base / "img_auto.png")

            # Auto-increment even when raw_name is empty and auto_name already exists
            p_col = resolve_out_path(base, "", "auto_col.png", ".png")
            self.assertEqual(p_col, base / "auto_col.png")
            p_col.write_bytes(b"auto0")
            p_col_1 = resolve_out_path(base, "", "auto_col.png", ".png")
            self.assertEqual(p_col_1, base / "auto_col_1.png")

            # Case-insensitive extension stripping + subfolder creation
            p1 = resolve_out_path(base, r"ep01\hero_shot.PNG", "img_auto.png", ".png")
            self.assertEqual(p1, base / "ep01" / "hero_shot.png")
            self.assertTrue((base / "ep01").is_dir())
            self.assertTrue(p1.resolve().is_relative_to(base.resolve()))

            # Auto-increment on collision: _1, _2
            p1.write_bytes(b"v0")
            p2 = resolve_out_path(base, "ep01/hero_shot", "img_auto.png", ".png")
            self.assertEqual(p2, base / "ep01" / "hero_shot_1.png")
            p2.write_bytes(b"v1")
            p3 = resolve_out_path(base, "ep01/hero_shot.png", "img_auto.png", ".png")
            self.assertEqual(p3, base / "ep01" / "hero_shot_2.png")

            # Non-matching dot suffix preserved in stem
            p_ver = resolve_out_path(base, "ep01/hero.v2", "vid_auto.mp4", ".mp4")
            self.assertEqual(p_ver, base / "ep01" / "hero.v2.mp4")

            # Traversal prefix stripped so target stays strictly inside base
            p_safe = resolve_out_path(base, "../../../escape/shot.png", "img_auto.png", ".png")
            self.assertEqual(p_safe, base / "escape" / "shot.png")
            self.assertTrue(p_safe.resolve().is_relative_to(base.resolve()))

    def test_resolve_out_path_rejects_escape_outside_base(self) -> None:
        with TemporaryDirectory() as td:
            root = Path(td)
            base = root / "images"
            outside = root / "outside"
            base.mkdir()
            outside.mkdir()
            orig_resolve = Path.resolve

            def fake_resolve(self_path: Path, strict: bool = False) -> Path:
                if self_path.name == "evil.png":
                    return orig_resolve(outside / "evil.png", strict=False)
                return orig_resolve(self_path, strict=strict)

            with patch.object(Path, "resolve", fake_resolve):
                with self.assertRaises(ValueError):
                    resolve_out_path(base, "evil.png", "auto.png", ".png")

    def test_outputs_url(self) -> None:
        with TemporaryDirectory() as td:
            root = Path(td)
            out_dir = root / "outputs"
            (out_dir / "images" / "ep01").mkdir(parents=True)
            img = out_dir / "images" / "ep01" / "shot.png"
            self.assertEqual(outputs_url(img, out_dir), "/outputs/images/ep01/shot.png")
            self.assertEqual(outputs_url(out_dir, out_dir), "")
            self.assertEqual(outputs_url(root / "elsewhere.png", out_dir), "")


class LastFrameExtractionTests(unittest.TestCase):
    def test_read_png_dimensions(self) -> None:
        with TemporaryDirectory() as td:
            d = Path(td)
            valid = d / "ok.png"
            valid.write_bytes(_make_minimal_png(1312, 736))
            self.assertEqual(_read_png_dimensions(valid), (1312, 736))

            corrupt = d / "bad.png"
            corrupt.write_bytes(b"not a png at all")
            self.assertEqual(_read_png_dimensions(corrupt), (0, 0))

            short = d / "short.png"
            short.write_bytes(b"\x89PNG\r\n\x1a\n1234")
            self.assertEqual(_read_png_dimensions(short), (0, 0))

            self.assertEqual(_read_png_dimensions(d / "missing.png"), (0, 0))

    def test_extract_video_last_frame_validation_and_security(self) -> None:
        with TemporaryDirectory() as td:
            out_dir = Path(td) / "outputs"
            up_dir = out_dir / "uploads"
            for folder in KIND_TO_FOLDER.values():
                (out_dir / folder).mkdir(parents=True, exist_ok=True)
            (out_dir / "images" / "pic.png").write_bytes(b"img")

            # Invalid kind
            with self.assertRaises(ValueError) as ctx:
                extract_video_last_frame(out_dir, up_dir, "image", "pic.png")
            self.assertIn("仅支持从视频、换人或超分成片提取尾帧", str(ctx.exception))
            # Image artifacts requested via an allowed video-like kind are rejected clearly
            with self.assertRaises(ValueError) as ctx_img:
                extract_video_last_frame(out_dir, up_dir, "upscale", "pic.png")
            self.assertIn("仅支持从视频成片提取尾帧", str(ctx_img.exception))

            with self.assertRaises(ValueError):
                extract_video_last_frame(out_dir, up_dir, "audio", "a.mp4")

            # Empty / traversal / absolute paths
            for bad in ("", "   ", "../images/pic.png", "sub/../../evil.mp4", "/etc/passwd", r"C:\Windows\win.ini", "."):
                with self.assertRaises(ValueError) as ctx:
                    extract_video_last_frame(out_dir, up_dir, "video", bad)
                self.assertIn("无效的视频文件名", str(ctx.exception))

            # Missing video file
            with self.assertRaises(FileNotFoundError) as ctx:
                extract_video_last_frame(out_dir, up_dir, "video", "nonexistent.mp4")
            self.assertIn("找不到指定的视频文件", str(ctx.exception))

    def test_extract_video_last_frame_stage1_success(self) -> None:
        with TemporaryDirectory() as td:
            out_dir = Path(td) / "outputs"
            up_dir = out_dir / "uploads"
            vid_path = out_dir / "videos" / "ep01" / "中文镜头_01.mp4"
            vid_path.parent.mkdir(parents=True, exist_ok=True)
            vid_path.write_bytes(b"fake-mp4")

            calls: list[list[str]] = []

            def fake_run(cmd: list[str], timeout: int = 0, capture_output: bool = False) -> subprocess.CompletedProcess[bytes]:
                calls.append(list(cmd))
                self.assertEqual(timeout, 45)
                self.assertTrue(capture_output)
                Path(cmd[-1]).write_bytes(_make_minimal_png(1280, 720))
                return subprocess.CompletedProcess(cmd, 0, b"", b"")

            with patch("studio.task_queue.subprocess.run", side_effect=fake_run):
                res = extract_video_last_frame(out_dir, up_dir, "video", "ep01/中文镜头_01.mp4", ffmpeg_bin="my-ffmpeg")

            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0][0], "my-ffmpeg")
            self.assertIn("-sseof", calls[0])
            self.assertIn("-1.0", calls[0])
            self.assertIn("reverse", calls[0])

            self.assertTrue(res["ok"])
            self.assertTrue(res["name"].startswith("lastframe_"))
            self.assertTrue(res["name"].endswith(".png"))
            self.assertTrue(res["name"].isascii())
            self.assertEqual(res["url"], f"/outputs/uploads/{res['name']}")
            self.assertEqual(res["width"], 1280)
            self.assertEqual(res["height"], 720)
            self.assertEqual(res["source_kind"], "video")
            self.assertEqual(res["source_name"], "中文镜头_01.mp4")
            self.assertEqual(res["source_rel"], "ep01/中文镜头_01.mp4")
            self.assertTrue(Path(res["path"]).is_file())

    def test_extract_video_last_frame_stage2_fallback_on_short_video(self) -> None:
        with TemporaryDirectory() as td:
            out_dir = Path(td) / "outputs"
            up_dir = out_dir / "uploads"
            swap_path = out_dir / "swaps" / "short_swap.mp4"
            swap_path.parent.mkdir(parents=True, exist_ok=True)
            swap_path.write_bytes(b"tiny-mp4")

            calls: list[list[str]] = []

            def fake_run(cmd: list[str], timeout: int = 0, capture_output: bool = False) -> subprocess.CompletedProcess[bytes]:
                calls.append(list(cmd))
                out_file = Path(cmd[-1])
                if len(calls) == 1:
                    # Simulate Stage 1 producing empty file on very short clip
                    out_file.write_bytes(b"")
                    return subprocess.CompletedProcess(cmd, 0, b"", b"")
                # Stage 2 succeeds
                out_file.write_bytes(_make_minimal_png(832, 480))
                return subprocess.CompletedProcess(cmd, 0, b"", b"")

            with patch("studio.task_queue.subprocess.run", side_effect=fake_run):
                res = extract_video_last_frame(out_dir, up_dir, "swap", "short_swap.mp4")

            self.assertEqual(len(calls), 2)
            self.assertIn("-sseof", calls[0])
            self.assertNotIn("-sseof", calls[1])
            self.assertEqual(res["width"], 832)
            self.assertEqual(res["height"], 480)
            self.assertEqual(res["source_kind"], "swap")
            self.assertEqual(res["source_rel"], "short_swap.mp4")

    def test_extract_video_last_frame_both_stages_fail_raises_runtime_error(self) -> None:
        with TemporaryDirectory() as td:
            out_dir = Path(td) / "outputs"
            up_dir = out_dir / "uploads"
            vid_path = out_dir / "videos" / "broken.mp4"
            vid_path.parent.mkdir(parents=True, exist_ok=True)
            vid_path.write_bytes(b"broken")

            def fake_fail(cmd: list[str], timeout: int = 0, capture_output: bool = False) -> subprocess.CompletedProcess[bytes]:
                return subprocess.CompletedProcess(cmd, 1, b"", b"err")

            with patch("studio.task_queue.subprocess.run", side_effect=fake_fail):
                with self.assertRaises(RuntimeError) as ctx:
                    extract_video_last_frame(out_dir, up_dir, "video", "broken.mp4")
            self.assertIn("提取视频尾帧失败", str(ctx.exception))
            self.assertEqual(list(up_dir.glob("lastframe_*.png")), [])


class BatchSeedExpansionTests(unittest.TestCase):
    def test_single_count_and_clamping(self) -> None:
        self.assertEqual(VALID_SEED_MODES, ("random", "increment", "same"))
        for mode in VALID_SEED_MODES:
            self.assertEqual(expand_batch_seeds(-1, 1, mode), [-1])
            self.assertEqual(expand_batch_seeds(42, 1, mode), [42])
        # Clamp <1 to 1, >10 to 10
        self.assertEqual(expand_batch_seeds(42, 0, "increment"), [42])
        self.assertEqual(expand_batch_seeds(42, -5, "same"), [42])
        self.assertEqual(len(expand_batch_seeds(42, 25, "increment")), 10)
        self.assertEqual(expand_batch_seeds(10, 99, "increment"), list(range(10, 20)))

    def test_random_mode(self) -> None:
        self.assertEqual(expand_batch_seeds(-1, 4, "random"), [-1, -1, -1, -1])
        self.assertEqual(expand_batch_seeds(42, 4, "random"), [-1, -1, -1, -1])
        # Unknown mode falls back to random
        self.assertEqual(expand_batch_seeds(42, 3, "unknown_mode"), [-1, -1, -1])

    def test_increment_mode(self) -> None:
        self.assertEqual(expand_batch_seeds(42, 4, "increment"), [42, 43, 44, 45])
        self.assertEqual(expand_batch_seeds(0, 3, "INCREMENT"), [0, 1, 2])
        auto_inc = expand_batch_seeds(-1, 4, "increment")
        self.assertEqual(len(auto_inc), 4)
        self.assertGreaterEqual(auto_inc[0], 1)
        self.assertEqual(auto_inc, [auto_inc[0] + i for i in range(4)])

    def test_same_mode(self) -> None:
        self.assertEqual(expand_batch_seeds(42, 4, "same"), [42, 42, 42, 42])
        self.assertEqual(expand_batch_seeds(0, 3, " Same "), [0, 0, 0])
        auto_same = expand_batch_seeds(-1, 4, "same")
        self.assertEqual(len(auto_same), 4)
        self.assertEqual(len(set(auto_same)), 1)
        self.assertGreaterEqual(auto_same[0], 1)
        self.assertLessEqual(auto_same[0], 2_000_000_000)


class TaskHistoryStoreTests(unittest.TestCase):
    def test_atomic_persistence_corrupt_recovery_and_private_key_stripping(self) -> None:
        with TemporaryDirectory() as td:
            hfile = Path(td) / "task_history.json"

            # Missing file -> empty
            store0 = TaskHistoryStore(hfile)
            self.assertEqual(store0.count(), 0)
            self.assertEqual(store0.list_items(), [])

            # Corrupt JSON -> empty
            hfile.write_text("{not valid json", encoding="utf-8")
            store_corrupt = TaskHistoryStore(hfile)
            self.assertEqual(store_corrupt.count(), 0)

            # Non-list JSON -> empty
            hfile.write_text('{"bad": true}', encoding="utf-8")
            store_nonlist = TaskHistoryStore(hfile)
            self.assertEqual(store_nonlist.count(), 0)

            # Prepend strips private keys and writes atomically (no leftover .tmp)
            store = TaskHistoryStore(hfile, max_items=10)
            store.prepend(
                {
                    "id": "t1",
                    "kind": "image",
                    "status": "done",
                    "title": "Hero Shot",
                    "prompt": "cyberpunk samurai",
                    "output_name": "hero.png",
                    "output_rel": "ep01/hero.png",
                    "out_name": "ep01/hero",
                    "_fn": lambda: None,
                    "_args": (1, 2),
                }
            )
            self.assertFalse(hfile.with_name(hfile.name + ".tmp").exists())
            saved_raw = json.loads(hfile.read_text(encoding="utf-8"))
            self.assertEqual(len(saved_raw), 1)
            self.assertNotIn("_fn", saved_raw[0])
            self.assertNotIn("_args", saved_raw[0])

            # Reload from disk in a fresh instance
            reloaded = TaskHistoryStore(hfile, max_items=10)
            self.assertEqual(reloaded.count(), 1)
            got = reloaded.get("t1")
            self.assertIsNotNone(got)
            assert got is not None
            self.assertEqual(got["title"], "Hero Shot")

    def test_filtering_delete_clear_and_max_items_cap(self) -> None:
        with TemporaryDirectory() as td:
            hfile = Path(td) / "history.json"
            store = TaskHistoryStore(hfile, max_items=3)

            store.prepend(
                {
                    "id": "t1",
                    "kind": "image",
                    "status": "done",
                    "title": "Morning City",
                    "prompt": "neon sunrise",
                    "output_name": "city.png",
                    "output_rel": "ep01/city.png",
                    "out_name": "ep01/city",
                }
            )
            store.prepend(
                {
                    "id": "t2",
                    "kind": "video",
                    "status": "failed",
                    "title": "Chase Scene",
                    "prompt": "car chase in rain",
                    "output_name": "chase.mp4",
                    "output_rel": "ep02/chase.mp4",
                    "out_name": "ep02/chase",
                }
            )
            store.prepend(
                {
                    "id": "t3",
                    "kind": "swap",
                    "status": "done",
                    "title": "Actor Swap",
                    "prompt": "studio portrait",
                    "output_name": "actor.mp4",
                    "output_rel": "swaps/actor.mp4",
                    "out_name": "actor_out",
                }
            )
            store.prepend(
                {
                    "id": "t4",
                    "kind": "video",
                    "status": "done",
                    "title": "Sunset Ocean",
                    "prompt": "waves crashing",
                    "output_name": "ocean.mp4",
                    "output_rel": "ep03/ocean.mp4",
                    "out_name": "ep03/ocean",
                }
            )

            # max_items=3 evicted oldest (t1); newest-first order is t4, t3, t2
            self.assertEqual(store.count(), 3)
            self.assertIsNone(store.get("t1"))
            self.assertEqual([x["id"] for x in store.list_items()], ["t4", "t3", "t2"])

            # Filter by kind, status, search, limit
            self.assertEqual([x["id"] for x in store.list_items(kind="video")], ["t4", "t2"])
            self.assertEqual([x["id"] for x in store.list_items(kind="video", status="done")], ["t4"])
            self.assertEqual([x["id"] for x in store.list_items(search="RAIN")], ["t2"])
            self.assertEqual([x["id"] for x in store.list_items(search="ep03/ocean")], ["t4"])
            self.assertEqual([x["id"] for x in store.list_items(search="actor_out")], ["t3"])
            self.assertEqual(len(store.list_items(limit=2)), 2)

            # delete_one
            self.assertFalse(store.delete_one("missing_id"))
            self.assertTrue(store.delete_one("t3"))
            self.assertEqual(store.count(), 2)
            self.assertIsNone(store.get("t3"))

            # delete_many
            self.assertEqual(store.delete_many(["t2", "nonexistent"]), 1)
            self.assertEqual([x["id"] for x in store.list_items()], ["t4"])

            # clear
            self.assertEqual(store.clear(), 1)
            self.assertEqual(store.count(), 0)
            self.assertEqual(store.clear(), 0)


class BatchQueueControllerTests(unittest.TestCase):
    def test_serial_execution_order_outcomes_and_progress(self) -> None:
        with TemporaryDirectory() as td:
            store = TaskHistoryStore(Path(td) / "history.json")
            order: list[str] = []
            max_concurrent = 0
            cur_concurrent = 0
            conc_lock = threading.Lock()
            snapshots: list[dict[str, Any]] = []

            def runner(item: dict[str, Any]) -> dict[str, Any]:
                nonlocal max_concurrent, cur_concurrent
                with conc_lock:
                    cur_concurrent += 1
                    max_concurrent = max(max_concurrent, cur_concurrent)
                try:
                    order.append(item["title"])
                    ctrl.update_active_progress(f"step 1/4 {item['title']}")
                    time.sleep(0.02)
                    if item["title"] == "task_fail":
                        return {
                            "status": "failed",
                            "error": "OOM simulated",
                            "elapsed_sec": 1.2,
                            "elapsed_text": "1.2 秒",
                            "progress_text": "失败",
                        }
                    return {
                        "status": "done",
                        "result": {
                            "kind": item["kind"],
                            "path": r"C:\secret\host\outputs\videos\ep01\clip.mp4",
                            "url": "/outputs/videos/ep01/clip.mp4",
                            "orig_url": "/outputs/swaps/orig.mp4" if item["kind"] == "swap" else "",
                            "name": "clip.mp4",
                        },
                        "elapsed_sec": 2.5,
                        "elapsed_text": "2.5 秒",
                        "progress_text": "总耗时 2.5 秒",
                    }
                finally:
                    with conc_lock:
                        cur_concurrent -= 1

            ctrl = BatchQueueController(store, runner, on_queue_change=lambda s: snapshots.append(s))

            t1 = ctrl.enqueue_render("video", "task_1", lambda: None, (), prompt="p1", seed=10)
            t2 = ctrl.enqueue_render("video", "task_fail", lambda: None, (), prompt="p2", seed=11)
            t3 = ctrl.enqueue_render("swap", "task_3", lambda: None, (), prompt="p3", seed=12)

            self.assertEqual(len({t1["id"], t2["id"], t3["id"]}), 3)
            self.assertNotIn("_fn", t1)
            self.assertNotIn("_args", t1)

            self.assertTrue(ctrl.wait_idle(timeout=5.0))
            self.assertEqual(max_concurrent, 1)
            self.assertEqual(order, ["task_1", "task_fail", "task_3"])
            self.assertFalse(ctrl.is_render_busy())
            self.assertFalse(ctrl.is_any_busy())
            self.assertGreater(len(snapshots), 0)

            snap = ctrl.snapshot()
            self.assertIsNone(snap["active"])
            self.assertEqual(snap["pending_count"], 0)
            self.assertEqual(snap["total_queued"], 0)
            self.assertEqual(snap["history_count"], 3)
            self.assertEqual(snap["completion_seq"], 3)
            self.assertIsNotNone(snap["last_completed"])
            assert snap["last_completed"] is not None
            self.assertEqual(snap["last_completed"]["id"], t3["id"])
            self.assertEqual(snap["last_completed"]["output_rel"], "clip.mp4")

            sanitized_snap = ctrl.snapshot(sanitize_paths=True)
            assert sanitized_snap["last_completed"] is not None
            self.assertNotIn("path", sanitized_snap["last_completed"].get("result") or {})

            # Verify output field mapping and history persistence
            h1 = ctrl.get_task(t1["id"])
            self.assertIsNotNone(h1)
            assert h1 is not None
            self.assertEqual(h1["status"], "done")
            self.assertEqual(h1["result_url"], "/outputs/videos/ep01/clip.mp4")
            self.assertEqual(h1["output_name"], "clip.mp4")
            self.assertEqual(h1["output_rel"], "ep01/clip.mp4")

            h2 = ctrl.get_task(t2["id"])
            assert h2 is not None
            self.assertEqual(h2["status"], "failed")
            self.assertEqual(h2["error"], "OOM simulated")

            h3 = ctrl.get_task(t3["id"])
            assert h3 is not None
            self.assertEqual(h3["orig_url"], "/outputs/swaps/orig.mp4")

    def test_reorder_pause_resume_remove_and_clear_pending(self) -> None:
        with TemporaryDirectory() as td:
            store = TaskHistoryStore(Path(td) / "history.json")
            executed: list[str] = []

            def runner(item: dict[str, Any]) -> dict[str, Any]:
                executed.append(item["title"])
                return {"status": "done", "result": {"url": "/outputs/images/a.png", "name": "a.png"}}

            ctrl = BatchQueueController(store, runner)
            self.assertTrue(ctrl.set_paused(True))

            a = ctrl.enqueue_render("image", "A", lambda: None, ())
            b = ctrl.enqueue_render("image", "B", lambda: None, ())
            c = ctrl.enqueue_render("image", "C", lambda: None, ())
            d = ctrl.enqueue_render("image", "D", lambda: None, ())

            # Paused -> none executed yet
            time.sleep(0.03)
            self.assertEqual(executed, [])
            self.assertEqual([x["title"] for x in ctrl.snapshot()["pending"]], ["A", "B", "C", "D"])

            # Reorder: C up -> [A, C, B, D]
            self.assertTrue(ctrl.reorder_pending(c["id"], "up"))
            self.assertEqual([x["title"] for x in ctrl.snapshot()["pending"]], ["A", "C", "B", "D"])

            # Reorder: A down -> [C, A, B, D]
            self.assertTrue(ctrl.reorder_pending(a["id"], "down"))
            self.assertEqual([x["title"] for x in ctrl.snapshot()["pending"]], ["C", "A", "B", "D"])

            # Reorder: D top -> [D, C, A, B]
            self.assertTrue(ctrl.reorder_pending(d["id"], "top"))
            self.assertEqual([x["title"] for x in ctrl.snapshot()["pending"]], ["D", "C", "A", "B"])

            # Boundary no-ops & invalid inputs
            self.assertFalse(ctrl.reorder_pending(d["id"], "up"))
            self.assertFalse(ctrl.reorder_pending(d["id"], "top"))
            self.assertFalse(ctrl.reorder_pending(b["id"], "down"))
            self.assertFalse(ctrl.reorder_pending("missing", "up"))
            self.assertFalse(ctrl.reorder_pending(a["id"], "sideways"))

            # Remove pending B -> marked canceled, NOT added to history
            removed = ctrl.remove_pending(b["id"])
            self.assertIsNotNone(removed)
            assert removed is not None
            self.assertEqual(removed["status"], "canceled")
            self.assertIsNone(store.get(b["id"]))
            self.assertIsNone(ctrl.remove_pending("missing"))
            self.assertEqual([x["title"] for x in ctrl.snapshot()["pending"]], ["D", "C", "A"])

            # Resume -> runs remaining in reordered sequence D, C, A
            self.assertFalse(ctrl.set_paused(False))
            self.assertTrue(ctrl.wait_idle(timeout=5.0))
            self.assertEqual(executed, ["D", "C", "A"])
            self.assertEqual(store.count(), 3)

            # Clear pending while paused
            ctrl.set_paused(True)
            ctrl.enqueue_render("image", "X", lambda: None, ())
            ctrl.enqueue_render("image", "Y", lambda: None, ())
            self.assertEqual(ctrl.clear_pending(), 2)
            self.assertEqual(ctrl.clear_pending(), 0)
            self.assertEqual(ctrl.snapshot()["pending_count"], 0)

    def test_system_task_mutual_exclusion_and_resume(self) -> None:
        with TemporaryDirectory() as td:
            store = TaskHistoryStore(Path(td) / "history.json")
            started_evt = threading.Event()
            release_evt = threading.Event()
            ran_titles: list[str] = []

            def runner(item: dict[str, Any]) -> dict[str, Any]:
                ran_titles.append(item["title"])
                if item["title"] == "blocking_render":
                    started_evt.set()
                    release_evt.wait(timeout=5.0)
                return {"status": "done", "result": {"url": "/outputs/images/ok.png", "name": "ok.png"}}

            ctrl = BatchQueueController(store, runner)

            # 1. Active render blocks acquire_system_task
            ctrl.enqueue_render("image", "blocking_render", lambda: None, ())
            self.assertTrue(started_evt.wait(timeout=2.0))
            self.assertTrue(ctrl.is_render_busy())
            self.assertTrue(ctrl.is_any_busy())
            with self.assertRaises(RuntimeError):
                ctrl.acquire_system_task("下载模型")
            release_evt.set()
            self.assertTrue(ctrl.wait_idle(timeout=5.0))

            # 2. Pause, enqueue a waiting render, then acquire system task -> blocks another system task & new enqueues
            ctrl.set_paused(True)
            ctrl.enqueue_render("image", "after_sys", lambda: None, ())
            ctrl.acquire_system_task("量化底座")
            self.assertFalse(ctrl.is_render_busy())
            self.assertTrue(ctrl.is_any_busy())
            self.assertEqual(ctrl.snapshot()["system_title"], "量化底座")

            with self.assertRaises(RuntimeError):
                ctrl.acquire_system_task("第二个系统任务")
            with self.assertRaises(RuntimeError) as ctx:
                ctrl.enqueue_render("image", "blocked_by_sys", lambda: None, ())
            self.assertIn("系统维护任务", str(ctx.exception))

            # Unpause while system_busy -> must NOT start until release_system_task
            ctrl.set_paused(False)
            time.sleep(0.03)
            self.assertEqual(ran_titles, ["blocking_render"])

            # Release system task -> automatically resumes pending render
            ctrl.release_system_task()
            self.assertTrue(ctrl.wait_idle(timeout=5.0))
            self.assertEqual(ran_titles, ["blocking_render", "after_sys"])
            self.assertFalse(ctrl.is_any_busy())

    def test_mcp_remote_pending_quota_cap(self) -> None:
        with TemporaryDirectory() as td:
            store = TaskHistoryStore(Path(td) / "history.json")
            ctrl = BatchQueueController(
                store,
                lambda item: {"status": "done"},
                max_remote_pending=2,
            )
            ctrl.set_paused(True)

            ctrl.enqueue_render("image", "mcp1", lambda: None, (), source="mcp")
            ctrl.enqueue_render("image", "mcp2", lambda: None, (), source="mcp")
            with self.assertRaises(RuntimeError) as ctx:
                ctrl.enqueue_render("image", "mcp3", lambda: None, (), source="mcp")
            self.assertIn("远程队列已达上限", str(ctx.exception))

            # Local webui task is still permitted
            local_item = ctrl.enqueue_render("image", "local1", lambda: None, (), source="webui")
            self.assertEqual(local_item["source"], "webui")

            # Invalid render kind rejected
            with self.assertRaises(ValueError):
                ctrl.enqueue_render("download", "bad", lambda: None, ())

    def test_sanitize_paths_strips_all_host_filesystem_fields(self) -> None:
        with TemporaryDirectory() as td:
            store = TaskHistoryStore(Path(td) / "history.json")

            def runner(item: dict[str, Any]) -> dict[str, Any]:
                return {
                    "status": "done",
                    "result": {
                        "kind": "swap",
                        "path": r"C:\Users\Admin\outputs\swaps\out.mp4",
                        "role_path": r"C:\Users\Admin\uploads\role.png",
                        "url": "/outputs/swaps/out.mp4",
                        "orig_url": "/outputs/swaps/out_orig_ref.mp4",
                        "name": "out.mp4",
                    },
                }

            ctrl = BatchQueueController(store, runner)
            task = ctrl.enqueue_render(
                "swap",
                "Swap Demo",
                lambda: None,
                ("arg",),
                params={
                    "role_path": r"C:\Users\Admin\role.png",
                    "video_path": r"C:\Users\Admin\guide.mp4",
                    "first_path": r"C:\Users\Admin\f.png",
                    "last_path": r"C:\Users\Admin\l.png",
                    "audio_path": r"C:\Users\Admin\a.wav",
                    "ref_images": [r"C:\Users\Admin\r1.png"],
                },
                prompt="clean studio",
                source="mcp",
            )
            self.assertTrue(ctrl.wait_idle(timeout=5.0))

            # Direct public_task test with every sensitive key
            raw = {
                "id": "x1",
                "kind": "video",
                "status": "done",
                "title": "Demo",
                "result_url": "/outputs/videos/demo.mp4",
                "path": r"C:\secret\out.mp4",
                "role_path": r"C:\secret\role.png",
                "video_path": r"C:\secret\vid.mp4",
                "single_path": r"C:\secret\s.png",
                "first_path": r"C:\secret\f.png",
                "last_path": r"C:\secret\l.png",
                "audio_path": r"C:\secret\a.wav",
                "multi_items": [r"C:\secret\m1.png"],
                "ref_images": [r"C:\secret\r1.png"],
                "extra_refs": [r"C:\secret\e1.png"],
                "params": {"secret": r"C:\secret"},
                "result": {
                    "path": r"C:\secret\out.mp4",
                    "url": "/outputs/videos/demo.mp4",
                    "name": "demo.mp4",
                },
                "_fn": lambda: None,
                "_args": (),
            }
            sanitized = public_task(raw, include_params=True, sanitize_paths=True)
            for forbidden in (
                "_fn",
                "_args",
                "path",
                "role_path",
                "video_path",
                "single_path",
                "first_path",
                "last_path",
                "audio_path",
                "multi_items",
                "ref_images",
                "extra_refs",
                "params",
            ):
                self.assertNotIn(forbidden, sanitized)
            self.assertNotIn("path", sanitized["result"])
            self.assertEqual(sanitized["result"]["url"], "/outputs/videos/demo.mp4")
            self.assertEqual(sanitized["result_url"], "/outputs/videos/demo.mp4")

            # Via controller.get_task(sanitize_paths=True) on completed history task
            lan_task = ctrl.get_task(task["id"], sanitize_paths=True)
            self.assertIsNotNone(lan_task)
            assert lan_task is not None
            self.assertNotIn("params", lan_task)
            self.assertNotIn("path", lan_task["result"])
            self.assertNotIn("role_path", lan_task["result"])
            self.assertEqual(lan_task["result"]["url"], "/outputs/swaps/out.mp4")
            self.assertEqual(lan_task["result_url"], "/outputs/swaps/out.mp4")

            # Unsanitized local view retains params
            local_task = ctrl.get_task(task["id"], sanitize_paths=False)
            assert local_task is not None
            self.assertIn("params", local_task)
            self.assertIn("role_path", local_task["params"])


class MultiItemQueueOutputAndGalleryTests(unittest.TestCase):
    def test_multi_item_batch_saves_outputs_handles_non_ascii_and_updates_gallery(self) -> None:
        from studio import app as studio_app

        with TemporaryDirectory() as td:
            root = Path(td)
            out_dir = root / "outputs"
            for sub in ("images", "videos", "swaps", "uploads", "cache"):
                (out_dir / sub).mkdir(parents=True, exist_ok=True)
            mdir = root / "models"
            (mdir / "diffusion_models").mkdir(parents=True, exist_ok=True)
            (mdir / "vae").mkdir(parents=True, exist_ok=True)
            (mdir / "text_encoders").mkdir(parents=True, exist_ok=True)

            history_file = root / "history.json"
            hist_store = TaskHistoryStore(history_file, max_items=50)
            seen_events: list[dict[str, Any]] = []
            local_tasks = studio_app.TaskManager()

            def _notify(snap: dict[str, Any]) -> None:
                seen_events.append(snap)

            ctrl = BatchQueueController(hist_store, local_tasks.run_queued_render, on_queue_change=_notify)

            def fake_run_cmd(cmd: list[str], **kw) -> int:
                out_arg = cmd[cmd.index("-o") + 1]
                # Simulate legacy tela.exe failing if given non-ASCII -o directly on Windows
                if os.name == "nt" and any(ord(ch) > 127 for ch in out_arg):
                    return 1
                out_p = Path(out_arg)
                out_p.parent.mkdir(parents=True, exist_ok=True)
                out_p.write_bytes(b"fake-video-bytes")
                return 0

            cfg = {"models_dir": str(mdir), "comfyui_fallback": True}
            doc = {"gpu_cc": 120, "tela_version": "0.5.18", "vram_total_gb": 32.0, "vram_free_gb": 30.0, "commit_avail_gb": 60.0}
            fake_plan_base = {
                "ok": True,
                "cmd": ["tela.exe", "render", "-o", "placeholder"],
                "effective": {"checkpoint": "fl2va.safetensors", "lora": "none", "use_window": False},
                "vram_plan": {"summary": "ok"},
                "conflicts": [],
                "has_errors": False,
                "has_warnings": False,
            }

            def fake_compile_video(req_obj, cfg_arg, doc_arg, *, out_path_str="", **kw):
                plan = dict(fake_plan_base)
                plan["cmd"] = ["tela.exe", "render", "-o", out_path_str]
                return plan

            with patch.object(studio_app, "OUTPUT_DIR", out_dir), \
                 patch.object(studio_app, "DEBUG_LOG_FILE", out_dir / "latest_debug.log"), \
                 patch.object(studio_app, "TASKS", local_tasks), \
                 patch.object(studio_app, "QUEUE_CTRL", ctrl), \
                 patch.object(local_tasks, "run_cmd", side_effect=fake_run_cmd), \
                 patch.object(studio_app, "compile_video_plan", side_effect=fake_compile_video):
                # Queue 3 valid items (2 with auto empty out_name + 1 with non-ASCII out_name) + 1 failing item
                req_auto = studio_app.VideoGenReq(prompt="auto shot", out_name="")
                req_zh = studio_app.VideoGenReq(prompt="chinese name", out_name="ep01/中文镜头")
                req_fail = studio_app.VideoGenReq(prompt="broken shot", shots=[])  # empty shots if shots submode -> fails

                t1 = ctrl.enqueue_render("video", "vid1", studio_app._worker_gen_video, (req_auto, cfg, doc), prompt="p1")
                time.sleep(0.01)
                t2 = ctrl.enqueue_render("video", "vid2", studio_app._worker_gen_video, (req_auto, cfg, doc), prompt="p2")
                t3 = ctrl.enqueue_render("video", "vid3_zh", studio_app._worker_gen_video, (req_zh, cfg, doc), prompt="p3")
                t4 = ctrl.enqueue_render(
                    "video",
                    "vid4_fail",
                    studio_app._worker_gen_video,
                    (studio_app.VideoGenReq(video_submode="shots", shots=[]), cfg, doc),
                    prompt="p4",
                )

                self.assertTrue(ctrl.wait_idle(timeout=5.0))

                snap = ctrl.snapshot()
                self.assertEqual(snap["completion_seq"], 4)
                self.assertEqual(ctrl.get_task(t1["id"])["status"], "done")
                self.assertEqual(ctrl.get_task(t2["id"])["status"], "done")
                self.assertEqual(ctrl.get_task(t3["id"])["status"], "done")
                self.assertEqual(ctrl.get_task(t4["id"])["status"], "failed")

                # Both auto outputs must exist cleanly without collision overwrite, and Chinese output must exist
                vid_files = sorted(p.relative_to(out_dir / "videos").as_posix() for p in (out_dir / "videos").rglob("*.mp4"))
                self.assertEqual(len(vid_files), 3)
                self.assertIn("ep01/中文镜头.mp4", vid_files)

                # Gallery API must return all 3 saved videos even though the 4th queued task failed
                gal = studio_app.api_gallery("video")["items"]
                self.assertEqual(len(gal), 3)
                self.assertTrue(any(x["rel"] == "ep01/中文镜头.mp4" for x in gal))

                # Multi-item queue events must report completion_seq monotonically with per-item last_completed
                comp_seqs: list[int] = []
                for s in seen_events:
                    seq_v = int(s.get("completion_seq") or 0)
                    if seq_v > 0 and s.get("last_completed") and (not comp_seqs or comp_seqs[-1] != seq_v):
                        comp_seqs.append(seq_v)
                self.assertEqual(comp_seqs, [1, 2, 3, 4])

    def test_enqueue_render_batch_atomic_capacity_precheck(self) -> None:
        with TemporaryDirectory() as td:
            hist_store = TaskHistoryStore(Path(td) / "history.json", max_items=20)
            ctrl = BatchQueueController(hist_store, lambda *a, **kw: {}, max_remote_pending=3)
            ctrl.set_paused(True)
            first = ctrl.enqueue_render("image", "seed_0", lambda: None, (), source="mcp")
            self.assertTrue(first["id"])
            specs = [{"kind": "image", "title": f"batch_{i}", "target_fn": lambda: None, "target_args": ()} for i in range(3)]
            with self.assertRaises(RuntimeError):
                ctrl.enqueue_render_batch(specs, source="mcp")
            self.assertEqual(ctrl.snapshot()["pending_count"], 1)


if __name__ == "__main__":
    unittest.main()
