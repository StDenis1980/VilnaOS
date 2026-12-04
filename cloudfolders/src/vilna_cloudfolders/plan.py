# SPDX-License-Identifier: GPL-3.0-or-later
"""Turn the person's choice into the files and arguments of the two programs (ADR 0036).

- ``onedrive`` (abraunegg) keeps the ``local`` folders: its ``config`` and ``sync_list``
  in the account's own ``--confdir``.
- ``rclone mount`` shows the ``ondemand`` folders: filter rules that hide every folder
  that is ``local`` or ``off``, so each folder lives in exactly one place and the two
  programs never write into the same folder.

Pure functions, no I/O: the tests check the generated text directly.
"""

from __future__ import annotations

from vilna_cloudfolders.settings import BUILD_DIRS, Account, is_inside

SYNC_PASS_SECONDS = 300  # between passes over the folders kept here
VFS_MAX_AGE = "720h"


def _quote(value: str) -> str:
    # The onedrive config reads key = "value" with no escapes; a value never holds ".
    return '"' + value.replace('"', "") + '"'


def _by_depth(folders: dict[str, str]) -> list[tuple[str, str]]:
    """Deepest first, then by name: rules for a sub-folder come before its parent's."""
    return sorted(folders.items(), key=lambda kv: (-kv[0].count("/"), kv[0]))


def onedrive_config(account: Account) -> str:
    lines = [
        "# Written by Vilna «Хмарні теки» (vilna-cloud-folders). Changes here are replaced.",
        f"sync_dir = {_quote(str(account.sync_path()))}",
        # The client's own desktop notices are in English and say nothing the
        # window does not; the window and Gloxi report the state.
        'disable_notifications = "true"',
    ]
    if account.app_id:
        lines.append(f"application_id = {_quote(account.app_id)}")
    if account.skip_build_dirs:
        lines.append(f"skip_dir = {_quote('|'.join(BUILD_DIRS))}")
    return "\n".join(lines) + "\n"


def _parent_mode(account: Account, folder: str) -> str:
    """The mode the folder would have if it were not listed itself."""
    others = {f: m for f, m in account.folders.items() if f != folder}
    return Account(id=account.id, folders=others).mode_of(folder)


def sync_list(account: Account) -> str:
    """The ``sync_list`` of the ``onedrive`` client: exclusions first, then the folders kept.

    An empty list would make ``onedrive`` sync the whole account, so with no ``local``
    folder the sync service is not run at all (:func:`needs_sync`), and this returns "".
    """
    if not needs_sync(account):
        return ""
    excluded, included = [], []
    for folder, mode in _by_depth(account.folders):
        if mode == "local":
            included.append(f"/{folder}/")
        elif _parent_mode(account, folder) == "local":
            excluded.append(f"!/{folder}/")
    header = "# Written by Vilna «Хмарні теки». Folders kept on this device.\n"
    return header + "\n".join(excluded + included) + "\n"


def local_roots(account: Account) -> list[str]:
    """The folders kept here that are not already inside another kept folder.

    Each one is synced on its own (``onedrive --single-directory``), so ``onedrive``
    walks only these folders in the cloud and never the whole account.
    """
    return [f for f in account.local_folders() if _parent_mode(account, f) != "local"]


def needs_sync(account: Account) -> bool:
    return bool(account.local_folders())


def mount_filters(account: Account) -> list[str]:
    """``rclone --filter`` rules: hide ``local`` and ``off`` folders, show ``ondemand`` ones."""
    rules = []
    for folder, mode in _by_depth(account.folders):
        sign = "+" if mode == "ondemand" else "-"
        rules.append(f"{sign} /{folder}/**")
    return rules


def rclone_config_path(account: Account):
    return account.confdir().parent / "rclone.conf"


def mount_command(account: Account, rclone: str = "rclone") -> list[str]:
    cmd = [
        rclone,
        "mount",
        f"{account.id}:",
        str(account.mount_path()),
        "--config",
        str(rclone_config_path(account)),
        "--cache-dir",
        str(account.cache_dir()),
        "--vfs-cache-mode",
        "full",
        "--vfs-cache-max-size",
        f"{account.cache_limit_gb}G",
        "--vfs-cache-max-age",
        VFS_MAX_AGE,
        "--dir-cache-time",
        "5m",
        "--poll-interval",
        "1m",
    ]
    for rule in mount_filters(account):
        cmd += ["--filter", rule]
    return cmd


def where(account: Account, folder: str) -> str | None:
    """The folder on this device where the person finds a cloud folder, or None (``off``)."""
    mode = account.mode_of(folder)
    if mode == "off":
        return None
    base = account.sync_path() if mode == "local" else account.mount_path()
    return str(base / folder)


def touched_by_change(account: Account, folder: str) -> list[str]:
    """Listed folders inside ``folder`` (itself included): a mode change affects them too."""
    return sorted(f for f in account.folders if is_inside(f, folder))
