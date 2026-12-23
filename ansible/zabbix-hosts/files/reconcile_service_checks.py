#!/usr/bin/env python3
"""Reconcile declarative Zabbix service checks via JSON-RPC API.

Reads JSON configuration (including API credentials and private host/URL specs)
from stdin so no secret, FQDN, or URL ever appears on the command line.
Supports --check (read-only: calls only *.get and user.login when no Bearer
token is supplied; never calls host.massadd, host.massremove, *.create, or
*.update).

Two-pass execution:
  1. Read-only preflight validates every host entry, enforces strict list types,
     rejects duplicate host declarations across entries, resolves templates, and
     checks templates vs unlink_templates conflicts (including name/host aliases)
     before any write RPC is sent.
  2. Apply reconciles each validated plan:
     - Optionally unlinks and clears explicitly listed DIRECTLY linked templates
       via host.massremove (templateids_clear) BEFORE linking additions so
       replacement templates with overlapping item keys do not collide.
       WARNING: templateids_clear irreversibly deletes inherited items,
       triggers, graphs, LLD rules, inherited web scenarios, and their history
       on that host. Absent templates in unlink_templates are a safe no-op;
       indirectly linked templates are not touched. Unlink-before-link is not
       atomic; if a later step fails, re-running converges.
     - Links missing templates via host.massadd.
     - Creates/updates declared non-inherited items (matched by key_).
     - Creates/updates declared non-inherited web scenarios (matched by name).
     - Creates/updates declared non-inherited triggers (matched by description,
       expanding {HOST} in expressions to the target host's technical name).
     - Never deletes unmanaged direct templates or host-owned items, web
       scenarios, or triggers.

Outputs a single JSON line: {"changed": bool, "changes": [...]}.
Never prints API tokens, passwords, host FQDNs, scenario URLs, or expressions.
"""

from __future__ import annotations

import json
import ssl
import sys
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Set, Tuple

INTERFACE_ITEM_TYPES = {"0", "12", "16", "20"}  # agent, IPMI, JMX, SNMP


class RedirectRefusedError(RuntimeError):
    """Raised when Zabbix returns a 3xx redirect (so Authorization never leaks)."""


class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse all 3xx redirects so Authorization headers can never leak."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise RedirectRefusedError(f"refusing HTTP redirect (status {code})")


def die(msg: str) -> None:
    print(json.dumps({"changed": False, "error": msg}))
    sys.exit(1)


def require_list_field(mapping: Dict[str, Any], key: str, label: str) -> List[Any]:
    """Return mapping[key] if list; [] only if omitted or None; else fail closed."""
    if key not in mapping or mapping[key] is None:
        return []
    val = mapping[key]
    if not isinstance(val, list):
        die(f"{label}: {key} must be a list")
    return val


class ZabbixClient:
    def __init__(
        self,
        api_url: str,
        auth_token: Optional[str],
        username: Optional[str],
        password: Optional[str],
        validate_certs: bool,
    ) -> None:
        self.api_url = api_url
        self.token = (auth_token or "").strip() or None
        self.username = username
        self.password = password
        self._req_id = 0
        ctx = ssl.create_default_context() if validate_certs else ssl._create_unverified_context()
        self._opener = urllib.request.build_opener(
            NoRedirectHandler(),
            urllib.request.HTTPSHandler(context=ctx),
        )

    def _raw_call(self, method: str, params: Any, *, use_auth: bool = True) -> Any:
        self._req_id += 1
        payload = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": self._req_id,
                "method": method,
                "params": params,
            }
        ).encode("utf-8")
        headers = {"Content-Type": "application/json-rpc"}
        if use_auth and self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        req = urllib.request.Request(
            self.api_url,
            data=payload,
            headers=headers,
            method="POST",
        )
        try:
            with self._opener.open(req, timeout=30) as resp:
                raw_body = resp.read().decode("utf-8", errors="replace")
        except RedirectRefusedError as exc:
            die(f"Zabbix API {method} failed: {exc}")
            raise
        except urllib.error.HTTPError as exc:
            die(f"Zabbix API {method} failed with HTTP {exc.code}")
            raise
        except Exception as exc:
            die(f"Zabbix API {method} request error: {type(exc).__name__}")
            raise
        try:
            parsed = json.loads(raw_body)
        except json.JSONDecodeError:
            die(f"Zabbix API {method} returned invalid JSON")
            raise
        if not isinstance(parsed, dict):
            die(f"Zabbix API {method} returned unexpected response shape")
        if "error" in parsed:
            err = parsed["error"]
            code = err.get("code") if isinstance(err, dict) else "unknown"
            msg = err.get("message") if isinstance(err, dict) else "API error"
            # Omit err["data"] because Zabbix may echo host FQDNs or URLs there.
            die(f"Zabbix API {method} error (code={code}): {msg}")
        return parsed.get("result")

    def ensure_auth(self) -> None:
        if self.token:
            return
        if not self.username or not self.password:
            die("neither auth_token nor username/password provided")
        result = self._raw_call(
            "user.login",
            {"username": self.username, "password": self.password},
            use_auth=False,
        )
        if not isinstance(result, str) or not result:
            die("user.login did not return a session token")
        self.token = result

    def call(self, method: str, params: Any) -> Any:
        self.ensure_auth()
        return self._raw_call(method, params, use_auth=True)


