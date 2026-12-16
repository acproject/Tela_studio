# -*- coding: utf-8 -*-
"""Unified post-queue completion chime (`video_done.wav`) & Windows Desktop Toast notifier.

Coordinates PR #51's 3-note completion chime (`queue_notify_sound`) and PR #52's
native Windows WinRT Toast notifications (`queue_notify_desktop`) with zero audio
collision (`<audio silent="true"/>` whenever `video_done.wav` also plays or muted).
"""

from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
from typing import Any, Callable
from xml.sax.saxutils import escape as xml_escape

from fastapi import HTTPException

from studio.core.config_store import load_config
from studio.core.context import STUDIO_DIR, app_attr

DEFAULT_WINDOWS_AUMID = "TelaStudio.Desktop"
DEFAULT_WINDOWS_APP_NAME = "Tela Studio"
_FALLBACK_POWERSHELL_AUMID = (
    r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"
)


def _default_icon_path() -> Path:
    return Path(app_attr("STUDIO_DIR", STUDIO_DIR)) / "static" / "notify_icon.png"


def _default_sound_path() -> Path:
    return Path(app_attr("STUDIO_DIR", STUDIO_DIR)) / "static" / "video_done.wav"


def _decode_cmd_output(raw: bytes | str | None) -> str:
    if raw is None:
        return ""
    if isinstance(raw, str):
        return raw.strip()
    for enc in ("utf-8", "gbk", "cp936", "latin-1"):
        try:
            return raw.decode(enc).strip()
        except Exception:
            continue
    return raw.decode("utf-8", errors="replace").strip()


def _truncate_line(text: str, limit: int = 90) -> str:
    cleaned = " ".join(str(text or "").split()).strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: max(1, limit - 1)].rstrip() + "…"


def format_elapsed_duration(sec: float) -> str:
    """Formats elapsed seconds into a concise human-readable duration."""
    try:
        val = float(sec)
    except (TypeError, ValueError):
        return ""
    if val <= 0:
        return ""
    if val < 60:
        return f"{val:.1f} 秒"
    total = int(round(val))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h} 小时 {m:02d} 分 {s:02d} 秒" if s > 0 else f"{h} 小时 {m:02d} 分"
    return f"{m} 分 {s:02d} 秒"


def build_queue_summary_notification(
    *,
    done_count: int,
    failed_count: int,
    cancelled_count: int = 0,
    elapsed_sec: float = 0.0,
    last_error: str = "",
    last_failed_title: str = "",
) -> tuple[str, list[str]]:
    """Builds concise `(title, body_lines)` copy for a drained render queue cycle."""
    done_n = max(0, int(done_count))
    failed_n = max(0, int(failed_count))
    cancelled_n = max(0, int(cancelled_count))
    total = done_n + failed_n + cancelled_n
    elapsed_text = format_elapsed_duration(elapsed_sec)
    elapsed_suffix = f" · 总耗时 {elapsed_text}" if elapsed_text else ""

    if failed_n > 0:
        title = "任务队列已完成（含失败）"
        summary = f"共 {total} 个任务：成功 {done_n} 个，失败 {failed_n} 个"
        if cancelled_n > 0:
            summary += f"，取消 {cancelled_n} 个"
        summary += elapsed_suffix
        lines = [summary]
        detail = _truncate_line(last_error or last_failed_title, limit=90)
        if detail:
            lines.append(f"最近失败：{detail}")
        return title, lines

    if cancelled_n > 0:
        title = "任务队列已结束"
        return title, [f"共 {total} 个任务：成功 {done_n} 个，失败 0 个，取消 {cancelled_n} 个{elapsed_suffix}"]

    title = "任务队列已完成"
    return title, [f"共 {total} 个任务全部完成：成功 {done_n} 个，失败 0 个{elapsed_suffix}"]


