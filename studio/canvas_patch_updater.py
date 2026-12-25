# -*- coding: utf-8 -*-
"""Scoped installer for Infinite Canvas patch packages.

This module only replaces whitelisted static canvas/modal assets. It keeps a
backup before replacing files, verifies the downloaded archive SHA-256, rejects
path traversal and non-whitelisted files, and exposes rollback metadata.
"""

from __future__ import annotations

import datetime
import hashlib
import hmac
import json
import os
import re
import shutil
import threading
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests

_SYSTEM_PROXY_CACHE: dict[str, str] | None = None

from studio.core.context import OUTPUT_DIR, ROOT_DIR, app_attr
from studio.core.integrity_guard import PROTECTED_RELATIVE_PATHS

PATCH_REPO_OWNER = "Alice414"
PATCH_REPO_NAME = "tela-infinite-canvas"
PATCH_REPO_BRANCH = "main"
PATCH_MANIFEST_PATH = "patch-manifest.json"
PATCH_ASSET_DIR = "patches"

# 镜像配置文件（位于补丁白名单前缀内，可随画布补丁下发）。
# 后端优先读取该文件中的清单源与资产模板；文件缺失或损坏时回退到下方内置默认。
MIRROR_CONFIG_REL = "studio/static/canvas/patch-mirrors.json"

_DEFAULT_MANIFEST_URLS: tuple[str, ...] = (
    f"https://raw.githubusercontent.com/{PATCH_REPO_OWNER}/{PATCH_REPO_NAME}/{PATCH_REPO_BRANCH}/{PATCH_MANIFEST_PATH}",
    f"https://cdn.jsdelivr.net/gh/{PATCH_REPO_OWNER}/{PATCH_REPO_NAME}@{PATCH_REPO_BRANCH}/{PATCH_MANIFEST_PATH}",
    f"https://cdn.statically.io/gh/{PATCH_REPO_OWNER}/{PATCH_REPO_NAME}/{PATCH_REPO_BRANCH}/{PATCH_MANIFEST_PATH}",
)

# 占位符：{owner} {repo} {branch} {asset_dir} {file} {rel}
_DEFAULT_ASSET_TEMPLATES: tuple[str, ...] = (
    "https://cdn.jsdelivr.net/gh/{owner}/{repo}@{branch}/{asset_dir}/{file}",
    "https://cdn.statically.io/gh/{owner}/{repo}/{branch}/{asset_dir}/{file}",
    "https://raw.githubusercontent.com/{owner}/{repo}/{branch}/{asset_dir}/{file}",
)

ALLOWED_PREFIXES: tuple[str, ...] = ("studio/static/canvas/",)
LEGACY_SKIPPED_ARCHIVE_PATHS: frozenset[str] = frozenset({
    "studio/static/js/modals/system-modals.js",
})
PROTECTED_SET: frozenset[str] = frozenset(PROTECTED_RELATIVE_PATHS)
ALLOWED_DOWNLOAD_HOSTS: frozenset[str] = frozenset({
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "raw.githubusercontent.com",
    "codeload.github.com",
    "cdn.jsdelivr.net",
    "cdn.statically.io",
})
ALLOWED_SUFFIXES: frozenset[str] = frozenset({
    ".js", ".css", ".json", ".svg", ".png", ".jpg", ".jpeg", ".webp",
    ".gif", ".ico", ".woff", ".woff2", ".ttf",
})
FORBIDDEN_PARTS: frozenset[str] = frozenset({"__pycache__", ".git", ".keys", ".env"})
MAX_UNCOMPRESSED_BYTES = 32 * 1024 * 1024
MAX_DOWNLOAD_BYTES = 64 * 1024 * 1024
MAX_BACKUPS = 3
BACKUP_NAME_RE = re.compile(r"^canvas_patch_v([0-9.]+)_(\d{8}_\d{6})\.zip$")
SHA256_RE = re.compile(r"[0-9a-f]{64}")

