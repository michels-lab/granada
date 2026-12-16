"""Disabled Windows Task Scheduler XML for explicit offline review.

No Task Scheduler API, schtasks, PowerShell, registration, activation, subprocess
or credentials. The definition is a candidate for a future independently
authorized installation, not proof that scheduling works on the owner host.
"""
from datetime import datetime, timezone
import os
from pathlib import Path, PureWindowsPath
import re
import subprocess
import xml.etree.ElementTree as ET

from . import checkpoint_schedule as schedule, state_recovery as r, recovery_profile as profile

NAMESPACE = "http://schemas.microsoft.com/windows/2004/02/mit/task"
SID = re.compile(r"S-1-5-21-(?:[0-9]{1,10}-){3}[0-9]{1,10}")
MAX_XML = 32768


def _fail(message):
    raise r.RecoveryError(message)


def _windows_path(value):
    raw = str(value)
    path = PureWindowsPath(raw)
    if (len(raw) > 240 or not re.fullmatch(r"[A-Za-z]:", path.drive)
            or path.root != "\\" or len(path.parts) < 2
            or any(ch in raw for ch in ('"', "%", "<", ">", "|", "*", "?", "\r", "\n", "\x00"))
            or any(ord(ch) < 32 for ch in raw)):
        _fail("explicit bounded local Windows path required")
    for part in path.parts[1:]:
        if (part in (".", "..") or part[-1] in (" ", ".") or ":" in part
                or re.fullmatch(r"(?i:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])", part.split(".")[0])):
            _fail("unsafe Windows path component")
    return str(path)


def _sid(value):
    if not isinstance(value, str) or not SID.fullmatch(value):
        _fail("explicit non-system Windows user SID required")
    numbers = [int(x) for x in value.split("-")[4:]]
    if any(n > 2**32-1 for n in numbers) or numbers[-1] < 1000:
        _fail("built-in or invalid SID refused")
    return value


def render(root, config_path, pythonw, user_sid, schedule_id, interval_minutes, created_at):
    """Pure generation, testable on Linux; paths are Windows literals."""
    root, config_path, pythonw = map(_windows_path, (root, config_path, pythonw))
    script = _windows_path(PureWindowsPath(root) / "tools" / "granada.py")
    if PureWindowsPath(pythonw).name.casefold() != "pythonw.exe":
        _fail("absolute pythonw.exe required to avoid console windows")
    _sid(user_sid)
    if not schedule._identity(schedule_id):
        _fail("invalid checkpoint schedule identity")
    if type(interval_minutes) is not int or not schedule.MIN_INTERVAL <= interval_minutes <= schedule.MAX_INTERVAL:
        _fail("invalid checkpoint schedule interval")
    start = schedule._clock(created_at) + interval_minutes * 60
    schedule._clock(start)
    argv = ["-I", "-B", script, "--root", root, "--config", config_path,
            "state-recovery", "schedule-tick", "--schedule-id", schedule_id]
    task = ET.Element("Task", {"version": "1.2", "xmlns": NAMESPACE})
    def add(parent, name, value=None, attrs=None):
        node = ET.SubElement(parent, name, attrs or {})
        if value is not None:
            node.text = str(value)
        return node
    info = add(task, "RegistrationInfo")
    add(info, "Description", "Granada Engine offline backup candidate - DISABLED; independent review only")
    triggers = add(task, "Triggers")
    trigger = add(triggers, "TimeTrigger")
    repetition = add(trigger, "Repetition")
    add(repetition, "Interval", f"PT{interval_minutes}M")
    add(trigger, "StartBoundary", datetime.fromtimestamp(start, timezone.utc).isoformat())
    add(trigger, "Enabled", "false")
    principals = add(task, "Principals")
    principal = add(principals, "Principal", attrs={"id": "Owner"})
    add(principal, "UserId", user_sid)
    add(principal, "LogonType", "InteractiveToken")
    add(principal, "RunLevel", "LeastPrivilege")
    settings = add(task, "Settings")
    for name, value in (("MultipleInstancesPolicy", "IgnoreNew"), ("StartWhenAvailable", "false"),
                        ("AllowStartOnDemand", "false"), ("Enabled", "false"),
                        ("DisallowStartIfOnBatteries", "true"), ("StopIfGoingOnBatteries", "true"),
                        ("WakeToRun", "false"), ("ExecutionTimeLimit", "PT10M"),
                        ("Hidden", "false")):
        add(settings, name, value)
    actions = add(task, "Actions", attrs={"Context": "Owner"})
    exec_node = add(actions, "Exec")
    add(exec_node, "Command", pythonw)
    add(exec_node, "Arguments", subprocess.list2cmdline(argv))
    add(exec_node, "WorkingDirectory", root)
    ET.indent(task)
    # UTF-16 BOM and declaration are accepted by Task Scheduler XML import.
    data = ET.tostring(task, encoding="utf-16", xml_declaration=True)
    if len(data) > MAX_XML:
        _fail("Windows task definition exceeds bound")
    return data


def _local_path(path, *, directory=False):
    _windows_path(path)
    if any(candidate.is_symlink() or getattr(candidate, "is_junction", lambda: False)()
           for candidate in (path, *path.parents)):
        _fail("unsafe local task definition path")
    if not (path.is_dir() if directory else path.is_file()):
        _fail("existing local task definition dependency required")


def plan(root, config, schedule_id, pythonw, user_sid, destination, *, verify=False):
    """Create or compare one disabled private XML; no overwrite or installation."""
    if os.name != "nt":
        _fail("Windows task definition export requires Windows")
    directory = schedule._bound(root, config)
    config_path = Path(config["_config_path"])
    _local_path(Path(root), directory=True)
    _local_path(Path(root) / "tools" / "granada.py")
    _local_path(config_path)
    _local_path(pythonw)
    _windows_path(destination)
    if destination.suffix.casefold() != ".xml":
        _fail("private XML destination required")
    _local_path(destination.parent, directory=True)
    dest = r._external(root, config, destination)
    if r._overlaps(dest, directory):
        _fail("task definition destination overlaps vault")
    doc = schedule._select(directory, config, schedule_id)
    if doc["pending"] is not None:
        _fail("pending schedule requires review before task definition")
    schedule._archive(directory, config, schedule_doc=doc)
    data = render(root, config_path, pythonw, user_sid, schedule_id,
                  doc["interval_minutes"], doc["created_at"])
    # Recheck binding and schedule before any output. No task state is mutated.
    if schedule._bound(root, config) != directory or schedule._select(directory, config, schedule_id) != doc:
        _fail("schedule changed before task definition review")
    if verify:
        if r._raw(dest, MAX_XML) != data:
            _fail("task definition differs from expected disabled candidate")
    else:
        if dest.exists() or dest.is_symlink():
            _fail("task definition destination already exists")
        with dest.open("xb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if r._raw(dest, MAX_XML) != data:
            _fail("task definition publication not verified")
    return {"status": "schedule_windows_definition_verified" if verify else "schedule_windows_definition_created",
            "xml_sha256": r._hash(data), "bytes": len(data), "enabled": False,
            "scheduler_installed": False, "activation_allowed": False, "dispatch_allowed": False,
            "physical_acl_verified": False, "os_registration_verified": False}
