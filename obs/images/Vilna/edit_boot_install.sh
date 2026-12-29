#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# KIWI runs this after "bootctl install", outside the chroot, in the image
# root, with the raw disk and the root (or boot) device as arguments.
set -euxo pipefail

# The shim on the EFI partition, or the disk does not start with Secure
# Boot on: KIWI's systemd_boot runs only "bootctl install" (its
# secure_boot_install does nothing), so the ESP gets systemd-boot alone,
# signed by openSUSE. Lay the files out as "sdbootutil --secure-boot
# install" does: it then sees the shim and keeps it on every update.
# grub.efi is the name shim starts; in EFI/BOOT fallback.efi reads
# boot.csv and makes the firmware entry. disk.sh is too early for this:
# the loader is not there yet and bootctl would overwrite BOOTX64.EFI.
# The disk is still on KIWI's loop device, which refuses a second loop over
# the same file: mount the EFI partition of that device.
disk=$1
nr=$(partx -rgo NR,TYPE "$disk" |
	awk 'tolower($2) == "c12a7328-f81f-11d2-ba4b-00a0c93ec93b" { print $1; exit }')
test -n "$nr"
esp=boot/efi
mount -t vfat "${2%p*}p$nr" "$esp"
trap 'umount "$esp"' EXIT

shimdir=usr/share/efi/x86_64
loader=$esp/EFI/systemd/systemd-bootx64.efi
test -f "$loader"
install -D "$shimdir/shim.efi" "$esp/EFI/systemd/shim.efi"
install -D "$shimdir/MokManager.efi" "$esp/EFI/systemd/MokManager.efi"
install -D "$loader" "$esp/EFI/systemd/grub.efi"
install -D "$shimdir/shim.efi" "$esp/EFI/BOOT/BOOTX64.EFI"
install -D "$shimdir/MokManager.efi" "$esp/EFI/BOOT/MokManager.efi"
install -D "$shimdir/fallback.efi" "$esp/EFI/BOOT/fallback.efi"
{ printf '\377\376'; printf 'shim.efi,Vilna Boot Manager\n' | iconv -f ascii -t ucs-2le; } >"$esp/EFI/systemd/boot.csv"
# "sdbootutil install" leaves this file too. Without it is-installed says
# no and force-update does nothing.
(. etc/os-release && echo "$ID") >"$esp/EFI/systemd/installed_by_sdbootutil"
# Release gate on what really is on the EFI partition.
chroot . vilna-shim-check /boot/efi/EFI/BOOT/BOOTX64.EFI /boot/efi/EFI/systemd/shim.efi
