"""Configuration loading, defaults and fail-closed validation.

The configuration is the only place where a provider, model, repository or
limit is declared. Validation rejects paid providers, more than two
simultaneous developers and more than one active local model, so an
oversized or billable configuration can never reach the run loop.
"""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_STATE_DIR = ".michelslab/granada-engine"
DEFAULT_WORKTREE_ROOT = "../jobs/granada-independent"
KNOWN_ADAPTERS = ("codex", "antigravity", "opencode", "opencode-lab", "ollama", "ollama-native")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


class ConfigError(ValueError):
    """Raised when a configuration cannot be trusted."""


def default_config() -> dict:
    """Return the checked-in baseline configuration."""
    return {
        "version": 1,
        "state_dir": DEFAULT_STATE_DIR,
        "recovery_vault": None,
        "recovery_profile_id": None,
        "managed_recovery": False,
        "external_recovery_sources": [],
        "worktree_root": DEFAULT_WORKTREE_ROOT,
        "engine": {
            "owner": "granada-engine",
            "max_developers": 2,
            "max_local_models": 1,
            "tick_seconds": 2.0,
            "max_dispatch_checks_per_tick": 16,
            "heartbeat_seconds": 60,
            "attempt_limit": 3,
            "session_timeout_seconds": 1800,
            "ram": {"reserved_mb": 512, "max_committed_mb": 8192},
        },
        "providers": [
            {
                "name": "codex",
                "enabled": False,
                "command": ["codex"],
                "cost_model": "free",
                "local": False,
                "cooldown_seconds": 900,
                "timeout_seconds": 900,
                "reuse_granada_worker": False,
                "models": [{"id": "default", "local": False, "ram_mb": 384}],
            },
            {
                "name": "antigravity",
                "enabled": False,
                "command": ["agy"],
                "cost_model": "free",
                "local": False,
                "cooldown_seconds": 900,
                "timeout_seconds": 900,
                "reuse_granada_worker": True,
                "models": [{"id": "default", "local": False, "ram_mb": 384}],
            },
            {
                "name": "opencode",
                "enabled": True,
                "command": ["opencode"],
                "cost_model": "free",
                "local": False,
                "cooldown_seconds": 900,
                "timeout_seconds": 900,
                "reuse_granada_worker": False,
                "models": [
                    {"id": "opencode/deepseek-v4.1-flash-free", "local": False, "ram_mb": 256},
                    {"id": "opencode/beam-free", "local": False, "ram_mb": 256},
                    {"id": "ollama/qwen3.5:4b", "local": True, "ram_mb": 4096},
                ],
            },
            {
                "name": "ollama",
                "enabled": False,
                "command": ["ollama"],
                "cost_model": "free",
                "local": True,
                "cooldown_seconds": 300,
                "timeout_seconds": 600,
                "base_url": "http://127.0.0.1:11434",
                "reuse_granada_worker": False,
                "models": [{"id": "qwen3.5:4b", "local": True, "ram_mb": 4096}],
            },
        ],
        "repositories": {},
        "github": {
            "repo": "michels-lab/granada",
            "issue": None,
            "publish": "off",
            "min_interval_seconds": 300,
        },
    }


