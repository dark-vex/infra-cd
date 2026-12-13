#!/usr/bin/env python3
"""Tests for check-sops-recipients.py (CODE-139). Each case builds a throwaway git repository
in a temp directory; no key, no secret, no network. Run: python3 .github/scripts/test_check_sops_recipients.py
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "check-sops-recipients.py")


def key(n):
    """A syntactically valid, fake age public key (age1 + 58 chars)."""
    return "age1" + (str(n) * 58)[:58].replace("0", "q")


A, B, C, D = key(1), key(2), key(3), key(4)
ARMOR_LINES = ["-----BEGIN AGE ENCRYPTED FILE-----", "xx", "-----END AGE ENCRYPTED FILE-----"]
ENC = "ENC[AES256_GCM,data:abc=,iv:" + "A" * 43 + "=,tag:" + "A" * 22 + "==,type:str]"
BODY = f"data: {ENC}\n"


def sops_yaml(*recipients, body=BODY, mac=True, last=True, extra="", rec_key="recipient"):
    rec = ""
    for r in recipients:
        armor = "\n".join("            " + l for l in ARMOR_LINES)
        rec += f"        - {rec_key}: {r}\n          enc: |\n{armor}\n"
    out = body + "sops:\n    age:\n" + rec
    if last:
        out += '    lastmodified: "2026-01-01T00:00:00Z"\n'
    if mac:
        out += f"    mac: {ENC}\n"
    return out + extra + "    version: 3.9.0\n"


def sops_json(*recipients, mac=True, body=None, extra=None):
    doc = {"data": ENC} if body is None else dict(body)
    doc["sops"] = {"age": [{"recipient": r, "enc": "\n".join(ARMOR_LINES)} for r in recipients], "lastmodified": "2026"}
    if mac:
        doc["sops"]["mac"] = ENC
    doc["sops"].update(extra or {})
    return json.dumps(doc, indent="\t") + "\n"


def rules(*pairs, regex=None):
    out = "creation_rules:\n"
    for pattern, recips in pairs:
        out += f"  - path_regex: {pattern}\n    age: >-\n      " + ",\n      ".join(recips) + "\n"
        if regex:
            out += f"    encrypted_regex: {regex}\n"
    return out


R_ONE = rules((r"terraform/x/secrets\.sops\.yaml$", [A]))
F = "terraform/x/secrets.sops.yaml"
SECRET_BODY = f"apiVersion: v1\nkind: Secret\nstringData:\n    token: {ENC}\n"
R_REGEX = rules((r"terraform/x/secrets\.sops\.yaml$", [A]), regex="^(data|stringData)$")
REGEX_EXTRA = "    encrypted_regex: ^(data|stringData)$\n"


class Case(unittest.TestCase):
    def build(self, files, symlinks=None, retired="# none\n"):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = self.tmp.name
        subprocess.run(["git", "init", "-q", root], check=True)
        files = dict(files)
        if retired is not None:
            files[".sops-retired-recipients"] = retired
        for path, content in files.items():
            full = os.path.join(root, path)
            os.makedirs(os.path.dirname(full) or root, exist_ok=True)
            with open(full, "w") as fh:
                fh.write(content)
        for path, target in (symlinks or {}).items():
            full = os.path.join(root, path)
            os.makedirs(os.path.dirname(full) or root, exist_ok=True)
            os.symlink(target, full)
        subprocess.run(["git", "-C", root, "add", "-A", "-f"], check=True)
        return root

    def run_check(self, root, *args):
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        p = subprocess.run([sys.executable, SCRIPT, *args], cwd=root, capture_output=True, text=True, env=env)
        return p.returncode, p.stdout + p.stderr

    def ok(self, root, *args):
        rc, out = self.run_check(root, *args)
        self.assertEqual(rc, 0, out)
        return out

    def bad(self, root, *needles, rc_expected=1, args=()):
        rc, out = self.run_check(root, *args)
        self.assertEqual(rc, rc_expected, out)
        for n in needles:
            self.assertIn(n, out)
        for k in (A, B, C, D):
            self.assertNotIn(k, out, "a full key must never be printed")
        self.assertNotIn("Traceback", out)
        return out


class Recipients(Case):
    def test_clean(self):
        out = self.ok(self.build({".sops.yaml": R_ONE, F: sops_yaml(A)}))
        self.assertIn("1 file(s) match", out)

    def test_two_recipients_in_folded_rule(self):
        r = rules((r"a/.*\.sops\.yaml$", [A, B]))
        self.ok(self.build({".sops.yaml": r, "a/f.sops.yaml": sops_yaml(B, A)}))

    def test_file_has_extra_recipient(self):
        self.bad(self.build({".sops.yaml": R_ONE, F: sops_yaml(A, B)}), "recipients differ", "extra in file")

    def test_extra_recipient_under_a_quoted_key_is_still_seen(self):
        spoof = sops_yaml(A) + ""
        spoof = spoof.replace("    lastmodified", f'        - "recipient": {B}\n          enc: |\n            {ARMOR_LINES[0]}\n    lastmodified', 1)
        self.bad(self.build({".sops.yaml": R_ONE, F: spoof}), "recipients differ", "extra in file")

    def test_file_misses_a_recipient(self):
        r = rules((r"a/.*\.sops\.yaml$", [A, B]))
        self.bad(self.build({".sops.yaml": r, "a/f.sops.yaml": sops_yaml(A)}), "missing from file")

    def test_file_has_other_recipient(self):
        self.bad(self.build({".sops.yaml": R_ONE, F: sops_yaml(B)}), "recipients differ")

    def test_no_matching_rule(self):
        self.bad(self.build({".sops.yaml": R_ONE, "terraform/y/secrets.sops.yaml": sops_yaml(A)}),
                 "matches no creation rule")

    def test_first_match_wins(self):
        r = rules((r"a/special\.sops\.yaml$", [A, B]), (r"a/.*\.sops\.yaml$", [C]))
        self.ok(self.build({".sops.yaml": r, "a/special.sops.yaml": sops_yaml(A, B), "a/other.sops.yaml": sops_yaml(C)}))
        self.bad(self.build({".sops.yaml": r, "a/special.sops.yaml": sops_yaml(C)}), "recipients differ")

    def test_json_file(self):
        r = rules((r"a/.*\.sops\.json$", [A]))
        self.ok(self.build({".sops.yaml": r, "a/f.sops.json": sops_json(A)}))
        self.bad(self.build({".sops.yaml": r, "a/f.sops.json": sops_json(B)}), "recipients differ")

    def test_all_problems_are_listed_not_just_the_first(self):
        root = self.build({".sops.yaml": R_ONE, F: sops_yaml(B), "terraform/y/secrets.sops.yaml": "plain: 1\n"})
        out = self.bad(root, "2 problem(s)")
        self.assertIn("terraform/y/secrets.sops.yaml", out)

    def test_age_key_boundary(self):
        glued = sops_yaml(A).replace(f"recipient: {A}", f"recipient: x{A}")
        self.bad(self.build({".sops.yaml": R_ONE, F: glued}), "without a valid recipient")

    def test_the_same_recipient_listed_twice_is_rejected(self):
        # what a retried `sops rotate --add-age` produces: the set of recipients is right, the file is not
        doubled = sops_yaml(A, A)
        self.bad(self.build({".sops.yaml": R_ONE, F: doubled}), "more than once")
        r = rules((r"a/.*\.sops\.json$", [A]))
        self.bad(self.build({".sops.yaml": r, "a/f.sops.json": sops_json(A, A)}), "more than once")

    def test_duplicate_keys_are_rejected(self):
        dup = sops_yaml(A).replace("    age:\n", "    age:\n    age:\n", 1)
        self.bad(self.build({".sops.yaml": R_ONE, F: dup}), "duplicate key")

    def test_multi_document_file_is_rejected(self):
        self.bad(self.build({".sops.yaml": R_ONE, F: sops_yaml(A) + "---\nother: 1\n"}), "single document")


class Structure(Case):
    """The reviewers' spoofing cases: a file must be structurally a SOPS file."""

    def test_plaintext_under_sops_name(self):
        self.bad(self.build({".sops.yaml": R_ONE, F: "password: hunter2\n"}), "no top-level 'sops' mapping")

    def test_nested_sops_key_in_yaml_data_does_not_count(self):
        spoof = "app:\n  sops:\n    age:\n      - recipient: " + A + "\n    mac: x\n"
        self.bad(self.build({".sops.yaml": R_ONE, F: spoof}), "no top-level 'sops' mapping")

    def test_plaintext_with_a_spoofed_empty_sops_mapping(self):
        spoof = "password: hunter2\nsops: {}\nrecipient: " + A + "\nmac: x\n"
        self.bad(self.build({".sops.yaml": R_ONE, F: spoof}), "lists no age recipient")

    def test_plaintext_next_to_an_encrypted_value(self):
        spoof = sops_yaml(A, body=f"password: hunter2\ndata: {ENC}\n")
        self.bad(self.build({".sops.yaml": R_ONE, F: spoof}), "not in the SOPS ENC[...] format")

    def test_plaintext_block_scalar(self):
        spoof = sops_yaml(A, body=f"password: |\n    hunter2\ndata: {ENC}\n")
        self.bad(self.build({".sops.yaml": R_ONE, F: spoof}), "not in the SOPS ENC[...] format")

    def test_plaintext_value_on_the_next_line(self):
        spoof = sops_yaml(A, body=f"password:\n    hunter2\ndata: {ENC}\n")
        self.bad(self.build({".sops.yaml": R_ONE, F: spoof}), "not in the SOPS ENC[...] format")

    def test_fake_enc_prefix_is_not_enough(self):
        spoof = sops_yaml(A, body=f"password: ENC[hunter2]\ndata: {ENC}\n")
        self.bad(self.build({".sops.yaml": R_ONE, F: spoof}), "not in the SOPS ENC[...] format")

    def test_plain_number_and_bool_are_plaintext(self):
        spoof = sops_yaml(A, body=f"pin: 1234\ndata: {ENC}\n")
        self.bad(self.build({".sops.yaml": R_ONE, F: spoof}), "not in the SOPS ENC[...] format")

    def test_plaintext_only_body(self):
        self.bad(self.build({".sops.yaml": R_ONE, F: sops_yaml(A, body="password: hunter2\n")}),
                 "not in the SOPS ENC[...] format")

    def test_fake_mac(self):
        bad = sops_yaml(A).replace(ENC + "\n    version", "fake\n    version")
        self.bad(self.build({".sops.yaml": R_ONE, F: bad}), "no mac")

    def test_missing_mac_and_lastmodified(self):
        self.bad(self.build({".sops.yaml": R_ONE, F: sops_yaml(A, mac=False, last=False)}), "no mac", "no lastmodified")

    def test_recipient_without_an_encrypted_data_key(self):
        bad = sops_yaml(A).replace("-----BEGIN AGE ENCRYPTED FILE-----", "-----BEGIN NOTHING-----")
        self.bad(self.build({".sops.yaml": R_ONE, F: bad}), "no encrypted data key")

    def test_other_key_mechanism_in_file(self):
        bad = sops_yaml(A, extra="    pgp:\n        - fp: ABCDEF\n")
        self.bad(self.build({".sops.yaml": R_ONE, F: bad}), "mechanism other than age")

    def test_null_and_empty_other_mechanisms_are_fine(self):
        self.ok(self.build({".sops.yaml": R_ONE, F: sops_yaml(A, extra="    kms: null\n    pgp: []\n    azure_kv:\n")}))

    def test_empty_values_and_empty_body_are_fine(self):
        self.ok(self.build({".sops.yaml": R_ONE, F: sops_yaml(A, body="lxc: {}\nurl_path: ''\nnothing:\n")}))

    def test_comment_after_a_key_is_fine(self):
        self.ok(self.build({".sops.yaml": R_ONE, F: sops_yaml(A, body=f"sec: # note\n    a: {ENC}\n")}))

    def test_unencrypted_suffix_keys_are_refused(self):
        self.bad(self.build({".sops.yaml": R_ONE, F: sops_yaml(A, body=f"token_unencrypted: hunter2\nb: {ENC}\n")}),
                 "_unencrypted")

    def test_enc_value_must_look_like_sops_output(self):
        for bad in ("ENC[AES256_GCM,data:hunter2!,iv:x,tag:y,type:str]",
                    "ENC[AES256_GCM,data:abc=,iv:short,tag:" + "A" * 22 + "==,type:str]",
                    "ENC[AES256_GCM,data:abc=,iv:" + "A" * 43 + "=,tag:short,type:str]"):
            self.bad(self.build({".sops.yaml": R_ONE, F: sops_yaml(A, body=f"password: {bad}\ndata: {ENC}\n")}),
                     "not in the SOPS ENC[...] format")

    def test_mac_must_have_the_full_sops_shape(self):
        bad = sops_yaml(A).replace(f"mac: {ENC}", "mac: ENC[AES256_GCM,data:x]")
        self.bad(self.build({".sops.yaml": R_ONE, F: bad}), "no mac")

    def test_json_nested_sops_object_does_not_count(self):
        r = rules((r"a/.*\.sops\.json$", [A]))
        spoof = json.dumps({"data": "plain", "nested": {"sops": {"age": [{"recipient": A}], "mac": "x"}}})
        self.bad(self.build({".sops.yaml": r, "a/f.sops.json": spoof}), "no top-level 'sops' mapping")

    def test_json_plaintext_string_and_number(self):
        r = rules((r"a/.*\.sops\.json$", [A]))
        self.bad(self.build({".sops.yaml": r, "a/f.sops.json": sops_json(A, body={"a": ENC, "b": "plain"})}),
                 "not in the SOPS ENC[...] format")
        self.bad(self.build({".sops.yaml": r, "a/f.sops.json": sops_json(A, body={"a": ENC, "b": 1234})}),
                 "not in the SOPS ENC[...] format")

    def test_json_invalid_and_duplicate_keys(self):
        r = rules((r"a/.*\.sops\.json$", [A]))
        self.bad(self.build({".sops.yaml": r, "a/f.sops.json": "{not json"}), "not valid JSON")
        self.bad(self.build({".sops.yaml": r, "a/f.sops.json": '{"a": "1", "a": "2"}'}), "duplicate key")

    def test_sops_mapping_in_a_file_without_a_sops_name(self):
        self.bad(self.build({".sops.yaml": R_ONE, F: sops_yaml(A), "other/c.yaml": sops_yaml(B)}),
                 "name is not *.sops.yaml")

    def test_sops_mapping_with_a_quoted_key_or_comment_in_a_plain_name(self):
        quoted = sops_yaml(B).replace("sops:", '"sops": # note', 1)
        self.bad(self.build({".sops.yaml": R_ONE, F: sops_yaml(A), "other/c.yaml": quoted}), "name is not *.sops.yaml")

    def test_a_plain_yaml_with_the_word_sops_is_fine(self):
        self.ok(self.build({".sops.yaml": R_ONE, F: sops_yaml(A), "docs/x.yaml": "sops: documentation\n"}))

    def test_deleted_working_copy_is_a_clean_error(self):
        root = self.build({".sops.yaml": R_ONE, F: sops_yaml(A)})
        os.remove(os.path.join(root, F))
        self.bad(root, "cannot be read")


