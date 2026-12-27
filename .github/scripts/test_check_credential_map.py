#!/usr/bin/env python3
"""Unit tests for .github/scripts/check-credential-map.py."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import tempfile
import unittest
from pathlib import Path
from typing import Any

import yaml

SCRIPT_PATH = Path(__file__).with_name("check-credential-map.py")
SPEC = importlib.util.spec_from_file_location("check_credential_map", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _base_entry(
    entry_id: str = "sample-item",
    *,
    ticket: str = "CODE-161",
    refresh_method: str = "restart",
    overlap: str = "supported",
    same_key_as: str = "none",
    opi_paths: list[str] | None = None,
    tf_keys: list[str] | None = None,
    gh_refs: list[str] | None = None,
    proof: str = "Verify consumer authentication succeeds",
    name: str = "Sample credential",
) -> dict[str, Any]:
    return {
        "id": entry_id,
        "name": name,
        "category": "cloud",
        "ticket": ticket,
        "refresh_method": refresh_method,
        "overlap": overlap,
        "quota": "multiple",
        "proof": proof,
        "rollback": "Restore prior revision and re-verify",
        "same_key_as": same_key_as,
        "consumers": {
            "onepassword_items": opi_paths if opi_paths is not None else [],
            "terraform_onepassword_items": tf_keys if tf_keys is not None else [],
            "github_secrets": gh_refs if gh_refs is not None else [],
        },
    }


class CredentialMapCheckerTests(unittest.TestCase):
    def _create_fixture(
        self,
        root: Path,
        *,
        tf_block_kind: str = "data",
        include_second_opi: bool = False,
        extra_wf_ref: str = "",
        entries: list[dict[str, Any]] | None = None,
        schema_version: int = 1,
    ) -> Path:
        _write(
            root / "clusters/cluster-a/apps/demo/secrets/demo.yml",
            "apiVersion: onepassword.com/v1\nkind: OnePasswordItem\nmetadata:\n  name: demo\nspec:\n  itemPath: vaults/demo/items/demo\n",
        )
        if include_second_opi:
            _write(
                root / "clusters/cluster-a/apps/extra/secrets/extra.yml",
                "apiVersion: onepassword.com/v1\nkind: OnePasswordItem\nmetadata:\n  name: extra\nspec:\n  itemPath: vaults/demo/items/extra\n",
            )
        _write(
            root / "terraform/demo/data.tf",
            f'{tf_block_kind} "onepassword_item" "demo_cred" {{\n  vault = "placeholder"\n  title = "Demo"\n}}\n',
        )
        wf_lines = [
            "name: demo",
            "on: workflow_dispatch",
            "jobs:",
            "  run:",
            "    runs-on: ubuntu-latest",
            "    steps:",
            "      - run: sops -d secrets.sops.yaml",
            "        env:",
            "          GH_AUTH: ${{ secrets.GITHUB_TOKEN }}",
            "          DEMO_REF: ${{ secrets.DEMO_API_REF }}",
        ]
        if extra_wf_ref:
            wf_lines.append(f"          EXTRA_REF: ${{{{ secrets.{extra_wf_ref} }}}}")
        _write(root / ".github/workflows/demo.yml", "\n".join(wf_lines) + "\n")

        map_entries = (
            entries
            if entries is not None
            else [
                _base_entry(
                    opi_paths=["clusters/cluster-a/apps/demo/secrets/demo.yml"],
                    tf_keys=["terraform/demo/data.tf:demo_cred"],
                    gh_refs=["DEMO_API_REF"],
                )
            ]
        )
        map_path = root / "docs/credential-map.yaml"
        _write(
            map_path,
            yaml.safe_dump({"schema_version": schema_version, "credentials": map_entries}),
        )
        return map_path

    def test_valid_fixture_passes_and_ignores_github_token_and_prose(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            map_path = self._create_fixture(root)
            stats, errors = MOD.check_repo(root, map_path)
            self.assertEqual(errors, [])
            self.assertEqual(stats["entries"], 1)
            self.assertEqual(stats["onepassword_items"], 1)
            self.assertEqual(stats["terraform_items"], 1)
            self.assertEqual(stats["github_refs"], 1)

    def test_data_to_ephemeral_migration_stays_valid_without_map_change(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            map_path = self._create_fixture(root, tf_block_kind="ephemeral")
            stats, errors = MOD.check_repo(root, map_path)
            self.assertEqual(errors, [])
            self.assertEqual(stats["terraform_items"], 1)

    def test_missing_onepassword_item_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            map_path = self._create_fixture(root, include_second_opi=True)
            _, errors = MOD.check_repo(root, map_path)
            self.assertTrue(
                any(
                    "unregistered OnePasswordItem: clusters/cluster-a/apps/extra/secrets/extra.yml"
                    in err
                    for err in errors
                ),
                errors,
            )

    def test_multi_doc_onepassword_item_in_second_doc_and_sops_skip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            map_path = self._create_fixture(root)
            _write(
                root / "clusters/cluster-a/apps/multi/secrets/multi.yml",
                "apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: cm\n---\n"
                "apiVersion: onepassword.com/v1\nkind: OnePasswordItem\nmetadata:\n  name: second\n",
            )
            _write(
                root / "clusters/cluster-a/apps/multi/secrets/enc.sops.yml",
                "not: [valid: yaml\n",
            )
            _, errors = MOD.check_repo(root, map_path)
            self.assertTrue(
                any("clusters/cluster-a/apps/multi/secrets/multi.yml" in err for err in errors),
                errors,
            )
            self.assertFalse(any("enc.sops.yml" in err for err in errors), errors)

    def test_missing_tf_data_block_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            map_path = self._create_fixture(root, tf_block_kind="data")
            _write(
                root / "terraform/extra/data.tf",
                'data "onepassword_item" "extra_data" {\n  title = "Extra"\n}\n',
            )
            _, errors = MOD.check_repo(root, map_path)
            self.assertTrue(
                any(
                    "unregistered Terraform onepassword_item: terraform/extra/data.tf:extra_data"
                    in err
                    for err in errors
                ),
                errors,
            )

    def test_missing_tf_ephemeral_block_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            map_path = self._create_fixture(root, tf_block_kind="data")
            _write(
                root / "terraform/extra/data.tf",
                'ephemeral "onepassword_item" "extra_eph" {\n  title = "Extra"\n}\n',
            )
            _, errors = MOD.check_repo(root, map_path)
            self.assertTrue(
                any(
                    "unregistered Terraform onepassword_item: terraform/extra/data.tf:extra_eph"
                    in err
                    for err in errors
                ),
                errors,
            )

    def test_hcl_comments_heredocs_bare_labels_and_dot_terraform(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            map_path = self._create_fixture(root)
            _write(
                root / "terraform/demo/commented.tf",
                '# data "onepassword_item" "ignored_hash" {\n# }\n'
                '// ephemeral "onepassword_item" "ignored_slash" {\n'
                '/* data "onepassword_item" "ignored_block" {} */\n'
                'locals {\n'
                '  script = <<-EOF\n'
                '    rm -rf /tmp/*\n'
                '    echo "unclosed quote\n'
                '    data "onepassword_item" "phantom_in_heredoc" {}\n'
                '  EOF\n'
                '  mod = "git::https://example/repo//sub"\n'
                '}\n'
                'data/* sep */"onepassword_item" "after_heredoc" {}\n'
                'data onepassword_item bare_label {}\n',
            )
            _write(
                root / "terraform/.terraform/modules/ignored.tf",
                'data "onepassword_item" "must_ignore" {}\n',
            )
            _, errors = MOD.check_repo(root, map_path)
            self.assertTrue(
                any("terraform/demo/commented.tf:after_heredoc" in err for err in errors),
                errors,
            )
            self.assertTrue(
                any("terraform/demo/commented.tf:bare_label" in err for err in errors),
                errors,
            )
            self.assertFalse(any("phantom_in_heredoc" in err for err in errors), errors)
            self.assertFalse(any("ignored_" in err for err in errors), errors)
            self.assertFalse(any("must_ignore" in err for err in errors), errors)

    def test_workflow_dot_bracket_and_dynamic_expressions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            map_path = self._create_fixture(root, extra_wf_ref="EXTRA_API_REF")
            _write(
                root / ".github/workflows/bracket.yml",
                "name: bracket\non: workflow_dispatch\njobs:\n  j:\n    runs-on: ubuntu-latest\n"
                "    steps:\n      - run: echo ok\n        env:\n"
                "          A: ${{ secrets['BRACKET_REF'] }}\n"
                "          B: ${{ toJSON(secrets) }}\n",
            )
            _, errors = MOD.check_repo(root, map_path)
            self.assertTrue(any("EXTRA_API_REF" in err for err in errors), errors)
            self.assertTrue(any("BRACKET_REF" in err for err in errors), errors)
            self.assertTrue(any("toJSON(secrets)" in err for err in errors), errors)

    def test_stale_registered_entry_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            entries = [
                _base_entry(
                    opi_paths=[
                        "clusters/cluster-a/apps/demo/secrets/demo.yml",
                        "clusters/cluster-a/apps/old/secrets/old.yml",
                    ],
                    tf_keys=[
                        "terraform/demo/data.tf:demo_cred",
                        "terraform/old/data.tf:old_cred",
                    ],
                    gh_refs=["DEMO_API_REF", "OLD_API_REF"],
                )
            ]
            map_path = self._create_fixture(root, entries=entries)
            _, errors = MOD.check_repo(root, map_path)
            self.assertTrue(any("stale registered OnePasswordItem" in err for err in errors))
            self.assertTrue(
                any("stale registered Terraform onepassword_item" in err for err in errors)
            )
            self.assertTrue(any("stale registered GitHub Actions env ref" in err for err in errors))

    def test_same_key_as_valid_and_invalid(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ok_entries = [
                _base_entry(
                    "item-a",
                    same_key_as="unverified",
                    opi_paths=["clusters/cluster-a/apps/demo/secrets/demo.yml"],
                    tf_keys=["terraform/demo/data.tf:demo_cred"],
                    gh_refs=["DEMO_API_REF"],
                ),
                _base_entry("item-b", same_key_as="item-a"),
            ]
            map_path = self._create_fixture(root, entries=ok_entries)
            _, errors = MOD.check_repo(root, map_path)
            self.assertEqual(errors, [])

            bad_entries = [
                _base_entry(
                    "item-a",
                    same_key_as="item-a",
                    opi_paths=["clusters/cluster-a/apps/demo/secrets/demo.yml"],
                    tf_keys=["terraform/demo/data.tf:demo_cred"],
                    gh_refs=["DEMO_API_REF"],
                ),
                _base_entry("item-b", same_key_as="does-not-exist"),
            ]
            map_path = self._create_fixture(root, entries=bad_entries)
            _, errors = MOD.check_repo(root, map_path)
            self.assertTrue(any("must not reference itself" in err for err in errors))
            self.assertTrue(any("unknown id 'does-not-exist'" in err for err in errors))

    def test_schema_validation_edge_cases(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bad_entries = [
                _base_entry(
                    "Bad_ID",
                    ticket="JIRA-99",
                    refresh_method="magic",
                    overlap="single",
                    opi_paths=["clusters/cluster-a/apps/demo/secrets/demo.yml"],
                    tf_keys=["terraform/demo/data.tf:demo_cred"],
                    gh_refs=["DEMO_API_REF", "DEMO_API_REF"],
                ),
            ]
            bad_entries[0]["extra_key"] = "nope"
            bad_entries[0]["consumers"]["github_secret"] = []
            map_path = self._create_fixture(root, entries=bad_entries, schema_version=2)
            _, errors = MOD.check_repo(root, map_path)
            self.assertTrue(any("schema_version" in err for err in errors), errors)
            self.assertTrue(any("kebab-case" in err for err in errors), errors)
            self.assertTrue(any("invalid ticket format" in err for err in errors), errors)
            self.assertTrue(any("invalid refresh_method" in err for err in errors), errors)
            self.assertTrue(any("overlap must start with" in err for err in errors), errors)
            self.assertTrue(any("duplicate consumer" in err for err in errors), errors)
            self.assertTrue(any("unexpected key 'extra_key'" in err for err in errors), errors)
            self.assertTrue(
                any("unexpected consumers key 'github_secret'" in err for err in errors),
                errors,
            )

    def test_duplicate_yaml_mapping_key_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            map_path = self._create_fixture(root)
            dup_yaml = (
                "schema_version: 1\n"
                "schema_version: 1\n"
                "credentials: []\n"
            )
            _write(map_path, dup_yaml)
            _, errors = MOD.check_repo(root, map_path)
            self.assertTrue(any("duplicate key" in err for err in errors), errors)

    def test_duplicate_id_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            entries = [
                _base_entry(
                    "dup-id",
                    opi_paths=["clusters/cluster-a/apps/demo/secrets/demo.yml"],
                    tf_keys=["terraform/demo/data.tf:demo_cred"],
                    gh_refs=["DEMO_API_REF"],
                ),
                _base_entry("dup-id"),
            ]
            map_path = self._create_fixture(root, entries=entries)
            _, errors = MOD.check_repo(root, map_path)
            self.assertTrue(any("duplicate id" in err for err in errors))

    def test_hygiene_rejects_sensitive_shapes_comments_and_redacts_output(self) -> None:
        # Build synthetic fixtures at runtime so raw source scans stay clean.
        fake_uuid = "-".join(["12345678", "1234", "1234", "1234", "1234567890ab"])
        fake_b32_lo = "ab2cd3ef4gh5ij6kl7mn2op3qr"
        fake_b32_hi = fake_b32_lo.upper()
        fake_ipv4 = ".".join(["192", "0", "2", "10"])
        fake_url = "https" + "://" + "example" + ".invalid/status"
        fake_fqdn = "host" + "." + "internal"
        fake_aws_id = "AKIA" + "0123456789ABCDEF"
        fake_arn = "arn:" + "aws:kms:us-east-1:123456789012:key/sample"

        cases = (
            (fake_uuid, "UUID-like"),
            (fake_b32_lo, "26-char base32"),
            (fake_b32_hi, "26-char base32"),
            (f"check {fake_ipv4} reachability", "IPv4 literal"),
            (f"hit {fake_url}", "URL literal"),
            (f"connect to {fake_fqdn}", "private/internal FQDN"),
            (f"key {fake_aws_id}", "AWS access-key-ID"),
            (f"ref {fake_arn}", "AWS ARN literal"),
        )
        for bad_text, expected in cases:
            with self.subTest(expected=expected):
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    entries = [
                        _base_entry(
                            proof=bad_text,
                            opi_paths=["clusters/cluster-a/apps/demo/secrets/demo.yml"],
                            tf_keys=["terraform/demo/data.tf:demo_cred"],
                            gh_refs=["DEMO_API_REF"],
                        )
                    ]
                    map_path = self._create_fixture(root, entries=entries)
                    _, errors = MOD.check_repo(root, map_path)
                    joined = "\n".join(errors)
                    self.assertTrue(expected in joined, errors)
                    # Redaction check: raw offending value must not appear in diagnostics.
                    raw_token = bad_text.split()[-1]
                    self.assertNotIn(raw_token, joined)

        # Also verify YAML comments are scanned.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            map_path = self._create_fixture(root)
            _write(map_path, f"# leaked {fake_uuid}\n" + map_path.read_text(encoding="utf-8"))
            _, errors = MOD.check_repo(root, map_path)
            joined = "\n".join(errors)
            self.assertIn("UUID-like", joined)
            self.assertNotIn(fake_uuid, joined)

    def test_main_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            map_path = self._create_fixture(root)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = MOD.main(["--repo-root", str(root), "--map-path", str(map_path)])
            self.assertEqual(rc, 0)
            self.assertIn("OK:", buf.getvalue())

            _write(
                root / "clusters/cluster-a/apps/extra/secrets/extra.yml",
                "apiVersion: onepassword.com/v1\nkind: OnePasswordItem\nmetadata:\n  name: extra\n",
            )
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = MOD.main(["--repo-root", str(root), "--map-path", str(map_path)])
            self.assertEqual(rc, 1)
            self.assertIn("FAILED", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
