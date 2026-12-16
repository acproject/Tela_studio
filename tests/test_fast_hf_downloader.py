import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from studio import fast_hf_downloader as fastdl


class _RangeFixtureServer:
    """Local multi-threaded HTTP Range server with optional redirect, stall, and error injection."""

    def __init__(
        self,
        payload: bytes,
        *,
        etag: str = "etag-v1",
        support_range: bool = True,
        stall_chunk_zero_once: bool = False,
        fail_after_probe: bool = False,
    ):
        self.payload = payload
        self.etag = etag
        self.support_range = support_range
        self.stall_chunk_zero_once = stall_chunk_zero_once
        self.fail_after_probe = fail_after_probe
        self.range_requests: list[str] = []
        self.auth_headers: list[str | None] = []
        self._lock = threading.Lock()
        self._stalled_once = False

        parent = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_GET(self):
                rng = self.headers.get("Range")
                auth = self.headers.get("Authorization")
                with parent._lock:
                    parent.range_requests.append(rng or "")
                    parent.auth_headers.append(auth)

                if not parent.support_range:
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(parent.payload)))
                    self.send_header("ETag", f'"{parent.etag}"')
                    self.end_headers()
                    self.wfile.write(parent.payload)
                    return

                if not rng or not rng.startswith("bytes="):
                    self.send_response(400)
                    self.end_headers()
                    return

                start_s, end_s = rng[len("bytes="):].split("-", 1)
                start = int(start_s)
                end = int(end_s) if end_s else len(parent.payload) - 1
                is_probe = (start == 0 and end == 0)

                if parent.fail_after_probe and not is_probe:
                    self.send_response(503)
                    self.end_headers()
                    return

                if parent.stall_chunk_zero_once and not is_probe and start == 0:
                    should_stall = False
                    with parent._lock:
                        if not parent._stalled_once:
                            parent._stalled_once = True
                            should_stall = True
                    if should_stall:
                        self.send_response(206)
                        self.send_header("Content-Range", f"bytes {start}-{end}/{len(parent.payload)}")
                        self.send_header("Content-Length", str(end - start + 1))
                        self.send_header("ETag", f'"{parent.etag}"')
                        self.end_headers()
                        try:
                            time.sleep(5.0)
                        except Exception:
                            pass
                        return

                data = parent.payload[start : end + 1]
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(parent.payload)}")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("ETag", f'"{parent.etag}"')
                self.end_headers()
                try:
                    self.wfile.write(data)
                except OSError:
                    pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def endpoint(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)


