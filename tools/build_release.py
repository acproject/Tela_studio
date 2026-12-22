#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build a clean, reproducible release zip for Tela Studio.

Usage:
    python tools/build_release.py
    python tools/build_release.py --output dist/Tela-H3-Studio-v0.3.4.zip
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
from pathlib import Path
import re
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]

TOP_LEVEL_FILES = (
    "README.md",
    "README.zh-CN.md",
    "CHANGELOG.md",
    "CHANGELOG.zh-CN.md",
    "LICENSE",
    "requirements.txt",
    "run_tela.py",
    "启动Tela创作中台.bat",
)

# Frozen pre-v0.5.4 self-updater whitelist contract (v0.4.9–v0.5.3).
# Every entry inside Tela-H3-Studio-v*.zip MUST satisfy this whitelist so existing
# installations can self-update cleanly using their currently installed updater.py.
LEGACY_UPDATER_ALLOWED_TOP_FILES: frozenset[str] = frozenset(TOP_LEVEL_FILES)
LEGACY_UPDATER_ALLOWED_PREFIXES: tuple[str, ...] = ("studio/", "docs/")

DOC_FILES = (
    "docs/I18N.md",
    "docs/infinite-canvas.md",
    "docs/screenshots/tela-studio-main.png",
)

REQUIRED_IN_ZIP = (
    "README.md",
    "README.zh-CN.md",
    "CHANGELOG.md",
    "CHANGELOG.zh-CN.md",
    "LICENSE",
    "requirements.txt",
    "run_tela.py",
    "启动Tela创作中台.bat",
    "studio/__init__.py",
    "studio/STUDIO_LICENSE.txt",
    "studio/app.py",
    "studio/core/integrity_guard.py",
    "studio/integrity_manifest.json",
    "studio/fast_hf_downloader.py",
    "studio/h3_prompt_skill.py",
    "studio/skills/h3-prompt-writing/SKILL.md",
    "studio/skills/h3-prompt-writing/references/base-en.txt",
    "studio/skills/h3-prompt-writing/references/ref-en.txt",
    "studio/task_queue.py",
    "studio/mcp_server.py",
    "studio/updater.py",
    "studio/i18n.py",
    "studio/model_registry.py",
    "studio/bootstrap.ps1",
    "studio/bootstrap.sh",
    "studio/services/auto_shutdown.py",
    "studio/services/completion_notify.py",
    "studio/static/index.html",
    "studio/static/js/modals/anti-resale.js",
    "studio/static/assets/author_avatar.png",
    "studio/static/favicon.svg",
    "studio/static/video_done.wav",
    "studio/static/i18n.js",
    "studio/static/i18n.css",
    "studio/static/locales/zh-CN.json",
    "studio/static/locales/zh-TW.json",
    "studio/static/locales/en.json",
)

EXCLUDED_DIRS = {"__pycache__", ".deps", ".git", ".keys", ".pytest_cache", ".mypy_cache", "node_modules"}
EXCLUDED_SUFFIXES = {".pyc", ".pyo", ".pyd", ".tmp", ".log", ".bak"}


def _read_app_const(root: Path, const_name: str, default: str = "") -> str:
    app_py = root / "studio" / "app.py"
    text = app_py.read_text(encoding="utf-8")
    m = re.search(rf'^{re.escape(const_name)}\s*=\s*"([^"]+)"', text, re.MULTILINE)
    if not m:
        if default:
            return default
        raise RuntimeError(f"Could not find {const_name} in {app_py}")
    return m.group(1).strip()


def read_studio_version(root: Path) -> str:
    return _read_app_const(root, "STUDIO_VERSION")


def read_tela_compat_versions(root: Path) -> tuple[str, str]:
    min_ver = _read_app_const(root, "RECOMMENDED_TELA_VERSION", "0.4.21")
    best_ver = _read_app_const(root, "BEST_TELA_VERSION", min_ver)
    return min_ver, best_ver


def collect_release_files(root: Path) -> list[tuple[Path, str]]:
    entries: list[tuple[Path, str]] = []
    seen: set[str] = set()

    def _add(rel: str, required: bool = False) -> None:
        full = root / rel
        if not full.is_file():
            if required:
                raise FileNotFoundError(f"Missing required release file: {rel}")
            return
        arc = rel.replace("\\", "/")
        if arc not in seen:
            seen.add(arc)
            entries.append((full, arc))

    for rel in TOP_LEVEL_FILES:
        _add(rel, required=True)

    for rel in DOC_FILES:
        _add(rel, required=False)

    studio_dir = root / "studio"
    if not studio_dir.is_dir():
        raise FileNotFoundError("Missing studio/ directory")

    for path in sorted(studio_dir.rglob("*")):
        if not path.is_file():
            continue
        if any(part in EXCLUDED_DIRS for part in path.parts):
            continue
        if path.suffix.lower() in EXCLUDED_SUFFIXES:
            continue
        rel = path.relative_to(root).as_posix()
        _add(rel, required=True)

    return entries


