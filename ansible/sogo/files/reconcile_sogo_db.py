#!/usr/bin/env python3
"""Idempotently reconcile the local SOGo MariaDB database, user, and view.

Requires MariaDB (uses MariaDB-specific ADD COLUMN IF NOT EXISTS syntax).
Reads JSON configuration (including credentials) from stdin — or from the
SOGO_RECONCILE_CONFIG environment variable when --config-env is passed (used in
--check mode so the controller script can be streamed on stdin). No secret ever
appears on the command line. Uses only the Python stdlib and invokes the local
`mariadb` (or `mysql`) CLI with a short-lived mode-0600 defaults file passed via
exclusive `--defaults-file=` inside /run (or system temp if /run is unavailable),
avoiding any dependency on community.mysql or PyMySQL and preventing /root/.my.cnf
from overriding credentials.

Outputs a single JSON line: {"changed": bool, "changes": [...]}.
Never prints passwords, hashes, or mailbox email addresses.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Dict, List, Optional, Tuple

IDENT_RE = re.compile(r"^[A-Za-z0-9_]+$")
PHP_ASSIGN_RE = re.compile(r"^\s*\$(clientdb_(?:host|user|password))\s*=\s*(.*)$")
SOGO_USER_HOSTS = ("127.0.0.1", "localhost")


def die(msg: str) -> None:
    print(json.dumps({"changed": False, "error": msg}))
    sys.exit(1)


def validate_ident(name: str, label: str) -> str:
    if not isinstance(name, str) or not IDENT_RE.match(name):
        die(f"invalid SQL identifier for {label}")
    return name


def sql_str(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace("'", "\\'")
    return f"'{escaped}'"


def find_mysql_bin() -> str:
    for candidate in ("mariadb", "mysql"):
        path = shutil.which(candidate)
        if path:
            return path
    die("neither mariadb nor mysql client binary found")
    return ""  # unreachable


def parse_php_quoted_string(rhs: str) -> Optional[str]:
    """Parse a PHP single- or double-quoted literal ending in ';'."""
    s = rhs.strip()
    if len(s) < 2 or s[0] not in ("'", '"'):
        return None
    quote = s[0]
    out: List[str] = []
    i = 1
    while i < len(s):
        ch = s[i]
        if ch == "\\" and i + 1 < len(s):
            nxt = s[i + 1]
            if quote == "'":
                if nxt in ("'", "\\"):
                    out.append(nxt)
                else:
                    out.append("\\" + nxt)
            else:
                if nxt in ('"', "\\", "$"):
                    out.append(nxt)
                elif nxt == "n":
                    out.append("\n")
                elif nxt == "r":
                    out.append("\r")
                elif nxt == "t":
                    out.append("\t")
                else:
                    out.append("\\" + nxt)
            i += 2
            continue
        if ch == quote:
            rest = s[i + 1 :].lstrip()
            if rest.startswith(";"):
                return "".join(out)
            return None
        out.append(ch)
        i += 1
    return None


def parse_ispconfig_mysql_conf(path: str) -> Tuple[str, str, str]:
    if not os.path.isfile(path):
        die(f"ISPConfig mysql config not found: {path}")
    values: Dict[str, str] = {}
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            m = PHP_ASSIGN_RE.match(line)
            if m:
                parsed = parse_php_quoted_string(m.group(2))
                if parsed is not None:
                    values[m.group(1)] = parsed
    host = values.get("clientdb_host") or "127.0.0.1"
    user = values.get("clientdb_user") or ""
    password = values.get("clientdb_password") or ""
    if not user:
        die("could not read clientdb_user from ISPConfig mysql config")
    return host, user, password


def escape_opt_value(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )


def write_defaults_file(
    tmpdir: str,
    name: str,
    user: str,
    password: str,
    host: Optional[str],
    port: int,
    protocol: str,
) -> str:
    path = os.path.join(tmpdir, name)
    lines = [
        "[client]",
        f'user="{escape_opt_value(user)}"',
        f'password="{escape_opt_value(password)}"',
    ]
    if protocol == "TCP":
        lines.append("protocol=TCP")
        lines.append(f"host={host or '127.0.0.1'}")
        lines.append(f"port={port}")
    else:
        lines.append("protocol=SOCKET")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    return path


def run_sql(
    mysql_bin: str,
    defaults_file: str,
    sql: str,
    database: Optional[str] = None,
) -> subprocess.CompletedProcess:
    # --defaults-file MUST be first so MariaDB ignores /root/.my.cnf.
    cmd = [mysql_bin, f"--defaults-file={defaults_file}", "--batch", "--raw", "-N"]
    if database:
        cmd.append(database)
    return subprocess.run(
        cmd,
        input=sql,
        text=True,
        capture_output=True,
        check=False,
    )


def has_exact_sogo_grant(grants_output: str, db_name: str) -> bool:
    """Return True iff the account has ONLY USAGE on *.* and ALL PRIVILEGES on db_name.*."""
    target_db_re = re.compile(
        rf"^GRANT ALL PRIVILEGES ON (`?){re.escape(db_name)}\1\.\* TO ",
        re.IGNORECASE,
    )
    usage_re = re.compile(r"^GRANT USAGE ON \*\.\* TO ", re.IGNORECASE)
    has_target = False
    for raw_line in grants_output.splitlines():
        line = raw_line.strip().rstrip(";")
        if not line:
            continue
        upper = line.upper()
        if "WITH GRANT OPTION" in upper:
            return False
        if usage_re.match(line):
            continue
        if target_db_re.match(line):
            has_target = True
            continue
        # Any other grant (global privilege, other DB, table, role, proxy) is disallowed.
        return False
    return has_target


def normalize_view_def(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def inspect_deployed_view(
    mysql_bin: str, admin_cnf: str, db_name: str
) -> Optional[Tuple[str, str, bool, bool]]:
    """Return (def_hash, is_updatable, is_temptable, is_definer) or None if missing."""
    info = run_sql(
        mysql_bin,
        admin_cnf,
        "SELECT SECURITY_TYPE, IS_UPDATABLE FROM information_schema.VIEWS "
        f"WHERE TABLE_SCHEMA = {sql_str(db_name)} AND TABLE_NAME = 'sogo_users';",
    )
    if info.returncode != 0 or not info.stdout.strip():
        return None
    parts = info.stdout.strip().split("\t")
    if len(parts) < 2:
        return None
    sec_type, is_updatable = parts[0].upper(), parts[1].upper()

    show_res = run_sql(mysql_bin, admin_cnf, f"SHOW CREATE VIEW `{db_name}`.`sogo_users`;")
    if show_res.returncode != 0 or not show_res.stdout.strip():
        return None
    show_parts = show_res.stdout.strip().split("\t")
    if len(show_parts) < 2:
        return None
    create_sql = show_parts[1]
    upper_sql = create_sql.upper()
    is_temptable = "ALGORITHM=TEMPTABLE" in upper_sql
    is_definer = sec_type == "DEFINER" and "SQL SECURITY DEFINER" in upper_sql
    def_hash = hashlib.sha256(normalize_view_def(create_sql).encode("utf-8")).hexdigest()
    return def_hash, is_updatable, is_temptable, is_definer


def main() -> None:
    check_mode = "--check" in sys.argv[1:]
    config_env = "--config-env" in sys.argv[1:]
    raw_cfg = os.environ.get("SOGO_RECONCILE_CONFIG", "") if config_env else sys.stdin.read()
    if not raw_cfg.strip():
        die("empty configuration input")
    try:
        cfg = json.loads(raw_cfg)
    except json.JSONDecodeError:
        die("invalid JSON configuration")

    db_name = validate_ident(cfg.get("db_name", "sogo"), "db_name")
    db_user = validate_ident(cfg.get("db_user", "sogo"), "db_user")
    db_password = cfg.get("db_password", "")
    if not isinstance(db_password, str) or not re.match(r"^[A-Za-z0-9._~+=!-]+$", db_password):
        die("db_password must match safe character set [A-Za-z0-9._~+=!-]+")
    try:
        db_port = int(cfg.get("db_port", 3306))
        mail_server_id = int(cfg.get("mail_server_id", 2))
    except (TypeError, ValueError):
        die("db_port and mail_server_id must be valid integers")
    if not (1 <= db_port <= 65535) or mail_server_id <= 0:
        die("db_port must be 1..65535 and mail_server_id must be > 0")
    isp_db = validate_ident(cfg.get("ispconfig_db_name", "dbispconfig"), "ispconfig_db_name")
    admin_user = (cfg.get("admin_user") or "").strip()
    admin_password = cfg.get("admin_password") or ""
    admin_host = (cfg.get("db_host") or "127.0.0.1").strip()
    isp_mysql_conf = cfg.get("ispconfig_mysql_conf", "")

    if not admin_user:
        admin_host, admin_user, admin_password = parse_ispconfig_mysql_conf(isp_mysql_conf)

    admin_proto = "SOCKET" if admin_host == "localhost" else "TCP"
    mysql_bin = find_mysql_bin()

    view_select_sql = (
        "SELECT "
        "mu.email AS c_uid, "
        "mu.login AS c_name, "
        "mu.password AS c_password, "
        "COALESCE(NULLIF(mu.name, ''), mu.email) AS c_cn, "
        "mu.email AS mail "
        f"FROM `{isp_db}`.`mail_user` AS mu "
        f"INNER JOIN `{isp_db}`.`mail_domain` AS md "
        "ON md.domain = SUBSTRING_INDEX(mu.email, '@', -1) "
        "AND md.server_id = mu.server_id "
        "AND md.active = 'y' "
        f"WHERE mu.server_id = {mail_server_id} "
        "AND mu.postfix = 'y' "
        "AND mu.disableimap = 'n'"
    )
    spec_hash = hashlib.sha256(view_select_sql.encode("utf-8")).hexdigest()
    changes: List[str] = []

    tmp_base = "/run" if os.path.isdir("/run") and os.access("/run", os.W_OK) else None
    with tempfile.TemporaryDirectory(prefix="sogo-db-", dir=tmp_base) as tmpdir:
        admin_cnf = write_defaults_file(
            tmpdir, "admin.cnf", admin_user, admin_password, admin_host, db_port, admin_proto
        )
        sogo_tcp_cnf = write_defaults_file(
            tmpdir, "sogo_tcp.cnf", db_user, db_password, "127.0.0.1", db_port, "TCP"
        )
        sogo_sock_cnf = write_defaults_file(
            tmpdir, "sogo_sock.cnf", db_user, db_password, "localhost", db_port, "SOCKET"
        )

        # Verify admin connectivity and required ISPConfig source tables exist (fail closed).
        chk = run_sql(
            mysql_bin,
            admin_cnf,
            "SELECT COUNT(*) FROM information_schema.TABLES "
            f"WHERE TABLE_SCHEMA = {sql_str(isp_db)} "
            "AND TABLE_NAME IN ('mail_user', 'mail_domain');",
        )
        if chk.returncode != 0:
            die(f"failed to connect to MariaDB as admin (rc={chk.returncode})")
        if chk.stdout.strip() != "2":
            die(f"required tables mail_user and mail_domain not found in {isp_db}")

        # 1. Database existence
        db_chk = run_sql(
            mysql_bin,
            admin_cnf,
            "SELECT COUNT(*) FROM information_schema.SCHEMATA "
            f"WHERE SCHEMA_NAME = {sql_str(db_name)};",
        )
        db_exists = db_chk.returncode == 0 and db_chk.stdout.strip() == "1"
        if not db_exists:
            changes.append(f"create_database:{db_name}")
            if not check_mode:
                res = run_sql(
                    mysql_bin,
                    admin_cnf,
                    f"CREATE DATABASE `{db_name}` "
                    "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;",
                )
                if res.returncode != 0:
                    die(f"failed to create database {db_name} (rc={res.returncode})")
                db_exists = True

        # 2. Dedicated user accounts ('127.0.0.1' and 'localhost')
        for user_host in SOGO_USER_HOSTS:
            u_chk = run_sql(
                mysql_bin,
                admin_cnf,
                "SELECT COUNT(*) FROM mysql.user "
                f"WHERE User = {sql_str(db_user)} AND Host = {sql_str(user_host)};",
            )
            if u_chk.returncode != 0:
                die(f"failed to inspect mysql.user for {user_host} (rc={u_chk.returncode})")
            user_exists = u_chk.stdout.strip() == "1"

            if not user_exists:
                changes.append(f"create_user:{db_user}@{user_host}")
                if not check_mode:
                    res = run_sql(
                        mysql_bin,
                        admin_cnf,
                        f"CREATE USER '{db_user}'@'{user_host}' "
                        f"IDENTIFIED BY {sql_str(db_password)};",
                    )
                    if res.returncode != 0:
                        die(f"failed to create user {db_user}@{user_host} (rc={res.returncode})")
            else:
                test_cnf = sogo_tcp_cnf if user_host == "127.0.0.1" else sogo_sock_cnf
                login_chk = run_sql(mysql_bin, test_cnf, "SELECT 1;")
                if login_chk.returncode != 0:
                    changes.append(f"update_password:{db_user}@{user_host}")
                    if not check_mode:
                        res = run_sql(
                            mysql_bin,
                            admin_cnf,
                            f"ALTER USER '{db_user}'@'{user_host}' "
                            f"IDENTIFIED BY {sql_str(db_password)};",
                        )
                        if res.returncode != 0:
                            die(
                                f"failed to update password for {db_user}@{user_host} "
                                f"(rc={res.returncode})"
                            )

        # 3. Least-privilege grants (ONLY on sogo.*, never on dbispconfig.*)
        for user_host in SOGO_USER_HOSTS:
            needs_grant = True
            if not check_mode or (
                f"create_user:{db_user}@{user_host}" not in changes
            ):
                g_chk = run_sql(
                    mysql_bin,
                    admin_cnf,
                    f"SHOW GRANTS FOR '{db_user}'@'{user_host}';",
                )
                if g_chk.returncode == 0 and has_exact_sogo_grant(g_chk.stdout, db_name):
                    needs_grant = False
            if needs_grant:
                changes.append(f"grant_privileges:{db_user}@{user_host}")
                if not check_mode:
                    res = run_sql(
                        mysql_bin,
                        admin_cnf,
                        f"REVOKE ALL PRIVILEGES, GRANT OPTION FROM '{db_user}'@'{user_host}'; "
                        f"GRANT ALL PRIVILEGES ON `{db_name}`.* TO '{db_user}'@'{user_host}'; "
                        "FLUSH PRIVILEGES;",
                    )
                    if res.returncode != 0:
                        die(
                            f"failed to revoke/reconcile grants for {user_host} "
                            f"(rc={res.returncode})"
                        )

        # 4. Non-updatable SQL SECURITY DEFINER view sogo.sogo_users + actual-definition drift check
        stored_spec_hash = ""
        stored_def_hash = ""
        deployed = None
        if db_exists:
            deployed = inspect_deployed_view(mysql_bin, admin_cnf, db_name)
            m_chk = run_sql(
                mysql_bin,
                admin_cnf,
                "SELECT COUNT(*) FROM information_schema.TABLES "
                f"WHERE TABLE_SCHEMA = {sql_str(db_name)} AND TABLE_NAME = '_sogo_view_meta';",
            )
            if m_chk.returncode == 0 and m_chk.stdout.strip() == "1":
                h_res = run_sql(
                    mysql_bin,
                    admin_cnf,
                    f"SELECT spec_hash, def_hash FROM `{db_name}`.`_sogo_view_meta` "
                    "WHERE view_name = 'sogo_users';",
                )
                if h_res.returncode == 0 and h_res.stdout.strip():
                    h_parts = h_res.stdout.strip().split("\t")
                    if len(h_parts) == 2:
                        stored_spec_hash, stored_def_hash = h_parts

        view_in_sync = (
            deployed is not None
            and deployed[1] == "NO"
            and deployed[2] is True
            and deployed[3] is True
            and stored_spec_hash == spec_hash
            and stored_def_hash == deployed[0]
        )
        if not view_in_sync:
            changes.append(f"reconcile_view:{db_name}.sogo_users")
            if not check_mode:
                ddl = (
                    f"CREATE OR REPLACE ALGORITHM=TEMPTABLE SQL SECURITY DEFINER "
                    f"VIEW `{db_name}`.`sogo_users` AS {view_select_sql};"
                )
                res = run_sql(mysql_bin, admin_cnf, ddl)
                if res.returncode != 0:
                    die(f"failed to reconcile view {db_name}.sogo_users (rc={res.returncode})")

                deployed_after = inspect_deployed_view(mysql_bin, admin_cnf, db_name)
                if (
                    deployed_after is None
                    or deployed_after[1] != "NO"
                    or not deployed_after[2]
                    or not deployed_after[3]
                ):
                    die(f"view {db_name}.sogo_users failed non-updatable DEFINER verification")

                meta_ddl = (
                    f"CREATE TABLE IF NOT EXISTS `{db_name}`.`_sogo_view_meta` ("
                    "view_name VARCHAR(64) NOT NULL PRIMARY KEY, "
                    "spec_hash CHAR(64) NOT NULL, "
                    "def_hash CHAR(64) NOT NULL DEFAULT ''"
                    ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4; "
                    f"ALTER TABLE `{db_name}`.`_sogo_view_meta` "
                    "ADD COLUMN IF NOT EXISTS def_hash CHAR(64) NOT NULL DEFAULT ''; "
                    f"INSERT INTO `{db_name}`.`_sogo_view_meta` (view_name, spec_hash, def_hash) "
                    f"VALUES ('sogo_users', {sql_str(spec_hash)}, {sql_str(deployed_after[0])}) "
                    "ON DUPLICATE KEY UPDATE "
                    "spec_hash = VALUES(spec_hash), def_hash = VALUES(def_hash);"
                )
                m_res = run_sql(mysql_bin, admin_cnf, meta_ddl)
                if m_res.returncode != 0:
                    die(f"failed to update view metadata (rc={m_res.returncode})")

    print(json.dumps({"changed": bool(changes), "changes": changes}))


if __name__ == "__main__":
    main()