def build_windows_toast_xml(
    title: str,
    lines: list[str],
    *,
    duration: str = "long",
    silent: bool = False,
) -> str:
    """Builds an XML-escaped Windows 10/11 ToastGeneric payload.

    Sets ``<audio silent="true"/>`` when ``silent=True`` so Windows Toast system
    audio never collides with Tela Studio's 3-note ``video_done.wav`` chime.
    """
    parts = [f"<text>{xml_escape(str(title or DEFAULT_WINDOWS_APP_NAME))}</text>"]
    for line in lines:
        txt = str(line or "").strip()
        if txt:
            parts.append(f"<text>{xml_escape(txt)}</text>")
    body_xml = "".join(parts)
    dur = str(duration or "").strip().lower()
    toast_open = '<toast duration="long">' if dur == "long" else "<toast>"
    audio_tag = '<audio silent="true"/>' if silent else '<audio src="ms-winsoundevent:Notification.Default" />'
    return (
        f"{toast_open}"
        "<visual>"
        '<binding template="ToastGeneric">'
        f"{body_xml}"
        "</binding>"
        "</visual>"
        f"{audio_tag}"
        "</toast>"
    )


def _ensure_default_icon_png(target: Path | None = None) -> Path | None:
    dst = target or _default_icon_path()
    if dst.is_file():
        return dst.resolve()
    try:
        from PIL import Image, ImageDraw  # type: ignore[import-not-found]

        size = 256
        img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        draw.rounded_rectangle([0, 0, size - 1, size - 1], radius=64, fill=(20, 24, 33, 255))
        draw.rectangle([72, 76, 184, 106], fill=(255, 255, 255, 255))
        draw.rectangle([112, 106, 144, 188], fill=(255, 255, 255, 255))
        dst.parent.mkdir(parents=True, exist_ok=True)
        resampling = getattr(Image, "Resampling", Image).LANCZOS
        img.resize((64, 64), resampling).save(dst)
        return dst.resolve()
    except Exception:
        return None


def ensure_windows_aumid(
    aumid: str = DEFAULT_WINDOWS_AUMID,
    display_name: str = DEFAULT_WINDOWS_APP_NAME,
    icon_path: Path | str | None = None,
) -> str:
    """Ensures a per-user HKCU AppUserModelId exists for Windows Notification Center."""
    if os.name != "nt":
        return aumid
    try:
        import winreg  # type: ignore[import-not-found]

        subkey = rf"Software\Classes\AppUserModelId\{aumid}"
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, str(display_name))
            winreg.SetValueEx(key, "IconBackgroundColor", 0, winreg.REG_SZ, "FF141821")
            resolved_icon: Path | None = None
            if icon_path:
                cand = Path(icon_path)
                if cand.is_file():
                    resolved_icon = cand.resolve()
            else:
                resolved_icon = _ensure_default_icon_png()
            if resolved_icon is not None:
                winreg.SetValueEx(key, "IconUri", 0, winreg.REG_SZ, str(resolved_icon))
        return aumid
    except Exception:
        return _FALLBACK_POWERSHELL_AUMID


def _build_windows_toast_ps_script(
    toast_xml: str,
    primary_aumid: str,
    fallback_aumid: str = _FALLBACK_POWERSHELL_AUMID,
) -> str:
    xml_b64 = base64.b64encode(toast_xml.encode("utf-8")).decode("ascii")
    primary_b64 = base64.b64encode(primary_aumid.encode("utf-8")).decode("ascii")
    fallback_b64 = base64.b64encode(fallback_aumid.encode("utf-8")).decode("ascii")
    return (
        "$ErrorActionPreference = 'Stop'\n"
        "[void][Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]\n"
        "[void][Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime]\n"
        f"$xmlText = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('{xml_b64}'))\n"
        f"$appPrimary = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('{primary_b64}'))\n"
        f"$appFallback = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('{fallback_b64}'))\n"
        "$doc = New-Object Windows.Data.Xml.Dom.XmlDocument\n"
        "$doc.LoadXml($xmlText)\n"
        "$toast = New-Object Windows.UI.Notifications.ToastNotification $doc\n"
        "try {\n"
        "  $notifier = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($appPrimary)\n"
        "  $notifier.Show($toast)\n"
        "} catch {\n"
        "  $notifier = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($appFallback)\n"
        "  $notifier.Show($toast)\n"
        "}\n"
    )


