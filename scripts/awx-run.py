#!/usr/bin/env python3
"""Launch and follow AWX job and workflow templates via the REST API (CODE-170, CODE-171).

Direct `launch <template>-apply` is restricted to AWX administrators and
break-glass recovery once CODE-171 bootstrap runs; operators launch
`<template>-workflow` (project sync -> check -> approval gate -> apply) via
`launch-workflow`.

Environment variables (never passed as CLI flags so secrets/URLs stay out of
argv and shell history):
  AWX_URL            Required. Base URL of the AWX controller (https://...).
  AWX_TOKEN          Required. OAuth2 Personal Access Token (Bearer auth).
  AWX_ORG            Optional. Organization name to disambiguate templates.
  AWX_CA_BUNDLE      Optional. Path to CA bundle file (TLS always verified).
  AWX_POLL_INTERVAL  Optional. Poll interval in seconds (default: 3.0).
  AWX_TIMEOUT        Optional. Max wait time in seconds (default: 1800).
  AWX_USER_AGENT     Optional. Override HTTP User-Agent header (default:
                     infra-cd-awx-run/1.0).

Exit codes:
  0  Success (or launched job/workflow finished with status 'successful').
  1  Launched/followed job/workflow ended with 'failed', 'error', or 'canceled'.
  2  Configuration, validation, guard refusal, timeout, or API error.
  3  Workflow paused at a pending approval node (use approve-workflow, then
     follow-workflow to watch the apply stage).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

TERMINAL_STATUSES = {"successful", "failed", "error", "canceled"}
ALLOWED_JOB_TYPES = {"check", "run"}
LOCALHOST_HOSTS = {"127.0.0.1", "localhost", "::1"}
SAFE_LIMIT_RE = re.compile(r"^[A-Za-z0-9_.-]+(,[A-Za-z0-9_.-]+)*$")
LIMIT_SENTINEL = "__limit_required__"
DEFAULT_POLL_INTERVAL = 3.0
DEFAULT_TIMEOUT = 1800
DEFAULT_USER_AGENT = "infra-cd-awx-run/1.0"
PAGE_SIZE = 200


class AwxError(Exception):
    """Sanitized error suitable for stderr (never carries URL or token)."""


class _SameOriginRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse redirects that change scheme or netloc (protects Bearer token)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        orig = urllib.parse.urlsplit(req.full_url)
        dest = urllib.parse.urlsplit(urllib.parse.urljoin(req.full_url, newurl))
        if (orig.scheme, orig.netloc) != (dest.scheme, dest.netloc):
            raise AwxError(
                f"Refused cross-origin redirect (HTTP {code}) to avoid leaking credentials."
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _build_ssl_context(ca_bundle: str | None) -> ssl.SSLContext:
    if ca_bundle:
        if not os.path.isfile(ca_bundle):
            raise AwxError(f"AWX_CA_BUNDLE does not exist or is not a file: {ca_bundle}")
        return ssl.create_default_context(cafile=ca_bundle)
    return ssl.create_default_context()


def _parse_base_url(raw_url: str, allow_http_localhost: bool) -> str:
    url = raw_url.strip().rstrip("/")
    if not url:
        raise AwxError("AWX_URL environment variable is required.")
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme == "https":
        if not parsed.hostname:
            raise AwxError("AWX_URL must include a hostname.")
        return url
    if parsed.scheme == "http":
        if allow_http_localhost and parsed.hostname in LOCALHOST_HOSTS:
            return url
        raise AwxError(
            "AWX_URL must use https:// (plain http is refused to protect AWX_TOKEN)."
        )
    raise AwxError("AWX_URL must use the https:// scheme.")


def _sanitize_text(text: str, base_url: str, token: str) -> str:
    out = text
    if token:
        out = out.replace(token, "[REDACTED]")
    if base_url:
        out = out.replace(base_url, "[AWX_URL]")
        parsed = urllib.parse.urlsplit(base_url)
        if parsed.netloc:
            out = out.replace(parsed.netloc, "[AWX_HOST]")
    return out


def _parse_yaml_scalar(raw: str) -> Any:
    val = raw.strip()
    if val == "":
        return ""
    if val in ("true", "True", "TRUE"):
        return True
    if val in ("false", "False", "FALSE"):
        return False
    if val in ("null", "Null", "NULL", "~"):
        return None
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
        inner = val[1:-1]
        if val[0] == '"':
            return json.loads(val)
        return inner.replace("''", "'")
    if re.fullmatch(r"-?[0-9]+", val):
        return int(val)
    if re.fullmatch(r"-?[0-9]+\.[0-9]+", val):
        return float(val)
    if any(ch in val for ch in ("[", "{", "]", "}", "\t")):
        raise ValueError("complex YAML value")
    return val


def _parse_extra_vars(raw: Any, label: str) -> dict[str, Any]:
    """Fail-closed parser for AWX extra_vars (dict, JSON, or flat YAML mapping)."""
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return dict(raw)
    if not isinstance(raw, str):
        raise AwxError(f"Cannot safely parse {label} extra_vars (unexpected type {type(raw).__name__}).")
    text = raw.strip()
    if text in ("", "---", "{}"):
        return {}
    try:
        parsed_json = json.loads(text)
    except ValueError:
        parsed_json = None
    else:
        if not isinstance(parsed_json, dict):
            raise AwxError(f"{label} extra_vars JSON must be an object.")
        return parsed_json

    try:
        import yaml  # type: ignore[import-untyped]
    except ImportError:
        yaml = None

    if yaml is not None:
        try:
            parsed_yaml = yaml.safe_load(text)
        except Exception as exc:
            raise AwxError(
                f"Failed to parse {label} extra_vars YAML ({type(exc).__name__}); "
                "refusing to bypass check parity."
            ) from None
        if parsed_yaml is None:
            return {}
        if not isinstance(parsed_yaml, dict):
            raise AwxError(f"{label} extra_vars YAML must be a mapping.")
        return parsed_yaml

    # Fallback stdlib parser: flat `key: value` lines only; fail closed otherwise.
    result: dict[str, Any] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped == "---" or stripped.startswith("#"):
            continue
        if line[0].isspace() or stripped.startswith("-") or ":" not in stripped:
            raise AwxError(
                f"Cannot safely parse {label} extra_vars without PyYAML; refusing to bypass check parity."
            )
        key, value = stripped.split(":", 1)
        key = key.strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]*", key):
            raise AwxError(
                f"Cannot safely parse a key in {label} extra_vars; refusing to bypass check parity."
            )
        try:
            result[key] = _parse_yaml_scalar(value)
        except Exception:
            raise AwxError(
                f"Cannot safely parse a value in {label} extra_vars; refusing to bypass check parity."
            ) from None
    return result


class AwxClient:
    """Minimal stdlib AWX REST API v2 client with strict origin & secret hygiene."""

    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        ca_bundle: str | None = None,
        request_timeout: float = 30.0,
        user_agent: str | None = None,
    ) -> None:
        self._base_url = base_url
        self._base_parsed = urllib.parse.urlsplit(base_url)
        self._token = token
        self._request_timeout = request_timeout
        effective_ua = (user_agent or "").strip() or DEFAULT_USER_AGENT
        if "\r" in effective_ua or "\n" in effective_ua:
            raise AwxError("AWX_USER_AGENT must not contain CR or LF characters.")
        self._user_agent = effective_ua
        ssl_ctx = _build_ssl_context(ca_bundle)
        self._opener = urllib.request.build_opener(
            _SameOriginRedirectHandler(),
            urllib.request.HTTPSHandler(context=ssl_ctx),
        )

    def sanitize(self, text: str) -> str:
        """Redact configured controller URL, host, and bearer token from text."""
        return _sanitize_text(text, self._base_url, self._token)

    def _full_url(self, path_or_rel: str) -> str:
        if path_or_rel.startswith(("http://", "https://")):
            parsed = urllib.parse.urlsplit(path_or_rel)
            if (parsed.scheme, parsed.netloc) != (
                self._base_parsed.scheme,
                self._base_parsed.netloc,
            ):
                raise AwxError("Refused API pagination URL pointing to a different origin.")
            return path_or_rel
        if not path_or_rel.startswith("/"):
            path_or_rel = "/" + path_or_rel
        return self._base_url + path_or_rel

    def request(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        accept: str = "application/json",
    ) -> bytes:
        url = self._full_url(path)
        data: bytes | None = None
        headers = {
            "Authorization": f"Bearer {self._token}",
            "Accept": accept,
            "User-Agent": self._user_agent,
        }
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"

        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self._opener.open(req, timeout=self._request_timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                raw = exc.read().decode("utf-8", errors="replace").strip()
                if raw:
                    # Decode JSON first so \uXXXX-escaped tokens/URLs are unescaped,
                    # then sanitize the full decoded text BEFORE truncating to 400 chars.
                    try:
                        parsed = json.loads(raw)
                        if isinstance(parsed, dict) and "detail" in parsed:
                            decoded = str(parsed["detail"])
                        else:
                            decoded = json.dumps(parsed, ensure_ascii=False)
                    except ValueError:
                        decoded = raw
                    detail = self.sanitize(decoded)[:400]
            except Exception:
                detail = ""
            detail = self.sanitize(detail)
            suffix = f": {detail}" if detail else ""
            raise AwxError(f"AWX API {method} failed with HTTP {exc.code}{suffix}") from None
        except urllib.error.URLError as exc:
            reason = self.sanitize(str(exc.reason))
            raise AwxError(f"AWX API {method} connection error: {reason}") from None
        except TimeoutError:
            raise AwxError(f"AWX API {method} request timed out.") from None

    def get_json(self, path: str) -> Any:
        raw = self.request("GET", path, accept="application/json")
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise AwxError("AWX API returned invalid JSON.") from None

    def post_json(self, path: str, body: dict[str, Any] | None = None) -> Any:
        raw = self.request("POST", path, body=body if body is not None else {}, accept="application/json")
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise AwxError("AWX API returned invalid JSON.") from None

    def get_text(self, path: str) -> str:
        raw = self.request("GET", path, accept="text/plain")
        return raw.decode("utf-8", errors="replace")

    def paginate(self, path: str) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        next_path: str | None = path
        while next_path:
            payload = self.get_json(next_path)
            if not isinstance(payload, dict):
                raise AwxError("Unexpected pagination response shape from AWX API.")
            page_results = payload.get("results", [])
            if not isinstance(page_results, list):
                raise AwxError("Unexpected 'results' field in AWX pagination response.")
            results.extend(page_results)
            raw_next = payload.get("next")
            if raw_next:
                if not isinstance(raw_next, str):
                    raise AwxError("Unexpected 'next' field in AWX pagination response.")
                next_path = raw_next
            else:
                next_path = None
        return results


def _resolve_template(
    client: AwxClient,
    name: str,
    org: str | None,
) -> dict[str, Any]:
    params: dict[str, str] = {"name": name, "page_size": str(PAGE_SIZE)}
    if org:
        params["organization__name"] = org
    query = urllib.parse.urlencode(params)
    matches = client.paginate(f"/api/v2/job_templates/?{query}")
    if len(matches) == 0:
        org_note = f" in organization '{org}'" if org else ""
        raise AwxError(f"Job template '{name}' not found{org_note}.")
    if len(matches) > 1:
        orgs = sorted(
            {
                str(m.get("summary_fields", {}).get("organization", {}).get("name", "?"))
                for m in matches
            }
        )
        raise AwxError(
            f"Multiple job templates named '{name}' found (organizations: {', '.join(orgs)}). "
            "Pass --organization or set AWX_ORG to disambiguate."
        )
    return matches[0]


def _resolve_workflow_template(
    client: AwxClient,
    name: str,
    org: str | None,
) -> dict[str, Any]:
    params: dict[str, str] = {"name": name, "page_size": str(PAGE_SIZE)}
    if org:
        params["organization__name"] = org
    query = urllib.parse.urlencode(params)
    matches = client.paginate(f"/api/v2/workflow_job_templates/?{query}")
    if len(matches) == 0:
        org_note = f" in organization '{org}'" if org else ""
        raise AwxError(f"Workflow job template '{name}' not found{org_note}.")
    if len(matches) > 1:
        orgs = sorted(
            {
                str(m.get("summary_fields", {}).get("organization", {}).get("name", "?"))
                for m in matches
            }
        )
        raise AwxError(
            f"Multiple workflow job templates named '{name}' found (organizations: {', '.join(orgs)}). "
            "Pass --organization or set AWX_ORG to disambiguate."
        )
    return matches[0]


def _fetch_survey_spec(client: AwxClient, template_id: int) -> list[dict[str, Any]]:
    payload = client.get_json(f"/api/v2/job_templates/{template_id}/survey_spec/")
    if not isinstance(payload, dict):
        return []
    spec = payload.get("spec", [])
    return spec if isinstance(spec, list) else []


def _fetch_workflow_survey_spec(client: AwxClient, wf_id: int) -> list[dict[str, Any]]:
    payload = client.get_json(f"/api/v2/workflow_job_templates/{wf_id}/survey_spec/")
    if not isinstance(payload, dict):
        return []
    spec = payload.get("spec", [])
    return spec if isinstance(spec, list) else []


def _parse_survey_args(
    survey_pairs: list[str] | None,
    survey_json: str | None,
) -> dict[str, Any]:
    result: dict[str, Any] = {}
    if survey_json is not None:
        try:
            parsed = json.loads(survey_json)
        except ValueError as exc:
            raise AwxError(f"Invalid --survey-json value ({type(exc).__name__}).") from None
        if not isinstance(parsed, dict):
            raise AwxError("--survey-json must be a JSON object.")
        result.update(parsed)
    for pair in survey_pairs or []:
        if "=" not in pair:
            raise AwxError(f"Invalid --survey entry '{pair}' (expected KEY=VALUE).")
        key, value = pair.split("=", 1)
        if not key:
            raise AwxError("Empty key in --survey entry.")
        result[key] = value
    return result


def _validate_survey_answers(
    answers: dict[str, Any],
    spec: list[dict[str, Any]],
) -> None:
    fields: dict[str, dict[str, Any]] = {}
    for item in spec:
        var = item.get("variable")
        if isinstance(var, str) and var:
            fields[var] = item

    unknown = sorted(set(answers.keys()) - set(fields.keys()))
    if unknown:
        raise AwxError(
            f"Unknown survey variable(s): {', '.join(unknown)}. "
            f"Allowed: {', '.join(sorted(fields.keys())) or '(none)'}."
        )

    for var, value in answers.items():
        field = fields[var]
        ftype = field.get("type", "")
        if ftype == "password":
            raise AwxError(
                f"Refusing password-type survey field '{var}' via CLI arguments "
                "(argv is visible in process lists and shell history). Launch from AWX UI instead."
            )
        if ftype == "multiplechoice":
            choices = field.get("choices", [])
            if isinstance(choices, str):
                choices = [c for c in choices.splitlines() if c != ""]
            if value not in choices:
                raise AwxError(
                    f"Invalid value for survey field '{var}'. Allowed choices: {', '.join(map(str, choices))}."
                )

    missing_required: list[str] = []
    for var, field in fields.items():
        if not field.get("required", False):
            continue
        default = field.get("default")
        has_default = default is not None and default != ""
        if var in answers:
            val = answers[var]
            if val is None or val == "":
                missing_required.append(var)
        elif not has_default:
            missing_required.append(var)

    if missing_required:
        raise AwxError(
            f"Missing required survey field(s): {', '.join(sorted(missing_required))}."
        )


def _validate_limit(
    tpl_name: str,
    *,
    ask_limit: bool,
    default_limit: str,
    supplied_limit: str | None,
) -> str:
    """Validate --limit fail-closed and return the effective limit string."""
    if supplied_limit is not None and not ask_limit:
        raise AwxError(
            f"Template '{tpl_name}' does not allow --limit on launch "
            "(ask_limit_on_launch is false)."
        )
    if not ask_limit:
        return default_limit

    if supplied_limit is None:
        raise AwxError(
            f"Template '{tpl_name}' has ask_limit_on_launch=true and requires an explicit --limit "
            "(template defaults are never trusted)."
        )

    if supplied_limit.strip() == "" or supplied_limit == LIMIT_SENTINEL:
        raise AwxError(
            f"Template '{tpl_name}' requires a non-empty --limit value "
            "(blank or '__limit_required__' is refused)."
        )
    if not SAFE_LIMIT_RE.fullmatch(supplied_limit):
        raise AwxError(
            f"Refusing unsafe --limit value for template '{tpl_name}': "
            "must be comma-separated exact host or group names with no spaces or patterns."
        )
    if "all" in supplied_limit.split(","):
        raise AwxError(
            f"Refusing --limit containing 'all' for template '{tpl_name}'."
        )
    return supplied_limit


def _effective_survey_vars(
    survey_spec: list[dict[str, Any]],
    survey_answers: dict[str, Any],
) -> dict[str, Any]:
    effective: dict[str, Any] = {}
    for item in survey_spec:
        var = item.get("variable")
        if not isinstance(var, str) or not var:
            continue
        default = item.get("default")
        if default is not None and default != "":
            effective[var] = default
    effective.update(survey_answers)
    return effective


def _normalize_optional_survey_vars(
    vars_dict: dict[str, Any],
    survey_spec: list[dict[str, Any]],
) -> dict[str, Any]:
    """Drop optional survey keys whose value is null or empty string.

    AWX sends unanswered optional survey fields as null rather than omitting
    them (ansible/CLAUDE.md), so null, "", and absent are equivalent only for
    optional survey fields with no non-empty default.
    """
    optional_keys: set[str] = set()
    for item in survey_spec:
        var = item.get("variable")
        if not isinstance(var, str) or not var:
            continue
        if item.get("required", False):
            continue
        default = item.get("default")
        if default is None or default == "":
            optional_keys.add(var)
    normalized = dict(vars_dict)
    for key in optional_keys:
        if key in normalized and (normalized[key] is None or normalized[key] == ""):
            del normalized[key]
    return normalized


def _expected_check_template_name(apply_tpl_name: str) -> str:
    """Derive the paired check template name for an apply template."""
    if apply_tpl_name.endswith("-apply-all"):
        return apply_tpl_name[: -len("-apply-all")] + "-check-all"
    if apply_tpl_name.endswith("-apply"):
        return apply_tpl_name[: -len("-apply")] + "-check"
    raise AwxError(
        f"Cannot verify check/apply template pairing for '{apply_tpl_name}': "
        "apply template name must end with '-apply' or '-apply-all'."
    )


def _validate_check_job(
    client: AwxClient,
    apply_tpl: dict[str, Any],
    *,
    check_job_id: int,
    effective_limit: str,
    survey_answers: dict[str, Any],
    survey_spec: list[dict[str, Any]],
) -> None:
    """Verify check_job_id is a successful check run matching this exact apply."""
    check_job = client.get_json(f"/api/v2/jobs/{check_job_id}/")
    if not isinstance(check_job, dict):
        raise AwxError(f"Unexpected response while inspecting check job #{check_job_id}.")

    if check_job.get("job_type") != "check":
        raise AwxError(
            f"Job #{check_job_id} has job_type={check_job.get('job_type')!r}; expected 'check'."
        )
    if check_job.get("status") != "successful" or bool(check_job.get("failed")):
        raise AwxError(
            f"Check job #{check_job_id} is not successful (status={check_job.get('status')!r})."
        )

    apply_tpl_name = str(apply_tpl.get("name") or "")
    expected_check_name = _expected_check_template_name(apply_tpl_name)

    check_tpl_id = check_job.get("job_template")
    if not isinstance(check_tpl_id, int):
        raise AwxError(f"Check job #{check_job_id} does not reference a job_template id.")
    check_tpl = client.get_json(f"/api/v2/job_templates/{check_tpl_id}/")
    if not isinstance(check_tpl, dict):
        raise AwxError(f"Could not fetch check template #{check_tpl_id}.")
    if check_tpl.get("job_type") != "check":
        raise AwxError(
            f"Check template #{check_tpl_id} has job_type={check_tpl.get('job_type')!r}; expected 'check'."
        )
    if check_tpl.get("name") != expected_check_name:
        raise AwxError(
            f"Check job #{check_job_id} template pairing mismatch: expected '{expected_check_name}' "
            f"for apply template '{apply_tpl_name}', got '{check_tpl.get('name') or ''}'."
        )
    apply_org = apply_tpl.get("organization")
    check_org = check_tpl.get("organization")
    if (apply_org is not None or check_org is not None) and apply_org != check_org:
        raise AwxError(
            f"Check job #{check_job_id} organization does not match apply template organization."
        )

    apply_playbook = apply_tpl.get("playbook") or ""
    check_tpl_playbook = check_tpl.get("playbook") or ""
    check_job_playbook = check_job.get("playbook") or ""
    if (
        not apply_playbook
        or apply_playbook != check_tpl_playbook
        or apply_playbook != check_job_playbook
    ):
        raise AwxError(
            f"Check job #{check_job_id} historical playbook does not match apply template playbook."
        )

    apply_project = apply_tpl.get("project")
    if apply_project is None or check_job.get("project") != apply_project:
        raise AwxError(
            f"Check job #{check_job_id} project does not match apply template project."
        )

    project = client.get_json(f"/api/v2/projects/{apply_project}/")
    if not isinstance(project, dict):
        raise AwxError(f"Could not fetch project #{apply_project}.")
    project_rev = str(project.get("scm_revision") or "").strip()
    check_rev = str(check_job.get("scm_revision") or "").strip()
    if not project_rev or not check_rev or check_rev != project_rev:
        raise AwxError(
            f"Check job #{check_job_id} scm_revision does not match current project revision; re-run check mode."
        )

    apply_inv = apply_tpl.get("inventory")
    if apply_inv is None or check_job.get("inventory") != apply_inv:
        raise AwxError(
            f"Check job #{check_job_id} inventory does not match apply template inventory."
        )

    check_limit = str(check_job.get("limit") or "")
    if check_limit != str(effective_limit or ""):
        raise AwxError(
            f"Check job #{check_job_id} limit does not match apply limit."
        )

    for field in ("job_tags", "skip_tags", "start_at_task", "scm_branch"):
        if str(check_job.get(field) or "").strip() != str(apply_tpl.get(field) or "").strip():
            raise AwxError(
                f"Check job #{check_job_id} historical '{field}' does not match apply template '{field}'."
            )

    if check_job.get("execution_environment") != apply_tpl.get("execution_environment"):
        raise AwxError(
            f"Check job #{check_job_id} historical execution_environment does not match apply template."
        )

    apply_become = bool(apply_tpl.get("become_enabled", False))
    if bool(check_tpl.get("become_enabled", False)) != apply_become:
        raise AwxError(
            f"Check template #{check_tpl_id} become_enabled does not match apply template."
        )
    # AWX's /api/v2/jobs/<id>/ serializer omits become_enabled (it is a JobTemplate
    # setting and cannot be prompted on launch); still verify it when a server includes it.
    if "become_enabled" in check_job and check_job.get("become_enabled") is not None:
        if bool(check_job["become_enabled"]) != apply_become:
            raise AwxError(
                f"Check job #{check_job_id} historical become_enabled does not match apply template."
            )

    apply_tpl_vars = _parse_extra_vars(apply_tpl.get("extra_vars"), "apply template")
    check_tpl_vars = _parse_extra_vars(check_tpl.get("extra_vars"), "check template")
    if apply_tpl_vars != check_tpl_vars:
        raise AwxError(
            f"Check job #{check_job_id} template-level extra_vars do not match apply template extra_vars."
        )

    check_job_vars = _parse_extra_vars(check_job.get("extra_vars"), f"check job #{check_job_id}")
    expected_vars = dict(check_tpl_vars)
    expected_vars.update(_effective_survey_vars(survey_spec, survey_answers))
    norm_check_vars = _normalize_optional_survey_vars(check_job_vars, survey_spec)
    norm_expected_vars = _normalize_optional_survey_vars(expected_vars, survey_spec)
    if norm_check_vars != norm_expected_vars:
        raise AwxError(
            f"Check job #{check_job_id} extra_vars/survey inputs do not match this apply request."
        )


def _format_table(headers: list[str], rows: list[list[str]]) -> str:
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            if len(cell) > widths[i]:
                widths[i] = len(cell)
    fmt = "  ".join(f"{{:<{w}}}" for w in widths)
    lines = [fmt.format(*headers), fmt.format(*["-" * w for w in widths])]
    for row in rows:
        lines.append(fmt.format(*row))
    return "\n".join(lines)


def _cmd_list(client: AwxClient, args: argparse.Namespace) -> int:
    params: dict[str, str] = {"page_size": str(PAGE_SIZE)}
    if args.organization:
        params["organization__name"] = args.organization
    query = urllib.parse.urlencode(params)
    templates = client.paginate(f"/api/v2/job_templates/?{query}")
    templates.sort(key=lambda t: str(t.get("name", "")))
    rows = []
    for tpl in templates:
        inv_name = tpl.get("summary_fields", {}).get("inventory", {}).get("name", "-")
        rows.append(
            [
                str(tpl.get("name", "")),
                str(tpl.get("id", "")),
                str(tpl.get("job_type", "")),
                "yes" if tpl.get("ask_limit_on_launch") else "no",
                "yes" if tpl.get("survey_enabled") else "no",
                str(inv_name),
            ]
        )
    if not rows:
        print("No job templates found.")
        return 0
    print(
        _format_table(
            ["NAME", "ID", "TYPE", "LIMIT_PROMPT", "SURVEY", "INVENTORY"],
            rows,
        )
    )
    return 0


def _cmd_inspect(client: AwxClient, args: argparse.Namespace) -> int:
    tpl = _resolve_template(client, args.template, args.organization)
    tid = int(tpl["id"])
    print(f"id: {tid}")
    print(f"name: {tpl.get('name', '')}")
    print(f"job_type: {tpl.get('job_type', '')}")
    print(f"playbook: {tpl.get('playbook', '')}")
    print(f"limit: {tpl.get('limit', '')}")
    print(f"ask_limit_on_launch: {bool(tpl.get('ask_limit_on_launch'))}")
    print(f"ask_variables_on_launch: {bool(tpl.get('ask_variables_on_launch'))}")
    survey_enabled = bool(tpl.get("survey_enabled"))
    print(f"survey_enabled: {survey_enabled}")
    if survey_enabled:
        spec = _fetch_survey_spec(client, tid)
        print("survey_spec:")
        for item in spec:
            choices = item.get("choices")
            if isinstance(choices, str):
                choices = [c for c in choices.splitlines() if c != ""]
            choices_str = f" choices={choices}" if choices else ""
            print(
                f"  - variable={item.get('variable', '')} "
                f"type={item.get('type', '')} "
                f"required={bool(item.get('required'))} "
                f"default={item.get('default', '')!r}"
                f"{choices_str}"
            )
    return 0


def _drain_events(client: AwxClient, job_id: int, last_counter: int) -> tuple[int, int]:
    """Stream sanitized job_events strictly after last_counter."""
    printed = 0
    next_path: str | None = (
        f"/api/v2/jobs/{job_id}/job_events/"
        f"?counter__gt={last_counter}&order_by=counter&page_size={PAGE_SIZE}"
    )
    while next_path:
        payload = client.get_json(next_path)
        if not isinstance(payload, dict):
            raise AwxError("Unexpected job_events response shape from AWX API.")
        events = payload.get("results", [])
        if not isinstance(events, list):
            raise AwxError("Unexpected 'results' field in AWX job_events response.")
        for event in events:
            counter = event.get("counter")
            if isinstance(counter, int) and counter > last_counter:
                last_counter = counter
            stdout = event.get("stdout", "")
            if stdout:
                safe_stdout = client.sanitize(str(stdout))
                sys.stdout.write(safe_stdout)
                if not safe_stdout.endswith("\n"):
                    sys.stdout.write("\n")
                sys.stdout.flush()
                printed += 1
        raw_next = payload.get("next")
        next_path = raw_next if isinstance(raw_next, str) and raw_next else None
    return last_counter, printed


def follow_job(
    client: AwxClient,
    job_id: int,
    *,
    poll_interval: float,
    timeout: int,
) -> int:
    start_time = time.monotonic()
    last_counter = 0
    total_printed = 0
    job: dict[str, Any] = {}

    while True:
        job = client.get_json(f"/api/v2/jobs/{job_id}/")
        if not isinstance(job, dict):
            raise AwxError("Unexpected job response shape from AWX API.")
        status = str(job.get("status", ""))
        last_counter, printed = _drain_events(client, job_id, last_counter)
        total_printed += printed

        if status in TERMINAL_STATUSES:
            # Drain once more after terminal transition to catch late-flushed events.
            last_counter, printed = _drain_events(client, job_id, last_counter)
            total_printed += printed
            break

        if time.monotonic() - start_time >= timeout:
            raise AwxError(
                f"Timed out after {timeout}s waiting for job #{job_id} (last status: {status})."
            )
        time.sleep(poll_interval)

    if total_printed == 0:
        fallback = client.get_text(f"/api/v2/jobs/{job_id}/stdout/?format=txt")
        if fallback:
            safe_fallback = client.sanitize(fallback)
            sys.stdout.write(safe_fallback)
            if not safe_fallback.endswith("\n"):
                sys.stdout.write("\n")
            sys.stdout.flush()
        explanation = job.get("job_explanation", "")
        if explanation:
            sys.stderr.write(f"job_explanation: {client.sanitize(str(explanation))}\n")
        traceback_text = job.get("result_traceback", "")
        if traceback_text:
            sys.stderr.write(f"result_traceback:\n{client.sanitize(str(traceback_text))}\n")

    name = str(job.get("name", ""))
    job_type = str(job.get("job_type", ""))
    status = str(job.get("status", ""))
    elapsed = job.get("elapsed")
    elapsed_str = f"{elapsed}s" if elapsed is not None else "unknown"
    print(
        f"Job #{job_id} ({name}, type={job_type}): {status} (elapsed {elapsed_str})",
        file=sys.stderr,
    )
    return 0 if status == "successful" else 1


def _cmd_launch(client: AwxClient, args: argparse.Namespace) -> int:
    tpl = _resolve_template(client, args.template, args.organization)
    tpl_name = str(tpl.get("name", args.template))
    tid = int(tpl["id"])
    job_type = str(tpl.get("job_type", ""))
    ask_limit = bool(tpl.get("ask_limit_on_launch"))
    ask_vars = bool(tpl.get("ask_variables_on_launch"))
    survey_enabled = bool(tpl.get("survey_enabled"))
    default_limit = str(tpl.get("limit") or "")

    if job_type not in ALLOWED_JOB_TYPES:
        raise AwxError(
            f"Refusing to launch template '{tpl_name}' with unsupported job_type={job_type!r} "
            f"(allowed: {', '.join(sorted(ALLOWED_JOB_TYPES))})."
        )

    if job_type == "check" and args.check_job is not None:
        raise AwxError("--check-job is only valid when launching an apply template (job_type='run').")

    if job_type == "run":
        if not args.confirm_apply or args.check_job is None:
            raise AwxError(
                f"Refusing to launch apply template '{tpl_name}' (job_type='run') without both "
                "--check-job <check-job-id> and --confirm-apply. Run the matching -check template "
                "first, review the diff, then re-run with --check-job <id> --confirm-apply."
            )

    effective_limit = _validate_limit(
        tpl_name,
        ask_limit=ask_limit,
        default_limit=default_limit,
        supplied_limit=args.limit,
    )

    survey_answers = _parse_survey_args(args.survey, args.survey_json)
    if survey_answers and not survey_enabled and not ask_vars:
        raise AwxError(
            f"Template '{tpl_name}' does not accept survey or extra variables "
            "(survey_enabled and ask_variables_on_launch are both false)."
        )
    survey_spec: list[dict[str, Any]] = []
    if survey_enabled:
        survey_spec = _fetch_survey_spec(client, tid)
        _validate_survey_answers(survey_answers, survey_spec)

    if job_type == "run":
        _validate_check_job(
            client,
            tpl,
            check_job_id=args.check_job,
            effective_limit=effective_limit,
            survey_answers=survey_answers,
            survey_spec=survey_spec,
        )

    payload: dict[str, Any] = {}
    if args.limit is not None:
        payload["limit"] = args.limit
    if survey_answers:
        payload["extra_vars"] = survey_answers

    resp = client.post_json(f"/api/v2/job_templates/{tid}/launch/", payload)
    if not isinstance(resp, dict) or "id" not in resp:
        raise AwxError("AWX launch response did not include a job id.")
    job_id = int(resp["id"])
    print(f"Launched job #{job_id} from template '{tpl_name}' (type={job_type}).", file=sys.stderr)

    if args.no_follow:
        print(job_id)
        return 0
    return follow_job(
        client,
        job_id,
        poll_interval=args.poll_interval,
        timeout=args.timeout,
    )


def _cmd_follow(client: AwxClient, args: argparse.Namespace) -> int:
    return follow_job(
        client,
        args.job_id,
        poll_interval=args.poll_interval,
        timeout=args.timeout,
    )


def _cmd_status(client: AwxClient, args: argparse.Namespace) -> int:
    job = client.get_json(f"/api/v2/jobs/{args.job_id}/")
    if not isinstance(job, dict):
        raise AwxError("Unexpected job response shape from AWX API.")
    for field in ("id", "name", "job_type", "status", "failed", "started", "finished", "elapsed"):
        print(f"{field}: {job.get(field)}")
    return 0


def _node_job_info(node: dict[str, Any]) -> tuple[str, str, str, int | None]:
    """Return (identifier, job_type, status, job_id) from a workflow node."""
    ident = str(node.get("identifier") or node.get("id") or "?")
    summary_job = node.get("summary_fields", {}).get("job") or {}
    if not isinstance(summary_job, dict):
        summary_job = {}
    summary_ujt = node.get("summary_fields", {}).get("unified_job_template") or {}
    if not isinstance(summary_ujt, dict):
        summary_ujt = {}
    jtype = str(summary_job.get("type") or summary_ujt.get("unified_job_type") or "?")
    status = str(summary_job.get("status") or "waiting")
    raw_job_id = node.get("job")
    if not isinstance(raw_job_id, int):
        raw_job_id = summary_job.get("id") if isinstance(summary_job.get("id"), int) else None
    return ident, jtype, status, raw_job_id


def _cmd_list_workflows(client: AwxClient, args: argparse.Namespace) -> int:
    params: dict[str, str] = {"page_size": str(PAGE_SIZE)}
    if args.organization:
        params["organization__name"] = args.organization
    query = urllib.parse.urlencode(params)
    workflows = client.paginate(f"/api/v2/workflow_job_templates/?{query}")
    workflows.sort(key=lambda w: str(w.get("name", "")))
    rows = []
    for wf in workflows:
        org_name = wf.get("summary_fields", {}).get("organization", {}).get("name", "-")
        rows.append(
            [
                str(wf.get("name", "")),
                str(wf.get("id", "")),
                "yes" if wf.get("ask_limit_on_launch") else "no",
                "yes" if wf.get("survey_enabled") else "no",
                str(org_name),
            ]
        )
    if not rows:
        print("No workflow job templates found.")
        return 0
    print(
        _format_table(
            ["NAME", "ID", "LIMIT_PROMPT", "SURVEY", "ORGANIZATION"],
            rows,
        )
    )
    return 0


def _cmd_inspect_workflow(client: AwxClient, args: argparse.Namespace) -> int:
    wf = _resolve_workflow_template(client, args.workflow, args.organization)
    wf_id = int(wf["id"])
    print(f"id: {wf_id}")
    print(f"name: {wf.get('name', '')}")
    print(f"limit: {wf.get('limit', '')}")
    print(f"ask_limit_on_launch: {bool(wf.get('ask_limit_on_launch'))}")
    print(f"ask_variables_on_launch: {bool(wf.get('ask_variables_on_launch'))}")
    survey_enabled = bool(wf.get("survey_enabled"))
    print(f"survey_enabled: {survey_enabled}")
    if survey_enabled:
        spec = _fetch_workflow_survey_spec(client, wf_id)
        print("survey_spec:")
        for item in spec:
            choices = item.get("choices")
            if isinstance(choices, str):
                choices = [c for c in choices.splitlines() if c != ""]
            choices_str = f" choices={choices}" if choices else ""
            print(
                f"  - variable={item.get('variable', '')} "
                f"type={item.get('type', '')} "
                f"required={bool(item.get('required'))} "
                f"default={item.get('default', '')!r}"
                f"{choices_str}"
            )
    nodes = client.paginate(
        f"/api/v2/workflow_job_templates/{wf_id}/workflow_nodes/?page_size={PAGE_SIZE}"
    )
    id_to_ident = {
        int(n["id"]): str(n.get("identifier") or n["id"])
        for n in nodes
        if isinstance(n.get("id"), int)
    }
    print("workflow_nodes:")
    for node in nodes:
        ident = str(node.get("identifier") or node.get("id", ""))
        ujt = node.get("summary_fields", {}).get("unified_job_template") or {}
        ujt_name = str(ujt.get("name", "?"))
        ujt_type = str(ujt.get("unified_job_type", "?"))
        succ = node.get("success_nodes") or []
        succ_names = [id_to_ident.get(int(s), str(s)) for s in succ if isinstance(s, int)]
        succ_str = f" -> on_success: {','.join(succ_names)}" if succ_names else ""
        print(f"  - {ident} [{ujt_type}: {ujt_name}]{succ_str}")
    return 0


def follow_workflow(
    client: AwxClient,
    wf_job_id: int,
    *,
    poll_interval: float,
    timeout: int,
) -> int:
    start_time = time.monotonic()
    node_states: dict[str, str] = {}
    job_counters: dict[int, int] = {}

    while True:
        wf_job = client.get_json(f"/api/v2/workflow_jobs/{wf_job_id}/")
        if not isinstance(wf_job, dict):
            raise AwxError("Unexpected workflow job response shape from AWX API.")
        wf_status = str(wf_job.get("status", ""))
        nodes = client.paginate(
            f"/api/v2/workflow_jobs/{wf_job_id}/workflow_nodes/?page_size={PAGE_SIZE}"
        )

        pending_approval: tuple[int, str] | None = None
        for node in nodes:
            ident, jtype, status, child_id = _node_job_info(node)
            prev = node_states.get(ident)
            if prev != status:
                node_states[ident] = status
                id_note = f" (#{child_id})" if child_id is not None else ""
                print(
                    client.sanitize(f"[workflow #{wf_job_id}] node {ident} ({jtype}){id_note}: {status}"),
                    file=sys.stderr,
                )
            if jtype == "job" and child_id is not None and status in (
                "running",
                "successful",
                "failed",
                "error",
                "canceled",
            ):
                last_c = job_counters.get(child_id, 0)
                new_c, _ = _drain_events(client, child_id, last_c)
                job_counters[child_id] = new_c
            if jtype == "workflow_approval" and status == "pending" and child_id is not None:
                pending_approval = (child_id, ident)

        if pending_approval is not None and wf_status not in TERMINAL_STATUSES:
            # Drain any terminal child job output (with stdout fallback) so the
            # reviewer sees the complete check output before approving.
            for node in nodes:
                _, cjtype, cstatus, cid = _node_job_info(node)
                if cjtype == "job" and cid is not None and cstatus in TERMINAL_STATUSES:
                    last_c = job_counters.get(cid, 0)
                    new_c, printed = _drain_events(client, cid, last_c)
                    job_counters[cid] = new_c
                    if last_c == 0 and printed == 0:
                        fallback = client.get_text(f"/api/v2/jobs/{cid}/stdout/?format=txt")
                        if fallback:
                            safe_fallback = client.sanitize(fallback)
                            sys.stdout.write(safe_fallback)
                            if not safe_fallback.endswith("\n"):
                                sys.stdout.write("\n")
                            sys.stdout.flush()
            approval_id, ident = pending_approval
            print(
                client.sanitize(
                    f"Workflow #{wf_job_id} paused at pending approval node #{approval_id} ('{ident}'). "
                    f"Review the check output above, then run: "
                    f"scripts/awx-run.py approve-workflow {approval_id} --approve (or --deny)"
                ),
                file=sys.stderr,
            )
            return 3

        if wf_status in TERMINAL_STATUSES:
            name = str(wf_job.get("name", ""))
            elapsed = wf_job.get("elapsed")
            elapsed_str = f"{elapsed}s" if elapsed is not None else "unknown"
            print(
                client.sanitize(
                    f"Workflow job #{wf_job_id} ({name}): {wf_status} (elapsed {elapsed_str})"
                ),
                file=sys.stderr,
            )
            return 0 if wf_status == "successful" else 1

        if time.monotonic() - start_time >= timeout:
            raise AwxError(
                f"Timed out after {timeout}s waiting for workflow job #{wf_job_id} (last status: {wf_status})."
            )
        time.sleep(poll_interval)


def _cmd_launch_workflow(client: AwxClient, args: argparse.Namespace) -> int:
    wf = _resolve_workflow_template(client, args.workflow, args.organization)
    wf_name = str(wf.get("name", args.workflow))
    wf_id = int(wf["id"])
    ask_limit = bool(wf.get("ask_limit_on_launch"))
    ask_vars = bool(wf.get("ask_variables_on_launch"))
    survey_enabled = bool(wf.get("survey_enabled"))
    default_limit = str(wf.get("limit") or "")

    _validate_limit(
        wf_name,
        ask_limit=ask_limit,
        default_limit=default_limit,
        supplied_limit=args.limit,
    )

    survey_answers = _parse_survey_args(args.survey, args.survey_json)
    if survey_answers and not survey_enabled and not ask_vars:
        raise AwxError(
            f"Workflow '{wf_name}' does not accept survey or extra variables "
            "(survey_enabled and ask_variables_on_launch are both false)."
        )
    if survey_enabled:
        survey_spec = _fetch_workflow_survey_spec(client, wf_id)
        _validate_survey_answers(survey_answers, survey_spec)

    payload: dict[str, Any] = {}
    if args.limit is not None:
        payload["limit"] = args.limit
    if survey_answers:
        payload["extra_vars"] = survey_answers

    resp = client.post_json(f"/api/v2/workflow_job_templates/{wf_id}/launch/", payload)
    if not isinstance(resp, dict) or "id" not in resp:
        raise AwxError("AWX workflow launch response did not include a workflow job id.")
    wf_job_id = int(resp["id"])
    print(f"Launched workflow job #{wf_job_id} from '{wf_name}'.", file=sys.stderr)

    if args.no_follow:
        print(wf_job_id)
        return 0
    return follow_workflow(
        client,
        wf_job_id,
        poll_interval=args.poll_interval,
        timeout=args.timeout,
    )


def _cmd_follow_workflow(client: AwxClient, args: argparse.Namespace) -> int:
    return follow_workflow(
        client,
        args.workflow_job_id,
        poll_interval=args.poll_interval,
        timeout=args.timeout,
    )


def _cmd_workflow_status(client: AwxClient, args: argparse.Namespace) -> int:
    wf_job = client.get_json(f"/api/v2/workflow_jobs/{args.workflow_job_id}/")
    if not isinstance(wf_job, dict):
        raise AwxError("Unexpected workflow job response shape from AWX API.")
    for field in ("id", "name", "status", "failed", "started", "finished", "elapsed"):
        print(client.sanitize(f"{field}: {wf_job.get(field)}"))
    nodes = client.paginate(
        f"/api/v2/workflow_jobs/{args.workflow_job_id}/workflow_nodes/?page_size={PAGE_SIZE}"
    )
    rows = []
    for node in nodes:
        ident, jtype, status, child_id = _node_job_info(node)
        rows.append([ident, jtype, status, str(child_id) if child_id is not None else "-"])
    if rows:
        print("")
        print(_format_table(["NODE", "TYPE", "STATUS", "JOB_ID"], rows))
    return 0


def _cmd_approve_workflow(client: AwxClient, args: argparse.Namespace) -> int:
    approval = client.get_json(f"/api/v2/workflow_approvals/{args.approval_id}/")
    if not isinstance(approval, dict):
        raise AwxError(f"Unexpected response for workflow approval #{args.approval_id}.")
    status = str(approval.get("status", ""))
    if status != "pending":
        raise AwxError(
            f"Workflow approval #{args.approval_id} is not pending (status={status!r})."
        )
    if approval.get("can_approve_or_deny") is False:
        raise AwxError(
            f"Current AWX user is not permitted to approve or deny workflow approval #{args.approval_id}."
        )
    action = "approve" if args.approve else "deny"
    client.request("POST", f"/api/v2/workflow_approvals/{args.approval_id}/{action}/", body={})
    name = client.sanitize(str(approval.get("name", "")))
    verb = "Approved" if args.approve else "Denied"
    print(f"{verb} workflow approval #{args.approval_id} ('{name}').", file=sys.stderr)
    return 0


def _build_parser() -> argparse.ArgumentParser:
    default_poll = DEFAULT_POLL_INTERVAL
    raw_poll = os.environ.get("AWX_POLL_INTERVAL")
    if raw_poll:
        try:
            default_poll = float(raw_poll)
        except ValueError:
            pass

    default_timeout = DEFAULT_TIMEOUT
    raw_timeout = os.environ.get("AWX_TIMEOUT")
    if raw_timeout:
        try:
            default_timeout = int(raw_timeout)
        except ValueError:
            pass

    parser = argparse.ArgumentParser(
        description="Launch and follow AWX job templates via REST API (CODE-170)."
    )
    parser.add_argument(
        "--organization",
        default=os.environ.get("AWX_ORG") or None,
        help="Organization name to filter or disambiguate templates (env: AWX_ORG).",
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=default_poll,
        help=f"Seconds between status/event polls (env: AWX_POLL_INTERVAL, default: {DEFAULT_POLL_INTERVAL}).",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=default_timeout,
        help=f"Max seconds to wait for job completion (env: AWX_TIMEOUT, default: {DEFAULT_TIMEOUT}).",
    )
    parser.add_argument(
        "--allow-http-localhost",
        action="store_true",
        help="Allow http:// strictly for localhost/127.0.0.1/::1 (for local unit tests only).",
    )

    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("list", help="List available AWX job templates.")
    sub.add_parser("list-workflows", help="List available AWX workflow job templates.")

    p_inspect = sub.add_parser("inspect", help="Show metadata and survey spec for a template.")
    p_inspect.add_argument("template", help="Exact AWX job template name.")

    p_inspect_wf = sub.add_parser(
        "inspect-workflow", help="Show metadata, survey spec, and nodes for a workflow template."
    )
    p_inspect_wf.add_argument("workflow", help="Exact AWX workflow job template name.")

    p_launch = sub.add_parser(
        "launch",
        help="Launch a job template directly (direct *-apply is for AWX admins/break-glass only).",
    )
    p_launch.add_argument("template", help="Exact AWX job template name.")
    p_launch.add_argument("--limit", default=None, help="Limit pattern (if template prompts for limit).")
    p_launch.add_argument(
        "--survey",
        action="append",
        default=None,
        metavar="KEY=VALUE",
        help="Repeatable survey/extra_vars entry (password-type fields refused).",
    )
    p_launch.add_argument(
        "--survey-json",
        default=None,
        metavar="JSON",
        help="JSON object of survey/extra_vars entries (password-type fields refused).",
    )
    p_launch.add_argument(
        "--check-job",
        type=int,
        default=None,
        metavar="JOB_ID",
        help="Successful matching check job ID (required with --confirm-apply for apply templates).",
    )
    p_launch.add_argument(
        "--confirm-apply",
        action="store_true",
        help="Required with --check-job to launch templates with job_type='run'.",
    )
    p_launch.add_argument(
        "--no-follow",
        action="store_true",
        help="Print the launched job ID and exit without waiting.",
    )

    p_launch_wf = sub.add_parser(
        "launch-workflow",
        help="Launch a check-before-apply workflow job template (sync -> check -> approval -> apply).",
    )
    p_launch_wf.add_argument("workflow", help="Exact AWX workflow job template name.")
    p_launch_wf.add_argument("--limit", default=None, help="Limit pattern (if workflow prompts for limit).")
    p_launch_wf.add_argument(
        "--survey",
        action="append",
        default=None,
        metavar="KEY=VALUE",
        help="Repeatable survey/extra_vars entry (password-type fields refused).",
    )
    p_launch_wf.add_argument(
        "--survey-json",
        default=None,
        metavar="JSON",
        help="JSON object of survey/extra_vars entries (password-type fields refused).",
    )
    p_launch_wf.add_argument(
        "--no-follow",
        action="store_true",
        help="Print the launched workflow job ID and exit without waiting.",
    )

    p_follow = sub.add_parser("follow", help="Stream output and wait for an existing job ID.")
    p_follow.add_argument("job_id", type=int, help="Numeric AWX job ID.")

    p_follow_wf = sub.add_parser(
        "follow-workflow", help="Stream child job output and wait for an existing workflow job ID."
    )
    p_follow_wf.add_argument("workflow_job_id", type=int, help="Numeric AWX workflow job ID.")

    p_status = sub.add_parser("status", help="Print concise status for an existing job ID.")
    p_status.add_argument("job_id", type=int, help="Numeric AWX job ID.")

    p_wf_status = sub.add_parser(
        "workflow-status", help="Print concise status and nodes for an existing workflow job ID."
    )
    p_wf_status.add_argument("workflow_job_id", type=int, help="Numeric AWX workflow job ID.")

    p_approve = sub.add_parser(
        "approve-workflow",
        help="Approve or deny a pending workflow approval node (admin/approver role required).",
    )
    p_approve.add_argument("approval_id", type=int, help="Numeric AWX workflow approval ID.")
    g_approve = p_approve.add_mutually_exclusive_group(required=True)
    g_approve.add_argument("--approve", action="store_true", help="Approve the pending node.")
    g_approve.add_argument("--deny", action="store_true", help="Deny the pending node.")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.poll_interval <= 0:
        print("Error: --poll-interval must be positive.", file=sys.stderr)
        return 2
    if args.timeout <= 0:
        print("Error: --timeout must be positive.", file=sys.stderr)
        return 2

    raw_url = os.environ.get("AWX_URL", "")
    token = os.environ.get("AWX_TOKEN", "").strip()
    ca_bundle = os.environ.get("AWX_CA_BUNDLE") or None
    user_agent = os.environ.get("AWX_USER_AGENT") or None

    try:
        base_url = _parse_base_url(raw_url, args.allow_http_localhost)
        if not token:
            raise AwxError("AWX_TOKEN environment variable is required.")
        client = AwxClient(base_url, token, ca_bundle=ca_bundle, user_agent=user_agent)

        if args.command == "list":
            return _cmd_list(client, args)
        if args.command == "list-workflows":
            return _cmd_list_workflows(client, args)
        if args.command == "inspect":
            return _cmd_inspect(client, args)
        if args.command == "inspect-workflow":
            return _cmd_inspect_workflow(client, args)
        if args.command == "launch":
            return _cmd_launch(client, args)
        if args.command == "launch-workflow":
            return _cmd_launch_workflow(client, args)
        if args.command == "follow":
            return _cmd_follow(client, args)
        if args.command == "follow-workflow":
            return _cmd_follow_workflow(client, args)
        if args.command == "status":
            return _cmd_status(client, args)
        if args.command == "workflow-status":
            return _cmd_workflow_status(client, args)
        if args.command == "approve-workflow":
            return _cmd_approve_workflow(client, args)
        raise AwxError(f"Unknown command: {args.command}")
    except AwxError as exc:
        safe_msg = _sanitize_text(str(exc), raw_url.strip().rstrip("/"), token)
        print(f"Error: {safe_msg}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
