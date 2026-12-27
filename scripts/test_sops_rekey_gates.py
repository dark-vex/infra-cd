"""Unit tests for scripts/sops-rekey-gates.py (CODE-166)."""
import base64
import importlib.util
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT_PATH = os.path.join(REPO_ROOT, "scripts", "sops-rekey-gates.py")

spec = importlib.util.spec_from_file_location("sops_rekey_gates", SCRIPT_PATH)
gates = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gates)


def _supports_pq_flag():
    proc = subprocess.run(["age-keygen", "--help"], capture_output=True, text=True)
    return "-pq=false" in (proc.stdout + proc.stderr)


_AGE_PQ_ARGS = ["-pq=false"] if _supports_pq_flag() else []


def _gen_age_pair(path):
    subprocess.run(["age-keygen", *_AGE_PQ_ARGS, "-o", path], check=True, capture_output=True)
    pub = subprocess.run(["age-keygen", "-y", path], check=True, capture_output=True, text=True).stdout.strip()
    return pub


def _run_main(argv, stdin_text=""):
    out = io.StringIO()
    err = io.StringIO()
    code = 0
    with mock.patch.object(sys, "stdin", io.StringIO(stdin_text)), redirect_stdout(out), redirect_stderr(err):
        try:
            code = gates.main(argv) or 0
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 1
    return code, out.getvalue(), err.getvalue()


class OpAndK8sHelpersTest(unittest.TestCase):
    def test_op_attachments_valid_and_invalid(self):
        code, out, _ = _run_main(
            ["op-attachments"],
            json.dumps({"files": [{"name": "a.agekey"}, {"name": "b.agekey"}, {"id": "no-name"}]}),
        )
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), ["a.agekey", "b.agekey"])

        code, _, err = _run_main(["op-attachments"], "not-json")
        self.assertEqual(code, 1)
        self.assertIn("invalid JSON", err)

        code, _, err = _run_main(["op-attachments"], json.dumps({"files": "bad"}))
        self.assertEqual(code, 1)
        self.assertIn("JSON array", err)

    def test_op_updated_at_valid_and_missing(self):
        code, out, _ = _run_main(["op-updated-at"], json.dumps({"updated_at": "2026-12-27T10:00:00Z"}))
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), "item updated_at: 2026-12-27T10:00:00Z")

        code, _, err = _run_main(["op-updated-at"], json.dumps({}))
        self.assertEqual(code, 1)
        self.assertIn("missing or empty", err)

    def test_k8s_entry_names_never_prints_values(self):
        payload = {
            "data": {"b_field": "c2VjcmV0MQ==", "a_field": "c2VjcmV0Mg=="},
            "metadata": {
                "labels": {"env": "prod"},
                "annotations": {"last-applied-configuration": "SENSITIVE_VALUE_DO_NOT_PRINT"},
            },
        }
        code, out, _ = _run_main(["k8s-entry-names"], json.dumps(payload))
        self.assertEqual(code, 0)
        self.assertIn("data: ['a_field', 'b_field']", out)
        self.assertIn("labels: ['env']", out)
        self.assertIn("annotations: ['last-applied-configuration']", out)
        self.assertNotIn("SENSITIVE_VALUE_DO_NOT_PRINT", out)
        self.assertNotIn("c2VjcmV0MQ==", out)


class VerifyAgeStdinTest(unittest.TestCase):
    def test_single_and_double_verification(self):
        with tempfile.TemporaryDirectory() as tmp:
            p1 = os.path.join(tmp, "old.txt")
            p2 = os.path.join(tmp, "new.txt")
            _gen_age_pair(p1)
            _gen_age_pair(p2)
            with open(p1, encoding="utf-8") as fh:
                t1 = fh.read()
            with open(p2, encoding="utf-8") as fh:
                t2 = fh.read()

            code, out, _ = _run_main(["verify-age-stdin", p1, p2], t1 + t2)
            self.assertEqual(code, 0)
            self.assertIn("2 entries matching expected", out)

            code, _, err = _run_main(["verify-age-stdin", p1, p2], t1)
            self.assertEqual(code, 1)
            self.assertIn("expected 2", err)

            code, out, _ = _run_main(["verify-age-stdin", p2], t2)
            self.assertEqual(code, 0)
            self.assertIn("1 entry matching expected", out)

            code, _, err = _run_main(["verify-age-stdin", p2], t1)
            self.assertEqual(code, 1)
            self.assertIn("recipients differ", err)

            # Must never print private identity lines
            self.assertNotIn("".join(["AGE-SECRET", "-KEY-"]), out + err)


