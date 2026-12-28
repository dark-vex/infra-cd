#!/usr/bin/env python3
"""Fail-closed CLI gates and helpers for the SOPS re-key runbooks (CODE-139, CODE-166).

Stdlib-only replacement for inline `python3 -c` and heredoc blocks in:
- docs/sops-rekey-runbook.md
- docs/sops-rekey-ansible-runbook.md
- docs/sops-rekey-clusters-runbook.md
- docs/sops-rekey-terraform-runbook.md

Prints only public recipients, field/entry names, status lines, and short digests —
never private identity lines, credential values, webhook URLs, or condition messages.

Exit 0: check passed / edit applied. Exit 1: gate refused or mismatch. Exit 2: bad usage.
"""
import argparse
import base64
import collections
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

RECIPIENT_RE = re.compile(r"age1[a-z0-9]{58}")
SHA40_RE = re.compile(r"[0-9a-f]{40}")
DIGEST16_RE = re.compile(r"[0-9a-f]{16}")
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
FLUX_REV_RE = re.compile(r"^(?:refs/heads/)?main@sha1:([0-9a-f]{40})$")
STEM_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
FIELD_RE = re.compile(r"^[A-Za-z0-9._-]+$")
SOPS_FILE_RE = re.compile(r"\.sops\.(yaml|yml|json)$")
IDENTITY_PREFIX = "".join(["AGE-SECRET", "-KEY-"])
PQ_IDENTITY_PREFIX = "".join(["AGE-SECRET", "-KEY-PQ-"])
PR_FILES_LIMIT = 100

CONNECT_TARGETS = (
    ("k3s-rabbit", "clusters/k3s-rabbit/apps/1password/secrets/op-credentials.sops.yaml", "1password-credentials.json"),
    ("k8s-vms-daniele", "clusters/k8s-vms-daniele/apps/1password/secrets/1password-connect-credentials.sops.yaml", "credentials"),
    ("kubenuc", "clusters/kubenuc/apps/1password/secrets/1password-connect-credentials.sops.yaml", "credentials"),
)
CONNECT_ORDER = tuple(name for name, _, _ in CONNECT_TARGETS)


def stop(msg, code=1):
    print(f"STOP: {msg}", file=sys.stderr)
    sys.exit(code)


def atomic_write(path, content, mode):
    parent = os.path.dirname(os.path.abspath(path)) or "."
    base = os.path.basename(path)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=parent, prefix=f".{base}-", delete=False
        ) as fh:
            tmp_path = fh.name
            fh.write(content)
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.remove(tmp_path)


def run_cmd(cmd, label, input_text=None, env=None):
    try:
        proc = subprocess.run(
            cmd,
            input=input_text,
            capture_output=True,
            text=True,
            env=env,
            check=True,
        )
        return proc.stdout
    except FileNotFoundError:
        stop(f"{label} failed: executable not found ({cmd[0]})")
    except subprocess.CalledProcessError as exc:
        stop(f"{label} failed (exit {exc.returncode})")


def run_json(cmd, label):
    raw = run_cmd(cmd, label)
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        stop(f"{label} returned invalid JSON: {exc.msg}")


def read_stdin_json(label):
    raw = sys.stdin.read()
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        stop(f"{label}: invalid JSON on stdin ({exc.msg})")


def derive_recipient_from_file(path):
    if not os.path.isfile(path):
        stop(f"identity file not found: {path}")
    with open(path, encoding="utf-8") as fh:
        lines = [line.strip() for line in fh if line.startswith(IDENTITY_PREFIX)]
    if any(line.startswith(PQ_IDENTITY_PREFIX) for line in lines):
        stop(f"{path} uses a post-quantum age identity; regenerate with 'age-keygen -pq=false'")
    if len(lines) != 1:
        stop(f"{path} must contain exactly 1 identity line, found {len(lines)}")
    recipient = run_cmd(["age-keygen", "-y", path], "age-keygen").strip()
    if not RECIPIENT_RE.fullmatch(recipient):
        stop(f"{path} did not yield a valid classic age public recipient (use 'age-keygen -pq=false')")
    return recipient


def derive_recipient_from_line(line):
    if line.startswith(PQ_IDENTITY_PREFIX):
        stop("stdin identity uses a post-quantum age identity; regenerate with 'age-keygen -pq=false'")
    recipient = run_cmd(["age-keygen", "-y"], "age-keygen", input_text=line + "\n").strip()
    if not RECIPIENT_RE.fullmatch(recipient):
        stop("stdin identity line did not yield a valid classic age public recipient (use 'age-keygen -pq=false')")
    return recipient


