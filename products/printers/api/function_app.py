"""PrintersPulse on Azure Functions (Python v2 programming model).

Routes, under the default /api prefix:

    GET  /api/status          the page, through the Static Web App
    GET  /api/summary         the hub, through the Static Web App
    POST /api/GetRoles        the Static Web App's sign-in (auth.rolesSource)
    POST /api/ingest/health   the print server's state push (contract pulse.printer-health/1)
    GET  /api/alerts          open and recently closed printer alerts, through the Static Web App

Every route is anonymous at the Functions level. The read routes answer only through the Static
Web App and its sign-in. The ingest route is reached directly and authenticates its caller
itself (pulse_printers.auth): an Entra app-only token holding Pulse.Ingest.

App settings:

    PULSE_CATALOG_PATH      catalog JSON deployed with the app (default catalog.json beside this file)
    PULSE_SOURCE            where state comes from: "sample" (made up) or "live" (what was posted)
    PULSE_TITLE             the product title the summary shows (default Printers)
    PULSE_TIMEZONE          the campus time zone the sample day follows (default UTC)
    PULSE_SWA_ROLES         Entra app role to Static Web App role, e.g. Pulse.Everyone=everyone
    PULSE_STORAGE_ACCOUNT   the storage account holding posted state (set by the module)
    PULSE_STATE_TABLE       the table of latest state per printer (default state)
    PULSE_STALE_SECONDS     how old a printer's latest report may be before it is unknown (default 600)
    PULSE_TENANT_ID         the Entra tenant the push token comes from
    PULSE_INGEST_AUDIENCES  comma-separated audiences the push token may carry
    PULSE_ALERT_HOLD_SECONDS   how long a printer stays in a fault before an alert opens (default 300)
    PULSE_ALERT_CLEAR_SECONDS  how long it stays healthy before the alert closes (default 120)
"""

import base64
import binascii
import json
import os
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

import azure.functions as func

import logging

from pulse_printers import alert_relay, alerts, auth, live
from pulse_printers.service import PrintersService

HERE = Path(__file__).resolve().parent
SOURCES = ("sample", "live")

app = func.FunctionApp(http_auth_level=func.AuthLevel.ANONYMOUS)


@lru_cache(maxsize=1)
def catalog() -> dict:
    return json.loads((HERE / os.environ.get("PULSE_CATALOG_PATH", "catalog.json")).read_text())


@lru_cache(maxsize=1)
def store() -> live.Store:
    account = os.environ.get("PULSE_STORAGE_ACCOUNT")
    if not account:
        return live.MemoryStore()
    return live.TableStore.from_account(account, os.environ.get("PULSE_STATE_TABLE", "state"))


@lru_cache(maxsize=1)
def alert_store() -> alerts.AlertStore:
    account = os.environ.get("PULSE_STORAGE_ACCOUNT")
    if not account:
        return alerts.MemoryAlertStore()
    return alerts.TableAlertStore.from_account(account, os.environ.get("PULSE_STATE_TABLE", "state"))


@lru_cache(maxsize=1)
def relay() -> alert_relay.Relay | None:
    return alert_relay.from_environment()


@lru_cache(maxsize=1)
def alert_policy() -> alerts.Policy:
    return alerts.Policy(
        hold=timedelta(seconds=int(os.environ.get("PULSE_ALERT_HOLD_SECONDS") or 300)),
        clear=timedelta(seconds=int(os.environ.get("PULSE_ALERT_CLEAR_SECONDS") or 120)),
    )


@lru_cache(maxsize=1)
def matcher() -> live.Matcher:
    return live.Matcher(catalog())


@lru_cache(maxsize=1)
def service() -> PrintersService:
    kind = os.environ.get("PULSE_SOURCE", "sample")
    if kind not in SOURCES:
        raise ValueError(f"PULSE_SOURCE must be one of {', '.join(SOURCES)}")
    title, tz = os.environ.get("PULSE_TITLE", "Printers"), os.environ.get("PULSE_TIMEZONE", "UTC")
    if kind == "sample":
        return PrintersService(catalog(), title, tz)
    stale = timedelta(seconds=int(os.environ.get("PULSE_STALE_SECONDS") or live.STALE.total_seconds()))
    return PrintersService(catalog(), title, tz, source=live.LiveSource(store(), stale))


