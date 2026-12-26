#!/usr/bin/env python3
"""Unit tests for files/reconcile_router_ha.py."""

from __future__ import annotations

import http.server
import json
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from typing import Any, Dict, List

SCRIPT = Path(__file__).parent / "files" / "reconcile_router_ha.py"


class FakeZabbixState:
    def __init__(self) -> None:
        self.next_item = 100
        self.next_trigger = 200
        self.groups: List[Dict[str, Any]] = [{"groupid": "10", "name": "NetBox/test-bgy"}]
        self.hosts: List[Dict[str, Any]] = [
            {
                "hostid": "1",
                "host": "router-1.example.invalid",
                "status": "0",
                "flags": "0",
                "groupids": ["10"],
                "interfaces": [{"interfaceid": "11", "type": "1", "main": "1"}],
            },
            {
                "hostid": "2",
                "host": "router-2.example.invalid",
                "status": "0",
                "flags": "0",
                "groupids": ["10"],
                "interfaces": [{"interfaceid": "12", "type": "1", "main": "1"}],
            },
            {
                "hostid": "3",
                "host": "guest-1.example.invalid",
                "status": "0",
                "flags": "0",
                "groupids": ["10"],
                "interfaces": [{"interfaceid": "13", "type": "1", "main": "1"}],
            },
        ]
        self.items: List[Dict[str, Any]] = [
            {"itemid": "1", "hostid": "1", "key_": "agent.ping", "status": "0"},
            {"itemid": "2", "hostid": "2", "key_": "agent.ping", "status": "0"},
        ]
        self.triggers: List[Dict[str, Any]] = [
            {
                "triggerid": "50",
                "description": "Zabbix agent on {HOST.NAME} is unreachable for 5 minutes",
                "expression": "nodata(/guest-1.example.invalid/agent.ping,5m)=1",
                "priority": "3",
                "status": "0",
                "inherited": False,
                "flags": "0",
                "templateid": "100",
                "hosts": [{"hostid": "3"}],
                "dependencies": [{"triggerid": "999"}],
            }
        ]
        self.calls: List[Dict[str, Any]] = []
        self.fail_on_update_call: Optional[int] = None
        self._update_calls = 0

    def handle(self, method: str, params: Dict[str, Any]) -> Any:
        if method == "user.login":
            return "sess-tok"
        if method == "user.logout":
            return True
        if method == "hostgroup.get":
            names = set(params.get("filter", {}).get("name", []))
            return [g for g in self.groups if g["name"] in names]
        if method == "host.get":
            res = self.hosts
            if "groupids" in params:
                gset = set(params["groupids"])
                res = [h for h in res if gset.intersection(h["groupids"])]
            if "host" in params.get("filter", {}):
                hset = set(params["filter"]["host"])
                res = [h for h in res if h["host"] in hset]
            return res
        if method == "item.get":
            hset = set(params.get("hostids", []))
            kset = set(params.get("filter", {}).get("key_", []))
            return [
                it for it in self.items if it["hostid"] in hset and (not kset or it["key_"] in kset)
            ]
        if method == "item.create":
            self.next_item += 1
            iid = str(self.next_item)
            rec = dict(params)
            rec["itemid"] = iid
            rec["type"] = str(rec["type"])
            rec["value_type"] = str(rec["value_type"])
            rec["status"] = str(rec["status"])
            self.items.append(rec)
            return {"itemids": [iid]}
        if method == "item.update":
            iid = str(params["itemid"])
            for it in self.items:
                if it["itemid"] == iid:
                    it.update({k: str(v) if k in {"type", "value_type", "status"} else v for k, v in params.items()})
                    return {"itemids": [iid]}
            raise ValueError("item missing")
        if method == "trigger.get":
            hset = set(params.get("hostids", []))
            res = [
                t
                for t in self.triggers
                if any(h["hostid"] in hset for h in t["hosts"])
                and (params.get("inherited") is not False or not t.get("inherited", False))
            ]
            return res
        if method == "trigger.create":
            self.next_trigger += 1
            tid = str(self.next_trigger)
            expr = params["expression"]
            matched_hosts = [
                {"hostid": h["hostid"]} for h in self.hosts if f"/{h['host']}/" in expr
            ]
            self.triggers.append(
                {
                    "triggerid": tid,
                    "description": params["description"],
                    "expression": expr,
                    "priority": str(params["priority"]),
                    "status": str(params["status"]),
                    "inherited": False,
                    "flags": "0",
                    "templateid": "0",
                    "hosts": matched_hosts,
                    "dependencies": list(params.get("dependencies", [])),
                }
            )
            return {"triggerids": [tid]}
        if method == "trigger.update":
            self._update_calls += 1
            if self.fail_on_update_call is not None and self._update_calls == self.fail_on_update_call:
                raise RuntimeError("injected update failure")
            tid = str(params["triggerid"])
            for t in self.triggers:
                if t["triggerid"] == tid:
                    for k, v in params.items():
                        if k in {"priority", "status"}:
                            t[k] = str(v)
                        elif k == "dependencies":
                            t[k] = list(v)
                        elif k != "triggerid":
                            t[k] = v
                    return {"triggerids": [tid]}
            raise ValueError("trigger missing")
        raise ValueError(f"unknown method {method}")