class FastHfDownloaderTests(unittest.TestCase):
    def test_choose_chunk_size_adaptive_bounds(self):
        mib = 1024 * 1024
        # <= 512 MiB clamps to 16 MiB
        self.assertEqual(fastdl._choose_chunk_size(128 * mib, 8), 16 * mib)
        self.assertEqual(fastdl._choose_chunk_size(512 * mib, 8), 16 * mib)
        # Medium files scale smoothly up to 128 MiB
        self.assertEqual(fastdl._choose_chunk_size(605_254_808, 8), 19 * mib)
        self.assertEqual(fastdl._choose_chunk_size(2 * 1024 * mib, 8), 64 * mib)
        self.assertEqual(fastdl._choose_chunk_size(3 * 1024 * mib, 8), 96 * mib)
        # Large files (>= 4 GiB at 8 conns) cap at 128 MiB
        self.assertEqual(fastdl._choose_chunk_size(6740 * 1000 * 1000, 8), 128 * mib)
        self.assertEqual(fastdl._choose_chunk_size(21 * 1024 * mib, 8), 128 * mib)
        # Explicit override takes precedence
        self.assertEqual(fastdl._choose_chunk_size(21 * 1024 * mib, 8, chunk_mb_override=256), 256 * mib)

    def test_parallel_range_download_exact_bytes_on_windows_and_posix(self):
        payload = os.urandom(4 * 1024 * 1024 + 12345)  # ~4 MiB + tail
        expected_sha = hashlib.sha256(payload).hexdigest()
        logs: list[str] = []

        with _RangeFixtureServer(payload, etag="abc123") as srv, tempfile.TemporaryDirectory() as tmp:
            out = fastdl.download_hf_file(
                "org/repo",
                "vae/test_model.safetensors",
                tmp,
                endpoint=srv.endpoint,
                token="hf_secret_tok",
                conns=4,
                chunk_mb_override=1,
                min_range_bytes=1024 * 1024,
                log=logs.append,
            )
            out_p = Path(out)
            self.assertTrue(out_p.is_file())
            self.assertEqual(hashlib.sha256(out_p.read_bytes()).hexdigest(), expected_sha)
            # Sidecars cleaned up after atomic replace
            self.assertFalse(Path(str(out_p) + ".fastdl.part").exists())
            self.assertFalse(Path(str(out_p) + ".fastdl.chunks").exists())
            # 1 probe + 5 chunks (4 MiB + 12345 bytes at 1 MiB chunk)
            self.assertEqual(len(srv.range_requests), 6)
            self.assertTrue(all(a == "Bearer hf_secret_tok" for a in srv.auth_headers))
            self.assertTrue(any("[FastDL] 启动 4 并发 Range 分片下载" in m for m in logs))
            self.assertTrue(any("100.0% 分片下载完成" in m for m in logs))

    def test_cross_host_redirect_strips_authorization_header(self):
        payload = os.urandom(2 * 1024 * 1024)
        expected_sha = hashlib.sha256(payload).hexdigest()

        with _RangeFixtureServer(payload, etag="cdn-v1") as cdn_srv:
            redirect_auths: list[str | None] = []

            class RedirectHandler(BaseHTTPRequestHandler):
                def log_message(self, format, *args):
                    return

                def do_GET(self):
                    redirect_auths.append(self.headers.get("Authorization"))
                    self.send_response(302)
                    # Different netloc (localhost vs 127.0.0.1) triggers cross-host strip
                    self.send_header("Location", f"http://localhost:{cdn_srv.port}{self.path}")
                    self.end_headers()

            hub_srv = ThreadingHTTPServer(("127.0.0.1", 0), RedirectHandler)
            hub_port = hub_srv.server_address[1]
            hub_thread = threading.Thread(target=hub_srv.serve_forever, daemon=True)
            hub_thread.start()
            try:
                with tempfile.TemporaryDirectory() as tmp:
                    out = fastdl.download_hf_file(
                        "org/repo",
                        "model.safetensors",
                        tmp,
                        endpoint=f"http://127.0.0.1:{hub_port}",
                        token="hf_top_secret",
                        conns=2,
                        chunk_mb_override=1,
                        min_range_bytes=512 * 1024,
                        log=lambda _: None,
                    )
                    self.assertEqual(hashlib.sha256(Path(out).read_bytes()).hexdigest(), expected_sha)
                    self.assertTrue(all(a == "Bearer hf_top_secret" for a in redirect_auths))
                    self.assertTrue(all(a is None for a in cdn_srv.auth_headers))
            finally:
                hub_srv.shutdown()
                hub_srv.server_close()
                hub_thread.join(2)

    def test_resume_bitmap_skips_completed_chunks_and_invalidates_on_etag_change(self):
        payload = os.urandom(3 * 1024 * 1024)
        chunk_size = 1024 * 1024

        with _RangeFixtureServer(payload, etag="etag-same") as srv, tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "m.safetensors"
            part_path = Path(str(out_path) + ".fastdl.part")
            bitmap_path = Path(str(out_path) + ".fastdl.chunks")
            # Pre-write chunk 0 & chunk 1 accurately and mark them done
            buf = bytearray(len(payload))
            buf[: 2 * chunk_size] = payload[: 2 * chunk_size]
            part_path.write_bytes(buf)
            bitmap_path.write_text(f"META\t{len(payload)}\t{chunk_size}\tetag-same\n0\n1\n", encoding="utf-8")

            out = fastdl.download_hf_file(
                "org/repo",
                "m.safetensors",
                tmp,
                endpoint=srv.endpoint,
                conns=3,
                chunk_mb_override=1,
                min_range_bytes=512 * 1024,
                log=lambda _: None,
            )
            self.assertEqual(Path(out).read_bytes(), payload)
            # Only 1 probe + 1 remaining chunk (chunk 2) requested!
            self.assertEqual(len(srv.range_requests), 2)
            self.assertEqual(srv.range_requests[1], f"bytes={2 * chunk_size}-{len(payload) - 1}")

        # ETag changed -> stale bitmap must be discarded and all 3 chunks downloaded
        with _RangeFixtureServer(payload, etag="etag-new") as srv2, tempfile.TemporaryDirectory() as tmp2:
            out_path2 = Path(tmp2) / "m.safetensors"
            part_path2 = Path(str(out_path2) + ".fastdl.part")
            bitmap_path2 = Path(str(out_path2) + ".fastdl.chunks")
            part_path2.write_bytes(b"\x00" * len(payload))
            bitmap_path2.write_text(f"META\t{len(payload)}\t{chunk_size}\tetag-old\n0\n1\n", encoding="utf-8")

            out2 = fastdl.download_hf_file(
                "org/repo",
                "m.safetensors",
                tmp2,
                endpoint=srv2.endpoint,
                conns=3,
                chunk_mb_override=1,
                min_range_bytes=512 * 1024,
                log=lambda _: None,
            )
            self.assertEqual(Path(out2).read_bytes(), payload)
            # 1 probe + all 3 chunks
            self.assertEqual(len(srv2.range_requests), 4)

    def test_stall_watchdog_restarts_and_completes_from_resume_bitmap(self):
        payload = os.urandom(2 * 1024 * 1024)
        logs: list[str] = []

        with _RangeFixtureServer(payload, etag="stall-v1", stall_chunk_zero_once=True) as srv, tempfile.TemporaryDirectory() as tmp:
            out = fastdl.download_hf_file(
                "org/repo",
                "stalled.safetensors",
                tmp,
                endpoint=srv.endpoint,
                conns=2,
                chunk_mb_override=1,
                min_range_bytes=512 * 1024,
                stall_s=0.6,
                max_restarts=1,
                socket_timeout=5.0,
                log=logs.append,
            )
            self.assertEqual(Path(out).read_bytes(), payload)
            self.assertTrue(any("重启分片续传" in m for m in logs))

    def test_same_source_fallback_to_single_thread_hf_hub_with_clear_logs(self):
        payload = b"small-or-fallback-payload" * 100
        seen_calls: list[dict] = []

        def fake_hf_hub_download(**kwargs):
            seen_calls.append({"kwargs": kwargs, "endpoint": os.environ.get("HF_ENDPOINT"), "xet": os.environ.get("HF_HUB_DISABLE_XET")})
            dst = Path(kwargs["local_dir"]) / kwargs["filename"]
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(payload)
            return str(dst)

        # Case 1: Server does not support 206 Range
        with _RangeFixtureServer(payload, support_range=False) as srv, tempfile.TemporaryDirectory() as tmp:
            logs1: list[str] = []
            with patch("huggingface_hub.hf_hub_download", side_effect=fake_hf_hub_download):
                out1 = fastdl.download_hf_file(
                    "org/repo",
                    "no_range.safetensors",
                    tmp,
                    endpoint=srv.endpoint,
                    conns=4,
                    min_range_bytes=10,
                    log=logs1.append,
                )
            self.assertEqual(Path(out1).read_bytes(), payload)
            self.assertEqual(seen_calls[-1]["endpoint"], srv.endpoint)
            self.assertEqual(seen_calls[-1]["xet"], "1")
            self.assertTrue(any("同源回退至单线程 hf_hub_download" in m and srv.endpoint in m for m in logs1))

        # Case 2: Small file (< min_range_bytes) directly uses same-endpoint hf_hub_download
        with _RangeFixtureServer(payload, support_range=True) as srv2, tempfile.TemporaryDirectory() as tmp2:
            logs2: list[str] = []
            with patch("huggingface_hub.hf_hub_download", side_effect=fake_hf_hub_download):
                out2 = fastdl.download_hf_file(
                    "org/repo",
                    "small.safetensors",
                    tmp2,
                    endpoint=srv2.endpoint,
                    conns=8,
                    min_range_bytes=32 * 1024 * 1024,
                    log=logs2.append,
                )
            self.assertEqual(Path(out2).read_bytes(), payload)
            self.assertEqual(seen_calls[-1]["endpoint"], srv2.endpoint)
            self.assertTrue(any("文件较小" in m and "同源回退至单线程 hf_hub_download" in m for m in logs2))

        # Case 3: Persistent 503 during range chunks falls back to same-endpoint hf_hub_download & cleans .part
        big_payload = os.urandom(2 * 1024 * 1024)
        with _RangeFixtureServer(big_payload, support_range=True, fail_after_probe=True) as srv3, tempfile.TemporaryDirectory() as tmp3:
            logs3: list[str] = []
            with patch("huggingface_hub.hf_hub_download", side_effect=fake_hf_hub_download), \
                 patch.object(fastdl, "_wait_backoff", return_value=False):
                out3 = fastdl.download_hf_file(
                    "org/repo",
                    "err503.safetensors",
                    tmp3,
                    endpoint=srv3.endpoint,
                    conns=2,
                    chunk_mb_override=1,
                    min_range_bytes=512 * 1024,
                    log=logs3.append,
                )
            self.assertTrue(Path(out3).is_file())
            self.assertEqual(seen_calls[-1]["endpoint"], srv3.endpoint)
            self.assertFalse(Path(str(out3) + ".fastdl.part").exists())
            self.assertFalse(Path(str(out3) + ".fastdl.chunks").exists())
            self.assertTrue(any("多线程 Range 分片未完成" in m and "同源回退至单线程 hf_hub_download" in m for m in logs3))

    def test_modelscope_provider_parallel_and_same_source_sdk_fallback(self):
        payload = os.urandom(2 * 1024 * 1024)
        expected_sha = hashlib.sha256(payload).hexdigest()

        # 1. Parallel Range download with revision='master'
        with _RangeFixtureServer(payload, etag="ms-v1") as srv, tempfile.TemporaryDirectory() as tmp:
            logs: list[str] = []
            out = fastdl.download_modelscope_file(
                "Comfy-Org/MiniMax-H3",
                "vae/audio.safetensors",
                tmp,
                endpoint=srv.endpoint,
                conns=4,
                chunk_mb_override=1,
                min_range_bytes=512 * 1024,
                log=logs.append,
            )
            self.assertEqual(hashlib.sha256(Path(out).read_bytes()).hexdigest(), expected_sha)
            self.assertTrue(any("[FastDL] 启动 2 并发 Range 分片下载" in m for m in logs))

        # 2. When ModelScope Range is unavailable, falls back strictly to ModelScope SDK (never hf_hub_download)
        ms_calls: list[dict] = []

        def fake_ms_download(**kwargs):
            ms_calls.append(kwargs)
            dst = Path(kwargs["local_dir"]) / kwargs["file_path"]
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(payload)
            return str(dst)

        with _RangeFixtureServer(payload, support_range=False) as srv2, tempfile.TemporaryDirectory() as tmp2:
            logs2: list[str] = []
            with patch("modelscope.hub.file_download.model_file_download", side_effect=fake_ms_download), \
                 patch("huggingface_hub.hf_hub_download", side_effect=AssertionError("must not call HF fallback")):
                out2 = fastdl.download_modelscope_file(
                    "Comfy-Org/MiniMax-H3",
                    "vae/audio.safetensors",
                    tmp2,
                    endpoint=srv2.endpoint,
                    conns=4,
                    min_range_bytes=10,
                    log=logs2.append,
                )
            self.assertEqual(Path(out2).read_bytes(), payload)
            self.assertEqual(len(ms_calls), 1)
            self.assertEqual(ms_calls[0]["model_id"], "Comfy-Org/MiniMax-H3")
            self.assertEqual(ms_calls[0]["file_path"], "vae/audio.safetensors")
            self.assertTrue(any("同源回退至单线程 ModelScope SDK" in m for m in logs2))


if __name__ == "__main__":
    unittest.main()
