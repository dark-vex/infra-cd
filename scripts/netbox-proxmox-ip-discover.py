#!/usr/bin/env python3
"""
NetBox Proxmox IP Discovery & Drift Check Script

Discovers live IPv4 addresses for DHCP-assigned guests across rabbit-01-psp,
gozzi-pve, and hpelvisor, either writing results into secrets.sops.yaml
(manual discovery mode) or comparing live addresses read-only against
secrets.sops.yaml (--check drift-detection mode).

Modes:
    Manual write (default):
        Writes discovered CIDR addresses into --sops-file via `sops --set`
        using JSON-encoded key segments and values (validating sops_key format).
        Note: `sops --set` works on existing keys and updates encrypted values
        in place; on some SOPS versions it can fail when an intermediate map
        does not yet exist (e.g. a brand-new parent key). Review the diff and
        open a PR — never let CI write to main.

    Dry run (--dry-run):
        Prints the `sops --set` commands instead of executing them.

    Check / drift detection (--check):
        Strictly read-only. Never modifies --sops-file and never writes temp
        plaintext files to disk (decrypts in memory via `sops -d --output-type
        json`). Classifies each DHCP guest as `match`, `drift`, `missing`
        (absent/blank in SOPS while live), or `unreachable`.
        Public-repo hygiene: stdout, stderr, and --summary-file NEVER emit IP
        addresses, CIDRs, hostnames, node names, URLs, API paths, tokens, or
        raw exception/stderr text — only `sops_key` names, statuses, and
        sanitized error categories.
        Static guests remain excluded from DHCP_GUESTS_* by design.

        Exit codes in --check mode:
            0  All reachable guests match (confirmed guest-unreachable-only is also 0)
            2  One or more `drift` or `missing` entries detected
            1  Configuration, 1Password, SOPS decrypt, transport, or Proxmox API error

Credentials:
    Environment variables (default, for manual runs):
        rabbit-01-psp: PROXMOX_HOST, PROXMOX_TOKEN_ID, PROXMOX_TOKEN_SECRET
        Bio Rack:      PROXMOX_HOST_BIO, PROXMOX_TOKEN_ID_BIO, PROXMOX_TOKEN_SECRET_BIO

    1Password Connect (--from-1password, for scheduled CI or local runs):
        OP_ENDPOINT, OP_TOKEN
        Reads each node's `hostname` and `Terraform` section `api_token` from
        the existing 1Password items referenced by terraform/proxmox/*/data.tf
        (fail-closed on missing, blank, or duplicate Terraform/api_token).
        Note: this currently reuses the same Proxmox item/token used by
        Terraform workflows (no new GitHub secrets); moving drift checks to a
        dedicated read-only (PVEAuditor) Proxmox token is tracked as a
        recommended owner follow-up.

    SOPS decryption:
        SOPS_AGE_KEY is required for manual writes (non---dry-run, non---check).
        In --check mode, `sops -d` may use SOPS_AGE_KEY or standard SOPS key
        discovery (e.g. SOPS_AGE_KEY_FILE).

Usage:
    python3 scripts/netbox-proxmox-ip-discover.py [--dry-run]
    python3 scripts/netbox-proxmox-ip-discover.py --bio [--dry-run]
    python3 scripts/netbox-proxmox-ip-discover.py --all [--dry-run]
    python3 scripts/netbox-proxmox-ip-discover.py --check --from-1password [--summary-file path]
    python3 scripts/netbox-proxmox-ip-discover.py --bio --check --from-1password [--summary-file path]
"""

import argparse
import ipaddress
import json
import os
import re
import shlex
import ssl
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Dict, List, Optional, Tuple


# Existing public 1Password vault and Proxmox item UUIDs from:
#   - terraform/proxmox/rabbit/data.tf
#   - terraform/proxmox/gozzi-hpelvisor/data.tf
OP_VAULT_ID = "66qfxcmgwlhutunx6slav6fyve"
OP_PROXMOX_ITEMS: Dict[str, str] = {
    "rabbit-01-psp": "h7fhsftvpum7r4b3rnqznz4lym",
    "gozzi-pve": "mfukjucb7uuljtldpncj3erlz4",
    "hpelvisor": "cmkyqls725jew6l4ianyp5se6u",
}

SOPS_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)*$")