class FakeServer:
    def __init__(
        self,
        state: FakeZabbixState,
        *,
        redirect: bool = False,
        error_obj: Any = None,
        bool_id: bool = False,
    ) -> None:
        self.state = state
        self.redirect = redirect
        self.error_obj = error_obj
        self.bool_id = bool_id

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                req = json.loads(self.rfile.read(length).decode("utf-8"))
                state.calls.append(req)
                if redirect:
                    self.send_response(302)
                    self.send_header("Location", "http://127.0.0.1:9/evil")
                    self.end_headers()
                    return
                resp_id = True if bool_id else req["id"]
                if error_obj is not None:
                    resp = {"jsonrpc": "2.0", "id": resp_id, "error": error_obj}
                else:
                    try:
                        result = state.handle(req["method"], req.get("params", {}))
                        resp = {"jsonrpc": "2.0", "id": resp_id, "result": result}
                    except RuntimeError:
                        resp = {"jsonrpc": "2.0", "id": resp_id, "error": {"code": -32500, "message": "boom"}}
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

    def __enter__(self) -> "FakeServer":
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


class ReconcileRouterHATests(unittest.TestCase):
    def test_single_router_dry_run_apply_idempotent_and_preserves_existing_dep(self) -> None:
        state = FakeZabbixState()
        site = {
            "label": "BGY",
            "host_group": "NetBox/test-bgy",
            "routers": [{"host": "router-1.example.invalid", "monitor_netbird_status": False}],
            "configure_dependencies": True,
            "dependent_trigger_description": "Zabbix agent on {HOST.NAME} is unreachable for 5 minutes",
        }
        with FakeServer(state) as srv:
            dry = run_script({"api_url": srv.url, "auth_token": "tok", "validate_certs": False, "check_mode": True, "router_ha": [site]})
            self.assertEqual(dry.returncode, 0, dry.stdout)
            self.assertEqual(
                json.loads(dry.stdout),
                {
                    "changed": True,
                    "sites": 1,
                    "items_created": 0,
                    "items_updated": 0,
                    "triggers_created": 1,
                    "triggers_updated": 0,
                    "dependencies_added": 1,
                },
            )
            self.assertNotIn("router-1.example.invalid", dry.stdout)
            self.assertEqual(len(state.triggers), 1)

            app = run_script({"api_url": srv.url, "auth_token": "tok", "validate_certs": False, "check_mode": False, "router_ha": [site]})
            self.assertEqual(app.returncode, 0, app.stdout)
            self.assertTrue(json.loads(app.stdout)["changed"])
            guest_deps = [d["triggerid"] for d in state.triggers[0]["dependencies"]]
            self.assertIn("999", guest_deps)
            self.assertIn("201", guest_deps)

            idem = run_script({"api_url": srv.url, "auth_token": "tok", "validate_certs": False, "check_mode": False, "router_ha": [site]})
            self.assertEqual(idem.returncode, 0, idem.stdout)
            self.assertFalse(json.loads(idem.stdout)["changed"])

    def test_two_router_ha_with_netbird_status_and_degraded_dependency(self) -> None:
        state = FakeZabbixState()
        site = {
            "label": "LGU",
            "host_group": "NetBox/test-bgy",
            "routers": [
                {"host": "router-1.example.invalid", "monitor_netbird_status": True},
                {"host": "router-2.example.invalid", "monitor_netbird_status": True},
            ],
            "configure_dependencies": False,
        }
        with FakeServer(state) as srv:
            res = run_script({"api_url": srv.url, "auth_token": "tok", "validate_certs": False, "check_mode": False, "router_ha": [site]})
            self.assertEqual(res.returncode, 0, res.stdout)
            out = json.loads(res.stdout)
            self.assertEqual(out["items_created"], 2)
            self.assertEqual(out["triggers_created"], 4)  # 2 per-router + all-offline + degraded
            by_desc = {t["description"]: t for t in state.triggers}
            all_tr = by_desc["All LGU NetBird routing peers are offline"]
            deg_tr = by_desc["LGU NetBird routing HA degraded (routing peer offline)"]
            self.assertIn(" and ", all_tr["expression"])
            self.assertIn(" or ", deg_tr["expression"])
            self.assertEqual(deg_tr["dependencies"], [{"triggerid": all_tr["triggerid"]}])
            self.assertEqual(len(all_tr["hosts"]), 2)
            nb_triggers = [t for t in state.triggers if t["description"] == "NetBird daemon disconnected on {HOST.NAME}"]
            self.assertEqual(len(nb_triggers), 2)
            for t in nb_triggers:
                self.assertEqual(t["priority"], "3")
                self.assertEqual(t["dependencies"], [{"triggerid": all_tr["triggerid"]}])

            idem = run_script({"api_url": srv.url, "auth_token": "tok", "validate_certs": False, "check_mode": False, "router_ha": [site]})
            self.assertEqual(idem.returncode, 0, idem.stdout)
            self.assertFalse(json.loads(idem.stdout)["changed"])

    def test_cross_site_dependency_aggregation_preserves_all_deps(self) -> None:
        state = FakeZabbixState()
        sites = [
            {
                "label": "SITE-A",
                "host_group": "NetBox/test-bgy",
                "routers": [{"host": "router-1.example.invalid", "monitor_netbird_status": False}],
                "configure_dependencies": True,
                "dependent_trigger_description": "Zabbix agent on {HOST.NAME} is unreachable for 5 minutes",
            },
            {
                "label": "SITE-B",
                "host_group": "NetBox/test-bgy",
                "routers": [{"host": "router-2.example.invalid", "monitor_netbird_status": False}],
                "configure_dependencies": True,
                "dependent_trigger_description": "Zabbix agent on {HOST.NAME} is unreachable for 5 minutes",
            },
        ]
        with FakeServer(state) as srv:
            res = run_script({"api_url": srv.url, "auth_token": "tok", "validate_certs": False, "router_ha": sites})
            self.assertEqual(res.returncode, 0, res.stdout)
            out = json.loads(res.stdout)
            self.assertEqual(out["dependencies_added"], 2)
            dep_ids = {d["triggerid"] for d in state.triggers[0]["dependencies"]}
            self.assertEqual(dep_ids, {"999", "201", "202"})
            update_calls = [c for c in state.calls if c["method"] == "trigger.update"]
            self.assertEqual(len(update_calls), 1)

    def test_overlapping_router_and_disabled_router_refused(self) -> None:
        state = FakeZabbixState()
        overlap = [
            {"label": "A", "host_group": "NetBox/test-bgy", "routers": [{"host": "router-1.example.invalid"}]},
            {"label": "B", "host_group": "NetBox/test-bgy", "routers": [{"host": "router-1.example.invalid"}]},
        ]
        with FakeServer(state) as srv:
            res = run_script({"api_url": srv.url, "auth_token": "tok", "validate_certs": False, "router_ha": overlap})
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("overlapping router host", json.loads(res.stdout)["error"])

        state.hosts[0]["status"] = "1"
        with FakeServer(state) as srv:
            res = run_script(
                {
                    "api_url": srv.url,
                    "auth_token": "tok",
                    "validate_certs": False,
                    "router_ha": [{"label": "secret.example.invalid", "host_group": "NetBox/test-bgy", "routers": [{"host": "router-1.example.invalid"}]}],
                }
            )
            self.assertNotEqual(res.returncode, 0)
            out = json.loads(res.stdout)
            self.assertIn("enabled (status=0)", out["error"])
            self.assertNotIn("secret.example.invalid", out["error"])
            self.assertFalse(out["changed"])

    def test_malformed_deps_discovered_trigger_window_bool_id_and_partial_failure(self) -> None:
        state = FakeZabbixState()
        state.triggers[0]["dependencies"] = [{"triggerid": "bad"}]
        site = {
            "label": "BGY",
            "host_group": "NetBox/test-bgy",
            "routers": [{"host": "router-1.example.invalid"}],
            "configure_dependencies": True,
            "dependent_trigger_description": "Zabbix agent on {HOST.NAME} is unreachable for 5 minutes",
        }
        with FakeServer(state) as srv:
            res = run_script({"api_url": srv.url, "auth_token": "tok", "validate_certs": False, "router_ha": [site]})
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("invalid triggerid", json.loads(res.stdout)["error"])
            self.assertFalse(any(c["method"] == "trigger.create" for c in state.calls))

        # Discovered downstream trigger (flags=4) must be skipped.
        state = FakeZabbixState()
        state.triggers[0]["flags"] = "4"
        with FakeServer(state) as srv:
            res = run_script({"api_url": srv.url, "auth_token": "tok", "validate_certs": False, "router_ha": [site]})
            self.assertEqual(res.returncode, 0, res.stdout)
            self.assertEqual(json.loads(res.stdout)["dependencies_added"], 0)

        # Window < 30s must be refused.
        short_site = dict(site, nodata_window="10s")
        res = run_script({"api_url": "https://127.0.0.1/api_jsonrpc.php", "auth_token": "tok", "router_ha": [short_site]})
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("at least 30s", json.loads(res.stdout)["error"])

        # Boolean JSON-RPC response id must be rejected.
        state = FakeZabbixState()
        with FakeServer(state, bool_id=True) as srv:
            res = run_script({"api_url": srv.url, "auth_token": "tok", "validate_certs": False, "router_ha": [site]})
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("mismatched JSON-RPC envelope", json.loads(res.stdout)["error"])

        # Failure after creating triggers must report changed: true.
        state = FakeZabbixState()
        state.fail_on_update_call = 1
        with FakeServer(state) as srv:
            res = run_script({"api_url": srv.url, "auth_token": "tok", "validate_certs": False, "router_ha": [site]})
            self.assertNotEqual(res.returncode, 0)
            self.assertTrue(json.loads(res.stdout)["changed"])

    def test_duplicate_trigger_refused(self) -> None:
        state = FakeZabbixState()
        for tid in ("301", "302"):
            state.triggers.append(
                {
                    "triggerid": tid,
                    "description": "All BGY NetBird routing peers are offline",
                    "expression": "nodata(/router-1.example.invalid/agent.ping,5m)=1",
                    "priority": "4",
                    "status": "0",
                    "inherited": False,
                    "hosts": [{"hostid": "1"}],
                    "dependencies": [],
                }
            )
        site = {
            "label": "BGY",
            "host_group": "NetBox/test-bgy",
            "routers": [{"host": "router-1.example.invalid", "monitor_netbird_status": False}],
        }
        with FakeServer(state) as srv:
            res = run_script({"api_url": srv.url, "auth_token": "tok", "validate_certs": False, "router_ha": [site]})
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("duplicate matching triggers", json.loads(res.stdout)["error"])

    def test_invalid_inputs_url_redirect_and_sanitization(self) -> None:
        state = FakeZabbixState()
        for bad_url in ("http://example.invalid/api_jsonrpc.php", "file:///etc/passwd", "https://u:p@127.0.0.1/api_jsonrpc.php"):
            with self.subTest(bad_url=bad_url):
                res = run_script({"api_url": bad_url, "auth_token": "tok", "router_ha": []})
                self.assertNotEqual(res.returncode, 0)
                self.assertIn("api_url", json.loads(res.stdout)["error"])
        with FakeServer(state, redirect=True) as srv:
            res = run_script(
                {
                    "api_url": srv.url,
                    "auth_token": "tok",
                    "validate_certs": False,
                    "router_ha": [{"label": "BGY", "host_group": "NetBox/test-bgy", "routers": [{"host": "router-1.example.invalid"}]}],
                }
            )
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("redirect", json.loads(res.stdout)["error"])
        sentinel = "SENTINEL-HOST-SECRET"
        with FakeServer(state, error_obj={"code": -32500, "message": sentinel, "data": sentinel}) as srv:
            res = run_script(
                {
                    "api_url": srv.url,
                    "auth_token": "tok",
                    "validate_certs": False,
                    "router_ha": [{"label": "BGY", "host_group": "NetBox/test-bgy", "routers": [{"host": "router-1.example.invalid"}]}],
                }
            )
            self.assertNotEqual(res.returncode, 0)
            self.assertNotIn(sentinel, res.stdout)
            self.assertIn("code=-32500", json.loads(res.stdout)["error"])

    def test_password_login_logs_out(self) -> None:
        state = FakeZabbixState()
        with FakeServer(state) as srv:
            res = run_script(
                {
                    "api_url": srv.url,
                    "username": "Admin",
                    "password": "secret",
                    "validate_certs": False,
                    "router_ha": [{"label": "BGY", "host_group": "NetBox/test-bgy", "routers": [{"host": "router-1.example.invalid"}]}],
                }
            )
            self.assertEqual(res.returncode, 0, res.stdout)
            methods = [c["method"] for c in state.calls]
            self.assertEqual(methods[0], "user.login")
            self.assertEqual(methods[-1], "user.logout")


if __name__ == "__main__":
    unittest.main()
