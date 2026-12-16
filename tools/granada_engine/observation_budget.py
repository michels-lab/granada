"""Inherited monotonic budget for read-only observation chains.

A subprocess or lock may outlive its caller's deadline; a late result is
never accepted and a new subprocess may not start after exhaustion.
"""
import math
import time


def deadline(seconds, parent=None):
    if type(seconds) not in (int,float) or not math.isfinite(seconds) or seconds<=0:
        raise ValueError("invalid observation duration")
    own=time.monotonic()+seconds
    if parent is None:
        return own
    if type(parent) not in (int,float) or not math.isfinite(parent):
        raise ValueError("invalid parent observation deadline")
    return min(own,parent)


def remaining(end, ceiling=None):
    value=end-time.monotonic()
    if value<=0:
        raise TimeoutError("observation budget exhausted")
    return value if ceiling is None else min(value,ceiling)
