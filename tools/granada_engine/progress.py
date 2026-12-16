"""Progress ledger and GitHub publication.

Every engine event is appended to a local JSONL ledger first. When GitHub
publication is enabled, lifecycle events are posted as a comment on a single
tracking issue through the authenticated ``gh`` CLI. Publication is optional
and best-effort: a failed or disabled publish is reported as such and never
invented. Credential-shaped material is redacted before anything is written.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from . import quiet_process
import tempfile
from pathlib import Path

from .config import state_dir
from .store import MAX_STATE_BYTES, append_jsonl, load_json, read_existing_bytes, try_file_lock
from .util import iso, redact

PUBLISH_EVENTS = {
    "engine.started",
    "engine.paused",
    "engine.resumed",
    "engine.stopped",
    "engine.recovered",
    "provider.cooldown",
    "session.finished",
    "session.failed",
    "queue.drained",
}


def ledger_path(root: Path, config: dict) -> Path:
    return state_dir(root, config) / "progress.jsonl"


def record(root: Path, config: dict, event: str, **fields) -> dict:
    payload = {
        "at": iso(),
        "event": event,
        "engine_version": _version(),
    }
    payload.update({key: _redact_value(value) for key, value in fields.items()})
    target = ledger_path(root, config)
    from . import state_recovery

    target.parent.mkdir(parents=True, exist_ok=True)
    # Every writer shares the checkpoint lock, including legacy/no-vault
    # configurations. Validate both the retained preimage and the new row
    # using the same contract as recovery, before any append.
    with try_file_lock(target.with_suffix(".lock")):
        if config.get("recovery_vault"):
            state_recovery.require_primary(root, config)
        before = _journal_bytes(target)
        if before is not None:
            state_recovery.validate_progress(before)
        encoded = (json.dumps(payload, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
        if len(encoded) + len(before or b"") > MAX_STATE_BYTES:
            raise ValueError("progress journal exceeds bound; preserve original")
        state_recovery.validate_progress(encoded)
        append_jsonl(target, payload, expected_raw=before)
    return payload


def _journal_bytes(path):
    try:
        return read_existing_bytes(path, MAX_STATE_BYTES)
    except FileNotFoundError:
        return None


def history(root: Path, config: dict, limit: int = 50) -> list[dict]:
    from . import state_recovery

    path = ledger_path(root, config)
    if config.get("recovery_vault"):
        state_recovery.require_primary(root, config)
    raw = _journal_bytes(path)
    if raw is None:
        return []
    rows = state_recovery.validate_progress(raw)
    return rows[-limit:] if limit else []


def summary(root: Path, config: dict, limit: int = 25) -> str:
    entries = history(root, config, limit)
    if not entries:
        return "Granada Engine: no progress events recorded yet."
    lines = ["Granada Engine progress (local ledger):"]
    for entry in entries:
        detail = " ".join(
            f"{key}={value}" for key, value in entry.items()
            if key not in ("at", "event", "engine_version")
        )
        lines.append(f"- {entry.get('at')} {entry.get('event')} {detail}".rstrip())
    return "\n".join(lines)


class Publisher:
    """Posts progress to a single GitHub tracking issue via the gh CLI."""

    def __init__(self, root: Path, config: dict, *, gh: str | None = None):
        self.root = Path(root)
        self.config = config
        self.spec = config.get("github", {})
        self.gh = gh or shutil.which("gh") or "gh"
        self.state_path = state_dir(root, config) / "publish-state.json"

    def _gh_found(self) -> bool:
        program = self.gh
        if os.sep in program or (os.altsep and os.altsep in program) or program.endswith(".exe"):
            return Path(program).exists()
        return shutil.which(program) is not None

    @property
    def enabled(self) -> bool:
        return (
            self.spec.get("publish") == "lifecycle"
            and bool(self.spec.get("repo"))
            and bool(self.spec.get("issue"))
            and self._gh_found()
        )

    def why_disabled(self) -> str:
        if self.spec.get("publish") != "lifecycle":
            return "github.publish is 'off'"
        if not self.spec.get("issue"):
            return "no tracking issue configured (github.issue)"
        if not self._gh_found():
            return "gh CLI not found on PATH"
        return "not configured"

    def should_publish(self, event: str, now_iso: str | None = None) -> bool:
        if event not in PUBLISH_EVENTS or not self.enabled:
            return False
        last = load_json(self.state_path, {})
        moment = _parse(now_iso or iso())
        previous = last.get("published_at")
        interval = int(self.spec.get("min_interval_seconds", 300))
        if previous:
            try:
                if (moment - _parse(previous)).total_seconds() < interval:
                    return False
            except ValueError:
                pass
        return True

    def publish(self, body: str) -> tuple[bool, str]:
        if not self.enabled:
            return False, self.why_disabled()
        repo = self.spec["repo"]
        issue = int(self.spec["issue"])
        text = redact(body, 60000)
        handle = tempfile.NamedTemporaryFile(
            "w", suffix=".md", encoding="utf-8", delete=False, dir=str(self.root)
        )
        try:
            handle.write(text)
            handle.close()
            completed = quiet_process.run(
                [self.gh, "issue", "comment", str(issue), "--repo", repo, "--body-file", handle.name],
                capture_output=True,
                text=True,
                cwd=str(self.root),
                timeout=60,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            return False, f"gh invocation failed: {error}"
        finally:
            Path(handle.name).unlink(missing_ok=True)
        if completed.returncode != 0:
            return False, redact(clip_text((completed.stderr or completed.stdout or "gh failed")))
        save_state = load_json(self.state_path, {})
        save_state["published_at"] = iso()
        save_state["issue"] = issue
        save_state["repo"] = repo
        from .store import save_json

        save_json(self.state_path, save_state)
        return True, redact(clip_text(completed.stdout or "comment published"))


def publish_event(publisher: Publisher, root: Path, config: dict, payload: dict) -> tuple[bool, str]:
    """Publish a ledger payload when the event and throttle allow it."""
    if not publisher.should_publish(payload.get("event", "")):
        return False, "not published (disabled, throttled or non-lifecycle event)"
    body = (
        f"### Granada Engine · `{payload.get('event')}`\n\n"
        f"- at: `{payload.get('at')}`\n"
        f"- engine: `{payload.get('engine_version')}`\n"
    )
    for key, value in payload.items():
        if key in ("at", "event", "engine_version"):
            continue
        body += f"- {key}: `{value}`\n"
    body += "\n_Autonomous local coordinator; no paid services; evidence status is not QA._"
    return publisher.publish(body)


def _version() -> str:
    from . import __version__

    return __version__


def _redact_value(value):
    if isinstance(value, str):
        return redact(value, 2000)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    if isinstance(value, (list, tuple)):
        return [_redact_value(item) for item in value]
    if isinstance(value, dict):
        return {key: _redact_value(item) for key, item in value.items()}
    return str(value)


def clip_text(text: str, limit: int = 4000) -> str:
    return text if len(text) <= limit else text[:limit] + "\n...[truncated]"


def _parse(value: str):
    from .util import parse_iso

    return parse_iso(value)


