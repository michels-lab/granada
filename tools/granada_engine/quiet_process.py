"""Launch internal commands without creating a Windows console."""
import os
import subprocess


def options(kwargs):
    result = dict(kwargs)
    if os.name == "nt":
        flags = result.get("creationflags", 0)
        flags &= ~subprocess.CREATE_NEW_CONSOLE
        if not flags & subprocess.DETACHED_PROCESS:
            flags |= subprocess.CREATE_NO_WINDOW
        result["creationflags"] = flags
    return result


def run(*args, **kwargs):
    return subprocess.run(*args, **options(kwargs))


def check_output(*args, **kwargs):
    return subprocess.check_output(*args, **options(kwargs))


def Popen(*args, **kwargs):
    return subprocess.Popen(*args, **options(kwargs))
