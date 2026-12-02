"""Atomic JSON storage and a cross-process engine lock."""

from __future__ import annotations

import json
import os
import time
from contextlib import contextmanager
from pathlib import Path

from .util import iso, pid_alive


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


def load_json(path: Path, default):
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return default
    except OSError as error:
        raise ValueError(f"cannot read {path}: {error}") from error
    try:
        return json.loads(text)
    except json.JSONDecodeError as error:
        raise ValueError(f"corrupt JSON in {path}: {error}") from error


def save_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def append_jsonl(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, ensure_ascii=False) + "\n")


class LockHeldError(RuntimeError):
    """Another live process owns the engine lock."""


class EngineLock:
    """Exclusive single-writer lock for the engine run loop.

    A lock whose owner process is gone is stale and is reclaimed, so a
    machine crash never blocks the next start.
    """

    def __init__(self, path: Path):
        self.path = path
        self.held = False

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(3):
            try:
                descriptor = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                owner = load_json(self.path, {})
                pid = owner.get("pid")
                if pid_alive(pid):
                    raise LockHeldError(
                        f"engine already running as pid {pid} since {owner.get('started_at')}"
                    )
                self.path.unlink(missing_ok=True)
                continue
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump({"pid": os.getpid(), "started_at": iso()}, handle)
            self.held = True
            return
        raise LockHeldError(f"could not acquire {self.path}")

    def release(self) -> None:
        if not self.held:
            return
        self.held = False
        try:
            owner = load_json(self.path, {})
            if owner.get("pid") == os.getpid():
                self.path.unlink(missing_ok=True)
        except ValueError:
            self.path.unlink(missing_ok=True)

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