class EncryptionSelector(Case):
    def test_rule_regex_files_may_keep_other_keys_plain(self):
        self.ok(self.build({".sops.yaml": R_REGEX, F: sops_yaml(A, body=SECRET_BODY, extra=REGEX_EXTRA)}))

    def test_plaintext_in_a_selected_key_fails(self):
        body = "apiVersion: v1\nkind: Secret\nstringData:\n    token: hunter2\n"
        self.bad(self.build({".sops.yaml": R_REGEX, F: sops_yaml(A, body=body, extra=REGEX_EXTRA)}),
                 "not in the SOPS ENC[...] format")

    def test_file_cannot_claim_a_regex_the_rule_does_not_have(self):
        body = f"apiVersion: v1\npassword: hunter2\nstringData:\n    token: {ENC}\n"
        self.bad(self.build({".sops.yaml": R_ONE, F: sops_yaml(A, body=body, extra=REGEX_EXTRA)}),
                 "encrypted_regex differs")

    def test_file_without_the_regex_of_its_rule(self):
        self.bad(self.build({".sops.yaml": R_REGEX, F: sops_yaml(A, body=SECRET_BODY)}), "encrypted_regex differs")

    def test_selector_the_check_does_not_evaluate(self):
        self.bad(self.build({".sops.yaml": R_ONE, F: sops_yaml(A, extra="    unencrypted_regex: ^x$\n")}),
                 "does not evaluate")


