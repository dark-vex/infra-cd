#!/usr/bin/env python3
"""Tests for scripts/sops-rekey-phase.sh (CODE-139), with the real sops and age and DISPOSABLE keys.

Each case builds a throwaway git repository that holds copies of the scripts, a .sops.yaml with the real
rule strings and SOPS files at the real stack paths. Skipped when sops or age-keygen is not installed (the
CI runner has neither, the owner's machine has both). No real key, no secret, no network.
Run: python3 .github/scripts/test_sops_rekey_phase.py
"""
import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HAVE = shutil.which("sops") and shutil.which("age-keygen")
RULE = {
    "netbox": r"terraform/netbox/secrets\.sops\.yaml$",
    "aws": r"terraform/aws/secrets\.sops\.yaml$",
    "backblaze": r"terraform/backblaze/secrets\.sops\.yaml$",
}
FILE = {n: f"terraform/{n}/secrets.sops.yaml" for n in RULE}


def sh(*cmd, cwd=None, env=None, check=True):
    r = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd, env=env)
    if check and r.returncode != 0:
        raise AssertionError(f"{cmd}: {r.stderr}{r.stdout}")
    return r


def gen(path):
    sh("age-keygen", "-o", path)
    return sh("age-keygen", "-y", path).stdout.strip()


