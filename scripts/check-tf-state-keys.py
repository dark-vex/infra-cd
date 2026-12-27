#!/usr/bin/env python3
"""Inspect Terraform state JSON keys without printing values or sensitive keys.

Reads Terraform state JSON (v4 state file / ``terraform state pull`` or
``terraform show -json`` output) from a file path or stdin (``-``). Prints
only resource/data mode, type, redacted address (string ``for_each`` indices
on resources and modules are replaced with ``["<redacted>"]``), and sorted
flattened attribute key paths.

Disclosure protections:
  - Attribute values, ``sensitive_attributes``, and raw parse errors are never
    printed.
  - Arbitrary nested map keys are replaced with ``{*}``; only top-level schema
    attribute names (matching safe identifier syntax) and known structural
    nested fields for ``onepassword_item`` are emitted verbatim.
  - Legacy ``attributes_flat`` entries keep only the top-level attribute name
    (nested keys become ``<attr>.{*}``).
  - Unallowlisted/allowlisted matching happens internally against exact
    HCL-escaped Terraform addresses (or base resource addresses), with string
    indices redacted in all printed output.

Flags any ``mode == "data"`` instance whose type is ``onepassword_item`` or
``external`` unless explicitly allowlisted with ``--allow-address``.

Exit codes:
  0  No unallowlisted flagged data sources found.
  1  At least one unallowlisted flagged data source found.
  2  Invalid CLI usage, unreadable input, or invalid/malformed state JSON.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

FLAGGED_DATA_TYPES: frozenset[str] = frozenset({"onepassword_item", "external"})
SAFE_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*$")
REDACTED_INDEX = '["<redacted>"]'
REDACTED_KEY = "<redacted-key>"
MAP_KEY_PLACEHOLDER = "{*}"

# Known static schema keys nested inside onepassword_item blocks (no user map keys).
ONEPASSWORD_STRUCTURAL_KEYS: dict[str, frozenset[str]] = {
    "section[]": frozenset({"id", "label", "field"}),
    "section[].field[]": frozenset(
        {"id", "label", "type", "value", "purpose", "reference", "password_details"}
    ),
    "section[].field[].password_details": frozenset(
        {"entropy", "generated", "length", "character_sets"}
    ),
    "section_map": frozenset(),
}

_MODULE_SEGMENT_RE = re.compile(
    r'module\.([A-Za-z_][A-Za-z0-9_-]*)(\[(?:[0-9]+|"(?:\\.|[^"\\])*")\])?'
)


class StateFormatError(ValueError):
    """Raised when input JSON does not match a valid Terraform state schema."""


@dataclass(frozen=True)
class StateEntry:
    mode: str
    resource_type: str
    base_address: str
    address: str
    display_address: str
    key_paths: tuple[str, ...]


def _require_str(obj: dict[str, Any], field: str, *, allow_empty: bool = False) -> str:
    val = obj.get(field)
    if not isinstance(val, str):
        raise StateFormatError("Invalid metadata field type")
    if not allow_empty and not val:
        raise StateFormatError("Missing required metadata field")
    return val


def _format_hcl_string_key(value: str) -> str:
    """Format a string map index matching Terraform's HCL address escaping."""
    escaped_parts: list[str] = []
    i = 0
    length = len(value)
    while i < length:
        ch = value[i]
        if ch == "\\":
            escaped_parts.append("\\\\")
        elif ch == '"':
            escaped_parts.append('\\"')
        elif ch == "\n":
            escaped_parts.append("\\n")
        elif ch == "\r":
            escaped_parts.append("\\r")
        elif ch == "\t":
            escaped_parts.append("\\t")
        elif ch == "$" and i + 1 < length and value[i + 1] == "{":
            escaped_parts.append("$${")
            i += 1
        elif ch == "%" and i + 1 < length and value[i + 1] == "{":
            escaped_parts.append("%%{")
            i += 1
        else:
            escaped_parts.append(ch)
        i += 1
    return f'["{"".join(escaped_parts)}"]'


def _format_index_key(index_key: Any) -> tuple[str, str]:
    """Return ``(canonical_suffix, display_suffix)`` for an instance index."""
    if index_key is None:
        return "", ""
    if isinstance(index_key, int) and not isinstance(index_key, bool):
        rendered = f"[{index_key}]"
        return rendered, rendered
    if isinstance(index_key, str):
        return _format_hcl_string_key(index_key), REDACTED_INDEX
    raise StateFormatError("Unsupported index key type")


