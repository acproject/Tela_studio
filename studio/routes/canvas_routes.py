# -*- coding: utf-8 -*-
"""FastAPI router for Infinite Canvas export dialogs and strictly scoped media export."""

from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any
from urllib.parse import unquote, urlparse

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from studio.canvas_patch_updater import (
    start_install,
    list_backups,
    rollback_patch,
    get_status,
)
from studio.core.context import OUTPUT_DIR, ROOT_DIR, UPLOAD_DIR, app_attr
from studio.i18n import message, request_language
from studio.task_queue import KIND_TO_FOLDER

router = APIRouter(prefix="/canvas", tags=["canvas"])

_ALLOWED_MEDIA_EXTS: frozenset[str] = frozenset({
    ".mp4",
    ".mov",
    ".webm",
    ".mkv",
    ".avi",
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".gif",
    ".wav",
    ".mp3",
    ".m4a",
    ".flac",
    ".ogg",
})


class CanvasChooseLocationReq(BaseModel):
    mode: str = "file"  # file | folder
    default_name: str = ""
    extension: str = ""


class CanvasExportFileItem(BaseModel):
    kind: str = ""
    rel: str = ""
    name: str = ""
    path: str = ""


class CanvasExportAssetsReq(BaseModel):
    files: list[CanvasExportFileItem] = []
    destination: str = ""
    destination_type: str = "file"  # file | folder


class CanvasPatchRollbackReq(BaseModel):
    backup_name: str = ""


def _is_within_dir(candidate: Path, root: Path) -> bool:
    try:
        candidate.relative_to(root)
        return True
    except ValueError:
        return False


def _resolve_allowed_file(raw_path: str = "", *, kind: str = "", rel: str = "") -> Path:
    """Resolves a media file strictly inside OUTPUT_DIR or UPLOAD_DIR with allowed media extension."""
    out_dir = Path(app_attr("OUTPUT_DIR", OUTPUT_DIR)).resolve()
    up_dir = Path(app_attr("UPLOAD_DIR", UPLOAD_DIR)).resolve()
    root_dir = Path(app_attr("ROOT_DIR", ROOT_DIR)).resolve()

    raw = str(raw_path or "").strip()
    kind_key = str(kind or "").strip().lower()
    rel_clean = str(rel or "").strip().lstrip("/\\")

    if not raw:
        folder = KIND_TO_FOLDER.get(kind_key, "")
        if not folder or not rel_clean:
            raise HTTPException(status_code=403, detail="禁止访问受限目录或无效文件路径")
        if ".." in Path(rel_clean).parts:
            raise HTTPException(status_code=403, detail="禁止导出输出/上传目录以外的文件")
        cand = (out_dir / folder / rel_clean).resolve()
    elif raw.lower().startswith(("http://", "https://")):
        parsed = urlparse(raw)
        url_path = parsed.path.replace("\\", "/")
        if not url_path.lower().startswith("/outputs/"):
            raise HTTPException(status_code=403, detail="禁止导出输出/上传目录以外的文件")
        rel_part = unquote(url_path[len("/outputs/"):]).lstrip("/\\")
        cand = (out_dir / rel_part).resolve()
    else:
        raw_slash = raw.replace("\\", "/")
        raw_low = raw_slash.lower()
        p_raw = Path(raw)
        is_outputs_url = raw_low.startswith("outputs/") or (
            raw_low.startswith("/outputs/") and not p_raw.is_file()
        )
        if p_raw.is_absolute() and not is_outputs_url:
            # Local absolute filesystem path: do not strip '#' or URL-decode.
            cand = p_raw.resolve()
        elif is_outputs_url:
            # Media URL path: strip query/fragment and URL-decode once.
            url_only = raw.split("?", 1)[0].split("#", 1)[0].strip().replace("\\", "/")
            rel_part = unquote(url_only.lstrip("/")[len("outputs/"):]).lstrip("/\\")
            cand = (out_dir / rel_part).resolve()
        else:
            # Relative filesystem path: preserve '#' verbatim and do not URL-decode.
            if Path(raw).suffix.lower() not in _ALLOWED_MEDIA_EXTS:
                raise HTTPException(status_code=403, detail="仅支持导出合法媒体格式文件")
            if ".." in Path(raw).parts or (root_dir / raw).exists():
                cand = (root_dir / raw).resolve()
            else:
                folder = KIND_TO_FOLDER.get(kind_key, "")
                if folder and (out_dir / folder / raw).is_file():
                    cand = (out_dir / folder / raw).resolve()
                elif (out_dir / raw).is_file():
                    cand = (out_dir / raw).resolve()
                elif (up_dir / raw).is_file():
                    cand = (up_dir / raw).resolve()
                else:
                    raise HTTPException(status_code=403, detail="禁止访问输出/上传目录以外的相对路径")

    if not (_is_within_dir(cand, out_dir) or _is_within_dir(cand, up_dir)):
        raise HTTPException(status_code=403, detail="禁止导出输出/上传目录以外的文件")
    if cand.suffix.lower() not in _ALLOWED_MEDIA_EXTS:
        raise HTTPException(status_code=403, detail="仅支持导出合法媒体格式文件")
    if not cand.is_file():
        raise HTTPException(status_code=404, detail=f"找不到导出源文件：{cand.name}")
    return cand


