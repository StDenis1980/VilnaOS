/* SPDX-License-Identifier: GPL-3.0-or-later */
/*
 * Vilna: how many fingerprint tries pam_fprintd gives before it falls
 * back to the password, read from /etc/vilna/fingerprint.conf (written by
 * vilna-fingerprint-settings, the «Fingerprint» page of the Vilna
 * settings), and no time limit. Arguments on the PAM line (max-tries=,
 * timeout=) still win.
 */
#pragma once

#include <limits.h>

#define VILNA_FINGERPRINT_CONF "/etc/vilna/fingerprint.conf"

/* Vilna's defaults (Denys, 2026-11-30): the small CB2000-class sensors
 * match the right finger about 7 times in 10, so 3 tries (upstream)
 * often ended at the password; 5 tries give about 99 %. */
#define VILNA_FINGERPRINT_TRIES 5

/* No time limit (Denys, 2026-12-02). pam_fprintd runs only in GDM's
 * gdm-fingerprint service, the login and lock screens, where the password
 * field is open beside it. When the time ran out pam_fprintd returned
 * PAM_AUTHINFO_UNAVAIL, GNOME took the fingerprint for unavailable and the
 * finger did nothing until the screen was shown again. UINT_MAX is
 * pam_fprintd's own "no limit" (timeout=-1 on the PAM line). The file's
 * old TIMEOUT= key is ignored. */
#define VILNA_FINGERPRINT_TIMEOUT UINT_MAX

#define VILNA_FINGERPRINT_TRIES_MIN 1
#define VILNA_FINGERPRINT_TRIES_MAX 10

/* Sets *tries from the file at path, or to Vilna's default when the file
 * is missing or the value is not a whole number in its range. Reads at
 * most 4 KiB and never fails. */
void vilna_fingerprint_conf_read (const char *path, unsigned *tries);
