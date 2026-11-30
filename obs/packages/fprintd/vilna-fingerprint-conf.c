/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Vilna: fingerprint tries and timeout from a file (vilna-fingerprint-conf.h). */

#include "vilna-fingerprint-conf.h"

#include <ctype.h>
#include <stdio.h>
#include <string.h>

/* A whole number from min to max, or -1. Only digits, at most 3. */
static int
vilna_number_in (const char *s, int min, int max)
{
  int value = 0;
  int digits = 0;

  for (; *s != '\0'; s++)
    {
      if (!isdigit ((unsigned char) *s) || ++digits > 3)
        return -1;
      value = value * 10 + (*s - '0');
    }
  if (digits == 0 || value < min || value > max)
    return -1;
  return value;
}

/* Strips spaces, tabs and a line end at both ends, in place. */
static char *
vilna_strip (char *s)
{
  char *end;

  while (*s == ' ' || *s == '\t')
    s++;
  end = s + strlen (s);
  while (end > s && (end[-1] == ' ' || end[-1] == '\t' || end[-1] == '\n' || end[-1] == '\r'))
    *--end = '\0';
  return s;
}

void
vilna_fingerprint_conf_read (const char *path, unsigned *tries, unsigned *timeout)
{
  char line[256];
  size_t total = 0;
  FILE *file;

  *tries = VILNA_FINGERPRINT_TRIES;
  *timeout = VILNA_FINGERPRINT_TIMEOUT;

  file = fopen (path, "re");
  if (file == NULL)
    return;

  while (fgets (line, sizeof line, file) != NULL)
    {
      char *key, *value, *eq;
      int n;

      total += strlen (line);
      if (total > 4096)
        break;
      key = vilna_strip (line);
      if (*key == '#' || *key == '\0')
        continue;
      eq = strchr (key, '=');
      if (eq == NULL)
        continue;
      *eq = '\0';
      value = vilna_strip (eq + 1);
      key = vilna_strip (key);

      if (strcmp (key, "MAX_TRIES") == 0)
        {
          n = vilna_number_in (value, VILNA_FINGERPRINT_TRIES_MIN, VILNA_FINGERPRINT_TRIES_MAX);
          if (n > 0)
            *tries = (unsigned) n;
        }
      else if (strcmp (key, "TIMEOUT") == 0)
        {
          n = vilna_number_in (value, VILNA_FINGERPRINT_TIMEOUT_MIN, VILNA_FINGERPRINT_TIMEOUT_MAX);
          if (n > 0)
            *timeout = (unsigned) n;
        }
    }
  fclose (file);
}
