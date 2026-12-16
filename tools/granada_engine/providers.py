"""Provider adapters, quota detection and free-model rotation.

Four adapters are provided (Codex, Antigravity, OpenCode and Ollama). Every
adapter reports a machine-readable outcome so the engine can tell an exhausted
free quota from an unavailable model, a RAM shortage and a genuine error, and
can rotate to the next free provider or model without human intervention.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from . import quiet_process
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from .config import resolve_command, resolve_path
from .util import clip, redact

OUTCOMES = (
    "ok",
    "quota_exhausted",
    "unavailable",
    "resource_exhausted",
    "timeout",
    "spawn_error",
    "error",
    "empty",
)

QUOTA_PATTERNS = (
    r"usage limit",
    r"quota\s*(?:exceeded|has been exceeded)",
    r"insufficient[_ ]quota",
    r"exceeded your current quota",
    r"rate[_ -]?limit(?:ed)?",
    r"too many requests",
    r"\b429\b",
    r"daily (?:request|token|usage) limit",
    r"out of credits",
    r"no credits left",
    r"payment required",
    r"\b402\b",
    r"resource[_ ]exhausted",
    r"try_again_later",
    r"limit (?:has been )?reached",
    r"you(?:'|’)ve reached your",
    r"free[ -]?tier .{0,40}limit",
    r"billing required",
)

RAM_PATTERNS = (
    r"out of memory",
    r"not enough (?:memory|ram|vram)",
    r"insufficient (?:memory|ram)",
    r"allocate(?:d)? (?:more than|memory)",
    r"\boom\b",
    r"no space left on device",
)

UNAVAILABLE_PATTERNS = (
    r"model .{0,60} not found",
    r"no such model",
    r"model_not_found",
    r"provider .{0,60} (?:does not exist|not found)",
    r"connection refused",
    r"econnrefused",
    r"could not connect",
    r"\b503\b",
    r"\b502\b",
    r"not authenticated",
    r"authentication required",
    r"login required",
    r"unauthorized",
    r"\b401\b",
    r"unavailable",
)


def _hits(patterns: tuple[str, ...], text: str) -> str | None:
    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            return match.group(0)
    return None


@dataclass
class RunResult:
    provider: str
    model: str
    returncode: int | None
    stdout: str = ""
    stderr: str = ""
    seconds: float = 0.0
    timed_out: bool = False
    spawn_error: str | None = None
    command: list[str] = field(default_factory=list)

    @property
    def combined(self) -> str:
        return f"{self.stdout}\n{self.stderr}".strip()

    def as_dict(self) -> dict:
        return {
            "provider": self.provider,
            "model": self.model,
            "returncode": self.returncode,
            "seconds": round(self.seconds, 3),
            "timed_out": self.timed_out,
            "spawn_error": self.spawn_error,
            "stdout": redact(clip(self.stdout, 4000)),
            "stderr": redact(clip(self.stderr, 4000)),
            "command": [redact(part, 500) for part in self.command],
        }


@dataclass
class Availability:
    provider: str
    model: str | None
    state: str  # ready | unavailable | disabled | unknown
    detail: str

    def as_dict(self) -> dict:
        return {
            "provider": self.provider,
            "model": self.model,
            "state": self.state,
            "detail": self.detail,
        }


def classify(result: RunResult) -> str:
    """Map a provider result to one engine outcome."""
    if result.spawn_error:
        return "spawn_error"
    if result.timed_out:
        return "timeout"
    text = result.combined
    quota = _hits(QUOTA_PATTERNS, text)
    if quota:
        return "quota_exhausted"
    ram = _hits(RAM_PATTERNS, text)
    if ram:
        return "resource_exhausted"
    unavailable = _hits(UNAVAILABLE_PATTERNS, text)
    if unavailable and (result.returncode not in (0, None) or not result.stdout.strip()):
        return "unavailable"
    # Missing or non-integer exit status cannot certify provider success.
    if type(result.returncode) is not int or result.returncode != 0:
        return "error"
    if not result.stdout.strip():
        return "empty"
    return "ok"


class ProviderAdapter:
    """Base adapter: executable resolution, command building and probing."""

    name = "base"

    def __init__(self, spec: dict, root: Path, config: dict):
        self.spec = spec
        self.root = Path(root)
        self.config = config
        self.command = list(spec["command"])
        self.models = list(spec["models"])
        self.timeout = int(spec.get("timeout_seconds", 900))
        self.cooldown = int(spec.get("cooldown_seconds", 900))

    # -- identity ---------------------------------------------------------
    @property
    def local(self) -> bool:
        return bool(self.spec.get("local"))

    @property
    def enabled(self) -> bool:
        return bool(self.spec.get("enabled"))

    def model_spec(self, model_id: str) -> dict:
        for model in self.models:
            if model["id"] == model_id:
                return model
        raise KeyError(f"{self.name} has no model {model_id!r}")

    def is_local(self, model_id: str) -> bool:
        model = self.model_spec(model_id)
        return bool(model.get("local", self.local))

    def ram_mb(self, model_id: str) -> int:
        return int(self.model_spec(model_id).get("ram_mb", 0))

    # -- command ----------------------------------------------------------
    def build_command(self, model_id: str, prompt: str) -> list[str]:  # pragma: no cover
        raise NotImplementedError

    def environment(self, worktree: Path, model_id: str) -> dict:
        return dict(os.environ)

    def pre_run(self, worktree: Path, model_id: str) -> str | None:
        """Hook executed in the worktree before the provider starts."""
        return None

    # -- execution --------------------------------------------------------
    def run(self, *, model_id: str, prompt: str, worktree: Path) -> RunResult:
        command = self.build_command(model_id, prompt)
        started = time.monotonic()
        try:
            completed = quiet_process.run(
                command,
                cwd=str(worktree),
                capture_output=True,
                timeout=self.timeout,
                env=self.environment(worktree, model_id),
                stdin=subprocess.DEVNULL,
            )
        except subprocess.TimeoutExpired as error:
            return RunResult(
                provider=self.name,
                model=model_id,
                returncode=None,
                stdout=_decode(error.stdout),
                stderr=_decode(error.stderr),
                seconds=time.monotonic() - started,
                timed_out=True,
                command=command,
            )
        except OSError as error:
            return RunResult(
                provider=self.name,
                model=model_id,
                returncode=None,
                seconds=time.monotonic() - started,
                spawn_error=str(error),
                command=command,
            )
        return RunResult(
            provider=self.name,
            model=model_id,
            returncode=completed.returncode,
            stdout=_decode(completed.stdout),
            stderr=_decode(completed.stderr),
            seconds=time.monotonic() - started,
            command=command,
        )

    # -- probing ----------------------------------------------------------
    def probe(self, model_id: str | None = None) -> Availability:
        if not self.enabled:
            return Availability(self.name, model_id, "disabled", "provider disabled in config")
        program = self.command[0]
        from shutil import which

        if which(program) is None and not os.path.isfile(program):
            return Availability(self.name, model_id, "unavailable", f"executable {program!r} not found")
        for flag in ("--version", "--help"):
            try:
                completed = quiet_process.run(
                    [*resolve_command(self.command), flag],
                    capture_output=True,
                    timeout=30,
                    stdin=subprocess.DEVNULL,
                )
            except (OSError, subprocess.TimeoutExpired) as error:
                return Availability(self.name, model_id, "unavailable", str(error))
            if completed.returncode == 0:
                detail = _decode(completed.stdout) or _decode(completed.stderr) or flag
                return Availability(self.name, model_id, "ready", clip(detail.strip(), 200))
        detail = clip((_decode(completed.stdout) + _decode(completed.stderr)).strip(), 200)
        return Availability(self.name, model_id, "unavailable", detail or "probe failed")


def _decode(data) -> str:
    if data is None:
        return ""
    if isinstance(data, bytes):
        return data.decode("utf-8", errors="replace")
    return str(data)


class CodexAdapter(ProviderAdapter):
    name = "codex"

    def build_command(self, model_id: str, prompt: str) -> list[str]:
        command = [*resolve_command(self.command), "exec", "--sandbox", "workspace-write"]
        if model_id and model_id != "default":
            command += ["-m", model_id]
        command.append(prompt)
        return command


class AntigravityAdapter(ProviderAdapter):
    name = "antigravity"

    def build_command(self, model_id: str, prompt: str) -> list[str]:
        command = [
            *resolve_command(self.command),
            "--sandbox",
            "--mode",
            "accept-edits",
            "--print-timeout",
            f"{self.timeout}s",
        ]
        if model_id and model_id != "default":
            command += ["--model", model_id]
        command += ["-p", prompt]
        return command

    def worker_command(
        self,
        *,
        task_id: str,
        worktree: Path,
        base_sha: str,
        brief: Path,
        context: list[str],
    ) -> list[str]:
        """PR #116 dispatch: validate the reservation, then invoke agy."""
        command = [
            os.environ.get("GRANADA_ENGINE_PYTHON") or "python",
            str(self.root / "tools" / "granada_worker.py"),
            task_id,
            str(worktree),
            base_sha,
            str(brief),
        ]
        for path in context:
            command += ["--context", path]
        return command

    def uses_worker(self) -> bool:
        return bool(self.spec.get("reuse_granada_worker", False))


