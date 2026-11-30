/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Vilna: how many fingerprint tries and how many seconds pam_fprintd
 * gives before it falls back to the password, read from
 * /etc/vilna/fingerprint.conf (written by vilna-fingerprint-settings,
 * the «Fingerprint» page of the Vilna settings). Arguments on the PAM
 * line (max-tries=, timeout=) still win over the file.
 */
#pragma once

#define VILNA_FINGERPRINT_CONF "/etc/vilna/fingerprint.conf"

/* Vilna's defaults (Denys, 2026-11-30): the small CB2000-class sensors
 * match the right finger about 7 times in 10, so 3 tries (upstream)
 * often ended at the password; 5 tries give about 99 %. */
#define VILNA_FINGERPRINT_TRIES 5
#define VILNA_FINGERPRINT_TIMEOUT 30

#define VILNA_FINGERPRINT_TRIES_MIN 1
#define VILNA_FINGERPRINT_TRIES_MAX 10
#define VILNA_FINGERPRINT_TIMEOUT_MIN 10
#define VILNA_FINGERPRINT_TIMEOUT_MAX 120

/* Sets *tries and *timeout from the file at path, or to Vilna's defaults
 * when the file is missing or a value is not a whole number in its range.
 * Reads at most 4 KiB and never fails. */
void vilna_fingerprint_conf_read (const char *path, unsigned *tries, unsigned *timeout);