_lock = threading.RLock()
_install_thread: threading.Thread | None = None
_state: dict[str, Any] = {
    "phase": "idle",
    "pct": 0,
    "message": "",
    "ok": False,
    "error": "",
    "backup_name": "",
    "files": [],
    "version": "",
    "updated_at": "",
}


def _paths() -> dict[str, Path]:
    base = Path(OUTPUT_DIR).resolve() / "cache" / "canvas-patch"
    return {
        "base": base,
        "downloads": base / "downloads",
        "staging": base / "staging",
        "backups": base / "backups",
        "last_result": base / "last_result.json",
    }


def _detect_system_proxy() -> dict[str, str] | None:
    global _SYSTEM_PROXY_CACHE
    if _SYSTEM_PROXY_CACHE is not None:
        return _SYSTEM_PROXY_CACHE or None
    proxies: dict[str, str] | None = None
    if os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
            ) as key:
                enable, _ = winreg.QueryValueEx(key, "ProxyEnable")
                server, _ = winreg.QueryValueEx(key, "ProxyServer")
            if int(enable) and server:
                server = str(server).split(";")[0].strip()
                if server and "://" not in server:
                    server = f"http://{server}"
                proxies = {"http": server, "https": server}
        except Exception:
            proxies = None
    _SYSTEM_PROXY_CACHE = proxies
    return proxies


def _proxies() -> dict[str, str] | None:
    env_proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") or os.environ.get("HTTP_PROXY") or os.environ.get("http_proxy")
    if env_proxy:
        return {"http": env_proxy, "https": env_proxy}
    return _detect_system_proxy()


def _parse_semver(version: str) -> tuple[int, ...] | None:
    match = re.search(r"(\d+)\.(\d+)\.(\d+)(?:\.(\d+))?", version or "")
    if not match:
        return None
    major, minor, patch = int(match.group(1)), int(match.group(2)), int(match.group(3))
    rev = int(match.group(4)) if match.group(4) is not None else 0
    return (major, minor, patch, rev) if rev > 0 else (major, minor, patch)


def _compare(a: str, b: str) -> int | None:
    pa, pb = _parse_semver(a), _parse_semver(b)
    if pa is None or pb is None:
        return None
    return (pa > pb) - (pa < pb)


def _satisfies_constraint(version: str, constraint: str) -> bool:
    if not version:
        return True
    match = re.match(r"^\s*([<>=!~]+)?\s*(.+?)\s*$", constraint)
    if not match:
        return True
    op, target = match.group(1) or ">=", match.group(2)
    cmp = _compare(version, target)
    if cmp is None:
        return True
    if op == ">=":
        return cmp >= 0
    if op == "<=":
        return cmp <= 0
    if op == ">":
        return cmp > 0
    if op == "<":
        return cmp < 0
    if op == "=":
        return cmp == 0
    return True


def _satisfies_range(version: str, range_text: str) -> bool:
    if not range_text or not version:
        return True
    return all(_satisfies_constraint(version, c) for c in range_text.split() if c)


