#!/usr/bin/env python3
"""Static policy checks for .github/workflows/terraform*.yml (CODE-159).

Verifies:
1. Every terraform*.yml workflow parses cleanly as YAML.
2. Every terraform*.yml workflow exposes workflow_dispatch.
3. Every job reachable on workflow_dispatch is gated by environment: terraform-prod.
4. No apply step or job can run on workflow_dispatch (must require
   github.event_name == 'push' && github.ref == 'refs/heads/main').
5. No PR comment step can run on workflow_dispatch.
6. Every hashicorp/setup-terraform step sets terraform_wrapper: false so
   -detailed-exitcode returns the real exit code 2.
7. Every plan-only workflow_dispatch step runs -detailed-exitcode, extracts
   names-only JSON via terraform show -json + jq, calls tf-error-hint.sh on
   failure/missing summary, removes plan artifacts, and never dumps raw logs.
8. Redacted/count-only workflows use names-only plan output + tf-error-hint.sh
   on both plan and apply failures, with no redacted/raw log dumps.
9. terraform-oci.yml proves all 4 OCI stacks via a single environment-gated
   workflow_dispatch job with an optional stack choice input defaulting to all.
"""

from __future__ import annotations

import pathlib
import re
import unittest

import yaml

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"

REDACTED_WORKFLOWS = (
    "terraform-auth0.yml",
    "terraform-authentik.yml",
    "terraform-aws.yml",
    "terraform-backblaze.yml",
    "terraform-hostbrr.yml",
    "terraform-portainer.yml",
)

EXPECTED_OCI_STACKS = ("all", "k8s-armchair", "teleport", "test-vpn", "ams-vpn")
EXPECTED_OCI_DIRS = (
    "terraform/oci/k8s-armchair/",
    "terraform/oci/teleport/",
    "terraform/oci/test_vpn/",
    "terraform/oci/ams_vpn/",
)


def _get_triggers(workflow: dict) -> dict:
    """Return the workflow trigger mapping (handling YAML 1.1 'on' -> True)."""
    if "on" in workflow:
        triggers = workflow["on"]
    elif True in workflow:
        triggers = workflow[True]
    else:
        return {}
    if isinstance(triggers, dict):
        return triggers
    if isinstance(triggers, list):
        return {item: None for item in triggers}
    if isinstance(triggers, str):
        return {triggers: None}
    return {}


def _norm_expr(expr: str | None) -> str:
    if not expr:
        return ""
    text = str(expr).strip()
    if text.startswith("${{") and text.endswith("}}"):
        text = text[3:-2].strip()
    return " ".join(text.split())


def _has_env_terraform_prod(job: dict) -> bool:
    env_cfg = job.get("environment")
    if isinstance(env_cfg, str):
        return env_cfg == "terraform-prod"
    if isinstance(env_cfg, dict):
        return env_cfg.get("name") == "terraform-prod"
    return False


def _has_top_level_or(expr: str) -> bool:
    """Return True if '||' appears at parenthesis depth 0 (outside quotes)."""
    depth = 0
    in_quote: str | None = None
    i = 0
    while i < len(expr):
        ch = expr[i]
        if in_quote:
            if ch == in_quote:
                in_quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            in_quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                return True
        elif depth == 0 and expr[i : i + 2] == "||":
            return True
        i += 1
    return depth != 0


def _job_excludes_dispatch(job: dict) -> bool:
    cond = _norm_expr(job.get("if"))
    if _has_top_level_or(cond):
        return False
    # Require top-level exclusion of workflow_dispatch without an unguarded ||.
    return bool(
        re.match(
            r"^github\.event_name\s*!=\s*['\"]workflow_dispatch['\"](\s*&&\s*.+)?$",
            cond,
        )
    )


def _job_is_dispatch_only(job: dict) -> bool:
    cond = _norm_expr(job.get("if"))
    return bool(
        re.match(
            r"^github\.event_name\s*==\s*['\"]workflow_dispatch['\"](\s*&&\s*[^|]+)?$",
            cond,
        )
    )


def _step_is_push_main_only(step: dict) -> bool:
    cond = _norm_expr(step.get("if"))
    push_clause = r"github\.event_name\s*==\s*['\"]push['\"]"
    main_clause = r"github\.ref\s*==\s*['\"]refs/heads/main['\"]"
    return bool(
        re.fullmatch(
            rf"(?:{push_clause}\s*&&\s*{main_clause}|{main_clause}\s*&&\s*{push_clause})",
            cond,
        )
    )


def _step_is_pr_only(step: dict) -> bool:
    cond = _norm_expr(step.get("if"))
    if "||" in cond:
        return False
    return bool(re.search(r"github\.event_name\s*==\s*['\"]pull_request['\"]", cond))


def _step_is_dispatch_only(step: dict) -> bool:
    cond = _norm_expr(step.get("if"))
    if "||" in cond:
        return False
    return bool(
        re.search(r"github\.event_name\s*==\s*['\"]workflow_dispatch['\"]", cond)
    )


