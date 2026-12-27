# Replacement self-hosted runner VMs (CODE-135)

Two new Ubuntu 24.04 VMs, one on each Proxmox host that hosts a self-hosted runner. This is
its own stack with its **own, initially empty state**, so it does not depend on HCP
Terraform or on the state of the stacks that still declare the old runners
(`terraform/proxmox/rabbit`: `module.rabbit_runner_vm`; `terraform/proxmox/gozzi-hpelvisor`:
`module.hpelvisor_gen8_runner_vm`). Terraform sees only the new VMs and cannot touch the old
ones.

Why a rebuild: the old runners cached an HCP token in `$HOME`, ran jobs as a user with
passwordless sudo, and were installed by hand. See CODE-135.

## What this stack does and does not do

- Creates two VMs from a checksum-pinned Ubuntu cloud image, with cloud-init admin user and
  SSH keys from 1Password. Nothing else.
- Does **not** install or register the runner. A registration token must never go into
  cloud-init, Terraform state or the repo. Install the runner afterwards (below).
- No CI workflow: apply by hand from a workstation, like `terraform/state-bootstrap/`.
  A CI plan for this stack would need a runner, which is the thing being rebuilt.

## Apply

```sh
cd terraform/proxmox/runners
export TF_CLI_CONFIG_FILE=$(mktemp)            # empty: ignore ~/.terraformrc (dev_overrides, tokens)
export OP_ENDPOINT=...  OP_TOKEN=...           # read by setup-*.sh
export TF_VAR_onepassword_endpoint=$OP_ENDPOINT TF_VAR_onepassword_token=$OP_TOKEN
# runners.auto.tfvars is gitignored: psp_runner = { name, vmid, node_name, bridge, datastore_id, ... }
#                                    gen8_runner = { ... }   (see variables.tf for the fields)
terraform init
terraform plan        # expect: 2 download files + 2 VMs to add, 0 change, 0 destroy
terraform apply
```

Pick VM IDs and names that do not collide with the old runners. The plan must show only
additions. Anything else means the wrong state or tfvars: stop.

First apply caveat: no VM in this repo has been created from a cloud image through the module
before (all were adopted). The provider creates the VM through the API, then imports the image
into its boot disk **over SSH** (the `ssh` block). If that SSH step fails, the apply errors
after `qmcreate` and leaves an EMPTY VM: no `scsi0` disk, so nothing boots and cloud-init has
nothing to run on (the cloud-init drive and its settings look fine in Proxmox, which is
misleading). Check `qm config <vmid>` for a `scsi0` line. A host that Terraform reaches over
a VPN or overlay address usually fails here, because the provider uses the address the node
reports for itself. Set the overrides in the gitignored `runners.auto.tfvars`:

```hcl
gen8_ssh_address  = "<address reachable from this workstation>"
gen8_api_endpoint = "https://<same address>:8006"   # only if the API address differs too
# psp_ssh_address / psp_api_endpoint work the same way
```

Recovery from an empty VM: stop and delete it in Proxmox (it has no disk and no data; tick
"destroy unreferenced disks"), do not use `terraform destroy` (the module sets
`prevent_destroy`), then re-run `terraform plan`: the missing VM shows as a plain addition.

## After the VMs are up (not in Terraform)

1. Create a sudo-less `github-runner` user. Install the runner under it, pinned and
   checksum-verified, with a registration token you generate just before use.
2. Do not give the runner user sudo and do not put a Terraform CLI token in `$HOME`. Terraform
   workflows must use a per-job CLI config in `$RUNNER_TEMP` (or, after the S3 move, OIDC
   with no HCP token at all).
3. The `ansible/github-runner` role does steps 1-2 repeatably (see its README); run it
   once per VM.
4. Re-enable the disabled Terraform workflows only after the HCP and S3 migration, not on the
   new runners alone.

## Right-sizing Terraform runner disks (CODE-148)

The two Terraform runners default to `15` GB (`psp_runner.disk_size` and
`gen8_runner.disk_size`, validation `10`–`400`), sized against observed live `/` usage
(~3–4 GiB idle). The k3s e2e jobs run on the dedicated `e2e` VMs, which keep their `250` GB
default. Proxmox disks can grow online later if needed, whereas shrinking a thick LVM disk
requires rebuilding the VM.

