/* SPDX-License-Identifier: GPL-3.0-or-later */
/* Tests for vilna-fingerprint-conf.c, run in the %check of fprintd.spec. */

#include "vilna-fingerprint-conf.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static int failures = 0;

static void
check (const char *what, const char *text, unsigned want_tries, unsigned want_timeout)
{
  char path[] = "/tmp/vilna-fp-XXXXXX";
  unsigned tries = 0, timeout = 0;
  int fd = mkstemp (path);
  FILE *f;

  if (fd < 0)
    {
      perror ("mkstemp");
      exit (2);
    }
  f = fdopen (fd, "w");
  fputs (text, f);
  fclose (f);
  vilna_fingerprint_conf_read (path, &tries, &timeout);
  unlink (path);
  if (tries != want_tries || timeout != want_timeout)
    {
      fprintf (stderr, "FAIL %s: got %u/%u, want %u/%u\n", what, tries, timeout, want_tries, want_timeout);
      failures++;
    }
}

int
main (void)
{
  unsigned tries = 0, timeout = 0;
  char big[8192];

  vilna_fingerprint_conf_read ("/nonexistent/vilna/fingerprint.conf", &tries, &timeout);
  if (tries != 5 || timeout != 30)
    {
      fprintf (stderr, "FAIL missing file: got %u/%u\n", tries, timeout);
      failures++;
    }

  check ("written by the helper", "# Vilna\nMAX_TRIES=7\nTIMEOUT=45\n", 7, 45);
  check ("spaces and CRLF", "  MAX_TRIES = 2 \r\n\tTIMEOUT\t=\t120\r\n", 2, 120);
  check ("empty", "", 5, 30);
  check ("out of range", "MAX_TRIES=0\nTIMEOUT=9\n", 5, 30);
  check ("too big", "MAX_TRIES=11\nTIMEOUT=121\n", 5, 30);
  check ("not numbers", "MAX_TRIES=-3\nTIMEOUT=30s\n", 5, 30);
  check ("overflowing", "MAX_TRIES=99999999999999999999\nTIMEOUT=0x20\n", 5, 30);
  check ("quoted and unknown keys", "MAX_TRIES=\"4\"\nFOO=1\nTIMEOUT\n=3\n", 5, 30);
  check ("last one wins", "MAX_TRIES=3\nMAX_TRIES=8\n", 8, 30);
  check ("commented out", "#MAX_TRIES=9\n", 5, 30);

  /* A long junk line and a file over 4 KiB: no overflow, the rest ignored. */
  memset (big, 'x', sizeof big - 1);
  big[sizeof big - 1] = '\0';
  check ("long line", big, 5, 30);
  {
    char text[9000];
    size_t i;
    text[0] = '\0';
    for (i = 0; i < 420; i++)
      strcat (text, "# padding\n");
    strcat (text, "MAX_TRIES=9\n");
    check ("value after 4 KiB is ignored", text, 5, 30);
  }

  if (failures)
    return 1;
  puts ("vilna-fingerprint-conf: all tests passed");
  return 0;
}