def _extract_recipients_from_obj(doc, path_label):
    if not isinstance(doc, dict):
        stop(f"{path_label}: expected top-level mapping")
    sops_block = doc.get("sops")
    age_list = sops_block.get("age") if isinstance(sops_block, dict) else None
    if not isinstance(age_list, list) or not age_list:
        stop(f"{path_label}: missing sops.age recipient list")
    recipients = []
    for entry in age_list:
        if not isinstance(entry, dict) or not isinstance(entry.get("recipient"), str):
            stop(f"{path_label}: malformed sops.age entry")
        val = entry["recipient"].strip()
        if not RECIPIENT_RE.fullmatch(val):
            stop(f"{path_label}: invalid age recipient format")
        recipients.append(val)
    return recipients


def parse_sops_recipients(raw_text, path_label):
    """Extract sops.age[].recipient entries fail-closed (JSON, PyYAML if installed, or strict canonical YAML)."""
    stripped = raw_text.lstrip()
    if stripped.startswith("{"):
        try:
            doc = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            stop(f"{path_label}: invalid JSON ({exc.msg})")
        return _extract_recipients_from_obj(doc, path_label)

    try:
        import yaml  # type: ignore[import-untyped]
    except ImportError:
        yaml = None

    if yaml is not None:
        try:
            doc = yaml.safe_load(raw_text)
        except yaml.YAMLError:
            stop(f"{path_label}: invalid YAML")
        return _extract_recipients_from_obj(doc, path_label)

    # Strict canonical-only fallback when PyYAML is unavailable: reject flow style, tabs,
    # duplicate sops/age blocks, and any unrecognized line inside sops.age.
    lines = raw_text.splitlines()
    sops_indices = [idx for idx, line in enumerate(lines) if re.match(r"^sops:\s*(?:#.*)?$", line)]
    if len(sops_indices) != 1:
        stop(f"{path_label}: expected exactly one top-level sops block")

    sops_body = []
    for line in lines[sops_indices[0] + 1:]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if "\t" in line:
            stop(f"{path_label}: unsupported tab indentation inside sops block")
        if len(line) - len(line.lstrip(" ")) == 0:
            break
        sops_body.append(line)

    age_indices = [idx for idx, line in enumerate(sops_body) if re.match(r"^\s+age:\s*(?:#.*)?$", line)]
    if len(age_indices) != 1:
        stop(f"{path_label}: expected exactly one sops.age block")

    age_idx = age_indices[0]
    age_indent = len(sops_body[age_idx]) - len(sops_body[age_idx].lstrip(" "))
    if age_indent not in (2, 4):
        stop(f"{path_label}: unexpected indentation for sops.age block")

    recipients = []
    in_enc_block = False
    enc_indent = 0
    for line in sops_body[age_idx + 1:]:
        indent = len(line) - len(line.lstrip(" "))
        if indent <= age_indent:
            break
        if in_enc_block:
            if indent > enc_indent:
                continue
            in_enc_block = False
        if any(ch in line for ch in ("{", "}", "[", "]")):
            stop(f"{path_label}: unsupported flow-style YAML inside sops.age")
        enc_block_match = re.match(r"^(\s*(?:-\s+)?)enc:\s*\|\s*$", line)
        if enc_block_match:
            in_enc_block = True
            enc_indent = len(enc_block_match.group(1))
            continue
        if re.match(r"^\s+(?:-\s+)?enc:\s*[^\s]+\s*$", line):
            continue
        match = re.match(r"^\s+(?:-\s+)?recipient:\s*['\"]?([^'\"\s#]+)['\"]?\s*(?:#.*)?$", line)
        if match:
            val = match.group(1)
            if not RECIPIENT_RE.fullmatch(val):
                stop(f"{path_label}: invalid age recipient format")
            recipients.append(val)
            continue
        stop(f"{path_label}: unsupported line inside sops.age (install PyYAML for non-canonical YAML)")
    if not recipients:
        stop(f"{path_label}: no recipients found under sops.age")
    return recipients


def cmd_op_attachments(_args):
    doc = read_stdin_json("op-attachments")
    if not isinstance(doc, dict):
        stop("op-attachments: expected JSON object on stdin")
    entries = doc.get("files", [])
    if not isinstance(entries, list):
        stop("op-attachments: expected 'files' to be a JSON array")
    for entry in entries:
        if not isinstance(entry, dict):
            stop("op-attachments: expected each file entry to be an object")
        name = entry.get("name")
        if isinstance(name, str):
            print(name)
    return 0


def cmd_op_updated_at(_args):
    doc = read_stdin_json("op-updated-at")
    if not isinstance(doc, dict):
        stop("op-updated-at: expected JSON object on stdin")
    timestamp = doc.get("updated_at")
    if not isinstance(timestamp, str) or not timestamp.strip():
        stop("op-updated-at: missing or empty updated_at field")
    print(f"item updated_at: {timestamp}")
    return 0


