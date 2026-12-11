"""End-to-end integration tests for faultline chaos reverse proxy."""

from __future__ import annotations

import json
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from faultline.chaos import ChaosConfig, ChaosEngine
from faultline.proxy import create_proxy_server


class _MockUpstreamHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        return

    def do_GET(self):
        body = json.dumps({"id": "ch_123", "amount": 4900, "currency": "usd"}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class TestFaultlineProxy(unittest.TestCase):
    def setUp(self):
        self.upstream = ThreadingHTTPServer(("127.0.0.1", 0), _MockUpstreamHandler)
        self.up_port = self.upstream.server_address[1]
        threading.Thread(target=self.upstream.serve_forever, daemon=True).start()

        self.engine = ChaosEngine(ChaosConfig(), seed=42)
        self.proxy = create_proxy_server(f"http://127.0.0.1:{self.up_port}", self.engine, host="127.0.0.1", port=0)
        self.px_port = self.proxy.server_address[1]
        threading.Thread(target=self.proxy.serve_forever, daemon=True).start()

    def tearDown(self):
        self.proxy.shutdown()
        self.proxy.server_close()
        self.upstream.shutdown()
        self.upstream.server_close()

    def test_passthrough_rate_limit_and_schema_drift(self):
        # 1. Clean passthrough
        with urllib.request.urlopen(f"http://127.0.0.1:{self.px_port}/v1/charges") as resp:
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(data["amount"], 4900)

        # 2. Live control-plane toggle: 100% HTTP 429 with Retry-After
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.px_port}/_faultline/api/config",
            data=json.dumps({"rate_limit_prob": 1.0, "retry_after_sec": 7}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req) as resp:
            self.assertEqual(resp.status, 200)

        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(f"http://127.0.0.1:{self.px_port}/v1/charges")
        self.assertEqual(ctx.exception.code, 429)
        self.assertEqual(ctx.exception.headers.get("Retry-After"), "7")

        # 3. Switch to 100% JSON schema drift
        req2 = urllib.request.Request(
            f"http://127.0.0.1:{self.px_port}/_faultline/api/config",
            data=json.dumps({"rate_limit_prob": 0.0, "schema_drift_prob": 1.0}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        urllib.request.urlopen(req2).read()

        with urllib.request.urlopen(f"http://127.0.0.1:{self.px_port}/v1/charges") as resp:
            self.assertIn("schema_drift", resp.headers.get("X-Faultline-Injected", ""))
            mutated = json.loads(resp.read().decode("utf-8"))
            self.assertNotEqual(mutated, {"id": "ch_123", "amount": 4900, "currency": "usd"})


if __name__ == "__main__":
    unittest.main()