def _active_shell_lines(script: str) -> str:
    return "\n".join(
        line for line in script.splitlines() if not line.lstrip().startswith("#")
    )


def _is_apply_step(step: dict) -> bool:
    name = str(step.get("name", "")).lower()
    run_text = _active_shell_lines(str(step.get("run", "")))
    if "apply" in name and "drift" not in name:
        return True
    return bool(re.search(r"\bterraform\s+apply\b", run_text))


def _is_pr_comment_step(step: dict) -> bool:
    uses = str(step.get("uses", ""))
    script = str(step.get("with", {}).get("script", ""))
    if "actions/github-script" not in uses:
        return False
    if "issues.updateComment" in script:
        return True
    return "issues.createComment" in script and (
        "context.issue.number" in script or "pull_request.number" in script
    )


def _has_raw_log_dump(script: str) -> bool:
    active = _active_shell_lines(script)
    patterns = (
        r"\bcat\s+[^\n]*\b(?:plan|apply|drift|init)(?:\.redacted)?\.log\b",
        r"\btee\s+[^\n]*\b(?:plan|apply|drift|init)(?:\.redacted)?\.log\b",
        r"\bsed\b[^\n]*\b(?:plan|apply|drift|init)\.log\b",
        r"\bcat\s+[^\n]*plan\.redacted\.log\b",
        r"\bplan\.redacted\.log\b",
    )
    return any(re.search(pat, active) for pat in patterns)


