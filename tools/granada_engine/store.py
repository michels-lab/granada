"""Atomic JSON storage and a cross-process engine lock."""

from __future__ import annotations

import json
import os
import stat
import time
import tempfile
from contextlib import contextmanager
from pathlib import Path

from .util import iso, pid_alive
from . import strict_json

MAX_STATE_BYTES = 16_000_000


def _guard_stat(path):
    """Reject aliases and non-regular lock files before touching their bytes."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)):
        raise ValueError("unsafe lock path")
    return info


def _verify_guard(path, handle):
    current = _guard_stat(path)
    opened = os.fstat(handle.fileno())
    if (current is None or not stat.S_ISREG(opened.st_mode)
            or opened.st_nlink != 1 or not os.path.samestat(current, opened)):
        raise ValueError("lock identity changed; preserve current state")


def _open_guard(path):
    """Open without truncation and bind the pathname to the retained handle."""
    before = _guard_stat(path)
    flags = os.O_RDWR | os.O_CREAT | os.O_APPEND
    flags |= getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    # If the name is swapped to a FIFO between stat and open on POSIX,
    # opening it must not wait for a peer. The retained-handle check below
    # still rejects every non-regular file.
    flags |= getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags, 0o600)
    try:
        opened = os.fstat(fd)
        named = _guard_stat(path)
        if (named is None or not stat.S_ISREG(opened.st_mode)
                or opened.st_nlink != 1 or not os.path.samestat(named, opened)
                or (before is not None and not os.path.samestat(before, opened))):
            raise ValueError("lock identity changed during open")
    except BaseException:
        os.close(fd)
        raise
    # Only a verified regular descriptor reaches the buffered seekable
    # wrapper. A FIFO swap otherwise raises during fdopen and may already
    # close the descriptor before the caller can handle the error.
    try:
        handle = os.fdopen(fd, "a+b")
    except BaseException:
        try:
            os.close(fd)
        except OSError:
            pass
        raise
    try:
        _verify_guard(path, handle)
        if before is not None and not os.path.samestat(before, os.fstat(handle.fileno())):
            raise ValueError("lock identity changed during open")
        return handle
    except BaseException:
        handle.close()
        raise


@contextmanager
def file_lock(path: Path):
    """Cross-process exclusive lock held by the OS file handle.

    The lock is released automatically when the process dies, so a crashed
    coordinator never leaves a permanent lock behind.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with _open_guard(path) as handle:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX)
        _verify_guard(path, handle)
        yield


@contextmanager
def try_file_lock(path: Path):
    """Nonblocking OS guard; never unlink another process lock or marker."""
    with _open_guard(path) as handle:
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
        _verify_guard(path, handle)
        yield


def _state_stat(path):
    try:
        return _guard_stat(path)
    except ValueError as exc:
        raise ValueError("unsafe state file") from exc


def _same_file(before, after):
    return (before is not None and after is not None
            and os.path.samestat(before, after)
            and before.st_nlink == after.st_nlink == 1
            and before.st_size == after.st_size)


def _same_snapshot(before, after):
    # Compare metadata only within the same observation source. Windows
    # pathname and fd stat APIs may expose different timestamp precision.
    return (_same_file(before, after)
            and before.st_mtime_ns == after.st_mtime_ns
            and before.st_ctime_ns == after.st_ctime_ns)


def _read_state_bytes(path, limit):
    """Read one existing single-link snapshot; do not mistake a race for absence."""
    before = _state_stat(path)
    if before is None:
        return None
    # As for lock acquisition, a pathname can become a FIFO or symlink
    # after lstat. Open a raw descriptor without following or waiting on
    # such a replacement where the platform supports those flags.
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = None
    try:
        fd = os.open(path, flags)
        opened = os.fstat(fd)
        if (not stat.S_ISREG(opened.st_mode)
                or not _same_file(before, opened)
                or not _same_snapshot(before, _state_stat(path))):
            raise ValueError("state changed during open")
        if opened.st_size > limit:
            raise ValueError("state file exceeds size bound")
        # The descriptor remains ours even if buffering setup fails.
        with os.fdopen(fd, "rb", closefd=False) as stream:
            raw = stream.read(limit + 1)
        if (not _same_snapshot(opened, os.fstat(fd))
                or not _same_snapshot(before, _state_stat(path))):
            raise ValueError("state changed during read")
    except FileNotFoundError as exc:
        raise ValueError("state disappeared during read; preserve for review") from exc
    finally:
        if fd is not None:
            os.close(fd)
    if len(raw) > limit:
        raise ValueError("state file exceeds size bound")
    if len(raw) != opened.st_size:
        raise ValueError("state read length changed; preserve for review")
    return raw


