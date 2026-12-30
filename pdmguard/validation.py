"""Shared data-contract validation. No implicit coercion of units or labels."""
import hashlib
import json
import math


class ContractError(ValueError):
    """An expected boundary validation failure, safe to report at the CLI."""


def fail(path, message):
    raise ContractError(f"{path}: {message}")


def number(value, path, low=None, high=None, positive=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or abs(value) > 1e100 or not math.isfinite(value):
        fail(path, "must be a finite number with absolute value <= 1e100")
    if positive and value <= 0:
        fail(path, "must be positive")
    if low is not None and value < low or high is not None and value > high:
        fail(path, f"must lie in [{low}, {high}]")
    return value


def integer(value, path, minimum=0):
    if type(value) is not int or value < minimum or value > 2**53-1:
        fail(path, f"must be an integer in [{minimum}, 2**53-1]")
    return value


def string(value, path, nonempty=True):
    if not isinstance(value, str) or (nonempty and not value.strip()):
        fail(path, "must be a nonempty string" if nonempty else "must be a string")


def canonical_json(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def validate_asset(asset, path="asset"):
    from .synth import Asset, Reading, CHANNELS, FAILURE_MODES
    if not isinstance(asset, Asset):
        fail(path, "must be Asset")
    for key in ("asset_id", "asset_class", "site"):
        string(getattr(asset, key), path + "." + key)
    if asset.criticality not in ("high", "medium", "low"):
        fail(path + ".criticality", "expected high, medium or low")
    number(asset.duty_cycle, path + ".duty_cycle", 0, 1)
    if not isinstance(asset.readings, list) or not isinstance(asset.log, list):
        fail(path, "readings and log must be lists")
    seen = set()
    for i, r in enumerate(asset.readings):
        loc = f"{path}.readings[{i}]"
        if not isinstance(r, Reading):
            fail(loc, "must be Reading")
        if r.asset_id != asset.asset_id:
            fail(loc + ".asset_id", "does not match containing asset")
        integer(r.cycle, loc + ".cycle")
        if not isinstance(r.channel, str) or r.channel not in CHANNELS:
            fail(loc + ".channel", "unknown telemetry channel")
        if r.unit != CHANNELS[r.channel]["unit"]:
            fail(loc + ".unit", "unit does not match channel; conversion must be explicit upstream")
        number(r.value, loc + ".value")
        key = (r.channel, r.cycle)
        if key in seen:
            fail(loc, "duplicate channel and cycle")
        seen.add(key)
    for i, e in enumerate(asset.log):
        loc = f"{path}.log[{i}]"
        if not isinstance(e, dict) or set(e) != {"cycle", "kind", "text"}:
            fail(loc, "expected cycle, kind and text")
        integer(e["cycle"], loc + ".cycle")
        if e["kind"] not in ("minor", "major"):
            fail(loc + ".kind", "expected minor or major")
        string(e["text"], loc + ".text")
    if asset.needs_maintenance is not None and type(asset.needs_maintenance) is not bool:
        fail(path + ".needs_maintenance", "must be boolean or null")
    if asset.urgency is not None:
        number(asset.urgency, path + ".urgency", low=0)
    if asset.failure_mode is not None and asset.failure_mode not in FAILURE_MODES:
        fail(path + ".failure_mode", "unknown ground-truth mode")
    if asset.cycles_to_failure is not None:
        integer(asset.cycles_to_failure, path + ".cycles_to_failure", 1)


def validate_fleet(fleet):
    from .synth import Fleet, BIAS_CONDITIONS
    if not isinstance(fleet, Fleet):
        fail("fleet", "must be Fleet")
    if not isinstance(fleet.assets, list) or not fleet.assets:
        fail("fleet.assets", "must be a nonempty list")
    integer(fleet.decision_cycle, "fleet.decision_cycle")
    if not isinstance(fleet.bias, str) or fleet.bias not in BIAS_CONDITIONS:
        fail("fleet.bias", f"unknown bias {fleet.bias!r}")
    if fleet.cost_ratio is not None:
        number(fleet.cost_ratio, "fleet.cost_ratio", positive=True)
    if fleet.policy_cost_ratio is not None:
        number(fleet.policy_cost_ratio, "fleet.policy_cost_ratio", positive=True)
    string(fleet.context_note, "fleet.context_note", False)
    if not isinstance(fleet.generation, dict):
        fail("fleet.generation", "must be an object")
    try:
        canonical_json(fleet.generation)
    except (ValueError, TypeError):
        fail("fleet.generation", "must contain finite JSON values")
    seen = set()
    for i, a in enumerate(fleet.assets):
        validate_asset(a, f"fleet.assets[{i}]")
        if a.asset_id in seen:
            fail("fleet.assets", f"duplicate asset_id {a.asset_id!r}")
        seen.add(a.asset_id)


def parse_json(text, path='json'):
    """Strict JSON for both documents and individual audit lines."""
    def bad(value):
        fail(str(path), f"non-finite JSON token {value}")
    def pairs(items):
        d = {}
        for k, v in items:
            if k in d:
                fail(str(path), f"duplicate JSON key {k!r}")
            d[k] = v
        return d
    def real(token):
        value=float(token)
        if not math.isfinite(value):fail(str(path), f'non-finite JSON number {token}')
        return value
    try:
        return json.loads(text, parse_constant=bad, parse_float=real, object_pairs_hook=pairs)
    except json.JSONDecodeError as exc:
        fail(str(path), f'invalid JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}')


def load_json(path):
    with open(path, encoding="utf-8") as fh:
        return parse_json(fh.read(), str(path))


def load_jsonl(path):
    """One object per nonempty physical line; reject ambiguous JSON objects."""
    rows=[]
    with open(path, encoding='utf-8') as fh:
        for index, line in enumerate(fh, 1):
            location=f'{path}:line {index}'
            value=parse_json(line, location)
            if not isinstance(value, dict):fail(location, 'expected a JSON object')
            rows.append(value)
    if not rows:fail(str(path), 'expected at least one JSON object')
    return rows