def send_os_desktop_notification(
    title: str,
    lines: list[str],
    *,
    silent: bool = False,
    platform_name: str | None = None,
    icon_path: Path | str | None = None,
    timeout_sec: float = 15.0,
) -> tuple[bool, str]:
    """Sends a native OS desktop notification (Windows WinRT Toast / macOS / Linux)."""
    plat = (platform_name or ("nt" if os.name == "nt" else sys.platform)).lower()

    if plat == "nt" or plat.startswith("win"):
        ps_bin = shutil.which("powershell.exe") or shutil.which("powershell") or "powershell.exe"
        primary_aumid = ensure_windows_aumid(icon_path=icon_path)
        toast_xml = build_windows_toast_xml(title, lines, duration="long", silent=silent)
        ps_script = _build_windows_toast_ps_script(toast_xml, primary_aumid)
        encoded = base64.b64encode(ps_script.encode("utf-16-le")).decode("ascii")
        cmd = [
            ps_bin,
            "-NoProfile",
            "-NonInteractive",
            "-WindowStyle",
            "Hidden",
            "-ExecutionPolicy",
            "Bypass",
            "-EncodedCommand",
            encoded,
        ]
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        try:
            proc = subprocess.run(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=timeout_sec,
                creationflags=creationflags,
            )
            if proc.returncode == 0:
                return True, ""
            detail = _decode_cmd_output(proc.stderr) or _decode_cmd_output(proc.stdout)
            return False, detail or f"powershell exited with code {proc.returncode}"
        except Exception as exc:
            return False, str(exc)

    body = "\n".join(str(x) for x in lines if str(x or "").strip())

    if plat == "darwin":
        safe_title = str(title or DEFAULT_WINDOWS_APP_NAME).replace("\\", "\\\\").replace('"', '\\"')
        safe_body = body.replace("\\", "\\\\").replace('"', '\\"')
        cmd = [
            "osascript",
            "-e",
            f'display notification "{safe_body}" with title "{safe_title}"',
        ]
        try:
            proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout_sec)
            if proc.returncode == 0:
                return True, ""
            return False, _decode_cmd_output(proc.stderr) or f"osascript exited with code {proc.returncode}"
        except Exception as exc:
            return False, str(exc)

    if plat.startswith("linux"):
        notify_bin = shutil.which("notify-send")
        if not notify_bin:
            return False, "notify-send not found"
        cmd = [notify_bin, str(title or DEFAULT_WINDOWS_APP_NAME), body]
        try:
            proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout_sec)
            if proc.returncode == 0:
                return True, ""
            return False, _decode_cmd_output(proc.stderr) or f"notify-send exited with code {proc.returncode}"
        except Exception as exc:
            return False, str(exc)

    return False, f"unsupported platform: {plat}"


def play_completion_chime(
    wav_path: Path | None = None,
    *,
    platform_name: str | None = None,
) -> bool:
    """Plays the 3-note completion chime WAV via `winsound.PlaySound`; graceful no-op if unavailable."""
    plat = (platform_name or ("nt" if os.name == "nt" else sys.platform)).lower()
    if plat != "nt" and not plat.startswith("win"):
        return False
    target = Path(wav_path) if wav_path is not None else _default_sound_path()
    try:
        import winsound  # type: ignore[import-not-found]
    except ImportError:
        return False

    try:
        if target.is_file():
            winsound.PlaySound(str(target), winsound.SND_FILENAME | winsound.SND_NODEFAULT)
            return True
    except (OSError, RuntimeError):
        pass

    try:
        for hz, dur_ms in ((523, 200), (659, 200), (784, 380)):
            winsound.Beep(hz, dur_ms)
            time.sleep(0.05)
        return True
    except (OSError, RuntimeError):
        return False


