#!/usr/bin/env python3
"""Unit tests for scripts/awx-run.py using a local stdlib HTTP stub."""

from __future__ import annotations

import http.server
import json
import os
import subprocess
import sys
import threading
import unittest
import urllib.parse
from pathlib import Path
from typing import Any

SCRIPT = Path(__file__).resolve().parent / "awx-run.py"
FAKE_TOKEN = "test-pat-secret-value-do-not-leak"


def _tpl(
    tid: int,
    name: str,
    job_type: str,
    *,
    inventory: int = 20,
    inv_name: str = "demo-inv",
    playbook: str = "ansible/demo/playbook.yml",
    limit: str = "",
    extra_vars: str = "ansible_user: automation",
    ask_limit: bool = False,
    ask_vars: bool = False,
    survey_enabled: bool = False,
    org_id: int = 1,
    org_name: str = "ExampleOrg",
    job_tags: str = "",
    skip_tags: str = "",
    start_at_task: str = "",
    scm_branch: str = "",
    ee: int = 5,
    become_enabled: bool = False,
) -> dict[str, Any]:
    return {
        "id": tid,
        "name": name,
        "organization": org_id,
        "job_type": job_type,
        "project": 10,
        "inventory": inventory,
        "playbook": playbook,
        "limit": limit,
        "extra_vars": extra_vars,
        "job_tags": job_tags,
        "skip_tags": skip_tags,
        "start_at_task": start_at_task,
        "scm_branch": scm_branch,
        "execution_environment": ee,
        "become_enabled": become_enabled,
        "ask_limit_on_launch": ask_limit,
        "ask_variables_on_launch": ask_vars,
        "survey_enabled": survey_enabled,
        "summary_fields": {
            "organization": {"name": org_name},
            "inventory": {"name": inv_name},
        },
    }


def _job(
    jid: int,
    name: str,
    job_type: str,
    job_template: int,
    *,
    inventory: int = 20,
    playbook: str = "ansible/demo/playbook.yml",
    scm_revision: str = "abc123def456",
    limit: str = "",
    extra_vars: Any = None,
    status: str = "successful",
    failed: bool = False,
    job_tags: str = "",
    skip_tags: str = "",
    start_at_task: str = "",
    scm_branch: str = "",
    ee: int = 5,
    become_enabled: bool | None = False,
    omit_become_enabled: bool = False,
    transitions: list[str] | None = None,
    elapsed: float = 1.5,
    job_explanation: str = "",
    result_traceback: str = "",
) -> dict[str, Any]:
    ev = json.dumps({"ansible_user": "automation"}) if extra_vars is None else extra_vars
    obj: dict[str, Any] = {
        "id": jid,
        "name": name,
        "job_type": job_type,
        "job_template": job_template,
        "project": 10,
        "inventory": inventory,
        "playbook": playbook,
        "scm_revision": scm_revision,
        "limit": limit,
        "extra_vars": ev,
        "job_tags": job_tags,
        "skip_tags": skip_tags,
        "start_at_task": start_at_task,
        "scm_branch": scm_branch,
        "execution_environment": ee,
        "status": status,
        "failed": failed,
        "elapsed": elapsed,
        "job_explanation": job_explanation,
        "result_traceback": result_traceback,
    }
    if not omit_become_enabled:
        obj["become_enabled"] = become_enabled
    if transitions is not None:
        obj["transitions"] = transitions
    return obj


class _StubState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.auth_headers: list[str] = []
        self.user_agents: list[str] = []
        self.launch_posts: list[tuple[int, dict[str, Any]]] = []
        self.force_status: int | None = None
        self.force_body: str = ""
        self.project_revision: str = "abc123def456"
        self.jobs: dict[int, dict[str, Any]] = {}
        self.job_poll_counts: dict[int, int] = {}
        self.job_events: dict[int, list[dict[str, Any]]] = {}
        self.job_stdout: dict[int, str] = {}
        self.templates: list[dict[str, Any]] = []
        self.surveys: dict[int, dict[str, Any]] = {}
        self.workflows: list[dict[str, Any]] = []
        self.wf_nodes: dict[int, list[dict[str, Any]]] = {}
        self.wf_jobs: dict[int, dict[str, Any]] = {}
        self.wf_job_nodes: dict[int, list[dict[str, Any]]] = {}
        self.wf_approvals: dict[int, dict[str, Any]] = {}
        self.wf_launch_posts: list[tuple[int, dict[str, Any]]] = []
        self.wf_approval_actions: list[tuple[int, str]] = []


