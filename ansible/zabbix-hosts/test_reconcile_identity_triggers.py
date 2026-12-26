#!/usr/bin/env python3
"""Unit tests for ansible/zabbix-hosts/files/reconcile_identity_triggers.py."""

from __future__ import annotations

import http.server
import json
import re
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional

SCRIPT = Path(__file__).resolve().parent / "files" / "reconcile_identity_triggers.py"
FAKE_TOKEN = "test-zbx-identity-secret-token"
SECRET_HOST_ENABLED = "web1-secret.example.invalid"
SECRET_HOST_DISABLED = "mail2-secret.example.invalid"
SECRET_HOST_SNMP = "switch-secret.example.invalid"
SECRET_HOST_ITEM_OFF = "offitem-secret.example.invalid"
SECRET_HOST_SKIP_TAG = "skiptag-secret.example.invalid"
SECRET_HOST_TEMPLATE = "template-secret.example.invalid"
SECRET_HOST_LLD = "lld-secret.example.invalid"
DEFAULT_DESC = "Zabbix agent hostname mismatch on {HOST.NAME} (expected {HOST.HOST})"
DEFAULT_OPDATA = "Reported: {ITEM.LASTVALUE1}"
READ_ONLY_METHODS = {"user.login", "host.get", "item.get", "trigger.get"}


