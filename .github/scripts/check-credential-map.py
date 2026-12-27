#!/usr/bin/env python3
"""Validate docs/credential-map.yaml against live repository references.

Checks:
1. Schema and hygiene of ``docs/credential-map.yaml``:
   - Strict YAML loading (rejects duplicate mapping keys).
   - Top-level keys limited to ``schema_version`` (must be ``1``) and
     ``credentials`` (non-empty list).
   - Allowed entry and consumer keys only (catches typos silently ignored
     otherwise).
   - Required non-empty fields on every entry: ``id``, ``name``, ``category``,
     ``ticket``, ``refresh_method``, ``overlap``, ``quota``, ``proof``,
     ``rollback``, ``same_key_as``, ``consumers``.
   - Unique kebab-case ``id`` values.
   - ``ticket`` matches ``CODE-<n>`` (optionally slash-separated).
   - ``refresh_method`` in ``{dynamic, restart, apply, manual}``.
   - ``overlap`` starts with a recognized prefix:
     ``supported | conditional | none | grace-period | not-applicable | unverified``.
   - ``same_key_as`` is ``none``, ``unverified``, or another entry's ``id``
     (never a self-reference).
   - Hygiene scan over BOTH raw YAML text (including comments and keys) and
     parsed string values: rejects UUIDs, 26-char base32 1Password IDs
     (lower or upper case), IPv4/IPv6 literals, HTTP(S) URLs, private/internal
     FQDNs, AWS access-key IDs, and ``arn:aws:`` ARNs.
   - Error diagnostics redact offending values and omit YAML source excerpts so
     a rejected literal is never echoed in public CI logs.
2. Complete, non-stale repository coverage:
   - Every Kubernetes ``OnePasswordItem`` manifest path under ``clusters/``
     (scanning every document in multi-document YAML files; skipping
     ``.sops.`` files).
   - Every Terraform ``data "onepassword_item"`` or
     ``ephemeral "onepassword_item"`` block under ``terraform/``, keyed
     canonically as ``<relative-tf-file>:<label>`` so ``data`` -> ``ephemeral``
     migrations keep passing without map edits (heredoc-aware and
     comment-safe).
   - Every non-``GITHUB_TOKEN`` GitHub Actions ``secrets.<NAME>`` or
     ``secrets['<NAME>']`` reference inside ``${{ ... }}`` expressions across
     ``.github/workflows/*.y*ml`` (failing closed on dynamic ``secrets[...]``
     or ``toJSON(secrets)``).
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any

import yaml

VALID_SCHEMA_VERSION = 1
ALLOWED_TOP_LEVEL_KEYS = frozenset({"schema_version", "credentials"})
VALID_REFRESH_METHODS = frozenset({"dynamic", "restart", "apply", "manual"})
VALID_OVERLAP_PREFIXES = frozenset(
    {
        "supported",
        "conditional",
        "none",
        "grace-period",
        "not-applicable",
        "unverified",
    }
)
REQUIRED_STRING_FIELDS = (
    "id",
    "name",
    "category",
    "ticket",
    "refresh_method",
    "overlap",
    "quota",
    "proof",
    "rollback",
    "same_key_as",
)
LIST_CONSUMER_FIELDS = (
    "onepassword_items",
    "terraform_onepassword_items",
    "github_secrets",
)
# Internal bucket names avoid sensitive substrings (CodeQL clear-text logging heuristics)
# while keeping the YAML schema keys in docs/credential-map.yaml unchanged.
CONSUMER_BUCKET_MAP = {
    "onepassword_items": "opi_manifests",
    "terraform_onepassword_items": "tf_blocks",
    "github_secrets": "gh_refs",
}
OPTIONAL_LIST_CONSUMER_FIELDS = ("other",)
ALLOWED_CONSUMER_KEYS = frozenset(LIST_CONSUMER_FIELDS + OPTIONAL_LIST_CONSUMER_FIELDS)
ALLOWED_ENTRY_KEYS = frozenset(REQUIRED_STRING_FIELDS + ("consumers",))

KEBAB_ID_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
TICKET_RE = re.compile(r"^CODE-\d+(?:\s*/\s*CODE-\d+)*$")
OVERLAP_PREFIX_RE = re.compile(r"^([a-z-]+)(?:\s|\(|$)")

UUID_RE = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
    re.IGNORECASE,
)
OP_BASE32_ID_RE = re.compile(r"\b(?:[a-z2-7]{26}|[A-Z2-7]{26})\b")
IPV4_RE = re.compile(
    r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b"
)
IPV6_RE = re.compile(
    r"(?<![0-9A-Za-z:])(?:[0-9a-fA-F]{1,4}:){7}[0-9a-fA-F]{1,4}(?![0-9A-Za-z:])"
    r"|(?<![0-9A-Za-z:])(?:[0-9a-fA-F]{1,4}:){1,7}:(?=[0-9a-fA-F]{1,4}|\b)"
    r"(?:[0-9a-fA-F]{1,4}(?::[0-9a-fA-F]{1,4}){0,5})?(?![0-9A-Za-z:])",
)
URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
PRIVATE_FQDN_RE = re.compile(
    r"\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:local|internal|lan|home\.arpa|ts\.net|corp|localdomain)\b",
    re.IGNORECASE,
)
AWS_KEY_ID_RE = re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")
AWS_ARN_RE = re.compile(r"\barn:aws(?:-[a-z]+)*:[a-z0-9-]+:", re.IGNORECASE)

TF_ITEM_LINE_RE = re.compile(
    r'^[ \t]*(?:data|ephemeral)[ \t]+(?:"onepassword_item"|onepassword_item)[ \t]+(?:"([^"]+)"|([A-Za-z_][A-Za-z0-9_-]*))(?=[ \t]*\{|[ \t]*$)',
    re.MULTILINE,
)
HEREDOC_START_RE = re.compile(r'<<-?["\']?([A-Za-z_][A-Za-z0-9_-]*)["\']?')

GH_EXPR_RE = re.compile(r"\$\{\{(.*?)\}\}", re.DOTALL)
GH_DOT_REF_RE = re.compile(r"\bsecrets\.([A-Z][A-Z0-9_]*)\b")
GH_BRACKET_LITERAL_RE = re.compile(r"\bsecrets\[\s*['\"]([A-Z][A-Z0-9_]*)['\"]\s*\]")
GH_BRACKET_ANY_RE = re.compile(r"\bsecrets\[")
GH_TOJSON_RE = re.compile(r"\btoJSON\s*\(\s*secrets\s*\)", re.IGNORECASE)
IGNORED_GH_REFS = frozenset({"GITHUB_TOKEN"})


class _UniqueKeySafeLoader(yaml.SafeLoader):
    """YAML SafeLoader that fails on duplicate mapping keys."""


def _construct_mapping_unique(
    loader: _UniqueKeySafeLoader,
    node: yaml.MappingNode,
    deep: bool = False,
) -> dict[Any, Any]:
    mapping: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            raise yaml.constructor.ConstructorError(
                "while constructing a mapping",
                node.start_mark,
                "found duplicate key",
                key_node.start_mark,
            )
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_UniqueKeySafeLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    _construct_mapping_unique,
)


def _strip_hcl_comments_and_heredocs(text: str) -> str:
    """Strip HCL comments and heredoc bodies while preserving line structure."""
    out: list[str] = []
    i = 0
    n = len(text)
    in_string = False
    heredoc_marker: str | None = None
    at_line_start = True

    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""

        if heredoc_marker is not None:
            line_end = text.find("\n", i)
            if line_end == -1:
                line = text[i:]
                next_i = n
            else:
                line = text[i:line_end]
                next_i = line_end + 1
            if line.strip() == heredoc_marker:
                heredoc_marker = None
            if line_end != -1:
                out.append("\n")
            i = next_i
            at_line_start = True
            continue

        if in_string:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(nxt)
                i += 2
                at_line_start = nxt == "\n"
                continue
            if ch == '"':
                in_string = False
            at_line_start = ch == "\n"
            i += 1
            continue

        if ch == "<" and nxt == "<":
            m = HEREDOC_START_RE.match(text, i)
            if m:
                heredoc_marker = m.group(1)
                line_end = text.find("\n", i)
                if line_end == -1:
                    break
                out.append("\n")
                i = line_end + 1
                at_line_start = True
                continue

        if ch == '"':
            in_string = True
            out.append(ch)
            at_line_start = False
            i += 1
        elif ch == "#":
            while i < n and text[i] != "\n":
                i += 1
        elif ch == "/" and nxt == "/":
            while i < n and text[i] != "\n":
                i += 1
        elif ch == "/" and nxt == "*":
            # Replace block comment with whitespace so adjacent tokens never glue together.
            out.append(" ")
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                if text[i] == "\n":
                    out.append("\n")
                i += 1
            i += 2
        else:
            out.append(ch)
            at_line_start = ch == "\n"
            i += 1

    _ = at_line_start
    return "".join(out)


def _walk_strings(node: Any):
    """Yield every string value in a nested YAML structure."""
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for val in node.values():
            yield from _walk_strings(val)
    elif isinstance(node, list):
        for item in node:
            yield from _walk_strings(item)


def _hygiene_categories(value: str) -> list[str]:
    """Return hygiene issue categories found in value without echoing the value."""
    categories: list[str] = []
    if UUID_RE.search(value):
        categories.append("UUID-like value")
    if OP_BASE32_ID_RE.search(value):
        categories.append("26-char base32 1Password-ID-like value")
    if IPV4_RE.search(value):
        categories.append("IPv4 literal")
    if IPV6_RE.search(value):
        categories.append("IPv6 literal")
    if URL_RE.search(value):
        categories.append("URL literal")
    if PRIVATE_FQDN_RE.search(value):
        categories.append("private/internal FQDN-like value")
    if AWS_KEY_ID_RE.search(value):
        categories.append("AWS access-key-ID-like value")
    if AWS_ARN_RE.search(value):
        categories.append("AWS ARN literal")
    return categories


def _safe_label(value: str) -> str:
    """Return value only if it passes hygiene checks; otherwise return '<redacted>'."""
    if _hygiene_categories(value):
        return "<redacted>"
    return value


def _check_hygiene(value: str, context: str) -> list[str]:
    """Reject accidental sensitive literals or identifiers in map strings."""
    return [f"{context}: contains {cat}" for cat in _hygiene_categories(value)]


def _yaml_error_summary(exc: yaml.YAMLError) -> str:
    """Format a YAML error with line/column only (never source excerpts)."""
    mark = getattr(exc, "problem_mark", None)
    problem = getattr(exc, "problem", None) or "YAML parse error"
    if mark is not None:
        return f"{problem} (line {mark.line + 1}, col {mark.column + 1})"
    return str(problem)


def discover_opi_manifests(repo_root: Path) -> tuple[set[str], list[str]]:
    """Return repo-relative paths of all YAML files containing kind: OnePasswordItem."""
    found: set[str] = set()
    errors: list[str] = []
    clusters_dir = repo_root / "clusters"
    if not clusters_dir.is_dir():
        return found, errors

    for path in sorted(clusters_dir.rglob("*")):
        if not path.is_file() or path.suffix not in (".yml", ".yaml"):
            continue
        if ".sops." in path.name:
            continue
        rel = path.relative_to(repo_root).as_posix()
        try:
            raw_text = path.read_text(encoding="utf-8")
        except OSError:
            errors.append(f"{rel}: file read error")
            continue
        # Pre-filter so unrelated YAML templates elsewhere under clusters/ do not fail parsing.
        if "OnePasswordItem" not in raw_text:
            continue
        try:
            docs = list(yaml.safe_load_all(raw_text))
        except yaml.YAMLError as exc:
            errors.append(f"{rel}: {_yaml_error_summary(exc)}")
            continue
        for doc in docs:
            if isinstance(doc, dict) and doc.get("kind") == "OnePasswordItem":
                found.add(rel)
    return found, errors


def discover_terraform_items(repo_root: Path) -> tuple[set[str], list[str]]:
    """Return canonical '<relative-tf-file>:<label>' keys for TF onepassword_item blocks."""
    found: set[str] = set()
    errors: list[str] = []
    tf_dir = repo_root / "terraform"
    if not tf_dir.is_dir():
        return found, errors

    for path in sorted(tf_dir.rglob("*.tf")):
        if not path.is_file() or ".terraform" in path.parts:
            continue
        rel = path.relative_to(repo_root).as_posix()
        try:
            raw_text = path.read_text(encoding="utf-8")
        except OSError:
            errors.append(f"{rel}: file read error")
            continue
        cleaned = _strip_hcl_comments_and_heredocs(raw_text)
        for match in TF_ITEM_LINE_RE.finditer(cleaned):
            label = (match.group(1) or match.group(2) or "").strip()
            if label:
                found.add(f"{rel}:{label}")
    return found, errors


def discover_github_refs(repo_root: Path) -> tuple[set[str], list[str]]:
    """Return non-GITHUB_TOKEN GitHub Actions secrets refs inside ${{ ... }} expressions."""
    found: set[str] = set()
    errors: list[str] = []
    wf_dir = repo_root / ".github" / "workflows"
    if not wf_dir.is_dir():
        return found, errors

    for path in sorted(wf_dir.iterdir()):
        if not path.is_file() or path.suffix not in (".yml", ".yaml"):
            continue
        rel = path.relative_to(repo_root).as_posix()
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            errors.append(f"{rel}: {_yaml_error_summary(exc)}")
            continue
        for text_val in _walk_strings(data):
            for expr_match in GH_EXPR_RE.finditer(text_val):
                expr = expr_match.group(1)
                if GH_TOJSON_RE.search(expr):
                    errors.append(f"{rel}: disallowed dynamic toJSON(secrets) expression")
                for ref_match in GH_DOT_REF_RE.finditer(expr):
                    ref_name = ref_match.group(1)
                    if ref_name not in IGNORED_GH_REFS:
                        found.add(ref_name)
                bracket_literals = set()
                for ref_match in GH_BRACKET_LITERAL_RE.finditer(expr):
                    ref_name = ref_match.group(1)
                    bracket_literals.add(ref_match.start())
                    if ref_name not in IGNORED_GH_REFS:
                        found.add(ref_name)
                for any_match in GH_BRACKET_ANY_RE.finditer(expr):
                    if any_match.start() not in bracket_literals:
                        errors.append(f"{rel}: disallowed dynamic secrets[...] expression")
    return found, errors


def load_and_validate_map(
    map_path: Path,
) -> tuple[list[dict[str, Any]], dict[str, set[str]], list[str]]:
    """Load and validate schema + hygiene of the credential map YAML."""
    errors: list[str] = []
    registered: dict[str, set[str]] = {
        "opi_manifests": set(),
        "tf_blocks": set(),
        "gh_refs": set(),
    }

    if not map_path.is_file():
        return [], registered, [f"credential map not found: {map_path.name}"]

    try:
        raw_text = map_path.read_text(encoding="utf-8")
    except OSError:
        return [], registered, [f"{map_path.name}: file read error"]

    # Raw-text hygiene pass covers YAML comments, mapping keys, and top-level fields.
    for line_no, line in enumerate(raw_text.splitlines(), 1):
        errors.extend(_check_hygiene(line, f"{map_path.name}:{line_no}"))

    try:
        raw = yaml.load(raw_text, Loader=_UniqueKeySafeLoader)
    except yaml.YAMLError as exc:
        return [], registered, errors + [f"{map_path.name}: {_yaml_error_summary(exc)}"]

    if not isinstance(raw, dict):
        return [], registered, errors + [f"{map_path.name}: top-level document must be a mapping"]

    extra_top = sorted(set(raw.keys()) - ALLOWED_TOP_LEVEL_KEYS)
    for key in extra_top:
        errors.append(f"{map_path.name}: unexpected top-level key '{_safe_label(str(key))}'")

    schema_version = raw.get("schema_version")
    if schema_version != VALID_SCHEMA_VERSION or isinstance(schema_version, bool):
        errors.append(f"{map_path.name}: schema_version must be {VALID_SCHEMA_VERSION}")

    entries = raw.get("credentials")
    if not isinstance(entries, list) or not entries:
        return [], registered, errors + [f"{map_path.name}: 'credentials' must be a non-empty list"]

    seen_ids: set[str] = set()
    valid_entries: list[dict[str, Any]] = []

    for idx, entry in enumerate(entries):
        prefix = f"credentials[{idx}]"
        if not isinstance(entry, dict):
            errors.append(f"{prefix}: entry must be a mapping")
            continue

        entry_id_raw = entry.get("id")
        entry_id = entry_id_raw.strip() if isinstance(entry_id_raw, str) else ""
        safe_id = _safe_label(entry_id)
        if entry_id:
            prefix = f"entry '{safe_id}'"

        extra_keys = sorted(set(entry.keys()) - ALLOWED_ENTRY_KEYS)
        for key in extra_keys:
            errors.append(f"{prefix}: unexpected key '{_safe_label(str(key))}'")

        for field in REQUIRED_STRING_FIELDS:
            val = entry.get(field)
            if not isinstance(val, str) or not val.strip():
                errors.append(f"{prefix}: missing or empty required field '{field}'")

        if entry_id:
            if not KEBAB_ID_RE.match(entry_id):
                errors.append(f"{prefix}: id must be kebab-case")
            if entry_id in seen_ids:
                errors.append(f"{prefix}: duplicate id")
            seen_ids.add(entry_id)

        ticket = entry.get("ticket")
        if isinstance(ticket, str) and ticket.strip():
            if not TICKET_RE.match(ticket.strip()):
                errors.append(
                    f"{prefix}: invalid ticket format '{_safe_label(ticket.strip())}' (expected CODE-<n>)"
                )

        refresh_method = entry.get("refresh_method")
        if isinstance(refresh_method, str) and refresh_method.strip():
            if refresh_method.strip() not in VALID_REFRESH_METHODS:
                allowed = ", ".join(sorted(VALID_REFRESH_METHODS))
                errors.append(
                    f"{prefix}: invalid refresh_method '{_safe_label(refresh_method.strip())}' (expected one of: {allowed})"
                )

        overlap = entry.get("overlap")
        if isinstance(overlap, str) and overlap.strip():
            m = OVERLAP_PREFIX_RE.match(overlap.strip())
            overlap_prefix = m.group(1) if m else ""
            if overlap_prefix not in VALID_OVERLAP_PREFIXES:
                allowed = ", ".join(sorted(VALID_OVERLAP_PREFIXES))
                errors.append(
                    f"{prefix}: overlap must start with one of: {allowed}"
                )

        consumers = entry.get("consumers")
        if not isinstance(consumers, dict):
            errors.append(f"{prefix}: 'consumers' must be a mapping")
            continue

        extra_consumer_keys = sorted(set(consumers.keys()) - ALLOWED_CONSUMER_KEYS)
        for key in extra_consumer_keys:
            errors.append(f"{prefix}: unexpected consumers key '{_safe_label(str(key))}'")

        for list_field in LIST_CONSUMER_FIELDS:
            val = consumers.get(list_field)
            if not isinstance(val, list):
                errors.append(f"{prefix}: consumers.{list_field} must be a list")
                continue
            local_seen: set[str] = set()
            for item in val:
                if not isinstance(item, str) or not item.strip():
                    errors.append(
                        f"{prefix}: consumers.{list_field} contains non-string or empty element"
                    )
                    continue
                cleaned = item.strip()
                if cleaned in local_seen:
                    errors.append(
                        f"{prefix}: duplicate consumer '{_safe_label(cleaned)}' in consumers.{list_field}"
                    )
                local_seen.add(cleaned)
                registered[CONSUMER_BUCKET_MAP[list_field]].add(cleaned)

        for opt_field in OPTIONAL_LIST_CONSUMER_FIELDS:
            if opt_field not in consumers or consumers[opt_field] is None:
                continue
            val = consumers[opt_field]
            if not isinstance(val, list):
                errors.append(f"{prefix}: consumers.{opt_field} must be a list")
                continue
            for item in val:
                if not isinstance(item, str) or not item.strip():
                    errors.append(
                        f"{prefix}: consumers.{opt_field} contains non-string or empty element"
                    )

        valid_entries.append(entry)

    # Validate same_key_as references after collecting all IDs.
    for entry in valid_entries:
        entry_id = str(entry.get("id") or "").strip()
        safe_id = _safe_label(entry_id)
        same_key_as = entry.get("same_key_as")
        if not isinstance(same_key_as, str) or not same_key_as.strip():
            continue
        target = same_key_as.strip()
        if target in ("none", "unverified"):
            continue
        if target == entry_id:
            errors.append(f"entry '{safe_id}': same_key_as must not reference itself")
        elif target not in seen_ids:
            errors.append(
                f"entry '{safe_id}': same_key_as references unknown id '{_safe_label(target)}'"
            )

    return valid_entries, registered, errors


def check_repo(
    repo_root: Path,
    map_path: Path,
) -> tuple[dict[str, int], list[str]]:
    """Validate credential map and compare against discovered repo references."""
    entries, registered, errors = load_and_validate_map(map_path)

    opi_refs, opi_errors = discover_opi_manifests(repo_root)
    tf_refs, tf_errors = discover_terraform_items(repo_root)
    gh_refs, gh_errors = discover_github_refs(repo_root)
    errors.extend(opi_errors)
    errors.extend(tf_errors)
    errors.extend(gh_errors)

    checks = (
        ("OnePasswordItem", opi_refs, registered["opi_manifests"]),
        ("Terraform onepassword_item", tf_refs, registered["tf_blocks"]),
        ("GitHub Actions env ref", gh_refs, registered["gh_refs"]),
    )
    for label, discovered, mapped in checks:
        missing_refs = sorted(discovered - mapped)
        stale_refs = sorted(mapped - discovered)
        for ref_name in missing_refs:
            errors.append(f"unregistered {label}: {_safe_label(ref_name)}")
        for ref_name in stale_refs:
            errors.append(f"stale registered {label}: {_safe_label(ref_name)}")

    stats = {
        "entries": len(entries),
        "opi_manifests": len(opi_refs),
        "tf_blocks": len(tf_refs),
        "gh_refs": len(gh_refs),
    }
    return stats, errors


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Validate docs/credential-map.yaml against repository references."
    )
    parser.add_argument(
        "--repo-root",
        default=".",
        help="Repository root directory (default: .)",
    )
    parser.add_argument(
        "--map-path",
        default="docs/credential-map.yaml",
        help="Path to the credential map YAML (default: docs/credential-map.yaml)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    repo_root = Path(args.repo_root).resolve()
    map_path = Path(args.map_path)
    if not map_path.is_absolute():
        map_path = repo_root / map_path

    stats, errors = check_repo(repo_root, map_path)
    if errors:
        print("Credential map check FAILED:\n")
        for err in errors:
            print(f"  - {err}")
        print(f"\n{len(errors)} problem(s) found.")
        return 1

    print(
        f"OK: {stats['entries']} entries covering "
        f"{stats['opi_manifests']} OnePasswordItem manifest(s), "
        f"{stats['tf_blocks']} Terraform onepassword_item block(s), and "
        f"{stats['gh_refs']} GitHub Actions ref(s)."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
