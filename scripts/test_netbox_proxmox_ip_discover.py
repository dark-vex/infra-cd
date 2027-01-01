#!/usr/bin/env python3
"""Unit tests for scripts/netbox-proxmox-ip-discover.py (CODE-126)."""

import contextlib
import importlib.util
import io
import json
import os
import pathlib
import re
import subprocess
import tempfile
import unittest
from unittest import mock
import urllib.error


SCRIPT_PATH = pathlib.Path(__file__).with_name("netbox-proxmox-ip-discover.py")
WORKFLOW_PATH = SCRIPT_PATH.parent.parent / ".github" / "workflows" / "netbox-ip-drift.yml"


def _load_module():
    spec = importlib.util.spec_from_file_location("netbox_proxmox_ip_discover", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


mod = _load_module()


class _FakeHTTPResponse:
    def __init__(self, payload: bytes):
        self._payload = payload

    def read(self) -> bytes:
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class TestSopsSetAndValidation(unittest.TestCase):
    def test_validate_sops_key_valid(self):
        self.assertEqual(mod.validate_sops_key("vms.sensor_debian12"), ["vms", "sensor_debian12"])
        self.assertEqual(mod.validate_sops_key("devices.rabbit-01_psp"), ["devices", "rabbit-01_psp"])

    def test_validate_sops_key_rejects_invalid(self):
        for bad in [
            "",
            ".vms.foo",
            "vms.foo.",
            "vms..foo",
            'vms["foo"]',
            "vms.foo bar",
            'vms.foo"bar',
            "vms.foo\nbar",
            "vms/foo",
        ]:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    mod.validate_sops_key(bad)

    def test_sops_set_json_encodes_value_and_key(self):
        raw_val = '10.0.0.1/24"$(evil)'
        with mock.patch.object(mod.subprocess, "run") as run_mock:
            ok = mod.sops_set("secrets.sops.yaml", "vms.test_vm", raw_val, dry_run=False)
        self.assertTrue(ok)
        run_mock.assert_called_once()
        cmd = run_mock.call_args.args[0]
        self.assertEqual(cmd[0:2], ["sops", "--set"])
        self.assertEqual(cmd[2], '["vms"]["test_vm"] ' + json.dumps(raw_val))
        self.assertEqual(cmd[3], "secrets.sops.yaml")

    def test_sops_set_rejects_invalid_key_before_subprocess(self):
        with mock.patch.object(mod.subprocess, "run") as run_mock:
            with self.assertRaises(ValueError):
                mod.sops_set("secrets.sops.yaml", 'vms.bad"key', "10.0.0.1/24", dry_run=False)
        run_mock.assert_not_called()

    def test_sops_set_dry_run_does_not_execute(self):
        buf = io.StringIO()
        with mock.patch.object(mod.subprocess, "run") as run_mock, contextlib.redirect_stdout(buf):
            ok = mod.sops_set("secrets.sops.yaml", "vms.test_vm", "192.0.2.10/24", dry_run=True)
        self.assertTrue(ok)
        run_mock.assert_not_called()
        self.assertIn("[dry-run]", buf.getvalue())

    def test_sops_set_returns_false_on_error(self):
        err = subprocess.CalledProcessError(1, ["sops"], stderr="boom")
        with mock.patch.object(mod.subprocess, "run", side_effect=err):
            ok = mod.sops_set("secrets.sops.yaml", "vms.test_vm", "192.0.2.10/24", dry_run=False)
        self.assertFalse(ok)


class TestOnePasswordParsing(unittest.TestCase):
    @staticmethod
    def _valid_item(
        *,
        url="https://pve.example.invalid:8006/",
        token="netbox-drift@pve!drift=super-secret-value",
        use_top_level_hostname=False,
    ):
        item = {
            "sections": [
                {"id": "sec-other", "label": "Other"},
                {"id": "sec-tf", "label": "Terraform"},
                {"id": "sec-drift", "label": "Drift"},
            ],
            "fields": [
                {
                    "id": "f-other",
                    "label": "api_token",
                    "value": "wrong@pam!other=ignore",
                    "section": {"id": "sec-other"},
                },
                {
                    "id": "f-tf",
                    "label": "api_token",
                    "value": "root@pam!ignore=wrong",
                    "section": {"id": "sec-tf"},
                },
                {
                    "id": "f-tok",
                    "label": "api_token",
                    "value": token,
                    "section": {"id": "sec-drift"},
                },
            ],
        }
        if use_top_level_hostname:
            item["fields"].append({"id": "hostname", "label": "hostname", "value": url})
        else:
            item["urls"] = [{"primary": True, "href": url}]
        return item

    def test_parses_primary_url_and_drift_api_token_ignoring_terraform(self):
        host, tid, secret = mod.parse_1password_proxmox_item(self._valid_item())
        self.assertEqual(host, "https://pve.example.invalid:8006")
        self.assertEqual(tid, "netbox-drift@pve!drift")
        self.assertEqual(secret, "super-secret-value")

    def test_parses_top_level_hostname_fallback(self):
        item = self._valid_item(
            url="https://fallback.example.invalid:8006",
            token="user@pve!tok=abc=def",
            use_top_level_hostname=True,
        )
        host, tid, secret = mod.parse_1password_proxmox_item(item)
        self.assertEqual(host, "https://fallback.example.invalid:8006")
        self.assertEqual(tid, "user@pve!tok")
        self.assertEqual(secret, "abc=def")

    def test_parses_minimal_section_label_payload(self):
        item = {
            "urls": [{"primary": True, "href": "https://pve.example.invalid:8006"}],
            "fields": [
                {
                    "label": "api_token",
                    "value": "netbox-drift@pve!tok=val",
                    "section": {"id": "s1", "label": "Drift"},
                }
            ],
        }
        host, tid, secret = mod.parse_1password_proxmox_item(item)
        self.assertEqual(
            (host, tid, secret),
            ("https://pve.example.invalid:8006", "netbox-drift@pve!tok", "val"),
        )

    def test_fails_closed_on_missing_drift_section_even_with_terraform_token(self):
        item = {
            "urls": [{"primary": True, "href": "https://pve.example.invalid:8006"}],
            "sections": [{"id": "sec-tf", "label": "Terraform"}],
            "fields": [
                {"label": "api_token", "value": "root@pam!tok=val"},
                {
                    "id": "f-tf",
                    "label": "api_token",
                    "value": "root@pam!ignore=wrong",
                    "section": {"id": "sec-tf"},
                },
            ],
        }
        with self.assertRaises(ValueError) as ctx:
            mod.parse_1password_proxmox_item(item)
        self.assertNotIn("root@pam", str(ctx.exception))
        self.assertNotIn("pve.example.invalid", str(ctx.exception))

    def test_fails_closed_on_blank_api_token(self):
        item = self._valid_item(token="   ")
        with self.assertRaises(ValueError):
            mod.parse_1password_proxmox_item(item)

    def test_fails_closed_on_duplicate_api_token(self):
        item = self._valid_item()
        item["fields"].append(
            {"id": "f-dup", "label": "api_token", "value": "dup@pam!t=x", "section": {"id": "sec-drift"}}
        )
        with self.assertRaises(ValueError) as ctx:
            mod.parse_1password_proxmox_item(item)
        self.assertNotIn("dup@pam", str(ctx.exception))

    def test_fails_closed_on_duplicate_drift_section(self):
        item = self._valid_item()
        item["sections"].append({"id": "sec-drift-2", "label": "Drift"})
        with self.assertRaises(ValueError):
            mod.parse_1password_proxmox_item(item)

    def test_fails_closed_on_duplicate_section_id_and_conflicting_inline_label(self):
        item = self._valid_item()
        item["sections"].append({"id": "sec-drift", "label": "Other"})
        with self.assertRaises(ValueError):
            mod.parse_1password_proxmox_item(item)

        item2 = self._valid_item()
        item2["fields"][2]["section"] = {"id": "sec-drift", "label": "Wrong"}
        with self.assertRaises(ValueError):
            mod.parse_1password_proxmox_item(item2)

    def test_fails_closed_on_duplicate_blank_hostname_entries(self):
        item = self._valid_item(use_top_level_hostname=True)
        item["fields"].append({"id": "hostname-dup", "label": "hostname", "value": "   "})
        with self.assertRaises(ValueError):
            mod.parse_1password_proxmox_item(item)

        item2 = self._valid_item()
        item2["urls"].append({"primary": True, "href": ""})
        with self.assertRaises(ValueError):
            mod.parse_1password_proxmox_item(item2)

    def test_fails_closed_on_malformed_token_and_hostname_without_leaking(self):
        with self.assertRaises(ValueError):
            mod.parse_1password_proxmox_item(self._valid_item(token="no-equals-sign"))
        with self.assertRaises(ValueError):
            mod.parse_1password_proxmox_item(self._valid_item(url="pve.example.invalid:8006"))
        with self.assertRaises(ValueError) as ctx:
            mod.parse_1password_proxmox_item(self._valid_item(url="https://[secret-bad-host:8006"))
        self.assertNotIn("secret-bad-host", str(ctx.exception))

    def test_fetch_1password_proxmox_creds_uses_bearer_auth_and_sanitizes_errors(self):
        payload = json.dumps(self._valid_item()).encode()
        seen = {}

        def fake_urlopen(req, context=None, timeout=None):
            seen["url"] = req.full_url
            seen["auth"] = req.get_header("Authorization")
            return _FakeHTTPResponse(payload)

        with (
            mock.patch.object(mod.ssl, "create_default_context", return_value=object()),
            mock.patch.object(mod.urllib.request, "urlopen", side_effect=fake_urlopen),
        ):
            host, tid, secret = mod.fetch_1password_proxmox_creds(
                "https://connect.example.invalid/",
                "op-secret-token",
                "rabbit-01-psp",
            )
        self.assertEqual(
            seen["url"],
            f"https://connect.example.invalid/v1/vaults/{mod.OP_VAULT_ID}/items/{mod.OP_PROXMOX_ITEMS['rabbit-01-psp']}",
        )
        self.assertEqual(seen["auth"], "Bearer op-secret-token")
        self.assertEqual((host, tid, secret), ("https://pve.example.invalid:8006", "netbox-drift@pve!drift", "super-secret-value"))

        http_err = urllib.error.HTTPError(
            "https://connect.example.invalid/secret",
            403,
            "Forbidden",
            hdrs=None,
            fp=io.BytesIO(b"secret response body"),
        )
        def raise_http_err(*args, **kwargs):
            raise http_err

        try:
            with (
                mock.patch.object(mod.ssl, "create_default_context", return_value=object()),
                mock.patch.object(mod.urllib.request, "urlopen", side_effect=raise_http_err),
            ):
                with self.assertRaises(RuntimeError) as ctx:
                    mod.fetch_1password_proxmox_creds(
                        "https://connect.example.invalid",
                        "op-secret-token",
                        "rabbit-01-psp",
                    )
        finally:
            http_err.close()
        msg = str(ctx.exception)
        self.assertIn("403", msg)
        self.assertNotIn("connect.example.invalid", msg)
        self.assertNotIn("op-secret-token", msg)
        self.assertNotIn("secret response body", msg)
        self.assertNotIn("rabbit-01-psp", msg)


class TestStrictProxmoxGet(unittest.TestCase):
    def test_timeout_raises_api_error_without_leaking_host(self):
        err = urllib.error.URLError("timed out connecting to secret-pve.internal.invalid:8006")
        with (
            mock.patch.object(mod, "create_ssl_context", return_value=object()),
            mock.patch.object(mod.urllib.request, "urlopen", side_effect=err),
        ):
            with self.assertRaises(mod.ProxmoxAPIError) as ctx:
                mod.proxmox_get(
                    "https://secret-pve.internal.invalid:8006",
                    "id",
                    "secret",
                    "nodes/rabbit-01-psp/qemu/601/agent/network-get-interfaces",
                    strict=True,
                )
        msg = str(ctx.exception)
        self.assertIn("URLError", msg)
        self.assertNotIn("secret-pve.internal.invalid", msg)
        self.assertNotIn("rabbit-01-psp", msg)

    def test_generic_http_500_raises_while_guest_stopped_returns_none(self):
        generic_500 = urllib.error.HTTPError(
            "https://secret-pve.internal.invalid:8006/api2/json/nodes/rabbit-01-psp/qemu/601/agent/network-get-interfaces",
            500,
            "Internal Server Error",
            hdrs=None,
            fp=io.BytesIO(b'{"data":null,"message":"internal database error"}'),
        )
        def raise_generic_500(*args, **kwargs):
            raise generic_500

        try:
            with (
                mock.patch.object(mod, "create_ssl_context", return_value=object()),
                mock.patch.object(mod.urllib.request, "urlopen", side_effect=raise_generic_500),
            ):
                with self.assertRaises(mod.ProxmoxAPIError) as ctx:
                    mod.proxmox_get(
                        "https://secret-pve.internal.invalid:8006",
                        "id",
                        "secret",
                        "nodes/rabbit-01-psp/qemu/601/agent/network-get-interfaces",
                        strict=True,
                    )
        finally:
            generic_500.close()
        self.assertIn("HTTP 500", str(ctx.exception))
        self.assertNotIn("database error", str(ctx.exception))
        self.assertNotIn("rabbit-01-psp", str(ctx.exception))

        stopped_500 = urllib.error.HTTPError(
            "https://secret-pve.internal.invalid:8006/api2/json/nodes/rabbit-01-psp/qemu/601/agent/network-get-interfaces",
            500,
            "Internal Server Error",
            hdrs=None,
            fp=io.BytesIO(b'{"data":null,"message":"VM 601 is not running"}'),
        )

        def raise_stopped_500(*args, **kwargs):
            raise stopped_500

        try:
            with (
                mock.patch.object(mod, "create_ssl_context", return_value=object()),
                mock.patch.object(mod.urllib.request, "urlopen", side_effect=raise_stopped_500),
            ):
                res = mod.proxmox_get(
                    "https://secret-pve.internal.invalid:8006",
                    "id",
                    "secret",
                    "nodes/rabbit-01-psp/qemu/601/agent/network-get-interfaces",
                    strict=True,
                )
        finally:
            stopped_500.close()
        self.assertIsNone(res)

    def test_malformed_qemu_and_lxc_payloads_raise_api_error_in_strict_mode(self):
        with mock.patch.object(mod, "proxmox_get", return_value={}):
            with self.assertRaises(mod.ProxmoxAPIError):
                mod.discover_qemu_ip("h", "i", "s", "rabbit-01-psp", 601, "eth", strict=True)
            with self.assertRaises(mod.ProxmoxAPIError):
                mod.discover_lxc_ip("h", "i", "s", "rabbit-01-psp", 809, "eth", strict=True)


class TestCheckMode(unittest.TestCase):
    SAMPLE_HOST = "https://secret-pve.internal.invalid:8006"
    SAMPLE_TOKEN_ID = "root@pam!driftcheck"
    SAMPLE_TOKEN_SECRET = "TOP_SECRET_PROXMOX_TOKEN_12345"

    def _run_cli_check(
        self,
        *,
        argv,
        sops_payload,
        live_map,
        sops_error=None,
        proxmox_error=None,
    ):
        stdout = io.StringIO()
        stderr = io.StringIO()

        def fake_discover_qemu(host, tid, sec, node, vmid, pref, strict=False):
            if proxmox_error is not None:
                raise proxmox_error
            return live_map.get(("qemu", node, vmid))

        def fake_discover_lxc(host, tid, sec, node, vmid, pref, strict=False):
            if proxmox_error is not None:
                raise proxmox_error
            return live_map.get(("lxc", node, vmid))

        def fake_sops_run(cmd, check=True, capture_output=True, text=True):
            if sops_error is not None:
                raise sops_error
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(sops_payload), stderr="")

        env = {
            "PROXMOX_HOST": self.SAMPLE_HOST,
            "PROXMOX_TOKEN_ID": self.SAMPLE_TOKEN_ID,
            "PROXMOX_TOKEN_SECRET": self.SAMPLE_TOKEN_SECRET,
            "PROXMOX_HOST_BIO": self.SAMPLE_HOST,
            "PROXMOX_TOKEN_ID_BIO": self.SAMPLE_TOKEN_ID,
            "PROXMOX_TOKEN_SECRET_BIO": self.SAMPLE_TOKEN_SECRET,
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            summary_path = os.path.join(tmpdir, "summary.txt")
            full_argv = ["prog", "--check", "--summary-file", summary_path] + argv
            with (
                mock.patch.dict(os.environ, env, clear=True),
                mock.patch.object(mod.sys, "argv", full_argv),
                mock.patch.object(mod.subprocess, "run", side_effect=fake_sops_run),
                mock.patch.object(mod, "discover_qemu_ip", side_effect=fake_discover_qemu),
                mock.patch.object(mod, "discover_lxc_ip", side_effect=fake_discover_lxc),
                contextlib.redirect_stdout(stdout),
                contextlib.redirect_stderr(stderr),
            ):
                rc = mod.main()
            summary = pathlib.Path(summary_path).read_text(encoding="utf-8") if os.path.exists(summary_path) else ""
        return rc, stdout.getvalue(), stderr.getvalue(), summary

    def _assert_no_leaks(self, text: str, *secrets: str):
        scrubbed = text
        for s in (
            self.SAMPLE_HOST,
            "secret-pve.internal.invalid",
            self.SAMPLE_TOKEN_ID,
            self.SAMPLE_TOKEN_SECRET,
            "rabbit-01-psp",
            "hpelvisor",
            "gozzi-pve",
            *secrets,
        ):
            self.assertNotIn(s, scrubbed)

    def test_check_clean_exit_0(self):
        sops_payload = {
            "vms": {
                "rtmp1_vm": "198.51.100.10/24",
                "docker_vm": "198.51.100.20/24",
            }
        }
        live_map = {
            ("qemu", "rabbit-01-psp", 601): "198.51.100.10/24",
            ("qemu", "rabbit-01-psp", 103): "198.51.100.20/24",
        }
        rc, out, err, summary = self._run_cli_check(argv=[], sops_payload=sops_payload, live_map=live_map)
        self.assertEqual(rc, 0)
        self.assertEqual(err, "")
        self.assertIn("vms.rtmp1_vm: match", out)
        self.assertIn("vms.docker_vm: match", out)
        self.assertIn("vms.debian_desktop: unreachable", out)
        self._assert_no_leaks(out + summary, "198.51.100.10", "198.51.100.20")
        self.assertNotIn("drift:", summary)
        self.assertNotIn("missing:", summary)

    def test_check_drift_exit_2_no_leaks(self):
        sops_payload = {"vms": {"rtmp1_vm": "198.51.100.10/24"}}
        live_map = {("qemu", "rabbit-01-psp", 601): "198.51.100.99/24"}
        rc, out, err, summary = self._run_cli_check(argv=[], sops_payload=sops_payload, live_map=live_map)
        self.assertEqual(rc, 2)
        self.assertEqual(err, "")
        self.assertIn("vms.rtmp1_vm: drift", out)
        self.assertIn("drift: vms.rtmp1_vm", summary)
        self._assert_no_leaks(out + summary, "198.51.100.10", "198.51.100.99", "/24")

    def test_check_missing_exit_2_no_leaks(self):
        sops_payload = {"vms": {}}
        live_map = {("qemu", "hpelvisor", 703): "203.0.113.42/24"}
        rc, out, err, summary = self._run_cli_check(
            argv=["--bio"], sops_payload=sops_payload, live_map=live_map
        )
        self.assertEqual(rc, 2)
        self.assertEqual(err, "")
        self.assertIn("vms.sensor_debian12: missing", out)
        self.assertIn("missing: vms.sensor_debian12", summary)
        self._assert_no_leaks(out + summary, "203.0.113.42", "/24")

    def test_check_unreachable_only_exit_0(self):
        rc, out, err, summary = self._run_cli_check(argv=["--bio"], sops_payload={"vms": {}}, live_map={})
        self.assertEqual(rc, 0)
        self.assertEqual(err, "")
        self.assertIn("0 drift, 0 missing", out)
        self.assertNotIn("drift:", summary)
        self.assertNotIn("missing:", summary)
        self.assertIn("unreachable: vms.sensor_debian12", summary)
        self._assert_no_leaks(out + summary)

    def test_check_decrypt_error_exit_1_no_leaks(self):
        err_obj = subprocess.CalledProcessError(
            1,
            ["sops", "-d"],
            stderr="secret stderr leak 198.51.100.55/24",
        )
        rc, out, err, summary = self._run_cli_check(
            argv=[], sops_payload={}, live_map={}, sops_error=err_obj
        )
        self.assertEqual(rc, 1)
        self.assertEqual(summary, "")
        self.assertIn("failed to decrypt", err)
        self._assert_no_leaks(out + err + summary, "198.51.100.55", "secret stderr leak")

    def test_check_proxmox_api_error_exit_1(self):
        rc, out, err, summary = self._run_cli_check(
            argv=[],
            sops_payload={"vms": {}},
            live_map={},
            proxmox_error=mod.ProxmoxAPIError("Proxmox API returned HTTP 401"),
        )
        self.assertEqual(rc, 1)
        self.assertIn("HTTP 401", err)
        self._assert_no_leaks(out + err + summary)

    def test_check_refuses_summary_file_aliasing_sops_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            sops_file = os.path.join(tmpdir, "secrets.sops.yaml")
            symlink = os.path.join(tmpdir, "alias.txt")
            pathlib.Path(sops_file).write_text("ORIGINAL", encoding="utf-8")
            os.symlink(sops_file, symlink)

            for alias in (sops_file, symlink):
                stderr = io.StringIO()
                with (
                    mock.patch.object(
                        mod.sys,
                        "argv",
                        ["prog", "--check", "--sops-file", sops_file, "--summary-file", alias],
                    ),
                    contextlib.redirect_stderr(stderr),
                ):
                    rc = mod.main()
                self.assertEqual(rc, 1)
                self.assertEqual(pathlib.Path(sops_file).read_text(encoding="utf-8"), "ORIGINAL")

    def test_check_config_error_missing_env_exit_1(self):
        stderr = io.StringIO()
        with (
            mock.patch.dict(os.environ, {}, clear=True),
            mock.patch.object(mod.sys, "argv", ["prog", "--check"]),
            contextlib.redirect_stderr(stderr),
        ):
            rc = mod.main()
        self.assertEqual(rc, 1)
        self.assertIn("PROXMOX_HOST", stderr.getvalue())


class TestStaticGuestExclusionsAndWorkflowAllowlist(unittest.TestCase):
    def test_static_guests_absent_from_dhcp_lists(self):
        all_keys = {k for _, _, k, _, _ in (mod.DHCP_GUESTS_RABBIT + mod.DHCP_GUESTS_BIO)}
        excluded_static = {
            "vms.mail2_bioadventures",
            "vms.prod_k3s_master",
            "vms.prod_k3s_worker1",
            "vms.3cx",
            "vms.3cx_bioadventures",
            "vms.k3s_vm",
            "vms.satisfactory_lxc",
            "vms.satisfactory_shared_lxc",
            "vms.okd_singlenode",
            "vms.pve_backup",
            "vms.gen8_runner",
            "vms.web1_vm",
            "vms.rtmp1_lxc",
            "vms.mon_lug_lxc",
            "vms.dolibarr_test",
            "vms.kubenuc_m2",
            "vms.gitlab",
            "vms.mon_bgy_lxc",
            "vms.netbird_bgy_lan",
            "vms.netbird_bgy_dmz",
            "vms.sophosxg_vm",
            "vms.pelican_game",
            "vms.amp_game",
        }
        overlap = all_keys & excluded_static
        self.assertEqual(overlap, set(), f"Static guests must not appear in DHCP lists: {sorted(overlap)}")

    def test_workflow_allowlist_matches_dhcp_guests_and_hides_node_names(self):
        wf = WORKFLOW_PATH.read_text(encoding="utf-8")
        psp_keys = {k for _, _, k, _, _ in mod.DHCP_GUESTS_RABBIT}
        bio_keys = {k for _, _, k, _, _ in mod.DHCP_GUESTS_BIO}

        for node in ("rabbit-01-psp", "gozzi-pve", "hpelvisor"):
            self.assertNotIn(node, wf, f"Workflow must not expose node name {node}")

        grep_matches = re.findall(r"grep -E '\^\(drift\|missing\|unreachable\): \(([^)]+)\)\$'", wf)
        self.assertEqual(len(grep_matches), 2)
        wf_psp = {k.replace(r"\.", ".") for k in grep_matches[0].split("|")}
        wf_bio = {k.replace(r"\.", ".") for k in grep_matches[1].split("|")}
        self.assertEqual(wf_psp, psp_keys)
        self.assertEqual(wf_bio, bio_keys)

        all_expected = psp_keys | bio_keys
        js_match = re.search(r"const allowedKeys = new Set\(\[([^\]]+)\]\)", wf)
        self.assertIsNotNone(js_match)
        js_keys = set(re.findall(r"'([^']+)'", js_match.group(1)))
        self.assertEqual(js_keys, all_expected)


if __name__ == "__main__":
    unittest.main()