# Substrings in Proxmox HTTP 500 JSON `message` bodies that indicate a
# guest-specific stopped / no-agent condition rather than a server/API failure.
_GUEST_UNREACHABLE_MARKERS = (
    "is not running",
    "guest agent is not running",
    "qemu guest agent is not running",
    "no qemu guest agent configured",
    "does not exist",
    "not available",
)

# Format: (vmid, type, sops_key, node, preferred_interface)
# type: "qemu" or "lxc"
# preferred_interface: prefix to prefer (e.g. "eth", "ens", "Port")

# mail2_bioadventures, prod_k3s_master, prod_k3s_worker1 and the running guests
# closed out in CODE-91 (3cx x2, k3s, satisfactory x2, okd_singlenode,
# pve_backup, gen8_runner, web1_vm, rtmp1_lxc, mon_lug_lxc, dolibarr_test) are
# intentionally absent: their static addresses
# are set by hand in secrets.sops.yaml and are managed by Terraform
# (ipam.tf / primary-ips.tf), so discovery must not overwrite them. (An earlier
# run had stored an address for mail2_bioadventures that did not match the VM's
# LAN address.)
DHCP_GUESTS_RABBIT = [
    # VMs (QEMU) on rabbit-01-psp
    (601, "qemu", "vms.rtmp1_vm", "rabbit-01-psp", "eth"),
    (101, "qemu", "vms.debian_desktop", "rabbit-01-psp", "eth"),
    (100, "qemu", "vms.sophosxg_vm", "rabbit-01-psp", "Port"),
    (103, "qemu", "vms.docker_vm", "rabbit-01-psp", "eth"),
    # LXCs on rabbit-01-psp
    # Note: mon-bgy (VMID 808) was decommissioned in CODE-32; VMID 808 is now
    # static-IP rabbit_netbird_bgy_lxc (CODE-123) and must stay excluded.
    (809, "lxc", "vms.seaweedfs_rabbit_lxc", "rabbit-01-psp", "eth"),
]

DHCP_GUESTS_BIO = [
    # VMs on gozzi-pve (static: kubenuc-m2=102 is already in SOPS)
    # LXC on gozzi-pve
    # VMs on hpelvisor (static: gitlab=700 is already in SOPS)
    (703, "qemu", "vms.sensor_debian12", "hpelvisor", "eth"),
    (7003, "qemu", "vms.pelican_game", "hpelvisor", "eth"),
    (702, "qemu", "vms.sensor_ubuntu24", "hpelvisor", "eth"),
    (7000, "qemu", "vms.amp_game", "hpelvisor", "eth"),
    # LXCs on hpelvisor
    (704, "lxc", "vms.seaweedfs_hpelvisor", "hpelvisor", "eth"),
]


class ProxmoxAPIError(RuntimeError):
    """Raised on fatal Proxmox API errors (auth, transport, HTTP 500, malformed response)."""


def validate_sops_key(key_path: str) -> List[str]:
    """Validate dot-separated sops_key and return its path segments."""
    if not isinstance(key_path, str) or not SOPS_KEY_RE.fullmatch(key_path):
        raise ValueError("Invalid sops_key format")
    return key_path.split(".")


def _validate_http_url(raw_url: str, label: str) -> str:
    if not isinstance(raw_url, str):
        raise ValueError(f"{label} is missing or not a valid http(s) URL")
    cleaned = raw_url.strip().rstrip("/")
    if not cleaned or any(ch.isspace() or ord(ch) < 32 for ch in cleaned):
        raise ValueError(f"{label} is missing or not a valid http(s) URL")
    try:
        parsed = urllib.parse.urlparse(cleaned)
    except ValueError:
        # Never propagate urlparse's ValueError text: it can echo the malformed hostname.
        raise ValueError(f"{label} is missing or not a valid http(s) URL") from None
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"{label} is missing or not a valid http(s) URL")
    return cleaned


def _paths_alias(path_a: str, path_b: str) -> bool:
    """Return True if path_a and path_b refer to the same file (via path, symlink, or hardlink)."""
    if os.path.realpath(path_a) == os.path.realpath(path_b):
        return True
    try:
        return os.path.samefile(path_a, path_b)
    except OSError:
        return False


