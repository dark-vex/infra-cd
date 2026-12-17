#!/usr/bin/env python3
"""Replace a production cluster's 1Password Connect Secrets with a NEW server's credentials (CODE-136/139).

    K=<key dir> python3 scripts/sops-rekey-connect-replace.py <cluster>

The cluster's Connect credentials and tokens must be treated as exposed (old age key, public repository), so
these files are REPLACED, not re-encrypted: same Secret name, namespace and keys, new values, encrypted to the
NEW age key only, with a fresh data key. Run it in the same PR as `sops-rekey-cluster.sh b-vars`, after phase A
of the cluster was merged.

Inputs, prepared by the owner (docs/sops-rekey-clusters-runbook.md): one file per Secret key in
$K/<cluster>-connect/<secret key name> (for example `credentials` and `token`; for k3s-rabbit
`1password-credentials.json` and `token`), holding exactly the value the Secret must carry, in the SAME FORMAT as
the existing value (raw JSON vs base64 of it is the classic outage: the script compares the formats and refuses
a mismatch). Old key: $K/<cluster>-old.txt, new key: $K/<cluster>-new.txt.

What it guarantees, or it refuses and changes nothing:
  - a branch that is not main, contains the base (origin/main, SOPS_REKEY_BASE overrides), and only .sops.yaml
    and the cluster files are modified; phase A of the cluster is already in the base;
  - the plaintext only travels through a pipe to sops (never a file in the repository); the new file is written
    atomically; only file names, key names and format classes are printed, never a value;
  - every Secret key has an input, the new value differs from the old one and has the same format class,
    the new file has the same keys, and exactly one recipient (the new key), and the old key cannot decrypt it;
  - the cluster's connect rule is brought to the new key only, in the same run (resumable). A file that already
    has only the new recipient is accepted ONLY if every value in it equals its prepared input file (and, when it
    differs from the base, differs from the old value in the base): `sops rotate --rm-age` alone would leave the
    OLD exposed credentials in a new-key-only file, and that must never be certified.

Exit 0: done and proven. Exit 1: refused or a check failed. Exit 2: bad usage.
Needs git, sops, age-keygen, python3 with PyYAML. Run from anywhere inside the repository.
"""
import base64
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
AGE_KEY = re.compile(r"age1[a-z0-9]{58}")
MAX_VALUE = 64 * 1024
EXTRA_SOPS_KEY_TYPES = ("kms", "pgp", "gcp_kms", "azure_kv", "hc_vault")


def die(msg):
    print(f"sops-rekey-connect-replace: {msg}", file=sys.stderr)
    sys.exit(1)


def run(*cmd, check=True):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if check and r.returncode != 0:
        # never echo stdout (it may hold a value); the stderr of git, sops and age carries no value
        die(f"{os.path.basename(cmd[0])} failed: {r.stderr.strip().splitlines()[-1] if r.stderr.strip() else r.returncode}")
    return r


def isolated_env(keyfile):
    home = tempfile.mkdtemp()
    # Strip EVERY SOPS_* var (SOPS_KMS_ARN, SOPS_PGP_FP, SOPS_CONFIG, SOPS_AGE_KEY*, etc.).
    env = {k: v for k, v in os.environ.items() if not k.startswith("SOPS_")}
    env.update(HOME=home, XDG_CONFIG_HOME=home, SOPS_AGE_KEY_FILE=keyfile)
    return env, home


def decrypt_value(path, key, keyfile):
    """The decrypted value of stringData.<key> of a SOPS file, or None. Never printed."""
    env, home = isolated_env(keyfile)
    try:
        r = subprocess.run(["sops", "-d", "--extract", f'["stringData"]["{key}"]', path], capture_output=True, text=True, env=env)
    finally:
        shutil.rmtree(home, ignore_errors=True)
    if r.returncode != 0:
        return None
    return r.stdout[:-1] if r.stdout.endswith("\n") else r.stdout


