#!/usr/bin/env python3
"""Unit tests for scripts/check-tf-state-keys.py."""

from __future__ import annotations

import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

SCRIPT_PATH = Path(__file__).resolve().parent / "check-tf-state-keys.py"
SPEC = importlib.util.spec_from_file_location("check_tf_state_keys", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)


class CheckTfStateKeysTests(unittest.TestCase):
    def test_v4_state_redacts_values_map_keys_and_sensitive_attributes(self) -> None:
        sentinel_pw = "SUPER_UNIQUE_VALUE_DO_NOT_LEAK_1"
        sentinel_url = "https://private-endpoint.example.invalid"
        sentinel_ext = "EXT_RESULT_VALUE_DO_NOT_LEAK_2"
        sentinel_sens = "SENSITIVE_PATH_PAYLOAD_DO_NOT_LEAK_3"
        sentinel_map_key = "host.internal.example\nINJECTED"

        state = {
            "version": 4,
            "resources": [
                {
                    "mode": "data",
                    "type": "onepassword_item",
                    "name": "svc",
                    "instances": [
                        {
                            "attributes": {
                                "url": sentinel_url,
                                "password": sentinel_pw,
                                "section": [
                                    {
                                        "label": "extra",
                                        "field": [
                                            {"label": "api_key", "value": sentinel_pw},
                                        ],
                                    }
                                ],
                                "tags": [],
                                "meta": {sentinel_map_key: sentinel_pw},
                            },
                            "sensitive_attributes": [sentinel_sens],
                        }
                    ],
                },
                {
                    "mode": "data",
                    "type": "external",
                    "name": "pve_auth",
                    "instances": [
                        {
                            "attributes": {
                                "result": {"secret_map_key": sentinel_ext},
                            }
                        }
                    ],
                },
                {
                    "module": "module.mail",
                    "mode": "managed",
                    "type": "hcloud_server",
                    "name": "this",
                    "instances": [
                        {
                            "attributes": {
                                "name": "host-value-never-printed",
                                "ipv4_address": "203.0.113.10",
                            }
                        }
                    ],
                },
            ],
        }

        stdout = io.StringIO()
        stderr = io.StringIO()
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as tmp:
            json.dump(state, tmp)
            tmp_path = Path(tmp.name)

        try:
            with redirect_stdout(stdout), redirect_stderr(stderr):
                code = MODULE.main([str(tmp_path)])
        finally:
            tmp_path.unlink(missing_ok=True)

        output = stdout.getvalue()
        self.assertEqual(code, 1)
        self.assertEqual(stderr.getvalue(), "")
        self.assertIn("data onepassword_item data.onepassword_item.svc [FLAGGED]", output)
        self.assertIn("data external data.external.pve_auth [FLAGGED]", output)
        self.assertIn("managed hcloud_server module.mail.hcloud_server.this", output)
        self.assertIn("section[].field[].label", output)
        self.assertIn("section[].field[].value", output)
        self.assertIn("meta.{*}", output)
        self.assertIn("result.{*}", output)
        self.assertIn("tags[]", output)
        self.assertIn("2 unallowlisted flagged, 0 allowlisted flagged", output)

        for forbidden in (
            sentinel_pw,
            sentinel_url,
            sentinel_ext,
            sentinel_sens,
            sentinel_map_key,
            "host.internal.example",
            "INJECTED",
            "secret_map_key",
            "host-value-never-printed",
            "203.0.113.10",
        ):
            self.assertNotIn(forbidden, output)

    def test_allow_address_redacts_string_indices_and_prevents_prefix_match(self) -> None:
        state = {
            "version": 4,
            "resources": [
                {
                    "mode": "data",
                    "type": "onepassword_item",
                    "name": "slack_webhook",
                    "instances": [{"attributes": {"hostname": "hidden-webhook"}}],
                },
                {
                    "mode": "data",
                    "type": "onepassword_item",
                    "name": "stack_env",
                    "instances": [
                        {
                            "index_key": "Sensitive-Item-Title-A",
                            "attributes": {"section": [{"field": [{"label": "K", "value": "V"}]}]},
                        },
                        {
                            "index_key": "Sensitive-Item-Title-B",
                            "attributes": {"section": [{"field": [{"label": "K", "value": "V"}]}]},
                        },
                    ],
                },
                {
                    "mode": "data",
                    "type": "onepassword_item",
                    "name": "stack_env_extra",
                    "instances": [{"attributes": {"password": "must-still-flag"}}],
                },
                {
                    "module": 'module.tenant["SECRET_TENANT"]',
                    "mode": "data",
                    "type": "external",
                    "name": "mod_ext",
                    "instances": [
                        {"index_key": "SECRET_ID", "attributes": {"result": {"k": "v"}}}
                    ],
                },
            ],
        }

        stdout = io.StringIO()
        stderr = io.StringIO()
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as tmp:
            json.dump(state, tmp)
            tmp_path = Path(tmp.name)

        try:
            with redirect_stdout(stdout), redirect_stderr(stderr):
                code = MODULE.main(
                    [
                        str(tmp_path),
                        "--allow-address",
                        "data.onepassword_item.slack_webhook",
                        "--allow-address",
                        "data.onepassword_item.stack_env",
                        "--allow-address",
                        "data.onepassword_item.nonexistent_stale",
                    ]
                )
        finally:
            tmp_path.unlink(missing_ok=True)

        output = stdout.getvalue()
        self.assertEqual(code, 1)
        self.assertIn(
            'data.onepassword_item.stack_env["<redacted>"] [ALLOWLISTED]',
            output,
        )
        # Prefix must NOT match a different resource name.
        self.assertIn("data.onepassword_item.stack_env_extra [FLAGGED]", output)
        self.assertIn(
            'module.tenant["<redacted>"].data.external.mod_ext["<redacted>"] [FLAGGED]',
            output,
        )
        self.assertIn("2 unallowlisted flagged, 3 allowlisted flagged", output)
        self.assertIn("1 allowlist entry/entries matched no flagged data source", output)

        for forbidden in (
            "hidden-webhook",
            "must-still-flag",
            "Sensitive-Item-Title-A",
            "Sensitive-Item-Title-B",
            "SECRET_TENANT",
            "SECRET_ID",
            "nonexistent_stale",
        ):
            self.assertNotIn(forbidden, output)

    def test_cross_format_hcl_index_escaping(self) -> None:
        key_unicode = "café"
        key_interp = "${foo}"
        allow = frozenset(
            {
                'data.onepassword_item.items["café"]',
                'data.onepassword_item.items["$${foo}"]',
            }
        )
        v4_state = {
            "version": 4,
            "resources": [
                {
                    "mode": "data",
                    "type": "onepassword_item",
                    "name": "items",
                    "instances": [
                        {"index_key": key_unicode, "attributes": {"password": "p1"}},
                        {"index_key": key_interp, "attributes": {"password": "p2"}},
                    ],
                }
            ],
        }
        show_state = {
            "format_version": "1.0",
            "values": {
                "root_module": {
                    "resources": [
                        {
                            "address": 'data.onepassword_item.items["café"]',
                            "mode": "data",
                            "type": "onepassword_item",
                            "name": "items",
                            "index": key_unicode,
                            "values": {"password": "p1"},
                        },
                        {
                            "address": 'data.onepassword_item.items["$${foo}"]',
                            "mode": "data",
                            "type": "onepassword_item",
                            "name": "items",
                            "index": key_interp,
                            "values": {"password": "p2"},
                        },
                    ]
                }
            },
        }
        for state in (v4_state, show_state):
            _, unallowed, allowed, unmatched = MODULE.inspect_state(state, allow)
            self.assertEqual(unallowed, [])
            self.assertEqual(len(allowed), 2)
            self.assertEqual(unmatched, 0)

    def test_partial_allow_on_redacted_siblings_marks_exact_count(self) -> None:
        state = {
            "version": 4,
            "resources": [
                {
                    "mode": "data",
                    "type": "onepassword_item",
                    "name": "items",
                    "instances": [
                        {"index_key": "allowed-key", "attributes": {"password": "p1"}},
                        {"index_key": "blocked-key", "attributes": {"password": "p2"}},
                    ],
                }
            ],
        }
        entries, unallowed, allowed, unmatched = MODULE.inspect_state(
            state, frozenset({'data.onepassword_item.items["allowed-key"]'})
        )
        report = MODULE.render_report(entries, unallowed, allowed, unmatched)
        self.assertEqual(len(unallowed), 1)
        self.assertEqual(len(allowed), 1)
        self.assertEqual(report.count("[FLAGGED]"), 1)
        self.assertEqual(report.count("[ALLOWLISTED]"), 1)
        self.assertNotIn("allowed-key", report)
        self.assertNotIn("blocked-key", report)

    def test_clean_state_and_stdin(self) -> None:
        state = {
            "version": 4,
            "resources": [
                {
                    "mode": "managed",
                    "type": "grafana_folder",
                    "name": "alerts",
                    "instances": [{"attributes": {"title": "never-printed-title"}}],
                }
            ],
        }
        proc = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "-"],
            input=json.dumps(state),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertIn("0 unallowlisted flagged, 0 allowlisted flagged", proc.stdout)
        self.assertNotIn("never-printed-title", proc.stdout)

    def test_empty_show_json_state_exits_0(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "-"],
            input=json.dumps({"format_version": "1.0"}),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertIn("0 entries, 0 unallowlisted flagged, 0 allowlisted flagged", proc.stdout)

    def test_show_json_format_nested_child_module(self) -> None:
        state = {
            "format_version": "1.0",
            "values": {
                "root_module": {
                    "resources": [
                        {
                            "address": "data.onepassword_item.only_one",
                            "mode": "data",
                            "type": "onepassword_item",
                            "name": "only_one",
                            "values": {"password": "do-not-print-this-value"},
                        }
                    ],
                    "child_modules": [
                        {
                            "address": "module.child",
                            "resources": [
                                {
                                    "address": "module.child.data.external.nested",
                                    "mode": "data",
                                    "type": "external",
                                    "name": "nested",
                                    "values": {"result": {"key_a": "nested-val-hidden"}},
                                }
                            ],
                        }
                    ],
                }
            },
        }
        stdout = io.StringIO()
        stderr = io.StringIO()
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as tmp:
            json.dump(state, tmp)
            tmp_path = Path(tmp.name)

        try:
            with redirect_stdout(stdout), redirect_stderr(stderr):
                code = MODULE.main(
                    [
                        str(tmp_path),
                        "--allow-address",
                        "data.onepassword_item.only_one",
                        "--allow-address",
                        "module.child.data.external.nested",
                    ]
                )
        finally:
            tmp_path.unlink(missing_ok=True)

        output = stdout.getvalue()
        self.assertEqual(code, 0)
        self.assertIn("0 unallowlisted flagged, 2 allowlisted flagged", output)
        self.assertIn("result.{*}", output)
        self.assertNotIn("key_a", output)
        self.assertNotIn("do-not-print-this-value", output)
        self.assertNotIn("nested-val-hidden", output)

    def test_attributes_flat_redacts_nested_keys(self) -> None:
        state = {
            "version": 4,
            "resources": [
                {
                    "mode": "data",
                    "type": "external",
                    "name": "legacy",
                    "instances": [
                        {
                            "attributes_flat": {
                                "password": "val",
                                "result.secret_subkey": "val2",
                            }
                        }
                    ],
                }
            ],
        }
        annotated, unallowed, allowed, unmatched = MODULE.inspect_state(state, frozenset())
        self.assertEqual(annotated[0][0].key_paths, ("password", "result.{*}"))
        self.assertEqual(len(unallowed), 1)

    def test_malformed_states_fail_closed_with_exit_2(self) -> None:
        bad_states = [
            # Missing instances list (must NOT pass with exit 0!)
            {
                "version": 4,
                "resources": [{"mode": "data", "type": "external", "name": "example"}],
            },
            # Wrong version
            {"version": 3, "resources": []},
            # Bool version
            {"version": True, "resources": []},
            # Object-valued address carrying payload
            {
                "format_version": "1.0",
                "values": {
                    "root_module": {
                        "resources": [
                            {
                                "address": {"error": "PAYLOAD_MUST_NOT_LEAK"},
                                "mode": "data",
                                "type": "external",
                                "name": "x",
                            }
                        ]
                    }
                },
            },
            # Mismatched show-json address trying to spoof an allowlisted entry
            {
                "format_version": "1.0",
                "values": {
                    "root_module": {
                        "resources": [
                            {
                                "address": "data.onepassword_item.allowed",
                                "mode": "data",
                                "type": "onepassword_item",
                                "name": "actually_unallowed",
                            }
                        ]
                    }
                },
            },
            # Unsupported root object
            {"unexpected": "VALUE_SHOULD_NOT_APPEAR"},
        ]
        for bad in bad_states:
            proc = subprocess.run(
                [sys.executable, str(SCRIPT_PATH), "-"],
                input=json.dumps(bad),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 2, msg=f"Expected exit 2 for {bad}")
            self.assertNotIn("PAYLOAD_MUST_NOT_LEAK", proc.stderr)
            self.assertNotIn("VALUE_SHOULD_NOT_APPEAR", proc.stderr)

    def test_invalid_utf8_oversized_int_and_deep_json_exit_2(self) -> None:
        with tempfile.NamedTemporaryFile("wb", suffix=".json", delete=False) as tmp:
            tmp.write(b'{"a": "\xff\xfe"}')
            tmp_path = Path(tmp.name)
        try:
            proc = subprocess.run(
                [sys.executable, str(SCRIPT_PATH), str(tmp_path)],
                capture_output=True,
                text=True,
                check=False,
            )
        finally:
            tmp_path.unlink(missing_ok=True)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("failed to decode state input", proc.stderr)

        oversized = '{"version": 4, "resources": [], "big": ' + ("9" * 5000) + "}"
        proc = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "-"],
            input=oversized,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertNotIn("99999", proc.stderr)

        deep = "[" * 2000 + "]" * 2000
        proc = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "-"],
            input=deep,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 2)

    def test_invalid_json_never_echoes_payload(self) -> None:
        payload = '{"password": "SENSITIVE_BAD_JSON_VALUE_999'
        proc = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "-"],
            input=payload,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("invalid JSON input", proc.stderr)
        self.assertNotIn("SENSITIVE_BAD_JSON_VALUE_999", proc.stdout)
        self.assertNotIn("SENSITIVE_BAD_JSON_VALUE_999", proc.stderr)

    def test_missing_file_exits_2(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "/nonexistent/state-file-code160.json"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("failed to read state input", proc.stderr)

    def test_integer_index_key_preserved_in_display(self) -> None:
        state = {
            "version": 4,
            "resources": [
                {
                    "mode": "data",
                    "type": "onepassword_item",
                    "name": "indexed",
                    "instances": [
                        {
                            "index_key": 0,
                            "attributes": {"password": "val-zero"},
                        }
                    ],
                }
            ],
        }
        annotated, unallowed, allowed, unmatched = MODULE.inspect_state(
            state, frozenset({"data.onepassword_item.indexed[0]"})
        )
        self.assertEqual(len(annotated), 1)
        self.assertEqual(annotated[0][0].address, "data.onepassword_item.indexed[0]")
        self.assertEqual(annotated[0][0].display_address, "data.onepassword_item.indexed[0]")
        self.assertEqual(unallowed, [])
        self.assertEqual(allowed, ["data.onepassword_item.indexed[0]"])
        self.assertEqual(unmatched, 0)


if __name__ == "__main__":
    unittest.main()