class _StubZabbix:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.calls: List[tuple[str, Any, str]] = []
        self.redirect_next = False
        self.raw_response_next: Optional[tuple[int, str]] = None
        self.jsonrpc_error_next: Optional[Dict[str, Any]] = None
        self.create_result_override: Optional[Any] = None
        self.update_result_override: Optional[Any] = None
        self.hosts: Dict[str, Dict[str, Any]] = {
            "10101": {"hostid": "10101", "host": SECRET_HOST_ENABLED, "status": "0", "flags": "0", "tags": []},
            "10102": {"hostid": "10102", "host": SECRET_HOST_DISABLED, "status": "1", "flags": "0", "tags": []},
            "10103": {"hostid": "10103", "host": SECRET_HOST_SNMP, "status": "0", "flags": "0", "tags": []},
            "10104": {"hostid": "10104", "host": SECRET_HOST_ITEM_OFF, "status": "0", "flags": "0", "tags": []},
            "10105": {"hostid": "10105", "host": SECRET_HOST_TEMPLATE, "status": "3", "flags": "0", "tags": []},
            "10106": {
                "hostid": "10106",
                "host": SECRET_HOST_SKIP_TAG,
                "status": "0",
                "flags": "0",
                "tags": [{"tag": "zabbix-identity-trigger", "value": "skip"}],
            },
            "10107": {"hostid": "10107", "host": SECRET_HOST_LLD, "status": "0", "flags": "4", "tags": []},
        }
        self.items: List[Dict[str, Any]] = [
            {"itemid": "201", "hostid": "10101", "key_": "agent.hostname", "status": "0", "lastvalue": SECRET_HOST_ENABLED},
            {"itemid": "202", "hostid": "10102", "key_": "agent.hostname", "status": "0", "lastvalue": ""},
            {"itemid": "204", "hostid": "10104", "key_": "agent.hostname", "status": "1", "lastvalue": ""},
            {"itemid": "205", "hostid": "10105", "key_": "agent.hostname", "status": "0", "lastvalue": ""},
            {"itemid": "206", "hostid": "10106", "key_": "agent.hostname", "status": "0", "lastvalue": "other"},
            {"itemid": "207", "hostid": "10107", "key_": "agent.hostname", "status": "0", "lastvalue": SECRET_HOST_LLD},
        ]
        self.triggers: Dict[str, Dict[str, Any]] = {
            "59999": {
                "triggerid": "59999",
                "description": "Unrelated custom trigger",
                "expression": f"last(/{SECRET_HOST_ENABLED}/agent.ping)=0",
                "opdata": "",
                "priority": "2",
                "status": "0",
                "hosts": [{"hostid": "10101"}],
            }
        }
        self._next_id = 60000

    def _new_id(self) -> str:
        self._next_id += 1
        return str(self._next_id)

    def _extract_host(self, expr: str) -> str:
        match = re.search(r"last\(/([^/]+)/agent\.hostname\)", expr)
        if not match:
            raise ValueError("unexpected expression")
        return match.group(1)

    def handle(self, method: str, params: Any, auth_hdr: str) -> Dict[str, Any]:
        with self.lock:
            self.calls.append((method, params, auth_hdr))
            if self.jsonrpc_error_next is not None:
                err = self.jsonrpc_error_next
                self.jsonrpc_error_next = None
                return {"jsonrpc": "2.0", "error": err, "id": 1}
            if method == "user.login":
                if params.get("username") == "Admin" and params.get("password") == "zabbix":
                    return {"jsonrpc": "2.0", "result": FAKE_TOKEN, "id": 1}
                return {"jsonrpc": "2.0", "error": {"code": -32602, "message": "Invalid login"}, "id": 1}
            if auth_hdr != f"Bearer {FAKE_TOKEN}":
                return {"jsonrpc": "2.0", "error": {"code": -32602, "message": "Not authorized"}, "id": 1}

            if method == "host.get":
                flt = params.get("filter") or {}
                res = list(self.hosts.values())
                if "flags" in flt:
                    res = [h for h in res if str(h.get("flags", "0")) == str(flt["flags"])]
                return {"jsonrpc": "2.0", "result": res, "id": 1}

            if method == "item.get":
                wanted_ids = set(params.get("hostids") or [])
                wanted_keys = set((params.get("filter") or {}).get("key_") or [])
                res = [
                    it
                    for it in self.items
                    if it["hostid"] in wanted_ids and (not wanted_keys or it["key_"] in wanted_keys)
                ]
                return {"jsonrpc": "2.0", "result": res, "id": 1}

            if method == "trigger.get":
                wanted_ids = set(params.get("hostids") or [])
                res = [
                    tr
                    for tr in self.triggers.values()
                    if any(h["hostid"] in wanted_ids for h in tr["hosts"])
                ]
                return {"jsonrpc": "2.0", "result": res, "id": 1}

            if method == "trigger.create":
                if self.create_result_override is not None:
                    res_val = self.create_result_override
                    self.create_result_override = None
                    return {"jsonrpc": "2.0", "result": res_val, "id": 1}
                tech_host = self._extract_host(str(params["expression"]))
                host = next(h for h in self.hosts.values() if h["host"] == tech_host)
                tid = self._new_id()
                self.triggers[tid] = {
                    "triggerid": tid,
                    "description": str(params["description"]),
                    "expression": str(params["expression"]),
                    "opdata": str(params.get("opdata", "")),
                    "priority": str(params.get("priority", 0)),
                    "status": str(params.get("status", 0)),
                    "hosts": [{"hostid": host["hostid"]}],
                }
                return {"jsonrpc": "2.0", "result": {"triggerids": [tid]}, "id": 1}

            if method == "trigger.update":
                if self.update_result_override is not None:
                    res_val = self.update_result_override
                    self.update_result_override = None
                    return {"jsonrpc": "2.0", "result": res_val, "id": 1}
                tid = str(params["triggerid"])
                tr = self.triggers[tid]
                for key in ("expression", "opdata", "priority", "status"):
                    if key in params:
                        tr[key] = str(params[key])
                return {"jsonrpc": "2.0", "result": {"triggerids": [tid]}, "id": 1}

            return {"jsonrpc": "2.0", "error": {"code": -32601, "message": "Unknown method"}, "id": 1}


class _Handler(http.server.BaseHTTPRequestHandler):
    stub: _StubZabbix

    def log_message(self, format: str, *args: Any) -> None:
        pass

    def do_POST(self) -> None:
        if self.stub.redirect_next:
            self.stub.redirect_next = False
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.1:1/never")
            self.end_headers()
            return
        if self.stub.raw_response_next is not None:
            status_code, raw_body = self.stub.raw_response_next
            self.stub.raw_response_next = None
            encoded = raw_body.encode("utf-8")
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json-rpc")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)
            return
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        resp = self.stub.handle(body["method"], body.get("params") or {}, self.headers.get("Authorization", ""))
        encoded = json.dumps(resp).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json-rpc")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)


