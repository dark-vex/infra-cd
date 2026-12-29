#!/usr/bin/env python3
"""Tests for scripts/sops-rekey-area.py (CODE-139, Ansible area).

TestRealRepository checks the areas table against the real repository (no sops needed). TestAreaPhases runs
the real sops and age with DISPOSABLE keys in throwaway git repositories that use the real rule shapes (the
folded two-recipient Zabbix rule and the shared single-key rule) and symlink aliases; it is skipped where
sops or age-keygen is missing. No real key, no secret, no network.
Run: python3 .github/scripts/test_sops_rekey_area.py
"""
import importlib.util
import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HAVE = shutil.which("sops") and shutil.which("age-keygen")


def load_module():
    spec = importlib.util.spec_from_file_location("area", os.path.join(ROOT, "scripts", "sops-rekey-area.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def sh(*cmd, cwd=None, env=None, check=True):
    r = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd, env=env)
    if check and r.returncode != 0:
        raise AssertionError(f"{cmd}: {r.stderr}{r.stdout}")
    return r


class TestRealRepository(unittest.TestCase):
    """The table of the script against .sops.yaml and the tracked files of this repository."""

    @classmethod
    def setUpClass(cls):
        cls.mod = load_module()
        with open(os.path.join(ROOT, ".sops.yaml")) as fh:
            cls.rules = yaml.safe_load(fh)["creation_rules"]
        out = sh("git", "ls-files", "-s", "-z", "--", "ansible", cwd=ROOT).stdout
        cls.ents = {}
        for rec in out.split("\0"):
            if rec:
                meta, _, p = rec.partition("\t")
                cls.ents[p] = meta.split()[0]
        cls.regexes = [r["path_regex"] for r in cls.rules]

    def files(self, area):
        return self.mod.area_files(area, self.ents, self.regexes)

    def test_each_area_rule_is_a_rule_of_sops_yaml(self):
        for name, spec in self.mod.AREAS.items():
            self.assertEqual(self.regexes.count(spec["rule"]), 1, name)

    def test_the_areas_cover_every_regular_ansible_sops_file_exactly_once(self):
        regular = {p for p, m in self.ents.items() if m in ("100644", "100755") and re.search(r"\.sops\.(yaml|yml|json)$", p)}
        a, b, c = set(self.files("ansible-conn")), set(self.files("ansible-zabbix")), set(self.files("ansible-ops"))
        self.assertFalse(a & b or a & c or b & c)
        self.assertTrue(c and all(re.match(r"ansible/[a-z0-9-]+(/[a-z0-9-]+)?/host_vars/[A-Za-z0-9-]+\.sops\.yaml$", p) for p in c), c)
        self.assertEqual(a | b | c, regular, "an ansible SOPS file maps to no area: update scripts/sops-rekey-area.py and the runbook")

    def test_the_zabbix_area_is_the_seven_files_of_the_narrow_rule(self):
        z = self.files("ansible-zabbix")
        self.assertEqual(len(z), 7, z)
        self.assertTrue(all(p.startswith(("ansible/zabbix-agent/", "ansible/zabbix-hosts/")) for p in z))

    def test_symlink_aliases_are_never_in_an_area(self):
        links = {p for p, m in self.ents.items() if m == "120000" and re.search(r"\.sops\.(yaml|yml|json)$", p)}
        self.assertTrue(links)
        for area in self.mod.AREAS:
            self.assertFalse(set(self.files(area)) & links)

    def test_the_owner_keys_are_shared_and_the_awx_keys_are_only_in_the_zabbix_rule(self):
        # true before, during (phase A: 2 and 4 recipients) and after (1 and 2) the re-key
        by = {r["path_regex"]: [k.strip() for k in re.split(r"[,\s]+", str(r["age"])) if k.strip()] for r in self.rules}
        conn = by[self.mod.AREAS["ansible-conn"]["rule"]]
        zab = by[self.mod.AREAS["ansible-zabbix"]["rule"]]
        self.assertIn(len(conn), (1, 2))
        self.assertIn(len(zab), (2, 4))
        self.assertTrue(set(conn) < set(zab), "every owner key of the connection rule must also be a recipient of the Zabbix rule")
        awx_only = set(zab) - set(conn)
        self.assertEqual(len(awx_only), len(zab) - len(conn))
        for k in awx_only:
            self.assertEqual(sum(r.count(k) for r in by.values()), 1, "an AWX key must be in exactly one rule")

    def test_the_stem_lists_match_the_recipient_counts(self):
        self.assertEqual((len(self.mod.AREAS["ansible-conn"]["old"]), len(self.mod.AREAS["ansible-zabbix"]["old"])), (1, 2))
        self.assertEqual(self.mod.AREAS["ansible-zabbix"]["new"], ["ansible-new", "awx-new"])
        ops = self.mod.AREAS["ansible-ops"]
        self.assertEqual((ops["old"], ops["new"], ops["keep"]), (["ansible-old"], ["ansible-new"], ["awx-ops"]))

    def test_the_ops_key_is_only_in_the_ops_rule_and_the_owner_key_is_there_too(self):
        by = {r["path_regex"]: [k.strip() for k in re.split(r"[,\s]+", str(r["age"])) if k.strip()] for r in self.rules}
        ops = by[self.mod.AREAS["ansible-ops"]["rule"]]
        conn = by[self.mod.AREAS["ansible-conn"]["rule"]]
        self.assertEqual(len(ops), len(conn) + 1)
        self.assertTrue(set(conn) <= set(ops))
        (ops_only,) = set(ops) - set(conn)
        self.assertEqual(sum(r.count(ops_only) for r in by.values()), 1, "the ops key must be in exactly one rule")


def keygen(path):
    # age 1.3+ makes a post-quantum key unless asked for a classic one; older versions have no such flag
    if sh("age-keygen", "-pq=false", "-o", path, check=False).returncode != 0:
        sh("age-keygen", "-o", path)
    return sh("age-keygen", "-y", path).stdout.strip()


ZABBIX_FILES = [
    "ansible/zabbix-agent/group_vars/all.sops.yaml",
    "ansible/zabbix-agent/group_vars/sites_one.sops.yaml",
    "ansible/zabbix-agent/group_vars/tags_active.sops.yaml",
    "ansible/zabbix-agent/secrets/tls-psk.sops.yaml",
    "ansible/zabbix-hosts/host_vars/zabbix_server.sops.yaml",
]
CONN_FILES = [  # files that stay under the shared connection rule
    "ansible/awx-zabbix-bootstrap/host_vars/localhost.sops.yaml",
    "ansible/iredmail/iredapd/iredapd-data.sops.yaml",
    "ansible/graylog-cert-renewal/host_vars/graylog.sops.yaml",
]
OPS_FILES = [  # roles named in the ops rule (several, to prove the alternation, not one path)
    "ansible/graylog/host_vars/h1.sops.yaml",
    "ansible/haproxy/host_vars/h2.sops.yaml",
    "ansible/pve-host-netmon/host_vars/h3.sops.yaml",
]
ALIASES = {  # alias -> target, as in the real tree
    "ansible/awx-guest-access/group_vars/all.sops.yaml": "../../zabbix-agent/group_vars/all.sops.yaml",
    "ansible/graylog-alerting/host_vars/graylog.sops.yaml": "../../graylog-cert-renewal/host_vars/graylog.sops.yaml",
}


@unittest.skipUnless(HAVE, "sops and age-keygen are not installed")
class TestAreaPhases(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = os.path.join(self.tmp.name, "repo")
        self.K = os.path.join(self.tmp.name, "keys")
        os.makedirs(self.K, mode=0o700)
        os.makedirs(os.path.join(self.repo, "scripts"))
        os.makedirs(os.path.join(self.repo, ".github", "scripts"))
        for f in ("sops-rekey-area.py", "sops-rekey-rules.py", "sops-rekey-verify.sh"):
            shutil.copy(os.path.join(ROOT, "scripts", f), os.path.join(self.repo, "scripts", f))
        shutil.copy(os.path.join(ROOT, ".github", "scripts", "check-sops-recipients.py"), os.path.join(self.repo, ".github", "scripts"))
        mod = load_module()
        self.zrule = mod.AREAS["ansible-zabbix"]["rule"]
        self.crule = mod.AREAS["ansible-conn"]["rule"]
        self.orule = mod.AREAS["ansible-ops"]["rule"]
        sh("git", "init", "-q", "-b", "trunk", self.repo)
        self.pub = {}
        for stem in ("ansible-old", "awx-old", "ansible-new", "awx-new", "awx-ops"):
            self.pub[stem] = keygen(os.path.join(self.K, f"{stem}.txt"))
        o, w = self.pub["ansible-old"], self.pub["awx-old"]
        ops = self.pub["awx-ops"]
        self.write(".sops.yaml", f"creation_rules:\n  - path_regex: {self.zrule}\n    age: >-\n      {o},\n      {w}\n\n  - path_regex: {self.orule}\n    age: >-\n      {o},\n      {ops}\n\n  - path_regex: {self.crule}\n    age: {o}\n")
        self.write(".sops-retired-recipients", "# none\n")
        for p in ZABBIX_FILES:
            self.write(p, f"token: fake-{os.path.basename(p)}\n")
            sh("sops", "-e", "--age", f"{o},{w}", "-i", p, cwd=self.repo)
        for p in CONN_FILES:
            self.write(p, f"ansible_host: fake-{os.path.basename(p)}\n")
            sh("sops", "-e", "--age", o, "-i", p, cwd=self.repo)
        for p in OPS_FILES:
            self.write(p, f"ansible_host: fake-{os.path.basename(p)}\n")
            sh("sops", "-e", "--age", f"{o},{ops}", "-i", p, cwd=self.repo)
        for alias, target in ALIASES.items():
            os.makedirs(os.path.dirname(os.path.join(self.repo, alias)), exist_ok=True)
            os.symlink(target, os.path.join(self.repo, alias))
        self.commit("base")
        sh("git", "switch", "-q", "-c", "work", cwd=self.repo)

    # ---- helpers
    def write(self, rel, text):
        p = os.path.join(self.repo, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as fh:
            fh.write(text)

    def commit_branch(self, msg):
        sh("git", "add", "-A", "-f", cwd=self.repo)
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
        sh("git", "-c", "commit.gpgsign=false", "commit", "-qm", msg, cwd=self.repo, env=env)

    def commit(self, msg):
        self.commit_branch(msg)
        sh("git", "update-ref", "refs/remotes/origin/main", "HEAD", cwd=self.repo)

    def area(self, ph, name, check=True, k=True):
        time.sleep(1.1)  # lastmodified is stamped to the second; a real base is never in the same second
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        if k:
            env["K"] = self.K
        else:
            env.pop("K", None)
        return sh("python3", "scripts/sops-rekey-area.py", ph, name, cwd=self.repo, env=env, check=check)

    def recipients(self, rel):
        with open(os.path.join(self.repo, rel)) as fh:
            doc = yaml.safe_load(fh)
        return sorted(e["recipient"] for e in doc["sops"]["age"])

    def can_open(self, stem, rel):
        r = sh("bash", "scripts/sops-rekey-verify.sh", "decrypt", "ok", os.path.join(self.K, f"{stem}.txt"), rel, cwd=self.repo, check=False)
        return r.returncode == 0

    def rule_keys(self, rule):
        return sh("python3", "scripts/sops-rekey-rules.py", "show", "--rule", rule, cwd=self.repo).stdout.strip().split(",")

    def p(self, *stems):
        return sorted(self.pub[s] for s in stems)

    # ---- the conn area
    def test_conn_phase_a_then_b(self):
        r = self.area("a", "ansible-conn")
        self.assertIn("OK: phase a of ansible-conn", r.stdout)
        for f in CONN_FILES:
            self.assertEqual(self.recipients(f), self.p("ansible-old", "ansible-new"), f)
        for f in ZABBIX_FILES:
            self.assertEqual(self.recipients(f), self.p("ansible-old", "awx-old"), "the other area must be untouched: " + f)
        self.commit("A-conn")
        r = self.area("b", "ansible-conn")
        self.assertIn("OK: phase b of ansible-conn", r.stdout)
        for f in CONN_FILES:
            self.assertEqual(self.recipients(f), self.p("ansible-new"), f)
            self.assertFalse(self.can_open("ansible-old", f))
            self.assertTrue(self.can_open("ansible-new", f))
        self.assertEqual(self.rule_keys(self.crule), [self.pub["ansible-new"]])
        self.assertEqual(sorted(self.rule_keys(self.zrule)), self.p("ansible-old", "awx-old"))

    def test_the_awx_key_never_opens_a_connection_data_file(self):
        self.area("a", "ansible-conn")
        for f in CONN_FILES:
            self.assertFalse(self.can_open("awx-old", f), f)
            self.assertFalse(self.can_open("awx-new", f), f)

    # ---- the ops area: the owner key rotates, the AWX ops key is kept
    def test_ops_phase_a_then_b_keeps_the_ops_key_and_replaces_the_owner_key(self):
        r = self.area("a", "ansible-ops")
        self.assertIn("OK: phase a of ansible-ops", r.stdout)
        for f in OPS_FILES:
            self.assertEqual(self.recipients(f), self.p("ansible-old", "awx-ops", "ansible-new"), f)
        self.assertEqual(sorted(self.rule_keys(self.orule)), self.p("ansible-old", "awx-ops", "ansible-new"))
        for f in CONN_FILES + ZABBIX_FILES:
            self.assertFalse(self.can_open("awx-ops", f), "the ops key must open no other file: " + f)
        self.commit("A-ops")
        r = self.area("b", "ansible-ops")
        self.assertIn("OK: phase b of ansible-ops", r.stdout)
        for f in OPS_FILES:
            self.assertEqual(self.recipients(f), self.p("ansible-new", "awx-ops"), f)
            self.assertFalse(self.can_open("ansible-old", f))
            self.assertTrue(self.can_open("ansible-new", f))
            self.assertTrue(self.can_open("awx-ops", f))
        self.assertEqual(sorted(self.rule_keys(self.orule)), self.p("ansible-new", "awx-ops"))
        self.assertEqual(self.rule_keys(self.crule), [self.pub["ansible-old"]], "the other areas must be untouched")

    def test_ops_files_are_not_touched_by_the_connection_area(self):
        self.area("a", "ansible-conn")
        for f in OPS_FILES:
            self.assertEqual(self.recipients(f), self.p("ansible-old", "awx-ops"), f)

    # ---- the zabbix area, folded rule, two recipients each side
    def test_zabbix_phase_a_adds_both_new_recipients_in_every_file(self):
        r = self.area("a", "ansible-zabbix")
        self.assertIn("OK: phase a of ansible-zabbix", r.stdout)
        want = self.p("ansible-old", "awx-old", "ansible-new", "awx-new")
        for f in ZABBIX_FILES:
            self.assertEqual(self.recipients(f), want, f)  # not only the last --add-age
            for stem in ("ansible-old", "awx-old", "ansible-new", "awx-new"):
                self.assertTrue(self.can_open(stem, f), (stem, f))
        self.assertEqual(sorted(self.rule_keys(self.zrule)), want)
        with open(os.path.join(self.repo, ".sops.yaml")) as fh:
            text = fh.read()
        self.assertIn("age: >-\n", text, "the folded layout is kept")

    def test_zabbix_phase_b_leaves_only_the_new_pair_and_old_keys_fail(self):
        self.area("a", "ansible-zabbix")
        self.commit("A-z")
        self.area("b", "ansible-zabbix")
        for f in ZABBIX_FILES:
            self.assertEqual(self.recipients(f), self.p("ansible-new", "awx-new"), f)
            self.assertFalse(self.can_open("ansible-old", f))
            self.assertFalse(self.can_open("awx-old", f))
            self.assertTrue(self.can_open("awx-new", f))
            self.assertTrue(self.can_open("ansible-new", f))

    def test_symlink_aliases_stay_symlinks_and_their_targets_are_rekeyed(self):
        self.area("a", "ansible-zabbix")
        self.commit_branch("A-zabbix")
        self.area("a", "ansible-conn")
        for alias, target in ALIASES.items():
            self.assertTrue(os.path.islink(os.path.join(self.repo, alias)))
            self.assertEqual(os.readlink(os.path.join(self.repo, alias)), target)
        self.assertEqual(self.recipients("ansible/zabbix-agent/group_vars/all.sops.yaml"), self.p("ansible-old", "awx-old", "ansible-new", "awx-new"))
        # the alias reads through to the re-keyed target
        self.assertTrue(self.can_open("awx-new", "ansible/zabbix-agent/group_vars/all.sops.yaml"))

    def test_both_areas_end_to_end_and_the_shared_old_key_is_then_retirable(self):
        self.area("a", "ansible-conn")
        self.commit_branch("A-conn")
        self.area("a", "ansible-ops")
        self.commit_branch("A-ops")
        self.area("a", "ansible-zabbix")
        self.commit("A")
        self.area("b", "ansible-conn")
        self.commit_branch("B-conn")
        self.area("b", "ansible-ops")
        self.commit_branch("B-ops")
        self.area("b", "ansible-zabbix")
        self.commit("B")
        for f in CONN_FILES + ZABBIX_FILES + OPS_FILES:
            self.assertFalse(self.can_open("ansible-old", f), f)
        for f in OPS_FILES:
            self.assertTrue(self.can_open("awx-ops", f), f)
        r = sh("python3", ".github/scripts/check-sops-recipients.py", "--base-ref", "origin/main", cwd=self.repo)
        self.assertIn("match their rule", r.stdout)

    # ---- fail closed, resumable
    def test_a_rerun_changes_nothing_more(self):
        self.area("a", "ansible-zabbix")
        first = sh("git", "diff", "HEAD", cwd=self.repo).stdout
        self.area("a", "ansible-zabbix")
        self.assertEqual(sh("git", "diff", "HEAD", cwd=self.repo).stdout, first)
        for f in ZABBIX_FILES:
            self.assertEqual(len(self.recipients(f)), 4, f)

    def test_resume_after_some_files_were_done_by_hand(self):
        new = f"{self.pub['ansible-new']},{self.pub['awx-new']}"
        time.sleep(1.1)
        sh("sops", "rotate", "-i", "--add-age", new, ZABBIX_FILES[0], cwd=self.repo,
           env=dict(os.environ, SOPS_AGE_KEY_FILE=os.path.join(self.K, "ansible-old.txt")))
        r = self.area("a", "ansible-zabbix")
        self.assertIn("already has the new recipient", r.stdout)
        for f in ZABBIX_FILES:
            self.assertEqual(len(self.recipients(f)), 4, f)

    def test_phase_b_replaces_the_data_key_after_an_updatekeys_style_removal(self):
        self.area("a", "ansible-conn")
        self.commit("A")
        sh("python3", "scripts/sops-rekey-rules.py", "set", "--rule", self.crule, "--from", f"{self.pub['ansible-old']},{self.pub['ansible-new']}", "--to", self.pub["ansible-new"], cwd=self.repo)
        sh("sops", "updatekeys", "-y", CONN_FILES[0], cwd=self.repo, env=dict(os.environ, SOPS_AGE_KEY_FILE=os.path.join(self.K, "ansible-new.txt")))
        mac = sh("grep", "mac:", CONN_FILES[0], cwd=self.repo).stdout
        r = self.area("b", "ansible-conn")
        self.assertIn("data key replaced again", r.stdout)
        self.assertNotEqual(sh("grep", "mac:", CONN_FILES[0], cwd=self.repo).stdout, mac)

    def test_phase_b_twice_after_the_merge_is_a_clean_no_op(self):
        self.area("a", "ansible-conn")
        self.commit("A")
        self.area("b", "ansible-conn")
        self.commit("B")
        r = self.area("b", "ansible-conn")
        self.assertIn("already merged", r.stdout)
        self.assertEqual(sh("git", "diff", "HEAD", cwd=self.repo).stdout, "")

    def test_refusals_leave_the_repository_untouched(self):
        # a file with a third recipient
        third = keygen(os.path.join(self.tmp.name, "third.txt"))
        time.sleep(1.1)
        sh("sops", "rotate", "-i", "--add-age", third, CONN_FILES[0], cwd=self.repo, env=dict(os.environ, SOPS_AGE_KEY_FILE=os.path.join(self.K, "ansible-old.txt")))
        before = sh("git", "diff", "HEAD", cwd=self.repo).stdout
        r = self.area("a", "ansible-conn", check=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("refusing to guess", r.stderr)
        self.assertEqual(sh("git", "diff", "HEAD", cwd=self.repo).stdout, before)

    def test_phase_b_needs_phase_a_in_the_base(self):
        self.area("a", "ansible-conn")
        sh("git", "add", "-A", "-f", cwd=self.repo)
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
        sh("git", "-c", "commit.gpgsign=false", "commit", "-qm", "A on the branch only", cwd=self.repo, env=env)
        r = self.area("b", "ansible-conn", check=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("does not have phase A", r.stderr)

    def test_phase_b_needs_the_phase_a_rule_in_the_base_as_well_as_the_files(self):
        self.area("a", "ansible-conn")
        # the files carry the new recipient but the merged rule was left at the old key
        sh("python3", "scripts/sops-rekey-rules.py", "set", "--rule", self.crule, "--from", f"{self.pub['ansible-old']},{self.pub['ansible-new']}", "--to", self.pub["ansible-old"], cwd=self.repo)
        self.commit("A with a stale rule")
        # the branch itself looks fine (old and new in the rule), only the BASE has the stale rule
        sh("python3", "scripts/sops-rekey-rules.py", "set", "--rule", self.crule, "--from", self.pub["ansible-old"], "--to", f"{self.pub['ansible-old']},{self.pub['ansible-new']}", cwd=self.repo)
        r = self.area("b", "ansible-conn", check=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("phase A is not complete there", r.stderr)

    def test_phase_b_refuses_up_front_when_a_file_is_still_old_only(self):
        self.area("a", "ansible-conn")
        # one file lost its new recipient again (reset by hand): phase B must not start rewriting the rest
        sh("git", "checkout", "HEAD", "--", CONN_FILES[0], cwd=self.repo)
        self.commit("A, but one file reset")
        before = sh("git", "diff", "HEAD", cwd=self.repo).stdout
        r = self.area("b", "ansible-conn", check=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("still old-only", r.stderr)
        self.assertEqual(sh("git", "diff", "HEAD", cwd=self.repo).stdout, before)

    def test_a_duplicate_recipient_is_refused_before_anything_changes(self):
        time.sleep(1.1)
        sh("sops", "rotate", "-i", "--add-age", self.pub["ansible-new"], CONN_FILES[0], cwd=self.repo, env=dict(os.environ, SOPS_AGE_KEY_FILE=os.path.join(self.K, "ansible-old.txt")))
        sh("sops", "rotate", "-i", "--add-age", self.pub["ansible-new"], CONN_FILES[0], cwd=self.repo, env=dict(os.environ, SOPS_AGE_KEY_FILE=os.path.join(self.K, "ansible-old.txt")))
        before = sh("git", "diff", "HEAD", cwd=self.repo).stdout
        r = self.area("a", "ansible-conn", check=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("more than once", r.stderr)
        self.assertEqual(sh("git", "diff", "HEAD", cwd=self.repo).stdout, before)

    def test_a_staged_rename_of_an_unrelated_file_is_refused(self):
        self.write("docs/x.md", "x\n")
        self.commit("docs")
        sh("git", "mv", "docs/x.md", "docs/y.md", cwd=self.repo)
        r = self.area("a", "ansible-conn", check=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("unexpected change", r.stderr)

    def test_preexisting_edit_in_other_ansible_area_is_refused(self):
        # An uncommitted edit in ansible-zabbix must block ansible-conn (and vice versa) before anything changes
        with open(os.path.join(self.repo, ZABBIX_FILES[0]), "a") as fh:
            fh.write("# stray edit\n")
        before = sh("git", "diff", "HEAD", cwd=self.repo).stdout
        r = self.area("a", "ansible-conn", check=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("unexpected change", r.stderr)
        self.assertEqual(sh("git", "diff", "HEAD", cwd=self.repo).stdout, before)
        # Even if staged
        sh("git", "add", ZABBIX_FILES[0], cwd=self.repo)
        r2 = self.area("a", "ansible-conn", check=False)
        self.assertEqual(r2.returncode, 1)
        self.assertIn("unexpected change", r2.stderr)

    def test_step_7_retirement_snippet_is_atomic_and_preflights_sops_files(self):
        with open(os.path.join(ROOT, "docs", "sops-rekey-ansible-runbook.md"), encoding="utf-8") as fh:
            doc = fh.read()
        self.assertIn("python3 scripts/sops-rekey-gates.py retire --dir \"$K\" --stems \"${STEMS[@]}\" --label-prefix ansible", doc)
        gates = os.path.join(ROOT, "scripts", "sops-rekey-gates.py")
        # Simulate .sops.yaml already on new keys, while one SOPS file STILL holds the old key
        self.area("a", "ansible-conn")
        self.commit_branch("A-conn")
        self.area("a", "ansible-ops")
        self.commit_branch("A-ops")
        self.area("a", "ansible-zabbix")
        self.commit("A")
        self.area("b", "ansible-conn")
        self.commit_branch("B-conn")
        self.area("b", "ansible-ops")
        self.commit_branch("B-ops")
        self.area("b", "ansible-zabbix")
        self.commit("B")
        # Re-introduce old key into one file while leaving .sops.yaml new-only
        sh("sops", "rotate", "-i", "--add-age", self.pub["ansible-old"], CONN_FILES[0], cwd=self.repo,
           env=dict(os.environ, SOPS_AGE_KEY_FILE=os.path.join(self.K, "ansible-new.txt")))
        retired_path = os.path.join(self.repo, ".sops-retired-recipients")
        with open(retired_path, "w", encoding="utf-8") as fh:
            fh.write("# header without trailing newline")
        r = subprocess.run(["python3", gates, "retire", "--dir", self.K, "--stems", "ansible", "awx", "--label-prefix", "ansible"], cwd=self.repo, capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("still appears in SOPS file", r.stderr)
        with open(retired_path, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "# header without trailing newline", "failed preflight must not mutate .sops-retired-recipients")
        # Restore clean phase-B file, but simulate a post-write guardrail failure (missing retired key from origin/main)
        sh("git", "checkout", "HEAD", "--", CONN_FILES[0], cwd=self.repo)
        extra_pub = keygen(os.path.join(self.tmp.name, "extra.txt"))
        with open(retired_path, "w", encoding="utf-8") as fh:
            fh.write(f"# header\n{extra_pub}  # previously retired\n")
        self.commit("with previously retired key")
        with open(retired_path, "w", encoding="utf-8") as fh:
            fh.write("# truncated header")
        r_guard = subprocess.run(["python3", gates, "retire", "--dir", self.K, "--stems", "ansible", "awx", "--label-prefix", "ansible"], cwd=self.repo, capture_output=True, text=True)
        self.assertNotEqual(r_guard.returncode, 0)
        self.assertIn("restored .sops-retired-recipients", r_guard.stderr)
        with open(retired_path, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "# truncated header", "post-write guardrail failure must restore original file")
        # Restore valid retired file without trailing newline; now retirement succeeds and passes guardrail
        with open(retired_path, "w", encoding="utf-8") as fh:
            fh.write(f"# header\n{extra_pub}  # previously retired")
        r2 = subprocess.run(["python3", gates, "retire", "--dir", self.K, "--stems", "ansible", "awx", "--label-prefix", "ansible"], cwd=self.repo, capture_output=True, text=True)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        with open(retired_path, encoding="utf-8") as fh:
            retired_after = fh.read()
        self.assertIn("\n" + self.pub["ansible-old"], retired_after)
        self.assertIn("\n" + self.pub["awx-old"], retired_after)
        # Re-running refuses cleanly without mutating the file
        r3 = subprocess.run(["python3", gates, "retire", "--dir", self.K, "--stems", "ansible", "awx", "--label-prefix", "ansible"], cwd=self.repo, capture_output=True, text=True)
        self.assertNotEqual(r3.returncode, 0)
        self.assertIn("already retired", r3.stderr)
        with open(retired_path, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), retired_after)

    def test_step_5_extra_vars_snippet_validates_key_count_and_mode_before_writing(self):
        import textwrap
        with open(os.path.join(ROOT, "docs", "sops-rekey-ansible-runbook.md"), encoding="utf-8") as fh:
            doc = fh.read()
        m = re.search(r"## Step 5:.*?```sh\n([ \t]*\(\n[ \t]*umask 077\n.*?\n[ \t]*\))\n[ \t]*```", doc, re.S)
        self.assertIsNotNone(m, "Step 5.2 extra-vars snippet not found in runbook")
        snippet = textwrap.dedent(m.group(1))
        out_file = os.path.join(self.K, "awx-extra-vars.yml")
        # 2-key source must fail BEFORE creating awx-extra-vars.yml
        bad_k = os.path.join(self.tmp.name, "badk")
        os.makedirs(bad_k, mode=0o700)
        with open(os.path.join(self.K, "awx-new.txt")) as f1, open(os.path.join(self.K, "ansible-new.txt")) as f2:
            with open(os.path.join(bad_k, "awx-new.txt"), "w") as out:
                out.write(f1.read() + f2.read())
        r_bad = subprocess.run(["bash", "-c", snippet], env=dict(os.environ, K=bad_k), capture_output=True, text=True)
        self.assertNotEqual(r_bad.returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(bad_k, "awx-extra-vars.yml")))
        # Valid 1-key source creates mode 0600 single-line YAML
        r_ok = subprocess.run(["bash", "-c", snippet], env=dict(os.environ, K=self.K), capture_output=True, text=True)
        self.assertEqual(r_ok.returncode, 0, r_ok.stderr)
        self.assertTrue(os.path.isfile(out_file))
        self.assertEqual(os.stat(out_file).st_mode & 0o777, 0o600)
        with open(out_file, encoding="utf-8") as fh:
            loaded = yaml.safe_load(fh)
        self.assertEqual(list(loaded.keys()), ["zabbix_awx_sops_age_key"])
        self.assertTrue(loaded["zabbix_awx_sops_age_key"].startswith("".join(["AGE-SECRET", "-KEY-1"])))

    def test_main_detached_dirty_untracked_and_missing_keys_are_refused(self):
        sh("git", "switch", "-q", "-c", "main", cwd=self.repo)
        self.assertIn("on main", self.area("a", "ansible-conn", check=False).stderr)
        sh("git", "checkout", "-q", "--detach", cwd=self.repo)
        self.assertIn("detached", self.area("a", "ansible-conn", check=False).stderr)
        sh("git", "switch", "-q", "work", cwd=self.repo)
        self.write("README.md", "dirty\n")
        self.assertIn("unexpected change", self.area("a", "ansible-conn", check=False).stderr)
        os.remove(os.path.join(self.repo, "README.md"))
        self.write("notes.txt", "x\n")
        self.assertIn("unexpected change", self.area("a", "ansible-conn", check=False).stderr)
        os.remove(os.path.join(self.repo, "notes.txt"))
        os.remove(os.path.join(self.K, "awx-new.txt"))
        r = self.area("a", "ansible-zabbix", check=False)
        self.assertEqual((r.returncode, "key file not found" in r.stderr), (1, True))
        r = self.area("a", "ansible-conn", check=False, k=False)
        self.assertEqual(r.returncode, 2)
        self.assertEqual(sh("git", "diff", "HEAD", cwd=self.repo).stdout, "")

    def test_the_output_never_contains_key_material(self):
        out = self.area("a", "ansible-zabbix")
        for text in (out.stdout, out.stderr):
            self.assertIsNone(re.search("".join(["AGE-SECRET", "-KEY-1[A-Z0-9]{50,}"]), text))
            for stem in ("ansible-new", "awx-new"):
                self.assertNotIn(self.pub[stem], text)


if __name__ == "__main__":
    unittest.main(verbosity=1)
