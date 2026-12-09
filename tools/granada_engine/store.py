"""Atomic JSON storage and a cross-process engine lock."""

from __future__ import annotations

import json
import os
import time
import tempfile
from contextlib import contextmanager
from pathlib import Path

from .util import iso, pid_alive
from . import strict_json

MAX_STATE_BYTES = 16_000_000


@contextmanager
def file_lock(path: Path):
    """Cross-process exclusive lock held by the OS file handle.

    The lock is released automatically when the process dies, so a crashed
    coordinator never leaves a permanent lock behind.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX)
        yield


@contextmanager
def try_file_lock(path: Path):
    """Nonblocking OS guard; never unlink another process lock or marker."""
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("unsafe lock path")
    with path.open("a+b") as handle:
        handle.seek(0, 2)
        if not handle.tell():
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise LockHeldError("state guard busy; preserve current generation") from exc
        yield


def load_json(path: Path, default):
    try:
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError("unsafe state file")
        with path.open("rb") as stream:
            raw = stream.read(MAX_STATE_BYTES + 1)
        if len(raw) > MAX_STATE_BYTES:
            raise ValueError("state file exceeds size bound")
        return strict_json.loads(raw.decode("utf-8"))
    except FileNotFoundError:
        return default
    except (OSError, ValueError, RecursionError) as error:
        raise ValueError(f"cannot decode state {path}; preserve for review") from error


def save_json(path: Path, payload) -> None:
    text = json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    if len(text.encode("utf-8")) > MAX_STATE_BYTES:
        raise ValueError("state exceeds size bound")
    # json.dumps can coerce distinct Python keys to the same JSON key.
    # Never atomically replace readable state with our own unreadable output.
    strict_json.loads(text)
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("unsafe state file")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        # Unique per write, including concurrent threads in one process.
        # Flush the new file before replacing the old atomic snapshot.
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8",
                                         dir=path.parent, prefix=path.name + ".",
                                         suffix=".tmp", delete=False) as handle:
            tmp = Path(handle.name)
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
        tmp = None
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def append_jsonl(path: Path, payload: dict) -> None:
    raw = (json.dumps(payload, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
    strict_json.loads(raw.decode("utf-8"))
    if path.is_symlink() or (path.exists() and (not path.is_file() or path.stat().st_nlink != 1)):
        raise ValueError("unsafe progress journal")
    if len(raw) + (path.stat().st_size if path.exists() else 0) > MAX_STATE_BYTES:
        raise ValueError("progress journal exceeds bound; preserve original")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("ab") as handle:
        handle.write(raw)
        handle.flush()
        os.fsync(handle.fileno())


class LockHeldError(RuntimeError):
    """Another live process owns the engine lock."""


class EngineLock:
    """Hold an OS-backed single-writer fence for the complete engine lifetime.

    The JSON marker remains for operator visibility and legacy compatibility.
    A separate guard file is never unlinked, avoiding stale-marker unlink races.
    """

    def __init__(self, path: Path):
        self.path = path
        self.held = False
        self._guard = None

    def acquire(self) -> None:
        if self.held:
            raise LockHeldError("engine lock already held")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        guard = self.path.with_name(self.path.name + ".guard").open("a+b")
        try:
            guard.seek(0, 2)
            if not guard.tell():
                guard.write(b"0")
                guard.flush()
            guard.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(guard.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(guard.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise LockHeldError("engine already running or guard unavailable") from exc
            if self.path.exists():
                try:
                    owner = load_json(self.path, {})
                except ValueError as exc:
                    raise LockHeldError("invalid engine marker; manual review required") from exc
                if not isinstance(owner, dict) or type(owner.get("pid")) is not int:
                    raise LockHeldError("invalid engine marker; manual review required")
                if pid_alive(owner["pid"]):
                    raise LockHeldError(f"engine already running as pid {owner['pid']}")
            save_json(self.path, {"pid": os.getpid(), "started_at": iso()})
            self._guard = guard
            self.held = True
        except BaseException:
            guard.close()
            raise

    def release(self) -> None:
        if not self.held:
            return
        try:
            owner = load_json(self.path, {})
            if isinstance(owner, dict) and owner.get("pid") == os.getpid():
                self.path.unlink(missing_ok=True)
        finally:
            self.held = False
            if self._guard is not None:
                self._guard.close()
                self._guard = None

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *exc_info):
        self.release()
        return False


def wait_for_exit(pid: int | None, timeout: float = 15.0) -> bool:
    """Wait for a process to disappear; True when it is gone."""
    if not pid or pid <= 0:
        return True
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not pid_alive(pid):
            return True
        time.sleep(0.25)
    return not pid_alive(pid)