Rebuild **one Terraform runner at a time** so the other stays online:

0. Before deleting either VM, pin the **current** `disk_size` for both Terraform runners in
   the gitignored `runners.auto.tfvars` (do not rely on the old defaults) and run a baseline
   `terraform plan` confirming **`No changes`** (with `create_*_e2e_runner` flags and e2e
   tfvars unchanged).
1. Confirm the target runner is idle in GitHub Actions and record the `from=` restriction on
   `/home/awx-ansible/.ssh/authorized_keys` (needed when re-running `awx-guest-access`).
2. Stop and delete only that VM in Proxmox (tick "Destroy unreferenced disks"). Do not use
   `terraform destroy` (`prevent_destroy` is enabled).
3. Update `disk_size = 15` (or remove the pin to use the `15` GB default) for **that VM
   only** in `runners.auto.tfvars`, leaving the untouched runner pinned at its current size.
4. Run `terraform plan` and confirm it shows **`1 to add, 0 to change, 0 to destroy`**, then
   run `terraform apply`.
5. Remove the old workstation host key (`ssh-keygen -R <vm-address>`), verify the new SSH
   host key fingerprint through the Proxmox console before accepting it, and confirm
   `hostname` and `df -h /`. (Refresh any pinned host key store if AWX enables strict host
   key checking.)
6. Re-onboard `ansible/awx-guest-access` first (`--check --diff`, then apply with
   `-i '<vm-address>,' --limit '<vm-address>' -u <login-user> -e ansible_user=<login-user>`
   and the saved `awx_access_from` list).
7. Re-install `ansible/zabbix-agent` from a workstation (`--limit <name> -e
   ansible_user=<login-user> -K -e zabbix_agent_serial=1` — defaults to `psk` and the
   generation in `vars/tls_derivation.yml`; do not pass `zabbix_agent_tls_generation`), or
   via AWX `zabbix-agent-check` → `zabbix-agent-apply`.
8. Re-run `ansible/github-runner` last (registering starts the runner service immediately):
   `--check --diff`, then apply with a fresh `GITHUB_RUNNER_TOKEN`,
   `-e github_runner_name=<name>`, `-e github_runner_expected_hostname=<name>`, and
   `-e '{"github_runner_labels": ["PSP"]}'` (or `["LGU"]`; do not pass the profile label
   `terraform`). `--replace` takes over the existing registration.
9. Confirm the runner is online in GitHub Actions, Zabbix shows passive availability, and
   AWX `zabbix-agent-check --limit <name>` passes before rebuilding the second runner.
10. After both runners are rebuilt, drop any temporary `disk_size` pins from
    `runners.auto.tfvars` and confirm a final `terraform plan` shows **`No changes`**.

## e2e runners (CODE-146)

The k3s e2e workflows (`validate-kubenuc`, `validate-k8s-vms`, `runs-on: [self-hosted, e2e]`)
install k3s on the host with sudo, which the sudo-less Terraform runners deliberately cannot
do. Two dedicated VMs, one per Proxmox host, on the same node as that host's Terraform runner
(old-runner sizing: PSP 6x2 vCPU / 12288 MB, gen8 8x2 / 16400 MB, 250 GB disk).

**Variables** (gitignored `runners.auto.tfvars`, sensitive objects like the Terraform
runners, minus `node_name`): `psp_e2e_runner`, `gen8_e2e_runner`, and the plain flags
`create_psp_e2e_runner` / `create_gen8_e2e_runner` (default `false`; `count` cannot take a
sensitive value, hence a flag). Optional `vlan_id` and `firewall` (default `false`) for the
network isolation below. Validation errors are static text and never echo the values: flag
true needs the object; names, MACs and VM IDs (per host) must differ from the other VMs;
MAC format; `ipv4_address` is `dhcp` or a CIDR; `disk_size` 100-400. The PSP disk goes on a
datastore with room (the main one was 83% full when this was written), gen8 on its large
one: check `pvesm status` and the datastore **type** (a thick LVM datastore allocates the
full 250 GB).

**Capacity pre-check, per host:** free RAM and the sum of memory already committed to
running guests (the new VM adds 12-16 GB), datastore free space and type.

