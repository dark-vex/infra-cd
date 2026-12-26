#!/usr/bin/env python3
"""One phase of the re-key of one ANSIBLE area, fail-closed (docs/sops-rekey-ansible-runbook.md, CODE-139).

    K=<key directory> python3 scripts/sops-rekey-area.py a <area>     phase A: add the new recipients
    K=<key directory> python3 scripts/sops-rekey-area.py b <area>     phase B: remove the old ones, new data keys
    python3 scripts/sops-rekey-area.py list                           the areas and their key files

An area is ONE creation rule of .sops.yaml and every regular tracked file that rule is the FIRST match for
(the same mapping sops uses). Symlinks are never touched: re-key the file they point to. The key files are
$K/<stem>.txt with one AGE-SECRET-KEY each (see `list`). An area may also name "keep" key files: recipients
that stay in the rule and the files through both phases (the AWX ops key); they are never added or removed.

Like scripts/sops-rekey-phase.sh, and for the same reasons:
- it checks everything BEFORE it changes anything: a branch (not main, not detached) that contains the base
  (SOPS_REKEY_BASE, default origin/main); no change in the working tree other than .sops.yaml and this area's
  SOPS files (clean tree or dirt only in the selected area); the key files; the rule and every file in the
  expected recipient state; for phase B a base that already has phase A for every file;
- it acts per rule and per file, only where not already done, so an interrupted run resumes;
- phase B never certifies a data key it did not replace: a file that has lost its old recipients but differs
  from the base is rotated again (sops updatekeys keeps the data key and a changed mac proves nothing);
- it proves the result (guardrail, which key decrypts which file, new data keys, no private key in the diff or
  in an untracked file) and prints only file names and good/BAD.
Several recipients are always passed to sops as ONE comma-separated flag: sops 3.13.3 silently drops all but
the last of a repeated --add-age / --rm-age.

Exit 0: the phase is done and proven. Exit 1: refused or a check failed. Exit 2: bad usage.
Needs git, sops, age-keygen and python3 with PyYAML.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

import yaml

SOPS_NAME = re.compile(r"\.sops\.(yaml|yml|json)$")

# area -> the rule (path_regex exactly as written in .sops.yaml), the stems of the old and new key files.
# The stems are shared on purpose: the old owner key opens both areas, the new owner key is the recipient of both.
AREAS = {
    "ansible-conn": {
        "rule": r"ansible/.*\.sops\.(yaml|yml|json)$",
        "old": ["ansible-old"],
        "new": ["ansible-new"],
    },
    "ansible-zabbix": {
        "rule": r"ansible/(zabbix-agent/(group_vars/(all|sites_[A-Za-z0-9-]+|tags_[A-Za-z0-9-]+)|secrets/tls-psk)|zabbix-hosts/host_vars/zabbix_server)\.sops\.yaml$",
        "old": ["ansible-old", "awx-old"],
        "new": ["ansible-new", "awx-new"],
    },
    # The AWX ops rule (CODE-170): the owner key rotates like in the connection area, the dedicated
    # AWX ops key is a recipient that STAYS through both phases ("keep"): it is not rotated here.
    "ansible-ops": {
        "rule": r"ansible/(falco|graylog|haproxy|iredmail/iredapd|k3s-embedded-registry|netbird-peer|pve-host-netmon|pve-monitoring|seaweedfs|sogo|teleport-client|teleport-server|zabbix-proxy)/host_vars/[A-Za-z0-9-]+\.sops\.yaml$",
        "old": ["ansible-old"],
        "new": ["ansible-new"],
        "keep": ["awx-ops"],
    },
}


class Refused(Exception):
    pass


def die(msg):
    raise Refused(msg)


def run(*cmd, check=True, env=None, cwd=None):
    r = subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=cwd)
    if check and r.returncode != 0:
        raise Refused(f"{cmd[0]} failed: {r.stderr.strip() or r.stdout.strip()}")
    return r


def git(*args, check=True):
    return run("git", *args, check=check)


def pub_of(keyfile):
    return run("age-keygen", "-y", keyfile).stdout.strip()


def sops_as(keyfile, *args):
    """sops with exactly one key file, nothing from the environment or the machine's default key file."""
    home = tempfile.mkdtemp()
    try:
        env = {k: v for k, v in os.environ.items() if k not in ("SOPS_AGE_KEY", "SOPS_AGE_KEY_CMD", "SOPS_AGE_SSH_PRIVATE_KEY_FILE")}
        env.update(HOME=home, XDG_CONFIG_HOME=home, SOPS_AGE_KEY_FILE=keyfile)
        return run("sops", *args, env=env)
    finally:
        shutil.rmtree(home, ignore_errors=True)


