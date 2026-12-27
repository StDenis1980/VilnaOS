# SPDX-License-Identifier: GPL-3.0-or-later
"""What «Хмарні теки» does: change modes, apply them, report the state (ADR 0036).

The window, the command line and (through ``mcp/cloudfolders`` and Sandro) Gloxi all
go through :class:`CloudFolders`. Every outside program is run through ``run`` so the
tests can stand in for ``systemctl``, ``onedrive``, ``rclone``, ``gio`` and
``journalctl``.

Levels (ADR 0036, 7): a change that only adds data on the device or changes a limit is
R2; a change that removes the copy on the device or stops a folder from syncing is R3,
and :meth:`CloudFolders.set_mode` refuses it unless ``confirmed`` (Sandro asks the
person first; in a terminal, the command asks).
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import subprocess
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from vilna_cloudfolders import foreign, plan
from vilna_cloudfolders.settings import (
    MAX_CACHE_GB,
    MIN_CACHE_GB,
    MODES,
    Account,
    Settings,
    SettingsError,
    check_account,
    clean_folder,
    load,
    save,
    write_private,
)

SYNC_UNIT = "vilna-cloud-sync@{}.service"
MOUNT_UNIT = "vilna-cloud-mount@{}.service"
RESYNC_MARK = "resync-needed"
QUICK = 20.0
UPLOAD_TIMEOUT = 40.0  # below the 50 s the MCP server gives one call
MAX_ERRORS = 5
MAX_LISTED = 300
# What the onedrive client logs at the end of a full pass (2.4: "OneDrive", 2.5:
# "Microsoft OneDrive").
# The line run_sync logs after a pass over every folder kept here went through.
PASS_DONE = "Vilna: every folder kept on this device is up to date"
SYNC_COMPLETE = re.compile(
    rf"{re.escape(PASS_DONE)}|Sync with (?:Microsoft )?OneDrive is complete", re.IGNORECASE
)


# The state of a folder as Files shows it: GVfs keeps ``metadata::emblems`` and Files
# draws the icon ``emblem-<name>`` (docs/design/icons/system, symbolic/emblems).
EMBLEMS = {
    "local": "vilna-cloud-local",
    "ondemand": "vilna-cloud-ondemand",
    "syncing": "vilna-cloud-syncing",
    "error": "vilna-cloud-error",
}


class CloudError(Exception):
    """Something that did not work; the message is for the person (and for Gloxi)."""


@dataclass
class Result:
    returncode: int
    stdout: str = ""
    stderr: str = ""


Runner = Callable[[Sequence[str], float], Result]


def run_process(cmd: Sequence[str], timeout: float) -> Result:
    try:
        p = subprocess.run(
            list(cmd),
            capture_output=True,
            text=True,
            errors="replace",
            stdin=subprocess.DEVNULL,
            timeout=timeout,
        )
    except FileNotFoundError:
        return Result(127, "", f"{cmd[0]} is not installed")
    except subprocess.TimeoutExpired:
        return Result(124, "", f"{cmd[0]} took too long")
    return Result(p.returncode, p.stdout, p.stderr)


def needs_confirmation(account: Account, folder: str, mode: str) -> bool:
    """R3: the change removes the copy on the device, or stops the folder from syncing."""
    return mode == "off" or (account.mode_of(folder) == "local" and mode != "local")


def _last_line(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1][:300] if lines else ""


class CloudFolders:
    def __init__(
        self,
        settings_file: Path | None = None,
        run: Runner = run_process,
    ) -> None:
        self.settings_file = settings_file
        self.run = run

    # -- settings ---------------------------------------------------------------------

    def load(self) -> Settings:
        try:
            return load(self.settings_file)
        except SettingsError as e:
            raise CloudError(str(e)) from None

    def _save(self, settings: Settings) -> None:
        save(settings, self.settings_file)

    def _account(self, settings: Settings, account_id: str | None) -> Account:
        try:
            return settings.get(account_id)
        except SettingsError as e:
            raise CloudError(str(e)) from None

    def add_account(self, account_id: str, **fields: Any) -> dict[str, Any]:
        """For the person only: a new account (not signed in yet)."""
        settings = self.load()
        if any(a.id == account_id for a in settings.accounts):
            raise CloudError(f"account '{account_id}' already exists")
        try:
            account = check_account(Account(id=account_id, **fields))
        except (SettingsError, TypeError) as e:
            raise CloudError(str(e)) from None
        settings.accounts.append(account)
        self._save(settings)
        return {"account": account.id, "added": True}

    def set_app_id(self, account_id: str, app_id: str) -> Account:
        """Record which application the account signed in with; returns the account."""
        settings = self.load()
        account = self._account(settings, account_id)
        account.app_id = app_id
        try:
            check_account(account)
        except SettingsError as e:
            raise CloudError(str(e)) from None
        self._save(settings)
        return account

    def remove_account(self, account_id: str) -> dict[str, Any]:
        """For the person only: forget an account here, with its sign-ins and cache.

        The files kept on the device stay. The sign-ins go too: an account added again
        under the same name must not find the old tokens and look signed in.
        """
        settings = self.load()
        account = self._account(settings, account_id)
        self._units("stop", account, sync=True, mount=True)
        settings.accounts = [a for a in settings.accounts if a.id != account.id]
        self._save(settings)
        for path in (account.confdir().parent, account.cache_dir()):
            shutil.rmtree(path, ignore_errors=True)
        return {"account": account.id, "removed": True, "files_kept": str(account.sync_path())}

    # -- state ------------------------------------------------------------------------

    def _active(self, unit: str) -> bool:
        return (
            self.run(["systemctl", "--user", "is-active", "--quiet", unit], QUICK).returncode == 0
        )

    def _errors(self, unit: str, since: str) -> list[str]:
        r = self.run(
            [
                "journalctl", "--user", "-u", unit, "-p", "warning", "--since", since,
                "-n", str(MAX_ERRORS), "-o", "cat", "--no-pager",
            ],
            QUICK,
        )  # fmt: skip
        if r.returncode != 0:
            return []
        return [line.strip()[:300] for line in r.stdout.splitlines() if line.strip()]

    def _first_sync_done(self, unit: str) -> bool:
        """Whether the sync service has finished a full pass since it last started.

        The ``onedrive`` client first walks the whole account; until it logs that a
        sync is complete, folders kept here may still be missing.
        """
        r = self.run(
            ["systemctl", "--user", "show", "-p", "ActiveEnterTimestamp", "--value",
             "--timestamp=unix", unit],
            QUICK,
        )  # fmt: skip
        since = r.stdout.strip() if r.returncode == 0 else ""
        if not since.startswith("@"):
            return True  # cannot tell; do not claim a sync is running
        r = self.run(
            ["journalctl", "--user", "-u", unit, "--since", since, "-o", "cat", "--no-pager"],
            QUICK,
        )
        if r.returncode != 0:
            return True
        return SYNC_COMPLETE.search(r.stdout) is not None

    @staticmethod
    def _since_sign_in(account: Account) -> str:
        """``journalctl --since``: the last sign-in, or a day ago if that is later."""
        newest = time.time() - 86400
        for path in (account.confdir() / "refresh_token", plan.rclone_config_path(account)):
            with contextlib.suppress(OSError):
                newest = max(newest, path.stat().st_mtime)
        return f"@{int(newest)}"

    @staticmethod
    def signed_in(account: Account) -> dict[str, bool]:
        """Whether each program has a sign-in. The tokens themselves are never read."""
        rclone_conf = plan.rclone_config_path(account)
        has_rclone = False
        try:
            section = None
            for line in rclone_conf.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if line.startswith("[") and line.endswith("]"):
                    section = line[1:-1]
                elif section == account.id and line.split("=", 1)[0].strip() == "token":
                    has_rclone = True
        except OSError:
            pass
        return {
            "sync": (account.confdir() / "refresh_token").is_file(),
            "on_demand": has_rclone,
        }

    @staticmethod
    def cache_bytes(account: Account) -> int:
        total = 0
        for root, _dirs, files in os.walk(account.cache_dir()):
            for name in files:
                try:
                    st = os.lstat(os.path.join(root, name))
                except OSError:
                    continue
                # Blocks really used: the VFS cache holds sparse files.
                total += getattr(st, "st_blocks", 0) * 512 or st.st_size
        return total

    def account_status(self, account: Account) -> dict[str, Any]:
        sync_unit, mount_unit = SYNC_UNIT.format(account.id), MOUNT_UNIT.format(account.id)
        sync_on = plan.needs_sync(account) and self._active(sync_unit)
        mount_on = self._active(mount_unit)
        signed = self.signed_in(account)
        errors: list[str] = []
        if signed["sync"] or signed["on_demand"]:
            # Only what went wrong since the last sign-in: older failures are stale.
            since = self._since_sign_in(account)
            errors = self._errors(sync_unit, since) + self._errors(mount_unit, since)
        if account.paused:
            state = "paused"
        elif errors:
            state = "error"
        elif mount_on and sync_on and not self._first_sync_done(sync_unit):
            state = "syncing"
        elif mount_on and (sync_on or not plan.needs_sync(account)):
            state = "ok"
        else:
            state = "stopped"
        return {
            "id": account.id,
            "kind": account.kind,
            "name": account.name,
            "state": state,
            "signed_in": signed,
            "sync_running": sync_on,
            "mount_running": mount_on,
            "folder_on_device": str(account.sync_path()),
            "folder_on_demand": str(account.mount_path()),
            "cache_limit_gb": account.cache_limit_gb,
            "cache_used_bytes": self.cache_bytes(account),
            "skip_build_dirs": account.skip_build_dirs,
            "folders": self._folder_rows(account, account.folders),
            "errors": errors[-MAX_ERRORS:],
        }

    def status(self, account_id: str | None = None) -> dict[str, Any]:
        settings = self.load()
        accounts = [self._account(settings, account_id)] if account_id else list(settings.accounts)
        return {"accounts": [self.account_status(a) for a in accounts]}

    @staticmethod
    def _folder_rows(account: Account, folders: Sequence[str] | dict) -> list[dict[str, Any]]:
        rows = []
        for folder in sorted(folders):
            rows.append(
                {
                    "folder": folder,
                    "mode": account.mode_of(folder),
                    "own_choice": folder in account.folders,
                    "on_this_device": plan.where(account, folder),
                }
            )
        return rows

    def list_folders(self, account_id: str | None = None, under: str = "") -> dict[str, Any]:
        """Folders of the cloud account (one level, under ``under``) with their modes."""
        settings = self.load()
        account = self._account(settings, account_id)
        parent = clean_folder(under) if under else ""
        remote = f"{account.id}:{parent}"
        r = self.run(
            [
                "rclone", "lsjson", "--dirs-only", "--config",
                str(plan.rclone_config_path(account)), remote,
            ],
            QUICK,
        )  # fmt: skip
        names: list[str] = []
        note = None
        if r.returncode == 0:
            try:
                items = json.loads(r.stdout or "[]")
            except (ValueError, RecursionError):
                items = []
            for item in items if isinstance(items, list) else []:
                name = item.get("Name") if isinstance(item, dict) else None
                if isinstance(name, str):
                    try:
                        names.append(clean_folder(f"{parent}/{name}" if parent else name))
                    except SettingsError:
                        continue  # a name we cannot handle yet is left out, not guessed
        else:
            note = "could not read the folders in the cloud: " + (
                _last_line(r.stderr) or f"exit {r.returncode}"
            )
        listed = [f for f in account.folders if not parent or f.startswith(parent + "/")]
        rows = self._folder_rows(account, sorted(set(names[:MAX_LISTED]) | set(listed)))
        out: dict[str, Any] = {"account": account.id, "under": parent, "folders": rows}
        if note:
            out["note"] = note
        return out

    # -- changes ----------------------------------------------------------------------

    def set_mode(
        self, folder: str, mode: str, account_id: str | None = None, *, confirmed: bool = False
    ) -> dict[str, Any]:
        if mode not in MODES:
            raise CloudError(f"a mode is one of {list(MODES)}")
        try:
            folder = clean_folder(folder)
        except SettingsError as e:
            raise CloudError(str(e)) from None
        settings = self.load()
        account = self._account(settings, account_id)
        before = account.mode_of(folder)
        if before == mode and account.folders.get(folder) == mode:
            return {"account": account.id, "folder": folder, "mode": mode, "changed": False}
        if needs_confirmation(account, folder, mode) and not confirmed:
            raise CloudError(
                "this removes the copy on this device or stops syncing the folder: "
                "the person has to confirm it"
            )
        if mode == "local":
            self.check_no_other_client(account)
        trashed = None
        if before == "local" and mode != "local":
            self._upload_pending(account, folder)
        account.folders[folder] = mode
        self._save(settings)
        if before == "local" and mode != "local":
            trashed = self._trash_local_copy(account, folder)
        applied = self.apply(account)
        out = {
            "account": account.id,
            "folder": folder,
            "mode": mode,
            "was": before,
            "changed": True,
            "on_this_device": plan.where(account, folder),
            **applied,
        }
        if trashed:
            out["local_copy_moved_to_trash"] = trashed
        if mode == "local":
            out["note"] = "the folder downloads in the background; it works offline once done"
        return out

    def _upload_pending(self, account: Account, folder: str) -> None:
        """Before the copy on the device goes: send any change in it to the cloud first."""
        self._units("stop", account, sync=True, mount=False)
        r = self.run(
            [
                "onedrive", "--confdir", str(account.confdir()), "--sync", "--upload-only",
                "--no-remote-delete", "--single-directory", folder,
            ],
            UPLOAD_TIMEOUT,
        )  # fmt: skip
        if r.returncode != 0:
            if not account.paused:
                self._units("start", account, sync=plan.needs_sync(account), mount=False)
            detail = _last_line(r.stderr) or _last_line(r.stdout) or f"exit {r.returncode}"
            raise CloudError(
                "nothing was changed: the latest changes in this folder could not be sent "
                f"to the cloud ({detail})"
            )

    def _trash_local_copy(self, account: Account, folder: str) -> str | None:
        path = account.sync_path() / folder
        if not path.exists():
            return None
        r = self.run(["gio", "trash", str(path)], QUICK)
        if r.returncode != 0:
            raise CloudError(
                f"the folder is now on demand, but its copy on this device stays in {path}: "
                + (_last_line(r.stderr) or "it could not be moved to the Trash")
            )
        return str(path)

    def set_cache_limit(self, gb: Any, account_id: str | None = None) -> dict[str, Any]:
        if (
            isinstance(gb, bool)
            or not isinstance(gb, int)
            or not MIN_CACHE_GB <= gb <= MAX_CACHE_GB
        ):
            raise CloudError(
                f"the cache limit is a whole number of GB, {MIN_CACHE_GB}-{MAX_CACHE_GB}"
            )
        settings = self.load()
        account = self._account(settings, account_id)
        account.cache_limit_gb = gb
        self._save(settings)
        return {"account": account.id, "cache_limit_gb": gb, **self.apply(account, sync=False)}

    def set_skip_build_dirs(
        self, on: bool, account_id: str | None = None, *, confirmed: bool = False
    ) -> dict[str, Any]:
        settings = self.load()
        account = self._account(settings, account_id)
        if not on and account.skip_build_dirs and not confirmed:
            raise CloudError(
                "syncing build folders can download hundreds of thousands of files: "
                "the person has to confirm it"
            )
        account.skip_build_dirs = bool(on)
        self._save(settings)
        return {"account": account.id, "skip_build_dirs": account.skip_build_dirs,
                **self.apply(account, mount=False)}  # fmt: skip

    def set_paused(self, paused: bool, account_id: str | None = None) -> dict[str, Any]:
        settings = self.load()
        account = self._account(settings, account_id)
        account.paused = bool(paused)
        self._save(settings)
        return {"account": account.id, "paused": account.paused, **self.apply(account)}

    def clear_cache(self, account_id: str | None = None) -> dict[str, Any]:
        """For the person only. rclone keeps files not yet uploaded; we stop it first so
        it finishes, then remove the cache."""
        settings = self.load()
        account = self._account(settings, account_id)
        self._units("stop", account, sync=False, mount=True)
        r = self.run(["rm", "-rf", "--one-file-system", "--", str(account.cache_dir())], QUICK)
        applied = self.apply(account, sync=False)
        if r.returncode != 0:
            raise CloudError("the cache could not be removed: " + _last_line(r.stderr))
        return {"account": account.id, "cache_cleared": True, **applied}

    # -- applying ---------------------------------------------------------------------

    @staticmethod
    def check_no_other_client(account: Account) -> None:
        """Refuse a folder on the device that another ``onedrive`` client already syncs."""
        others = foreign.clashes(
            account.sync_path(), foreign.candidate_configs(own=account.confdir())
        )
        if others:
            raise CloudError(
                f"another onedrive client already syncs into {account.sync_path()} "
                f"(its settings: {others[0]}); stop that client, or remove this account "
                "and add it again with another folder on the device (--on-device)"
            )

    def write_files(self, account: Account) -> None:
        confdir = account.confdir()
        old_list = confdir / "sync_list"
        try:
            previous = old_list.read_text(encoding="utf-8")
        except OSError:
            previous = None
        new_list = plan.sync_list(account)
        write_private(confdir / "config", plan.onedrive_config(account))
        write_private(old_list, new_list)
        if previous is not None and previous != new_list:
            # onedrive refuses to run after sync_list changed until it re-checks
            # everything; the sync unit adds --resync once when it sees this mark.
            write_private(confdir / RESYNC_MARK, "")
        account.sync_path().mkdir(parents=True, exist_ok=True)
        account.mount_path().mkdir(parents=True, exist_ok=True)

    def apply(self, account: Account, *, sync: bool = True, mount: bool = True) -> dict[str, Any]:
        """Write the files and (re)start or stop the services to match the settings."""
        try:
            self.write_files(account)
        except OSError as e:
            raise CloudError(f"the settings could not be written: {e.strerror or e}") from None
        if account.paused:
            self._units("stop", account, sync=True, mount=True)
            return {"applied": True, "running": False}
        if not plan.needs_sync(account):
            self._units("stop", account, sync=True, mount=False)
        elif sync:
            self.check_no_other_client(account)
        problems = self._units(
            "restart", account, sync=sync and plan.needs_sync(account), mount=mount
        )
        if mount:
            self.set_emblem(account.mount_path(), "ondemand")
        out: dict[str, Any] = {"applied": True, "running": not problems}
        if problems:
            out["problems"] = problems
        return out

    def set_emblem(self, path: Path | str, state: str) -> bool:
        """Mark a folder in Files with the emblem of its state; False if that did not work.

        Only a picture in Files: a missing ``gio`` or a folder that is not there yet
        never stops the sync.
        """
        if not Path(path).is_dir():
            return False
        try:
            r = self.run(
                ["gio", "set", "-t", "stringv", str(path), "metadata::emblems", EMBLEMS[state]],
                QUICK,
            )
        except (OSError, subprocess.SubprocessError):
            return False
        return r.returncode == 0

    def _units(self, verb: str, account: Account, *, sync: bool, mount: bool) -> list[str]:
        units = []
        if sync:
            units.append(SYNC_UNIT.format(account.id))
        if mount:
            units.append(MOUNT_UNIT.format(account.id))
        problems = []
        for unit in units:
            r = self.run(["systemctl", "--user", verb, unit], QUICK)
            if r.returncode != 0:
                problems.append(f"{unit}: {_last_line(r.stderr) or f'exit {r.returncode}'}")
        return problems

    # -- what the units run -----------------------------------------------------------

    def sync_passes(self, account_id: str) -> list[list[str]]:
        """One ``onedrive --sync --single-directory`` per folder kept here (ADR 0036, 2).

        ``onedrive --monitor`` with a ``sync_list`` walks the whole account in the cloud
        before it fetches anything (half an hour and more for a large account, seen in
        the VM on 2.12.2026); with ``--single-directory`` it walks only that folder.
        """
        account = self._account(self.load(), account_id)
        if not plan.needs_sync(account):
            raise CloudError("no folder is kept on this device: nothing to sync")
        self.check_no_other_client(account)
        base = ["onedrive", "--sync", "--confdir", str(account.confdir())]
        if (account.confdir() / RESYNC_MARK).exists():
            base += ["--resync", "--resync-auth"]
        return [[*base, "--single-directory", root] for root in plan.local_roots(account)]

    def run_sync(
        self,
        account_id: str,
        *,
        call: Callable[[list[str]], int] = subprocess.call,
        sleep: Callable[[float], None] = time.sleep,
        passes: int | None = None,
    ) -> None:
        """What the sync unit runs: a pass over the folders kept here, then a pause.

        A failed folder is logged as a warning (``<4>`` for journald), so the window
        shows it, and is tried again on the next pass. ``passes`` limits the loop for tests.
        """
        shown: dict[Path, str] = {}

        def emblem(path: Path, state: str) -> None:
            # Only when the state changes: a pass every five minutes, not a gio call.
            if shown.get(path) != state and self.set_emblem(path, state):
                shown[path] = state

        done = 0
        while passes is None or done < passes:
            commands = self.sync_passes(account_id)
            account = self._account(self.load(), account_id)
            if done == 0:
                # The first pass after login can be long: Files shows it.
                emblem(account.sync_path(), "syncing")
            failed = []
            for cmd in commands:
                folder = account.sync_path() / cmd[-1]
                if done == 0:
                    emblem(folder, "syncing")
                code = call(cmd)
                emblem(folder, "local" if code == 0 else "error")
                if code != 0:
                    failed.append(f"{cmd[-1]} (exit {code})")
            emblem(account.sync_path(), "error" if failed else "local")
            if failed:
                print(f"<4>Vilna: could not sync {', '.join(failed)}; trying again", flush=True)
            else:
                (account.confdir() / RESYNC_MARK).unlink(missing_ok=True)
                print(PASS_DONE, flush=True)
            done += 1
            if passes is None or done < passes:
                sleep(plan.SYNC_PASS_SECONDS)

    def mount_command(self, account_id: str) -> list[str]:
        account = self._account(self.load(), account_id)
        account.mount_path().mkdir(parents=True, exist_ok=True)
        account.cache_dir().mkdir(parents=True, exist_ok=True, mode=0o700)
        return plan.mount_command(account)