def validate_workflow_doc(filename: str, doc: dict) -> list[str]:
    """Return a list of policy violation messages for a single workflow."""
    errors: list[str] = []
    if not isinstance(doc, dict):
        return [f"{filename}: workflow root is not a YAML mapping"]

    triggers = _get_triggers(doc)
    if "workflow_dispatch" not in triggers:
        errors.append(f"{filename}: missing workflow_dispatch trigger")

    jobs = doc.get("jobs")
    if not isinstance(jobs, dict) or not jobs:
        return errors + [f"{filename}: missing jobs mapping"]

    dispatch_proof_steps: list[tuple[str, dict]] = []
    for job_id, job in jobs.items():
        if not isinstance(job, dict):
            errors.append(f"{filename}: job {job_id} is not a mapping")
            continue

        excludes_dispatch = _job_excludes_dispatch(job)
        dispatch_only_job = _job_is_dispatch_only(job)

        if not excludes_dispatch:
            if not _has_env_terraform_prod(job):
                errors.append(
                    f"{filename}: job {job_id} reachable on workflow_dispatch "
                    "must set environment: terraform-prod"
                )

        steps = job.get("steps") or []
        for step in steps:
            if not isinstance(step, dict):
                continue
            step_name = str(step.get("name", step.get("uses", "<unnamed>")))
            uses = str(step.get("uses", ""))
            run_text = str(step.get("run", ""))

            if uses.startswith("hashicorp/setup-terraform@"):
                wrapper = step.get("with", {}).get("terraform_wrapper")
                if wrapper is not False:
                    errors.append(
                        f"{filename}: job {job_id} step '{step_name}' must set "
                        "terraform_wrapper: false"
                    )

            if _is_apply_step(step):
                if not excludes_dispatch and not _step_is_push_main_only(step):
                    errors.append(
                        f"{filename}: job {job_id} apply step '{step_name}' "
                        "must guard github.event_name == 'push' && "
                        "github.ref == 'refs/heads/main'"
                    )

            if re.search(
                r"\$\{\{\s*secrets\.(?:OP_TOKEN|OP_ENDPOINT|SOPS_AGE_KEY|CLOUDFLARE_API_TOKEN)",
                _active_shell_lines(run_text),
            ) or re.search(
                r"\$\{\{\s*secrets(?:\.|\[['\"])PROXMOX_(?:[A-Z0-9_]+_)?SSH_PRIVATE_KEY",
                run_text,
            ):
                errors.append(
                    f"{filename}: job {job_id} step '{step_name}' must pass "
                    "runtime credentials via env, not inline in run:"
                )

            if _is_pr_comment_step(step):
                if not excludes_dispatch and not _step_is_pr_only(step):
                    errors.append(
                        f"{filename}: job {job_id} PR comment step '{step_name}' "
                        "must guard github.event_name == 'pull_request'"
                    )
                script = str(step.get("with", {}).get("script", ""))
                if re.search(
                    r"\$\{\{\s*steps\.(?:validate|plan)\.outputs\.", script
                ):
                    errors.append(
                        f"{filename}: job {job_id} PR comment step '{step_name}' "
                        "must pass step outputs via env instead of direct JS interpolation"
                    )

            if (dispatch_only_job or _step_is_dispatch_only(step)) and (
                "terraform plan" in _active_shell_lines(run_text)
            ):
                dispatch_proof_steps.append((job_id, step))

            if (
                filename == "terraform-grafana-drift.yml"
                and "terraform plan" in _active_shell_lines(run_text)
            ):
                dispatch_proof_steps.append((job_id, step))

            if filename in REDACTED_WORKFLOWS and _has_raw_log_dump(run_text):
                errors.append(
                    f"{filename}: job {job_id} step '{step_name}' must not dump "
                    "raw or sed-redacted plan/apply logs"
                )

    if not dispatch_proof_steps:
        errors.append(
            f"{filename}: missing plan-only workflow_dispatch step running "
            "terraform plan -detailed-exitcode"
        )

    for job_id, step in dispatch_proof_steps:
        step_name = str(step.get("name", "<unnamed>"))
        run_text = _active_shell_lines(str(step.get("run", "")))
        if "-detailed-exitcode" not in run_text:
            errors.append(
                f"{filename}: {job_id}/{step_name} must pass -detailed-exitcode"
            )
        if "terraform show -json" not in run_text or "jq " not in run_text:
            errors.append(
                f"{filename}: {job_id}/{step_name} must print names-only changes "
                "via terraform show -json | jq"
            )
        if "tf-error-hint.sh" not in run_text:
            errors.append(
                f"{filename}: {job_id}/{step_name} must call tf-error-hint.sh on "
                "failure or missing summary"
            )
        if "rm -f" not in run_text or "trap " not in run_text:
            errors.append(
                f"{filename}: {job_id}/{step_name} must remove plan/log files "
                "via trap rm -f"
            )
        if not re.search(r">\s*(?:plan|drift)\.log\s+2>&1", run_text):
            errors.append(
                f"{filename}: {job_id}/{step_name} must redirect plan output to "
                "plan.log/drift.log with 2>&1"
            )
        if not re.search(r"No changes\\\. Your infrastructure matches the configuration\\\.", run_text) or not re.search(
            r"plan_exit.*-eq 0", run_text
        ):
            errors.append(
                f"{filename}: {job_id}/{step_name} must verify the exact "
                "'No changes.' summary line on exit 0"
            )
        if _has_raw_log_dump(run_text):
            errors.append(
                f"{filename}: {job_id}/{step_name} must never dump raw plan.log"
            )

    if filename in REDACTED_WORKFLOWS:
        plan_steps = [
            step
            for job in jobs.values()
            for step in (job.get("steps") or [])
            if isinstance(step, dict)
            and step.get("id") == "plan"
            and "terraform plan" in _active_shell_lines(str(step.get("run", "")))
        ]
        if not plan_steps:
            errors.append(f"{filename}: missing id=plan step")
        for step in plan_steps:
            run_text = _active_shell_lines(str(step.get("run", "")))
            if not re.search(r">\s*plan\.log\s+2>&1", run_text):
                errors.append(
                    f"{filename}: main plan step must redirect output to plan.log 2>&1"
                )
            if "tf-error-hint.sh" not in run_text:
                errors.append(
                    f"{filename}: main plan step must call tf-error-hint.sh"
                )
            if "terraform show -json" not in run_text or "jq " not in run_text:
                errors.append(
                    f"{filename}: main plan step must produce names-only output "
                    "via terraform show -json | jq"
                )
            if "rm -f" not in run_text or "trap " not in run_text:
                errors.append(
                    f"{filename}: main plan step must clean up plan.tfplan/plan.log "
                    "via trap rm -f"
                )

        apply_steps = [
            step
            for job in jobs.values()
            for step in (job.get("steps") or [])
            if isinstance(step, dict) and _is_apply_step(step)
        ]
        for step in apply_steps:
            run_text = _active_shell_lines(str(step.get("run", "")))
            if "tf-error-hint.sh" not in run_text:
                errors.append(
                    f"{filename}: apply step must call tf-error-hint.sh on failure"
                )

        for trigger_name in ("push", "pull_request"):
            paths = (triggers.get(trigger_name) or {}).get("paths") or []
            if ".github/scripts/tf-error-hint.sh" not in paths:
                errors.append(
                    f"{filename}: on.{trigger_name}.paths should include "
                    ".github/scripts/tf-error-hint.sh"
                )

    if filename == "terraform-oci.yml":
        wd = triggers.get("workflow_dispatch") or {}
        stack_input = (wd.get("inputs") or {}).get("stack") or {}
        if stack_input.get("type") != "choice":
            errors.append("terraform-oci.yml: workflow_dispatch.inputs.stack must be choice")
        if stack_input.get("default") != "all":
            errors.append("terraform-oci.yml: workflow_dispatch.inputs.stack default must be 'all'")
        if tuple(stack_input.get("options") or ()) != EXPECTED_OCI_STACKS:
            errors.append(
                "terraform-oci.yml: workflow_dispatch.inputs.stack options must be "
                f"{list(EXPECTED_OCI_STACKS)}"
            )

        dispatch_jobs = [
            (jid, job) for jid, job in jobs.items() if not _job_excludes_dispatch(job)
        ]
        if len(dispatch_jobs) != 1:
            errors.append(
                "terraform-oci.yml: expected exactly 1 job reachable on "
                f"workflow_dispatch (one approval), found {[j for j, _ in dispatch_jobs]}"
            )
        else:
            dj_id, dj = dispatch_jobs[0]
            if dj.get("environment") != "terraform-prod":
                errors.append(
                    f"terraform-oci.yml: {dj_id} must set environment: terraform-prod"
                )
            covered_dirs = {
                str(s.get("working-directory", ""))
                for s in (dj.get("steps") or [])
                if isinstance(s, dict)
            }
            missing_dirs = [d for d in EXPECTED_OCI_DIRS if d not in covered_dirs]
            if missing_dirs:
                errors.append(
                    f"terraform-oci.yml: {dj_id} missing OCI stack dirs {missing_dirs}"
                )
            if any(_is_apply_step(s) for s in (dj.get("steps") or []) if isinstance(s, dict)):
                errors.append(f"terraform-oci.yml: {dj_id} must not contain any apply step")

    return errors


