from copy import deepcopy
from datetime import timedelta

import pytest
from azure.core.exceptions import (
    ResourceExistsError,
    ResourceModifiedError,
    ResourceNotFoundError,
)
from pulse_printers import consumables, live
from test_live import CATALOG, NOW, entry, iso, push, status


def body(at=NOW, **groups):
    if not groups:
        groups = {
            "supplies": {
                "checked_at": iso(at),
                "items": [{"name": "Black toner", "level": 0}],
            },
            "trays": {
                "checked_at": iso(at),
                "items": [{"name": "Tray 1", "level": None, "state": "empty"}],
            },
            "receptacles": {
                "checked_at": iso(at),
                "items": [{"name": "Waste toner", "level": 3}],
            },
            "alerts": {
                "checked_at": iso(at),
                "items": [{"code": 1104, "severity": 4, "scope": "printer_mib_entry"}],
            },
        }
    return {
        "contract": consumables.CONTRACT,
        "generated_at": iso(at),
        "printers": [{"key": {"print_queue": "printsrv\\Lab-Colour"}, **groups}],
    }


def deliver(store, payload=None, now=NOW):
    return consumables.record_push(
        store, live.Matcher(CATALOG), consumables.parse_push(payload or body(), now)
    )


def test_measurement_only_never_synthesizes_health_and_health_cannot_erase_it():
    store = live.MemoryStore()
    deliver(store)
    _, printers = status(store)
    printer = printers["lab"]
    assert printer["state"] == "unknown" and printer["lastSeen"] is None
    assert printer["supplies"] == [{"name": "Black toner", "level": 0}]
    assert (
        printer["trays"][0]["state"] == "empty" and printer["trays"][0]["level"] is None
    )
    assert printer["receptacles"][0]["capacity"] == "remaining"
    assert printer["alerts"][0]["scope"] == "printer_mib_entry"
    live.record_push(
        store, live.Matcher(CATALOG), live.parse_push(push([entry("Lab-Colour")]), NOW)
    )
    _, printers = status(store)
    assert printers["lab"]["state"] == "ready"
    assert printers["lab"]["supplies"] == printer["supplies"]
    assert (
        printers["lab"]["warnings"] == []
    )  # An alert-table event is not a current fault.
    deliver(store, now=NOW + timedelta(minutes=91))
    _, printers = status(store, NOW + timedelta(minutes=91))
    assert printers["lab"]["supplies"] is None
    assert printers["lab"]["suppliesStale"]
    assert printers["lab"]["suppliesLastSeen"] == iso(NOW)


def test_groups_age_independently_and_older_replays_cannot_replace_newer():
    store = live.MemoryStore()
    deliver(store)
    later = NOW + timedelta(minutes=80)
    tray = {
        "checked_at": iso(later),
        "items": [{"name": "Tray 1", "level": 20, "state": "measured"}],
    }
    deliver(store, body(later, trays=tray), later)
    deliver(store)  # Older snapshot must not replace Tray 1.
    _, printers = status(store, NOW + timedelta(minutes=91))
    printer = printers["lab"]
    assert printer["supplies"] is None and printer["alerts"] is None
    assert printer["trays"][0]["level"] == 20 and not printer["traysStale"]


@pytest.mark.parametrize("level", [-1, 101, True, "10", float("nan"), float("inf")])
def test_bad_levels_are_rejected(level):
    payload = body()
    payload["printers"][0]["supplies"]["items"][0]["level"] = level
    with pytest.raises(live.ContractError):
        consumables.parse_push(payload, NOW)


def test_measurement_groups_require_their_own_aware_source_clock():
    for value in [None, "2026-01-05T15:00:00", iso(NOW + timedelta(seconds=1))]:
        payload = body()
        payload["printers"][0]["trays"]["checked_at"] = value
        with pytest.raises(live.ContractError):
            consumables.parse_push(payload, NOW)
    payload = body()
    payload["printers"][0]["state"] = "ready"
    with pytest.raises(live.ContractError):
        consumables.parse_push(payload, NOW)


def test_unknown_and_small_positive_are_preserved_and_free_fields_discarded():
    payload = body()
    payload["printers"][0]["supplies"]["items"] = [
        {"name": "Ink", "level": 0.01, "serial": "discard"},
        {"name": "Toner", "level": None},
    ]
    entries = consumables.parse_push(payload, NOW)
    assert entries[0]["groups"]["supplies"]["items"] == [
        {"name": "Ink", "level": 0.01},
        {"name": "Toner", "level": None},
    ]
    payload["printers"][0]["trays"]["items"][0]["level"] = 50
    with pytest.raises(live.ContractError):
        consumables.parse_push(payload, NOW)


def test_ambiguous_shared_queue_does_not_update_any_physical_device():
    store = live.MemoryStore()
    matcher = live.Matcher(
        {
            "printers": [
                {"id": "a", "queues": ["Lab-Colour"]},
                {"id": "b", "queues": ["Lab-Colour"]},
            ]
        }
    )
    assert (
        consumables.record_push(store, matcher, consumables.parse_push(body(), NOW))[
            "ambiguous"
        ]
        == 1
    )
    assert store.rows() == {}


class Entity(dict):
    @property
    def metadata(self):
        return {"etag": str(self["version"])}


class Table:
    def __init__(self):
        self.entities = {}
        self.race = False

    def get_entity(self, partition, key):
        if (partition, key) not in self.entities:
            raise ResourceNotFoundError()
        return Entity(deepcopy(self.entities[partition, key]))

    def create_entity(self, entity):
        key = entity["PartitionKey"], entity["RowKey"]
        if key in self.entities:
            raise ResourceExistsError()
        self.entities[key] = {**entity, "version": 1}

    def update_entity(self, entity, *, mode, etag, match_condition):
        key = entity["PartitionKey"], entity["RowKey"]
        previous = self.entities[key]
        if self.race:
            self.race = False
            import json

            groups = json.loads(previous["groups"])
            groups["trays"] = {
                "checked_at": iso(NOW + timedelta(minutes=1)),
                "items": [],
            }
            previous["groups"] = json.dumps(groups)
            previous["version"] += 1
        if etag != str(previous["version"]):
            raise ResourceModifiedError()
        self.entities[key] = {**entity, "version": previous["version"] + 1}

    def query_entities(self, query, *, parameters):
        return [
            deepcopy(e)
            for (partition, _), e in self.entities.items()
            if partition == parameters["pk"]
        ]


def test_table_cas_preserves_concurrent_group_and_does_not_rollback_clock():
    table = Table()
    store = live.TableStore(table)
    deliver(store)
    table.race = True
    later = NOW + timedelta(minutes=2)
    deliver(store, body(later, supplies={"checked_at": iso(later), "items": []}), later)
    groups = store.rows()["lab"][consumables.ROW_KEY]
    assert groups["trays"]["checked_at"] == iso(NOW + timedelta(minutes=1))
    assert groups["supplies"]["checked_at"] == iso(later)
    deliver(store)
    assert store.rows()["lab"][consumables.ROW_KEY] == groups
