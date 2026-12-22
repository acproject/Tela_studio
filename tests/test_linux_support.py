# -*- coding: utf-8 -*-
"""Linux cross-platform support and Infinite Canvas route security tests."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from fastapi import HTTPException
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import studio.app as studio_app
from studio import updater
from studio.core import context as core_context, hardware_doctor, integrity_guard
from studio.routes import canvas_routes
from studio.services import model_env_ops
from tools import build_release


class LinuxLauncherAndIntegrityTests(unittest.TestCase):
    def test_shell_scripts_lf_and_requirements(self):
        sh_top = ROOT / "启动Tela创作中台.sh"
        sh_boot = ROOT / "studio" / "bootstrap.sh"
        gitattr = ROOT / ".gitattributes"
        gitignore = ROOT / ".gitignore"

        self.assertTrue(sh_top.is_file())
        self.assertTrue(sh_boot.is_file())
        self.assertTrue(gitattr.is_file())

        for p in (sh_top, sh_boot, gitattr):
            raw = p.read_bytes()
            self.assertNotIn(b"\r\n", raw, f"{p.name} must use pure LF line endings")
            self.assertNotIn(b"\r", raw, f"{p.name} must not contain CR bytes")

        self.assertIn("*.sh text eol=lf", gitattr.read_text(encoding="utf-8"))
        self.assertIn(".deps/", gitignore.read_text(encoding="utf-8"))

        boot_txt = sh_boot.read_text(encoding="utf-8")
        self.assertTrue(boot_txt.startswith("#!/usr/bin/env bash"))
        self.assertIn("v0.5.7", boot_txt)
        self.assertIn("python3.13", boot_txt)
        self.assertIn("PIL", boot_txt)
        for cand in ("tela-linux-x86_64-cu134", "tela-linux-x86_64-cu128", "tela-linux-x86_64", "tela"):
            self.assertIn(cand, boot_txt)

    def test_integrity_updater_and_build_release_linux_entries(self):
        self.assertIn(".sh", integrity_guard.TEXT_HASH_EXTENSIONS)
        self.assertNotIn("启动Tela创作中台.sh", integrity_guard.PROTECTED_RELATIVE_PATHS)
        self.assertIn("studio/bootstrap.sh", integrity_guard.PROTECTED_RELATIVE_PATHS)
        self.assertEqual(len(integrity_guard.PROTECTED_RELATIVE_PATHS), 10)

        self.assertIn("启动Tela创作中台.sh", updater.ALLOWED_TOP_FILES)
        self.assertNotIn("启动Tela创作中台.sh", build_release.TOP_LEVEL_FILES)
        self.assertNotIn("启动Tela创作中台.sh", build_release.REQUIRED_IN_ZIP)
        self.assertIn("studio/bootstrap.sh", build_release.REQUIRED_IN_ZIP)
        self.assertIn("docs/infinite-canvas.md", build_release.DOC_FILES)

        # Platform release zip selection & dynamic bin label
        assets = [
            {"name": "Tela-H3-Studio-v0.5.5.zip", "browser_download_url": "https://example.com/win.zip"},
            {"name": "Tela-H3-Studio-v0.5.5-linux.zip", "browser_download_url": "https://example.com/linux.zip"},
        ]
        self.assertEqual(updater._pick_platform_release_zip(assets, os_name="nt")["name"], "Tela-H3-Studio-v0.5.5.zip")
        self.assertEqual(updater._pick_platform_release_zip(assets, os_name="posix")["name"], "Tela-H3-Studio-v0.5.5-linux.zip")

        compat_posix = updater.evaluate_tela_compatibility(
            "",
            False,
            min_tela_version="0.5.1",
            best_tela_version="0.5.24",
            os_name="posix",
        )
        self.assertIn("bin/tela", compat_posix["summary"])
        self.assertNotIn("bin/tela.exe", compat_posix["summary"])

        # build_zip sets 0o100755 executable bits on .sh entries
        with tempfile.TemporaryDirectory() as td:
            fake_root = Path(td) / "repo"
            fake_root.mkdir()
            req_list = dict.fromkeys(tuple(build_release.REQUIRED_IN_ZIP) + tuple(build_release.DOC_FILES))
            for rel in req_list:
                fp = fake_root / rel
                fp.parent.mkdir(parents=True, exist_ok=True)
                if rel == "studio/app.py":
                    fp.write_bytes(b'STUDIO_VERSION = "0.5.5"\nRECOMMENDED_TELA_VERSION = "0.5.1"\nBEST_TELA_VERSION = "0.5.24"\n')
                elif rel.endswith(".sh"):
                    fp.write_bytes(b"#!/usr/bin/env bash\necho ok\n")
                else:
                    fp.write_bytes(b"DATA")
            out_zip = Path(td) / "Tela-H3-Studio-v0.5.5.zip"
            with patch.object(integrity_guard, "verify_studio_integrity", return_value={"ok": True, "stage": "local"}):
                build_release.build_zip(fake_root, out_zip)

            with zipfile.ZipFile(out_zip, "r") as zf:
                names = set(zf.namelist())
                self.assertNotIn("启动Tela创作中台.sh", names)
                zi = zf.getinfo("studio/bootstrap.sh")
                self.assertEqual((zi.external_attr >> 16) & 0o100755, 0o100755, f"studio/bootstrap.sh mode={oct(zi.external_attr >> 16)}")
                # Legacy <= v0.5.3 updater whitelist compatibility guard
                v053_top = {
                    "README.md", "README.zh-CN.md", "CHANGELOG.md", "CHANGELOG.zh-CN.md",
                    "LICENSE", "requirements.txt", "run_tela.py", "启动Tela创作中台.bat",
                }
                for name in names:
                    self.assertTrue(
                        name in v053_top or name.startswith(("studio/", "docs/")),
                        f"Archive entry {name!r} would be rejected by v0.5.3 self-updater",
                    )


class LinuxContextHardwareAndRoutesTests(unittest.TestCase):
    def test_context_tela_resolution_library_path_and_working_dir(self):
        with tempfile.TemporaryDirectory() as td:
            rdir = Path(td)
            bdir = rdir / "bin"
            bdir.mkdir()
            cu134 = rdir / "tela-linux-x86_64-cu134"
            (cu134 / "lib").mkdir(parents=True)
            exe = cu134 / "tela"
            exe.write_bytes(b"#!/bin/sh\n")

            with patch.object(core_context.shutil, "which", return_value=None):
                resolved = core_context.resolve_tela_executable(root_dir=rdir, bin_dir=bdir, os_name="posix")
            self.assertEqual(resolved, exe)
            self.assertEqual(core_context.tela_root_dir(root_dir=rdir, bin_dir=bdir, tela_exe=resolved), cu134)
            self.assertEqual(core_context.tela_working_dir(tela_exe=resolved, bin_dir=bdir), cu134)

            env: dict[str, str] = {"LD_LIBRARY_PATH": "/usr/local/lib"}
            val = core_context.ensure_tela_library_path(
                tela_exe=resolved,
                bin_dir=bdir,
                root_dir=rdir,
                env=env,
                os_name="posix",
            )
            self.assertIn(str(cu134 / "lib"), val)
            self.assertEqual(core_context.no_window_flags(os_mod=type("O", (), {"name": "posix"})()), 0)

    def test_posix_hardware_doctor_and_routes(self):
        fake_os = type("OS", (), {"name": "posix", "environ": os.environ, "pathsep": ":"})()
        with (
            patch.object(studio_app, "os", fake_os),
            patch.object(studio_app, "_find_nvidia_smi", return_value="/usr/bin/nvidia-smi"),
            patch.object(
                studio_app,
                "enumerate_nvidia_gpus",
                return_value=[{"name": "RTX 4090", "driver_version": "575.51", "vram_total_gb": 24.0}],
            ),
            patch.object(studio_app, "get_active_gpu_device", return_value=0),
        ):
            drv = hardware_doctor.inspect_nvidia_driver()
        self.assertTrue(drv["has_gpu"])
        self.assertEqual(drv["gpu_name"], "RTX 4090")

        # /proc/meminfo parsing on POSIX
        fake_meminfo = (
            "MemTotal:       67108864 kB\n"
            "MemFree:        16777216 kB\n"
            "MemAvailable:   33554432 kB\n"
            "SwapTotal:       8388608 kB\n"
            "SwapFree:        8388608 kB\n"
        )
        orig_path_cls = hardware_doctor.Path

        class _FakeMemPath(type(Path())):
            pass

        with (
            patch.object(hardware_doctor, "app_attr", side_effect=lambda name, default=None: fake_os if name == "os" else default),
            patch.object(Path, "is_file", lambda self: self.as_posix() == "/proc/meminfo" or orig_path_cls.is_file(self)),
            patch.object(Path, "read_text", lambda self, **kw: fake_meminfo if self.as_posix() == "/proc/meminfo" else orig_path_cls.read_text(self, **kw)),
        ):
            mem = hardware_doctor.get_host_memory_info()
        self.assertEqual(mem["ram_total_gb"], 64.0)
        self.assertEqual(mem["ram_avail_gb"], 32.0)

        # POSIX _worker_fix_ffmpeg raises clean Linux hint without running winget
        with (
            patch.object(studio_app, "os", fake_os),
            patch.object(studio_app, "probe_ffmpeg_capabilities", return_value={"ok": False, "has_libx264": False, "ffprobe_path": ""}),
            patch.object(model_env_ops, "_try_borrow_ffmpeg_from_paths", return_value=False),
            patch.object(studio_app, "TASKS", type("T", (), {"log": lambda *a, **k: None, "run_cmd": lambda *a, **k: self.fail("winget should not run on POSIX")})()),
        ):
            with self.assertRaises(RuntimeError) as ctx:
                model_env_ops._worker_fix_ffmpeg()
        self.assertIn("ffmpeg", str(ctx.exception).lower())

        # POSIX open-folder uses xdg-open; pick-folder uses zenity
        client = TestClient(studio_app.app)
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "outputs"
            with (
                patch.object(studio_app, "os", fake_os),
                patch.object(studio_app, "OUTPUT_DIR", out_dir),
                patch.object(studio_app.shutil, "which", side_effect=lambda n: f"/usr/bin/{n}" if n in ("xdg-open", "zenity") else None),
                patch.object(studio_app.subprocess, "Popen") as popen_mock,
                patch.object(studio_app.subprocess, "run", return_value=type("P", (), {"returncode": 0, "stdout": "/tmp/chosen_dir\n"})()) as run_mock,
            ):
                r_open = client.post("/api/open-folder")
                self.assertEqual(r_open.status_code, 200)
                popen_mock.assert_called_once()
                self.assertEqual(popen_mock.call_args[0][0][0], "/usr/bin/xdg-open")

                r_pick = client.post("/api/pick-folder")
                self.assertEqual(r_pick.status_code, 200)
                self.assertEqual(r_pick.json()["path"], "/tmp/chosen_dir")
                self.assertEqual(run_mock.call_args[0][0][0], "/usr/bin/zenity")


class CanvasRoutesSecurityTests(unittest.TestCase):
    def test_canvas_export_strictly_rejects_root_keys_and_non_media_with_403(self):
        client = TestClient(studio_app.app)
        with tempfile.TemporaryDirectory() as td:
            root_dir = Path(td) / "root"
            out_dir = root_dir / "outputs"
            up_dir = out_dir / "uploads"
            vid_dir = out_dir / "videos"
            img_dir = out_dir / "images"
            dest_dir = Path(td) / "export_dest"
            for d in (up_dir, vid_dir, img_dir, dest_dir):
                d.mkdir(parents=True, exist_ok=True)

            # Sensitive files inside ROOT_DIR (must ALWAYS return 403)
            cfg_json = root_dir / "studio_config.json"
            cfg_json.write_text('{"llm_api_key": "secret"}', encoding="utf-8")
            run_py = root_dir / "run_tela.py"
            run_py.write_text("#!/usr/bin/env python3\n", encoding="utf-8")
            keys_priv = root_dir / ".keys" / "studio_integrity_private.json"
            keys_priv.parent.mkdir(parents=True, exist_ok=True)
            keys_priv.write_text('{"d": "secret"}', encoding="utf-8")
            root_png = root_dir / "studio" / "static" / "assets" / "author_avatar.png"
            root_png.parent.mkdir(parents=True, exist_ok=True)
            root_png.write_bytes(b"PNG")
            # Non-media file inside OUTPUT_DIR (must ALWAYS return 403)
            log_file = out_dir / "latest_debug.log"
            log_file.write_text("log", encoding="utf-8")

            # Allowed media files inside OUTPUT_DIR and UPLOAD_DIR
            ok_vid = vid_dir / "clip.mp4"
            ok_vid.write_bytes(b"MP4DATA")
            ok_up = up_dir / "ref.png"
            ok_up.write_bytes(b"PNGDATA")

            with (
                patch.object(studio_app, "ROOT_DIR", root_dir),
                patch.object(studio_app, "OUTPUT_DIR", out_dir),
                patch.object(studio_app, "UPLOAD_DIR", up_dir),
            ):
                blocked_paths = [
                    "studio_config.json",
                    "run_tela.py",
                    ".keys/studio_integrity_private.json",
                    str(cfg_json),
                    str(run_py),
                    str(keys_priv),
                    str(root_png),
                    str(log_file),
                    "/outputs/videos/../../studio_config.json",
                    "/outputs/videos/../../run_tela.py",
                    "/outputs/videos/../../.keys/studio_integrity_private.json",
                ]
                for bp in blocked_paths:
                    resp = client.post(
                        "/canvas/export-assets",
                        json={
                            "files": [{"kind": "video", "rel": "", "name": Path(bp).name, "path": bp}],
                            "destination": str(dest_dir / "out.bin"),
                            "destination_type": "file",
                        },
                    )
                    self.assertEqual(resp.status_code, 403, f"Expected 403 for {bp}, got {resp.status_code}: {resp.text}")

                # Single allowed video export
                single_dst = dest_dir / "saved_clip.mp4"
                r1 = client.post(
                    "/canvas/export-assets",
                    json={
                        "files": [{"kind": "video", "rel": "clip.mp4", "name": "clip.mp4", "path": "/outputs/videos/clip.mp4"}],
                        "destination": str(single_dst),
                        "destination_type": "file",
                    },
                )
                self.assertEqual(r1.status_code, 200, r1.text)
                self.assertTrue(single_dst.is_file())
                self.assertEqual(single_dst.read_bytes(), b"MP4DATA")

                # Folder export from UPLOAD_DIR + collision handling
                (dest_dir / "ref.png").write_bytes(b"EXISTING")
                r2 = client.post(
                    "/canvas/export-assets",
                    json={
                        "files": [
                            {"kind": "video", "rel": "clip.mp4", "name": "clip.mp4", "path": str(ok_vid)},
                            {"kind": "image", "rel": "ref.png", "name": "ref.png", "path": str(ok_up)},
                        ],
                        "destination": str(dest_dir),
                        "destination_type": "folder",
                    },
                )
                self.assertEqual(r2.status_code, 200, r2.text)
                self.assertEqual(r2.json()["count"], 2)
                self.assertTrue((dest_dir / "clip.mp4").is_file())
                self.assertTrue((dest_dir / "ref_1.png").is_file())


if __name__ == "__main__":
    unittest.main()