def cmd_k8s_entry_names(_args):
    doc = read_stdin_json("k8s-entry-names")
    if not isinstance(doc, dict):
        stop("k8s-entry-names: expected JSON object on stdin")
    meta = doc.get("metadata")
    if not isinstance(meta, dict):
        stop("k8s-entry-names: missing metadata object")
    data_map = doc.get("data") or {}
    label_map = meta.get("labels") or {}
    annot_map = meta.get("annotations") or {}
    if not (isinstance(data_map, dict) and isinstance(label_map, dict) and isinstance(annot_map, dict)):
        stop("k8s-entry-names: expected data, labels, and annotations to be objects")
    print("data:", sorted(data_map))
    print("labels:", sorted(label_map))
    print("annotations:", sorted(annot_map))
    return 0


def cmd_verify_age_stdin(args):
    expected_paths = args.expected_files
    if not expected_paths:
        stop("verify-age-stdin requires at least one expected identity file", code=2)
    want = sorted(derive_recipient_from_file(path) for path in expected_paths)
    raw_lines = [line.strip() for line in sys.stdin if line.startswith(IDENTITY_PREFIX)]
    if len(raw_lines) != len(want):
        stop(f"mismatch: expected {len(want)} matching entries, got {len(raw_lines)}")
    got = sorted(derive_recipient_from_line(line) for line in raw_lines)
    if got != want:
        stop(f"mismatch: expected {len(want)} matching entries, recipients differ")
    if len(set(got)) != len(got):
        stop("mismatch: duplicate recipient entries detected")
    noun = "entry" if len(want) == 1 else "entries"
    print(f"sops-age verified: {len(want)} {noun} matching expected")
    return 0


def cmd_rules_replace(args):
    for label, val in (("--old", args.old), ("--new", args.new)):
        if not RECIPIENT_RE.fullmatch(val):
            stop(f"{label} is not a valid age public recipient", code=2)
    if args.old == args.new:
        stop("--old and --new must differ", code=2)
    if args.count < 1:
        stop("--count must be >= 1", code=2)
    if not os.path.isfile(args.file):
        stop(f"rules file not found: {args.file}", code=2)
    mode = os.stat(args.file).st_mode & 0o7777
    with open(args.file, encoding="utf-8", newline="") as fh:
        content = fh.read()

    if args.mode == "add":
        if args.new in content:
            stop(f"new recipient is already present in {args.file}: this step was already done")
        found = content.count(args.old)
        if found != args.count:
            stop(f"expected {args.count} occurrence(s) of old recipient in {args.file}, found {found}")
        target = f"age: {args.old}"
        if content.count(target) != args.count:
            stop(f"expected {args.count} inline 'age: <old>' rule(s) in {args.file}")
        updated = content.replace(target, f"age: {args.old},{args.new}")
    else:
        target = f"age: {args.old},{args.new}"
        found = content.count(target)
        if found != args.count:
            stop(f"expected {args.count} 'age: <old>,<new>' rule(s) in {args.file}, found {found}")
        updated = content.replace(target, f"age: {args.new}")
        if args.old in updated:
            stop(f"old recipient still remains in {args.file} after replacement")

    atomic_write(args.file, updated, mode)
    print(f"OK: {args.mode} updated {args.count} rule(s) in {args.file}")
    return 0


