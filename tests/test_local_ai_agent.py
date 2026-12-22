# -*- coding: utf-8 -*-
"""Unit tests for local AI agent discovery, CLI/HTTP adapters, and FastAPI wiring."""

from __future__ import annotations

import base64
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from studio import app as studio_app
from studio.services import local_ai_agent as la

_TINY_PNG_URI = (
    "data:image/png;base64,"
    + base64.b64encode(
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
        b"\x00\x00\x03\x01\x01\x00\xc9\xfe\x92\xef\x00\x00\x00\x00IEND\xaeB`\x82"
    ).decode("ascii")
)


class LocalAiAgentTests(unittest.TestCase):
    def setUp(self):
        la.invalidate_local_agent_cache()

    def tearDown(self):
        la.invalidate_local_agent_cache()

    def test_discover_local_ai_agents_filters_broken_and_caches(self):
        bins = {
            "claude": r"C:\fake\claude.exe",
            "codex": r"C:\fake\codex.cmd",
            "opencode": r"C:\fake\opencode.cmd",
        }
        run_calls: list[list[str]] = []

        def fake_run(argv, **kwargs):
            run_calls.append(list(argv))
            exe = argv[0].lower()
            if "claude" in exe:
                return SimpleNamespace(returncode=0, stdout="2.1.288 (Claude Code)\n", stderr="")
            if "codex" in exe:
                return SimpleNamespace(returncode=0, stdout="codex-cli 0.164.0\n", stderr="WARNING: temp dir")
            return SimpleNamespace(returncode=1, stdout="", stderr="Error: Cannot find module")

        def fake_get(url, timeout=1.0):
            if "11434/api/tags" in url:
                return SimpleNamespace(
                    ok=True,
                    json=lambda: {"models": [{"name": "llama3:8b"}, {"name": "qwen2.5-vl:7b"}]},
                )
            raise ConnectionError("refused")

        with patch.object(la, "_find_cli_binary", side_effect=lambda name, extra=(): bins.get(name, "")), \
             patch.object(la, "_has_desktop_hint", return_value=False), \
             patch.object(studio_app.subprocess, "run", side_effect=fake_run), \
             patch.object(studio_app.requests, "get", side_effect=fake_get):
            res1 = la.discover_local_ai_agents(force=True)
            first_calls = len(run_calls)
            res2 = la.discover_local_ai_agents(force=False)
            cached_calls = len(run_calls)
            res3 = la.discover_local_ai_agents(force=True)

        self.assertTrue(res1["ok"])
        self.assertEqual(res1["recommended_id"], "ollama")
        self.assertEqual(res1["ready_count"], 3)
        by_id = {a["id"]: a for a in res1["agents"]}
        self.assertTrue(by_id["claude"]["available"])
        self.assertTrue(by_id["codex"]["available"])
        self.assertFalse(by_id["opencode"]["available"])
        self.assertEqual(by_id["opencode"]["status"], "broken")
        self.assertTrue(by_id["ollama"]["available"])
        self.assertEqual(by_id["ollama"]["default_model"], "qwen2.5-vl:7b")
        self.assertFalse(by_id["lmstudio"]["available"])
        self.assertFalse(by_id["openclaw"]["available"])
        self.assertEqual(res2["ready_count"], 3)
        self.assertEqual(first_calls, cached_calls)
        self.assertGreater(len(run_calls), cached_calls)
        self.assertEqual(res3["recommended_id"], "ollama")

    def test_claude_text_only_and_no_bare_and_strips_claudecode(self):
        fake_agent = {
            "id": "claude",
            "name": "Claude Code",
            "kind": "cli",
            "path": r"C:\fake\claude.exe",
            "available": True,
            "models": ["sonnet"],
            "default_model": "",
        }
        captured: dict = {}

        def fake_run(argv, **kwargs):
            captured["argv"] = list(argv)
            captured["kwargs"] = kwargs
            return SimpleNamespace(returncode=0, stdout=json.dumps({"type": "result", "result": "OK"}), stderr="")

        with patch.object(la, "resolve_local_ai_agent", return_value=fake_agent), \
             patch.dict(studio_app.os.environ, {"CLAUDECODE": "1", "CLAUDE_CODE_ENTRYPOINT": "cli"}, clear=False), \
             patch.object(studio_app.subprocess, "run", side_effect=fake_run):
            reply, label = la.run_local_agent_chat(
                {"llm_provider": "local_agent", "llm_local_agent": "claude", "llm_local_agent_model": "sonnet"},
                messages=[{"role": "system", "content": "Be brief."}, {"role": "user", "content": "Say OK"}],
            )

        self.assertEqual(reply, "OK")
        self.assertEqual(label, "Claude Code (sonnet)")
        argv = captured["argv"]
        self.assertIn("--output-format", argv)
        self.assertIn("json", argv)
        self.assertIn("--model", argv)
        self.assertIn("sonnet", argv)
        self.assertNotIn("--bare", argv)
        self.assertNotIn("CLAUDECODE", captured["kwargs"]["env"])
        self.assertNotIn("CLAUDE_CODE_ENTRYPOINT", captured["kwargs"]["env"])
        self.assertIn("Say OK", captured["kwargs"]["input"])
        self.assertIn("Be brief.", captured["kwargs"]["input"])

    def test_claude_multimodal_stream_json(self):
        fake_agent = {
            "id": "claude",
            "name": "Claude Code",
            "kind": "cli",
            "path": r"C:\fake\claude.exe",
            "available": True,
            "models": ["sonnet"],
            "default_model": "",
        }
        captured: dict = {}

        def fake_run(argv, **kwargs):
            captured["argv"] = list(argv)
            captured["stdin"] = kwargs["input"]
            out = "\n".join([
                json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "draft"}]}}),
                json.dumps({"type": "result", "is_error": False, "result": "A red square."}),
            ])
            return SimpleNamespace(returncode=0, stdout=out, stderr="")

        with patch.object(la, "resolve_local_ai_agent", return_value=fake_agent), \
             patch.object(studio_app.subprocess, "run", side_effect=fake_run):
            reply, label = la.run_local_agent_chat(
                {"llm_provider": "local_agent", "llm_local_agent": "claude"},
                messages=[{
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "Describe this"},
                        {"type": "image_url", "image_url": {"url": _TINY_PNG_URI}},
                    ],
                }],
            )

        self.assertEqual(reply, "A red square.")
        self.assertEqual(label, "Claude Code")
        self.assertIn("--input-format", captured["argv"])
        self.assertIn("stream-json", captured["argv"])
        self.assertIn("--verbose", captured["argv"])
        payload = json.loads(captured["stdin"].strip())
        self.assertEqual(payload["type"], "user")
        types = [b["type"] for b in payload["message"]["content"]]
        self.assertEqual(types, ["text", "image"])
        self.assertEqual(payload["message"]["content"][1]["source"]["media_type"], "image/png")

    def test_codex_multimodal_writes_image_and_reads_output_file(self):
        fake_agent = {
            "id": "codex",
            "name": "OpenAI Codex CLI",
            "kind": "cli",
            "path": r"C:\fake\codex.cmd",
            "available": True,
            "models": ["o4-mini"],
            "default_model": "",
        }
        seen: dict = {}

        def fake_run(argv, **kwargs):
            seen["argv"] = list(argv)
            out_idx = argv.index("-o") + 1
            img_idx = argv.index("-i") + 1
            seen["img_exists"] = Path(argv[img_idx]).is_file()
            Path(argv[out_idx]).write_text("Codex OK", encoding="utf-8")
            return SimpleNamespace(returncode=0, stdout="noisy log", stderr="WARNING: stale arg0 dir")

        with patch.object(la, "resolve_local_ai_agent", return_value=fake_agent), \
             patch.object(studio_app.subprocess, "run", side_effect=fake_run):
            reply, label = la.run_local_agent_chat(
                {"llm_provider": "local_agent", "llm_local_agent": "codex", "llm_local_agent_model": "o4-mini"},
                messages=[{
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "Inspect"},
                        {"type": "image_url", "image_url": {"url": _TINY_PNG_URI}},
                    ],
                }],
            )

        self.assertTrue(seen["img_exists"])
        self.assertEqual(reply, "Codex OK")
        self.assertEqual(label, "OpenAI Codex CLI (o4-mini)")
        self.assertIn("exec", seen["argv"])
        self.assertEqual(seen["argv"][-1], "-")

    def test_ollama_http_agent_dispatch(self):
        fake_agent = {
            "id": "ollama",
            "name": "Ollama",
            "kind": "http",
            "base_url": "http://127.0.0.1:11434/v1",
            "default_model": "qwen2.5-vl:7b",
            "models": ["qwen2.5-vl:7b"],
            "available": True,
        }
        resp = SimpleNamespace(ok=True, status_code=200, text="", json=lambda: {"choices": [{"message": {"content": "Ollama OK"}}]})
        with patch.object(la, "resolve_local_ai_agent", return_value=fake_agent), \
             patch.object(studio_app.requests, "post", return_value=resp) as post_mock:
            reply, label = la.run_local_agent_chat(
                {"llm_provider": "local_agent", "llm_local_agent": "ollama"},
                messages=[{"role": "user", "content": "hi"}],
            )
        self.assertEqual(reply, "Ollama OK")
        self.assertEqual(label, "Ollama (qwen2.5-vl:7b)")
        self.assertEqual(post_mock.call_args.args[0], "http://127.0.0.1:11434/v1/chat/completions")
        self.assertEqual(post_mock.call_args.kwargs["json"]["model"], "qwen2.5-vl:7b")

    def test_unauthenticated_claude_and_codex_skipped_for_antigravity_and_zcode(self):
        bins = {
            "agy": r"C:\fake\agy.exe",
            "zcode": r"C:\fake\zcode.cmd",
            "claude": r"C:\fake\claude.exe",
            "codex": r"C:\fake\codex.cmd",
        }

        def fake_run(argv, **kwargs):
            exe = argv[0].lower()
            if "agy" in exe:
                return SimpleNamespace(returncode=0, stdout="agy 1.2.3\n", stderr="")
            if "zcode" in exe:
                return SimpleNamespace(returncode=0, stdout="zcode-app-cli 4.1.2-52\n", stderr="")
            if "claude" in exe:
                if "auth" in argv:
                    return SimpleNamespace(returncode=1, stdout='{"loggedIn": false}', stderr="")
                return SimpleNamespace(returncode=0, stdout="2.1.288 (Claude Code)\n", stderr="")
            if "codex" in exe:
                if "login" in argv:
                    return SimpleNamespace(returncode=1, stdout="Not logged in", stderr="")
                return SimpleNamespace(returncode=0, stdout="codex-cli 0.164.0\n", stderr="")
            return SimpleNamespace(returncode=1, stdout="", stderr="")

        with patch.object(la, "_find_cli_binary", side_effect=lambda name, extra=(): bins.get(name, "")), \
             patch.object(la, "_has_desktop_hint", return_value=False), \
             patch.object(studio_app.subprocess, "run", side_effect=fake_run), \
             patch.object(studio_app.requests, "get", side_effect=ConnectionError("refused")):
            res = la.discover_local_ai_agents(force=True)

        by_id = {a["id"]: a for a in res["agents"]}
        self.assertEqual(res["recommended_id"], "antigravity")
        self.assertTrue(by_id["antigravity"]["available"])
        self.assertEqual(by_id["antigravity"]["version"], "v1.2.3")
        self.assertTrue(by_id["zcode"]["available"])
        self.assertEqual(by_id["zcode"]["version"], "v4.1.2-52")
        self.assertFalse(by_id["claude"]["available"])
        self.assertEqual(by_id["claude"]["status"], "unauthenticated")
        self.assertEqual(by_id["claude"]["version"], "v2.1.288")
        self.assertFalse(by_id["codex"]["available"])
        self.assertEqual(by_id["codex"]["status"], "unauthenticated")
        self.assertEqual(by_id["codex"]["version"], "v0.164.0")

    def test_new_agent_adapters_antigravity_zcode_workbuddy_dsh(self):
        cases = [
            ("antigravity", "Antigravity (agy)", r"C:\fake\agy.exe", '{"result": "AGY OK"}', "AGY OK", "gemini-4-hydrogen"),
            ("zcode", "ZCode", r"C:\fake\zcode.cmd", '{"response": "ZCODE OK"}', "ZCODE OK", "glm-5"),
            ("workbuddy", "WorkBuddy / CodeBuddy", r"C:\fake\codebuddy.cmd", "WORKBUDDY OK\n", "WORKBUDDY OK", ""),
            ("dsh", "DeepSeek Harness", r"C:\fake\dsh.cmd", "DSH OK\n", "DSH OK", ""),
        ]
        for aid, name, exe, stdout_txt, expected, model in cases:
            fake_agent = {"id": aid, "name": name, "kind": "cli", "path": exe, "available": True, "models": [], "default_model": ""}
            seen: dict = {}

            def fake_run(argv, **kwargs):
                seen["argv"] = list(argv)
                seen["stdin"] = kwargs.get("input", "")
                return SimpleNamespace(returncode=0, stdout=stdout_txt, stderr="")

            with patch.object(la, "resolve_local_ai_agent", return_value=fake_agent), \
                 patch.object(studio_app.subprocess, "run", side_effect=fake_run):
                reply, _ = la.run_local_agent_chat(
                    {"llm_provider": "local_agent", "llm_local_agent": aid, "llm_local_agent_model": model},
                    messages=[{"role": "user", "content": "Say OK"}],
                )
            self.assertEqual(reply, expected, aid)
            if aid == "antigravity":
                self.assertIn("--disable-slash-commands", seen["argv"])
                self.assertIn("--output-format", seen["argv"])
                self.assertIn("gemini-4-hydrogen", seen["argv"])
                self.assertEqual(seen["stdin"], "")
                p_idx = seen["argv"].index("-p") + 1
                self.assertIn("Say OK", seen["argv"][p_idx])
            elif aid == "zcode":
                self.assertIn("--cwd", seen["argv"])
                self.assertIn("--no-color", seen["argv"])
                self.assertIn("--json", seen["argv"])
                self.assertIn("glm-5", seen["argv"])
            elif aid == "dsh":
                self.assertEqual(seen["argv"][1], "headless")

    def test_antigravity_long_and_multimodal_writes_prompt_file(self):
        fake_agent = {"id": "antigravity", "name": "Antigravity (agy)", "kind": "cli", "path": r"C:\fake\agy.exe", "available": True, "models": [], "default_model": ""}
        long_sys = "S" * 22000
        seen: dict = {}

        def fake_run(argv, **kwargs):
            cwd = Path(kwargs["cwd"])
            seen["argv"] = list(argv)
            seen["stdin"] = kwargs.get("input", "")
            seen["prompt_txt"] = (cwd / "prompt.txt").read_text(encoding="utf-8") if (cwd / "prompt.txt").is_file() else ""
            seen["img_exists"] = (cwd / "img_1.png").is_file()
            return SimpleNamespace(returncode=0, stdout='{"result": "LONG OK"}', stderr="")

        with patch.object(la, "resolve_local_ai_agent", return_value=fake_agent), \
             patch.object(studio_app.subprocess, "run", side_effect=fake_run):
            reply, _ = la.run_local_agent_chat(
                {"llm_provider": "local_agent", "llm_local_agent": "antigravity"},
                messages=[
                    {"role": "system", "content": long_sys},
                    {"role": "user", "content": [{"type": "text", "text": "Write video prompt"}, {"type": "image_url", "image_url": {"url": _TINY_PNG_URI}}]},
                ],
            )
        self.assertEqual(reply, "LONG OK")
        self.assertEqual(seen["stdin"], "")
        self.assertIn("--dangerously-skip-permissions", seen["argv"])
        self.assertIn("--disable-slash-commands", seen["argv"])
        self.assertTrue(seen["img_exists"])
        self.assertIn("S" * 100, seen["prompt_txt"])
        self.assertIn("img_1.png", seen["prompt_txt"])
        self.assertIn("Write video prompt", seen["prompt_txt"])

    def test_settings_modal_widened_and_provider_presets_present(self):
        root = Path(__file__).resolve().parents[1]
        html = (root / "studio" / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn('max-width:860px', html)
        for preset_id in ("doubao", "deepseek", "zhipu", "qwen", "kimi"):
            self.assertIn(f"applyLlmApiPreset('{preset_id}')", html)

    def test_api_endpoints_settings_test_polish_and_analyze(self):
        client = TestClient(studio_app.app)
        fake_scan = {
            "ok": True,
            "agents": [{"id": "claude", "name": "Claude Code", "kind": "cli", "available": True, "status": "ready", "version": "2.1.288", "models": ["sonnet"], "supports_vision": True}],
            "recommended_id": "claude",
            "ready_count": 1,
            "scanned_at": 1.0,
        }
        with TemporaryDirectory() as td:
            cfg_file = Path(td) / "studio_config.json"
            out_dir = Path(td) / "outputs"
            (out_dir / "uploads").mkdir(parents=True)
            role_img = out_dir / "uploads" / "role.png"
            role_img.write_bytes(base64.b64decode(_TINY_PNG_URI.split(",", 1)[1]))

            with patch.object(studio_app, "CONFIG_FILE", cfg_file), \
                 patch.object(studio_app, "OUTPUT_DIR", out_dir), \
                 patch.object(studio_app, "discover_local_ai_agents", return_value=fake_scan), \
                 patch.object(studio_app, "local_agent_configured", return_value=True):
                r_scan = client.get("/api/llm/local-agents?force=true")
                self.assertEqual(r_scan.status_code, 200)
                self.assertEqual(r_scan.json()["recommended_id"], "claude")

                r_set = client.post(
                    "/api/settings",
                    json={"llm_provider": "local_agent", "llm_local_agent": "claude", "llm_local_agent_model": "sonnet", "llm_api_base": ""},
                )
                self.assertEqual(r_set.status_code, 200, r_set.text)
                cfg_out = r_set.json()["config"]
                self.assertEqual(cfg_out["llm_provider"], "local_agent")
                self.assertEqual(cfg_out["llm_local_agent"], "claude")
                self.assertEqual(cfg_out["llm_local_agent_model"], "sonnet")

                with patch.object(studio_app, "run_local_agent_chat", return_value=("OK", "Claude Code (sonnet)")) as chat_mock:
                    r_test = client.post("/api/llm/test", json={"llm_provider": "local_agent", "llm_local_agent": "claude", "llm_local_agent_model": "sonnet"})
                    self.assertEqual(r_test.status_code, 200, r_test.text)
                    self.assertEqual(r_test.json()["provider"], "local_agent")
                    self.assertEqual(r_test.json()["model"], "Claude Code (sonnet)")
                    self.assertEqual(chat_mock.call_count, 1)

                with patch.object(studio_app, "run_local_agent_chat", return_value=("A warm sunlit portrait.", "Claude Code (sonnet)")):
                    r_pol = client.post("/api/polish-prompt", json={"mode": "image", "raw_text": "portrait"})
                    self.assertEqual(r_pol.status_code, 200, r_pol.text)
                    self.assertEqual(r_pol.json()["engine"], "local_agent")
                    self.assertIn("sunlit portrait", r_pol.json()["prompt"])

                analyze_json = json.dumps({"role_desc": "young woman in blue jacket", "char_type": "realistic", "is_turnaround": False, "crop_warning": ""})
                with patch.object(studio_app, "run_local_agent_chat", return_value=(analyze_json, "Claude Code (sonnet)")):
                    r_ana = client.post("/api/analyze-media", json={"role_image": str(role_img)})
                    self.assertEqual(r_ana.status_code, 200, r_ana.text)
                    self.assertEqual(r_ana.json()["model"], "Claude Code (sonnet)")
                    self.assertEqual(r_ana.json()["role_desc"], "young woman in blue jacket")


if __name__ == "__main__":
    unittest.main()