def _deep_merge(base: dict, override: dict) -> dict:
    merged = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def validate(config: dict) -> list[str]:
    """Return every configuration error; an empty list means usable."""
    errors: list[str] = []
    if config.get("version") != 1:
        errors.append("version must be 1")
    if not str(config.get("state_dir") or "").strip():
        errors.append("state_dir must be a non-empty path")
    managed = config.get("managed_recovery", False)
    if type(managed) is not bool:
        errors.append("managed_recovery must be boolean")
    vault = config.get("recovery_vault")
    if managed is True and (vault is None or not isinstance(config.get("state_dir"), str)
                            or not Path(config["state_dir"]).is_absolute()):
        errors.append("managed recovery requires explicit absolute state and vault paths")
    if vault is not None and (not isinstance(vault, str) or not vault.strip() or not Path(vault).is_absolute()):
        errors.append("recovery_vault must be an explicit absolute private directory")
    profile = config.get("recovery_profile_id")
    if vault is not None and (not isinstance(profile, str) or not re.fullmatch(r"[0-9a-f]{32}", profile)):
        errors.append("recovery_profile_id must be a stable 32-digit lowercase hex identity")
    from .external_journals import config_errors
    errors.extend(config_errors(config))
    if not str(config.get("worktree_root") or "").strip():
        errors.append("worktree_root must be a non-empty path")

    engine = config.get("engine")
    if not isinstance(engine, dict):
        errors.append("engine must be an object")
        engine = {}

    max_dev = engine.get("max_developers")
    if not isinstance(max_dev, int) or isinstance(max_dev, bool) or max_dev < 1:
        errors.append("engine.max_developers must be an integer >= 1")
    elif max_dev > 2:
        errors.append(
            "engine.max_developers exceeds the Michel's Lab ceiling of two "
            "simultaneous developers"
        )
    if engine.get("max_local_models") != 1:
        errors.append("engine.max_local_models must be exactly 1 (single active local model)")
    tick = engine.get("tick_seconds")
    if not isinstance(tick, (int, float)) or tick <= 0:
        errors.append("engine.tick_seconds must be a positive number")
    checks=engine.get("max_dispatch_checks_per_tick",16)
    if type(checks) is not int or not 1<=checks<=128:
        errors.append("engine.max_dispatch_checks_per_tick must be an integer from 1 to 128")
    for key in ("heartbeat_seconds", "attempt_limit", "session_timeout_seconds"):
        value = engine.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            errors.append(f"engine.{key} must be a positive integer")
    ram = engine.get("ram")
    if not isinstance(ram, dict):
        errors.append("engine.ram must be an object")
        ram = {}
    for key in ("reserved_mb", "max_committed_mb"):
        value = ram.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            errors.append(f"engine.ram.{key} must be a non-negative integer")

    providers = config.get("providers")
    if not isinstance(providers, list) or not providers:
        errors.append("providers must be a non-empty array")
        providers = []
    seen: set[str] = set()
    for index, provider in enumerate(providers):
        where = f"providers[{index}]"
        if not isinstance(provider, dict):
            errors.append(f"{where} must be an object")
            continue
        name = provider.get("name")
        if not isinstance(name, str) or not name:
            errors.append(f"{where}.name must be a non-empty string")
            continue
        if name in seen:
            errors.append(f"duplicate provider name {name!r}")
        seen.add(name)
        if name not in KNOWN_ADAPTERS:
            errors.append(
                f"{where}.name {name!r} has no adapter; known adapters: "
                f"{', '.join(KNOWN_ADAPTERS)}"
            )
        if name in ("opencode-lab", "ollama-native") and not str(provider.get("base_url", "")).startswith(("https://", "http://")):
            errors.append(f"{where}.base_url must be the lab Ollama HTTP(S) URL")
        if provider.get("cost_model") != "free":
            errors.append(
                f"{where}.cost_model must be 'free'; paid services are forbidden"
            )
        if provider.get("paid") or provider.get("requires_payment"):
            errors.append(f"{where} declares a paid provider, which is forbidden")
        command = provider.get("command")
        if not isinstance(command, list) or not command or not all(
            isinstance(part, str) and part for part in command
        ):
            errors.append(f"{where}.command must be a non-empty string array")
        if not isinstance(provider.get("enabled"), bool):
            errors.append(f"{where}.enabled must be a boolean")
        elif managed is True and provider["enabled"]:
            errors.append(f"{where} must be disabled for managed offline profiles")
        for key in ("cooldown_seconds", "timeout_seconds"):
            value = provider.get(key)
            if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
                errors.append(f"{where}.{key} must be a positive integer")
        models = provider.get("models")
        if not isinstance(models, list) or not models:
            errors.append(f"{where}.models must be a non-empty array")
            continue
        model_ids: set[str] = set()
        for m_index, model in enumerate(models):
            m_where = f"{where}.models[{m_index}]"
            if not isinstance(model, dict):
                errors.append(f"{m_where} must be an object")
                continue
            model_id = model.get("id")
            if not isinstance(model_id, str) or not model_id:
                errors.append(f"{m_where}.id must be a non-empty string")
                continue
            if name == "opencode-lab" and not model_id.startswith("ollama/"):
                errors.append(f"{m_where}.id must use the ollama/ prefix")
            if model_id in model_ids:
                errors.append(f"{where} declares duplicate model {model_id!r}")
            model_ids.add(model_id)
            if not isinstance(model.get("local"), bool):
                errors.append(f"{m_where}.local must be a boolean")
            ram_mb = model.get("ram_mb")
            if not isinstance(ram_mb, int) or isinstance(ram_mb, bool) or ram_mb < 0:
                errors.append(f"{m_where}.ram_mb must be a non-negative integer")
            if model.get("cost_model") not in (None, "free"):
                errors.append(f"{m_where} must be free; paid models are forbidden")

    github = config.get("github")
    if not isinstance(github, dict):
        errors.append("github must be an object")
        github = {}
    repo = github.get("repo")
    if repo is not None and (not isinstance(repo, str) or not REPO_RE.fullmatch(repo)):
        errors.append("github.repo must look like owner/name")
    issue = github.get("issue")
    if issue is not None and (not isinstance(issue, int) or issue <= 0):
        errors.append("github.issue must be null or a positive issue number")
    publish = github.get("publish")
    if publish not in ("off", "lifecycle"):
        errors.append("github.publish must be 'off' or 'lifecycle'")
    elif managed is True and publish != "off":
        errors.append("managed offline profiles cannot publish")
    interval = github.get("min_interval_seconds")
    if not isinstance(interval, int) or isinstance(interval, bool) or interval < 0:
        errors.append("github.min_interval_seconds must be a non-negative integer")

    repositories = config.get("repositories")
    if not isinstance(repositories, dict):
        errors.append("repositories must be an object mapping owner/repo to a checkout")
    else:
        for slug, path in repositories.items():
            if not isinstance(slug, str) or not REPO_RE.fullmatch(slug):
                errors.append(f"repositories key {slug!r} must look like owner/repo")
            if not isinstance(path, str) or not path.strip():
                errors.append(f"repositories[{slug!r}] must be a non-empty path")
    return errors


