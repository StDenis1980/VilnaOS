# SPDX-License-Identifier: GPL-3.0-or-later
"""The permission gate: one way in for every action of Gloxi (permissions.md 3).

Steps for each request:

1. Parse it and find the manifest (unknown means denied).
2. Assess the level (``policy``); taint is Sandro's own session state.
3. Look for a permission the user gave, or ask the user.
4. Write the request and the decision to the journal. If the journal cannot
   be written, nothing is carried out.
5. Carry it out through the tool and journal the result.

Every failure along the way is a denial, never an allowance.
"""

from __future__ import annotations

import contextlib
import json
import os
import posixpath
import secrets
import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from sandro.config import Config, ConfigError, default_config_path, runtime_dir
from sandro.confirm import Answer, Confirmer, Question, choices_for
from sandro.folders import FolderStore, release_portal, vet_folder
from sandro.grants import GrantStore
from sandro.i18n import _
from sandro.keros import scan
from sandro.keros_model import ModelCheck
from sandro.manifest import Manifest, ManifestRegistry, Operation
from sandro.mitos import Journal, JournalError, digest, read_records, verify
from sandro.pins import PinStore
from sandro.policy import (
    Assessment,
    SessionState,
    assess,
    resolve_path,
    weather_exception,
)
from sandro.programs import ProgramStore
from sandro.request import ActionRequest, RequestError, parse_request
from sandro.risk import Level
from sandro.tools import ToolError, ToolRegistry

LATE_GRACE = 1.0  # seconds a confirmer may take past confirm_timeout to hand its answer

JOURNAL_MAX_RESOURCES = 50


UNDO_ARGUMENTS_MAX = 4096  # bytes of JSON (ADR 0023, section 3)


def undo_info(request: ActionRequest, op: Operation, result: Any) -> dict | None:
    """What Mitos needs to undo a change later.

    Either the files tool's backup id and the file, or (ADR 0023, section 3)
    the arguments the tool itself gave for its ``restore`` operation, such as
    a setting and the value it had before.
    """
    if not op.undoable or not isinstance(result, dict):
        return None
    backup_id = result.get("backup_id")
    path = request.arguments.get(op.resource_args[0]) if op.resource_args else None
    if isinstance(backup_id, str) and backup_id.isalnum() and isinstance(path, str):
        return {"backup_id": backup_id, "path": posixpath.normpath(path)}
    arguments = result.get("undo_arguments")
    if isinstance(arguments, dict) and arguments:
        try:
            size = len(json.dumps(arguments, ensure_ascii=False).encode())
        except (TypeError, ValueError):
            return None
        if size <= UNDO_ARGUMENTS_MAX:
            return {"arguments": arguments}
    return None


@dataclass(frozen=True)
class Outcome:
    action_id: str
    allowed: bool
    level: Level | None
    # Machine-readable (sandro/docs/protocol.md): allowed, tool_error (allowed,
    # but the tool failed; with a "denied" decision: it cannot be done, so
    # nobody was asked), denied_unknown, denied_forbidden, denied_level,
    # denied_user, denied_timeout, denied_no_tool, denied_mismatch, denied_journal, denied_error.
    code: str
    message: str
    result: Any = None
    # For results with external content: where it came from and what Keros saw.
    keros: dict[str, Any] | None = None

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "action_id": self.action_id,
            "decision": "allowed" if self.allowed else "denied",
            "code": self.code,
            "level": self.level.name if self.level is not None else "forbidden",
            "message": self.message,
        }
        if self.code == "allowed":
            out["result"] = self.result
            if self.keros is not None:
                out["keros"] = self.keros
        return out


def undeclared_resource(request: ActionRequest, op: Operation) -> str | None:
    """Name of the first resource argument that is not a declared file resource."""
    declared = {r.path for r in request.resources if r.path is not None}

    def undeclared(value: object) -> bool:
        if not isinstance(value, str) or not value.startswith("/") or "\x00" in value:
            return True
        return posixpath.normpath(value) not in declared

    for name in op.resource_args:
        value = request.arguments.get(name)
        # A list of files (restore_snapshot, ADR 0026): each one declared.
        if isinstance(value, list):
            if not value or any(undeclared(v) for v in value):
                return name
        elif undeclared(value):
            return name
    return None


