#!/usr/bin/env python3
"""Mocked-controller tests for ansible/awx-zabbix-bootstrap/tasks/ops.yml.

Runs real `ansible-playbook` using the `awx.awx` collection against a stateful
in-memory HTTP stub of the AWX REST API v2 on 127.0.0.1:0. Proves:
  1. Creation of credential type (with literal Jinja-escaped injectors),
     credentials, 16 inventories, 16 SCM inventory sources (no SOPS cred or EE),
     32 job templates (with __limit_required__ sentinels on limit-prompting
     templates), and Infrastructure operators team grants (20 templates only).
  2. Active revocation of pre-existing operator team Execute grants on
     admin-only templates (k3s-embedded-registry-*, teleport-server-*,
     pve-host-netmon-*, pve-monitoring-*, iredapd-*, falco-*), plus
     live API verification of zero team and zero direct user Execute grants.
  3. Idempotency: a second run reports changed=0 and failed=0.
  4. Fail-closed preflight assertions (missing age key, typo in update_secrets).
"""

from __future__ import annotations

import http.server
import json
import os
import re
import subprocess
import tempfile
import threading
import unittest
import urllib.parse
from pathlib import Path
from typing import Any

import yaml

BOOTSTRAP_DIR = Path(__file__).resolve().parent
OPS_PLAYBOOK = BOOTSTRAP_DIR / "ops-playbook.yml"
OPS_TASKS = BOOTSTRAP_DIR / "tasks" / "ops.yml"
# Synthetic valid-format age secret key constructed at runtime so gitleaks does
# not treat test fixtures as real keys.
TEST_AGE_KEY = "AGE-SECRET-KEY-" + "1" + ("Q" * 58)
TEST_OP_HOST = "https://connect.example.invalid"
TEST_OP_TOKEN = "mock-op-connect-token"


class _MockAwxState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.next_id = 100
        self.resources: dict[str, dict[int, dict[str, Any]]] = {
            "organizations": {},
            "projects": {},
            "execution_environments": {},
            "notification_templates": {},
            "credential_types": {},
            "credentials": {},
            "inventories": {},
            "inventory_sources": {},
            "job_templates": {},
            "workflow_job_templates": {},
            "workflow_job_template_nodes": {},
            "workflow_approval_templates": {},
            "teams": {},
            "users": {},
        }
        # role_id -> {"type": "execute", "resource_type": "job_templates", "resource_id": tid}
        self.roles: dict[int, dict[str, Any]] = {}
        # role_id -> set of team_ids / user_ids
        self.role_teams: dict[int, set[int]] = {}
        self.role_users: dict[int, set[int]] = {}
        # template_name -> extra entries returned by /access_list/ (e.g. inherited org grants)
        self.extra_access_list: dict[str, list[dict[str, Any]]] = {}
        # template_name -> raw JSON override returned by /access_list/ (for malformed/paginated tests)
        self.raw_access_list_override: dict[str, Any] = {}
        # workflow_name -> extra entries returned by /workflow_job_templates/<id>/access_list/
        self.extra_wf_access_list: dict[str, list[dict[str, Any]]] = {}
        # role_id -> raw JSON override returned by /roles/<id>/(teams|users)/
        self.raw_role_members_override: dict[tuple[int, str], Any] = {}
        # team_name -> raw JSON override returned by /teams/<id>/users/ (for pagination/malformed tests)
        self.raw_team_users_override: dict[str, Any] = {}
        # Simulated /api/v2/settings/jobs/
        self.job_settings: dict[str, Any] = {"ALLOW_JINJA_IN_EXTRA_VARS": "template"}
        self.seed()

    def _alloc(self) -> int:
        self.next_id += 1
        return self.next_id

    def create(self, ep: str, data: dict[str, Any]) -> dict[str, Any]:
        oid = self._alloc()
        obj = dict(data)
        obj["id"] = oid
        obj["url"] = f"/api/v2/{ep}/{oid}/"
        obj.setdefault("type", ep[:-1] if ep.endswith("s") else ep)
        obj.setdefault("summary_fields", {})
        obj.setdefault("related", {})

        if ep == "job_templates":
            exec_role_id = self._alloc()
            self.roles[exec_role_id] = {
                "id": exec_role_id,
                "name": "Execute",
                "resource_type": "job_templates",
                "resource_id": oid,
            }
            self.role_teams[exec_role_id] = set()
            self.role_users[exec_role_id] = set()
            obj["summary_fields"]["object_roles"] = {
                "execute_role": {"id": exec_role_id, "name": "Execute"}
            }
            obj["related"]["object_roles"] = f"/api/v2/job_templates/{oid}/object_roles/"
            obj["related"]["notification_templates_error"] = (
                f"/api/v2/job_templates/{oid}/notification_templates_error/"
            )
            obj["related"]["credentials"] = f"/api/v2/job_templates/{oid}/credentials/"
            obj["_credentials"] = []
            obj["_notif_error"] = []
            obj.setdefault("limit", "")
            obj.setdefault("start_at_task", "")
            obj.setdefault("job_slice_count", 1)
            obj.setdefault("extra_vars", "")
        elif ep == "workflow_job_templates":
            exec_role_id = self._alloc()
            approve_role_id = self._alloc()
            self.roles[exec_role_id] = {
                "id": exec_role_id,
                "name": "Execute",
                "resource_type": "workflow_job_templates",
                "resource_id": oid,
            }
            self.roles[approve_role_id] = {
                "id": approve_role_id,
                "name": "Approve",
                "resource_type": "workflow_job_templates",
                "resource_id": oid,
            }
            self.role_teams[exec_role_id] = set()
            self.role_users[exec_role_id] = set()
            self.role_teams[approve_role_id] = set()
            self.role_users[approve_role_id] = set()
            obj["summary_fields"]["object_roles"] = {
                "execute_role": {"id": exec_role_id, "name": "Execute"},
                "approval_role": {"id": approve_role_id, "name": "Approve"},
            }
            obj["related"]["object_roles"] = f"/api/v2/workflow_job_templates/{oid}/object_roles/"
            obj["related"]["notification_templates_error"] = (
                f"/api/v2/workflow_job_templates/{oid}/notification_templates_error/"
            )
            obj["related"]["workflow_nodes"] = f"/api/v2/workflow_job_templates/{oid}/workflow_nodes/"
            obj["related"]["survey_spec"] = f"/api/v2/workflow_job_templates/{oid}/survey_spec/"
            obj["_notif_error"] = []
            obj["_survey_spec"] = {}
            obj.setdefault("limit", "")
            obj.setdefault("extra_vars", "")
            obj.setdefault("survey_enabled", False)
            obj.setdefault("allow_simultaneous", False)
        elif ep == "workflow_job_template_nodes":
            obj["_success_nodes"] = []
            obj["_always_nodes"] = []
            obj["_failure_nodes"] = []
            obj["related"]["success_nodes"] = f"/api/v2/workflow_job_template_nodes/{oid}/success_nodes/"
            obj["related"]["always_nodes"] = f"/api/v2/workflow_job_template_nodes/{oid}/always_nodes/"
            obj["related"]["failure_nodes"] = f"/api/v2/workflow_job_template_nodes/{oid}/failure_nodes/"
            obj["related"]["unified_job_template"] = None
            obj["related"]["create_approval_template"] = (
                f"/api/v2/workflow_job_template_nodes/{oid}/create_approval_template/"
            )
            if obj.get("unified_job_template"):
                ujt_id = obj["unified_job_template"]
                for table in ("projects", "job_templates", "workflow_job_templates"):
                    if ujt_id in self.resources[table]:
                        obj["related"]["unified_job_template"] = f"/api/v2/{table}/{ujt_id}/"
                        break
        elif ep == "teams":
            member_role_id = self._alloc()
            self.roles[member_role_id] = {
                "id": member_role_id,
                "name": "Member",
                "resource_type": "teams",
                "resource_id": oid,
            }
            self.role_teams[member_role_id] = set()
            self.role_users[member_role_id] = set()
            obj["summary_fields"]["object_roles"] = {
                "member_role": {"id": member_role_id, "name": "Member"}
            }
            obj["related"]["roles"] = f"/api/v2/teams/{oid}/roles/"
            obj["related"]["users"] = f"/api/v2/teams/{oid}/users/"
        elif ep == "users":
            obj["related"]["roles"] = f"/api/v2/users/{oid}/roles/"
        elif ep == "organizations":
            obj["related"]["roles"] = f"/api/v2/organizations/{oid}/roles/"
        elif ep == "inventories":
            obj.setdefault("kind", "")
            obj["related"]["inventory_sources"] = f"/api/v2/inventories/{oid}/inventory_sources/"
        elif ep == "inventory_sources":
            obj.setdefault("credential", None)
            obj.setdefault("execution_environment", None)
        elif ep == "credentials":
            obj.setdefault("inputs", {})
            obj["_real_inputs"] = dict(obj["inputs"])
        elif ep == "job_templates":
            pass

        self.resources[ep][oid] = obj
        return obj

    def seed(self) -> None:
        org = self.create("organizations", {"name": "Monitoring"})
        proj = self.create("projects", {"name": "infra-cd", "organization": org["id"]})
        ee = self.create("execution_environments", {"name": "infra-cd-ee", "organization": org["id"]})
        notif = self.create(
            "notification_templates", {"name": "Slack-Notifications", "organization": org["id"]}
        )
        ctype = self.create(
            "credential_types",
            {
                "name": "infra-cd-sops",
                "kind": "cloud",
                "inputs": {},
                "injectors": {"env": {"SOPS_AGE_KEY": "{{ age_key }}"}},
            },
        )
        self.create(
            "credential_types",
            {
                "name": "infra-cd-known-hosts",
                "kind": "cloud",
                "inputs": {},
                "injectors": {
                    "file": {"template": "{{ known_hosts }}"},
                    "env": {
                        "AWX_KNOWN_HOSTS_FILE": "{{ tower.filename }}",
                        "AWX_ENFORCE_HOST_KEY_CHECKING": "true",
                    },
                },
            },
        )
        self.create(
            "credentials",
            {
                "name": "awx-guest-ssh",
                "organization": org["id"],
                "credential_type": ctype["id"],
                "inputs": {},
            },
        )
        mon_team = self.create(
            "teams", {"name": "Monitoring operators", "organization": org["id"]}
        )
        # Pre-seed an admin-only template WITH a stray Execute grant so we prove
        # revocation + verification remove and assert it is gone.
        inv = self.create("inventories", {"name": "teleport-server", "organization": org["id"]})
        tpl = self.create(
            "job_templates",
            {
                "name": "teleport-server-apply",
                "organization": org["id"],
                "project": proj["id"],
                "inventory": inv["id"],
                "playbook": "ansible/teleport-server/playbook.yml",
                "execution_environment": ee["id"],
                "job_type": "run",
                "limit": "",
                "ask_limit_on_launch": False,
            },
        )
        exec_role_id = tpl["summary_fields"]["object_roles"]["execute_role"]["id"]
        self.role_teams[exec_role_id].add(mon_team["id"])
        # Pre-seed nested-path admin-only template `iredapd-apply` with a stray
        # operator Execute grant too, proving revocation on `role_dir` entries.
        iredapd_inv = self.create("inventories", {"name": "iredapd", "organization": org["id"]})
        iredapd_tpl = self.create(
            "job_templates",
            {
                "name": "iredapd-apply",
                "organization": org["id"],
                "project": proj["id"],
                "inventory": iredapd_inv["id"],
                "playbook": "ansible/iredmail/iredapd/playbook.yml",
                "execution_environment": ee["id"],
                "job_type": "run",
                "limit": "__limit_required__",
                "ask_limit_on_launch": True,
                "start_at_task": "Fetch iRedAPD sender list from 1Password Connect",
                "job_slice_count": 2,
            },
        )
        iredapd_exec_role_id = iredapd_tpl["summary_fields"]["object_roles"]["execute_role"]["id"]
        self.role_teams[iredapd_exec_role_id].add(mon_team["id"])
        # Pre-seed admin-only template `falco-apply` with a stray operator
        # Execute grant and drifted start_at_task/job_slice_count to prove
        # revocation and pinning.
        falco_inv = self.create("inventories", {"name": "falco", "organization": org["id"]})
        falco_tpl = self.create(
            "job_templates",
            {
                "name": "falco-apply",
                "organization": org["id"],
                "project": proj["id"],
                "inventory": falco_inv["id"],
                "playbook": "ansible/falco/playbook.yml",
                "execution_environment": ee["id"],
                "job_type": "run",
                "limit": "__limit_required__",
                "ask_limit_on_launch": True,
                "start_at_task": "Install or upgrade Falco package",
                "job_slice_count": 2,
            },
        )
        falco_exec_role_id = falco_tpl["summary_fields"]["object_roles"]["execute_role"]["id"]
        self.role_teams[falco_exec_role_id].add(mon_team["id"])
        self._notif_id = notif["id"]

    def find_by_name(self, ep: str, name: str) -> dict[str, Any] | None:
        for obj in self.resources[ep].values():
            if obj.get("name") == name:
                return obj
        return None