def _redact_module_address(module_addr: str) -> str:
    """Validate module address syntax and redact string module instance indices."""
    parts: list[str] = []
    pos = 0
    while pos < len(module_addr):
        if pos > 0:
            if module_addr[pos] != ".":
                raise StateFormatError("Invalid module address syntax")
            pos += 1
        match = _MODULE_SEGMENT_RE.match(module_addr, pos)
        if not match:
            raise StateFormatError("Invalid module address syntax")
        name, idx = match.group(1), match.group(2)
        if idx is None:
            parts.append(f"module.{name}")
        elif idx.startswith('["'):
            parts.append(f"module.{name}{REDACTED_INDEX}")
        else:
            parts.append(f"module.{name}{idx}")
        pos = match.end()
    if not parts:
        raise StateFormatError("Invalid module address syntax")
    return ".".join(parts)


def _build_base_address(
    module_addr: str | None,
    mode: str,
    resource_type: str,
    name: str,
) -> tuple[str, str]:
    if mode not in {"managed", "data"}:
        raise StateFormatError("Unsupported resource mode")
    if not SAFE_KEY_RE.fullmatch(resource_type) or not SAFE_KEY_RE.fullmatch(name):
        raise StateFormatError("Invalid resource identifier")

    if module_addr is not None:
        display_prefix = f"{_redact_module_address(module_addr)}."
        canonical_prefix = f"{module_addr}."
    else:
        display_prefix = ""
        canonical_prefix = ""

    if mode == "data":
        return (
            f"{canonical_prefix}data.{resource_type}.{name}",
            f"{display_prefix}data.{resource_type}.{name}",
        )
    return (
        f"{canonical_prefix}{resource_type}.{name}",
        f"{display_prefix}{resource_type}.{name}",
    )


def _safe_top_level_key(key: str) -> str:
    return key if SAFE_KEY_RE.fullmatch(key) else REDACTED_KEY


def _flatten_keys(
    value: Any,
    prefix: str,
    out: set[str],
    *,
    resource_type: str,
    depth: int,
) -> None:
    if isinstance(value, dict):
        if not value:
            if prefix:
                out.add(prefix)
            return
        if depth == 0:
            for key, item in value.items():
                if not isinstance(key, str):
                    raise StateFormatError("Non-string attribute key")
                next_prefix = _safe_top_level_key(key)
                _flatten_keys(item, next_prefix, out, resource_type=resource_type, depth=1)
            return

        allowed_nested = (
            ONEPASSWORD_STRUCTURAL_KEYS.get(prefix)
            if resource_type == "onepassword_item"
            else None
        )
        if allowed_nested:
            for key, item in value.items():
                if isinstance(key, str) and key in allowed_nested:
                    next_prefix = f"{prefix}.{key}"
                    _flatten_keys(
                        item, next_prefix, out, resource_type=resource_type, depth=depth + 1
                    )
                else:
                    out.add(f"{prefix}.{MAP_KEY_PLACEHOLDER}")
        else:
            out.add(f"{prefix}.{MAP_KEY_PLACEHOLDER}")
        return

    if isinstance(value, list):
        list_prefix = f"{prefix}[]" if prefix else "[]"
        if not value:
            out.add(list_prefix)
            return
        for item in value:
            if isinstance(item, (dict, list)):
                _flatten_keys(item, list_prefix, out, resource_type=resource_type, depth=depth)
            else:
                out.add(list_prefix)
        return

    if prefix:
        out.add(prefix)


def _extract_attr_keys(instance: dict[str, Any], resource_type: str) -> tuple[str, ...]:
    keys: set[str] = set()
    if "attributes" in instance and instance["attributes"] is not None:
        attributes = instance["attributes"]
        if not isinstance(attributes, dict):
            raise StateFormatError("Resource attributes must be an object")
        _flatten_keys(attributes, "", keys, resource_type=resource_type, depth=0)

    if "attributes_flat" in instance and instance["attributes_flat"] is not None:
        attributes_flat = instance["attributes_flat"]
        if not isinstance(attributes_flat, dict):
            raise StateFormatError("Resource attributes_flat must be an object")
        for flat_key in attributes_flat:
            if not isinstance(flat_key, str):
                raise StateFormatError("Non-string attributes_flat key")
            if "." in flat_key:
                top_key = _safe_top_level_key(flat_key.split(".", 1)[0])
                keys.add(f"{top_key}.{MAP_KEY_PLACEHOLDER}")
            else:
                keys.add(_safe_top_level_key(flat_key))

    return tuple(sorted(keys))


