"""Shared source-pinned read transport for targeted Orca receipts.

The absolute monotonic deadline covers resolution, invocation, decoding and
runtime correlation. No returned payload extends that budget. This is an
observation adapter, not an authorization, subprocess sandbox or dispatcher.
"""
from __future__ import annotations

import subprocess
import time
from . import strict_json, orca_observe, observation_transport


def valid_window(started_at, observed_at, duration, *, opening=None, closing=None):
    start = orca_observe.observation_stamp(started_at)
    end = orca_observe.observation_stamp(observed_at)
    return (start is not None and end is not None
            and 0 <= (end-start).total_seconds() <= duration
            and (opening is None or opening <= start)
            and (closing is None or end <= closing))


class Reader:
    def __init__(self, runner, resolve, runtime, duration, findings, observations, *, wall_clock):
        self.source = observation_transport.CommandSource(resolve, physical=runner is None)
        self.runner = runner or observation_transport.runner(orca_observe.MAX_BYTES)
        self.runtime = runtime
        self.deadline = time.monotonic() + duration
        self.duration, self.wall_clock = duration, wall_clock
        self.started_at = wall_clock()
        self.findings, self.observations = findings, observations
        self.transport_failures=[]

    def expired(self):
        return time.monotonic() >= self.deadline

    def finish(self):
        observed_at = self.wall_clock()
        if not valid_window(self.started_at, observed_at, self.duration):
            self.findings.append("observation_wall_window_invalid")
        if self.expired():
            self.findings.append("observation_window_exceeded")
        return observed_at

    def call(self, label, *args):
        def exhausted():
            self.findings.append(label + "_budget_exhausted")
            return None

        if self.expired():
            return exhausted()
        try:
            command = self.source.command(["orca", *args, "--environment", "local", "--json"])
            remaining = self.deadline - time.monotonic()
            if remaining <= 0:
                return exhausted()
            try:
                proc = self.runner(command,capture_output=True,text=True,
                                   encoding="utf-8",errors="strict",
                                   stdin=subprocess.DEVNULL,timeout=min(20,remaining))
            except (OSError,subprocess.TimeoutExpired):
                # A transport failure is not a contradictory native payload.
                # Only exceptions from the runner itself qualify, never
                # command resolution, source custody or JSON decoding.
                self.source.check()
                if not self.expired():
                    self.transport_failures.append(label)
                raise
            self.source.check()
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
        except observation_transport.OutputLimit:
            self.findings.append(label + "_output_invalid")
            return None
        except (OSError, ValueError, TypeError, RecursionError, subprocess.SubprocessError):
            if self.expired():
                return exhausted()
            self.findings.append(label + "_unavailable")
            return None
