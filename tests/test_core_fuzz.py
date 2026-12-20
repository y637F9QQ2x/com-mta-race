"""Seeded fuzzing of the analysis input path.

The normaliser is the plugin's parser: it reads an untrusted ``bn_analysis``
payload.  Each test runs at least 2000 iterations from a fixed seed.  Malformed
input may only raise :class:`ParseError`; any other exception, or a hang, is a
bug.  Accepted results must satisfy the stated invariants.
"""

from __future__ import annotations

import json
import random
import string

from com_mta_race.core.errors import ParseError
from com_mta_race.core.model import MAX_MEMBERS_PER_METHOD, MAX_METHODS
from com_mta_race.core.normalize import normalize_coclass
from com_mta_race.core.pairs import SEVERITY_HIGH, SEVERITY_LOW, SEVERITY_MEDIUM
from com_mta_race.core.report import analyze

ITERATIONS = 2000
SEED = 0xC0FFEE
_SEVERITIES = {SEVERITY_HIGH, SEVERITY_MEDIUM, SEVERITY_LOW}
_SEVERITY_RANK = {SEVERITY_HIGH: 0, SEVERITY_MEDIUM: 1, SEVERITY_LOW: 2}


def _scalar(r: random.Random):
    return r.choice([
        0, 1, -1, 8, 16, True, False, None, 1 << 70, -(1 << 40), 2.5,
        "", "x", "load", "store", "read", "Set", "WRITE",
        "EnterCriticalSection", "\x00bad", "a" * 3000, b"bytes",
    ])


def _value(r: random.Random, depth: int):
    if depth > 3 or r.random() < 0.5:
        return _scalar(r)
    if r.random() < 0.5:
        return [_value(r, depth + 1) for _ in range(r.randrange(0, 4))]
    return {str(_scalar(r)): _value(r, depth + 1) for _ in range(r.randrange(0, 4))}


def _member(r: random.Random):
    if r.random() < 0.15:
        return _value(r, 2)
    keys = ("offset", "op", "dominated_by_lock", "lock", "atomic", "seq")
    entry = {}
    for key in keys:
        if r.random() < 0.8:
            entry[key] = _scalar(r)
    return entry


def _method(r: random.Random):
    if r.random() < 0.15:
        return _value(r, 2)
    method = {}
    if r.random() < 0.85:
        method["name"] = _scalar(r)
    if r.random() < 0.85:
        method["members"] = [_member(r) for _ in range(r.randrange(0, 6))]
    else:
        method["members"] = _scalar(r)
    return method


def _payload(r: random.Random):
    choice = r.random()
    if choice < 0.1:
        return _scalar(r)
    if choice < 0.15:
        return [_method(r) for _ in range(r.randrange(0, 3))]
    payload = {}
    if r.random() < 0.8:
        payload["coclass"] = _scalar(r)
    if r.random() < 0.8:
        payload["threading_model"] = r.choice(
            ["Both", "Free", "Neutral", "Apartment", "Main", "", "junk", 5, None]
        )
    if r.random() < 0.9:
        payload["methods"] = [_method(r) for _ in range(r.randrange(0, 6))]
    else:
        payload["methods"] = _scalar(r)
    return payload


def _check_report(report) -> None:
    assert isinstance(report.coclass, str)
    assert report.member_count >= 0 and report.method_count >= 0
    for pair in report.pairs:
        assert pair.severity in _SEVERITIES
        assert isinstance(pair.method_a, str) and isinstance(pair.method_b, str)
        assert isinstance(pair.offset, int) and pair.offset >= 0
    ranks = [_SEVERITY_RANK[pair.severity] for pair in report.pairs]
    assert ranks == sorted(ranks)
    assert len(report.rows()) == len(report.pairs)
    if not report.apartment.concurrent:
        assert report.pairs == ()
    # rendering never raises
    assert isinstance(report.markdown(), str)
    assert isinstance(report.plaintext(), str)
    assert isinstance(report.summary_line(), str)


def test_fuzz_normalize_raises_only_parse_errors():
    r = random.Random(SEED)
    accepted = 0
    for _ in range(ITERATIONS):
        payload = _payload(r)
        try:
            result = normalize_coclass(payload)
        except ParseError:
            continue
        accepted += 1
        coclass = result.coclass
        assert len(coclass.methods) <= MAX_METHODS
        for method in coclass.methods:
            assert len(method.accesses) <= MAX_MEMBERS_PER_METHOD
            for access in method.accesses:
                assert access.op in ("load", "store")
                assert 0 <= access.offset
        assert all(isinstance(w, str) for w in result.warnings)
    assert accepted > 200


def test_fuzz_analyze_raises_only_parse_errors():
    r = random.Random(SEED + 1)
    accepted = 0
    for _ in range(ITERATIONS):
        payload = _payload(r)
        try:
            report = analyze(payload)
        except ParseError:
            continue
        accepted += 1
        _check_report(report)
    assert accepted > 200


def _mutate(r: random.Random, text: str) -> str:
    chars = list(text)
    for _ in range(r.randrange(1, 6)):
        operation = r.randrange(3)
        position = r.randrange(len(chars) + 1)
        if operation == 0 and chars:
            del chars[min(position, len(chars) - 1)]
        elif operation == 1:
            chars.insert(position, r.choice(string.printable))
        elif chars:
            chars[min(position, len(chars) - 1)] = r.choice('{}[]":,0xtruefalsnil ')
    return "".join(chars)


def test_fuzz_mutated_json_payloads():
    r = random.Random(SEED + 2)
    base = json.dumps({
        "coclass": "CFoo",
        "threading_model": "Both",
        "methods": [{"name": "M", "members": [
            {"offset": 8, "op": "load", "seq": 0},
            {"offset": 8, "op": "store", "seq": 1},
        ]}],
    })
    accepted = 0
    for _ in range(ITERATIONS):
        try:
            payload = json.loads(_mutate(r, base))
        except (ValueError, RecursionError):
            continue
        try:
            report = analyze(payload)
        except ParseError:
            continue
        accepted += 1
        _check_report(report)
    assert accepted > 50
