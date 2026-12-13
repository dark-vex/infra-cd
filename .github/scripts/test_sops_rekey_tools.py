#!/usr/bin/env python3
"""Tests for scripts/sops-rekey-stacks.sh and scripts/sops-rekey-rules.py (CODE-139).

The stack table is checked against the real repository so that it cannot drift from .sops.yaml, the
tracked SOPS files, the workflows and the state backends; the rule editor is checked on temp files.
No key, no secret, no network. Run from anywhere: python3 .github/scripts/test_sops_rekey_tools.py
"""
import os
import re
import subprocess
import sys
import tempfile
import unittest

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
STACKS = os.path.join(ROOT, "scripts", "sops-rekey-stacks.sh")
RULES = os.path.join(ROOT, "scripts", "sops-rekey-rules.py")
SOPS_NAME = re.compile(r"\.sops\.(yaml|yml|json)$")


def read(path, newline=None):
    with open(path, newline=newline) as fh:
        return fh.read()


def run(*cmd, cwd=None):
    return subprocess.run(cmd, capture_output=True, text=True, cwd=cwd)


def table():
    names = run("bash", STACKS, "list").stdout.split()
    rows = {}
    for n in names:
        out = run("bash", STACKS, "show", n).stdout.rstrip("\n")
        rows[n] = out.split("\t")
    return rows


def recipients_of(path):
    doc = yaml.safe_load(read(os.path.join(ROOT, path)))
    return sorted(e["recipient"] for e in doc["sops"]["age"])


def tracked(prefix):
    out = run("git", "ls-files", "-s", "-z", "--", prefix, cwd=ROOT).stdout
    files = {}
    for rec in out.split("\0"):
        if rec:
            meta, _, path = rec.partition("\t")
            files[path] = meta.split()[0]
    return files