def _stack_required_env_keys(stack_dir: pathlib.Path) -> set[str]:
    """Return required 1Password env var names for a Terraform stack directory."""
    required: set[str] = set()
    if not stack_dir.is_dir():
        return required
    for tf_path in sorted(stack_dir.glob("*.tf")):
        content = _active_shell_lines(tf_path.read_text(encoding="utf-8"))
        if re.search(r'^\s*variable\s+"onepassword_token"\s*\{', content, re.MULTILINE):
            required.add("TF_VAR_onepassword_token")
        if re.search(r'^\s*variable\s+"onepassword_endpoint"\s*\{', content, re.MULTILINE):
            required.add("TF_VAR_onepassword_endpoint")
    for sh_path in sorted(stack_dir.glob("*.sh")):
        content = _active_shell_lines(sh_path.read_text(encoding="utf-8"))
        if re.search(r"\bOP_TOKEN\b", content):
            required.add("OP_TOKEN")
        if re.search(r"\bOP_ENDPOINT\b", content):
            required.add("OP_ENDPOINT")
    return required


def check_stack_op_env(
    filename: str, doc: dict, repo_root: pathlib.Path = REPO_ROOT
) -> list[str]:
    """Verify every terraform plan/apply step supplies required 1Password env vars."""
    errors: list[str] = []
    wf_env = doc.get("env") if isinstance(doc.get("env"), dict) else {}
    wf_wd = (
        (doc.get("defaults") or {}).get("run", {}).get("working-directory")
        if isinstance(doc.get("defaults"), dict)
        else None
    )
    jobs = doc.get("jobs") or {}
    for job_id, job in jobs.items():
        if not isinstance(job, dict):
            continue
        job_env = job.get("env") if isinstance(job.get("env"), dict) else {}
        job_wd = (
            (job.get("defaults") or {}).get("run", {}).get("working-directory")
            if isinstance(job.get("defaults"), dict)
            else None
        )
        for step in job.get("steps") or []:
            if not isinstance(step, dict):
                continue
            run_text = _active_shell_lines(str(step.get("run", "")))
            if not re.search(r"\bterraform\s+(?:plan|apply)\b", run_text):
                continue
            raw_wd = step.get("working-directory") or job_wd or wf_wd or ""
            if not raw_wd:
                continue
            stack_dir = repo_root / str(raw_wd)
            required_env_keys = _stack_required_env_keys(stack_dir)
            if not required_env_keys:
                continue
            step_env = step.get("env") if isinstance(step.get("env"), dict) else {}
            merged_env = {**wf_env, **job_env, **step_env}
            missing_env_keys = sorted(
                env_name for env_name in required_env_keys if env_name not in merged_env
            )
            if missing_env_keys:
                step_name = str(step.get("name", "<unnamed>"))
                errors.append(
                    f"{filename}: {job_id}/{step_name} ({raw_wd}) missing env vars: "
                    f"{', '.join(missing_env_keys)}"
                )
    return errors