def retain_state(path, limit):
    """Retain a named generation, including a genuinely absent record."""
    path = Path(path)
    before = _state_stat(path)
    raw = _read_state_bytes(path, limit)
    after = _state_stat(path)
    if before is None:
        if raw is not None or after is not None:
            raise ValueError("state appeared during snapshot")
    elif raw is None or not _same_snapshot(before, after):
        raise ValueError("state generation changed during snapshot")
    return raw, before


def verify_retained_state(path, limit, retained):
    """Check exact bytes AND named identity, not just semantic equality."""
    raw, before = retained
    current, after = retain_state(path, limit)
    if current != raw or (before is None and after is not None) or (
            before is not None and not _same_snapshot(before, after)):
        raise ValueError("retained state generation changed")


def read_existing_bytes(path: Path, limit: int) -> bytes:
    """Read an independent, bounded snapshot; absence is not evidence."""
    raw = _read_state_bytes(Path(path), limit)
    if raw is None:
        raise FileNotFoundError("required snapshot missing")
    return raw


def load_json_snapshot(path: Path, default, *, limit=None):
    """Return the exact validated preimage and logical document together.

    None is a genuinely missing snapshot, not an empty file or read error.
    Writers can carry the preimage through validation to atomic publication.
    """
    try:
        raw = _read_state_bytes(path, MAX_STATE_BYTES if limit is None else limit)
        return raw, default if raw is None else strict_json.loads(raw.decode("utf-8"))
    except (OSError, ValueError, RecursionError) as error:
        raise ValueError(f"cannot decode state {path}; preserve for review") from error


def load_json_custody(path: Path, default, *, limit=None):
    """Decode a retained named generation, including an absent preimage."""
    limit = MAX_STATE_BYTES if limit is None else limit
    try:
        retained = retain_state(path,limit)
        raw = retained[0]
        doc = default if raw is None else strict_json.loads(raw.decode("utf-8"))
        verify_retained_state(path,limit,retained)
        return retained,doc
    except (OSError,ValueError,RecursionError) as exc:
        raise ValueError(f"cannot decode state {path}; preserve for review") from exc


def load_json(path: Path, default):
    return load_json_snapshot(path, default)[1]


def _verify_staged(path, expected, raw):
    """Verify staged identity and exact bytes, including after the handle closes."""
    before = _state_stat(path)
    if (not _same_file(expected, before)
            or _read_state_bytes(path, len(raw)) != raw
            or not _same_snapshot(before, _state_stat(path))):
        raise ValueError("staging identity or bytes changed; preserve for review")
    return before


@contextmanager
def _stage_bytes(directory, prefix, raw):
    """Flush private staging; never remove a replaced or aliased staging name."""
    temporary = verified = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb", dir=directory, prefix=prefix,
                                         suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            initial = os.fstat(handle.fileno())
            try:
                handle.write(raw)
                handle.flush()
                os.fsync(handle.fileno())
            except BaseException:
                # A failed flush/write is not a publication. Retire only our
                # still-independent staging inode, never a replacement name.
                try:
                    opened = os.fstat(handle.fileno())
                    named = _state_stat(temporary)
                    if os.path.samestat(initial, opened) and _same_file(opened, named):
                        verified = named
                except (OSError, ValueError):
                    pass
                raise
            opened = os.fstat(handle.fileno())
            if (not os.path.samestat(initial, opened)
                    or not _same_file(opened, _state_stat(temporary))):
                raise ValueError("staging identity changed during write")
        verified = _verify_staged(temporary, opened, raw)
        yield temporary, verified
    finally:
        if temporary is not None and verified is not None:
            # Failed publication may leave a known, unchanged single-link
            # temporary. Unknown/replaced/aliased residue is review material.
            try:
                if _same_snapshot(verified, _state_stat(temporary)):
                    temporary.unlink()
            except (OSError, ValueError):
                pass


