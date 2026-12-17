#!/usr/bin/env python3
"""Check every committed SOPS file against the creation rules of .sops.yaml (CODE-139).

Why: the SOPS age keys of this repository are treated as exposed (HCSEC-2026-64) and are replaced
one area at a time. This check keeps the repository from drifting back while that happens:

  * a file named *.sops.yaml/yml/json must carry EXACTLY the recipients of the FIRST .sops.yaml rule
    that matches its path;
  * no recipient listed in .sops-retired-recipients may appear in a rule or a file, and that list may
    only grow against a base revision (--base-ref);
  * a file with a SOPS name must be structurally a SOPS file: a single YAML/JSON document with a
    top-level sops mapping (age recipients each with an encrypted data key, a MAC in the SOPS format,
    lastmodified, no other key mechanism) and every value the matching rule says is encrypted must be
    in the SOPS ENC[...] format;
  * a file that has a sops mapping must have a SOPS name, so that the rules cover it;
  * symlinked aliases are not followed for re-keying, but must resolve inside the repository to a
    tracked regular SOPS file (cycles fail).

Files are parsed with PyYAML (safe loader, duplicate keys rejected) and json, not with regular
expressions. It reads only the PUBLIC part of each file (recipients), never decrypts, needs no key and
no secret, so it is safe on pull requests from forks. It is a STRUCTURAL check: it cannot prove that a
value is really encrypted, that the MAC is valid, that a data key was rotated or that a file decrypts.
After a re-key the owner records a new-key-only decrypt check.

Run from the repository root:
    python3 .github/scripts/check-sops-recipients.py [--base-ref <git revision>]
Exit 0: all good. Exit 1: policy violations (all are listed). Exit 2: the check itself could not run.
"""
import argparse
import json
import os
import posixpath
import re
import subprocess
import sys

try:
    import yaml
except ImportError:
    print("check-sops-recipients: PyYAML is required (pip install pyyaml==6.0.2)", file=sys.stderr)
    sys.exit(2)

AGE_KEY = re.compile(r"age1[a-z0-9]{58}")
SOPS_NAME = re.compile(r"\.sops\.(yaml|yml|json)$")
DATA_NAME = re.compile(r"\.(yaml|yml|json)$")
RULES_FILE = ".sops.yaml"
RETIRED_FILE = ".sops-retired-recipients"
ENC_VALUE = re.compile(r"^ENC\[AES256_GCM,data:[A-Za-z0-9+/=]*,iv:[A-Za-z0-9+/=]{44},tag:[A-Za-z0-9+/=]{24},type:(str|int|float|bool|bytes|comment)\]$")
ENC_PREFIX = "ENC[AES256_GCM,"
ARMOR = "-----BEGIN AGE ENCRYPTED FILE-----"
MASTER_KEY_FIELDS = ("pgp", "kms", "gcp_kms", "azure_kv", "hc_vault", "hc_vault_transit_uri", "key_groups")
RULE_FIELDS = {"path_regex", "age", "encrypted_regex"}
# Constructs where Go (RE2, used by sops) and Python `re` differ: refuse them, fail closed.
# Allowed: literals, escaped punctuation, `.`, `^`, `$`, groups, `(?:`, `|`, classes of literals and ranges,
# `*+?{n,m}` quantifiers. Refused: any backslash+letter/digit (\w \d \s \b \z \p \Q \1 ...), any `(?` other
# than `(?:`, POSIX classes, possessive quantifiers.
RE2_UNSAFE = re.compile(r"\\[A-Za-z0-9]|\(\?(?!:)|\[:\^?[a-z]+:\]|[*+?}]\+")
DEFAULT_UNENCRYPTED_SUFFIX = "_unencrypted"


def mask(key):
    return key[:8] + "..." + key[-4:]


def git(*args, check=True):
    out = subprocess.run(["git", *args], capture_output=True)
    if check and out.returncode != 0:
        raise subprocess.CalledProcessError(out.returncode, out.args, out.stdout, out.stderr)
    return out


class DuplicateKeyError(Exception):
    pass


class StrictLoader(yaml.SafeLoader):
    """SafeLoader that rejects duplicate mapping keys (a quoted twin of a key must not hide it)."""


def _construct_mapping(loader, node, deep=False):
    """Mapping keys are the raw scalar text, so YAML 1.1 coercion (on/yes/no -> True, 1 -> 1) cannot
    rename a key, and a quoted twin of a key ("recipient" next to recipient) is a duplicate."""
    mapping = {}
    for key_node, value_node in node.value:
        if not isinstance(key_node, yaml.ScalarNode):
            raise DuplicateKeyError("unsupported mapping key")
        key = key_node.value
        if key in mapping:
            raise DuplicateKeyError(f"duplicate key {key!r}")
        mapping[key] = loader.construct_object(value_node, deep=True)
    return mapping


StrictLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping)


def parse_text(path, text, many=False):
    """Parse YAML or JSON. Returns (docs, error). docs is a list when many else one document."""
    try:
        if path.endswith(".json"):
            def hook(pairs):
                keys = [k for k, _ in pairs]
                if len(keys) != len(set(keys)):
                    raise DuplicateKeyError("duplicate key in a JSON object")
                return dict(pairs)
            doc = json.loads(text, object_pairs_hook=hook)
            return ([doc] if many else doc), None
        if many:
            return list(yaml.load_all(text, Loader=StrictLoader)), None
        return yaml.load(text, Loader=StrictLoader), None
    except DuplicateKeyError as exc:
        return None, f"is not accepted: {exc}"
    except (yaml.YAMLError, ValueError) as exc:
        first = str(exc).strip().splitlines()[0] if str(exc).strip() else "parse error"
        return None, f"is not valid {'JSON' if path.endswith('.json') else 'YAML'} for a single document ({first[:80]})"


def looks_like_sops(doc):
    meta = doc.get("sops") if isinstance(doc, dict) else None
    return isinstance(meta, dict) and any(k in meta for k in ("mac", "age") + MASTER_KEY_FIELDS)


def plain_docs(path, text):
    """Documents of a file that has no SOPS name: strict first, then plain parsing; None if neither works."""
    docs, err = parse_text(path, text, many=True)
    if err is None:
        return docs
    try:
        if path.endswith(".json"):
            return [json.loads(text)]
        return list(yaml.safe_load_all(text))
    except (yaml.YAMLError, ValueError):
        return None


def split_age(value):
    if isinstance(value, list):
        parts = [str(v) for v in value]
    elif isinstance(value, str):
        parts = [p for p in re.split(r"[,\s]+", value) if p]
    else:
        return None
    if not parts or not all(AGE_KEY.fullmatch(p) for p in parts):
        return None
    return set(parts)


# ---------------------------------------------------------------- .sops.yaml (the rules)
def load_rules(errors):
    """Return [{pattern, compiled, recipients, encrypted_regex}] in file order."""
    text = open(RULES_FILE, encoding="utf-8").read()
    doc, err = parse_text(RULES_FILE, text)
    if err:
        errors.append(f"{RULES_FILE}: {err}")
        return []
    raw = doc.get("creation_rules") if isinstance(doc, dict) else None
    if not isinstance(raw, list) or not raw:
        errors.append(f"{RULES_FILE}: no creation_rules list found")
        return []
    rules = []
    for i, r in enumerate(raw):
        label = f"rule {i + 1}"
        if not isinstance(r, dict):
            errors.append(f"{RULES_FILE}: {label} is not a mapping")
            continue
        pattern = r.get("path_regex", ".*")
        label = f"rule {pattern!r}"
        bad = sorted(set(r) & set(MASTER_KEY_FIELDS))
        if bad:
            errors.append(f"{RULES_FILE}: {label} uses {', '.join(bad)}; only age is supported")
            continue
        unknown = sorted(set(r) - RULE_FIELDS)
        if unknown:
            errors.append(f"{RULES_FILE}: {label} uses {', '.join(unknown)}, which this check does not evaluate")
            continue
        recipients = split_age(r.get("age"))
        if not recipients:
            errors.append(f"{RULES_FILE}: {label} has no valid age recipient list")
            continue
        enc_re = r.get("encrypted_regex")
        for what, rx in (("path_regex", pattern), ("encrypted_regex", enc_re)):
            if rx is None:
                continue
            if not isinstance(rx, str) or RE2_UNSAFE.search(rx):
                errors.append(f"{RULES_FILE}: {label} has a {what} that Go (sops) and Python may read differently; simplify it")
                break
            try:
                re.compile(rx)
            except re.error as exc:
                errors.append(f"{RULES_FILE}: {label} has an invalid {what} ({exc})")
                break
        else:
            rules.append({"pattern": pattern, "compiled": re.compile(pattern), "recipients": recipients,
                          "encrypted_regex": re.compile(enc_re) if enc_re else None})
    if not rules:
        errors.append(f"{RULES_FILE}: no usable creation rule found")
    return rules


# ---------------------------------------------------------------- retired recipients
def parse_retired(text, origin):
    keys = set()
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        if not AGE_KEY.fullmatch(line):
            raise ValueError(f"{origin}: not an age public key: {line[:12]}...")
        keys.add(line)
    return keys