def normalize_step(step: Dict[str, Any]) -> Tuple[int, str, str, str, str, str]:
    step_no = step["step_no"] if "step_no" in step else step["no"]
    return (
        int(step_no),
        str(step["name"]),
        str(step["url"]),
        str(step.get("status_codes", "200")),
        str(int(step.get("follow_redirects", 1))),
        str(step.get("timeout", "15s")),
    )


def format_step_payload(step: Dict[str, Any]) -> Dict[str, Any]:
    step_no = step["step_no"] if "step_no" in step else step["no"]
    return {
        "no": int(step_no),
        "name": str(step["name"]),
        "url": str(step["url"]),
        "status_codes": str(step.get("status_codes", "200")),
        "follow_redirects": int(step.get("follow_redirects", 1)),
        "timeout": str(step.get("timeout", "15s")),
    }


def resolve_template_id(
    client: ZabbixClient,
    tname: str,
    label: str,
    *,
    required: bool = True,
) -> Optional[str]:
    res = client.call(
        "template.get",
        {
            "output": ["templateid", "host", "name"],
            "filter": {"name": [tname]},
        },
    )
    if isinstance(res, list) and not res:
        res = client.call(
            "template.get",
            {
                "output": ["templateid", "host", "name"],
                "filter": {"host": [tname]},
            },
        )
    if not isinstance(res, list):
        die(f"{label}: template '{tname}' lookup returned invalid response")
    if len(res) == 0:
        if not required:
            return None
        die(f"{label}: template '{tname}' not found")
    if len(res) > 1:
        die(f"{label}: template '{tname}' is ambiguous (matches={len(res)})")
    return str(res[0]["templateid"])


def select_agent_interface_id(interfaces: List[Dict[str, Any]], label: str) -> str:
    agents = [i for i in interfaces if str(i.get("type")) == "1"]
    if not agents:
        die(f"{label}: host has no Zabbix agent interface")
    primary = [i for i in agents if str(i.get("main")) == "1"]
    chosen = primary[0] if primary else agents[0]
    return str(chosen["interfaceid"])


def _validate_items(items: List[Any], label: str) -> List[Dict[str, Any]]:
    validated: List[Dict[str, Any]] = []
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            die(f"{label}: items[{idx}] must be a mapping")
        if not isinstance(item.get("key"), str) or not item["key"].strip():
            die(f"{label}: items[{idx}] missing required 'key' field")
        if not isinstance(item.get("name"), str) or not item["name"].strip():
            die(f"{label}: items[{idx}] missing required 'name' field")
        validated.append(item)
    return validated


def _validate_scenarios(scenarios: List[Any], label: str) -> List[Dict[str, Any]]:
    validated: List[Dict[str, Any]] = []
    for idx, sc in enumerate(scenarios):
        if not isinstance(sc, dict):
            die(f"{label}: web_scenarios[{idx}] must be a mapping")
        sc_name = sc.get("name")
        if not isinstance(sc_name, str) or not sc_name.strip():
            die(f"{label}: web_scenarios[{idx}] missing required 'name' field")
        raw_steps = require_list_field(sc, "steps", f"{label}: web_scenarios[{idx}]")
        if not raw_steps:
            die(f"{label}: web scenario '{sc_name}' has no steps")
        for sidx, step in enumerate(raw_steps):
            if not isinstance(step, dict):
                die(f"{label}: web_scenarios[{idx}].steps[{sidx}] must be a mapping")
            if "step_no" not in step and "no" not in step:
                die(f"{label}: web_scenarios[{idx}].steps[{sidx}] missing step_no")
            if not isinstance(step.get("name"), str) or not step["name"].strip():
                die(f"{label}: web_scenarios[{idx}].steps[{sidx}] missing required 'name' field")
            if not isinstance(step.get("url"), str) or not step["url"].strip():
                die(f"{label}: web_scenarios[{idx}].steps[{sidx}] missing required 'url' field")
        validated.append(sc)
    return validated