def _is_guest_unreachable_http_error(err: urllib.error.HTTPError) -> bool:
    """Inspect an HTTPError in memory (never logging body) for guest-specific conditions."""
    if err.code == 404:
        return True
    if err.code != 500:
        return False
    try:
        body = err.read()
    except Exception:
        return False
    if not body:
        return False
    text = ""
    try:
        payload = json.loads(body)
        if isinstance(payload, dict) and isinstance(payload.get("message"), str):
            text = payload["message"]
    except (json.JSONDecodeError, UnicodeDecodeError):
        try:
            text = body.decode("utf-8", errors="ignore")
        except Exception:
            return False
    low = text.lower()
    return any(marker in low for marker in _GUEST_UNREACHABLE_MARKERS)


def parse_1password_proxmox_item(item: dict) -> Tuple[str, str, str]:
    """Extract (host, token_id, token_secret) from a 1Password Connect item payload.

    Fails closed on missing, blank, duplicate, or ambiguous hostname, sections,
    or Terraform/api_token entries. Error messages never include secret values,
    tokens, or hostnames.
    """
    if not isinstance(item, dict):
        raise ValueError("1Password item payload is not a JSON object")

    urls = item.get("urls")
    primary_url_entries = [
        u
        for u in (urls if isinstance(urls, list) else [])
        if isinstance(u, dict) and u.get("primary") is True
    ]
    if len(primary_url_entries) > 1:
        raise ValueError("1Password item has multiple primary URLs")

    fields = item.get("fields")
    field_list = fields if isinstance(fields, list) else []

    if len(primary_url_entries) == 1:
        href = primary_url_entries[0].get("href")
        if not isinstance(href, str) or not href.strip():
            raise ValueError("1Password item primary URL is blank")
        raw_host = href.strip()
    else:
        host_field_entries = [
            f
            for f in field_list
            if isinstance(f, dict)
            and not f.get("section")
            and (f.get("label") == "hostname" or f.get("id") == "hostname")
        ]
        if len(host_field_entries) == 0:
            raise ValueError("1Password item is missing hostname")
        if len(host_field_entries) > 1:
            raise ValueError("1Password item has duplicate hostname fields")
        val = host_field_entries[0].get("value")
        if not isinstance(val, str) or not val.strip():
            raise ValueError("1Password item hostname field is blank")
        raw_host = val.strip()

    host = _validate_http_url(raw_host, "1Password item hostname")

    sections = item.get("sections")
    section_list = sections if isinstance(sections, list) else []
    section_labels_by_id: Dict[str, Optional[str]] = {}
    for s in section_list:
        if not isinstance(s, dict):
            continue
        sid = s.get("id")
        if not isinstance(sid, str) or not sid.strip():
            raise ValueError("1Password item contains a section without a valid id")
        if sid in section_labels_by_id:
            raise ValueError("1Password item has duplicate section ids")
        section_labels_by_id[sid] = s.get("label")

    tf_section_ids = {
        sid for sid, label in section_labels_by_id.items() if label == "Terraform"
    }
    if len(tf_section_ids) > 1:
        raise ValueError("1Password item has multiple Terraform sections")

    token_fields = []
    for f in field_list:
        if not isinstance(f, dict) or f.get("label") != "api_token":
            continue
        sec = f.get("section")
        if not isinstance(sec, dict):
            continue
        sec_id = sec.get("id")
        sec_label = sec.get("label")
        if sec_id in section_labels_by_id and sec_label is not None and sec_label != section_labels_by_id[sec_id]:
            raise ValueError("1Password item has conflicting section label reference")
        if tf_section_ids:
            if sec_id in tf_section_ids:
                token_fields.append(f)
            elif sec_label == "Terraform" and sec_id not in section_labels_by_id:
                raise ValueError("1Password item has conflicting Terraform section reference")
        else:
            # Support minimal Connect payloads that carry section.label without top-level sections.
            if sec_label == "Terraform" and sec_id not in section_labels_by_id:
                token_fields.append(f)

    if len(token_fields) == 0:
        raise ValueError("1Password item is missing Terraform/api_token field")
    if len(token_fields) > 1:
        raise ValueError("1Password item has duplicate Terraform/api_token fields")

    raw_token = token_fields[0].get("value")
    if not isinstance(raw_token, str) or not raw_token.strip():
        raise ValueError("1Password item has blank Terraform/api_token field")

    token_value = raw_token.strip()
    token_id, sep, token_secret = token_value.partition("=")
    token_id = token_id.strip()
    token_secret = token_secret.strip()
    if not sep or not token_id or not token_secret:
        raise ValueError("1Password item Terraform/api_token must be in id=secret format")

    return host, token_id, token_secret