class TestReconcileIdentityTriggers(unittest.TestCase):
    def setUp(self) -> None:
        self.stub = _StubZabbix()
        handler_cls = type("BoundHandler", (_Handler,), {"stub": self.stub})
        self.server = http.server.HTTPServer(("127.0.0.1", 0), handler_cls)
        port = self.server.server_address[1]
        self.api_url = f"http://127.0.0.1:{port}/api_jsonrpc.php"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def _run_script(self, cfg: Dict[str, Any], *, cli_args: List[str] | None = None) -> subprocess.CompletedProcess[str]:
        cmd = [sys.executable, str(SCRIPT), *(cli_args or [])]
        return subprocess.run(cmd, input=json.dumps(cfg), text=True, capture_output=True, timeout=15)

    def _base_cfg(self, **overrides: Any) -> Dict[str, Any]:
        cfg: Dict[str, Any] = {
            "api_url": self.api_url,
            "auth_token": FAKE_TOKEN,
            "validate_certs": False,
            "check_mode": False,
            "priority": 4,
        }
        cfg.update(overrides)
        return cfg

    def _assert_no_leaks(self, proc: subprocess.CompletedProcess[str]) -> None:
        combined = proc.stdout + proc.stderr
        for secret in (
            FAKE_TOKEN,
            SECRET_HOST_ENABLED,
            SECRET_HOST_DISABLED,
            SECRET_HOST_SNMP,
            SECRET_HOST_ITEM_OFF,
            SECRET_HOST_SKIP_TAG,
            SECRET_HOST_TEMPLATE,
            SECRET_HOST_LLD,
            "agent.hostname)<>",
        ):
            self.assertNotIn(secret, combined)

    def test_check_mode_is_read_only_and_counts_mismatches(self) -> None:
        self.stub.items[0]["lastvalue"] = "wrong-short-name"
        proc = self._run_script(self._base_cfg(check_mode=True))
        self.assertEqual(proc.returncode, 0)
        self._assert_no_leaks(proc)
        data = json.loads(proc.stdout)
        self.assertEqual(
            data,
            {
                "changed": True,
                "checked_hosts": 2,
                "skipped_tagged": 1,
                "mismatched_now": 1,
                "created": 2,
                "updated": 0,
                "unchanged": 0,
            },
        )
        methods = {c[0] for c in self.stub.calls}
        self.assertTrue(methods.issubset(READ_ONLY_METHODS))
        self.assertEqual(len(self.stub.triggers), 1)  # only the unrelated trigger

    def test_cli_check_flag_with_user_login(self) -> None:
        proc = self._run_script(
            self._base_cfg(auth_token="", username="Admin", password="zabbix", check_mode=False),
            cli_args=["--check"],
        )
        self.assertEqual(proc.returncode, 0)
        self._assert_no_leaks(proc)
        self.assertEqual(self.stub.calls[0][0], "user.login")
        self.assertEqual(json.loads(proc.stdout)["created"], 2)
        self.assertEqual(len(self.stub.triggers), 1)

    def test_apply_creates_only_eligible_hosts_preserves_unrelated_and_is_idempotent(self) -> None:
        proc = self._run_script(self._base_cfg())
        self.assertEqual(proc.returncode, 0)
        self._assert_no_leaks(proc)
        self.assertEqual(
            json.loads(proc.stdout),
            {
                "changed": True,
                "checked_hosts": 2,
                "skipped_tagged": 1,
                "mismatched_now": 0,
                "created": 2,
                "updated": 0,
                "unchanged": 0,
            },
        )
        self.assertEqual(len(self.stub.triggers), 3)  # unrelated + 2 identity triggers
        self.assertIn("59999", self.stub.triggers)
        self.assertEqual(self.stub.triggers["59999"]["priority"], "2")

        identity_by_host = {
            tr["hosts"][0]["hostid"]: tr
            for tr in self.stub.triggers.values()
            if tr["description"] == DEFAULT_DESC
        }
        self.assertEqual(set(identity_by_host.keys()), {"10101", "10102"})
        self.assertEqual(
            identity_by_host["10101"]["expression"],
            f'last(/{SECRET_HOST_ENABLED}/agent.hostname)<>"{SECRET_HOST_ENABLED}"',
        )
        self.assertEqual(identity_by_host["10101"]["opdata"], DEFAULT_OPDATA)
        self.assertEqual(identity_by_host["10101"]["priority"], "4")
        self.assertEqual(identity_by_host["10101"]["status"], "0")

        # Second run is idempotent.
        self.stub.calls.clear()
        proc2 = self._run_script(self._base_cfg())
        self.assertEqual(proc2.returncode, 0)
        self._assert_no_leaks(proc2)
        self.assertEqual(
            json.loads(proc2.stdout),
            {
                "changed": False,
                "checked_hosts": 2,
                "skipped_tagged": 1,
                "mismatched_now": 0,
                "created": 0,
                "updated": 0,
                "unchanged": 2,
            },
        )
        self.assertNotIn("trigger.create", {c[0] for c in self.stub.calls})
        self.assertNotIn("trigger.update", {c[0] for c in self.stub.calls})

    def test_custom_description_and_opdata_overrides(self) -> None:
        proc = self._run_script(self._base_cfg(description="Custom ID mismatch", opdata="Val: {ITEM.LASTVALUE1}"))
        self.assertEqual(proc.returncode, 0)
        created = [tr for tr in self.stub.triggers.values() if tr["description"] == "Custom ID mismatch"]
        self.assertEqual(len(created), 2)
        self.assertEqual(created[0]["opdata"], "Val: {ITEM.LASTVALUE1}")

    def test_repairs_expression_opdata_priority_and_status_drift(self) -> None:
        self._run_script(self._base_cfg())
        tr = next(
            t
            for t in self.stub.triggers.values()
            if t["hosts"][0]["hostid"] == "10101" and t["description"] == DEFAULT_DESC
        )
        tr["expression"] = f'last(/{SECRET_HOST_ENABLED}/agent.hostname)<>"stale-name"'
        tr["opdata"] = "old"
        tr["priority"] = "1"
        tr["status"] = "1"

        check_proc = self._run_script(self._base_cfg(check_mode=True))
        self.assertEqual(check_proc.returncode, 0)
        self.assertEqual(json.loads(check_proc.stdout)["updated"], 1)
        self.assertEqual(tr["priority"], "1")

        apply_proc = self._run_script(self._base_cfg())
        self.assertEqual(apply_proc.returncode, 0)
        self._assert_no_leaks(apply_proc)
        self.assertEqual(json.loads(apply_proc.stdout)["updated"], 1)
        self.assertEqual(
            tr["expression"],
            f'last(/{SECRET_HOST_ENABLED}/agent.hostname)<>"{SECRET_HOST_ENABLED}"',
        )
        self.assertEqual(tr["opdata"], DEFAULT_OPDATA)
        self.assertEqual(tr["priority"], "4")
        self.assertEqual(tr["status"], "0")

    def test_rejects_invalid_hostname_chars_without_leak(self) -> None:
        for bad in (
            f"bad/{SECRET_HOST_ENABLED}",
            f"bad\n{SECRET_HOST_ENABLED}",
            f'bad"{SECRET_HOST_ENABLED}',
            f"bad\\{SECRET_HOST_ENABLED}",
            f"badé-{SECRET_HOST_ENABLED}",
        ):
            with self.subTest(bad=bad):
                self.stub.hosts = {"10300": {"hostid": "10300", "host": bad, "status": "0", "flags": "0", "tags": []}}
                self.stub.items = [{"itemid": "230", "hostid": "10300", "key_": "agent.hostname", "status": "0", "lastvalue": ""}]
                proc = self._run_script(self._base_cfg())
                self.assertEqual(proc.returncode, 1)
                self._assert_no_leaks(proc)
                self.assertIn("invalid technical hostname", json.loads(proc.stdout)["error"])

    def test_rejects_duplicate_and_multi_host_matching_triggers(self) -> None:
        self.stub.triggers = {
            "70001": {
                "triggerid": "70001",
                "description": DEFAULT_DESC,
                "expression": f'last(/{SECRET_HOST_ENABLED}/agent.hostname)<>"{SECRET_HOST_ENABLED}"',
                "opdata": DEFAULT_OPDATA,
                "priority": "4",
                "status": "0",
                "hosts": [{"hostid": "10101"}],
            },
            "70002": {
                "triggerid": "70002",
                "description": DEFAULT_DESC,
                "expression": f'last(/{SECRET_HOST_ENABLED}/agent.hostname)<>"{SECRET_HOST_ENABLED}"',
                "opdata": DEFAULT_OPDATA,
                "priority": "4",
                "status": "0",
                "hosts": [{"hostid": "10101"}],
            },
        }
        proc = self._run_script(self._base_cfg())
        self.assertEqual(proc.returncode, 1)
        self._assert_no_leaks(proc)
        self.assertIn("duplicate matching identity triggers", json.loads(proc.stdout)["error"])

        self.stub.triggers = {
            "70003": {
                "triggerid": "70003",
                "description": DEFAULT_DESC,
                "expression": f'last(/{SECRET_HOST_ENABLED}/agent.hostname)<>"{SECRET_HOST_ENABLED}"',
                "opdata": DEFAULT_OPDATA,
                "priority": "4",
                "status": "0",
                "hosts": [{"hostid": "10101"}, {"hostid": "10102"}],
            },
        }
        proc2 = self._run_script(self._base_cfg())
        self.assertEqual(proc2.returncode, 1)
        self._assert_no_leaks(proc2)
        self.assertIn("unexpected host count", json.loads(proc2.stdout)["error"])

    def test_redacts_jsonrpc_error_code_message_and_data(self) -> None:
        self.stub.jsonrpc_error_next = {
            "code": f"{SECRET_HOST_ENABLED}-{FAKE_TOKEN}",
            "message": f"bad host {SECRET_HOST_ENABLED}",
            "data": f"token {FAKE_TOKEN}",
        }
        proc = self._run_script(self._base_cfg())
        self.assertEqual(proc.returncode, 1)
        self._assert_no_leaks(proc)
        self.assertEqual(json.loads(proc.stdout)["error"], "Zabbix API host.get error (code=unknown)")

    def test_validates_trigger_write_results(self) -> None:
        self.stub.create_result_override = {}
        proc = self._run_script(self._base_cfg())
        self.assertEqual(proc.returncode, 1)
        self._assert_no_leaks(proc)
        self.assertIn("did not return expected triggerid", json.loads(proc.stdout)["error"])

        self.stub.create_result_override = None
        self.stub.triggers = {
            "70010": {
                "triggerid": "70010",
                "description": DEFAULT_DESC,
                "expression": f'last(/{SECRET_HOST_ENABLED}/agent.hostname)<>"{SECRET_HOST_ENABLED}"',
                "opdata": DEFAULT_OPDATA,
                "priority": "1",
                "status": "0",
                "hosts": [{"hostid": "10101"}],
            },
        }
        self.stub.update_result_override = {"triggerids": ["99999"]}
        proc2 = self._run_script(self._base_cfg())
        self.assertEqual(proc2.returncode, 1)
        self._assert_no_leaks(proc2)
        self.assertIn("unexpected triggerid", json.loads(proc2.stdout)["error"])

    def test_rejects_invalid_priority(self) -> None:
        for bad_priority in (True, False, -1, 6, "4"):
            with self.subTest(priority=bad_priority):
                proc = self._run_script(self._base_cfg(priority=bad_priority))
                self.assertEqual(proc.returncode, 1)
                self.assertIn("priority must be an integer between 0 and 5", json.loads(proc.stdout)["error"])

    def test_refuses_http_redirect_and_handles_http_error_and_invalid_json(self) -> None:
        self.stub.redirect_next = True
        proc = self._run_script(self._base_cfg())
        self.assertEqual(proc.returncode, 1)
        self._assert_no_leaks(proc)
        self.assertIn("refusing HTTP redirect", json.loads(proc.stdout)["error"])

        self.stub.raw_response_next = (502, f"upstream failed {SECRET_HOST_ENABLED}")
        proc2 = self._run_script(self._base_cfg())
        self.assertEqual(proc2.returncode, 1)
        self._assert_no_leaks(proc2)
        self.assertIn("HTTP 502", json.loads(proc2.stdout)["error"])

        self.stub.raw_response_next = (200, f"not-json {SECRET_HOST_ENABLED}")
        proc3 = self._run_script(self._base_cfg())
        self.assertEqual(proc3.returncode, 1)
        self._assert_no_leaks(proc3)
        self.assertIn("invalid JSON", json.loads(proc3.stdout)["error"])


if __name__ == "__main__":
    unittest.main()