class RulesReplaceAndSplitTest(unittest.TestCase):
    def test_rules_replace_add_and_remove(self):
        with tempfile.TemporaryDirectory() as tmp:
            old_pub = _gen_age_pair(os.path.join(tmp, "old.txt"))
            new_pub = _gen_age_pair(os.path.join(tmp, "new.txt"))
            rules = os.path.join(tmp, ".sops.yaml")
            with open(rules, "w", encoding="utf-8") as fh:
                fh.write(f"creation_rules:\n  - path_regex: a\n    age: {old_pub}\n  - path_regex: b\n    age: {old_pub}\n")

            code, _, err = _run_main(["rules-replace", "--mode", "add", "--old", old_pub, "--new", new_pub, "--count", "1", "--file", rules])
            self.assertEqual(code, 1)
            self.assertIn("found 2", err)

            code, _, _ = _run_main(["rules-replace", "--mode", "add", "--old", old_pub, "--new", new_pub, "--count", "2", "--file", rules])
            self.assertEqual(code, 0)
            with open(rules, encoding="utf-8") as fh:
                self.assertEqual(fh.read().count(f"age: {old_pub},{new_pub}"), 2)

            # Second add must refuse
            code, _, err = _run_main(["rules-replace", "--mode", "add", "--old", old_pub, "--new", new_pub, "--count", "2", "--file", rules])
            self.assertEqual(code, 1)
            self.assertIn("already present", err)

            code, _, _ = _run_main(["rules-replace", "--mode", "remove", "--old", old_pub, "--new", new_pub, "--count", "2", "--file", rules])
            self.assertEqual(code, 0)
            with open(rules, encoding="utf-8") as fh:
                text = fh.read()
            self.assertNotIn(old_pub, text)
            self.assertEqual(text.count(f"age: {new_pub}"), 2)

    def test_split_workflow_ref(self):
        with tempfile.TemporaryDirectory() as tmp:
            wf = os.path.join(tmp, "wf.yml")
            with open(wf, "w", encoding="utf-8") as fh:
                fh.write("a: ${{ secrets.OLD_REF }}\nb: ${{ secrets.OLD_REF }}\n")

            code, _, err = _run_main(
                ["split-workflow-ref", "--file", wf, "--old-name", "secrets.OLD_REF", "--new-name", "secrets.NEW_REF", "--count", "3"]
            )
            self.assertEqual(code, 1)
            self.assertIn("found 2", err)

            code, _, _ = _run_main(
                ["split-workflow-ref", "--file", wf, "--old-name", "secrets.OLD_REF", "--new-name", "secrets.NEW_REF", "--count", "2"]
            )
            self.assertEqual(code, 0)
            with open(wf, encoding="utf-8") as fh:
                self.assertEqual(fh.read().count("secrets.NEW_REF"), 2)


class ParseSopsRecipientsTest(unittest.TestCase):
    def test_yaml_and_json_parsing(self):
        with tempfile.TemporaryDirectory() as tmp:
            pub1 = _gen_age_pair(os.path.join(tmp, "k1.txt"))
            pub2 = _gen_age_pair(os.path.join(tmp, "k2.txt"))
            yaml_doc = f"""data:
    a: ENC[...]
sops:
    age:
        - enc: |
            -----BEGIN AGE ENCRYPTED FILE-----
            abc
            -----END AGE ENCRYPTED FILE-----
          recipient: {pub1}
        - recipient: "{pub2}"
    lastmodified: "2026-12-27T00:00:00Z"
"""
            self.assertEqual(gates.parse_sops_recipients(yaml_doc, "test.sops.yaml"), [pub1, pub2])

            json_doc = json.dumps({"sops": {"age": [{"recipient": pub1}]}})
            self.assertEqual(gates.parse_sops_recipients(json_doc, "test.sops.json"), [pub1])

            # Flow-style recipient entry must be detected (PyYAML) or rejected (fallback), never silently skipped
            flow_doc = f"""data:
    a: ENC[...]
sops:
    age:
        - recipient: {pub1}
        - {{recipient: {pub2}}}
    lastmodified: "2026-12-27T00:00:00Z"
"""
            try:
                import yaml  # noqa: F401
                self.assertEqual(gates.parse_sops_recipients(flow_doc, "flow.sops.yaml"), [pub1, pub2])
            except ImportError:
                with self.assertRaises(SystemExit):
                    gates.parse_sops_recipients(flow_doc, "flow.sops.yaml")

            with self.assertRaises(SystemExit):
                gates.parse_sops_recipients("data:\n  foo: bar\n", "missing.sops.yaml")