def fetch_1password_proxmox_creds(
    op_endpoint: str,
    op_token: str,
    node: str,
    vault_id: str = OP_VAULT_ID,
    timeout: int = 15,
) -> Tuple[str, str, str]:
    """Fetch Proxmox API credentials for `node` from 1Password Connect REST API."""
    item_id = OP_PROXMOX_ITEMS.get(node)
    if not item_id:
        raise ValueError("No 1Password item mapping configured for target node")

    endpoint = _validate_http_url(op_endpoint, "OP_ENDPOINT")
    if not isinstance(op_token, str) or not op_token.strip():
        raise ValueError("OP_TOKEN is missing or blank")
    token = op_token.strip()
    if any(ch.isspace() or ord(ch) < 32 for ch in token):
        raise ValueError("OP_TOKEN contains invalid whitespace or control characters")

    url = f"{endpoint}/v1/vaults/{vault_id}/items/{item_id}"
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        },
    )
    ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(req, context=ctx, timeout=timeout) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as e:
        code = e.code
        try:
            e.close()
        except Exception:
            pass
        raise RuntimeError(f"1Password Connect API returned HTTP {code}") from None
    except Exception as e:
        raise RuntimeError(f"1Password Connect API request failed: {type(e).__name__}") from None

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        raise RuntimeError("1Password Connect API returned invalid JSON") from None

    return parse_1password_proxmox_item(payload)


def resolve_credentials(
    guests: list,
    from_1password: bool,
) -> Dict[str, Tuple[str, str, str]]:
    """Resolve (host, token_id, token_secret) for each unique node in `guests`."""
    nodes = list(dict.fromkeys(node for _, _, _, node, _ in guests))
    creds: Dict[str, Tuple[str, str, str]] = {}

    if from_1password:
        op_endpoint = os.environ.get("OP_ENDPOINT", "")
        op_token = os.environ.get("OP_TOKEN", "")
        if not op_endpoint.strip() or not op_token.strip():
            raise ValueError("OP_ENDPOINT and OP_TOKEN are required with --from-1password")
        for node in nodes:
            creds[node] = fetch_1password_proxmox_creds(op_endpoint, op_token, node)
        return creds

    for node in nodes:
        if node == "rabbit-01-psp":
            host = os.environ.get("PROXMOX_HOST", "").rstrip("/")
            token_id = os.environ.get("PROXMOX_TOKEN_ID", "")
            token_secret = os.environ.get("PROXMOX_TOKEN_SECRET", "")
            if not (host and token_id and token_secret):
                raise ValueError("set PROXMOX_HOST, PROXMOX_TOKEN_ID, PROXMOX_TOKEN_SECRET")
        else:
            host = os.environ.get("PROXMOX_HOST_BIO", "").rstrip("/")
            token_id = os.environ.get("PROXMOX_TOKEN_ID_BIO", "")
            token_secret = os.environ.get("PROXMOX_TOKEN_SECRET_BIO", "")
            if not (host and token_id and token_secret):
                raise ValueError(
                    "set PROXMOX_HOST_BIO, PROXMOX_TOKEN_ID_BIO, PROXMOX_TOKEN_SECRET_BIO"
                )
        creds[node] = (host, token_id, token_secret)
    return creds


def create_ssl_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def proxmox_get(
    host: str,
    token_id: str,
    token_secret: str,
    path: str,
    strict: bool = False,
) -> Optional[dict]:
    url = f"{host}/api2/json/{path.lstrip('/')}"
    headers = {"Authorization": f"PVEAPIToken={token_id}={token_secret}"}
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, context=create_ssl_context(), timeout=10) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as e:
        code = e.code
        if strict:
            is_unreachable = _is_guest_unreachable_http_error(e)
            try:
                e.close()
            except Exception:
                pass
            if is_unreachable:
                return None
            # Never emit node names, URLs, paths, or response bodies in strict/--check mode.
            raise ProxmoxAPIError(f"Proxmox API returned HTTP {code}") from None
        try:
            e.close()
        except Exception:
            pass
        if code == 500:
            # Agent not running or guest is stopped
            return None
        print(f"  HTTP {code} for {path}", file=sys.stderr)
        return None
    except json.JSONDecodeError:
        if strict:
            raise ProxmoxAPIError("Proxmox API returned invalid JSON") from None
        print(f"  Error querying {path}: invalid JSON", file=sys.stderr)
        return None
    except Exception as e:
        if strict:
            # Transport errors/timeouts must fail closed (exit 1), never look clean/unreachable.
            raise ProxmoxAPIError(f"Proxmox API request failed: {type(e).__name__}") from None
        print(f"  Error querying {path}: {e}", file=sys.stderr)
        return None


