# -*- coding: utf-8 -*-
"""Auto-discovery and unified chat adapter for local AI agents (CLI & local HTTP services)."""

from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
import threading
import time
from typing import Any

from fastapi import HTTPException
import requests

from studio.core.context import app_attr

_DISCOVERY_PRIORITY: tuple[str, ...] = (
    "antigravity",
    "zcode",
    "workbuddy",
    "doubao",
    "dsh",
    "gemini",
    "qwen",
    "opencode",
    "ollama",
    "lmstudio",
    "claude",
    "codex",
    "openclaw",
)
LOCAL_AGENT_IDS: tuple[str, ...] = ("auto", *_DISCOVERY_PRIORITY)
_VISION_HINT_RE = re.compile(r"(vl|llava|vision|minicpm|gemma3|pixtral|qwen2\.5-vl|qwen3-vl|moondream)", re.I)
_VER_TOKEN_RE = re.compile(r"(?:^|\s)v?(\d+\.\d+(?:\.\d+)?(?:-[a-zA-Z0-9.-]+)?)\b")
_DATA_URI_RE = re.compile(r"^data:(image/[a-zA-Z0-9.+-]+);base64,(.+)$", re.S)
_MIME_EXT_MAP = {
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/gif": "gif",
}

_LOCAL_AGENT_CACHE_LOCK = threading.Lock()
_LOCAL_AGENT_CACHE: tuple[float, dict[str, Any]] | None = None
_LOCAL_AGENT_CACHE_TTL = 30.0

_CLI_SPECS: dict[str, dict[str, Any]] = {
    "antigravity": {
        "name": "Antigravity (agy)",
        "kind": "cli",
        "cmds": ("agy",),
        "extra_paths": (
            "{LOCALAPPDATA}/agy/bin/agy.exe",
            "{HOME}/.local/bin/agy.exe",
        ),
        "desktop_hints": ("{LOCALAPPDATA}/Programs/antigravity/Antigravity.exe",),
        "models": ["gemini-4-hydrogen", "gemini-4-carbon", "gemini-4-neon"],
        "supports_vision": True,
    },
    "zcode": {
        "name": "ZCode",
        "kind": "cli",
        "cmds": ("zcode",),
        "extra_paths": (
            "{APPDATA}/npm/zcode.cmd",
            "{LOCALAPPDATA}/Programs/ZCode/resources/bin/zcode.cmd",
        ),
        "desktop_hints": ("{LOCALAPPDATA}/Programs/ZCode/ZCode.exe",),
        "models": ["glm-5", "glm-4.7", "glm-4.5v"],
        "supports_vision": True,
    },
    "workbuddy": {
        "name": "WorkBuddy / CodeBuddy",
        "kind": "cli",
        "cmds": ("workbuddy", "codebuddy", "cbc"),
        "extra_paths": (
            "{LOCALAPPDATA}/workbuddy/bin/workbuddy.exe",
            "{LOCALAPPDATA}/codebuddy/bin/codebuddy.exe",
            "{HOME}/.local/bin/workbuddy.exe",
            "{HOME}/.local/bin/codebuddy.exe",
            "{HOME}/.workbuddy/bin/workbuddy.exe",
            "{HOME}/.codebuddy/bin/codebuddy.exe",
            "{APPDATA}/npm/workbuddy.cmd",
            "{APPDATA}/npm/codebuddy.cmd",
        ),
        "desktop_hints": (
            "{LOCALAPPDATA}/Programs/WorkBuddy/WorkBuddy.exe",
            "{LOCALAPPDATA}/Programs/CodeBuddy/CodeBuddy.exe",
            "{HOME}/.workbuddy",
            "{HOME}/.workbuddy/models.json",
            "{HOME}/.codebuddy",
        ),
        "models": [],
        "supports_vision": True,
        "install_hint": "npm i -g @tencent-ai/codebuddy-code",
    },
    "doubao": {
        "name": "豆包 (Doubao)",
        "kind": "cli",
        "cmds": ("doubao",),
        "extra_paths": (
            "{APPDATA}/npm/doubao.cmd",
            "{LOCALAPPDATA}/doubao/bin/doubao.exe",
            "{HOME}/.local/bin/doubao.exe",
            "{HOME}/.doubao/bin/doubao.exe",
        ),
        "desktop_hints": (
            "{HOME}/Doubao",
            "{HOME}/.doubao",
            "{LOCALAPPDATA}/Programs/Doubao/Doubao.exe",
            "{LOCALAPPDATA}/Doubao/Doubao.exe",
            "{LOCALAPPDATA}/Bytedance/Doubao/Doubao.exe",
        ),
        "models": [],
        "supports_vision": True,
        "install_hint": "npm i -g @bytedance/doubao-cli",
    },
    "dsh": {
        "name": "DeepSeek Harness",
        "kind": "cli",
        "cmds": ("dsh",),
        "extra_paths": (
            "{LOCALAPPDATA}/Programs/DeepSeek Harness/resources/runtime/cli/bin/dsh.cmd",
            "{APPDATA}/npm/dsh.cmd",
        ),
        "desktop_hints": ("{LOCALAPPDATA}/Programs/DeepSeek Harness/DeepSeek Harness.exe",),
        "models": [],
        "supports_vision": False,
    },
    "gemini": {
        "name": "Gemini CLI",
        "kind": "cli",
        "cmds": ("gemini",),
        "models": ["gemini-2.5-pro", "gemini-2.5-flash"],
        "supports_vision": True,
    },
    "qwen": {
        "name": "Qwen Code",
        "kind": "cli",
        "cmds": ("qwen",),
        "models": ["qwen3-coder-plus", "qwen-vl-max"],
        "supports_vision": True,
    },
    "opencode": {
        "name": "OpenCode CLI",
        "kind": "cli",
        "cmds": ("opencode",),
        "models": [],
        "supports_vision": True,
    },
    "claude": {
        "name": "Claude Code",
        "kind": "cli",
        "cmds": ("claude",),
        "models": ["sonnet", "opus", "haiku"],
        "supports_vision": True,
        "auth_check": "claude",
    },
    "codex": {
        "name": "OpenAI Codex CLI",
        "kind": "cli",
        "cmds": ("codex",),
        "models": ["gpt-5.4", "gpt-5.3-codex", "o4-mini"],
        "supports_vision": True,
        "auth_check": "codex",
    },
}