def _validate_triggers(triggers: List[Any], label: str) -> List[Dict[str, Any]]:
    validated: List[Dict[str, Any]] = []
    for idx, tr in enumerate(triggers):
        if not isinstance(tr, dict):
            die(f"{label}: triggers[{idx}] must be a mapping")
        if not isinstance(tr.get("description"), str) or not tr["description"].strip():
            die(f"{label}: triggers[{idx}] missing required 'description' field")
        if not isinstance(tr.get("expression"), str) or not tr["expression"].strip():
            die(f"{label}: triggers[{idx}] missing required 'expression' field")
        validated.append(tr)
    return validated


def plan_host(
    client: ZabbixClient,
    spec: Dict[str, Any],
    label: str,
    seen_hostids: Set[str],
) -> Dict[str, Any]:
    """Read-only Pass 1: validate and resolve a host spec before any writes."""
    host_name = spec.get("host")
    if not isinstance(host_name, str) or not host_name.strip():
        die(f"{label}: missing required 'host' field")

    hosts = client.call(
        "host.get",
        {
            "output": ["hostid", "host"],
            "filter": {"host": [host_name]},
            "selectParentTemplates": ["templateid", "name", "host"],
            "selectInterfaces": ["interfaceid", "type", "main"],
        },
    )
    if not isinstance(hosts, list) or len(hosts) != 1:
        count = len(hosts) if isinstance(hosts, list) else "invalid"
        die(f"{label}: host lookup returned {count} matches (expected 1)")

    host_obj = hosts[0]
    hostid = str(host_obj["hostid"])
    if hostid in seen_hostids:
        die(f"{label}: duplicate host declaration in service_checks")
    seen_hostids.add(hostid)

    tech_host = str(host_obj["host"])
    linked_ids = {str(t["templateid"]) for t in (host_obj.get("parentTemplates") or [])}
    interfaces = host_obj.get("interfaces") or []

    desired_templates = require_list_field(spec, "templates", label)
    unlink_templates = require_list_field(spec, "unlink_templates", label)

    resolved_desired: List[Tuple[str, str]] = []
    desired_ids: Set[str] = set()
    for tname in desired_templates:
        if not isinstance(tname, str) or not tname.strip():
            die(f"{label}: invalid template entry")
        tid = resolve_template_id(client, tname, label, required=True)
        assert tid is not None
        if tid not in desired_ids:
            desired_ids.add(tid)
            resolved_desired.append((tid, tname))

    resolved_unlink: List[Tuple[str, str]] = []
    unlink_ids: Set[str] = set()
    for tname in unlink_templates:
        if not isinstance(tname, str) or not tname.strip():
            die(f"{label}: invalid unlink_templates entry")
        # Absent templates in unlink_templates are a safe no-op; ambiguity still fails closed.
        tid = resolve_template_id(client, tname, label, required=False)
        if tid is not None and tid not in unlink_ids:
            unlink_ids.add(tid)
            resolved_unlink.append((tid, tname))

    overlap = desired_ids & unlink_ids
    if overlap:
        conflicts = sorted(tname for tid, tname in resolved_unlink if tid in overlap)
        die(
            f"{label}: template(s) cannot appear in both templates and unlink_templates: "
            f"{', '.join(conflicts)}"
        )

    items = _validate_items(require_list_field(spec, "items", label), label)
    scenarios = _validate_scenarios(require_list_field(spec, "web_scenarios", label), label)
    triggers = _validate_triggers(require_list_field(spec, "triggers", label), label)

    return {
        "label": label,
        "hostid": hostid,
        "tech_host": tech_host,
        "linked_ids": linked_ids,
        "interfaces": interfaces,
        "resolved_desired": resolved_desired,
        "resolved_unlink": resolved_unlink,
        "items": items,
        "web_scenarios": scenarios,
        "triggers": triggers,
    }