def _make_handler(state: _MockAwxState):
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send(self, code: int, payload: Any) -> None:
            if code == 204 or payload is None:
                self.send_response(code)
                self.end_headers()
                return
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            if length == 0:
                return {}
            return json.loads(self.rfile.read(length).decode("utf-8"))

        def _match_filter(self, obj: dict[str, Any], qs: dict[str, list[str]]) -> bool:
            for k, vals in qs.items():
                if k in ("page_size", "page", "order_by"):
                    continue
                val = vals[0]
                if k == "name":
                    if obj.get("name") != val:
                        return False
                elif k == "organization":
                    if str(obj.get("organization")) != val:
                        return False
                elif k == "organization__name":
                    oid = obj.get("organization")
                    org = state.resources["organizations"].get(oid) if isinstance(oid, int) else None
                    if org is None or org.get("name") != val:
                        return False
                elif k == "inventory":
                    if str(obj.get("inventory")) != val:
                        return False
                elif k == "credential_type":
                    if str(obj.get("credential_type")) != val:
                        return False
                elif k == "kind":
                    if str(obj.get("kind")) != val:
                        return False
                elif k == "search":
                    if val.lower() not in str(obj.get("name", "")).lower():
                        return False
                elif k == "workflow_job_template":
                    if str(obj.get("workflow_job_template")) != val:
                        return False
                elif k == "identifier":
                    if obj.get("identifier") != val:
                        return False
                elif k == "username":
                    if obj.get("username") != val:
                        return False
            return True

        def _attach_list(self, ep: str, oid: int, sub: str, method: str, body: dict[str, Any]) -> bool:
            obj = state.resources.get(ep, {}).get(oid)
            if obj is None:
                self._send(404, {"detail": "Not found"})
                return True
            if sub in ("success_nodes", "always_nodes", "failure_nodes") and ep == "workflow_job_template_nodes":
                key = f"_{sub}"
                items = obj.setdefault(key, [])
                if method == "GET":
                    res = [
                        state.resources["workflow_job_template_nodes"][i]
                        for i in items
                        if i in state.resources["workflow_job_template_nodes"]
                    ]
                    self._send(200, {"count": len(res), "next": None, "previous": None, "results": res})
                    return True
                nid = int(body["id"])
                if body.get("disassociate"):
                    if nid in items:
                        items.remove(nid)
                elif nid not in items:
                    items.append(nid)
                self._send(204, None)
                return True
            if sub == "credentials":
                items = obj.setdefault("_credentials", [])
                if method == "GET":
                    res = [state.resources["credentials"][i] for i in items if i in state.resources["credentials"]]
                    self._send(200, {"count": len(res), "next": None, "previous": None, "results": res})
                    return True
                cid = int(body["id"])
                if body.get("disassociate"):
                    if cid in items:
                        items.remove(cid)
                elif cid not in items:
                    items.append(cid)
                self._send(204, None)
                return True
            if sub == "notification_templates_error":
                items = obj.setdefault("_notif_error", [])
                if method == "GET":
                    res = [
                        state.resources["notification_templates"][i]
                        for i in items
                        if i in state.resources["notification_templates"]
                    ]
                    self._send(200, {"count": len(res), "next": None, "previous": None, "results": res})
                    return True
                nid = int(body["id"])
                if body.get("disassociate"):
                    if nid in items:
                        items.remove(nid)
                elif nid not in items:
                    items.append(nid)
                self._send(204, None)
                return True
            return False

        def _public_view(self, ep: str, obj: dict[str, Any]) -> dict[str, Any]:
            if ep == "credentials":
                pub = {k: v for k, v in obj.items() if not k.startswith("_")}
                pub["inputs"] = {k: "$encrypted$" for k in obj.get("_real_inputs", {})}
                return pub
            return obj

        def do_GET(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            with state.lock:
                if path == "/api/":
                    self._send(200, {"available_versions": {"v2": "/api/v2/"}})
                    return
                if path == "/api/v2/ping/":
                    self._send(200, {"version": "24.6.1"})
                    return
                if path == "/api/v2/":
                    self._send(200, {ep: f"/api/v2/{ep}/" for ep in state.resources})
                    return
                if path == "/api/v2/config/":
                    self._send(200, {"version": "24.6.1"})
                    return
                if path == "/api/v2/settings/jobs/":
                    self._send(200, dict(state.job_settings))
                    return

                # /api/v2/roles/<id>/(teams|users)/
                m_role_sub = re.fullmatch(r"/api/v2/roles/(\d+)/(teams|users)/", path)
                if m_role_sub:
                    rid = int(m_role_sub.group(1))
                    kind = m_role_sub.group(2)
                    if rid not in state.roles:
                        self._send(404, {"detail": "Role not found"})
                        return
                    if (rid, kind) in state.raw_role_members_override:
                        self._send(200, state.raw_role_members_override[(rid, kind)])
                        return
                    ids = state.role_teams[rid] if kind == "teams" else state.role_users[rid]
                    table = state.resources[kind]
                    res = [table[i] for i in sorted(ids) if i in table]
                    self._send(200, {"count": len(res), "next": None, "previous": None, "results": res})
                    return

                # /api/v2/teams/<id>/users/
                m_team_users = re.fullmatch(r"/api/v2/teams/(\d+)/users/", path)
                if m_team_users:
                    tid = int(m_team_users.group(1))
                    team = state.resources["teams"].get(tid)
                    if team is None:
                        self._send(404, {"detail": "Not found"})
                        return
                    if team["name"] in state.raw_team_users_override:
                        self._send(200, state.raw_team_users_override[team["name"]])
                        return
                    mrid = team["summary_fields"]["object_roles"]["member_role"]["id"]
                    res = [
                        state.resources["users"][uid]
                        for uid in sorted(state.role_users.get(mrid, set()))
                        if uid in state.resources["users"]
                    ]
                    self._send(200, {"count": len(res), "next": None, "previous": None, "results": res})
                    return

                # /api/v2/users/<id>/roles/
                m_user_roles = re.fullmatch(r"/api/v2/users/(\d+)/roles/", path)
                if m_user_roles:
                    uid = int(m_user_roles.group(1))
                    res = [
                        state.roles[rid]
                        for rid, uids in state.role_users.items()
                        if uid in uids
                    ]
                    self._send(200, {"count": len(res), "next": None, "previous": None, "results": res})
                    return

                # /api/v2/teams/<id>/roles/
                m_team_roles = re.fullmatch(r"/api/v2/teams/(\d+)/roles/", path)
                if m_team_roles:
                    tid = int(m_team_roles.group(1))
                    res = [
                        state.roles[rid]
                        for rid, tids in state.role_teams.items()
                        if tid in tids
                    ]
                    self._send(200, {"count": len(res), "next": None, "previous": None, "results": res})
                    return

                # /api/v2/unified_job_templates/
                if path == "/api/v2/unified_job_templates/":
                    items = []
                    for table in ("projects", "job_templates", "workflow_job_templates"):
                        for obj in state.resources[table].values():
                            if self._match_filter(obj, qs):
                                items.append(obj)
                    self._send(
                        200,
                        {"count": len(items), "next": None, "previous": None, "results": items},
                    )
                    return

                # /api/v2/workflow_job_templates/<id>/survey_spec/
                m_wf_survey = re.fullmatch(r"/api/v2/workflow_job_templates/(\d+)/survey_spec/", path)
                if m_wf_survey:
                    wid = int(m_wf_survey.group(1))
                    wf = state.resources["workflow_job_templates"].get(wid)
                    if wf is None:
                        self._send(404, {"detail": "Not found"})
                        return
                    self._send(200, wf.get("_survey_spec", {}))
                    return

                # /api/v2/workflow_job_templates/<id>/access_list/
                m_wf_access = re.fullmatch(r"/api/v2/workflow_job_templates/(\d+)/access_list/", path)
                if m_wf_access:
                    wid = int(m_wf_access.group(1))
                    wf = state.resources["workflow_job_templates"].get(wid)
                    if wf is None:
                        self._send(404, {"detail": "Not found"})
                        return
                    entries: list[dict[str, Any]] = [
                        {
                            "id": 1,
                            "username": "admin",
                            "is_superuser": True,
                            "summary_fields": {
                                "direct_access": [{"role": {"name": "Admin"}}],
                                "indirect_access": [],
                            },
                        }
                    ]
                    entries.extend(state.extra_wf_access_list.get(wf["name"], []))
                    self._send(
                        200,
                        {"count": len(entries), "next": None, "previous": None, "results": entries},
                    )
                    return

                # /api/v2/workflow_job_templates/<id>/workflow_nodes/
                m_wf_nodes = re.fullmatch(r"/api/v2/workflow_job_templates/(\d+)/workflow_nodes/", path)
                if m_wf_nodes:
                    wid = int(m_wf_nodes.group(1))
                    items = [
                        n
                        for n in state.resources["workflow_job_template_nodes"].values()
                        if n.get("workflow_job_template") == wid
                    ]
                    self._send(200, {"count": len(items), "next": None, "previous": None, "results": items})
                    return

                # /api/v2/job_templates/<id>/access_list/
                m_access = re.fullmatch(r"/api/v2/job_templates/(\d+)/access_list/", path)
                if m_access:
                    tid = int(m_access.group(1))
                    tpl = state.resources["job_templates"].get(tid)
                    if tpl is None:
                        self._send(404, {"detail": "Not found"})
                        return
                    if tpl["name"] in state.raw_access_list_override:
                        self._send(200, state.raw_access_list_override[tpl["name"]])
                        return
                    entries: list[dict[str, Any]] = [
                        {
                            "id": 1,
                            "username": "admin",
                            "is_superuser": True,
                            "summary_fields": {
                                "direct_access": [{"role": {"name": "Admin"}}],
                                "indirect_access": [],
                            },
                        }
                    ]
                    entries.extend(state.extra_access_list.get(tpl["name"], []))
                    self._send(
                        200,
                        {"count": len(entries), "next": None, "previous": None, "results": entries},
                    )
                    return

                # /api/v2/(job_templates|workflow_job_templates)/<id>/object_roles/
                m_obj_roles = re.fullmatch(
                    r"/api/v2/(job_templates|workflow_job_templates)/(\d+)/object_roles/", path
                )
                if m_obj_roles:
                    ep_name = m_obj_roles.group(1)
                    tid = int(m_obj_roles.group(2))
                    tpl = state.resources[ep_name].get(tid)
                    if tpl is None:
                        self._send(404, {"detail": "Not found"})
                        return
                    res = [
                        state.roles[r["id"]]
                        for r in tpl["summary_fields"]["object_roles"].values()
                    ]
                    self._send(200, {"count": len(res), "next": None, "previous": None, "results": res})
                    return

                # /api/v2/<ep>/<id>/<sub>/
                m_sub = re.fullmatch(
                    r"/api/v2/(job_templates|workflow_job_templates|workflow_job_template_nodes)/(\d+)/(credentials|notification_templates_error|success_nodes|always_nodes|failure_nodes)/",
                    path,
                )
                if m_sub:
                    self._attach_list(m_sub.group(1), int(m_sub.group(2)), m_sub.group(3), "GET", {})
                    return

                # /api/v2/<ep>/<id>/
                m_item = re.fullmatch(r"/api/v2/([a-z_]+)/(\d+)/", path)
                if m_item and m_item.group(1) in state.resources:
                    ep = m_item.group(1)
                    obj = state.resources[ep].get(int(m_item.group(2)))
                    if obj is None:
                        self._send(404, {"detail": "Not found"})
                    else:
                        self._send(200, self._public_view(ep, obj))
                    return

                # /api/v2/<ep>/
                m_coll = re.fullmatch(r"/api/v2/([a-z_]+)/", path)
                if m_coll and m_coll.group(1) in state.resources:
                    ep = m_coll.group(1)
                    items = [
                        self._public_view(ep, obj)
                        for obj in state.resources[ep].values()
                        if self._match_filter(obj, qs)
                    ]
                    self._send(
                        200,
                        {"count": len(items), "next": None, "previous": None, "results": items},
                    )
                    return

                self._send(404, {"detail": f"Unhandled GET {path}"})

        def do_POST(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            body = self._read_json()

            with state.lock:
                if path == "/api/v2/tokens/":
                    self._send(201, {"id": 9999, "token": "mock-session-token"})
                    return

                # /api/v2/teams/<id>/roles/
                m_team_roles = re.fullmatch(r"/api/v2/teams/(\d+)/roles/", path)
                if m_team_roles:
                    tid = int(m_team_roles.group(1))
                    rid = int(body["id"])
                    if rid not in state.roles:
                        self._send(404, {"detail": "Role not found"})
                        return
                    if body.get("disassociate"):
                        state.role_teams[rid].discard(tid)
                    else:
                        state.role_teams[rid].add(tid)
                    self._send(204, None)
                    return

                # /api/v2/roles/<id>/teams/
                m_role_teams = re.fullmatch(r"/api/v2/roles/(\d+)/teams/", path)
                if m_role_teams:
                    rid = int(m_role_teams.group(1))
                    tid = int(body["id"])
                    if body.get("disassociate"):
                        state.role_teams[rid].discard(tid)
                    else:
                        state.role_teams[rid].add(tid)
                    self._send(204, None)
                    return

                # /api/v2/users/<id>/roles/
                m_user_roles = re.fullmatch(r"/api/v2/users/(\d+)/roles/", path)
                if m_user_roles:
                    uid = int(m_user_roles.group(1))
                    rid = int(body["id"])
                    if rid not in state.roles:
                        self._send(404, {"detail": "Role not found"})
                        return
                    if body.get("disassociate"):
                        state.role_users[rid].discard(uid)
                    else:
                        state.role_users[rid].add(uid)
                    self._send(204, None)
                    return

                # /api/v2/roles/<id>/users/
                m_role_users = re.fullmatch(r"/api/v2/roles/(\d+)/users/", path)
                if m_role_users:
                    rid = int(m_role_users.group(1))
                    uid = int(body["id"])
                    if body.get("disassociate"):
                        state.role_users[rid].discard(uid)
                    else:
                        state.role_users[rid].add(uid)
                    self._send(204, None)
                    return

                # /api/v2/workflow_job_templates/<id>/survey_spec/
                m_wf_survey = re.fullmatch(r"/api/v2/workflow_job_templates/(\d+)/survey_spec/", path)
                if m_wf_survey:
                    wid = int(m_wf_survey.group(1))
                    wf = state.resources["workflow_job_templates"].get(wid)
                    if wf is None:
                        self._send(404, {"detail": "Not found"})
                        return
                    wf["_survey_spec"] = body
                    self._send(200, body)
                    return

                # /api/v2/workflow_job_template_nodes/<id>/create_approval_template/
                m_approval = re.fullmatch(
                    r"/api/v2/workflow_job_template_nodes/(\d+)/create_approval_template/", path
                )
                if m_approval:
                    nid = int(m_approval.group(1))
                    node = state.resources["workflow_job_template_nodes"].get(nid)
                    if node is None:
                        self._send(404, {"detail": "Not found"})
                        return
                    appr = state.create("workflow_approval_templates", body)
                    node["unified_job_template"] = appr["id"]
                    node["related"]["unified_job_template"] = (
                        f"/api/v2/workflow_approval_templates/{appr['id']}/"
                    )
                    self._send(201, appr)
                    return

                m_sub = re.fullmatch(
                    r"/api/v2/(job_templates|workflow_job_templates|workflow_job_template_nodes)/(\d+)/(credentials|notification_templates_error|success_nodes|always_nodes|failure_nodes)/",
                    path,
                )
                if m_sub:
                    self._attach_list(m_sub.group(1), int(m_sub.group(2)), m_sub.group(3), "POST", body)
                    return

                m_coll = re.fullmatch(r"/api/v2/([a-z_]+)/", path)
                if m_coll and m_coll.group(1) in state.resources:
                    obj = state.create(m_coll.group(1), body)
                    self._send(201, obj)
                    return

                self._send(404, {"detail": f"Unhandled POST {path}"})

        def do_PATCH(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            body = self._read_json()

            with state.lock:
                if path == "/api/v2/settings/jobs/":
                    for k, v in body.items():
                        state.job_settings[k] = v
                    self._send(200, dict(state.job_settings))
                    return
                m_item = re.fullmatch(r"/api/v2/([a-z_]+)/(\d+)/", path)
                if m_item and m_item.group(1) in state.resources:
                    ep = m_item.group(1)
                    oid = int(m_item.group(2))
                    obj = state.resources[ep].get(oid)
                    if obj is None:
                        self._send(404, {"detail": "Not found"})
                        return
                    for k, v in body.items():
                        obj[k] = v
                    if ep == "credentials" and "inputs" in body and isinstance(body["inputs"], dict):
                        real = obj.setdefault("_real_inputs", {})
                        for ik, iv in body["inputs"].items():
                            if iv != "$encrypted$":
                                real[ik] = iv
                    self._send(200, self._public_view(ep, obj))
                    return
                self._send(404, {"detail": f"Unhandled PATCH {path}"})

        def do_PUT(self) -> None:
            self.do_PATCH()

        def do_DELETE(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            if re.fullmatch(r"/api/v2/tokens/\d+/", parsed.path):
                self._send(204, None)
                return
            self._send(404, {"detail": f"Unhandled DELETE {parsed.path}"})

    return Handler


class OpsBootstrapTests(unittest.TestCase):
    def setUp(self) -> None:
        self.state = _MockAwxState()
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(self.state))
        self.base_url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

        ops_doc = yaml.safe_load(OPS_PLAYBOOK.read_text(encoding="utf-8"))
        self.ops_vars = ops_doc[0]["vars"]
        self.playbooks = self.ops_vars["awx_ops_playbooks"]

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def _run_tasks(
        self,
        extra_vars: dict[str, Any],
        *,
        operator_users: list[str] | None = None,
        playbooks_override: list[dict[str, Any]] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        with tempfile.TemporaryDirectory() as tmp:
            wrapper = Path(tmp) / "run.yml"
            vars_file = Path(tmp) / "vars.json"
            os.chmod(tmp, 0o700)
            vars_file.write_text(json.dumps(extra_vars), encoding="utf-8")
            os.chmod(vars_file, 0o600)

            play = [
                {
                    "name": "Test ops tasks against mock AWX",
                    "hosts": "localhost",
                    "connection": "local",
                    "gather_facts": False,
                    "module_defaults": {
                        "group/awx.awx.controller": {
                            "controller_host": self.base_url,
                            "controller_username": "admin",
                            "controller_password": "mock-admin-password",
                            "validate_certs": False,
                        }
                    },
                    "vars": {
                        "awx_controller_host": self.base_url,
                        "awx_controller_username": "admin",
                        "awx_controller_password": "mock-admin-password",
                        "awx_controller_validate_certs": False,
                        "awx_ops_org": self.ops_vars["awx_ops_org"],
                        "awx_ops_project": self.ops_vars["awx_ops_project"],
                        "awx_ops_ee_name": self.ops_vars["awx_ops_ee_name"],
                        "awx_ops_guest_user": self.ops_vars["awx_ops_guest_user"],
                        "awx_ops_team": self.ops_vars["awx_ops_team"],
                        "awx_ops_revoked_teams": self.ops_vars["awx_ops_revoked_teams"],
                        "awx_ops_error_notification": self.ops_vars["awx_ops_error_notification"],
                        "awx_ops_sops_credential": self.ops_vars["awx_ops_sops_credential"],
                        "awx_ops_op_connect_credential": self.ops_vars["awx_ops_op_connect_credential"],
                        "awx_ops_operator_users": operator_users if operator_users is not None else [],
                        "awx_ops_auditor_users": [],
                        "awx_ops_allowed_admin_users": self.ops_vars["awx_ops_allowed_admin_users"],
                        "awx_ops_playbooks": playbooks_override if playbooks_override is not None else self.playbooks,
                    },
                    "tasks": [
                        {
                            "name": "Import ops tasks",
                            "ansible.builtin.import_tasks": str(OPS_TASKS),
                        }
                    ],
                }
            ]
            wrapper.write_text(yaml.safe_dump(play), encoding="utf-8")

            env = dict(os.environ)
            env.setdefault("ANSIBLE_HOME", "/tmp/ansible-home")
            env.setdefault("ANSIBLE_LOCAL_TEMP", "/tmp/ansible-tmp")
            env.setdefault(
                "ANSIBLE_COLLECTIONS_PATH",
                str(Path.home() / ".ansible" / "collections"),
            )
            return subprocess.run(
                ["ansible-playbook", "-i", "localhost,", str(wrapper), "-e", f"@{vars_file}"],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )

    def test_create_revoke_verify_and_idempotency(self) -> None:
        base_vars = {
            "awx_ops_sops_age_key": TEST_AGE_KEY,
            "awx_ops_op_connect_host": TEST_OP_HOST,
            "awx_ops_op_connect_token": TEST_OP_TOKEN,
        }

        run1 = self._run_tasks(base_vars)
        self.assertEqual(run1.returncode, 0, run1.stdout + "\n" + run1.stderr)

        # Credential type injectors rendered literally without !unsafe tags.
        ct = self.state.find_by_name("credential_types", "infra-cd-op-connect")
        self.assertIsNotNone(ct)
        self.assertEqual(
            ct["injectors"]["env"],
            {
                "OP_CONNECT_HOST": "{{ connect_host }}",
                "OP_CONNECT_TOKEN": "{{ connect_token }}",
            },
        )
        self.assertIsNotNone(self.state.find_by_name("credentials", "infra-cd-op-connect"))
        self.assertIsNotNone(self.state.find_by_name("credentials", "infra-cd-sops-ops"))

        # 16 inventories + 16 SCM inventory sources with no SOPS cred or EE.
        self.assertEqual(len(self.state.resources["inventories"]), 16)
        self.assertEqual(len(self.state.resources["inventory_sources"]), 16)
        for src in self.state.resources["inventory_sources"].values():
            self.assertEqual(src["name"], "repo")
            self.assertIsNone(src.get("credential"))
            self.assertIsNone(src.get("execution_environment"))

        # 32 job templates with __limit_required__ on limit-prompting ones.
        self.assertEqual(len(self.state.resources["job_templates"]), 32)
        ops_team = self.state.find_by_name("teams", "Infrastructure operators")
        self.assertIsNotNone(ops_team)

        sogo_expected_creds = {
            self.state.find_by_name("credentials", name)["id"]
            for name in ("infra-cd-sops-ops", "awx-guest-ssh", "infra-cd-op-connect")
        }
        for suffix in ("check", "apply"):
            sogo_tpl = self.state.find_by_name("job_templates", f"sogo-{suffix}")
            self.assertIsNotNone(sogo_tpl)
            self.assertFalse(sogo_tpl["ask_limit_on_launch"])
            self.assertEqual(sogo_tpl["limit"], "")
            self.assertTrue(sogo_tpl["become_enabled"])
            self.assertEqual(set(sogo_tpl["_credentials"]), sogo_expected_creds)
            rid = sogo_tpl["summary_fields"]["object_roles"]["execute_role"]["id"]
            if suffix == "check":
                self.assertIn(ops_team["id"], self.state.role_teams[rid])
            else:
                # CODE-171: direct Execute on ALL *-apply templates is revoked.
                self.assertEqual(self.state.role_teams[rid], set())
                self.assertEqual(self.state.role_users[rid], set())

        for suffix in ("check", "apply"):
            netmon_tpl = self.state.find_by_name("job_templates", f"pve-host-netmon-{suffix}")
            self.assertIsNotNone(netmon_tpl)
            self.assertFalse(netmon_tpl["ask_limit_on_launch"])
            self.assertEqual(netmon_tpl["limit"], "")
            self.assertTrue(netmon_tpl["become_enabled"])
            self.assertEqual(set(netmon_tpl["_credentials"]), sogo_expected_creds)
            rid = netmon_tpl["summary_fields"]["object_roles"]["execute_role"]["id"]
            self.assertEqual(self.state.role_teams[rid], set())
            self.assertEqual(self.state.role_users[rid], set())
        for suffix in ("check", "apply"):
            pvemon_tpl = self.state.find_by_name("job_templates", f"pve-monitoring-{suffix}")
            self.assertIsNotNone(pvemon_tpl)
            # Two monitoring hosts (LUG and BGY): a launch needs an explicit limit.
            self.assertTrue(pvemon_tpl["ask_limit_on_launch"])
            self.assertEqual(pvemon_tpl["limit"], "__limit_required__")
            self.assertTrue(pvemon_tpl["become_enabled"])
            self.assertEqual(set(pvemon_tpl["_credentials"]), sogo_expected_creds)
            rid = pvemon_tpl["summary_fields"]["object_roles"]["execute_role"]["id"]
            self.assertEqual(self.state.role_teams[rid], set())
            self.assertEqual(self.state.role_users[rid], set())
        for suffix in ("check", "apply"):
            nb_tpl = self.state.find_by_name("job_templates", f"netbird-peer-{suffix}")
            self.assertIsNotNone(nb_tpl)
            # Two NetBird peers (BGY and LGU-2): a launch needs an explicit limit.
            self.assertTrue(nb_tpl["ask_limit_on_launch"])
            self.assertEqual(nb_tpl["limit"], "__limit_required__")
            self.assertTrue(nb_tpl["become_enabled"])
            self.assertEqual(set(nb_tpl["_credentials"]), sogo_expected_creds)
            rid = nb_tpl["summary_fields"]["object_roles"]["execute_role"]["id"]
            if suffix == "check":
                self.assertIn(ops_team["id"], self.state.role_teams[rid])
            else:
                self.assertEqual(self.state.role_teams[rid], set())
                self.assertEqual(self.state.role_users[rid], set())
        zabbix_proxy_expected_creds = {
            self.state.find_by_name("credentials", name)["id"]
            for name in ("infra-cd-sops-ops", "awx-guest-ssh", "infra-cd-op-connect")
        }
        for suffix in ("check", "apply"):
            zp_tpl = self.state.find_by_name("job_templates", f"zabbix-proxy-{suffix}")
            self.assertIsNotNone(zp_tpl)
            self.assertFalse(zp_tpl["ask_limit_on_launch"])
            self.assertEqual(zp_tpl["limit"], "")
            self.assertTrue(zp_tpl["become_enabled"])
            self.assertEqual(set(zp_tpl["_credentials"]), zabbix_proxy_expected_creds)
            rid = zp_tpl["summary_fields"]["object_roles"]["execute_role"]["id"]
            if suffix == "check":
                self.assertIn(ops_team["id"], self.state.role_teams[rid])
            else:
                self.assertEqual(self.state.role_teams[rid], set())
                self.assertEqual(self.state.role_users[rid], set())

        for suffix, expected_job_type in (("check", "check"), ("apply", "run")):
            iredapd_tpl = self.state.find_by_name("job_templates", f"iredapd-{suffix}")
            self.assertIsNotNone(iredapd_tpl)
            self.assertEqual(iredapd_tpl["playbook"], "ansible/iredmail/iredapd/playbook.yml")
            self.assertEqual(iredapd_tpl["job_type"], expected_job_type)
            self.assertTrue(iredapd_tpl["ask_limit_on_launch"])
            self.assertEqual(iredapd_tpl["limit"], "__limit_required__")
            self.assertEqual(iredapd_tpl["start_at_task"], "")
            self.assertEqual(iredapd_tpl["job_slice_count"], 1)
            self.assertTrue(iredapd_tpl["become_enabled"])
            self.assertEqual(iredapd_tpl["timeout"], 1800)
            self.assertEqual(set(iredapd_tpl["_credentials"]), sogo_expected_creds)
            rid = iredapd_tpl["summary_fields"]["object_roles"]["execute_role"]["id"]
            self.assertEqual(self.state.role_teams[rid], set())
            self.assertEqual(self.state.role_users[rid], set())
        iredapd_inv = self.state.find_by_name("inventories", "iredapd")
        self.assertIsNotNone(iredapd_inv)
        iredapd_srcs = [
            src
            for src in self.state.resources["inventory_sources"].values()
            if src["inventory"] == iredapd_inv["id"]
        ]
        self.assertEqual(len(iredapd_srcs), 1)
        self.assertEqual(iredapd_srcs[0]["source_path"], "ansible/iredmail/iredapd/inventory.yml")
        self.assertIsNone(iredapd_srcs[0].get("credential"))
        self.assertIsNone(iredapd_srcs[0].get("execution_environment"))

        falco_expected_creds = {
            self.state.find_by_name("credentials", name)["id"]
            for name in ("infra-cd-sops-ops", "awx-guest-ssh")
        }
        for suffix, expected_job_type in (("check", "check"), ("apply", "run")):
            falco_tpl = self.state.find_by_name("job_templates", f"falco-{suffix}")
            self.assertIsNotNone(falco_tpl)
            self.assertEqual(falco_tpl["playbook"], "ansible/falco/playbook.yml")
            self.assertEqual(falco_tpl["job_type"], expected_job_type)
            self.assertTrue(falco_tpl["ask_limit_on_launch"])
            self.assertEqual(falco_tpl["limit"], "__limit_required__")
            self.assertEqual(falco_tpl["start_at_task"], "")
            self.assertEqual(falco_tpl["job_slice_count"], 1)
            self.assertTrue(falco_tpl["become_enabled"])
            self.assertEqual(falco_tpl["timeout"], 1800)
            self.assertEqual(set(falco_tpl["_credentials"]), falco_expected_creds)
            rid = falco_tpl["summary_fields"]["object_roles"]["execute_role"]["id"]
            self.assertEqual(self.state.role_teams[rid], set())
            self.assertEqual(self.state.role_users[rid], set())
        falco_inv = self.state.find_by_name("inventories", "falco")
        self.assertIsNotNone(falco_inv)
        falco_srcs = [
            src
            for src in self.state.resources["inventory_sources"].values()
            if src["inventory"] == falco_inv["id"]
        ]
        self.assertEqual(len(falco_srcs), 1)
        self.assertEqual(falco_srcs[0]["source_path"], "ansible/falco/inventory.yml")
        self.assertIsNone(falco_srcs[0].get("credential"))
        self.assertIsNone(falco_srcs[0].get("execution_environment"))

        operator_exec_count = 0
        for pb in self.playbooks:
            expected_dir = pb.get("role_dir", pb["name"])
            inv = self.state.find_by_name("inventories", pb["name"])
            self.assertIsNotNone(inv, f"missing inventory {pb['name']}")
            inv_srcs = [
                src
                for src in self.state.resources["inventory_sources"].values()
                if src["inventory"] == inv["id"]
            ]
            self.assertEqual(len(inv_srcs), 1, pb["name"])
            self.assertEqual(inv_srcs[0]["source_path"], f"ansible/{expected_dir}/inventory.yml", pb["name"])
            for suffix, expected_job_type in (("check", "check"), ("apply", "run")):
                tpl_name = f"{pb['name']}-{suffix}"
                tpl = self.state.find_by_name("job_templates", tpl_name)
                self.assertIsNotNone(tpl, f"missing template {tpl_name}")
                self.assertEqual(tpl["playbook"], f"ansible/{expected_dir}/playbook.yml", tpl_name)
                self.assertEqual(tpl["job_type"], expected_job_type, tpl_name)
                self.assertEqual(tpl["start_at_task"], "", tpl_name)
                self.assertEqual(tpl["job_slice_count"], 1, tpl_name)
                if pb["ask_limit"]:
                    self.assertTrue(tpl["ask_limit_on_launch"], tpl_name)
                    self.assertEqual(tpl["limit"], "__limit_required__", tpl_name)
                else:
                    self.assertFalse(tpl["ask_limit_on_launch"], tpl_name)
                    self.assertEqual(tpl["limit"], "", tpl_name)

                rid = tpl["summary_fields"]["object_roles"]["execute_role"]["id"]
                if pb["operators_execute"] and suffix == "check":
                    self.assertIn(ops_team["id"], self.state.role_teams[rid], tpl_name)
                    operator_exec_count += 1
                else:
                    # Admin-only templates and ALL *-apply templates: zero team/user Execute.
                    self.assertEqual(self.state.role_teams[rid], set(), tpl_name)
                    self.assertEqual(self.state.role_users[rid], set(), tpl_name)

        self.assertEqual(operator_exec_count, 10)

        # 10 workflow job templates (non-admin-only roles only), each with 4 nodes
        # linked via success_nodes: sync -> check -> approval(timeout=1800) -> apply.
        self.assertEqual(len(self.state.resources["workflow_job_templates"]), 10)
        for pb in self.playbooks:
            wf_name = f"{pb['name']}-workflow"
            wf = self.state.find_by_name("workflow_job_templates", wf_name)
            if not pb["operators_execute"]:
                self.assertIsNone(wf, f"admin-only role {pb['name']} must not get a workflow")
                continue
            self.assertIsNotNone(wf, f"missing workflow {wf_name}")
            self.assertFalse(wf["allow_simultaneous"], wf_name)
            if pb["ask_limit"]:
                self.assertTrue(wf["ask_limit_on_launch"], wf_name)
                self.assertEqual(wf["limit"], "__limit_required__", wf_name)
            else:
                self.assertFalse(wf["ask_limit_on_launch"], wf_name)
                self.assertEqual(wf["limit"], "", wf_name)
            wf_exec_rid = wf["summary_fields"]["object_roles"]["execute_role"]["id"]
            wf_appr_rid = wf["summary_fields"]["object_roles"]["approval_role"]["id"]
            self.assertIn(ops_team["id"], self.state.role_teams[wf_exec_rid], wf_name)
            self.assertEqual(self.state.role_teams[wf_appr_rid], set(), wf_name)

            nodes = {
                n["identifier"]: n
                for n in self.state.resources["workflow_job_template_nodes"].values()
                if n["workflow_job_template"] == wf["id"]
            }
            self.assertEqual(
                set(nodes.keys()),
                {f"{pb['name']}-sync", f"{pb['name']}-check", f"{pb['name']}-approval", f"{pb['name']}-apply"},
            )
            self.assertEqual(nodes[f"{pb['name']}-sync"]["_success_nodes"], [nodes[f"{pb['name']}-check"]["id"]])
            self.assertEqual(nodes[f"{pb['name']}-check"]["_success_nodes"], [nodes[f"{pb['name']}-approval"]["id"]])
            self.assertEqual(nodes[f"{pb['name']}-approval"]["_success_nodes"], [nodes[f"{pb['name']}-apply"]["id"]])
            self.assertEqual(nodes[f"{pb['name']}-apply"]["_success_nodes"], [])
            appr = self.state.resources["workflow_approval_templates"][nodes[f"{pb['name']}-approval"]["unified_job_template"]]
            self.assertEqual(appr["timeout"], 1800)

        # Job settings enforced to ALLOW_JINJA_IN_EXTRA_VARS="never" (CODE-179).
        self.assertEqual(self.state.job_settings["ALLOW_JINJA_IN_EXTRA_VARS"], "never")

        # Second run must be idempotent (changed=0, failed=0).
        run2 = self._run_tasks(base_vars)
        self.assertEqual(run2.returncode, 0, run2.stdout + "\n" + run2.stderr)
        self.assertIn("changed=0", run2.stdout)
        self.assertIn("failed=0", run2.stdout)

    def test_credential_rotation(self) -> None:
        rotated_age_key = "AGE-SECRET-KEY-" + "1" + ("Z" * 58)
        rotated_op_token = "mock-op-connect-token-rotated"

        single_pb = [pb for pb in self.playbooks if pb["name"] == "sogo"]
        run1 = self._run_tasks(
            {
                "awx_ops_sops_age_key": TEST_AGE_KEY,
                "awx_ops_op_connect_host": TEST_OP_HOST,
                "awx_ops_op_connect_token": TEST_OP_TOKEN,
            },
            playbooks_override=single_pb,
        )
        self.assertEqual(run1.returncode, 0, run1.stdout + "\n" + run1.stderr)

        op_cred = self.state.find_by_name("credentials", "infra-cd-op-connect")
        sops_cred = self.state.find_by_name("credentials", "infra-cd-sops-ops")
        self.assertEqual(op_cred["_real_inputs"]["connect_token"], TEST_OP_TOKEN)
        self.assertEqual(sops_cred["_real_inputs"]["age_key"], TEST_AGE_KEY)

        # update_secrets defaults to false: rotated inputs are ignored (changed=0).
        run2 = self._run_tasks(
            {
                "awx_ops_sops_age_key": rotated_age_key,
                "awx_ops_op_connect_host": TEST_OP_HOST,
                "awx_ops_op_connect_token": rotated_op_token,
            },
            playbooks_override=single_pb,
        )
        self.assertEqual(run2.returncode, 0, run2.stdout + "\n" + run2.stderr)
        self.assertIn("changed=0", run2.stdout)
        self.assertEqual(
            self.state.find_by_name("credentials", "infra-cd-op-connect")["_real_inputs"]["connect_token"],
            TEST_OP_TOKEN,
        )
        self.assertEqual(
            self.state.find_by_name("credentials", "infra-cd-sops-ops")["_real_inputs"]["age_key"],
            TEST_AGE_KEY,
        )

        # update_secrets=true rewrites both credentials in AWX.
        run3 = self._run_tasks(
            {
                "awx_ops_update_secrets": True,
                "awx_ops_sops_age_key": rotated_age_key,
                "awx_ops_op_connect_host": TEST_OP_HOST,
                "awx_ops_op_connect_token": rotated_op_token,
            },
            playbooks_override=single_pb,
        )
        self.assertEqual(run3.returncode, 0, run3.stdout + "\n" + run3.stderr)
        self.assertEqual(
            self.state.find_by_name("credentials", "infra-cd-op-connect")["_real_inputs"]["connect_token"],
            rotated_op_token,
        )
        self.assertEqual(
            self.state.find_by_name("credentials", "infra-cd-sops-ops")["_real_inputs"]["age_key"],
            rotated_age_key,
        )

    def test_residual_unauthorized_grants_fail(self) -> None:
        base_vars = {
            "awx_ops_sops_age_key": TEST_AGE_KEY,
            "awx_ops_op_connect_host": TEST_OP_HOST,
            "awx_ops_op_connect_token": TEST_OP_TOKEN,
        }
        subset_pbs = [
            pb
            for pb in self.playbooks
            if pb["name"] in ("k3s-embedded-registry", "teleport-server", "sogo")
        ]
        setup = self._run_tasks(base_vars, playbooks_override=subset_pbs)
        self.assertEqual(setup.returncode, 0, setup.stdout + "\n" + setup.stderr)

        # Subtest A: stray team outside awx_ops_revoked_teams keeps Execute -> FAIL.
        ext_team = self.state.create(
            "teams", {"name": "External team", "organization": 101}
        )
        k3s_tpl = self.state.find_by_name("job_templates", "k3s-embedded-registry-apply")
        rid = k3s_tpl["summary_fields"]["object_roles"]["execute_role"]["id"]
        self.state.role_teams[rid].add(ext_team["id"])

        fail_team = self._run_tasks(base_vars, playbooks_override=subset_pbs)
        self.assertNotEqual(fail_team.returncode, 0)
        self.assertIn("team Execute grant(s)", fail_team.stdout + fail_team.stderr)

        # Clear stray team grant so we isolate Subtest B.
        self.state.role_teams[rid].discard(ext_team["id"])

        # Subtest B: inherited org Execute grant in access_list (no direct role) -> FAIL.
        self.state.extra_access_list["teleport-server-apply"] = [
            {
                "id": 42,
                "username": "inherited-user",
                "is_superuser": False,
                "summary_fields": {
                    "direct_access": [],
                    "indirect_access": [{"role": {"name": "Execute"}}],
                },
            }
        ]
        fail_inherited = self._run_tasks(base_vars, playbooks_override=subset_pbs)
        self.assertNotEqual(fail_inherited.returncode, 0)
        self.assertIn("effective", fail_inherited.stdout + fail_inherited.stderr)

        # Subtest C: malformed access_list missing results -> FAIL closed.
        self.state.extra_access_list.clear()
        self.state.raw_access_list_override["teleport-server-apply"] = {}
        fail_missing_results = self._run_tasks(base_vars, playbooks_override=subset_pbs)
        self.assertNotEqual(fail_missing_results.returncode, 0)
        self.assertIn("malformed", fail_missing_results.stdout + fail_missing_results.stderr)

        # Subtest D: malformed access_list entry missing access arrays -> FAIL closed.
        self.state.raw_access_list_override["teleport-server-apply"] = {
            "count": 1,
            "next": None,
            "previous": None,
            "results": [{"id": 7, "username": "broken-user", "is_superuser": False, "summary_fields": {}}],
        }
        fail_missing_arrays = self._run_tasks(base_vars, playbooks_override=subset_pbs)
        self.assertNotEqual(fail_missing_arrays.returncode, 0)
        self.assertIn("malformed", fail_missing_arrays.stdout + fail_missing_arrays.stderr)

        # Subtest E: inherited Execute on a non-admin-only *-apply template (sogo-apply) -> FAIL.
        self.state.raw_access_list_override.clear()
        self.state.extra_access_list["sogo-apply"] = [
            {
                "id": 99,
                "username": "sogo-inherited",
                "is_superuser": False,
                "summary_fields": {
                    "direct_access": [],
                    "indirect_access": [{"role": {"name": "Execute"}}],
                },
            }
        ]
        fail_apply_inherited = self._run_tasks(base_vars, playbooks_override=subset_pbs)
        self.assertNotEqual(fail_apply_inherited.returncode, 0)
        self.assertIn("effective", fail_apply_inherited.stdout + fail_apply_inherited.stderr)

        # Subtest F: paginated access_list (next != None) -> FAIL closed.
        self.state.extra_access_list.clear()
        self.state.raw_access_list_override["sogo-apply"] = {
            "count": 201,
            "next": "/api/v2/job_templates/1/access_list/?page=2",
            "previous": None,
            "results": [],
        }
        fail_paginated_access = self._run_tasks(base_vars, playbooks_override=subset_pbs)
        self.assertNotEqual(fail_paginated_access.returncode, 0)
        self.assertIn("paginated", fail_paginated_access.stdout + fail_paginated_access.stderr)

        # Subtest G: paginated team-users endpoint -> FAIL closed.
        self.state.raw_access_list_override.clear()
        self.state.raw_team_users_override["Infrastructure operators"] = {
            "count": 201,
            "next": "/api/v2/teams/1/users/?page=2",
            "previous": None,
            "results": [],
        }
        fail_paginated_team = self._run_tasks(base_vars, playbooks_override=subset_pbs)
        self.assertNotEqual(fail_paginated_team.returncode, 0)
        self.assertIn("paginated", fail_paginated_team.stdout + fail_paginated_team.stderr)

        # Subtest H: malformed non-integer grant count ("abc") must NOT coerce to 0.
        self.state.raw_team_users_override.clear()
        sogo_tpl = self.state.find_by_name("job_templates", "sogo-apply")
        sogo_exec_rid = sogo_tpl["summary_fields"]["object_roles"]["execute_role"]["id"]
        self.state.raw_role_members_override[(sogo_exec_rid, "teams")] = {
            "count": "abc",
            "next": None,
            "results": [],
        }
        fail_bad_count = self._run_tasks(base_vars, playbooks_override=subset_pbs)
        self.assertNotEqual(fail_bad_count.returncode, 0)
        self.state.raw_role_members_override.clear()

        # Subtest I: inherited Job Template Admin / descendant_roles on *-apply -> FAIL.
        self.state.extra_access_list["sogo-apply"] = [
            {
                "id": 77,
                "username": "jt-admin-user",
                "is_superuser": False,
                "summary_fields": {
                    "direct_access": [],
                    "indirect_access": [
                        {"role": {"name": "Custom Role"}, "descendant_roles": ["execute_role"]}
                    ],
                },
            }
        ]
        fail_descendant = self._run_tasks(base_vars, playbooks_override=subset_pbs)
        self.assertNotEqual(fail_descendant.returncode, 0)
        self.state.extra_access_list.clear()

        # Subtest J: operator self-approval via workflow access_list -> FAIL.
        self.state.extra_wf_access_list["sogo-workflow"] = [
            {
                "id": 88,
                "username": "self-approver",
                "is_superuser": False,
                "summary_fields": {
                    "direct_access": [{"role": {"name": "Approve"}}],
                    "indirect_access": [],
                },
            }
        ]
        fail_wf_approve = self._run_tasks(base_vars, playbooks_override=subset_pbs)
        self.assertNotEqual(fail_wf_approve.returncode, 0)
        self.assertIn("Approve", fail_wf_approve.stdout + fail_wf_approve.stderr)
        self.state.extra_wf_access_list.clear()

        # Subtest K: stray 5th workflow node (bypass risk) -> FAIL closed.
        sogo_wf = self.state.find_by_name("workflow_job_templates", "sogo-workflow")
        stray_node = self.state.create(
            "workflow_job_template_nodes",
            {"workflow_job_template": sogo_wf["id"], "identifier": "stray-bypass-apply"},
        )
        fail_stray_node = self._run_tasks(base_vars, playbooks_override=subset_pbs)
        self.assertNotEqual(fail_stray_node.returncode, 0)
        self.assertIn("unexpected", fail_stray_node.stdout + fail_stray_node.stderr)
        del self.state.resources["workflow_job_template_nodes"][stray_node["id"]]

    def test_team_membership_reconciliation(self) -> None:
        base_vars = {
            "awx_ops_sops_age_key": TEST_AGE_KEY,
            "awx_ops_op_connect_host": TEST_OP_HOST,
            "awx_ops_op_connect_token": TEST_OP_TOKEN,
        }
        single_pb = [pb for pb in self.playbooks if pb["name"] == "sogo"]
        alice = self.state.create("users", {"username": "alice", "is_superuser": False})
        bob = self.state.create("users", {"username": "bob", "is_superuser": False})

        # Initial run creates Infrastructure operators team.
        run1 = self._run_tasks(base_vars, operator_users=["alice"], playbooks_override=single_pb)
        self.assertEqual(run1.returncode, 0, run1.stdout + "\n" + run1.stderr)
        ops_team = self.state.find_by_name("teams", "Infrastructure operators")
        mrid = ops_team["summary_fields"]["object_roles"]["member_role"]["id"]
        self.assertEqual(self.state.role_users[mrid], {alice["id"]})

        # Inject unauthorized member bob; reconcile back to [alice].
        self.state.role_users[mrid].add(bob["id"])
        run2 = self._run_tasks(base_vars, operator_users=["alice"], playbooks_override=single_pb)
        self.assertEqual(run2.returncode, 0, run2.stdout + "\n" + run2.stderr)
        self.assertEqual(self.state.role_users[mrid], {alice["id"]})

        # Re-run with identical membership is idempotent (changed=0).
        run3 = self._run_tasks(base_vars, operator_users=["alice"], playbooks_override=single_pb)
        self.assertEqual(run3.returncode, 0, run3.stdout + "\n" + run3.stderr)
        self.assertIn("changed=0", run3.stdout)

    def test_main_yml_scm_update_on_launch_disabled(self) -> None:
        class _AnsibleLoader(yaml.SafeLoader):
            pass

        _AnsibleLoader.add_constructor("!unsafe", lambda loader, node: loader.construct_scalar(node))
        main_tasks = yaml.load(
            (BOOTSTRAP_DIR / "tasks" / "main.yml").read_text(encoding="utf-8"),
            Loader=_AnsibleLoader,
        )
        proj_task = next(
            t for t in main_tasks if t.get("name") == "Ensure the project exists and tracks main"
        )
        self.assertFalse(proj_task["awx.awx.project"]["scm_update_on_launch"])

    def test_controller_host_scheme_normalization(self) -> None:
        tasks = yaml.safe_load(OPS_TASKS.read_text(encoding="utf-8"))
        norm_task = next(
            t
            for t in tasks
            if t.get("name") == "Normalize AWX controller base URL for REST API checks"
        )
        cases = [
            ("awx.example.invalid/", "https://awx.example.invalid"),
            ("http://127.0.0.1:8080/", "http://127.0.0.1:8080"),
            ("https://awx.example.invalid///", "https://awx.example.invalid"),
        ]
        for raw_host, expected in cases:
            with self.subTest(raw_host=raw_host):
                with tempfile.TemporaryDirectory() as tmp:
                    wrapper = Path(tmp) / "norm.yml"
                    play = [
                        {
                            "name": "Test awx_controller_host normalization",
                            "hosts": "localhost",
                            "connection": "local",
                            "gather_facts": False,
                            "vars": {"awx_controller_host": raw_host},
                            "tasks": [
                                norm_task,
                                {
                                    "name": "Assert normalized controller URL",
                                    "ansible.builtin.assert": {
                                        "that": [f"awx_ops_controller_url == '{expected}'"]
                                    },
                                },
                            ],
                        }
                    ]
                    wrapper.write_text(yaml.safe_dump(play), encoding="utf-8")
                    env = dict(os.environ)
                    env.setdefault("ANSIBLE_HOME", "/tmp/ansible-home")
                    env.setdefault("ANSIBLE_LOCAL_TEMP", "/tmp/ansible-tmp")
                    res = subprocess.run(
                        ["ansible-playbook", "-i", "localhost,", str(wrapper)],
                        env=env,
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertEqual(res.returncode, 0, res.stdout + "\n" + res.stderr)

    def test_preflight_refusals(self) -> None:
        missing_key = self._run_tasks(
            {
                "awx_ops_op_connect_host": TEST_OP_HOST,
                "awx_ops_op_connect_token": TEST_OP_TOKEN,
            }
        )
        self.assertNotEqual(missing_key.returncode, 0)
        self.assertEqual(len(self.state.resources["credential_types"]), 2)  # seeded only

        bad_flag = self._run_tasks(
            {
                "awx_ops_update_secrets": "ture",
                "awx_ops_sops_age_key": TEST_AGE_KEY,
                "awx_ops_op_connect_host": TEST_OP_HOST,
                "awx_ops_op_connect_token": TEST_OP_TOKEN,
            }
        )
        self.assertNotEqual(bad_flag.returncode, 0)
        self.assertEqual(len(self.state.resources["credential_types"]), 2)

    def test_known_hosts_pinning_opt_in(self) -> None:
        base_vars = {
            "awx_ops_sops_age_key": TEST_AGE_KEY,
            "awx_ops_op_connect_host": TEST_OP_HOST,
            "awx_ops_op_connect_token": TEST_OP_TOKEN,
        }
        single_pb = [pb for pb in self.playbooks if pb["name"] == "sogo"]

        # Reject private key or missing payload when enforcement is enabled.
        bad_empty = self._run_tasks(
            {**base_vars, "awx_enforce_host_key_checking": True, "awx_known_hosts_content": ""},
            playbooks_override=single_pb,
        )
        self.assertNotEqual(bad_empty.returncode, 0)

        bad_priv = self._run_tasks(
            {
                **base_vars,
                "awx_enforce_host_key_checking": True,
                "awx_known_hosts_content": "-----BEGIN OPENSSH PRIVATE KEY-----",
            },
            playbooks_override=single_pb,
        )
        self.assertNotEqual(bad_priv.returncode, 0)

        bad_line = self._run_tasks(
            {
                **base_vars,
                "awx_enforce_host_key_checking": True,
                "awx_known_hosts_content": "not-a-valid-known-hosts-line",
            },
            playbooks_override=single_pb,
        )
        self.assertNotEqual(bad_line.returncode, 0)

        # Valid payload creates infra-cd-known-hosts and attaches it to job templates.
        valid_kh = "host.example.invalid ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIExampleTestKeyMaterial00000000000000000\n"
        ok = self._run_tasks(
            {
                **base_vars,
                "awx_enforce_host_key_checking": True,
                "awx_known_hosts_content": valid_kh,
            },
            playbooks_override=single_pb,
        )
        self.assertEqual(ok.returncode, 0, ok.stdout + "\n" + ok.stderr)
        kh_cred = self.state.find_by_name("credentials", "infra-cd-known-hosts")
        self.assertIsNotNone(kh_cred)
        sogo_tpl = self.state.find_by_name("job_templates", "sogo-check")
        self.assertIn(kh_cred["id"], sogo_tpl["_credentials"])


if __name__ == "__main__":
    unittest.main()