_HTTP_SPECS: dict[str, dict[str, Any]] = {
    "ollama": {
        "name": "Ollama",
        "kind": "http",
        "base_url": "http://127.0.0.1:11434/v1",
        "probe_url": "http://127.0.0.1:11434/api/tags",
        "timeout": 0.6,
        "supports_vision": True,
    },
    "lmstudio": {
        "name": "LM Studio",
        "kind": "http",
        "base_url": "http://127.0.0.1:1234/v1",
        "probe_url": "http://127.0.0.1:1234/v1/models",
        "timeout": 0.6,
        "supports_vision": True,
    },
    "openclaw": {
        "name": "OpenClaw",
        "kind": "http",
        "base_url": "http://127.0.0.1:18789/v1",
        "probe_url": "http://127.0.0.1:18789/v1/models",
        "timeout": 0.5,
        "supports_vision": True,
    },
}


def invalidate_local_agent_cache() -> None:
    """Clears the cached local AI agent scan result."""
    global _LOCAL_AGENT_CACHE
    with _LOCAL_AGENT_CACHE_LOCK:
        _LOCAL_AGENT_CACHE = None


def normalize_llm_provider(raw: Any) -> str:
    return "local_agent" if str(raw or "").strip().lower() == "local_agent" else "api"


def normalize_local_agent_id(raw: Any) -> str:
    val = str(raw or "").strip().lower()
    return val if val in LOCAL_AGENT_IDS else "auto"


def _expand_hint_path(template: str) -> Path | None:
    os_mod = app_attr("os", os)
    mapping = {
        "HOME": str(Path.home()),
        "LOCALAPPDATA": os_mod.environ.get("LOCALAPPDATA", ""),
        "APPDATA": os_mod.environ.get("APPDATA", ""),
    }
    for key, val in mapping.items():
        token = "{" + key + "}"
        if token in template:
            if not val:
                return None
            template = template.replace(token, val)
    return Path(template)


def _prefer_windows_binary(path_str: str) -> str:
    if not path_str:
        return ""
    p = Path(path_str)
    if p.suffix.lower() == ".ps1":
        for ext in (".exe", ".cmd"):
            sib = p.with_suffix(ext)
            if sib.is_file():
                return str(sib)
    return path_str


def _find_cli_binary(name: str, extra_paths: tuple[str, ...] = ()) -> str:
    """Locates an installed CLI agent binary, preferring .exe/.cmd over .ps1 on Windows."""
    shutil_mod = app_attr("shutil", shutil)
    os_mod = app_attr("os", os)
    try:
        found = shutil_mod.which(name) or ""
    except Exception:
        found = ""
    if found:
        return _prefer_windows_binary(found)
    if os_mod.name == "nt":
        for tpl in extra_paths:
            cand = _expand_hint_path(tpl)
            if cand is not None and cand.is_file():
                return str(cand)
        home = Path.home()
        appdata = os_mod.environ.get("APPDATA", "")
        localappdata = os_mod.environ.get("LOCALAPPDATA", "")
        fallbacks = (
            home / ".local" / "bin" / f"{name}.exe",
            home / ".local" / "bin" / f"{name}.cmd",
            Path(appdata) / "npm" / f"{name}.cmd" if appdata else None,
            Path(localappdata) / "Programs" / name / f"{name}.exe" if localappdata else None,
        )
        for cand in fallbacks:
            if cand is not None and cand.is_file():
                return str(cand)
    return ""


def _has_desktop_hint(hints: tuple[str, ...]) -> bool:
    for tpl in hints:
        p = _expand_hint_path(tpl)
        if p is not None and p.exists():
            return True
    return False


def _cli_argv(exe: str, args: list[str]) -> list[str]:
    os_mod = app_attr("os", os)
    if os_mod.name == "nt" and exe.lower().endswith(".ps1"):
        return ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", exe, *args]
    return [exe, *args]


def _agent_subprocess_env() -> dict[str, str]:
    os_mod = app_attr("os", os)
    env = dict(os_mod.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["NO_COLOR"] = "1"
    # Allow nested Claude Code invocations without triggering host session lock.
    env.pop("CLAUDECODE", None)
    env.pop("CLAUDE_CODE_ENTRYPOINT", None)
    return env


def _clean_version_line(raw: str) -> str:
    for line in (raw or "").splitlines():
        s = line.strip()
        if not s or s.upper().startswith("WARNING:"):
            continue
        m = _VER_TOKEN_RE.search(s)
        if m:
            return "v" + m.group(1)
        return s[:32]
    return ""


def _trim_err_snippet(stderr: str, stdout: str) -> str:
    for raw in (stderr, stdout):
        lines = [ln.strip() for ln in (raw or "").splitlines() if ln.strip()]
        if lines:
            return " | ".join(lines[:2])[:180]
    return ""


def _check_cli_auth(auth_check: str, exe: str) -> tuple[bool, str]:
    """Verifies login status for CLIs that install cleanly without an active account."""
    if not auth_check:
        return True, ""
    sub_mod = app_attr("subprocess", subprocess)
    os_mod = app_attr("os", os)
    kwargs: dict[str, Any] = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": 2.5,
        "env": _agent_subprocess_env(),
    }
    if os_mod.name == "nt":
        kwargs["creationflags"] = getattr(sub_mod, "CREATE_NO_WINDOW", 0)
    try:
        if auth_check == "claude":
            proc = sub_mod.run(_cli_argv(exe, ["auth", "status", "--json"]), **kwargs)
            raw = (proc.stdout or "").strip()
            if raw.startswith("{"):
                try:
                    data = json.loads(raw)
                    if isinstance(data, dict) and any(
                        data.get(k) is False for k in ("loggedIn", "authenticated", "isLoggedIn")
                    ):
                        return False, "not logged in"
                except ValueError:
                    pass
            combined = f"{proc.stdout or ''} {proc.stderr or ''}".lower()
            if proc.returncode != 0 and "unknown command" not in combined and any(
                tok in combined for tok in ("not logged", "unauthenticated", "login")
            ):
                return False, "not logged in"
            return True, ""
        if auth_check == "codex":
            proc = sub_mod.run(_cli_argv(exe, ["login", "status"]), **kwargs)
            combined = f"{proc.stdout or ''} {proc.stderr or ''}".lower()
            if proc.returncode != 0 or any(tok in combined for tok in ("not logged in", "no active", "logged out")):
                return False, "not logged in"
            return True, ""
    except Exception:
        return True, ""
    return True, ""


