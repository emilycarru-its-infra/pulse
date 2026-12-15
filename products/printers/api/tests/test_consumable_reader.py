import io
import json
from email.message import Message
from types import SimpleNamespace

import pytest
from pulse_printers import consumable_reader as reader
from pulse_printers import live
from test_consumables import body
from test_live import CATALOG, NOW, iso


class Credential:
    def __init__(self):
        self.scopes = []

    def get_token(self, scope):
        self.scopes.append(scope)
        return SimpleNamespace(token="synthetic-test-token")


class Response(io.BytesIO):
    headers = Message()
    headers["Content-Type"] = "application/json"


class Opener:
    def __init__(self, body):
        self.body = body
        self.requests = []

    def open(self, request, timeout):
        self.requests.append((request, timeout))
        return Response(self.body)


def config():
    return reader.Config(
        "https://api.example.test/measurements",
        "api://example/.default",
        "00000000-0000-0000-0000-000000000001",
        "purpose.printer-status",
        "X-Data-Purpose",
    )


def test_disabled_without_url_and_incomplete_configuration_refused(monkeypatch):
    monkeypatch.delenv("PULSE_CONSUMABLES_URL", raising=False)
    assert reader.Config.from_environment() is None
    monkeypatch.setenv("PULSE_CONSUMABLES_URL", "https://api.example.test/measurements")
    with pytest.raises(reader.ReaderRefused):
        reader.Config.from_environment()


def test_governed_read_preserves_measurement_clocks_without_queue_health():
    credential = Credential()
    opener = Opener(json.dumps(body()).encode())
    store = live.MemoryStore()
    result = reader.refresh(
        store,
        live.Matcher(CATALOG),
        config(),
        credential=credential,
        opener=opener,
        now=NOW,
    )
    assert result["printers"] == 1
    report = live.LiveSource(store)(CATALOG["printers"][0], NOW)
    assert report["state"] == "unknown" and report["lastSeen"] is None
    assert report["supplies"][0]["level"] == 0
    assert report["suppliesLastSeen"] == iso(NOW)
    assert credential.scopes == ["api://example/.default"]
    request, timeout = opener.requests[0]
    assert request.get_header("Authorization") == "Bearer synthetic-test-token"
    assert request.get_header("X-data-purpose") == "purpose.printer-status"
    assert timeout == 20


def test_failed_or_oversized_response_cannot_clear_existing_measurements():
    store = live.MemoryStore()
    reader.refresh(
        store,
        live.Matcher(CATALOG),
        config(),
        credential=Credential(),
        opener=Opener(json.dumps(body()).encode()),
        now=NOW,
    )
    before = store.rows()
    for payload in [b"not json", b"x" * (live.MAX_BODY + 1), b'{"contract":"wrong"}']:
        with pytest.raises((ValueError, reader.ReaderRefused)):
            reader.refresh(
                store,
                live.Matcher(CATALOG),
                config(),
                credential=Credential(),
                opener=Opener(payload),
                now=NOW,
            )
        assert store.rows() == before


def test_redirect_is_refused_before_forwarding_bearer():
    with pytest.raises(reader.ReaderRefused):
        reader.NoRedirect().redirect_request(
            None, None, 302, "", {}, "https://elsewhere.example.test"
        )


def test_timer_is_disabled_without_network_or_storage(monkeypatch):
    import function_app

    monkeypatch.delenv("PULSE_CONSUMABLES_URL", raising=False)
    monkeypatch.setattr(
        function_app, "store", lambda: pytest.fail("disabled timer accessed storage")
    )
    function_app.refresh_consumables(None)


def test_reader_selects_only_the_configured_managed_identity(monkeypatch):
    import azure.identity

    credential = Credential()
    chosen, closed = [], []
    credential.close = lambda: closed.append(True)

    def factory(**kwargs):
        chosen.append(kwargs)
        return credential

    monkeypatch.setattr(azure.identity, "ManagedIdentityCredential", factory)
    reader.fetch(config(), opener=Opener(json.dumps(body()).encode()), now=NOW)
    assert chosen == [{"client_id": config().client_id}]
    assert closed == [True]


def test_timer_failure_logs_only_exception_class(monkeypatch, caplog):
    import function_app

    monkeypatch.setattr(reader.Config, "from_environment", lambda: config())

    def fail(*args, **kwargs):
        raise RuntimeError("private endpoint and credential must stay private")

    monkeypatch.setattr(reader, "refresh", fail)
    monkeypatch.setattr(function_app, "store", lambda: None)
    monkeypatch.setattr(function_app, "matcher", lambda: None)
    with pytest.raises(RuntimeError, match="^printer consumables refresh failed$"):
        function_app.refresh_consumables(None)
    assert "printer_consumables_refresh_failed RuntimeError" in caplog.text
    assert "private endpoint" not in caplog.text