def _json(code: int, obj) -> func.HttpResponse:
    return func.HttpResponse(json.dumps(obj), status_code=code, mimetype="application/json",
                             headers={"Cache-Control": "no-store"})


def viewer_audiences(req: func.HttpRequest) -> tuple[list[str], func.HttpResponse | None]:
    """Trust SWA's principal behind App Service authentication's SWA-only provider."""
    try:
        header = req.headers.get("x-ms-client-principal", "")
        if len(header) > 32768:
            raise ValueError("principal too large")
        principal = json.loads(base64.b64decode(header, validate=True))
        roles = principal.get("userRoles")
        if (not isinstance(principal.get("userId"), str) or not principal["userId"]
                or not isinstance(roles, list) or not all(isinstance(r, str) for r in roles)
                or "authenticated" not in roles):
            raise ValueError("invalid principal")
    except (ValueError, AttributeError, TypeError, binascii.Error):
        return [], _json(401, {"error": "unauthorized"})
    public = os.environ.get("PULSE_PUBLIC_ROLE", "everyone").strip()
    staff = os.environ.get("PULSE_STAFF_ROLE", "its").strip()
    audiences = ["public", "staff"] if staff and staff in roles else ["public"] if public and public in roles else []
    if not audiences:
        return [], _json(403, {"error": "forbidden"})
    requested = req.params.get("audience")
    requested = "public" if requested == "students" else requested
    if requested not in (None, "public", "staff", "all"):
        return [], _json(400, {"error": "invalid audience"})
    if requested in ("staff", "all") and "staff" not in audiences:
        return [], _json(403, {"error": "forbidden"})
    return audiences, None


def status(req: func.HttpRequest) -> func.HttpResponse:
    audiences, error = viewer_audiences(req)
    if error is not None:
        return error
    result = service().status(audiences=audiences)
    result["access"] = {"audiences": audiences}
    return _json(200, result)


def summary(req: func.HttpRequest) -> func.HttpResponse:
    audiences, error = viewer_audiences(req)
    if error is not None:
        return error
    return _json(200, service().summary(audiences=audiences))


def swa_roles(mapping: str, claims: list) -> list[str]:
    """The Static Web App roles for a user's Entra app-role claims; see the computers host."""
    names = dict(pair.split("=", 1) for pair in mapping.split(",") if "=" in pair)
    names = {k.strip(): v.strip() for k, v in names.items()}
    role_types = {"roles", "http://schemas.microsoft.com/ws/2008/06/identity/claims/role"}
    found = {names[c.get("val", "")] for c in claims if isinstance(c, dict)
             and c.get("typ") in role_types and c.get("val") in names}
    return sorted(found)


def get_roles(req: func.HttpRequest) -> func.HttpResponse:
    try:
        claims = json.loads(req.get_body() or b"{}").get("claims") or []
    except (ValueError, AttributeError):
        claims = []
    return _json(200, {"roles": swa_roles(os.environ.get("PULSE_SWA_ROLES", ""), claims)})