class Rules(Case):
    def test_inline_comment_in_rule_is_ignored(self):
        r = f"creation_rules:\n  - path_regex: terraform/x/secrets\\.sops\\.yaml$  # was {B}\n    age: {A}  # old: {B}\n"
        self.ok(self.build({".sops.yaml": r, F: sops_yaml(A)}))
        self.bad(self.build({".sops.yaml": r, F: sops_yaml(A, B)}), "recipients differ")

    def test_whole_line_comment_with_key_is_ignored(self):
        r = f"# old key {B}\n" + R_ONE.replace("  - path_regex", f"  # was {B}\n  - path_regex")
        self.ok(self.build({".sops.yaml": r, F: sops_yaml(A)}))

    def test_top_level_keys_after_the_rules_do_not_bleed_in(self):
        r = R_ONE + f"stores:\n  yaml:\n    indent: 4\nkey_note: {B}\n"
        self.ok(self.build({".sops.yaml": r, F: sops_yaml(A)}))
        self.bad(self.build({".sops.yaml": r, F: sops_yaml(A, B)}), "recipients differ")

    def test_rule_with_age_first_is_understood(self):
        r = f"creation_rules:\n  - age: {A}\n    path_regex: terraform/x/secrets\\.sops\\.yaml$\n"
        self.ok(self.build({".sops.yaml": r, F: sops_yaml(A)}))

    def test_rule_without_path_regex_matches_everything(self):
        r = f"creation_rules:\n  - age: {A}\n"
        self.ok(self.build({".sops.yaml": r, F: sops_yaml(A)}))

    def test_unsupported_mechanisms_in_rule(self):
        for field in ("pgp: ABCDEF", "hc_vault_transit_uri: https://x", "kms: arn:x", "key_groups: []"):
            r = "creation_rules:\n  - path_regex: a/.*\\.sops\\.yaml$\n    " + field + "\n    age: " + A + "\n"
            self.bad(self.build({".sops.yaml": r, "a/f.sops.yaml": sops_yaml(A)}), "only age is supported")

    def test_unknown_rule_field_is_refused(self):
        r = f"creation_rules:\n  - path_regex: a/.*\\.sops\\.yaml$\n    age: {A}\n    encrypted_suffix: _secret\n"
        self.bad(self.build({".sops.yaml": r, "a/f.sops.yaml": sops_yaml(A)}), "does not evaluate")

    def test_rule_without_recipient(self):
        r = "creation_rules:\n  - path_regex: a/.*\\.sops\\.yaml$\n"
        self.bad(self.build({".sops.yaml": r, "a/f.sops.yaml": sops_yaml(A)}), "no valid age recipient")

    def test_regex_syntax_that_go_and_python_read_differently(self):
        for rx in (r"(?=a)a/.*\.sops\.yaml$", r"a/[[:alpha:]]+\.sops\.yaml$", r"a/\pL+\.sops\.yaml$"):
            r = "creation_rules:\n  - path_regex: '" + rx + "'\n    age: " + A + "\n"
            self.bad(self.build({".sops.yaml": r, "a/f.sops.yaml": sops_yaml(A)}), "simplify it")

    def test_rules_file_missing_is_a_tool_error(self):
        self.bad(self.build({"a/f.sops.yaml": sops_yaml(A)}), ".sops.yaml not found", rc_expected=2)

    def test_the_rules_file_itself_is_not_checked_as_a_sops_file(self):
        self.ok(self.build({".sops.yaml": R_ONE}))