def base_ciphertext_path(base, f, tmpdir):
    """The file as it is in the base revision, written (ciphertext only) into tmpdir; None if it is not there."""
    r = subprocess.run(["git", "show", f"{base}:{f}"], capture_output=True, text=True)
    if r.returncode != 0:
        return None
    path = os.path.join(tmpdir, "base.yaml")
    with open(path, "w") as fh:
        fh.write(r.stdout)
    return path


def last_old_ciphertext_path(base, f, old_pub, tmpdir):
    """Most recent commit reachable from base where f listed old_pub as a recipient, written to tmpdir (or None)."""
    revs = subprocess.run(["git", "log", "--format=%H", base, "--", f], capture_output=True, text=True)
    if revs.returncode != 0:
        return None
    for rev in revs.stdout.splitlines():
        r = subprocess.run(["git", "show", f"{rev}:{f}"], capture_output=True, text=True)
        if r.returncode != 0:
            continue
        try:
            doc = yaml.safe_load(r.stdout)
            recs = [e["recipient"] for e in doc["sops"]["age"]]
        except Exception:
            continue
        if old_pub in recs:
            path = os.path.join(tmpdir, "old.yaml")
            with open(path, "w") as fh:
                fh.write(r.stdout)
            return path
    return None


def check_private_path(path, label):
    if os.path.islink(path):
        die(f"refusing symlinked {label}: {path}")
    mode = stat.S_IMODE(os.stat(path).st_mode)
    if mode & 0o077:
        die(f"{path}: permissions {oct(mode)} are group/world accessible (chmod 700 on directories, chmod 600 on secret files)")


def read_input(inputs_dir, key):
    if os.path.islink(inputs_dir):
        return None, f"refusing symlinked inputs directory: {inputs_dir}"
    if not os.path.isdir(inputs_dir):
        return None, f"inputs directory missing: {inputs_dir}"
    check_private_path(inputs_dir, "inputs directory")
    src = os.path.join(inputs_dir, key)
    if not os.path.isfile(src) or os.path.islink(src):
        return None, f"input file missing: {src}"
    check_private_path(src, f"input file {key}")
    with open(src, "rb") as fh:
        raw_bytes = fh.read(MAX_VALUE + 1)
    if len(raw_bytes) > MAX_VALUE:
        return None, f"input too large: {src}"
    try:
        raw = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return None, f"input {key}: not valid UTF-8"
    val = raw[:-2] if raw.endswith("\r\n") else raw[:-1] if raw.endswith("\n") else raw
    if not val or val != val.strip():
        return None, f"input {key}: empty, or with leading or trailing whitespace"
    return val, None


def table(cluster):
    r = subprocess.run(["bash", os.path.join(HERE, "sops-rekey-cluster.sh"), "show", cluster], capture_output=True, text=True)
    if r.returncode != 0:
        print(f"sops-rekey-connect-replace: unknown cluster {cluster}", file=sys.stderr)
        sys.exit(2)
    return [tuple(line.split("\t")) for line in r.stdout.splitlines() if line]


