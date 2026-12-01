# SPDX-License-Identifier: GPL-3.0-or-later
"""Small helpers of windisk-vm-check.sh that are easier in Python than in shell.

vmcheck.py setx PATH NAME HEX      set an extended attribute (no attr package needed)
vmcheck.py xattrs PATH             print the NTFS reparse tag and attributes, read-only
vmcheck.py expect-ntfs3 JSON       the report of the test disk as ntfs3 shows it
vmcheck.py expect-ntfs3g JSON      the report of the test disk as ntfs-3g shows it
"""

import json
import os
import sys


def by_name(text: str) -> dict[str, dict]:
    return {r["folder"].rsplit("/", 1)[1]: r for r in json.loads(text)}


def main(args: list[str]) -> int:
    if args[:1] == ["setx"] and len(args) == 4:
        os.setxattr(args[1], args[2], bytes.fromhex(args[3]), follow_symlinks=False)
        return 0
    if args[:1] == ["xattrs"] and len(args) == 2:
        for name in ("system.ntfs_reparse_data", "system.ntfs_attrib_be"):
            try:
                value = os.getxattr(args[1], name, follow_symlinks=False)
                print(" ", name, value[:8].hex())
            except OSError as err:
                print(" ", name, "-", err.strerror)
        return 0
    if args[:1] == ["expect-ntfs3"] and len(args) == 2:
        r = by_name(args[1])
        ok = (
            r["OneDrive"]["cloud_only"] == 2
            and r["OneDrive"]["local"] >= 1
            and r["Dropbox"]["cloud_only"] == 0
            and not r["Dropbox"]["unreadable"]
            and "Documents" not in r
        )
        return 0 if ok else 1
    if args[:1] == ["expect-ntfs3g"] and len(args) == 2:
        return 0 if by_name(args[1])["OneDrive"]["unreadable"] else 1
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (OSError, ValueError, KeyError, IndexError) as err:
        print(f"vmcheck: {err}", file=sys.stderr)
        sys.exit(1)
