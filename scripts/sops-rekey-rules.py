#!/usr/bin/env python3
"""Edit ONE creation rule of .sops.yaml for a re-key (docs/sops-rekey-terraform-runbook.md, CODE-139).

    python3 scripts/sops-rekey-rules.py add    --rule '<path_regex as written>' --old <age1...> --new <age1...>
    python3 scripts/sops-rekey-rules.py remove --rule '<path_regex as written>' --old <age1...> --new <age1...>
    python3 scripts/sops-rekey-rules.py show   --rule '<path_regex as written>'
    python3 scripts/sops-rekey-rules.py set    --rule '<path_regex as written>' --from <k1,k2,..> --to <k1,k2,k3,..>

add:    the rule must list EXACTLY the old key and gets the new one next to it   (old      ->  old,new)
remove: the rule must list EXACTLY the old and the new key and loses the old     (old,new  ->  new)
show:   prints the rule's recipients, comma-separated, and changes nothing
set:    the rule must list EXACTLY the --from keys (any order) and then lists exactly the --to keys, in that
        order; for a rule whose several recipients change together (the Zabbix rule: owner and AWX key, old
        pair -> old and new pair -> new pair)

Both forms of the `age:` value are understood and their layout is kept: a single line `age: k1,k2`, or a
folded scalar `age: >-` with one key per line.

The rule is found by its exact `path_regex:` text, so a key that several rules share (aws and backblaze
today) can be changed rule by rule instead of everywhere at once. Only public keys are handled. The edit
is refused, and nothing is written, unless: the rule exists exactly once; its `age:` is a single-line list or
a folded `>-` scalar of age public keys; and the starting state is EXACTLY the expected one,
so a rule that carries a third recipient is never carried along, and running a step twice cannot add a
recipient twice or remove one too many. Comments and every other line of the file are kept byte for byte.

Run from the repository root. Exit 0: edited (or shown). Exit 1: refused (message says why). Exit 2: bad
usage or an unreadable file.
"""
import argparse
import re
import sys

AGE_KEY = re.compile(r"age1[a-z0-9]{58}")