def _unique_dest_path(dest_dir: Path, filename: str) -> Path:
    base_name = Path(filename or "asset").name
    cand = dest_dir / base_name
    if not cand.exists():
        return cand
    stem = cand.stem or "asset"
    suffix = cand.suffix
    idx = 1
    while True:
        alt = dest_dir / f"{stem}_{idx}{suffix}"
        if not alt.exists():
            return alt
        idx += 1


@router.post("/choose-export-location")
def choose_export_location(req: CanvasChooseLocationReq, request: Request) -> dict[str, str]:
    os_mod = app_attr("os", os)
    sub_mod = app_attr("subprocess", subprocess)
    shutil_mod = app_attr("shutil", shutil)

    mode = (req.mode or "file").strip().lower()
    lang = request_language(request.headers.get("accept-language", ""))

    if mode == "folder":
        title_raw = message("请选择导出文件夹", lang)
        if os_mod.name != "nt":
            for tool_name, args_tail in (
                ("zenity", ["--file-selection", "--directory", f"--title={title_raw}"]),
                ("kdialog", ["--getexistingdirectory", str(Path.home()), "--title", title_raw]),
                ("yad", ["--file", "--directory", f"--title={title_raw}"]),
            ):
                exe = shutil_mod.which(tool_name)
                if not exe:
                    continue
                try:
                    proc = sub_mod.run(
                        [exe, *args_tail],
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=120,
                    )
                    return {"path": (proc.stdout or "").strip() if proc.returncode == 0 else ""}
                except Exception:
                    continue
            return {"path": ""}
        title_ps = title_raw.replace("'", "''")
        ps_script = (
            "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
            "Add-Type -AssemblyName System.Windows.Forms; "
            "$f = New-Object System.Windows.Forms.FolderBrowserDialog; "
            f"$f.Description = '{title_ps}'; "
            "$f.ShowNewFolderButton = $true; "
            "if ($f.ShowDialog() -eq 'OK') { [Console]::Out.Write($f.SelectedPath) }"
        )
        try:
            proc = sub_mod.run(
                ["powershell", "-NoProfile", "-Sta", "-Command", ps_script],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=120,
            )
            return {"path": (proc.stdout or "").strip()}
        except Exception:
            return {"path": ""}

    safe_name = Path((req.default_name or "export").strip() or "export").name
    ext_clean = re.sub(r"[^a-zA-Z0-9]", "", (req.extension or "").strip().lstrip("."))
    if ext_clean and "." not in safe_name:
        safe_name = f"{safe_name}.{ext_clean}"
    title_raw = message("选择保存位置", lang)

    if os_mod.name != "nt":
        default_posix = str(Path.home() / safe_name)
        for tool_name, args_tail in (
            ("zenity", ["--file-selection", "--save", "--confirm-overwrite", f"--filename={safe_name}", f"--title={title_raw}"]),
            ("kdialog", ["--getsavefilename", default_posix, "--title", title_raw]),
            ("yad", ["--file", "--save", "--confirm-overwrite", f"--filename={safe_name}", f"--title={title_raw}"]),
        ):
            exe = shutil_mod.which(tool_name)
            if not exe:
                continue
            try:
                proc = sub_mod.run(
                    [exe, *args_tail],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=120,
                )
                return {"path": (proc.stdout or "").strip() if proc.returncode == 0 else ""}
            except Exception:
                continue
        return {"path": ""}

    title_ps = title_raw.replace("'", "''")
    name_ps = safe_name.replace("'", "''")
    filter_ps = f"{ext_clean.upper()} (*.{ext_clean})|*.{ext_clean}|All files (*.*)|*.*" if ext_clean else "All files (*.*)|*.*"
    ps_script = (
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
        "Add-Type -AssemblyName System.Windows.Forms; "
        "$f = New-Object System.Windows.Forms.SaveFileDialog; "
        f"$f.Title = '{title_ps}'; "
        f"$f.FileName = '{name_ps}'; "
        f"$f.Filter = '{filter_ps}'; "
        f"$f.DefaultExt = '{ext_clean}'; "
        "$f.AddExtension = $true; "
        "if ($f.ShowDialog() -eq 'OK') { [Console]::Out.Write($f.FileName) }"
    )
    try:
        proc = sub_mod.run(
            ["powershell", "-NoProfile", "-Sta", "-Command", ps_script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        return {"path": (proc.stdout or "").strip()}
    except Exception:
        return {"path": ""}


@router.post("/export-assets")
def export_assets(req: CanvasExportAssetsReq) -> dict[str, Any]:
    if not req.files:
        raise HTTPException(status_code=400, detail="没有选择可导出的素材")
    dest_raw = (req.destination or "").strip()
    if not dest_raw:
        raise HTTPException(status_code=400, detail="请指定导出目标路径")

    sources: list[tuple[Path, str]] = []
    for item in req.files:
        src = _resolve_allowed_file(item.path, kind=item.kind, rel=item.rel)
        out_name = Path((item.name or src.name).strip() or src.name).name
        if src.suffix and Path(out_name).suffix.lower() != src.suffix.lower():
            out_name = f"{Path(out_name).stem}{src.suffix}"
        sources.append((src, out_name))

    dest_type = (req.destination_type or "file").strip().lower()
    if dest_type == "file":
        if len(sources) != 1:
            raise HTTPException(status_code=400, detail="多文件导出必须选择目标文件夹")
        src_path, _ = sources[0]
        dst_path = Path(dest_raw)
        if not dst_path.suffix and src_path.suffix:
            dst_path = dst_path.with_suffix(src_path.suffix)
        try:
            dst_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_path, dst_path)
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"导出文件失败：{exc}") from exc
        return {"ok": True, "path": str(dst_path)}

    dest_dir = Path(dest_raw)
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
        copied: list[str] = []
        for src_path, out_name in sources:
            target = _unique_dest_path(dest_dir, out_name)
            shutil.copy2(src_path, target)
            copied.append(str(target))
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"批量导出失败：{exc}") from exc
    return {"ok": True, "count": len(copied), "folder": str(dest_dir)}


@router.get("/patch/status")
def canvas_patch_status() -> dict[str, Any]:
    return get_status()


@router.post("/patch/install")
def canvas_patch_install() -> dict[str, Any]:
    try:
        return start_install()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/patch/backups")
def canvas_patch_backups() -> dict[str, Any]:
    return {"ok": True, "backups": list_backups()}


@router.post("/patch/rollback")
def canvas_patch_rollback(req: CanvasPatchRollbackReq) -> dict[str, Any]:
    try:
        return rollback_patch(req.backup_name)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


__all__ = [
    "CanvasChooseLocationReq",
    "CanvasExportAssetsReq",
    "CanvasExportFileItem",
    "_ALLOWED_MEDIA_EXTS",
    "_resolve_allowed_file",
    "choose_export_location",
    "export_assets",
    "router",
]
