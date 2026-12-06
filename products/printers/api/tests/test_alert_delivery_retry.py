from datetime import datetime, timedelta, timezone

import pytest

from pulse_printers import alert_relay, alerts, live

CATALOG = {"printers": [{"id": "printer-a", "name": "Printer A", "queues": ["server-a\\queue"]}]}
NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
POLICY = alerts.Policy(hold=timedelta(0), clear=timedelta(0))


class Sender:
    def __init__(self, fail=False):
        self.fail, self.events = fail, []

    def send(self, event, card):
        self.events.append(event)
        if self.fail:
            raise OSError("delivery unavailable")
        return {"ok": True}


def record(store, state="offline", detail=None):
    return alerts.record_alerts(
        store, live.Matcher(CATALOG),
        [{"print_queue": "server-a\\queue", "state": state, "detail": detail}],
        now=NOW, policy=POLICY, queue_delivery=True,
    )


def test_failed_delivery_is_retried_on_an_unchanged_push_then_acknowledged():
    store, sender = alerts.MemoryAlertStore(), Sender(fail=True)
    assert record(store)[0]["event"] == "opened"
    assert alert_relay.deliver_pending(sender, store, CATALOG)["failed"] == 1
    assert store.records()["printer-a"]["phase"] == "open"
    assert record(store) == []
    sender.fail = False
    assert alert_relay.deliver_pending(sender, store, CATALOG)["sent"] == 1
    assert "delivery_pending" not in store.records()["printer-a"]
    assert record(store) == []
    assert alert_relay.deliver_pending(sender, store, CATALOG)["sent"] == 0
    assert len(sender.events) == 2


def test_recovery_is_preserved_for_delivery_even_without_a_new_transition():
    store, sender = alerts.MemoryAlertStore(), Sender()
    record(store)
    alert_relay.deliver_pending(sender, store, CATALOG)
    sender.fail = True
    assert record(store, "ready")[0]["event"] == "closed"
    alert_relay.deliver_pending(sender, store, CATALOG)
    assert store.records()["printer-a"]["phase"] == "clear"
    assert record(store, "ready") == []
    sender.fail = False
    assert alert_relay.deliver_pending(sender, store, CATALOG)["sent"] == 1
    assert sender.events[-1]["event"] == "closed"


def test_unknown_or_disabled_delivery_does_not_discard_pending_state():
    store = alerts.MemoryAlertStore()
    record(store)
    before = store.records()["printer-a"]["delivery_pending"]
    assert alert_relay.deliver_pending(None, store, CATALOG)["skipped"] == 1
    record(store, "unknown")
    assert store.records()["printer-a"]["delivery_pending"] == before


def test_failed_open_coalesces_to_latest_fault_without_an_unbounded_backlog():
    store = alerts.MemoryAlertStore()
    record(store)
    for n in range(100):
        record(store, "attention", f"Device condition {n}")
    pending = store.records()["printer-a"]["delivery_pending"]
    assert isinstance(pending, dict)
    assert pending["event"]["event"] == "opened"
    assert pending["event"]["detail"] == "Device condition 99"


def test_acknowledging_an_older_send_never_removes_a_newer_pending_event():
    store = alerts.MemoryAlertStore()
    record(store)
    old = store.records()["printer-a"]["delivery_pending"]["id"]
    record(store, "attention", "New condition")
    assert store.ack_delivery("printer-a", old) is False
    assert store.records()["printer-a"]["delivery_pending"]["id"] != old


def test_alert_only_installations_do_not_queue_notifications():
    store = alerts.MemoryAlertStore()
    alerts.record_alerts(store, live.Matcher(CATALOG),
                         [{"print_queue": "server-a\\queue", "state": "offline"}],
                         now=NOW, policy=POLICY)
    assert "delivery_pending" not in store.records()["printer-a"]


@pytest.mark.parametrize("concurrent", [False, True])
def test_table_acknowledgement_uses_the_read_etag(concurrent):
    import json

    import azure.core as core
    from azure.core.exceptions import ResourceModifiedError

    class Entity(dict):
        metadata = {"etag": "version-one"}

    class Table:
        updated = None

        def get_entity(self, partition, row):
            assert (partition, row) == ("alert", "printer-a")
            return Entity(alert=json.dumps({"phase": "open", "delivery_pending": {"id": "delivery-one"}}))

        def update_entity(self, entity, **kwargs):
            assert kwargs == {"mode": "replace", "etag": "version-one", "match_condition": core.MatchConditions.IfNotModified}
            if concurrent:
                raise ResourceModifiedError("concurrent push")
            self.updated = json.loads(entity["alert"])

    table = Table()
    assert alerts.TableAlertStore(table).ack_delivery("printer-a", "delivery-one") is (not concurrent)
    assert table.updated == (None if concurrent else {"phase": "open"})