class Retired(Case):
    def test_retired_recipient_in_file(self):
        r = rules((r"a/.*\.sops\.yaml$", [A, B]))
        self.bad(self.build({".sops.yaml": r, "a/f.sops.yaml": sops_yaml(A, B)}, retired=f"{B}  # old\n"),
                 "retired recipient")

    def test_retired_recipient_in_rule(self):
        self.bad(self.build({".sops.yaml": R_ONE, F: sops_yaml(A)}, retired=A + "\n"), "rule", "retired recipient")

    def test_retired_file_comments_and_blank_lines(self):
        self.ok(self.build({".sops.yaml": R_ONE, F: sops_yaml(A)}, retired="# nothing yet\n\n"))

    def test_retired_file_bad_line_is_a_tool_error(self):
        self.bad(self.build({".sops.yaml": R_ONE, F: sops_yaml(A)}, retired="".join(["AGE-SECRET", "-KEY-1ABC\n"])),
                 "not an age public key", rc_expected=2)

    def test_retired_file_must_exist(self):
        self.bad(self.build({".sops.yaml": R_ONE, F: sops_yaml(A)}, retired=None), "the file must exist")

    def _repo_with_base(self, base_retired, now_retired):
        root = self.build({".sops.yaml": R_ONE, F: sops_yaml(A)}, retired=base_retired)
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
        subprocess.run(["git", "-C", root, "-c", "commit.gpgsign=false", "commit", "-q", "-m", "base"], check=True, env=env)
        with open(os.path.join(root, ".sops-retired-recipients"), "w") as fh:
            fh.write(now_retired)
        return root

    def test_append_only_against_the_base(self):
        self.ok(self._repo_with_base(f"{B}\n", f"{B}\n{C}\n"), "--base-ref", "HEAD")

    def test_removing_a_retired_recipient_fails(self):
        self.bad(self._repo_with_base(f"{B}\n{C}\n", f"{B}\n"), "may only grow", args=("--base-ref", "HEAD"))

    def test_emptying_the_retired_list_fails(self):
        self.bad(self._repo_with_base(f"{B}\n", "# emptied\n"), "may only grow", args=("--base-ref", "HEAD"))

    def test_base_without_the_file_means_nothing_to_remove(self):
        self.ok(self._repo_with_base(None, f"{B}\n"), "--base-ref", "HEAD")

    def test_unusable_base_ref_is_a_tool_error_not_a_pass(self):
        root = self._repo_with_base(f"{B}\n", f"{B}\n")
        self.bad(root, "not a commit that is available", rc_expected=2, args=("--base-ref", "refs/does-not-exist"))
        self.bad(root, "not a commit that is available", rc_expected=2, args=("--base-ref", "0" * 40))


