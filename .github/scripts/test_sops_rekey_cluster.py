#!/usr/bin/env python3
"""Tests for the production-cluster re-key tools (CODE-139/136):
scripts/sops-rekey-cluster.sh, scripts/sops-rekey-connect-replace.py, scripts/sops-rekey-connect-vaults.sh.

Part 1 checks the cluster table against the real repository (no sops needed). Part 2 runs the scripts in throwaway
git repositories with the real sops and age and DISPOSABLE keys (skipped where they are not installed). No real
key, no secret, no network. Run: python3 .github/scripts/test_sops_rekey_cluster.py
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CLUSTER = os.path.join(ROOT, "scripts", "sops-rekey-cluster.sh")
HAVE = shutil.which("sops") and shutil.which("age-keygen")
SOPS_NAME = re.compile(r"\.sops\.(yaml|yml|json)$")


def jwt(tag="base"):
    """A JWT-shaped test value built from pieces, so that no token-looking literal sits in the file."""
    return ".".join(["eyJhbGciOi", "eyJ" + tag, "c2ln" + tag])


def read(path):
    with open(path) as fh:
        return fh.read()


def sh(*cmd, cwd=None, env=None, check=True):
    r = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd, env=env)
    if check and r.returncode != 0:
        raise AssertionError(f"{cmd}: {r.stderr}{r.stdout}")
    return r


def rows(cluster, cwd=ROOT):
    out = sh("bash", CLUSTER, "show", cluster, cwd=cwd).stdout
    return [tuple(l.split("\t")) for l in out.splitlines() if l]


class Table(unittest.TestCase):
    """The table must not drift from the repository."""

    @classmethod
    def setUpClass(cls):
        cls.clusters = sh("bash", CLUSTER, "list").stdout.split()
        cls.rules = yaml.safe_load(read(os.path.join(ROOT, ".sops.yaml")))["creation_rules"]

    def test_the_four_production_clusters_are_listed(self):
        self.assertEqual(sorted(self.clusters), ["k3s-rabbit", "k8s-vms-daniele", "kubenuc", "oc-ampere"])

    def test_the_table_lists_exactly_the_tracked_sops_files_of_those_clusters(self):
        tracked = sh("git", "ls-files", "-z", "--", *[f"clusters/{c}" for c in self.clusters], cwd=ROOT).stdout.split("\0")
        in_repo = {p for p in tracked if p and SOPS_NAME.search(p)}
        in_table = {f for c in self.clusters for _k, _r, f in rows(c)}
        self.assertEqual(in_table, in_repo, "a SOPS file of a production cluster is missing from, or extra in, scripts/sops-rekey-cluster.sh")

    def test_each_rule_is_in_sops_yaml_and_is_the_first_match_of_its_file(self):
        text = read(os.path.join(ROOT, ".sops.yaml"))
        for c in self.clusters:
            for _kind, rule, path in rows(c):
                self.assertEqual(len(re.findall(r"(?m)^\s*-\s+path_regex:\s*" + re.escape(rule) + r"\s*$", text)), 1, f"{c}: {rule}")
                first = next(r["path_regex"] for r in self.rules if re.search(r["path_regex"], path))
                self.assertEqual(first, rule, f"{c}: another rule matches {path} first")

    def test_each_cluster_has_one_key_for_all_its_files(self):
        for c in self.clusters:
            keys = set()
            for _k, _r, f in rows(c):
                keys.add(tuple(sorted(e["recipient"] for e in yaml.safe_load(read(os.path.join(ROOT, f)))["sops"]["age"])))
            self.assertEqual(len(keys), 1, f"{c}: its files do not share one recipient set")
        sets = {tuple(sorted(e["recipient"] for e in yaml.safe_load(read(os.path.join(ROOT, rows(c)[0][2])))["sops"]["age"])) for c in self.clusters}
        self.assertEqual(len(sets), len(self.clusters), "two clusters share an age key")

    def test_connect_files_are_secrets_with_stringdata_and_vars_files_are_not_connect(self):
        for c in self.clusters:
            for kind, _r, f in rows(c):
                doc = yaml.safe_load(read(os.path.join(ROOT, f)))
                if kind == "connect":
                    self.assertEqual(doc["kind"], "Secret", f)
                    self.assertIn("stringData", doc, f)
                    self.assertNotIn("data", doc, f)
                    self.assertEqual(doc["metadata"]["namespace"], "1password", f)

    def test_flux_decrypts_with_sops_age_in_the_two_places_the_runbook_names(self):
        for c in self.clusters:
            docs = [d for d in yaml.safe_load_all(read(os.path.join(ROOT, "clusters", c, "cluster-vars.yaml"))) if d]
            kus = [d for d in docs if d.get("kind") == "Kustomization" and d["metadata"]["name"] == "cluster-vars"]
            self.assertEqual(len(kus), 1, c)
            self.assertEqual(kus[0]["spec"]["decryption"], {"provider": "sops", "secretRef": {"name": "sops-age"}}, c)
            if any(k == "connect" for k, _r, _f in rows(c)):
                deploy = [p for p in ("deploy.yaml", "deploy.yml") if os.path.exists(os.path.join(ROOT, "clusters", c, "apps", "1password", p))][0]
                names = {d["metadata"]["name"]: d for d in yaml.safe_load_all(read(os.path.join(ROOT, "clusters", c, "apps", "1password", deploy))) if d}
                self.assertEqual(names["1password-secrets"]["spec"]["decryption"]["secretRef"]["name"], "sops-age", c)
                self.assertEqual(names["1password-secrets"]["spec"]["targetNamespace"], "1password", c)
                self.assertIn("1p-operator", names, c)

    def test_the_helm_release_is_one_release_with_connect_and_operator(self):
        for c in self.clusters:
            d = os.path.join(ROOT, "clusters", c, "apps", "1password", "manifests")
            if not os.path.isdir(d):
                continue
            rel = yaml.safe_load(read(os.path.join(d, [f for f in os.listdir(d) if f.startswith("release")][0])))
            self.assertEqual(rel["metadata"]["name"], "1p-operator", c)
            self.assertEqual(rel["metadata"]["namespace"], "1password", c)
            self.assertTrue(rel["spec"]["values"]["connect"]["create"], c)
            self.assertTrue(rel["spec"]["values"]["operator"]["create"], c)

    def test_unknown_cluster_and_usage(self):
        self.assertEqual(sh("bash", CLUSTER, "show", "nope", check=False).returncode, 2)
        self.assertEqual(sh("bash", CLUSTER, check=False).returncode, 2)


class Vaults(unittest.TestCase):
    def test_counts_per_vault_and_fail_closed(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        repo = tmp.name
        os.makedirs(os.path.join(repo, "scripts"))
        shutil.copy(os.path.join(ROOT, "scripts", "sops-rekey-connect-vaults.sh"), os.path.join(repo, "scripts"))
        sh("git", "init", "-q", repo)
        os.makedirs(os.path.join(repo, "clusters", "c1"))
        os.makedirs(os.path.join(repo, "clusters", "c2"))
        with open(os.path.join(repo, "clusters", "c1", "a.yaml"), "w") as fh:
            fh.write('kind: OnePasswordItem\nspec:\n  itemPath: "vaults/va/items/i1"\n---\nkind: OnePasswordItem\nspec:\n  itemPath: vaults/va/items/i2\n---\nspec:\n  itemPath: "vaults/vb/items/i3" # why\n')
        sh("git", "add", "-A", cwd=repo)
        script = os.path.join(repo, "scripts", "sops-rekey-connect-vaults.sh")
        r = sh("bash", script, "c1", cwd=repo)
        self.assertEqual(sorted(r.stdout.split("\n")[:2]), ["1 vb", "2 va"])
        self.assertIn("no OnePasswordItem references", sh("bash", script, "c2", cwd=repo).stdout)
        with open(os.path.join(repo, "clusters", "c2", "b.yaml"), "w") as fh:
            fh.write("spec:\n  itemPath: something/else\n")
        sh("git", "add", "-A", cwd=repo)
        r = sh("bash", script, "c2", cwd=repo, check=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("not of the form", r.stderr)
        self.assertIn("clusters/c2/b.yaml:2", r.stderr)
        self.assertNotIn("something/else", r.stderr)
        self.assertEqual(sh("bash", script, "nope", cwd=repo, check=False).returncode, 2)
        self.assertEqual(sh("bash", script, "../x", cwd=repo, check=False).returncode, 2)

    def test_consumers_mode_lists_literal_vault_values_only(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        repo = tmp.name
        os.makedirs(os.path.join(repo, "scripts"))
        shutil.copy(os.path.join(ROOT, "scripts", "sops-rekey-connect-vaults.sh"), os.path.join(repo, "scripts"))
        sh("git", "init", "-q", repo)
        os.makedirs(os.path.join(repo, "clusters", "c1"))
        os.makedirs(os.path.join(repo, "terraform"))
        os.makedirs(os.path.join(repo, "ansible"))
        with open(os.path.join(repo, "clusters", "c1", "a.yaml"), "w") as fh:
            fh.write('spec:\n  itemPath: "vaults/va/items/i1"\n')
        with open(os.path.join(repo, "terraform", "a.tf"), "w") as fh:
            fh.write('data "onepassword_item" "x" {\n  vault = "abc123"\n}\ndata "onepassword_item" "y" {\n  vault = local.v\n}\ndata "onepassword_item" "z" {\n  vault = var.v\n}\n')
        with open(os.path.join(repo, "ansible", "p.yml"), "w") as fh:
            fh.write("- debug: {msg: x}\n  vars:\n    vault: k8s_vault\n")
        with open(os.path.join(repo, "terraform", "b.sh"), "w") as fh:
            fh.write("VAULT_ID=UpperVault9\n")
        sh("git", "add", "-A", cwd=repo)
        script = os.path.join(repo, "scripts", "sops-rekey-connect-vaults.sh")
        plain = sh("bash", script, "c1", cwd=repo).stdout
        self.assertNotIn("candidates", plain)
        out = sh("bash", script, "c1", "--consumers", cwd=repo).stdout
        self.assertIn("candidates", out)
        self.assertIn("abc123", out)
        self.assertIn("k8s_vault", out)
        self.assertIn("UpperVault9", out)
        self.assertNotIn("local", out.split("candidates")[1])
        self.assertNotIn("var", out.split("candidates")[1].replace("variables", ""))
        self.assertEqual(sh("bash", script, "c1", "--nope", cwd=repo, check=False).returncode, 2)

    def test_the_real_repository_has_items_for_the_three_operator_clusters(self):
        for c in ("kubenuc", "k8s-vms-daniele", "k3s-rabbit"):
            out = sh("bash", os.path.join(ROOT, "scripts", "sops-rekey-connect-vaults.sh"), c).stdout.split("\n")
            self.assertTrue(all(re.match(r"^[0-9]+ \S+$", l) for l in out if l), c)
        self.assertIn("no OnePasswordItem", sh("bash", os.path.join(ROOT, "scripts", "sops-rekey-connect-vaults.sh"), "oc-ampere").stdout)


def gen(path):
    sh("age-keygen", "-o", path)
    os.chmod(path, 0o600)
    return sh("age-keygen", "-y", path).stdout.strip()


VAR_RULE = {"kubenuc": r"clusters/kubenuc/vars/.*\.sops\.yaml$", "k3s-rabbit": r"clusters/k3s-rabbit/vars/.*\.sops\.yaml$", "oc-ampere": r"clusters/oc-ampere/vars/.*\.sops\.yaml$"}
CON_RULE = {"kubenuc": r"clusters/kubenuc/apps/1password/secrets/.*\.sops\.yaml$", "k3s-rabbit": r"clusters/k3s-rabbit/apps/1password/secrets/.*\.sops\.yaml$"}
CRED_JSON = json.dumps({"verifier": {"salt": "x"}, "version": "2", "deviceUuid": "d"})


@unittest.skipUnless(HAVE, "sops and age-keygen are not installed")
class Flow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = os.path.join(self.tmp.name, "repo")
        self.K = os.path.join(self.tmp.name, "keys")
        self.empty_home = os.path.join(self.tmp.name, "empty-home")
        os.makedirs(self.K, mode=0o700)
        os.chmod(self.K, 0o700)
        os.makedirs(self.empty_home, mode=0o700)
        os.makedirs(os.path.join(self.repo, "scripts"))
        os.makedirs(os.path.join(self.repo, ".github", "scripts"))
        for f in ("sops-rekey-cluster.sh", "sops-rekey-connect-replace.py", "sops-rekey-rules.py", "sops-rekey-verify.sh"):
            shutil.copy(os.path.join(ROOT, "scripts", f), os.path.join(self.repo, "scripts", f))
        shutil.copy(os.path.join(ROOT, ".github", "scripts", "check-sops-recipients.py"), os.path.join(self.repo, ".github", "scripts"))
        sh("git", "init", "-q", "-b", "trunk", self.repo)
        self.pub = {}
        rules = "creation_rules:\n"
        for c in ("kubenuc", "k3s-rabbit", "oc-ampere"):
            self.pub[c] = gen(os.path.join(self.K, f"{c}-old.txt"))
            rules += f"  - path_regex: {VAR_RULE[c]}\n    age: {self.pub[c]}\n"
            if c in CON_RULE:
                rules += f"  - path_regex: {CON_RULE[c]}\n    age: {self.pub[c]}\n    encrypted_regex: ^(data|stringData)$\n"
        self.write(".sops.yaml", rules)
        self.write(".sops-retired-recipients", "# none\n")
        for c in ("kubenuc", "k3s-rabbit", "oc-ampere"):
            self.write(f"clusters/{c}/vars/cluster-vars.sops.yaml", "CLUSTER_NAME: demo\nTOKEN: fake-token\n")
        self.secret("clusters/kubenuc/apps/1password/secrets/1password-connect-credentials.sops.yaml", "1password-connect-credentials", {"credentials": CRED_JSON, "token": jwt()}, "kubenuc")
        self.secret("clusters/k3s-rabbit/apps/1password/secrets/op-credentials.sops.yaml", "op-credentials", {"1password-credentials.json": CRED_JSON}, "k3s-rabbit")
        self.secret("clusters/k3s-rabbit/apps/1password/secrets/onepassword-token.sops.yaml", "onepassword-token", {"token": jwt()}, "k3s-rabbit")
        for c in ("kubenuc", "k3s-rabbit", "oc-ampere"):
            sh("sops", "-e", "--age", self.pub[c], "-i", f"clusters/{c}/vars/cluster-vars.sops.yaml", cwd=self.repo, env=self.sops_env())
        self.commit("base")
        sh("git", "switch", "-q", "-c", "work", cwd=self.repo)
        for c in ("kubenuc", "k3s-rabbit", "oc-ampere"):
            self.pub[c + "-new"] = gen(os.path.join(self.K, f"{c}-new.txt"))

    def sops_env(self, key=None):
        env = {k: v for k, v in os.environ.items() if not k.startswith("SOPS_")}
        env.update(HOME=self.empty_home, XDG_CONFIG_HOME=self.empty_home)
        if key is not None:
            env["SOPS_AGE_KEY_FILE"] = os.path.join(self.K, key)
        return env

    def write(self, rel, text):
        p = os.path.join(self.repo, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as fh:
            fh.write(text)

    def secret(self, rel, name, values, cluster):
        body = {"apiVersion": "v1", "kind": "Secret", "metadata": {"name": name, "namespace": "1password"}, "stringData": values}
        self.write(rel, yaml.safe_dump(body, sort_keys=False))
        sh("sops", "-e", "--age", self.pub[cluster], "--encrypted-regex", "^(data|stringData)$", "-i", rel, cwd=self.repo, env=self.sops_env())

    def commit(self, msg):
        sh("git", "add", "-A", "-f", cwd=self.repo)
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
        sh("git", "-c", "commit.gpgsign=false", "commit", "-qm", msg, cwd=self.repo, env=env)
        sh("git", "update-ref", "refs/remotes/origin/main", "HEAD", cwd=self.repo)

    def env(self, **extra):
        return dict(os.environ, PYTHONDONTWRITEBYTECODE="1", K=self.K, **extra)

    def cluster(self, phase, c, check=True, **extra_env):
        time.sleep(1.1)  # sops stamps lastmodified to the second
        return sh("bash", "scripts/sops-rekey-cluster.sh", phase, c, cwd=self.repo, env=self.env(**extra_env), check=check)

    def inputs(self, c, **files):
        d = os.path.join(self.K, f"{c}-connect")
        os.makedirs(d, mode=0o700, exist_ok=True)
        os.chmod(d, 0o700)
        for k, v in files.items():
            p = os.path.join(d, k.replace("__", "-"))
            if isinstance(v, bytes):
                with open(p, "wb") as fh:
                    fh.write(v)
            else:
                with open(p, "w", newline="") as fh:
                    fh.write(v)
            os.chmod(p, 0o600)

    def replace(self, c, check=True, **extra_env):
        time.sleep(1.1)
        return sh("python3", "scripts/sops-rekey-connect-replace.py", c, cwd=self.repo, env=self.env(**extra_env), check=check)

    def keys(self, f):
        return sorted(e["recipient"] for e in yaml.safe_load(read(os.path.join(self.repo, f)))["sops"]["age"])

    def decrypt(self, f, key, extract=None):
        cmd = ["sops", "-d"] + (["--extract", extract] if extract else []) + [f]
        return sh(*cmd, cwd=self.repo, env=self.sops_env(key), check=False)

    def state(self):
        return sh("git", "diff", "HEAD", cwd=self.repo).stdout

    KC = "clusters/kubenuc/apps/1password/secrets/1password-connect-credentials.sops.yaml"
    KV = "clusters/kubenuc/vars/cluster-vars.sops.yaml"

    # ---- phase A and b-vars
    def test_phase_a_adds_the_new_recipient_to_every_file_and_is_repeatable(self):
        r = self.cluster("a", "kubenuc")
        self.assertIn("OK: phase a of kubenuc", r.stdout)
        for f in (self.KV, self.KC):
            self.assertEqual(self.keys(f), sorted([self.pub["kubenuc"], self.pub["kubenuc-new"]]))
        first = self.state()
        self.cluster("a", "kubenuc")
        self.assertEqual(self.state(), first)
        self.assertTrue(sh("grep", "-c", "recipient:", self.KV, cwd=self.repo).stdout.strip() == "2")

    def test_b_vars_changes_only_the_vars_file_and_says_what_is_next(self):
        self.cluster("a", "kubenuc")
        self.commit("A")
        r = self.cluster("b-vars", "kubenuc")
        self.assertIn("sops-rekey-connect-replace.py kubenuc", r.stdout)
        self.assertEqual(self.keys(self.KV), [self.pub["kubenuc-new"]])
        self.assertEqual(self.keys(self.KC), sorted([self.pub["kubenuc"], self.pub["kubenuc-new"]]), "the connect secret must be untouched by b-vars")
        self.assertNotEqual(self.decrypt(self.KV, "kubenuc-old.txt").returncode, 0)

    def test_oc_ampere_is_done_after_b_vars(self):
        self.cluster("a", "oc-ampere")
        self.commit("A")
        r = self.cluster("b-vars", "oc-ampere")
        self.assertNotIn("next:", r.stdout)
        self.assertEqual(self.keys("clusters/oc-ampere/vars/cluster-vars.sops.yaml"), [self.pub["oc-ampere-new"]])
        r = self.replace("oc-ampere", check=False)
        self.assertEqual((r.returncode, "no Connect secrets" in r.stderr), (1, True))

    def test_b_vars_needs_phase_a_in_the_base(self):
        self.cluster("a", "kubenuc")  # in the working tree only
        r = self.cluster("b-vars", "kubenuc", check=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("does not have phase A", r.stderr)

    def test_b_vars_replaces_a_data_key_that_updatekeys_kept(self):
        self.cluster("a", "kubenuc")
        self.commit("A")
        sh("python3", "scripts/sops-rekey-rules.py", "remove", "--rule", VAR_RULE["kubenuc"], "--old", self.pub["kubenuc"], "--new", self.pub["kubenuc-new"], cwd=self.repo)
        sh("sops", "updatekeys", "-y", self.KV, cwd=self.repo, env=self.sops_env("kubenuc-new.txt"))
        mac = sh("grep", "mac:", self.KV, cwd=self.repo).stdout
        r = self.cluster("b-vars", "kubenuc")
        self.assertIn("data key was replaced again", r.stdout)
        self.assertNotEqual(sh("grep", "mac:", self.KV, cwd=self.repo).stdout, mac)

    # ---- the preconditions
    def test_main_dirty_tree_and_missing_keys_are_refused(self):
        self.write("README.md", "x\n")
        r = self.cluster("a", "kubenuc", check=False)
        self.assertEqual((r.returncode, "unexpected change" in r.stderr), (1, True))
        os.remove(os.path.join(self.repo, "README.md"))
        sh("git", "switch", "-q", "-c", "main", cwd=self.repo)
        r = self.cluster("a", "kubenuc", check=False)
        self.assertEqual((r.returncode, "you are on main" in r.stderr), (1, True))
        sh("git", "switch", "-q", "work", cwd=self.repo)
        os.remove(os.path.join(self.K, "kubenuc-new.txt"))
        r = self.cluster("a", "kubenuc", check=False)
        self.assertEqual((r.returncode, "key file not found" in r.stderr), (1, True))
        self.assertEqual(self.state(), "")

    def test_unknown_cluster_and_usage(self):
        self.assertEqual(sh("bash", "scripts/sops-rekey-cluster.sh", "a", "nope", cwd=self.repo, env=self.env(), check=False).returncode, 2)
        self.assertEqual(sh("bash", "scripts/sops-rekey-cluster.sh", "z", "kubenuc", cwd=self.repo, env=self.env(), check=False).returncode, 2)

    # ---- the Connect replacement
    def phase_a_and_b_vars(self, c):
        self.cluster("a", c)
        self.commit("A")
        self.cluster("b-vars", c)

    def test_replace_connect_secret_end_to_end(self):
        self.phase_a_and_b_vars("kubenuc")
        new_cred = json.dumps({"verifier": {"salt": "NEW"}, "version": "2", "deviceUuid": "NEW"})
        new_tok = jwt("NEWNEWNEWNEW")
        self.inputs("kubenuc", credentials=new_cred + "\n", token=new_tok + "\n")
        r = self.replace("kubenuc")
        self.assertIn("OK: the Connect secrets of kubenuc are replaced", r.stdout)
        self.assertNotIn("NEW", r.stdout + r.stderr, "no value may be printed")
        self.assertEqual(self.keys(self.KC), [self.pub["kubenuc-new"]])
        self.assertEqual(self.decrypt(self.KC, "kubenuc-new.txt", '["stringData"]["token"]').stdout.strip(), new_tok)
        self.assertEqual(json.loads(self.decrypt(self.KC, "kubenuc-new.txt", '["stringData"]["credentials"]').stdout)["deviceUuid"], "NEW")
        self.assertNotEqual(self.decrypt(self.KC, "kubenuc-old.txt").returncode, 0)
        doc = yaml.safe_load(read(os.path.join(self.repo, self.KC)))
        self.assertEqual((doc["kind"], doc["metadata"]["name"], doc["metadata"]["namespace"], sorted(doc["stringData"])), ("Secret", "1password-connect-credentials", "1password", ["credentials", "token"]))
        self.assertEqual(sh("python3", "scripts/sops-rekey-rules.py", "show", "--rule", CON_RULE["kubenuc"], cwd=self.repo).stdout.strip(), self.pub["kubenuc-new"])
        # no plaintext anywhere in the working tree
        self.assertNotIn("NEW", sh("git", "grep", "-l", "NEWNEW", "--", ".", cwd=self.repo, check=False).stdout)
        self.assertEqual([p for p in os.listdir(os.path.dirname(os.path.join(self.repo, self.KC))) if p.startswith(".replace-")], [])

    def test_replace_is_resumable_and_repeatable(self):
        self.phase_a_and_b_vars("kubenuc")
        self.inputs("kubenuc", credentials=json.dumps({"verifier": {"salt": "N2"}}), token=jwt("N2N2N2"))
        self.replace("kubenuc")
        again = self.replace("kubenuc")
        self.assertIn("already has only the new recipient", again.stdout)
        self.assertIn("connect rule already lists only the new key", again.stdout)
        # interrupted after the files but before the rule: put the rule back to old,new
        sh("git", "checkout", "--", ".sops.yaml", cwd=self.repo)
        sh("python3", "scripts/sops-rekey-rules.py", "remove", "--rule", VAR_RULE["kubenuc"], "--old", self.pub["kubenuc"], "--new", self.pub["kubenuc-new"], cwd=self.repo)  # vars rule is new only, as after b-vars
        r = self.replace("kubenuc")
        self.assertIn("OK:", r.stdout)

    def test_k3s_rabbit_two_files_and_key_names(self):
        self.phase_a_and_b_vars("k3s-rabbit")
        self.inputs("k3s-rabbit", **{"1password-credentials.json": json.dumps({"verifier": {"salt": "RB"}}), "token": jwt("RBRBRB")})
        r = self.replace("k3s-rabbit")
        self.assertIn("OK:", r.stdout)
        for f in ("op-credentials", "onepassword-token"):
            self.assertEqual(self.keys(f"clusters/k3s-rabbit/apps/1password/secrets/{f}.sops.yaml"), [self.pub["k3s-rabbit-new"]])

    def test_refusals_leave_the_repository_untouched(self):
        self.phase_a_and_b_vars("kubenuc")
        base = self.state()
        good_cred = json.dumps({"verifier": {"salt": "G"}})
        # 1. a missing input
        self.inputs("kubenuc", credentials=good_cred)
        r = self.replace("kubenuc", check=False)
        self.assertEqual((r.returncode, "input file missing" in r.stderr), (1, True))
        # 2. wrong format: base64 where the Secret holds raw JSON
        import base64
        self.inputs("kubenuc", credentials=base64.b64encode(good_cred.encode()).decode(), token=jwt("G"))
        r = self.replace("kubenuc", check=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("format of credentials: the current value is json, the input is base64-json", r.stderr)
        # 3. the same value as today
        self.inputs("kubenuc", credentials=CRED_JSON, token=jwt("G"))
        r = self.replace("kubenuc", check=False)
        self.assertEqual((r.returncode, "equals the CURRENT value" in r.stderr), (1, True))
        # 4. whitespace and an empty file
        self.inputs("kubenuc", credentials=good_cred, token="  " + jwt("G"))
        self.assertIn("whitespace", self.replace("kubenuc", check=False).stderr)
        self.inputs("kubenuc", credentials=good_cred, token="")
        self.assertEqual(self.replace("kubenuc", check=False).returncode, 1)
        # 5. a token that is not shaped like the current one
        self.inputs("kubenuc", credentials=good_cred, token="notajwt")
        self.assertIn("format of token", self.replace("kubenuc", check=False).stderr)
        self.assertEqual(self.state(), base)

    def test_replace_needs_phase_a_in_the_base_and_the_expected_rule_state(self):
        self.cluster("a", "kubenuc")  # phase A only in the working tree
        self.inputs("kubenuc", credentials=json.dumps({"x": 1}), token=jwt("X"))
        r = self.replace("kubenuc", check=False)
        self.assertEqual((r.returncode, "does not have phase A" in r.stderr), (1, True))

    # ---- the review findings
    def shortcut(self, c="kubenuc"):
        """The mistake the guardrail's hint invites: only sops rotate --rm-age, the OLD credentials stay in the file."""
        for rule, f in ((CON_RULE[c], self.KC),):
            sh("python3", "scripts/sops-rekey-rules.py", "remove", "--rule", rule, "--old", self.pub[c], "--new", self.pub[c + "-new"], cwd=self.repo)
            sh("sops", "rotate", "-i", "--rm-age", self.pub[c], f, cwd=self.repo, env=self.sops_env(f"{c}-new.txt"))

    def test_a_new_key_only_file_with_the_old_values_is_never_certified(self):
        self.phase_a_and_b_vars("kubenuc")
        time.sleep(1.1)
        self.shortcut()
        r = self.replace("kubenuc", check=False)               # no inputs at all
        self.assertEqual(r.returncode, 1)
        self.assertIn("prepared inputs must be present", r.stderr)
        self.assertNotIn("OK:", r.stdout)
        self.inputs("kubenuc", credentials=json.dumps({"verifier": {"salt": "FRESH"}}), token=jwt("FRESH"))
        r = self.replace("kubenuc", check=False)               # inputs prepared, but the file still has the old values
        self.assertEqual(r.returncode, 1)
        self.assertIn("is NOT the prepared input", r.stderr)

    def test_an_already_merged_new_key_only_file_needs_its_inputs_too(self):
        self.phase_a_and_b_vars("kubenuc")
        time.sleep(1.1)
        self.shortcut()
        self.commit("shortcut merged")
        r = self.replace("kubenuc", check=False)
        self.assertEqual((r.returncode, "prepared inputs must be present" in r.stderr), (1, True))

    def test_a_replaced_file_is_accepted_again_when_the_inputs_still_match(self):
        self.phase_a_and_b_vars("kubenuc")
        self.inputs("kubenuc", credentials=json.dumps({"verifier": {"salt": "OK1"}}), token=jwt("OK1"))
        self.replace("kubenuc")
        again = self.replace("kubenuc")
        self.assertIn("OK:", again.stdout)
        self.inputs("kubenuc", credentials=json.dumps({"verifier": {"salt": "OK2"}}), token=jwt("OK2"))   # inputs changed since
        r = self.replace("kubenuc", check=False)
        self.assertEqual((r.returncode, "is NOT the prepared input" in r.stderr), (1, True))

    def test_the_files_mode_is_kept(self):
        self.phase_a_and_b_vars("kubenuc")
        os.chmod(os.path.join(self.repo, self.KC), 0o644)
        self.inputs("kubenuc", credentials=json.dumps({"verifier": {"salt": "M"}}), token=jwt("M"))
        self.replace("kubenuc")
        self.assertEqual(os.stat(os.path.join(self.repo, self.KC)).st_mode & 0o777, 0o644)

    def test_the_encryption_ignores_a_decoy_config_in_the_environment_and_tmpdir(self):
        self.phase_a_and_b_vars("kubenuc")
        decoy = os.path.join(self.tmp.name, "decoy")
        os.makedirs(decoy)
        with open(os.path.join(decoy, ".sops.yaml"), "w") as fh:
            fh.write("creation_rules:\n  - path_regex: nothing-matches-this\n    age: " + self.pub["kubenuc"] + "\n")
        self.inputs("kubenuc", credentials=json.dumps({"verifier": {"salt": "D"}}), token=jwt("D"))
        r = self.replace("kubenuc", SOPS_CONFIG=os.path.join(decoy, ".sops.yaml"), TMPDIR=decoy)
        self.assertIn("OK:", r.stdout)

    def test_the_format_classifier_is_strict_about_jwt_and_json(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("connect_replace", os.path.join(ROOT, "scripts", "sops-rekey-connect-replace.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertEqual(mod.classify("not.a.jwt"), "text")
        self.assertEqual(mod.classify(jwt("x")), "jwt")
        self.assertEqual(mod.classify('{"a": 1}'), "json")
        self.assertEqual(mod.classify("eyJhbGciOi"), "text")
        import base64
        self.assertEqual(mod.classify(base64.b64encode(b'{"a": 1}').decode()), "base64-json")
        self.assertEqual(mod.classify("two words"), "text-with-whitespace")

    def test_a_dirty_file_of_another_cluster_is_refused(self):
        with open(os.path.join(self.repo, self.KV), "a") as fh:
            fh.write("# touched\n")
        r = self.cluster("a", "oc-ampere", check=False)
        self.assertEqual((r.returncode, "unexpected change" in r.stderr), (1, True))
        self.inputs("oc-ampere")
        r = self.replace("kubenuc", check=False)
        self.assertEqual(r.returncode, 1)

    def test_k3s_rabbit_resumes_when_interrupted_between_its_two_files(self):
        self.phase_a_and_b_vars("k3s-rabbit")
        self.inputs("k3s-rabbit", **{"1password-credentials.json": json.dumps({"verifier": {"salt": "R1"}}), "token": jwt("R1")})
        self.replace("k3s-rabbit")
        tok = "clusters/k3s-rabbit/apps/1password/secrets/onepassword-token.sops.yaml"
        sh("git", "checkout", "--", tok, ".sops.yaml", cwd=self.repo)         # the second file and the rules go back
        sh("python3", "scripts/sops-rekey-rules.py", "remove", "--rule", VAR_RULE["k3s-rabbit"], "--old", self.pub["k3s-rabbit"], "--new", self.pub["k3s-rabbit-new"], cwd=self.repo)
        self.assertEqual(self.keys(tok), sorted([self.pub["k3s-rabbit"], self.pub["k3s-rabbit-new"]]))
        r = self.replace("k3s-rabbit")
        self.assertIn("already has only the new recipient", r.stdout)
        self.assertEqual(self.keys(tok), [self.pub["k3s-rabbit-new"]])
        self.assertIn("OK:", r.stdout)

    def test_the_old_credentials_stay_decryptable_with_the_old_key_until_replaced(self):
        # rollback property: before the replacement, git still has the old server's credentials, readable with the old key
        self.cluster("a", "kubenuc")
        self.assertEqual(json.loads(self.decrypt(self.KC, "kubenuc-old.txt", '["stringData"]["credentials"]').stdout), json.loads(CRED_JSON))

    def test_extra_sops_env_vars_like_kms_arn_are_stripped(self):
        self.phase_a_and_b_vars("kubenuc")
        self.inputs("kubenuc", credentials=json.dumps({"verifier": {"salt": "KMS"}}), token=jwt("KMS"))
        r = self.replace("kubenuc", SOPS_KMS_ARN="arn:aws:kms:eu-west-1:000000000000:key/fake")
        self.assertIn("OK:", r.stdout)
        doc = yaml.safe_load(read(os.path.join(self.repo, self.KC)))
        self.assertIsNone(doc["sops"].get("kms"))
        # Commit kubenuc's changes, then verify cluster.sh strips SOPS_KMS_ARN during rotate
        self.commit("B-kubenuc")
        r2 = self.cluster("a", "oc-ampere", SOPS_KMS_ARN="arn:aws:kms:eu-west-1:000000000000:key/fake")
        self.assertIn("OK:", r2.stdout)

    def test_merged_shortcut_with_old_values_in_inputs_is_refused(self):
        self.phase_a_and_b_vars("kubenuc")
        time.sleep(1.1)
        self.shortcut()
        self.commit("shortcut merged")
        # Owner mistakenly puts the OLD credentials in the input files
        self.inputs("kubenuc", credentials=CRED_JSON, token=jwt())
        r = self.replace("kubenuc", check=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("equals the OLD value in history", r.stderr)

    def test_duplicate_recipient_in_cluster_sh_is_refused_before_mutating(self):
        time.sleep(1.1)
        sh("sops", "rotate", "-i", "--add-age", self.pub["kubenuc-new"], self.KV, cwd=self.repo, env=self.sops_env("kubenuc-old.txt"))
        sh("sops", "rotate", "-i", "--add-age", self.pub["kubenuc-new"], self.KV, cwd=self.repo, env=self.sops_env("kubenuc-old.txt"))
        before = self.state()
        r = self.cluster("a", "kubenuc", check=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("more than once", r.stderr)
        self.assertEqual(self.state(), before)

    def test_non_utf8_and_crlf_inputs_handled_cleanly(self):
        self.phase_a_and_b_vars("kubenuc")
        self.inputs("kubenuc", credentials=b"\xff\xfe\x00", token=jwt("U"))
        r = self.replace("kubenuc", check=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("not valid UTF-8", r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        # CRLF trailing newline is accepted and stripped cleanly
        new_cred = json.dumps({"verifier": {"salt": "CRLF"}})
        new_tok = jwt("CRLF")
        self.inputs("kubenuc", credentials=new_cred + "\r\n", token=new_tok + "\r\n")
        r = self.replace("kubenuc")
        self.assertIn("OK:", r.stdout)
        self.assertEqual(self.decrypt(self.KC, "kubenuc-new.txt", '["stringData"]["token"]').stdout.strip(), new_tok)

    def test_k_inside_repo_and_loose_permissions_are_refused(self):
        self.phase_a_and_b_vars("kubenuc")
        self.inputs("kubenuc", credentials=json.dumps({"verifier": {"salt": "P"}}), token=jwt("P"))
        # Group/world readable key file refused by both scripts
        kf = os.path.join(self.K, "kubenuc-new.txt")
        os.chmod(kf, 0o644)
        try:
            r1 = self.cluster("b-vars", "kubenuc", check=False)
            self.assertEqual((r1.returncode, "group/world accessible" in r1.stderr), (1, True))
            r2 = self.replace("kubenuc", check=False)
            self.assertEqual((r2.returncode, "group/world accessible" in r2.stderr), (1, True))
        finally:
            os.chmod(kf, 0o600)
        # Group/world readable input file refused by connect-replace
        tokf = os.path.join(self.K, "kubenuc-connect", "token")
        os.chmod(tokf, 0o644)
        try:
            r3 = self.replace("kubenuc", check=False)
            self.assertEqual((r3.returncode, "group/world accessible" in r3.stderr), (1, True))
        finally:
            os.chmod(tokf, 0o600)
        # K inside repository (even when gitignored) refused by both scripts
        inside_k = os.path.join(self.repo, ".git", "tmp-keys")
        shutil.copytree(self.K, inside_k)
        os.chmod(inside_k, 0o700)
        try:
            r4 = sh("bash", "scripts/sops-rekey-cluster.sh", "b-vars", "kubenuc", cwd=self.repo, env=dict(os.environ, K=inside_k), check=False)
            self.assertEqual((r4.returncode, "outside the repository" in r4.stderr), (1, True))
            r5 = sh("python3", "scripts/sops-rekey-connect-replace.py", "kubenuc", cwd=self.repo, env=dict(os.environ, K=inside_k), check=False)
            self.assertEqual((r5.returncode, "outside the repository" in r5.stderr), (1, True))
        finally:
            shutil.rmtree(inside_k)

    def test_data_key_connect_secret_is_refused(self):
        self.phase_a_and_b_vars("kubenuc")
        # Rewrite KC with data: instead of stringData:
        body = {"apiVersion": "v1", "kind": "Secret", "metadata": {"name": "1password-connect-credentials", "namespace": "1password"}, "data": {"credentials": "e30=", "token": "e30="}}
        self.write(self.KC, yaml.safe_dump(body, sort_keys=False))
        sh("sops", "-e", "--age", f"{self.pub['kubenuc']},{self.pub['kubenuc-new']}", "--encrypted-regex", "^(data|stringData)$", "-i", self.KC, cwd=self.repo, env=self.sops_env())
        self.inputs("kubenuc", credentials=json.dumps({"verifier": {"salt": "D2"}}), token=jwt("D2"))
        r = self.replace("kubenuc", check=False)
        self.assertEqual((r.returncode, "stringData" in r.stderr), (1, True))

    def test_third_recipient_in_cluster_sh_is_refused_before_mutating(self):
        third_path = os.path.join(self.tmp.name, "third.txt")
        third_pub = gen(third_path)
        time.sleep(1.1)
        # Phase A: old + third must fail upfront and leave .sops.yaml and files untouched
        sh("sops", "rotate", "-i", "--add-age", third_pub, self.KV, cwd=self.repo, env=self.sops_env("kubenuc-old.txt"))
        before = self.state()
        r = self.cluster("a", "kubenuc", check=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("unexpected/third recipient", r.stderr)
        self.assertEqual(self.state(), before)
        # Phase B: old + new + third must also fail upfront before mutating
        sh("git", "checkout", "--", self.KV, cwd=self.repo)
        self.cluster("a", "kubenuc")
        self.commit("A")
        time.sleep(1.1)
        sh("sops", "rotate", "-i", "--add-age", third_pub, self.KV, cwd=self.repo, env=self.sops_env("kubenuc-new.txt"))
        before_b = self.state()
        r2 = self.cluster("b-vars", "kubenuc", check=False)
        self.assertEqual(r2.returncode, 1)
        self.assertIn("unexpected recipient", r2.stderr)
        self.assertEqual(self.state(), before_b)

    def test_runbook_step_2_and_step_6_live_key_verifiers_consume_piped_stdin(self):
        doc = read(os.path.join(ROOT, "docs", "sops-rekey-clusters-runbook.md"))
        # Must NOT have any `| python3 - ... <<'EOF'` pipe+heredoc bug anywhere in the runbook
        self.assertIsNone(re.search(r"\|\s*python3\s+-[^\n]*<<", doc), "pipe + heredoc discards piped stdin")
        self.assertIn('python3 scripts/sops-rekey-gates.py verify-age-stdin "$K/$c-old.txt" "$K/$c-new.txt"', doc)
        self.assertIn('python3 scripts/sops-rekey-gates.py verify-age-stdin "$K/$c-new.txt"', doc)
        gates = os.path.join(ROOT, "scripts", "sops-rekey-gates.py")
        old_txt = read(os.path.join(self.K, "kubenuc-old.txt"))
        new_txt = read(os.path.join(self.K, "kubenuc-new.txt"))
        old_p = os.path.join(self.K, "kubenuc-old.txt")
        new_p = os.path.join(self.K, "kubenuc-new.txt")
        # Step 2: 2 matching keys succeed; 1 key or empty stdin fails
        r2_ok = subprocess.run(["python3", gates, "verify-age-stdin", old_p, new_p], input=old_txt + new_txt, capture_output=True, text=True)
        self.assertEqual(r2_ok.returncode, 0, r2_ok.stderr)
        self.assertIn("2 entries matching", r2_ok.stdout)
        r2_bad = subprocess.run(["python3", gates, "verify-age-stdin", old_p, new_p], input=old_txt, capture_output=True, text=True)
        self.assertNotEqual(r2_bad.returncode, 0)
        # Step 6: 1 matching new key succeeds; wrong key or 2 keys fail
        r6_ok = subprocess.run(["python3", gates, "verify-age-stdin", new_p], input=new_txt, capture_output=True, text=True)
        self.assertEqual(r6_ok.returncode, 0, r6_ok.stderr)
        self.assertIn("1 entry matching", r6_ok.stdout)
        r6_wrong = subprocess.run(["python3", gates, "verify-age-stdin", new_p], input=old_txt, capture_output=True, text=True)
        self.assertNotEqual(r6_wrong.returncode, 0)
        r6_two = subprocess.run(["python3", gates, "verify-age-stdin", new_p], input=old_txt + new_txt, capture_output=True, text=True)
        self.assertNotEqual(r6_two.returncode, 0)

    def test_runbook_step_1_and_step_7_topology_gate_is_fail_closed(self):
        doc = read(os.path.join(ROOT, "docs", "sops-rekey-clusters-runbook.md"))
        self.assertIn('python3 scripts/sops-rekey-gates.py connect-topology --dir "$K"', doc)
        self.assertIn('python3 scripts/sops-rekey-gates.py connect-delete-gate --dir "$K" --cluster "$c"', doc)
        gates = os.path.join(ROOT, "scripts", "sops-rekey-gates.py")
        # Step 7 refuses when topology file is missing
        r7_missing = subprocess.run(["python3", gates, "connect-delete-gate", "--dir", self.K, "--cluster", "k3s-rabbit"], cwd=self.repo, capture_output=True, text=True)
        self.assertNotEqual(r7_missing.returncode, 0)
        # Step 1.1 refuses when k8s-vms-daniele-old.txt is missing
        r1_missing = subprocess.run(["python3", gates, "connect-topology", "--dir", self.K], cwd=self.repo, capture_output=True, text=True)
        self.assertNotEqual(r1_missing.returncode, 0)
        self.assertIn("missing: k8s-vms-daniele", r1_missing.stderr)
        # Add k8s-vms-daniele with SAME credentials as kubenuc/k3s-rabbit -> mode=SHARED
        self.pub["k8s-vms-daniele"] = gen(os.path.join(self.K, "k8s-vms-daniele-old.txt"))
        kd_rel = "clusters/k8s-vms-daniele/apps/1password/secrets/1password-connect-credentials.sops.yaml"
        self.write(kd_rel, yaml.safe_dump({"apiVersion": "v1", "kind": "Secret",
                                           "metadata": {"name": "1password-connect-credentials", "namespace": "1password"},
                                           "stringData": {"credentials": CRED_JSON, "token": jwt()}}, sort_keys=False))
        sh("sops", "--config", "/dev/null", "-e", "--age", self.pub["k8s-vms-daniele"], "--encrypted-regex", "^(data|stringData)$", "-i", kd_rel, cwd=self.repo, env=self.sops_env())
        # 1) All-3-shared topology -> mode=ALL_SHARED; Step 7 EXITS NON-ZERO on k3s-rabbit and k8s-vms-daniele, 0 on kubenuc
        r1_ok = subprocess.run(["python3", gates, "connect-topology", "--dir", self.K], cwd=self.repo, capture_output=True, text=True)
        self.assertEqual(r1_ok.returncode, 0, r1_ok.stderr)
        self.assertIn("mode=ALL_SHARED", r1_ok.stdout)
        self.assertIn("groups=k3s-rabbit,k8s-vms-daniele,kubenuc", r1_ok.stdout)
        topo = os.path.join(self.K, "connect-server-topology.txt")
        self.assertEqual(os.stat(topo).st_mode & 0o777, 0o600)
        for non_last in ("k3s-rabbit", "k8s-vms-daniele"):
            r7_forbid = subprocess.run(["python3", gates, "connect-delete-gate", "--dir", self.K, "--cluster", non_last], cwd=self.repo, capture_output=True, text=True)
            self.assertNotEqual(r7_forbid.returncode, 0, f"{non_last} must exit non-zero when deletion is forbidden")
            self.assertIn("GATE FORBIDDEN", r7_forbid.stderr)
        r7_kubenuc = subprocess.run(["python3", gates, "connect-delete-gate", "--dir", self.K, "--cluster", "kubenuc"], cwd=self.repo, capture_output=True, text=True)
        self.assertEqual(r7_kubenuc.returncode, 0, r7_kubenuc.stderr)
        self.assertIn("GATE ALLOWED", r7_kubenuc.stdout)

        # 2) Two-shared (k3s-rabbit + k8s-vms-daniele) + one-distinct (kubenuc) -> mode=PARTIAL_SHARED
        diff_cred = json.dumps({"verifier": {"salt": "OTHER"}, "version": "2", "deviceUuid": "d2"})
        self.write(self.KC, yaml.safe_dump({"apiVersion": "v1", "kind": "Secret",
                                            "metadata": {"name": "1password-connect-credentials", "namespace": "1password"},
                                            "stringData": {"credentials": diff_cred, "token": jwt("other")}}, sort_keys=False))
        sh("sops", "--config", "/dev/null", "-e", "--age", self.pub["kubenuc"], "--encrypted-regex", "^(data|stringData)$", "-i", self.KC, cwd=self.repo, env=self.sops_env())
        r1_part = subprocess.run(["python3", gates, "connect-topology", "--dir", self.K], cwd=self.repo, capture_output=True, text=True)
        self.assertEqual(r1_part.returncode, 0, r1_part.stderr)
        self.assertIn("mode=PARTIAL_SHARED", r1_part.stdout)
        self.assertIn("groups=k3s-rabbit,k8s-vms-daniele;kubenuc", r1_part.stdout)
        # k3s-rabbit forbidden (must wait for k8s-vms-daniele); k8s-vms-daniele allowed (last of its group); kubenuc allowed (distinct)
        r7_p_rabbit = subprocess.run(["python3", gates, "connect-delete-gate", "--dir", self.K, "--cluster", "k3s-rabbit"], cwd=self.repo, capture_output=True, text=True)
        self.assertNotEqual(r7_p_rabbit.returncode, 0)
        self.assertIn("GATE FORBIDDEN", r7_p_rabbit.stderr)
        self.assertIn("k8s-vms-daniele", r7_p_rabbit.stderr)
        r7_p_daniele = subprocess.run(["python3", gates, "connect-delete-gate", "--dir", self.K, "--cluster", "k8s-vms-daniele"], cwd=self.repo, capture_output=True, text=True)
        self.assertEqual(r7_p_daniele.returncode, 0, r7_p_daniele.stderr)
        self.assertIn("GATE ALLOWED", r7_p_daniele.stdout)
        r7_p_kubenuc = subprocess.run(["python3", gates, "connect-delete-gate", "--dir", self.K, "--cluster", "kubenuc"], cwd=self.repo, capture_output=True, text=True)
        self.assertEqual(r7_p_kubenuc.returncode, 0, r7_p_kubenuc.stderr)
        self.assertIn("distinct old Connect server", r7_p_kubenuc.stdout)

    def test_runbook_step_6_gate_blocks_conflicting_open_pr(self):
        doc = read(os.path.join(ROOT, "docs", "sops-rekey-clusters-runbook.md"))
        self.assertIn('python3 scripts/sops-rekey-gates.py finalize-gate --context "$CTX" --cluster "$c" --merge-sha "$MERGE" --identity-file "$K/$c-new.txt"', doc)
        gates = os.path.join(ROOT, "scripts", "sops-rekey-gates.py")
        # Complete phase A + B for oc-ampere so origin/main has new-only key
        self.cluster("a", "oc-ampere")
        self.commit("A-oc")
        self.cluster("b-vars", "oc-ampere")
        self.commit("B-oc")
        merge_sha = sh("git", "rev-parse", "HEAD", cwd=self.repo).stdout.strip()
        fake_bin = os.path.join(self.tmp.name, "fakebin")
        os.makedirs(fake_bin)
        # Fake kubectl returns a Ready, idle Kustomization at merge_sha (and root path for flux-system)
        kjson = json.dumps({"metadata": {"generation": 1}, "spec": {"suspend": False}, "status": {
            "observedGeneration": 1,
            "conditions": [{"type": "Ready", "status": "True"}],
            "lastAppliedRevision": f"main@sha1:{merge_sha}",
            "lastAttemptedRevision": f"main@sha1:{merge_sha}",
        }})
        root_json = json.dumps({"metadata": {"generation": 1}, "spec": {"suspend": False, "path": "./clusters/oc-ampere"}, "status": {
            "observedGeneration": 1,
            "conditions": [{"type": "Ready", "status": "True"}],
            "lastAppliedRevision": f"main@sha1:{merge_sha}",
            "lastAttemptedRevision": f"main@sha1:{merge_sha}",
        }})
        with open(os.path.join(fake_bin, "kubectl"), "w") as fh:
            fh.write(f"#!/usr/bin/env bash\nif [[ \"$*\" == *\"kustomization flux-system\"* ]]; then\ncat <<'JSON'\n{root_json}\nJSON\nelse\ncat <<'JSON'\n{kjson}\nJSON\nfi\n")
        os.chmod(os.path.join(fake_bin, "kubectl"), 0o755)
        # Fake gh returns a conflicting PR touching .sops.yaml -> MUST fail non-zero
        gh_path = os.path.join(fake_bin, "gh")
        conflict_json = json.dumps([{"number": 999, "headRefName": "old-branch", "files": [{"path": ".sops.yaml"}]}])
        with open(gh_path, "w") as fh:
            fh.write(f"#!/usr/bin/env bash\ncat <<'JSON'\n{conflict_json}\nJSON\n")
        os.chmod(gh_path, 0o755)
        env = dict(os.environ, PATH=fake_bin + ":" + os.environ["PATH"])
        r_bad = subprocess.run(["python3", gates, "finalize-gate", "--context", "ctx", "--cluster", "oc-ampere", "--merge-sha", merge_sha, "--identity-file", os.path.join(self.K, "oc-ampere-new.txt")],
                               cwd=self.repo, env=env, capture_output=True, text=True)
        self.assertNotEqual(r_bad.returncode, 0)
        self.assertIn("conflicting open PR", r_bad.stderr)
        # Fake gh returns 100 unrelated PRs (hit limit) -> MUST fail closed on possible truncation
        trunc_json = json.dumps([{"number": i, "headRefName": f"b{i}", "files": [{"path": "README.md"}]} for i in range(100)])
        with open(gh_path, "w") as fh:
            fh.write(f"#!/usr/bin/env bash\ncat <<'JSON'\n{trunc_json}\nJSON\n")
        os.chmod(gh_path, 0o755)
        r_trunc = subprocess.run(["python3", gates, "finalize-gate", "--context", "ctx", "--cluster", "oc-ampere", "--merge-sha", merge_sha, "--identity-file", os.path.join(self.K, "oc-ampere-new.txt")],
                                 cwd=self.repo, env=env, capture_output=True, text=True)
        self.assertNotEqual(r_trunc.returncode, 0)
        self.assertIn("truncated", r_trunc.stderr)
        # Fake gh returns only unrelated PR (< limit) -> gate passes
        clean_json = json.dumps([{"number": 1000, "headRefName": "docs", "files": [{"path": "README.md"}]}])
        with open(gh_path, "w") as fh:
            fh.write(f"#!/usr/bin/env bash\ncat <<'JSON'\n{clean_json}\nJSON\n")
        os.chmod(gh_path, 0o755)
        r_ok = subprocess.run(["python3", gates, "finalize-gate", "--context", "ctx", "--cluster", "oc-ampere", "--merge-sha", merge_sha, "--identity-file", os.path.join(self.K, "oc-ampere-new.txt")],
                              cwd=self.repo, env=env, capture_output=True, text=True)
        self.assertEqual(r_ok.returncode, 0, r_ok.stderr)
        self.assertIn("no conflicting open PRs", r_ok.stdout)

    def test_runbook_step_8_retirement_is_atomic_and_preflights_sops_files(self):
        doc = read(os.path.join(ROOT, "docs", "sops-rekey-clusters-runbook.md"))
        self.assertIn('python3 scripts/sops-rekey-gates.py retire --dir "$K" --stems "${STEMS[@]}"', doc)
        gates = os.path.join(ROOT, "scripts", "sops-rekey-gates.py")
        self.cluster("a", "oc-ampere")
        self.commit("A-oc")
        self.cluster("b-vars", "oc-ampere")
        self.commit("B-oc")
        # Re-introduce old key into tracked file while .sops.yaml is new-only
        oc_vars = "clusters/oc-ampere/vars/cluster-vars.sops.yaml"
        sh("sops", "rotate", "-i", "--add-age", self.pub["oc-ampere"], oc_vars, cwd=self.repo, env=self.sops_env("oc-ampere-new.txt"))
        retired_path = os.path.join(self.repo, ".sops-retired-recipients")
        with open(retired_path, "w", encoding="utf-8") as fh:
            fh.write("# no newline")
        r_bad = subprocess.run(["python3", gates, "retire", "--dir", self.K, "--stems", "oc-ampere"], cwd=self.repo, capture_output=True, text=True)
        self.assertNotEqual(r_bad.returncode, 0)
        self.assertIn("still appears in SOPS file", r_bad.stderr)
        self.assertEqual(read(retired_path), "# no newline")
        # Restore clean phase-B file, then simulate a post-write guardrail failure (missing previously retired key)
        sh("git", "checkout", "HEAD", "--", oc_vars, cwd=self.repo)
        extra_pub = gen(os.path.join(self.tmp.name, "extra.txt"))
        with open(retired_path, "w", encoding="utf-8") as fh:
            fh.write(f"# header\n{extra_pub}  # previously retired\n")
        self.commit("with previously retired key")
        with open(retired_path, "w", encoding="utf-8") as fh:
            fh.write("# truncated header")
        r_guard = subprocess.run(["python3", gates, "retire", "--dir", self.K, "--stems", "oc-ampere"], cwd=self.repo, capture_output=True, text=True)
        self.assertNotEqual(r_guard.returncode, 0)
        self.assertIn("restored .sops-retired-recipients", r_guard.stderr)
        self.assertEqual(read(retired_path), "# truncated header", "post-write guardrail failure must restore original file")
        # Restore valid retired file without trailing newline -> retires atomically and passes guardrail
        with open(retired_path, "w", encoding="utf-8") as fh:
            fh.write(f"# header\n{extra_pub}  # previously retired")
        r_ok = subprocess.run(["python3", gates, "retire", "--dir", self.K, "--stems", "oc-ampere"], cwd=self.repo, capture_output=True, text=True)
        self.assertEqual(r_ok.returncode, 0, r_ok.stderr)
        self.assertIn("\n" + self.pub["oc-ampere"], read(retired_path))


if __name__ == "__main__":
    unittest.main(verbosity=1)
