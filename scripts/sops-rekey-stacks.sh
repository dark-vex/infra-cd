#!/usr/bin/env bash
# The Terraform stacks that carry a SOPS file, for docs/sops-rekey-terraform-runbook.md (CODE-139).
# One place for the facts the runbook's commands need. A CI test (.github/scripts/test_sops_rekey_tools.py)
# checks every row against .sops.yaml, the tracked files and the workflows, so it cannot drift silently.
#
#   scripts/sops-rekey-stacks.sh list          the stack names, one per line
#   scripts/sops-rekey-stacks.sh show <stack>  one line, tab-separated:
#       rule_regex  file  github_secret  workflow  backend
#
# rule_regex    the stack's path_regex exactly as written in .sops.yaml
# github_secret the environment secret that must hold the stack's age private key(s)
# workflow      the workflow whose jobs decrypt it (all run in the environment terraform-prod)
# backend       s3 = a CI plan works today and proves the re-key; hcp = the stack is still on the suspended HCP
#               backend and its workflow is disabled (incident containment) until it migrates (CODE-143/144),
#               so the proof is offline for now
#
# Needs bash >= 3.2.
set -euo pipefail

row() {
  case "$1" in
    auth0) printf '%s\t%s\t%s\t%s\t%s\n' 'terraform/auth0/secrets\.sops\.yaml$' terraform/auth0/secrets.sops.yaml SOPS_AGE_KEY_AUTH0 terraform-auth0.yml hcp ;;
    authentik) printf '%s\t%s\t%s\t%s\t%s\n' 'terraform/authentik/secrets\.sops\.yaml$' terraform/authentik/secrets.sops.yaml SOPS_AGE_KEY_AUTHENTIK terraform-authentik.yml hcp ;;
    aws) printf '%s\t%s\t%s\t%s\t%s\n' 'terraform/aws/secrets\.sops\.yaml$' terraform/aws/secrets.sops.yaml SOPS_AGE_KEY_AWS terraform-aws.yml hcp ;;
    backblaze) printf '%s\t%s\t%s\t%s\t%s\n' 'terraform/backblaze/secrets\.sops\.yaml$' terraform/backblaze/secrets.sops.yaml SOPS_AGE_KEY_BACKBLAZE terraform-backblaze.yml hcp ;;
    bio) printf '%s\t%s\t%s\t%s\t%s\n' 'terraform/proxmox/gozzi-hpelvisor/secrets\.sops\.yaml$' terraform/proxmox/gozzi-hpelvisor/secrets.sops.yaml SOPS_AGE_KEY_BIO terraform-bio.yml hcp ;;
    cloudflare-tunnel) printf '%s\t%s\t%s\t%s\t%s\n' 'terraform/cloudflare-tunnel/secrets\.sops\.yaml$' terraform/cloudflare-tunnel/secrets.sops.yaml SOPS_AGE_KEY_CLOUDFLARE_TUNNEL terraform-cloudflare-tunnel.yml hcp ;;
    dns) printf '%s\t%s\t%s\t%s\t%s\n' 'terraform/DNS/secrets\.sops\.yaml$' terraform/DNS/secrets.sops.yaml SOPS_AGE_KEY_DNS terraform-dns.yml hcp ;;
    ec200) printf '%s\t%s\t%s\t%s\t%s\n' 'terraform/proxmox/ec200/secrets\.sops\.yaml$' terraform/proxmox/ec200/secrets.sops.yaml SOPS_AGE_KEY_EC200 terraform-mxp.yml hcp ;;
    netbox) printf '%s\t%s\t%s\t%s\t%s\n' 'terraform/netbox/secrets\.sops\.yaml$' terraform/netbox/secrets.sops.yaml SOPS_AGE_KEY_NETBOX terraform-netbox.yml s3 ;;
    oci-ams-vpn) printf '%s\t%s\t%s\t%s\t%s\n' 'terraform/oci/ams_vpn/secrets\.sops\.yaml$' terraform/oci/ams_vpn/secrets.sops.yaml SOPS_AGE_KEY_OCI_AMS_VPN terraform-oci.yml hcp ;;
    oci-test-vpn) printf '%s\t%s\t%s\t%s\t%s\n' 'terraform/oci/test_vpn/secrets\.sops\.yaml$' terraform/oci/test_vpn/secrets.sops.yaml SOPS_AGE_KEY_OCI_TEST_VPN terraform-oci.yml hcp ;;
    portainer) printf '%s\t%s\t%s\t%s\t%s\n' 'terraform/portainer/secrets\.sops\.yaml$' terraform/portainer/secrets.sops.yaml SOPS_AGE_KEY_PORTAINER terraform-portainer.yml hcp ;;
    psp) printf '%s\t%s\t%s\t%s\t%s\n' 'terraform/proxmox/rabbit/secrets\.sops\.yaml$' terraform/proxmox/rabbit/secrets.sops.yaml SOPS_AGE_KEY_PSP terraform-psp.yml hcp ;;
    *) return 1 ;;
  esac
}

names="auth0 authentik aws backblaze bio cloudflare-tunnel dns ec200 netbox oci-ams-vpn oci-test-vpn portainer psp"

case "${1:-}" in
  list)
    for n in $names; do echo "$n"; done
    ;;
  show)
    [ "$#" -eq 2 ] || { echo "usage: $0 show <stack>" >&2; exit 2; }
    row "$2" || { echo "unknown stack: $2 (see: $0 list)" >&2; exit 2; }
    ;;
  *)
    sed -n '2,14p' "$0" | sed 's/^# \{0,1\}//' >&2
    exit 2
    ;;
esac