class OpenCodeAdapter(ProviderAdapter):
    name = "opencode"

    def environment(self, worktree: Path, model_id: str) -> dict:
        env = dict(os.environ)
        state = resolve_path(self.root, self.config["state_dir"])
        env["XDG_DATA_HOME"] = str(state / "opencode-data")
        settings = {"model": model_id, "small_model": model_id,
                    "enabled_providers": [model_id.split("/")[0]]}
        if model_id.startswith("ollama/"):
            url = self.spec.get("base_url", "http://127.0.0.1:11434").rstrip("/")
            model = model_id.split("/", 1)[1]
            settings["provider"] = {"ollama": {
                "npm": "@ai-sdk/openai-compatible", "name": "Ollama",
                "options": {"baseURL": url + "/v1"}, "models": {model: {"name": model}},
            }}
        env["OPENCODE_CONFIG_CONTENT"] = json.dumps(settings)
        return env

    def build_command(self, model_id: str, prompt: str) -> list[str]:
        executable = resolve_command(self.command)
        shim = shutil.which(self.command[0])
        if os.name == "nt" and shim and shim.lower().endswith(".cmd"):
            native = Path(shim).parent / "node_modules/opencode-ai/bin/opencode.exe"
            if native.is_file():
                executable = [str(native), *self.command[1:]]
        command = [*executable, "run"]
        if model_id and model_id != "default":
            command += ["-m", model_id]
        command.append(prompt)
        return command

    def probe(self, model_id: str | None = None) -> Availability:
        base = super().probe(model_id)
        if base.state != "ready" or not (model_id or self.models[0]["id"]).startswith("ollama/"):
            return base
        url = self.spec.get("base_url", "http://127.0.0.1:11434")
        model = (model_id or self.models[0]["id"]).split("/", 1)[1]
        ready, detail = probe_ollama(url, model)
        return Availability(self.name, model_id, "ready" if ready else "unavailable", detail)


