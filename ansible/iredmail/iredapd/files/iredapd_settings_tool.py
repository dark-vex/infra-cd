#!/usr/bin/env python3
"""Safe planner and transactional updater for iRedAPD settings.py.

Defines a supported static configuration subset and fails closed with a
static status on anything outside it. Invoked via ``python3 -c`` with the JSON
payload supplied exclusively on ``sys.stdin`` so no sender addresses, settings
bytes, or credentials ever appear in process arguments or environment
variables. Never executes ``settings.py``.
"""

from __future__ import annotations

import ast
import errno
import fcntl
import hashlib
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import tokenize
from typing import Any

TARGET_NAME = "ALLOWED_LOGIN_MISMATCH_SENDERS"
LOCK_FILENAME = ".iredapd.lock"
PENDING_FILENAME = ".iredapd.pending.json"
BACKUP_RE = re.compile(r"^settings\.py\.([0-9]{10,20})\Z", re.ASCII)
MAX_BACKUP_SUFFIX = 99_999_999_999_999_999_999  # 20 digits (all nines)
LINE_BREAK_RE = re.compile(rb"\r\n|\n|\r")
PEP263_COOKIE_RE = re.compile(rb"^[ \t\f]*#.*?coding[:=][ \t]*([-_.a-zA-Z0-9]+)")
ALLOWED_ENCODINGS = frozenset({"utf-8", "utf8", "utf-8-sig", "utf8-sig"})
UTF8_BOM = b"\xef\xbb\xbf"
FORBIDDEN_MODULES = frozenset({"importlib", "builtins"})
ALLOWED_STAR_IMPORT_MODULE = "libs.default_settings"
FORBIDDEN_LOAD_NAMES = frozenset(
    {
        "exec",
        "eval",
        "compile",
        "globals",
        "locals",
        "vars",
        "setattr",
        "delattr",
        "getattr",
        "__import__",
        "importlib",
        "open",
        "__builtins__",
    }
)
FORBIDDEN_ATTR_NAMES = FORBIDDEN_LOAD_NAMES | frozenset(
    {"__dict__", "__globals__", "modules"}
)
RESET_FAILED_TIMEOUT = 15.0
RESTART_TIMEOUT = 30.0
PROBE_CMD_TIMEOUT = 10.0
RECOGNIZED_ACTIVE_STATES = frozenset(
    {
        "active",
        "reloading",
        "inactive",
        "failed",
        "activating",
        "deactivating",
        "maintenance",
    }
)
DEFAULT_TOTAL_DEADLINE = 600.0


class _SignalAbort(BaseException):
    def __init__(self, signum: int) -> None:
        super().__init__(f"Terminated by signal {signum}")
        self.signum = signum


class _BackupOverflowError(Exception):
    pass


def _emit(payload: dict[str, Any]) -> None:
    print(json.dumps(payload))


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _split_physical_lines(data: bytes) -> list[bytes]:
    """Single-pass linear-time physical line splitter (CRLF, LF, or CR)."""
    lines: list[bytes] = []
    pos = 0
    for match in LINE_BREAK_RE.finditer(data):
        lines.append(data[pos : match.end()])
        pos = match.end()
    if pos < len(data):
        lines.append(data[pos:])
    return lines


def _split_line_ending(line: bytes) -> tuple[bytes, bytes]:
    if line.endswith(b"\r\n"):
        return line[:-2], b"\r\n"
    if line.endswith(b"\n"):
        return line[:-1], b"\n"
    if line.endswith(b"\r"):
        return line[:-1], b"\r"
    return line, b""


def _normalized_readline(phys_lines: list[bytes]):
    """Yield physical lines normalized to LF so tokenize/detect_encoding agree."""
    idx = 0

    def readline() -> bytes:
        nonlocal idx
        if idx >= len(phys_lines):
            return b""
        body, _ = _split_line_ending(phys_lines[idx])
        idx += 1
        return body + b"\n"

    return readline


def _remaining(deadline: float) -> float:
    return deadline - time.monotonic()


def _subproc_timeout(deadline: float, cap: float) -> float:
    rem = _remaining(deadline)
    if rem <= 0:
        raise subprocess.TimeoutExpired(cmd="deadline", timeout=0)
    return min(cap, rem)