def recipients_of(path):
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    try:
        doc = json.loads(text) if path.endswith(".json") else yaml.safe_load(text)
        return sorted(e["recipient"] for e in doc["sops"]["age"])
    except Exception:
        die(f"{path}: cannot read the sops recipients")


def changed_paths():
    """Every path that differs from HEAD (staged or unstaged) or is untracked; renames reported as delete and add."""
    out = set()
    for args in (
        ("diff", "--no-renames", "--name-only", "-z", "HEAD"),
        ("diff", "--cached", "--no-renames", "--name-only", "-z"),
        ("ls-files", "--others", "--exclude-standard", "-z"),
    ):
        out |= set(git(*args).stdout.split("\0"))
    out.discard("")
    return out


def snapshot():
    """path -> content hash of every changed path (a deleted path maps to None)."""
    snap = {}
    for p in changed_paths():
        snap[p] = run("git", "hash-object", "--", p).stdout.strip() if os.path.exists(p) else None
    return snap


def tracked():
    ents = {}
    for rec in git("ls-files", "-s", "-z").stdout.split("\0"):
        if rec:
            meta, _, p = rec.partition("\t")
            ents[p] = meta.split()[0]
    return ents


def area_files(area, ents, rule_regexes):
    """Regular tracked SOPS files whose FIRST matching rule is the area's rule."""
    mine = []
    for p, mode in sorted(ents.items()):
        if mode not in ("100644", "100755") or not SOPS_NAME.search(p) or p == ".sops.yaml":
            continue
        first = next((r for r in rule_regexes if re.search(r, p)), None)
        if first == AREAS[area]["rule"]:
            mine.append(p)
    return mine


def keyfiles(K, stems):
    out = []
    for s in stems:
        f = os.path.join(K, f"{s}.txt")
        if not os.path.isfile(f):
            die(f"key file not found: {f}")
        with open(f) as fh:
            if sum(1 for line in fh if line.startswith("AGE-SECRET-KEY-")) != 1:
                die(f"{f} must hold exactly one private key")
        out.append(f)
    return out


