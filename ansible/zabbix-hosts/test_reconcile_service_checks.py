#!/usr/bin/env python3
"""Unit tests for ansible/zabbix-hosts/files/reconcile_service_checks.py."""

from __future__ import annotations

import http.server
import json
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from typing import Any, Dict, List

SCRIPT = Path(__file__).resolve().parent / "files" / "reconcile_service_checks.py"
FAKE_TOKEN = "test-zbx-secret-token-value"
SECRET_HOST = "web1-secret.example.invalid"
SECRET_URL = "https://webmail-secret.example.invalid/SOGo/"


class _StubZabbix:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.calls: List[tuple[str, Any, str]] = []
        self.redirect_next = False
        self.templates = [
            {"templateid": "10001", "host": "Template OS Linux", "name": "Template OS Linux"},
            {
                "templateid": "10095",
                "host": "Template App HTTPS Service",
                "name": "Template App HTTPS Service",
            },
        ]
        self.hosts: Dict[str, Dict[str, Any]] = {
            "10113": {
                "hostid": "10113",
                "host": SECRET_HOST,
                "parentTemplates": [{"templateid": "10001", "host": "Template OS Linux", "name": "Template OS Linux"}],
                "interfaces": [{"interfaceid": "9", "type": "1", "main": "1"}],
            }
        }
        self.items: Dict[str, Dict[str, Any]] = {}
        self.httptests: Dict[str, Dict[str, Any]] = {}
        self.triggers: Dict[str, Dict[str, Any]] = {}
        self._next_id = 50000

    def _new_id(self) -> str:
        self._next_id += 1
        return str(self._next_id)

    def handle(self, method: str, params: Any, auth_hdr: str) -> Dict[str, Any]:
        with self.lock:
            self.calls.append((method, params, auth_hdr))
            if method == "user.login":
                if params.get("username") == "Admin" and params.get("password") == "zabbix":
                    return {"jsonrpc": "2.0", "result": FAKE_TOKEN, "id": 1}
                return {"jsonrpc": "2.0", "error": {"code": -32602, "message": "Invalid login"}, "id": 1}
            if auth_hdr != f"Bearer {FAKE_TOKEN}":
                return {"jsonrpc": "2.0", "error": {"code": -32602, "message": "Not authorized"}, "id": 1}

            if method == "host.get":
                wanted = set((params.get("filter") or {}).get("host") or [])
                return {
                    "jsonrpc": "2.0",
                    "result": [h for h in self.hosts.values() if h["host"] in wanted],
                    "id": 1,
                }
            if method == "template.get":
                flt = params.get("filter") or {}
                names = set(flt.get("name") or [])
                hosts = set(flt.get("host") or [])
                res = [
                    t
                    for t in self.templates
                    if (names and t["name"] in names) or (hosts and t["host"] in hosts)
                ]
                return {"jsonrpc": "2.0", "result": res, "id": 1}
            if method == "host.massadd":
                for href in params.get("hosts") or []:
                    host = self.hosts[str(href["hostid"])]
                    existing = {str(t["templateid"]) for t in host["parentTemplates"]}
                    for tref in params.get("templates") or []:
                        tid = str(tref["templateid"])
                        if tid not in existing:
                            tpl = next(t for t in self.templates if t["templateid"] == tid)
                            host["parentTemplates"].append(tpl)
                return {"jsonrpc": "2.0", "result": {"hostids": ["10113"]}, "id": 1}
            if method == "item.get":
                return {"jsonrpc": "2.0", "result": list(self.items.values()), "id": 1}
            if method == "item.create":
                iid = self._new_id()
                obj = {
                    "itemid": iid,
                    "name": params["name"],
                    "key_": params["key_"],
                    "type": str(params["type"]),
                    "value_type": str(params["value_type"]),
                    "delay": str(params["delay"]),
                    "status": str(params["status"]),
                    "interfaceid": str(params.get("interfaceid", "")),
                }
                self.items[iid] = obj
                return {"jsonrpc": "2.0", "result": {"itemids": [iid]}, "id": 1}
            if method == "item.update":
                obj = self.items[str(params["itemid"])]
                for k in ("name", "type", "value_type", "delay", "status", "interfaceid"):
                    if k in params:
                        obj[k] = str(params[k])
                return {"jsonrpc": "2.0", "result": {"itemids": [obj["itemid"]]}, "id": 1}
            if method == "httptest.get":
                return {"jsonrpc": "2.0", "result": list(self.httptests.values()), "id": 1}
            if method == "httptest.create":
                hid = self._new_id()
                steps = [
                    {
                        "httpstepid": self._new_id(),
                        "no": str(s["no"]),
                        "name": s["name"],
                        "url": s["url"],
                        "status_codes": str(s["status_codes"]),
                        "follow_redirects": str(s["follow_redirects"]),
                        "timeout": str(s["timeout"]),
                    }
                    for s in params["steps"]
                ]
                self.httptests[hid] = {
                    "httptestid": hid,
                    "name": params["name"],
                    "delay": str(params["delay"]),
                    "retries": str(params["retries"]),
                    "verify_peer": str(params["verify_peer"]),
                    "verify_host": str(params["verify_host"]),
                    "status": str(params["status"]),
                    "steps": steps,
                }
                return {"jsonrpc": "2.0", "result": {"httptestids": [hid]}, "id": 1}
            if method == "httptest.update":
                obj = self.httptests[str(params["httptestid"])]
                for k in ("delay", "retries", "verify_peer", "verify_host", "status"):
                    obj[k] = str(params[k])
                obj["steps"] = [
                    {
                        "httpstepid": self._new_id(),
                        "no": str(s["no"]),
                        "name": s["name"],
                        "url": s["url"],
                        "status_codes": str(s["status_codes"]),
                        "follow_redirects": str(s["follow_redirects"]),
                        "timeout": str(s["timeout"]),
                    }
                    for s in params["steps"]
                ]
                return {"jsonrpc": "2.0", "result": {"httptestids": [obj["httptestid"]]}, "id": 1}
            if method == "trigger.get":
                return {"jsonrpc": "2.0", "result": list(self.triggers.values()), "id": 1}
            if method == "trigger.create":
                tid = self._new_id()
                self.triggers[tid] = {
                    "triggerid": tid,
                    "description": params["description"],
                    "expression": params["expression"],
                    "priority": str(params["priority"]),
                    "status": str(params["status"]),
                }
                return {"jsonrpc": "2.0", "result": {"triggerids": [tid]}, "id": 1}
            if method == "trigger.update":
                obj = self.triggers[str(params["triggerid"])]
                for k in ("expression", "priority", "status"):
                    obj[k] = str(params[k])
                return {"jsonrpc": "2.0", "result": {"triggerids": [obj["triggerid"]]}, "id": 1}
            return {"jsonrpc": "2.0", "error": {"code": -32601, "message": f"Unknown {method}"}, "id": 1}


