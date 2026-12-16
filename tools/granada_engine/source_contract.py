"""Immutable, explicitly reviewed source change scopes. No executable commands."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass

PATH = re.compile(r"(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+\.(?:js|py|json)")
SHA = re.compile(r"[0-9a-f]{40}")
TASK = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,119}")
MAX_FILES = 6
# Refuse paths that can change credentials, installation, distribution or
# dependency resolution. Product-specific human review is still required.
PROTECTED = {"package.json", "package-lock.json", "npm-shrinkwrap.json",
             "manifest.json", "app.json", "config.json", "credentials.json",
             "secrets.json", "setup.py", "conftest.py", "sitecustomize.py",
             "usercustomize.py", "__init__.py", "__main__.py"}
PROTECTED_DIRS = {"node_modules", "vendor", "dist", "build", "release", "releases",
                  "secrets", "credentials", "deploy", "deployment"}


@dataclass(frozen=True)
class Change:
    path: str
    action: str
    syntax: str
    previous_blob: str | None = None

    def __post_init__(self):
        if not isinstance(self.path, str) or not PATH.fullmatch(self.path):
            raise ValueError("invalid bounded source path")
        parts = self.path.casefold().split("/")
        if (parts[-1] in PROTECTED or any(p in PROTECTED_DIRS for p in parts[:-1])
                or any(p.split(".")[0] in {"con", "prn", "aux", "nul"}
                       or re.fullmatch(r"(com|lpt)[1-9]", p.split(".")[0]) for p in parts)):
            raise ValueError("protected source path")
        suffix = self.path.rsplit(".", 1)[-1]
        if self.syntax not in {"js": ("commonjs", "module"),
                               "py": ("python",), "json": ("json",)}[suffix]:
            raise ValueError("invalid source syntax")
        if self.action == "add":
            if self.previous_blob is not None:
                raise ValueError("new source must not have previous blob")
        elif self.action == "modify":
            if not isinstance(self.previous_blob, str) or not SHA.fullmatch(self.previous_blob):
                raise ValueError("edit must pin previous blob")
        else:
            raise ValueError("only addition or modification allowed")


@dataclass(frozen=True)
class PackageContract:
    task_id: str
    repository: str
    base_sha: str
    changes: tuple[Change, ...]
    brief: str

    def __post_init__(self):
        from .master_bridge import SUPPORTED
        if (not isinstance(self.task_id, str) or not TASK.fullmatch(self.task_id)
                or self.repository not in SUPPORTED or not isinstance(self.base_sha, str)
                or not SHA.fullmatch(self.base_sha)):
            raise ValueError("invalid package identity")
        if not isinstance(self.brief, str) or not self.brief.strip() or len(self.brief) > 4000:
            raise ValueError("invalid bounded task brief")
        if (not isinstance(self.changes, tuple) or not 1 <= len(self.changes) <= MAX_FILES
                or any(not isinstance(c, Change) for c in self.changes)):
            raise ValueError("invalid package scope")
        paths = [c.path.casefold() for c in self.changes]
        if len(set(paths)) != len(paths):
            raise ValueError("duplicate or case-colliding target")
        # Different files must not introduce two case spellings of a shared
        # directory (or a file/directory prefix conflict).
        for i, left in enumerate(self.changes):
            for right in self.changes[i+1:]:
                a, b = left.path.split("/"), right.path.split("/")
                for x, y in zip(a, b):
                    if x.casefold() != y.casefold():
                        break
                    if x != y:
                        raise ValueError("case-colliding target directory")
                else:
                    raise ValueError("file/directory target collision")
        # Deterministic canonical order independent of input ordering.
        object.__setattr__(self, "changes", tuple(sorted(self.changes, key=lambda c: c.path)))

    @property
    def digest(self):
        from dataclasses import asdict
        raw = json.dumps(asdict(self), sort_keys=True, separators=(",", ":"),
                         ensure_ascii=False, allow_nan=False).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    def claim_metadata(self):
        return {"schema": 2, "sha256": self.digest, "base_sha": self.base_sha}

    def source_proof(self):
        return {"base_sha": self.base_sha, "contract_sha256": self.digest,
                "file_count": len(self.changes)}

    @property
    def target(self):
        # Legacy UI field, not authority for package review.
        return self.changes[0].path


def decode(doc):
    if not isinstance(doc, dict) or set(doc) != {
            "schema", "task_id", "repository", "base_sha", "changes", "brief"}:
        raise ValueError("invalid package contract schema")
    if type(doc["schema"]) is not int or doc["schema"] != 2:
        raise ValueError("invalid package contract version")
    changes = doc["changes"]
    if not isinstance(changes, list) or not 1 <= len(changes) <= MAX_FILES:
        raise ValueError("invalid package change list")
    if any(not isinstance(c, dict) or set(c) != {
            "path", "action", "syntax", "previous_blob"} for c in changes):
        raise ValueError("invalid change fields")
    return PackageContract(doc["task_id"], doc["repository"], doc["base_sha"],
                           tuple(Change(**c) for c in changes), doc["brief"])


def valid_claim_metadata(value):
    return (isinstance(value, dict) and set(value) == {"schema", "sha256", "base_sha"}
            and type(value["schema"]) is int and value["schema"] == 2
            and isinstance(value["sha256"], str) and re.fullmatch(r"[0-9a-f]{64}", value["sha256"]) is not None
            and isinstance(value["base_sha"], str) and SHA.fullmatch(value["base_sha"]) is not None)
