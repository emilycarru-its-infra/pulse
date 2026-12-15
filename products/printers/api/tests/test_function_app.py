import base64
import json
from datetime import datetime, timezone

import azure.functions as func

import function_app


def viewer(*roles):
    principal = {"userId": "test-viewer", "userRoles": ["authenticated", *(roles or ("its",))]}
    return {"x-ms-client-principal": base64.b64encode(json.dumps(principal).encode()).decode()}


def test_roles_map_only_named_app_roles(monkeypatch):
    monkeypatch.setenv("PULSE_SWA_ROLES", "Pulse.Everyone=everyone")
    claims = [{"typ": "roles", "val": "Pulse.Everyone"}, {"typ": "roles", "val": "Other"}]
    req = func.HttpRequest("POST", "/api/GetRoles", body=json.dumps({"claims": claims}).encode())
    assert json.loads(function_app.get_roles(req).get_body()) == {"roles": ["everyone"]}


def test_status_and_summary_read_the_catalog(tmp_path, monkeypatch):
    (tmp_path / "catalog.json").write_text(json.dumps({"floors": [], "printers": [
        {"id": "p", "name": "P", "model": "M", "room": "R", "location": "R", "audience": "staff",
         "colour": False, "inkjet": False, "queues": []}]}))
    monkeypatch.setattr(function_app, "HERE", tmp_path)
    monkeypatch.delenv("PULSE_SOURCE", raising=False)
    function_app.service.cache_clear()
    function_app.catalog.cache_clear()
    status = json.loads(function_app.status(func.HttpRequest("GET", "/api/status", body=b"", headers=viewer())).get_body())
    assert status["printers"][0]["id"] == "p" and status["sample"] is True
    summary = json.loads(function_app.summary(func.HttpRequest("GET", "/api/summary", body=b"", headers=viewer())).get_body())
    assert summary["total"] == 1


# The live path: a push with an Entra app-only token holding Pulse.Ingest.
import time  # noqa: E402

import pytest  # noqa: E402

jwt = pytest.importorskip("jwt")
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402

from pulse_printers import auth, live  # noqa: E402

TENANT = "00000000-0000-0000-0000-000000000001"
AUD = "api://printers-example"
SIGNER = rsa.generate_private_key(public_exponent=65537, key_size=2048)
CATALOG = {"floors": [], "printers": [
    {"id": "p", "name": "P", "model": "M", "room": "R", "location": "R", "audience": "staff",
     "colour": False, "inkjet": False, "queues": ["Lab-BW"]},
    {"id": "q", "name": "Q", "model": "M", "room": "R", "location": "R", "audience": "staff",
     "colour": False, "inkjet": False, "queues": ["Other"]}]}


class _Keys:
    def get_signing_key_from_jwt(self, _token):
        return type("K", (), {"key": SIGNER.public_key()})()


@pytest.fixture
def live_app(tmp_path, monkeypatch):
    (tmp_path / "catalog.json").write_text(json.dumps(CATALOG))
    monkeypatch.setattr(function_app, "HERE", tmp_path)
    monkeypatch.setenv("PULSE_SOURCE", "live")
    monkeypatch.setenv("PULSE_TENANT_ID", TENANT)
    monkeypatch.setenv("PULSE_INGEST_AUDIENCES", f"other, {AUD}")
    monkeypatch.delenv("PULSE_STORAGE_ACCOUNT", raising=False)
    monkeypatch.setattr(auth, "_jwks", lambda tenant: _Keys())
    for cached in (function_app.service, function_app.catalog, function_app.matcher, function_app.store,
                   function_app.alert_store, function_app.alert_policy, function_app.relay):
        getattr(cached, "cache_clear", lambda: None)()
    yield
    for cached in (function_app.service, function_app.catalog, function_app.matcher, function_app.store,
                   function_app.alert_store, function_app.alert_policy, function_app.relay):
        getattr(cached, "cache_clear", lambda: None)()


def bearer(*roles, **claims):
    now = int(time.time())
    tok = jwt.encode({"iss": f"https://login.microsoftonline.com/{TENANT}/v2.0", "aud": AUD, "tid": TENANT,
                      "iat": now, "exp": now + 600, "roles": list(roles), "idtyp": "app", **claims},
                     SIGNER, algorithm="RS256")
    return {"Authorization": f"Bearer {tok}"}