def _make_handler(state: _StubState):
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_json(self, code: int, payload: Any) -> None:
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _send_text(self, code: int, text: str) -> None:
            raw = text.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            with state.lock:
                state.auth_headers.append(self.headers.get("Authorization", ""))
                state.user_agents.append(self.headers.get("User-Agent", ""))
                if state.force_status is not None:
                    self._send_text(state.force_status, state.force_body)
                    return

            parsed = urllib.parse.urlsplit(self.path)
            qs = urllib.parse.parse_qs(parsed.query)

            if parsed.path == "/api/v2/job_templates/":
                name_filter = qs.get("name", [None])[0]
                org_filter = qs.get("organization__name", [None])[0]
                page = int(qs.get("page", ["1"])[0])
                items = list(state.templates)
                if name_filter is not None:
                    items = [t for t in items if t["name"] == name_filter]
                if org_filter is not None:
                    items = [
                        t
                        for t in items
                        if t.get("summary_fields", {}).get("organization", {}).get("name")
                        == org_filter
                    ]
                if name_filter is None and len(items) > 2:
                    if page == 1:
                        self._send_json(
                            200,
                            {
                                "count": len(items),
                                "next": "/api/v2/job_templates/?page=2&page_size=200",
                                "results": items[:2],
                            },
                        )
                        return
                    self._send_json(
                        200,
                        {"count": len(items), "next": None, "results": items[2:]},
                    )
                    return
                self._send_json(200, {"count": len(items), "next": None, "results": items})
                return

            if parsed.path.startswith("/api/v2/job_templates/") and parsed.path.endswith("/survey_spec/"):
                tid = int(parsed.path.split("/")[4])
                self._send_json(200, state.surveys.get(tid, {"spec": []}))
                return

            if parsed.path.startswith("/api/v2/job_templates/") and parsed.path.endswith("/"):
                tid = int(parsed.path.split("/")[4])
                tpl = next((t for t in state.templates if t["id"] == tid), None)
                if tpl is None:
                    self._send_json(404, {"detail": "Not found."})
                    return
                self._send_json(200, tpl)
                return

            if parsed.path.startswith("/api/v2/projects/") and parsed.path.endswith("/"):
                pid = int(parsed.path.split("/")[4])
                with state.lock:
                    rev = state.project_revision
                self._send_json(200, {"id": pid, "scm_revision": rev})
                return

            if parsed.path.startswith("/api/v2/jobs/") and parsed.path.endswith("/job_events/"):
                jid = int(parsed.path.split("/")[4])
                gt = int(qs.get("counter__gt", ["0"])[0])
                with state.lock:
                    polls = state.job_poll_counts.get(jid, 1)
                    events = state.job_events.get(jid, [])
                visible = [
                    ev
                    for ev in events
                    if ev["counter"] > gt and ev.get("visible_from_poll", 1) <= polls
                ]
                self._send_json(200, {"count": len(visible), "next": None, "results": visible})
                return

            if parsed.path.startswith("/api/v2/jobs/") and parsed.path.endswith("/stdout/"):
                jid = int(parsed.path.split("/")[4])
                self._send_text(200, state.job_stdout.get(jid, ""))
                return

            if parsed.path.startswith("/api/v2/jobs/") and parsed.path.endswith("/"):
                jid = int(parsed.path.split("/")[4])
                with state.lock:
                    if jid not in state.jobs:
                        self._send_json(404, {"detail": "Not found."})
                        return
                    polls = state.job_poll_counts.get(jid, 0) + 1
                    state.job_poll_counts[jid] = polls
                    job = dict(state.jobs[jid])
                    transitions = job.pop("transitions", None)
                    if transitions:
                        idx = min(polls - 1, len(transitions) - 1)
                        job["status"] = transitions[idx]
                        job["failed"] = job["status"] in {"failed", "error", "canceled"}
                self._send_json(200, job)
                return

            if parsed.path == "/api/v2/workflow_job_templates/":
                name_filter = qs.get("name", [None])[0]
                items = list(state.workflows)
                if name_filter is not None:
                    items = [w for w in items if w["name"] == name_filter]
                self._send_json(200, {"count": len(items), "next": None, "results": items})
                return

            if parsed.path.startswith("/api/v2/workflow_job_templates/") and parsed.path.endswith("/workflow_nodes/"):
                wid = int(parsed.path.split("/")[4])
                items = state.wf_nodes.get(wid, [])
                self._send_json(200, {"count": len(items), "next": None, "results": items})
                return

            if parsed.path.startswith("/api/v2/workflow_job_templates/") and parsed.path.endswith("/survey_spec/"):
                wid = int(parsed.path.split("/")[4])
                self._send_json(200, state.surveys.get(wid, {"spec": []}))
                return

            if parsed.path.startswith("/api/v2/workflow_jobs/") and parsed.path.endswith("/workflow_nodes/"):
                wjid = int(parsed.path.split("/")[4])
                with state.lock:
                    items = [dict(n) for n in state.wf_job_nodes.get(wjid, [])]
                self._send_json(200, {"count": len(items), "next": None, "results": items})
                return

            if parsed.path.startswith("/api/v2/workflow_jobs/") and parsed.path.endswith("/"):
                wjid = int(parsed.path.split("/")[4])
                with state.lock:
                    wfj = state.wf_jobs.get(wjid)
                    if wfj is None:
                        self._send_json(404, {"detail": "Not found."})
                        return
                    self._send_json(200, dict(wfj))
                    return

            if parsed.path.startswith("/api/v2/workflow_approvals/") and parsed.path.endswith("/"):
                aid = int(parsed.path.split("/")[4])
                with state.lock:
                    appr = state.wf_approvals.get(aid)
                    if appr is None:
                        self._send_json(404, {"detail": "Not found."})
                        return
                    self._send_json(200, dict(appr))
                    return

            self._send_json(404, {"detail": "Unknown path"})

        def do_POST(self) -> None:
            with state.lock:
                state.auth_headers.append(self.headers.get("Authorization", ""))
                state.user_agents.append(self.headers.get("User-Agent", ""))
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            body = json.loads(raw.decode("utf-8"))

            if self.path.startswith("/api/v2/job_templates/") and self.path.endswith("/launch/"):
                tid = int(self.path.split("/")[4])
                with state.lock:
                    state.launch_posts.append((tid, body))
                    tpl = next((t for t in state.templates if t["id"] == tid), None)
                    if tpl is None:
                        self._send_json(404, {"detail": "Template not found"})
                        return
                    if tid == 4:
                        jid = 200
                    elif tid == 9:
                        jid = 300
                    elif tpl["job_type"] == "run":
                        jid = 101
                    else:
                        jid = 100
                self._send_json(201, {"id": jid, "job": jid})
                return

            if self.path.startswith("/api/v2/workflow_job_templates/") and self.path.endswith("/launch/"):
                wid = int(self.path.split("/")[4])
                with state.lock:
                    state.wf_launch_posts.append((wid, body))
                    wf = next((w for w in state.workflows if w["id"] == wid), None)
                    if wf is None:
                        self._send_json(404, {"detail": "Workflow not found"})
                        return
                self._send_json(201, {"id": 500, "workflow_job": 500})
                return

            if self.path.startswith("/api/v2/workflow_approvals/") and (
                self.path.endswith("/approve/") or self.path.endswith("/deny/")
            ):
                parts = self.path.split("/")
                aid = int(parts[4])
                action = parts[5]
                with state.lock:
                    appr = state.wf_approvals.get(aid)
                    if appr is None:
                        self._send_json(404, {"detail": "Not found"})
                        return
                    state.wf_approval_actions.append((aid, action))
                    new_status = "successful" if action == "approve" else "failed"
                    appr["status"] = new_status
                    for node in state.wf_job_nodes.get(500, []):
                        if node.get("job") == aid:
                            node["summary_fields"]["job"]["status"] = new_status
                    if action == "approve":
                        state.wf_jobs[500]["status"] = "successful"
                        for node in state.wf_job_nodes.get(500, []):
                            if node.get("identifier") == "demo-apply":
                                node["job"] = 101
                                node["summary_fields"]["job"] = {"id": 101, "type": "job", "status": "successful"}
                    else:
                        state.wf_jobs[500]["status"] = "canceled"
                self.send_response(204)
                self.end_headers()
                return

            self._send_json(404, {"detail": "Unknown path"})

    return Handler