# ---------------------------------------------------------------- a sops file
def leaves(node, path=()):
    """Yield (key_path, value) for every scalar; list items inherit the key of the list."""
    if isinstance(node, dict):
        for k, v in node.items():
            yield from leaves(v, path + (str(k),))
    elif isinstance(node, list):
        for v in node:
            yield from leaves(v, path)
    else:
        yield path, node


def check_doc(doc, rule):
    """Return (recipients, problems) for a parsed SOPS document, judged against its matching rule."""
    problems = []
    if not isinstance(doc, dict) or not isinstance(doc.get("sops"), dict):
        return None, ["has no top-level 'sops' mapping, so it is not a SOPS file"]
    meta = doc["sops"]
    recipients = set()
    listed = []
    ages = meta.get("age")
    if isinstance(ages, list):
        for e in ages:
            if isinstance(e, dict) and isinstance(e.get("recipient"), str) and AGE_KEY.fullmatch(e["recipient"]):
                recipients.add(e["recipient"])
                listed.append(e["recipient"])
                if not (isinstance(e.get("enc"), str) and ARMOR in e["enc"]):
                    problems.append("a recipient has no encrypted data key")
            else:
                problems.append("the sops block has an age entry without a valid recipient")
    if not recipients:
        return None, problems + ["the sops block lists no age recipient"]
    if len(listed) != len(recipients):
        # a retried `sops rotate --add-age` does this; a later `--rm-age` was seen to panic or to leave the duplicate
        problems.append("the sops block lists the same age recipient more than once")
    if not (isinstance(meta.get("mac"), str) and ENC_VALUE.match(meta["mac"])):
        problems.append("the sops block has no mac in the SOPS format")
    if not meta.get("lastmodified"):
        problems.append("the sops block has no lastmodified")
    other = [k for k in MASTER_KEY_FIELDS if meta.get(k)]
    if other:
        problems.append("the sops block uses a key mechanism other than age")
    # How a file is encrypted is part of the policy: the file may not claim a looser selector than
    # its rule (a regex written into the file would otherwise hide plaintext), and selectors this
    # check does not evaluate are refused rather than guessed.
    rule_rx = rule["encrypted_regex"].pattern if rule and rule["encrypted_regex"] else None
    if meta.get("encrypted_regex") != rule_rx:
        problems.append("its encrypted_regex differs from the one of its .sops.yaml rule")
    unsupported = [k for k in ("unencrypted_regex", "encrypted_suffix", "encrypted_comment_regex",
                               "unencrypted_comment_regex", "mac_only_encrypted") if meta.get(k)]
    if meta.get("unencrypted_suffix") not in (None, DEFAULT_UNENCRYPTED_SUFFIX):
        unsupported.append("unencrypted_suffix")
    if unsupported:
        problems.append(f"the sops block uses {', '.join(unsupported)}, which this check does not evaluate")

    body = {k: v for k, v in doc.items() if k != "sops"}
    selector = rule["encrypted_regex"] if rule else None
    total = encrypted = 0
    for path, value in leaves(body):
        if value is None or value == "":
            continue  # empty values carry no data
        if any(p.endswith(DEFAULT_UNENCRYPTED_SUFFIX) for p in path):
            problems.append("has a key ending in _unencrypted, which SOPS leaves in plaintext; not allowed here")
            break
        total += 1
        if selector is not None and not any(selector.search(p) for p in path):
            continue  # not selected for encryption by the rule
        if isinstance(value, str) and ENC_VALUE.match(value):
            encrypted += 1
        else:
            problems.append("has a value that is not in the SOPS ENC[...] format where the rule says it is encrypted")
            break
    if total and not encrypted and not problems:
        problems.append("has content but no encrypted value (does the rule's encrypted_regex select anything?)")
    return recipients, problems


def tracked_entries():
    out = git("ls-files", "-s", "-z").stdout.decode("utf-8", "replace")
    entries = {}
    for rec in out.split("\0"):
        if not rec:
            continue
        meta, _, path = rec.partition("\t")
        entries[path] = meta.split()[0]
    return entries


def resolve_symlink(path, entries, errors):
    """Follow a chain of tracked symlinks; return the terminal path or None (error recorded)."""
    seen, cur = [], path
    while entries.get(cur) == "120000":
        if cur in seen:
            errors.append(f"{path}: symlink cycle ({' -> '.join(seen + [cur])})")
            return None
        seen.append(cur)
        target = posixpath.normpath(posixpath.join(posixpath.dirname(cur), os.readlink(cur)))
        if target == ".." or target.startswith("../") or posixpath.isabs(target):
            errors.append(f"{path}: symlink leaves the repository ({target})")
            return None
        if target not in entries:
            errors.append(f"{path}: symlink target {target} is not a tracked file")
            return None
        cur = target
    if entries.get(cur) not in ("100644", "100755"):
        errors.append(f"{path}: symlink does not end at a regular tracked file ({cur})")
        return None
    if not SOPS_NAME.search(cur):
        errors.append(f"{path}: symlink target {cur} is not a SOPS file")
        return None
    return cur


