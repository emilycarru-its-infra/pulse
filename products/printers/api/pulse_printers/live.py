"""Real printer state: what the print server reports, kept per catalog printer.

A poller next to the print server posts every queue's state every few minutes (contract
``pulse.printer-health/1``). Each entry names a print queue as ``<server>\\<queue name>``; the
qualified route is matched case-insensitively to the catalog. Legacy queue-only names match
only one physical printer, and never override a contradictory explicit server. Ambiguous
routes are counted without updating a printer.
The `live` source then answers for a printer from what is stored: the worst state of its
queues reported within the staleness window, and `unknown` once nothing fresh is left. It
never falls back to sample data.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol
from urllib.parse import unquote, urlsplit

CONTRACT = "pulse.printer-health/1"
STATES = {"ready", "printing", "attention", "stopped", "offline", "unknown"}
# The page calls a stopped printer "error" (and words it "Stopped").
PAGE_STATE = {"stopped": "error"}
# How bad a queue's state is when a printer with several queues takes the worst of them.
SEVERITY = {"ready": 0, "printing": 1, "attention": 2, "error": 3, "offline": 4}
STALE = timedelta(minutes=10)
# A sender's clock may run a little ahead; anything later than this is pulled back to the time
# it arrived, so a future-dated report can never stay fresh past STALE.
SKEW = timedelta(minutes=2)

MAX_BODY = 2 * 1024 * 1024
MAX_PRINTERS = 5000
MAX_QUEUE = 256
MAX_DETAIL = 200
MAX_COUNT = 10_000_000
# Supplies are measured independently from queue health. A repeated health push
# must not make yesterday's cartridge or tray reading appear newly observed.
MEASUREMENT_STALE = timedelta(hours=24)
MAX_LEVELS = 32


class ContractError(ValueError):
    """The body is not a printer health push this version understands."""


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value or len(value) > 40:
        return None
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def queue_route(text: Any) -> tuple[str | None, str] | None:
    """A normalized server and queue, or a legacy name with no server; no alias inference."""
    if not isinstance(text, str):
        return None
    text = text.strip()
    if "://" in text:
        try:
            parsed = urlsplit(text)
            if not parsed.hostname or parsed.username is not None or parsed.password is not None:
                return None
            server, queue = parsed.hostname, unquote(parsed.path.lstrip("/"))
        except ValueError:
            return None
    elif "\\" in text:
        server, separator, queue = text.lstrip("\\").partition("\\")
        if not separator or not server:
            return None
    else:
        server, queue = None, text
    queue = queue.strip().casefold()
    if not queue:
        return None
    if server is not None:
        server = server.strip().casefold().rstrip(".")
        if not server:
            return None
    return server, queue


def queue_name(text: Any) -> str | None:
    route = queue_route(text)
    return route[1] if route else None


def queue_key(text: Any) -> str | None:
    route = queue_route(text)
    if route is None:
        return None
    server, name = route
    return f"{server}\\{name}" if server else name


def health_queues(printer: dict) -> list[str]:
    """Private monitoring routes may differ from the user's installation queues.

    An explicit empty list is authoritative. Older catalogs retain their existing
    matching behavior when the separate field is absent.
    """
    if "healthQueues" not in printer:
        return printer.get("queues") or []
    queues = printer["healthQueues"]
    if not isinstance(queues, list) or any(not isinstance(q, str) for q in queues):
        raise ValueError("healthQueues must be a list of queue identities")
    return queues


class Matcher:
    """Resolve physical health without treating shared installation routes as identity."""

    def __init__(self, catalog: dict):
        self.routes: dict[tuple[str, str], set[str]] = {}
        self.names: dict[str, set[str]] = {}
        self.legacy: set[str] = set()
        for printer in catalog.get("printers", []):
            for q in health_queues(printer):
                route = queue_route(q)
                if route is None:
                    continue
                server, name = route
                self.names.setdefault(name, set()).add(printer["id"])
                if server is None:
                    self.legacy.add(name)
                else:
                    self.routes.setdefault((server, name), set()).add(printer["id"])

    def resolve(self, print_queue: Any) -> tuple[str | None, bool]:
        """The physical printer and whether resolution failed because several could match."""
        route = queue_route(print_queue)
        if route is None:
            return None, False
        server, name = route
        candidates = self.names.get(name, set())
        if server is not None:
            exact = self.routes.get((server, name))
            if exact:
                candidates = exact
            elif name not in self.legacy:
                # A different known server is a contradiction, even if the name is unique.
                return None, False
        if len(candidates) == 1:
            return next(iter(candidates)), False
        return None, len(candidates) > 1

    def match(self, print_queue: Any) -> str | None:
        return self.resolve(print_queue)[0]


# --- The push -----------------------------------------------------------------------------


def _count(value: Any, where: str) -> int | None:
    if value is None:
        return None
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 0 <= value <= MAX_COUNT
    ):
        raise ContractError(
            f"{where} must be a whole number from 0 to {MAX_COUNT}, or null"
        )
    return value


def parse_push(body: Any, now: datetime | None = None) -> list[dict]:
    """The queues of a health push, each validated and normalized, with every time no later
    than its arrival. Raises ContractError."""
    now = now or datetime.now(timezone.utc)
    if not isinstance(body, dict):
        raise ContractError("body must be a JSON object")
    if body.get("contract") != CONTRACT:
        raise ContractError(f"contract must be {CONTRACT}")
    generated = _parse_time(body.get("generated_at"))
    if generated is None:
        raise ContractError("generated_at must be an ISO 8601 time")
    generated = min(generated, now + SKEW)
    printers = body.get("printers")
    if not isinstance(printers, list):
        raise ContractError("printers must be a list")
    if len(printers) > MAX_PRINTERS:
        raise ContractError(f"printers may hold at most {MAX_PRINTERS} entries")
    out = []
    for i, p in enumerate(printers):
        where = f"printers[{i}]"
        if not isinstance(p, dict) or not isinstance(p.get("key"), dict):
            raise ContractError(f"{where} needs a key object")
        queue = p["key"].get("print_queue")
        if not isinstance(queue, str) or not queue.strip() or len(queue) > MAX_QUEUE:
            raise ContractError(
                f"{where}.key.print_queue must be a queue name of at most {MAX_QUEUE} characters"
            )
        if p.get("state") not in STATES:
            raise ContractError(f"{where}.state must be one of {sorted(STATES)}")
        detail = p.get("detail")
        if detail is not None and not isinstance(detail, str):
            raise ContractError(f"{where}.detail must be a string or null")
        checked = p.get("checked_at")
        if checked is None:
            at = generated
        else:
            at = _parse_time(checked)
            if at is None:
                raise ContractError(
                    f"{where}.checked_at must be an ISO 8601 time or null"
                )
            at = min(at, now + SKEW)
        normalized = {
            "print_queue": queue.strip(),
            "state": p["state"],
            "detail": detail.strip()[:MAX_DETAIL] or None if detail else None,
            "held_jobs": _count(p.get("held_jobs"), f"{where}.held_jobs"),
            "jobs_today": _count(p.get("jobs_today"), f"{where}.jobs_today"),
            "pages_today": _count(p.get("pages_today"), f"{where}.pages_today"),
            "checked_at": _iso(at),
        }
        for field in ("supplies", "trays"):
            values = p.get(field)
            if values is None:
                continue
            if not isinstance(values, list) or len(values) > MAX_LEVELS:
                raise ContractError(f"{where}.{field} must be a list of at most {MAX_LEVELS} readings")
            measured = _parse_time(p.get(f"{field}_checked_at"))
            if measured is None:
                raise ContractError(f"{where}.{field}_checked_at must be an ISO 8601 time")
            readings = []
            for j, value in enumerate(values):
                name = value.get("name") if isinstance(value, dict) else None
                level = value.get("level") if isinstance(value, dict) else None
                if not isinstance(name, str) or not name.strip() or len(name) > 80:
                    raise ContractError(f"{where}.{field}[{j}].name must be 1 to 80 characters")
                if level is not None and (isinstance(level, bool) or not isinstance(level, (int, float)) or not 0 <= level <= 100):
                    raise ContractError(f"{where}.{field}[{j}].level must be a percentage from 0 to 100 or null")
                readings.append({"name": name.strip(), "level": level})
            normalized[field] = readings
            normalized[f"{field}_checked_at"] = _iso(min(measured, now + SKEW))
        out.append(normalized)
    return out


# --- Store --------------------------------------------------------------------------------


class Store(Protocol):
    def put_printer(self, printer_id: str, queues: dict[str, dict]) -> None: ...
    def put_measurements(self, printer_id: str, groups: dict) -> None: ...
    def rows(self) -> dict[str, dict[str, dict]]: ...


class MemoryStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._rows: dict[str, dict[str, dict]] = {}
        self._measurements: dict[str, dict] = {}

    def put_printer(self, printer_id: str, queues: dict[str, dict]) -> None:
        with self._lock:
            self._rows[printer_id] = json.loads(json.dumps(queues))

    def put_measurements(self, printer_id: str, groups: dict) -> None:
        from .consumables import merge_groups
        with self._lock:
            self._measurements[printer_id] = json.loads(json.dumps(
                merge_groups(self._measurements.get(printer_id, {}), groups)))

    def rows(self) -> dict[str, dict[str, dict]]:
        from .consumables import ROW_KEY
        with self._lock:
            rows = json.loads(json.dumps(self._rows))
            for pid, groups in self._measurements.items():
                rows.setdefault(pid, {})[ROW_KEY] = json.loads(json.dumps(groups))
            return rows


class TableStore:
    """One table, one row per catalog printer: its queues' latest reports as JSON in `queues`.
    A push is a snapshot, so each printer's row is replaced by the queues the push carried.
    """

    def __init__(self, table):
        self.table = table

    @classmethod
    def from_account(
        cls, account: str, table: str = "state", credential=None
    ) -> "TableStore":
        from azure.data.tables import TableClient
        from azure.identity import DefaultAzureCredential

        endpoint = (
            account
            if account.startswith("https://")
            else f"https://{account}.table.core.windows.net"
        )
        return cls(
            TableClient(
                endpoint, table, credential=credential or DefaultAzureCredential()
            )
        )

    def put_printer(self, printer_id: str, queues: dict[str, dict]) -> None:
        self.table.upsert_entity(
            {
                "PartitionKey": "printer",
                "RowKey": printer_id,
                "queues": json.dumps(queues, separators=(",", ":")),
            },
            mode="replace",
        )

    def put_measurements(self, printer_id: str, groups: dict) -> None:
        # Compare-and-swap keeps concurrent independent groups and newer clocks.
        from azure.core import MatchConditions
        from azure.core.exceptions import ResourceExistsError, ResourceModifiedError, ResourceNotFoundError
        from .consumables import merge_groups

        for _ in range(5):
            try:
                previous = self.table.get_entity("measurement", printer_id)
            except ResourceNotFoundError:
                previous = None
            old = json.loads(previous.get("groups") or "{}") if previous is not None else {}
            merged = merge_groups(old, groups)
            if merged == old:
                return
            entity = {"PartitionKey": "measurement", "RowKey": printer_id,
                      "groups": json.dumps(merged, separators=(",", ":"))}
            try:
                if previous is None:
                    self.table.create_entity(entity)
                else:
                    self.table.update_entity(entity, mode="replace", etag=previous.metadata["etag"],
                                             match_condition=MatchConditions.IfNotModified)
                return
            except (ResourceExistsError, ResourceModifiedError):
                continue
        raise RuntimeError("measurement update contention")

    def rows(self) -> dict[str, dict[str, dict]]:
        from .consumables import ROW_KEY
        rows = {
            row["RowKey"]: json.loads(row.get("queues") or "{}")
            for row in self.table.query_entities(
                "PartitionKey eq @pk", parameters={"pk": "printer"})
        }
        for row in self.table.query_entities(
                "PartitionKey eq @pk", parameters={"pk": "measurement"}):
            rows.setdefault(row["RowKey"], {})[ROW_KEY] = json.loads(row.get("groups") or "{}")
        return rows


def record_push(store: Store, matcher: Matcher, entries: list[dict]) -> dict:
    by_printer: dict[str, dict[str, dict]] = {}
    unmatched = ambiguous = 0
    for e in entries:
        pid, conflict = matcher.resolve(e["print_queue"])
        if pid is None:
            unmatched += 1
            ambiguous += int(conflict)
            continue
        by_printer.setdefault(pid, {})[queue_key(e["print_queue"])] = e
    for pid, queues in by_printer.items():
        store.put_printer(pid, queues)
    return {
        "matched": sum(len(q) for q in by_printer.values()),
        "unmatched": unmatched,
        "ambiguous": ambiguous,
        "printers": len(by_printer),
    }


# --- The live source ----------------------------------------------------------------------


def _total(entries: list[dict], field: str) -> int | None:
    values = [e[field] for e in entries if e.get(field) is not None]
    return sum(values) if values else None


class LiveSource:
    """source(printer, now) from the store, as PrintersService expects. Rows are read once
    per status() call (cached for `ttl`), not once per printer."""

    def __init__(
        self,
        store: Store,
        stale: timedelta = STALE,
        ttl: timedelta = timedelta(seconds=20),
    ):
        self.store = store
        self.stale = stale
        self.ttl = ttl
        self._rows: dict[str, dict] = {}
        self._read: datetime | None = None
        self._lock = threading.Lock()

    def _all(self, now: datetime) -> dict[str, dict]:
        with self._lock:
            if self._read is None or abs(now - self._read) > self.ttl:
                self._rows = self.store.rows()
                self._read = now
            return self._rows

    def __call__(self, printer: dict, now: datetime) -> dict:
        from . import consumables
        stored = self._all(now).get(printer["id"]) or {}
        reported = []
        for e in stored.values():
            at = _parse_time(e.get("checked_at"))
            if at is not None:
                reported.append((at, e))
        last = max((at for at, _ in reported), default=None)
        fresh = [e for at, e in reported if now - at <= self.stale]
        known = [e for e in fresh if e["state"] != "unknown"]
        out = {
            "supplies": None,
            "trays": None,
            "queue": _total(fresh, "held_jobs"),
            "jobsToday": _total(fresh, "jobs_today"),
            "pagesToday": _total(fresh, "pages_today"),
            "lastSeen": _iso(last) if last else None,
            "stale": not fresh,
        }
        for field in ("supplies", "trays"):
            measurements = [(_parse_time(e.get(f"{field}_checked_at")), e.get(field))
                            for _, e in reported if field in e]
            measurements = [(at, values) for at, values in measurements if at is not None]
            at, values = max(measurements, key=lambda m: m[0], default=(None, None))
            stale = at is None or now - at > MEASUREMENT_STALE
            out[field] = None if stale else values
            out[f"{field}LastSeen"] = _iso(at) if at else None
            out[f"{field}Stale"] = stale
        if consumables.ROW_KEY in stored:
            # Hardware groups are authoritative independently; health snapshots cannot
            # erase them, and reading the API never renews their source clocks.
            out.update(consumables.status(stored[consumables.ROW_KEY], now))
        out["warnings"] = sorted({e["detail"] for e in known
                                  if e["state"] in {"attention", "stopped", "offline"} and e.get("detail")})
        if not known:
            return {
                **out,
                "state": "unknown",
                "detail": None if fresh else "No recent report",
            }
        worst = max(
            known, key=lambda e: SEVERITY[PAGE_STATE.get(e["state"], e["state"])]
        )
        return {
            **out,
            "state": PAGE_STATE.get(worst["state"], worst["state"]),
            "detail": worst.get("detail"),
        }


def coverage(store: Store, catalog: dict, now: datetime | None = None,
             stale: timedelta = STALE) -> dict:
    """Observe physical coverage with the page's rules, without sample fallback.

    Missing identifiers are catalog ids only; no queue, endpoint, job or person data.
    A fresh offline/fault report counts as known, while a fresh unknown does not.
    """
    now = now or datetime.now(timezone.utc)
    source = LiveSource(store, stale)
    counts = {state: 0 for state in ("ready", "printing", "attention", "error", "offline", "unknown")}
    missing = {kind: [] for kind in ("unreported", "stale", "unknown")}
    printers = catalog.get("printers", [])
    for printer in printers:
        report = source(printer, now)
        counts[report["state"]] += 1
        if report["lastSeen"] is None:
            missing["unreported"].append(printer["id"])
        elif report["stale"]:
            missing["stale"].append(printer["id"])
        elif report["state"] == "unknown":
            missing["unknown"].append(printer["id"])
    return {"total": len(printers), "known": len(printers) - counts["unknown"],
            "states": counts, **{key + "_ids": sorted(ids) for key, ids in missing.items()}}
