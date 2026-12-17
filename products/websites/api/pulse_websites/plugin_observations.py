"""Accept and retain dated WordPress inventory independently of health-feed publication."""

import gzip
import hashlib
import json
import threading
from datetime import timedelta

from .live import ContractError, _iso, _parse_time

CONTRACT = "pulse.website-plugin-observations/1"
VIEW_CONTRACT = "website.plugins/1"
PARTITION = "plugin-inventory"
MAX_ENVIRONMENTS = 500
MAX_ENTITY_BYTES = 800_000
PROPERTY_BYTES = 60_000
MAX_AGE = timedelta(days=2)
READ_TTL = timedelta(seconds=20)

ENVIRONMENT_TEXT = ("name", "status", "source", "scope")
PLUGIN_TEXT = ("slug", "title", "version", "status", "update_version", "advisory_context")
PLUGIN_FLAGS = ("is_version_vulnerable", "is_update_version_vulnerable")


def _text(value, limit):
    return value[:limit] if isinstance(value, str) else None


def _time(value, now):
    at = _parse_time(value)
    if at is not None and at <= now + timedelta(minutes=2):
        return _iso(at)
    return None


def _plugin(value):
    if not isinstance(value, dict) or not _text(value.get("slug"), 200):
        raise ContractError("plugin slug is required")
    result = {key: _text(value.get(key), 200) for key in PLUGIN_TEXT if key != "advisory_context"}
    result["advisory_context"] = _text(value.get("advisory_context"), 32_000)
    for key in PLUGIN_FLAGS:
        flag = value.get(key)
        result[key] = flag if type(flag) is bool else None
    return result


def parse(body, now):
    """Validate a batch before writing any row. Only the existing public inventory fields pass."""
    rows = body.get("observations") if isinstance(body, dict) else None
    if not isinstance(rows, list) or not 0 < len(rows) <= MAX_ENVIRONMENTS:
        raise ContractError("plugin observations must be a bounded, non-empty array")
    observations = []
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ContractError("invalid plugin observation")
        site_id = _text(row.get("site_id"), 100)
        env = row.get("environment")
        if not site_id or not isinstance(env, dict):
            raise ContractError("site and environment are required")
        value = {key: _text(env.get(key), 100) for key in ENVIRONMENT_TEXT}
        value["is_live"] = env.get("is_live") is True
        value["collected_at"] = _time(env.get("collected_at"), now)
        value["provider_scanned_at"] = _time(env.get("provider_scanned_at"), now)
        plugins = env.get("plugins")
        if not value["name"] or not value["collected_at"] or not isinstance(plugins, list):
            raise ContractError("environment name, collection time and installed plugins are required")
        key = site_id, value["name"]
        if key in seen:
            raise ContractError("duplicate environment in plugin batch")
        seen.add(key)
        value["plugins"] = [_plugin(plugin) for plugin in plugins]
        data = gzip.compress(json.dumps(value, separators=(",", ":")).encode(), mtime=0)
        if len(data) > MAX_ENTITY_BYTES:
            raise ContractError("plugin observation exceeds the storage limit")
        observations.append((site_id, value, data))
    return observations


def _prefer(old, incoming):
    # A failed listing is evidence of a gap, never evidence of removal. Retain the most
    # recent complete listing instead. The published collection time will show its age.
    return incoming["status"] == "complete" and (
        old is None or incoming["collected_at"] > old
    )


class Store:
    def __init__(self, table=None):
        self.table = table
        self.memory = {}
        self.lock = threading.Lock()
        self.cached = []
        self.read_at = None

    def put(self, website_id, value, data):
        key = hashlib.sha256(f'{website_id}\0{value["name"]}'.encode()).hexdigest()
        if self.table is None:
            with self.lock:
                old = self.memory.get(key)
                if _prefer(old[1]["collected_at"] if old else None, value):
                    self.memory[key] = website_id, value
            return

        from azure.core import MatchConditions
        from azure.core.exceptions import (
            ResourceExistsError,
            ResourceModifiedError,
            ResourceNotFoundError,
        )

        new = {
            "PartitionKey": PARTITION,
            "RowKey": key,
            "website_id": website_id,
            "collected_at": value["collected_at"],
        }
        for index, start in enumerate(range(0, len(data), PROPERTY_BYTES)):
            new[f"data{index:02}"] = data[start : start + PROPERTY_BYTES]
        for _ in range(5):
            try:
                old = self.table.get_entity(PARTITION, key, select=["collected_at"])
            except ResourceNotFoundError:
                old = None
            if not _prefer(old["collected_at"] if old else None, value):
                return
            try:
                if old:
                    self.table.update_entity(
                        new, mode="replace", etag=old.metadata["etag"],
                        match_condition=MatchConditions.IfNotModified,
                    )
                else:
                    self.table.create_entity(new)
                return
            except (ResourceExistsError, ResourceModifiedError, ResourceNotFoundError):
                continue
        raise RuntimeError("concurrent plugin inventory updates; retry the delivery")

    def _read(self, now):
        if self.table is None:
            with self.lock:
                return list(self.memory.values())
        cutoff = _iso(now - MAX_AGE)
        entities = self.table.query_entities(
            "PartitionKey eq @pk and collected_at ge @cutoff", parameters={"pk": PARTITION, "cutoff": cutoff}
        )
        return [
            (row["website_id"], json.loads(gzip.decompress(b"".join(
                row[key] for key in sorted(row) if key.startswith("data")
            ))))
            for row in entities
        ]

    def rows(self, now):
        if self.table is None:
            return self._read(now)
        with self.lock:
            if self.read_at is None or now - self.read_at > READ_TTL:
                self.cached = self._read(now)
                self.read_at = now
            return self.cached


def merge(baseline, updates, now):
    environments = {
        item["name"]: item for item in (baseline or {}).get("environments", [])
        if isinstance(item, dict) and isinstance(item.get("name"), str)
    }
    for item in updates:
        at = _parse_time(item["collected_at"])
        if at < now - MAX_AGE:
            continue
        old = environments.get(item["name"])
        old_at = _parse_time(old.get("collected_at")) if old else None
        if old_at is None or at > old_at:
            environments[item["name"]] = item
    return {"contract": VIEW_CONTRACT, "environments": list(environments.values())}
