# -*- coding: utf-8 -*-
"""Regression tests for Tela Studio v0.5.7 (Issues #92/#94/#95, PR #90 hardening, Canvas v1.0.11 & Preset Export)."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from studio import app as studio_app
from studio.canvas_patch_updater import _fetch_manifest
from studio.services.generation_runner import (
    _execute_planned_tela_cmds,
    _locate_relayvsr_io_indices,
    _run_tela_cmd_with_relayvsr_chunking,
)
from studio.services.local_ai_agent import unload_local_llm_models


class V057ReleaseTests(unittest.TestCase):
    def test_issue94_preserves_stage1_video_when_stage2_upscale_fails(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            stage2_tmp = root / "vid_demo_stage2_tmp.mp4"
            stage2_tmp_json = root / "vid_demo_stage2_tmp.json"
            out_path = root / "vid_demo.mp4"
            logs: list[str] = []

            class FakeTasks:
                def log(self, msg: str) -> None:
                    logs.append(msg)

                def run_cmd(self, cmd, **kwargs):
                    if cmd == ["stage1"]:
                        stage2_tmp.write_bytes(b"stage1-video-bytes")
                        stage2_tmp_json.write_text('{"ok": true}', encoding="utf-8")
                        return 0
                    return 1  # Stage 2 pixel upscale fails

            plan = {
                "cmd": ["stage1"],
                "post_upscale_cmd": ["stage2"],
                "stage2_tmp_path": str(stage2_tmp),
            }
            with patch.object(studio_app, "TASKS", FakeTasks()), patch(
                "studio.services.generation_runner._enforce_worker_integrity"
            ):
                rc = _execute_planned_tela_cmds(plan, {}, out_path, out_path, False)

            self.assertEqual(rc, 1)
            preserved = Path(plan.get("_preserved_stage1_path") or "")
            self.assertTrue(preserved.is_file(), f"Stage 1 output must be preserved, logs={logs}")
            self.assertEqual(preserved.name, "vid_demo_stage1_saved.mp4")
            self.assertEqual(preserved.read_bytes(), b"stage1-video-bytes")
            self.assertTrue(preserved.with_suffix(".json").is_file())
            self.assertFalse(stage2_tmp.exists())
            self.assertTrue(any("已保留阶段 1" in line for line in logs))

    def test_issue94_cleans_stage2_tmp_when_both_stages_succeed(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            stage2_tmp = root / "vid_ok_stage2_tmp.mp4"
            out_path = root / "vid_ok.mp4"

            class FakeTasks:
                def log(self, msg: str) -> None:
                    pass

                def run_cmd(self, cmd, **kwargs):
                    if cmd == ["stage1"]:
                        stage2_tmp.write_bytes(b"stage1")
                        return 0
                    out_path.write_bytes(b"stage2-final")
                    return 0

            plan = {
                "cmd": ["stage1"],
                "post_upscale_cmd": ["stage2"],
                "stage2_tmp_path": str(stage2_tmp),
            }
            with (
                patch.object(studio_app, "TASKS", FakeTasks()),
                patch("studio.services.generation_runner._enforce_worker_integrity"),
                patch("studio.services.generation_runner._verify_stage2_output_media", return_value=("verified", "")),
            ):
                rc = _execute_planned_tela_cmds(plan, {}, out_path, out_path, False)

            self.assertEqual(rc, 0)
            self.assertTrue(out_path.is_file())
            self.assertFalse(stage2_tmp.exists())
            self.assertNotIn("_preserved_stage1_path", plan)

    def test_issue95_relayvsr_long_video_auto_chunking_and_concat(self):
        ok, in_i, out_i = _locate_relayvsr_io_indices(
            ["tela.exe", "upscale", "-i", "a.mp4", "--upscaler", "relayvsr:2", "-o", "b.mp4"]
        )
        self.assertTrue(ok)
        self.assertEqual((in_i, out_i), (3, 7))

        with TemporaryDirectory() as td:
            root = Path(td)
            in_vid = root / "long_input.mp4"
            out_vid = root / "long_upscaled.mp4"
            in_vid.write_bytes(b"fake-long-mp4")
            ran_cmds: list[list[str]] = []
            logs: list[str] = []

            class FakeTasks:
                def log(self, msg: str) -> None:
                    logs.append(msg)

                def run_cmd(self, cmd, **kwargs):
                    ran_cmds.append(list(cmd))
                    Path(cmd[cmd.index("-o") + 1]).write_bytes(b"upscaled-chunk")
                    return 0

            def fake_subproc_run(argv, **kwargs):
                res = MagicMock(returncode=0, stderr="")
                if "-f" in argv and "segment" in argv:
                    pat = Path(argv[-1])
                    (pat.parent / "seg_000.mp4").write_bytes(b"s0")
                    (pat.parent / "seg_001.mp4").write_bytes(b"s1")
                    (pat.parent / "seg_002.mp4").write_bytes(b"s2")
                elif "concat" in argv:
                    Path(argv[-1]).write_bytes(b"concatenated-final")
                return res

            cmd = ["tela.exe", "upscale", "-i", str(in_vid), "--upscaler", "relayvsr:2", "-o", str(out_vid)]
            with patch.object(studio_app, "probe_media_file", return_value={"duration": 95.0}), patch.object(
                studio_app, "find_tool", return_value="ffmpeg.exe"
            ), patch("studio.services.generation_runner._safe_tela_io_dir", return_value=root), patch(
                "studio.services.generation_runner.subprocess.run", side_effect=fake_subproc_run
            ):
                rc = _run_tela_cmd_with_relayvsr_chunking(cmd, tasks=FakeTasks(), runtime_env={})

            self.assertEqual(rc, 0)
            self.assertEqual(len(ran_cmds), 3)
            self.assertTrue(out_vid.is_file())
            self.assertEqual(out_vid.read_bytes(), b"concatenated-final")
            self.assertTrue(any("分段超分" in line for line in logs))

    def test_issue92_unload_local_llm_ollama_lmstudio_and_endpoint(self):
        fake_req = MagicMock()
        ps_resp = MagicMock(ok=True)
        ps_resp.json.return_value = {"models": [{"name": "qwen2.5-vl:7b"}]}
        gen_resp = MagicMock(ok=True)
        fake_req.get.return_value = ps_resp
        fake_req.post.return_value = gen_resp

        fake_lms_proc = MagicMock(returncode=0, stdout="Unloaded all models", stderr="")
        with patch.object(studio_app, "requests", fake_req), patch(
            "studio.services.local_ai_agent._find_lms_cli", return_value="lms.exe"
        ), patch("studio.services.local_ai_agent.subprocess.run", return_value=fake_lms_proc) as mock_sub:
            res = unload_local_llm_models({"llm_api_base": "http://127.0.0.1:11434/v1"})

        self.assertTrue(res["ok"])
        self.assertIn("Ollama:qwen2.5-vl:7b", res["unloaded"])
        self.assertIn("LM Studio (all)", res["unloaded"])
        fake_req.post.assert_called()
        posted_json = fake_req.post.call_args.kwargs.get("json") or {}
        self.assertEqual(posted_json.get("keep_alive"), 0)
        mock_sub.assert_called_once()

        client = TestClient(studio_app.app)
        with patch("studio.services.comfy_llm.unload_local_llm_models", return_value=res):
            r_api = client.post("/api/llm/unload-local")
        self.assertEqual(r_api.status_code, 200)
        self.assertTrue(r_api.json().get("ok"))

    def test_pr90_manifest_mirror_rejects_untrusted_host(self):
        with patch("studio.canvas_patch_updater._manifest_urls", return_value=["https://evil.example.com/manifest.json"]):
            with self.assertRaises(ValueError):
                _fetch_manifest()

    def test_canvas_v1011_preserves_v056_fixes_and_config_center_experimental_export(self):
        root = Path(__file__).resolve().parents[1]
        canvas_js = (root / "studio" / "static" / "canvas" / "tela-canvas.js").read_text(encoding="utf-8")
        canvas_css = (root / "studio" / "static" / "canvas" / "tela-canvas.css").read_text(encoding="utf-8")
        self.assertIn("PATCH_CURRENT_VERSION = '1.0.12'", canvas_js)
        self.assertIn("async function resumeRunningNodes()", canvas_js)
        self.assertIn("void resumeRunningNodes();", canvas_js)
        self.assertIn(".tc-node-top > *,.tc-node-scroll > *{flex-shrink:0;}", canvas_css)
        self.assertIn(".tc-ref-list > *{flex-shrink:0;}", canvas_css)

        pw_js = (root / "studio" / "static" / "js" / "workspaces" / "preset-workshop.js").read_text(encoding="utf-8")
        idx_html = (root / "studio" / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn("pwExportMyBundle", pw_js)
        self.assertIn("pw-exp-tag", pw_js)
        self.assertIn("pw-cfg-exp", pw_js)
        self.assertIn("实验模式", pw_js)
        self.assertIn("cfgLlmAutoUnload", idx_html)
        self.assertIn("unloadLocalLlmVram", idx_html)


if __name__ == "__main__":
    unittest.main()