def pick_ipv4(ifaces: list, pref: str) -> Optional[str]:
    """Pick the first non-loopback IPv4 from an interface list, preferring pref prefix."""
    candidates = []
    for iface in ifaces:
        if not isinstance(iface, dict):
            continue
        name = iface.get("name", "")
        if not isinstance(name, str) or name == "lo" or name.startswith("lo"):
            continue
        addrs = iface.get("ip-addresses", [])
        if not isinstance(addrs, list):
            continue
        for addr in addrs:
            if not isinstance(addr, dict):
                continue
            if addr.get("ip-address-type") == "ipv4":
                ip = addr.get("ip-address")
                if not isinstance(ip, str) or not ip:
                    continue
                prefix = addr.get("prefix", 24)
                cidr = f"{ip}/{prefix}"
                if ip.startswith("127.") or ip.startswith("169.254."):
                    continue
                candidates.append((name, cidr))
    # Prefer the interface whose name starts with pref
    for name, cidr in candidates:
        if name.lower().startswith(pref.lower()):
            return cidr
    # Fall back to first candidate
    return candidates[0][1] if candidates else None


def discover_qemu_ip(
    host: str,
    token_id: str,
    token_secret: str,
    node: str,
    vmid: int,
    pref: str,
    strict: bool = False,
) -> Optional[str]:
    """Query QEMU guest agent for IPs."""
    data = proxmox_get(
        host,
        token_id,
        token_secret,
        f"nodes/{node}/qemu/{vmid}/agent/network-get-interfaces",
        strict=strict,
    )
    if data is None:
        return None
    if not isinstance(data, dict):
        if strict:
            raise ProxmoxAPIError("Proxmox API returned unexpected QEMU response shape")
        return None
    payload = data.get("data")
    if not isinstance(payload, dict):
        if strict:
            raise ProxmoxAPIError("Proxmox API returned unexpected QEMU response shape")
        return None
    ifaces = payload.get("result")
    if not isinstance(ifaces, list):
        if strict:
            raise ProxmoxAPIError("Proxmox API returned unexpected QEMU response shape")
        return None
    if not ifaces:
        return None
    return pick_ipv4(ifaces, pref)


def discover_lxc_ip(
    host: str,
    token_id: str,
    token_secret: str,
    node: str,
    vmid: int,
    pref: str,
    strict: bool = False,
) -> Optional[str]:
    """Query LXC interfaces endpoint."""
    data = proxmox_get(
        host,
        token_id,
        token_secret,
        f"nodes/{node}/lxc/{vmid}/interfaces",
        strict=strict,
    )
    if data is None:
        return None
    if not isinstance(data, dict):
        if strict:
            raise ProxmoxAPIError("Proxmox API returned unexpected LXC response shape")
        return None
    ifaces = data.get("data")
    if not isinstance(ifaces, list):
        if strict:
            raise ProxmoxAPIError("Proxmox API returned unexpected LXC response shape")
        return None
    candidates = []
    for iface in ifaces:
        if not isinstance(iface, dict):
            continue
        name = iface.get("name", "")
        if not isinstance(name, str) or name == "lo":
            continue
        inet = iface.get("inet", "")
        if isinstance(inet, str) and inet and not inet.startswith("127.") and not inet.startswith("169.254."):
            candidates.append((name, inet))
    for name, cidr in candidates:
        if name.lower().startswith(pref.lower()):
            return cidr
    return candidates[0][1] if candidates else None