def classify(value):
    """A coarse, value-free description of the shape of a credential: json, base64-json, jwt, text."""
    if not value:
        return "empty"
    try:
        if isinstance(json.loads(value), dict):
            return "json"
    except ValueError:
        pass
    if re.fullmatch(r"[A-Za-z0-9+/=]+", value):
        try:
            if isinstance(json.loads(base64.b64decode(value, validate=True).decode("utf-8")), dict):
                return "base64-json"
        except Exception:  # noqa: BLE001 - any failure just means "not base64 of JSON"
            pass
    if re.fullmatch(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", value):
        return "jwt"
    return "text-with-whitespace" if re.search(r"\s", value) else "text"


def main(argv):
    if len(argv) != 1 or argv[0].startswith("-"):
        print(__doc__.split("\n\n")[0] + "\nusage: K=<key dir> python3 scripts/sops-rekey-connect-replace.py <cluster>", file=sys.stderr)
        return 2
    cluster = argv[0]
    rows = table(cluster)
    connect = [(rule, f) for kind, rule, f in rows if kind == "connect"]
    if not connect:
        die(f"{cluster} has no Connect secrets (nothing to replace)")
    K = os.environ.get("K")
    if not K or not os.path.isdir(K):
        die("set K to the directory that holds the key files")
    if os.path.islink(K):
        die(f"refusing symlinked K directory: {K}")
    K = os.path.realpath(K)

    top = os.path.realpath(run("git", "-C", HERE, "rev-parse", "--show-toplevel").stdout.strip())
    if K == top or K.startswith(top + os.sep):
        die(f"K must be outside the repository: {K}")
    check_private_path(K, "K directory")
    os.chdir(top)
    base = os.environ.get("SOPS_REKEY_BASE", "origin/main")

    # ---- repository preconditions
    branch = run("git", "branch", "--show-current").stdout.strip()
    if not branch:
        die("detached HEAD: work on a branch")
    if branch == "main":
        die("you are on main: create a branch first")
    if run("git", "rev-parse", "--verify", "--quiet", f"{base}^{{commit}}", check=False).returncode != 0:
        die(f"base revision {base} is not available (git fetch it, or set SOPS_REKEY_BASE)")
    if run("git", "merge-base", "--is-ancestor", base, "HEAD", check=False).returncode != 0:
        die(f"this branch does not contain {base}: start from an up to date main")
    allowed = {".sops.yaml"} | {f for _k, _r, f in rows}
    for line in run("git", "status", "--porcelain", "--untracked-files=all").stdout.splitlines():
        if line[3:] not in allowed:
            die(f"unexpected change in the working tree: {line[3:]} (only .sops.yaml and the cluster files may change)")

    # ---- keys
    old_key, new_key = f"{K}/{cluster}-old.txt", f"{K}/{cluster}-new.txt"
    for f in (old_key, new_key):
        if not os.path.isfile(f):
            die(f"key file not found: {f}")
        check_private_path(f, "key file")
        with open(f, encoding="utf-8") as fh:
            if fh.read().count("AGE-SECRET-KEY-") != 1:
                die(f"{f} must hold exactly one private key")
    old_pub = run("age-keygen", "-y", old_key).stdout.strip()
    new_pub = run("age-keygen", "-y", new_key).stdout.strip()
    if old_pub == new_pub or not AGE_KEY.fullmatch(old_pub) or not AGE_KEY.fullmatch(new_pub):
        die("the old and new keys must be two different age keys")

    rules_py = os.path.join(HERE, "sops-rekey-rules.py")
    verify = os.path.join(HERE, "sops-rekey-verify.sh")
    inputs_dir = f"{K}/{cluster}-connect"

    def parse_doc(text, label):
        try:
            doc = yaml.safe_load(text)
            if not isinstance(doc, dict) or not isinstance(doc.get("sops"), dict) or not isinstance(doc["sops"].get("age"), list):
                die(f"{label}: malformed SOPS YAML (missing sops.age list)")
            recips = sorted(e["recipient"] for e in doc["sops"]["age"])
        except SystemExit:
            raise
        except Exception:
            die(f"{label}: cannot parse SOPS YAML")
        return doc, recips

    def file_doc_and_recipients(path):
        with open(path, encoding="utf-8") as fh:
            return parse_doc(fh.read(), path)

    # ---- validate everything before changing anything
    rule_keys = {}
    for rule in sorted({r for r, _ in connect}):
        keys = run(sys.executable, rules_py, "show", "--rule", rule).stdout.strip()
        if keys not in (f"{old_pub},{new_pub}", f"{new_pub},{old_pub}", new_pub):
            die(f"the connect rule of {cluster} must list exactly old and new (or only new when resuming)")
        rule_keys[rule] = keys
    plans = []
    seen_values = []
    for _rule, f in connect:
        if not os.path.isfile(f):
            die(f"{f} does not exist (run from a checkout of main)")
        doc, recips = file_doc_and_recipients(f)
        body = {k: v for k, v in doc.items() if k != "sops"}
        if "data" in body or not isinstance(body.get("stringData"), dict) or not body["stringData"]:
            die(f"{f} must carry its values in stringData (no data:)")
        if recips == [new_pub]:
            # Already new-key-only: only accept it if it carries the prepared values and differs from the old credentials.
            keys_here = list(body["stringData"])
            merged = run("git", "diff", "--quiet", base, "--", f, check=False).returncode == 0
            if not merged:
                at_base = run("git", "show", f"{base}:{f}", check=False)
                if at_base.returncode != 0:
                    die(f"{base} does not have {f}: cannot compare with the old values")
                _, base_recips = parse_doc(at_base.stdout, f"{base}:{f}")
                if new_pub not in base_recips:
                    die(f"{base} does not have phase A of {f} yet (merge phase A and fetch, or set SOPS_REKEY_BASE)")
            scratch = tempfile.mkdtemp()
            try:
                old_copy = last_old_ciphertext_path(base, f, old_pub, scratch) if merged else base_ciphertext_path(base, f, scratch)
                if not merged and old_copy is None:
                    die(f"{base} does not have {f}: cannot compare with the old values")
                for key in keys_here:
                    val, err = read_input(inputs_dir, key)
                    if err:
                        die(f"{f} is already new-key-only; to certify it the prepared inputs must be present: {err}")
                    have = decrypt_value(f, key, new_key)
                    if have is None or have != val:
                        die(f"{f} is already new-key-only but the value of {key} is NOT the prepared input (was it only re-keyed? the old credentials must be replaced)")
                    if old_copy is not None:
                        old_val = decrypt_value(old_copy, key, old_key)
                        if old_val is None or old_val == have:
                            die(f"{f}: the value of {key} equals the OLD value in history (the old credentials must be replaced)")
                    seen_values.append(val)
            finally:
                shutil.rmtree(scratch, ignore_errors=True)
            plans.append((f, None, "done"))
            continue
        if sorted(recips) != sorted([old_pub, new_pub]):
            die(f"{f} must have exactly the old and the new recipient (phase A first)")
        at_base = run("git", "show", f"{base}:{f}", check=False)
        if at_base.returncode != 0:
            die(f"{base} does not have phase A of {f} yet (merge phase A and fetch, or set SOPS_REKEY_BASE)")
        _, base_recips = parse_doc(at_base.stdout, f"{base}:{f}")
        if new_pub not in base_recips:
            die(f"{base} does not have phase A of {f} yet (merge phase A and fetch, or set SOPS_REKEY_BASE)")
        new_values = {}
        for key in body["stringData"]:
            val, err = read_input(inputs_dir, key)
            if err:
                die(err)
            cur_val = decrypt_value(f, key, old_key)
            if cur_val is None:
                die(f"cannot read the current value of {key} in {f} with the old key")
            if val == cur_val:
                die(f"input {key} equals the CURRENT value: the new server's credentials are required")
            a, b = classify(cur_val), classify(val)
            if a != b:
                die(f"format of {key}: the current value is {a}, the input is {b} (convert the input; for base64: base64 < file | tr -d '\\n')")
            print(f"  {os.path.basename(f)}: {key}: input differs from the current value, same format ({a})")
            new_values[key] = val
            seen_values.append(val)
        plans.append((f, (body, new_values), "replace"))

    # ---- act
    for f, plan, state in plans:
        if state == "done":
            print(f"  {f} already has only the new recipient")
            continue
        body, new_values = plan
        body = dict(body)
        body["stringData"] = new_values
        plaintext = yaml.safe_dump(body, sort_keys=False, default_flow_style=False, allow_unicode=True, width=10**9)
        # sops reads the plaintext from stdin (no /dev/stdin, which sandboxes can refuse), takes NO config file (a
        # .sops.yaml or SOPS_CONFIG near the working directory would make it look for a creation rule), and runs
        # from an empty directory with an empty HOME. The plaintext is never in a file.
        scratch = tempfile.mkdtemp()
        env, home = isolated_env(new_key)
        try:
            enc = subprocess.run(
                ["sops", "--config", "/dev/null", "encrypt", "--age", new_pub, "--encrypted-regex", "^(data|stringData)$",
                 "--input-type", "yaml", "--output-type", "yaml", "--filename-override", "secret.yaml"],
                input=plaintext, capture_output=True, text=True, cwd=scratch, env=env,
            )
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
            shutil.rmtree(home, ignore_errors=True)
        del plaintext
        if enc.returncode != 0 or not enc.stdout:
            die(f"sops could not encrypt {f}: {enc.stderr.strip().splitlines()[-1] if enc.stderr.strip() else enc.returncode}")
        tmp = tempfile.NamedTemporaryFile("w", dir=os.path.dirname(f), prefix=".replace-", suffix=".tmp", delete=False)
        try:
            tmp.write(enc.stdout)
            tmp.close()
            with open(tmp.name, encoding="utf-8") as fh:
                doc = yaml.safe_load(fh)
            if sorted(e["recipient"] for e in doc["sops"]["age"]) != [new_pub]:
                die(f"the new {f} does not have exactly the new recipient")
            for extra in EXTRA_SOPS_KEY_TYPES:
                if doc["sops"].get(extra):
                    die(f"the new {f} unexpectedly carries a non-age master key ({extra})")
            if sorted(doc["stringData"]) != sorted(new_values):
                die(f"the new {f} does not have the same keys")
            for k, v in doc["stringData"].items():
                if not isinstance(v, str) or not v.startswith("ENC[AES256_GCM,"):
                    die(f"the new {f}: key {k} is not encrypted in ENC[AES256_GCM,...] form")
            os.chmod(tmp.name, os.stat(f).st_mode & 0o7777)  # keep the file's mode (NamedTemporaryFile is 0600)
            os.replace(tmp.name, f)
        finally:
            if os.path.exists(tmp.name):
                os.remove(tmp.name)
        print(f"  {f} replaced: new values, new recipient only, new data key")
    for rule, keys in rule_keys.items():
        if keys == new_pub:
            print("  connect rule already lists only the new key")
        else:
            out = run(sys.executable, rules_py, "remove", "--rule", rule, "--old", old_pub, "--new", new_pub)
            print("  " + out.stdout.strip())

    # ---- prove it
    print("proof:")
    guard = run(sys.executable, ".github/scripts/check-sops-recipients.py", "--base-ref", base, check=False)
    print("  " + (guard.stdout.strip().splitlines() or ["guardrail printed nothing"])[-1])
    if guard.returncode != 0:
        die("the guardrail failed:\n" + guard.stdout)
    bad = False
    for _rule, f in connect:
        for mode, key in (("fail", old_key), ("ok", new_key)):
            r = run("bash", verify, "decrypt", mode, key, f, check=False)
            for line in (r.stdout.strip().splitlines() or ["(no output)"]):
                print("  " + ("old key: " if mode == "fail" else "new key: ") + line)
            bad |= r.returncode != 0
        if run("git", "diff", "--quiet", base, "--", f, check=False).returncode == 0:
            print(f"  data key: {f} equals {base}, already merged; nothing to rotate")
        else:
            r = run("bash", verify, "rotated", base, f, check=False)
            for line in (r.stdout.strip().splitlines() or ["(no output)"]):
                print("  data key: " + line)
            bad |= r.returncode != 0
    if bad:
        die("a proof step failed (see above)")
    diff_text = run("git", "diff", "HEAD").stdout
    if "AGE-SECRET-KEY" in diff_text:
        die("a private key is in the diff; do not commit")
    if any(v in diff_text for v in seen_values):
        die("a plaintext Connect credential or token is in the diff; do not commit")
    raw_untracked = subprocess.run(["git", "ls-files", "--others", "--exclude-standard", "-z"], capture_output=True, check=True).stdout
    for raw_path in raw_untracked.split(b"\0"):
        if not raw_path:
            continue
        p = os.fsdecode(raw_path)
        if not os.path.isfile(p) or os.path.islink(p):
            continue
        with open(p, "rb") as fh:
            data = fh.read().decode("utf-8", errors="replace")
        if "AGE-SECRET-KEY" in data:
            die(f"a private key is in an untracked file: {p}")
        if any(v in data for v in seen_values):
            die(f"a plaintext Connect credential or token is in an untracked file: {p}")
    print("  no private key or plaintext Connect value in the diff or in an untracked file")
    print(f"OK: the Connect secrets of {cluster} are replaced and proven. Next: merge, then the swap steps of the runbook.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