def fail(msg):
    print(f"sops-rekey-rules: refused: {msg}", file=sys.stderr)
    sys.exit(1)


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("op", choices=("add", "remove", "show", "set"))
    ap.add_argument("--rule", required=True, help="the rule's path_regex exactly as written in .sops.yaml")
    ap.add_argument("--old")
    ap.add_argument("--new")
    ap.add_argument("--from", dest="from_keys")
    ap.add_argument("--to", dest="to_keys")
    ap.add_argument("--file", default=".sops.yaml", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if args.op == "set":
        lists = {}
        for name, val in (("--from", args.from_keys), ("--to", args.to_keys)):
            parts = [k.strip() for k in (val or "").split(",")]
            if not val or not all(AGE_KEY.fullmatch(k) for k in parts) or len(set(parts)) != len(parts):
                print(f"sops-rekey-rules: {name} must be a comma-separated list of distinct age public keys", file=sys.stderr)
                return 2
            lists[name] = parts
        if sorted(lists["--from"]) == sorted(lists["--to"]):
            print("sops-rekey-rules: --from and --to are the same set", file=sys.stderr)
            return 2
    elif args.op != "show":
        if not args.old or not args.new:
            print("sops-rekey-rules: add and remove need --old and --new", file=sys.stderr)
            return 2
        for what in (args.old, args.new):
            if not AGE_KEY.fullmatch(what):
                print(f"sops-rekey-rules: not an age public key: {what[:12]}...", file=sys.stderr)
                return 2
        if args.old == args.new:
            print("sops-rekey-rules: --old and --new are the same key", file=sys.stderr)
            return 2

    try:
        with open(args.file, encoding="utf-8", newline="") as fh:
            text = fh.read()
    except OSError as exc:
        print(f"sops-rekey-rules: cannot read {args.file}: {exc.strerror}", file=sys.stderr)
        return 2
    lines = text.splitlines(keepends=True)

    starts = [i for i, l in enumerate(lines) if re.match(r"^\s*-\s+path_regex:\s*" + re.escape(args.rule) + r"\s*$", l.rstrip("\r\n"))]
    if len(starts) != 1:
        fail(f"expected the rule {args.rule!r} exactly once, found {len(starts)}")
    i = starts[0]
    indent = len(lines[i]) - len(lines[i].lstrip())
    end = len(lines)
    for j in range(i + 1, len(lines)):
        if re.match(r"^\s*-\s", lines[j]) and (len(lines[j]) - len(lines[j].lstrip())) <= indent:
            end = j
            break
        if lines[j].strip() and not lines[j].lstrip().startswith("#") and (len(lines[j]) - len(lines[j].lstrip())) <= indent:
            end = j
            break
    age_idx = [j for j in range(i + 1, end) if re.match(r"^\s+age:", lines[j])]
    if len(age_idx) != 1:
        fail("the rule must have exactly one `age:` line")
    j = age_idx[0]
    m = re.match(r"^(\s+age:\s*)(.*?)(\s*)$", lines[j].rstrip("\r\n"))
    if not m or not m.group(2) or m.group(2).startswith(("|", "[")):
        fail("the rule's `age:` is not a comma-separated list of age public keys")
    folded = m.group(2) in (">-", ">")
    body_start = body_end = j + 1
    body_indent = None
    if folded:
        key_indent = len(lines[j]) - len(lines[j].lstrip())
        k = j + 1
        parts = []
        while k < end and lines[k].strip() and (len(lines[k]) - len(lines[k].lstrip())) > key_indent:
            if "#" in lines[k]:
                fail("a comment inside the folded `age:` value is not supported")
            if body_indent is None:
                body_indent = len(lines[k]) - len(lines[k].lstrip())
            parts.append(lines[k].strip())
            k += 1
        body_end = k
        look = k
        while look < end and not lines[look].strip():
            look += 1
        if look < end and look > k and (len(lines[look]) - len(lines[look].lstrip())) > key_indent:
            fail("a blank line inside the folded `age:` value is not supported (the keys after it would be left behind)")
        keys = [t for t in re.split(r"[,\s]+", " ".join(parts)) if t]
    else:
        keys = [t.strip() for t in m.group(2).split(",")]
    if not keys or not all(AGE_KEY.fullmatch(k) for k in keys) or len(set(keys)) != len(keys):
        fail("the rule's `age:` is not a list of distinct age public keys")

    if args.op == "show":
        print(",".join(keys))
        return 0
    if args.op == "add":
        if args.new in keys:
            fail("the new key is already in this rule (the step was already done)")
        if keys != [args.old]:
            fail("the rule must list exactly the old key before phase A (it lists another recipient too, or not the old key)")
        new_keys = keys + [args.new]
    elif args.op == "remove":
        if sorted(keys) != sorted([args.old, args.new]):
            fail("the rule must list exactly the old and the new key before phase B (phase A first, and no other recipient)")
        new_keys = [k for k in keys if k != args.old]
    else:  # set
        if sorted(keys) != sorted(lists["--from"]):
            fail("the rule does not list exactly the --from keys (a recipient is missing or extra, or the step was already done)")
        new_keys = lists["--to"]

    eol = lines[j][len(lines[j].rstrip("\r\n")):]
    if folded:
        pad = " " * (body_indent if body_indent is not None else (len(lines[j]) - len(lines[j].lstrip()) + 2))
        lines[body_start:body_end] = [pad + k + ("," if n < len(new_keys) - 1 else "") + eol for n, k in enumerate(new_keys)]
    else:
        lines[j] = m.group(1) + ",".join(new_keys) + m.group(3) + eol
    with open(args.file, "w", encoding="utf-8", newline="") as fh:
        fh.write("".join(lines))
    print(f"{args.op}: rule {args.rule!r} now lists {len(new_keys)} recipient(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