def ingest(headers, body):
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    return function_app.ingest_health(func.HttpRequest("POST", "/api/ingest/health", body=raw, headers=headers))


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def test_coverage_failure_keeps_ingestion_accepted(live_app, monkeypatch, caplog):
    def fail(*args, **kwargs):
        raise RuntimeError("private diagnostic must not appear")
    monkeypatch.setattr(live, "coverage", fail)
    response = ingest(bearer(auth.INGEST_ROLE), body())
    assert response.status_code == 202
    assert "printer coverage telemetry unavailable: RuntimeError" in caplog.text
    assert "private diagnostic" not in caplog.text


def body():
    return {"contract": live.CONTRACT, "generated_at": now_iso(), "source": "data-platform", "printers": [
        {"key": {"print_queue": "PRINTSRV\\Lab-BW"}, "state": "attention", "detail": "Low toner (0%)",
         "held_jobs": 2, "jobs_today": 10, "pages_today": 40, "checked_at": now_iso()}]}


@pytest.mark.parametrize("headers", [
    {},
    {"Authorization": "Basic abc"},
    bearer("Pulse.ITS"),
    bearer(auth.INGEST_ROLE, aud="api://someone-else"),
    bearer(auth.INGEST_ROLE, idtyp="user"),
])
def test_ingest_refuses_anything_but_an_ingest_token(live_app, headers):
    assert ingest(headers, body()).status_code == 401


def test_ingest_refuses_when_not_configured(live_app, monkeypatch):
    monkeypatch.delenv("PULSE_INGEST_AUDIENCES")
    assert ingest(bearer(auth.INGEST_ROLE), body()).status_code == 401


def test_ingest_refuses_bad_and_oversized_bodies(live_app):
    assert ingest(bearer(auth.INGEST_ROLE), b"not json").status_code == 400
    assert ingest(bearer(auth.INGEST_ROLE), {**body(), "contract": "pulse.server-health/1"}).status_code == 400
    assert ingest(bearer(auth.INGEST_ROLE), b" " * (live.MAX_BODY + 1)).status_code == 413


def test_a_push_shows_on_the_live_page(live_app):
    get = lambda path: json.loads(getattr(function_app, path)(func.HttpRequest("GET", f"/api/{path}", body=b"", headers=viewer())).get_body())  # noqa: E731
    before = get("status")
    assert before["sample"] is False and {p["state"] for p in before["printers"]} == {"unknown"}
    r = ingest(bearer(auth.INGEST_ROLE), body())
    assert r.status_code == 202 and json.loads(r.get_body()) == {"matched": 1, "unmatched": 0, "ambiguous": 0, "printers": 1}
    function_app.service.cache_clear()  # a fresh read, past the source's short row cache
    status = get("status")
    p = {x["id"]: x for x in status["printers"]}
    assert (p["p"]["state"], p["p"]["detail"], p["p"]["queue"]) == ("attention", "Low toner (0%)", 2)
    assert p["q"]["state"] == "unknown" and p["q"]["stale"] is True
    summary = get("summary")
    assert summary["sample"] is False and summary["counts"]["unknown"] == 1


def test_an_unknown_source_is_refused(monkeypatch):
    monkeypatch.setenv("PULSE_SOURCE", "nope")
    function_app.service.cache_clear()
    with pytest.raises(ValueError):
        function_app.service()
    function_app.service.cache_clear()


def test_a_fault_push_opens_an_alert_the_page_can_list(live_app, monkeypatch):
    monkeypatch.setenv("PULSE_ALERT_HOLD_SECONDS", "0")
    function_app.alert_policy.cache_clear()
    r = ingest(bearer(auth.INGEST_ROLE), body())
    assert r.status_code == 202 and json.loads(r.get_body()) == {"matched": 1, "unmatched": 0, "ambiguous": 0, "printers": 1}
    out = json.loads(function_app.alert_list(func.HttpRequest("GET", "/api/alerts", body=b"", headers=viewer())).get_body())
    assert [(a["id"], a["state"], a["detail"]) for a in out["open"]] == [("p", "attention", "Low toner (0%)")]
    assert out["recent"] == []


