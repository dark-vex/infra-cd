#!/usr/bin/env python3
"""Unit tests for files/reconcile_autoregistration.py."""

from __future__ import annotations

import http.server
import json
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from typing import Any, Dict, List

SCRIPT = Path(__file__).parent / "files" / "reconcile_autoregistration.py"
TEST_PSK = "0123456789abcdef" * 4
TEST_IDENTITY = "zbx-autoreg-0123456789abcdef-g1"


class FakeZabbixServer:
    def __init__(
        self,
        *,
        tls_accept: Any = "1",
        update_result: Any = True,
        redirect: bool = False,
        error_obj: Any = None,
        bad_envelope: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.tls_accept = tls_accept
        self.update_result = update_result
        self.redirect = redirect
        self.error_obj = error_obj
        self.bad_envelope = bad_envelope
        self.calls: List[Dict[str, Any]] = []
        server_ref = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length).decode("utf-8")
                req = json.loads(raw)
                server_ref.calls.append(req)
                if server_ref.redirect:
                    self.send_response(302)
                    self.send_header("Location", "http://127.0.0.1:9/evil")
                    self.end_headers()
                    return
                if server_ref.bad_envelope is not None:
                    resp = server_ref.bad_envelope
                elif server_ref.error_obj is not None:
                    resp = {"jsonrpc": "2.0", "id": req["id"], "error": server_ref.error_obj}
                elif req["method"] == "user.login":
                    resp = {"jsonrpc": "2.0", "id": req["id"], "result": "session-tok"}
                elif req["method"] == "user.logout":
                    resp = {"jsonrpc": "2.0", "id": req["id"], "result": True}
                elif req["method"] == "autoregistration.get":
                    resp = {"jsonrpc": "2.0", "id": req["id"], "result": {"tls_accept": server_ref.tls_accept}}
                elif req["method"] == "autoregistration.update":
                    server_ref.tls_accept = str(req["params"]["tls_accept"])
                    resp = {"jsonrpc": "2.0", "id": req["id"], "result": server_ref.update_result}
                else:
                    resp = {"jsonrpc": "2.0", "id": req["id"], "error": {"code": -32601, "message": "unknown"}}
                body = json.dumps(resp).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

        self.httpd = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}/api_jsonrpc.php"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self) -> "FakeZabbixServer":
        self.thread.start()
        return self

    def __exit__(self, *args: Any) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


def run_script(cfg: Dict[str, Any]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT)],
        input=json.dumps(cfg),
        text=True,
        capture_output=True,
        check=False,
    )


