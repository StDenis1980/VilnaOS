#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/vilna_ed25519.py: the vectors of RFC 8032 and the refusals of a strict verifier."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # noqa: E402
import vilna_ed25519 as ed  # noqa: E402

# RFC 8032, section 7.1: tests 1 and 2.
VECTORS = [
    (
        "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60",
        "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a",
        "",
        "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b",
    ),
    (
        "4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb",
        "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c",
        "72",
        "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00",
    ),
]
L = 2**252 + 27742317777372353535851937790883648493
SEED = bytes.fromhex(VECTORS[0][0])
PUB = ed.public_key(SEED)
MSG = b"an enrolment bundle"


class Vectors(unittest.TestCase):
    def test_the_rfc_vectors(self):
        for seed, pub, msg, sig in VECTORS:
            seed_b, msg_b = bytes.fromhex(seed), bytes.fromhex(msg)
            self.assertEqual(ed.public_key(seed_b).hex(), pub)
            self.assertEqual(ed.sign(seed_b, msg_b).hex(), sig)
            self.assertTrue(ed.verify(bytes.fromhex(pub), msg_b, bytes.fromhex(sig)))


class Refusals(unittest.TestCase):
    def setUp(self):
        self.sig = ed.sign(SEED, MSG)

    def test_a_good_signature_passes_and_a_changed_one_does_not(self):
        self.assertTrue(ed.verify(PUB, MSG, self.sig))
        self.assertFalse(ed.verify(PUB, MSG + b"x", self.sig))
        for i in range(64):
            for bit in (0, 7):
                bad = bytearray(self.sig)
                bad[i] ^= 1 << bit
                self.assertFalse(ed.verify(PUB, MSG, bytes(bad)), (i, bit))

    def test_another_key_does_not_pass(self):
        other = ed.public_key(bytes(range(32)))
        self.assertFalse(ed.verify(other, MSG, self.sig))

    def test_wrong_lengths_do_not_raise(self):
        for sig in (b"", self.sig[:63], self.sig + b"\0"):
            self.assertFalse(ed.verify(PUB, MSG, sig))
        for pub in (b"", PUB[:31], PUB + b"\0"):
            self.assertFalse(ed.verify(pub, MSG, self.sig))
        with self.assertRaises(ed.KeyError_):
            ed.sign(b"short", MSG)

    def test_a_signature_with_s_plus_the_order_is_refused(self):
        s = int.from_bytes(self.sig[32:], "little") + L
        forged = self.sig[:32] + s.to_bytes(32, "little")
        self.assertFalse(ed.verify(PUB, MSG, forged))

    def test_a_key_of_small_order_is_refused(self):
        identity = b"\x01" + bytes(31)
        self.assertFalse(ed.verify(identity, MSG, identity + bytes(32)))

    def test_a_key_that_is_not_a_canonical_point_is_refused(self):
        too_big = (2**255 - 19).to_bytes(32, "little")  # y equal to the field prime
        self.assertFalse(ed.verify(too_big, MSG, self.sig))
        self.assertFalse(ed.verify(PUB, MSG, too_big + self.sig[32:]))

    def test_signing_is_deterministic(self):
        self.assertEqual(ed.sign(SEED, MSG), ed.sign(SEED, MSG))


if __name__ == "__main__":
    unittest.main()