def build_zip(root: Path, output_path: Path | None = None) -> Path:
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    version = read_studio_version(root)
    if (root / ".keys" / "studio_integrity_private.json").is_file():
        from tools.sign_integrity import sign_integrity_manifest

        sign_integrity_manifest(root)

    from studio.core.integrity_guard import verify_studio_integrity

    integrity_res = verify_studio_integrity(root_dir=root, trigger="build")
    if not integrity_res.get("ok") or integrity_res.get("stage") != "local":
        raise RuntimeError(
            f"Release integrity verification failed ({integrity_res.get('reason')}): {integrity_res.get('tampered_files')}"
        )

    out = output_path or (root / f"Tela-H3-Studio-v{version}.zip")
    out.parent.mkdir(parents=True, exist_ok=True)

    entries = collect_release_files(root)
    arc_names = {arc for _, arc in entries}
    missing = [req for req in REQUIRED_IN_ZIP if req not in arc_names]
    if missing:
        raise RuntimeError("Missing required files for release archive: " + ", ".join(missing))

    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for full, arc in entries:
            if arc.endswith(".sh"):
                data = full.read_bytes()
                zi = zipfile.ZipInfo(arc)
                st_mtime = datetime.datetime.fromtimestamp(full.stat().st_mtime)
                zi.date_time = (
                    max(1980, st_mtime.year),
                    st_mtime.month,
                    st_mtime.day,
                    st_mtime.hour,
                    st_mtime.minute,
                    st_mtime.second,
                )
                zi.compress_type = zipfile.ZIP_DEFLATED
                zi.create_system = 3
                zi.external_attr = (0o100755 & 0xFFFF) << 16
                zf.writestr(zi, data)
            else:
                zf.write(full, arcname=arc)

    # Verify archive integrity, absence of forbidden user/runtime files, and full
    # compatibility with studio/updater.py's self-update whitelist & core-file contract.
    with zipfile.ZipFile(out, "r") as zf:
        bad = zf.testzip()
        if bad is not None:
            raise RuntimeError(f"Corrupted zip entry: {bad}")
        names = zf.namelist()
        for name in names:
            if (
                name.startswith(("bin/", "outputs/", ".deps/", ".git/", ".keys/"))
                or "__pycache__" in name
                or name.lower().endswith((".zip", ".pyc", ".private.json"))
                or name in (
                    "studio_config.json",
                    "studio_recipes.json",
                    "studio_prompts.json",
                    "studio_task_history.json",
                    "studio_gallery_stars.json",
                )
            ):
                raise RuntimeError(f"Forbidden runtime file leaked into release archive: {name}")
            if (
                name not in LEGACY_UPDATER_ALLOWED_TOP_FILES
                and not any(name.startswith(pref) for pref in LEGACY_UPDATER_ALLOWED_PREFIXES)
            ):
                raise RuntimeError(
                    f"Archive entry {name!r} would be rejected by pre-v0.5.4 self-updaters; "
                    "keep new launchers/assets inside studio/ or docs/."
                )

    sha256 = hashlib.sha256(out.read_bytes()).hexdigest()
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from studio.updater import validate_update_archive

    validate_update_archive(out, expected_sha256=sha256, require_core_files=True)
    size_bytes = out.stat().st_size
    size_kb = size_bytes / 1024.0
    min_tela, best_tela = read_tela_compat_versions(root)

    # Emit companion release artifacts for Tela Studio self-updater verification
    sums_path = out.parent / "SHA256SUMS.txt"
    sums_path.write_text(f"{sha256}  {out.name}\n", encoding="utf-8")

    manifest_path = out.parent / "update-manifest.json"
    manifest = {
        "schema": 1,
        "version": version,
        "asset_name": out.name,
        "sha256": sha256,
        "size_bytes": size_bytes,
        "min_tela_version": min_tela,
        "best_tela_version": best_tela,
        "tela_releases_url": "https://github.com/sfumato-ai/tela/releases",
        "published_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    integrity_sidecar = out.parent / "integrity-manifest.json"
    integrity_src = root / "studio" / "integrity_manifest.json"
    if integrity_src.is_file():
        integrity_sidecar.write_text(integrity_src.read_text(encoding="utf-8"), encoding="utf-8")

    print(f"Built {out.name} (v{version}) — {len(entries)} files, {size_kb:.1f} KB")
    print(f"SHA-256: {sha256}")
    print(f"Compatible Tela engine: min v{min_tela} / best v{best_tela}")
    print(f"Sidecars: {sums_path.name}, {manifest_path.name}, {integrity_sidecar.name}")
    for _, arc in entries:
        print(f"  + {arc}")
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build or verify a clean Tela Studio release archive.")
    parser.add_argument("--output", "-o", type=Path, default=None, help="Output zip file path")
    parser.add_argument(
        "--verify",
        type=Path,
        default=None,
        help="Verify an existing release zip against studio/updater.py whitelist & core-file rules without rebuilding",
    )
    args = parser.parse_args(argv)
    if args.verify is not None:
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        from studio.updater import validate_update_archive

        info = validate_update_archive(args.verify, require_core_files=True)
        print(
            f"OK: {args.verify.name} passed updater validation "
            f"({info['file_count']} files, SHA-256: {info['sha256']})"
        )
        return 0
    build_zip(ROOT, args.output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