def cmd_retire(args):
    if not args.stems:
        stop("retire requires at least one stem", code=2)
    for stem in args.stems:
        if not STEM_RE.fullmatch(stem):
            stop(f"invalid stem name: {stem!r}", code=2)
    if not os.path.isfile(args.rules_file):
        stop(f"rules file not found: {args.rules_file}")
    if not os.path.isfile(args.retired_file):
        stop(f"retired file not found: {args.retired_file}")

    if not args.skip_guard and not os.path.isfile(args.guard_script):
        stop(f"guard script not found: {args.guard_script}")

    with open(args.rules_file, encoding="utf-8") as fh:
        rules_text = fh.read()
    with open(args.retired_file, encoding="utf-8") as fh:
        retired_text = fh.read()
    retired_mode = os.stat(args.retired_file).st_mode & 0o7777

    ls_out = run_cmd(["git", "ls-files", "-s", "-z"], "git ls-files")
    tracked = []
    for rec in ls_out.split("\0"):
        if not rec:
            continue
        meta, _, path = rec.partition("\t")
        if meta.split()[0] in ("100644", "100755") and SOPS_FILE_RE.search(path) and path != args.rules_file:
            tracked.append(path)

    today = datetime.date.today().isoformat()
    seen = set()
    new_lines = []
    for stem in args.stems:
        pub = derive_recipient_from_file(os.path.join(args.dir, f"{stem}-old.txt"))
        if pub in seen:
            stop(f"{stem}: duplicate recipient across provided stems")
        if pub in rules_text:
            stop(f"{stem}: old recipient is still in {args.rules_file}; phase B is not done")
        if pub in retired_text:
            stop(f"{stem}: already retired")
        still_in = []
        for path in tracked:
            with open(path, encoding="utf-8") as fh:
                if pub in fh.read():
                    still_in.append(path)
        if still_in:
            stop(f"{stem}: old recipient still appears in SOPS file(s): {', '.join(still_in)}")
        label = f"{args.label_prefix} {stem}" if args.label_prefix else stem
        new_lines.append(f"{pub}  # {label}, retired {today}\n")
        seen.add(pub)

    prefix = "\n" if retired_text and not retired_text.endswith("\n") else ""
    atomic_write(args.retired_file, retired_text + prefix + "".join(new_lines), retired_mode)

    if not args.skip_guard:
        try:
            guard = subprocess.run(
                [sys.executable, args.guard_script, "--base-ref", args.base_ref],
                capture_output=True,
                text=True,
            )
        except OSError as exc:
            atomic_write(args.retired_file, retired_text, retired_mode)
            stop(f"post-write guardrail failed to execute ({exc.strerror}); restored {args.retired_file}")
        if guard.returncode != 0:
            atomic_write(args.retired_file, retired_text, retired_mode)
            stop(f"post-write guardrail failed (exit {guard.returncode}); restored {args.retired_file}")
        print("guardrail: passed")

    print(f"retired {len(new_lines)} recipient(s)")
    return 0


def _check_gen(label, obj, hint):
    gen = obj.get("metadata", {}).get("generation")
    obs = obj.get("status", {}).get("observedGeneration")
    if isinstance(gen, bool) or not isinstance(gen, int) or gen < 1 or obs != gen:
        stop(f"{label} observedGeneration ({obs}) != metadata.generation ({gen}){hint}")


def _check_conds(label, status_obj, hint):
    conds = {item.get("type"): item for item in status_obj.get("conditions", []) if isinstance(item, dict)}
    ready = conds.get("Ready", {})
    if ready.get("status") != "True":
        stop(f"{label} is not Ready (status={ready.get('status')}, reason={ready.get('reason')}){hint}")
    if conds.get("Reconciling", {}).get("status") == "True":
        stop(f"{label} has an in-flight reconciliation{hint}")
    return ready


def _parse_flux_rev(label, raw_rev):
    match = FLUX_REV_RE.fullmatch(raw_rev or "")
    if not match:
        stop(f"{label} has invalid/unexpected revision: {raw_rev!r}")
    return match.group(1)


