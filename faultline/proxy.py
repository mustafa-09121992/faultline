"""Zero-dependency HTTP Chaos Reverse Proxy + in-band Control Plane."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .chaos import ChaosEngine

STATIC_HTML = Path(__file__).resolve().parent / "static" / "index.html"
HOP_BY_HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers", "transfer-encoding", "upgrade", "host"}


def create_proxy_server(
    upstream_url: str,
    engine: ChaosEngine,
    *,
    host: str = "127.0.0.1",
    port: int = 8080,
) -> ThreadingHTTPServer:
    upstream = upstream_url.rstrip("/")

    class FaultlineHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_json(self, payload: Any, status: int = 200, extra_headers: dict[str, str] | None = None) -> None:
            body = json.dumps(payload, indent=2).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            for k, v in (extra_headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _handle_control_plane(self, method: str) -> bool:
            parsed = urlparse(self.path)
            if not parsed.path.startswith("/_faultline"):
                return False

            if method == "GET" and parsed.path in ("/_faultline", "/_faultline/"):
                html = STATIC_HTML.read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
                return True

            if method == "GET" and parsed.path == "/_faultline/api/config":
                self._send_json({"upstream": upstream, "config": engine.get_config()})
                return True

            if method == "POST" and parsed.path == "/_faultline/api/config":
                length = int(self.headers.get("Content-Length", "0"))
                patch = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
                updated = engine.update_config(patch)
                self._send_json({"upstream": upstream, "config": updated})
                return True

            if method == "GET" and parsed.path == "/_faultline/api/events":
                self._send_json({"events": engine.list_events()})
                return True

            self._send_json({"error": "Not found"}, status=404)
            return True

        def _proxy_request(self, method: str) -> None:
            if self._handle_control_plane(method):
                return

            t0 = time.monotonic()
            delay_ms = engine.sample_latency_ms()
            if delay_ms > 0:
                time.sleep(delay_ms / 1000.0)

            fault, retry_after = engine.decide_pre_fault()
            if fault == "rate_limit_429":
                dur = int((time.monotonic() - t0) * 1000)
                engine.record_event(method=method, path=self.path, status=429, latency_ms=dur, fault="rate_limit_429")
                self._send_json(
                    {"error": "Too Many Requests", "injected_by": "faultline"},
                    status=429,
                    extra_headers={"Retry-After": str(retry_after), "X-Faultline-Injected": "rate_limit_429"},
                )
                return

            if fault == "upstream_503":
                dur = int((time.monotonic() - t0) * 1000)
                engine.record_event(method=method, path=self.path, status=503, latency_ms=dur, fault="upstream_503")
                self._send_json(
                    {"error": "Service Unavailable", "injected_by": "faultline"},
                    status=503,
                    extra_headers={"X-Faultline-Injected": "upstream_503"},
                )
                return

            length = int(self.headers.get("Content-Length", "0"))
            req_body = self.rfile.read(length) if length > 0 else None
            fwd_headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP_BY_HOP}
            target_url = f"{upstream}{self.path}"
            req = urllib.request.Request(target_url, data=req_body, headers=fwd_headers, method=method)

            try:
                with urllib.request.urlopen(req, timeout=20) as resp:
                    status = resp.status
                    resp_body = resp.read()
                    resp_headers = dict(resp.headers.items())
            except urllib.error.HTTPError as err:
                status = err.code
                resp_body = err.read()
                resp_headers = dict(err.headers.items())
            except urllib.error.URLError as err:
                dur = int((time.monotonic() - t0) * 1000)
                engine.record_event(method=method, path=self.path, status=502, latency_ms=dur, fault="upstream_unreachable")
                self._send_json({"error": f"Upstream unreachable: {err.reason}"}, status=502)
                return

            injected_fault = f"latency({delay_ms}ms)" if delay_ms > 0 else None

            if engine.should_drop_stream():
                dur = int((time.monotonic() - t0) * 1000)
                engine.record_event(method=method, path=self.path, status=status, latency_ms=dur, fault="mid_stream_drop")
                self.send_response(status)
                self.send_header("Content-Length", str(len(resp_body) + 1024))
                self.send_header("X-Faultline-Injected", "mid_stream_drop")
                self.end_headers()
                self.wfile.write(resp_body[: max(1, len(resp_body) // 3)])
                self.close_connection = True
                return

            ctype = resp_headers.get("Content-Type", "")
            if "json" in ctype.lower():
                resp_body, drift_desc = engine.maybe_apply_schema_drift(resp_body)
                if drift_desc:
                    injected_fault = f"schema_drift({drift_desc})"

            dur = int((time.monotonic() - t0) * 1000)
            engine.record_event(method=method, path=self.path, status=status, latency_ms=dur, fault=injected_fault)

            self.send_response(status)
            for k, v in resp_headers.items():
                if k.lower() not in HOP_BY_HOP and k.lower() != "content-length":
                    self.send_header(k, v)
            self.send_header("Content-Length", str(len(resp_body)))
            if injected_fault:
                self.send_header("X-Faultline-Injected", injected_fault)
            self.end_headers()
            self.wfile.write(resp_body)

        def do_GET(self) -> None:
            self._proxy_request("GET")

        def do_POST(self) -> None:
            self._proxy_request("POST")

        def do_PUT(self) -> None:
            self._proxy_request("PUT")

        def do_PATCH(self) -> None:
            self._proxy_request("PATCH")

        def do_DELETE(self) -> None:
            self._proxy_request("DELETE")

    return ThreadingHTTPServer((host, port), FaultlineHandler)
