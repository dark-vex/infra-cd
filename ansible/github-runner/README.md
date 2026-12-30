# github-runner

Builds a self-hosted GitHub Actions runner on a fresh Ubuntu 24.04 VM (CODE-135, HCP
Terraform incident). The VMs come from `terraform/proxmox/runners/`; this role turns an empty
VM into a registered runner. Design notes and limits are in the header of `playbook.yml` and
in the `github-runner` row of `ansible/CLAUDE.md`; this file is the runbook.

## What it does

- Creates the `github-runner` user (no sudo on the `terraform` profile) and installs the
  runner, pinned by version and checked against a sha256.
- Writes a root-owned systemd unit and a root-owned job hook that deletes credentials
  (`~/.terraformrc`, `*.tfrc`, kube/docker/aws credentials) and Terraform plan/state files
  before and after every job.
- Puts `node` on the PATH (`/usr/local/bin/node`, a launcher for the Node.js the runner ships
  under `externals/`). `setup-terraform` installs a `terraform` wrapper that starts with
  `#!/usr/bin/env node`, and a fresh runner has none, so `terraform init` fails without it.
- Registers the runner with the labels `self-hosted`, `Linux`, `X64`, the profile
  (`terraform` or `e2e`) and any extra labels you pass.

It does **not** make the runner ephemeral. A persistent runner is not a security boundary
against a malicious job: see the playbook header.

## Before you run it

1. The VM exists, boots from a disk and answers SSH. There is no password: the VM accepts the
   SSH keys that Terraform put in cloud-init (see "Logging in" below).
   `ssh daniele@<vm-address> hostname` must print the VM's name.
2. The old runner that had the same address or name is stopped (and its registration
   removed in GitHub, or replaced by the run: the role passes `--replace`). Two runners of the
   same name fight over one session.
3. Ansible (`ansible-core`) on your workstation. The role uses only `ansible.builtin`
   modules, so no collections are needed.

## Run it

From this directory, **one host at a time**. The trailing comma in `-i '<address>,'` makes it
an inline host list, so no address is stored in the repo.

### 1. Dry-run first

```sh
ansible-playbook playbook.yml -i '<vm-address>,' -u daniele \
  -e github_runner_name=<runner-name> \
  -e github_runner_expected_hostname=<vm-hostname> \
  --check --diff
```

- `github_runner_name`: the name GitHub shows (for example `psp-runner`).
- `github_runner_expected_hostname`: the role stops if the machine at the address has another
  hostname, so a wrong address cannot configure the wrong host.
- Extra labels, for example the `LGU` label that `terraform-bio.yml` asks for:
  `-e '{"github_runner_labels": ["LGU"]}'`. The profile label is always added; do not pass it.
- Add `-K` only if sudo asks for a password (it normally does not for the cloud-init user).
- A dry-run needs no token. It does refresh the apt index for real, because a fresh image has
  none.

### 2. The real run

Create the registration token right before, because it is valid for one hour. It lives only in
the environment and is never written to a file.

```sh
export GITHUB_RUNNER_TOKEN=$(gh api -X POST repos/dark-vex/infra-cd/actions/runners/registration-token --jq .token)
ansible-playbook playbook.yml -i '<vm-address>,' -u daniele \
  -e github_runner_name=<runner-name> \
  -e github_runner_expected_hostname=<vm-hostname>
```

Run it **between jobs**: a changed unit restarts the runner and kills a job that is running.

### 3. Check the result

On the host:

```sh
systemctl is-active actions.runner.dark-vex-infra-cd.<runner-name>.service
systemctl show actions.runner.dark-vex-infra-cd.<runner-name>.service -p NoNewPrivileges   # yes
sudo -u github-runner sudo -n true                                                         # must fail
```

In GitHub (Settings, Actions, Runners) the runner is online with the labels `self-hosted`,
`Linux`, `X64`, `terraform` and your extra labels. The first job it runs should also be a
no-op that proves `~/.terraformrc` is absent at its start.

## Fork pull requests are refused (CODE-187)

The job-started hook runs `job-guard.sh` (`docker/arc-runner/`, the same file the ARC image
bakes in) before any step. It allows `push`, `schedule`, `workflow_dispatch` and pull requests
whose head is this repository; anything else, or an unreadable payload, is refused by **killing
`Runner.Worker`**. A non-zero exit would not do: steps marked `if: always()` still run after a
failed hook. If the worker cannot be killed, the hook never returns. A refused job fails with a
worker-crash error; the reason is in the VM's journal (`journalctl -t job-guard`) or the ARC
pod log. A new event type on a self-hosted workflow has to be added to the guard first.

A VM is unguarded until the role has been run on it again.

Limits: the runner downloads the job's actions before any hook (nothing in them runs, and the
next job deletes them), and a hook that cannot start at all (missing file, full disk) only
fails its step, so `if: always()` steps still run.

It reduces the risk, it is not a boundary: a job that already got through runs as the account
that owns the runner (and has root on `e2e`). Keep the repository's fork approval set to all
external contributors.

## Profiles

