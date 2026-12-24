<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Sandbox of Vilna's background services

systemd can hide parts of the system from a service. This page says which of
Vilna's services got such limits, and why some did not. Sandro's and Gloxi's
own services were limited earlier.

## Limited

| Service | Runs as | What it loses |
|---|---|---|
| `vilna-people-sync` | root | the network, devices, `/home`, writes to `/usr` |
| `vilna-home-setup` | root | the network, devices, writes to `/usr` |
| `sandro-migrate` | root | the network, devices, `/home`, writes to `/usr` |
| `vilna-flatpak-defaults` | root | `/home`, writes to `/usr`, kernel settings |
| `vilna-cloud-sync@` | the person | setuid programs, namespaces, unusual sockets |
| `vilna-keyring-tpm` | the person | the same, and every socket but local ones |
| `vilna-windisk` | the person | namespaces, unusual sockets (it already had no setuid) |

The three root services have no `NoNewPrivileges=`: they start `useradd` or
`restorecon`, which must change SELinux domain.

User services get system call filters only. Options such as `ProtectSystem=`
or `PrivateTmp=` would give them their own mount namespace, in which setuid
programs stop working.

## Not limited

- `vilna-cloud-mount@`: rclone mounts with FUSE through the setuid
  `fusermount3`, and the mount must be visible to the whole session. Every
  one of these options would break one of the two.
- `vilna-deb-update` and `distrobox-upgrade-all`: rootless podman needs
  `newuidmap` with its file capabilities.
- `x86_64_v3-transactional-update`: it makes a system snapshot and runs rpm
  scripts and dracut inside it. A mistake here would break updates.

`tools/test_unit_sandbox.py` keeps these limits out of the units.

## Checking in a VM

```sh
sudo image/tests/unit-sandbox-check.sh <checkout> --throwaway-vm
```

The script adds and removes a person, so run it only in a VM you throw away.