class StackTable(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = table()
        cls.rules = yaml.safe_load(read(os.path.join(ROOT, ".sops.yaml")))["creation_rules"]

    def test_every_row_has_five_fields(self):
        self.assertTrue(self.rows)
        for name, f in self.rows.items():
            self.assertEqual(len(f), 5, name)
            self.assertTrue(all(f), name)

    def test_the_table_lists_exactly_the_tracked_terraform_sops_files(self):
        regular = {p for p, m in tracked("terraform").items() if SOPS_NAME.search(p) and m in ("100644", "100755")}
        in_table = {f[1] for f in self.rows.values()}
        self.assertEqual(in_table, regular, "a Terraform SOPS file is missing from, or extra in, scripts/sops-rekey-stacks.sh")

    def test_each_rule_is_in_sops_yaml_once_and_is_the_first_match_of_its_file(self):
        text = read(os.path.join(ROOT, ".sops.yaml"))
        for name, (rule, path, *_rest) in self.rows.items():
            self.assertEqual(len(re.findall(r"(?m)^\s*-\s+path_regex:\s*" + re.escape(rule) + r"\s*$", text)), 1, name)
            first = next(r["path_regex"] for r in self.rules if re.search(r["path_regex"], path))
            self.assertEqual(first, rule, f"{name}: another rule matches {path} first")

    def test_each_workflow_exists_and_runs_every_sops_job_in_terraform_prod(self):
        for name, (_r, _p, secret, wf, *_rest) in self.rows.items():
            doc = yaml.safe_load(read(os.path.join(ROOT, ".github", "workflows", wf)))
            used = False
            for job_name, job in doc["jobs"].items():
                if "SOPS_AGE_KEY_" in yaml.dump(job):
                    used = True
                    self.assertEqual(job.get("environment"), "terraform-prod", f"{name}: job {job_name} of {wf}")
            self.assertTrue(used, f"{name}: {wf} reads no SOPS_AGE_KEY_ secret")

    def test_the_secret_of_each_row_is_the_one_the_workflow_reads(self):
        shared = {}
        for name, f in self.rows.items():
            shared.setdefault(tuple(recipients_of(f[1])), []).append(name)
        for name, (_r, path, secret, wf, *_rest) in self.rows.items():
            text = read(os.path.join(ROOT, ".github", "workflows", wf))
            ok = f"secrets.{secret}" in text
            # While two stacks still share one recipient, the second may read the first one's secret
            # (aws and backblaze before the split). The exception disappears with the sharing.
            if not ok and len(shared[tuple(recipients_of(path))]) > 1:
                ok = any(f"secrets.{self.rows[o][2]}" in text for o in shared[tuple(recipients_of(path))] if o != name)
            self.assertTrue(ok, f"{name}: {wf} does not read {secret}")

    def test_no_terraform_workflow_reads_a_sops_secret_that_the_table_does_not_know(self):
        known = {f[2] for f in self.rows.values()}
        wf_dir = os.path.join(ROOT, ".github", "workflows")
        for wf in sorted(os.listdir(wf_dir)):
            if wf.startswith("terraform-") and wf.endswith(".yml"):
                for s in set(re.findall(r"secrets\.(SOPS_AGE_KEY_[A-Z0-9_]+)", read(os.path.join(wf_dir, wf)))):
                    self.assertIn(s, known, f"{wf} reads {s}, which is not in scripts/sops-rekey-stacks.sh")

    def test_the_backend_column_matches_the_stack_code(self):
        for name, (_r, path, _s, _w, backend) in self.rows.items():
            d = os.path.dirname(path)
            tf = "".join(read(os.path.join(ROOT, d, f)) for f in sorted(os.listdir(os.path.join(ROOT, d))) if f.endswith(".tf"))
            tf = re.sub(r"(?m)^\s*(#|//).*$", "", re.sub(r"/\*.*?\*/", "", tf, flags=re.S))  # a commented-out backend does not count
            if re.search(r'backend\s+"s3"', tf):
                actual = "s3"
            elif re.search(r"\bcloud\s*\{", tf):
                actual = "hcp"
            else:
                actual = "other"
            self.assertEqual(backend, actual, f"{name}: update the backend column of scripts/sops-rekey-stacks.sh when a stack moves")

    def test_the_workflows_of_the_listed_stacks_exist_in_the_state_the_runbook_assumes(self):
        # facts the runbook relies on: the secrets are read inside terraform-prod (checked above) and every
        # row names an existing workflow file
        for name, f in self.rows.items():
            self.assertTrue(os.path.exists(os.path.join(ROOT, ".github", "workflows", f[3])), name)

    def test_unknown_stack_and_usage(self):
        self.assertEqual(run("bash", STACKS, "show", "nope").returncode, 2)
        self.assertEqual(run("bash", STACKS).returncode, 2)


def key(n):
    return "age1" + (str(n) * 58)[:58].replace("0", "q")


A, B, C = key(1), key(2), key(3)
SHARED = f"""# header comment {A}
creation_rules:
  # aws
  - path_regex: terraform/aws/secrets\\.sops\\.yaml$
    age: {A}

  # backblaze shares the aws key
  - path_regex: terraform/backblaze/secrets\\.sops\\.yaml$
    age: {A}
  - path_regex: terraform/x/secrets\\.sops\\.yaml$
    age: {C}
    encrypted_regex: ^(data)$
"""
AWS = r"terraform/aws/secrets\.sops\.yaml$"
BB = r"terraform/backblaze/secrets\.sops\.yaml$"


class RuleEditor(unittest.TestCase):
    def edit(self, text, *args):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        p = os.path.join(d.name, ".sops.yaml")
        with open(p, "w", newline="") as fh:
            fh.write(text)
        r = run(sys.executable, RULES, *args, "--file", p)
        return r, read(p, newline="")

    def test_add_changes_only_the_named_rule_of_a_shared_key(self):
        r, out = self.edit(SHARED, "add", "--rule", AWS, "--old", A, "--new", B)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(out, SHARED.replace(f"    age: {A}\n\n  # backblaze", f"    age: {A},{B}\n\n  # backblaze", 1))
        self.assertEqual(out.count(B), 1)

    def test_add_then_remove_round_trips_and_keeps_everything_else(self):
        r, mid = self.edit(SHARED, "add", "--rule", BB, "--old", A, "--new", B)
        self.assertEqual(r.returncode, 0, r.stderr)
        r, back = self.edit(mid, "remove", "--rule", BB, "--old", A, "--new", B)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(back, SHARED.replace(f"terraform/backblaze/secrets\\.sops\\.yaml$\n    age: {A}", f"terraform/backblaze/secrets\\.sops\\.yaml$\n    age: {B}", 1))

    def test_a_second_add_is_refused_and_writes_nothing(self):
        _, once = self.edit(SHARED, "add", "--rule", AWS, "--old", A, "--new", B)
        r, twice = self.edit(once, "add", "--rule", AWS, "--old", A, "--new", B)
        self.assertEqual(r.returncode, 1)
        self.assertIn("already", r.stderr)
        self.assertEqual(twice, once)

    def test_remove_needs_both_keys(self):
        r, out = self.edit(SHARED, "remove", "--rule", AWS, "--old", A, "--new", B)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(out, SHARED)

    def test_old_key_must_be_in_the_rule(self):
        r, out = self.edit(SHARED, "add", "--rule", r"terraform/x/secrets\.sops\.yaml$", "--old", A, "--new", B)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(out, SHARED)

    def test_unknown_and_duplicate_rules_are_refused(self):
        r, _ = self.edit(SHARED, "add", "--rule", r"terraform/nope/secrets\.sops\.yaml$", "--old", A, "--new", B)
        self.assertEqual(r.returncode, 1)
        dup = SHARED + f"  - path_regex: {AWS}\n    age: {A}\n"
        r, out = self.edit(dup, "add", "--rule", AWS, "--old", A, "--new", B)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(out, dup)

    def test_folded_scalar_is_refused(self):
        folded = f"creation_rules:\n  - path_regex: {AWS}\n    age: >-\n      {A},\n      {C}\n"
        r, out = self.edit(folded, "add", "--rule", AWS, "--old", A, "--new", B)
        self.assertEqual(r.returncode, 1)
        self.assertIn("single-line", r.stderr)
        self.assertEqual(out, folded)

    def test_bad_keys_and_same_key_are_usage_errors(self):
        self.assertEqual(self.edit(SHARED, "add", "--rule", AWS, "--old", "nope", "--new", B)[0].returncode, 2)
        self.assertEqual(self.edit(SHARED, "add", "--rule", AWS, "--old", A, "--new", A)[0].returncode, 2)

    def test_crlf_line_endings_are_preserved(self):
        crlf = SHARED.replace("\n", "\r\n")
        r, out = self.edit(crlf, "add", "--rule", AWS, "--old", A, "--new", B)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(out, crlf.replace(f"    age: {A}\r\n\r\n  # backblaze", f"    age: {A},{B}\r\n\r\n  # backblaze", 1))

    def test_rule_with_other_fields_after_age(self):
        r, out = self.edit(SHARED, "add", "--rule", r"terraform/x/secrets\.sops\.yaml$", "--old", C, "--new", B)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"    age: {C},{B}\n    encrypted_regex: ^(data)$\n", out)

    def test_the_real_file_can_be_edited_rule_by_rule(self):
        real = read(os.path.join(ROOT, ".sops.yaml"), newline="")
        rules = yaml.safe_load(real)["creation_rules"]
        # any Terraform rule with exactly one single-line key works, whatever phase the repo is in
        single = [r for r in rules if r["path_regex"].startswith("terraform/") and re.fullmatch(r"age1[a-z0-9]{58}", str(r["age"]).strip())]
        self.assertTrue(single, "no single-key Terraform rule left to test with")
        target = single[0]
        old = str(target["age"]).strip()
        r, out = self.edit(real, "add", "--rule", target["path_regex"], "--old", old, "--new", B)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(out.count(B), 1)
        self.assertEqual(len([l for l in out.splitlines() if B in l]), 1)
        # any other rule that shares the same key must be untouched
        for r2 in yaml.safe_load(out)["creation_rules"]:
            if r2["path_regex"] != target["path_regex"] and str(r2["age"]).strip() == old:
                self.assertNotIn(B, str(r2["age"]))

    def test_add_refuses_a_rule_that_carries_a_third_recipient(self):
        text = f"creation_rules:\n  - path_regex: {AWS}\n    age: {A},{C}\n"
        r, out = self.edit(text, "add", "--rule", AWS, "--old", A, "--new", B)
        self.assertEqual(r.returncode, 1)
        self.assertIn("exactly", r.stderr)
        self.assertEqual(out, text)

    def test_remove_refuses_a_rule_that_carries_a_third_recipient(self):
        text = f"creation_rules:\n  - path_regex: {AWS}\n    age: {C},{A},{B}\n"
        r, out = self.edit(text, "remove", "--rule", AWS, "--old", A, "--new", B)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(out, text)

    def test_show_prints_the_recipients_and_changes_nothing(self):
        text = f"creation_rules:\n  - path_regex: {AWS}\n    age: {A},{B}\n"
        r, out = self.edit(text, "show", "--rule", AWS)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), f"{A},{B}")
        self.assertEqual(out, text)

    def test_an_unreadable_file_is_a_clean_error(self):
        r = run(sys.executable, RULES, "show", "--rule", AWS, "--file", "/no/such/.sops.yaml")
        self.assertEqual(r.returncode, 2)
        self.assertNotIn("Traceback", r.stderr)

    def test_a_rule_at_column_zero_ends_before_a_top_level_key(self):
        text = f"creation_rules:\n- path_regex: {AWS}\n  age: {A}\nstores:\n  age: {C}\n"
        r, out = self.edit(text, "add", "--rule", AWS, "--old", A, "--new", B)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"stores:\n  age: {C}\n", out)


if __name__ == "__main__":
    unittest.main(verbosity=1)
