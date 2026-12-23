# SPDX-License-Identifier: GPL-3.0-or-later
"""Sealing the memory file (ADR 0040).

The facts the person asked Gloxi to remember are written as one sealed
blob: ``MAGIC`` + a fresh 12-byte nonce + AES-256-GCM ciphertext. The key is
256 random bits made on this computer and kept in GNOME Keyring through
``secret-tool`` (in the Vilna image it moves to systemd-creds with TPM2, as
for backups). It never sits next to the file. Without a key store nothing
is written: the memory is off rather than kept in plain text.

``cryptography`` is imported only when a blob is sealed or opened, so Gloxi
without memory does not need it.
"""

from __future__ import annotations

import base64
import os
import secrets
import subprocess
from collections.abc import Callable
from typing import Protocol

MAGIC = b"GLXMEM1\n"
NONCE_LEN = 12
KEY_LEN = 32
SERVICE = "gloxi-memory"
# Everything after the magic is at least a nonce and the 16-byte GCM tag.
MIN_BLOB = len(MAGIC) + NONCE_LEN + 16


class VaultError(Exception):
    """The blob cannot be sealed or opened; ``code`` says why."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class KeyStore(Protocol):
    def get(self) -> bytes | None: ...

    def create(self) -> bytes: ...


Runner = Callable[..., subprocess.CompletedProcess]


class SecretToolKeys:
    """The key in GNOME Keyring (``secret-tool``, package libsecret-tools)."""

    def __init__(self, tool: str = "secret-tool", run: Runner = subprocess.run) -> None:
        self.tool = tool
        self._run = run

    def _attrs(self) -> list[str]:
        return ["service", SERVICE, "item", "key"]

    def get(self) -> bytes | None:
        try:
            done = self._run(
                [self.tool, "lookup", *self._attrs()],
                capture_output=True,
                timeout=15,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise VaultError("nokeystore") from exc
        if done.returncode != 0 or not done.stdout.strip():
            return None
        try:
            key = base64.urlsafe_b64decode(
                done.stdout.strip() + b"=" * (-len(done.stdout.strip()) % 4)
            )
        except ValueError as exc:
            raise VaultError("badkey") from exc
        if len(key) != KEY_LEN:
            raise VaultError("badkey")
        return key

    def create(self) -> bytes:
        key = secrets.token_bytes(KEY_LEN)
        text = base64.urlsafe_b64encode(key).rstrip(b"=")
        try:
            done = self._run(
                [self.tool, "store", "--label=Gloxi memory", *self._attrs()],
                input=text,
                capture_output=True,
                timeout=15,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise VaultError("nokeystore") from exc
        if done.returncode != 0:
            raise VaultError("nokeystore")
        return key


def is_sealed(blob: bytes) -> bool:
    return blob.startswith(MAGIC)


def _aead(key: bytes):
    if len(key) != KEY_LEN:
        raise VaultError("badkey")
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError as exc:
        raise VaultError("nocrypto") from exc
    return AESGCM(key)


def seal(plain: bytes, key: bytes) -> bytes:
    nonce = os.urandom(NONCE_LEN)
    return MAGIC + nonce + _aead(key).encrypt(nonce, plain, MAGIC)


def unseal(blob: bytes, key: bytes) -> bytes:
    if not is_sealed(blob) or len(blob) < MIN_BLOB:
        raise VaultError("damaged")
    nonce = blob[len(MAGIC) : len(MAGIC) + NONCE_LEN]
    try:
        return _aead(key).decrypt(nonce, blob[len(MAGIC) + NONCE_LEN :], MAGIC)
    except VaultError:
        raise
    except Exception as exc:  # InvalidTag: wrong key or a changed file
        raise VaultError("wrongkey") from exc


class LibsecretKeys:
    """The key through libsecret (the Secret Service), as inside the Flatpak.

    Needs PyGObject and the Secret typelib, which the GNOME runtime has. In the
    sandbox libsecret keeps the key in a file of the app's own data, sealed with
    the secret the Secret portal gives, so no ``--talk-name`` is needed
    (checked on KLX, 22.12.2026).
    """

    def __init__(self) -> None:
        try:
            import gi

            gi.require_version("Secret", "1")
            from gi.repository import Secret
        except (ImportError, ValueError) as exc:
            raise VaultError("nokeystore") from exc
        self._secret = Secret
        self._schema = Secret.Schema.new(
            "org.vilna.GloxiMemory",
            Secret.SchemaFlags.NONE,
            {"item": Secret.SchemaAttributeType.STRING},
        )

    def get(self) -> bytes | None:
        try:
            text = self._secret.password_lookup_sync(self._schema, {"item": "key"}, None)
        except Exception as exc:  # GLib.Error: the keyring is locked or absent
            raise VaultError("nokeystore") from exc
        if not text:
            return None
        try:
            key = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
        except ValueError as exc:
            raise VaultError("badkey") from exc
        if len(key) != KEY_LEN:
            raise VaultError("badkey")
        return key

    def create(self) -> bytes:
        key = secrets.token_bytes(KEY_LEN)
        text = base64.urlsafe_b64encode(key).rstrip(b"=").decode("ascii")
        try:
            ok = self._secret.password_store_sync(
                self._schema,
                {"item": "key"},
                self._secret.COLLECTION_DEFAULT,
                "Gloxi memory",
                text,
                None,
            )
        except Exception as exc:
            raise VaultError("nokeystore") from exc
        if not ok:
            raise VaultError("nokeystore")
        return key


def default_keystore() -> KeyStore:
    """libsecret where PyGObject has it (the Flatpak), else ``secret-tool``."""
    try:
        return LibsecretKeys()
    except VaultError:
        return SecretToolKeys()