def cmd_flux_freshness(args):
    if not SHA40_RE.fullmatch(args.head_sha):
        stop(f"invalid head SHA: {args.head_sha!r}", code=2)
    hint = (
        f' (if STOP right after a merge, run: flux --context "{args.context}" '
        f"reconcile ks apps --with-source -n flux-system and re-run)"
    )

    git_obj = run_json(
        ["kubectl", "--context", args.context, "-n", "flux-system", "get", "gitrepository", "flux-system", "-o", "json"],
        "kubectl get gitrepository/flux-system",
    )
    if git_obj.get("spec", {}).get("suspend"):
        stop("GitRepository/flux-system is suspended")
    _check_gen("GitRepository/flux-system", git_obj, hint)
    git_st = git_obj.get("status", {})
    git_ready = _check_conds("GitRepository/flux-system", git_st, hint)
    git_raw_rev = git_st.get("artifact", {}).get("revision", "")
    git_sha = _parse_flux_rev("GitRepository/flux-system", git_raw_rev)

    try:
        known = subprocess.run(["git", "cat-file", "-e", f"{git_sha}^{{commit}}"], capture_output=True).returncode == 0
        fresh = known and subprocess.run(
            ["git", "merge-base", "--is-ancestor", args.head_sha, git_sha], capture_output=True
        ).returncode == 0
    except OSError as exc:
        stop(f"git check failed ({exc.strerror})")
    if not known:
        stop(f"GitRepository/flux-system revision {git_sha} is not in local git history")
    if not fresh:
        stop(f"GitRepository/flux-system is STALE — at {git_sha}, behind FETCH_HEAD ({args.head_sha}){hint}")
    print(
        f"OK: GitRepository/flux-system Ready=True gen={git_obj['metadata']['generation']} "
        f"at {git_sha} (since {git_ready.get('lastTransitionTime')})"
    )

    ks_list = run_json(
        ["kubectl", "--context", args.context, "-n", "flux-system", "get", "kustomizations", "-o", "json"],
        "kubectl get kustomizations",
    )
    items = [
        item for item in ks_list.get("items", [])
        if isinstance(item, dict)
        and item.get("spec", {}).get("sourceRef", {}).get("kind") == "GitRepository"
        and item.get("spec", {}).get("sourceRef", {}).get("name") == "flux-system"
        and item.get("spec", {}).get("sourceRef", {}).get("namespace") in (None, "", "flux-system")
    ]
    if not items:
        stop("no Kustomization in flux-system references GitRepository/flux-system")

    root = next((item for item in items if item.get("metadata", {}).get("name") == "flux-system"), None)
    if root is None:
        stop("root Kustomization/flux-system not found in context (cannot verify target cluster)")
    root_path = root.get("spec", {}).get("path", "").rstrip("/")
    expected_paths = {f"./clusters/{args.cluster}", f"clusters/{args.cluster}"}
    if root_path not in expected_paths:
        stop(
            f"context {args.context} root Kustomization/flux-system path {root_path!r} "
            f"does not match expected cluster {args.cluster!r}"
        )

    for obj in sorted(items, key=lambda x: x.get("metadata", {}).get("name", "")):
        name = obj.get("metadata", {}).get("name", "<unknown>")
        label = f"Kustomization/{name}"
        if obj.get("spec", {}).get("suspend"):
            stop(f"{label} is suspended")
        _check_gen(label, obj, hint)
        st = obj.get("status", {})
        ready = _check_conds(label, st, hint)
        applied = st.get("lastAppliedRevision", "")
        attempted = st.get("lastAttemptedRevision", "")
        if not applied or applied != attempted:
            stop(f"{label} applied ({applied}) != attempted ({attempted}){hint}")
        ks_sha = _parse_flux_rev(label, applied)
        if applied != git_raw_rev:
            stop(f"{label} revision {ks_sha} != GitRepository/flux-system revision {git_sha}{hint}")
        print(
            f"OK: {label} Ready=True gen={obj['metadata']['generation']} "
            f"at {ks_sha} (since {ready.get('lastTransitionTime')})"
        )
    return 0


def _compute_topology(digests):
    by_digest = collections.defaultdict(list)
    for name in CONNECT_ORDER:
        by_digest[digests[name]].append(name)
    groups_str = ";".join(",".join(group) for group in by_digest.values())
    if len(by_digest) == len(CONNECT_ORDER):
        topo_mode = "DISTINCT"
    elif len(by_digest) == 1:
        topo_mode = "ALL_SHARED"
    else:
        topo_mode = "PARTIAL_SHARED"
    return topo_mode, groups_str


def cmd_connect_topology(args):
    work_dir = args.dir
    missing = [
        name for name, _, _ in CONNECT_TARGETS
        if not os.path.isfile(os.path.join(work_dir, f"{name}-old.txt"))
    ]
    if missing:
        stop(f"fetch all three old identity files before deciding server topology (missing: {', '.join(missing)})")

    digests = {}
    for name, rel_path, field_name in CONNECT_TARGETS:
        id_file = os.path.join(work_dir, f"{name}-old.txt")
        derive_recipient_from_file(id_file)
        temp_home = tempfile.mkdtemp()
        try:
            clean_env = {env_name: env_val for env_name, env_val in os.environ.items() if not env_name.startswith("SOPS_")}
            clean_env.update(HOME=temp_home, XDG_CONFIG_HOME=temp_home, SOPS_AGE_KEY_FILE=id_file)
            extracted = run_cmd(
                ["sops", "-d", "--extract", f'["stringData"]["{field_name}"]', rel_path],
                f"sops decrypt for {name}",
                env=clean_env,
            )
        finally:
            shutil.rmtree(temp_home, ignore_errors=True)
        digests[name] = hashlib.sha256(extracted.strip().encode("utf-8")).hexdigest()[:16]

    topo_mode, groups_str = _compute_topology(digests)
    lines = [
        f"date={datetime.date.today().isoformat()}",
        f"mode={topo_mode}",
        f"groups={groups_str}",
    ]
    for name, digest in digests.items():
        lines.append(f"{name}={digest}")
    body = "\n".join(lines) + "\n"
    dest = os.path.join(work_dir, "connect-server-topology.txt")
    atomic_write(dest, body, 0o600)
    print(body, end="")
    print(f"recorded: {dest} (paste the lines above on CODE-136)")
    return 0