class TestTerraformWorkflows(unittest.TestCase):
    def test_all_terraform_workflows_exist(self) -> None:
        paths = sorted(WORKFLOWS_DIR.glob("terraform*.yml"))
        self.assertGreaterEqual(len(paths), 15)

    def test_all_terraform_workflows_satisfy_policy(self) -> None:
        paths = sorted(WORKFLOWS_DIR.glob("terraform*.yml"))
        all_errors: list[str] = []
        for path in paths:
            with path.open("r", encoding="utf-8") as fh:
                doc = yaml.safe_load(fh)
            all_errors.extend(validate_workflow_doc(path.name, doc))
        self.assertEqual(all_errors, [], "\n".join(all_errors))

    def test_all_terraform_plan_apply_steps_supply_required_op_env(self) -> None:
        paths = sorted(WORKFLOWS_DIR.glob("terraform*.yml"))
        all_errors: list[str] = []
        for path in paths:
            with path.open("r", encoding="utf-8") as fh:
                doc = yaml.safe_load(fh)
            all_errors.extend(check_stack_op_env(path.name, doc))
        self.assertEqual(all_errors, [], "\n".join(all_errors))

    def test_check_stack_op_env_catches_missing_tfvar_and_external_env(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            stack_dir = root / "terraform" / "sample"
            stack_dir.mkdir(parents=True)
            (stack_dir / "vars.tf").write_text(
                'variable "onepassword_token" {}\nvariable "onepassword_endpoint" {}\n',
                encoding="utf-8",
            )
            (stack_dir / "helper.sh").write_text(
                'echo "$OP_ENDPOINT" "$OP_TOKEN"\n',
                encoding="utf-8",
            )
            bad_doc = {
                "jobs": {
                    "tf": {
                        "defaults": {"run": {"working-directory": "terraform/sample/"}},
                        "steps": [
                            {
                                "name": "Terraform Apply",
                                "run": "terraform apply -auto-approve",
                                "env": {"TF_VAR_onepassword_token": "x"},
                            }
                        ],
                    }
                }
            }
            errs = check_stack_op_env("terraform-sample.yml", bad_doc, repo_root=root)
            self.assertEqual(len(errs), 1)
            self.assertIn("OP_ENDPOINT", errs[0])
            self.assertIn("OP_TOKEN", errs[0])
            self.assertIn("TF_VAR_onepassword_endpoint", errs[0])

    def test_validator_catches_unsafe_workflow(self) -> None:
        bad_doc = {
            "on": {"push": {"branches": ["main"]}},
            "jobs": {
                "tf": {
                    "steps": [
                        {
                            "uses": "hashicorp/setup-terraform@dfe3c3f87815947d99a8997f908cb6525fc44e9e",
                            "with": {"terraform_version": "1.17.3"},
                        },
                        {
                            "name": "Terraform Apply",
                            "run": "terraform apply -auto-approve",
                        },
                        {
                            "name": "Comment",
                            "uses": "actions/github-script@3a2844b7e9c422d3c10d287c895573f7108da1b3",
                            "with": {"script": "github.rest.issues.createComment({issue_number: context.issue.number})"},
                        },
                    ]
                }
            },
        }
        errs = validate_workflow_doc("terraform-bad.yml", bad_doc)
        joined = "\n".join(errs)
        self.assertIn("missing workflow_dispatch trigger", joined)
        self.assertIn("environment: terraform-prod", joined)
        self.assertIn("terraform_wrapper: false", joined)
        self.assertIn("apply step", joined)
        self.assertIn("PR comment step", joined)
        self.assertIn("missing plan-only workflow_dispatch step", joined)

    def test_validator_catches_widened_apply_guard(self) -> None:
        bad_doc = {
            "on": {"workflow_dispatch": None},
            "jobs": {
                "tf": {
                    "environment": "terraform-prod",
                    "steps": [
                        {
                            "name": "Terraform Apply",
                            "if": "github.event_name == 'push' && github.ref == 'refs/heads/main' || github.event_name == 'workflow_dispatch'",
                            "run": "terraform apply -auto-approve",
                        }
                    ],
                }
            },
        }
        errs = validate_workflow_doc("terraform-bad.yml", bad_doc)
        self.assertTrue(any("apply step" in e for e in errs))

    def test_validator_catches_negated_apply_guard(self) -> None:
        bad_doc = {
            "on": {"workflow_dispatch": None},
            "jobs": {
                "tf": {
                    "environment": "terraform-prod",
                    "steps": [
                        {
                            "name": "Terraform Apply",
                            "if": "!(github.event_name == 'push' && github.ref == 'refs/heads/main')",
                            "run": "terraform apply -auto-approve",
                        }
                    ],
                }
            },
        }
        errs = validate_workflow_doc("terraform-bad.yml", bad_doc)
        self.assertTrue(any("apply step" in e for e in errs))

    def test_validator_catches_missing_log_redirect_and_js_interpolation(self) -> None:
        bad_doc = {
            "on": {"workflow_dispatch": None, "pull_request": None},
            "jobs": {
                "tf": {
                    "environment": "terraform-prod",
                    "steps": [
                        {
                            "name": "Terraform Plan (plan-only proof)",
                            "if": "github.event_name == 'workflow_dispatch'",
                            "run": (
                                "trap 'rm -f plan.tfplan plan.log' EXIT\n"
                                "terraform plan -detailed-exitcode -out=plan.tfplan\n"
                                "plan_exit=$?\n"
                                "if [ \"$plan_exit\" -eq 0 ] && grep -qxE 'No changes\\. Your infrastructure matches the configuration\\.' <<< \"$summary\"; then exit 0; fi\n"
                                "terraform show -json plan.tfplan | jq .\n"
                                "tf-error-hint.sh plan.log\n"
                            ),
                        },
                        {
                            "name": "Comment",
                            "if": "github.event_name == 'pull_request'",
                            "uses": "actions/github-script@3a2844b7e9c422d3c10d287c895573f7108da1b3",
                            "with": {
                                "script": "github.rest.issues.createComment({issue_number: context.issue.number, body: `${{ steps.validate.outputs.stdout }}`})"
                            },
                        },
                    ],
                }
            },
        }
        errs = validate_workflow_doc("terraform-bad.yml", bad_doc)
        joined = "\n".join(errs)
        self.assertIn("must redirect plan output", joined)
        self.assertIn("via env instead of direct JS interpolation", joined)

    def test_validator_catches_job_if_top_level_or_bypass(self) -> None:
        bad_doc = {
            "on": {"workflow_dispatch": None},
            "jobs": {
                "tf": {
                    "if": "github.event_name != 'workflow_dispatch' && (github.event_name != 'pull_request') || (github.event_name == 'workflow_dispatch')",
                    "steps": [
                        {
                            "name": "Terraform Apply",
                            "run": "terraform apply -auto-approve",
                        }
                    ],
                }
            },
        }
        errs = validate_workflow_doc("terraform-bad.yml", bad_doc)
        joined = "\n".join(errs)
        self.assertIn("environment: terraform-prod", joined)
        self.assertIn("apply step", joined)

    def test_validator_catches_inline_secret_in_run(self) -> None:
        bad_doc = {
            "on": {"workflow_dispatch": None},
            "jobs": {
                "tf": {
                    "environment": {"name": "terraform-prod"},
                    "steps": [
                        {
                            "name": "Terraform Plan (plan-only proof)",
                            "if": "github.event_name == 'workflow_dispatch'",
                            "run": (
                                "trap 'rm -f plan.tfplan plan.log' EXIT\n"
                                "terraform plan -detailed-exitcode -var onepassword_token=${{ secrets.OP_TOKEN }} -out=plan.tfplan > plan.log 2>&1\n"
                                "plan_exit=$?\n"
                                "if [ \"$plan_exit\" -eq 0 ] && grep -qxE 'No changes\\. Your infrastructure matches the configuration\\.' <<< \"$summary\"; then exit 0; fi\n"
                                "terraform show -json plan.tfplan | jq .\n"
                                "tf-error-hint.sh plan.log\n"
                            ),
                        }
                    ],
                }
            },
        }
        errs = validate_workflow_doc("terraform-bad.yml", bad_doc)
        joined = "\n".join(errs)
        self.assertIn("not inline in run:", joined)
        self.assertNotIn("environment: terraform-prod", joined)

    def test_proxmox_ssh_agent_policy(self) -> None:
        expected = (
            ("terraform-psp.yml", "PROXMOX_PSP_SSH_PRIVATE_KEY"),
            ("terraform-bio.yml", "PROXMOX_BIO_SSH_PRIVATE_KEY"),
        )
        for filename, secret_name in expected:
            with self.subTest(workflow=filename):
                path = WORKFLOWS_DIR / filename
                with path.open("r", encoding="utf-8") as fh:
                    doc = yaml.safe_load(fh)
                steps = doc["jobs"]["terraform-proxmox"]["steps"]

                agent_indices = [
                    idx
                    for idx, step in enumerate(steps)
                    if isinstance(step, dict)
                    and "ssh-agent" in str(step.get("name", "")).lower()
                ]
                self.assertEqual(len(agent_indices), 1)
                agent_idx = agent_indices[0]
                agent_step = steps[agent_idx]

                # Must sit immediately before Terraform Apply and run only on push to main.
                self.assertEqual(steps[agent_idx + 1].get("name"), "Terraform Apply")
                self.assertTrue(
                    _step_is_push_main_only(agent_step),
                    f"{filename}: ssh-agent step must run only on push to main",
                )

                # Secret must flow through env: and never be interpolated inside run:
                # (including inside shell comments or bracket syntax).
                step_env = agent_step.get("env") or {}
                self.assertEqual(
                    _norm_expr(step_env.get("PROXMOX_SSH_PRIVATE_KEY")),
                    f"secrets.{secret_name}",
                )
                for step in steps:
                    if not isinstance(step, dict):
                        continue
                    run_raw = str(step.get("run", ""))
                    self.assertNotRegex(
                        run_raw,
                        r"\$\{\{\s*secrets(?:\.|\[['\"])[A-Z0-9_]*SSH_PRIVATE_KEY",
                    )

                # Must gracefully skip when empty, strip secret from ssh-agent/ssh-add env,
                # restrict socket perms, bound identity lifetime, validate positive PID,
                # export to GITHUB_ENV with a job-owned sentinel, and load via ssh-add stdin.
                agent_run = _active_shell_lines(str(agent_step.get("run", "")))
                self.assertIn("PROXMOX_SSH_PRIVATE_KEY", agent_run)
                self.assertIn("exit 0", agent_run)
                self.assertIn("umask 077", agent_run)
                self.assertIn("env -u PROXMOX_SSH_PRIVATE_KEY ssh-agent -a", agent_run)
                self.assertIn("-t 3600", agent_run)
                self.assertIn("$RUNNER_TEMP/proxmox-ssh-agent.sock", agent_run)
                self.assertIn("^[1-9][0-9]*$", agent_run)
                self.assertIn("SSH_AGENT_PID", agent_run)
                self.assertIn("PROXMOX_SSH_AGENT_STARTED=1", agent_run)
                self.assertIn("$GITHUB_ENV", agent_run)
                self.assertIn("ssh-add -t 3600 -", agent_run)
                self.assertNotRegex(agent_run, r">\s*[^\n]*(?:id_rsa|id_ed25519|\.pem)\b")

                # Must have an if: always() cleanup step after apply that only kills
                # a positive SSH_AGENT_PID started by this job and removes socket + pub key.
                cleanup_steps = [
                    step
                    for step in steps[agent_idx + 1 :]
                    if isinstance(step, dict)
                    and "cleanup ssh" in str(step.get("name", "")).lower()
                ]
                self.assertEqual(len(cleanup_steps), 1)
                cleanup = cleanup_steps[0]
                self.assertEqual(_norm_expr(cleanup.get("if")), "always()")
                cleanup_run = _active_shell_lines(str(cleanup.get("run", "")))
                self.assertIn("PROXMOX_SSH_AGENT_STARTED", cleanup_run)
                self.assertIn("SSH_AGENT_PID", cleanup_run)
                self.assertIn("^[1-9][0-9]*$", cleanup_run)
                self.assertIn("kill", cleanup_run)
                self.assertIn("$RUNNER_TEMP/proxmox-ssh-agent.sock", cleanup_run)
                self.assertIn("~/.ssh/id_rsa.pub", cleanup_run)

    def test_proxmox_ssh_agent_scripts_execute(self) -> None:
        import os
        import shutil
        import signal
        import subprocess
        import tempfile

        if not shutil.which("bash") or not shutil.which("ssh-agent") or not shutil.which("ssh-keygen"):
            self.skipTest("bash, ssh-agent, or ssh-keygen unavailable")

        def parse_github_env(path: pathlib.Path) -> dict[str, str]:
            out: dict[str, str] = {}
            if not path.exists():
                return out
            for line in path.read_text(encoding="utf-8").splitlines():
                if "=" in line:
                    k, v = line.split("=", 1)
                    out[k] = v
            return out

        def pid_alive(pid: int) -> bool:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return False
            return True

        for filename in ("terraform-psp.yml", "terraform-bio.yml"):
            with self.subTest(workflow=filename):
                doc = yaml.safe_load((WORKFLOWS_DIR / filename).read_text(encoding="utf-8"))
                steps = doc["jobs"]["terraform-proxmox"]["steps"]
                setup_run = next(
                    s["run"]
                    for s in steps
                    if isinstance(s, dict) and s.get("name") == "Start Proxmox ssh-agent (apply only)"
                )
                cleanup_run = next(
                    s["run"]
                    for s in steps
                    if isinstance(s, dict) and s.get("name") == "Cleanup SSH agent and public key"
                )

                with tempfile.TemporaryDirectory() as tmp:
                    tmp_path = pathlib.Path(tmp)
                    runner_temp = tmp_path / "runner"
                    runner_temp.mkdir()
                    fake_home = tmp_path / "home"
                    fake_home.mkdir()
                    gh_env = tmp_path / "github_env"
                    gh_env.write_text("", encoding="utf-8")

                    base_env = {
                        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                        "HOME": str(fake_home),
                        "RUNNER_TEMP": str(runner_temp),
                        "GITHUB_ENV": str(gh_env),
                    }

                    # 1. Empty secret skips cleanly and cleanup does NOT kill unrelated SSH_AGENT_PID.
                    sleeper = subprocess.Popen(["sleep", "30"])
                    try:
                        skip_res = subprocess.run(
                            ["bash", "-c", setup_run],
                            env={**base_env, "PROXMOX_SSH_PRIVATE_KEY": ""},
                            text=True,
                            capture_output=True,
                        )
                        self.assertEqual(skip_res.returncode, 0, skip_res.stderr)
                        self.assertIn("skipping ssh-agent", skip_res.stdout)
                        self.assertEqual(parse_github_env(gh_env), {})
                        self.assertFalse((runner_temp / "proxmox-ssh-agent.sock").exists())

                        clean_res = subprocess.run(
                            ["bash", "-c", cleanup_run],
                            env={**base_env, "SSH_AGENT_PID": str(sleeper.pid)},
                            text=True,
                            capture_output=True,
                        )
                        self.assertEqual(clean_res.returncode, 0, clean_res.stderr)
                        self.assertTrue(pid_alive(sleeper.pid), "cleanup killed unrelated SSH_AGENT_PID")
                    finally:
                        sleeper.terminate()
                        sleeper.wait(timeout=5)

                    # 2. Invalid key fails non-zero and leaves no running agent or socket.
                    bad_env_file = tmp_path / "github_env_bad"
                    bad_env_file.write_text("", encoding="utf-8")
                    bad_res = subprocess.run(
                        ["bash", "-c", setup_run],
                        env={
                            **base_env,
                            "GITHUB_ENV": str(bad_env_file),
                            "PROXMOX_SSH_PRIVATE_KEY": "not-a-valid-key",
                        },
                        text=True,
                        capture_output=True,
                    )
                    self.assertNotEqual(bad_res.returncode, 0)
                    bad_exported = parse_github_env(bad_env_file)
                    if "SSH_AGENT_PID" in bad_exported:
                        bad_pid = int(bad_exported["SSH_AGENT_PID"])
                        if pid_alive(bad_pid):
                            os.kill(bad_pid, signal.SIGTERM)
                            self.fail(f"agent PID {bad_pid} left alive after ssh-add failure")
                    self.assertFalse((runner_temp / "proxmox-ssh-agent.sock").exists())

                    # 3. Valid ed25519 key starts agent, loads key, and cleanup tears it down.
                    key_path = tmp_path / "test_ed25519"
                    subprocess.run(
                        ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key_path)],
                        check=True,
                    )
                    private_key = key_path.read_text(encoding="utf-8")
                    good_env_file = tmp_path / "github_env_good"
                    good_env_file.write_text("", encoding="utf-8")
                    good_res = subprocess.run(
                        ["bash", "-c", setup_run],
                        env={
                            **base_env,
                            "GITHUB_ENV": str(good_env_file),
                            "PROXMOX_SSH_PRIVATE_KEY": private_key,
                        },
                        text=True,
                        capture_output=True,
                    )
                    self.assertEqual(good_res.returncode, 0, good_res.stderr)
                    exported = parse_github_env(good_env_file)
                    sock = runner_temp / "proxmox-ssh-agent.sock"
                    self.assertEqual(exported.get("SSH_AUTH_SOCK"), str(sock))
                    self.assertEqual(exported.get("PROXMOX_SSH_AGENT_STARTED"), "1")
                    pid = int(exported["SSH_AGENT_PID"])
                    self.assertGreater(pid, 0)
                    self.assertTrue(sock.exists())
                    try:
                        ls_res = subprocess.run(
                            ["ssh-add", "-l"],
                            env={"PATH": base_env["PATH"], "SSH_AUTH_SOCK": str(sock)},
                            text=True,
                            capture_output=True,
                        )
                        self.assertEqual(ls_res.returncode, 0, ls_res.stderr)
                        self.assertIn("ED25519", ls_res.stdout)
                    finally:
                        clean_good = subprocess.run(
                            ["bash", "-c", cleanup_run],
                            env={**base_env, **exported},
                            text=True,
                            capture_output=True,
                        )
                        self.assertEqual(clean_good.returncode, 0, clean_good.stderr)
                    self.assertFalse(sock.exists())
                    # Give the killed agent a moment to exit on busy systems.
                    for _ in range(20):
                        if not pid_alive(pid):
                            break
                        import time
                        time.sleep(0.05)
                    self.assertFalse(pid_alive(pid), f"agent PID {pid} still alive after cleanup")

    def test_validator_catches_inline_proxmox_ssh_key_in_run(self) -> None:
        cases = (
            "printf '%s\\n' '${{ secrets.PROXMOX_PSP_SSH_PRIVATE_KEY }}' | ssh-add -",
            "printf '%s\\n' '${{ secrets['PROXMOX_BIO_SSH_PRIVATE_KEY'] }}' | ssh-add -",
            "# ${{ secrets.PROXMOX_PSP_SSH_PRIVATE_KEY }}",
        )
        for run_snippet in cases:
            with self.subTest(run_snippet=run_snippet):
                bad_doc = {
                    "on": {"workflow_dispatch": None},
                    "jobs": {
                        "tf": {
                            "environment": "terraform-prod",
                            "steps": [
                                {
                                    "name": "Start Proxmox ssh-agent (apply only)",
                                    "if": "github.event_name == 'push' && github.ref == 'refs/heads/main'",
                                    "run": run_snippet,
                                }
                            ],
                        }
                    },
                }
                errs = validate_workflow_doc("terraform-bad.yml", bad_doc)
                self.assertTrue(any("not inline in run:" in e for e in errs))


if __name__ == "__main__":
    unittest.main()