def _collect_from_v4_resources(resources: list[Any]) -> list[StateEntry]:
    entries: list[StateEntry] = []
    for raw_resource in resources:
        if not isinstance(raw_resource, dict):
            raise StateFormatError("Malformed resource entry")
        mode = _require_str(raw_resource, "mode")
        resource_type = _require_str(raw_resource, "type")
        name = _require_str(raw_resource, "name")
        raw_module = raw_resource.get("module")
        if raw_module is not None and not isinstance(raw_module, str):
            raise StateFormatError("Invalid module field type")
        base_addr, display_base = _build_base_address(raw_module, mode, resource_type, name)

        raw_instances = raw_resource.get("instances")
        if not isinstance(raw_instances, list):
            raise StateFormatError("Resource entry missing instances list")
        for raw_instance in raw_instances:
            if not isinstance(raw_instance, dict):
                raise StateFormatError("Malformed resource instance")
            canon_idx, display_idx = _format_index_key(raw_instance.get("index_key"))
            entries.append(
                StateEntry(
                    mode=mode,
                    resource_type=resource_type,
                    base_address=base_addr,
                    address=f"{base_addr}{canon_idx}",
                    display_address=f"{display_base}{display_idx}",
                    key_paths=_extract_attr_keys(raw_instance, resource_type),
                )
            )
    return entries


def _collect_from_show_module(
    module_obj: dict[str, Any],
    entries: list[StateEntry],
    *,
    is_root: bool,
) -> None:
    raw_module_addr = module_obj.get("address")
    if is_root:
        if raw_module_addr is not None and raw_module_addr != "":
            raise StateFormatError("Root module must not define an address")
        module_addr: str | None = None
    else:
        module_addr = _require_str(module_obj, "address")

    if "resources" in module_obj and module_obj["resources"] is not None:
        raw_resources = module_obj["resources"]
        if not isinstance(raw_resources, list):
            raise StateFormatError("Module resources must be a list")
        for raw_resource in raw_resources:
            if not isinstance(raw_resource, dict):
                raise StateFormatError("Malformed show-json resource entry")
            mode = _require_str(raw_resource, "mode")
            resource_type = _require_str(raw_resource, "type")
            name = _require_str(raw_resource, "name")
            base_addr, display_base = _build_base_address(module_addr, mode, resource_type, name)
            canon_idx, display_idx = _format_index_key(raw_resource.get("index"))
            expected_addr = f"{base_addr}{canon_idx}"

            if "address" in raw_resource and raw_resource["address"] is not None:
                supplied_addr = _require_str(raw_resource, "address")
                if supplied_addr != expected_addr:
                    raise StateFormatError("Show-json resource address mismatch")

            keys: set[str] = set()
            if "values" in raw_resource and raw_resource["values"] is not None:
                values = raw_resource["values"]
                if not isinstance(values, dict):
                    raise StateFormatError("Resource values must be an object")
                _flatten_keys(values, "", keys, resource_type=resource_type, depth=0)

            entries.append(
                StateEntry(
                    mode=mode,
                    resource_type=resource_type,
                    base_address=base_addr,
                    address=expected_addr,
                    display_address=f"{display_base}{display_idx}",
                    key_paths=tuple(sorted(keys)),
                )
            )

    if "child_modules" in module_obj and module_obj["child_modules"] is not None:
        child_modules = module_obj["child_modules"]
        if not isinstance(child_modules, list):
            raise StateFormatError("child_modules must be a list")
        for child in child_modules:
            if not isinstance(child, dict):
                raise StateFormatError("Malformed child module entry")
            _collect_from_show_module(child, entries, is_root=False)


def parse_state_entries(state: Any) -> list[StateEntry]:
    if not isinstance(state, dict):
        raise StateFormatError("Terraform state root must be a JSON object")

    if "resources" in state:
        version = state.get("version")
        if isinstance(version, bool) or version != 4:
            raise StateFormatError("Unsupported Terraform state version")
        resources = state.get("resources")
        if not isinstance(resources, list):
            raise StateFormatError("Terraform state resources must be a list")
        return _collect_from_v4_resources(resources)

    if "format_version" in state:
        if not isinstance(state["format_version"], str):
            raise StateFormatError("Invalid show-json format_version")
        if "values" not in state or state["values"] is None:
            return []
        values = state["values"]
        if not isinstance(values, dict):
            raise StateFormatError("Invalid show-json values object")
        root_module = values.get("root_module")
        if root_module is None:
            return []
        if not isinstance(root_module, dict):
            raise StateFormatError("Invalid show-json root_module")
        entries: list[StateEntry] = []
        _collect_from_show_module(root_module, entries, is_root=True)
        return entries

    raise StateFormatError("Unsupported Terraform state JSON shape")


