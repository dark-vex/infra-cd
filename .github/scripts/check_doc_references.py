#!/usr/bin/env python3
"""Fail when agent-facing docs reference repository paths that do not exist.

Claude Code and Codex follow CLAUDE.md, AGENTS.md, agent definitions and
skills literally, so a path that was moved or deleted sends them to a file
that is not there. This check finds those references:

* Repo-authored docs (every tracked CLAUDE.md and AGENTS.md, .claude/agents,
  .codex/agents, and skills whose SKILL.md front matter has no ``source:``
  field): every backticked path that starts with a top-level repository
  directory must exist.
* Imported skills (``source: community`` / ``source: personal``): only links
  to the skill's own bundled files and directories (``resources/``,
  ``references/``, ``assets/``, ``scripts/``) are checked, relative to the
  skill directory. A ``./scripts/...`` path is a command, not a link, and is
  not checked. Their other
  paths are generic examples, not claims about this repository.

A path is skipped when it contains a template placeholder (``{x}``, ``<x>``,
``*``, ``$VAR``, ``...``) or when git ignores it (local-only files such as
``*.auto.tfvars``).

Usage: check_doc_references.py [--root DIR]
Exit 0 when every reference resolves, 1 otherwise. Stdlib only.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

REPO_PREFIXES = (
    ".claude/",
    ".codex/",
    ".github/",
    ".renovate/",
    "ansible/",
    "clusters/",
    "docker/",
    "docs/",
    "scripts/",
    "terraform/",
    "tests/",
)
SKILL_OWN_PREFIXES = ("resources/", "references/", "assets/", "scripts/")
PLACEHOLDER = re.compile(r"[{}<>*$|()\[\]]|\.\.\.|…")
BACKTICK_SPAN = re.compile(r"`([^`\n]+)`")
SKILL_OWN_LINK = re.compile(r"(?<![\w./-])((?:resources|references|assets|scripts)/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*/?)")
SUBMODULES = ("ansible/ansible-os-updates/",)


def git_ls_files(root: Path, *patterns: str) -> list[str]:
    out = subprocess.run(
        ["git", "-C", str(root), "ls-files", "--", *patterns],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return [line for line in out.splitlines() if line]


def git_ignored(root: Path, path: str) -> bool:
    result = subprocess.run(
        ["git", "-C", str(root), "check-ignore", "-q", "--no-index", "--", path],
        capture_output=True,
    )
    return result.returncode == 0


def is_imported_skill(text: str) -> bool:
    """True when the SKILL.md front matter declares a ``source:`` field."""
    if not text.startswith("---"):
        return False
    end = text.find("\n---", 3)
    if end == -1:
        return False
    return re.search(r"^source:\s*\S", text[3:end], re.MULTILINE) is not None


def clean_repo_path(span: str) -> str | None:
    """Return the path a backticked span names, or None if it names none."""
    token = span.strip().split()[0] if span.strip() else ""
    if not token.startswith(REPO_PREFIXES):
        return None
    if PLACEHOLDER.search(token):
        return None
    token = token.rstrip(".,;:")
    # `path/to/file.tf:42` style line references.
    token = re.sub(r":\d+(-\d+)?$", "", token)
    if token.startswith(SUBMODULES):
        return None
    return token or None


def repo_doc_refs(text: str) -> list[tuple[int, str]]:
    refs = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        for span in BACKTICK_SPAN.findall(line):
            path = clean_repo_path(span)
            if path:
                refs.append((lineno, path))
    return refs


def skill_own_refs(text: str) -> list[tuple[int, str]]:
    refs = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        for path in SKILL_OWN_LINK.findall(line):
            if not PLACEHOLDER.search(path):
                refs.append((lineno, path.rstrip(".,;:")))
    return refs


def collect_docs(root: Path) -> tuple[list[str], list[str]]:
    """Return (repo-authored docs, imported SKILL.md files)."""
    repo_docs = git_ls_files(root, "CLAUDE.md", "**/CLAUDE.md", "AGENTS.md", "**/AGENTS.md")
    repo_docs += git_ls_files(root, ".claude/agents/*.md", ".codex/agents/*.toml")
    imported = []
    for skill in git_ls_files(root, ".claude/skills/*/SKILL.md"):
        text = (root / skill).read_text(encoding="utf-8", errors="replace")
        (imported if is_imported_skill(text) else repo_docs).append(skill)
    return sorted(set(repo_docs)), sorted(imported)


def check(root: Path) -> list[str]:
    errors = []
    repo_docs, imported = collect_docs(root)
    for doc in repo_docs:
        text = (root / doc).read_text(encoding="utf-8", errors="replace")
        for lineno, path in repo_doc_refs(text):
            if not (root / path).exists() and not git_ignored(root, path):
                errors.append(f"{doc}:{lineno}: references '{path}', which does not exist")
    for skill in imported:
        skill_dir = Path(skill).parent
        text = (root / skill).read_text(encoding="utf-8", errors="replace")
        for lineno, path in skill_own_refs(text):
            if not (root / skill_dir / path).exists():
                errors.append(f"{skill}:{lineno}: links '{path}', which is not in {skill_dir}/")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", default=".", help="repository root (default: .)")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    errors = check(root)
    for err in errors:
        file_part, line_part, message = err.split(":", 2)
        print(f"::error file={file_part},line={line_part}::{message.strip()}")
    if errors:
        print(f"{len(errors)} stale reference(s). Update or remove them.", file=sys.stderr)
        return 1
    print("No stale path references found.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
