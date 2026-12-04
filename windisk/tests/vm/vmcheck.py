# SPDX-License-Identifier: GPL-3.0-or-later
"""Small helpers of windisk-vm-check.sh that are easier in Python than in shell.

vmcheck.py setx PATH NAME HEX      set an extended attribute (no attr package needed)
vmcheck.py xattrs PATH             print the NTFS reparse tag and attributes, read-only
vmcheck.py expect-ntfs3 JSON       the report of the test disk as ntfs3 shows it
vmcheck.py expect-ntfs3g JSON      the report of the test disk as ntfs-3g shows it
vmcheck.py cloud-only PART NAME…   mark the files NAME on the unmounted NTFS
                                   partition PART "only in the cloud"

Neither ntfs3 nor ntfs-3g lets one set RECALL_ON_DATA_ACCESS, so cloud-only
writes the bit into $STANDARD_INFORMATION of the file's MFT record directly.
Only for the made-up test image.
"""

import json
import os
import struct
import sys

RECALL_ON_DATA_ACCESS = 0x00400000


def _attributes(rec: bytes):
    """(type, offset, record bytes of the attribute) for each attribute."""
    off = struct.unpack_from("<H", rec, 0x14)[0]
    while off + 8 <= len(rec):
        kind, length = struct.unpack_from("<II", rec, off)
        if kind == 0xFFFFFFFF or length == 0:
            return
        yield kind, off, rec[off : off + length]
        off += length


def _content_offset(attr: bytes) -> int:
    return struct.unpack_from("<H", attr, 0x14)[0]


def _fixup(rec: bytearray, sector: int) -> None:
    usa, count = struct.unpack_from("<HH", rec, 4)
    for i in range(1, count):
        end = i * sector - 2
        rec[end : end + 2] = rec[usa + 2 * i : usa + 2 * i + 2]


def _mft_runs(rec: bytes, cluster: int):
    """(byte offset, byte length) of the $MFT data runs from record 0."""
    for kind, _off, attr in _attributes(rec):
        if kind != 0x80 or attr[8] != 1:
            continue
        pos, lcn = struct.unpack_from("<H", attr, 0x20)[0], 0
        while attr[pos]:
            nlen, noff = attr[pos] & 0xF, attr[pos] >> 4
            length = int.from_bytes(attr[pos + 1 : pos + 1 + nlen], "little")
            delta = int.from_bytes(
                attr[pos + 1 + nlen : pos + 1 + nlen + noff], "little", signed=True
            )
            lcn += delta
            yield lcn * cluster, length * cluster
            pos += 1 + nlen + noff
        return


def cloud_only(part: str, names: list[str]) -> int:
    wanted, done = set(names), set()
    with open(part, "r+b") as dev:
        boot = dev.read(512)
        sector = struct.unpack_from("<H", boot, 0x0B)[0]
        spc = boot[0x0D] if boot[0x0D] <= 0x80 else 1 << (256 - boot[0x0D])
        cluster = sector * spc
        per = struct.unpack_from("<b", boot, 0x40)[0]
        size = per * cluster if per > 0 else 1 << -per
        dev.seek(struct.unpack_from("<Q", boot, 0x30)[0] * cluster)
        first = bytearray(dev.read(size))
        _fixup(first, sector)
        for start, length in list(_mft_runs(bytes(first), cluster)):
            for pos in range(start, start + length, size):
                dev.seek(pos)
                rec = bytearray(dev.read(size))
                if rec[:4] != b"FILE" or not rec[0x16] & 1:
                    continue
                fixed = bytearray(rec)
                _fixup(fixed, sector)
                attrs = list(_attributes(bytes(fixed)))
                names_here = {
                    a[
                        _content_offset(a) + 0x42 : _content_offset(a)
                        + 0x42
                        + 2 * a[_content_offset(a) + 0x40]
                    ].decode("utf-16-le")
                    for kind, _o, a in attrs
                    if kind == 0x30
                }
                hit = names_here & wanted
                si = [(o, a) for kind, o, a in attrs if kind == 0x10]
                if not hit or not si:
                    continue
                at = si[0][0] + _content_offset(si[0][1]) + 0x20
                if at % sector >= sector - 2:
                    raise ValueError(f"attributes of {hit} sit on a sector end")
                fa = struct.unpack_from("<I", rec, at)[0] | RECALL_ON_DATA_ACCESS
                struct.pack_into("<I", rec, at, fa)
                dev.seek(pos)
                dev.write(rec)
                done |= hit
    for name in sorted(wanted - done):
        print(f"vmcheck: {name} not found", file=sys.stderr)
    return 0 if done == wanted else 1


def by_name(text: str) -> dict[str, dict]:
    return {r["folder"].rsplit("/", 1)[1]: r for r in json.loads(text)}


def main(args: list[str]) -> int:
    if args[:1] == ["cloud-only"] and len(args) >= 3:
        return cloud_only(args[1], args[2:])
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