def apply_host(
    client: ZabbixClient,
    plan: Dict[str, Any],
    check_mode: bool,
    changes: List[str],
) -> None:
    """Pass 2: apply a validated host plan (no writes when check_mode is True)."""
    label: str = plan["label"]
    hostid: str = plan["hostid"]
    tech_host: str = plan["tech_host"]
    linked_ids: Set[str] = plan["linked_ids"]
    interfaces: List[Dict[str, Any]] = plan["interfaces"]

    # 1a. Opt-in unlink+clear BEFORE linking additions (avoids duplicate-key collisions on swaps).
    to_unlink_ids: List[str] = []
    for tid, tname in plan["resolved_unlink"]:
        if tid in linked_ids:
            to_unlink_ids.append(tid)
            changes.append(f"{label}: unlink_clear_template {tname}")
    if to_unlink_ids and not check_mode:
        client.call(
            "host.massremove",
            {
                "hostids": [hostid],
                "templateids_clear": to_unlink_ids,
            },
        )

    # 1b. Additive template links via host.massadd.
    missing_template_ids: List[str] = []
    for tid, tname in plan["resolved_desired"]:
        if tid not in linked_ids:
            missing_template_ids.append(tid)
            changes.append(f"{label}: link_template {tname}")
    if missing_template_ids and not check_mode:
        client.call(
            "host.massadd",
            {
                "hosts": [{"hostid": hostid}],
                "templates": [{"templateid": tid} for tid in missing_template_ids],
            },
        )

    # 2. Items (matched by key_, non-inherited only)
    desired_items: List[Dict[str, Any]] = plan["items"]
    if desired_items:
        existing_items_raw = client.call(
            "item.get",
            {
                "hostids": [hostid],
                "inherited": False,
                "output": [
                    "itemid",
                    "name",
                    "key_",
                    "type",
                    "value_type",
                    "delay",
                    "status",
                    "interfaceid",
                ],
            },
        )
        existing_items = {str(it["key_"]): it for it in (existing_items_raw or [])}
        agent_ifid: Optional[str] = None

        for item in desired_items:
            key = str(item["key"])
            name = str(item["name"])
            itype = int(item.get("type", 0))
            vtype = int(item.get("value_type", 3))
            delay = str(item.get("delay", "1m"))
            status = int(item.get("status", 0))
            needs_if = str(itype) in INTERFACE_ITEM_TYPES
            if needs_if and agent_ifid is None:
                agent_ifid = select_agent_interface_id(interfaces, label)

            existing = existing_items.get(key)
            if existing is None:
                changes.append(f"{label}: create_item {key}")
                if not check_mode:
                    params: Dict[str, Any] = {
                        "hostid": hostid,
                        "name": name,
                        "key_": key,
                        "type": itype,
                        "value_type": vtype,
                        "delay": delay,
                        "status": status,
                    }
                    if needs_if:
                        params["interfaceid"] = agent_ifid
                    client.call("item.create", params)
            else:
                drift = (
                    str(existing.get("name", "")) != name
                    or str(existing.get("type", "")) != str(itype)
                    or str(existing.get("value_type", "")) != str(vtype)
                    or str(existing.get("delay", "")) != delay
                    or str(existing.get("status", "")) != str(status)
                    or (needs_if and str(existing.get("interfaceid", "")) != str(agent_ifid))
                )
                if drift:
                    changes.append(f"{label}: update_item {key}")
                    if not check_mode:
                        params = {
                            "itemid": str(existing["itemid"]),
                            "name": name,
                            "type": itype,
                            "value_type": vtype,
                            "delay": delay,
                            "status": status,
                        }
                        if needs_if:
                            params["interfaceid"] = agent_ifid
                        client.call("item.update", params)

    # 3. Web scenarios (matched by name, non-inherited only)
    desired_scenarios: List[Dict[str, Any]] = plan["web_scenarios"]
    if desired_scenarios:
        existing_ht_raw = client.call(
            "httptest.get",
            {
                "hostids": [hostid],
                "inherited": False,
                "output": [
                    "httptestid",
                    "name",
                    "delay",
                    "retries",
                    "verify_peer",
                    "verify_host",
                    "status",
                ],
                "selectSteps": [
                    "httpstepid",
                    "name",
                    "url",
                    "status_codes",
                    "follow_redirects",
                    "timeout",
                    "no",
                ],
            },
        )
        existing_ht = {str(ht["name"]): ht for ht in (existing_ht_raw or [])}

        for sc in desired_scenarios:
            sc_name = str(sc["name"])
            delay = str(sc.get("delay", "1m"))
            retries = int(sc.get("retries", 2))
            verify_peer = int(sc.get("verify_peer", 1))
            verify_host = int(sc.get("verify_host", 1))
            status = int(sc.get("status", 0))
            raw_steps = sc["steps"]
            desired_steps_payload = sorted(
                (format_step_payload(s) for s in raw_steps),
                key=lambda s: s["no"],
            )
            desired_steps_norm = sorted(normalize_step(s) for s in raw_steps)

            existing = existing_ht.get(sc_name)
            if existing is None:
                changes.append(f"{label}: create_httptest {sc_name}")
                if not check_mode:
                    client.call(
                        "httptest.create",
                        {
                            "hostid": hostid,
                            "name": sc_name,
                            "delay": delay,
                            "retries": retries,
                            "verify_peer": verify_peer,
                            "verify_host": verify_host,
                            "status": status,
                            "steps": desired_steps_payload,
                        },
                    )
            else:
                existing_steps_norm = sorted(
                    normalize_step(s) for s in (existing.get("steps") or [])
                )
                drift = (
                    str(existing.get("delay", "")) != delay
                    or str(existing.get("retries", "")) != str(retries)
                    or str(existing.get("verify_peer", "")) != str(verify_peer)
                    or str(existing.get("verify_host", "")) != str(verify_host)
                    or str(existing.get("status", "")) != str(status)
                    or existing_steps_norm != desired_steps_norm
                )
                if drift:
                    changes.append(f"{label}: update_httptest {sc_name}")
                    if not check_mode:
                        client.call(
                            "httptest.update",
                            {
                                "httptestid": str(existing["httptestid"]),
                                "delay": delay,
                                "retries": retries,
                                "verify_peer": verify_peer,
                                "verify_host": verify_host,
                                "status": status,
                                "steps": desired_steps_payload,
                            },
                        )

    # 4. Triggers (matched by description, non-inherited only)
    desired_triggers: List[Dict[str, Any]] = plan["triggers"]
    if desired_triggers:
        existing_tr_raw = client.call(
            "trigger.get",
            {
                "hostids": [hostid],
                "inherited": False,
                "expandExpression": True,
                "output": ["triggerid", "description", "expression", "priority", "status"],
            },
        )
        existing_tr = {str(tr["description"]): tr for tr in (existing_tr_raw or [])}

        for tr in desired_triggers:
            desc = str(tr["description"])
            expr = str(tr["expression"]).replace("{HOST}", tech_host)
            priority = int(tr.get("priority", 3))
            status = int(tr.get("status", 0))

            existing = existing_tr.get(desc)
            if existing is None:
                changes.append(f"{label}: create_trigger {desc}")
                if not check_mode:
                    client.call(
                        "trigger.create",
                        {
                            "description": desc,
                            "expression": expr,
                            "priority": priority,
                            "status": status,
                        },
                    )
            else:
                drift = (
                    str(existing.get("expression", "")) != expr
                    or str(existing.get("priority", "")) != str(priority)
                    or str(existing.get("status", "")) != str(status)
                )
                if drift:
                    changes.append(f"{label}: update_trigger {desc}")
                    if not check_mode:
                        client.call(
                            "trigger.update",
                            {
                                "triggerid": str(existing["triggerid"]),
                                "expression": expr,
                                "priority": priority,
                                "status": status,
                            },
                        )


