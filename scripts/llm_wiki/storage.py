"""Single-writer, compare-and-swap transactions with explicit recovery."""
from __future__ import annotations

import os
import re
import socket
import uuid
from contextlib import contextmanager
from pathlib import Path

from .model import WikiError, digest, is_link_or_junction, json_text, load_json, no_link_path, now, require_safe, safe_path


def read_text(path: Path) -> str | None:
    if not path.exists():
        return None
    with path.open(encoding="utf-8", newline="") as handle:
        return handle.read()


def version(text: str | None) -> str | None:
    return digest(text) if text is not None else None


def atomic_write(path: Path, content: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name("." + path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temp.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    finally:
        if temp.exists():
            temp.unlink()


class Store:
    def __init__(self, root: Path, state_root: Path | None = None, base: str | None = None):
        self.root = root.resolve()
        self.state_base = (state_root or root).resolve()
        self.state = self.state_base / "schema" / ".state"
        self.base = base
        self.lock_path = self.state / "writer.lock"

    def _check_state_path(self):
        transactions = self.state / "transactions"
        if (is_link_or_junction(self.state_base / "schema") or is_link_or_junction(self.state)
                or is_link_or_junction(transactions) or is_link_or_junction(self.lock_path)):
            raise WikiError("state path is a link or junction; choose a unique root")
        if self.state.exists() and not self.state.is_dir():
            raise WikiError("state path is not a directory")
        if transactions.exists() and not transactions.is_dir():
            raise WikiError("transaction path is not a directory")

    @contextmanager
    def lock(self):
        self._check_state_path()
        self.state.mkdir(parents=True, exist_ok=True)
        token = uuid.uuid4().hex
        try:
            with self.lock_path.open("x", encoding="utf-8") as handle:
                handle.write(json_text({"pid": os.getpid(), "host": socket.gethostname(), "token": token, "created_at": now()}))
        except FileExistsError as exc:
            raise WikiError("writer lock exists; inspect owner before recover --break-lock") from exc
        try:
            yield
        finally:
            if self.lock_path.exists() and load_json(self.lock_path.read_text(encoding="utf-8")).get("token") == token:
                self.lock_path.unlink()

    def journals(self):
        self._check_state_path()
        paths = sorted((self.state / "transactions").glob("*.json"))
        for path in paths:
            if is_link_or_junction(path):
                raise WikiError("transaction journal is a link or junction")
        return paths

    def pending(self):
        return [p for p in self.journals() if load_json(p.read_text(encoding="utf-8")).get("status") == "pending"]

    def revision(self):
        return [(p.name, p.stat().st_mtime_ns, p.stat().st_size) for p in self.journals()]

    def replay(self, operation_id, intent):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", operation_id):
            raise WikiError("invalid operation id")
        self._check_state_path()
        path = self.state / "transactions" / (operation_id + ".json")
        if is_link_or_junction(path):
            raise WikiError("transaction journal is a link or junction")
        if not path.exists():
            return None
        prior = load_json(path.read_text(encoding="utf-8"))
        if prior.get("intent") != intent:
            raise WikiError("operation id reused with different input")
        if prior.get("status") != "committed":
            raise WikiError("operation needs recovery before retry")
        return {**prior.get("receipt", {}), "operation_id": operation_id, "replayed": True}

    def commit(self, changes: dict[str, str | None], expected: dict[str, str | None],
               operation_id: str | None = None, fail_after: int | None = None,
               intent: str | None = None, receipt: dict | None = None) -> dict:
        operation_id = operation_id or uuid.uuid4().hex
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", operation_id):
            raise WikiError("invalid operation id")
        for name, content in changes.items():
            target = no_link_path(self.root, name)
            if self.base == "project" and name not in {"AGENTS.md", "CLAUDE.md"}:
                raise WikiError("binding transaction may only update entry documents")
            if target == self.root or target.is_relative_to(self.state) or target.is_relative_to(self.root / "schema" / ".state"):
                raise WikiError("transaction cannot overwrite internal state")
            if content is not None:
                require_safe(content)
        with self.lock():
            journal_path = self.state / "transactions" / (operation_id + ".json")
            if is_link_or_junction(journal_path):
                raise WikiError("transaction journal is a link or junction")
            if journal_path.exists():
                prior = load_json(journal_path.read_text(encoding="utf-8"))
                if prior["status"] == "committed":
                    if intent is not None:
                        return self.replay(operation_id, intent)
                    if prior.get("after") != changes:
                        raise WikiError("operation id reused with different content")
                    return {"operation_id": operation_id, "replayed": True}
                raise WikiError("operation needs recovery before retry")
            if self.pending():
                raise WikiError("unfinished transaction; run recover before writing")
            before = {}
            for name, expected_hash in expected.items():
                current = read_text(no_link_path(self.root, name))
                if version(current) != expected_hash:
                    raise WikiError("concurrent edit detected; reread and retry")
            for name in changes:
                if name not in expected:
                    raise WikiError("transaction lacks expected file fingerprint")
                before[name] = read_text(no_link_path(self.root, name))
                if before[name] is not None:
                    require_safe(before[name])
            journal = {"schema_version": 2, "operation_id": operation_id, "status": "pending",
                       "base": self.base or "knowledge",
                       "created_at": now(), "before": before, "after": changes, "intent": intent, "receipt": receipt or {}}
            if self.base == "project":
                try:
                    relative_root = os.path.relpath(self.root, self.state_base)
                except ValueError as exc:
                    raise WikiError("binding project root must share a drive with the knowledge base") from exc
                journal["target_root"] = relative_root.replace(os.sep, "/")
            atomic_write(journal_path, json_text(journal))
            for i, (name, content) in enumerate(changes.items(), 1):
                target = no_link_path(self.root, name)
                if content is None:
                    if target.exists():
                        target.unlink()
                else:
                    atomic_write(target, content)
                if fail_after == i:  # Fault injection is available only through the Python API.
                    raise WikiError("injected interruption; transaction remains recoverable")
            journal["status"] = "committed"
            atomic_write(journal_path, json_text(journal))
        return {**(receipt or {}), "operation_id": operation_id, "replayed": False}

    def break_dead_lock(self):
        self._check_state_path()
        if not self.lock_path.exists():
            return
        owner = load_json(self.lock_path.read_text(encoding="utf-8"))
        if owner.get("host") != socket.gethostname() or not isinstance(owner.get("pid"), int):
            raise WikiError("cannot prove lock owner is dead on this host")
        pid = owner["pid"]
        if pid <= 0:
            raise WikiError("invalid lock owner")
        if os.name == "nt":
            import ctypes
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.OpenProcess.restype = ctypes.c_void_p
            handle = kernel.OpenProcess(0x1000, False, pid)
            if handle:
                kernel.CloseHandle(ctypes.c_void_p(handle))
                raise WikiError("lock owner is still alive")
            if ctypes.get_last_error() != 87:  # ERROR_INVALID_PARAMETER: PID no longer exists.
                raise WikiError("cannot determine lock owner liveness")
        else:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                pass
            except PermissionError as exc:
                raise WikiError("cannot determine lock owner liveness") from exc
            else:
                raise WikiError("lock owner is still alive")
        self.lock_path.unlink()

    def recover(self, operation_id: str | None = None, rollback: bool = False, break_lock: bool = False,
                project_root: Path | None = None):
        if break_lock:
            self.break_dead_lock()
        recovered = []
        with self.lock():
            for path in self.journals():
                journal = load_json(path.read_text(encoding="utf-8"))
                if operation_id and journal["operation_id"] != operation_id:
                    continue
                if journal["status"] != "pending" and not (rollback and operation_id and journal["status"] == "committed"):
                    continue
                base = journal.get("base", "knowledge")
                if base == "project":
                    if project_root is None:
                        raise WikiError("binding recovery requires the configured project root")
                    relative_root = journal.get("target_root")
                    if (not isinstance(relative_root, str) or not relative_root
                            or Path(relative_root).is_absolute() or re.match(r"^[A-Za-z]:", relative_root)
                            or relative_root.startswith(("/", "\\"))):
                        raise WikiError("binding transaction has an invalid target root")
                    expected_root = (self.state_base / relative_root).resolve()
                    if not self.state_base.is_relative_to(expected_root):
                        raise WikiError("binding transaction target root does not contain the knowledge base")
                    base_root = Path(project_root).resolve()
                    if base_root != expected_root:
                        raise WikiError("binding transaction target root does not match project root")
                    if not self.root.is_relative_to(base_root):
                        raise WikiError("binding transaction root is outside the project root")
                elif base == "knowledge":
                    base_root = self.root
                else:
                    raise WikiError("invalid transaction base")
                desired = journal["before"] if rollback else journal["after"]
                # Check every file before touching any: never clobber post-transaction edits.
                for name in desired:
                    if base == "project" and name not in {"AGENTS.md", "CLAUDE.md"}:
                        raise WikiError("binding transaction may only update entry documents")
                    target = no_link_path(base_root, name)
                    if (target == base_root or target.is_relative_to(self.state)
                            or target.is_relative_to(self.root / "schema" / ".state")
                            or target.is_relative_to(base_root / "schema" / ".state")):
                        raise WikiError("recovery cannot overwrite internal state")
                    current = read_text(target)
                    if current not in (journal["before"][name], journal["after"][name]):
                        raise WikiError("recovery conflicts with later edits; manual reconciliation required")
                    if desired[name] is not None:
                        require_safe(desired[name])
                for name, content in desired.items():
                    target = no_link_path(base_root, name)
                    if content is None:
                        if target.exists():
                            target.unlink()
                    else:
                        atomic_write(target, content)
                journal["status"] = "rolled_back" if rollback else "committed"
                atomic_write(path, json_text(journal))
                recovered.append(journal["operation_id"])
        return {"recovered": recovered, "rollback": rollback}
