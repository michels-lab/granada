"""Bounded stdout transport for source-pinned local observation commands.

No shell, agent launch, raw stderr capture or process-tree exit inference.
The caller still validates the receipt and its enclosing observation budget.
"""
from __future__ import annotations

import functools
import math
import os
import shutil
import stat
import subprocess
import time

from . import quiet_process

CHUNK = 65536
POLL = 0.01
CLEANUP = 0.25


class OutputLimit(ValueError):
    pass


class CommandSource:
    """Bind one CLI resolution across an observation, not its provenance.

    Fixture resolvers retain their historical argument interface. A native
    reader also requires the resolved executable/shim's exact named-file
    identity through each read. This is not a signature or code attestation.
    """

    def __init__(self, resolve, *, physical=False):
        self.resolve = resolve
        self.physical = physical
        self.prefix = None
        self.files = ()

    @staticmethod
    def _file(value):
        found = shutil.which(value) if not os.path.isabs(value) else value
        if not found:
            raise OSError("native observation executable unavailable")
        named = os.path.abspath(found)
        target = os.path.realpath(named, strict=True)
        link, info = os.lstat(named), os.stat(named)
        if not stat.S_ISREG(info.st_mode):
            raise OSError("native observation executable is not a regular file")
        def identity(sample):
            return (sample.st_dev, sample.st_ino, sample.st_mode,
                    sample.st_size, sample.st_mtime_ns, sample.st_ctime_ns)
        return (named, target, identity(link), identity(info))

    def command(self, args):
        raw = self.resolve(list(args))
        suffix = list(args[1:])
        if (not isinstance(raw, (list, tuple)) or len(raw) <= len(suffix)
                or any(not isinstance(arg, str) or not arg or "\x00" in arg for arg in raw)
                or (suffix and list(raw[-len(suffix):]) != suffix)):
            raise ValueError("native observation argument binding changed")
        prefix = tuple(raw[:-len(suffix)] if suffix else raw)
        if len(prefix) == 1:
            files = (self._file(prefix[0]),) if self.physical else ()
            effective = (files[0][0],) if files else prefix
        elif (len(prefix) == 3 and prefix[0].lower() == "cmd"
                and prefix[1].lower() == "/c"):
            # Only the existing resolver's explicit Windows shim shape.
            # Reject cmd metacharacters in a shim path rather than treating
            # an executable path as command syntax.
            if self.physical:
                if os.name != "nt" or any(char in prefix[2] for char in '&|<>^%!\r\n"'):
                    raise ValueError("unsafe native observation shim")
                command = os.environ.get("ComSpec") or os.environ.get("COMSPEC")
                if not command or not os.path.isabs(command):
                    raise OSError("native command interpreter unavailable")
                files = (self._file(command), self._file(prefix[2]))
                effective = (files[0][0], "/d", "/c", files[1][0])
            else:
                files, effective = (), prefix
        else:
            raise ValueError("ambiguous native observation command resolution")
        if self.prefix is None:
            self.prefix, self.files = (prefix, effective), files
        elif self.prefix != (prefix, effective) or self.files != files:
            raise ValueError("native observation command source changed")
        return [*effective, *suffix]

    def check(self):
        if self.physical and (not self.files
                or tuple(self._file(record[0]) for record in self.files) != self.files):
            raise ValueError("native observation command source changed")


def _reader(stream):
    """Return a nonblocking, single-consumer pipe reader (None means wait)."""
    fd = stream.fileno()
    if os.name != "nt":
        os.set_blocking(fd, False)

        def read(size):
            try:
                return os.read(fd, size)
            except BlockingIOError:
                return None
        return read

    # Windows anonymous pipes are not select()-able. PeekNamedPipe reports
    # available bytes without a blocking ReadFile or a background drain thread.
    import ctypes
    import msvcrt
    from ctypes import wintypes
    peek = ctypes.WinDLL("kernel32", use_last_error=True).PeekNamedPipe
    peek.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
                     ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD),
                     ctypes.POINTER(wintypes.DWORD)]
    peek.restype = wintypes.BOOL
    handle = msvcrt.get_osfhandle(fd)

    def read(size):
        available = wintypes.DWORD()
        if not peek(handle, None, 0, None, ctypes.byref(available), None):
            code = ctypes.get_last_error()
            if code in (109, 233):  # broken pipe, pipe not connected
                return b""
            raise OSError("native observation pipe unavailable")
        if not available.value:
            return None
        return os.read(fd, min(size, available.value))
    return read


def run(command, *, timeout, max_bytes, capture_output=True, text=True,
        encoding="utf-8", errors="strict", stdin=subprocess.DEVNULL):
    """Collect at most max_bytes+1 bytes; require both EOF and root exit.

    An inherited pipe can outlive the direct process. A bounded timeout in
    that case is uncertainty, not a proof that any descendant exited.
    Stderr is intentionally discarded; observations never need its contents.
    """
    if (not isinstance(command, (list, tuple)) or not command
            or any(not isinstance(arg, str) or not arg or "\x00" in arg for arg in command)
            or type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0
            or type(max_bytes) is not int or not 1 <= max_bytes <= 8_000_000
            or capture_output is not True or text is not True
            or encoding != "utf-8" or errors != "strict" or stdin != subprocess.DEVNULL):
        raise ValueError("invalid native observation transport options")
    deadline = time.monotonic() + timeout
    proc = None
    data = bytearray()
    try:
        try:
            proc = quiet_process.Popen(command, stdin=subprocess.DEVNULL,
                                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                       bufsize=0, shell=False,
                                       observation_deadline=deadline)
        except TimeoutError as exc:
            raise subprocess.TimeoutExpired("native observation", timeout) from exc
        except RuntimeError as exc:
            raise OSError("native observation launch unavailable") from exc
        read = _reader(proc.stdout)
        eof = False
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise subprocess.TimeoutExpired("native observation", timeout)
            chunk = b"" if eof else read(min(CHUNK, max_bytes + 1 - len(data)))
            if chunk:
                data.extend(chunk)
                if len(data) > max_bytes:
                    raise OutputLimit("native observation output exceeds bound")
                continue
            if chunk == b"":
                eof = True
            code = proc.poll()
            if eof and code is not None:
                decoded = data.decode("utf-8", errors="strict")
                if time.monotonic() >= deadline:
                    raise subprocess.TimeoutExpired("native observation", timeout)
                return subprocess.CompletedProcess(command, code, decoded, "")
            time.sleep(min(POLL, left))
    finally:
        if proc is not None:
            # Only terminate our direct child on failure. Never follow or
            # claim ownership of external Orca processes or descendants.
            try:
                if proc.poll() is None:
                    proc.kill()
                    try:
                        proc.wait(timeout=CLEANUP)
                    except subprocess.TimeoutExpired:
                        pass
            finally:
                proc.stdout.close()


def runner(max_bytes):
    return functools.partial(run, max_bytes=max_bytes)