class ReconcileAutoregistrationTests(unittest.TestCase):
    def test_inspect_needs_update_without_psk(self) -> None:
        with FakeZabbixServer(tls_accept="1") as srv:
            res = run_script({"action": "inspect", "api_url": srv.url, "auth_token": "tok", "desired_tls_accept": 2, "validate_certs": False})
            self.assertEqual(res.returncode, 0, res.stdout)
            out = json.loads(res.stdout)
            self.assertEqual(out, {"changed": False, "current_tls_accept": 1, "desired_tls_accept": 2, "needs_update": True})
            self.assertEqual([c["method"] for c in srv.calls], ["autoregistration.get"])

    def test_inspect_noop_when_already_desired(self) -> None:
        with FakeZabbixServer(tls_accept="2") as srv:
            res = run_script({"action": "inspect", "api_url": srv.url, "auth_token": "tok", "desired_tls_accept": 2, "validate_certs": False})
            self.assertEqual(res.returncode, 0, res.stdout)
            out = json.loads(res.stdout)
            self.assertEqual(out, {"changed": False, "current_tls_accept": 2, "desired_tls_accept": 2, "needs_update": False})

    def test_reconcile_noop_does_not_call_update(self) -> None:
        with FakeZabbixServer(tls_accept="2") as srv:
            res = run_script({"action": "reconcile", "api_url": srv.url, "auth_token": "tok", "desired_tls_accept": 2, "validate_certs": False})
            self.assertEqual(res.returncode, 0, res.stdout)
            out = json.loads(res.stdout)
            self.assertEqual(out, {"changed": False, "previous_tls_accept": 2, "desired_tls_accept": 2, "applied": False})
            self.assertEqual([c["method"] for c in srv.calls], ["autoregistration.get"])

    def test_reconcile_check_mode_never_calls_update(self) -> None:
        with FakeZabbixServer(tls_accept="1") as srv:
            res = run_script(
                {
                    "action": "reconcile",
                    "api_url": srv.url,
                    "auth_token": "tok",
                    "desired_tls_accept": 2,
                    "check_mode": True,
                    "tls_psk_identity": TEST_IDENTITY,
                    "tls_psk": TEST_PSK,
                    "validate_certs": False,
                }
            )
            self.assertEqual(res.returncode, 0, res.stdout)
            out = json.loads(res.stdout)
            self.assertEqual(out, {"changed": True, "previous_tls_accept": 1, "desired_tls_accept": 2, "applied": False})
            self.assertEqual([c["method"] for c in srv.calls], ["autoregistration.get"])
            self.assertNotIn(TEST_PSK, res.stdout)
            self.assertNotIn(TEST_IDENTITY, res.stdout)

    def test_reconcile_live_1_to_2_with_psk(self) -> None:
        with FakeZabbixServer(tls_accept="1") as srv:
            res = run_script(
                {
                    "action": "reconcile",
                    "api_url": srv.url,
                    "auth_token": "tok",
                    "desired_tls_accept": 2,
                    "tls_psk_identity": TEST_IDENTITY,
                    "tls_psk": TEST_PSK,
                    "validate_certs": False,
                }
            )
            self.assertEqual(res.returncode, 0, res.stdout)
            out = json.loads(res.stdout)
            self.assertEqual(out, {"changed": True, "previous_tls_accept": 1, "desired_tls_accept": 2, "applied": True})
            self.assertEqual([c["method"] for c in srv.calls], ["autoregistration.get", "autoregistration.update"])
            self.assertEqual(
                srv.calls[1]["params"],
                {"tls_accept": 2, "tls_psk_identity": TEST_IDENTITY, "tls_psk": TEST_PSK},
            )
            self.assertNotIn(TEST_PSK, res.stdout)
            self.assertNotIn(TEST_IDENTITY, res.stdout)

    def test_reconcile_rollback_2_to_1_without_psk(self) -> None:
        with FakeZabbixServer(tls_accept="2") as srv:
            res = run_script({"action": "reconcile", "api_url": srv.url, "auth_token": "tok", "desired_tls_accept": 1, "validate_certs": False})
            self.assertEqual(res.returncode, 0, res.stdout)
            out = json.loads(res.stdout)
            self.assertEqual(out, {"changed": True, "previous_tls_accept": 2, "desired_tls_accept": 1, "applied": True})
            self.assertEqual(srv.calls[1]["params"], {"tls_accept": 1})

    def test_reconcile_force_rekey_on_2(self) -> None:
        with FakeZabbixServer(tls_accept="2") as srv:
            res = run_script(
                {
                    "action": "reconcile",
                    "api_url": srv.url,
                    "auth_token": "tok",
                    "desired_tls_accept": 2,
                    "force_rekey": True,
                    "tls_psk_identity": TEST_IDENTITY,
                    "tls_psk": TEST_PSK,
                    "validate_certs": False,
                }
            )
            self.assertEqual(res.returncode, 0, res.stdout)
            out = json.loads(res.stdout)
            self.assertEqual(out, {"changed": True, "previous_tls_accept": 2, "desired_tls_accept": 2, "applied": True})
            self.assertEqual([c["method"] for c in srv.calls], ["autoregistration.get", "autoregistration.update"])

    def test_force_rekey_refused_on_1(self) -> None:
        with FakeZabbixServer(tls_accept="1") as srv:
            res = run_script(
                {
                    "action": "inspect",
                    "api_url": srv.url,
                    "auth_token": "tok",
                    "desired_tls_accept": 1,
                    "force_rekey": True,
                    "validate_certs": False,
                }
            )
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("force_rekey cannot be true", json.loads(res.stdout)["error"])
            self.assertEqual(srv.calls, [])

    def test_invalid_desired_tls_accept_rejected(self) -> None:
        for bad in (True, False, "2", 0, 4, None):
            with self.subTest(bad=bad):
                res = run_script({"action": "inspect", "api_url": "http://127.0.0.1:9", "auth_token": "tok", "desired_tls_accept": bad})
                self.assertNotEqual(res.returncode, 0)
                self.assertIn("desired_tls_accept", json.loads(res.stdout)["error"])

    def test_invalid_psk_and_identity_rejected(self) -> None:
        with FakeZabbixServer(tls_accept="1") as srv:
            for bad_psk in ("", "short", "Z" * 64, "A" * 64, TEST_PSK + "0"):
                with self.subTest(bad_psk=bad_psk):
                    res = run_script(
                        {
                            "action": "reconcile",
                            "api_url": srv.url,
                            "auth_token": "tok",
                            "desired_tls_accept": 2,
                            "tls_psk_identity": TEST_IDENTITY,
                            "tls_psk": bad_psk,
                            "validate_certs": False,
                        }
                    )
                    self.assertNotEqual(res.returncode, 0)
                    self.assertIn("tls_psk", json.loads(res.stdout)["error"])
            for bad_id in ("", "has space", "x" * 129, "bad\nid", "non-ascii-é"):
                with self.subTest(bad_id=bad_id):
                    res = run_script(
                        {
                            "action": "reconcile",
                            "api_url": srv.url,
                            "auth_token": "tok",
                            "desired_tls_accept": 2,
                            "tls_psk_identity": bad_id,
                            "tls_psk": TEST_PSK,
                            "validate_certs": False,
                        }
                    )
                    self.assertNotEqual(res.returncode, 0)
                    self.assertIn("tls_psk_identity", json.loads(res.stdout)["error"])

    def test_redirect_refused(self) -> None:
        with FakeZabbixServer(redirect=True) as srv:
            res = run_script({"action": "inspect", "api_url": srv.url, "auth_token": "tok", "desired_tls_accept": 2, "validate_certs": False})
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("refusing HTTP redirect", json.loads(res.stdout)["error"])

    def test_unexpected_update_result_fails(self) -> None:
        for bad_result in (False, None, {"ok": True}):
            with self.subTest(bad_result=bad_result):
                with FakeZabbixServer(tls_accept="1", update_result=bad_result) as srv:
                    res = run_script(
                        {
                            "action": "reconcile",
                            "api_url": srv.url,
                            "auth_token": "tok",
                            "desired_tls_accept": 2,
                            "tls_psk_identity": TEST_IDENTITY,
                            "tls_psk": TEST_PSK,
                            "validate_certs": False,
                        }
                    )
                    self.assertNotEqual(res.returncode, 0)
                    self.assertIn("unexpected result", json.loads(res.stdout)["error"])

    def test_error_sanitization_drops_message_and_data(self) -> None:
        sentinel = "SENTINEL-SECRET-MUST-NOT-LEAK"
        with FakeZabbixServer(error_obj={"code": -32500, "message": sentinel, "data": f"{TEST_PSK} {sentinel}"}) as srv:
            res = run_script({"action": "inspect", "api_url": srv.url, "auth_token": "tok", "desired_tls_accept": 2, "validate_certs": False})
            self.assertNotEqual(res.returncode, 0)
            self.assertNotIn(sentinel, res.stdout)
            self.assertNotIn(TEST_PSK, res.stdout)
            self.assertIn("code=-32500", json.loads(res.stdout)["error"])

    def test_api_url_rejects_non_loopback_http_file_and_credentials(self) -> None:
        for bad_url in (
            "http://example.invalid/api_jsonrpc.php",
            "file:///etc/passwd",
            "https://user:pass@127.0.0.1/api_jsonrpc.php",
            "ftp://127.0.0.1/api_jsonrpc.php",
        ):
            with self.subTest(bad_url=bad_url):
                res = run_script({"action": "inspect", "api_url": bad_url, "auth_token": "tok", "desired_tls_accept": 2})
                self.assertNotEqual(res.returncode, 0)
                self.assertIn("api_url", json.loads(res.stdout)["error"])

    def test_jsonrpc_envelope_mismatch_rejected(self) -> None:
        for envelope in (
            {"jsonrpc": "1.0", "id": 1, "result": {"tls_accept": "2"}},
            {"jsonrpc": "2.0", "id": 99, "result": {"tls_accept": "2"}},
            {"jsonrpc": "2.0", "id": 1, "result": {"tls_accept": "2"}, "error": {"code": -1}},
            {"jsonrpc": "2.0", "id": 1},
        ):
            with self.subTest(envelope=envelope):
                with FakeZabbixServer(bad_envelope=envelope) as srv:
                    res = run_script({"action": "inspect", "api_url": srv.url, "auth_token": "tok", "desired_tls_accept": 2, "validate_certs": False})
                    self.assertNotEqual(res.returncode, 0)
                    self.assertIn("JSON-RPC envelope", json.loads(res.stdout)["error"])

    def test_password_login_logs_out_session(self) -> None:
        with FakeZabbixServer(tls_accept="2") as srv:
            res = run_script(
                {
                    "action": "inspect",
                    "api_url": srv.url,
                    "username": "Admin",
                    "password": "secret",
                    "desired_tls_accept": 2,
                    "validate_certs": False,
                }
            )
            self.assertEqual(res.returncode, 0, res.stdout)
            self.assertEqual([c["method"] for c in srv.calls], ["user.login", "autoregistration.get", "user.logout"])


if __name__ == "__main__":
    unittest.main()