def publish_new_bytes(path: Path, raw: bytes, *, prefix=".publication-", before_link=None):
    """Publish one complete independent file without overwriting any existing name.

    Both hardlink names must be our staging identity before retiring the alias.
    Ambiguous residue is retained; successful return requires exact single-link
    bytes. The optional callback runs before the final staging check.
    """
    with _stage_bytes(path.parent, prefix, raw) as (temporary, staged):
        if before_link is not None:
            before_link()
        _verify_staged(temporary, staged, raw)
        os.link(temporary, path)
        for member in (temporary, path):
            observed = member.lstat()
            if (not stat.S_ISREG(observed.st_mode) or observed.st_nlink != 2
                    or not os.path.samestat(staged, observed)
                    or staged.st_size != observed.st_size
                    or getattr(observed, "st_file_attributes", 0)
                    & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)):
                raise ValueError("publication identity changed; preserve both names")
        temporary.unlink()
        return _verify_staged(path, staged, raw)


def _json_bytes(payload, *, max_bytes=MAX_STATE_BYTES):
    if type(max_bytes) is not int or not 0 < max_bytes <= MAX_STATE_BYTES:
        raise ValueError("invalid state byte bound")
    text = json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    # Preserve the historic text-mode newline format, including native Windows.
    raw = text.replace("\n", os.linesep).encode("utf-8")
    if len(raw) > max_bytes:
        raise ValueError("state exceeds size bound")
    # json.dumps can coerce distinct Python keys to the same JSON key.
    # Never atomically replace readable state with our own unreadable output.
    strict_json.loads(text)
    return raw


_NO_EXPECTATION = object()


def save_json(path: Path, payload, *, expected_raw=_NO_EXPECTATION,
              max_bytes=MAX_STATE_BYTES, expected_retained=_NO_EXPECTATION):
    """Atomic snapshot replacement; optionally require the caller's exact preimage.

    None means an explicitly absent byte preimage, not an unchecked write.
    expected_retained carries the original named generation from retain_state;
    on that path return the exact published generation for a later transition.
    Cooperative locking is still required; this is not a distributed CAS.
    """
    raw = _json_bytes(payload, max_bytes=max_bytes)
    if expected_retained is not _NO_EXPECTATION:
        if (expected_raw is not _NO_EXPECTATION and expected_raw != expected_retained[0]):
            raise ValueError("inconsistent retained state preimage")
        expected_raw = expected_retained[0]
    published = _replace_json_bytes(path, raw, expected_raw=expected_raw,
                                    expected_retained=expected_retained)
    if expected_retained is not _NO_EXPECTATION:
        return raw, published


def _replace_json_bytes(path, raw, *, expected_raw, expected_retained=_NO_EXPECTATION):
    """Return the verified identity of the exact published snapshot."""
    before = _state_stat(path)

    def require_preimage():
        if expected_retained is not _NO_EXPECTATION:
            try:
                verify_retained_state(path, MAX_STATE_BYTES, expected_retained)
            except (OSError, ValueError) as exc:
                raise ValueError("state preimage changed; preserve current snapshot") from exc
        if expected_raw is not _NO_EXPECTATION and _read_state_bytes(path, MAX_STATE_BYTES) != expected_raw:
            raise ValueError("state preimage changed; preserve current snapshot")
        current = _state_stat(path)
        if not (before is None and current is None) and not _same_snapshot(before, current):
            raise ValueError("state changed before replacement; preserve current snapshot")

    require_preimage()
    path.parent.mkdir(parents=True, exist_ok=True)
    if before is None:
        # An absent preimage is a create-only operation, including at the
        # final OS publication boundary. Never replace a competing creation.
        try:
            return publish_new_bytes(path, raw, prefix=path.name + ".", before_link=require_preimage)
        except FileExistsError as exc:
            raise ValueError("state preimage changed; preserve current snapshot") from exc
    with _stage_bytes(path.parent, path.name + ".", raw) as (temporary, staged):
        require_preimage()
        _verify_staged(temporary, staged, raw)
        # Recheck the exact expected preimage after the final staging read.
        require_preimage()
        os.replace(temporary, path)
        # A late mismatch is ambiguous, not authorization to overwrite again.
        return _verify_staged(path, staged, raw)