def _fsync_dir(dir_path: str) -> None:
    fd = os.open(dir_path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _stage_temp_file(
    target_dir: str,
    data: bytes,
    uid: int,
    gid: int,
    mode: int,
    prefix: str,
    mtime_ns: int | None = None,
) -> str:
    """Write data to a private temp file (mode 0600 until chown/chmod) and fsync."""
    fd, tmp_path = tempfile.mkstemp(prefix=prefix, dir=target_dir)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
            os.fchown(fh.fileno(), uid, gid)
            os.fchmod(fh.fileno(), mode)
            if mtime_ns is not None:
                os.utime(fh.fileno(), ns=(mtime_ns, mtime_ns))
            os.fsync(fh.fileno())
        return tmp_path
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def _atomic_write_file(
    path: str,
    data: bytes,
    uid: int,
    gid: int,
    mode: int,
    prefix: str,
) -> None:
    target_dir = os.path.dirname(path)
    tmp_path = _stage_temp_file(target_dir, data, uid, gid, mode, prefix)
    try:
        os.replace(tmp_path, path)
        _fsync_dir(target_dir)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def _unlink_quiet(path: str | None) -> None:
    if not path:
        return
    try:
        os.unlink(path)
    except OSError:
        pass


def _clear_pending_marker(pending_path: str) -> bool:
    """Remove pending marker and fsync its parent dir; return False on error."""
    try:
        _run_test_hook("clear_pending_marker")
        try:
            os.unlink(pending_path)
        except FileNotFoundError:
            pass
        _fsync_dir(os.path.dirname(pending_path))
        return True
    except OSError:
        return False


def _path_exists_lstat(path: str) -> bool:
    try:
        os.lstat(path)
        return True
    except (FileNotFoundError, NotADirectoryError):
        return False


def _run_test_hook(stage: str) -> None:
    """Gated fault-injection hook for Molecule tests ONLY.

    Completely ignored unless ``IREDAPD_TOOL_TEST_HOOKS == "1"``.
    """
    if os.environ.get("IREDAPD_TOOL_TEST_HOOKS") != "1":
        return
    stages = {
        s.strip()
        for s in os.environ.get("IREDAPD_TEST_HOOK_STAGE", "").split(",")
        if s.strip()
    }
    if stage not in stages:
        return
    action = os.environ.get("IREDAPD_TEST_HOOK_ACTION", "")
    target = os.environ.get("IREDAPD_TEST_HOOK_TARGET", "")
    if action == "mutate_file" and target:
        with open(target, "r+b") as fh:
            data = fh.read()
            if b"pw = 'old'" in data:
                new_data = data.replace(b"pw = 'old'", b"pw = 'hook-rotated'")
            else:
                new_data = data + b"\n# hook-edit\n"
            fh.seek(0)
            fh.write(new_data)
            fh.truncate()
            fh.flush()
            os.fsync(fh.fileno())
    elif action == "retarget_symlink" and target:
        alt = os.environ.get("IREDAPD_TEST_HOOK_ALT", "")
        if alt:
            tmp_link = target + ".hooktmp"
            _unlink_quiet(tmp_link)
            os.symlink(alt, tmp_link)
            os.replace(tmp_link, target)
    elif action == "chmod_file" and target:
        mode_str = os.environ.get("IREDAPD_TEST_HOOK_MODE", "0644")
        os.chmod(target, int(mode_str, 8))
    elif action == "touch_mtime" and target:
        st = os.stat(target)
        os.utime(target, ns=(st.st_atime_ns + 1_000_000_000, st.st_mtime_ns + 1_000_000_000))
    elif action == "replace_same_bytes_inode" and target:
        st = os.stat(target)
        with open(target, "rb") as fh:
            data = fh.read()
        tmp_same = _stage_temp_file(
            os.path.dirname(target),
            data,
            st.st_uid,
            st.st_gid,
            stat.S_IMODE(st.st_mode),
            ".sameinode.",
        )
        os.utime(tmp_same, ns=(st.st_atime_ns, st.st_mtime_ns))
        os.replace(tmp_same, target)
        _fsync_dir(os.path.dirname(target))
    elif action == "raise_eio":
        raise OSError(errno.EIO, "Injected EIO test hook")


def _check_encoding_and_bom(raw_bytes: bytes, phys_lines: list[bytes]) -> str:
    """Validate no NUL bytes, only UTF-8 PEP 263 cookies, and strict UTF-8."""
    if b"\x00" in raw_bytes:
        return "decode_error"

    has_bom = raw_bytes.startswith(UTF8_BOM)
    for idx in range(min(2, len(phys_lines))):
        body, _ = _split_line_ending(phys_lines[idx])
        if idx == 0 and body.startswith(UTF8_BOM):
            body = body[len(UTF8_BOM) :]
        match = PEP263_COOKIE_RE.match(body)
        if match:
            enc = match.group(1).decode("ascii", errors="ignore").lower()
            if enc not in ALLOWED_ENCODINGS:
                return "unsupported_encoding"
            if has_bom and enc not in ("utf-8", "utf8", "utf-8-sig", "utf8-sig"):
                return "unsupported_encoding"

    try:
        detected_enc, _ = tokenize.detect_encoding(_normalized_readline(phys_lines))
    except SyntaxError:
        return "unsupported_encoding"
    if detected_enc.lower() not in ALLOWED_ENCODINGS:
        return "unsupported_encoding"

    check_bytes = raw_bytes[len(UTF8_BOM) :] if has_bom else raw_bytes
    try:
        check_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return "decode_error"

    return "ok"


def _is_allowed_default_settings_star_import(node: ast.AST) -> bool:
    """Return True iff node is exactly ``from libs.default_settings import *``."""
    return (
        isinstance(node, ast.ImportFrom)
        and node.module == ALLOWED_STAR_IMPORT_MODULE
        and node.level == 0
        and len(node.names) == 1
        and node.names[0].name == "*"
        and node.names[0].asname is None
    )


def _validate_whole_ast_with_star(
    raw_bytes: bytes,
) -> tuple[str, ast.Assign | None, ast.ImportFrom | None]:
    """Validate full source bytes AST against the supported static subset.

    Never executes ``settings.py``. Returns
    ``("ok", target_assign_node, allowed_star_import_node_or_none)`` or
    ``(error_status, None, None)``.
    """
    phys_lines = _split_physical_lines(raw_bytes)
    enc_status = _check_encoding_and_bom(raw_bytes, phys_lines)
    if enc_status != "ok":
        return enc_status, None, None

    try:
        tree = ast.parse(raw_bytes)
    except (SyntaxError, ValueError):
        return "syntax_error", None, None

    direct_assign_ids: set[int] = set()
    direct_assigns: list[ast.Assign] = []
    top_level_star_imports: list[ast.ImportFrom] = []
    top_level_star_import_ids: set[int] = set()
    for stmt in tree.body:
        if (
            isinstance(stmt, ast.Assign)
            and len(stmt.targets) == 1
            and isinstance(stmt.targets[0], ast.Name)
            and stmt.targets[0].id == TARGET_NAME
        ):
            direct_assign_ids.add(id(stmt.targets[0]))
            direct_assigns.append(stmt)
        elif _is_allowed_default_settings_star_import(stmt):
            top_level_star_imports.append(stmt)
            top_level_star_import_ids.add(id(stmt))

    if len(top_level_star_imports) > 1:
        return "unsupported_construct", None, None
    if top_level_star_imports and top_level_star_imports[0].col_offset != 0:
        return "unsupported_construct", None, None

    match_as_cls = getattr(ast, "MatchAs", None)
    match_star_cls = getattr(ast, "MatchStar", None)
    match_mapping_cls = getattr(ast, "MatchMapping", None)

    other_bindings = 0
    target_loads = 0

    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if id(node) in top_level_star_import_ids:
                continue
            mod = node.module or ""
            mod_root = mod.split(".", 1)[0]
            if mod_root in FORBIDDEN_MODULES:
                return "unsupported_construct", None, None
            for alias in node.names:
                if alias.name == "*":
                    return "unsupported_construct", None, None
                alias_root = alias.name.split(".", 1)[0]
                bound = alias.asname or alias_root
                if (
                    alias_root in FORBIDDEN_MODULES
                    or alias.name in FORBIDDEN_ATTR_NAMES
                    or alias_root in FORBIDDEN_ATTR_NAMES
                    or bound in FORBIDDEN_MODULES
                    or bound in FORBIDDEN_LOAD_NAMES
                    or bound in FORBIDDEN_ATTR_NAMES
                ):
                    return "unsupported_construct", None, None
                if bound == TARGET_NAME or alias.name == TARGET_NAME:
                    other_bindings += 1
        elif isinstance(node, ast.Import):
            for alias in node.names:
                alias_root = alias.name.split(".", 1)[0]
                alias_leaf = alias.name.rsplit(".", 1)[-1]
                bound = alias.asname or alias_root
                if (
                    alias_root in FORBIDDEN_MODULES
                    or alias.name in FORBIDDEN_ATTR_NAMES
                    or alias_root in FORBIDDEN_ATTR_NAMES
                    or bound in FORBIDDEN_MODULES
                    or bound in FORBIDDEN_LOAD_NAMES
                    or bound in FORBIDDEN_ATTR_NAMES
                ):
                    return "unsupported_construct", None, None
                if bound == TARGET_NAME or alias_leaf == TARGET_NAME:
                    other_bindings += 1
        elif isinstance(node, ast.Attribute):
            if node.attr in FORBIDDEN_ATTR_NAMES:
                return "unsupported_construct", None, None
            if node.attr == TARGET_NAME:
                if isinstance(node.ctx, ast.Load):
                    target_loads += 1
                elif isinstance(node.ctx, (ast.Store, ast.Del)):
                    other_bindings += 1
        elif isinstance(node, ast.keyword):
            if node.arg == TARGET_NAME:
                return "unsupported_construct", None, None
        elif isinstance(node, ast.Constant):
            if type(node.value) is str and node.value == TARGET_NAME:
                return "unsupported_construct", None, None
        elif isinstance(node, ast.Name):
            if isinstance(node.ctx, ast.Load) and node.id in FORBIDDEN_LOAD_NAMES:
                return "unsupported_construct", None, None
            if node.id == TARGET_NAME:
                if isinstance(node.ctx, ast.Load):
                    target_loads += 1
                elif isinstance(node.ctx, (ast.Store, ast.Del)):
                    if id(node) not in direct_assign_ids:
                        other_bindings += 1
        elif isinstance(node, ast.ExceptHandler) and node.name == TARGET_NAME:
            other_bindings += 1
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name == TARGET_NAME:
                other_bindings += 1
            all_args = (
                list(node.args.posonlyargs)
                + list(node.args.args)
                + list(node.args.kwonlyargs)
            )
            if node.args.vararg is not None:
                all_args.append(node.args.vararg)
            if node.args.kwarg is not None:
                all_args.append(node.args.kwarg)
            for arg in all_args:
                if arg.arg == TARGET_NAME:
                    other_bindings += 1
        elif isinstance(node, ast.ClassDef) and node.name == TARGET_NAME:
            other_bindings += 1
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            if TARGET_NAME in node.names:
                other_bindings += 1
        elif match_as_cls is not None and isinstance(node, match_as_cls):
            if node.name == TARGET_NAME:
                other_bindings += 1
        elif match_star_cls is not None and isinstance(node, match_star_cls):
            if node.name == TARGET_NAME:
                other_bindings += 1
        elif match_mapping_cls is not None and isinstance(node, match_mapping_cls):
            if node.rest == TARGET_NAME:
                other_bindings += 1

    total_bindings = len(direct_assigns) + other_bindings
    if total_bindings == 0 and target_loads == 0:
        return "zero_assignments", None, None
    if target_loads > 0:
        return "unsupported_construct", None, None
    if other_bindings > 0:
        return "ambiguous_assignment", None, None
    if len(direct_assigns) > 1:
        return "multiple_assignments", None, None

    stmt = direct_assigns[0]
    star_stmt = top_level_star_imports[0] if top_level_star_imports else None
    if star_stmt is not None:
        star_end_lineno = getattr(star_stmt, "end_lineno", None)
        if star_end_lineno is None or star_end_lineno >= stmt.lineno:
            return "unsupported_construct", None, None
    if stmt.col_offset != 0:
        return "ambiguous_assignment", None, None

    end_lineno = getattr(stmt, "end_lineno", None)
    if end_lineno is None or stmt.lineno != end_lineno:
        return "multiline_assignment", None, None

    for other in tree.body:
        if other is stmt:
            continue
        other_end = getattr(other, "end_lineno", other.lineno)
        if other.lineno <= stmt.lineno <= other_end:
            return "ambiguous_assignment", None, None

    try:
        orig_val = ast.literal_eval(stmt.value)
    except (ValueError, SyntaxError, TypeError):
        return "non_literal_original", None, None

    if type(orig_val) not in (list, tuple, set) or not all(
        type(item) is str for item in orig_val
    ):
        return "non_literal_original", None, None

    return "ok", stmt, star_stmt


def _validate_whole_ast(raw_bytes: bytes) -> tuple[str, ast.Assign | None]:
    """Two-result wrapper used only for the candidate re-check.

    Does NOT enforce the tokenizer logical-line or semicolon checks.
    New callers must use ``_validate_whole_ast_with_star`` (plus the
    logical-line checks in ``_build_and_verify_candidate``).
    """
    status, stmt, _ = _validate_whole_ast_with_star(raw_bytes)
    return status, stmt


def _build_and_verify_candidate(
    raw_bytes: bytes,
    senders: list[str],
    deadline: float | None = None,
) -> tuple[str, bytes | None]:
    phys_lines = _split_physical_lines(raw_bytes)
    status, stmt, star_stmt = _validate_whole_ast_with_star(raw_bytes)
    if status != "ok" or stmt is None:
        return status, None

    target_lineno = stmt.lineno

    try:
        tokens = list(tokenize.tokenize(_normalized_readline(phys_lines)))
    except (tokenize.TokenError, IndentationError, SyntaxError, UnicodeDecodeError):
        return "syntax_error", None

    logical_lines: list[list[tokenize.TokenInfo]] = []
    current_line: list[tokenize.TokenInfo] = []
    for tok in tokens:
        if tok.type in (tokenize.ENCODING, tokenize.ENDMARKER):
            continue
        current_line.append(tok)
        if tok.type == tokenize.NEWLINE:
            logical_lines.append(current_line)
            current_line = []
    if current_line:
        logical_lines.append(current_line)

    assign_line_idx: int | None = None
    star_line_idx: int | None = None
    for idx, lline in enumerate(logical_lines):
        for tok in lline:
            if (
                assign_line_idx is None
                and tok.type == tokenize.NAME
                and tok.string == TARGET_NAME
                and tok.start == (target_lineno, 0)
            ):
                assign_line_idx = idx
            if (
                star_stmt is not None
                and star_line_idx is None
                and tok.type == tokenize.NAME
                and tok.string == "from"
                and tok.start == (star_stmt.lineno, 0)
            ):
                star_line_idx = idx

    if assign_line_idx is None:
        return "ambiguous_assignment", None

    if star_stmt is not None:
        if star_line_idx is None or star_line_idx >= assign_line_idx:
            return "unsupported_construct", None
        star_lline = logical_lines[star_line_idx]
        if any(tok.type == tokenize.OP and tok.string == ";" for tok in star_lline):
            return "unsupported_construct", None

    assign_lline = logical_lines[assign_line_idx]
    if any(tok.type == tokenize.OP and tok.string == ";" for tok in assign_lline):
        return "ambiguous_assignment", None

    line_tokens = [
        tok
        for tok in tokens
        if tok.type not in (tokenize.ENCODING, tokenize.ENDMARKER)
        and tok.start[0] == target_lineno
    ]

    name_tok: tokenize.TokenInfo | None = None
    eq_idx: int | None = None
    for idx, tok in enumerate(line_tokens):
        if tok.type == tokenize.NAME and tok.string == TARGET_NAME and tok.start[1] == 0:
            name_tok = tok
        elif name_tok is not None and tok.type == tokenize.OP and tok.string == "=":
            eq_idx = idx
            break

    if name_tok is None or eq_idx is None:
        return "ambiguous_assignment", None

    value_tokens: list[tokenize.TokenInfo] = []
    for tok in line_tokens[eq_idx + 1 :]:
        if tok.type in (tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.ENDMARKER):
            break
        value_tokens.append(tok)

    if not value_tokens:
        return "syntax_error", None

    if target_lineno < 1 or target_lineno > len(phys_lines):
        return "syntax_error", None

    orig_phys = phys_lines[target_lineno - 1]
    orig_body, orig_ending = _split_line_ending(orig_phys)

    bom_prefix = b""
    if target_lineno == 1 and orig_body.startswith(UTF8_BOM):
        bom_prefix = UTF8_BOM
        orig_body = orig_body[len(UTF8_BOM) :]

    orig_line_str = orig_body.decode("utf-8")

    # Verify token character offsets match the exact same decoded representation.
    first_tok = value_tokens[0]
    last_tok = value_tokens[-1]
    if orig_line_str[name_tok.start[1] : name_tok.end[1]] != name_tok.string:
        return "syntax_error", None
    if orig_line_str[first_tok.start[1] : first_tok.end[1]] != first_tok.string:
        return "syntax_error", None
    if orig_line_str[last_tok.start[1] : last_tok.end[1]] != last_tok.string:
        return "syntax_error", None

    val_start_col = first_tok.start[1]
    val_end_col = last_tok.end[1]

    replacement_literal = json.dumps(senders, ensure_ascii=True)
    new_line_str = (
        orig_line_str[:val_start_col] + replacement_literal + orig_line_str[val_end_col:]
    )
    new_phys = bom_prefix + new_line_str.encode("utf-8") + orig_ending

    candidate_lines = list(phys_lines)
    candidate_lines[target_lineno - 1] = new_phys
    candidate_bytes = b"".join(candidate_lines)

    # Re-validate candidate bytes with the exact same byte-based AST validator.
    cand_status, cand_stmt = _validate_whole_ast(candidate_bytes)
    if cand_status != "ok" or cand_stmt is None:
        return "candidate_mismatch", None

    try:
        parsed_val = ast.literal_eval(cand_stmt.value)
    except (ValueError, SyntaxError, TypeError):
        return "candidate_mismatch", None

    if (
        type(parsed_val) is not list
        or not all(type(item) is str for item in parsed_val)
        or parsed_val != senders
    ):
        return "candidate_mismatch", None

    cand_phys_lines = _split_physical_lines(candidate_bytes)
    if len(cand_phys_lines) != len(phys_lines):
        return "candidate_mismatch", None
    for idx, (orig_l, cand_l) in enumerate(zip(phys_lines, cand_phys_lines)):
        if idx != target_lineno - 1 and orig_l != cand_l:
            return "candidate_mismatch", None

    # Syntax-check candidate without executing it.
    compile_timeout = 30.0
    if deadline is not None:
        rem = _remaining(deadline)
        if rem <= 0:
            return "deadline_exceeded", None
        compile_timeout = min(30.0, rem)
    tmp_dir = tempfile.mkdtemp(prefix="iredapd-check.")
    try:
        os.chmod(tmp_dir, 0o700)
        tmp_settings = os.path.join(tmp_dir, "settings.py")
        fd = os.open(tmp_settings, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(candidate_bytes)
            fh.flush()
        try:
            res = subprocess.run(
                [sys.executable, "-m", "py_compile", tmp_settings],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=compile_timeout,
                check=False,
            )
        except (subprocess.TimeoutExpired, OSError):
            return "py_compile_failed", None
        if res.returncode != 0:
            return "py_compile_failed", None
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    return "ok", candidate_bytes


def _inspect_target_fd(settings_path: str) -> dict[str, Any]:
    """Open target once via O_RDONLY|O_CLOEXEC, fstat, hash, and re-verify name."""
    real_path = os.path.realpath(settings_path)
    fd = os.open(real_path, os.O_RDONLY | os.O_CLOEXEC)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise OSError(errno.EINVAL, "Not a regular file")
        hasher = hashlib.sha256()
        chunks: list[bytes] = []
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            hasher.update(chunk)
            chunks.append(chunk)
        data = b"".join(chunks)
    finally:
        os.close(fd)

    real_path_after = os.path.realpath(settings_path)
    st_after = os.stat(real_path_after)
    if (
        real_path_after != real_path
        or st_after.st_dev != st.st_dev
        or st_after.st_ino != st.st_ino
    ):
        raise OSError(errno.EAGAIN, "Target identity changed during inspection")

    return {
        "real_path": real_path,
        "st_dev": st.st_dev,
        "st_ino": st.st_ino,
        "st_size": st.st_size,
        "st_mtime_ns": st.st_mtime_ns,
        "uid": st.st_uid,
        "gid": st.st_gid,
        "mode": stat.S_IMODE(st.st_mode),
        "sha256": hasher.hexdigest(),
        "bytes": data,
    }


def _snapshot_matches(info: dict[str, Any], snap: dict[str, Any]) -> bool:
    return (
        info["real_path"] == snap["real_path"]
        and info["st_dev"] == int(snap["st_dev"])
        and info["st_ino"] == int(snap["st_ino"])
        and info["st_size"] == int(snap["st_size"])
        and info["st_mtime_ns"] == int(snap["st_mtime_ns"])
        and info["uid"] == int(snap["uid"])
        and info["gid"] == int(snap["gid"])
        and info["mode"] == int(snap["mode"])
        and info["sha256"] == snap["orig_sha256"]
    )


def _remove_stale_pycache(paths: list[str]) -> tuple[bool, str | None]:
    """Remove __pycache__/<module>.*.pyc for configured and resolved paths.

    Deduplicates identical ``(pycache_dir, stem)`` entries, uses ``lstat``,
    unlinks regular files only (never following links), and fsyncs each cache
    directory where files were removed.

    Returns ``(regular_unlink_failed, warning)``. Symlinked cache directories
    or symlinked cache entries set ``warning`` without setting
    ``regular_unlink_failed`` (timestamp-based staleness is blocked by the
    mtime shift). Failing to unlink a REGULAR ``.pyc`` sets both.
    """
    seen: set[tuple[str, str]] = set()
    had_warning = False
    regular_unlink_failed = False
    for path in paths:
        parent = os.path.dirname(path)
        stem, _ = os.path.splitext(os.path.basename(path))
        if not stem:
            continue
        pycache_dir = os.path.join(parent, "__pycache__")
        key = (pycache_dir, stem)
        if key in seen:
            continue
        seen.add(key)
        try:
            try:
                dir_st = os.lstat(pycache_dir)
            except FileNotFoundError:
                continue
            if not stat.S_ISDIR(dir_st.st_mode):
                had_warning = True
                continue
            prefix = f"{stem}."
            removed = False
            for name in os.listdir(pycache_dir):
                if not (name.startswith(prefix) and name.endswith(".pyc")):
                    continue
                full_path = os.path.join(pycache_dir, name)
                try:
                    st = os.lstat(full_path)
                except FileNotFoundError:
                    continue
                except OSError:
                    had_warning = True
                    continue
                if not stat.S_ISREG(st.st_mode):
                    had_warning = True
                    continue
                try:
                    _run_test_hook("unlink_regular_pyc")
                    os.unlink(full_path)
                    removed = True
                except FileNotFoundError:
                    continue
                except OSError:
                    had_warning = True
                    regular_unlink_failed = True
            if removed:
                _fsync_dir(pycache_dir)
        except OSError:
            had_warning = True
    return regular_unlink_failed, ("pycache_cleanup_failed" if had_warning else None)


def _query_unit(service_name: str, deadline: float) -> dict[str, Any]:
    env = dict(os.environ)
    env["LC_ALL"] = "C"
    try:
        res = subprocess.run(
            [
                "systemctl",
                "show",
                "-p",
                "LoadState,ActiveState,SubState,InvocationID",
                f"{service_name}.service",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            env=env,
            timeout=_subproc_timeout(deadline, PROBE_CMD_TIMEOUT),
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError):
        return {
            "ok": False,
            "rc": -1,
            "load_state": "",
            "active_state": "",
            "sub_state": "",
            "invocation_id": "",
        }

    props: dict[str, str] = {}
    if res.returncode == 0:
        for line in res.stdout.splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                props[k.strip()] = v.strip()

    load_state = props.get("LoadState", "")
    active_state = props.get("ActiveState", "")
    ok = (
        res.returncode == 0
        and load_state == "loaded"
        and active_state in RECOGNIZED_ACTIVE_STATES
    )
    return {
        "ok": ok,
        "rc": res.returncode,
        "load_state": load_state,
        "active_state": active_state,
        "sub_state": props.get("SubState", ""),
        "invocation_id": props.get("InvocationID", ""),
    }


def _check_sustained_health(
    service_name: str,
    checks: int,
    interval: int,
    deadline: float,
) -> bool:
    expected_invocation_id: str | None = None
    for idx in range(checks):
        if _remaining(deadline) <= 0:
            return False
        unit = _query_unit(service_name, deadline)
        if not unit["ok"] or unit["active_state"] != "active":
            return False
        inv_id = unit["invocation_id"]
        if not inv_id:
            return False
        if expected_invocation_id is None:
            expected_invocation_id = inv_id
        elif inv_id != expected_invocation_id:
            return False
        try:
            res = subprocess.run(
                ["systemctl", "is-active", service_name],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=_subproc_timeout(deadline, PROBE_CMD_TIMEOUT),
                check=False,
            )
        except (subprocess.TimeoutExpired, OSError):
            return False
        if res.returncode != 0 or res.stdout.strip() != "active":
            return False
        if idx < checks - 1:
            if _remaining(deadline) <= interval:
                return False
            time.sleep(interval)
    return True


def _restart_service(
    service_name: str,
    deadline: float,
    reset_failed: bool = False,
) -> tuple[bool, int | None]:
    reset_failed_rc: int | None = None
    if reset_failed:
        try:
            rf = subprocess.run(
                ["systemctl", "reset-failed", service_name],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=_subproc_timeout(deadline, RESET_FAILED_TIMEOUT),
                check=False,
            )
            reset_failed_rc = rf.returncode
        except (subprocess.TimeoutExpired, OSError):
            reset_failed_rc = -1
    try:
        res = subprocess.run(
            ["systemctl", "restart", service_name],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=_subproc_timeout(deadline, RESTART_TIMEOUT),
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError):
        return False, reset_failed_rc
    return res.returncode == 0, reset_failed_rc


def _list_regular_backups(
    backup_dir: str,
    collect_errors: bool = False,
) -> tuple[list[tuple[int, str]], bool]:
    entries: list[tuple[int, str]] = []
    had_error = False
    for name in os.listdir(backup_dir):
        match = BACKUP_RE.match(name)
        if not match:
            continue
        full_path = os.path.join(backup_dir, name)
        try:
            if collect_errors:
                _run_test_hook("prune_backup_lstat")
            st = os.lstat(full_path)
        except FileNotFoundError:
            continue
        except OSError:
            if not collect_errors:
                raise
            had_error = True
            continue
        if not stat.S_ISREG(st.st_mode):
            continue
        entries.append((int(match.group(1)), name))
    return entries, had_error


def _publish_backup(backup_dir: str, orig_bytes: bytes) -> str:
    existing, _ = _list_regular_backups(backup_dir, collect_errors=False)
    max_existing = max((suffix for suffix, _ in existing), default=0)
    suffix = max(int(time.time()), max_existing + 1 if max_existing > 0 else 0)
    if suffix < 1_000_000_000:
        suffix = 1_000_000_000
    if suffix > MAX_BACKUP_SUFFIX:
        raise _BackupOverflowError("Backup suffix would exceed 20 digits")

    fd, tmp_path = tempfile.mkstemp(prefix=".settings.py.bak.tmp.", dir=backup_dir)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(orig_bytes)
            fh.flush()
            os.fsync(fh.fileno())
            os.fchown(fh.fileno(), 0, 0)
            os.fchmod(fh.fileno(), 0o600)
            os.fsync(fh.fileno())
        while True:
            if suffix > MAX_BACKUP_SUFFIX:
                raise _BackupOverflowError("Backup suffix would exceed 20 digits")
            backup_name = f"settings.py.{suffix}"
            final_path = os.path.join(backup_dir, backup_name)
            try:
                os.link(tmp_path, final_path)
                break
            except OSError as exc:
                if exc.errno == errno.EEXIST:
                    suffix += 1
                    continue
                raise
        os.unlink(tmp_path)
        _fsync_dir(backup_dir)
        return backup_name
    except Exception:
        _unlink_quiet(tmp_path)
        raise


def _prune_backups(backup_dir: str, retain: int, keep_name: str) -> str | None:
    """Keep ``retain`` TOTAL regular backups including ``keep_name``."""
    had_error = False
    try:
        entries, list_err = _list_regular_backups(backup_dir, collect_errors=True)
        if list_err:
            had_error = True
        others = [(suffix, name) for suffix, name in entries if name != keep_name]
        others.sort(key=lambda item: item[0], reverse=True)
        keep_others = max(0, retain - 1)
        removed = False
        for _, name in others[keep_others:]:
            full_path = os.path.join(backup_dir, name)
            try:
                st = os.lstat(full_path)
            except FileNotFoundError:
                continue
            except OSError:
                had_error = True
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            try:
                os.unlink(full_path)
                removed = True
            except FileNotFoundError:
                continue
            except OSError:
                had_error = True
        if removed:
            _fsync_dir(backup_dir)
    except OSError:
        had_error = True
    return "backup_prune_failed" if had_error else None


def _acquire_lock_with_deadline(lock_fd: int, deadline: float) -> bool:
    while True:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            rem = _remaining(deadline)
            if rem <= 0:
                return False
            time.sleep(min(0.1, rem))


def _mode_plan(payload: dict[str, Any]) -> None:
    settings_path: str = payload["settings_path"]
    service_name: str = payload["service_name"]
    backup_dir: str = payload["backup_dir"]
    senders: list[str] = payload["senders"]
    allow_inactive_start: bool = bool(payload["allow_inactive_start"])
    total_deadline: float = float(payload.get("total_deadline", DEFAULT_TOTAL_DEADLINE))
    deadline = time.monotonic() + total_deadline

    pending_path = os.path.join(backup_dir, PENDING_FILENAME)
    if _path_exists_lstat(pending_path):
        _emit({"status": "pending_state_exists"})
        return

    try:
        info = _inspect_target_fd(settings_path)
    except OSError:
        _emit({"status": "concurrent_modification"})
        return

    build_status, candidate_bytes = _build_and_verify_candidate(
        info["bytes"], senders, deadline=deadline
    )
    if build_status != "ok" or candidate_bytes is None:
        _emit({"status": build_status})
        return

    candidate_sha256 = _sha256_bytes(candidate_bytes)
    unit = _query_unit(service_name, deadline)
    if not unit["ok"]:
        _emit({"status": "service_query_failed"})
        return

    service_active = unit["active_state"] == "active"
    if service_active and not unit["invocation_id"]:
        _emit({"status": "service_no_invocation_id"})
        return
    file_changed = candidate_bytes != info["bytes"]

    if not service_active and not allow_inactive_start:
        _emit({"status": "service_inactive_baseline"})
        return

    _emit(
        {
            "status": "ok",
            "file_changed": file_changed,
            "service_active": service_active,
            "snapshot": {
                "real_path": info["real_path"],
                "st_dev": info["st_dev"],
                "st_ino": info["st_ino"],
                "st_size": info["st_size"],
                "st_mtime_ns": info["st_mtime_ns"],
                "uid": info["uid"],
                "gid": info["gid"],
                "mode": info["mode"],
                "orig_sha256": info["sha256"],
            },
            "candidate_sha256": candidate_sha256,
        }
    )


def _mode_apply(payload: dict[str, Any]) -> None:
    settings_path: str = payload["settings_path"]
    service_name: str = payload["service_name"]
    backup_dir: str = payload["backup_dir"]
    backup_retain: int = int(payload["backup_retain"])
    senders: list[str] = payload["senders"]
    allow_inactive_start: bool = bool(payload["allow_inactive_start"])
    health_checks: int = int(payload["health_checks"])
    health_interval: int = int(payload["health_interval"])
    total_deadline: float = float(payload.get("total_deadline", DEFAULT_TOTAL_DEADLINE))
    snap: dict[str, Any] = payload["snapshot"]
    expected_candidate_sha256: str = payload["candidate_sha256"]

    deadline = time.monotonic() + total_deadline
    recovery_reserve = (
        RESET_FAILED_TIMEOUT
        + RESTART_TIMEOUT
        + float((health_checks - 1) * health_interval)
        + 15.0
    )
    forward_deadline = (
        deadline - recovery_reserve if total_deadline > recovery_reserve + 5.0 else deadline
    )

    created_backup_dir = not os.path.isdir(backup_dir)
    os.makedirs(backup_dir, mode=0o700, exist_ok=True)
    os.chown(backup_dir, 0, 0)
    os.chmod(backup_dir, 0o700)
    if created_backup_dir:
        _fsync_dir(os.path.dirname(os.path.abspath(backup_dir)))

    lock_path = os.path.join(backup_dir, LOCK_FILENAME)
    lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        os.fchown(lock_fd, 0, 0)
        os.fchmod(lock_fd, 0o600)
        if not _acquire_lock_with_deadline(lock_fd, forward_deadline):
            _emit({"status": "lock_timeout", "changed": False})
            return

        pending_path = os.path.join(backup_dir, PENDING_FILENAME)
        if _path_exists_lstat(pending_path):
            _emit({"status": "pending_state_exists", "changed": False})
            return

        try:
            cur_info = _inspect_target_fd(settings_path)
        except OSError:
            _emit({"status": "concurrent_modification", "changed": False})
            return

        if not _snapshot_matches(cur_info, snap):
            _emit({"status": "concurrent_modification", "changed": False})
            return

        unit = _query_unit(service_name, forward_deadline)
        if not unit["ok"]:
            _emit({"status": "service_query_failed", "changed": False})
            return

        service_active = unit["active_state"] == "active"
        if not service_active and not allow_inactive_start:
            _emit({"status": "service_inactive_baseline", "changed": False})
            return
        if service_active and not unit["invocation_id"]:
            _emit({"status": "service_no_invocation_id", "changed": False})
            return

        build_status, candidate_bytes = _build_and_verify_candidate(
            cur_info["bytes"], senders, deadline=forward_deadline
        )
        if build_status != "ok" or candidate_bytes is None:
            _emit({"status": build_status, "changed": False})
            return

        candidate_sha256 = _sha256_bytes(candidate_bytes)
        if candidate_sha256 != expected_candidate_sha256:
            _emit({"status": "concurrent_modification", "changed": False})
            return

        file_changed = candidate_bytes != cur_info["bytes"]
        if not file_changed:
            _emit(
                {
                    "status": "ok",
                    "changed": False,
                    "file_updated": False,
                    "restarted": False,
                    "backup_name": None,
                }
            )
            return

        cur_real_path: str = cur_info["real_path"]
        orig_uid: int = cur_info["uid"]
        orig_gid: int = cur_info["gid"]
        orig_mode: int = cur_info["mode"]
        orig_sha256: str = cur_info["sha256"]
        target_dir = os.path.dirname(cur_real_path)

        # Stage candidate first (mode 0600 until fchown/fchmod to original).
        # Shift mtime forward by at least 2s so timestamp-based .pyc files for
        # the original source can never match the installed candidate.
        cand_mtime_ns = max(time.time_ns(), cur_info["st_mtime_ns"] + 2_000_000_000)
        staged_path: str | None = None
        try:
            staged_path = _stage_temp_file(
                target_dir,
                candidate_bytes,
                orig_uid,
                orig_gid,
                orig_mode,
                ".settings.py.",
                mtime_ns=cand_mtime_ns,
            )
        except Exception:
            _emit({"status": "write_failed_nothing_installed", "changed": False})
            return

        # Publish durable backup before pending marker or rename.
        try:
            backup_name = _publish_backup(backup_dir, cur_info["bytes"])
            backup_path = os.path.join(backup_dir, backup_name)
        except _BackupOverflowError:
            _unlink_quiet(staged_path)
            _emit({"status": "backup_suffix_overflow", "changed": False})
            return
        except Exception:
            _unlink_quiet(staged_path)
            _emit({"status": "backup_failed", "changed": False})
            return

        # Publish pending marker before forward rename, separating dir fsync errors.
        pending_bytes = json.dumps(
            {
                "candidate_sha256": candidate_sha256,
                "orig_sha256": orig_sha256,
                "backup_name": backup_name,
                "timestamp": int(time.time()),
            }
        ).encode("utf-8")
        pending_tmp: str | None = None
        try:
            pending_tmp = _stage_temp_file(
                backup_dir,
                pending_bytes,
                0,
                0,
                0o600,
                ".iredapd.pending.tmp.",
            )
            os.replace(pending_tmp, pending_path)
            pending_tmp = None
        except Exception:
            _unlink_quiet(pending_tmp)
            _unlink_quiet(staged_path)
            _emit({"status": "backup_failed", "changed": False})
            return
        try:
            _run_test_hook("after_pending_replace_fsync")
            _fsync_dir(backup_dir)
        except Exception:
            _unlink_quiet(staged_path)
            _emit({"status": "pending_publish_uncertain", "changed": False})
            return

        # Re-verify target identity, metadata, and digest immediately before rename.
        try:
            _run_test_hook("before_forward_rename")
            pre_rename_info = _inspect_target_fd(settings_path)
        except Exception:
            _unlink_quiet(staged_path)
            if not _clear_pending_marker(pending_path):
                _emit({"status": "pending_cleanup_uncertain", "changed": False})
                return
            _emit({"status": "write_failed_nothing_installed", "changed": False})
            return

        if not _snapshot_matches(pre_rename_info, snap):
            _unlink_quiet(staged_path)
            if not _clear_pending_marker(pending_path):
                _emit({"status": "pending_cleanup_uncertain", "changed": False})
                return
            _emit({"status": "concurrent_modification", "changed": False})
            return

        if _remaining(forward_deadline) <= 0:
            _unlink_quiet(staged_path)
            if not _clear_pending_marker(pending_path):
                _emit({"status": "pending_cleanup_uncertain", "changed": False})
                return
            _emit({"status": "write_failed_nothing_installed", "changed": False})
            return

        # --- Commit boundary: from os.replace onward keep marker & backup on any error ---
        try:
            os.replace(staged_path, cur_real_path)
            staged_path = None
            _run_test_hook("after_replace_fsync")
            _fsync_dir(target_dir)
            post_info = _inspect_target_fd(settings_path)
            if (
                post_info["real_path"] != cur_real_path
                or post_info["sha256"] != candidate_sha256
                or post_info["uid"] != orig_uid
                or post_info["gid"] != orig_gid
                or post_info["mode"] != orig_mode
                or (post_info["st_mtime_ns"] // 1_000_000_000)
                == (cur_info["st_mtime_ns"] // 1_000_000_000)
            ):
                _emit({"status": "commit_uncertain", "changed": True})
                return
        except Exception:
            _unlink_quiet(staged_path)
            _emit({"status": "commit_uncertain", "changed": True})
            return

        installed_snap: dict[str, Any] = {
            "real_path": post_info["real_path"],
            "st_dev": post_info["st_dev"],
            "st_ino": post_info["st_ino"],
            "st_size": post_info["st_size"],
            "st_mtime_ns": post_info["st_mtime_ns"],
            "uid": post_info["uid"],
            "gid": post_info["gid"],
            "mode": post_info["mode"],
            "orig_sha256": post_info["sha256"],
        }
        cache_paths = [os.path.abspath(settings_path), cur_real_path]
        regular_pyc_failed, pycache_warning = _remove_stale_pycache(cache_paths)
        if regular_pyc_failed:
            _emit(
                {
                    "status": "commit_uncertain",
                    "reason": "pycache_unlink_failed",
                    "changed": True,
                }
            )
            return

        if _remaining(forward_deadline) <= 0:
            restarted_ok = False
        else:
            restarted_ok, _ = _restart_service(
                service_name, forward_deadline, reset_failed=False
            )
        healthy = (
            _check_sustained_health(
                service_name, health_checks, health_interval, forward_deadline
            )
            if restarted_ok
            else False
        )

        if healthy:
            if not _clear_pending_marker(pending_path):
                _emit({"status": "pending_cleanup_uncertain", "changed": True})
                return
            prune_warning = _prune_backups(backup_dir, backup_retain, backup_name)
            result: dict[str, Any] = {
                "status": "ok",
                "changed": True,
                "file_updated": True,
                "restarted": True,
                "backup_name": backup_name,
            }
            if pycache_warning:
                result["pycache_warning"] = pycache_warning
            if prune_warning:
                result["prune_warning"] = prune_warning
            _emit(result)
            return

        # Guarded rollback requires sufficient remaining deadline.
        if _remaining(deadline) <= 5.0:
            _emit({"status": "commit_uncertain", "changed": True})
            return

        try:
            bak_lstat = os.lstat(backup_path)
            if not stat.S_ISREG(bak_lstat.st_mode):
                _emit({"status": "rollback_conflict", "changed": True})
                return
            with open(backup_path, "rb") as bfh:
                bak_bytes = bfh.read()
        except OSError:
            _emit({"status": "rollback_conflict", "changed": True})
            return

        if _sha256_bytes(bak_bytes) != orig_sha256:
            _emit({"status": "rollback_conflict", "changed": True})
            return

        # Stage restore temp first with the original pre-run mtime (which
        # differs in whole seconds from the candidate's shifted mtime).
        restore_tmp: str | None = None
        try:
            restore_tmp = _stage_temp_file(
                target_dir,
                bak_bytes,
                orig_uid,
                orig_gid,
                orig_mode,
                ".settings.py.restore.",
                mtime_ns=cur_info["st_mtime_ns"],
            )
        except Exception:
            _emit({"status": "rollback_restore_failed", "changed": True})
            return

        try:
            _run_test_hook("before_rollback_rename")
            bak_lstat_re = os.lstat(backup_path)
            if not stat.S_ISREG(bak_lstat_re.st_mode):
                _unlink_quiet(restore_tmp)
                _emit({"status": "rollback_conflict", "changed": True})
                return
            with open(backup_path, "rb") as bfh:
                bak_bytes_re = bfh.read()
            if _sha256_bytes(bak_bytes_re) != orig_sha256:
                _unlink_quiet(restore_tmp)
                _emit({"status": "rollback_conflict", "changed": True})
                return
            now_info = _inspect_target_fd(settings_path)
        except Exception:
            _unlink_quiet(restore_tmp)
            _emit({"status": "rollback_conflict", "changed": True})
            return

        if not _snapshot_matches(now_info, installed_snap):
            _unlink_quiet(restore_tmp)
            _emit({"status": "rollback_conflict", "changed": True})
            return

        try:
            os.replace(restore_tmp, cur_real_path)
            restore_tmp = None
            _fsync_dir(target_dir)
            rb_post_info = _inspect_target_fd(settings_path)
            if (
                rb_post_info["real_path"] != cur_real_path
                or rb_post_info["sha256"] != orig_sha256
                or (rb_post_info["st_mtime_ns"] // 1_000_000_000)
                == (installed_snap["st_mtime_ns"] // 1_000_000_000)
            ):
                _emit({"status": "rollback_restore_failed", "changed": True})
                return
        except Exception:
            _unlink_quiet(restore_tmp)
            _emit({"status": "rollback_restore_failed", "changed": True})
            return

        rb_regular_pyc_failed, rb_pycache_warning = _remove_stale_pycache(cache_paths)
        if rb_regular_pyc_failed:
            _emit(
                {
                    "status": "commit_uncertain",
                    "reason": "pycache_unlink_failed",
                    "changed": True,
                }
            )
            return
        recovery_restart_ok, reset_failed_rc = _restart_service(
            service_name, deadline, reset_failed=True
        )
        recovery_healthy = (
            _check_sustained_health(
                service_name, health_checks, health_interval, deadline
            )
            if recovery_restart_ok
            else False
        )
        if recovery_healthy:
            if not _clear_pending_marker(pending_path):
                _emit({"status": "pending_cleanup_uncertain", "changed": True})
                return
            rb_result: dict[str, Any] = {
                "status": "rolled_back_active",
                "changed": True,
                "reset_failed_rc": reset_failed_rc,
            }
            if rb_pycache_warning or pycache_warning:
                rb_result["pycache_warning"] = rb_pycache_warning or pycache_warning
            _emit(rb_result)
            return

        fail_result: dict[str, Any] = {
            "status": "rollback_restart_failed",
            "changed": True,
            "reset_failed_rc": reset_failed_rc,
        }
        if rb_pycache_warning or pycache_warning:
            fail_result["pycache_warning"] = rb_pycache_warning or pycache_warning
        _emit(fail_result)
    finally:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        except OSError:
            pass
        os.close(lock_fd)


def main() -> None:
    def _on_signal(signum: int, _frame: Any) -> None:
        raise _SignalAbort(signum)

    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)

    try:
        payload = json.load(sys.stdin)
        mode = payload.get("mode")
        if mode == "plan":
            _mode_plan(payload)
        elif mode == "apply":
            _mode_apply(payload)
        else:
            _emit({"status": "invalid_mode"})
            sys.exit(2)
    except _SignalAbort as sig_exc:
        sys.exit(128 + sig_exc.signum)


if __name__ == "__main__":
    main()
