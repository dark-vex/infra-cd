#!/usr/bin/env python3
"""Reconcile global Zabbix autoregistration TLS settings (CODE-178).

Reads JSON configuration (including API credentials and optional PSK values)
from stdin so no secret ever appears on the command line. Supports two actions:

  - inspect:   read-only `autoregistration.get`; reports whether an update is
               needed without requiring PSK values.
  - reconcile: validates desired settings (and PSK values when updating to
               tls_accept 2 or 3), then calls `autoregistration.update` when
               `needs_update` is true and `check_mode` is false.

Outputs a single sanitized JSON line. Never prints API tokens, passwords, PSK
keys, PSK identities, or Zabbix error message/data fields.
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
from typing import Any, Dict, NoReturn, Optional

VALID_ACTIONS = {"inspect", "reconcile"}
VALID_TLS_ACCEPT = {1, 2, 3}
VALID_PSK_RE = re.compile(r"^[0-9a-f]{64}$")
VALID_IDENTITY_RE = re.compile(r"^[!-~]{1,128}$")


class RedirectRefusedError(RuntimeError):
    """Raised when Zabbix returns a 3xx redirect (so Authorization never leaks)."""


class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse all 3xx redirects so Authorization headers can never leak."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise RedirectRefusedError(f"refusing HTTP redirect (status {code})")


def die(msg: str) -> NoReturn:
    print(json.dumps({"changed": False, "error": msg}))
    sys.exit(1)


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
        if parsed.get("jsonrpc") != "2.0" or parsed.get("id") != expected_id:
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
            # Omit err["message"] and err["data"] because Zabbix can echo
            # secrets, identities, or hostnames in either field.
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
            # Best-effort logout only; never mask the primary result.
            pass
        finally:
            self._created_session = False


def validate_nonempty_str(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        die(f"{field} must be a non-empty string")
    return value


def validate_bool(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        die(f"{field} must be a boolean")
    return value


def validate_tls_accept(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        die("desired_tls_accept must be integer 1, 2, or 3")
    if value not in VALID_TLS_ACCEPT:
        die("desired_tls_accept must be integer 1, 2, or 3")
    return value


def validate_action(value: Any) -> str:
    if not isinstance(value, str) or value not in VALID_ACTIONS:
        die("action must be inspect or reconcile")
    return value


def validate_psk(value: Any) -> str:
    if not isinstance(value, str) or not VALID_PSK_RE.fullmatch(value):
        die("tls_psk must be exactly 64 lowercase hex characters")
    return value


def validate_identity(value: Any) -> str:
    if (
        not isinstance(value, str)
        or len(value.encode("utf-8")) > 128
        or not VALID_IDENTITY_RE.fullmatch(value)
    ):
        die("tls_psk_identity must be 1 to 128 printable ASCII characters without whitespace")
    return value


def _run() -> None:
    raw_cfg = sys.stdin.read()
    if not raw_cfg.strip():
        die("empty configuration input")
    try:
        cfg = json.loads(raw_cfg)
    except json.JSONDecodeError:
        die("invalid JSON configuration")
    if not isinstance(cfg, dict):
        die("configuration must be a JSON object")

    action = validate_action(cfg.get("action", "reconcile"))
    api_url = validate_api_url(cfg.get("api_url"))
    desired = validate_tls_accept(cfg.get("desired_tls_accept"))
    force_rekey = validate_bool(cfg.get("force_rekey", False), "force_rekey")
    check_mode = validate_bool(cfg.get("check_mode", False), "check_mode")
    validate_certs = validate_bool(cfg.get("validate_certs", True), "validate_certs")

    if force_rekey and desired == 1:
        die("force_rekey cannot be true when desired_tls_accept is 1")

    client = ZabbixClient(
        api_url=api_url,
        auth_token=cfg.get("auth_token"),
        username=cfg.get("username"),
        password=cfg.get("password"),
        validate_certs=validate_certs,
    )
    try:
        current_raw = client.call("autoregistration.get", {"output": ["tls_accept"]})
        if not isinstance(current_raw, dict):
            die("autoregistration.get returned unexpected response shape")
        current_str = str(current_raw.get("tls_accept", ""))
        if current_str not in {"1", "2", "3"}:
            die("autoregistration.get returned unexpected tls_accept value")
        current = int(current_str)

        needs_update = (current != desired) or (force_rekey and desired in (2, 3))

        if action == "inspect":
            print(
                json.dumps(
                    {
                        "changed": False,
                        "current_tls_accept": current,
                        "desired_tls_accept": desired,
                        "needs_update": needs_update,
                    }
                )
            )
            return

        update_params: Dict[str, Any] = {"tls_accept": desired}
        if needs_update and desired in (2, 3):
            update_params["tls_psk_identity"] = validate_identity(cfg.get("tls_psk_identity"))
            update_params["tls_psk"] = validate_psk(cfg.get("tls_psk"))

        applied = False
        if needs_update and not check_mode:
            result = client.call("autoregistration.update", update_params)
            if result is not True:
                die("autoregistration.update returned unexpected result")
            applied = True

        print(
            json.dumps(
                {
                    "changed": bool(needs_update),
                    "previous_tls_accept": current,
                    "desired_tls_accept": desired,
                    "applied": applied,
                }
            )
        )
    finally:
        client.close()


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