def _probe_cli_agent(agent_id: str) -> dict[str, Any]:
    spec = _CLI_SPECS[agent_id]
    base: dict[str, Any] = {
        "id": agent_id,
        "name": spec["name"],
        "kind": "cli",
        "available": False,
        "status": "not_found",
        "version": "",
        "path": "",
        "base_url": "",
        "models": list(spec["models"]),
        "default_model": "",
        "supports_vision": bool(spec["supports_vision"]),
        "install_hint": str(spec.get("install_hint") or ""),
        "error": "",
    }
    exe = ""
    extra = spec.get("extra_paths") or ()
    for cmd_name in spec.get("cmds") or (agent_id,):
        exe = _find_cli_binary(cmd_name, extra)
        if exe:
            break
    if not exe:
        if _has_desktop_hint(spec.get("desktop_hints") or ()):
            base["status"] = "needs_cli"
        return base
    base["path"] = exe
    sub_mod = app_attr("subprocess", subprocess)
    os_mod = app_attr("os", os)
    kwargs: dict[str, Any] = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": 2.5,
        "env": _agent_subprocess_env(),
    }
    if os_mod.name == "nt":
        kwargs["creationflags"] = getattr(sub_mod, "CREATE_NO_WINDOW", 0)
    try:
        proc = sub_mod.run(_cli_argv(exe, ["--version"]), **kwargs)
    except Exception as exc:
        base["status"] = "broken"
        base["error"] = str(exc)[:120]
        return base
    if proc.returncode != 0:
        base["status"] = "broken"
        base["error"] = _trim_err_snippet(proc.stderr or "", proc.stdout or "") or f"exit {proc.returncode}"
        return base
    base["version"] = _clean_version_line(proc.stdout or proc.stderr or "")
    authed, auth_err = _check_cli_auth(spec.get("auth_check", ""), exe)
    if not authed:
        base["status"] = "unauthenticated"
        base["error"] = auth_err
        return base
    base["available"] = True
    base["status"] = "ready"
    return base


def _pick_preferred_model(models: list[str]) -> str:
    for m in models:
        if _VISION_HINT_RE.search(m):
            return m
    return models[0] if models else ""


def _probe_http_agent(agent_id: str) -> dict[str, Any]:
    spec = _HTTP_SPECS[agent_id]
    base: dict[str, Any] = {
        "id": agent_id,
        "name": spec["name"],
        "kind": "http",
        "available": False,
        "status": "not_found",
        "version": "",
        "path": "",
        "base_url": spec["base_url"],
        "models": [],
        "default_model": "",
        "supports_vision": bool(spec["supports_vision"]),
        "install_hint": str(spec.get("install_hint") or ""),
        "error": "",
    }
    req_mod = app_attr("requests", requests)
    try:
        resp = req_mod.get(spec["probe_url"], timeout=spec["timeout"])
    except Exception:
        return base
    if not getattr(resp, "ok", False):
        return base
    try:
        data = resp.json()
    except Exception:
        return base
    if agent_id == "ollama":
        raw_items = data.get("models") if isinstance(data, dict) else []
        models = sorted({str(m.get("name") or m.get("model") or "").strip() for m in (raw_items or []) if isinstance(m, dict)} - {""})
    else:
        raw_items = data.get("data") if isinstance(data, dict) else (data if isinstance(data, list) else [])
        models = sorted({str(m.get("id") or m.get("name") or "").strip() for m in (raw_items or []) if isinstance(m, dict)} - {""})
    base["models"] = models[:200]
    base["default_model"] = _pick_preferred_model(base["models"])
    if agent_id == "openclaw":
        base["available"] = True
        base["status"] = "ready"
        base["version"] = "local service"
    elif models:
        base["available"] = True
        base["status"] = "ready"
        base["version"] = f"{len(models)} models"
    else:
        base["status"] = "no_models"
        base["error"] = "no models loaded"
    return base


def _probe_single_agent(agent_id: str) -> dict[str, Any]:
    if agent_id in _CLI_SPECS:
        return _probe_cli_agent(agent_id)
    return _probe_http_agent(agent_id)


def discover_local_ai_agents(force: bool = False) -> dict[str, Any]:
    """Probes installed local AI CLI agents and local LLM HTTP endpoints in parallel."""
    global _LOCAL_AGENT_CACHE
    now = time.monotonic()
    with _LOCAL_AGENT_CACHE_LOCK:
        if not force and _LOCAL_AGENT_CACHE is not None and (now - _LOCAL_AGENT_CACHE[0]) < _LOCAL_AGENT_CACHE_TTL:
            return json.loads(json.dumps(_LOCAL_AGENT_CACHE[1]))

    results_map: dict[str, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=len(_DISCOVERY_PRIORITY)) as ex:
        futs = {aid: ex.submit(_probe_single_agent, aid) for aid in _DISCOVERY_PRIORITY}
        for aid, fut in futs.items():
            try:
                results_map[aid] = fut.result()
            except Exception as exc:
                spec = _CLI_SPECS.get(aid) or _HTTP_SPECS[aid]
                results_map[aid] = {
                    "id": aid,
                    "name": spec["name"],
                    "kind": spec["kind"],
                    "available": False,
                    "status": "broken",
                    "version": "",
                    "path": "",
                    "base_url": spec.get("base_url", ""),
                    "models": list(spec.get("models", [])),
                    "default_model": "",
                    "supports_vision": bool(spec.get("supports_vision", True)),
                    "error": str(exc)[:120],
                }

    agents = [results_map[aid] for aid in _DISCOVERY_PRIORITY]
    recommended_id = next((a["id"] for a in agents if a["available"]), "")
    payload = {
        "ok": True,
        "agents": agents,
        "recommended_id": recommended_id,
        "ready_count": sum(1 for a in agents if a["available"]),
        "scanned_at": time.time(),
    }
    with _LOCAL_AGENT_CACHE_LOCK:
        _LOCAL_AGENT_CACHE = (now, payload)
    return json.loads(json.dumps(payload))


