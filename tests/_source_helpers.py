# -*- coding: utf-8 -*-
"""Shared source-corpus helpers for static architecture & contract tests."""

from __future__ import annotations

import json
import re
from pathlib import Path


def iter_studio_py_files(root: Path) -> list[Path]:
    """Recursively return sorted ``*.py`` files under ``root / 'studio'`` (excluding ``__pycache__``)."""
    studio_dir = root / "studio"
    if not studio_dir.is_dir():
        return []
    files = [
        fp
        for fp in studio_dir.rglob("*.py")
        if fp.is_file() and "__pycache__" not in fp.relative_to(studio_dir).parts
    ]
    return sorted(files, key=lambda fp: fp.relative_to(root).as_posix())


def read_backend_py_corpus(root: Path) -> str:
    """Read and concatenate all Python sources under ``root / 'studio'`` in deterministic order."""
    return "\n".join(fp.read_text(encoding="utf-8") for fp in iter_studio_py_files(root))


def read_frontend_corpus(root: Path) -> str:
    """Read ``studio/static/index.html`` plus sorted CSS and JS files under ``studio/static/{css,js}``."""
    parts: list[str] = []
    index_fp = root / "studio" / "static" / "index.html"
    if index_fp.is_file():
        parts.append(index_fp.read_text(encoding="utf-8"))
    for sub_rel, pattern in (("studio/static/css", "*.css"), ("studio/static/js", "*.js")):
        sub_dir = root / sub_rel
        if not sub_dir.is_dir():
            continue
        files = [fp for fp in sub_dir.rglob(pattern) if fp.is_file()]
        for fp in sorted(files, key=lambda p: p.relative_to(root).as_posix()):
            parts.append(fp.read_text(encoding="utf-8"))
    return "\n".join(parts)


def _strip_esm_syntax(code: str) -> str:
    """Strip ESM import/export statements from a module so it can run inside a plain Node script."""
    # Side-effect imports: import '...';
    code = re.sub(r"^[ \t]*import\s+['\"][^'\"]+['\"]\s*;?[ \t]*$", "", code, flags=re.M)
    # Single or multi-line imports: import ... from '...';
    code = re.sub(
        r"^[ \t]*import\s+(?:type\s+)?(?:\*\s+as\s+\w+|\{[^}]*\}|\w+(?:\s*,\s*(?:\{[^}]*\}|\*\s+as\s+\w+))?)\s+from\s+['\"][^'\"]+['\"]\s*;?[ \t]*$",
        "",
        code,
        flags=re.M,
    )
    # Re-exports: export * ...; and export { ... } ...;
    code = re.sub(
        r"^[ \t]*export\s+\*(?:\s+as\s+\w+)?\s+from\s+['\"][^'\"]+['\"]\s*;?[ \t]*$",
        "",
        code,
        flags=re.M,
    )
    code = re.sub(
        r"^[ \t]*export\s+(?:type\s+)?\{[^}]*\}(?:\s*from\s+['\"][^'\"]+['\"])?\s*;?[ \t]*$",
        "",
        code,
        flags=re.M,
    )
    # Declaration exports: export [async] function / const / let / var / class
    code = re.sub(
        r"^[ \t]*export\s+(?=(?:async\s+)?function\b|const\b|let\b|var\b|class\b)",
        "",
        code,
        flags=re.M,
    )
    # Default export prefix
    code = re.sub(r"^[ \t]*export\s+default\s+", "", code, flags=re.M)
    return code


def read_frontend_executable_script(root: Path) -> str:
    """Return executable frontend JS for Node harness runs (supports both monolith and ESM split)."""
    html = (root / "studio" / "static" / "index.html").read_text(encoding="utf-8")
    order_fp = root / "studio" / "static" / "js" / "module_order.json"
    if not order_fp.is_file():
        blocks = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", html, re.S)
        return max(blocks, key=len)

    rel_paths = json.loads(order_fp.read_text(encoding="utf-8"))
    chunks: list[str] = []
    static_dir = root / "studio" / "static"
    for rel in rel_paths:
        norm = str(rel).lstrip("/")
        if norm.startswith("studio/static/"):
            fp = root / norm
        else:
            fp = static_dir / norm
        chunks.append(_strip_esm_syntax(fp.read_text(encoding="utf-8")))

    for m in re.finditer(r"<script([^>]*)>(.*?)</script>", html, re.S):
        attrs, body = m.group(1), m.group(2)
        if re.search(r"\bsrc\s*=", attrs, re.I):
            continue
        if re.search(r"\bdata-theme-init\b", attrs, re.I):
            continue
        if re.search(r"""\btype\s*=\s*['"](?:importmap|module)['"]""", attrs, re.I):
            continue
        if body.strip():
            chunks.append(body)

    return "\n".join(chunks)