class Symlinks(Case):
    def test_symlink_is_skipped_not_clobbered(self):
        root = self.build({".sops.yaml": R_ONE, F: sops_yaml(A)}, symlinks={"terraform/x/alias.sops.yaml": "secrets.sops.yaml"})
        self.assertIn("1 symlink(s)", self.ok(root))

    def test_chain_of_symlinks_to_a_real_file(self):
        root = self.build({".sops.yaml": R_ONE, F: sops_yaml(A)},
                          symlinks={"terraform/x/b.sops.yaml": "secrets.sops.yaml", "terraform/x/a.sops.yaml": "b.sops.yaml"})
        self.assertIn("2 symlink(s)", self.ok(root))

    def test_symlink_cycle(self):
        self.bad(self.build({".sops.yaml": R_ONE},
                            symlinks={"a/one.sops.yaml": "two.sops.yaml", "a/two.sops.yaml": "one.sops.yaml"}),
                 "symlink cycle")

    def test_symlink_leaving_the_repo(self):
        self.bad(self.build({".sops.yaml": R_ONE}, symlinks={"terraform/x/alias.sops.yaml": "../../../outside.sops.yaml"}),
                 "leaves the repository")

    def test_symlink_to_missing_target(self):
        self.bad(self.build({".sops.yaml": R_ONE}, symlinks={"terraform/x/alias.sops.yaml": "nope.sops.yaml"}),
                 "not a tracked file")

    def test_symlink_to_non_sops_file(self):
        self.bad(self.build({".sops.yaml": R_ONE, "terraform/x/plain.txt": "x\n", "terraform/x/p.yaml": "x: 1\n"},
                            symlinks={"terraform/x/alias.sops.yaml": "p.yaml"}), "not a SOPS file")


