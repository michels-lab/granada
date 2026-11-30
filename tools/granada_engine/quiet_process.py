"""Quiet subprocess helpers; bounded and audited during incident recovery."""
import json
import os
from pathlib import Path
import subprocess
import threading
import time

_lock = threading.Lock()
_count = 0
_last = 0.0


def options(kwargs):
    result = dict(kwargs)
    if os.name == "nt":
        flags = result.get("creationflags", 0)
        flags &= ~subprocess.CREATE_NEW_CONSOLE
        if not flags & subprocess.DETACHED_PROCESS:
            flags |= subprocess.CREATE_NO_WINDOW
        result["creationflags"] = flags
    return result


def _admit(args, kwargs):
    global _count, _last
    log = os.environ.get("GRANADA_RECOVERY_PROCESS_LOG")
    if not log:
        return
    command = args[0] if args else kwargs.get("args", ())
    if kwargs.get("shell") or not isinstance(command, (list, tuple)) or not command:
        raise RuntimeError("recovery refuses shell or ambiguous command")
    with _lock:
        if _count >= 100:
            raise RuntimeError("recovery subprocess budget exhausted")
        time.sleep(max(0.0, 0.25 - (time.monotonic() - _last)))
        _count += 1
        _last = time.monotonic()
        with Path(log).open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"at": time.time(), "parent_pid": os.getpid(),
                                     "executable": Path(str(command[0])).name,
                                     "sequence": _count}) + "\n")


def _options(kwargs, *, synchronous=False):
    result = options(kwargs)
    if os.environ.get("GRANADA_RECOVERY_PROCESS_LOG") and synchronous:
        result["timeout"] = min(result.get("timeout") or 30, 60)
    return result


def run(*args, **kwargs):
    _admit(args, kwargs)
    return subprocess.run(*args, **_options(kwargs, synchronous=True))


def check_output(*args, **kwargs):
    _admit(args, kwargs)
    return subprocess.check_output(*args, **_options(kwargs, synchronous=True))


def Popen(*args, **kwargs):
    _admit(args, kwargs)
    return subprocess.Popen(*args, **options(kwargs))
