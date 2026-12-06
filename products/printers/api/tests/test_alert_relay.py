import io
import json

import pytest

from pulse_printers import alert_relay

PRINTER = {"id": "p", "name": "Lab printer", "room": "Room 101", "location": "Room 101"}
CATALOG = {"printers": [PRINTER]}


class _Token:
    def get_token(self, scope):
        assert scope == "api://relay/.default"
        return type("T", (), {"token": "t"})()


class _Opener:
    def __init__(self, *answers):
        self.answers, self.requests = list(answers), []

    def __call__(self, req, timeout):
        self.requests.append(json.loads(req.data))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(json.dumps(answer).encode())


def relay(*answers, **kw):
    opener = _Opener(*answers)
    r = alert_relay.Relay("https://relay.example/api/post-card", "api://relay", "Printing", "team-1",
                          credential=_Token(), opener=opener, **kw)
    return r, opener


def test_each_event_threads_on_one_incident_per_printer():
    ok = {"ok": True, "channel": "Printing", "posted": True}
    r, opener = relay(ok, ok, ok)
    for kind in ("opened", "changed", "closed"):
        alert_relay.deliver(r, [{"printer": "p", "event": kind, "state": "error", "detail": "Paper jam"}], CATALOG)
    assert [q["incident"] for q in opener.requests] == [
        {"key": "pulse-printer-p", "state": "failed"},
        {"key": "pulse-printer-p", "state": "failed"},
        {"key": "pulse-printer-p", "state": "succeeded"},
    ]
    assert all(q["team"] == "team-1" and q["channel"] == "Printing" for q in opener.requests)


def test_the_card_names_the_printer_state_and_page():
    c = alert_relay.card({"printer": "p", "event": "opened", "state": "error", "detail": "Paper jam"}, PRINTER,
                         "https://status.example/printers")
    assert c["body"][0]["text"] == "Printer needs attention: Lab printer"
    facts = {f["title"]: f["value"] for f in c["body"][1]["facts"]}
    assert facts == {"Printer": "Lab printer", "Where": "Room 101", "State": "error", "Detail": "Paper jam"}
    assert c["actions"][0]["url"] == "https://status.example/printers"
    closed = alert_relay.card({"printer": "p", "event": "closed"}, PRINTER)
    assert "actions" not in closed and "State" not in json.dumps(closed)


def test_a_transient_failure_is_retried_once_then_counted():
    ok = {"ok": True, "channel": "Printing"}
    r, _ = relay(OSError("reset"), ok)
    assert alert_relay.deliver(r, [{"printer": "p", "event": "opened"}], CATALOG) == {"sent": 1, "skipped": 0, "failed": 0}
    r, _ = relay(OSError("reset"), OSError("reset"))
    assert alert_relay.deliver(r, [{"printer": "p", "event": "opened"}], CATALOG)["failed"] == 1


def test_a_wrong_channel_is_a_failure_but_a_recovery_with_nothing_open_is_not():
    r, _ = relay({"ok": True, "channel": "Elsewhere"}, {"ok": True, "channel": "Elsewhere"})
    assert alert_relay.deliver(r, [{"printer": "p", "event": "opened"}], CATALOG)["failed"] == 1
    r, _ = relay({"ok": True, "posted": False, "reason": "no open incident"})
    assert alert_relay.deliver(r, [{"printer": "p", "event": "closed"}], CATALOG)["sent"] == 1


def test_nothing_is_sent_without_a_relay_or_for_a_printer_not_in_the_catalog():
    assert alert_relay.deliver(None, [{"printer": "p", "event": "opened"}], CATALOG)["skipped"] == 1
    r, opener = relay()
    assert alert_relay.deliver(r, [{"printer": "x", "event": "opened"}], CATALOG)["skipped"] == 1
    assert opener.requests == []


def test_the_relay_is_off_until_fully_configured(monkeypatch):
    for k in ("PULSE_ALERT_RELAY_URL", "PULSE_ALERT_RELAY_AUDIENCE", "PULSE_ALERT_CHANNEL"):
        monkeypatch.delenv(k, raising=False)
    assert alert_relay.from_environment() is None
    with pytest.raises(ValueError):
        alert_relay.Relay("http://insecure", "a", "c", credential=_Token())