def test_an_alert_failure_never_fails_the_push(live_app, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("table down")
    monkeypatch.setattr(function_app.alerts, "record_alerts", broken)
    r = ingest(bearer(auth.INGEST_ROLE), body())
    assert r.status_code == 202


class _Relay:
    def __init__(self):
        self.sent = []

    def send(self, event, card):
        self.sent.append((event, card))
        return {"ok": True, "channel": "Printing", "via": "test", "activity_id": "1"}


def test_unchanged_health_retries_a_failed_notification_without_losing_live_state(live_app, monkeypatch):
    monkeypatch.setenv("PULSE_ALERT_HOLD_SECONDS", "0")
    function_app.alert_policy.cache_clear()

    class IntermittentRelay(_Relay):
        fail = True

        def send(self, event, card):
            self.sent.append((event, card))
            if self.fail:
                raise OSError("unavailable")
            return {"ok": True}

    sender = IntermittentRelay()
    monkeypatch.setattr(function_app, "relay", lambda: sender)
    assert ingest(bearer(auth.INGEST_ROLE), body()).status_code == 202
    assert function_app.alert_store().records()["p"]["phase"] == "open"
    sender.fail = False
    assert ingest(bearer(auth.INGEST_ROLE), body()).status_code == 202
    assert len(sender.sent) == 2
    assert ingest(bearer(auth.INGEST_ROLE), body()).status_code == 202
    assert len(sender.sent) == 2


def test_an_opened_alert_is_sent_to_the_relay_with_its_printer(live_app, monkeypatch):
    monkeypatch.setenv("PULSE_ALERT_HOLD_SECONDS", "0")
    function_app.alert_policy.cache_clear()
    sent = _Relay()
    monkeypatch.setattr(function_app, "relay", lambda: sent)
    assert ingest(bearer(auth.INGEST_ROLE), body()).status_code == 202
    ((event, card),) = sent.sent
    assert (event["printer"], event["event"]) == ("p", "opened")
    assert "P" in card["body"][0]["text"]


def test_a_relay_that_cannot_be_built_never_fails_the_push(live_app, monkeypatch):
    monkeypatch.setenv("PULSE_ALERT_HOLD_SECONDS", "0")
    function_app.alert_policy.cache_clear()

    def broken():
        raise ValueError("bad relay settings")
    monkeypatch.setattr(function_app, "relay", broken)
    assert ingest(bearer(auth.INGEST_ROLE), body()).status_code == 202


def test_ambiguous_push_reports_the_conflict_without_health_or_alert_updates(live_app, monkeypatch):
    ambiguous = {**CATALOG, "printers": [{**p, "queues": ["Lab-BW"]} for p in CATALOG["printers"]]}
    (function_app.HERE / "catalog.json").write_text(json.dumps(ambiguous))
    function_app.catalog.cache_clear()
    function_app.matcher.cache_clear()
    monkeypatch.setenv("PULSE_ALERT_HOLD_SECONDS", "0")
    function_app.alert_policy.cache_clear()
    response = ingest(bearer(auth.INGEST_ROLE), body())
    assert response.status_code == 202
    assert json.loads(response.get_body()) == {
        "matched": 0, "unmatched": 1, "ambiguous": 1, "printers": 0,
    }
    assert function_app.store().rows() == {}
    assert function_app.alert_store().records() == {}


def test_accepted_push_logs_aggregate_alert_state(live_app, caplog):
    import logging

    with caplog.at_level(logging.INFO):
        response = ingest(bearer(auth.INGEST_ROLE), body())
    assert response.status_code == 202
    summaries = [r.getMessage() for r in caplog.records if r.getMessage().startswith("printer_alert_health ")]
    assert len(summaries) == 1
    value = json.loads(summaries[0].split(" ", 1)[1])
    assert value["records"] == value["pending"] == 1
    assert value["delivery_pending"] == value["orphaned_active"] == 0
    assert all(type(v) is int for v in value.values())
    assert "Low toner" not in summaries[0]


def test_telemetry_failure_is_sanitized_and_keeps_push_accepted(live_app, monkeypatch, caplog):
    def fail(*args):
        raise RuntimeError("private notification body")

    monkeypatch.setattr(function_app.alerts, "health_summary", fail)
    response = ingest(bearer(auth.INGEST_ROLE), body())
    assert response.status_code == 202
    messages = [r.getMessage() for r in caplog.records]
    assert "printer alert telemetry unavailable: RuntimeError" in messages
    assert all("private notification body" not in message for message in messages)


def test_consumable_push_uses_existing_auth_and_cannot_clear_health_alerts(live_app, monkeypatch):
    from pulse_printers import consumables

    payload = {"contract": consumables.CONTRACT, "generated_at": now_iso(), "printers": [
        {"key": {"print_queue": "printsrv\\Lab-BW"}, "supplies": {
            "checked_at": now_iso(), "items": [{"name": "Black toner", "level": 0}]}}]}
    assert ingest({}, payload).status_code == 401
    assert ingest(bearer(), payload).status_code == 401

    calls = []
    def forbidden(*args, **kwargs):
        calls.append(True)
        raise AssertionError("measurements must not alter queue alert lifecycle")

    monkeypatch.setattr(function_app.alerts, "record_alerts", forbidden)
    response = ingest(bearer(auth.INGEST_ROLE), payload)
    assert response.status_code == 202
    assert json.loads(response.get_body())["printers"] == 1
    report = live.LiveSource(function_app.store())(CATALOG["printers"][0], datetime.now(timezone.utc))
    assert report["state"] == "unknown" and report["supplies"][0]["level"] == 0
    assert calls == []


@pytest.mark.parametrize("handler", [function_app.status, function_app.summary, function_app.alert_list])
@pytest.mark.parametrize("headers,expected", [({},401),
    ({"x-ms-client-principal":"invalid"},401),
    ({"x-ms-client-principal":base64.b64encode(b"[]").decode()},401),
    ({"x-ms-client-principal":base64.b64encode(b'{"userId":"x","userRoles":"its"}').decode()},401),
    (viewer("Pulse.Ingest"),403), (viewer("unrelated"),403)])
def test_read_routes_fail_closed(handler, headers, expected):
    assert handler(func.HttpRequest("GET", "/api/status", headers=headers, body=b"")).status_code == expected


@pytest.mark.parametrize("handler", [function_app.status, function_app.summary, function_app.alert_list])
@pytest.mark.parametrize("audience", ["staff", "all"])
def test_public_cannot_request_privileged_audience(handler, audience):
    response = handler(func.HttpRequest("GET", "/api/status", headers=viewer("everyone"),
                                       params={"audience":audience}, body=b""))
    assert response.status_code == 403


def test_public_projection_filters_before_health_counts_and_alerts(live_app, monkeypatch):
    mixed = {**CATALOG, "printers": [*CATALOG["printers"],
        {**CATALOG["printers"][0], "id":"public", "audience":"students", "queues":[]}]}
    monkeypatch.setattr(function_app, "catalog", lambda: mixed)
    function_app.service.cache_clear()
    def get(handler, role):
        response = handler(func.HttpRequest("GET", "/api/status", headers=viewer(role), body=b""))
        assert response.status_code == 200
        return json.loads(response.get_body())
    public = get(function_app.status, "everyone")
    assert [p["id"] for p in public["printers"]] == ["public"]
    assert public["printers"][0]["audience"] == "public"
    assert public["access"] == {"audiences":["public"]}
    assert sum(public["counts"].values()) == 1
    assert get(function_app.summary, "everyone")["total"] == 1
    # Verify the catalog passed into the alert projection, including recent recoveries.
    seen = []
    monkeypatch.setattr(function_app.alerts, "listing", lambda store, catalog, **kw: seen.extend(catalog["printers"]) or {})
    get(function_app.alert_list, "everyone")
    assert [p["id"] for p in seen] == ["public"]
    assert len(get(function_app.status, "its")["printers"]) == 3
    assert get(function_app.status, "its")["access"]["audiences"] == ["public","staff"]


def test_configured_roles_and_empty_configuration_fail_closed(monkeypatch):
    monkeypatch.setenv("PULSE_PUBLIC_ROLE", "view-public")
    monkeypatch.setenv("PULSE_STAFF_ROLE", "view-private")
    req = lambda role: func.HttpRequest("GET", "/api/status", headers=viewer(role), body=b"")
    assert function_app.viewer_audiences(req("everyone"))[1].status_code == 403
    assert function_app.viewer_audiences(req("view-public"))[0] == ["public"]
    assert function_app.viewer_audiences(req("view-private"))[0] == ["public","staff"]
    monkeypatch.setenv("PULSE_STAFF_ROLE", "")
    assert function_app.viewer_audiences(req("view-private"))[1].status_code == 403