def cmd_connect_delete_gate(args):
    cluster = args.cluster
    if cluster not in CONNECT_ORDER:
        stop(f"{cluster} is not a Connect cluster")
    topo_path = os.path.join(args.dir, "connect-server-topology.txt")
    if not os.path.isfile(topo_path):
        stop(f"{topo_path} missing — run connect-topology with all three old cluster files before revoking any server")
    expected_fields = {"date", "mode", "groups", *CONNECT_ORDER}
    entries = {}
    with open(topo_path, encoding="utf-8") as fh:
        for raw_line in fh.read().splitlines():
            if not raw_line.strip():
                continue
            if "=" not in raw_line:
                stop(f"{topo_path} contains malformed line")
            field, val = raw_line.split("=", 1)
            if field not in expected_fields:
                stop(f"{topo_path} contains unexpected field: {field}")
            if field in entries:
                stop(f"{topo_path} contains duplicate field: {field}")
            entries[field] = val
    for req in ("date", "mode", "groups", *CONNECT_ORDER):
        if not entries.get(req):
            stop(f"{topo_path} is incomplete (missing {req}) — re-run connect-topology")
    if not DATE_RE.fullmatch(entries["date"]):
        stop(f"{topo_path} has invalid date format — re-run connect-topology")
    try:
        datetime.date.fromisoformat(entries["date"])
    except ValueError:
        stop(f"{topo_path} has invalid calendar date — re-run connect-topology")
    digests = {}
    for name in CONNECT_ORDER:
        val = entries[name]
        if not DIGEST16_RE.fullmatch(val):
            stop(f"{topo_path} has invalid digest format for {name} — re-run connect-topology")
        digests[name] = val
    expected_mode, expected_groups = _compute_topology(digests)
    if entries["mode"] != expected_mode or entries["groups"] != expected_groups:
        stop(f"{topo_path} mode/groups contradict per-cluster digests — re-run connect-topology")
    digest = digests[cluster]
    peers = [name for name in CONNECT_ORDER if digests[name] == digest]
    if len(peers) == 1:
        print(f"GATE ALLOWED: {cluster} has a distinct old Connect server (hash {digest}) — safe to delete its old server and entries.")
        return 0
    if cluster != peers[-1]:
        remaining = ", ".join(peers[peers.index(cluster) + 1:])
        print(
            f"GATE FORBIDDEN: {cluster} shares old Connect server (hash {digest}, group {','.join(peers)}) "
            f"with {remaining} — revoke ONLY {cluster}'s old operator credential now; "
            f"delete that old server only after {peers[-1]}.",
            file=sys.stderr,
        )
        return 1
    print(
        f"GATE ALLOWED: {cluster} is the last cluster of shared old Connect server group "
        f"{','.join(peers)} (hash {digest}) — safe to delete that shared old server and its remaining old entries."
    )
    return 0


