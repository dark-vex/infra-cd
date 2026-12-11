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
3. A follow-up PR adds an Ansible role so the next rebuild is repeatable (the current runner
   install is undocumented).
4. Re-enable the disabled Terraform workflows only after the HCP and S3 migration, not on the
   new runners alone.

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