class AwxRunTests(unittest.TestCase):
    def setUp(self) -> None:
        self.state = _StubState()
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(self.state))
        self.port = self.server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

        self.state.templates = [
            _tpl(1, "demo-check", "check"),
            _tpl(2, "demo-apply", "run"),
            _tpl(
                3,
                "limited-check",
                "check",
                inventory=21,
                inv_name="limited-inv",
                playbook="ansible/limited/playbook.yml",
                limit="__limit_required__",
                extra_vars="",
                ask_limit=True,
                survey_enabled=True,
            ),
            _tpl(
                4,
                "fail-check",
                "check",
                inventory=22,
                inv_name="fail-inv",
                playbook="ansible/fail/playbook.yml",
                extra_vars="",
            ),
            _tpl(
                5,
                "survey-check",
                "check",
                inventory=23,
                inv_name="survey-inv",
                playbook="ansible/survey/playbook.yml",
                extra_vars="mode_flag: true",
                survey_enabled=True,
            ),
            _tpl(
                6,
                "survey-apply",
                "run",
                inventory=23,
                inv_name="survey-inv",
                playbook="ansible/survey/playbook.yml",
                extra_vars="mode_flag: true",
                survey_enabled=True,
            ),
            _tpl(7, "badtype-tpl", "scan", extra_vars=""),
            _tpl(
                8,
                "blank-limit-check",
                "check",
                inventory=21,
                inv_name="limited-inv",
                playbook="ansible/limited/playbook.yml",
                limit="",
                extra_vars="",
                ask_limit=True,
            ),
            _tpl(9, "redact-events-check", "check", extra_vars=""),
            _tpl(10, "pw-survey-check", "check", extra_vars="", survey_enabled=True),
            _tpl(
                11,
                "demo-apply-wide-vars",
                "run",
                extra_vars="ansible_user: automation\nallow_full_run: true",
            ),
            # Paired check/apply templates whose template-level extra_vars differ
            _tpl(17, "wide-check", "check", extra_vars="ansible_user: automation"),
            _tpl(
                18,
                "wide-apply",
                "run",
                extra_vars="ansible_user: automation\nallow_full_run: true",
            ),
            # Unpaired check template sharing playbook/inventory/vars with demo-apply
            _tpl(12, "alt-check", "check"),
            # ask_limit_on_launch=true with non-sentinel defaults ('all' and 'node-a')
            _tpl(13, "default-all-limit-check", "check", limit="all", ask_limit=True),
            _tpl(14, "default-node-limit-check", "check", limit="node-a", ask_limit=True),
            # Optional-survey templates matching zabbix-agent's awx_target_address shape
            _tpl(
                15,
                "agent-check",
                "check",
                inventory=24,
                inv_name="agent-inv",
                playbook="ansible/agent/playbook.yml",
                limit="__limit_required__",
                extra_vars="ansible_user: automation",
                ask_limit=True,
                survey_enabled=True,
                become_enabled=True,
            ),
            _tpl(
                16,
                "agent-apply",
                "run",
                inventory=24,
                inv_name="agent-inv",
                playbook="ansible/agent/playbook.yml",
                limit="__limit_required__",
                extra_vars="ansible_user: automation",
                ask_limit=True,
                survey_enabled=True,
                become_enabled=True,
            ),
            # Paired templates with mismatched become_enabled
            _tpl(19, "become-mismatch-check", "check", become_enabled=False),
            _tpl(20, "become-mismatch-apply", "run", become_enabled=True),
        ]
        agent_survey = {
            "spec": [
                {
                    "variable": "awx_target_address",
                    "type": "text",
                    "required": False,
                    "default": "",
                }
            ]
        }
        self.state.surveys = {
            3: {
                "spec": [
                    {
                        "variable": "override_addr",
                        "type": "text",
                        "required": False,
                        "default": "",
                    }
                ]
            },
            5: {
                "spec": [
                    {"variable": "target_names", "type": "text", "required": True, "default": ""},
                    {
                        "variable": "target_mode",
                        "type": "multiplechoice",
                        "required": True,
                        "default": "alpha",
                        "choices": ["alpha", "beta"],
                    },
                ]
            },
            6: {
                "spec": [
                    {"variable": "target_names", "type": "text", "required": True, "default": ""},
                    {
                        "variable": "target_mode",
                        "type": "multiplechoice",
                        "required": True,
                        "default": "alpha",
                        "choices": ["alpha", "beta"],
                    },
                ]
            },
            10: {
                "spec": [
                    {"variable": "api_secret", "type": "password", "required": True, "default": ""}
                ]
            },
            15: agent_survey,
            16: agent_survey,
        }
        self.state.jobs = {
            100: _job(
                100, "demo-check", "check", 1, elapsed=4.2, transitions=["pending", "running", "successful"]
            ),
            101: _job(101, "demo-apply", "run", 2, elapsed=2.0, transitions=["running", "successful"]),
            102: _job(102, "demo-check-done", "check", 1),
            103: _job(103, "demo-check-stale-rev", "check", 1, scm_revision="oldrev000000"),
            104: _job(104, "demo-check-wrong-inv", "check", 1, inventory=999),
            105: _job(105, "demo-check-wrong-limit", "check", 1, limit="node-b"),
            106: _job(
                106,
                "survey-check-done",
                "check",
                5,
                inventory=23,
                playbook="ansible/survey/playbook.yml",
                extra_vars=json.dumps(
                    {"mode_flag": True, "target_names": "node-a", "target_mode": "alpha"}
                ),
            ),
            # Historical check-job mismatches (a)
            107: _job(107, "demo-check-old-playbook", "check", 1, playbook="ansible/other/playbook.yml"),
            118: _job(118, "wide-check-done", "check", 17),
            108: _job(108, "alt-check-unpaired", "check", 12),
            109: _job(109, "demo-check-tags", "check", 1, job_tags="install"),
            110: _job(110, "demo-check-skip-tags", "check", 1, skip_tags="restart"),
            111: _job(111, "demo-check-start-at", "check", 1, start_at_task="Deploy"),
            112: _job(112, "demo-check-branch", "check", 1, scm_branch="feature/x"),
            113: _job(113, "demo-check-ee", "check", 1, ee=99),
            114: _job(114, "demo-check-become", "check", 1, become_enabled=True),
            # Optional survey null normalization (c)
            115: _job(
                115,
                "agent-check-null-opt",
                "check",
                15,
                inventory=24,
                playbook="ansible/agent/playbook.yml",
                limit="node-a",
                extra_vars=json.dumps({"ansible_user": "automation", "awx_target_address": None}),
                become_enabled=True,
            ),
            116: _job(
                116,
                "agent-check-with-opt",
                "check",
                15,
                inventory=24,
                playbook="ansible/agent/playbook.yml",
                limit="node-a",
                extra_vars=json.dumps(
                    {"ansible_user": "automation", "awx_target_address": "203.0.113.10"}
                ),
                become_enabled=True,
            ),
            # Real AWX /api/v2/jobs/<id>/ omits become_enabled (or returns null)
            119: _job(
                119,
                "agent-check-omit-become",
                "check",
                15,
                inventory=24,
                playbook="ansible/agent/playbook.yml",
                limit="node-a",
                extra_vars=json.dumps({"ansible_user": "automation", "awx_target_address": None}),
                omit_become_enabled=True,
            ),
            120: _job(
                120,
                "agent-check-null-become",
                "check",
                15,
                inventory=24,
                playbook="ansible/agent/playbook.yml",
                limit="node-a",
                extra_vars=json.dumps({"ansible_user": "automation", "awx_target_address": None}),
                become_enabled=None,
            ),
            121: _job(
                121,
                "become-mismatch-check",
                "check",
                19,
                omit_become_enabled=True,
            ),
            # Malformed YAML containing a secret sentinel (d)
            117: _job(
                117,
                "demo-check-bad-yaml",
                "check",
                1,
                extra_vars="SUPER_SECRET_SENTINEL: [unclosed",
            ),
            200: _job(
                200,
                "fail-check",
                "check",
                4,
                inventory=22,
                playbook="ansible/fail/playbook.yml",
                extra_vars="",
                status="failed",
                failed=True,
                elapsed=1.0,
                job_explanation=f"Failed before play start with {FAKE_TOKEN} at {self.base_url}",
                result_traceback=f"Traceback: token={FAKE_TOKEN} url={self.base_url}",
                transitions=["failed"],
            ),
            300: _job(
                300,
                "redact-events-check",
                "check",
                9,
                extra_vars="",
                elapsed=0.5,
                transitions=["successful"],
            ),
        }
        self.state.job_events = {
            100: [
                {"counter": 1, "stdout": "PLAY [Demo role]", "visible_from_poll": 2},
                {"counter": 2, "stdout": "PLAY RECAP ok=3 changed=0", "visible_from_poll": 3},
            ],
            101: [
                {"counter": 1, "stdout": "PLAY [Demo role] APPLY", "visible_from_poll": 1},
            ],
            200: [],
            300: [
                {
                    "counter": 1,
                    "stdout": f"leaked={FAKE_TOKEN} endpoint={self.base_url}",
                    "visible_from_poll": 1,
                }
            ],
        }
        self.state.job_stdout = {
            200: f"ERROR! bad auth {FAKE_TOKEN} against {self.base_url}\n",
        }

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def _run(
        self,
        *args: str,
        url: str | None = None,
        extra_env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        env = dict(os.environ)
        env["AWX_URL"] = url if url is not None else self.base_url
        env["AWX_TOKEN"] = FAKE_TOKEN
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--allow-http-localhost", "--poll-interval", "0.02", *args],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_list_paginates_and_sends_bearer_token(self) -> None:
        res = self._run("list")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("demo-check", res.stdout)
        self.assertIn("survey-check", res.stdout)
        self.assertTrue(all(h == f"Bearer {FAKE_TOKEN}" for h in self.state.auth_headers))
        self.assertTrue(self.state.user_agents)
        self.assertTrue(all(ua == "infra-cd-awx-run/1.0" for ua in self.state.user_agents))

    def test_user_agent_override_and_crlf_refused(self) -> None:
        custom = self._run("list", extra_env={"AWX_USER_AGENT": "custom-awx-client/2.0"})
        self.assertEqual(custom.returncode, 0, custom.stderr)
        self.assertTrue(self.state.user_agents)
        self.assertTrue(all(ua == "custom-awx-client/2.0" for ua in self.state.user_agents))

        bad_ua = self._run("list", extra_env={"AWX_USER_AGENT": "bad\r\nX-Injected: 1"})
        self.assertEqual(bad_ua.returncode, 2)
        self.assertIn("CR or LF", bad_ua.stderr)

    def test_inspect_prints_survey_spec(self) -> None:
        res = self._run("inspect", "survey-check")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("survey_enabled: True", res.stdout)
        self.assertIn("variable=target_names", res.stdout)
        self.assertIn("choices=['alpha', 'beta']", res.stdout)

    def test_launch_check_streams_events_across_polls(self) -> None:
        res = self._run("launch", "demo-check")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout.count("PLAY [Demo role]"), 1)
        self.assertEqual(res.stdout.count("PLAY RECAP ok=3 changed=0"), 1)
        self.assertIn("successful", res.stderr)

    def test_unknown_job_type_refused(self) -> None:
        res = self._run("launch", "badtype-tpl")
        self.assertEqual(res.returncode, 2)
        self.assertIn("unsupported job_type='scan'", res.stderr)
        self.assertEqual(self.state.launch_posts, [])

    def test_launch_apply_requires_confirm_and_check_job(self) -> None:
        no_confirm = self._run("launch", "demo-apply", "--check-job", "102")
        self.assertEqual(no_confirm.returncode, 2)
        self.assertIn("--confirm-apply", no_confirm.stderr)

        no_check = self._run("launch", "demo-apply", "--confirm-apply")
        self.assertEqual(no_check.returncode, 2)
        self.assertIn("--check-job", no_check.stderr)
        self.assertEqual(self.state.launch_posts, [])

    def test_launch_apply_rejects_mismatched_and_historical_check_jobs(self) -> None:
        cases = [
            ("200", "not successful"),
            ("103", "scm_revision"),
            ("104", "inventory"),
            ("105", "limit"),
            ("101", "expected 'check'"),
            ("107", "historical playbook"),
            ("108", "template pairing mismatch"),
            ("109", "historical 'job_tags'"),
            ("110", "historical 'skip_tags'"),
            ("111", "historical 'start_at_task'"),
            ("112", "historical 'scm_branch'"),
            ("113", "historical execution_environment"),
            ("114", "historical become_enabled"),
        ]
        for jid, expected in cases:
            with self.subTest(check_job=jid):
                res = self._run("launch", "demo-apply", "--check-job", jid, "--confirm-apply")
                self.assertEqual(res.returncode, 2, res.stderr)
                self.assertIn(expected, res.stderr)

        unpaired_name = self._run(
            "launch", "demo-apply-wide-vars", "--check-job", "102", "--confirm-apply"
        )
        self.assertEqual(unpaired_name.returncode, 2)
        self.assertIn("Cannot verify check/apply template pairing", unpaired_name.stderr)

        wrong_tpl_vars = self._run(
            "launch", "wide-apply", "--check-job", "118", "--confirm-apply"
        )
        self.assertEqual(wrong_tpl_vars.returncode, 2)
        self.assertIn("template-level extra_vars", wrong_tpl_vars.stderr)

        wrong_survey = self._run(
            "launch",
            "survey-apply",
            "--check-job",
            "106",
            "--confirm-apply",
            "--survey",
            "target_names=node-b",
            "--survey",
            "target_mode=alpha",
        )
        self.assertEqual(wrong_survey.returncode, 2)
        self.assertIn("extra_vars/survey", wrong_survey.stderr)
        self.assertEqual(self.state.launch_posts, [])

    def test_launch_apply_with_matching_check_job_succeeds(self) -> None:
        res = self._run("launch", "demo-apply", "--check-job", "102", "--confirm-apply")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("PLAY [Demo role] APPLY", res.stdout)
        self.assertEqual(len(self.state.launch_posts), 1)

        res_survey = self._run(
            "launch",
            "survey-apply",
            "--check-job",
            "106",
            "--confirm-apply",
            "--survey",
            "target_names=node-a",
            "--survey",
            "target_mode=alpha",
        )
        self.assertEqual(res_survey.returncode, 0, res_survey.stderr)
        self.assertEqual(len(self.state.launch_posts), 2)

    def test_optional_survey_null_normalization(self) -> None:
        # Check job stored awx_target_address: null; apply omits the optional field -> OK.
        ok = self._run(
            "launch",
            "agent-apply",
            "--limit",
            "node-a",
            "--check-job",
            "115",
            "--confirm-apply",
        )
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertEqual(len(self.state.launch_posts), 1)

        # Check job had an override address; apply omits it -> REFUSED.
        missing_override = self._run(
            "launch",
            "agent-apply",
            "--limit",
            "node-a",
            "--check-job",
            "116",
            "--confirm-apply",
        )
        self.assertEqual(missing_override.returncode, 2)
        self.assertIn("extra_vars/survey", missing_override.stderr)

        # Check job had null; apply passes an override address -> REFUSED.
        added_override = self._run(
            "launch",
            "agent-apply",
            "--limit",
            "node-a",
            "--check-job",
            "115",
            "--confirm-apply",
            "--survey",
            "awx_target_address=203.0.113.10",
        )
        self.assertEqual(added_override.returncode, 2)
        self.assertIn("extra_vars/survey", added_override.stderr)
        self.assertEqual(len(self.state.launch_posts), 1)

    def test_become_enabled_validation_when_omitted_on_job(self) -> None:
        omitted_ok = self._run(
            "launch",
            "agent-apply",
            "--limit",
            "node-a",
            "--check-job",
            "119",
            "--confirm-apply",
        )
        self.assertEqual(omitted_ok.returncode, 0, omitted_ok.stderr)
        self.assertEqual(len(self.state.launch_posts), 1)

        null_ok = self._run(
            "launch",
            "agent-apply",
            "--limit",
            "node-a",
            "--check-job",
            "120",
            "--confirm-apply",
        )
        self.assertEqual(null_ok.returncode, 0, null_ok.stderr)
        self.assertEqual(len(self.state.launch_posts), 2)

        mismatch = self._run(
            "launch",
            "become-mismatch-apply",
            "--check-job",
            "121",
            "--confirm-apply",
        )
        self.assertEqual(mismatch.returncode, 2, mismatch.stderr)
        self.assertIn("become_enabled does not match apply template", mismatch.stderr)
        self.assertEqual(len(self.state.launch_posts), 2)

    def test_launch_failed_job_falls_back_and_redacts(self) -> None:
        res = self._run("launch", "fail-check")
        self.assertEqual(res.returncode, 1)
        self.assertIn("[REDACTED]", res.stdout)
        self.assertIn("[AWX_URL]", res.stdout)
        self.assertNotIn(FAKE_TOKEN, res.stdout + res.stderr)
        self.assertNotIn(self.base_url, res.stdout + res.stderr)

    def test_job_events_stdout_is_redacted(self) -> None:
        res = self._run("launch", "redact-events-check")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("[REDACTED]", res.stdout)
        self.assertIn("[AWX_URL]", res.stdout)
        self.assertNotIn(FAKE_TOKEN, res.stdout + res.stderr)
        self.assertNotIn(self.base_url, res.stdout + res.stderr)

    def test_limit_guards_fail_closed(self) -> None:
        for args in [
            ("launch", "limited-check"),
            ("launch", "limited-check", "--limit", ""),
            ("launch", "limited-check", "--limit", "   "),
            ("launch", "limited-check", "--limit", "__limit_required__"),
            ("launch", "limited-check", "--limit", "all"),
            ("launch", "limited-check", "--limit", "node*"),
            ("launch", "limited-check", "--limit", "!node-a"),
            ("launch", "blank-limit-check"),
            ("launch", "default-all-limit-check"),
            ("launch", "default-node-limit-check"),
            ("launch", "demo-check", "--limit", "node-a"),
        ]:
            with self.subTest(args=args):
                res = self._run(*args)
                self.assertEqual(res.returncode, 2, res.stderr)
        self.assertEqual(self.state.launch_posts, [])

    def test_survey_guards_reject_password_and_invalid_values(self) -> None:
        pw_flag = self._run("launch", "pw-survey-check", "--survey", "api_secret=not-allowed")
        self.assertEqual(pw_flag.returncode, 2)
        self.assertIn("password-type survey field", pw_flag.stderr)

        pw_json = self._run(
            "launch", "pw-survey-check", "--survey-json", '{"api_secret": "not-allowed"}'
        )
        self.assertEqual(pw_json.returncode, 2)
        self.assertIn("password-type survey field", pw_json.stderr)

        unknown = self._run("launch", "survey-check", "--survey", "bad_var=1")
        self.assertEqual(unknown.returncode, 2)
        self.assertIn("Unknown survey variable", unknown.stderr)

        bad_choice = self._run(
            "launch",
            "survey-check",
            "--survey",
            "target_names=node-a",
            "--survey",
            "target_mode=invalid",
        )
        self.assertEqual(bad_choice.returncode, 2)
        self.assertIn("Invalid value for survey field", bad_choice.stderr)

        missing_req = self._run("launch", "survey-check")
        self.assertEqual(missing_req.returncode, 2)
        self.assertIn("Missing required survey field", missing_req.stderr)

        ok = self._run(
            "launch",
            "survey-check",
            "--survey",
            "target_names=node-a",
            "--survey",
            "target_mode=alpha",
        )
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertEqual(len(self.state.launch_posts), 1)
        _, sent = self.state.launch_posts[0]
        self.assertEqual(
            sent.get("extra_vars"),
            {"target_names": "node-a", "target_mode": "alpha"},
        )

    def test_security_guards_truncate_after_redact_and_hide_yaml_excerpts(self) -> None:
        remote_http = self._run("list", url="http://example.invalid")
        self.assertEqual(remote_http.returncode, 2)
        self.assertIn("https://", remote_http.stderr)

        # Token straddling byte 385..417 (across the 400-byte truncation boundary).
        boundary_body = ("x" * 385) + FAKE_TOKEN + " tail"
        with self.state.lock:
            self.state.force_status = 500
            self.state.force_body = boundary_body
        err = self._run("list")
        self.assertEqual(err.returncode, 2)
        self.assertIn("HTTP 500", err.stderr)
        self.assertNotIn(FAKE_TOKEN, err.stderr)
        self.assertNotIn(FAKE_TOKEN[:8], err.stderr)
        self.assertIn("[REDACTED]", err.stderr)

        # JSON unicode-escaped token straddling byte 385..417 (across truncation boundary).
        escaped_tok = "\\u0074" + FAKE_TOKEN[1:]
        with self.state.lock:
            self.state.force_status = 500
            self.state.force_body = '{"detail": "' + ("y" * 385) + escaped_tok + ' tail"}'
        escaped_err = self._run("list")
        self.assertEqual(escaped_err.returncode, 2)
        self.assertIn("HTTP 500", escaped_err.stderr)
        self.assertNotIn(FAKE_TOKEN, escaped_err.stderr)
        self.assertNotIn(FAKE_TOKEN[1:9], escaped_err.stderr)
        self.assertIn("[REDACTED]", escaped_err.stderr)

        # Malformed YAML error must not leak raw excerpt/sentinel.
        with self.state.lock:
            self.state.force_status = None
            self.state.force_body = ""
        bad_yaml = self._run("launch", "demo-apply", "--check-job", "117", "--confirm-apply")
        self.assertEqual(bad_yaml.returncode, 2)
        self.assertNotIn("SUPER_SECRET_SENTINEL", bad_yaml.stderr)

    def test_follow_and_status_existing_job(self) -> None:
        status_res = self._run("status", "100")
        self.assertEqual(status_res.returncode, 0, status_res.stderr)
        self.assertIn("id: 100", status_res.stdout)
        self.assertIn("name: demo-check", status_res.stdout)

        follow_res = self._run("follow", "100")
        self.assertEqual(follow_res.returncode, 0, follow_res.stderr)
        self.assertIn("PLAY RECAP ok=3 changed=0", follow_res.stdout)

    def test_workflow_list_inspect_launch_approve_and_follow(self) -> None:
        self.state.workflows = [
            {
                "id": 50,
                "name": "demo-workflow",
                "limit": "",
                "ask_limit_on_launch": False,
                "ask_variables_on_launch": False,
                "survey_enabled": False,
                "summary_fields": {"organization": {"name": "ExampleOrg"}},
            },
            {
                "id": 51,
                "name": "limited-workflow",
                "limit": "__limit_required__",
                "ask_limit_on_launch": True,
                "ask_variables_on_launch": False,
                "survey_enabled": False,
                "summary_fields": {"organization": {"name": "ExampleOrg"}},
            },
        ]
        self.state.wf_nodes[50] = [
            {
                "id": 1,
                "identifier": "demo-sync",
                "success_nodes": [2],
                "summary_fields": {"unified_job_template": {"name": "infra-cd", "unified_job_type": "project_update"}},
            },
            {
                "id": 2,
                "identifier": "demo-check",
                "success_nodes": [3],
                "summary_fields": {"unified_job_template": {"name": "demo-check", "unified_job_type": "job"}},
            },
            {
                "id": 3,
                "identifier": "demo-approval",
                "success_nodes": [4],
                "summary_fields": {"unified_job_template": {"name": "Approve demo-apply", "unified_job_type": "workflow_approval"}},
            },
            {
                "id": 4,
                "identifier": "demo-apply",
                "success_nodes": [],
                "summary_fields": {"unified_job_template": {"name": "demo-apply", "unified_job_type": "job"}},
            },
        ]
        self.state.jobs[150] = _job(150, "demo-check", "check", 1, status="successful")
        self.state.job_events[150] = [
            {"counter": 1, "stdout": "PLAY RECAP ok=3 changed=0\n", "visible_from_poll": 1},
        ]
        self.state.jobs[101] = _job(101, "demo-apply", "run", 2, status="successful")
        self.state.job_events[101] = [
            {"counter": 1, "stdout": f"apply ok token={FAKE_TOKEN}\n"},
        ]
        self.state.wf_jobs[500] = {"id": 500, "name": "demo-workflow", "status": "running", "failed": False, "elapsed": 2.0}
        self.state.wf_approvals[700] = {"id": 700, "name": "Approve demo-apply", "status": "pending", "can_approve_or_deny": True}
        self.state.wf_job_nodes[500] = [
            {"id": 1, "identifier": "demo-sync", "job": 99, "summary_fields": {"job": {"id": 99, "type": "project_update", "status": "successful"}}},
            {"id": 2, "identifier": "demo-check", "job": 150, "summary_fields": {"job": {"id": 150, "type": "job", "status": "successful"}}},
            {"id": 3, "identifier": "demo-approval", "job": 700, "summary_fields": {"job": {"id": 700, "type": "workflow_approval", "status": "pending"}}},
            {"id": 4, "identifier": "demo-apply", "job": None, "summary_fields": {"unified_job_template": {"unified_job_type": "job"}}},
        ]

        lw = self._run("list-workflows")
        self.assertEqual(lw.returncode, 0, lw.stderr)
        self.assertIn("demo-workflow", lw.stdout)
        self.assertIn("limited-workflow", lw.stdout)

        iw = self._run("inspect-workflow", "demo-workflow")
        self.assertEqual(iw.returncode, 0, iw.stderr)
        self.assertIn("demo-sync [project_update: infra-cd] -> on_success: demo-check", iw.stdout)
        self.assertIn("demo-approval [workflow_approval: Approve demo-apply] -> on_success: demo-apply", iw.stdout)

        # Missing/unsafe limit refused on limited-workflow.
        refused = self._run("launch-workflow", "limited-workflow")
        self.assertEqual(refused.returncode, 2)
        self.assertIn("requires an explicit --limit", refused.stderr)

        # Launch pauses at pending approval node with exit code 3.
        launched = self._run("launch-workflow", "demo-workflow")
        self.assertEqual(launched.returncode, 3, launched.stderr)
        self.assertIn("paused at pending approval node #700", launched.stderr)
        self.assertIn("PLAY RECAP ok=3 changed=0", launched.stdout)

        ws = self._run("workflow-status", "500")
        self.assertEqual(ws.returncode, 0, ws.stderr)
        self.assertIn("demo-approval", ws.stdout)
        self.assertIn("pending", ws.stdout)

        # Unauthorized approver refused fail-closed.
        self.state.wf_approvals[700]["can_approve_or_deny"] = False
        denied_perm = self._run("approve-workflow", "700", "--approve")
        self.assertEqual(denied_perm.returncode, 2)
        self.assertIn("not permitted", denied_perm.stderr)

        # Approve and follow to completion; verify token redaction in apply output.
        self.state.wf_approvals[700]["can_approve_or_deny"] = True
        appr = self._run("approve-workflow", "700", "--approve")
        self.assertEqual(appr.returncode, 0, appr.stderr)
        self.assertEqual(self.state.wf_approval_actions, [(700, "approve")])

        followed = self._run("follow-workflow", "500")
        self.assertEqual(followed.returncode, 0, followed.stderr)
        self.assertNotIn(FAKE_TOKEN, followed.stdout)
        self.assertIn("[REDACTED]", followed.stdout)
        self.assertIn("successful", followed.stderr)

        # Approving an already-resolved node fails closed.
        reapprove = self._run("approve-workflow", "700", "--approve")
        self.assertEqual(reapprove.returncode, 2)
        self.assertIn("not pending", reapprove.stderr)

        # Pending approval with 0 job_events falls back to /stdout/?format=txt.
        self.state.wf_approvals[700]["status"] = "pending"
        self.state.wf_jobs[500]["status"] = "running"
        self.state.wf_job_nodes[500][2]["summary_fields"]["job"]["status"] = "pending"
        self.state.jobs[151] = _job(151, "demo-check", "check", 1, status="successful")
        self.state.job_events[151] = []
        self.state.job_stdout[151] = f"FALLBACK CHECK OUTPUT token={FAKE_TOKEN}\n"
        self.state.wf_job_nodes[500][1]["job"] = 151
        self.state.wf_job_nodes[500][1]["summary_fields"]["job"]["id"] = 151
        fb = self._run("follow-workflow", "500")
        self.assertEqual(fb.returncode, 3, fb.stderr)
        self.assertIn("FALLBACK CHECK OUTPUT", fb.stdout)
        self.assertNotIn(FAKE_TOKEN, fb.stdout)
        self.assertIn("[REDACTED]", fb.stdout)


if __name__ == "__main__":
    unittest.main()