def cmd_finalize_gate(args):
    if not SHA40_RE.fullmatch(args.merge_sha):
        stop(f"invalid merge SHA: {args.merge_sha!r}", code=2)
    if args.limit < 1:
        stop("--limit must be >= 1", code=2)
    rows = run_cmd(["bash", "scripts/sops-rekey-cluster.sh", "show", args.cluster], "sops-rekey-cluster.sh show").splitlines()
    cluster_files = {line.split("\t")[2] for line in rows if line and len(line.split("\t")) >= 3}
    if not cluster_files:
        stop(f"no SOPS files reported for cluster {args.cluster}")
    watched = cluster_files | {".sops.yaml"}

    prs = run_json(
        [
            "gh", "pr", "list",
            "--state", "open",
            "--repo", args.repo,
            "--limit", str(args.limit),
            "--json", "number,headRefName,files",
        ],
        "gh pr list",
    )
    if not isinstance(prs, list):
        stop("gh pr list returned unexpected JSON shape")
    if len(prs) >= args.limit:
        stop(f"gh pr list returned {len(prs)} open PRs (hit limit {args.limit}); list may be truncated — paginate or raise --limit")
    conflicts = []
    for pr in prs:
        if not isinstance(pr, dict) or not isinstance(pr.get("number"), int) or not isinstance(pr.get("headRefName"), str):
            stop("gh pr list returned malformed PR entry")
        pr_files = pr.get("files")
        if not isinstance(pr_files, list):
            stop(f"gh pr list returned missing/malformed files list for PR #{pr['number']}")
        if len(pr_files) >= PR_FILES_LIMIT:
            stop(f"PR #{pr['number']} reports {len(pr_files)} files (hit GitHub CLI limit {PR_FILES_LIMIT}); inspect manually")
        paths = set()
        for item in pr_files:
            if not isinstance(item, dict) or not isinstance(item.get("path"), str) or not item["path"]:
                stop(f"PR #{pr['number']} returned malformed file entry")
            paths.add(item["path"])
        hit = sorted(paths & watched)
        if hit:
            conflicts.append(f"#{pr['number']} ({pr['headRefName']}): {', '.join(hit)}")
    if conflicts:
        stop("conflicting open PR(s) touch this cluster's SOPS files:\n  " + "\n  ".join(conflicts))
    print("OK: no conflicting open PRs")

    expected_pub = derive_recipient_from_file(args.identity_file)
    for rel_path in sorted(cluster_files):
        raw_doc = run_cmd(["git", "show", f"origin/main:{rel_path}"], f"git show origin/main:{rel_path}")
        recipients = parse_sops_recipients(raw_doc, f"origin/main:{rel_path}")
        if recipients != [expected_pub]:
            stop(f"origin/main:{rel_path} does not have exactly the new recipient as sole entry")
    print(f"OK: local new identity matches every file of {args.cluster} on origin/main")

    root = run_json(
        ["kubectl", "--context", args.context, "-n", "flux-system", "get", "kustomization", "flux-system", "-o", "json"],
        "kubectl get kustomization/flux-system",
    )
    if not isinstance(root, dict):
        stop("kubectl get kustomization/flux-system returned unexpected JSON")
    if root.get("spec", {}).get("suspend"):
        stop("Kustomization/flux-system is suspended")
    _check_gen("Kustomization/flux-system", root, "")
    _check_conds("Kustomization/flux-system", root.get("status", {}), "")
    root_path = root.get("spec", {}).get("path", "").rstrip("/")
    expected_paths = {f"./clusters/{args.cluster}", f"clusters/{args.cluster}"}
    if root_path not in expected_paths:
        stop(
            f"context {args.context} root Kustomization/flux-system path {root_path!r} "
            f"does not match expected cluster {args.cluster!r}"
        )

    ks_names = ["cluster-vars"] if args.cluster == "oc-ampere" else ["cluster-vars", "1password-secrets"]
    for ks_name in ks_names:
        obj = run_json(
            ["kubectl", "--context", args.context, "-n", "flux-system", "get", "kustomization", ks_name, "-o", "json"],
            f"kubectl get kustomization/{ks_name}",
        )
        if obj.get("spec", {}).get("suspend"):
            stop(f"{ks_name} is suspended")
        _check_gen(ks_name, obj, "")
        st = obj.get("status", {})
        conds = {item.get("type"): item.get("status") for item in st.get("conditions", []) if isinstance(item, dict)}
        if conds.get("Ready") != "True":
            stop(f"{ks_name} is not Ready (Ready={conds.get('Ready')})")
        if conds.get("Reconciling") == "True":
            stop(f"{ks_name} has an in-flight reconciliation")
        applied = st.get("lastAppliedRevision", "")
        attempted = st.get("lastAttemptedRevision", "")
        if not applied or applied != attempted:
            stop(f"{ks_name} applied ({applied}) != attempted ({attempted})")
        rev_sha = _parse_flux_rev(ks_name, applied)
        try:
            anc = subprocess.run(
                ["git", "merge-base", "--is-ancestor", args.merge_sha, rev_sha],
                capture_output=True,
            ).returncode == 0
        except OSError as exc:
            stop(f"git merge-base failed ({exc.strerror})")
        if not anc:
            stop(f"{ks_name} is BEHIND phase B ({rev_sha})")
        print(f"OK: {ks_name} is Ready, idle, and at or after phase B")
    return 0


def cmd_compare_op_field(args):
    if not FIELD_RE.fullmatch(args.field):
        stop(f"invalid field name: {args.field!r}", code=2)
    escaped_field = args.field.replace(".", r"\.")
    op_val = run_cmd(["op", "read", args.op_ref], "op read").strip()
    enc_val = run_cmd(
        [
            "kubectl", "--context", args.context, "-n", args.namespace,
            "get", "secret", args.entry, "-o", f"jsonpath={{.data.{escaped_field}}}",
        ],
        "kubectl get secret",
    ).strip()
    if not enc_val:
        stop(f"{args.context} {args.namespace}/{args.entry}.{args.field} is empty or missing")
    try:
        cluster_val = base64.b64decode(enc_val).decode("utf-8").strip()
    except (ValueError, UnicodeDecodeError):
        stop(f"{args.context} {args.namespace}/{args.entry}.{args.field} could not be decoded")
    same = hashlib.sha256(op_val.encode("utf-8")).digest() == hashlib.sha256(cluster_val.encode("utf-8")).digest()
    status = "MATCH" if same else "MISMATCH"
    print(f"field digest: {status}")
    if not same:
        stop(f"{args.context} {args.namespace}/{args.entry} does not match 1Password yet")
    return 0


