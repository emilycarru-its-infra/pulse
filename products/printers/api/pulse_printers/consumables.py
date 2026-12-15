"""Independent source-clocked measurements; never a substitute for queue health."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta

from .live import (
    MAX_PRINTERS,
    MAX_QUEUE,
    SKEW,
    ContractError,
    Matcher,
    _iso,
    _parse_time,
)

CONTRACT = "pulse.printer-consumables/1"
GROUPS = ("supplies", "trays", "receptacles", "alerts")
STALE = timedelta(minutes=90)
ROW_KEY = "__measurements__"


def source_time(value, where):
    at = _parse_time(value)
    if at is None or not isinstance(value, str):
        raise ContractError(f"{where} requires an ISO 8601 source time")
    # Unlike legacy health pushes, measurement times must explicitly carry a zone.
    if datetime.fromisoformat(value.strip()).tzinfo is None:
        raise ContractError(f"{where} requires a timezone")
    return at


def reading(value, field):
    if not isinstance(value, dict):
        raise ContractError("measurement must be an object")
    if field == "alerts":
        code, severity = value.get("code"), value.get("severity")
        if (
            type(code) is not int
            or not 0 <= code <= 2147483647
            or (
                severity is not None
                and (type(severity) is not int or not 1 <= severity <= 5)
            )
            or value.get("scope") != "printer_mib_entry"
        ):
            raise ContractError("invalid device alert entry")
        return {"code": code, "severity": severity, "scope": "printer_mib_entry"}
    name, level = value.get("name"), value.get("level")
    if not isinstance(name, str) or not name.strip() or len(name) > 80:
        raise ContractError("measurement name must be 1 to 80 characters")
    if level is not None and (
        type(level) not in (int, float)
        or not math.isfinite(level)
        or not 0 <= level <= 100
    ):
        raise ContractError("measurement level must be a percentage or null")
    out = {"name": name.strip(), "level": level}
    if field == "trays":
        state = value.get("state")
        if (
            state not in {"some_remaining", "unknown", "empty", "measured"}
            or (state in {"some_remaining", "unknown"} and level is not None)
            or (state == "empty" and level not in (None, 0))
            or (state == "measured" and (level is None or level <= 0))
        ):
            raise ContractError("invalid paper state")
        out["state"] = state
    if field == "receptacles":
        out["capacity"] = "remaining"
    return out


def parse_push(body, now=None):
    now = now or datetime.now(UTC)
    if not isinstance(body, dict) or body.get("contract") != CONTRACT:
        raise ContractError(f"contract must be {CONTRACT}")
    generated = source_time(body.get("generated_at"), "generated_at")
    if generated > now + SKEW:
        raise ContractError("generated_at is in the future")
    printers = body.get("printers")
    if not isinstance(printers, list) or len(printers) > MAX_PRINTERS:
        raise ContractError("printers must be a bounded list")
    entries = []
    for printer in printers:
        if not isinstance(printer, dict) or set(printer) - {"key", *GROUPS}:
            raise ContractError("consumables cannot carry queue health")
        key = printer.get("key")
        queue = key.get("print_queue") if isinstance(key, dict) else None
        if not isinstance(queue, str) or not queue.strip() or len(queue) > MAX_QUEUE:
            raise ContractError("measurement requires a queue identity")
        entry = {"print_queue": queue.strip(), "groups": {}}
        for field in GROUPS:
            if field not in printer:
                continue
            group = printer[field]
            if not isinstance(group, dict) or set(group) != {"checked_at", "items"}:
                raise ContractError("measurement group requires checked_at and items")
            checked = source_time(group["checked_at"], field)
            if checked > generated:
                raise ContractError(
                    "measurement cannot be newer than its source snapshot"
                )
            values = group["items"]
            if not isinstance(values, list) or len(values) > 64:
                raise ContractError("measurement group may hold at most 64 items")
            entry["groups"][field] = {
                "checked_at": _iso(checked),
                "items": [reading(v, field) for v in values],
            }
        if not entry["groups"]:
            raise ContractError("measurement requires at least one observed group")
        entries.append(entry)
    return entries


def merge_groups(previous, incoming):
    """Never replace a newer source reading with an older/replayed one."""
    merged = dict(previous)
    for field, group in incoming.items():
        old = _parse_time(previous.get(field, {}).get("checked_at"))
        at = _parse_time(group.get("checked_at"))
        if at is not None and (old is None or at > old):
            merged[field] = group
    return merged


def record_push(store, matcher: Matcher, entries):
    grouped = {}
    unmatched = ambiguous = 0
    for entry in entries:
        pid, conflict = matcher.resolve(entry["print_queue"])
        if pid is None:
            unmatched += 1
            ambiguous += int(conflict)
            continue
        grouped[pid] = merge_groups(grouped.get(pid, {}), entry["groups"])
    for pid, groups in grouped.items():
        store.put_measurements(pid, groups)
    return {
        "matched": len(entries) - unmatched,
        "unmatched": unmatched,
        "ambiguous": ambiguous,
        "printers": len(grouped),
    }


def status(groups, now):
    out = {}
    for field in GROUPS:
        group = groups.get(field, {})
        at = _parse_time(group.get("checked_at"))
        stale = at is None or now - at > STALE
        out[field] = None if stale else group.get("items", [])
        out[f"{field}LastSeen"] = _iso(at) if at else None
        out[f"{field}Stale"] = stale
    return out