class Round3(Case):
    """Reproductions from the third review round."""

    def test_selector_that_selects_nothing_fails(self):
        body = f"apiVersion: v1\nkind: Secret\nstringdata:\n    token: hunter2\n"
        self.bad(self.build({".sops.yaml": R_REGEX, F: sops_yaml(A, body=body, extra=REGEX_EXTRA)}),
                 "select anything")

    def test_empty_body_with_a_selector_is_fine(self):
        self.ok(self.build({".sops.yaml": R_REGEX, F: sops_yaml(A, body="lxc: {}\n", extra=REGEX_EXTRA)}))

    def test_yaml_one_point_one_booleans_are_ordinary_keys(self):
        body = f"on: {ENC}\nno: {ENC}\nyes: {ENC}\ntrue: {ENC}\n"
        self.ok(self.build({".sops.yaml": R_ONE, F: sops_yaml(A, body=body)}))

    def test_selector_on_a_key_named_on(self):
        r = rules((r"terraform/x/secrets\.sops\.yaml$", [A]), regex="^on$")
        extra = "    encrypted_regex: ^on$\n"
        self.ok(self.build({".sops.yaml": r, F: sops_yaml(A, body=f"on: {ENC}\nother: plain\n", extra=extra)}))
        self.bad(self.build({".sops.yaml": r, F: sops_yaml(A, body=f"on: hunter2\nz: {ENC}\n", extra=extra)}),
                 "not in the SOPS ENC[...] format")

    def test_quoted_twin_of_a_key_is_a_duplicate(self):
        body = f'data: {ENC}\n"data": {ENC}\n'
        self.bad(self.build({".sops.yaml": R_ONE, F: sops_yaml(A, body=body)}), "duplicate key")

    def test_plain_named_json_with_an_escaped_sops_key(self):
        doc = '{"data": "' + ENC + '", "\\u0073ops": {"age": [{"recipient": "' + B + '", "enc": "x"}], "mac": "' + ENC + '"}}'
        self.bad(self.build({".sops.yaml": R_ONE, F: sops_yaml(A), "other/c.json": doc}), "name is not")

    def test_plain_named_file_with_another_key_mechanism(self):
        doc = f"data: {ENC}\nsops:\n    pgp:\n        - fp: ABC\n    mac: {ENC}\n"
        self.bad(self.build({".sops.yaml": R_ONE, F: sops_yaml(A), "other/c.yaml": doc}), "name is not")

    def test_plain_named_file_with_a_duplicate_key(self):
        doc = sops_yaml(B).replace("    age:\n", "    age:\n    age:\n", 1)
        self.bad(self.build({".sops.yaml": R_ONE, F: sops_yaml(A), "other/c.yaml": doc}), "name is not")

    def test_plain_named_unparseable_file_with_enc_values_fails_closed(self):
        self.bad(self.build({".sops.yaml": R_ONE, F: sops_yaml(A), "other/c.yaml": f"a: [\n{ENC}\n"}), "cannot be parsed")

    def test_plain_yaml_without_enc_values_is_not_parsed_or_flagged(self):
        self.ok(self.build({".sops.yaml": R_ONE, F: sops_yaml(A), "other/c.yaml": "a: [\nbroken\n"}))

    def test_rule_regex_with_shorthand_classes_is_refused(self):
        for rx in (r"a/\w+\.sops\.yaml$", r"a/\d+\.sops\.yaml$", r"\bfoo", r"a/.*\Z"):
            r = "creation_rules:\n  - path_regex: '" + rx + "'\n    age: " + A + "\n"
            self.bad(self.build({".sops.yaml": r, "a/f.sops.yaml": sops_yaml(A)}), "simplify it")

    def test_rule_regex_with_plain_classes_is_fine(self):
        r = "creation_rules:\n  - path_regex: 'a/[^:]+[:/]?x\\.sops\\.yaml$'\n    age: " + A + "\n"
        self.ok(self.build({".sops.yaml": r, "a/f:x.sops.yaml": sops_yaml(A)}))


if __name__ == "__main__":
    unittest.main(verbosity=1)
