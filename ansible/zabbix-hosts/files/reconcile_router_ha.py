#!/usr/bin/env python3
"""Reconcile Zabbix NetBird routing-peer HA monitoring and trigger dependencies (CODE-176).

Reads JSON configuration (including API credentials and site definitions) from stdin
so no secret or private hostname ever appears on the command line. Supports check_mode
(read-only: calls only *.get plus user.login/user.logout when password auth is used).

Two-pass execution:
  1. Read-only pass validates every site entry, resolves router hosts, enabled
     agent.ping items, optional netbird.connected items, existing triggers (rejecting
     duplicates), and downstream host triggers for additive dependency links.
  2. Apply pass creates/updates items, per-router triggers, site composite triggers
     ("All <label> NetBird routing peers are offline" and, when >=2 routers,
     "<label> NetBird routing HA degraded (routing peer offline)" depending on All
     offline), and additively attaches the All-offline dependency to matching triggers
     on other ordinary hosts in the site's host group.

Outputs a single sanitized JSON line with counts only. Never prints tokens, passwords,
hostnames/FQDNs, expressions, or Zabbix error message/data fields.
"""

from __future__ import annotations

import ipaddress
import json
import re
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, NoReturn, Optional, Set, Tuple

VALID_LABEL_RE = re.compile(r"^[A-Za-z0-9._ -]{1,64}$")
VALID_HOST_RE = re.compile(r"^[A-Za-z0-9._ -]+$")
VALID_WINDOW_RE = re.compile(r"^[1-9][0-9]*[smh]$")
NETBIRD_ITEM_KEY = "netbird.connected"
NETBIRD_ITEM_NAME = "NetBird daemon connected"
NETBIRD_TRIGGER_DESC = "NetBird daemon disconnected on {HOST.NAME}"


class RedirectRefusedError(RuntimeError):
    """Raised when Zabbix returns a 3xx redirect (so Authorization never leaks)."""


class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse all 3xx redirects so Authorization headers can never leak."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise RedirectRefusedError(f"refusing HTTP redirect (status {code})")


_WRITE_MADE = False


def die(msg: str) -> NoReturn:
    print(json.dumps({"changed": _WRITE_MADE, "error": msg}))
    sys.exit(1)