def _default_on_log(msg: str) -> None:
    tasks = app_attr("TASKS", None)
    if tasks is not None:
        try:
            tasks.log(msg)
        except Exception:
            pass


def _default_on_change(snap: dict[str, Any]) -> None:
    tasks = app_attr("TASKS", None)
    if tasks is not None:
        try:
            tasks._broadcast({"completion_notify_updated": True, "notify": snap})
        except Exception:
            pass


class CompletionNotifyController:
    """Coordinates post-queue completion chime (`video_done.wav`) and Windows Desktop Toast."""

    def __init__(
        self,
        *,
        on_change: Callable[[dict[str, Any]], None] | None = _default_on_change,
        on_log: Callable[[str], None] | None = _default_on_log,
        exec_notify: Callable[[str, list[str], bool], tuple[bool, str]] | None = None,
        exec_sound: Callable[[Path], bool] | None = None,
        now_fn: Callable[[], float] | None = None,
        platform_name: str | None = None,
        icon_path: Path | str | None = None,
        sound_path: Path | str | None = None,
        async_dispatch: bool = True,
    ) -> None:
        self._lock = threading.Lock()
        self._on_change = on_change
        self._on_log = on_log
        self._exec_notify = exec_notify
        self._exec_sound = exec_sound
        self._now_fn = now_fn or time.time
        self._platform_name = (platform_name or ("nt" if os.name == "nt" else sys.platform)).lower()
        self._icon_path = icon_path
        self._sound_path = Path(sound_path) if sound_path is not None else None
        self._async_dispatch = bool(async_dispatch)
        self._sound_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tela-chime")

        # Drain session stats (reset when queue drains).
        self._cycle_done: int = 0
        self._cycle_failed: int = 0
        self._cycle_cancelled: int = 0
        self._cycle_elapsed_sec: float = 0.0
        self._cycle_last_kind: str = ""
        self._cycle_last_title: str = ""
        self._cycle_last_error: str = ""
        self._cycle_last_failed_title: str = ""

        # Last notification state for UI/status visibility.
        self._last_sent_at: float = 0.0
        self._last_sound_at: float = 0.0
        self._last_title: str = ""
        self._last_body: str = ""
        self._last_done_count: int = 0
        self._last_failed_count: int = 0
        self._last_cancelled_count: int = 0
        self._last_elapsed_sec: float = 0.0
        self._last_elapsed_text: str = ""
        self._last_kind: str = ""
        self._last_task_title: str = ""
        self._last_error: str = ""

    @property
    def os_supported(self) -> bool:
        return (
            self._platform_name == "nt"
            or self._platform_name.startswith("win")
            or self._platform_name.startswith("linux")
            or self._platform_name == "darwin"
        )

    def _log(self, msg: str) -> None:
        cb = self._on_log
        if cb is None:
            return
        try:
            cb(msg)
        except Exception:
            pass

    def _notify_change(self, snap: dict[str, Any]) -> None:
        cb = self._on_change
        if cb is None:
            return
        try:
            cb(snap)
        except Exception:
            pass

    def _reset_cycle_locked(self) -> None:
        self._cycle_done = 0
        self._cycle_failed = 0
        self._cycle_cancelled = 0
        self._cycle_elapsed_sec = 0.0
        self._cycle_last_kind = ""
        self._cycle_last_title = ""
        self._cycle_last_error = ""
        self._cycle_last_failed_title = ""

    def _snapshot_locked(self) -> dict[str, Any]:
        wav = self._sound_path or _default_sound_path()
        return {
            "os_supported": self.os_supported,
            "sound_file_ok": wav.is_file(),
            "last_sent_at": round(self._last_sent_at, 3) if self._last_sent_at > 0 else 0.0,
            "last_sound_at": round(self._last_sound_at, 3) if self._last_sound_at > 0 else 0.0,
            "last_title": self._last_title,
            "last_body": self._last_body,
            "last_done_count": self._last_done_count,
            "last_failed_count": self._last_failed_count,
            "last_cancelled_count": self._last_cancelled_count,
            "last_canceled_count": self._last_cancelled_count,
            "last_elapsed_sec": round(self._last_elapsed_sec, 1) if self._last_elapsed_sec > 0 else 0.0,
            "last_elapsed_text": self._last_elapsed_text,
            "last_kind": self._last_kind,
            "last_task_title": self._last_task_title,
            "last_error": self._last_error,
        }

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return self._snapshot_locked()

    def _dispatch_native_toast(self, title: str, lines: list[str], *, silent: bool) -> tuple[bool, str]:
        if self._exec_notify is not None:
            try:
                return self._exec_notify(title, list(lines), bool(silent))
            except Exception as exc:
                return False, str(exc)
        return send_os_desktop_notification(
            title,
            lines,
            silent=silent,
            platform_name=self._platform_name,
            icon_path=self._icon_path,
        )

    def _dispatch_sound_worker(self) -> bool:
        wav = self._sound_path or _default_sound_path()
        if self._exec_sound is not None:
            try:
                ok = bool(self._exec_sound(wav))
            except Exception:
                ok = False
        else:
            ok = play_completion_chime(wav, platform_name=self._platform_name)
        if ok:
            with self._lock:
                self._last_sound_at = float(self._now_fn())
        return ok

    def _schedule_sound(self) -> None:
        if not self._async_dispatch and self._exec_sound is not None:
            self._dispatch_sound_worker()
            return
        try:
            self._sound_executor.submit(self._dispatch_sound_worker)
        except (OSError, RuntimeError):
            t = threading.Thread(target=self._dispatch_sound_worker, name="tela-chime-fallback", daemon=True)
            t.start()

    def _deliver_desktop(
        self,
        title: str,
        lines: list[str],
        *,
        silent: bool,
        done_cnt: int,
        failed_cnt: int,
        cancelled_cnt: int,
        elapsed_sec: float,
        last_kind: str,
        last_task_title: str,
    ) -> tuple[bool, str, dict[str, Any]]:
        ok, err = self._dispatch_native_toast(title, lines, silent=silent)
        with self._lock:
            if ok:
                self._last_sent_at = float(self._now_fn())
                self._last_title = title
                self._last_body = "\n".join(lines)
                self._last_error = ""
            else:
                self._last_error = err or "desktop notification failed"
            self._last_done_count = done_cnt
            self._last_failed_count = failed_cnt
            self._last_cancelled_count = cancelled_cnt
            self._last_elapsed_sec = max(0.0, float(elapsed_sec))
            self._last_elapsed_text = format_elapsed_duration(self._last_elapsed_sec)
            self._last_kind = last_kind
            self._last_task_title = last_task_title
            snap = self._snapshot_locked()
        if not ok and err:
            self._log(f"⚠️ 系统通知发送失败：{err}")
        self._notify_change(snap)
        return ok, err, snap

    def _dispatch_drain_notifications(
        self,
        *,
        done_cnt: int,
        failed_cnt: int,
        cancelled_cnt: int,
        elapsed_sec: float,
        last_kind: str,
        last_title: str,
        last_err: str,
        last_failed_title: str,
        cfg: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        eff_cfg = cfg if cfg is not None else app_attr("load_config", load_config)()
        want_desktop = bool(eff_cfg.get("queue_notify_desktop", False))
        want_sound = bool(eff_cfg.get("queue_notify_sound", True))

        with self._lock:
            self._last_done_count = done_cnt
            self._last_failed_count = failed_cnt
            self._last_cancelled_count = cancelled_cnt
            self._last_elapsed_sec = max(0.0, float(elapsed_sec))
            self._last_elapsed_text = format_elapsed_duration(self._last_elapsed_sec)
            self._last_kind = last_kind
            self._last_task_title = last_title

        if want_sound and done_cnt > 0:
            self._schedule_sound()

        if not want_desktop:
            return self.snapshot()

        notif_title, notif_lines = build_queue_summary_notification(
            done_count=done_cnt,
            failed_count=failed_cnt,
            cancelled_count=cancelled_cnt,
            elapsed_sec=elapsed_sec,
            last_error=last_err,
            last_failed_title=last_failed_title,
        )
        # Always mute Windows Toast audio whenever our 3-note chime plays (or is enabled)
        # so the system ding never clashes with `video_done.wav`.
        toast_silent = want_sound
        if self._async_dispatch:
            t = threading.Thread(
                target=self._deliver_desktop,
                args=(notif_title, notif_lines),
                kwargs={
                    "silent": toast_silent,
                    "done_cnt": done_cnt,
                    "failed_cnt": failed_cnt,
                    "cancelled_cnt": cancelled_cnt,
                    "elapsed_sec": elapsed_sec,
                    "last_kind": last_kind,
                    "last_task_title": last_title,
                },
                name="tela-desktop-notify",
                daemon=True,
            )
            t.start()
            return self.snapshot()

        _ok, _err, snap = self._deliver_desktop(
            notif_title,
            notif_lines,
            silent=toast_silent,
            done_cnt=done_cnt,
            failed_cnt=failed_cnt,
            cancelled_cnt=cancelled_cnt,
            elapsed_sec=elapsed_sec,
            last_kind=last_kind,
            last_task_title=last_title,
        )
        return snap

    def on_task_finished(
        self,
        completed_item: dict[str, Any],
        queue_snap: dict[str, Any],
        *,
        cfg: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        """Observes a completed render item and notifies once the queue drains."""
        raw_status = str(completed_item.get("status") or "").strip().lower()
        status = "canceled" if raw_status == "cancelled" else raw_status
        kind = str(completed_item.get("kind") or "").strip().lower()
        title = str(completed_item.get("title") or "").strip()
        err_text = str(completed_item.get("error") or "").strip()
        try:
            item_elapsed = max(0.0, float(completed_item.get("elapsed_sec") or 0.0))
        except (TypeError, ValueError):
            item_elapsed = 0.0

        with self._lock:
            if status == "done":
                self._cycle_done += 1
            elif status == "failed":
                self._cycle_failed += 1
                self._cycle_last_error = err_text or title
                self._cycle_last_failed_title = title
            elif status == "canceled":
                self._cycle_cancelled += 1
            self._cycle_elapsed_sec += item_elapsed
            if kind:
                self._cycle_last_kind = kind
            if title:
                self._cycle_last_title = title

            has_active = queue_snap.get("active") is not None
            pending_count = int(queue_snap.get("pending_count") or 0)
            paused = bool(queue_snap.get("paused"))
            system_busy = bool(queue_snap.get("system_busy"))

            if has_active or pending_count > 0 or paused or system_busy:
                return None

            done_cnt = self._cycle_done
            failed_cnt = self._cycle_failed
            cancelled_cnt = self._cycle_cancelled
            elapsed_sec = self._cycle_elapsed_sec
            last_kind = self._cycle_last_kind
            last_title = self._cycle_last_title
            last_err = self._cycle_last_error
            last_failed_title = self._cycle_last_failed_title
            self._reset_cycle_locked()

            # Never fire chime or toast if the queue stopped purely via manual cancel (0 done & 0 failed).
            if (done_cnt + failed_cnt) == 0:
                return None

        return self._dispatch_drain_notifications(
            done_cnt=done_cnt,
            failed_cnt=failed_cnt,
            cancelled_cnt=cancelled_cnt,
            elapsed_sec=elapsed_sec,
            last_kind=last_kind,
            last_title=last_title,
            last_err=last_err,
            last_failed_title=last_failed_title,
            cfg=cfg,
        )

    def on_queue_cleared(
        self,
        cleared_count: int,
        queue_snap: dict[str, Any],
        *,
        cfg: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        """Flushes completion summary if clearing pending items drains a cycle with >=1 finished task."""
        with self._lock:
            if cleared_count > 0 and (self._cycle_done + self._cycle_failed + self._cycle_cancelled) > 0:
                self._cycle_cancelled += int(cleared_count)

            has_active = queue_snap.get("active") is not None
            pending_count = int(queue_snap.get("pending_count") or 0)
            system_busy = bool(queue_snap.get("system_busy"))

            if has_active or pending_count > 0 or system_busy:
                return None

            done_cnt = self._cycle_done
            failed_cnt = self._cycle_failed
            cancelled_cnt = self._cycle_cancelled
            elapsed_sec = self._cycle_elapsed_sec
            last_kind = self._cycle_last_kind
            last_title = self._cycle_last_title
            last_err = self._cycle_last_error
            last_failed_title = self._cycle_last_failed_title
            self._reset_cycle_locked()

            if (done_cnt + failed_cnt) == 0:
                return None

        return self._dispatch_drain_notifications(
            done_cnt=done_cnt,
            failed_cnt=failed_cnt,
            cancelled_cnt=cancelled_cnt,
            elapsed_sec=elapsed_sec,
            last_kind=last_kind,
            last_title=last_title,
            last_err=last_err,
            last_failed_title=last_failed_title,
            cfg=cfg,
        )

    def send_test(
        self,
        kind: str = "both",
        *,
        cfg: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Tests Windows Desktop Toast and/or the 3-note `video_done.wav` completion chime."""
        k = (kind or "both").strip().lower()
        if k not in ("both", "desktop", "sound"):
            raise HTTPException(status_code=400, detail="无效的通知测试类型 (仅支持 both / desktop / sound)")

        eff_cfg = cfg if cfg is not None else app_attr("load_config", load_config)()
        want_sound_cfg = bool(eff_cfg.get("queue_notify_sound", True))

        desktop_ok = True
        sound_ok = True
        err = ""

        if k in ("sound", "both"):
            if not self._async_dispatch and self._exec_sound is not None:
                sound_ok = self._dispatch_sound_worker()
            else:
                self._schedule_sound()
                sound_ok = (_default_sound_path().is_file() if self._sound_path is None else self._sound_path.is_file())

        if k in ("desktop", "both"):
            test_title = "Tela Studio 通知测试"
            test_lines = ["任务队列全部完成后，将在此提示成功、失败数量与总耗时。"]
            toast_silent = True if k == "both" else want_sound_cfg
            desktop_ok, err = self._dispatch_native_toast(test_title, test_lines, silent=toast_silent)
            with self._lock:
                if desktop_ok:
                    self._last_sent_at = float(self._now_fn())
                    self._last_title = test_title
                    self._last_body = "\n".join(test_lines)
                    self._last_error = ""
                else:
                    self._last_error = err or "desktop notification failed"

        snap = self.snapshot()
        self._notify_change(snap)
        overall_ok = (desktop_ok if k in ("desktop", "both") else True) and (sound_ok if k == "sound" else True)
        return {
            "ok": overall_ok,
            "kind": k,
            "desktop_ok": desktop_ok if k in ("desktop", "both") else None,
            "sound_ok": sound_ok if k in ("sound", "both") else None,
            "error": err,
            "notify": snap,
        }


COMPLETION_NOTIFY = CompletionNotifyController()


def send_test_notification(kind: str = "both") -> dict[str, Any]:
    """Triggers a test notification via the active `COMPLETION_NOTIFY` controller."""
    ctrl = app_attr("COMPLETION_NOTIFY", COMPLETION_NOTIFY)
    return ctrl.send_test(kind=kind)


__all__ = [
    "COMPLETION_NOTIFY",
    "CompletionNotifyController",
    "DEFAULT_WINDOWS_APP_NAME",
    "DEFAULT_WINDOWS_AUMID",
    "build_queue_summary_notification",
    "build_windows_toast_xml",
    "ensure_windows_aumid",
    "format_elapsed_duration",
    "play_completion_chime",
    "send_os_desktop_notification",
    "send_test_notification",
]
