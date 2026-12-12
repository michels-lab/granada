"""Shared source-pinned read transport for targeted Orca receipts.

The absolute monotonic deadline covers resolution, invocation, decoding and
runtime correlation. No returned payload extends that budget. This is an
observation adapter, not an authorization, subprocess sandbox or dispatcher.
"""
from __future__ import annotations

import subprocess
import time
from . import strict_json, orca_observe


class Reader:
    def __init__(self, runner, resolve, runtime, duration, findings, observations):
        self.runner, self.resolve, self.runtime = runner, resolve, runtime
        self.deadline = time.monotonic() + duration
        self.findings, self.observations = findings, observations

    def expired(self):
        return time.monotonic() >= self.deadline

    def call(self, label, *args):
        def exhausted():
            self.findings.append(label + "_budget_exhausted")
            return None

        if self.expired():
            return exhausted()
        try:
            command = self.resolve(["orca", *args, "--environment", "local", "--json"])
            remaining = self.deadline - time.monotonic()
            if remaining <= 0:
                return exhausted()
            proc = self.runner(command, capture_output=True, text=True,
                               encoding="utf-8", errors="strict",
                               stdin=subprocess.DEVNULL, timeout=min(20, remaining))
            if self.expired():
                return exhausted()
            if proc.returncode != 0:
                self.findings.append(label + "_command_failed")
                return None
            if not isinstance(proc.stdout, str) or len(proc.stdout.encode("utf-8")) > orca_observe.MAX_BYTES:
                self.findings.append(label + "_output_invalid")
                return None
            payload = strict_json.loads(proc.stdout)
            runtime = orca_observe.receipt_runtime(payload)
            if self.expired():
                return exhausted()
            if runtime != self.runtime:
                self.findings.append(label + "_runtime_mismatch")
                return None
            self.observations.append(label)
            return payload
        except (OSError, ValueError, TypeError, RecursionError, subprocess.SubprocessError):
            if self.expired():
                return exhausted()
            self.findings.append(label + "_unavailable")
            return None