@unittest.skipUnless(HAVE, "sops and age-keygen are not installed")
class Phase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = os.path.join(self.tmp.name, "repo")
        self.K = os.path.join(self.tmp.name, "keys")
        os.makedirs(self.K, mode=0o700)
        os.makedirs(os.path.join(self.repo, "scripts"))
        os.makedirs(os.path.join(self.repo, ".github", "scripts"))
        for f in ("sops-rekey-phase.sh", "sops-rekey-stacks.sh", "sops-rekey-rules.py", "sops-rekey-verify.sh"):
            shutil.copy(os.path.join(ROOT, "scripts", f), os.path.join(self.repo, "scripts", f))
        shutil.copy(os.path.join(ROOT, ".github", "scripts", "check-sops-recipients.py"), os.path.join(self.repo, ".github", "scripts"))
        sh("git", "init", "-q", "-b", "trunk", self.repo)
        # netbox has its own key, aws and backblaze share one (the situation of the real repository)
        self.pub = {}
        self.pub["netbox"] = gen(os.path.join(self.K, "netbox-old.txt"))
        self.pub["aws"] = gen(os.path.join(self.K, "aws-old.txt"))
        shutil.copy(os.path.join(self.K, "aws-old.txt"), os.path.join(self.K, "backblaze-old.txt"))
        rules = "creation_rules:\n"
        for n in RULE:
            key = self.pub["netbox"] if n == "netbox" else self.pub["aws"]
            rules += f"  - path_regex: {RULE[n]}\n    age: {key}\n"
        self.write(".sops.yaml", rules)
        self.write(".sops-retired-recipients", "# none\n")
        for n in RULE:
            self.write(FILE[n], f"token: fake-{n}\n")
            key = self.pub["netbox"] if n == "netbox" else self.pub["aws"]
            sh("sops", "-e", "--age", key, "-i", FILE[n], cwd=self.repo)
        self.commit("base")
        sh("git", "switch", "-q", "-c", "work", cwd=self.repo)  # the script refuses to run on main
        for n in RULE:
            self.pub[n + "-new"] = gen(os.path.join(self.K, f"{n}-new.txt"))

    def write(self, rel, text):
        p = os.path.join(self.repo, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as fh:
            fh.write(text)

    def commit(self, msg):
        sh("git", "add", "-A", "-f", cwd=self.repo)
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
        sh("git", "-c", "commit.gpgsign=false", "commit", "-qm", msg, cwd=self.repo, env=env)
        sh("git", "update-ref", "refs/remotes/origin/main", "HEAD", cwd=self.repo)

    def phase(self, ph, stack, check=True, env_k=True):
        # sops stamps lastmodified to the second; a real base commit is never in the same second as the
        # rotation, and the `rotated` proof compares the two
        time.sleep(1.1)
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        if env_k:
            env["K"] = self.K
        else:
            env.pop("K", None)
        return sh("bash", "scripts/sops-rekey-phase.sh", ph, stack, cwd=self.repo, env=env, check=check)

    def state(self):
        return sh("git", "diff", "HEAD", cwd=self.repo).stdout

    def rule_keys(self, stack):
        return sh("python3", "scripts/sops-rekey-rules.py", "show", "--rule", RULE[stack], cwd=self.repo).stdout.strip().split(",")

    def decrypts(self, stack, key):
        r = sh("bash", "scripts/sops-rekey-verify.sh", "decrypt", "ok", os.path.join(self.K, key), FILE[stack], cwd=self.repo, check=False)
        return r.returncode == 0

    # ---- the happy path
    def test_phase_a_then_b_netbox(self):
        r = self.phase("a", "netbox")
        self.assertIn("OK: phase a of netbox", r.stdout)
        self.assertEqual(sorted(self.rule_keys("netbox")), sorted([self.pub["netbox"], self.pub["netbox-new"]]))
        self.assertTrue(self.decrypts("netbox", "netbox-old.txt") and self.decrypts("netbox", "netbox-new.txt"))
        self.commit("A")
        r = self.phase("b", "netbox")
        self.assertIn("OK: phase b of netbox", r.stdout)
        self.assertEqual(self.rule_keys("netbox"), [self.pub["netbox-new"]])
        self.assertFalse(self.decrypts("netbox", "netbox-old.txt"))
        self.assertTrue(self.decrypts("netbox", "netbox-new.txt"))

    def test_the_output_never_contains_key_material(self):
        out = self.phase("a", "netbox")
        for text in (out.stdout, out.stderr):
            self.assertIsNone(re.search("".join(["AGE-SECRET", "-KEY-1[A-Z0-9]{50,}"]), text))
            self.assertNotIn(self.pub["netbox-new"], text)

    # ---- safe to run again, resumable
    def test_running_a_phase_twice_changes_nothing_more(self):
        self.phase("a", "netbox")
        first = self.state()
        self.phase("a", "netbox")
        self.assertEqual(self.state(), first)
        recips = sh("grep", "-c", "recipient:", FILE["netbox"], cwd=self.repo).stdout.strip()
        self.assertEqual(recips, "2")

    def test_phase_b_twice_changes_nothing_more(self):
        self.phase("a", "netbox")
        self.commit("A")
        self.phase("b", "netbox")
        first = self.state()
        self.commit("B")
        r = self.phase("b", "netbox")
        self.assertIn("already merged", r.stdout)
        self.assertEqual(self.state(), "")
        self.assertTrue(first)

    def test_a_phase_that_did_nothing_in_this_branch_is_not_certified(self):
        # the proof must not pass just because the base differs: with the OLD state still in the file,
        # phase B has to refuse, never to say "already merged"
        r = self.phase("b", "netbox", check=False)
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("already merged", r.stdout)

    def test_resume_after_the_rule_was_edited_but_the_file_not(self):
        sh("python3", "scripts/sops-rekey-rules.py", "add", "--rule", RULE["netbox"], "--old", self.pub["netbox"], "--new", self.pub["netbox-new"], cwd=self.repo)
        r = self.phase("a", "netbox")
        self.assertIn("rule already lists old and new", r.stdout)
        self.assertTrue(self.decrypts("netbox", "netbox-new.txt"))

    def test_resume_after_the_file_was_rotated_but_the_rule_not(self):
        time.sleep(1.1)
        sh("sops", "rotate", "-i", "--add-age", self.pub["netbox-new"], FILE["netbox"], cwd=self.repo,
           env=dict(os.environ, SOPS_AGE_KEY_FILE=os.path.join(self.K, "netbox-old.txt")))
        r = self.phase("a", "netbox")
        self.assertIn("already has the new recipient", r.stdout)
        self.assertEqual(sorted(self.rule_keys("netbox")), sorted([self.pub["netbox"], self.pub["netbox-new"]]))

    # ---- refusals leave the repository untouched
    def test_wrong_old_key_is_refused(self):
        os.remove(os.path.join(self.K, "netbox-old.txt"))
        gen(os.path.join(self.K, "netbox-old.txt"))  # a key that is not the recipient
        before = self.state()
        r = self.phase("a", "netbox", check=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("not a recipient", r.stderr)
        self.assertEqual(self.state(), before)

    def test_phase_b_before_phase_a_is_refused(self):
        r = self.phase("b", "netbox", check=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("phase A first", r.stderr)
        self.assertEqual(self.state(), "")

    def test_a_third_recipient_in_the_rule_is_refused_and_nothing_is_rotated(self):
        third = gen(os.path.join(self.tmp.name, "third.txt"))
        rules = open(os.path.join(self.repo, ".sops.yaml")).read().replace(f"age: {self.pub['netbox']}", f"age: {self.pub['netbox']},{third}", 1)
        self.write(".sops.yaml", rules)
        before = self.state()
        r = self.phase("a", "netbox", check=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("exactly the old key", r.stderr)
        self.assertEqual(self.state(), before)

    def test_missing_key_file_missing_k_and_two_keys_in_one_file(self):
        os.remove(os.path.join(self.K, "netbox-new.txt"))
        r = self.phase("a", "netbox", check=False)
        self.assertEqual((r.returncode, "key file not found" in r.stderr), (1, True))
        gen(os.path.join(self.K, "netbox-new.txt"))
        with open(os.path.join(self.K, "netbox-new.txt"), "a") as fh:
            fh.write(open(os.path.join(self.K, "netbox-old.txt")).read())
        r = self.phase("a", "netbox", check=False)
        self.assertEqual((r.returncode, "exactly one private key" in r.stderr), (1, True))
        r = self.phase("a", "netbox", check=False, env_k=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.state(), "")

    def test_unknown_stack_and_bad_usage(self):
        self.assertEqual(self.phase("a", "nope", check=False).returncode, 1)
        self.assertEqual(sh("bash", "scripts/sops-rekey-phase.sh", "x", "netbox", cwd=self.repo, env=dict(os.environ, K=self.K), check=False).returncode, 2)

    # ---- the preconditions, all hard
    def test_main_and_detached_head_are_refused(self):
        sh("git", "switch", "-q", "-c", "main", cwd=self.repo)
        r = self.phase("a", "netbox", check=False)
        self.assertEqual((r.returncode, "you are on main" in r.stderr), (1, True))
        sh("git", "checkout", "-q", "--detach", cwd=self.repo)
        r = self.phase("a", "netbox", check=False)
        self.assertEqual((r.returncode, "detached" in r.stderr), (1, True))
        self.assertEqual(self.state(), "")

    def test_a_branch_that_does_not_contain_the_base_is_refused(self):
        sh("git", "switch", "-q", "--orphan", "stranger", cwd=self.repo)
        self.write("x", "x\n")
        self.commit("elsewhere")   # origin/main now points at a commit that is not an ancestor of work
        sh("git", "switch", "-q", "work", cwd=self.repo)
        r = self.phase("a", "netbox", check=False)
        self.assertEqual((r.returncode, "does not contain" in r.stderr), (1, True))

    def test_unrelated_and_untracked_changes_are_refused(self):
        self.write("README.md", "dirty\n")
        r = self.phase("a", "netbox", check=False)
        self.assertEqual((r.returncode, "unexpected change" in r.stderr), (1, True))
        os.remove(os.path.join(self.repo, "README.md"))
        self.write("notes.txt", "x\n")
        r = self.phase("a", "netbox", check=False)
        self.assertEqual((r.returncode, "unexpected change" in r.stderr), (1, True))

    def test_phase_b_needs_a_base_that_has_phase_a(self):
        self.phase("a", "netbox")          # phase A is in the working tree, NOT in the base
        sh("git", "add", "-A", "-f", cwd=self.repo)
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
        sh("git", "-c", "commit.gpgsign=false", "commit", "-qm", "A on the branch only", cwd=self.repo, env=env)
        r = self.phase("b", "netbox", check=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("does not have phase A", r.stderr)

    def test_a_relative_key_directory_works_from_a_subdirectory(self):
        time.sleep(1.1)  # lastmodified is stamped to the second
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", K=os.path.relpath(self.K, os.path.join(self.repo, "scripts")))
        r = sh("bash", "sops-rekey-phase.sh", "a", "netbox", cwd=os.path.join(self.repo, "scripts"), env=env)
        self.assertIn("OK: phase a of netbox", r.stdout)

    # ---- the hole the reviewers found: a data key that was never replaced must not be certified
    def test_phase_b_replaces_the_data_key_when_the_old_recipient_was_removed_without_rotating(self):
        self.phase("a", "netbox")
        self.commit("A")
        # simulate `sops updatekeys`: the old recipient is dropped, the data key is kept
        sh("python3", "scripts/sops-rekey-rules.py", "remove", "--rule", RULE["netbox"], "--old", self.pub["netbox"], "--new", self.pub["netbox-new"], cwd=self.repo)
        sh("sops", "updatekeys", "-y", FILE["netbox"], cwd=self.repo, env=dict(os.environ, SOPS_AGE_KEY_FILE=os.path.join(self.K, "netbox-new.txt")))
        self.assertNotIn(self.pub["netbox"], open(os.path.join(self.repo, FILE["netbox"])).read())
        mac_before = sh("grep", "mac:", FILE["netbox"], cwd=self.repo).stdout
        r = self.phase("b", "netbox")
        self.assertIn("data key was replaced again", r.stdout)
        self.assertNotEqual(sh("grep", "mac:", FILE["netbox"], cwd=self.repo).stdout, mac_before)
        self.assertFalse(self.decrypts("netbox", "netbox-old.txt"))

    # ---- the aws and backblaze split: one old key, two new keys, one rule at a time
    def test_split_of_the_shared_key(self):
        self.phase("a", "aws")
        self.assertEqual(self.rule_keys("backblaze"), [self.pub["aws"]], "backblaze's rule must be untouched by aws's phase A")
        self.phase("a", "backblaze")
        self.assertIn(self.pub["backblaze-new"], self.rule_keys("backblaze"))
        self.assertNotIn(self.pub["backblaze-new"], self.rule_keys("aws"))
        self.commit("A")
        self.phase("b", "aws")
        self.assertEqual(self.rule_keys("aws"), [self.pub["aws-new"]])
        self.assertEqual(sorted(self.rule_keys("backblaze")), sorted([self.pub["aws"], self.pub["backblaze-new"]]), "backblaze keeps the old key until its own phase B")
        self.commit("B-aws")
        self.phase("b", "backblaze")
        self.assertEqual(self.rule_keys("backblaze"), [self.pub["backblaze-new"]])
        # the two stacks now have different keys, and neither new key opens the other file
        self.assertFalse(self.decrypts("aws", "backblaze-new.txt"))
        self.assertFalse(self.decrypts("backblaze", "aws-new.txt"))


if __name__ == "__main__":
    unittest.main(verbosity=1)