def resolve_local_ai_agent(cfg: dict[str, Any], *, force_scan: bool = False) -> dict[str, Any] | None:
    """Returns the active ready local agent dict according to cfg, or None."""
    scan = discover_local_ai_agents(force=force_scan)
    agents = scan.get("agents") or []
    wanted = normalize_local_agent_id(cfg.get("llm_local_agent"))
    if wanted == "auto":
        rec_id = scan.get("recommended_id") or ""
        return next((a for a in agents if a.get("id") == rec_id and a.get("available")), None)
    return next((a for a in agents if a.get("id") == wanted and a.get("available")), None)


def local_agent_configured(cfg: dict[str, Any]) -> bool:
    return resolve_local_ai_agent(cfg) is not None


def _extract_prompt_and_images(
    messages: list[dict[str, Any]],
    *,
    inline_ref_fn: Any = None,
) -> tuple[str, list[tuple[str, str]]]:
    """Flattens OpenAI-style messages into a prompt string preserving inline image markers plus extracted (mime, base64) images."""
    sys_parts: list[str] = []
    conv_parts: list[str] = []
    images: list[tuple[str, str]] = []
    for msg in messages or []:
        role = str(msg.get("role") or "user").strip().lower()
        content = msg.get("content")
        texts: list[str] = []
        if isinstance(content, str):
            if content.strip():
                texts.append(content.strip())
        elif isinstance(content, list):
            for part in content:
                if not isinstance(part, dict):
                    continue
                ptype = str(part.get("type") or "").strip().lower()
                if ptype == "text":
                    t = str(part.get("text") or "").strip()
                    if t:
                        texts.append(t)
                elif ptype == "image_url":
                    raw_url = part.get("image_url")
                    url_str = str(raw_url.get("url") if isinstance(raw_url, dict) else (raw_url or "")).strip()
                    m = _DATA_URI_RE.match(url_str)
                    if m:
                        mime = m.group(1).lower()
                        b64 = re.sub(r"\s+", "", m.group(2))
                        images.append((mime, b64))
                        img_idx = len(images)
                        ext = _MIME_EXT_MAP.get(mime, "jpg")
                        fname = f"img_{img_idx}.{ext}"
                        marker = inline_ref_fn(img_idx, fname) if callable(inline_ref_fn) else f"[Attached image #{img_idx}: {fname}]"
                        if marker:
                            texts.append(str(marker))
        joined = "\n".join(texts).strip()
        if not joined:
            continue
        if role == "system":
            sys_parts.append(joined)
        elif role == "assistant":
            conv_parts.append(f"[Previous Assistant Reply]\n{joined}")
        else:
            conv_parts.append(joined)

    sections: list[str] = []
    if sys_parts:
        sections.append("[System Instructions]\n" + "\n\n".join(sys_parts))
    if conv_parts:
        sections.append("\n\n".join(conv_parts))
    return "\n\n".join(sections).strip(), images


def _format_image_manifest(img_paths: list[Path], *, use_abs: bool = False) -> str:
    """Formats an explicit ordered checklist forcing CLI agents to read every attached image."""
    if not img_paths:
        return ""
    labels = [str(p) if use_abs else p.name for p in img_paths]
    count = len(img_paths)
    header = (
        f"Attached image files ({count} total — you MUST inspect ALL {count} image files in order before answering; do NOT stop after image #1):"
        if count > 1
        else "Attached image file (1 total — inspect this image file before answering):"
    )
    lines = [f"- Image #{i}: {lbl}" for i, lbl in enumerate(labels, 1)]
    return header + "\n" + "\n".join(lines)