def main(argv):
    if argv == ["list"]:
        for name, a in AREAS.items():
            print(f"{name}: rule {a['rule']}")
            print(f"    old key files: {', '.join('$K/' + s + '.txt' for s in a['old'])}")
            print(f"    new key files: {', '.join('$K/' + s + '.txt' for s in a['new'])}")
            if a.get("keep"):
                print(f"    kept key files: {', '.join('$K/' + s + '.txt' for s in a['keep'])}")
        return 0
    if len(argv) != 2 or argv[0] not in ("a", "b") or argv[1] not in AREAS:
        print(__doc__.split("\n\n")[0], file=sys.stderr)
        return 2
    phase, area = argv
    K = os.environ.get("K")
    if not K or not os.path.isdir(K):
        print("sops-rekey-area: set K to the directory that holds the key files", file=sys.stderr)
        return 2
    K = os.path.abspath(K)
    here = os.path.dirname(os.path.abspath(__file__))
    os.chdir(git("-C", here, "rev-parse", "--show-toplevel").stdout.strip())
    rules_py = os.path.join(here, "sops-rekey-rules.py")
    verify = os.path.join(here, "sops-rekey-verify.sh")
    base = os.environ.get("SOPS_REKEY_BASE", "origin/main")
    spec = AREAS[area]

    # ---- repository preconditions
    branch = git("branch", "--show-current").stdout.strip()
    if not branch:
        die("detached HEAD: work on a branch")
    if branch == "main":
        die(f"you are on main: create a branch first (git switch -c chore/sops-rekey-{area}-phase-{phase})")
    if git("rev-parse", "--verify", "--quiet", f"{base}^{{commit}}", check=False).returncode != 0:
        die(f"base revision {base} is not available (git fetch it, or set SOPS_REKEY_BASE)")
    if git("merge-base", "--is-ancestor", base, "HEAD", check=False).returncode != 0:
        die(f"this branch does not contain {base}: start from an up to date main")
    ents = tracked()
    with open(".sops.yaml", encoding="utf-8") as fh:
        rule_regexes = [r["path_regex"] for r in yaml.safe_load(fh.read())["creation_rules"]]
    if spec["rule"] not in rule_regexes:
        die("the area's rule is not in .sops.yaml (the table of this script is out of date)")
    files = area_files(area, ents, rule_regexes)
    if not files:
        die("no file maps to this area's rule")
    allowed = set(files) | {".sops.yaml"}
    for path in sorted(changed_paths()):
        if path not in allowed:
            die(f"unexpected change in the working tree: {path} (only .sops.yaml and {area}'s SOPS files may change; commit or stash other edits first)")

    # ---- keys
    old_files = keyfiles(K, spec["old"])
    new_files = keyfiles(K, spec["new"])
    keep_files = keyfiles(K, spec.get("keep", []))
    old_pub = [pub_of(f) for f in old_files]
    new_pub = [pub_of(f) for f in new_files]
    keep_pub = [pub_of(f) for f in keep_files]
    if len(set(old_pub + new_pub + keep_pub)) != len(old_pub) + len(new_pub) + len(keep_pub):
        die("the old, the new and the kept key files are not all distinct keys")
    keep_set = set(keep_pub)
    old_set, new_set = set(old_pub), set(new_pub)
    # what the rule and the files list before phase A / after phase B: the kept keys are always there
    old_full, new_full = old_set | keep_set, new_set | keep_set

    # ---- the rule
    rule_keys = run(sys.executable, rules_py, "show", "--rule", spec["rule"]).stdout.strip().split(",")
    ok_rule = [old_full, old_full | new_set] if phase == "a" else [old_full | new_set, new_full]
    if set(rule_keys) not in ok_rule:
        die(f"the rule of {area} does not list exactly the expected recipients (it lists {len(rule_keys)}): "
            + ("old and new, or new when resuming" if phase == "b" else "old, or old and new when resuming"))

    # ---- the files
    states = {}
    for f in files:
        listed = recipients_of(f)
        if len(listed) != len(set(listed)):
            die(f"{f}: lists the same recipient more than once (a retried add-age does that): fix or reset the file first")
        have = set(listed)
        if have == old_full:
            states[f] = "old"
        elif have == old_full | new_set:
            states[f] = "both"
        elif have == new_full:
            states[f] = "new"
        else:
            die(f"{f}: recipients are not old, old and new, or new (a third recipient, or a missing one): refusing to guess")
    if phase == "a" and "new" in states.values():
        die("a file already has only the new recipients: phase B was done for it (wrong phase?)")
    if phase == "b" and "old" in states.values():
        stale = sorted(f for f, st in states.items() if st == "old")
        die(f"phase A is not complete: still old-only: {' '.join(stale)}")
    if phase == "b":
        for f in files:
            if not all(k in git("show", f"{base}:{f}", check=False).stdout for k in new_pub):
                die(f"{base} does not have phase A of {f} yet (merge phase A and fetch, or set SOPS_REKEY_BASE)")
        base_rules = tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False)
        try:
            base_rules.write(git("show", f"{base}:.sops.yaml", check=False).stdout)
            base_rules.close()
            r = run(sys.executable, rules_py, "show", "--rule", spec["rule"], "--file", base_rules.name, check=False)
        finally:
            os.unlink(base_rules.name)
        if r.returncode != 0 or set(r.stdout.strip().split(",")) not in [old_full | new_set, new_full]:
            die(f"the rule of {area} in {base} does not list old and new: phase A is not complete there (rule and files must both be merged)")

    print(f"area {area}: {len(files)} file(s), phase {phase}, branch {branch}, base {base}")
    before = snapshot()

    # ---- act, each only where not already done
    if phase == "a":
        if set(rule_keys) == old_full:
            run(sys.executable, rules_py, "set", "--rule", spec["rule"], "--from", ",".join(rule_keys), "--to", ",".join(old_pub + keep_pub + new_pub))
        else:
            print("  rule already lists old and new")
        for f in files:
            if states[f] == "old":
                sops_as(old_files[0], "rotate", "-i", "--add-age", ",".join(new_pub), f)
                print(f"  {f}: added the new recipient(s)")
            else:
                print(f"  {f}: already has the new recipient(s)")
    else:
        if set(rule_keys) != new_full:
            run(sys.executable, rules_py, "set", "--rule", spec["rule"], "--from", ",".join(rule_keys), "--to", ",".join(new_pub + keep_pub))
        else:
            print("  rule already lists only the new key(s)")
        for f in files:
            if states[f] in ("both", "old"):
                sops_as(new_files[0], "rotate", "-i", "--rm-age", ",".join(old_pub), f)
                print(f"  {f}: lost the old recipient(s), new data key")
            elif git("diff", "--quiet", base, "--", f, check=False).returncode == 0:
                print(f"  {f}: already new-only and equal to {base}: merged earlier")
            else:
                sops_as(new_files[0], "rotate", "-i", f)
                print(f"  {f}: had no old recipient but is not the base: data key replaced again")

    # ---- this run may only have touched the area's files and .sops.yaml
    after = snapshot()
    touched = {p for p in set(before) | set(after) if before.get(p, "") != after.get(p, "")}
    stray = sorted(touched - set(files) - {".sops.yaml"})
    if stray:
        die(f"this run changed files outside the area: {' '.join(stray)}")

    # ---- prove it
    print("proof:")
    r = run(sys.executable, ".github/scripts/check-sops-recipients.py", "--base-ref", base, check=False)
    print("  " + "\n  ".join((r.stdout + r.stderr).strip().splitlines()))
    if r.returncode != 0:
        die("the guardrail failed")
    bad = 0
    kept = spec.get("keep", [])
    for stem, kf in list(zip(spec["old"], old_files)) + list(zip(spec["new"], new_files)) + list(zip(kept, keep_files)):
        expect = "ok" if (phase == "a" or stem in spec["new"] or stem in kept) else "fail"
        v = run("bash", verify, "decrypt", expect, kf, *files, check=False)
        last = v.stdout.strip().splitlines()[-1] if v.stdout.strip() else v.stderr.strip()
        print(f"  key {stem} must {expect}: {last}")
        bad += v.returncode != 0
    moved = [f for f in files if git("diff", "--quiet", base, "--", f, check=False).returncode != 0]
    if moved:
        v = run("bash", verify, "rotated", base, *moved, check=False)
        print(f"  data keys: {v.stdout.strip().splitlines()[-1] if v.stdout.strip() else v.stderr.strip()}")
        bad += v.returncode != 0
    else:
        print(f"  data keys: every file equals {base}, the phase is already merged there")
    if bad:
        die("a proof failed (see above)")
    if "AGE-SECRET-KEY" in git("diff", "HEAD").stdout:
        die("a private key is in the diff; do not commit")
    leaked = []
    for p in git("ls-files", "--others", "--exclude-standard").stdout.splitlines():
        with open(p, errors="replace") as fh:
            if "AGE-SECRET-KEY" in fh.read():
                leaked.append(p)
    if leaked:
        die(f"a private key is in an untracked file: {' '.join(leaked)}")
    print("  no private key in the diff or in an untracked file")
    changed = git("diff", "HEAD", "--name-only").stdout.split()
    print(f"  changed: {len(changed)} file(s)" if changed else "  no change in the working tree (nothing to commit)")
    print(f"OK: phase {phase} of {area} is done and proven.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Refused as exc:
        print(f"sops-rekey-area: {exc}", file=sys.stderr)
        sys.exit(1)