def load(root: Path | None = None, path: Path | None = None) -> dict:
    """Load, merge and validate the configuration for ROOT."""
    base = Path(root) if root else ROOT
    config_path = path or (base / DEFAULT_STATE_DIR / "config.json")
    config = default_config()
    if config_path.exists() or config_path.is_symlink():
        from .store import load_json
        try:
            raw = load_json(config_path, None)
        except (OSError, ValueError, RecursionError) as error:
            raise ConfigError(f"cannot read {config_path}: {error}") from error
        if not isinstance(raw, dict):
            raise ConfigError(f"{config_path} must contain a JSON object")
        config = _deep_merge(config, raw)
    elif path is not None:
        raise ConfigError(f"configuration not found: {config_path}")

    lab_url = os.environ.get("GRANADA_OLLAMA_URL", "").rstrip("/")
    if lab_url and not config.get("managed_recovery"):
        from urllib.parse import urlsplit
        endpoint = urlsplit(lab_url)
        if (endpoint.scheme not in ("http", "https") or not endpoint.hostname
                or endpoint.username or endpoint.password or endpoint.query or endpoint.fragment):
            raise ConfigError("GRANADA_OLLAMA_URL must be an HTTP(S) server URL")
        model = os.environ.get("GRANADA_OLLAMA_MODEL", "qwen3.5:4b")
        config["providers"].insert(0, {
            "name": "opencode-lab", "enabled": True, "command": ["opencode"],
            "base_url": lab_url, "cost_model": "free", "local": False,
            "cooldown_seconds": 300, "timeout_seconds": 600,
            "models": [{"id": f"ollama/{model}", "local": False, "ram_mb": 256}],
        })
    errors = validate(config)
    if errors:
        raise ConfigError("invalid configuration:\n- " + "\n- ".join(errors))
    config["_root"] = str(base)
    config["_config_path"] = str(config_path)
    return config


def state_dir(root: Path, config: dict) -> Path:
    candidate = (Path(root) / config["state_dir"]).resolve()
    for directory in (candidate, *candidate.parents):
        for name in (".granada-recovery-review.json", ".granada-profile-initializing.json"):
            marker = directory / name
            if marker.exists() or marker.is_symlink():
                raise ConfigError("recovery export or incomplete profile is quarantined; never use as active state")
    binding = candidate / ".granada-profile.json"
    if not config.get("managed_recovery") and (binding.exists() or binding.is_symlink()):
        raise ConfigError("managed profile cannot be opened with legacy settings")
    return candidate


def resolve_path(root: Path, value: str) -> Path:
    candidate = Path(value)
    if not candidate.is_absolute():
        candidate = Path(root) / candidate
    return Path(os.path.normpath(str(candidate)))


def worktree_root(root: Path, config: dict) -> Path:
    return resolve_path(root, config["worktree_root"])


def resolve_command(command: list[str]) -> list[str]:
    """Resolve the configured executable to something CreateProcess can run.

    On Windows npm/PowerShell shims are not directly executable, so a .cmd or
    .bat shim is routed through cmd.exe instead of failing silently.
    """
    program = command[0]
    found = shutil.which(program)
    if found and os.name == "nt" and found.lower().endswith((".cmd", ".bat")):
        return ["cmd", "/c", found, *command[1:]]
    if found:
        return [found, *command[1:]]
    if os.path.isfile(program):
        return list(command)
    return list(command)