**Apply one VM at a time:** set one flag to `true`, `terraform plan` must say exactly
`1 to add, 0 to change, 0 to destroy` (then `2 to add` with both), apply, and confirm the
boot disk is `scsi0` in Proxmox. The e2e VMs have the guest agent enabled (`agent_enabled = true`,
installed by `ansible/github-runner` on the `e2e` profile and enabled in Proxmox; CODE-147).
Caution: a new e2e VM created with `agent_enabled = true` makes the provider wait for the agent
on create, and the cloud image has no `qemu-guest-agent`, so create it once with the agent
disabled, run `ansible/github-runner` with `-e github_runner_profile=e2e` (which installs and
enables `qemu-guest-agent`), then flip `agent_enabled = true` and reboot (or accept the create
timeout).

**Then** run `ansible/github-runner` with `-e github_runner_profile=e2e` (README there;
`--check --diff` first) and add a placement label (`PSP` / `LGU`, the site labels the Terraform runners already carry) so the smoke workflow
`e2e-runner-smoke.yml` can target each host. Run it on each before any real job.

**Do not let these runners take real jobs before** the `kubenuc-test` environment has its
own test-only 1Password Connect token and `*_TEST` SOPS keys as *environment* secrets: until
then the jobs get the repo-level production `OP_TOKEN`, and a job is root on a persistent VM.

**Isolation (not done by this stack):** an e2e VM should reach the internet on 443, DNS, NTP
and the 1Password Connect endpoint only, and have other RFC1918 ranges dropped. Do it with
the VM's `vlan_id` / `firewall` plus PVE firewall rules. Caution: enabling the datacenter
firewall changes the hosts' input policy, so schedule a window.

**Rollback:** `prevent_destroy` makes flipping a flag back to `false` an error. Delete the VM
in Proxmox, set its `create_*` flag to `false` (or the next plan recreates it), then `terraform state rm 'module.psp_e2e_runner_vm[0]'` (or
`module.gen8_e2e_runner_vm[0]`). A `removed { destroy = false }` block works only after the
module block itself has been deleted from the configuration, not while the count-gated block
is still there. Finish with a plan that shows no changes.

**Image bumps:** changing `ubuntu_image_url` / `ubuntu_image_sha256` replaces the shared
`proxmox_download_file` (its `url` and `checksum` force replacement). The VMs are given a
composed image id (`local.psp_image_file_id` / `local.gen8_image_file_id` in `images.tf`:
datastore, content type and the fixed `file_name`) instead of the download's `.id`, because
that `.id` becomes "known after apply" on replacement and the VM module does not ignore
`disk.file_id` (ForceNew): with `.id`, a bump planned to replace all four VMs and
`prevent_destroy` failed the plan (checked offline with the real provider). With the composed
id a bump replaces only the two downloads (the plan shows `2 to add, 2 to destroy` and no VM
change); existing VMs keep their cloned disks, and only VMs created afterwards boot the new
image. Keep `file_name` fixed: changing it changes the id and replaces the VMs. Read the plan
before applying a bump anyway; this applies to the Terraform runners too.
**Empty-VM recovery:** if a VM is deleted by hand,
`terraform plan` shows a plain addition of `...[0]`.

## Retire the old runners

1. In Proxmox (not Terraform): snapshot, stop, keep for at least two weeks as evidence.
2. The old VMs are removed from code in the CODE-144 wave-0 import PRs for the `rabbit` and
   `gozzi-hpelvisor` stacks: either drop their blocks before importing (so the plan reads
   "N to import, 0 add, 0 change, 0 destroy"), or import and then use
   `removed { destroy = true }` (the module sets `prevent_destroy`, so `-replace` fails).
3. Remove the stale inactive `psp` runner registration on the PSP host, and the old runners in
   the repo's GitHub runner settings.

## Move the state to S3

Once `terraform/state-bootstrap/` is applied: add `runners` to its `stack_names`, apply it by
hand, add the `backend "s3"` block from that README here (`key =
"stacks/runners/terraform.tfstate"` style per its recipe), then `terraform init -migrate-state`.
Until then the state is a local `terraform.tfstate` that holds sensitive values (the Proxmox
and 1Password data): keep it on an encrypted disk, never in the repo (gitignored).

## Credentials

The stack uses the current Proxmox API tokens from 1Password. They are in scope for rotation
under CODE-137: rotate them after this apply, then re-run a plan to confirm the stack still
authenticates.
