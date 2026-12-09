"""Unambiguous JSON for observations and authority evidence.

Never interpret duplicate keys or nonstandard NaN/Infinity as authoritative.
The caller owns input-size, schema, privacy and time bounds.
"""
import json
import math


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _reject_constant(value):
    raise ValueError("non-finite JSON value")


def _finite_float(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("non-finite JSON exponent")
    return number


def loads(raw):
    return json.loads(raw, object_pairs_hook=_unique,
                      parse_constant=_reject_constant, parse_float=_finite_float)