def _make_handler(state: _StubZabbix):
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:
            if state.redirect_next:
                state.redirect_next = False
                self.send_response(302)
                self.send_header("Location", "http://127.0.0.1:1/leak")
                self.end_headers()
                return
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            resp = state.handle(
                body.get("method", ""),
                body.get("params", {}),
                self.headers.get("Authorization", ""),
            )
            raw = json.dumps(resp).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json-rpc")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    return Handler


def _sample_checks() -> List[Dict[str, Any]]:
    return [
        {
            "label": "web1-bio",
            "host": SECRET_HOST,
            "templates": ["Template App HTTPS Service"],
            "items": [
                {
                    "name": "SOGo loopback listener (port 20000)",
                    "key": "net.tcp.listen[20000]",
                    "type": 0,
                    "value_type": 3,
                    "delay": "1m",
                },
                {
                    "name": "SOGo daemon processes (sogod)",
                    "key": "proc.num[sogod]",
                    "type": 0,
                    "value_type": 3,
                    "delay": "1m",
                },
            ],
            "web_scenarios": [
                {
                    "name": "SOGo Webmail HTTPS",
                    "delay": "1m",
                    "retries": 2,
                    "verify_peer": 1,
                    "verify_host": 1,
                    "steps": [
                        {
                            "step_no": 1,
                            "name": "SOGo login page",
                            "url": SECRET_URL,
                            "status_codes": "200",
                            "follow_redirects": 1,
                            "timeout": "15s",
                        }
                    ],
                }
            ],
            "triggers": [
                {
                    "description": "SOGo loopback listener is down on {HOST.NAME}",
                    "expression": "max(/{HOST}/net.tcp.listen[20000],#3)=0",
                    "priority": 3,
                },
                {
                    "description": "No sogod processes running on {HOST.NAME}",
                    "expression": "max(/{HOST}/proc.num[sogod],#3)=0",
                    "priority": 3,
                },
                {
                    "description": "SOGo webmail HTTPS check failed on {HOST.NAME}",
                    "expression": "min(/{HOST}/web.test.fail[SOGo Webmail HTTPS],#3)>0",
                    "priority": 3,
                },
            ],
        }
    ]


