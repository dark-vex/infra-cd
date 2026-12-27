#!/bin/sh
# Runs INSIDE the built image (see .github/workflows/build-awx-ee.yml).
# Fails on the first problem.
set -eu

require_doc() {
  # ansible-core 2.21 warns and exits 0 for missing plugins, so assert the JSON
  # output is non-empty and contains the requested plugin key.
  _type="$1"
  _plugin="$2"
  ansible-doc --json -t "$_type" "$_plugin" | python3 -c "
import json, sys
data = json.load(sys.stdin)
assert isinstance(data, dict) and sys.argv[1] in data and data[sys.argv[1]], f'missing doc for {sys.argv[2]} {sys.argv[1]}'
" "$_plugin" "$_type"
}

ansible --version | head -1
case "$(ansible --version | head -1)" in *2.21.*) ;; *) echo "unexpected ansible-core" >&2; exit 1 ;; esac
sops --version
op --version
require_doc lookup community.general.onepassword
ansible-runner --version
require_doc module community.zabbix.zabbix_host
# The base must stay CentOS Stream 9 (x86-64-v2 userland): a Stream 10 image died at start
# in AWX with "CPU does not support x86-64-v3" and CI could not see it (see README.md).
grep -q '^VERSION_ID="9' /etc/os-release || { echo "base image is not CentOS Stream 9" >&2; exit 1; }
# ansible/zabbix-agent/playbook.yml validates awx_target_address with this filter.
require_doc filter ansible.utils.ipaddr
require_doc module ansible.posix.authorized_key
require_doc module awx.awx.job_template
require_doc inventory netbox.netbox.nb_inventory
test "$ANSIBLE_VARS_ENABLED" = "host_group_vars,community.sops.sops"
test "$ANSIBLE_INVENTORY_UNPARSED_FAILED" = "true"
# the env var name must be one ansible really reads
ansible-config dump | grep -q "INVENTORY_UNPARSED_IS_FAILED.*= True" || { echo "unparsed_is_failed not enabled" >&2; exit 1; }
test -w "$HOME"
require_doc vars community.sops.sops

# NetBox token templating (type follows the token prefix) against a stand-in server.
D=$(mktemp -d)
python3 /smoke/netbox-stub.py 18080 "$D/hdr" &
STUB=$!
trap 'kill $STUB 2>/dev/null || true' EXIT
sleep 1
cp /smoke/netbox.yml "$D/netbox.yml"
export NETBOX_API=http://127.0.0.1:18080
for tok in "nbt_abc.def:Bearer nbt_abc.def" "0123456789abcdef:Token 0123456789abcdef"; do
  : > "$D/hdr"
  NETBOX_TOKEN="${tok%%:*}" ansible-inventory -i "$D/netbox.yml" --list >/dev/null
  grep -qxF "${tok#*:}" "$D/hdr" || { echo "token header mismatch for ${tok%%:*}: $(sort -u "$D/hdr")" >&2; exit 1; }
done
# an unparseable inventory source must be a hard failure, not a warning
printf "plugin: netbox.netbox.nb_inventory\napi_endpoint: http://127.0.0.1:1\n" > "$D/dead.yml"
if ansible-inventory -i "$D/dead.yml" --list >/dev/null 2>&1; then echo "dead inventory source did not fail" >&2; exit 1; fi

# Verify optional SSH host-key pinning wrapper (CODE-179).
test "$ANSIBLE_SSH_EXECUTABLE" = "/usr/local/bin/awx-ssh-wrapper"
test "$ANSIBLE_SSH_TRANSFER_METHOD" = "piped"
test -x /usr/local/bin/awx-ssh-wrapper
# Fail closed when enforcement is enabled without a readable, non-empty file.
if AWX_ENFORCE_HOST_KEY_CHECKING=true /usr/local/bin/awx-ssh-wrapper -G example.invalid >/dev/null 2>&1; then
  echo "awx-ssh-wrapper did not fail closed when AWX_KNOWN_HOSTS_FILE was unset" >&2; exit 1
fi
: > "$D/empty_kh"
if AWX_ENFORCE_HOST_KEY_CHECKING=true AWX_KNOWN_HOSTS_FILE="$D/empty_kh" /usr/local/bin/awx-ssh-wrapper -G example.invalid >/dev/null 2>&1; then
  echo "awx-ssh-wrapper did not fail closed when AWX_KNOWN_HOSTS_FILE was empty" >&2; exit 1
fi
# Override incoming StrictHostKeyChecking=no and UserKnownHostsFile=/dev/null.
printf "example.invalid ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIExampleNotARealKey00000000000000000000000\n" > "$D/kh"
ssh_cfg=$(AWX_ENFORCE_HOST_KEY_CHECKING=true AWX_KNOWN_HOSTS_FILE="$D/kh" \
  /usr/local/bin/awx-ssh-wrapper -o StrictHostKeyChecking=no -oUserKnownHostsFile=/dev/null -G example.invalid)
# OpenSSH 8.7+ prints "true" for StrictHostKeyChecking=yes in `ssh -G`.
printf '%s\n' "$ssh_cfg" | grep -qxE "stricthostkeychecking (yes|true)" || { echo "stricthostkeychecking not enforced" >&2; exit 1; }
printf '%s\n' "$ssh_cfg" | grep -qxF "userknownhostsfile $D/kh" || { echo "userknownhostsfile not pinned" >&2; exit 1; }
printf '%s\n' "$ssh_cfg" | grep -qxF "globalknownhostsfile /dev/null" || { echo "globalknownhostsfile not cleared" >&2; exit 1; }
echo "smoke test OK"
