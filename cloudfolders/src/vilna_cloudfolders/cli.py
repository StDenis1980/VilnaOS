# SPDX-License-Identifier: GPL-3.0-or-later
"""Command line of «Хмарні теки» (ADR 0036).

For Gloxi through Sandro and the MCP server ``mcp/cloudfolders``, with ``--json``:

    vilna-cloud-folders status [--account ID]
    vilna-cloud-folders folders [--account ID] [--under FOLDER]
    vilna-cloud-folders mode FOLDER local|ondemand|off [--account ID] [--yes]
    vilna-cloud-folders cache-limit GB [--account ID]
    vilna-cloud-folders pause | resume [--account ID]
    vilna-cloud-folders build-folders skip|sync [--account ID] [--yes]

``mode ... ondemand`` on a folder kept on the device, ``mode ... off`` and
``build-folders sync`` are R3: in a terminal the command asks; with ``--json`` it
needs ``--yes``, which the MCP server passes only after Sandro asked the person.

For the person only (in a terminal or the window):

    vilna-cloud-folders account add ID [--name NAME] [--on-device DIR] [--on-demand DIR]
    vilna-cloud-folders account remove ID
    vilna-cloud-folders sign-in [--account ID]
    vilna-cloud-folders clear-cache [--account ID]
    vilna-cloud-folders apply [--account ID]

For the systemd units: ``run-sync ID`` syncs each folder kept on the device with
``onedrive --sync --single-directory`` every few minutes; ``run-mount ID`` replaces
itself with ``rclone mount`` with the arguments of the settings.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from typing import Any

from vilna_cloudfolders import oauth, signin
from vilna_cloudfolders.service import CloudError, CloudFolders, needs_confirmation
from vilna_cloudfolders.settings import MODES, SettingsError, clean_folder

MODE_WORDS = {
    "local": "kept on this device",
    "ondemand": "on demand",
    "off": "not synced",
}


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="vilna-cloud-folders", description="Cloud folders of Vilna")
    p.add_argument("--json", action="store_true", help="one JSON object on stdout")
    # --json is also taken after the command ("status --json"); SUPPRESS keeps the
    # value given before the command when it is not repeated after it.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    sub = p.add_subparsers(dest="command", required=True)

    def with_account(name: str, **kw: Any) -> argparse.ArgumentParser:
        sp = sub.add_parser(name, parents=[common], **kw)
        sp.add_argument("--account", help="account id (needed when there are several)")
        return sp

    with_account("status", help="accounts, folders, cache and errors")
    sp = with_account("folders", help="folders in the cloud and their modes")
    sp.add_argument("--under", default="", help="a folder to look into")
    sp = with_account("mode", help="keep a folder on this device, on demand, or not synced")
    sp.add_argument("folder")
    sp.add_argument("mode", choices=MODES)
    sp.add_argument("--yes", action="store_true", help="the person has confirmed")
    sp = with_account("cache-limit", help="how much space files opened on demand may take")
    sp.add_argument("gb", type=int)
    with_account("pause", help="stop syncing and hide the on-demand folder")
    with_account("resume", help="start again")
    sp = with_account("build-folders", help="skip or sync node_modules, target, .venv ...")
    sp.add_argument("choice", choices=("skip", "sync"))
    sp.add_argument("--yes", action="store_true", help="the person has confirmed")
    with_account("sign-in", help="sign in to the cloud account (opens the browser)")
    with_account("clear-cache", help="remove the files kept for on-demand folders")
    with_account("apply", help="write the settings and restart the services")

    acc = sub.add_parser("account", parents=[common], help="add or remove an account")
    acc_sub = acc.add_subparsers(dest="action", required=True)
    add = acc_sub.add_parser("add", parents=[common])
    add.add_argument("id")
    add.add_argument("--name", default="OneDrive")
    add.add_argument("--kind", default="onedrive")
    add.add_argument("--on-device", dest="sync_dir")
    add.add_argument("--on-demand", dest="mount_dir")
    rm = acc_sub.add_parser("remove", parents=[common])
    rm.add_argument("id")

    for name in ("run-sync", "run-mount"):
        sp = sub.add_parser(name, help=argparse.SUPPRESS)
        sp.add_argument("id")
    return p


def _confirm(question: str, args: argparse.Namespace) -> bool:
    if getattr(args, "yes", False):
        return True
    if args.json or not sys.stdin.isatty():
        return False
    try:
        answer = input(f"{question} [y/N] ")
    except EOFError:
        return False
    return answer.strip().lower() in ("y", "yes", "т", "так")


def _print_status(out: dict[str, Any]) -> None:
    if not out["accounts"]:
        print("No cloud account yet: vilna-cloud-folders account add onedrive")
    for a in out["accounts"]:
        print(f"{a['name']} ({a['id']}): {a['state']}")
        signed = a["signed_in"]
        if not (signed["sync"] and signed["on_demand"]):
            print("  not signed in yet: vilna-cloud-folders sign-in")
        print(f"  kept on this device: {a['folder_on_device']}")
        print(f"  on demand: {a['folder_on_demand']}")
        used = a["cache_used_bytes"] / 1024**3
        print(f"  cache: {used:.1f} of {a['cache_limit_gb']} GB")
        for row in a["folders"]:
            print(f"  {row['folder']}: {MODE_WORDS[row['mode']]}")
        for err in a["errors"]:
            print(f"  ! {err}")


def _sign_in(cf: CloudFolders, account_id: str | None) -> dict[str, Any]:
    account = cf.load().get(account_id)

    def open_link(url: str) -> None:
        print(f"    {url}")
        subprocess.run(["gio", "open", url], check=False, capture_output=True)

    def ask() -> str | None:
        try:
            return input("    The address the browser ended on: ")
        except EOFError:
            return None

    if oauth.app_id():
        print("Sign in in the browser through Tinta Drive, the Tinta Office app for OneDrive;")
        print("this window continues by itself.")
    else:
        print("1/2 On-demand folders: sign in in the browser and allow access.")
        print("2/2 Folders kept on this device: sign in, then paste back the address the")
        print("    browser ends on (a blank page).")
    signin.sign_in_account(cf, account.id, open_link, ask)
    return {"account": account.id, "signed_in": CloudFolders.signed_in(account)}


def run(args: argparse.Namespace, cf: CloudFolders) -> dict[str, Any]:
    c = args.command
    acc = getattr(args, "account", None)
    if c == "status":
        return cf.status(acc)
    if c == "folders":
        return cf.list_folders(acc, args.under)
    if c == "mode":
        settings = cf.load()
        account = settings.get(acc)
        folder = clean_folder(args.folder)
        confirmed = False
        if needs_confirmation(account, folder, args.mode):
            confirmed = _confirm(
                f"'{folder}' will be {MODE_WORDS[args.mode]}; its copy on this device goes "
                "to the Trash after its changes are sent to the cloud. Go on?"
                if args.mode == "ondemand"
                else f"'{folder}' will not be synced any more. Go on?",
                args,
            )
            if not confirmed:
                raise CloudError("not confirmed: nothing was changed")
        return cf.set_mode(folder, args.mode, acc, confirmed=confirmed)
    if c == "cache-limit":
        return cf.set_cache_limit(args.gb, acc)
    if c in ("pause", "resume"):
        return cf.set_paused(c == "pause", acc)
    if c == "build-folders":
        on = args.choice == "skip"
        confirmed = on or _confirm(
            "node_modules, target, .venv and the like will be synced too. Go on?", args
        )
        if not confirmed:
            raise CloudError("not confirmed: nothing was changed")
        return cf.set_skip_build_dirs(on, acc, confirmed=True)
    if c == "sign-in":
        if args.json:
            raise CloudError("signing in is done by the person, in a terminal or the window")
        return _sign_in(cf, acc)
    if c == "clear-cache":
        return cf.clear_cache(acc)
    if c == "apply":
        settings = cf.load()
        return cf.apply(settings.get(acc))
    if c == "account":
        if args.action == "add":
            fields = {"name": args.name, "kind": args.kind}
            if args.sync_dir:
                fields["sync_dir"] = args.sync_dir
            if args.mount_dir:
                fields["mount_dir"] = args.mount_dir
            return cf.add_account(args.id, **fields)
        return cf.remove_account(args.id)
    if c == "run-sync":
        cf.run_sync(args.id)
        return {}
    if c == "run-mount":
        cmd = cf.mount_command(args.id)
        sys.stdout.flush()
        os.execvp(cmd[0], cmd)
    raise CloudError(f"unknown command {c}")


def main(argv: list[str] | None = None, cf: CloudFolders | None = None) -> int:
    args = _parser().parse_args(argv)
    cf = cf or CloudFolders()
    try:
        out = run(args, cf)
    except (CloudError, SettingsError, signin.SignInError) as e:
        if args.json:
            print(json.dumps({"error": str(e)}, ensure_ascii=False))
        else:
            print(f"vilna-cloud-folders: {e}", file=sys.stderr)
        return 1
    except OSError as e:
        message = f"{e.filename or ''}: {e.strerror or e}".strip(": ")
        if args.json:
            print(json.dumps({"error": message}, ensure_ascii=False))
        else:
            print(f"vilna-cloud-folders: {message}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(out, ensure_ascii=False))
    elif args.command == "status":
        _print_status(out)
    else:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0
