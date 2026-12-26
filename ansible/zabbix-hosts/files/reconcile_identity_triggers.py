#!/usr/bin/env python3
"""Reconcile per-host Zabbix agent.hostname identity mismatch triggers.

Zabbix 7.0 does not expand {HOST.HOST} inside trigger expression constants or
item preprocessing steps, so comparing agent.hostname against the host's
technical name requires a non-inherited per-host trigger.

Reads JSON configuration (including API credentials) from stdin so no secret
ever appears on the command line. Supports --check (read-only: calls only
*.get and user.login when no Bearer token is supplied; never calls
trigger.create or trigger.update).

Two-pass execution:
  1. Read-only pass resolves eligible ordinary hosts (flags=0, status 0 or 1,
     no tag zabbix-identity-trigger=skip, enabled agent.hostname item),
     validates technical hostnames and existing matching non-inherited
     triggers (rejecting duplicates), counts enabled hosts whose current
     non-empty agent.hostname lastvalue already mismatches, and plans changes.
  2. Apply pass creates or updates drifted triggers when check_mode is False,
     verifying triggerids in every write response.

Outputs a single sanitized JSON line with counts only:
  {
    "changed": bool,
    "checked_hosts": int,
    "skipped_tagged": int,
    "mismatched_now": int,
    "created": int,
    "updated": int,
    "unchanged": int
  }
Never prints API tokens, passwords, hostnames/FQDNs, error messages/data from
Zabbix that might echo hostnames, or trigger expressions.
"""

from __future__ import annotations

import json
import re
import ssl
import sys
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional

DEFAULT_DESCRIPTION = "Zabbix agent hostname mismatch on {HOST.NAME} (expected {HOST.HOST})"
DEFAULT_OPDATA = "Reported: {ITEM.LASTVALUE1}"
DEFAULT_PRIORITY = 4
SKIP_TAG_NAME = "zabbix-identity-trigger"
SKIP_TAG_VALUE = "skip"
# Zabbix 7.0 technical host name rules: ASCII alphanumerics, space, dot, hyphen, underscore.
VALID_HOST_RE = re.compile(r"^[A-Za-z0-9._ -]+$")


class RedirectRefusedError(RuntimeError):
    """Raised when Zabbix returns a 3xx redirect (so Authorization never leaks)."""


class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse all 3xx redirects so Authorization headers can never leak."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise RedirectRefusedError(f"refusing HTTP redirect (status {code})")


def die(msg: str) -> None:
    print(json.dumps({"changed": False, "error": msg}))
    sys.exit(1)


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
            raw_code = err.get("code") if isinstance(err, dict) else None
            code = (
                raw_code
                if isinstance(raw_code, int) and not isinstance(raw_code, bool)
                else "unknown"
            )
            # Omit err["message"] and err["data"] because Zabbix can echo hostnames,
            # expressions, or credentials in either field.
            die(f"Zabbix API {method} error (code={code})")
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


