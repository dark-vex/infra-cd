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
SECRET_HOST_2 = "web2-secret.example.invalid"
SECRET_URL = "https://webmail-secret.example.invalid/SOGo/"
READ_ONLY_METHODS = {"user.login", "host.get", "template.get", "item.get", "httptest.get", "trigger.get"}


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
            {
                "templateid": "10096",
                "host": "Template App Alias Technical",
                "name": "Template App Alias Display",
            },
            {
                "templateid": "10097",
                "host": "Template App Ambiguous",
                "name": "Ambiguous Template",
            },
            {
                "templateid": "10098",
                "host": "Template App Ambiguous 2",
                "name": "Ambiguous Template",
            },
        ]
        self.hosts: Dict[str, Dict[str, Any]] = {
            "10113": {
                "hostid": "10113",
                "host": SECRET_HOST,
                "parentTemplates": [{"templateid": "10001", "host": "Template OS Linux", "name": "Template OS Linux"}],
                "interfaces": [{"interfaceid": "9", "type": "1", "main": "1"}],
            },
            "10114": {
                "hostid": "10114",
                "host": SECRET_HOST_2,
                "parentTemplates": [{"templateid": "10001", "host": "Template OS Linux", "name": "Template OS Linux"}],
                "interfaces": [{"interfaceid": "10", "type": "1", "main": "1"}],
            },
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
                hostids: List[str] = []
                for href in params.get("hosts") or []:
                    hid = str(href["hostid"])
                    hostids.append(hid)
                    host = self.hosts[hid]
                    existing = {str(t["templateid"]) for t in host["parentTemplates"]}
                    for tref in params.get("templates") or []:
                        tid = str(tref["templateid"])
                        if tid not in existing:
                            tpl = next(t for t in self.templates if t["templateid"] == tid)
                            host["parentTemplates"].append(tpl)
                return {"jsonrpc": "2.0", "result": {"hostids": hostids}, "id": 1}
            if method == "host.massremove":
                # Note: inherited-entity clearing (templateids_clear) is verified against real Zabbix 7.0 in Molecule.
                hostids = [str(hid) for hid in (params.get("hostids") or [])]
                clear_ids = {str(tid) for tid in (params.get("templateids_clear") or [])}
                for hid in hostids:
                    host = self.hosts[hid]
                    host["parentTemplates"] = [
                        t for t in host["parentTemplates"] if str(t["templateid"]) not in clear_ids
                    ]
                return {"jsonrpc": "2.0", "result": {"hostids": hostids}, "id": 1}
            if method == "item.get":
                hids = {str(h) for h in (params.get("hostids") or [])}
                items = [it for it in self.items.values() if not hids or it["hostid"] in hids]
                return {"jsonrpc": "2.0", "result": items, "id": 1}
            if method == "item.create":
                iid = self._new_id()
                obj = {
                    "itemid": iid,
                    "hostid": str(params["hostid"]),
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
                hids = {str(h) for h in (params.get("hostids") or [])}
                hts = [ht for ht in self.httptests.values() if not hids or ht["hostid"] in hids]
                return {"jsonrpc": "2.0", "result": hts, "id": 1}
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
                    "hostid": str(params["hostid"]),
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
                hids = {str(h) for h in (params.get("hostids") or [])}
                trs = [tr for tr in self.triggers.values() if not hids or tr.get("hostid") in hids]
                return {"jsonrpc": "2.0", "result": trs, "id": 1}
            if method == "trigger.create":
                tid = self._new_id()
                hostid = "10114" if SECRET_HOST_2 in params["expression"] else "10113"
                self.triggers[tid] = {
                    "triggerid": tid,
                    "hostid": hostid,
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
        service_checks: Any = None,
        token: str = FAKE_TOKEN,
    ) -> tuple[int, Dict[str, Any], str]:
        cfg: Dict[str, Any] = {
            "api_url": self.api_url,
            "auth_token": token,
            "validate_certs": False,
        }
        if service_checks is None:
            cfg["service_checks"] = _sample_checks()
        else:
            cfg["service_checks"] = service_checks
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

    def _assert_read_only_calls(self) -> None:
        methods = [c[0] for c in self.state.calls]
        unexpected = [m for m in methods if m not in READ_ONLY_METHODS]
        self.assertEqual(unexpected, [], f"unexpected write RPCs: {unexpected}")

    def test_check_apply_idempotence_and_no_secret_leakage(self) -> None:
        rc, out, raw = self._run(check=True)
        self.assertEqual(rc, 0, raw)
        self.assertTrue(out["changed"])
        self.assertEqual(len(out["changes"]), 7)
        for forbidden in (FAKE_TOKEN, SECRET_HOST, SECRET_URL):
            self.assertNotIn(forbidden, raw)
        self._assert_read_only_calls()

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
        self.state.calls.clear()
        rc, out, raw = self._run(check=False)
        self.assertEqual(rc, 0, raw)
        self.assertFalse(out["changed"])
        self.assertEqual(out["changes"], [])
        self._assert_read_only_calls()

    def test_drift_detection_and_repair(self) -> None:
        rc, _, raw = self._run()
        self.assertEqual(rc, 0, raw)
        next(iter(self.state.items.values()))["delay"] = "5m"
        next(iter(self.state.httptests.values()))["steps"][0]["status_codes"] = "302"
        next(iter(self.state.triggers.values()))["priority"] = "2"

        self.state.calls.clear()
        rc, out, raw = self._run(check=True)
        self.assertEqual(rc, 0, raw)
        self.assertTrue(out["changed"])
        self.assertEqual(len(out["changes"]), 3)
        self._assert_read_only_calls()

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

    def test_unlink_templates_check_apply_idempotence_absent_and_ambiguous(self) -> None:
        # Unlinking an already-unlinked template is a no-op from the start
        unlink_spec = _sample_checks()
        unlink_spec[0]["templates"] = []
        unlink_spec[0]["unlink_templates"] = ["Template App HTTPS Service"]
        unlink_spec[0]["items"] = []
        unlink_spec[0]["web_scenarios"] = []
        unlink_spec[0]["triggers"] = []
        rc, out, raw = self._run(check=False, service_checks=unlink_spec)
        self.assertEqual(rc, 0, raw)
        self.assertFalse(out["changed"])
        self._assert_read_only_calls()

        # Absent template in unlink_templates is a safe no-op (e.g. retired template deleted in Zabbix)
        self.state.calls.clear()
        absent_unlink = [{"label": "web1-bio", "host": SECRET_HOST, "unlink_templates": ["Deleted Legacy Template"]}]
        rc, out, raw = self._run(check=False, service_checks=absent_unlink)
        self.assertEqual(rc, 0, raw)
        self.assertFalse(out["changed"])
        self._assert_read_only_calls()

        # Ambiguous template match in unlink_templates fails closed
        self.state.calls.clear()
        ambiguous_unlink = [{"label": "web1-bio", "host": SECRET_HOST, "unlink_templates": ["Ambiguous Template"]}]
        rc, out, raw = self._run(check=False, service_checks=ambiguous_unlink)
        self.assertNotEqual(rc, 0)
        self.assertIn("ambiguous", out.get("error", ""))
        self._assert_read_only_calls()

        # First link Template App HTTPS Service alongside Template OS Linux
        rc, _, raw = self._run()
        self.assertEqual(rc, 0, raw)
        self.assertEqual(len(self.state.hosts["10113"]["parentTemplates"]), 2)
        self.state.calls.clear()

        full_unlink = _sample_checks()
        full_unlink[0]["templates"] = []
        full_unlink[0]["unlink_templates"] = ["Template App HTTPS Service"]

        # Check mode: reports planned unlink, read-only allowlist enforced, leaves templates intact
        rc, out, raw = self._run(check=True, service_checks=full_unlink)
        self.assertEqual(rc, 0, raw)
        self.assertTrue(out["changed"])
        self.assertEqual(out["changes"], ["web1-bio: unlink_clear_template Template App HTTPS Service"])
        for forbidden in (FAKE_TOKEN, SECRET_HOST, SECRET_URL):
            self.assertNotIn(forbidden, raw)
        self._assert_read_only_calls()
        self.assertEqual(len(self.state.hosts["10113"]["parentTemplates"]), 2)

        # Apply: calls host.massremove with templateids_clear, preserves OS template & custom checks
        self.state.calls.clear()
        rc, out, raw = self._run(check=False, service_checks=full_unlink)
        self.assertEqual(rc, 0, raw)
        self.assertTrue(out["changed"])
        self.assertEqual(out["changes"], ["web1-bio: unlink_clear_template Template App HTTPS Service"])
        massremove_calls = [c[1] for c in self.state.calls if c[0] == "host.massremove"]
        self.assertEqual(massremove_calls, [{"hostids": ["10113"], "templateids_clear": ["10095"]}])
        remaining = [t["name"] for t in self.state.hosts["10113"]["parentTemplates"]]
        self.assertEqual(remaining, ["Template OS Linux"])
        self.assertEqual(len(self.state.items), 2)
        self.assertEqual(len(self.state.httptests), 1)
        self.assertEqual(len(self.state.triggers), 3)

        # Idempotent re-run
        self.state.calls.clear()
        rc, out, raw = self._run(check=False, service_checks=full_unlink)
        self.assertEqual(rc, 0, raw)
        self.assertFalse(out["changed"])
        self.assertEqual(out["changes"], [])
        self._assert_read_only_calls()

    def test_unlink_alias_conflict_dedup_and_unlink_before_link_order(self) -> None:
        # Conflict by alias: visible name in templates, technical host name in unlink_templates
        self.state.calls.clear()
        alias_conflict = [
            {
                "label": "web1-bio",
                "host": SECRET_HOST,
                "templates": ["Template App Alias Display"],
                "unlink_templates": ["Template App Alias Technical"],
            }
        ]
        rc, out, raw = self._run(check=False, service_checks=alias_conflict)
        self.assertNotEqual(rc, 0)
        self.assertIn("both templates and unlink_templates", out.get("error", ""))
        self.assertIn("Template App Alias Technical", out.get("error", ""))
        self._assert_read_only_calls()

        # Duplicate entries (same string and visible/technical aliases) emit a single ID
        self.state.hosts["10113"]["parentTemplates"].append(
            {"templateid": "10096", "host": "Template App Alias Technical", "name": "Template App Alias Display"}
        )
        self.state.calls.clear()
        swap_spec = [
            {
                "label": "web1-bio",
                "host": SECRET_HOST,
                "templates": ["Template App HTTPS Service"],
                "unlink_templates": [
                    "Template App Alias Display",
                    "Template App Alias Display",
                    "Template App Alias Technical",
                ],
            }
        ]
        rc, out, raw = self._run(check=False, service_checks=swap_spec)
        self.assertEqual(rc, 0, raw)
        self.assertTrue(out["changed"])
        methods = [c[0] for c in self.state.calls]
        self.assertIn("host.massremove", methods)
        self.assertIn("host.massadd", methods)
        self.assertLess(methods.index("host.massremove"), methods.index("host.massadd"))
        massremove_calls = [c[1] for c in self.state.calls if c[0] == "host.massremove"]
        massadd_calls = [c[1] for c in self.state.calls if c[0] == "host.massadd"]
        self.assertEqual(massremove_calls, [{"hostids": ["10113"], "templateids_clear": ["10096"]}])
        self.assertEqual(
            massadd_calls,
            [{"hosts": [{"hostid": "10113"}], "templates": [{"templateid": "10095"}]}],
        )

    def test_two_pass_preflight_blocks_duplicate_hosts_and_late_conflicts(self) -> None:
        self.state.hosts["10113"]["parentTemplates"].append(
            {"templateid": "10095", "host": "Template App HTTPS Service", "name": "Template App HTTPS Service"}
        )
        # Duplicate host: unlink first, link second
        for first, second in (
            ({"unlink_templates": ["Template App HTTPS Service"]}, {"templates": ["Template App HTTPS Service"]}),
            ({"templates": ["Template App HTTPS Service"]}, {"unlink_templates": ["Template App HTTPS Service"]}),
        ):
            self.state.calls.clear()
            dup_spec = [
                {"label": "web1-a", "host": SECRET_HOST, **first},
                {"label": "web1-b", "host": SECRET_HOST, **second},
            ]
            rc, out, raw = self._run(check=False, service_checks=dup_spec)
            self.assertNotEqual(rc, 0, raw)
            self.assertIn("duplicate host declaration", out.get("error", ""))
            self._assert_read_only_calls()

        # Valid host 1 + conflicting host 2: ZERO writes across the entire run
        self.state.calls.clear()
        mixed_spec = [
            {"label": "web1-bio", "host": SECRET_HOST, "unlink_templates": ["Template App HTTPS Service"]},
            {
                "label": "web2-bio",
                "host": SECRET_HOST_2,
                "templates": ["Template App HTTPS Service"],
                "unlink_templates": ["Template App HTTPS Service"],
            },
        ]
        rc, out, raw = self._run(check=False, service_checks=mixed_spec)
        self.assertNotEqual(rc, 0, raw)
        self.assertIn("both templates and unlink_templates", out.get("error", ""))
        self._assert_read_only_calls()

    def test_strict_list_and_entry_validation(self) -> None:
        # Top-level service_checks rejects falsy and non-list values
        for bad in ("", {}, False, 0, "web1"):
            self.state.calls.clear()
            rc, out, _ = self._run(service_checks=bad)
            self.assertNotEqual(rc, 0)
            self.assertIn("service_checks must be a list", out.get("error", ""))
            self._assert_read_only_calls()

        # Per-host templates / unlink_templates reject falsy non-lists, scalars, and invalid entries
        for field in ("templates", "unlink_templates"):
            for bad in ("", {}, False, 0, "Template App HTTPS Service"):
                self.state.calls.clear()
                spec = [{"label": "web1-bio", "host": SECRET_HOST, field: bad}]
                rc, out, _ = self._run(service_checks=spec)
                self.assertNotEqual(rc, 0)
                self.assertIn(f"{field} must be a list", out.get("error", ""))
                self._assert_read_only_calls()

            for bad_entry in ([""], ["   "], [123]):
                self.state.calls.clear()
                spec = [{"label": "web1-bio", "host": SECRET_HOST, field: bad_entry}]
                rc, out, _ = self._run(service_checks=spec)
                self.assertNotEqual(rc, 0)
                self.assertIn("invalid", out.get("error", ""))
                self._assert_read_only_calls()


if __name__ == "__main__":
    unittest.main()