def _read_state_json(source: str) -> Any:
    if source == "-":
        raw_text = sys.stdin.read()
    else:
        raw_text = Path(source).read_text(encoding="utf-8")
    return json.loads(raw_text)


def inspect_state(
    state: Any,
    allow_addresses: frozenset[str],
) -> tuple[list[tuple[StateEntry, str]], list[str], list[str], int]:
    entries = sorted(
        parse_state_entries(state),
        key=lambda e: (e.display_address, e.mode, e.resource_type, e.address),
    )
    annotated: list[tuple[StateEntry, str]] = []
    flagged_unallowed: list[str] = []
    flagged_allowed: list[str] = []
    matched_allow: set[str] = set()

    for entry in entries:
        status = ""
        if entry.mode == "data" and entry.resource_type in FLAGGED_DATA_TYPES:
            if entry.address in allow_addresses:
                status = "allowlisted"
                flagged_allowed.append(entry.display_address)
                matched_allow.add(entry.address)
            elif entry.base_address in allow_addresses:
                status = "allowlisted"
                flagged_allowed.append(entry.display_address)
                matched_allow.add(entry.base_address)
            else:
                status = "flagged"
                flagged_unallowed.append(entry.display_address)
        annotated.append((entry, status))

    unmatched_allow_count = len(allow_addresses - matched_allow)
    return annotated, flagged_unallowed, flagged_allowed, unmatched_allow_count


def render_report(
    annotated_entries: list[tuple[StateEntry, str]],
    flagged_unallowed: list[str],
    flagged_allowed: list[str],
    unmatched_allow_count: int,
) -> str:
    lines: list[str] = []

    for entry, status in annotated_entries:
        marker = ""
        if status == "flagged":
            marker = " [FLAGGED]"
        elif status == "allowlisted":
            marker = " [ALLOWLISTED]"
        lines.append(f"{entry.mode} {entry.resource_type} {entry.display_address}{marker}")
        keys_display = ", ".join(entry.key_paths) if entry.key_paths else "(none)"
        lines.append(f"  keys: {keys_display}")

    lines.append(
        f"Summary: {len(annotated_entries)} entries, "
        f"{len(flagged_unallowed)} unallowlisted flagged, "
        f"{len(flagged_allowed)} allowlisted flagged"
    )
    if unmatched_allow_count:
        lines.append(
            f"Note: {unmatched_allow_count} allowlist entry/entries matched no flagged data source"
        )
    if flagged_unallowed:
        lines.append("FLAGGED data sources (unallowlisted):")
        for display_addr in flagged_unallowed:
            lines.append(f"  - {display_addr}")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="List Terraform state resource/data attribute key paths without values."
    )
    parser.add_argument(
        "state_path",
        help="Path to Terraform state JSON file, or '-' to read from stdin.",
    )
    parser.add_argument(
        "--allow-address",
        action="append",
        default=[],
        metavar="ADDR",
        help=(
            "Exact instance or base resource address to allowlist for "
            "onepassword_item/external data sources (repeatable)."
        ),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        state_obj = _read_state_json(args.state_path)
    except OSError as exc:
        print(f"ERROR: failed to read state input ({type(exc).__name__})", file=sys.stderr)
        return 2
    except json.JSONDecodeError as exc:
        print(
            f"ERROR: invalid JSON input at line {exc.lineno}, column {exc.colno}",
            file=sys.stderr,
        )
        return 2
    except (UnicodeDecodeError, RecursionError, ValueError):
        print("ERROR: failed to decode state input", file=sys.stderr)
        return 2

    try:
        entries, flagged_unallowed, flagged_allowed, unmatched_allow_count = inspect_state(
            state_obj,
            frozenset(args.allow_address),
        )
    except (StateFormatError, RecursionError):
        print("ERROR: invalid or unsupported Terraform state JSON structure", file=sys.stderr)
        return 2

    print(render_report(entries, flagged_unallowed, flagged_allowed, unmatched_allow_count))
    return 1 if flagged_unallowed else 0


if __name__ == "__main__":
    raise SystemExit(main())