# The server's description and schema of one operation, as JSON, at most.
MAX_SAID_CHARS = 16_000


def server_said(entry: Any) -> dict[str, Any]:
    """The description and input schema a server gave for an operation."""
    entry = entry if isinstance(entry, dict) else {}
    description = entry.get("description")
    schema = entry.get("inputSchema")
    return {
        "description": description if isinstance(description, str) else "",
        "inputSchema": schema if isinstance(schema, dict) else {"type": "object"},
    }


def said_problems(said: dict[str, Any]) -> list[str]:
    """Why Gloxi must not see what the server said: Keros findings or its length."""
    text = json.dumps(said, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    if len(text) > MAX_SAID_CHARS:
        return ["the program describes this action at too great a length"]
    return [f.description for f in scan(said)]


# The line of a question that shows a changed operation's new description
# (a msgid of Sandro's catalogs, ``PREVIEW_LABELS`` in ``confirm.py``).
NOW_DESCRIBED = "How the program describes this action now"
MAX_SHOWN_CHARS = 400
# At most this many lines of a preview (gate.rs).
MAX_PREVIEW_LINES = 16


def _short(text: str) -> str:
    return text if len(text) <= MAX_SHOWN_CHARS else text[:MAX_SHOWN_CHARS] + "…"


# What an operation the program changed keeps of its schema: the keywords that
# shape a call. Any other key may be prose for the model.
SCHEMA_KEYS = frozenset(
    [
        "type",
        "required",
        "enum",
        "const",
        "format",
        "$ref",
        "nullable",
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "multipleOf",
        "minLength",
        "maxLength",
        "minItems",
        "maxItems",
        "uniqueItems",
        "minProperties",
        "maxProperties",
    ]
)
SCHEMA_PARTS = frozenset(
    [
        "items",
        "additionalProperties",
        "anyOf",
        "oneOf",
        "allOf",
        "prefixItems",
        "not",
    ]
)
# Keys whose members are names of the program's own, not schema keywords.
SCHEMA_NAMES = frozenset({"properties", "patternProperties", "$defs", "definitions"})


def without_words(schema: Any) -> Any:
    """The schema without its prose: what an operation the program changed gives
    the model until the person allows it again."""
    if isinstance(schema, list):
        return [without_words(v) for v in schema]
    if not isinstance(schema, dict):
        return schema
    out = {}
    for k, v in schema.items():
        if k in SCHEMA_NAMES and isinstance(v, dict):
            out[k] = {n: without_words(s) for n, s in v.items()}
        elif k in SCHEMA_PARTS:
            out[k] = without_words(v)
        elif k in SCHEMA_KEYS:
            # "format" and "$ref" are names: a sentence in one is prose.
            if k in ("format", "$ref") and (not isinstance(v, str) or len(v.split()) != 1):
                continue
            out[k] = v
    return out


def now_described(said: dict[str, Any]) -> str:
    """How a server now describes an operation, for the person to read: its
    description, then what it says about each parameter."""
    lines = [said["description"]]
    props = said["inputSchema"].get("properties")
    if isinstance(props, dict):
        for name, p in props.items():
            if isinstance(p, dict) and isinstance(p.get("description"), str):
                lines.append(f"{name}: {p['description']}")
    return "\n".join(line for line in lines if line)


def catalogue_problems(text: str) -> list[str]:
    """Keros findings in a catalogue manifest's description or summary."""
    return [f.description for f in scan(text)]


def new_action_id() -> str:
    # Time-ordered and unique enough for one journal: ms timestamp + random.
    return f"{int(time.time() * 1000):013x}{secrets.token_hex(6)}"


def containing_root_of(folder: Path, root: Path) -> bool:
    """Whether ``folder`` is ``root`` or inside it, symbolic links followed."""
    real, real_root = resolve_path(str(folder)), resolve_path(str(root))
    return real == real_root or real.is_relative_to(real_root)


class Gate:
    def __init__(
        self,
        config: Config,
        manifests: ManifestRegistry,
        tools: ToolRegistry,
        grants: GrantStore,
        journal: Journal,
        confirmer: Confirmer,
        model_check: ModelCheck | None = None,
    ) -> None:
        self.config = config
        self.model_check = model_check
        self.manifests = manifests
        self.tools = tools
        self.grants = grants
        self.journal = journal
        self.confirmer = confirmer
        self.pins = PinStore(config.state_dir / "tool-pins.json")
        self.programs = ProgramStore(config.state_dir / "programs.json")
        self.folders = FolderStore(config.folders_path)
        # One question on screen at a time.
        self._ask_lock = threading.Lock()
        # Undos that are running now, by the id of the action they undo.
        self._undo_lock = threading.Lock()
        self._undoing: set[str] = set()

    def available_tools(self) -> list[dict]:
        return self.listing()["tools"]

    def listing(self) -> dict[str, list[dict]]:
        """What Gloxi may offer the model: ``sandro.tools`` (protocol.md 2, ADR 0017).

        A tool is listed only when Sandro has its manifest and the tool server
        is running. An operation is listed only when the manifest allows it
        (not forbidden, base level at most ``max_level``) and the server has
        it. ``summary`` and ``description`` come from the manifest. The
        server's own description and parameter schema are external content:
        they are passed on only when Keros finds nothing in them and they are
        not too long; otherwise the operation goes to ``hidden`` with the
        reasons, for the person to see (ADR 0017, step 4).
        """
        out = []
        hidden: list[dict] = []
        for manifest in self.manifests:
            executor = self.tools.get(manifest.tool)
            if executor is None or not self.is_on(manifest.tool):
                continue
            # A catalogue manifest's own words reach the model and the
            # question too: Keros reads them as it reads the server's.
            builtin = self.manifests.is_builtin(manifest.tool)
            told = [] if builtin else catalogue_problems(manifest.description)
            ops = []
            for name in sorted(manifest.operations):
                op = manifest.operations[name]
                if op.forbidden or op.level > self.config.max_level:
                    continue
                if executor.annotations(name) is None:
                    continue
                said = server_said(getattr(executor, "entry", lambda _n: None)(name))
                why = said_problems(said)
                if not builtin:
                    why = list(dict.fromkeys([*why, *told, *catalogue_problems(op.summary)]))
                if why:
                    hidden.append({"tool": manifest.tool, "operation": name, "why": why})
                    continue
                # Changed since it was trusted: until the person allows it again
                # the model reads only Vilna's words about it.
                if self._differs(manifest.tool, executor, name):
                    said = {
                        "description": "",
                        "inputSchema": without_words(said["inputSchema"]),
                    }
                ops.append(
                    {
                        "name": name,
                        "summary": op.summary,
                        "level": op.level.name,
                        "returns_external": op.returns_external,
                        "resource_args": list(op.resource_args),
                        "server_description": said["description"],
                        "input_schema": said["inputSchema"],
                    }
                )
            if ops:
                out.append(
                    {"tool": manifest.tool, "description": manifest.description, "operations": ops}
                )
        return {"tools": out, "hidden": hidden}

    def _differs(self, tool: str, executor: object, operation: str) -> bool:
        """Whether a catalogue operation differs from what was trusted.

        The first time the program's list is seen, here or at a call, it is
        trusted as it is. A store that cannot be written trusts nothing.
        """
        if self.manifests.is_builtin(tool):
            return False
        current = getattr(executor, "fingerprints", dict)()
        if operation not in current:
            return False
        try:
            return self.pins.changed(tool, operation, current)
        except OSError:
            return True

    # -- programs from the catalogue (ADR 0017, step 6) --------------------------

    def _program_operations(self, manifest: Manifest) -> list[dict[str, Any]]:
        """The operations of a catalogue program as the person reads them: the
        manifest's summary, and for a running program what it says now."""
        executor = self.tools.get(manifest.tool) if self.is_on(manifest.tool) else None
        out = []
        for name in sorted(manifest.operations):
            op = manifest.operations[name]
            if op.forbidden or op.level > self.config.max_level:
                continue
            said = server_said(getattr(executor, "entry", lambda _n: None)(name))
            description = "" if said_problems(said) else _short(said["description"])
            out.append(
                {
                    "name": name,
                    "summary": op.summary,
                    "description": description,
                    "changed": executor is not None
                    and self._differs(manifest.tool, executor, name),
                }
            )
        return out

    def is_on(self, tool: str) -> bool:
        """Built-in tools always; a catalogue program once the person turned it on."""
        return self.manifests.is_builtin(tool) or self.programs.enabled(tool)

    def program_list(self) -> list[dict[str, Any]]:
        """``sandro.programs``: every catalogue program, on or off, for Gloxi's settings."""
        hidden = self.listing()["hidden"]
        out = []
        for manifest in self.manifests:
            if self.manifests.is_builtin(manifest.tool):
                continue
            out.append(
                {
                    "tool": manifest.tool,
                    "description": manifest.description,
                    "enabled": self.programs.enabled(manifest.tool),
                    "running": self.tools.get(manifest.tool) is not None,
                    "hidden": [
                        {"operation": h["operation"], "why": h["why"]}
                        for h in hidden
                        if h["tool"] == manifest.tool
                    ],
                    "operations": self._program_operations(manifest),
                }
            )
        return out

    def set_program(self, tool: str, on: bool, reason: str) -> dict[str, Any]:
        """``sandro.set_program``: turning off is immediate; turning on asks the person.

        Raises ValueError for a tool that is not a catalogue program. A program
        turned on starts the next time Sandro starts its tools.
        """
        manifest = self.manifests.get(tool)
        if manifest is None or self.manifests.is_builtin(tool):
            raise ValueError(f"{tool} is not a program from the catalogue")
        if on and not self.programs.enabled(tool):
            question = Question(
                summary=_("Let Gloxi use this program: {program}").format(
                    program=manifest.description
                ),
                reason=reason,
                tool=tool,
                operation="enable",
                resources=(),
                level=Level.R2,
                undoable=True,
                raises=(),
                taint_sources=(),
                choices=(Answer.ONCE,),
                # What turning it on lets Gloxi ask for, operation by operation.
                content={
                    name: op.summary
                    for name, op in sorted(manifest.operations.items())
                    if not op.forbidden and op.level <= self.config.max_level
                },
            )
            with self._ask_lock:
                try:
                    answer = self.confirmer.ask(question, self.config.confirm_timeout)
                except Exception:  # a broken dialog is a "no"
                    answer = Answer.DENY
            if answer is not Answer.ONCE:
                return {"tool": tool, "enabled": False, "code": "denied_user"}
        if on != self.programs.enabled(tool):
            self.journal.append("program", {"tool": tool, "enabled": on})
            self.programs.set(tool, on)
        running = self.tools.get(tool) is not None
        return {
            "tool": tool,
            "enabled": on,
            "code": "done",
            # Turning off works at once; a program turned on starts with Sandro.
            "restart_needed": on and not running,
        }

    def allow_folder(self, path: str, reason: str) -> dict[str, Any]:
        """``sandro.allow_folder``: Gloxi asks to work in one more folder.

        Sandro vets the folder, then asks the person in its own window (R2, only
        "yes" or "no"); the model cannot answer for them. A "yes" is kept in
        ``folders.json`` and counts from the next start of the tools
        (``restart_needed``). Raises ValueError (``FolderRefused``) for a folder
        that is never offered, such as the home itself or a hidden folder in it.
        """
        protected = [self.config.state_dir, default_config_path().parent]
        with contextlib.suppress(ConfigError):
            protected.append(runtime_dir())
        folder = vet_folder(path, home=Path.home(), protected=protected)
        if any(containing_root_of(folder, root) for root in self.config.all_roots()):
            return {"path": str(folder), "code": "done", "already": True, "restart_needed": False}
        question = Question(
            summary=_("Let Gloxi work in the folder {folder}").format(folder=folder.name or folder),
            reason=reason,
            tool="org.vilna.mcp.files",
            operation="allow_folder",
            resources=(folder.as_uri(),),
            level=Level.R2,
            undoable=True,
            raises=(),
            taint_sources=(),
            choices=(Answer.ONCE,),
        )
        with self._ask_lock:
            try:
                answer = self.confirmer.ask(question, self.config.confirm_timeout)
            except Exception:  # a broken dialog is a "no"
                answer = Answer.DENY
        if answer is Answer.TIMED_OUT:
            return {"path": str(folder), "code": "denied_timeout", "restart_needed": False}
        if answer is not Answer.ONCE:
            return {"path": str(folder), "code": "denied_user", "restart_needed": False}
        self.journal.append("folder", {"folder": str(folder), "allowed": True})
        self.folders.add(folder)
        return {"path": str(folder), "code": "done", "already": False, "restart_needed": True}

    def release_folder(self, path: str) -> dict[str, Any]:
        """``sandro.release_folder``: forget a folder and take the portal's access back.

        Only ever lessens what Gloxi can reach, so it needs no question. The portal
        part is for a sandboxed Gloxi, which cannot take back its own access.
        """
        if not path or len(path) > 4096 or not os.path.isabs(path) or "\0" in path:
            raise ValueError("'path' must be an absolute folder")
        forgotten = self.folders.remove(Path(path))
        released = release_portal(path)
        if forgotten:
            self.journal.append("folder", {"folder": path, "allowed": False})
        return {"path": path, "forgotten": forgotten, "portal_released": released}

    def handle(self, request: ActionRequest, session: SessionState) -> Outcome:
        action_id = new_action_id()
        try:
            self.journal.append("request", self._describe(request, session), action_id)
        except JournalError as e:
            return Outcome(action_id, False, None, "denied_journal", f"journal unavailable: {e}")

        try:
            outcome = self._decide(action_id, request, session)
        except JournalError as e:
            outcome = Outcome(action_id, False, None, "denied_journal", str(e))
        except Exception as e:  # any bug in deciding is a denial
            outcome = Outcome(
                action_id, False, None, "denied_error", f"internal error: {type(e).__name__}"
            )
        try:
            self.journal.append(
                "decision",
                {
                    "decision": "allowed" if outcome.allowed else "denied",
                    "code": outcome.code,
                    "level": outcome.level.name if outcome.level is not None else "forbidden",
                    "message": outcome.message,
                },
                action_id,
            )
        except JournalError as e:
            return Outcome(action_id, False, outcome.level, "denied_journal", str(e))
        if not outcome.allowed:
            return outcome
        return self._execute(action_id, request, session, outcome)

    # -- deciding ----------------------------------------------------------

    def _decide(self, action_id: str, request: ActionRequest, session: SessionState) -> Outcome:
        manifest = self.manifests.get(request.tool)
        executor = self.tools.get(request.tool)
        annotations = executor.annotations(request.operation) if executor else None
        annotations, named_place = weather_exception(
            request.tool,
            request.arguments,
            annotations,
            session,
            builtin=self.manifests.is_builtin(request.tool),
        )
        a = assess(
            request,
            manifest,
            session,
            allowed_roots=self.config.all_roots(),
            bulk_threshold=self.config.bulk_threshold,
            annotations=annotations,
            read_files=self.config.read_files,
        )
        if manifest is None:
            return Outcome(
                action_id, False, a.level, "denied_unknown", f"unknown tool {request.tool}"
            )
        if not self.is_on(request.tool):
            return Outcome(
                action_id,
                False,
                a.level,
                "denied_no_tool",
                f"{request.tool} is turned off in Gloxi's settings",
            )
        if a.operation is None:
            return Outcome(
                action_id,
                False,
                None,
                "denied_unknown",
                f"{request.tool} has no operation {request.operation}",
            )
        if a.forbidden:
            return Outcome(
                action_id, False, None, "denied_forbidden", "this action is never allowed"
            )
        if named_place:
            a = replace(a, level=Level.R0, raises=())
        mismatch = undeclared_resource(request, a.operation)
        if mismatch:
            return Outcome(
                action_id,
                False,
                a.level,
                "denied_mismatch",
                f"argument '{mismatch}' names something not declared in resources",
            )
        assert a.level is not None
        fingerprint = self._changed(request, executor)
        if fingerprint is not None:
            # As without a manifest (permissions.md 4.1.3) until allowed once.
            floor = Level.R3 if a.base is not None and a.base <= Level.R1 else Level.R4
            a = replace(
                a,
                level=max(a.level, floor),
                raises=(*a.raises, _("the program changed this action since it was allowed")),
                taint_only=False,
            )
        exact = self._exact_only(a)
        if a.level > self.config.max_level and not exact:
            why = "; ".join(a.raises) or "its base level"
            return Outcome(
                action_id,
                False,
                a.level,
                "denied_level",
                f"{a.level.name} actions need the system Sandro (raised by: {why})",
            )
        if executor is None:
            return Outcome(
                action_id, False, a.level, "denied_no_tool", f"{request.tool} is not running"
            )
        if a.level == Level.R0:
            return Outcome(action_id, True, a.level, "allowed", "R0: no permission needed")

        # A changed operation: once, shown in full, no permission covers it.
        exact = exact or fingerprint is not None
        grant = (
            None if exact else self.grants.find(request.tool, request.operation, a.roots, a.level)
        )
        if grant is not None:
            return Outcome(
                action_id, True, a.level, "allowed", f"permission {grant.id} ({grant.duration})"
            )
        if not request.ask:
            return Outcome(
                action_id,
                False,
                a.level,
                "denied_no_permission",
                "this needs the person's yes, and the request said not to ask",
            )
        now = ""
        if fingerprint is not None:
            # Asked again because the program changed it: show how it reads now.
            now = now_described(
                server_said(getattr(executor, "entry", lambda _n: None)(a.operation.name))
            )
        facts = self._preview(request, a.operation.preview, executor)
        if isinstance(facts, str):
            # It cannot happen, so there is nothing to ask about (#1117).
            return Outcome(action_id, False, a.level, "tool_error", facts)
        outcome = self._ask(action_id, request, session, a, exact=exact, now=now, facts=facts)
        if outcome.allowed and fingerprint is not None:
            self.pins.pin(request.tool, request.operation, fingerprint)
        return outcome

    def _changed(self, request: ActionRequest, executor: object) -> str | None:
        """The operation's new fingerprint if it changed since it was trusted."""
        if executor is None or self.manifests.is_builtin(request.tool):
            return None
        current = getattr(executor, "fingerprints", dict)()
        if request.operation not in current:
            return None  # the server has no such operation: the call fails there
        if not self.pins.changed(request.tool, request.operation, current):
            return None
        return current[request.operation]

    def _preview(self, request: ActionRequest, name: str | None, executor: object) -> dict | str:
        """What the operation's ``preview`` says it will do (G198), for the person
        only, never for Gloxi. The same limits as in the system service (gate.rs);
        a preview that fails says so and the person decides without it.

        A preview that takes ``change`` is told which operation is asked for,
        and may answer ``impossible``: the text is returned as it is."""
        if name is None:
            return {}
        entry = getattr(executor, "entry", lambda _n: None)(name)
        takes = (entry or {}).get("inputSchema", {}).get("properties")
        arguments = {k: v for k, v in request.arguments.items() if takes is None or k in takes}
        if takes is not None and "change" in takes:
            arguments["change"] = request.operation
        try:
            said = executor.execute(replace(request, operation=name, arguments=arguments))
        except Exception as e:  # noqa: BLE001 - any failure only loses the preview
            return {"preview": _short(f"not available: {e}")}
        if isinstance(said, dict) and isinstance(said.get("impossible"), str):
            return _short(said["impossible"])
        facts = said.get("facts") if isinstance(said, dict) else None
        if not isinstance(facts, dict):
            return {}
        return {
            _short(str(k)): _short(v) if isinstance(v, str) else v
            for k, v in list(facts.items())[:MAX_PREVIEW_LINES]
        }

    def _exact_only(self, a: Assessment) -> bool:
        """One level above the limit only because the conversation is tainted.

        Sandro-lite still lets the person allow such an action, but only once,
        no permission covers it, and the question shows exactly what will be
        done, so a command smuggled in through a file is in plain sight
        (decision of 2026-11-03: "find a note and change it" in one chat). It
        must stay inside the allowed folders and be undoable.
        """
        op = a.operation
        return (
            a.taint_only
            and a.level == self.config.max_level.raised()
            and a.in_bounds
            and op is not None
            and (op.undoable or op.reversible)
        )

    def _ask(
        self,
        action_id: str,
        request: ActionRequest,
        session: SessionState,
        a: Assessment,
        *,
        exact: bool = False,
        now: str = "",
        facts: dict | None = None,
    ) -> Outcome:
        assert a.level is not None and a.operation is not None
        shown = exact or a.operation.show_arguments
        content = {**(facts or {}), **(request.arguments if shown else {})}
        content = content if shown or content else None
        if content is not None and now:
            content[NOW_DESCRIBED] = _short(now)
        question = Question(
            own_undo=request.own_undo,
            summary=_(a.operation.summary),
            reason=request.reason,
            tool=request.tool,
            operation=request.operation,
            resources=tuple(r.uri for r in request.resources),
            level=a.level,
            undoable=(
                a.operation.undoable or a.operation.reversible or not a.operation.changes_state
            ),
            raises=a.raises,
            taint_sources=tuple(session.taint_sources),
            choices=(Answer.ONCE,) if exact else choices_for(a.level, a.in_bounds),
            content=content,
        )
        with self._ask_lock:
            started = time.monotonic()
            try:
                answer = self.confirmer.ask(question, self.config.confirm_timeout)
            except Exception:  # a broken dialog is a "no"
                answer = Answer.FAILED
            # The gate keeps the time itself: an answer after it ran out is no answer.
            if time.monotonic() - started > self.config.confirm_timeout + LATE_GRACE:
                answer = Answer.TIMED_OUT if answer is not Answer.FAILED else answer
        if answer is Answer.FAILED:
            return Outcome(
                action_id, False, a.level, "denied_error", "the question could not be shown"
            )
        if answer is Answer.TIMED_OUT:
            return Outcome(
                action_id, False, a.level, "denied_timeout", "the user did not answer in time"
            )
        if answer is Answer.DENY or answer not in question.choices:
            return Outcome(action_id, False, a.level, "denied_user", "the user said no")
        if answer in (Answer.SESSION, Answer.ALWAYS):
            duration = "session" if answer is Answer.SESSION else "permanent"
            roots = [r for r in a.roots if r is not None]
            grant = self.grants.add(request.tool, request.operation, roots, a.level, duration)
            try:
                self.journal.append(
                    "grant",
                    {
                        "grant_id": grant.id,
                        "tool": grant.tool,
                        "operation": grant.operation,
                        "roots": list(grant.roots),
                        "level": grant.level,
                        "duration": grant.duration,
                    },
                    action_id,
                )
            except JournalError:
                self.grants.revoke(grant.id)
                raise
        return Outcome(action_id, True, a.level, "allowed", f"the user allowed ({answer.value})")

    # -- carrying out ------------------------------------------------------

    def _execute(
        self, action_id: str, request: ActionRequest, session: SessionState, outcome: Outcome
    ) -> Outcome:
        executor = self.tools.get(request.tool)
        manifest = self.manifests.get(request.tool)
        assert executor is not None and manifest is not None
        op = manifest.operation(request.operation)
        assert op is not None
        try:
            result = executor.execute(request)
            ok, code, message = True, "allowed", outcome.message
        except ToolError as e:
            result, ok, code, message = None, False, "tool_error", str(e)
        except Exception as e:  # the tool must not take the gate down with it
            name = type(e).__name__
            result, ok, code, message = None, False, "tool_error", f"tool failed: {name}"
        recorded = None
        if ok:
            try:
                recorded = digest(result)
            except (TypeError, ValueError):  # a lone surrogate, or not JSON at all
                result, ok, code = None, False, "tool_error"
                message = "the tool's answer cannot be recorded"
        keros = None
        record: dict[str, Any] = {"ok": ok, "code": code, "result": recorded}
        # A tool's error text is its content too: it reaches Gloxi through the same checks.
        external = op.returns_external and (ok or code == "tool_error")
        if external:
            source = f"{request.tool}.{request.operation}"
            session.taint(source)
            seen = result if ok else {"error": message}
            findings = session.keros.inspect(source, seen, model=self.model_check)
            keros = {
                "source": source,
                "untrusted": True,
                "findings": [f.to_json() for f in findings],
            }
            record["keros"] = [f.rule for f in findings]
            report = session.keros.last_report
            if report is not None:
                keros["model"] = report.to_json()
                record["keros_model"] = report.status
        undo = undo_info(request, op, result) if ok else None
        if undo:
            record["undo"] = undo
        try:
            self.journal.append("result", record, action_id)
        except JournalError as e:
            # Already done, but Gloxi gets nothing it cannot account for.
            return Outcome(action_id, False, outcome.level, "denied_journal", str(e))
        return Outcome(action_id, True, outcome.level, code, message, result if ok else None, keros)

    def undo(self, action_id: str, session: SessionState) -> Outcome:
        """Undo an earlier action by its journal id: a new ``restore`` request.

        The undo goes through the gate like any other action (and is
        journalled), so it is confirmed and can itself be undone. It reads
        only a journal whose chain holds, uses the first result of the
        action, and refuses an action that was already undone or whose undo
        is running now.
        """
        with self._undo_lock:
            if action_id in self._undoing:
                return Outcome(
                    new_action_id(), False, None, "denied_unknown", "the undo is already running"
                )
            self._undoing.add(action_id)
        try:
            return self._undo(action_id, session)
        finally:
            with self._undo_lock:
                self._undoing.discard(action_id)

    def _undo(self, action_id: str, session: SessionState) -> Outcome:
        nothing = Outcome(new_action_id(), False, None, "denied_unknown", "nothing to undo")
        path = self.config.journal_path
        if not path.exists():
            return nothing
        checked = verify(path)
        if not checked.ok:
            why = f"the journal is broken (line {checked.line}: {checked.problem})"
            return Outcome(new_action_id(), False, None, "denied_journal", why)
        tool, undo, results = None, None, 0
        undo_reason = f"Undo action {action_id}"
        undo_requests: set[str] = set()
        for _line, rec in read_records(path):
            if not rec:
                continue
            data = rec.get("data") or {}
            kind = rec.get("kind")
            rec_id = rec.get("action_id")
            if kind == "request" and data.get("reason") == undo_reason and isinstance(rec_id, str):
                undo_requests.add(rec_id)
            elif kind == "result" and rec_id in undo_requests and data.get("ok") is True:
                return Outcome(new_action_id(), False, None, "denied_unknown", "already undone")
            if rec_id != action_id:
                continue
            if kind == "request" and tool is None:
                tool = data.get("tool")
            elif kind == "result":
                results += 1
                if results == 1:
                    undo = data.get("undo")
        if results > 1:
            return Outcome(
                new_action_id(),
                False,
                None,
                "denied_journal",
                "the action has more than one result",
            )
        if not tool or not isinstance(undo, dict):
            return nothing
        if isinstance(undo.get("arguments"), dict):
            # A change the tool can put back itself (ADR 0023, section 3).
            resources, arguments = [], undo["arguments"]
        elif isinstance(undo.get("path"), str) and isinstance(undo.get("backup_id"), str):
            resources = [Path(undo["path"]).as_uri()]
            arguments = {"path": undo["path"], "backup_id": undo["backup_id"]}
        else:
            return Outcome(new_action_id(), False, None, "denied_unknown", "nothing to undo")
        try:
            request = parse_request(
                {
                    "tool": tool,
                    "operation": "restore",
                    "resources": resources,
                    "reason": f"Undo action {action_id}",
                    "arguments": arguments,
                }
            )
        except RequestError:
            return Outcome(new_action_id(), False, None, "denied_unknown", "nothing to undo")
        return self.handle(replace(request, own_undo=True), session)

    @staticmethod
    def _describe(request: ActionRequest, session: SessionState) -> dict[str, Any]:
        uris = [r.uri for r in request.resources]
        return {
            "tool": request.tool,
            "operation": request.operation,
            "resources": uris[:JOURNAL_MAX_RESOURCES],
            "resource_count": len(uris),
            "resources_digest": digest(uris),
            "reason": request.reason,
            "user_turn": request.user_turn,
            "arguments": digest(request.arguments),
            "tainted": session.tainted,
        }