class RetireAndTopologyTest(unittest.TestCase):
    def test_retire_preflight_atomic_and_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            kdir = os.path.join(tmp, "keys")
            os.makedirs(kdir, mode=0o700)
            old_pub = _gen_age_pair(os.path.join(kdir, "demo-old.txt"))
            new_pub = _gen_age_pair(os.path.join(kdir, "demo-new.txt"))

            repo = os.path.join(tmp, "repo")
            os.makedirs(repo)
            subprocess.run(["git", "init", "-q", repo], check=True)
            rules = os.path.join(repo, ".sops.yaml")
            retired = os.path.join(repo, ".sops-retired-recipients")
            sops_file = os.path.join(repo, "item.sops.yaml")
            guard = os.path.join(repo, "guard.py")

            with open(rules, "w", encoding="utf-8") as fh:
                fh.write(f"creation_rules:\n  - age: {old_pub}\n")
            with open(retired, "w", encoding="utf-8") as fh:
                fh.write("# header without newline")
            os.chmod(retired, 0o644)
            with open(sops_file, "w", encoding="utf-8") as fh:
                fh.write(f"sops:\n  age:\n    - recipient: {new_pub}\n")
            subprocess.run(["git", "add", ".sops.yaml", ".sops-retired-recipients", "item.sops.yaml"], cwd=repo, check=True)

            cwd = os.getcwd()
            os.chdir(repo)
            try:
                # Fails while old recipient is still in .sops.yaml
                code, _, err = _run_main(["retire", "--dir", kdir, "--stems", "demo", "--skip-guard"])
                self.assertEqual(code, 1)
                self.assertIn("still in .sops.yaml", err)

                # Update .sops.yaml, keep old recipient in tracked SOPS file -> fails
                with open(rules, "w", encoding="utf-8") as fh:
                    fh.write(f"creation_rules:\n  - age: {new_pub}\n")
                with open(sops_file, "w", encoding="utf-8") as fh:
                    fh.write(f"sops:\n  age:\n    - recipient: {old_pub}\n")
                code, _, err = _run_main(["retire", "--dir", kdir, "--stems", "demo", "--skip-guard"])
                self.assertEqual(code, 1)
                self.assertIn("still appears in SOPS file", err)
                with open(retired, encoding="utf-8") as fh:
                    self.assertEqual(fh.read(), "# header without newline")

                # Clean tracked SOPS file, failing guard -> restores original file
                with open(sops_file, "w", encoding="utf-8") as fh:
                    fh.write(f"sops:\n  age:\n    - recipient: {new_pub}\n")
                with open(guard, "w", encoding="utf-8") as fh:
                    fh.write("import sys; sys.exit('boom')\n")
                code, _, err = _run_main(["retire", "--dir", kdir, "--stems", "demo", "--guard-script", guard])
                self.assertEqual(code, 1)
                self.assertIn("restored .sops-retired-recipients", err)
                with open(retired, encoding="utf-8") as fh:
                    self.assertEqual(fh.read(), "# header without newline")

                # Passing guard -> writes atomically, preserves mode, adds leading newline
                with open(guard, "w", encoding="utf-8") as fh:
                    fh.write("print('guard ok')\n")
                code, out, _ = _run_main(
                    ["retire", "--dir", kdir, "--stems", "demo", "--label-prefix", "ansible", "--guard-script", guard]
                )
                self.assertEqual(code, 0)
                self.assertIn("guardrail: passed", out)
                self.assertIn("retired 1 recipient(s)", out)
                with open(retired, encoding="utf-8") as fh:
                    final_text = fh.read()
                self.assertIn(f"\n{old_pub}  # ansible demo, retired ", final_text)
                self.assertEqual(stat.S_IMODE(os.stat(retired).st_mode), 0o644)

                # Re-run fails with already retired
                code, _, err = _run_main(["retire", "--dir", kdir, "--stems", "demo", "--guard-script", guard])
                self.assertEqual(code, 1)
                self.assertIn("already retired", err)
            finally:
                os.chdir(cwd)

    def test_connect_delete_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, _, err = _run_main(["connect-delete-gate", "--dir", tmp, "--cluster", "k3s-rabbit"])
            self.assertEqual(code, 1)
            self.assertIn("missing", err)

            topo = os.path.join(tmp, "connect-server-topology.txt")
            with open(topo, "w", encoding="utf-8") as fh:
                fh.write(
                    "date=2026-12-27\n"
                    "mode=PARTIAL_SHARED\n"
                    "groups=k3s-rabbit,k8s-vms-daniele;kubenuc\n"
                    "k3s-rabbit=aaaaaaaaaaaaaaaa\n"
                    "k8s-vms-daniele=aaaaaaaaaaaaaaaa\n"
                    "kubenuc=bbbbbbbbbbbbbbbb\n"
                )
            code, _, err = _run_main(["connect-delete-gate", "--dir", tmp, "--cluster", "k3s-rabbit"])
            self.assertEqual(code, 1)
            self.assertIn("GATE FORBIDDEN", err)

            code, out, _ = _run_main(["connect-delete-gate", "--dir", tmp, "--cluster", "k8s-vms-daniele"])
            self.assertEqual(code, 0)
            self.assertIn("GATE ALLOWED", out)

            code, out, _ = _run_main(["connect-delete-gate", "--dir", tmp, "--cluster", "kubenuc"])
            self.assertEqual(code, 0)
            self.assertIn("distinct", out)

            # Contradictory mode/groups or malformed digest must fail closed
            with open(topo, "w", encoding="utf-8") as fh:
                fh.write(
                    "date=2026-12-27\n"
                    "mode=ALL_SHARED\n"
                    "groups=k3s-rabbit,k8s-vms-daniele,kubenuc\n"
                    "k3s-rabbit=aaaaaaaaaaaaaaaa\n"
                    "k8s-vms-daniele=aaaaaaaaaaaaaaaa\n"
                    "kubenuc=bbbbbbbbbbbbbbbb\n"
                )
            code, _, err = _run_main(["connect-delete-gate", "--dir", tmp, "--cluster", "kubenuc"])
            self.assertEqual(code, 1)
            self.assertIn("contradict", err)

            with open(topo, "w", encoding="utf-8") as fh:
                fh.write(
                    "date=2026-12-27\n"
                    "mode=DISTINCT\n"
                    "groups=k3s-rabbit;k8s-vms-daniele;kubenuc\n"
                    "k3s-rabbit=NOT_HEX\n"
                    "k8s-vms-daniele=bbbbbbbbbbbbbbbb\n"
                    "kubenuc=cccccccccccccccc\n"
                )
            code, _, err = _run_main(["connect-delete-gate", "--dir", tmp, "--cluster", "kubenuc"])
            self.assertEqual(code, 1)
            self.assertIn("invalid digest", err)

    def test_compare_op_field_no_value_leak(self):
        encoded = base64.b64encode(b"https://example.invalid/hook\n").decode("ascii")
        with mock.patch.object(gates, "run_cmd", side_effect=["https://example.invalid/hook", encoded]):
            code, out, err = _run_main(
                ["compare-op-field", "--context", "c1", "--namespace", "flux-system", "--entry", "slack-url", "--field", "address", "--op-ref", "op://v/i/f"]
            )
        self.assertEqual(code, 0)
        self.assertIn("MATCH", out)
        self.assertNotIn("example.invalid", out + err)

        with mock.patch.object(gates, "run_cmd", side_effect=["https://new.invalid/hook", encoded]):
            code, out, err = _run_main(
                ["compare-op-field", "--context", "c1", "--namespace", "flux-system", "--entry", "slack-url", "--field", "address", "--op-ref", "op://v/i/f"]
            )
        self.assertEqual(code, 1)
        self.assertIn("MISMATCH", out)
        self.assertNotIn("new.invalid", out + err)
        self.assertNotIn("example.invalid", out + err)

    def test_flux_freshness_rejects_bad_sha_and_accepts_healthy(self):
        code, _, err = _run_main(["flux-freshness", "--context", "ctx", "--cluster", "kubenuc", "--head-sha", "notasha"])
        self.assertEqual(code, 2)
        self.assertIn("invalid head SHA", err)

        sha = "a" * 40
        git_obj = {
            "spec": {"suspend": False},
            "metadata": {"generation": 1},
            "status": {
                "observedGeneration": 1,
                "conditions": [{"type": "Ready", "status": "True", "lastTransitionTime": "2026-12-27T00:00:00Z"}],
                "artifact": {"revision": f"main@sha1:{sha}"},
            },
        }
        ks_obj = {
            "items": [{
                "metadata": {"name": "flux-system", "generation": 1},
                "spec": {
                    "suspend": False,
                    "path": "./clusters/kubenuc",
                    "sourceRef": {"kind": "GitRepository", "name": "flux-system"},
                },
                "status": {
                    "observedGeneration": 1,
                    "conditions": [{"type": "Ready", "status": "True", "lastTransitionTime": "2026-12-27T00:00:00Z"}],
                    "lastAppliedRevision": f"main@sha1:{sha}",
                    "lastAttemptedRevision": f"main@sha1:{sha}",
                },
            }]
        }
        fake_ok = mock.Mock(returncode=0)
        with mock.patch.object(gates, "run_json", side_effect=[git_obj, ks_obj]), \
             mock.patch.object(gates.subprocess, "run", return_value=fake_ok):
            code, out, _ = _run_main(["flux-freshness", "--context", "ctx", "--cluster", "kubenuc", "--head-sha", sha])
        self.assertEqual(code, 0)
        self.assertIn("OK: GitRepository/flux-system", out)
        self.assertIn("OK: Kustomization/flux-system", out)


if __name__ == "__main__":
    unittest.main(verbosity=1)
