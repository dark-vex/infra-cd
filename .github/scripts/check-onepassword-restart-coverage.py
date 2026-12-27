#!/usr/bin/env python3
"""Verify every 1Password-synced Secret across production clusters has a restart path.

Joins each ``OnePasswordItem`` (and each 1Password Connect SOPS Secret under
``apps/1password/``) across the production Flux Operator clusters to how its
consumer reloads or restarts when the credential rotates:

1. ``reloader``: Recognized Stakater Reloader annotation
   (``reloader.stakater.com/auto``, ``secret.reloader.stakater.com/auto``, or
   targeted ``secret.reloader.stakater.com/reload`` naming the exact Secret) on
   a workload/HelmRelease manifest in the same app on a cluster where Reloader
   is deployed (``RELOADER_CLUSTERS``), paired with a structured Secret
   reference matching the exact Secret name (``secretKeyRef``, ``secretRef``,
   ``volumes[].secret.secretName``, or HelmRelease values keys such as
   ``existingSecret``, ``existingSecretName``, ``secretName``,
   ``masterkeySecretName``, ``secretKeyRef``, ``secretRef``). Stakater Reloader
   v1.4.25 (chart 2.2.21) checks workload ``metadata.annotations`` and falls
   back to pod-template annotations, so both locations are accepted.
   Note: other Reloader annotation styles (e.g. ``reloader.stakater.com/search``
   or comma/glob matchers outside ``secret.reloader.stakater.com/reload``) are
   not matched and fail closed.
2. ``operator-auto-restart``: ``operator.1password.io/auto-restart: "true"`` on
   the same workload/HelmRelease manifest that structurally references the
   exact Secret name.
3. ``values-from``: Flux ``HelmRelease.spec.valuesFrom[]`` referencing the
   exact Secret name (``helm-controller`` re-resolves it every reconcile
   interval; note that ``valuesFrom`` alone does not prove a pod restart unless
   the chart hashes or reloads the rendered ConfigMap/Secret).
4. ``alloy-remote-secret``: Grafana Alloy River ``remote.kubernetes.secret``
   block watching the exact Secret name dynamically at runtime.
5. ``flux-notification-controller``: Flux ``Provider`` or ``Receiver``
   ``spec.secretRef.name`` (re-read by ``notification-controller`` per event).
6. ``allowlist``: Explicit, documented exception in
   ``.github/scripts/onepassword-restart-allowlist.yaml`` with non-empty
   ``category`` and ``reason`` (and ``ticket`` required for ``needs-followup``).

Fails closed on:
- Any selected cluster missing its ``apps/`` directory.
- Any uncovered ``OnePasswordItem`` or Connect Secret.
- Any stale allowlist entry (either its Secret no longer exists in the scanned
  clusters, or its Secret is now covered by a real mechanism).
- Any allowlist entry missing required fields (``category``, ``reason``, and
  ``ticket`` when ``category == "needs-followup"``).
- YAML parse errors in non-SOPS manifests (and Connect SOPS metadata).
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path
from typing import Any

import yaml

DEFAULT_CLUSTERS = ("kubenuc", "k8s-vms-daniele", "k3s-rabbit", "oc-ampere")
RELOADER_CLUSTERS = frozenset({"kubenuc", "k8s-vms-daniele", "k3s-rabbit"})
RELOADER_AUTO_KEYS = ("reloader.stakater.com/auto", "secret.reloader.stakater.com/auto")
RELOADER_TARGET_KEY = "secret.reloader.stakater.com/reload"
OP_AUTO_RESTART_KEY = "operator.1password.io/auto-restart"
CONNECT_SECRET_DIRS = ("1password",)
REMOTE_SECRET_RE = re.compile(
    r'remote\.kubernetes\.secret\s+"[^"]+"\s*\{[^}]*\bname\s*=\s*"([^"]+)"',
    re.DOTALL,
)
SECRET_REF_VALUE_KEYS = frozenset(
    {
        "existingSecret",
        "existingSecretName",
        "secretName",
        "masterkeySecretName",
    }
)


def _walk_annotations(node: Any) -> list[dict[str, Any]]:
    """Return every mapping named 'annotations' or 'podAnnotations' in a YAML tree."""
    found: list[dict[str, Any]] = []
    if isinstance(node, dict):
        for key, value in node.items():
            if key in ("annotations", "podAnnotations") and isinstance(value, dict):
                found.append(value)
            else:
                found.extend(_walk_annotations(value))
    elif isinstance(node, list):
        for item in node:
            found.extend(_walk_annotations(item))
    return found


def _extract_secret_refs(node: Any) -> set[str]:
    """Extract exact Secret names from structured K8s and HelmRelease value fields."""
    refs: set[str] = set()
    if isinstance(node, dict):
        for key, value in node.items():
            if key in ("secretKeyRef", "secretRef") and isinstance(value, dict):
                name = value.get("name")
                if isinstance(name, str) and name.strip():
                    refs.add(name.strip())
            elif key == "secret" and isinstance(value, dict):
                sname = value.get("secretName")
                if isinstance(sname, str) and sname.strip():
                    refs.add(sname.strip())
            elif key in SECRET_REF_VALUE_KEYS and isinstance(value, str) and value.strip():
                refs.add(value.strip())
            else:
                refs.update(_extract_secret_refs(value))
    elif isinstance(node, list):
        for item in node:
            refs.update(_extract_secret_refs(item))
    return refs


def _walk_strings(node: Any):
    """Yield all string values inside a nested YAML structure."""
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for value in node.values():
            yield from _walk_strings(value)
    elif isinstance(node, list):
        for item in node:
            yield from _walk_strings(item)


def _is_truthy(val: Any) -> bool:
    return str(val).strip().lower() == "true"


def _load_yaml_docs(file_path: Path) -> list[Any]:
    text = file_path.read_text(encoding="utf-8")
    return [doc for doc in yaml.safe_load_all(text) if doc is not None]


def _load_allowlist(path: Path) -> tuple[dict[tuple[str, str, str], dict[str, str]], list[str]]:
    errors: list[str] = []
    entries: dict[tuple[str, str, str], dict[str, str]] = {}
    if not path.is_file():
        return entries, [f"allowlist file not found: {path}"]

    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    raw_entries = data.get("exceptions") or []
    if not isinstance(raw_entries, list):
        return entries, [f"{path}: 'exceptions' must be a list"]

    for idx, item in enumerate(raw_entries):
        if not isinstance(item, dict):
            errors.append(f"{path}: exceptions[{idx}] must be a mapping")
            continue
        cluster = str(item.get("cluster") or "").strip()
        app = str(item.get("app") or "").strip()
        resource_name = str(item.get("name") or "").strip()
        category = str(item.get("category") or "").strip()
        reason = str(item.get("reason") or "").strip()
        ticket = str(item.get("ticket") or "").strip()
        required = [
            ("cluster", cluster),
            ("app", app),
            ("name", resource_name),
            ("category", category),
            ("reason", reason),
        ]
        if category == "needs-followup":
            required.append(("ticket", ticket))
        missing = [field for field, val in required if not val]
        if missing:
            errors.append(
                f"{path}: exceptions[{idx}] missing required field(s): {', '.join(missing)}"
            )
            continue
        entry_id = (cluster, app, resource_name)
        if entry_id in entries:
            errors.append(f"{path}: duplicate exception for {cluster}/{app}/{resource_name}")
            continue
        entries[entry_id] = {"category": category, "reason": reason, "ticket": ticket}

    return entries, errors


def _discover_items(clusters_root: Path, clusters: list[str]) -> tuple[list[dict[str, str]], list[str]]:
    items: list[dict[str, str]] = []
    errors: list[str] = []
    seen: set[tuple[str, str, str]] = set()

    for cluster in clusters:
        apps_dir = clusters_root / cluster / "apps"
        if not apps_dir.is_dir():
            errors.append(f"{cluster}: missing apps directory at {apps_dir}")
            continue
        for yml in sorted(apps_dir.rglob("*")):
            if not yml.is_file() or yml.suffix not in (".yaml", ".yml"):
                continue
            rel = yml.relative_to(apps_dir)
            if len(rel.parts) < 2:
                continue
            app = rel.parts[0]
            if ".sops." in yml.name:
                if app in CONNECT_SECRET_DIRS:
                    # Record Connect SOPS Secrets by metadata name without decrypting.
                    try:
                        docs = _load_yaml_docs(yml)
                    except yaml.YAMLError as exc:
                        errors.append(f"{yml}: YAML parse error: {exc}")
                        continue
                    for doc in docs:
                        if isinstance(doc, dict) and doc.get("kind") == "Secret":
                            meta = doc.get("metadata") or {}
                            name = str(meta.get("name") or "").strip()
                            if name and (cluster, app, name) not in seen:
                                seen.add((cluster, app, name))
                                items.append(
                                    {
                                        "cluster": cluster,
                                        "app": app,
                                        "name": name,
                                        "kind": "ConnectSecret",
                                        "source": str(yml),
                                    }
                                )
                continue

            try:
                docs = _load_yaml_docs(yml)
            except yaml.YAMLError as exc:
                errors.append(f"{yml}: YAML parse error: {exc}")
                continue
            for doc in docs:
                if isinstance(doc, dict) and doc.get("kind") == "OnePasswordItem":
                    meta = doc.get("metadata") or {}
                    name = str(meta.get("name") or "").strip()
                    if not name:
                        errors.append(f"{yml}: OnePasswordItem missing metadata.name")
                        continue
                    item_id = (cluster, app, name)
                    if item_id not in seen:
                        seen.add(item_id)
                        items.append(
                            {
                                "cluster": cluster,
                                "app": app,
                                "name": name,
                                "kind": "OnePasswordItem",
                                "source": str(yml),
                            }
                        )

    return items, errors


def _analyze_app_manifests(app_dir: Path) -> dict[str, Any]:
    """Collect structured reload/restart signals across non-SOPS manifests in one app directory."""
    values_from: set[str] = set()
    flux_notif_refs: set[str] = set()
    alloy_remote_secrets: set[str] = set()
    reloader_targets: set[str] = set()
    reloader_auto_refs: set[str] = set()
    op_auto_restart_refs: set[str] = set()
    parse_errors: list[str] = []

    for yml in sorted(app_dir.rglob("*")):
        if not yml.is_file() or yml.suffix not in (".yaml", ".yml") or ".sops." in yml.name:
            continue
        raw_text = yml.read_text(encoding="utf-8")
        try:
            docs = [doc for doc in yaml.safe_load_all(raw_text) if doc is not None]
        except yaml.YAMLError as exc:
            parse_errors.append(f"{yml}: YAML parse error: {exc}")
            continue

        for doc in docs:
            if not isinstance(doc, dict):
                continue
            api_version = str(doc.get("apiVersion") or "")
            kind = str(doc.get("kind") or "")
            spec = doc.get("spec") if isinstance(doc.get("spec"), dict) else {}

            if kind == "HelmRelease":
                for vf in spec.get("valuesFrom") or []:
                    if isinstance(vf, dict) and vf.get("kind") == "Secret" and vf.get("name"):
                        values_from.add(str(vf["name"]).strip())

            api_group, api_sep, api_ver = api_version.partition("/")
            if (
                api_sep == "/"
                and api_group == "notification.toolkit.fluxcd.io"
                and api_ver
                and kind in ("Provider", "Receiver")
            ):
                sref = spec.get("secretRef")
                if isinstance(sref, dict) and sref.get("name"):
                    flux_notif_refs.add(str(sref["name"]).strip())

            for s in _walk_strings(doc):
                for match in REMOTE_SECRET_RE.findall(s):
                    alloy_remote_secrets.add(match)

            # Scope reloader auto and operator auto-restart strictly to the
            # structured Secret references inside this same workload/HelmRelease doc.
            if kind in ("Deployment", "StatefulSet", "DaemonSet", "Rollout", "HelmRelease"):
                doc_refs = _extract_secret_refs(spec.get("values") if kind == "HelmRelease" else spec)
                has_reloader_auto = False
                has_op_auto_restart = False
                for anns in _walk_annotations(doc):
                    for key in RELOADER_AUTO_KEYS:
                        if key in anns and _is_truthy(anns[key]):
                            has_reloader_auto = True
                    if RELOADER_TARGET_KEY in anns and anns[RELOADER_TARGET_KEY]:
                        for target in str(anns[RELOADER_TARGET_KEY]).split(","):
                            target = target.strip()
                            if target:
                                reloader_targets.add(target)
                    if OP_AUTO_RESTART_KEY in anns and _is_truthy(anns[OP_AUTO_RESTART_KEY]):
                        has_op_auto_restart = True
                if has_reloader_auto:
                    reloader_auto_refs.update(doc_refs)
                if has_op_auto_restart:
                    op_auto_restart_refs.update(doc_refs)

    return {
        "values_from": values_from,
        "flux_notif_refs": flux_notif_refs,
        "alloy_remote_secrets": alloy_remote_secrets,
        "reloader_targets": reloader_targets,
        "reloader_auto_refs": reloader_auto_refs,
        "op_auto_restart_refs": op_auto_restart_refs,
        "parse_errors": parse_errors,
    }


def check_coverage(
    clusters_root: Path,
    clusters: list[str],
    allowlist_path: Path,
    reloader_clusters: frozenset[str] | set[str] = RELOADER_CLUSTERS,
) -> tuple[list[dict[str, str]], list[str]]:
    allowlist, errors = _load_allowlist(allowlist_path)
    if errors:
        return [], errors

    discovered_items, disc_errors = _discover_items(clusters_root, clusters)
    errors.extend(disc_errors)

    selected_clusters = set(clusters)
    app_cache: dict[tuple[str, str], dict[str, Any]] = {}
    results: list[dict[str, str]] = []
    discovered_ids: set[tuple[str, str, str]] = set()

    for item in discovered_items:
        cluster = item["cluster"]
        app = item["app"]
        resource_name = item["name"]
        item_id = (cluster, app, resource_name)
        discovered_ids.add(item_id)
        app_id = (cluster, app)
        if app_id not in app_cache:
            signals = _analyze_app_manifests(clusters_root / cluster / "apps" / app)
            app_cache[app_id] = signals
            errors.extend(signals["parse_errors"])
        signals = app_cache[app_id]

        has_reloader = cluster in reloader_clusters
        mechanism = ""
        detail = ""
        if has_reloader and resource_name in signals["reloader_targets"]:
            mechanism = "reloader"
            detail = f"targeted {RELOADER_TARGET_KEY}"
        elif has_reloader and resource_name in signals["reloader_auto_refs"]:
            mechanism = "reloader"
            detail = "reloader auto annotation + structured Secret ref"
        elif resource_name in signals["op_auto_restart_refs"]:
            mechanism = "operator-auto-restart"
            detail = OP_AUTO_RESTART_KEY
        elif resource_name in signals["values_from"]:
            mechanism = "values-from"
            detail = "HelmRelease.spec.valuesFrom (verify chart hashes/reloads rendered values)"
        elif resource_name in signals["alloy_remote_secrets"]:
            mechanism = "alloy-remote-secret"
            detail = "Alloy remote.kubernetes.secret"
        elif resource_name in signals["flux_notif_refs"]:
            mechanism = "flux-notification-controller"
            detail = "Flux Provider/Receiver secretRef"

        if mechanism:
            if item_id in allowlist:
                errors.append(
                    f"stale allowlist entry: {cluster}/{app}/{resource_name} is now covered by "
                    f"{mechanism}; remove allowlist entry"
                )
        elif item_id in allowlist:
            mechanism = f"allowlist:{allowlist[item_id]['category']}"
            detail = allowlist[item_id]["reason"]
        else:
            errors.append(
                f"{cluster}/{app}/{resource_name} ({item['kind']} in {item['source']}): "
                "no restart/reload path found and no allowlist exception"
            )
            mechanism = "UNCOVERED"

        results.append(
            {
                "cluster": cluster,
                "app": app,
                "name": resource_name,
                "kind": item["kind"],
                "mechanism": mechanism,
                "detail": detail,
            }
        )

    # Validate staleness only for clusters included in this run.
    for al_id in sorted(allowlist):
        c, a, n = al_id
        if c not in selected_clusters:
            continue
        if al_id not in discovered_ids:
            errors.append(
                f"stale allowlist entry: {c}/{a}/{n} matches no OnePasswordItem or Connect Secret"
            )

    return results, errors


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Check restart/reload coverage for 1Password-synced Secrets."
    )
    parser.add_argument(
        "--clusters-root",
        default=os.environ.get("OP_RESTART_CLUSTERS_ROOT", "clusters"),
        help="Root directory containing cluster folders (default: clusters)",
    )
    parser.add_argument(
        "--clusters",
        default=os.environ.get("OP_RESTART_CLUSTERS", ",".join(DEFAULT_CLUSTERS)),
        help="Comma-separated list of clusters to scan",
    )
    parser.add_argument(
        "--allowlist",
        default=os.environ.get(
            "OP_RESTART_ALLOWLIST",
            ".github/scripts/onepassword-restart-allowlist.yaml",
        ),
        help="Path to the YAML allowlist of documented exceptions",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    clusters_root = Path(args.clusters_root)
    clusters = [c.strip() for c in args.clusters.split(",") if c.strip()]
    allowlist_path = Path(args.allowlist)

    results, errors = check_coverage(clusters_root, clusters, allowlist_path)

    counts: dict[str, int] = {}
    followup_count = 0
    for row in results:
        mech = row["mechanism"]
        counts[mech] = counts.get(mech, 0) + 1
        if mech == "allowlist:needs-followup":
            followup_count += 1

    if errors:
        print("1Password restart coverage check FAILED:\n")
        for err in errors:
            print(f"  - {err}")
        print(f"\n{len(errors)} problem(s) found across {len(results)} Secret(s).")
        return 1

    covered_count = len(results) - followup_count
    summary = ", ".join(f"{k}={v}" for k, v in sorted(counts.items()))
    print(
        f"OK: {covered_count} covered, {followup_count} unresolved needs-followup "
        f"({len(results)} total) across {len(clusters)} cluster(s) ({summary})."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
