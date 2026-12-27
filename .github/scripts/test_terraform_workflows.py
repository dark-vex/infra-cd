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


if __name__ == "__main__":
    unittest.main()
