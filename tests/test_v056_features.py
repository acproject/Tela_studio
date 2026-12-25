# -*- coding: utf-8 -*-
"""Regression tests for Tela Studio v0.5.6:
- Issue #85: Storyboard global audio reference (<Audio 1..N>) selects ref2va & emits --ref
- Issue #87: run_tela.py single-instance probe detects live Tela Studio port cleanly
- Engine sync: STUDIO_VERSION == '0.5.6', BEST_TELA_VERSION == '0.5.25', integrity ok
"""

from __future__ import annotations

import http.server
import json
import socket
import tempfile
import threading
import unittest
from pathlib import Path

import run_tela
from studio import app as studio_app
from studio import schemas
from studio.core.integrity_guard import verify_studio_integrity
from tests.test_v055_features import _cfg, _doc, _setup_mock_models


class TestV056Features(unittest.TestCase):
    def test_v056_versions_and_integrity(self):
        self.assertEqual(studio_app.STUDIO_VERSION, "0.5.9")
        self.assertEqual(studio_app.BEST_TELA_VERSION, "0.5.26")
        st = verify_studio_integrity(trigger="startup")
        self.assertTrue(st.get("ok"), st)

    def test_shots_global_audio_ref_selects_ref2va_and_emits_ref(self):
        with tempfile.TemporaryDirectory() as td:
            mdir = Path(td) / "models"
            _setup_mock_models(mdir)
            voice_p = Path(td) / "hero_voice.wav"
            voice_p.write_bytes(b"RIFF" + b"\x00" * 64)
            cfg = _cfg(mdir)
            doc = _doc("0.5.25")

            plan = studio_app.compile_video_plan(
                schemas.VideoGenReq(
                    video_submode="shots",
                    checkpoint="auto",
                    lora="none",
                    sampler="euler",
                    steps=20,
                    mp="0.4",
                    ref_items=[str(voice_p)],
                    shots=[
                        {"prompt": "Shot 1 speaking with <Audio 1> voice.", "seconds": 5},
                        {"prompt": "Shot 2 continuing with <Audio 1> voice.", "seconds": 5, "chain": True},
                    ],
                ),
                cfg,
                doc,
                is_preview=True,
            )
            self.assertFalse(plan["has_errors"], plan["conflicts"])
            self.assertIn("ref2va", plan["effective"]["checkpoint"].lower())
            cmd = plan["cmd"]
            self.assertIn("--shots", cmd)
            ref_vals = [cmd[i + 1] for i in range(len(cmd) - 1) if cmd[i] == "--ref"]
            self.assertTrue(any("hero_voice.wav" in rv for rv in ref_vals), cmd)

    def test_run_tela_probe_detects_live_studio_instance_and_skips_free_ports(self):
        class _Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/api/integrity/status":
                    body = json.dumps({"schema": "tela-studio-integrity-v1", "ok": True}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(404)
                    self.end_headers()

            def log_message(self, _fmt, *args):
                return

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            detected = run_tela._probe_running_studio_port(preferred=port, span=2)
            self.assertEqual(detected, port)
        finally:
            srv.shutdown()
            srv.server_close()

        # After shutdown, probing a guaranteed free ephemeral port returns None
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            free_port = s.getsockname()[1]
        self.assertIsNone(run_tela._probe_running_studio_port(preferred=free_port, span=1))


if __name__ == "__main__":
    unittest.main()
