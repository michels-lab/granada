"""Bounded stdout transport for source-pinned local observation commands.

No shell, agent launch, raw stderr capture or process-tree exit inference.
The caller still validates the receipt and its enclosing observation budget.
"""
from __future__ import annotations

import functools
import math
import os
import subprocess
import time

from . import quiet_process

CHUNK = 65536
POLL = 0.01
CLEANUP = 0.25


class OutputLimit(ValueError):
    pass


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
                                       bufsize=0, shell=False)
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