def append_jsonl(path: Path, payload: dict, *, expected_raw=_NO_EXPECTATION) -> None:
    """Append under the caller's writer guard, optionally fencing exact bytes.

    A missing expected preimage is distinct from an existing empty journal.
    This is a cooperative guard, not a distributed CAS.
    """
    raw = (json.dumps(payload, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
    strict_json.loads(raw.decode("utf-8"))
    before = _state_stat(path)
    if expected_raw is not _NO_EXPECTATION and _read_state_bytes(path, MAX_STATE_BYTES) != expected_raw:
        raise ValueError("progress journal preimage changed; preserve original")
    if len(raw) + (before.st_size if before is not None else 0) > MAX_STATE_BYTES:
        raise ValueError("progress journal exceeds bound; preserve original")
    path.parent.mkdir(parents=True, exist_ok=True)
    if before is None:
        # Do not open or adopt a competing empty journal. Publish the first
        # complete record with the same create-only primitive as snapshots.
        def require_absent():
            if _state_stat(path) is not None:
                raise ValueError("progress journal preimage changed; preserve original")
        try:
            publish_new_bytes(path, raw, prefix=path.name + ".", before_link=require_absent)
        except FileExistsError as exc:
            raise ValueError("progress journal preimage changed; preserve original") from exc
        return
    with _open_guard(path) as handle:
        opened = os.fstat(handle.fileno())
        if not _same_file(before, opened) or not _same_snapshot(before, _state_stat(path)):
            raise ValueError("progress journal changed before append")
        if len(raw) + opened.st_size > MAX_STATE_BYTES:
            raise ValueError("progress journal exceeds bound; preserve original")
        if opened.st_size:
            handle.seek(-1, os.SEEK_END)
            if handle.read(1) != b"\n":
                raise ValueError("partial progress journal; preserve original")
        if expected_raw is not _NO_EXPECTATION:
            handle.seek(0)
            if handle.read(MAX_STATE_BYTES + 1) != (expected_raw if expected_raw is not None else b""):
                raise ValueError("progress journal preimage changed; preserve original")
        if not _same_snapshot(opened, os.fstat(handle.fileno())):
            raise ValueError("progress journal changed before append")
        _verify_guard(path, handle)
        handle.write(raw)
        handle.flush()
        os.fsync(handle.fileno())
        _verify_guard(path, handle)
        if os.fstat(handle.fileno()).st_size != opened.st_size + len(raw):
            raise ValueError("progress append size changed; preserve for review")
        if expected_raw is not _NO_EXPECTATION:
            expected = (expected_raw if expected_raw is not None else b"") + raw
            if _read_state_bytes(path, MAX_STATE_BYTES) != expected:
                raise ValueError("progress append bytes changed; preserve for review")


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
        self._marker_identity = None
        self._marker_raw = None

    def acquire(self) -> None:
        if self.held:
            raise LockHeldError("engine lock already held")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        guard_path = self.path.with_name(self.path.name + ".guard")
        guard = _open_guard(guard_path)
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
            _verify_guard(guard_path, guard)
            try:
                before = _read_state_bytes(self.path, MAX_STATE_BYTES)
                if before is not None:
                    owner = strict_json.loads(before.decode("utf-8"))
                    if (not isinstance(owner, dict) or type(owner.get("pid")) is not int
                            or not 0 < owner["pid"] <= 0xFFFFFFFF):
                        raise ValueError("invalid marker PID")
                else:
                    owner = None
            except (OSError, ValueError, RecursionError) as exc:
                raise LockHeldError("invalid engine marker; manual review required") from exc
            if owner is not None and pid_alive(owner["pid"]):
                raise LockHeldError(f"engine already running or liveness unresolved as pid {owner['pid']}")
            _verify_guard(guard_path, guard)
            raw = _json_bytes({"pid": os.getpid(), "started_at": iso()})
            published = _replace_json_bytes(self.path, raw, expected_raw=before)
            self._marker_identity = published
            self._marker_raw = raw
            self._guard = guard
            self.held = True
        except BaseException:
            guard.close()
            raise

    def release(self) -> None:
        if not self.held:
            return
        try:
            guard_path = self.path.with_name(self.path.name + ".guard")
            _verify_guard(guard_path, self._guard)
            current = _state_stat(self.path)
            if (not _same_snapshot(self._marker_identity, current)
                    or _read_state_bytes(self.path, MAX_STATE_BYTES) != self._marker_raw):
                raise ValueError("engine marker identity or bytes changed; preserve current marker")
            _verify_guard(guard_path, self._guard)
            if not _same_snapshot(current, _state_stat(self.path)):
                raise ValueError("engine marker changed before release; preserve current marker")
            # The cooperative OS guard is held until after unlink. This is
            # not an atomic compare-and-unlink against noncooperative writers.
            self.path.unlink()
        finally:
            self.held = False
            self._marker_identity = None
            self._marker_raw = None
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
