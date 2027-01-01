# Proxmox Backup Server (PBS) Off-Host Replication Runbook

Documents off-host / off-site replication for the Bioadventures Proxmox Backup Server datastore (`CODE-185`, follow-up from `CODE-120` Gap #10).

## 1. Overview & Topology

The primary PBS VM (`pve-backup`) runs on the same Proxmox host as the VMs it backs up, so a single host failure would affect both workloads and local backups. To eliminate that single point of failure, an off-site PBS container (`env-6/pbs`) runs on `dcknuc` and pulls backups from `pve-backup` to a dedicated 3.6T USB datastore (`usb`).

- **Source:** `pve-backup` datastore `backup` (configured as remote `pbsbio` on `dcknuc`).
- **Target:** `dcknuc` PBS container (`env-6/pbs`), datastore `usb` at `/mnt/usb/pbs-backups`.
- **GitOps source:** `stacks/dcknuc/pbs/compose.yaml` in `dark-vex/infra-cd-docker`.
- **Portainer catalog entry:** `"env-6/pbs"` in `terraform/portainer/stacks.tf` (no `env_vars` / 1Password item needed; PBS configuration and remote credentials live inside the preserved `pbs_pbs_etc` volume).

## 2. Datastore & Storage Safety

The container preserves all existing state via explicit external Docker resources:

- **External volumes:** `pbs_pbs_etc` (`/etc/proxmox-backup`), `pbs_pbs_lib` (`/var/lib/proxmox-backup`), `pbs_pbs_logs` (`/var/log/proxmox-backup`).
- **External network:** `pbs_default`.
- **Host bind mount:** `/mnt/usb/pbs-backups:/mnt/usb/pbs-backups`.

### Host mount requirements

- Mount `/mnt/usb` in `/etc/fstab` by filesystem **`UUID=`** with `nofail,noatime` — never by `/dev/sdX`, which can change across reboots.
- Always verify after a reboot, disk swap, or container recreate that the container sees the USB block device and **not** `overlay` or the host root filesystem:

```bash
docker exec pbs-pbs-1 df -h /mnt/usb/pbs-backups
```

- Because Docker bind mounts default to `rprivate`, host mounts or remounts performed while the container is running are **not** propagated into it. Always restart the container after mounting or replacing the USB disk.

## 3. Scheduled Jobs & Retention Policy

| Job | ID / Target | Schedule | Policy / Options |
|---|---|---|---|
| Remote Sync | `s-f6297833-b924` (`pbsbio/backup` → `usb`) | Daily at `21:00` | `remove-vanished: false`, `resync-corrupt: true` (auto-heals corrupt chunks detected by verify) |
| Garbage Collection | `datastore: usb` | `daily` | `notification-mode: notification-system` |
| Verification | `v-e1b4c80b-a290` (`usb`) | `sat 04:15` | `ignore-verified: true`, `outdated-after: 30` days |
| Prune | `default-usb-4db713fa-9f8d-4b5d-9` (`usb`) | `daily` | Target retention: `keep-daily: 7`, `keep-weekly: 4`, `keep-monthly: 6` |

Commands to apply/update prune retention and `resync-corrupt`:

```bash
docker exec pbs-pbs-1 proxmox-backup-manager prune-job update default-usb-4db713fa-9f8d-4b5d-9 \
  --keep-daily 7 --keep-weekly 4 --keep-monthly 6

docker exec pbs-pbs-1 proxmox-backup-manager sync-job update s-f6297833-b924 \
  --resync-corrupt true
```

## 4. USB Disk Replacement & Chunk Store Re-initialization

Replacing the USB disk preserves `remote.cfg`, `sync.cfg`, `prune.cfg`, `verification.cfg`, and `acl.cfg` in `pbs_pbs_etc`.

1. Format the new disk (`ext4`), update `/etc/fstab` with its `UUID=` and `nofail,noatime`, and mount it at `/mnt/usb`.
2. Ensure `/mnt/usb/pbs-backups` exists on the mounted USB disk, restart the PBS container if it was running before the mount, and confirm `df -h /mnt/usb/pbs-backups` inside the container shows the USB block device:

```bash
mkdir -p /mnt/usb/pbs-backups
docker restart pbs-pbs-1
docker exec pbs-pbs-1 df -h /mnt/usb/pbs-backups
```

3. Back up `datastore.cfg`, remove only the `datastore: usb` stanza, and re-initialize the chunk store:

```bash
docker exec pbs-pbs-1 bash -c '
  cp -a /etc/proxmox-backup/datastore.cfg /etc/proxmox-backup/datastore.cfg.bak
  chown backup:backup /mnt/usb/pbs-backups
  sed -i "/^datastore: usb$/,/^$/d" /etc/proxmox-backup/datastore.cfg
  proxmox-backup-manager datastore create usb /mnt/usb/pbs-backups
'
```

4. Restore `gc-schedule` and `notification-mode`:

```bash
docker exec pbs-pbs-1 proxmox-backup-manager datastore update usb \
  --gc-schedule daily --notification-mode notification-system
```

5. Trigger a fresh sync from the PBS UI (**Datastore `usb` → Sync Jobs → `s-f6297833-b924` → Run now**) or CLI:

```bash
docker exec pbs-pbs-1 proxmox-backup-manager sync-job run s-f6297833-b924
```

## 5. Recovery Verification (Quarterly Restore Test)

A green sync alone does not prove recoverability. Perform the following check once per quarter:

1. Confirm recent `OK` task statuses in the PBS UI (`Datastore: usb`) for both:
   - Remote Sync (`s-f6297833-b924`)
   - Verification (`v-e1b4c80b-a290`)
2. Test restoration using one of:
   - **File-level restore:** PBS UI → `Datastore: usb` → **Content** → select a recent snapshot → **File Restore** and verify a known file downloads cleanly.
   - **Isolated VM restore:** restore a VM snapshot to a non-conflicting temporary VMID with its NIC disconnected and `--start 0` on a Proxmox host, verify disk/filesystem integrity (or boot isolated), then destroy the temporary test VM.
3. Record the verification date and result in the operations ticket / maintenance log.

| Date | Snapshot tested | Method | Result |
|---|---|---|---|
| *(pending after initial re-sync)* | — | — | — |
