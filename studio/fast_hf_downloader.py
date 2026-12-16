# -*- coding: utf-8 -*-
"""Cross-platform multi-connection HTTP Range downloader for HuggingFace endpoints.

Designed for Tela Studio (Windows / Linux / macOS) using Python stdlib only:
- Probes remote file size & ETag via a 1-byte Range request (`bytes=0-0`)
- Each worker fetches its chunk via the original `/resolve/main/...` URL so every
  connection gets an independent CDN redirect (avoiding single-signed-URL throttling)
- Strips `Authorization` on cross-host redirects to protect `HF_TOKEN`
- Writes concurrently to `<out>.fastdl.part` using per-worker file handles (Windows-safe)
- Persists completed chunk indices + ETag metadata in `<out>.fastdl.chunks` for resume
- Built-in stall watchdog restarts stuck transfers from the resume bitmap
- Automatically falls back to same-endpoint single-thread `hf_hub_download` with clear logs
"""

from __future__ import annotations

import math
import os
from pathlib import Path
import queue
import sys
import threading
import time
import traceback
from typing import Any, Callable
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_CONNS = 8
DEFAULT_HF_ENDPOINT = "https://huggingface.co"
DEFAULT_MODELSCOPE_ENDPOINT = "https://modelscope.cn/models"
DEFAULT_MIN_RANGE_BYTES = 32 * 1024 * 1024  # 32 MiB
DEFAULT_MIN_CHUNK_BYTES = 16 * 1024 * 1024  # 16 MiB
DEFAULT_MAX_CHUNK_BYTES = 128 * 1024 * 1024  # 128 MiB
DEFAULT_STALL_SECONDS = 30.0
DEFAULT_MAX_RESTARTS = 2
WRITE_FLUSH_BYTES = 8 * 1024 * 1024  # 8 MiB write buffer
READ_BLOCK_BYTES = 1 * 1024 * 1024  # 1 MiB socket read block
USER_AGENT = "tela-studio-fastdl/1.0"


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    """Follows HF -> CDN redirects while stripping Authorization on cross-host hops."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_req is not None:
            old_host = urllib.parse.urlparse(req.full_url).netloc.lower()
            new_host = urllib.parse.urlparse(newurl).netloc.lower()
            if new_host != old_host:
                new_req.headers = {
                    k: v for k, v in new_req.headers.items() if k.lower() != "authorization"
                }
                if hasattr(new_req, "unredirected_hdrs"):
                    new_req.unredirected_hdrs = {
                        k: v for k, v in new_req.unredirected_hdrs.items() if k.lower() != "authorization"
                    }
        return new_req


class _StalledTransferError(RuntimeError):
    """Raised internally when the stall watchdog aborts a zero-progress transfer."""


def _safe_int_env(name: str, default: int, minimum: int = 0) -> int:
    raw = str(os.environ.get(name, "") or "").strip()
    if not raw:
        return default
    try:
        return max(minimum, int(raw))
    except ValueError:
        return default


def _safe_float_env(name: str, default: float, minimum: float = 1.0) -> float:
    raw = str(os.environ.get(name, "") or "").strip()
    if not raw:
        return default
    try:
        return max(minimum, float(raw))
    except ValueError:
        return default


def _choose_chunk_size(total: int, conns: int, chunk_mb_override: int = 0) -> int:
    """Computes an adaptive chunk size so medium files saturate all workers while large files keep fine resume."""
    if chunk_mb_override > 0:
        return max(1, chunk_mb_override) * 1024 * 1024
    target_chunks = max(1, conns * 4)
    raw_bytes = int(math.ceil(total / float(target_chunks)))
    # Align up to 1 MiB boundary, then clamp to [16 MiB, 128 MiB]
    mib = 1024 * 1024
    aligned = int(math.ceil(raw_bytes / float(mib))) * mib
    return max(DEFAULT_MIN_CHUNK_BYTES, min(DEFAULT_MAX_CHUNK_BYTES, aligned))


def _sanitize_meta_token(val: str) -> str:
    return (val or "").replace("\t", " ").replace("\r", "").replace("\n", "").strip()


def _build_resolve_url(endpoint: str, repo_id: str, filename: str, revision: str = "main") -> str:
    base = (endpoint or "https://huggingface.co").rstrip("/")
    quoted_file = urllib.parse.quote(filename.lstrip("/"), safe="/")
    quoted_rev = urllib.parse.quote((revision or "main").strip(), safe="")
    return f"{base}/{repo_id}/resolve/{quoted_rev}/{quoted_file}"


def _probe_remote(url: str, token: str = "", timeout: float = 45.0) -> tuple[int, str]:
    """Probes total object byte length and ETag with a 1-byte Range request."""
    hdrs = {
        "User-Agent": USER_AGENT,
        "Range": "bytes=0-0",
        "Accept-Encoding": "identity",
    }
    if token:
        hdrs["Authorization"] = f"Bearer {token}"
    opener = urllib.request.build_opener(_SafeRedirect)
    req = urllib.request.Request(url, headers=hdrs)
    with opener.open(req, timeout=timeout) as resp:
        status = getattr(resp, "status", None) or resp.getcode()
        cr = resp.headers.get("Content-Range") or ""
        etag = (resp.headers.get("ETag") or resp.headers.get("x-linked-etag") or "").strip().strip('"')
        if status != 206 or "/" not in cr:
            raise RuntimeError(f"服务端不支持 Range 分片 (HTTP {status})")
        total_str = cr.rsplit("/", 1)[1].strip()
        if not total_str.isdigit():
            raise RuntimeError(f"无效的 Content-Range 头：{cr}")
        total = int(total_str)
        if total <= 0:
            raise RuntimeError(f"无效的远端文件大小：{total}")
        return total, _sanitize_meta_token(etag)


def _load_or_init_resume_state(
    part_path: Path,
    bitmap_path: Path,
    total: int,
    chunk_size: int,
    etag: str,
    nchunks: int,
) -> set[int]:
    """Loads valid completed chunk indices if part file and ETag/size metadata match; otherwise resets."""
    expected_header = f"META\t{total}\t{chunk_size}\t{etag}"
    done: set[int] = set()
    can_resume = False

    if bitmap_path.is_file() and part_path.is_file():
        try:
            if part_path.stat().st_size == total:
                lines = bitmap_path.read_text(encoding="utf-8", errors="ignore").splitlines()
                if lines and lines[0].strip() == expected_header:
                    for ln in lines[1:]:
                        s = ln.strip()
                        if s.isdigit():
                            idx = int(s)
                            if 0 <= idx < nchunks:
                                done.add(idx)
                    can_resume = True
        except OSError:
            can_resume = False

    part_path.parent.mkdir(parents=True, exist_ok=True)
    if not can_resume:
        done.clear()
        with part_path.open("wb") as pf:
            pf.truncate(total)
        bitmap_path.write_text(expected_header + "\n", encoding="utf-8")
    return done


def _close_response_quietly(resp: Any) -> None:
    try:
        resp.close()
    except Exception:
        pass
    fp = getattr(resp, "fp", None)
    if fp is not None:
        raw = getattr(fp, "raw", None)
        for obj in (raw, fp):
            if obj is not None:
                try:
                    obj.close()
                except Exception:
                    pass


def _wait_backoff(stop_event: threading.Event, seconds: float) -> bool:
    return stop_event.wait(seconds)


def _fetch_range_once(
    url: str,
    total: int,
    etag: str,
    part_path: Path,
    bitmap_path: Path,
    *,
    conns: int,
    chunk_size: int,
    token: str,
    stall_s: float,
    socket_timeout: float,
    log: Callable[[str], None],
) -> tuple[int, float]:
    """Runs one parallel Range download pass. Raises `_StalledTransferError` or `RuntimeError` on failure."""
    nchunks = max(1, int(math.ceil(total / float(chunk_size))))
    bounds = [(i * chunk_size, min(total, (i + 1) * chunk_size) - 1) for i in range(nchunks)]
    done = _load_or_init_resume_state(part_path, bitmap_path, total, chunk_size, etag, nchunks)

    already_bytes = sum(bounds[i][1] - bounds[i][0] + 1 for i in done)
    state = {"done": already_bytes, "inflight": 0}
    lock = threading.Lock()
    stop_event = threading.Event()
    stalled_event = threading.Event()

    active_resps: set[Any] = set()
    resp_lock = threading.Lock()

    work_q: queue.Queue[tuple[int, tuple[int, int]]] = queue.Queue()
    for i, b in enumerate(bounds):
        if i not in done:
            work_q.put((i, b))

    if work_q.empty():
        return already_bytes, 0.0

    errors: list[str] = []
    t0 = time.monotonic()

    def worker() -> None:
        with part_path.open("r+b") as wf:
            while not stop_event.is_set():
                try:
                    chunk_idx, (start_b, end_b) = work_q.get_nowait()
                except queue.Empty:
                    return

                need = end_b - start_b + 1
                have = 0
                for attempt in range(1, 6):
                    if stop_event.is_set():
                        break
                    resp_obj = None
                    try:
                        hdrs = {
                            "User-Agent": USER_AGENT,
                            "Accept-Encoding": "identity",
                            "Range": f"bytes={start_b + have}-{end_b}",
                        }
                        if token:
                            hdrs["Authorization"] = f"Bearer {token}"
                        opener = urllib.request.build_opener(_SafeRedirect)
                        req = urllib.request.Request(url, headers=hdrs)
                        resp_obj = opener.open(req, timeout=socket_timeout)
                        with resp_lock:
                            active_resps.add(resp_obj)
                        status = getattr(resp_obj, "status", None) or resp_obj.getcode()
                        if status != 206:
                            raise RuntimeError(f"HTTP {status}")
                        buf = bytearray()
                        while not stop_event.is_set():
                            blk = resp_obj.read(READ_BLOCK_BYTES)
                            if not blk:
                                break
                            buf.extend(blk)
                            if len(buf) >= WRITE_FLUSH_BYTES:
                                if have + len(buf) > need:
                                    raise RuntimeError(f"分片 {chunk_idx} 字节溢出")
                                wf.seek(start_b + have)
                                wf.write(buf)
                                have += len(buf)
                                with lock:
                                    state["inflight"] += len(buf)
                                buf.clear()
                        if buf and not stop_event.is_set():
                            if have + len(buf) > need:
                                raise RuntimeError(f"分片 {chunk_idx} 字节溢出")
                            wf.seek(start_b + have)
                            wf.write(buf)
                            have += len(buf)
                            with lock:
                                state["inflight"] += len(buf)
                        wf.flush()
                        if have >= need:
                            break
                    except urllib.error.HTTPError as he:
                        if he.code in (401, 403, 404):
                            with lock:
                                errors.append(f"HTTP {he.code}")
                            stop_event.set()
                            break
                        if attempt >= 5 or stop_event.is_set():
                            with lock:
                                errors.append(f"分片 {chunk_idx}: HTTP {he.code}")
                            break
                        backoff = min(20.0, (3.0 if he.code == 429 else 1.5) * attempt)
                        _wait_backoff(stop_event, backoff)
                    except Exception as exc:
                        if attempt >= 5 or stop_event.is_set():
                            if not stop_event.is_set():
                                with lock:
                                    errors.append(f"分片 {chunk_idx}: {exc}")
                            break
                        _wait_backoff(stop_event, min(15.0, 1.5 * attempt))
                    finally:
                        if resp_obj is not None:
                            with resp_lock:
                                active_resps.discard(resp_obj)
                            _close_response_quietly(resp_obj)

                with lock:
                    if have == need:
                        state["inflight"] -= need
                        state["done"] += need
                        with bitmap_path.open("a", encoding="utf-8") as bf:
                            bf.write(f"{chunk_idx}\n")
                    else:
                        state["inflight"] -= have
                        if not stop_event.is_set() and not any(
                            e.startswith(f"分片 {chunk_idx}:") for e in errors
                        ):
                            errors.append(f"分片 {chunk_idx}: 不完整 ({have}/{need})")

    nworkers = min(conns, work_q.qsize())
    threads = [threading.Thread(target=worker, daemon=True) for _ in range(nworkers)]
    for t in threads:
        t.start()

    def monitor() -> None:
        last_bytes = already_bytes
        last_progress_t = time.monotonic()
        last_log_t = last_progress_t
        poll_interval = min(1.0, max(0.05, stall_s / 6.0))
        while any(t.is_alive() for t in threads) and not stop_event.is_set():
            stop_event.wait(poll_interval)
            if stop_event.is_set():
                break
            now = time.monotonic()
            with lock:
                cur = state["done"] + state["inflight"]
            if cur > last_bytes:
                last_bytes = cur
                last_progress_t = now
            elif now - last_progress_t >= stall_s:
                stalled_event.set()
                stop_event.set()
                with resp_lock:
                    to_close = list(active_resps)
                for r in to_close:
                    _close_response_quietly(r)
                return

            if now - last_log_t >= 2.0:
                last_log_t = now
                dt = max(0.1, now - t0)
                spd = (cur - already_bytes) / dt / (1024 * 1024)
                pct = cur * 100.0 / total if total else 100.0
                log(
                    f"  [FastDL] {pct:5.1f}% ({cur / (1024**3):.2f} / {total / (1024**3):.2f} GB) | {spd:.1f} MB/s"
                )

    mon = threading.Thread(target=monitor, daemon=True)
    mon.start()
    for t in threads:
        t.join()
    stop_event.set()
    mon.join(2.0)

    dt = max(0.001, time.monotonic() - t0)
    if stalled_event.is_set():
        raise _StalledTransferError(f"连续 {int(round(stall_s))}s 无字节进度")
    if errors:
        raise RuntimeError("; ".join(errors[:3]))
    if not part_path.is_file() or part_path.stat().st_size != total:
        raise RuntimeError("分片合并后文件体积校验不一致")
    return already_bytes, dt


def _cleanup_fastdl_sidecars(part_path: Path, bitmap_path: Path) -> None:
    for p in (bitmap_path, part_path):
        try:
            if p.exists():
                p.unlink()
        except OSError:
            pass


def _fallback_hf_hub_download(
    repo_id: str,
    filename: str,
    local_dir: str,
    *,
    endpoint: str,
    token: str,
    reason: str,
    log: Callable[[str], None],
) -> str:
    os.environ["HF_HUB_DISABLE_XET"] = "1"
    os.environ["HF_ENDPOINT"] = endpoint
    log(f"  [FastDL] {reason}，同源回退至单线程 hf_hub_download ({endpoint}) ...")
    from huggingface_hub import hf_hub_download

    p = hf_hub_download(
        repo_id=repo_id,
        filename=filename,
        local_dir=local_dir,
        token=token or None,
    )
    return str(p)


def _fallback_modelscope_download(
    repo_id: str,
    filename: str,
    local_dir: str,
    *,
    reason: str,
    log: Callable[[str], None],
) -> str:
    log(f"  [FastDL] {reason}，同源回退至单线程 ModelScope SDK ...")
    from modelscope.hub.file_download import model_file_download

    p = model_file_download(
        model_id=repo_id,
        file_path=filename,
        local_dir=local_dir,
    )
    return str(p)


def download_model_file(
    provider: str,
    repo_id: str,
    filename: str,
    local_dir: str | Path,
    *,
    endpoint: str | None = None,
    token: str | None = None,
    revision: str | None = None,
    conns: int | None = None,
    chunk_mb_override: int | None = None,
    min_range_bytes: int = DEFAULT_MIN_RANGE_BYTES,
    stall_s: float | None = None,
    max_restarts: int | None = None,
    socket_timeout: float = 45.0,
    log: Callable[[str], None] | None = None,
) -> str:
    """Downloads a single model file (HF or ModelScope) using parallel Range chunks with same-source SDK fallback."""
    prov = "modelscope" if str(provider or "").strip().lower() == "modelscope" else "hf"
    logger = log or (lambda msg: print(msg, flush=True))

    if prov == "modelscope":
        ep = (
            endpoint
            if endpoint is not None
            else (os.environ.get("MODELSCOPE_ENDPOINT") or DEFAULT_MODELSCOPE_ENDPOINT)
        ).rstrip("/")
        tok = (token if token is not None else (os.environ.get("MODELSCOPE_API_TOKEN") or "")).strip()
        rev = (revision or "master").strip()
    else:
        ep = (
            endpoint
            if endpoint is not None
            else (os.environ.get("HF_ENDPOINT") or DEFAULT_HF_ENDPOINT)
        ).rstrip("/")
        tok = (token if token is not None else (os.environ.get("HF_TOKEN") or "")).strip()
        rev = (revision or "main").strip()

    def _run_fallback(reason: str) -> str:
        if prov == "modelscope":
            return _fallback_modelscope_download(
                repo_id,
                filename,
                str(local_root),
                reason=reason,
                log=logger,
            )
        return _fallback_hf_hub_download(
            repo_id,
            filename,
            str(local_root),
            endpoint=ep,
            token=tok,
            reason=reason,
            log=logger,
        )

    n_conns = conns if conns is not None else _safe_int_env("TELA_DL_CONNS", DEFAULT_CONNS, minimum=1)
    chunk_ov = (
        chunk_mb_override
        if chunk_mb_override is not None
        else _safe_int_env("TELA_DL_CHUNK_MB", 0, minimum=0)
    )
    stall_sec = stall_s if stall_s is not None else _safe_float_env("TELA_DL_STALL_S", DEFAULT_STALL_SECONDS, minimum=1.0)
    restarts = max_restarts if max_restarts is not None else _safe_int_env("TELA_DL_MAX_RESTARTS", DEFAULT_MAX_RESTARTS, minimum=0)

    local_root = Path(local_dir)
    out_path = local_root / filename
    part_path = Path(str(out_path) + ".fastdl.part")
    bitmap_path = Path(str(out_path) + ".fastdl.chunks")

    if n_conns <= 1:
        return _run_fallback("当前并发数设为 1（已关闭多线程分片）")

    url = _build_resolve_url(ep, repo_id, filename, revision=rev)
    try:
        total, etag = _probe_remote(url, token=tok, timeout=socket_timeout)
    except Exception as exc:
        return _run_fallback(f"多线程 Range 探测失败（{exc}）")

    if total < min_range_bytes:
        return _run_fallback(
            f"文件较小 ({total / (1024 * 1024):.1f} MB < {min_range_bytes / (1024 * 1024):.0f} MB)"
        )

    chunk_size = _choose_chunk_size(total, n_conns, chunk_mb_override=chunk_ov)
    nchunks = max(1, int(math.ceil(total / float(chunk_size))))
    eff_workers = min(n_conns, nchunks)
    logger(
        f"  [FastDL] 启动 {eff_workers} 并发 Range 分片下载 "
        f"({total / (1024**3):.2f} GB, 单片 {chunk_size // (1024 * 1024)} MB, 共 {nchunks} 片) ..."
    )

    overall_t0 = time.monotonic()
    last_err: Exception | None = None
    first_already: int | None = None

    for round_idx in range(restarts + 1):
        try:
            already_bytes, _ = _fetch_range_once(
                url,
                total,
                etag,
                part_path,
                bitmap_path,
                conns=n_conns,
                chunk_size=chunk_size,
                token=tok,
                stall_s=stall_sec,
                socket_timeout=socket_timeout,
                log=logger,
            )
            if first_already is None:
                first_already = already_bytes
            out_path.parent.mkdir(parents=True, exist_ok=True)
            os.replace(part_path, out_path)
            _cleanup_fastdl_sidecars(part_path, bitmap_path)
            dt = max(0.01, time.monotonic() - overall_t0)
            downloaded_bytes = max(0, total - (first_already or 0))
            spd = downloaded_bytes / dt / (1024 * 1024)
            logger(f"  [FastDL] 100.0% 分片下载完成，平均速度 {spd:.1f} MB/s（耗时 {dt:.1f}s）")
            return str(out_path)
        except _StalledTransferError as stall_exc:
            last_err = stall_exc
            if round_idx < restarts:
                logger(
                    f"  [FastDL] {stall_exc}，从断点位图重启分片续传（第 {round_idx + 1}/{restarts} 次）..."
                )
                continue
            break
        except Exception as exc:
            last_err = exc
            break

    fallback_path = _run_fallback(f"多线程 Range 分片未完成（原因：{last_err}）")
    _cleanup_fastdl_sidecars(part_path, bitmap_path)
    return fallback_path


def download_hf_file(
    repo_id: str,
    filename: str,
    local_dir: str | Path,
    *,
    endpoint: str | None = None,
    token: str | None = None,
    revision: str = "main",
    conns: int | None = None,
    chunk_mb_override: int | None = None,
    min_range_bytes: int = DEFAULT_MIN_RANGE_BYTES,
    stall_s: float | None = None,
    max_restarts: int | None = None,
    socket_timeout: float = 45.0,
    log: Callable[[str], None] | None = None,
) -> str:
    """Downloads a single HF file using parallel Range chunks, falling back to same-endpoint `hf_hub_download`."""
    return download_model_file(
        "hf",
        repo_id,
        filename,
        local_dir,
        endpoint=endpoint,
        token=token,
        revision=revision,
        conns=conns,
        chunk_mb_override=chunk_mb_override,
        min_range_bytes=min_range_bytes,
        stall_s=stall_s,
        max_restarts=max_restarts,
        socket_timeout=socket_timeout,
        log=log,
    )


def download_modelscope_file(
    repo_id: str,
    filename: str,
    local_dir: str | Path,
    *,
    endpoint: str | None = None,
    token: str | None = None,
    revision: str = "master",
    conns: int | None = None,
    chunk_mb_override: int | None = None,
    min_range_bytes: int = DEFAULT_MIN_RANGE_BYTES,
    stall_s: float | None = None,
    max_restarts: int | None = None,
    socket_timeout: float = 45.0,
    log: Callable[[str], None] | None = None,
) -> str:
    """Downloads a single ModelScope file using parallel Range chunks, falling back to ModelScope SDK."""
    return download_model_file(
        "modelscope",
        repo_id,
        filename,
        local_dir,
        endpoint=endpoint,
        token=token,
        revision=revision,
        conns=conns,
        chunk_mb_override=chunk_mb_override,
        min_range_bytes=min_range_bytes,
        stall_s=stall_s,
        max_restarts=max_restarts,
        socket_timeout=socket_timeout,
        log=log,
    )


def main(argv: list[str] | None = None) -> int:
    raw_args = list(sys.argv[1:] if argv is None else argv)
    provider = os.environ.get("TELA_DL_PROVIDER", "hf").strip().lower() or "hf"
    args: list[str] = []
    i = 0
    while i < len(raw_args):
        if raw_args[i] == "--provider" and i + 1 < len(raw_args):
            provider = raw_args[i + 1].strip().lower()
            i += 2
        else:
            args.append(raw_args[i])
            i += 1
    if len(args) < 3:
        print(
            "Usage: python -u fast_hf_downloader.py [--provider hf|modelscope] <repo_id> <filename> <local_dir>",
            file=sys.stderr,
        )
        return 2
    if provider != "modelscope":
        os.environ["HF_HUB_DISABLE_XET"] = "1"
    repo_id, filename, local_dir = args[0], args[1], args[2]
    try:
        out = download_model_file(provider, repo_id, filename, local_dir)
        marker = "MS_DOWNLOADED_PATH=" if provider == "modelscope" else "HF_DOWNLOADED_PATH="
        print(marker + str(out), flush=True)
        return 0
    except Exception:
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