def validate_priority(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        die("priority must be an integer between 0 and 5")
    if value < 0 or value > 5:
        die("priority must be an integer between 0 and 5")
    return value


def validate_nonempty_str(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        die(f"{field} must be a non-empty string")
    return value


def build_expression(tech_host: str, hostid: str) -> str:
    if not VALID_HOST_RE.fullmatch(tech_host):
        die(f"hostid {hostid}: invalid technical hostname characters for trigger expression")
    return f'last(/{tech_host}/agent.hostname)<>"{tech_host}"'


def has_skip_tag(host: Dict[str, Any]) -> bool:
    tags = host.get("tags") or []
    if not isinstance(tags, list):
        return False
    for tag in tags:
        if (
            isinstance(tag, dict)
            and str(tag.get("tag", "")) == SKIP_TAG_NAME
            and str(tag.get("value", "")).lower() == SKIP_TAG_VALUE
        ):
            return True
    return False


def validate_trigger_write_result(method: str, result: Any, expected_id: Optional[str] = None) -> None:
    if not isinstance(result, dict):
        die(f"Zabbix API {method} returned unexpected response shape")
    ids = result.get("triggerids")
    if not isinstance(ids, list) or len(ids) != 1 or not str(ids[0]).strip():
        die(f"Zabbix API {method} did not return expected triggerid")
    if expected_id is not None and str(ids[0]) != expected_id:
        die(f"Zabbix API {method} returned unexpected triggerid")


def _emit(
    *,
    checked_hosts: int,
    skipped_tagged: int,
    mismatched_now: int,
    created: int,
    updated: int,
    unchanged: int,
) -> None:
    print(
        json.dumps(
            {
                "changed": bool(created or updated),
                "checked_hosts": checked_hosts,
                "skipped_tagged": skipped_tagged,
                "mismatched_now": mismatched_now,
                "created": created,
                "updated": updated,
                "unchanged": unchanged,
            }
        )
    )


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
    api_url = validate_nonempty_str(cfg.get("api_url"), "api_url").strip()
    priority = validate_priority(cfg.get("priority", DEFAULT_PRIORITY))
    description = (
        validate_nonempty_str(cfg["description"], "description")
        if "description" in cfg and cfg["description"] is not None
        else DEFAULT_DESCRIPTION
    )
    opdata = (
        validate_nonempty_str(cfg["opdata"], "opdata")
        if "opdata" in cfg and cfg["opdata"] is not None
        else DEFAULT_OPDATA
    )

    client = ZabbixClient(
        api_url=api_url,
        auth_token=cfg.get("auth_token"),
        username=cfg.get("username"),
        password=cfg.get("password"),
        validate_certs=bool(cfg.get("validate_certs", True)),
    )

    # Pass 1: read-only discovery, validation, and planning.
    # Restrict to ordinary hosts (flags=0) so LLD-discovered hosts cannot break runs.
    hosts_raw = client.call(
        "host.get",
        {
            "output": ["hostid", "host", "status", "flags"],
            "filter": {"flags": 0},
            "selectTags": ["tag", "value"],
        },
    )
    if not isinstance(hosts_raw, list):
        die("host.get returned unexpected response shape")

    hosts = [
        h
        for h in hosts_raw
        if isinstance(h, dict)
        and str(h.get("status", "")) in {"0", "1"}
        and str(h.get("flags", "0")) == "0"
    ]
    if not hosts:
        _emit(
            checked_hosts=0,
            skipped_tagged=0,
            mismatched_now=0,
            created=0,
            updated=0,
            unchanged=0,
        )
        return

    all_hostids = [str(h["hostid"]) for h in hosts]
    items_raw = client.call(
        "item.get",
        {
            "hostids": all_hostids,
            "filter": {"key_": ["agent.hostname"]},
            "output": ["itemid", "hostid", "key_", "status", "lastvalue"],
        },
    )
    if not isinstance(items_raw, list):
        die("item.get returned unexpected response shape")

    enabled_item_by_hostid: Dict[str, Dict[str, Any]] = {}
    for it in items_raw:
        if isinstance(it, dict) and str(it.get("status", "")) == "0":
            enabled_item_by_hostid[str(it["hostid"])] = it

    skipped_tagged = 0
    eligible_hosts: List[Dict[str, Any]] = []
    for h in hosts:
        hostid = str(h["hostid"])
        if hostid not in enabled_item_by_hostid:
            continue
        if has_skip_tag(h):
            skipped_tagged += 1
            continue
        eligible_hosts.append(h)

    if not eligible_hosts:
        _emit(
            checked_hosts=0,
            skipped_tagged=skipped_tagged,
            mismatched_now=0,
            created=0,
            updated=0,
            unchanged=0,
        )
        return

    desired_by_hostid: Dict[str, str] = {}
    mismatched_now = 0
    for h in eligible_hosts:
        hostid = str(h["hostid"])
        tech_host = str(h.get("host", ""))
        desired_by_hostid[hostid] = build_expression(tech_host, hostid)
        if str(h.get("status", "")) == "0":
            lastval = str(enabled_item_by_hostid[hostid].get("lastvalue", ""))
            if lastval and lastval != tech_host:
                mismatched_now += 1

    eligible_hostids = list(desired_by_hostid.keys())
    triggers_raw = client.call(
        "trigger.get",
        {
            "hostids": eligible_hostids,
            "inherited": False,
            "expandExpression": True,
            "output": ["triggerid", "description", "expression", "opdata", "priority", "status"],
            "selectHosts": ["hostid"],
        },
    )
    if not isinstance(triggers_raw, list):
        die("trigger.get returned unexpected response shape")

    existing_by_hostid: Dict[str, Dict[str, Any]] = {}
    for tr in triggers_raw:
        if not isinstance(tr, dict):
            continue
        if str(tr.get("description", "")) != description:
            continue
        tr_hosts = tr.get("hosts") or []
        if not isinstance(tr_hosts, list) or len(tr_hosts) != 1:
            die("found matching identity trigger attached to unexpected host count")
        hid = str(tr_hosts[0].get("hostid", ""))
        if hid in existing_by_hostid:
            die(f"hostid {hid}: duplicate matching identity triggers found")
        existing_by_hostid[hid] = tr

    to_create: List[Dict[str, Any]] = []
    to_update: List[Dict[str, Any]] = []
    unchanged = 0
    for hostid, expr in desired_by_hostid.items():
        existing = existing_by_hostid.get(hostid)
        if existing is None:
            to_create.append(
                {
                    "description": description,
                    "expression": expr,
                    "opdata": opdata,
                    "priority": priority,
                    "status": 0,
                }
            )
            continue
        drift = (
            str(existing.get("expression", "")) != expr
            or str(existing.get("opdata", "")) != opdata
            or str(existing.get("priority", "")) != str(priority)
            or str(existing.get("status", "")) != "0"
        )
        if drift:
            to_update.append(
                {
                    "triggerid": str(existing["triggerid"]),
                    "expression": expr,
                    "opdata": opdata,
                    "priority": priority,
                    "status": 0,
                }
            )
        else:
            unchanged += 1

    # Pass 2: apply planned writes only when not in check mode.
    if not check_mode:
        for payload in to_create:
            result = client.call("trigger.create", payload)
            validate_trigger_write_result("trigger.create", result)
        for payload in to_update:
            result = client.call("trigger.update", payload)
            validate_trigger_write_result(
                "trigger.update",
                result,
                expected_id=str(payload["triggerid"]),
            )

    _emit(
        checked_hosts=len(eligible_hosts),
        skipped_tagged=skipped_tagged,
        mismatched_now=mismatched_now,
        created=len(to_create),
        updated=len(to_update),
        unchanged=unchanged,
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


if __name__ == "__main__":
    main()