def cmd_split_workflow_ref(args):
    if args.count < 1:
        stop("--count must be >= 1", code=2)
    if args.old_name == args.new_name:
        stop("--old-name and --new-name must differ", code=2)
    if not os.path.isfile(args.file):
        stop(f"workflow file not found: {args.file}", code=2)
    mode = os.stat(args.file).st_mode & 0o7777
    with open(args.file, encoding="utf-8", newline="") as fh:
        content = fh.read()
    found = content.count(args.old_name)
    if found != args.count:
        stop(f"expected {args.count} occurrence(s) of {args.old_name} in {args.file}, found {found}")
    if args.new_name in content:
        stop(f"{args.new_name} already present in {args.file}")
    updated = content.replace(args.old_name, args.new_name)
    atomic_write(args.file, updated, mode)
    print(f"OK: updated {args.count} reference(s) in {args.file}")
    return 0


def build_parser():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="command", required=True)

    p = sub.add_parser("op-attachments", help="Print attachment names from `op item get --format json` on stdin")
    p.set_defaults(func=cmd_op_attachments)

    p = sub.add_parser("op-updated-at", help="Print updated_at from `op item get --format json` on stdin")
    p.set_defaults(func=cmd_op_updated_at)

    p = sub.add_parser("k8s-entry-names", help="Print sorted field names (never values) from Kubernetes Secret JSON on stdin")
    p.set_defaults(func=cmd_k8s_entry_names)

    p = sub.add_parser("verify-age-stdin", help="Verify piped age identity lines match expected files")
    p.add_argument("expected_files", nargs="+", help="Paths to expected single-identity files")
    p.set_defaults(func=cmd_verify_age_stdin)

    p = sub.add_parser("rules-replace", help="Update inline age rules in .sops.yaml with exact-count guard")
    p.add_argument("--mode", choices=("add", "remove"), required=True)
    p.add_argument("--old", required=True)
    p.add_argument("--new", required=True)
    p.add_argument("--count", type=int, required=True)
    p.add_argument("--file", default=".sops.yaml")
    p.set_defaults(func=cmd_rules_replace)

    p = sub.add_parser("retire", help="Atomically retire old public recipients with preflight and guardrail rollback")
    p.add_argument("--dir", required=True)
    p.add_argument("--stems", nargs="+", required=True)
    p.add_argument("--label-prefix", default="")
    p.add_argument("--retired-file", default=".sops-retired-recipients")
    p.add_argument("--rules-file", default=".sops.yaml")
    p.add_argument("--base-ref", default="origin/main")
    p.add_argument("--guard-script", default=".github/scripts/check-sops-recipients.py")
    p.add_argument("--skip-guard", action="store_true")
    p.set_defaults(func=cmd_retire)

    p = sub.add_parser("flux-freshness", help="Fail-closed Flux freshness preflight for a production cluster")
    p.add_argument("--context", required=True)
    p.add_argument("--cluster", required=True)
    p.add_argument("--head-sha", required=True)
    p.set_defaults(func=cmd_flux_freshness)

    p = sub.add_parser("connect-topology", help="Record non-sensitive SHA-256 topology of old Connect credentials")
    p.add_argument("--dir", required=True)
    p.set_defaults(func=cmd_connect_topology)

    p = sub.add_parser("connect-delete-gate", help="Gate old Connect server deletion against persisted topology")
    p.add_argument("--dir", required=True)
    p.add_argument("--cluster", required=True)
    p.set_defaults(func=cmd_connect_delete_gate)

    p = sub.add_parser("finalize-gate", help="Pre-switch gate before shrinking sops-age to new identity only")
    p.add_argument("--context", required=True)
    p.add_argument("--cluster", required=True)
    p.add_argument("--merge-sha", required=True)
    p.add_argument("--identity-file", required=True)
    p.add_argument("--repo", default="dark-vex/infra-cd")
    p.add_argument("--limit", type=int, default=100)
    p.set_defaults(func=cmd_finalize_gate)

    p = sub.add_parser("compare-op-field", help="Compare SHA-256 digest of `op read` vs Kubernetes Secret field")
    p.add_argument("--context", required=True)
    p.add_argument("--namespace", required=True)
    p.add_argument("--entry", required=True)
    p.add_argument("--field", required=True)
    p.add_argument("--op-ref", required=True)
    p.set_defaults(func=cmd_compare_op_field)

    p = sub.add_parser("split-workflow-ref", help="Replace a GitHub secret reference in a workflow with exact-count guard")
    p.add_argument("--file", required=True)
    p.add_argument("--old-name", required=True)
    p.add_argument("--new-name", required=True)
    p.add_argument("--count", type=int, default=2)
    p.set_defaults(func=cmd_split_workflow_ref)

    return ap


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