class ReconcileServiceChecksTests(unittest.TestCase):
    def setUp(self) -> None:
        self.state = _StubZabbix()
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(self.state))
        self.api_url = f"http://127.0.0.1:{self.server.server_address[1]}/api_jsonrpc.php"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def _run(
        self,
        *,
        check: bool = False,
        service_checks: List[Dict[str, Any]] | None = None,
        token: str = FAKE_TOKEN,
    ) -> tuple[int, Dict[str, Any], str]:
        cfg = {
            "api_url": self.api_url,
            "auth_token": token,
            "validate_certs": False,
            "service_checks": _sample_checks() if service_checks is None else service_checks,
        }
        args = [sys.executable, str(SCRIPT)] + (["--check"] if check else [])
        proc = subprocess.run(
            args,
            input=json.dumps(cfg),
            capture_output=True,
            text=True,
            check=False,
        )
        parsed = json.loads(proc.stdout) if proc.stdout.strip() else {}
        return proc.returncode, parsed, proc.stdout + proc.stderr

    def test_check_apply_idempotence_and_no_secret_leakage(self) -> None:
        rc, out, raw = self._run(check=True)
        self.assertEqual(rc, 0, raw)
        self.assertTrue(out["changed"])
        self.assertEqual(len(out["changes"]), 7)
        for forbidden in (FAKE_TOKEN, SECRET_HOST, SECRET_URL):
            self.assertNotIn(forbidden, raw)
        # No write RPCs during --check
        methods = [c[0] for c in self.state.calls]
        for write_m in ("host.massadd", "item.create", "item.update", "httptest.create", "httptest.update", "trigger.create", "trigger.update"):
            self.assertNotIn(write_m, methods)

        # Apply
        rc, out, raw = self._run(check=False)
        self.assertEqual(rc, 0, raw)
        self.assertTrue(out["changed"])
        self.assertEqual(len(self.state.hosts["10113"]["parentTemplates"]), 2)
        self.assertEqual(len(self.state.items), 2)
        self.assertEqual(len(self.state.httptests), 1)
        self.assertEqual(len(self.state.triggers), 3)
        for tr in self.state.triggers.values():
            self.assertIn(SECRET_HOST, tr["expression"])
            self.assertNotIn("{HOST}", tr["expression"])
        for forbidden in (FAKE_TOKEN, SECRET_HOST, SECRET_URL):
            self.assertNotIn(forbidden, raw)

        # Idempotent re-run
        rc, out, raw = self._run(check=False)
        self.assertEqual(rc, 0, raw)
        self.assertFalse(out["changed"])
        self.assertEqual(out["changes"], [])

    def test_drift_detection_and_repair(self) -> None:
        rc, _, raw = self._run()
        self.assertEqual(rc, 0, raw)
        next(iter(self.state.items.values()))["delay"] = "5m"
        next(iter(self.state.httptests.values()))["steps"][0]["status_codes"] = "302"
        next(iter(self.state.triggers.values()))["priority"] = "2"

        rc, out, raw = self._run(check=True)
        self.assertEqual(rc, 0, raw)
        self.assertTrue(out["changed"])
        self.assertEqual(len(out["changes"]), 3)

        rc, out, raw = self._run(check=False)
        self.assertEqual(rc, 0, raw)
        self.assertTrue(out["changed"])
        self.assertEqual(len(out["changes"]), 3)

        rc, out, raw = self._run(check=False)
        self.assertEqual(rc, 0, raw)
        self.assertFalse(out["changed"])

    def test_refuses_redirects_and_missing_host_or_template(self) -> None:
        self.state.redirect_next = True
        rc, out, raw = self._run()
        self.assertNotEqual(rc, 0)
        self.assertIn("redirect", out.get("error", ""))
        self.assertNotIn(FAKE_TOKEN, raw)

        bad_host = _sample_checks()
        bad_host[0]["host"] = "missing.example.invalid"
        rc, out, raw = self._run(service_checks=bad_host)
        self.assertNotEqual(rc, 0)
        self.assertNotIn("missing.example.invalid", raw)

        bad_tpl = _sample_checks()
        bad_tpl[0]["templates"] = ["No Such Template"]
        rc, out, raw = self._run(service_checks=bad_tpl)
        self.assertNotEqual(rc, 0)
        self.assertIn("No Such Template", out.get("error", ""))


if __name__ == "__main__":
    unittest.main()