def sops_set(sops_file: str, key_path: str, value: str, dry_run: bool) -> bool:
    """Write a value into the SOPS-encrypted file via `sops --set`.

    Validates `key_path` and JSON-encodes both key segments and value to prevent
    broken quoting. Note: `sops --set` requires valid JSON syntax and may fail
    on some SOPS versions when creating missing intermediate maps.
    """
    parts = validate_sops_key(key_path)
    jq_key = "".join(f"[{json.dumps(p)}]" for p in parts)
    set_expr = f"{jq_key} {json.dumps(value)}"
    cmd = ["sops", "--set", set_expr, sops_file]
    if dry_run:
        print(f"  [dry-run] {shlex.join(cmd)}")
        return True
    try:
        subprocess.run(cmd, check=True, capture_output=True, text=True)
        return True
    except FileNotFoundError:
        print("  sops binary not found on PATH", file=sys.stderr)
        return False
    except subprocess.CalledProcessError as e:
        print(f"  sops --set failed (exit {e.returncode})", file=sys.stderr)
        return False


def decrypt_sops_json(sops_file: str) -> dict:
    """Decrypt a SOPS file in memory to a Python dict (never writes plaintext to disk)."""
    try:
        proc = subprocess.run(
            ["sops", "-d", "--output-type", "json", sops_file],
            check=True,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError:
        raise RuntimeError("sops binary not found on PATH") from None
    except subprocess.CalledProcessError as e:
        raise RuntimeError(f"failed to decrypt SOPS file (exit {e.returncode})") from None

    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        raise RuntimeError("decrypted SOPS file is not valid JSON") from None

    if not isinstance(data, dict):
        raise RuntimeError("decrypted SOPS file top-level value is not an object")
    return data


def get_sops_value(data: dict, key_path: str) -> Optional[str]:
    """Traverse dot-separated `key_path` in decrypted SOPS dict."""
    parts = validate_sops_key(key_path)
    cur = data
    for part in parts:
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    if isinstance(cur, str):
        return cur
    return None


def ips_match(sops_value: str, live_value: str) -> bool:
    """Compare SOPS CIDR string against live Proxmox CIDR string."""
    s = sops_value.strip()
    l = live_value.strip()
    if not s or not l:
        return False
    try:
        return ipaddress.IPv4Interface(s) == ipaddress.IPv4Interface(l)
    except ValueError:
        return s == l


def run_discovery(
    guests: list,
    creds_by_node: Dict[str, Tuple[str, str, str]],
    sops_file: str,
    dry_run: bool,
) -> Tuple[int, int, int]:
    found = 0
    skipped = 0
    failed = 0
    for vmid, gtype, sops_key, node, pref in guests:
        validate_sops_key(sops_key)
        host, token_id, token_secret = creds_by_node[node]
        print(f"  [{gtype} {vmid}] {sops_key} ...", end=" ", flush=True)
        if gtype == "qemu":
            ip = discover_qemu_ip(host, token_id, token_secret, node, vmid, pref)
        else:
            ip = discover_lxc_ip(host, token_id, token_secret, node, vmid, pref)

        if ip:
            print(f"→ {ip if dry_run else '(sensitive)'}")
            if sops_set(sops_file, sops_key, ip, dry_run):
                found += 1
            else:
                failed += 1
        else:
            print("→ unreachable / stopped (skipped)")
            skipped += 1
    return found, skipped, failed


def run_check(
    guests: list,
    creds_by_node: Dict[str, Tuple[str, str, str]],
    sops_data: dict,
    summary_file: Optional[str] = None,
) -> int:
    """Compare live Proxmox IPs against decrypted SOPS dict without leaking values.

    Returns exit code: 0 (clean / unreachable-only) or 2 (drift or missing).
    """
    counts = {"match": 0, "drift": 0, "missing": 0, "unreachable": 0}
    summary_lines: List[str] = []

    for vmid, gtype, sops_key, node, pref in guests:
        validate_sops_key(sops_key)
        host, token_id, token_secret = creds_by_node[node]
        if gtype == "qemu":
            live_ip = discover_qemu_ip(host, token_id, token_secret, node, vmid, pref, strict=True)
        else:
            live_ip = discover_lxc_ip(host, token_id, token_secret, node, vmid, pref, strict=True)

        if live_ip is None:
            status = "unreachable"
        else:
            sops_val = get_sops_value(sops_data, sops_key)
            if not sops_val or not sops_val.strip():
                status = "missing"
            elif ips_match(sops_val, live_ip):
                status = "match"
            else:
                status = "drift"

        counts[status] += 1
        # Public-repo hygiene: print ONLY sops_key and classification status.
        print(f"  {sops_key}: {status}")
        if status in ("drift", "missing", "unreachable"):
            summary_lines.append(f"{status}: {sops_key}")

    if summary_file:
        with open(summary_file, "w", encoding="utf-8") as fh:
            if summary_lines:
                fh.write("\n".join(summary_lines) + "\n")

    print(
        f"\nCheck complete: {counts['match']} match, {counts['drift']} drift, "
        f"{counts['missing']} missing, {counts['unreachable']} unreachable."
    )
    if counts["drift"] > 0 or counts["missing"] > 0:
        return 2
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Discover or drift-check Proxmox DHCP guest IPs for NetBox SOPS"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="Print sops commands instead of executing them",
    )
    mode.add_argument(
        "--check",
        action="store_true",
        help="Read-only drift check against encrypted SOPS file (never leaks IPs/CIDRs/hostnames)",
    )
    parser.add_argument(
        "--from-1password",
        action="store_true",
        help="Fetch Proxmox hostname and Terraform/api_token from 1Password Connect (OP_ENDPOINT, OP_TOKEN)",
    )
    parser.add_argument(
        "--summary-file",
        default=None,
        help="In --check mode, write sanitized key-names-only findings to this file",
    )
    parser.add_argument(
        "--sops-file",
        default="terraform/netbox/secrets.sops.yaml",
        help="Path to the SOPS secrets file",
    )
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument(
        "--bio",
        action="store_true",
        help="Target Bio Rack guests (gozzi-pve + hpelvisor)",
    )
    scope.add_argument(
        "--all",
        action="store_true",
        help="Target all hosts (rabbit + Bio Rack)",
    )
    args = parser.parse_args()

    if args.summary_file and not args.check:
        print("Error: --summary-file requires --check", file=sys.stderr)
        return 1

    if args.check and args.summary_file and _paths_alias(args.summary_file, args.sops_file):
        print("Error: --summary-file must not point to --sops-file", file=sys.stderr)
        return 1

    do_rabbit = not args.bio
    do_bio = args.bio or args.all

    selected_guests = []
    if do_rabbit:
        selected_guests.extend(DHCP_GUESTS_RABBIT)
    if do_bio:
        selected_guests.extend(DHCP_GUESTS_BIO)

    if not args.dry_run and not args.check and not os.environ.get("SOPS_AGE_KEY"):
        print("Error: SOPS_AGE_KEY is required to write to the encrypted file", file=sys.stderr)
        return 1

    try:
        creds_by_node = resolve_credentials(selected_guests, args.from_1password)
    except (ValueError, RuntimeError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    except Exception as e:
        print(f"Error: unexpected {type(e).__name__}", file=sys.stderr)
        return 1

    if args.check:
        try:
            sops_data = decrypt_sops_json(args.sops_file)
            print(f"Checking {len(selected_guests)} DHCP guest(s)...")
            return run_check(selected_guests, creds_by_node, sops_data, args.summary_file)
        except (ValueError, RuntimeError) as e:
            print(f"Error: {e}", file=sys.stderr)
            return 1
        except Exception as e:
            print(f"Error: unexpected {type(e).__name__}", file=sys.stderr)
            return 1

    total_found = 0
    total_skipped = 0
    total_failed = 0

    if do_rabbit:
        print(f"Discovering {len(DHCP_GUESTS_RABBIT)} DHCP guests on rabbit-01-psp...")
        f, s, fail = run_discovery(DHCP_GUESTS_RABBIT, creds_by_node, args.sops_file, args.dry_run)
        total_found += f
        total_skipped += s
        total_failed += fail

    if do_bio:
        print(f"Discovering {len(DHCP_GUESTS_BIO)} DHCP guests on Bio Rack (gozzi-pve + hpelvisor)...")
        f, s, fail = run_discovery(DHCP_GUESTS_BIO, creds_by_node, args.sops_file, args.dry_run)
        total_found += f
        total_skipped += s
        total_failed += fail

    print(f"\nDone: {total_found} IPs written, {total_skipped} guests unreachable.")
    if total_failed:
        print(f"Failed to write {total_failed} IP(s).", file=sys.stderr)
        return 1
    if total_skipped:
        print("Unreachable guests remain tagged ip-discovery-pending in NetBox.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