def _is_positive_id(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return value > 0
    if isinstance(value, str):
        return bool(re.fullmatch(r"[1-9][0-9]*", value))
    return False


def _window_to_seconds(window: str) -> int:
    num = int(window[:-1])
    unit = window[-1]
    if unit == "s":
        return num
    if unit == "m":
        return num * 60
    return num * 3600


def _is_loopback_host(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def validate_api_url(value: Any) -> str:
    url = validate_nonempty_str(value, "api_url").strip()
    parsed = urllib.parse.urlparse(url)
    if parsed.username is not None or parsed.password is not None:
        die("api_url must not contain embedded credentials")
    if not parsed.hostname:
        die("api_url must include a valid hostname")
    scheme = parsed.scheme.lower()
    if scheme == "https":
        return url
    if scheme == "http" and _is_loopback_host(parsed.hostname):
        return url
    die("api_url must use https:// (plain http:// is allowed only for loopback addresses)")


def validate_nonempty_str(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        die(f"{field} must be a non-empty string")
    return value


def validate_bool(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        die(f"{field} must be a boolean")
    return value


def validate_priority(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0 or value > 5:
        die(f"{field} must be an integer between 0 and 5")
    return value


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
        self._created_session = False
        self._req_id = 0
        ctx = ssl.create_default_context() if validate_certs else ssl._create_unverified_context()
        self._opener = urllib.request.build_opener(
            NoRedirectHandler(),
            urllib.request.HTTPSHandler(context=ctx),
        )

    def _raw_call(self, method: str, params: Any, *, use_auth: bool = True) -> Any:
        self._req_id += 1
        expected_id = self._req_id
        payload = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": expected_id,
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
        except urllib.error.HTTPError as exc:
            die(f"Zabbix API {method} failed with HTTP {exc.code}")
        except Exception as exc:
            die(f"Zabbix API {method} request error: {type(exc).__name__}")
        try:
            parsed = json.loads(raw_body)
        except json.JSONDecodeError:
            die(f"Zabbix API {method} returned invalid JSON")
        if not isinstance(parsed, dict):
            die(f"Zabbix API {method} returned unexpected response shape")
        resp_id = parsed.get("id")
        if (
            parsed.get("jsonrpc") != "2.0"
            or isinstance(resp_id, bool)
            or not isinstance(resp_id, int)
            or resp_id != expected_id
        ):
            die(f"Zabbix API {method} returned mismatched JSON-RPC envelope")
        has_result = "result" in parsed
        has_error = "error" in parsed
        if has_result == has_error:
            die(f"Zabbix API {method} returned malformed JSON-RPC envelope")
        if has_error:
            err = parsed["error"]
            raw_code = err.get("code") if isinstance(err, dict) else None
            code = (
                raw_code
                if isinstance(raw_code, int) and not isinstance(raw_code, bool)
                else "unknown"
            )
            die(f"Zabbix API {method} error (code={code})")
        return parsed["result"]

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
        self._created_session = True

    def call(self, method: str, params: Any) -> Any:
        self.ensure_auth()
        return self._raw_call(method, params, use_auth=True)

    def close(self) -> None:
        if not self._created_session or not self.token:
            return
        try:
            self._req_id += 1
            payload = json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": self._req_id,
                    "method": "user.logout",
                    "params": [],
                }
            ).encode("utf-8")
            req = urllib.request.Request(
                self.api_url,
                data=payload,
                headers={
                    "Content-Type": "application/json-rpc",
                    "Authorization": f"Bearer {self.token}",
                },
                method="POST",
            )
            with self._opener.open(req, timeout=10):
                pass
        except Exception:
            pass
        finally:
            self._created_session = False


def _validate_write_id(method: str, result: Any, id_key: str, expected_id: Optional[str] = None) -> str:
    if not isinstance(result, dict):
        die(f"Zabbix API {method} returned unexpected response shape")
    ids = result.get(id_key)
    if not isinstance(ids, list) or len(ids) != 1 or not _is_positive_id(ids[0]):
        die(f"Zabbix API {method} did not return expected {id_key}")
    got = str(ids[0])
    if expected_id is not None and got != expected_id:
        die(f"Zabbix API {method} returned unexpected {id_key}")
    return got


def _find_unique_trigger(
    triggers: List[Dict[str, Any]],
    description: str,
    context_label: str,
) -> Optional[Dict[str, Any]]:
    matches = [t for t in triggers if isinstance(t, dict) and str(t.get("description", "")) == description]
    if len(matches) > 1:
        die(f"{context_label}: duplicate matching triggers found")
    return matches[0] if matches else None


def _dep_ids(trigger: Dict[str, Any], context_label: str) -> List[str]:
    if "dependencies" not in trigger:
        die(f"{context_label}: trigger response missing dependencies field")
    raw = trigger["dependencies"]
    if not isinstance(raw, list):
        die(f"{context_label}: trigger dependencies field is not a list")
    out: List[str] = []
    for item in raw:
        if not isinstance(item, dict) or not _is_positive_id(item.get("triggerid")):
            die(f"{context_label}: trigger dependencies contains an invalid triggerid")
        tid = str(item["triggerid"])
        if tid not in out:
            out.append(tid)
    return out


def _normalize_site(entry: Any, idx: int) -> Dict[str, Any]:
    ctx = f"site[{idx}]"
    if not isinstance(entry, dict):
        die(f"router_ha[{idx}] must be a mapping")
    label = validate_nonempty_str(entry.get("label"), f"{ctx}.label").strip()
    if not VALID_LABEL_RE.fullmatch(label):
        die(f"{ctx}.label contains invalid characters")
    host_group = validate_nonempty_str(entry.get("host_group"), f"{ctx}.host_group").strip()
    routers_raw = entry.get("routers")
    if not isinstance(routers_raw, list) or not routers_raw:
        die(f"{ctx}: routers must be a non-empty list")

    routers: List[Dict[str, Any]] = []
    seen_hosts: Set[str] = set()
    for r_idx, r_entry in enumerate(routers_raw):
        if not isinstance(r_entry, dict):
            die(f"{ctx}.routers[{r_idx}] must be a mapping")
        r_host = validate_nonempty_str(r_entry.get("host"), f"{ctx}.routers[{r_idx}].host").strip()
        if not VALID_HOST_RE.fullmatch(r_host):
            die(f"{ctx}.routers[{r_idx}].host contains invalid characters")
        if r_host in seen_hosts:
            die(f"{ctx}: duplicate router host in site definition")
        seen_hosts.add(r_host)
        mon_nb = validate_bool(
            r_entry.get("monitor_netbird_status", False),
            f"{ctx}.routers[{r_idx}].monitor_netbird_status",
        )
        routers.append({"host": r_host, "monitor_netbird_status": mon_nb})

    cfg_deps = validate_bool(entry.get("configure_dependencies", False), f"{ctx}.configure_dependencies")
    dep_desc = ""
    if cfg_deps:
        dep_desc = validate_nonempty_str(
            entry.get("dependent_trigger_description"),
            f"{ctx}.dependent_trigger_description",
        )
    nodata_window = validate_nonempty_str(entry.get("nodata_window", "5m"), f"{ctx}.nodata_window").strip()
    if not VALID_WINDOW_RE.fullmatch(nodata_window):
        die(f"{ctx}.nodata_window must match ^[1-9][0-9]*[smh]$")
    if _window_to_seconds(nodata_window) < 30:
        die(f"{ctx}.nodata_window must be at least 30s")
    prio_all = validate_priority(entry.get("priority_all_offline", 4), f"{ctx}.priority_all_offline")
    prio_deg = validate_priority(entry.get("priority_degraded", 3), f"{ctx}.priority_degraded")

    return {
        "index": idx,
        "ctx": ctx,
        "label": label,
        "host_group": host_group,
        "routers": routers,
        "configure_dependencies": cfg_deps,
        "dependent_trigger_description": dep_desc,
        "nodata_window": nodata_window,
        "priority_all_offline": prio_all,
        "priority_degraded": prio_deg,
    }


def _router_term(host: str, nodata_window: str, monitor_nb: bool) -> str:
    ping_term = f"nodata(/{host}/agent.ping,{nodata_window})=1"
    if monitor_nb:
        return f"({ping_term} or max(/{host}/{NETBIRD_ITEM_KEY},#3)=0)"
    return ping_term


def _main_agent_interface_id(host: Dict[str, Any], label: str) -> str:
    ifaces = host.get("interfaces") or []
    if not isinstance(ifaces, list):
        die(f"{label}: router interfaces missing")
    for iface in ifaces:
        if isinstance(iface, dict) and str(iface.get("type", "")) == "1" and str(iface.get("main", "")) == "1":
            iid = str(iface.get("interfaceid", "")).strip()
            if iid:
                return iid
    die(f"{label}: router host lacks a main Zabbix agent interface")


def _plan_site(client: ZabbixClient, site: Dict[str, Any]) -> Dict[str, Any]:
    ctx = site["ctx"]
    label = site["label"]
    router_hosts = [r["host"] for r in site["routers"]]
    hosts_raw = client.call(
        "host.get",
        {
            "output": ["hostid", "host", "status", "flags"],
            "filter": {"host": router_hosts},
            "selectInterfaces": ["interfaceid", "type", "main"],
        },
    )
    if not isinstance(hosts_raw, list):
        die(f"{ctx}: host.get returned unexpected response shape")
    host_by_name: Dict[str, Dict[str, Any]] = {}
    for h in hosts_raw:
        if isinstance(h, dict):
            host_by_name[str(h.get("host", ""))] = h
    if len(host_by_name) != len(router_hosts):
        die(f"{ctx}: one or more configured routing peer hosts do not exist in Zabbix")

    router_hostids: List[str] = []
    router_info: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
    for r in site["routers"]:
        h = host_by_name[r["host"]]
        if str(h.get("flags", "0")) != "0":
            die(f"{ctx}: routing peer must be an ordinary host (flags=0)")
        if str(h.get("status", "")) != "0":
            die(f"{ctx}: routing peer host must be enabled (status=0) in Zabbix")
        router_hostids.append(str(h["hostid"]))
        router_info.append((r, h))

    ping_items = client.call(
        "item.get",
        {
            "hostids": router_hostids,
            "filter": {"key_": ["agent.ping"]},
            "output": ["itemid", "hostid", "status"],
        },
    )
    if not isinstance(ping_items, list):
        die(f"{ctx}: item.get (agent.ping) returned unexpected response shape")
    enabled_ping_hostids = {
        str(it["hostid"]) for it in ping_items if isinstance(it, dict) and str(it.get("status", "")) == "0"
    }
    if len(enabled_ping_hostids) != len(router_hostids):
        die(f"{ctx}: every routing peer must have an enabled agent.ping item")

    nb_items_raw = client.call(
        "item.get",
        {
            "hostids": router_hostids,
            "filter": {"key_": [NETBIRD_ITEM_KEY]},
            "output": ["itemid", "hostid", "name", "type", "value_type", "delay", "status", "interfaceid"],
        },
    )
    if not isinstance(nb_items_raw, list):
        die(f"{ctx}: item.get ({NETBIRD_ITEM_KEY}) returned unexpected response shape")
    nb_item_by_hostid = {str(it["hostid"]): it for it in nb_items_raw if isinstance(it, dict)}

    router_triggers_raw = client.call(
        "trigger.get",
        {
            "hostids": router_hostids,
            "inherited": False,
            "expandExpression": True,
            "output": ["triggerid", "description", "expression", "priority", "status"],
            "selectDependencies": ["triggerid"],
            "selectHosts": ["hostid"],
        },
    )
    if not isinstance(router_triggers_raw, list):
        die(f"{ctx}: trigger.get (routers) returned unexpected response shape")

    terms = [_router_term(r["host"], site["nodata_window"], r["monitor_netbird_status"]) for r in site["routers"]]
    all_desc = f"All {label} NetBird routing peers are offline"
    all_expr = " and ".join(terms)
    existing_all = _find_unique_trigger(router_triggers_raw, all_desc, ctx)
    all_plan: Dict[str, Any] = {"action": "noop", "triggerid": str(existing_all["triggerid"]) if existing_all else None}
    if existing_all is None:
        all_plan = {
            "action": "create",
            "triggerid": None,
            "payload": {
                "description": all_desc,
                "expression": all_expr,
                "priority": site["priority_all_offline"],
                "status": 0,
            },
        }
    else:
        drift = (
            str(existing_all.get("expression", "")) != all_expr
            or str(existing_all.get("priority", "")) != str(site["priority_all_offline"])
            or str(existing_all.get("status", "")) != "0"
        )
        if drift:
            all_plan = {
                "action": "update",
                "triggerid": str(existing_all["triggerid"]),
                "payload": {
                    "triggerid": str(existing_all["triggerid"]),
                    "expression": all_expr,
                    "priority": site["priority_all_offline"],
                    "status": 0,
                },
            }

    per_router_priority = site["priority_degraded"] if len(site["routers"]) >= 2 else site["priority_all_offline"]
    all_tid_known = all_plan["triggerid"]

    items_to_create: List[Dict[str, Any]] = []
    items_to_update: List[Dict[str, Any]] = []
    per_router_triggers_create: List[Dict[str, Any]] = []
    per_router_triggers_update: List[Dict[str, Any]] = []

    for r, h in router_info:
        if not r["monitor_netbird_status"]:
            continue
        hostid = str(h["hostid"])
        iface_id = _main_agent_interface_id(h, ctx)
        existing_item = nb_item_by_hostid.get(hostid)
        if existing_item is None:
            items_to_create.append(
                {
                    "hostid": hostid,
                    "name": NETBIRD_ITEM_NAME,
                    "key_": NETBIRD_ITEM_KEY,
                    "type": 0,
                    "value_type": 3,
                    "interfaceid": iface_id,
                    "delay": "1m",
                    "status": 0,
                }
            )
        else:
            drift = (
                str(existing_item.get("name", "")) != NETBIRD_ITEM_NAME
                or str(existing_item.get("type", "")) != "0"
                or str(existing_item.get("value_type", "")) != "3"
                or str(existing_item.get("delay", "")) != "1m"
                or str(existing_item.get("status", "")) != "0"
                or str(existing_item.get("interfaceid", "")) != iface_id
            )
            if drift:
                items_to_update.append(
                    {
                        "itemid": str(existing_item["itemid"]),
                        "name": NETBIRD_ITEM_NAME,
                        "type": 0,
                        "value_type": 3,
                        "interfaceid": iface_id,
                        "delay": "1m",
                        "status": 0,
                    }
                )

        host_triggers = [
            t
            for t in router_triggers_raw
            if isinstance(t, dict) and [str(x.get("hostid", "")) for x in (t.get("hosts") or [])] == [hostid]
        ]
        existing_nb_tr = _find_unique_trigger(host_triggers, NETBIRD_TRIGGER_DESC, ctx)
        nb_expr = f"max(/{r['host']}/{NETBIRD_ITEM_KEY},#3)=0"
        if existing_nb_tr is None:
            per_router_triggers_create.append(
                {
                    "description": NETBIRD_TRIGGER_DESC,
                    "expression": nb_expr,
                    "priority": per_router_priority,
                    "status": 0,
                }
            )
        else:
            existing_deps = _dep_ids(existing_nb_tr, ctx)
            dep_missing = all_tid_known is None or all_tid_known not in existing_deps
            drift = (
                str(existing_nb_tr.get("expression", "")) != nb_expr
                or str(existing_nb_tr.get("priority", "")) != str(per_router_priority)
                or str(existing_nb_tr.get("status", "")) != "0"
                or dep_missing
            )
            if drift:
                per_router_triggers_update.append(
                    {
                        "existing_deps": existing_deps,
                        "payload": {
                            "triggerid": str(existing_nb_tr["triggerid"]),
                            "expression": nb_expr,
                            "priority": per_router_priority,
                            "status": 0,
                        },
                    }
                )

    deg_plan: Dict[str, Any] = {"action": "skip"}
    if len(site["routers"]) >= 2:
        deg_desc = f"{label} NetBird routing HA degraded (routing peer offline)"
        deg_expr = " or ".join(terms)
        existing_deg = _find_unique_trigger(router_triggers_raw, deg_desc, ctx)
        if existing_deg is None:
            deg_plan = {
                "action": "create",
                "payload": {
                    "description": deg_desc,
                    "expression": deg_expr,
                    "priority": site["priority_degraded"],
                    "status": 0,
                },
            }
        else:
            existing_deps = _dep_ids(existing_deg, ctx)
            dep_missing = all_tid_known is None or all_tid_known not in existing_deps
            drift = (
                str(existing_deg.get("expression", "")) != deg_expr
                or str(existing_deg.get("priority", "")) != str(site["priority_degraded"])
                or str(existing_deg.get("status", "")) != "0"
                or dep_missing
            )
            if drift:
                deg_plan = {
                    "action": "update",
                    "existing_deps": existing_deps,
                    "payload": {
                        "triggerid": str(existing_deg["triggerid"]),
                        "expression": deg_expr,
                        "priority": site["priority_degraded"],
                        "status": 0,
                    },
                }
            else:
                deg_plan = {"action": "noop"}

    dep_updates: List[Dict[str, Any]] = []
    if site["configure_dependencies"]:
        groups_raw = client.call(
            "hostgroup.get",
            {"output": ["groupid", "name"], "filter": {"name": [site["host_group"]]}},
        )
        if not isinstance(groups_raw, list) or len(groups_raw) != 1:
            die(f"{ctx}: configured host_group was not found uniquely in Zabbix")
        groupid = str(groups_raw[0]["groupid"])
        group_hosts_raw = client.call(
            "host.get",
            {
                "groupids": [groupid],
                "filter": {"flags": 0},
                "output": ["hostid", "status", "flags"],
            },
        )
        if not isinstance(group_hosts_raw, list):
            die(f"{ctx}: host.get (host_group) returned unexpected response shape")
        router_id_set = set(router_hostids)
        downstream_ids = [
            str(h["hostid"])
            for h in group_hosts_raw
            if isinstance(h, dict)
            and str(h.get("flags", "0")) == "0"
            and str(h.get("status", "")) in {"0", "1"}
            and str(h["hostid"]) not in router_id_set
        ]
        if downstream_ids:
            ds_triggers_raw = client.call(
                "trigger.get",
                {
                    "hostids": downstream_ids,
                    "output": ["triggerid", "description", "flags", "templateid"],
                    "selectDependencies": ["triggerid"],
                    "selectHosts": ["hostid"],
                },
            )
            if not isinstance(ds_triggers_raw, list):
                die(f"{ctx}: trigger.get (downstream) returned unexpected response shape")
            for tr in ds_triggers_raw:
                if not isinstance(tr, dict):
                    continue
                if str(tr.get("flags", "0")) != "0":
                    continue
                if str(tr.get("description", "")) != site["dependent_trigger_description"]:
                    continue
                existing_deps = _dep_ids(tr, ctx)
                if all_tid_known is not None and all_tid_known in existing_deps:
                    continue
                dep_updates.append(
                    {
                        "triggerid": str(tr["triggerid"]),
                        "existing_deps": existing_deps,
                    }
                )

    return {
        "index": site["index"],
        "ctx": ctx,
        "items_create": items_to_create,
        "items_update": items_to_update,
        "nb_triggers_create": per_router_triggers_create,
        "nb_triggers_update": per_router_triggers_update,
        "all_plan": all_plan,
        "deg_plan": deg_plan,
        "dep_updates": dep_updates,
    }


def _apply_plan_objects(client: ZabbixClient, plan: Dict[str, Any], counts: Dict[str, int]) -> str:
    global _WRITE_MADE
    for payload in plan["items_create"]:
        res = client.call("item.create", payload)
        _validate_write_id("item.create", res, "itemids")
        _WRITE_MADE = True
        counts["items_created"] += 1
    for payload in plan["items_update"]:
        res = client.call("item.update", payload)
        _validate_write_id("item.update", res, "itemids", expected_id=str(payload["itemid"]))
        _WRITE_MADE = True
        counts["items_updated"] += 1

    all_plan = plan["all_plan"]
    all_tid = all_plan["triggerid"]
    if all_plan["action"] == "create":
        res = client.call("trigger.create", all_plan["payload"])
        all_tid = _validate_write_id("trigger.create", res, "triggerids")
        _WRITE_MADE = True
        counts["triggers_created"] += 1
    elif all_plan["action"] == "update":
        res = client.call("trigger.update", all_plan["payload"])
        all_tid = _validate_write_id("trigger.update", res, "triggerids", expected_id=str(all_tid))
        _WRITE_MADE = True
        counts["triggers_updated"] += 1

    for payload in plan["nb_triggers_create"]:
        create_payload = dict(payload)
        create_payload["dependencies"] = [{"triggerid": all_tid}]
        res = client.call("trigger.create", create_payload)
        _validate_write_id("trigger.create", res, "triggerids")
        _WRITE_MADE = True
        counts["triggers_created"] += 1
    for upd in plan["nb_triggers_update"]:
        payload = dict(upd["payload"])
        deps = list(upd["existing_deps"])
        if all_tid not in deps:
            deps.append(all_tid)
        payload["dependencies"] = [{"triggerid": tid} for tid in deps]
        res = client.call("trigger.update", payload)
        _validate_write_id("trigger.update", res, "triggerids", expected_id=str(payload["triggerid"]))
        _WRITE_MADE = True
        counts["triggers_updated"] += 1

    deg_plan = plan["deg_plan"]
    if deg_plan["action"] == "create":
        payload = dict(deg_plan["payload"])
        payload["dependencies"] = [{"triggerid": all_tid}]
        res = client.call("trigger.create", payload)
        _validate_write_id("trigger.create", res, "triggerids")
        _WRITE_MADE = True
        counts["triggers_created"] += 1
    elif deg_plan["action"] == "update":
        payload = dict(deg_plan["payload"])
        deps = list(deg_plan["existing_deps"])
        if all_tid not in deps:
            deps.append(all_tid)
        payload["dependencies"] = [{"triggerid": tid} for tid in deps]
        res = client.call("trigger.update", payload)
        _validate_write_id("trigger.update", res, "triggerids", expected_id=str(payload["triggerid"]))
        _WRITE_MADE = True
        counts["triggers_updated"] += 1

    return str(all_tid)


def _apply_aggregated_deps(
    client: ZabbixClient,
    plans: List[Dict[str, Any]],
    all_tids: Dict[int, str],
    counts: Dict[str, int],
) -> None:
    global _WRITE_MADE
    merged: Dict[str, Dict[str, Any]] = {}
    for plan in plans:
        add_tid = all_tids[plan["index"]]
        for upd in plan["dep_updates"]:
            tid = upd["triggerid"]
            if tid not in merged:
                merged[tid] = {"existing_deps": list(upd["existing_deps"]), "add_tids": []}
            if add_tid not in merged[tid]["existing_deps"] and add_tid not in merged[tid]["add_tids"]:
                merged[tid]["add_tids"].append(add_tid)

    for tid, entry in merged.items():
        if not entry["add_tids"]:
            continue
        deps = list(entry["existing_deps"]) + entry["add_tids"]
        res = client.call(
            "trigger.update",
            {
                "triggerid": tid,
                "dependencies": [{"triggerid": d} for d in deps],
            },
        )
        _validate_write_id("trigger.update", res, "triggerids", expected_id=tid)
        _WRITE_MADE = True
        counts["dependencies_added"] += len(entry["add_tids"])


def _run() -> None:
    global _WRITE_MADE
    _WRITE_MADE = False
    raw_cfg = sys.stdin.read()
    if not raw_cfg.strip():
        die("empty configuration input")
    try:
        cfg = json.loads(raw_cfg)
    except json.JSONDecodeError:
        die("invalid JSON configuration")
    if not isinstance(cfg, dict):
        die("configuration must be a JSON object")

    api_url = validate_api_url(cfg.get("api_url"))
    check_mode = validate_bool(cfg.get("check_mode", False), "check_mode")
    validate_certs = validate_bool(cfg.get("validate_certs", True), "validate_certs")
    raw_sites = cfg.get("router_ha")
    if raw_sites is None:
        raw_sites = []
    if not isinstance(raw_sites, list):
        die("router_ha must be a list")

    sites: List[Dict[str, Any]] = []
    seen_labels: Set[str] = set()
    seen_router_hosts: Set[str] = set()
    for idx, entry in enumerate(raw_sites):
        site = _normalize_site(entry, idx)
        if site["label"] in seen_labels:
            die("duplicate site label in router_ha")
        seen_labels.add(site["label"])
        for r in site["routers"]:
            if r["host"] in seen_router_hosts:
                die("overlapping router host across sites in router_ha")
            seen_router_hosts.add(r["host"])
        sites.append(site)

    counts = {
        "items_created": 0,
        "items_updated": 0,
        "triggers_created": 0,
        "triggers_updated": 0,
        "dependencies_added": 0,
    }
    if not sites:
        print(json.dumps({"changed": False, "sites": 0, **counts}))
        return

    client = ZabbixClient(
        api_url=api_url,
        auth_token=cfg.get("auth_token"),
        username=cfg.get("username"),
        password=cfg.get("password"),
        validate_certs=validate_certs,
    )
    try:
        # Pass 1: validate and plan every site before any write RPC.
        plans = [_plan_site(client, site) for site in sites]

        if check_mode:
            for p in plans:
                counts["items_created"] += len(p["items_create"])
                counts["items_updated"] += len(p["items_update"])
                counts["triggers_created"] += len(p["nb_triggers_create"])
                counts["triggers_updated"] += len(p["nb_triggers_update"])
                if p["all_plan"]["action"] == "create":
                    counts["triggers_created"] += 1
                elif p["all_plan"]["action"] == "update":
                    counts["triggers_updated"] += 1
                if p["deg_plan"]["action"] == "create":
                    counts["triggers_created"] += 1
                elif p["deg_plan"]["action"] == "update":
                    counts["triggers_updated"] += 1
                counts["dependencies_added"] += len(p["dep_updates"])
        else:
            # Pass 2: create/update router objects & composite triggers, then apply
            # downstream dependencies aggregated by triggerid so sites never overwrite
            # each other's updates.
            all_tids: Dict[int, str] = {}
            for p in plans:
                all_tids[p["index"]] = _apply_plan_objects(client, p, counts)
            _apply_aggregated_deps(client, plans, all_tids, counts)
    finally:
        client.close()

    changed = any(v > 0 for v in counts.values())
    print(json.dumps({"changed": changed, "sites": len(sites), **counts}))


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


if __name__ == "__main__":
    main()