def main() -> None:
    try:
        _run()
    except SystemExit:
        raise
    except Exception as exc:
        tb = exc.__traceback__
        while tb is not None and tb.tb_next is not None:
            tb = tb.tb_next
        line = tb.tb_lineno if tb is not None else 0
        die(f"unexpected error: {type(exc).__name__} at line {line}")


def _run() -> None:
    cli_check = "--check" in sys.argv[1:]
    raw_cfg = sys.stdin.read()
    if not raw_cfg.strip():
        die("empty configuration input")
    try:
        cfg = json.loads(raw_cfg)
    except json.JSONDecodeError:
        die("invalid JSON configuration")
    if not isinstance(cfg, dict):
        die("configuration must be a JSON object")

    check_mode = cli_check or bool(cfg.get("check_mode", False))
    api_url = cfg.get("api_url")
    if not isinstance(api_url, str) or not api_url.strip():
        die("missing api_url")
    service_checks = require_list_field(cfg, "service_checks", "config")

    client = ZabbixClient(
        api_url=api_url.strip(),
        auth_token=cfg.get("auth_token"),
        username=cfg.get("username"),
        password=cfg.get("password"),
        validate_certs=bool(cfg.get("validate_certs", True)),
    )

    # Pass 1: validate and resolve ALL hosts/templates before any write RPC.
    plans: List[Dict[str, Any]] = []
    seen_hostids: Set[str] = set()
    for idx, spec in enumerate(service_checks):
        if not isinstance(spec, dict):
            die(f"host[{idx}]: entry must be a mapping")
        label = str(spec.get("label") or f"host[{idx}]")
        plans.append(plan_host(client, spec, label, seen_hostids))

    # Pass 2: apply validated plans (read-only when check_mode is True).
    changes: List[str] = []
    for plan in plans:
        apply_host(client, plan, check_mode, changes)

    print(json.dumps({"changed": bool(changes), "changes": changes}))


if __name__ == "__main__":
    main()
