#!/usr/bin/env python3
"""Unit tests for .github/scripts/check-onepassword-restart-coverage.py."""
from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path

SCRIPT_PATH = Path(__file__).with_name("check-onepassword-restart-coverage.py")

spec = importlib.util.spec_from_file_location("check_op_restart", SCRIPT_PATH)
assert spec and spec.loader
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


class CheckOnePasswordRestartCoverageTest(unittest.TestCase):
    def _make_allowlist(self, root: Path, content: str = "exceptions: []\n") -> Path:
        al = root / "allowlist.yaml"
        _write(al, content)
        return al

    def test_uncovered_onepassworditem_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(
                root / "clusters/c1/apps/demo/secrets/item.yml",
                "apiVersion: onepassword.com/v1\nkind: OnePasswordItem\nmetadata:\n  name: demo-secret\n",
            )
            _write(
                root / "clusters/c1/apps/demo/manifests/deploy.yml",
                "apiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: demo\nspec:\n  template:\n    spec:\n      containers:\n        - name: app\n          env:\n            - name: TOKEN\n              valueFrom:\n                secretKeyRef:\n                  name: demo-secret\n                  key: token\n",
            )
            al = self._make_allowlist(root)
            _res, errs = mod.check_coverage(root / "clusters", ["c1"], al, reloader_clusters={"c1"})
            self.assertEqual(len(errs), 1)
            self.assertIn("c1/demo/demo-secret", errs[0])

    def test_comment_or_substring_does_not_count_as_covered(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(
                root / "clusters/c1/apps/demo/secrets/item.yml",
                "apiVersion: onepassword.com/v1\nkind: OnePasswordItem\nmetadata:\n  name: db\n",
            )
            _write(
                root / "clusters/c1/apps/demo/manifests/deploy.yml",
                "# mentions db\napiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: demo\n  annotations:\n    reloader.stakater.com/auto: 'true'\nspec:\n  template:\n    spec:\n      containers:\n        - name: app\n          envFrom:\n            - secretRef:\n                name: db-other\n",
            )
            al = self._make_allowlist(root)
            _res, errs = mod.check_coverage(root / "clusters", ["c1"], al, reloader_clusters={"c1"})
            self.assertEqual(len(errs), 1)
            self.assertIn("c1/demo/db", errs[0])

    def test_reloader_workload_and_pod_template_annotations_pass(self) -> None:
        for label, manifest in (
            (
                "workload",
                "apiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: demo\n  annotations:\n    reloader.stakater.com/auto: 'true'\nspec:\n  template:\n    spec:\n      containers:\n        - name: app\n          envFrom:\n            - secretRef:\n                name: demo-secret\n",
            ),
            (
                "pod-template",
                "apiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: demo\nspec:\n  template:\n    metadata:\n      annotations:\n        reloader.stakater.com/auto: 'true'\n    spec:\n      containers:\n        - name: app\n          envFrom:\n            - secretRef:\n                name: demo-secret\n",
            ),
        ):
            with self.subTest(label=label), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                _write(
                    root / "clusters/c1/apps/demo/secrets/item.yml",
                    "apiVersion: onepassword.com/v1\nkind: OnePasswordItem\nmetadata:\n  name: demo-secret\n",
                )
                _write(root / "clusters/c1/apps/demo/manifests/deploy.yml", manifest)
                al = self._make_allowlist(root)
                res, errs = mod.check_coverage(
                    root / "clusters", ["c1"], al, reloader_clusters={"c1"}
                )
                self.assertEqual(errs, [])
                self.assertEqual(res[0]["mechanism"], "reloader")

    def test_reloader_ignored_on_cluster_without_reloader(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(
                root / "clusters/no-rel/apps/demo/secrets/item.yml",
                "apiVersion: onepassword.com/v1\nkind: OnePasswordItem\nmetadata:\n  name: demo-secret\n",
            )
            _write(
                root / "clusters/no-rel/apps/demo/manifests/deploy.yml",
                "apiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: demo\n  annotations:\n    reloader.stakater.com/auto: 'true'\nspec:\n  template:\n    spec:\n      containers:\n        - name: app\n          envFrom:\n            - secretRef:\n                name: demo-secret\n",
            )
            al = self._make_allowlist(root)
            _res, errs = mod.check_coverage(
                root / "clusters", ["no-rel"], al, reloader_clusters={"other"}
            )
            self.assertEqual(len(errs), 1)
            self.assertIn("no-rel/demo/demo-secret", errs[0])

    def test_operator_auto_restart_scoped_to_matching_doc(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(
                root / "clusters/c1/apps/demo/secrets/item.yml",
                "apiVersion: onepassword.com/v1\nkind: OnePasswordItem\nmetadata:\n  name: secret-a\n---\napiVersion: onepassword.com/v1\nkind: OnePasswordItem\nmetadata:\n  name: secret-b\n",
            )
            _write(
                root / "clusters/c1/apps/demo/manifests/deploy.yml",
                "apiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: a\n  annotations:\n    operator.1password.io/auto-restart: 'true'\nspec:\n  template:\n    spec:\n      containers:\n        - name: app\n          envFrom:\n            - secretRef:\n                name: secret-a\n---\napiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: b\nspec:\n  template:\n    spec:\n      containers:\n        - name: app\n          envFrom:\n            - secretRef:\n                name: secret-b\n",
            )
            al = self._make_allowlist(root)
            res, errs = mod.check_coverage(root / "clusters", ["c1"], al, reloader_clusters=set())
            by_secret = {r["secret"]: r["mechanism"] for r in res}
            self.assertEqual(by_secret["secret-a"], "operator-auto-restart")
            self.assertEqual(by_secret["secret-b"], "UNCOVERED")
            self.assertEqual(len(errs), 1)

    def test_values_from_alloy_and_flux_provider_pass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(
                root / "clusters/c1/apps/falco/secrets/item.yml",
                "apiVersion: onepassword.com/v1\nkind: OnePasswordItem\nmetadata:\n  name: falco-creds\n",
            )
            _write(
                root / "clusters/c1/apps/falco/manifests/release.yml",
                "apiVersion: helm.toolkit.fluxcd.io/v2\nkind: HelmRelease\nmetadata:\n  name: falco\nspec:\n  valuesFrom:\n    - kind: Secret\n      name: falco-creds\n      valuesKey: token\n",
            )
            _write(
                root / "clusters/c1/apps/alloy/secrets/item.yml",
                "apiVersion: onepassword.com/v1\nkind: OnePasswordItem\nmetadata:\n  name: alloy-tok\n",
            )
            _write(
                root / "clusters/c1/apps/alloy/manifests/release.yml",
                "apiVersion: helm.toolkit.fluxcd.io/v2\nkind: HelmRelease\nmetadata:\n  name: alloy\nspec:\n  values:\n    extraConfig: |\n      remote.kubernetes.secret \"tok\" {\n        name = \"alloy-tok\"\n      }\n",
            )
            _write(
                root / "clusters/c1/apps/fluxcd/secrets/slack.yml",
                "apiVersion: onepassword.com/v1\nkind: OnePasswordItem\nmetadata:\n  name: slack-url\n",
            )
            _write(
                root / "clusters/c1/apps/fluxcd/notifications.yaml",
                "apiVersion: notification.toolkit.fluxcd.io/v1beta3\nkind: Provider\nmetadata:\n  name: slack\nspec:\n  secretRef:\n    name: slack-url\n",
            )
            al = self._make_allowlist(root)
            res, errs = mod.check_coverage(root / "clusters", ["c1"], al, reloader_clusters={"c1"})
            self.assertEqual(errs, [])
            by_secret = {r["secret"]: r["mechanism"] for r in res}
            self.assertEqual(by_secret["falco-creds"], "values-from")
            self.assertEqual(by_secret["alloy-tok"], "alloy-remote-secret")
            self.assertEqual(by_secret["slack-url"], "flux-notification-controller")

    def test_missing_cluster_dir_and_allowlist_rules(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "clusters/c1/apps").mkdir(parents=True)
            al = self._make_allowlist(
                root,
                "exceptions:\n  - cluster: c2\n    app: other\n    secret: x\n    category: test\n    reason: scoped to c2\n",
            )
            # Filtering to c1 must not treat c2's allowlist entry as stale.
            _res, errs = mod.check_coverage(root / "clusters", ["c1"], al)
            self.assertEqual(errs, [])

            # Missing apps/ directory must fail loudly.
            _res, errs_missing = mod.check_coverage(root / "clusters", ["nonexistent"], al)
            self.assertTrue(any("missing apps directory" in e for e in errs_missing))

            # Stale entry when Secret is now covered must explain why.
            _write(
                root / "clusters/c1/apps/demo/secrets/item.yml",
                "apiVersion: onepassword.com/v1\nkind: OnePasswordItem\nmetadata:\n  name: demo-secret\n",
            )
            _write(
                root / "clusters/c1/apps/demo/manifests/release.yml",
                "apiVersion: helm.toolkit.fluxcd.io/v2\nkind: HelmRelease\nmetadata:\n  name: demo\nspec:\n  valuesFrom:\n    - kind: Secret\n      name: demo-secret\n",
            )
            al_cov = self._make_allowlist(
                root,
                "exceptions:\n  - cluster: c1\n    app: demo\n    secret: demo-secret\n    category: test\n    reason: old\n",
            )
            _res, errs_cov = mod.check_coverage(root / "clusters", ["c1"], al_cov)
            self.assertTrue(any("now covered by values-from" in e for e in errs_cov))

            # needs-followup requires ticket.
            al_followup = self._make_allowlist(
                root,
                "exceptions:\n  - cluster: c1\n    app: demo\n    secret: demo-secret\n    category: needs-followup\n    reason: missing ticket\n",
            )
            _res, errs_fu = mod.check_coverage(root / "clusters", ["c1"], al_followup)
            self.assertTrue(any("missing required field(s): ticket" in e for e in errs_fu))


if __name__ == "__main__":
    unittest.main()