def read(path, errors):
    try:
        return open(path, encoding="utf-8", errors="replace").read()
    except OSError as exc:
        errors.append(f"{path}: cannot be read ({exc.strerror})")
        return None


def base_retired(ref):
    """Retired recipients at the base revision. Raises ValueError (tool error) on an unusable base."""
    if git("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", check=False).returncode != 0:
        raise ValueError(f"--base-ref {ref!r} is not a commit that is available here (fetch it first)")
    if git("cat-file", "-e", f"{ref}:{RETIRED_FILE}", check=False).returncode != 0:
        return set()  # the file did not exist at the base: nothing can have been removed
    return parse_retired(git("show", f"{ref}:{RETIRED_FILE}").stdout.decode("utf-8", "replace"), f"{ref}:{RETIRED_FILE}")


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--base-ref", help="git revision of the base; the retired list may only grow against it")
    args = ap.parse_args(argv)

    errors = []
    if not os.path.exists(RULES_FILE):
        print(f"check-sops-recipients: {RULES_FILE} not found (run from the repository root)", file=sys.stderr)
        return 2
    try:
        if not os.path.exists(RETIRED_FILE):
            errors.append(f"{RETIRED_FILE}: the file must exist (an empty list is a comment-only file)")
            retired = set()
        else:
            retired = parse_retired(open(RETIRED_FILE, encoding="utf-8").read(), RETIRED_FILE)
        if args.base_ref:
            for key in sorted(base_retired(args.base_ref) - retired):
                errors.append(f"{RETIRED_FILE}: the retired recipient {mask(key)} was removed; the list may only grow")
    except ValueError as exc:
        print(f"check-sops-recipients: {exc}", file=sys.stderr)
        return 2

    rules = load_rules(errors)
    for r in rules:
        for key in sorted(r["recipients"] & retired):
            errors.append(f"{RULES_FILE}: rule {r['pattern']!r} still lists the retired recipient {mask(key)}")

    entries = tracked_entries()
    checked = symlinks = 0
    for path, mode in sorted(entries.items()):
        if path == RULES_FILE or mode == "160000" or not DATA_NAME.search(path):
            continue
        named = bool(SOPS_NAME.search(path))
        if mode == "120000":
            if named:
                symlinks += 1
                resolve_symlink(path, entries, errors)
            continue
        text = read(path, errors)
        if text is None:
            continue
        if not named:
            # a file with a sops mapping but a plain name would escape every rule above
            if ENC_PREFIX in text:
                docs = plain_docs(path, text)
                if docs is None:
                    errors.append(f"{path}: holds ENC[AES256_GCM,...] values but cannot be parsed, so it cannot be told apart from a SOPS file")
                elif any(looks_like_sops(d) for d in docs):
                    errors.append(f"{path}: has a sops mapping but its name is not *.sops.yaml/yml/json, so no creation rule covers it")
            continue
        checked += 1
        doc, err = parse_text(path, text)
        if err:
            errors.append(f"{path}: {err}")
            continue
        rule = next((r for r in rules if r["compiled"].search(path)), None)
        recipients, problems = check_doc(doc, rule)
        for p in problems:
            errors.append(f"{path}: {p}")
        if recipients is None:
            continue
        for key in sorted(recipients & retired):
            errors.append(f"{path}: carries the retired recipient {mask(key)}")
        if rule is None:
            errors.append(f"{path}: matches no creation rule in {RULES_FILE}")
            continue
        if recipients != rule["recipients"]:
            extra = sorted(mask(k) for k in recipients - rule["recipients"])
            missing = sorted(mask(k) for k in rule["recipients"] - recipients)
            errors.append(
                f"{path}: recipients differ from its rule {rule['pattern']!r}"
                f" (extra in file: {', '.join(extra) or 'none'}; missing from file: {', '.join(missing) or 'none'})"
            )

    if errors:
        print(f"SOPS recipient policy: {len(errors)} problem(s)")
        for e in errors:
            print(f"  - {e}")
        print("Re-key with: sops rotate -i --add-age <new> --rm-age <old> <file>, and edit .sops.yaml in the same change.")
        return 1
    print(f"SOPS recipient policy: {checked} file(s) match their rule, {symlinks} symlink(s) checked, "
          f"{len(retired)} retired recipient(s) tracked.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except subprocess.CalledProcessError as exc:
        print(f"check-sops-recipients: git failed: {exc}", file=sys.stderr)
        sys.exit(2)
