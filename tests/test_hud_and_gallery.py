"""Unit tests for TelaHudParser (v0.4.x ANSI preview HUD) and gallery filtering."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from studio import app as studio_app


class TelaHudAndGalleryTests(unittest.TestCase):
    def test_hud_parser_preserves_truecolor_frames_across_inplace_row_patches_and_redraws(self):
        hud_frames: list[list[str]] = []
        statuses: list[str] = []
        logs: list[str] = []

        parser = studio_app.TelaHudParser(
            on_hud=lambda rows: hud_frames.append(list(rows)),
            on_status=lambda s: statuses.append(s),
            on_log=lambda msg, **kw: logs.append(msg),
            emit_interval=0.0,
        )

        # 1. Pre-HUD loading status + normal log line
        parser.feed("loading models...\n")
        parser.feed("\r\x1b[38;2;200;195;189mloading 12/50\x1b[K")
        self.assertEqual(logs, ["loading models..."])
        self.assertTrue(any("loading 12/50" in s for s in statuses))

        # 2. Enter HUD with blank/border row + truecolor half-block preview rows + status row
        px_row1 = "\x1b[38;2;240;235;228m\x1b[48;2;60;55;50m▀\x1b[38;2;120;115;110m\x1b[48;2;30;28;26m▀\x1b[0m"
        px_row2 = "\x1b[38;2;90;85;80m\x1b[48;2;20;18;16m▀\x1b[0m"
        frame1 = (
            "\x1b[?25l"
            "  Sfumato Preview\n"           # Note: NO \x1b[K and NO ▀ — must NOT exit HUD!
            "\n"                             # Blank separator row — must NOT exit HUD!
            + px_row1 + "\x1b[K\n"
            + px_row2 + "\x1b[K\n"
            + "step 1/8 · 2.1 s/step\x1b[K\n"
        )
        parser.feed(frame1)
        self.assertTrue(parser.in_hud)
        self.assertEqual(len(parser.rows), 5)
        self.assertEqual(parser.rows[2], px_row1)
        self.assertEqual(parser.rows[3], px_row2)
        self.assertEqual(parser.rows[4], "step 1/8 · 2.1 s/step")

        # 3. tela v0.4.x in-place single-row patch: \x1b[1A\r<new status>\x1b[1B\r
        parser.feed("\x1b[1A\rstep 2/8 · 1.9 s/step\x1b[K\x1b[1B\r")
        self.assertTrue(parser.in_hud)
        self.assertEqual(len(parser.rows), 5)
        # Pixel preview rows MUST remain 100% intact!
        self.assertEqual(parser.rows[2], px_row1)
        self.assertEqual(parser.rows[3], px_row2)
        self.assertEqual(parser.rows[4], "step 2/8 · 1.9 s/step")
        self.assertEqual(hud_frames[-1][2], px_row1)
        self.assertEqual(hud_frames[-1][4], "step 2/8 · 1.9 s/step")

        # 4. Full-frame redraw: \x1b[5A\r + 5 updated rows
        px_row1_v2 = "\x1b[38;2;255;250;245m\x1b[48;2;10;10;10m▀\x1b[0m"
        redraw = (
            "\x1b[5A\r"
            "  Sfumato Preview\n"
            "\n"
            + px_row1_v2 + "\x1b[K\n"
            + px_row2 + "\x1b[K\n"
            + "step 8/8 · done\x1b[K\n"
        )
        parser.feed(redraw)
        self.assertEqual(len(parser.rows), 5)
        self.assertEqual(parser.rows[2], px_row1_v2)
        self.assertEqual(parser.rows[4], "step 8/8 · done")

        # 5. Exit HUD and resume normal logging
        parser.feed("\x1b[?25h\nrender · 5.0 s\n")
        self.assertFalse(parser.in_hud)
        self.assertIn("render · 5.0 s", logs)
        # Pixel preview rows must NEVER have leaked into plain text logs
        self.assertFalse(any("▀" in ln for ln in logs))

    def test_gallery_kind_filter_and_seg_exclusion(self):
        with TemporaryDirectory() as td:
            out = Path(td)
            for sub in ("swaps", "videos", "images"):
                (out / sub).mkdir()
            (out / "swaps" / "swap_1.mp4").write_bytes(b"ok")
            (out / "swaps" / "swap_1_orig_ref.mp4").write_bytes(b"ref")
            (out / "swaps" / "swap_1_seg0.mp4").write_bytes(b"tmpseg")
            (out / "videos" / "vid_1.mp4").write_bytes(b"ok")
            (out / "images" / "img_1.png").write_bytes(b"ok")

            with patch.object(studio_app, "OUTPUT_DIR", out):
                all_items = studio_app.api_gallery()["items"]
                self.assertEqual({x["name"] for x in all_items}, {"swap_1.mp4", "vid_1.mp4", "img_1.png"})
                swap_only = studio_app.api_gallery("swap")["items"]
                self.assertEqual([x["name"] for x in swap_only], ["swap_1.mp4"])
                vid_only = studio_app.api_gallery("video")["items"]
                self.assertEqual([x["name"] for x in vid_only], ["vid_1.mp4"])
                img_only = studio_app.api_gallery("image")["items"]
                self.assertEqual([x["name"] for x in img_only], ["img_1.png"])

    def test_hud_parser_windows_crlf_logs_and_hud_rows(self):
        hud_frames: list[list[str]] = []
        statuses: list[str] = []
        logs: list[str] = []

        parser = studio_app.TelaHudParser(
            on_hud=lambda rows: hud_frames.append(list(rows)),
            on_status=lambda s: statuses.append(s),
            on_log=lambda msg, **kw: logs.append(msg),
            emit_interval=0.0,
        )

        # Normal Windows CRLF lines (such as `tela doctor` or `tela render` startup logs)
        parser.feed("tela 0.4.21\r\ngpu: NVIDIA RTX 5090 (sm_120)\r\nremake guide has 81 frames\r\n")
        self.assertEqual(
            logs,
            ["tela 0.4.21", "gpu: NVIDIA RTX 5090 (sm_120)", "remake guide has 81 frames"],
        )

        # Single-line carriage-return loading bar (Viggle Remake loading phase)
        parser.feed("\r\x1b[38;2;200;195;189mloading 18/50\x1b[K\r\x1b[38;2;200;195;189mloading 50/50\x1b[K")
        self.assertTrue(any("loading 50/50" in s for s in statuses))

        # Windows CRLF HUD frame must NOT wipe rows to ""
        px1 = "\x1b[38;2;240;220;200m\x1b[48;2;40;30;20m▀\x1b[0m"
        px2 = "\x1b[38;2;100;110;120m\x1b[48;2;10;12;14m▀\x1b[0m"
        parser.feed(
            "\x1b[?25l"
            "  Viggle Remake Preview\r\n"
            "\r\n"
            + px1 + "\x1b[K\r\n"
            + px2 + "\x1b[K\r\n"
            + "step 1/6 · 3.1 s/step\x1b[K\r\n"
        )
        self.assertTrue(parser.in_hud)
        self.assertEqual(len(parser.rows), 5)
        self.assertEqual(parser.rows[0], "  Viggle Remake Preview")
        self.assertEqual(parser.rows[1], "")
        self.assertEqual(parser.rows[2], px1)
        self.assertEqual(parser.rows[3], px2)
        self.assertEqual(parser.rows[4], "step 1/6 · 3.1 s/step")

        # In-place row patch after CRLF HUD keeps pixels intact
        parser.feed("\x1b[1A\rstep 2/6 · 2.9 s/step\x1b[K\x1b[1B\r")
        self.assertEqual(parser.rows[2], px1)
        self.assertEqual(parser.rows[4], "step 2/6 · 2.9 s/step")

        # Exit HUD with CRLF summary line
        parser.feed("\x1b[?25h\r\ndone · 18.4 s\r\n")
        self.assertFalse(parser.in_hud)
        self.assertIn("done · 18.4 s", logs)
        self.assertFalse(any("▀" in ln for ln in logs))

    def test_task_manager_hud_milestones_deduplicated(self):
        tm = studio_app.TaskManager()
        tm.update_hud_status("\x1b[38;2;200;195;189mloading 1/50\x1b[0m")
        tm.update_hud_status("loading 25/50")
        tm.update_hud_status("encode guide 81f")
        tm.update_hud(["  Preview", "step 1/6 · 3.1 s/step"])
        tm.update_hud(["  Preview", "step 1/6 · 3.0 s/step"])  # same milestone -> deduplicated
        tm.update_hud(["  Preview", "step 2/6 · 2.8 s/step"])
        tm.update_hud_status("decode 81f")

        milestones = [ln for ln in tm.history if "[Tela] " in ln]
        self.assertEqual(len(milestones), 5)
        self.assertIn("loading 1/50", milestones[0])
        self.assertIn("encode guide 81f", milestones[1])
        self.assertIn("step 1/6", milestones[2])
        self.assertIn("step 2/6", milestones[3])
        self.assertIn("decode 81f", milestones[4])

    def test_gallery_per_folder_retention_prevents_starvation(self):
        import os

        with TemporaryDirectory() as td:
            out = Path(td)
            for sub in ("swaps", "videos", "images"):
                (out / sub).mkdir()
            # Older swaps & videos
            for i in range(2):
                p = out / "swaps" / f"swap_{i}.mp4"
                p.write_bytes(b"ok")
                os.utime(p, (1000 + i, 1000 + i))
                v = out / "videos" / f"vid_{i}.mp4"
                v.write_bytes(b"ok")
                os.utime(v, (1100 + i, 1100 + i))
            # 30 newer images
            for i in range(30):
                im = out / "images" / f"img_{i:02d}.png"
                im.write_bytes(b"ok")
                os.utime(im, (2000 + i, 2000 + i))

            with patch.object(studio_app, "OUTPUT_DIR", out):
                # Default gallery returns up to 500 per folder (all 30 images + 2 swaps + 2 videos)
                default_items = studio_app.api_gallery()["items"]
                by_kind_default = {"swap": [], "video": [], "image": []}
                for it in default_items:
                    by_kind_default[it["kind"]].append(it["name"])
                self.assertEqual(len(by_kind_default["swap"]), 2)
                self.assertEqual(len(by_kind_default["video"]), 2)
                self.assertEqual(len(by_kind_default["image"]), 30)

                # Explicit per-folder limit=24 preserves older swaps/videos while trimming images to newest 24
                items = studio_app.api_gallery(limit=24)["items"]
                by_kind = {"swap": [], "video": [], "image": []}
                for it in items:
                    by_kind[it["kind"]].append(it["name"])
                self.assertEqual(len(by_kind["swap"]), 2)
                self.assertEqual(len(by_kind["video"]), 2)
                self.assertEqual(len(by_kind["image"]), 24)
                self.assertIn("img_29.png", by_kind["image"])
                self.assertNotIn("img_00.png", by_kind["image"])

    def test_prompt_reuse_temp_vs_saved_lifecycle(self):
        with TemporaryDirectory() as td:
            prompts_file = Path(td) / "studio_prompts.json"
            with patch.object(studio_app, "PROMPTS_FILE", prompts_file), \
                 patch.object(studio_app, "_SESSION_PROMPTS", []):
                # Invalid temp kind is safely ignored (returns item=None)
                bad_tmp = studio_app.api_record_temp_prompt(studio_app.PromptItemReq(kind="bogus", text="hello"))
                self.assertIsNone(bad_tmp["item"])
                self.assertEqual(bad_tmp["temp"], [])

                # Empty / invalid saved requests rejected with HTTP 400
                with self.assertRaises(HTTPException):
                    studio_app.api_save_prompt(studio_app.PromptItemReq(kind="bogus", text="hello"))
                with self.assertRaises(HTTPException):
                    studio_app.api_save_prompt(studio_app.PromptItemReq(kind="video", text="   "))

                # Temporary session prompt stays in RAM only (no disk file created)
                r1 = studio_app.api_record_temp_prompt(
                    studio_app.PromptItemReq(kind="video", text="A cinematic crane shot of Tokyo at night")
                )
                self.assertEqual(len(r1["temp"]), 1)
                self.assertFalse(prompts_file.exists())

                # Prefix edit within 45s updates in place rather than duplicating
                r2 = studio_app.api_record_temp_prompt(
                    studio_app.PromptItemReq(kind="video", text="A cinematic crane shot of Tokyo at night in heavy rain")
                )
                self.assertEqual(len(r2["temp"]), 1)
                self.assertIn("heavy rain", r2["temp"][0]["text"])
                temp_id = r2["temp"][0]["id"]

                # Saved prompt persists to disk
                r3 = studio_app.api_save_prompt(studio_app.PromptItemReq(kind="video", text=r2["temp"][0]["text"]))
                self.assertTrue(prompts_file.is_file())
                self.assertEqual(len(r3["saved"]), 1)
                saved_id = r3["saved"][0]["id"]

                # Delete temp prompt removes it from RAM
                after_tmp_del = studio_app.api_delete_temp_prompt(temp_id)
                self.assertEqual(len(after_tmp_del["temp"]), 0)
                self.assertEqual(len(after_tmp_del["saved"]), 1)

                # Simulate next Studio startup: RAM cleared, saved prompts remain
                studio_app._SESSION_PROMPTS.clear()
                after_restart = studio_app.api_list_prompts("video")
                self.assertEqual(len(after_restart["temp"]), 0)
                self.assertEqual(len(after_restart["saved"]), 1)
                self.assertIn("heavy rain", after_restart["saved"][0]["text"])

                # Delete saved prompt removes it from disk
                after_del = studio_app.api_delete_saved_prompt(saved_id)
                self.assertEqual(len(after_del["saved"]), 0)


if __name__ == "__main__":
    unittest.main()
