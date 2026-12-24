# ansible/iredmail

Playbooks for deploying [iRedMail](https://www.iredmail.org/) (workstation-only) and managing iRedAPD login-mismatch sender exceptions via AWX.

## deploy

`ansible/iredmail/deploy/iredmail.yml` — one-off initial unattended iRedMail installer (workstation-only, never AWX).

### Usage

[TO-DO]

## iredapd

`ansible/iredmail/iredapd/playbook.yml` updates `ALLOWED_LOGIN_MISMATCH_SENDERS` in `/opt/iredapd/settings.py` on mail policy nodes, strictly **one node per launch** (`iredapd_max_nodes_per_run: 1`, `serial: 1`, `any_errors_fatal: true`, `job_slice_count: 1`). It runs through **AWX** (`iredapd-check` / `iredapd-apply`, admin-only, `ask_limit: true`, `start_at_task: ""` pinned, via `scripts/awx-run.py`), not from a workstation. Direct `--start-at-task` invocations are outside the AWX path (AWX pins `start_at_task` empty and the launcher does not pass it).

### Layout

- `ansible/iredmail/iredapd/ansible.cfg` — enables `host_group_vars, community.sops.sops`
- `ansible/iredmail/iredapd/inventory.yml` — `iredapd` group with opaque alias(es) only (no hostnames/FQDNs/IPs)
- `ansible/iredmail/iredapd/group_vars/iredapd.yml` — non-secret defaults and 1Password item coordinates
- `ansible/iredmail/iredapd/playbook.yml` — Play 1 pre-connection guard + Play 2 guard assertions (including gated `setup`), live hostname guard, single 1Password Connect lookup, and task import
- `ansible/iredmail/iredapd/files/iredapd_settings_tool.py` — stdlib-only byte-based AST/`tokenize` planner and locked transactional updater for a **supported static configuration subset** (streamed via `python3 -c` with JSON on `stdin`)
- `ansible/iredmail/iredapd/tasks/` — `preflight_target.yml`, `preflight_host.yml`, `preflight.yml`, `main.yml`
- `ansible/iredmail/iredapd/molecule/default/` — Debian 12 Docker Molecule scenario

### Legacy SOPS file

`ansible/iredmail/iredapd/iredapd-data.sops.yaml` is **no longer read** by this role. It is intentionally kept in place so the repo owner can reconcile its contents privately against the 1Password item and retire it later.

### Prerequisites before first live run

1. Create the dedicated 1Password item `iRedAPD_Login_Mismatch_Senders` in vault `k8s_secrets` (readable by the AWX Connect token; vault UUID stored in 1Password/private ops docs) with a text field named `list` containing a JSON array of lowercase ASCII e-mail addresses (for example `["sender@example.invalid"]`).
2. Reconcile the approved sender list privately against `iredapd-data.sops.yaml` before retiring that file.
3. Verify the AWX ops SOPS rule in `.sops.yaml` (and `scripts/sops-rekey-area.py` + test, merged in `#2858`) covers `ansible/iredmail/iredapd/host_vars/*.sops.yaml` before creating encrypted `host_vars`. Replace the placeholder alias in `inventory.yml` with real opaque node alias(es), and create matching encrypted `host_vars/<alias>.sops.yaml` files defining `ansible_host`, `iredapd_expected_hostname`, and `ansible_port` (omit `ansible_port` only if TCP/22 is verified). **Merge both the real inventory alias(es) and the encrypted `host_vars` to the branch AWX syncs BEFORE syncing the project** — the placeholder alias must not remain.
4. Verify AWX pod reachability to each target with `ansible/awx-probe` and onboard `awx-ansible` onto each node via `ansible/awx-guest-access` with a narrow `awx_access_from` and explicit `--limit`.
5. Sync the `infra-cd` project in AWX and re-run `ansible/awx-zabbix-bootstrap/ops-playbook.yml`.

### Configuration variables (`group_vars/iredapd.yml`)

| Variable | Default | Purpose |
|---|---|---|
| `iredapd_settings_path` | `/opt/iredapd/settings.py` | Target iRedAPD configuration file (symlink target resolved with `os.path.realpath`). |
| `iredapd_service_name` | `iredapd` | Systemd unit name restarted and health-checked. |
| `iredapd_backup_dir` | `/var/backups/iredapd` | `root:root` mode-`0700` directory holding backups, lock file, and pending marker. |
| `iredapd_backup_retain` | `5` | **TOTAL** regular-file backups kept **including** this job's fresh backup (i.e. `retain - 1` prior backups). |
| `iredapd_allow_empty_list` | `false` | Must be set `true` explicitly to allow clearing the sender list to `[]`. |
| `iredapd_max_senders` | `200` | Upper bound on sender list length. |
| `iredapd_max_nodes_per_run` | `1` | Maximum hosts selected per launch (enforced in Play 1 via `ansible_play_hosts_all`). |
| `iredapd_allow_inactive_start` | `false` | Intentional-maintenance opt-in for **changed runs only** (starts the unit after writing); an unchanged run never starts anything and still fails with `service_inactive_baseline` unless opted in. |
| `iredapd_health_checks` | `5` | Number of consecutive health samples required after restart and rollback restart (validated `1..30`). |
| `iredapd_health_interval` | `2` | Seconds between health-check samples (validated `1..10`; worst case `2 * (checks - 1) * interval + 120 < 1800`). |
| `iredapd_total_deadline` | `600` | Monotonic deadline in seconds **per tool invocation** (`plan` or `apply`; **not** the entire AWX job). Covers `LOCK_NB` lock wait, subprocess calls, restart, and both health windows with explicit recovery reserve (`reset-failed` + `restart` + health sleeps + overhead). Validated `2 * (checks - 1) * interval + 120` to `1680`. |
| `iredapd_unit_query_timeout` | `20` | Seconds before standalone preflight `systemctl show` receives `SIGTERM`. |
| `iredapd_unit_query_kill_after` | `5` | Seconds after `SIGTERM` before `timeout --kill-after` sends `SIGKILL` (rc `124`/`137`/`143` and `subprocess` `-9`/`-15` fail as timeout). |

### Supported e-mail address subset

Entries must be lowercase **ASCII-only** strings (1–254 chars, **64-character local-part limit**, domain <= 253 chars) with:
- Local part: `[a-z0-9_%+-]` at edges and `[a-z0-9._%+-]` inside (no leading/trailing `.` or `..`).
- Domain: dot-separated `[a-z0-9]`-edged labels with an ASCII TLD `[a-z]{2,63}`.
- Rejected: **all IDN `xn--` A-labels** (in any label position), whitespace, quotes (`'`/`"`), commas, backslashes, newlines, multiple or missing `@`, uppercase characters, duplicates, and non-string JSON elements.

### Supported static subset, locking, and backups

- **Play 1 & Play 2 guards:** Play 1 enforces `iredapd_max_nodes_per_run` (`1` node per launch), refuses missing/empty/whitespace `ansible_host`, alias-fallback `ansible_host` (lowercased, one trailing dot stripped), or missing/empty `iredapd_expected_hostname`, and gates `iredapd_target_guard_ok: true` on all three evaluated booleans. Play 2 gates `setup` itself on `iredapd_target_guard_ok`, re-asserts it before host checks, verifies Linux/systemd and exact live short hostname match (`iredapd_host_guard_ok: true` gated on all three evaluated booleans), and gates the 1Password lookup on both facts.
- **Supported static Python subset (fail closed):** the tool parses **raw source bytes** with `ast.parse(bytes)` (never executing `settings.py`). It rejects NUL bytes and invalid UTF-8 with `decode_error`, and any non-UTF-8 PEP 263 coding cookie with `unsupported_encoding` (only `utf-8`, `utf8`, `utf-8-sig`, `utf8-sig` allowed). It requires a single direct top-level single-line `ALLOWED_LOGIN_MISMATCH_SENDERS = <literal>` assignment whose original value passes `ast.literal_eval` as a `list`/`tuple`/`set` of `str` (`non_literal_original`), and refuses wildcard imports, `importlib`/`builtins` imports (any form), forbidden attribute/import-alias/name references (`exec`, `eval`, `compile`, `globals`, `locals`, `vars`, `setattr`, `getattr`, `__import__`, `importlib`, `open`, `__builtins__`, `__dict__`), or any `Load` reference to `ALLOWED_LOGIN_MISMATCH_SENDERS` (`unsupported_construct`). Outside this subset, the job refuses and changes nothing.
- **Linear-time rewrite and validation:** single-pass physical-line splitting (`finditer`), CR-normalized `tokenize` with verified character-offset agreement, UTF-8 BOM/CRLF/mixed-ending/no-final-newline/inline-comment/U+2028 preservation, byte-based AST round-trip verification (all other lines byte-for-byte identical), and `python3 -m py_compile` in a mode-`0700` temp dir with timeout.
- **Locking and race limits:** cooperating runs serialize on `<backup_dir>/.iredapd.lock` using non-blocking `fcntl.flock(LOCK_EX | LOCK_NB)` retries bounded by the forward deadline (`lock_timeout` on expiry). **Non-cooperating writers (manual editors) do not take this lock.** To minimize the race window, the tool stages candidate and backup first, publishes `.iredapd.pending.json`, and immediately before each `os.replace` opens the target once (`O_RDONLY|O_CLOEXEC`), `fstat`s and hashes it from that descriptor, verifies resolved `realpath`, `st_dev`, `st_ino`, `st_size`, `st_mtime_ns`, `uid`, `gid`, `mode`, and SHA-256, and re-verifies pathname identity right before renaming. Always run changes during a maintenance window with other editors stopped. Production invocations in `tasks/main.yml` explicitly set `IREDAPD_TOOL_TEST_HOOKS: "0"` to disable the Molecule fault-injection hook.
- **Bytecode cache invalidation:** On every forward replace, the staged candidate's mtime is deliberately moved forward to `max(now, original_mtime + 2s)` so its whole-second timestamp differs from the original source and timestamp-based stale `.pyc` files can never be accepted — even when `__pycache__` or a cache file is a symlink. On rollback, the restored file receives the original pre-run mtime, which differs in whole seconds from the candidate's so a `.pyc` compiled from the candidate during the failed restart cannot be reused. As a second layer (for hash-based unchecked caches and tidiness), the tool removes regular `__pycache__/<module>.*.pyc` files for **both** the configured path (e.g. a symlink) and the resolved target path (deduplicated when identical), using `os.lstat` (never following links) and fsyncing modified cache directories. Symlinked cache directories or cache entries are skipped with a non-fatal `pycache_warning`; failure to unlink a **regular** `.pyc` is treated as `commit_uncertain` (`reason: pycache_unlink_failed`) with marker and backup preserved and **no restart**.
- **Backups:** written to a mode-`0600` temp file, fsynced, `fchown`/`fchmod` `root:root 0600`, published via hard link with monotonic ASCII suffixes (`settings.py.<10-20 digits>`; refuses 20-digit all-nines overflow with `backup_suffix_overflow`), and parent-directory fsynced. Pruning ignores only `FileNotFoundError` (reporting any other `OSError` as a non-fatal notice), uses `os.lstat` (ignoring symlinks and non-ASCII filenames), and keeps `iredapd_backup_retain` **TOTAL** regular backups (`retain - 1` prior).
- **Restart & health check:** restarts **only when file bytes changed** (no mtime-based restart). `systemctl show` must return rc `0`, `LoadState=loaded`, and a recognized `ActiveState` (`service_query_failed` before any mutation otherwise). Standalone preflight `systemctl show` uses `timeout --kill-after=5s 20` and treats rc `124`, `137`, `143`, `-9`, and `-15` as a static timeout failure distinct from an unloaded unit (Ansible's `argv:` command runner reports `SIGKILL`/`SIGTERM` as negative signal numbers via `subprocess`). An already active unit must also report a non-empty `InvocationID` (`service_no_invocation_id` before any mutation; requires **systemd 232 or newer**). Sustained health requires `systemctl show` + `systemctl is-active` returning `active` with the **same non-empty `InvocationID`** across all samples (detecting fast crash loops). Rollback rechecks the backup digest first, then verifies all 9 installed-snapshot fields (`real_path`, `st_dev`, `st_ino`, `st_size`, `st_mtime_ns`, `uid`, `gid`, `mode`, digest), attempts `systemctl reset-failed` (rc recorded in the static outcome), restarts, and re-verifies sustained health with `InvocationID` stability.

### Operator recovery for failure messages

- **`decode_error`**: `settings.py` contains NUL bytes or invalid UTF-8 byte sequences. Nothing was written and the service was not restarted. Fix the file encoding/corruption manually before re-running.
- **`unsupported_encoding`**: `settings.py` declares a PEP 263 coding cookie outside UTF-8 (`utf-8`, `utf8`, `utf-8-sig`, `utf8-sig`). Nothing was written and the service was not restarted. Convert the file to UTF-8 manually before re-running.
- **`unsupported_construct`**: `settings.py` uses a construct outside the static subset (wildcard import, `importlib`/`builtins` imports, `exec`/`eval`/`compile`/`globals`/`locals`/`vars`/`setattr`/`getattr`/`__import__`/`importlib`/`open`/`__builtins__`/`__dict__` attribute/alias/name references, or any `Load` reference to `ALLOWED_LOGIN_MISMATCH_SENDERS`). Plausible unrelated expressions such as `re.compile(...)`, `Path(...).open()`, and `getattr(logging, "INFO")` anywhere in `settings.py` are refused as well. Nothing was written — move such code out of `settings.py` or keep this role workstation-only.
- **`non_literal_original`**: the existing `ALLOWED_LOGIN_MISMATCH_SENDERS` value is not a literal `list`, `tuple`, or `set` of strings accepted by `ast.literal_eval`. Nothing was written. Convert it to a literal sequence of strings first.
- **`deadline_exceeded`**: the planner (in `plan` or `apply`) ran out of `iredapd_total_deadline` before completing validation. Nothing was written. Check host load or I/O latency before re-running.
- **`service_query_failed`**: `systemctl show` failed, returned an unloaded unit, or returned an unrecognized `ActiveState`. Nothing was written. Inspect systemd/unit health on the host before re-running.
- **`service_no_invocation_id`**: an already active unit reported an empty `InvocationID` (**systemd 232 or newer** is required for continuous-uptime verification). Nothing was written and the service was not restarted. Verify the host systemd version and unit status.
- **`lock_timeout`**: could not acquire `.iredapd.lock` before the forward deadline. Nothing was written. Check for another active run or wedged process holding the lock.
- **`backup_suffix_overflow`**: a pre-existing 20-digit all-nines backup name prevents generating a monotonic 20-digit suffix. Nothing was written. Inspect and prune old backups in `/var/backups/iredapd` manually.
- **`pending_publish_uncertain`**: directory fsync failed after renaming `.iredapd.pending.json`. Both the backup and pending marker may exist; `settings.py` was **not** replaced and the service was **not** restarted. Reconcile `/var/backups/iredapd` before re-running.
- **`pending_cleanup_uncertain`**: removal or directory fsync of `.iredapd.pending.json` could not be confirmed (either after a pre-rename abort or after a healthy restart/rollback). Inspect live `/opt/iredapd/settings.py`, `/var/backups/iredapd/`, and service health manually before re-running.
- **`write_failed_nothing_installed`**: staging or pre-rename checks failed **before** `os.replace` ran. Nothing was installed, the pending marker (if published) was cleared, and the service was not restarted. Resolve the underlying filesystem/permission issue and re-run.
- **`commit_uncertain`**: an error occurred **at or after** `os.replace` (directory fsync failure, read-back digest/metadata/mtime mismatch, insufficient deadline left for rollback, or inability to unlink a **regular** `.pyc` cache of the old policy — `reason: pycache_unlink_failed`). **The new file may be installed** and the service may not have been restarted. `.iredapd.pending.json` and the backup were preserved — inspect the live file, any surviving `.pyc` caches, and the backup, confirm which policy the running service actually loaded, and reconcile before clearing the marker or re-running.
- **Pending-state file (`pending_state_exists`)**: a prior run was interrupted **after** publishing `.iredapd.pending.json` (either just before rename or between rename and verified service health, including `SIGTERM`/`SIGINT`). Inspect `/opt/iredapd/settings.py`, `/var/backups/iredapd/`, and `systemctl status iredapd`. Confirm the intended file is on disk **and** the service has loaded the intended policy and is healthy before removing `/var/backups/iredapd/.iredapd.pending.json` and re-running.
- **Concurrent modification (`concurrent_modification`)**: another writer modified, chmod/chowned, or retargeted `settings.py` between snapshot and atomic replace. Coordinate editors, re-run `iredapd-check --limit <alias>`, then apply.
- **Rollback conflict (`rollback_conflict`)**: restart/health failed AND either the installed file (bytes **or metadata**) or the backup no longer matched this run's snapshot. Automatic rollback was skipped. Both versions and `.iredapd.pending.json` are preserved — reconcile manually and confirm service policy/health before clearing the marker.
- **Rollback restore failure (`rollback_restore_failed`)**: restart/health failed AND writing the backup back failed (e.g. read-only filesystem or `ENOSPC`). `.iredapd.pending.json` and the backup remain intact — restore manually from `/var/backups/iredapd/settings.py.<suffix>` and inspect disk/mount state.
- **Recovery restart failure (`rollback_restart_failed`)**: original bytes were restored, but the recovery restart did not stay active (the assertion reports `reset-failed rc`). `.iredapd.pending.json` remains intact — check `journalctl -u iredapd` immediately.

### Updating / rotating the sender list

1. Update field `list` on `iRedAPD_Login_Mismatch_Senders` in vault `k8s_secrets`.
2. Launch check mode first, **one node per launch**:
   ```bash
   scripts/awx-run.py launch iredapd-check --limit <alias>
   ```
3. Review the result (predicted change or unchanged, no values shown), then apply in a maintenance window:
   ```bash
   scripts/awx-run.py launch iredapd-apply --limit <alias> --check-job <check-job-id> --confirm-apply
   ```
4. Verify service health and allowed/denied sender behavior on the node before moving to the next node.
