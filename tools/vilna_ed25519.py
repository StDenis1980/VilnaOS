#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Ed25519 (RFC 8032) with the Python standard library only.

The Python standard library has no public-key signatures and the tools in tools/ may not add a
dependency, so this is the plain reference algorithm of RFC 8032, section 5.1, over `hashlib` and
integers. It is meant for OFFLINE tools that sign or check a few kilobytes now and then (the
enrolment bundle, tools/vilna_enroll_bundle.py), not for a service that signs all day.

Read this before you use it for anything else:

 - It is NOT constant time. A person who can time a signing on the machine that signs could learn
   the private key. Sign on a computer that only you use, not on a shared server.
 - Verification is strict: the signature must be exactly 64 bytes, S must be below the group order,
   the point R and the public key must be canonical encodings of points on the curve, and a public
   key of small order is refused. A signature that a lax verifier accepts can be refused here;
   a signature made by `sign` is always accepted.
 - Keys are 32 bytes. The "private key" is the 32-byte seed of RFC 8032; the public key is derived
   from it. Both are written as 64 lowercase hex characters by the tools.

The code is checked against the test vectors of RFC 8032, section 7.1, in tools/test_vilna_ed25519.py.
"""

from __future__ import annotations

import hashlib

__all__ = ["public_key", "sign", "verify", "KeyError_"]

_P = 2**255 - 19
_L = 2**252 + 27742317777372353535851937790883648493
_D = (-121665 * pow(121666, _P - 2, _P)) % _P
_I = pow(2, (_P - 1) // 4, _P)  # a square root of -1
_BY = (4 * pow(5, _P - 2, _P)) % _P


class KeyError_(ValueError):
    """A key or a signature that is not 32 or 64 bytes."""


def _recover_x(y: int, sign_bit: int) -> int | None:
    xx = ((y * y - 1) * pow(_D * y * y + 1, _P - 2, _P)) % _P
    x = pow(xx, (_P + 3) // 8, _P)
    if (x * x - xx) % _P != 0:
        x = (x * _I) % _P
    if (x * x - xx) % _P != 0:
        return None
    if x == 0 and sign_bit:
        return None
    if x & 1 != sign_bit:
        x = _P - x
    return x


_BX = _recover_x(_BY, 0)
_B = (_BX, _BY, 1, (_BX * _BY) % _P)  # extended coordinates (X, Y, Z, T)
_ZERO = (0, 1, 1, 0)


def _add(p, q):
    a = ((p[1] - p[0]) * (q[1] - q[0])) % _P
    b = ((p[1] + p[0]) * (q[1] + q[0])) % _P
    c = (2 * p[3] * q[3] * _D) % _P
    d = (2 * p[2] * q[2]) % _P
    e, f, g, h = b - a, d - c, d + c, b + a
    return ((e * f) % _P, (g * h) % _P, (f * g) % _P, (e * h) % _P)


def _mul(scalar: int, point):
    result = _ZERO
    while scalar > 0:
        if scalar & 1:
            result = _add(result, point)
        point = _add(point, point)
        scalar >>= 1
    return result


def _equal(p, q) -> bool:
    return (p[0] * q[2] - q[0] * p[2]) % _P == 0 and (
        p[1] * q[2] - q[1] * p[2]
    ) % _P == 0


def _encode(point) -> bytes:
    zinv = pow(point[2], _P - 2, _P)
    x = (point[0] * zinv) % _P
    y = (point[1] * zinv) % _P
    return int.to_bytes(y | ((x & 1) << 255), 32, "little")


def _decode(data: bytes):
    """The point for a canonical 32-byte encoding, or None."""
    if len(data) != 32:
        return None
    n = int.from_bytes(data, "little")
    y = n & ((1 << 255) - 1)
    if y >= _P:  # not canonical
        return None
    x = _recover_x(y, n >> 255)
    if x is None:
        return None
    return (x, y, 1, (x * y) % _P)


def _small_order(point) -> bool:
    return _equal(_mul(8, point), _ZERO)


def _hash_int(data: bytes) -> int:
    return int.from_bytes(hashlib.sha512(data).digest(), "little")


def _expand(seed: bytes) -> tuple[int, bytes]:
    if len(seed) != 32:
        raise KeyError_("a private key is 32 bytes")
    digest = hashlib.sha512(seed).digest()
    a = int.from_bytes(digest[:32], "little")
    a &= (1 << 254) - 8
    a |= 1 << 254
    return a, digest[32:]


def public_key(seed: bytes) -> bytes:
    """The 32-byte public key for a 32-byte private seed."""
    a, _ = _expand(seed)
    return _encode(_mul(a, _B))


def sign(seed: bytes, message: bytes) -> bytes:
    """The 64-byte signature of `message`."""
    a, prefix = _expand(seed)
    pub = _encode(_mul(a, _B))
    r = _hash_int(prefix + message) % _L
    big_r = _encode(_mul(r, _B))
    k = _hash_int(big_r + pub + message) % _L
    s = (r + k * a) % _L
    return big_r + int.to_bytes(s, 32, "little")


def verify(pub: bytes, message: bytes, signature: bytes) -> bool:
    """True only for a signature that `sign` could have made for this key. Never raises."""
    if len(pub) != 32 or len(signature) != 64:
        return False
    point_a = _decode(pub)
    point_r = _decode(signature[:32])
    if point_a is None or point_r is None:
        return False
    if _small_order(point_a):
        return False
    s = int.from_bytes(signature[32:], "little")
    if s >= _L:
        return False
    k = _hash_int(signature[:32] + pub + message) % _L
    left = _mul(s, _B)
    right = _add(point_r, _mul(k, point_a))
    return _equal(left, right)