def ingest_health(req: func.HttpRequest) -> func.HttpResponse:
    audiences = [a.strip() for a in os.environ.get("PULSE_INGEST_AUDIENCES", "").split(",") if a.strip()]
    try:
        auth.check_ingest_token(
            auth.bearer(req.headers.get("Authorization")), os.environ.get("PULSE_TENANT_ID", ""), audiences
        )
    except auth.Unauthorized:
        return _json(401, {"error": "unauthorized"})
    raw = req.get_body() or b""
    if len(raw) > live.MAX_BODY:
        return _json(413, {"error": f"body is larger than {live.MAX_BODY} bytes"})
    try:
        body = json.loads(raw or b"null")
    except ValueError:
        body = None
    try:
        from pulse_printers import consumables
        receiver = consumables if isinstance(body, dict) and body.get("contract") == consumables.CONTRACT else live
        entries = receiver.parse_push(body, datetime.now(timezone.utc))
    except live.ContractError as e:
        return _json(400, {"error": str(e)})
    result = receiver.record_push(store(), matcher(), entries)
    if receiver is consumables:
        # MIB entries include history. Measurements never open or clear queue alerts.
        return _json(202, result)
    try:
        stale = timedelta(seconds=int(os.environ.get("PULSE_STALE_SECONDS") or live.STALE.total_seconds()))
        logging.info("printer_health_coverage %s", json.dumps({
            "ingest": result,
            "coverage": live.coverage(store(), catalog(), stale=stale),
        }, sort_keys=True))
    except Exception as exc:  # Telemetry must not prevent health delivery.
        logging.warning("printer coverage telemetry unavailable: %s", type(exc).__name__)
    sender = None
    try:
        sender = relay()
    except Exception as exc:  # noqa: BLE001
        logging.warning("printer alert delivery unavailable: %s", type(exc).__name__)
    configured = all(os.environ.get(k, "").strip() for k in (
        "PULSE_ALERT_RELAY_URL", "PULSE_ALERT_RELAY_AUDIENCE", "PULSE_ALERT_CHANNEL"))
    # Alerts follow the state that was just stored. A failure here is logged and the push
    # still succeeds: the page's state must never wait on alert bookkeeping.
    try:
        events = alerts.record_alerts(alert_store(), matcher(), entries, policy=alert_policy(),
                                     queue_delivery=sender is not None or configured)
        for e in events:
            logging.info("printer alert %s %s %s", e["event"], e["printer"], e["state"])
    except Exception as exc:  # noqa: BLE001
        logging.warning("printer alert update failed: %s", type(exc).__name__)
    # Retry pending delivery even when this push caused no new lifecycle transition.
    try:
        alert_relay.deliver_pending(sender, alert_store(), catalog(), os.environ.get("PULSE_ALERT_PAGE_URL", ""))
    except Exception as exc:  # noqa: BLE001
        logging.warning("printer alert delivery unavailable: %s", type(exc).__name__)
    # Observe the post-delivery state with the workload's existing storage identity.
    # A successful push alone does not establish healthy alert bookkeeping or delivery.
    try:
        logging.info("printer_alert_health %s", json.dumps(
            alerts.health_summary(alert_store(), catalog()), sort_keys=True))
    except Exception as exc:  # noqa: BLE001
        logging.warning("printer alert telemetry unavailable: %s", type(exc).__name__)
    return _json(202, result)


def alert_list(req: func.HttpRequest) -> func.HttpResponse:
    audiences, error = viewer_audiences(req)
    if error is not None:
        return error
    visible = {**catalog(), "printers": [p for p in catalog()["printers"]
               if ("public" if p.get("audience") == "students" else p.get("audience")) in audiences]}
    return _json(200, alerts.listing(alert_store(), visible, policy=alert_policy()))


# Registered without rebinding the names, so tests call the plain functions.
app.route(route="GetRoles", methods=["POST"])(get_roles)
app.route(route="status", methods=["GET"])(status)
app.route(route="summary", methods=["GET"])(summary)
app.route(route="ingest/health", methods=["POST"])(ingest_health)
app.route(route="alerts", methods=["GET"])(alert_list)


@app.timer_trigger(schedule="0 */5 * * * *", arg_name="timer", run_on_startup=False, use_monitor=True)
def refresh_consumables(timer):
    from pulse_printers import consumable_reader
    try:
        config = consumable_reader.Config.from_environment()
        if config is None:
            return
        result = consumable_reader.refresh(store(), matcher(), config)
        logging.info("printer_consumables_refresh %s", json.dumps(result, sort_keys=True))
    except Exception as exc:
        logging.warning("printer_consumables_refresh_failed %s", type(exc).__name__)
        raise RuntimeError("printer consumables refresh failed") from None
