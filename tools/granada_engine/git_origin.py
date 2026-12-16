"""Shared exact fetch/push origin inventory for read-only Git observations."""
from __future__ import annotations


def observe(git, accepted, *, allow_trailing_slash=False):
    fetch=git("remote","get-url","--all","origin").splitlines()
    push=git("remote","get-url","--push","--all","origin").splitlines()
    def allowed(value):
        return (value.rstrip("/") if allow_trailing_slash else value) in accepted
    if len(fetch)!=1 or len(push)!=1 or not allowed(fetch[0]) or not allowed(push[0]):
        raise ValueError("repository_origin_mismatch")
    # Preserve exact observed spelling so even a still-allowed change
    # during an observation is distinguishable.
    return fetch[0],push[0]