def _normalize_relpath(raw: str) -> str | None:
    if not raw or "\x00" in raw:
        return None
    norm = raw.replace("\\", "/")
    if norm.startswith("/") or re.match(r"^[A-Za-z]:", norm):
        return None
    parts = [p for p in norm.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        return None
    return "/".join(parts)


def _is_allowed_relpath(rel: str, allowed_files: set[str] | None) -> bool:
    if not rel or rel in PROTECTED_SET:
        return False
    parts = rel.split("/")
    if any(p in FORBIDDEN_PARTS for p in parts):
        return False
    if Path(rel).suffix.lower() not in ALLOWED_SUFFIXES:
        return False
    if not any(rel.startswith(prefix) for prefix in ALLOWED_PREFIXES):
        return False
    if allowed_files and rel not in allowed_files:
        return False
    return True


def _set_state(**fields: Any) -> None:
    with _lock:
        _state.update(fields)
        _state["updated_at"] = datetime.datetime.now().isoformat(timespec="seconds")
        _write_last_result()


def _write_last_result() -> None:
    paths = _paths()
    paths["base"].mkdir(parents=True, exist_ok=True)
    tmp = paths["last_result"].with_suffix(".tmp")
    tmp.write_text(json.dumps(_state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(paths["last_result"])


def get_canvas_asset_stamp() -> str:
    targets = (
        Path(ROOT_DIR) / "studio/static/canvas/tela-canvas.js",
        Path(ROOT_DIR) / "studio/static/canvas/tela-canvas.css",
    )
    max_mtime = max((int(p.stat().st_mtime) for p in targets if p.is_file()), default=0)
    return str(max_mtime) if max_mtime > 0 else ""


def get_status() -> dict[str, Any]:
    with _lock:
        return {**_state, "asset_stamp": get_canvas_asset_stamp()}


_mirror_config_cache: dict[str, Any] | None = None
_mirror_config_loaded = False


def _load_mirror_config() -> dict[str, Any] | None:
    global _mirror_config_cache, _mirror_config_loaded
    if _mirror_config_loaded:
        return _mirror_config_cache
    _mirror_config_loaded = True
    _mirror_config_cache = None
    cfg_path = Path(ROOT_DIR).resolve() / MIRROR_CONFIG_REL
    try:
        if cfg_path.is_file():
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                _mirror_config_cache = data
    except Exception:
        _mirror_config_cache = None
    return _mirror_config_cache


def _manifest_urls() -> list[str]:
    cfg = _load_mirror_config()
    if cfg and isinstance(cfg.get("manifest_urls"), list) and cfg["manifest_urls"]:
        return [str(u).strip() for u in cfg["manifest_urls"] if str(u).strip()]
    return list(_DEFAULT_MANIFEST_URLS)


def _fetch_manifest() -> dict[str, Any]:
    last_error: Exception | None = None
    for raw_url in _manifest_urls():
        try:
            url = _validate_download_url(raw_url)
            resp = requests.get(
                url,
                headers={"User-Agent": "Tela-Canvas-Patch-Updater"},
                timeout=12,
                proxies=_proxies(),
            )
            resp.raise_for_status()
            data = resp.json()
            if not isinstance(data, dict):
                raise ValueError("补丁清单 JSON 结构无效。")
            return data
        except Exception as exc:
            last_error = exc
    raise last_error or RuntimeError("无法连接补丁清单源。")


def _check_compatibility(manifest: dict[str, Any]) -> tuple[bool, str]:
    compat = manifest.get("compatible") or {}
    studio_version = str(app_attr("STUDIO_VERSION", "0.0.0") or "0.0.0").lstrip("vV")
    studio_range = str(compat.get("tela_studio") or compat.get("compatible_tela") or "")
    if studio_range and not _satisfies_range(studio_version, studio_range):
        return False, f"补丁仅支持 Tela Studio {studio_range}，当前为 {studio_version or '未知版本'}。"
    schema = compat.get("canvas_schema")
    if schema and int(schema) != 1:
        return False, "当前画布存档结构与补丁版本不匹配。"
    return True, ""


def _allowed_file_set(manifest: dict[str, Any]) -> set[str]:
    files = manifest.get("files") or []
    if not isinstance(files, list):
        return set()
    return {str(f).replace("\\", "/") for f in files if isinstance(f, str) and f}


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(512 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().lower()


def _validate_download_url(url: str) -> str:
    cleaned = (url or "").strip()
    parsed = urlparse(cleaned)
    if parsed.scheme != "https" or (parsed.hostname or "").lower() not in ALLOWED_DOWNLOAD_HOSTS:
        raise ValueError("补丁包下载地址不受信任，仅允许官方 GitHub 或已登记的静态镜像 HTTPS 地址。")
    return cleaned


def _asset_url_candidates(version: str, fallback_url: str) -> list[str]:
    file_name = f"canvas-patch-v{version}.zip"
    rel = f"{PATCH_ASSET_DIR}/{file_name}"
    cfg = _load_mirror_config()
    templates = _DEFAULT_ASSET_TEMPLATES
    if cfg and isinstance(cfg.get("asset_templates"), list) and cfg["asset_templates"]:
        templates = tuple(str(t).strip() for t in cfg["asset_templates"] if str(t).strip())

    candidates: list[str] = []
    for tpl in templates:
        try:
            candidates.append(
                tpl.format(
                    owner=PATCH_REPO_OWNER,
                    repo=PATCH_REPO_NAME,
                    branch=PATCH_REPO_BRANCH,
                    asset_dir=PATCH_ASSET_DIR,
                    file=file_name,
                    rel=rel,
                )
            )
        except Exception:
            continue
    fallback = (fallback_url or "").strip()
    if fallback and fallback not in candidates:
        candidates.append(fallback)
    return candidates


def _download_one(url: str, dst: Path, expected_total: int = 0) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(".zip.part")
    done = 0
    with requests.get(
        url,
        headers={"User-Agent": "Tela-Canvas-Patch-Updater"},
        stream=True,
        timeout=20,
        proxies=_proxies(),
    ) as resp:
        resp.raise_for_status()
        total = int(resp.headers.get("content-length") or expected_total or 0)
        with open(tmp, "wb") as out:
            for chunk in resp.iter_content(chunk_size=128 * 1024):
                if not chunk:
                    continue
                done += len(chunk)
                if done > MAX_DOWNLOAD_BYTES:
                    raise ValueError("补丁包下载体积超出安全上限，已中止。")
                out.write(chunk)
                pct = int(done * 100 / total) if total > 0 else 0
                _set_state(phase="downloading", pct=pct, message=f"正在下载补丁包… {done // 1024} KB")
    tmp.replace(dst)


def _download(urls: list[str], dst: Path, expected_total: int = 0) -> None:
    last_error: Exception | None = None
    for raw in urls:
        try:
            url = _validate_download_url(raw)
            _download_one(url, dst, expected_total)
            return
        except Exception as exc:
            last_error = exc
            dst.with_suffix(".zip.part").unlink(missing_ok=True)
    raise last_error or RuntimeError("补丁包下载失败。")


def _validate_archive(archive: Path, expected_sha: str, allowed_files: set[str]) -> dict[str, Any]:
    actual_sha = _sha256_file(archive)
    exp = (expected_sha or "").strip().lower()
    if not SHA256_RE.fullmatch(exp):
        raise ValueError("补丁清单缺少有效的 SHA-256 校验值，已中止安装。")
    if not hmac.compare_digest(actual_sha, exp):
        raise ValueError(f"补丁包 SHA-256 校验失败（期望 {exp[:12]}…，实际 {actual_sha[:12]}…），已中止。")

    if not zipfile.is_zipfile(archive):
        raise ValueError("下载的文件不是有效的 Zip 补丁包。")

    entries: list[str] = []
    total_uncompressed = 0
    with zipfile.ZipFile(archive, "r") as zf:
        if zf.testzip() is not None:
            raise ValueError("补丁压缩包内文件损坏。")
        for info in zf.infolist():
            if info.is_dir():
                continue
            unix_mode = (info.external_attr >> 16) & 0o170000
            if unix_mode == 0o120000:
                raise ValueError(f"补丁包包含不安全的符号链接：{info.filename}")
            rel = _normalize_relpath(info.filename)
            if rel in LEGACY_SKIPPED_ARCHIVE_PATHS:
                continue
            if not rel or not _is_allowed_relpath(rel, allowed_files or None):
                raise ValueError(f"补丁包包含不在白名单内的文件路径：{info.filename}")
            total_uncompressed += max(0, int(info.file_size))
            if total_uncompressed > MAX_UNCOMPRESSED_BYTES:
                raise ValueError("补丁包解压体积超出安全上限，已中止。")
            entries.append(rel)
    if not entries:
        raise ValueError("补丁包为空，已中止。")
    return {"sha256": actual_sha, "files": sorted(set(entries)), "file_count": len(set(entries))}


def _backup_files(rel_files: list[str], version: str) -> dict[str, Any]:
    paths = _paths()
    paths["backups"].mkdir(parents=True, exist_ok=True)
    safe_ver = re.sub(r"[^0-9.]", "", version or "0.0.0") or "0.0.0"
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_name = f"canvas_patch_v{safe_ver}_{stamp}.zip"
    backup_zip = paths["backups"] / backup_name
    metadata: dict[str, Any] = {
        "backup_name": backup_name,
        "version": version,
        "created_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "existing_files": [],
        "missing_files": [],
    }

    root = Path(ROOT_DIR).resolve()
    tmp = backup_zip.with_suffix(".zip.part")
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for rel in rel_files:
            target = (root / rel).resolve()
            if not target.is_relative_to(root):
                raise ValueError(f"目标路径越界：{rel}")
            if target.is_file():
                zf.write(target, arcname=rel)
                metadata["existing_files"].append(rel)
            else:
                metadata["missing_files"].append(rel)
    with zipfile.ZipFile(tmp, "r") as zf:
        if zf.testzip() is not None:
            tmp.unlink(missing_ok=True)
            raise RuntimeError("备份当前画布文件失败：备份压缩包自检异常。")
    tmp.replace(backup_zip)

    meta_path = backup_zip.with_suffix(".json")
    metadata["backup_zip"] = str(backup_zip)
    metadata["meta_path"] = str(meta_path)
    meta_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    _prune_old_backups()
    return metadata


def _prune_old_backups() -> None:
    backups_dir = _paths()["backups"]
    if not backups_dir.is_dir():
        return
    zips = sorted(
        [p for p in backups_dir.glob("canvas_patch_v*.zip") if p.is_file()],
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for old in zips[MAX_BACKUPS:]:
        old.unlink(missing_ok=True)
        old.with_suffix(".json").unlink(missing_ok=True)


def _extract_to_staging(archive: Path, allowed_files: set[str]) -> list[str]:
    paths = _paths()
    staging = paths["staging"]
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True, exist_ok=True)
    staging_resolved = staging.resolve()
    files: list[str] = []
    with zipfile.ZipFile(archive, "r") as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            rel = _normalize_relpath(info.filename)
            if rel in LEGACY_SKIPPED_ARCHIVE_PATHS:
                continue
            if not rel or not _is_allowed_relpath(rel, allowed_files or None):
                raise ValueError(f"补丁包包含非法路径：{info.filename}")
            out_path = (staging / rel).resolve()
            if not out_path.is_relative_to(staging_resolved):
                raise ValueError(f"检测到路径穿越风险：{info.filename}")
            out_path.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, open(out_path, "wb") as dst:
                shutil.copyfileobj(src, dst)
            files.append(rel)
    return sorted(set(files))


def _apply_staging(staging: Path, rel_files: list[str], backup: dict[str, Any]) -> list[str]:
    root = Path(ROOT_DIR).resolve()
    applied: list[str] = []
    created: list[Path] = []
    try:
        for rel in rel_files:
            src = staging / rel
            dst = (root / rel).resolve()
            if not dst.is_relative_to(root):
                raise ValueError(f"目标路径越界：{rel}")
            existed = dst.exists()
            dst.parent.mkdir(parents=True, exist_ok=True)
            tmp = dst.with_name(dst.name + ".patch.tmp")
            shutil.copy2(src, tmp)
            os.replace(tmp, dst)
            if not existed:
                created.append(dst)
            applied.append(rel)
    except Exception:
        _restore_backup(backup, created)
        raise
    return applied


def _restore_backup(backup: dict[str, Any], created: list[Path] | None = None) -> None:
    root = Path(ROOT_DIR).resolve()
    backup_zip = Path(backup.get("backup_zip") or "")
    for fp in created or []:
        fp.unlink(missing_ok=True)
    if not backup_zip.is_file():
        return
    with zipfile.ZipFile(backup_zip, "r") as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            rel = _normalize_relpath(info.filename)
            if not rel or not _is_allowed_relpath(rel, None):
                continue
            dst = (root / rel).resolve()
            if not dst.is_relative_to(root):
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            tmp = dst.with_name(dst.name + ".rb.tmp")
            with zf.open(info, "r") as src, open(tmp, "wb") as out:
                shutil.copyfileobj(src, out)
            os.replace(tmp, dst)
    for rel in backup.get("missing_files") or []:
        norm = _normalize_relpath(str(rel))
        if not norm or not _is_allowed_relpath(norm, None):
            continue
        target = (root / norm).resolve()
        if target.is_relative_to(root):
            target.unlink(missing_ok=True)


def list_backups() -> list[dict[str, Any]]:
    backups_dir = _paths()["backups"]
    if not backups_dir.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for meta in sorted(backups_dir.glob("canvas_patch_v*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            data = json.loads(meta.read_text(encoding="utf-8"))
            zip_path = meta.with_suffix(".zip")
            data["backup_zip"] = str(zip_path)
            data["meta_path"] = str(meta)
            data["size_kb"] = round(zip_path.stat().st_size / 1024.0, 1) if zip_path.is_file() else 0
            out.append(data)
        except Exception:
            continue
    return out


_AUTO_LOCK = threading.Lock()
_AUTO_STARTED = False


def _read_local_version() -> str:
    """Read the hard-coded patch version from the installed canvas js."""
    js = Path(ROOT_DIR).resolve() / "studio/static/canvas/tela-canvas.js"
    try:
        text = js.read_text(encoding="utf-8", errors="replace")
        match = re.search(r"PATCH_CURRENT_VERSION\s*=\s*['\"]([^'\"]+)['\"]", text)
        return match.group(1).strip().lstrip("vV") if match else ""
    except Exception:
        return ""


def auto_update_on_startup() -> dict[str, Any]:
    """Background entry triggered after the web service starts.

    Fetches the manifest through the configured mirror sources, compares the
    remote latest version with the locally installed canvas version, and only
    runs the existing install flow when the remote is newer. Offline,
    unreachable, or incompatible cases are skipped silently and never raised
    into the startup path.
    """
    global _AUTO_STARTED
    with _AUTO_LOCK:
        if _AUTO_STARTED:
            return {"ok": True, "auto": True, "skipped": True, "reason": "already_started"}
        _AUTO_STARTED = True

    if _state.get("phase") in ("downloading", "validating", "backup", "applying"):
        return {"ok": True, "auto": True, "skipped": True, "reason": "install_in_progress"}

    try:
        manifest = _fetch_manifest()
        compatible, reason = _check_compatibility(manifest)
        if not compatible:
            _set_state(phase="done", ok=False, message=f"启动自动检查跳过：{reason}", error=reason)
            return {"ok": False, "auto": True, "skipped": True, "reason": reason}

        remote = str(manifest.get("latest_version") or "").replace("v", "").strip()
        local = _read_local_version()
        cmp = _compare(remote, local) if remote and local else None
        if cmp is not None and cmp <= 0:
            _set_state(
                phase="done",
                ok=True,
                message=f"画布已是最新 v{local or remote}，无需更新。",
                version=local or remote,
            )
            return {"ok": True, "auto": True, "skipped": True, "reason": "up_to_date", "version": local or remote}

        result = install_patch()
        result["auto"] = True
        return result
    except Exception as exc:
        _set_state(phase="error", pct=0, ok=False, error=str(exc), message=f"启动自动检查未完成：{exc}")
        return {"ok": False, "auto": True, "skipped": True, "error": str(exc)}


def _install_worker() -> None:
    try:
        install_patch()
    except Exception as exc:
        _set_state(phase="error", pct=0, ok=False, error=str(exc), message=str(exc))


def start_install() -> dict[str, Any]:
    global _install_thread
    with _lock:
        if _state.get("phase") in ("downloading", "validating", "backup", "applying"):
            return {"ok": False, "error": "补丁正在安装中，请稍候。"}
        _install_thread = threading.Thread(target=_install_worker, daemon=True)
    _install_thread.start()
    return {"ok": True, "started": True}


def install_patch() -> dict[str, Any]:
    with _lock:
        if _state.get("phase") in ("downloading", "validating", "backup", "applying"):
            return {"ok": False, "error": "补丁正在安装中，请稍候。"}

    root = Path(ROOT_DIR).resolve()
    if (root / ".git").exists():
        raise RuntimeError("检测到当前目录为 Git 仓库，已拒绝覆盖开发源码。")

    _set_state(phase="checking", pct=0, message="正在读取补丁清单…", ok=False, error="")
    try:
        manifest = _fetch_manifest()
        compatible, reason = _check_compatibility(manifest)
        if not compatible:
            raise ValueError(reason)

        version = str(manifest.get("latest_version") or "").replace("v", "").strip()
        asset_url = str(manifest.get("asset_url") or "").strip()
        expected_sha = str(manifest.get("expected_sha256") or manifest.get("sha256") or "").strip()
        allowed_files = _allowed_file_set(manifest)
        if not version:
            raise ValueError("补丁清单缺少版本号，暂不能安装。")
        asset_urls = _asset_url_candidates(version, asset_url)
        if not expected_sha:
            raise ValueError("补丁包缺少 SHA-256 校验值，安全起见已拒绝安装。")

        paths = _paths()
        archive = paths["downloads"] / f"canvas-patch-v{version}.zip"
        _set_state(phase="downloading", pct=0, message="正在下载补丁包…", version=version)
        _download(asset_urls, archive)

        _set_state(phase="validating", pct=80, message="正在校验补丁包完整性与文件白名单…")
        info = _validate_archive(archive, expected_sha, allowed_files)
        rel_files = info["files"]

        _set_state(phase="backup", pct=86, message="正在备份当前画布文件…")
        backup = _backup_files(rel_files, version)

        _set_state(phase="applying", pct=92, message="正在替换画布补丁文件…")
        staging = paths["staging"]
        _extract_to_staging(archive, allowed_files)
        applied = _apply_staging(staging, rel_files, backup)
        shutil.rmtree(staging, ignore_errors=True)

        _set_state(
            phase="done",
            pct=100,
            ok=True,
            message=f"补丁 v{version} 安装完成，共替换 {len(applied)} 个文件。",
            backup_name=backup["backup_name"],
            files=applied,
            version=version,
            error="",
        )
        return {"ok": True, "files": applied, "backup_name": backup["backup_name"], "version": version}
    except Exception as exc:
        _set_state(phase="error", pct=0, ok=False, error=str(exc), message=str(exc))
        raise


def rollback_patch(backup_name: str) -> dict[str, Any]:
    name = Path(backup_name or "").name
    match = BACKUP_NAME_RE.match(name)
    if not match:
        raise ValueError("备份名称无效，已中止回滚。")

    backups = {b["backup_name"]: b for b in list_backups()}
    backup = backups.get(name)
    if not backup:
        raise ValueError("找不到指定的画布补丁备份。")
    if not Path(backup.get("backup_zip") or "").is_file():
        raise ValueError("找不到画布补丁备份压缩包，无法回滚。")

    _set_state(phase="rollback", pct=20, message="正在恢复备份的画布文件…", ok=False, error="")
    try:
        _restore_backup(backup)
        _set_state(
            phase="done",
            pct=100,
            ok=True,
            message=f"已回滚到备份 {name}。",
            backup_name=name,
            files=backup.get("existing_files") or [],
            error="",
        )
        return {"ok": True, "backup_name": name}
    except Exception as exc:
        _set_state(phase="error", pct=0, ok=False, error=str(exc), message=str(exc))
        raise
