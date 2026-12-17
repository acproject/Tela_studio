"""Unit, security, and end-to-end tests for Tela Studio self-updater (Plan A)."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

from fastapi import HTTPException

from studio import app as studio_app
from studio import updater
from tools import build_release

ROOT = Path(__file__).resolve().parents[1]


def _make_valid_release_zip(dst: Path, version_tag: str = "0.3.7", extra_files: dict[str, bytes] | None = None) -> str:
    """Create a realistic valid release zip containing all required core files."""
    files: dict[str, bytes] = {
        "README.md": f"# Tela Studio v{version_tag}\n".encode("utf-8"),
        "README.zh-CN.md": f"# Tela Studio v{version_tag}\n".encode("utf-8"),
        "LICENSE": b"MIT\n",
        "requirements.txt": b"fastapi\nuvicorn\npython-multipart\nrequests\n",
        "run_tela.py": f"# run_tela v{version_tag}\n".encode("utf-8"),
        "启动Tela创作中台.bat": b"@echo off\r\ntitle Tela Studio\r\n",
        "studio/__init__.py": b"",
        "studio/STUDIO_LICENSE.txt": (ROOT / "studio/STUDIO_LICENSE.txt").read_bytes(),
        "studio/app.py": f'STUDIO_VERSION = "{version_tag}"\n'.encode("utf-8"),
        "studio/core/integrity_guard.py": (ROOT / "studio/core/integrity_guard.py").read_bytes(),
        "studio/integrity_manifest.json": (ROOT / "studio/integrity_manifest.json").read_bytes(),
        "studio/fast_hf_downloader.py": (ROOT / "studio/fast_hf_downloader.py").read_bytes(),
        "studio/h3_prompt_skill.py": (ROOT / "studio/h3_prompt_skill.py").read_bytes(),
        "studio/skills/h3-prompt-writing/SKILL.md": (ROOT / "studio/skills/h3-prompt-writing/SKILL.md").read_bytes(),
        "studio/skills/h3-prompt-writing/references/base-en.txt": (
            ROOT / "studio/skills/h3-prompt-writing/references/base-en.txt"
        ).read_bytes(),
        "studio/skills/h3-prompt-writing/references/ref-en.txt": (
            ROOT / "studio/skills/h3-prompt-writing/references/ref-en.txt"
        ).read_bytes(),
        "studio/updater.py": (ROOT / "studio/updater.py").read_bytes(),
        "studio/i18n.py": b"# i18n\n",
        "studio/model_registry.py": b"# registry\n",
        "studio/task_queue.py": b"# task queue\n",
        "studio/mcp_server.py": b"# mcp server\n",
        "studio/bootstrap.ps1": f"# Tela Studio v{version_tag}\n".encode("utf-8"),
        "studio/services/auto_shutdown.py": b"# auto_shutdown\n",
        "studio/services/completion_notify.py": b"# completion_notify\n",
        "studio/static/index.html": f"<title>Tela Studio v{version_tag}</title>\n".encode("utf-8"),
        "studio/static/js/modals/anti-resale.js": b"// anti-resale\n",
        "studio/static/assets/author_avatar.png": (ROOT / "studio/static/assets/author_avatar.png").read_bytes(),
        "studio/static/favicon.svg": (ROOT / "studio/static/favicon.svg").read_bytes(),
        "studio/static/video_done.wav": (ROOT / "studio/static/video_done.wav").read_bytes(),
        "studio/static/i18n.js": b"// i18n\n",
        "studio/static/i18n.css": b"/* css */\n",
        "studio/static/locales/zh-CN.json": b"{}\n",
        "studio/static/locales/zh-TW.json": b"{}\n",
        "studio/static/locales/en.json": b"{}\n",
    }
    if extra_files:
        files.update(extra_files)
    with zipfile.ZipFile(dst, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arc, data in files.items():
            zf.writestr(arc, data)
    return hashlib.sha256(dst.read_bytes()).hexdigest()


class UpdaterSecurityAndLifecycleTests(unittest.TestCase):
    def test_mirror_url_validation(self):
        self.assertEqual(updater.normalize_update_mirror(""), "")
        self.assertEqual(
            updater.normalize_update_mirror("https://gh-proxy.com"),
            "https://gh-proxy.com/",
        )
        self.assertEqual(
            updater.normalize_update_mirror("https://proxy.example.com/{url}"),
            "https://proxy.example.com/{url}",
        )
        self.assertEqual(
            updater.apply_mirror_url("https://github.com/a/b.zip", "https://gh-proxy.com"),
            "https://gh-proxy.com/https://github.com/a/b.zip",
        )
        self.assertEqual(
            updater.apply_mirror_url("https://github.com/a/b.zip", "https://p.example/{url}"),
            "https://p.example/https://github.com/a/b.zip",
        )
        for bad in (
            "http://evil.example.com/",
            "file:///C:/Windows/System32",
            "javascript:alert(1)",
            "https://user:pass@proxy.example.com/",
            "https://proxy.example.com/;calc",
            "https://proxy.example.com/ with space",
        ):
            with self.assertRaises(ValueError, msg=f"Should reject {bad}"):
                updater.normalize_update_mirror(bad)

    def test_archive_rejects_zip_slip_forbidden_files_symlinks_and_bad_sha(self):
        with TemporaryDirectory() as td:
            d = Path(td)
            good_zip = d / "good.zip"
            sha = _make_valid_release_zip(good_zip, "0.3.7")
            info = updater.validate_update_archive(good_zip, expected_sha256=sha)
            self.assertEqual(info["sha256"], sha)
            self.assertIn("studio/app.py", info["files"])

            # Bad SHA-256 must abort
            with self.assertRaises(ValueError):
                updater.validate_update_archive(good_zip, expected_sha256="0" * 64)

            # Zip Slip
            slip_zip = d / "slip.zip"
            _make_valid_release_zip(slip_zip, "0.3.7", {"../escape.txt": b"pwn"})
            with self.assertRaises(ValueError):
                updater.validate_update_archive(slip_zip)

            # Forbidden runtime/config files
            for forbidden in ("studio_config.json", "studio_recipes.json", "studio_prompts.json", "studio_task_history.json", "bin/tela.exe", "outputs/a.mp4", ".git/HEAD"):
                bad_zip = d / f"bad_{forbidden.replace('/', '_')}.zip"
                _make_valid_release_zip(bad_zip, "0.3.7", {forbidden: b"oops"})
                with self.assertRaises(ValueError, msg=f"Should reject {forbidden}"):
                    updater.validate_update_archive(bad_zip)

            # Embedded symlink
            sym_zip = d / "sym.zip"
            _make_valid_release_zip(sym_zip, "0.3.7")
            with zipfile.ZipFile(sym_zip, "a") as zf:
                zi = zipfile.ZipInfo("studio/evil_link.py")
                zi.external_attr = (0o120777 << 16)
                zf.writestr(zi, "../secret.txt")
            with self.assertRaises(ValueError):
                updater.validate_update_archive(sym_zip)

            # Missing core file
            incomplete_zip = d / "incomplete.zip"
            with zipfile.ZipFile(incomplete_zip, "w") as zf:
                zf.writestr("README.md", "hi")
            with self.assertRaises(ValueError):
                updater.validate_update_archive(incomplete_zip, require_core_files=True)

    def test_best_compatible_tela_evaluation_matrix(self):
        # Missing tela.exe
        r1 = updater.evaluate_tela_compatibility("", False, min_tela_version="0.4.21", best_tela_version="0.4.23")
        self.assertEqual(r1["status"], "missing")
        self.assertEqual(r1["best_version"], "0.4.23")

        # Outdated (< min)
        r2 = updater.evaluate_tela_compatibility("0.4.7", True, min_tela_version="0.4.21", best_tela_version="0.4.23")
        self.assertEqual(r2["status"], "upgrade_required")
        self.assertIn("0.4.23", r2["summary"])

        # Compatible but older than best (0.4.21 vs best 0.4.23)
        r3 = updater.evaluate_tela_compatibility("0.4.21", True, min_tela_version="0.4.21", best_tela_version="0.4.23")
        self.assertEqual(r3["status"], "compatible_upgradable")
        self.assertIn("0.4.23", r3["summary"])

        # Optimal (== best or > best)
        r4 = updater.evaluate_tela_compatibility("0.4.23", True, min_tela_version="0.4.21", best_tela_version="0.4.23")
        self.assertEqual(r4["status"], "optimal")
        r5 = updater.evaluate_tela_compatibility("0.4.25", True, min_tela_version="0.4.21", best_tela_version="0.4.23")
        self.assertEqual(r5["status"], "optimal")

        # Exists but version string unreadable
        r6 = updater.evaluate_tela_compatibility("", True, min_tela_version="0.4.21", best_tela_version="0.4.23")
        self.assertEqual(r6["status"], "unknown")

    def test_end_to_end_stage_apply_preserve_user_data_and_rollback(self):
        with TemporaryDirectory() as td:
            root = Path(td) / "install"
            root.mkdir()

            # Install initial v0.3.5 program files
            v35_zip = Path(td) / "v0.3.5.zip"
            _make_valid_release_zip(v35_zip, "0.3.5")
            with zipfile.ZipFile(v35_zip, "r") as zf:
                zf.extractall(root)

            # Create user/runtime files that MUST NEVER be touched
            (root / "studio_config.json").write_text('{"llm_api_key":"secret-keep"}', encoding="utf-8")
            (root / "studio_recipes.json").write_text('[{"id":"u1"}]', encoding="utf-8")
            (root / "studio_prompts.json").write_text('[{"id":"p1","kind":"video","text":"keep me"}]', encoding="utf-8")
            (root / "studio_task_history.json").write_text('[{"id":"h1","kind":"video","status":"done"}]', encoding="utf-8")
            (root / "bin").mkdir()
            (root / "bin/tela.exe").write_bytes(b"TELA_BINARY_KEEP")
            (root / "presets").mkdir()
            (root / "presets/custom.txt").write_text("keep-preset", encoding="utf-8")
            (root / "outputs/videos").mkdir(parents=True)
            (root / "outputs/videos/clip.mp4").write_bytes(b"MP4_KEEP")
            (root / "python_embeded").mkdir()
            (root / "python_embeded/python.exe").write_bytes(b"PY_KEEP")

            # Prepare v0.3.7 update package + backup + staging
            v37_zip = Path(td) / "Tela-H3-Studio-v0.3.7.zip"
            v37_sha = _make_valid_release_zip(v37_zip, "0.3.7")
            backup_zip = updater.create_backup(root, "0.3.5")
            self.assertTrue(backup_zip.is_file())
            self.assertEqual(len(updater.list_backups(root)), 1)

            pending = updater.stage_archive_for_apply(
                root,
                v37_zip,
                action="apply_update",
                from_version="0.3.5",
                to_version="0.3.7",
                backup_zip=backup_zip,
                expected_sha256=v37_sha,
            )
            self.assertFalse(pending["requirements_changed"])

            # Apply via real CLI subprocess (exact path used by run_tela.py supervisor!)
            proc = subprocess.run(
                [sys.executable, str(root / "studio/updater.py"), "--apply", "--root", str(root), "--skip-pip"],
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn('STUDIO_VERSION = "0.3.7"', (root / "studio/app.py").read_text(encoding="utf-8"))
            self.assertFalse(updater.get_update_paths(root)["pending_file"].is_file())
            last_res = updater.read_last_result(root)
            self.assertTrue(last_res and last_res["ok"] and last_res["to_version"] == "0.3.7")

            # Verify every single user/runtime file remained untouched byte-for-byte
            self.assertEqual((root / "studio_config.json").read_text(encoding="utf-8"), '{"llm_api_key":"secret-keep"}')
            self.assertEqual((root / "studio_recipes.json").read_text(encoding="utf-8"), '[{"id":"u1"}]')
            self.assertEqual((root / "studio_prompts.json").read_text(encoding="utf-8"), '[{"id":"p1","kind":"video","text":"keep me"}]')
            self.assertEqual((root / "studio_task_history.json").read_text(encoding="utf-8"), '[{"id":"h1","kind":"video","status":"done"}]')
            self.assertEqual((root / "bin/tela.exe").read_bytes(), b"TELA_BINARY_KEEP")
            self.assertEqual((root / "presets/custom.txt").read_text(encoding="utf-8"), "keep-preset")
            self.assertEqual((root / "outputs/videos/clip.mp4").read_bytes(), b"MP4_KEEP")
            self.assertEqual((root / "python_embeded/python.exe").read_bytes(), b"PY_KEEP")

            # Roll back to v0.3.5 using backup zip
            safety_bak = updater.create_backup(root, "0.3.7")
            updater.stage_archive_for_apply(
                root,
                backup_zip,
                action="rollback",
                from_version="0.3.7",
                to_version="0.3.5",
                backup_zip=safety_bak,
            )
            rb_res = updater.apply_pending_update(root, skip_pip=True)
            self.assertTrue(rb_res["ok"])
            self.assertIn('STUDIO_VERSION = "0.3.5"', (root / "studio/app.py").read_text(encoding="utf-8"))
            self.assertEqual((root / "studio_config.json").read_text(encoding="utf-8"), '{"llm_api_key":"secret-keep"}')

    def test_automatic_rollback_when_replace_fails_midway(self):
        with TemporaryDirectory() as td:
            root = Path(td) / "install"
            root.mkdir()
            v35_zip = Path(td) / "v0.3.5.zip"
            _make_valid_release_zip(v35_zip, "0.3.5")
            with zipfile.ZipFile(v35_zip, "r") as zf:
                zf.extractall(root)

            v37_zip = Path(td) / "v0.3.7.zip"
            sha = _make_valid_release_zip(v37_zip, "0.3.7", {"studio/new_module.py": b"# brand new\n"})
            bak = updater.create_backup(root, "0.3.5")
            updater.stage_archive_for_apply(
                root,
                v37_zip,
                action="apply_update",
                from_version="0.3.5",
                to_version="0.3.7",
                backup_zip=bak,
                expected_sha256=sha,
            )

            real_replace = os.replace
            calls = {"n": 0}

            def flaky_replace(src, dst):
                calls["n"] += 1
                if calls["n"] == 4:
                    raise PermissionError("simulated locked file")
                return real_replace(src, dst)

            with patch("studio.updater.os.replace", side_effect=flaky_replace):
                res = updater.apply_pending_update(root, skip_pip=True)

            self.assertFalse(res["ok"])
            self.assertTrue(res["rolled_back"])
            self.assertIn('STUDIO_VERSION = "0.3.5"', (root / "studio/app.py").read_text(encoding="utf-8"))
            self.assertFalse((root / "studio/new_module.py").exists())

    def test_remote_check_pins_github_digest_and_manifest_tela_compat(self):
        fake_sha = "a" * 64
        fake_release = {
            "tag_name": "v0.3.8",
            "html_url": "https://github.com/panxxpan/Tela-H3-Studio/releases/tag/v0.3.8",
            "published_at": "2026-12-10T00:00:00Z",
            "body": "### What's New\n- Auto-update verified\n",
            "assets": [
                {
                    "name": "Tela-H3-Studio-v0.3.8.zip",
                    "browser_download_url": "https://github.com/panxxpan/Tela-H3-Studio/releases/download/v0.3.8/Tela-H3-Studio-v0.3.8.zip",
                    "size": 360000,
                    "digest": f"sha256:{fake_sha}",
                },
                {
                    "name": "update-manifest.json",
                    "browser_download_url": "https://github.com/panxxpan/Tela-H3-Studio/releases/download/v0.3.8/update-manifest.json",
                },
            ],
        }
        fake_manifest = {
            "schema": 1,
            "version": "0.3.8",
            "asset_name": "Tela-H3-Studio-v0.3.8.zip",
            "sha256": "b" * 64,  # intentionally different to verify direct API digest wins!
            "min_tela_version": "0.4.23",
            "best_tela_version": "0.4.25",
        }

        def fake_get_json(url, timeout=8.0):
            if "api.github.com" in url:
                return fake_release
            return fake_manifest

        with patch("studio.updater._http_get_json", side_effect=fake_get_json):
            res = updater.check_remote_release(
                current_version="0.3.6",
                default_min_tela="0.4.21",
                default_best_tela="0.4.23",
            )

        self.assertTrue(res["ok"])
        self.assertTrue(res["update_available"])
        self.assertEqual(res["latest_version"], "0.3.8")
        self.assertEqual(res["expected_sha256"], fake_sha)
        self.assertEqual(res["sha256_source"], "github_api_digest")
        self.assertEqual(res["min_tela_version"], "0.4.23")
        self.assertEqual(res["best_tela_version"], "0.4.25")

    def test_remote_check_falls_back_to_mirrored_manifest_when_api_offline(self):
        fake_sha = "c" * 64
        fake_manifest = {
            "schema": 1,
            "version": "0.3.9",
            "asset_name": "Tela-H3-Studio-v0.3.9.zip",
            "sha256": fake_sha,
            "min_tela_version": "0.4.21",
            "best_tela_version": "0.4.24",
        }

        def fake_get_json(url, timeout=8.0):
            if "api.github.com" in url:
                raise ConnectionError("blocked")
            if url.startswith("https://gh-proxy.com/"):
                return fake_manifest
            raise ConnectionError("unexpected")

        with patch("studio.updater._http_get_json", side_effect=fake_get_json):
            res = updater.check_remote_release(
                current_version="0.3.6",
                default_min_tela="0.4.21",
                default_best_tela="0.4.23",
                mirror="https://gh-proxy.com",
            )

        self.assertTrue(res["ok"])
        self.assertTrue(res["used_mirror"])
        self.assertEqual(res["latest_version"], "0.3.9")
        self.assertEqual(res["expected_sha256"], fake_sha)
        self.assertEqual(res["best_tela_version"], "0.4.24")

    def test_api_guards_for_git_repo_and_running_tasks(self):
        # Running task guard (409)
        with patch.object(studio_app.TASKS, "running", True):
            with self.assertRaises(HTTPException) as ctx1:
                studio_app.api_update_prepare()
            self.assertEqual(ctx1.exception.status_code, 409)
            with self.assertRaises(HTTPException) as ctx2:
                studio_app.api_update_restart()
            self.assertEqual(ctx2.exception.status_code, 409)

        # Git repo guard (400)
        with patch.object(studio_app.TASKS, "running", False), patch("studio.app.is_git_repo", return_value=True):
            with self.assertRaises(HTTPException) as ctx3:
                studio_app.api_update_prepare()
            self.assertEqual(ctx3.exception.status_code, 400)

        # Missing SHA-256 refuses auto-update in enriched response
        with (
            patch("studio.app.is_git_repo", return_value=False),
            patch("studio.app.get_tela_version", return_value="0.4.21"),
            patch.object(studio_app, "TELA_EXE", ROOT / "run_tela.py"),
        ):
            enriched = studio_app._enrich_update_check_response(
                {
                    "ok": True,
                    "update_available": True,
                    "latest_version": "0.3.9",
                    "asset_url": "https://github.com/panxxpan/Tela-H3-Studio/releases/download/v0.3.9/Tela-H3-Studio-v0.3.9.zip",
                    "has_verified_sha256": False,
                    "min_tela_version": "0.4.21",
                    "best_tela_version": "0.4.23",
                },
                {"skipped_update_version": ""},
            )
            self.assertFalse(enriched["can_self_update"])
            self.assertIn("SHA-256", enriched["block_reason"])
            self.assertEqual(enriched["tela_compat"]["status"], "compatible_upgradable")

    def test_supervisor_handles_exit_42_and_restarts_with_no_browser(self):
        import run_tela

        seen_envs: list[dict[str, str]] = []
        apply_called = {"n": 0}

        class FakeProc:
            def __init__(self, rc: int):
                self.returncode = rc

        def fake_run(cmd, cwd=None, env=None):
            seen_envs.append(dict(env or {}))
            return FakeProc(42 if len(seen_envs) == 1 else 0)

        def fake_apply():
            apply_called["n"] += 1
            return 0

        with (
            patch.object(run_tela.subprocess, "run", side_effect=fake_run),
            patch.object(run_tela, "_apply_staged_update", side_effect=fake_apply),
            patch.object(run_tela.time, "sleep", return_value=None),
        ):
            rc = run_tela._run_supervisor([])

        self.assertEqual(rc, 0)
        self.assertEqual(apply_called["n"], 1)
        self.assertEqual(len(seen_envs), 2)
        self.assertEqual(seen_envs[0]["TELA_SUPERVISED"], "1")
        self.assertEqual(seen_envs[0]["TELA_PORT"], seen_envs[1]["TELA_PORT"])
        self.assertEqual(seen_envs[1].get("TELA_NO_BROWSER"), "1")

    def test_build_release_emits_valid_zip_sha256sums_and_manifest(self):
        with TemporaryDirectory() as td:
            out_zip = Path(td) / f"Tela-H3-Studio-v{studio_app.STUDIO_VERSION}.zip"
            built = build_release.build_zip(ROOT, out_zip)
            self.assertTrue(built.is_file())
            sums_file = built.parent / "SHA256SUMS.txt"
            manifest_file = built.parent / "update-manifest.json"
            self.assertTrue(sums_file.is_file())
            self.assertTrue(manifest_file.is_file())

            manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
            self.assertEqual(manifest["version"], studio_app.STUDIO_VERSION)
            self.assertEqual(manifest["min_tela_version"], studio_app.RECOMMENDED_TELA_VERSION)
            self.assertEqual(manifest["best_tela_version"], studio_app.BEST_TELA_VERSION)

            # Confirm updater's own validator accepts the real built release zip!
            val = updater.validate_update_archive(built, expected_sha256=manifest["sha256"])
            self.assertEqual(val["sha256"], manifest["sha256"])
            self.assertIn("studio/updater.py", val["files"])
            for rel in updater.H3_SKILL_BUNDLE_FILES:
                self.assertIn(rel, val["files"])
            self.assertNotIn("studio_config.json", val["files"])
            self.assertFalse(any("__pycache__" in f or f.endswith(".pyc") for f in val["files"]))
            self.assertIn(manifest["sha256"], sums_file.read_text(encoding="utf-8"))

            # Confirm `--verify` CLI passes on clean zip and rejects a zip leaking studio_config.json
            self.assertEqual(build_release.main(["--verify", str(built)]), 0)
            dirty_zip = Path(td) / "dirty.zip"
            _make_valid_release_zip(dirty_zip, "0.4.9", extra_files={"studio_config.json": b"{}"})
            with self.assertRaises(ValueError):
                build_release.main(["--verify", str(dirty_zip)])

    def test_validate_rejects_partial_h3_skill_bundle(self):
        with TemporaryDirectory() as td:
            # 1. Partial zip (require_core_files=False) with h3_prompt_skill.py but missing ref-en.txt
            partial_code_only = Path(td) / "partial_code.zip"
            with zipfile.ZipFile(partial_code_only, "w") as zf:
                zf.writestr("studio/h3_prompt_skill.py", "# skill module\n")
                zf.writestr("studio/skills/h3-prompt-writing/SKILL.md", "# skill\n")
                zf.writestr("studio/skills/h3-prompt-writing/references/base-en.txt", "# base\n")
            with self.assertRaises(ValueError):
                updater.validate_update_archive(partial_code_only, require_core_files=False)

            # 2. Partial zip with docs only (missing studio/h3_prompt_skill.py)
            partial_docs_only = Path(td) / "partial_docs.zip"
            with zipfile.ZipFile(partial_docs_only, "w") as zf:
                zf.writestr("studio/skills/h3-prompt-writing/SKILL.md", "# skill\n")
                zf.writestr("studio/skills/h3-prompt-writing/references/base-en.txt", "# base\n")
                zf.writestr("studio/skills/h3-prompt-writing/references/ref-en.txt", "# ref\n")
            with self.assertRaises(ValueError):
                updater.validate_update_archive(partial_docs_only, require_core_files=False)

            # 3. Zip containing an empty SKILL.md
            empty_skill = Path(td) / "empty_skill.zip"
            _make_valid_release_zip(
                empty_skill,
                "0.4.11",
                extra_files={"studio/skills/h3-prompt-writing/SKILL.md": b""},
            )
            with self.assertRaises(ValueError):
                updater.validate_update_archive(empty_skill, require_core_files=True)

    def test_rollback_protects_oldest_backup_from_pruning(self):
        with TemporaryDirectory() as td:
            work = Path(td) / "studio_root"
            work.mkdir(parents=True)
            init_zip = Path(td) / "init.zip"
            _make_valid_release_zip(init_zip, "0.4.7")
            with zipfile.ZipFile(init_zip, "r") as zf:
                zf.extractall(work)
            backups_dir = updater.get_update_paths(work)["backups_dir"]
            backups_dir.mkdir(parents=True, exist_ok=True)
            b_names = ["backup_v0.4.6_20261209_120000.zip", "backup_v0.4.5_20261208_120000.zip", "backup_v0.4.4_20261207_120000.zip"]
            for i, name in enumerate(b_names):
                zp = backups_dir / name
                ver = name.split("_v")[1].split("_")[0]
                _make_valid_release_zip(zp, ver)
                os.utime(zp, (1000 - i * 10, 1000 - i * 10))
            oldest = b_names[-1]
            with patch.object(studio_app, "ROOT_DIR", work), \
                 patch.object(studio_app.TASKS, "running", False), \
                 patch.object(studio_app.QUEUE_CTRL, "is_any_busy", return_value=False), \
                 patch("studio.app.is_git_repo", return_value=False):
                res = studio_app.api_update_rollback(studio_app.UpdateRollbackReq(backup_name=oldest))
            self.assertTrue(res["ok"])
            self.assertEqual(res["to_version"], "0.4.4")
            self.assertTrue((backups_dir / oldest).is_file(), "oldest rollback target must not be pruned")

    def test_apply_and_rollback_prune_obsolete_whitelisted_submodules_while_preserving_user_data(self):
        with TemporaryDirectory() as td:
            root = Path(td) / "install"
            root.mkdir()

            # Install initial v0.4.15 with extra whitelisted submodules and docs subdir
            old_extra = {
                "studio/subpkg/old_mod.py": b"# old submodule\n",
                "studio/static/js/old.js": b"// old frontend module\n",
                "docs/old_sub/obsolete.md": b"# obsolete doc\n",
            }
            v415_zip = Path(td) / "v0.4.15.zip"
            _make_valid_release_zip(v415_zip, "0.4.15", extra_files=old_extra)
            with zipfile.ZipFile(v415_zip, "r") as zf:
                zf.extractall(root)

            # Simulate runtime __pycache__ inside obsolete subpkg to confirm empty-dir pruning still cleans up
            obsolete_cache = root / "studio/subpkg/__pycache__"
            obsolete_cache.mkdir(parents=True, exist_ok=True)
            (obsolete_cache / "old_mod.cpython-312.pyc").write_bytes(b"PYC")

            # User/runtime data that MUST remain 100% untouched
            (root / "studio_config.json").write_text('{"llm_api_key":"keep-secret"}', encoding="utf-8")
            (root / "studio_recipes.json").write_text('[{"id":"custom_recipe"}]', encoding="utf-8")
            (root / "outputs").mkdir(parents=True, exist_ok=True)
            (root / "outputs/user.mp4").write_bytes(b"USER_VIDEO_BYTES")
            (root / "presets").mkdir(parents=True, exist_ok=True)
            (root / "presets/custom.txt").write_text("keep-user-preset", encoding="utf-8")

            backup_zip = updater.create_backup(root, "0.4.15")

            # Build v0.5.0 zip without the old files, but with newly introduced submodules
            new_extra = {
                "studio/routes/new_route.py": b"# new route module\n",
                "studio/static/js/new_app.js": b"// new frontend module\n",
            }
            v50_zip = Path(td) / "Tela-H3-Studio-v0.5.0.zip"
            v50_sha = _make_valid_release_zip(v50_zip, "0.5.0", extra_files=new_extra)

            updater.stage_archive_for_apply(
                root,
                v50_zip,
                action="apply_update",
                from_version="0.4.15",
                to_version="0.5.0",
                backup_zip=backup_zip,
                expected_sha256=v50_sha,
            )
            res = updater.apply_pending_update(root, skip_pip=True)
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["removed_count"], 3)

            # Obsolete whitelisted files & now-empty subdirs pruned, root studio/ & docs/ preserved
            self.assertFalse((root / "studio/subpkg/old_mod.py").exists())
            self.assertFalse((root / "studio/subpkg").exists())
            self.assertFalse((root / "studio/static/js/old.js").exists())
            self.assertFalse((root / "docs/old_sub/obsolete.md").exists())
            self.assertFalse((root / "docs/old_sub").exists())
            self.assertTrue((root / "studio").is_dir())
            self.assertTrue((root / "docs").is_dir())
            self.assertTrue((root / "studio/routes/new_route.py").is_file())
            self.assertTrue((root / "studio/static/js/new_app.js").is_file())

            # User data 100% untouched
            self.assertEqual((root / "studio_config.json").read_text(encoding="utf-8"), '{"llm_api_key":"keep-secret"}')
            self.assertEqual((root / "studio_recipes.json").read_text(encoding="utf-8"), '[{"id":"custom_recipe"}]')
            self.assertEqual((root / "outputs/user.mp4").read_bytes(), b"USER_VIDEO_BYTES")
            self.assertEqual((root / "presets/custom.txt").read_text(encoding="utf-8"), "keep-user-preset")

            # Roll back to pre-update backup: restores old files & prunes v0.5.0-only files/dirs
            safety_bak = updater.create_backup(root, "0.5.0", protect={backup_zip.name})
            updater.stage_archive_for_apply(
                root,
                backup_zip,
                action="rollback",
                from_version="0.5.0",
                to_version="0.4.15",
                backup_zip=safety_bak,
            )
            rb_res = updater.apply_pending_update(root, skip_pip=True)
            self.assertTrue(rb_res["ok"], rb_res)
            self.assertEqual(rb_res["removed_count"], 2)
            self.assertEqual((root / "studio/subpkg/old_mod.py").read_bytes(), b"# old submodule\n")
            self.assertEqual((root / "studio/static/js/old.js").read_bytes(), b"// old frontend module\n")
            self.assertEqual((root / "docs/old_sub/obsolete.md").read_bytes(), b"# obsolete doc\n")
            self.assertFalse((root / "studio/routes/new_route.py").exists())
            self.assertFalse((root / "studio/routes").exists())
            self.assertFalse((root / "studio/static/js/new_app.js").exists())

            # User data still untouched after rollback
            self.assertEqual((root / "studio_config.json").read_text(encoding="utf-8"), '{"llm_api_key":"keep-secret"}')
            self.assertEqual((root / "studio_recipes.json").read_text(encoding="utf-8"), '[{"id":"custom_recipe"}]')
            self.assertEqual((root / "outputs/user.mp4").read_bytes(), b"USER_VIDEO_BYTES")
            self.assertEqual((root / "presets/custom.txt").read_text(encoding="utf-8"), "keep-user-preset")

            # If pruning fails partway inside try:, automatic rollback restores deleted stale files & cleans new files
            updater.stage_archive_for_apply(
                root,
                v50_zip,
                action="apply_update",
                from_version="0.4.15",
                to_version="0.5.0",
                backup_zip=backup_zip,
                expected_sha256=v50_sha,
            )
            real_unlink = Path.unlink

            def flaky_unlink(self_path: Path, missing_ok: bool = False) -> None:
                if self_path.name == "old_mod.py":
                    raise PermissionError("simulated locked stale file")
                return real_unlink(self_path, missing_ok=missing_ok)

            with patch.object(Path, "unlink", flaky_unlink):
                fail_res = updater.apply_pending_update(root, skip_pip=True)

            self.assertFalse(fail_res["ok"])
            self.assertTrue(fail_res["rolled_back"])
            self.assertEqual((root / "studio/subpkg/old_mod.py").read_bytes(), b"# old submodule\n")
            self.assertEqual((root / "studio/static/js/old.js").read_bytes(), b"// old frontend module\n")
            self.assertEqual((root / "docs/old_sub/obsolete.md").read_bytes(), b"# obsolete doc\n")
            self.assertFalse((root / "studio/routes/new_route.py").exists())
            self.assertFalse((root / "studio/routes").exists())
            self.assertFalse((root / "studio/static/js/new_app.js").exists())


if __name__ == "__main__":
    unittest.main()