class LabOpenCodeAdapter(OpenCodeAdapter):
    name = "opencode-lab"

    def pre_run(self, worktree: Path, model_id: str) -> str | None:
        ready, detail = probe_ollama(self.spec["base_url"], model_id.split("/", 1)[1])
        return None if ready else detail


class OllamaAdapter(ProviderAdapter):
    name = "ollama"

    @property
    def base_url(self) -> str:
        return str(self.spec.get("base_url", "http://127.0.0.1:11434")).rstrip("/")

    def build_command(self, model_id: str, prompt: str) -> list[str]:
        return [*resolve_command(self.command), "run", model_id, prompt]

    def environment(self, worktree: Path, model_id: str) -> dict:
        return {**os.environ, "OLLAMA_HOST": self.base_url}

    def run(self, *, model_id: str, prompt: str, worktree: Path) -> RunResult:
        payload = json.dumps(
            {
                "model": model_id,
                "messages": [{"role": "user", "content": prompt}],
                "stream": False,
                "options": {"num_predict": 512},
            }
        ).encode("utf-8")
        request = urllib.request.Request(
            f"{self.base_url}/api/chat",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        started = time.monotonic()
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                body = response.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", errors="replace")
            return RunResult(
                provider=self.name,
                model=model_id,
                returncode=error.code,
                stdout="",
                stderr=f"HTTP {error.code} {detail}",
                seconds=time.monotonic() - started,
                command=[f"POST {self.base_url}/api/chat"],
            )
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            return RunResult(
                provider=self.name,
                model=model_id,
                returncode=None,
                stderr=str(error),
                seconds=time.monotonic() - started,
                spawn_error=str(error),
                command=[f"POST {self.base_url}/api/chat"],
            )
        try:
            document = json.loads(body)
            text = document.get("message", {}).get("content", "") or body
        except json.JSONDecodeError:
            text = body
        return RunResult(
            provider=self.name,
            model=model_id,
            returncode=0,
            stdout=text,
            seconds=time.monotonic() - started,
            command=[f"POST {self.base_url}/api/chat"],
        )

    def probe(self, model_id: str | None = None) -> Availability:
        if not self.enabled:
            return Availability(self.name, model_id, "disabled", "provider disabled in config")
        ready, detail = probe_ollama(self.base_url, model_id)
        return Availability(self.name, model_id, "ready" if ready else "unavailable", detail)


def probe_ollama(base_url: str, model_id: str | None = None) -> tuple[bool, str]:
    url = f"{base_url.rstrip('/')}/api/tags"
    try:
        # Ollama is reached directly over the private network, just like the
        # native worker. Do not inherit a system HTTP proxy.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(url, timeout=8) as response:
            document = json.load(response)
        names = {model["name"] for model in document["models"]}
    except (OSError, ValueError, TypeError, KeyError) as error:
        return False, f"Ollama unavailable at {url}: {error}"
    if model_id and model_id not in names and model_id + ":latest" not in names:
        return False, f"model not installed: {model_id}"
    return True, "installed models: " + (", ".join(sorted(names)) or "none")


class NativeOllamaAdapter(ProviderAdapter):
    """Opt-in, single-file source creation or editing with explicit verification."""
    name = "ollama-native"

    def probe(self, model_id=None):
        if not self.enabled:
            return Availability(self.name, model_id, "disabled", "provider disabled in config")
        ready, detail = probe_ollama(self.spec["base_url"], model_id)
        return Availability(self.name, model_id, "ready" if ready else "unavailable", detail)

    def pre_run(self, worktree, model_id):
        ready, detail = probe_ollama(self.spec["base_url"], model_id)
        return None if ready else detail

    def build_native_command(self, model_id, brief, target, *, edit=False,
                             expected=None, feedback="", context=(), extra_targets=()):
        import sys
        command = [
            sys.executable, str(self.root / "tools" / "granada_native_worker.py"),
            "--url", self.spec["base_url"], "--model", model_id,
            "--target", target, "--brief", brief,
        ]
        if edit:
            command.append("--edit")
        if expected:
            command += ["--expected", json.dumps(expected, sort_keys=True) if isinstance(expected, dict) else expected, "--feedback", feedback]
        for name in extra_targets:
            command += ["--extra-target", name]
        for name in context:
            command += ["--context", name]
        return command


ADAPTERS = {
    "ollama-native": NativeOllamaAdapter,
    "codex": CodexAdapter,
    "antigravity": AntigravityAdapter,
    "opencode": OpenCodeAdapter,
    "opencode-lab": LabOpenCodeAdapter,
    "ollama": OllamaAdapter,
}


def build_adapter(spec: dict, root: Path, config: dict) -> ProviderAdapter:
    adapter = ADAPTERS.get(spec["name"])
    if adapter is None:
        raise KeyError(f"no adapter registered for provider {spec['name']!r}")
    return adapter(spec, root, config)


def build_adapters(config: dict, root: Path) -> list[ProviderAdapter]:
    return [build_adapter(spec, root, config) for spec in config["providers"]]


# -- rotation ---------------------------------------------------------------
def is_cooled(record: dict | None, now) -> bool:
    if not record:
        return False
    until = record.get("until")
    if not until:
        return False
    from .util import parse_iso

    try:
        return parse_iso(until) > now
    except ValueError:
        return False


def put_cool(cooldowns: dict, scope: str, key: str, until: str, reason: str) -> None:
    bucket = cooldowns.setdefault(scope, {})
    bucket[key] = {"until": until, "reason": reason}


def candidate_models(
    adapter: ProviderAdapter, cooldowns: dict, now, *, skip_local=False, avoid_model=None,
):
    """Yield only configured, non-cooled free models; preserve preference order."""
    spec = getattr(adapter,"spec",None)
    if not adapter.enabled or not isinstance(spec,dict) or spec.get("cost_model") != "free":
        return
    models = cooldowns.get("models", {}).get(adapter.name, {})
    for model in sorted(adapter.models, key=lambda m: m["id"] == avoid_model):
        if model.get("cost_model") not in (None,"free") or is_cooled(models.get(model["id"]), now):
            continue
        if skip_local and adapter.is_local(model["id"]):
            continue
        yield model


def candidates(adapters, cooldowns, now, *, skip_local=False, avoid_model=None,
               excluded_providers=()):
    """Deterministic rotation without invoking a provider.

    Durable quota exclusions are independent of ephemeral cooldown expiry.
    """
    excluded={name.casefold() for name in excluded_providers}
    providers = cooldowns.get("providers", {})
    for adapter in adapters:
        if adapter.name.casefold() in excluded or is_cooled(providers.get(adapter.name), now):
            continue
        for model in candidate_models(adapter,cooldowns,now,skip_local=skip_local,avoid_model=avoid_model):
            yield adapter, model


def choose_model(
    adapter: ProviderAdapter,
    cooldowns: dict,
    now,
    *,
    skip_local: bool = False,
    avoid_model: str | None = None,
) -> dict | None:
    """First eligible configured free model of this provider."""
    return next(candidate_models(adapter,cooldowns,now,skip_local=skip_local,avoid_model=avoid_model),None)


def choose(
    adapters: list[ProviderAdapter],
    cooldowns: dict,
    now,
    *,
    skip_local: bool = False,
    avoid_model: str | None = None,
) -> tuple[ProviderAdapter, dict] | None:
    """Rotate through providers and their free models in configuration order."""
    return next(candidates(adapters,cooldowns,now,skip_local=skip_local,avoid_model=avoid_model),None)