def _build_claude_interleaved_blocks(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Builds Claude stream-json content blocks preserving exact interleaved [text, image, text, image] order."""
    raw_items: list[tuple[str, Any]] = []
    img_count = 0
    for msg in messages or []:
        role = str(msg.get("role") or "user").strip().lower()
        content = msg.get("content")
        msg_items: list[tuple[str, Any]] = []
        if isinstance(content, str):
            if content.strip():
                msg_items.append(("text", content.strip()))
        elif isinstance(content, list):
            for part in content:
                if not isinstance(part, dict):
                    continue
                ptype = str(part.get("type") or "").strip().lower()
                if ptype == "text":
                    t = str(part.get("text") or "").strip()
                    if t:
                        msg_items.append(("text", t))
                elif ptype == "image_url":
                    raw_url = part.get("image_url")
                    url_str = str(raw_url.get("url") if isinstance(raw_url, dict) else (raw_url or "")).strip()
                    m = _DATA_URI_RE.match(url_str)
                    if m:
                        mime = m.group(1).lower()
                        b64 = re.sub(r"\s+", "", m.group(2))
                        img_count += 1
                        msg_items.append(("image", (mime, b64)))
        if not msg_items:
            continue
        prefix = (
            "[System Instructions]\n"
            if role == "system"
            else ("[Previous Assistant Reply]\n" if role == "assistant" else "")
        )
        if prefix:
            if msg_items[0][0] == "text":
                msg_items[0] = ("text", prefix + msg_items[0][1])
            else:
                msg_items.insert(0, ("text", prefix.rstrip()))
        if raw_items and raw_items[-1][0] == "text" and msg_items[0][0] == "text":
            raw_items.append(("sep", "\n\n"))
        raw_items.extend(msg_items)

    blocks: list[dict[str, Any]] = []
    text_buf: list[str] = []
    if img_count >= 2:
        text_buf.append(
            f"Attached images ({img_count} total — you MUST inspect ALL {img_count} images in order below before answering; do NOT stop after image #1)."
        )

    def _flush_text() -> None:
        if not text_buf:
            return
        joined = "".join(text_buf).strip()
        text_buf.clear()
        if joined:
            blocks.append({"type": "text", "text": joined})

    for kind, val in raw_items:
        if kind == "sep":
            if text_buf:
                text_buf.append(val)
        elif kind == "text":
            if text_buf and not text_buf[-1].endswith("\n"):
                text_buf.append("\n")
            text_buf.append(val)
        elif kind == "image":
            _flush_text()
            mime, b64 = val
            blocks.append({"type": "image", "source": {"type": "base64", "media_type": mime, "data": b64}})
    _flush_text()
    return blocks


def _write_temp_images(tmpdir: Path, images: list[tuple[str, str]]) -> list[Path]:
    paths: list[Path] = []
    for idx, (mime, b64) in enumerate(images, 1):
        ext = _MIME_EXT_MAP.get(mime, "jpg")
        img_path = tmpdir / f"img_{idx}.{ext}"
        img_path.write_bytes(base64.b64decode(b64))
        paths.append(img_path)
    return paths


def _parse_generic_json_output(raw: str) -> str:
    txt = (raw or "").strip()
    if not txt:
        return ""
    try:
        obj = json.loads(txt)
        if isinstance(obj, dict):
            if obj.get("is_error"):
                raise RuntimeError(str(obj.get("result") or obj.get("error") or "Agent returned an error"))
            for key in ("result", "response", "text", "content"):
                val = obj.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip()
    except ValueError:
        pass
    return txt


def _parse_claude_stream_json(raw: str) -> str:
    final_result = ""
    assistant_texts: list[str] = []
    for line in (raw or "").splitlines():
        s = line.strip()
        if not s or not s.startswith("{"):
            continue
        try:
            obj = json.loads(s)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        ev_type = obj.get("type")
        if ev_type == "result":
            if obj.get("is_error"):
                raise RuntimeError(str(obj.get("result") or "Claude Code returned an error"))
            if isinstance(obj.get("result"), str):
                final_result = obj["result"].strip()
        elif ev_type == "assistant":
            msg = obj.get("message") or {}
            content = msg.get("content") if isinstance(msg, dict) else None
            if isinstance(content, list):
                for blk in content:
                    if isinstance(blk, dict) and blk.get("type") == "text" and isinstance(blk.get("text"), str):
                        assistant_texts.append(blk["text"])
    return (final_result or "\n".join(assistant_texts)).strip()


def _parse_opencode_ndjson(raw: str) -> str:
    chunks: list[str] = []
    for line in (raw or "").splitlines():
        s = line.strip()
        if not s or not s.startswith("{"):
            continue
        try:
            obj = json.loads(s)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        if obj.get("type") == "text":
            part = obj.get("part") or {}
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                chunks.append(part["text"])
            elif isinstance(obj.get("text"), str):
                chunks.append(obj["text"])
    return "".join(chunks).strip() or (raw or "").strip()


def _extract_http_reply(data: dict[str, Any]) -> str:
    choices = data.get("choices") or []
    if not choices:
        return ""
    msg = choices[0].get("message") or {}
    content = msg.get("content")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        return "\n".join(str(p.get("text", "")) for p in content if isinstance(p, dict) and p.get("type") == "text").strip()
    return ""


def _run_cli_subprocess(
    argv: list[str],
    *,
    cwd: str,
    stdin_text: str,
    timeout: int | float,
    agent_name: str,
) -> subprocess.CompletedProcess[str]:
    sub_mod = app_attr("subprocess", subprocess)
    os_mod = app_attr("os", os)
    kwargs: dict[str, Any] = {
        "input": stdin_text,
        "cwd": cwd,
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout,
        "env": _agent_subprocess_env(),
    }
    if os_mod.name == "nt":
        kwargs["creationflags"] = getattr(sub_mod, "CREATE_NO_WINDOW", 0)
    try:
        return sub_mod.run(argv, **kwargs)
    except sub_mod.TimeoutExpired as exc:
        raise HTTPException(status_code=504, detail=f"本地 Agent {agent_name} 响应超时（{int(timeout)}秒），请重试。") from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"启动本地 Agent {agent_name} 失败：{exc}") from exc


def _run_http_agent_chat(
    agent: dict[str, Any],
    *,
    model_override: str,
    messages: list[dict[str, Any]],
    temperature: float,
    max_tokens: int,
    timeout: int | float,
) -> tuple[str, str]:
    model = (model_override or agent.get("default_model") or "").strip()
    if not model:
        raise HTTPException(status_code=400, detail=f"本地 Agent {agent['name']} 暂无可用模型，请先拉取模型或手动指定模型名。")
    url = f"{agent['base_url'].rstrip('/')}/chat/completions"
    req_mod = app_attr("requests", requests)
    timeout_exc = getattr(getattr(req_mod, "exceptions", None), "Timeout", requests.exceptions.Timeout)
    try:
        resp = req_mod.post(
            url,
            headers={"Content-Type": "application/json"},
            json={
                "model": model,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
            },
            timeout=timeout,
        )
    except timeout_exc as exc:
        raise HTTPException(status_code=504, detail=f"本地 Agent {agent['name']} 响应超时（{int(timeout)}秒），请重试。") from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"连接本地 Agent {agent['name']} 失败：{exc}") from exc
    if not getattr(resp, "ok", False):
        raise HTTPException(
            status_code=502,
            detail=f"本地 Agent {agent['name']} 返回错误 ({resp.status_code}): {str(getattr(resp, 'text', ''))[:160]}",
        )
    reply = _extract_http_reply(resp.json())
    if not reply:
        raise HTTPException(status_code=502, detail=f"本地 Agent {agent['name']} 返回了空内容，请重试。")
    return reply, f"{agent['name']} ({model})"


def _raise_cli_err(proc: subprocess.CompletedProcess[str], name: str) -> None:
    if proc.returncode != 0:
        detail = _trim_err_snippet(proc.stderr or "", proc.stdout or "") or f"exit {proc.returncode}"
        raise HTTPException(status_code=502, detail=f"本地 Agent {name} 执行失败：{detail}")


_CLI_META_ERROR_PATTERNS = (
    "no instructions were received from",
    "please provide the instructions you would like me to follow",
    "no prompt was provided",
    "no input was provided",
)


def detect_cli_meta_error(reply: str) -> str:
    """Returns a matched error snippet if a local CLI agent replied with a missing-input / empty-workspace meta error."""
    s = str(reply or "").strip()
    if not s or len(s) > 600:
        return ""
    low = s.lower()
    if any(
        h in low
        for h in ("integrated_multimodal_description:", "detailed_description:", "subject_definitions:")
    ):
        return ""
    for pat in _CLI_META_ERROR_PATTERNS:
        if pat in low:
            return s[:160]
    if "workspace directory is empty" in low and any(
        tok in low for tok in ("instruction", "prompt", "provide", "stdin")
    ):
        return s[:160]
    return ""


def run_local_agent_chat(
    cfg: dict[str, Any],
    *,
    messages: list[dict[str, Any]],
    temperature: float = 0.3,
    max_tokens: int = 2000,
    timeout: int | float = 90,
) -> tuple[str, str]:
    """Executes a text or multimodal prompt through the selected local AI agent."""
    agent = resolve_local_ai_agent(cfg)
    if agent is None:
        wanted = normalize_local_agent_id(cfg.get("llm_local_agent"))
        if wanted != "auto":
            raise HTTPException(status_code=400, detail=f"未检测到可用的本地 Agent（{wanted}），请在设置中点击扫描或切换为自动优选。")
        raise HTTPException(status_code=400, detail="未检测到可用的本地 AI Agent，请先安装或启动 Antigravity / 豆包 / WorkBuddy / ZCode / Ollama 等工具，或切换为手动 API 接口。")

    model_override = str(cfg.get("llm_local_agent_model") or "").strip()
    display_label = f"{agent['name']} ({model_override})" if model_override else agent["name"]

    if agent["kind"] == "http":
        try:
            return _run_http_agent_chat(
                agent,
                model_override=model_override,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
                timeout=timeout,
            )
        finally:
            if cfg.get("llm_auto_unload") and agent.get("id") in ("ollama", "lmstudio"):
                try:
                    unload_local_llm_models(cfg, model_hint=model_override)
                except Exception:
                    pass

    prompt_text, images = _extract_prompt_and_images(messages)
    exe = agent["path"]
    aid = agent["id"]
    name = agent["name"]
    with TemporaryDirectory(prefix="tela_ai_agent_") as td:
        tmpdir = Path(td)
        if aid == "antigravity":
            img_paths = _write_temp_images(tmpdir, images)
            full_prompt = f"{_format_image_manifest(img_paths)}\n\n{prompt_text}" if img_paths else prompt_text
            if len(full_prompt) <= 18000 and not img_paths:
                args = ["-p", full_prompt, "--disable-slash-commands", "--output-format", "json"]
            else:
                (tmpdir / "prompt.txt").write_text(full_prompt, encoding="utf-8")
                if img_paths:
                    img_names = ", ".join(p.name for p in img_paths)
                    instr = (
                        f"Read prompt.txt in the current workspace directory and inspect ALL {len(img_paths)} attached image files ({img_names}) in full — do not skip any image. "
                        "Follow every instruction strictly and output ONLY the final requested result with no extra commentary."
                    )
                else:
                    instr = (
                        "Read prompt.txt in the current workspace directory. "
                        "Follow every instruction strictly and output ONLY the final requested result with no extra commentary."
                    )
                args = ["-p", instr, "--disable-slash-commands", "--dangerously-skip-permissions", "--output-format", "json"]
            if model_override:
                args += ["--model", model_override]
            proc = _run_cli_subprocess(_cli_argv(exe, args), cwd=td, stdin_text="", timeout=timeout, agent_name=name)
            _raise_cli_err(proc, name)
            try:
                reply = _parse_generic_json_output(proc.stdout)
            except RuntimeError as exc:
                raise HTTPException(status_code=502, detail=f"本地 Agent {name} 返回错误：{exc}") from exc
        elif aid == "zcode":
            img_paths = _write_temp_images(tmpdir, images)
            args: list[str] = ["--cwd", td, "--no-color"]
            for ip in img_paths:
                args += ["--attach", str(ip)]
            if img_paths:
                pfile = tmpdir / "prompt.txt"
                pfile.write_text(f"{_format_image_manifest(img_paths)}\n\n{prompt_text}", encoding="utf-8")
                img_names = ", ".join(p.name for p in img_paths)
                args += [
                    "--attach", str(pfile),
                    "-p", f"Inspect ALL {len(img_paths)} attached image files ({img_names}) in order and follow all instructions in the attached prompt file. Return only the final result.",
                    "--json",
                ]
            elif len(prompt_text) > 3500 or "\n" in prompt_text:
                pfile = tmpdir / "prompt.txt"
                pfile.write_text(prompt_text, encoding="utf-8")
                args += ["--attach", str(pfile), "-p", "Follow all instructions in the attached prompt file and return only the final result.", "--json"]
            else:
                args += ["-p", prompt_text, "--json"]
            if model_override:
                args += ["--model", model_override]
            proc = _run_cli_subprocess(_cli_argv(exe, args), cwd=td, stdin_text="", timeout=timeout, agent_name=name)
            _raise_cli_err(proc, name)
            try:
                reply = _parse_generic_json_output(proc.stdout)
            except RuntimeError as exc:
                raise HTTPException(status_code=502, detail=f"本地 Agent {name} 返回错误：{exc}") from exc
        elif aid == "workbuddy":
            img_paths = _write_temp_images(tmpdir, images)
            full_prompt = f"{_format_image_manifest(img_paths, use_abs=True)}\n\n{prompt_text}" if img_paths else prompt_text
            args = ["-p", "--no-session-persistence"]
            if not img_paths:
                args += ["--tools", ""]
            if model_override:
                args += ["--settings", json.dumps({"model": model_override})]
            use_arg = len(full_prompt) <= 3000 and "\n" not in full_prompt
            if use_arg:
                args.append(full_prompt)
            proc = _run_cli_subprocess(_cli_argv(exe, args), cwd=td, stdin_text="" if use_arg else full_prompt, timeout=timeout, agent_name=name)
            _raise_cli_err(proc, name)
            reply = (proc.stdout or "").strip()
        elif aid == "doubao":
            img_paths = _write_temp_images(tmpdir, images)
            if img_paths or len(prompt_text) > 3500 or "\n" in prompt_text:
                pfile = tmpdir / "prompt.txt"
                body = (f"{_format_image_manifest(img_paths, use_abs=True)}\n\n" if img_paths else "") + prompt_text
                pfile.write_text(body, encoding="utf-8")
                if img_paths:
                    img_names = ", ".join(p.name for p in img_paths)
                    instr = (
                        f"Read prompt.txt in the current workspace directory and inspect ALL {len(img_paths)} image files listed in prompt.txt ({img_names}) in order — do not skip any image. "
                        "Follow every instruction strictly and output ONLY the final requested result with no extra commentary."
                    )
                else:
                    instr = (
                        "Read prompt.txt in the current workspace directory. "
                        "Follow every instruction strictly and output ONLY the final requested result with no extra commentary."
                    )
                args = ["-p", instr]
            else:
                args = ["-p", prompt_text]
            if model_override:
                args += ["--model", model_override]
            proc = _run_cli_subprocess(_cli_argv(exe, args), cwd=td, stdin_text="", timeout=timeout, agent_name=name)
            _raise_cli_err(proc, name)
            try:
                reply = _parse_generic_json_output(proc.stdout)
            except RuntimeError as exc:
                raise HTTPException(status_code=502, detail=f"本地 Agent {name} 返回错误：{exc}") from exc
        elif aid == "dsh":
            img_paths = _write_temp_images(tmpdir, images)
            if len(prompt_text) > 3500 or "\n" in prompt_text or img_paths:
                pfile = tmpdir / "prompt.txt"
                body = (f"{_format_image_manifest(img_paths, use_abs=True)}\n\n" if img_paths else "") + prompt_text
                pfile.write_text(body, encoding="utf-8")
                if img_paths:
                    img_names = ", ".join(p.name for p in img_paths)
                    task_arg = f"Inspect ALL {len(img_paths)} image files listed in prompt.txt ({img_names}) and follow all instructions in prompt.txt. Return only the final answer."
                else:
                    task_arg = "Follow all instructions in prompt.txt and return only the final answer."
            else:
                task_arg = prompt_text
            proc = _run_cli_subprocess(_cli_argv(exe, ["headless", task_arg]), cwd=td, stdin_text="", timeout=timeout, agent_name=name)
            _raise_cli_err(proc, name)
            reply = (proc.stdout or "").strip()
        elif aid == "claude":
            common = ["-p", "--no-session-persistence", "--tools", "", "--permission-mode", "dontAsk"]
            if model_override:
                common += ["--model", model_override]
            if images:
                blocks = _build_claude_interleaved_blocks(messages)
                ndjson_in = json.dumps({"type": "user", "message": {"role": "user", "content": blocks}}, ensure_ascii=False) + "\n"
                argv = _cli_argv(exe, [*common, "--input-format", "stream-json", "--output-format", "stream-json", "--verbose"])
                proc = _run_cli_subprocess(argv, cwd=td, stdin_text=ndjson_in, timeout=timeout, agent_name=name)
                _raise_cli_err(proc, name)
                try:
                    reply = _parse_claude_stream_json(proc.stdout)
                except RuntimeError as exc:
                    raise HTTPException(status_code=502, detail=f"本地 Agent {name} 返回错误：{exc}") from exc
            else:
                argv = _cli_argv(exe, [*common, "--output-format", "json"])
                proc = _run_cli_subprocess(argv, cwd=td, stdin_text=prompt_text, timeout=timeout, agent_name=name)
                _raise_cli_err(proc, name)
                try:
                    reply = _parse_generic_json_output(proc.stdout)
                except RuntimeError as exc:
                    raise HTTPException(status_code=502, detail=f"本地 Agent {name} 返回错误：{exc}") from exc
        elif aid == "codex":
            out_file = tmpdir / "codex_reply.txt"
            img_paths = _write_temp_images(tmpdir, images)
            args = ["exec", "--ephemeral", "--skip-git-repo-check", "--sandbox", "read-only", "--color", "never", "-o", str(out_file)]
            if model_override:
                args += ["-m", model_override]
            for ip in img_paths:
                args += ["-i", str(ip)]
            args.append("-")
            stdin_text = f"{_format_image_manifest(img_paths)}\n\n{prompt_text}" if img_paths else prompt_text
            proc = _run_cli_subprocess(_cli_argv(exe, args), cwd=td, stdin_text=stdin_text, timeout=timeout, agent_name=name)
            _raise_cli_err(proc, name)
            reply = out_file.read_text(encoding="utf-8", errors="replace").strip() if out_file.is_file() else ""
            if not reply:
                reply = (proc.stdout or "").strip()
        elif aid in ("gemini", "qwen"):
            img_paths = _write_temp_images(tmpdir, images)
            if img_paths:
                inline_prompt, _ = _extract_prompt_and_images(messages, inline_ref_fn=lambda i, fn: f"@{fn}")
                img_names = ", ".join(p.name for p in img_paths)
                header = (
                    f"Attached image files ({len(img_paths)} total — you MUST inspect ALL {len(img_paths)} image files in order before answering; do NOT stop after image #1): {img_names}"
                    if len(img_paths) > 1
                    else f"Attached image file (1 total — inspect this image file before answering): {img_names}"
                )
                full_prompt = f"{header}\n\n{inline_prompt}"
            else:
                full_prompt = prompt_text
            args = ["-p", "", "--output-format", "json"]
            if model_override:
                args += ["-m", model_override]
            proc = _run_cli_subprocess(_cli_argv(exe, args), cwd=td, stdin_text=full_prompt, timeout=timeout, agent_name=name)
            _raise_cli_err(proc, name)
            try:
                reply = _parse_generic_json_output(proc.stdout)
            except RuntimeError as exc:
                raise HTTPException(status_code=502, detail=f"本地 Agent {name} 返回错误：{exc}") from exc
        elif aid == "opencode":
            img_paths = _write_temp_images(tmpdir, images)
            manifest_prompt = f"{_format_image_manifest(img_paths)}\n\n{prompt_text}" if img_paths else prompt_text
            args = ["run", "--format", "json"]
            if model_override:
                args += ["--model", model_override]
            for ip in img_paths:
                args += ["--file", str(ip)]
            if len(manifest_prompt) > 6000:
                pfile = tmpdir / "prompt.txt"
                pfile.write_text(manifest_prompt, encoding="utf-8")
                if img_paths:
                    img_names = ", ".join(p.name for p in img_paths)
                    args += ["--file", str(pfile), f"Inspect ALL {len(img_paths)} attached image files ({img_names}) in order and follow all instructions in the attached prompt file. Return only the final answer."]
                else:
                    args += ["--file", str(pfile), "Follow all instructions in the attached prompt file and return only the final answer."]
            else:
                args.append(manifest_prompt)
            proc = _run_cli_subprocess(_cli_argv(exe, args), cwd=td, stdin_text="", timeout=timeout, agent_name=name)
            _raise_cli_err(proc, name)
            reply = _parse_opencode_ndjson(proc.stdout)
        else:
            raise HTTPException(status_code=400, detail=f"暂不支持的本地 Agent 类型：{aid}")

    if not reply:
        raise HTTPException(status_code=502, detail=f"本地 Agent {name} 返回了空内容，请重试。")
    if detect_cli_meta_error(reply):
        raise HTTPException(
            status_code=502,
            detail=f"本地 Agent {name} 未收到有效写词指令（返回了异常提示），请重启创作中台或在设置中重新测试连接。",
        )
    return reply, display_label


def _find_lms_cli() -> str:
    hit = shutil.which("lms")
    if hit:
        return hit
    home = Path.home()
    local_app = Path(os.environ.get("LOCALAPPDATA") or "")
    for cand in (
        home / ".lmstudio" / "bin" / ("lms.exe" if os.name == "nt" else "lms"),
        home / ".cache" / "lm-studio" / "bin" / ("lms.exe" if os.name == "nt" else "lms"),
        local_app / "LM-Studio" / "resources" / "app" / ".webpack" / "lms.exe",
    ):
        try:
            if cand.is_file():
                return str(cand)
        except OSError:
            pass
    return ""


def _origin_from_base_url(base_url: str, fallback: str) -> str:
    s = str(base_url or "").strip().rstrip("/")
    if not s:
        return fallback
    m = re.match(r"^(https?://[^/]+)", s, re.I)
    return m.group(1) if m else fallback


def unload_local_llm_models(cfg: dict[str, Any] | None = None, *, model_hint: str = "") -> dict[str, Any]:
    """Unloads resident local LLM models from Ollama and LM Studio to free GPU VRAM/RAM for Tela."""
    cfg_map = cfg if isinstance(cfg, dict) else {}
    req_mod = app_attr("requests", requests)
    unloaded: list[str] = []
    backends: list[str] = []

    raw_base = str(cfg_map.get("llm_api_base") or "").strip()
    ollama_roots = ["http://127.0.0.1:11434"]
    lmstudio_roots = ["http://127.0.0.1:1234"]
    if raw_base:
        orig = _origin_from_base_url(raw_base, "")
        if orig and ("11434" in orig or "ollama" in orig.lower()) and orig not in ollama_roots:
            ollama_roots.insert(0, orig)
        elif orig and ("1234" in orig or "lmstudio" in orig.lower()) and orig not in lmstudio_roots:
            lmstudio_roots.insert(0, orig)

    # 1. Ollama: GET /api/ps -> POST /api/generate with keep_alive=0
    for root in ollama_roots:
        try:
            r_ps = req_mod.get(f"{root}/api/ps", timeout=1.5)
            if not getattr(r_ps, "ok", False):
                continue
            ps_data = r_ps.json() or {}
            running = [
                str(m.get("name") or m.get("model") or "").strip()
                for m in (ps_data.get("models") or [])
                if isinstance(m, dict)
            ]
            targets = [m for m in running if m]
            if not targets and model_hint:
                targets = [model_hint]
            for mname in targets:
                try:
                    ru = req_mod.post(
                        f"{root}/api/generate",
                        json={"model": mname, "prompt": "", "keep_alive": 0},
                        timeout=4.0,
                    )
                    if getattr(ru, "ok", False):
                        unloaded.append(f"Ollama:{mname}")
                except Exception:
                    pass
            if targets:
                backends.append("Ollama")
            break
        except Exception:
            continue

    # 2. LM Studio: prefer `lms unload --all`, then fallback to REST v1 /api/v1/models/unload
    lms_done = False
    lms_cli = _find_lms_cli()
    if lms_cli:
        try:
            kwargs: dict[str, Any] = {"capture_output": True, "text": True, "timeout": 6}
            if os.name == "nt":
                kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            proc = subprocess.run([lms_cli, "unload", "--all"], **kwargs)
            if proc.returncode == 0:
                lms_done = True
                backends.append("LM Studio")
                out_txt = (proc.stdout or proc.stderr or "").strip()
                if "no models" not in out_txt.lower():
                    unloaded.append("LM Studio (all)")
        except Exception:
            pass

    if not lms_done:
        for root in lmstudio_roots:
            try:
                r_lm = req_mod.get(f"{root}/api/v0/models", timeout=1.5)
                if not getattr(r_lm, "ok", False):
                    continue
                lm_data = r_lm.json() or {}
                loaded_ids = [
                    str(m.get("id") or "").strip()
                    for m in (lm_data.get("data") or [])
                    if isinstance(m, dict) and str(m.get("state") or "").lower() == "loaded"
                ]
                for mid in loaded_ids:
                    try:
                        ru = req_mod.post(f"{root}/api/v1/models/unload", json={"instance_id": mid}, timeout=4.0)
                        if getattr(ru, "ok", False):
                            unloaded.append(f"LM Studio:{mid}")
                    except Exception:
                        pass
                if loaded_ids:
                    backends.append("LM Studio")
                break
            except Exception:
                continue

    if unloaded:
        msg = f"已释放本地大模型显存（{', '.join(unloaded)}）"
    elif backends:
        msg = f"已通知 {' / '.join(backends)} 释放显存（当前无常驻模型）"
    else:
        msg = "未检测到正在占用显存的 Ollama / LM Studio 模型"
    return {"ok": True, "unloaded": unloaded, "backends": backends, "message": msg}


__all__ = [
    "LOCAL_AGENT_IDS",
    "detect_cli_meta_error",
    "discover_local_ai_agents",
    "invalidate_local_agent_cache",
    "local_agent_configured",
    "normalize_llm_provider",
    "normalize_local_agent_id",
    "resolve_local_ai_agent",
    "run_local_agent_chat",
    "unload_local_llm_models",
]
