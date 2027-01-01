#!/usr/bin/env python3
"""Unit tests for .github/scripts/check_doc_references.py."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT_PATH = Path(__file__).with_name("check_doc_references.py")
SPEC = importlib.util.spec_from_file_location("check_doc_references", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)

REPO_SKILL = "---\nname: repo-skill\ndescription: x\n---\n\n"
IMPORTED_SKILL = "---\nname: imported\ndescription: x\nsource: community\n---\n\n"


def _write(root: Path, rel: str, content: str = "x\n") -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


class RepoFixture(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def commit_all(self) -> None:
        subprocess.run(["git", "-C", str(self.root), "add", "-A"], check=True)

    def errors(self) -> list[str]:
        self.commit_all()
        return MOD.check(self.root)


class RepoDocTests(RepoFixture):
    def test_existing_path_passes(self) -> None:
        _write(self.root, "terraform/hetzner/main.tf")
        _write(self.root, "CLAUDE.md", "See `terraform/hetzner/main.tf`.\n")
        self.assertEqual(self.errors(), [])

    def test_missing_path_fails_with_line(self) -> None:
        _write(self.root, "CLAUDE.md", "intro\nSee `terraform/netbird/main.tf`.\n")
        errors = self.errors()
        self.assertEqual(len(errors), 1)
        self.assertTrue(errors[0].startswith("CLAUDE.md:2:"))
        self.assertIn("terraform/netbird/main.tf", errors[0])

    def test_nested_claude_md_and_agents_are_checked(self) -> None:
        _write(self.root, "clusters/oc-ampere/CLAUDE.md", "`clusters/common/`\n")
        _write(self.root, ".claude/agents/a.md", "`docker/agents/terraform/Dockerfile`\n")
        _write(self.root, ".codex/agents/a.toml", 'x = "`scripts/gone.sh`"\n')
        self.assertEqual(len(self.errors()), 3)

    def test_placeholders_are_skipped(self) -> None:
        _write(
            self.root,
            "CLAUDE.md",
            "`clusters/{cluster}/apps` `terraform/<stack>/x` `ansible/*/host_vars` "
            "`$HOME/x` `clusters/.../apps`\n",
        )
        self.assertEqual(self.errors(), [])

    def test_command_span_checks_first_token_only(self) -> None:
        _write(self.root, "scripts/run.sh")
        _write(self.root, "CLAUDE.md", "`scripts/run.sh --flag value`\n")
        self.assertEqual(self.errors(), [])

    def test_line_suffix_and_punctuation_are_stripped(self) -> None:
        _write(self.root, "terraform/grafana/alerting.tf")
        _write(self.root, "CLAUDE.md", "`terraform/grafana/alerting.tf:138` `terraform/grafana/alerting.tf,`\n")
        self.assertEqual(self.errors(), [])

    def test_git_ignored_path_is_skipped(self) -> None:
        _write(self.root, ".gitignore", "*.auto.tfvars\n")
        _write(self.root, "CLAUDE.md", "`terraform/proxmox/runners/runners.auto.tfvars`\n")
        self.assertEqual(self.errors(), [])

    def test_non_repo_prefix_is_ignored(self) -> None:
        _write(self.root, "CLAUDE.md", "`kubectl get pods` `~/.ssh/config` `/etc/hosts`\n")
        self.assertEqual(self.errors(), [])

    def test_repo_authored_skill_checks_repo_paths(self) -> None:
        _write(self.root, ".claude/skills/own/SKILL.md", REPO_SKILL + "`terraform/modules/proxmox-vm/`\n")
        self.assertEqual(len(self.errors()), 1)


class ImportedSkillTests(RepoFixture):
    def test_missing_bundled_file_fails(self) -> None:
        _write(self.root, ".claude/skills/imp/SKILL.md", IMPORTED_SKILL + "See `references/guide.md`.\n")
        errors = self.errors()
        self.assertEqual(len(errors), 1)
        self.assertIn("references/guide.md", errors[0])

    def test_existing_bundled_file_and_dir_pass(self) -> None:
        _write(self.root, ".claude/skills/imp/references/guide.md")
        _write(self.root, ".claude/skills/imp/assets/vpc-module/main.tf")
        _write(
            self.root,
            ".claude/skills/imp/SKILL.md",
            IMPORTED_SKILL + "- `references/guide.md`\n- `assets/vpc-module/`\n",
        )
        self.assertEqual(self.errors(), [])

    def test_missing_bundled_dir_and_script_fail(self) -> None:
        _write(
            self.root,
            ".claude/skills/imp/SKILL.md",
            IMPORTED_SKILL + "- `assets/rds-module/`\n- **scripts/clean.sh**: cleanup\n",
        )
        self.assertEqual(len(self.errors()), 2)

    def test_imported_skill_repo_style_paths_are_not_checked(self) -> None:
        _write(
            self.root,
            ".claude/skills/imp/SKILL.md",
            IMPORTED_SKILL + "Create `.github/workflows/deploy.yml` and run `./scripts/deploy.sh`.\n",
        )
        self.assertEqual(self.errors(), [])


class CliTests(RepoFixture):
    def test_main_prints_annotation_and_exits_1(self) -> None:
        _write(self.root, "AGENTS.md", "`docs/missing.md`\n")
        self.commit_all()
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = MOD.main(["--root", str(self.root)])
        self.assertEqual(code, 1)
        self.assertIn("::error file=AGENTS.md,line=1::", out.getvalue())

    def test_main_exits_0_when_clean(self) -> None:
        _write(self.root, "AGENTS.md", "nothing to see\n")
        self.commit_all()
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(MOD.main(["--root", str(self.root)]), 0)


class FrontMatterTests(unittest.TestCase):
    def test_source_field_marks_imported(self) -> None:
        self.assertTrue(MOD.is_imported_skill(IMPORTED_SKILL))
        self.assertFalse(MOD.is_imported_skill(REPO_SKILL))
        self.assertFalse(MOD.is_imported_skill("no front matter\nsource: community\n"))


if __name__ == "__main__":
    unittest.main()