| Profile | Use | Privileges |
|---|---|---|
| `terraform` (default) | Terraform workflows | no sudo, no docker group, `NoNewPrivileges=yes`, `UMask=0077` |
| `e2e` | the `validate-*` workflows that install k3s on the host | passwordless sudo (no docker): root for every job, so only on a VM that holds nothing else and with no Terraform or production credentials |

Pass `-e github_runner_profile=e2e` for the second one. The workflows must ask for the label
(`runs-on: [self-hosted, terraform]` or `[self-hosted, e2e]`); the role cannot do that. With a
bare `runs-on: self-hosted` a job can land on the wrong kind of runner.

## Running it again

- Safe to repeat. An existing registration is kept, the runner is not re-downloaded or
  re-unpacked (it updates itself), and the unit is rewritten only when it changed.
- Labels are set when the runner registers; running the role again does not change them. To
  add one to an existing runner, use the API (the ID comes from
  `gh api repos/dark-vex/infra-cd/actions/runners --jq '.runners[]|{id,name}'`):
  `gh api -X POST repos/dark-vex/infra-cd/actions/runners/<id>/labels -f 'labels[]=<label>'`.
  The profile label is the one exception that must come from the role, never from the API.
- A registration of another name or repository stops the role ("belongs to another runner").
  Remove that runner first, or pass the matching `github_runner_name` and `github_runner_repo`.
- To move a runner to a new VM, build the new VM first, stop the old one, then run the role
  with the same `github_runner_name`: `--replace` takes over the registration.
- Bump the runner version in `vars/main.yml` together with BOTH checksums (from the release
  notes of `actions/runner`). It only decides what a new host starts from.

## When it stops

| Message | Meaning |
|---|---|
| `not the expected host` | the address points at another machine; nothing was changed |
| `No registration token` | export `GITHUB_RUNNER_TOKEN` and run again; nothing was changed |
| `belongs to another runner name or repository` | see "Running it again" |
| `can still run sudo through a rule outside this role` | another sudoers rule names the runner user; remove it (terraform profile only) |
| `must be Ubuntu 24.04 with systemd` | only that system is tested |

## Logging in to the VMs

There is no password. The VMs are built with cloud-init key-only access: the user is `daniele`
(`cloud_init_user` in the runners stack), and the public keys are the two SSH public-key items
in 1Password that `terraform/proxmox/runners/data.tf` reads. Log in with the matching private
key (your ssh-agent or the 1Password SSH agent). The `github-runner` account has no SSH key
and a locked password: reach it with `sudo -iu github-runner` from `daniele`.

## The e2e profile (CODE-146)

For the dedicated e2e VMs (`terraform/proxmox/runners/`, "e2e runners"). Run
`--check --diff` first, then with `-e github_runner_profile=e2e`. Add a placement label
(`-e '{"github_runner_labels": ["PSP"]}'`, or `LGU` on the gen8 host: the same site labels the Terraform runners carry) so
`.github/workflows/e2e-runner-smoke.yml` can target each host.

- No docker package or group. Packages `conntrack iptables ipset iproute2 procps
  qemu-guest-agent` (CODE-147: installs and enables `qemu-guest-agent.service` — udev-activated
  `static` on Ubuntu 24.04 — and starts it when `/dev/virtio-ports/org.qemu.guest_agent.0` is
  present); a sysctl drop-in (`fs.inotify.max_user_instances=8192`, `max_user_watches=524288`,
  `net.ipv4.ip_forward=1`); a journald cap (`SystemMaxUse=1G`).
- **Host reset:** the job hook calls `/usr/local/lib/github-runner/e2e-reset.sh` with
  `sudo -n ... || true` before and after every job, and the unit runs it once more at start
  (`ExecStartPre=-+`, 20 min timeout), so a reboot after a crash does not leave k3s up with the last job's
  secrets. The JOB_STARTED hook of this profile (`e2e-job-started.sh`) **fails closed**: if
  sudo is missing or any k3s/kubelet/CNI/OpenEBS path or `~/.kube` is still there after the
  reset, it kills the runner's worker and the job fails instead of running next to the
  leftovers (a stuck runner is the intended result; fix the host). The completion hook stays
  best effort. The files are root-owned, but an e2e job has root through sudo, so this is
  cleanup and a tripwire, not a boundary. It runs `k3s-killall.sh` /
  `k3s-uninstall.sh` when present, then deletes the k3s, kubelet, CNI and OpenEBS data,
  `/tmp/discovered-ingress-hosts.txt` and `~/.kube`, and a k3s unit left without its uninstall
  script. Removal is best effort, but the script then verifies the result and exits 1, naming
  what is left (paths, an active k3s unit or process, a `cni0`/`flannel.1` interface); the
  start hook turns that into a refused job. It exits 0 on a clean host.
- **First-run checks** on the host: `systemctl show <unit> -p NoNewPrivileges` is `no`,
  `sudo -u github-runner sudo -n true` works, `sysctl fs.inotify.max_user_watches`, `dpkg -l
  conntrack ipset qemu-guest-agent`. Then run `e2e-runner-smoke` on each host before any real job.
- **Do not register these before** a test-only 1Password Connect token and the `*_TEST` SOPS
  keys exist as `kubenuc-test` environment secrets: jobs otherwise get the production token.
