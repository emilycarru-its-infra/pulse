"""WebsitesPulse on Azure Functions (Python v2 programming model).

Routes, under the default /api prefix:

    GET  /api/status             the page, through the Static Web App
    GET  /api/summary            the hub, through the Static Web App
    POST /api/GetRoles           the Static Web App's sign-in (auth.rolesSource)
    POST /api/ingest/health      the hourly health push (contract pulse.website-health/1)
    POST /api/alerts/site24x7    an uptime service's alert webhook

Every route is anonymous at the Functions level. The read routes answer only through the Static
Web App and its sign-in. The ingest and alert routes are reached directly and authenticate their
callers themselves (pulse_websites.auth): an Entra app-only token holding Pulse.Ingest for the
push, and a shared key for the uptime webhook, which cannot obtain a token.

App settings:

    PULSE_CATALOG_PATH       catalog JSON deployed with the app (default catalog.json beside this file)
    PULSE_SOURCE             where health comes from: "sample" (made up) or "live" (what was posted)
    PULSE_TITLE              the product title the summary shows (default Websites)
    PULSE_SWA_ROLES          Entra app roles to Static Web App roles, e.g. "Pulse.ITS=its"
    PULSE_STORAGE_ACCOUNT    the storage account holding posted health (set by the module)
    PULSE_STATE_TABLE        the table of latest health per website (default state)
    PULSE_EVENTS_TABLE       the append-only table of alerts (default events)
    PULSE_TENANT_ID          the Entra tenant the push token comes from
    PULSE_INGEST_AUDIENCES   comma-separated audiences the push token may carry
    PULSE_SITE24X7_KEY       the shared key of the uptime service's webhook
    PULSE_SITE24X7_NEXT_KEY  optional second key accepted during rotation
"""

import json
import os
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path

import azure.functions as func
from pulse_websites import auth, live, plugin_observations
from pulse_websites.service import WebsitesService
from pulse_websites.simulate import health

HERE = Path(__file__).resolve().parent
SOURCES = ("sample", "live")
MAX_BODY = 2_000_000

app = func.FunctionApp(http_auth_level=func.AuthLevel.ANONYMOUS)


@lru_cache(maxsize=1)
def catalog() -> dict:
    return json.loads((HERE / os.environ.get("PULSE_CATALOG_PATH", "catalog.json")).read_text())


@lru_cache(maxsize=1)
def store():
    account = os.environ.get("PULSE_STORAGE_ACCOUNT")
    if not account:
        return live.MemoryStore()
    return live.TableStore.from_account(
        account,
        health_table=os.environ.get("PULSE_STATE_TABLE", "state"),
        history_table=os.environ.get("PULSE_EVENTS_TABLE", "events"),
    )


@lru_cache(maxsize=1)
def plugin_store():
    return plugin_observations.Store(getattr(store(), "health", None))


@lru_cache(maxsize=1)
def matcher() -> live.Matcher:
    return live.Matcher(catalog())


@lru_cache(maxsize=1)
def service() -> WebsitesService:
    kind = os.environ.get("PULSE_SOURCE", "sample")
    if kind not in SOURCES:
        raise ValueError(f"PULSE_SOURCE must be one of {', '.join(SOURCES)}")
    title = os.environ.get("PULSE_TITLE", "Websites")
    if kind == "sample":
        return WebsitesService({**catalog(), "sample": True}, health, title)
    return WebsitesService(catalog(), live.LiveSource(store()), title, plugin_store())


def _json(code: int, obj) -> func.HttpResponse:
    return func.HttpResponse(
        json.dumps(obj), status_code=code, mimetype="application/json", headers={"Cache-Control": "no-store"}
    )


def status(req: func.HttpRequest) -> func.HttpResponse:
    return _json(200, service().status())


def summary(req: func.HttpRequest) -> func.HttpResponse:
    return _json(200, service().summary())


def swa_roles(mapping: str, claims: list) -> list[str]:
    """The Static Web App roles for a user's Entra app-role claims; claims the mapping does not
    name are dropped."""
    names = dict(pair.split("=", 1) for pair in mapping.split(",") if "=" in pair)
    names = {k.strip(): v.strip() for k, v in names.items()}
    role_types = {"roles", "http://schemas.microsoft.com/ws/2008/06/identity/claims/role"}
    found = {
        names[c.get("val", "")]
        for c in claims
        if isinstance(c, dict) and c.get("typ") in role_types and c.get("val") in names
    }
    return sorted(found)


def get_roles(req: func.HttpRequest) -> func.HttpResponse:
    try:
        claims = json.loads(req.get_body() or b"{}").get("claims") or []
    except (ValueError, AttributeError):
        claims = []
    return _json(200, {"roles": swa_roles(os.environ.get("PULSE_SWA_ROLES", ""), claims)})


def _body(req: func.HttpRequest):
    raw = req.get_body() or b""
    if len(raw) > MAX_BODY:
        return None
    try:
        return json.loads(raw or b"null")
    except ValueError:
        return None


def ingest_health(req: func.HttpRequest) -> func.HttpResponse:
    audiences = [a.strip() for a in os.environ.get("PULSE_INGEST_AUDIENCES", "").split(",") if a.strip()]
    try:
        auth.check_ingest_token(
            auth.bearer(req.headers.get("Authorization")), os.environ.get("PULSE_TENANT_ID", ""), audiences
        )
    except auth.Unauthorized:
        return _json(401, {"error": "unauthorized"})
    body = _body(req)
    now = datetime.now(UTC)
    try:
        if isinstance(body, dict) and body.get("contract") == plugin_observations.CONTRACT:
            observations = plugin_observations.parse(body, now)
            matched = 0
            for site_id, value, data in observations:
                wid = matcher().site.get(site_id)
                if wid is not None:
                    plugin_store().put(wid, value, data)
                    matched += 1
            return _json(202, {"matched": matched, "unmatched": len(observations) - matched})
        websites = live.parse_push(body, now)
    except live.ContractError as e:
        return _json(400, {"error": str(e)})
    return _json(202, live.record_push(store(), matcher(), websites))


def alerts_site24x7(req: func.HttpRequest) -> func.HttpResponse:
    try:
        auth.check_key(
            req.headers.get("X-Pulse-Key"),
            os.environ.get("PULSE_SITE24X7_KEY"),
            next_key=os.environ.get("PULSE_SITE24X7_NEXT_KEY"),
        )
    except auth.Unauthorized:
        return _json(401, {"error": "unauthorized"})
    alert = live.parse_site24x7(_body(req), datetime.now(UTC))
    if alert is None:
        return _json(202, {"recorded": False, "reason": "not an alert this route understands"})
    wid = live.record_alert(store(), matcher(), alert)
    return _json(202, {"recorded": wid is not None, "matched": wid is not None})


# Registered without rebinding the names, so tests call the plain functions.
app.route(route="GetRoles", methods=["POST"])(get_roles)
app.route(route="status", methods=["GET"])(status)
app.route(route="summary", methods=["GET"])(summary)
app.route(route="ingest/health", methods=["POST"])(ingest_health)
app.route(route="alerts/site24x7", methods=["POST"])(alerts_site24x7)


@app.timer_trigger(schedule="0 */5 * * * *", arg_name="timer", run_on_startup=False, use_monitor=True)
def check_websites(timer: func.TimerRequest):
    if os.environ.get("PULSE_URL_CHECKS_ENABLED", "false").lower() == "true":
        from pulse_websites import probes
        probes.run(catalog(), store())
