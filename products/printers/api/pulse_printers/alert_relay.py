"""Printer alert events to a Teams channel through an Entra-authenticated card relay.

Each printer has one incident thread, keyed by its id. ``opened`` starts the thread,
``changed`` replies in it, and ``closed`` posts the recovery and closes it: the relay's
``incident`` contract does the threading. The alert row retains its latest pending delivery. No shared
keys: the function's managed identity gets a token for the relay's audience.

Nothing is sent unless ``PULSE_ALERT_RELAY_URL``, ``PULSE_ALERT_RELAY_AUDIENCE`` and
``PULSE_ALERT_CHANNEL`` are all set. A failed delivery is logged by exception class and never
fails the health push that raised the event.

Pending delivery is retried on subsequent health pushes, including unchanged or unknown
reports. New transitions coalesce to the latest condition, rather than replaying an outage's
entire fault history. Delivery is at least once: a process interruption after posting but
before acknowledging storage can repeat a card; the relay incident key keeps one thread.
"""

from __future__ import annotations

import json
import logging
import os
import time
import urllib.request
from typing import Any, Callable

TITLES = {"opened": "Printer needs attention", "changed": "Printer fault changed", "closed": "Printer recovered"}
#: Relay incident state per event: a fault is "failed", the recovery "succeeded".
STATES = {"opened": "failed", "changed": "failed", "closed": "succeeded"}
COLOURS = {"opened": "Attention", "changed": "Warning", "closed": "Good"}
INCIDENT_PREFIX = "pulse-printer-"


def card(event: dict, printer: dict, page_url: str = "") -> dict:
    """An Adaptive Card for one event: what happened, where, and a link to the status page."""
    name = printer.get("name") or event["printer"]
    where = " · ".join(str(v) for v in (printer.get("room"), printer.get("location")) if v and v != printer.get("room")) or printer.get("room") or ""
    facts = [{"title": "Printer", "value": str(name)}]
    if where:
        facts.append({"title": "Where", "value": str(where)})
    if event["event"] != "closed":
        facts.append({"title": "State", "value": str(event.get("state") or "unknown")})
        if event.get("detail"):
            facts.append({"title": "Detail", "value": str(event["detail"])})
    body: list[dict[str, Any]] = [
        {"type": "TextBlock", "size": "Medium", "weight": "Bolder", "wrap": True,
         "color": COLOURS[event["event"]], "text": f"{TITLES[event['event']]}: {name}"},
        {"type": "FactSet", "facts": facts},
    ]
    out: dict[str, Any] = {"type": "AdaptiveCard", "version": "1.4", "body": body}
    if page_url.startswith("https://"):
        out["actions"] = [{"type": "Action.OpenUrl", "title": "Open printer status", "url": page_url}]
    return out


class Relay:
    """POSTs ``{channel, team?, card, incident}`` to the relay and checks it confirmed."""

    def __init__(self, url: str, audience: str, channel: str, team: str = "", credential=None,
                 opener: Callable = urllib.request.urlopen, attempts: int = 2):
        if not url.startswith("https://") or not audience or not channel:
            raise ValueError("configure an HTTPS relay, audience and channel")
        self.url, self.audience, self.channel, self.team = url, audience, channel, team
        self.opener, self.attempts = opener, max(1, attempts)
        if credential is None:
            from azure.identity import DefaultAzureCredential

            credential = DefaultAzureCredential()
        self.credential = credential

    def send(self, event: dict, card_body: dict) -> dict:
        payload: dict[str, Any] = {
            "channel": self.channel,
            "card": card_body,
            "incident": {"key": f"{INCIDENT_PREFIX}{event['printer']}", "state": STATES[event["event"]]},
        }
        if self.team:
            payload["team"] = self.team
        last: Exception | None = None
        for attempt in range(self.attempts):
            try:
                token = self.credential.get_token(f"{self.audience}/.default").token
                req = urllib.request.Request(
                    self.url, method="POST", data=json.dumps(payload).encode(),
                    headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
                with self.opener(req, timeout=10) as response:
                    result = json.load(response)
                # A recovery with no open thread is answered ok, posted false: nothing to close.
                if not result.get("ok") or (
                    result.get("posted", True) and result.get("channel", "").lower() != self.channel.lower()
                ):
                    raise RuntimeError("relay did not confirm delivery to the requested channel")
                return result
            except Exception as exc:  # noqa: BLE001
                last = exc
                if attempt + 1 < self.attempts:
                    time.sleep(1)
        assert last is not None
        raise last


def from_environment() -> Relay | None:
    url = os.environ.get("PULSE_ALERT_RELAY_URL", "").strip()
    audience = os.environ.get("PULSE_ALERT_RELAY_AUDIENCE", "").strip()
    channel = os.environ.get("PULSE_ALERT_CHANNEL", "").strip()
    if not (url and audience and channel):
        return None
    return Relay(url, audience, channel, os.environ.get("PULSE_ALERT_TEAM", "").strip())


def deliver(relay: Relay | None, events: list[dict], catalog: dict, page_url: str = "") -> dict[str, int]:
    """Send every event; counts of sent, skipped (no relay or unknown printer) and failed."""
    counts = {"sent": 0, "skipped": 0, "failed": 0}
    printers = {p["id"]: p for p in catalog.get("printers", [])}
    for event in events:
        if relay is None or event["printer"] not in printers or event["event"] not in STATES:
            counts["skipped"] += 1
            continue
        try:
            result = relay.send(event, card(event, printers[event["printer"]], page_url))
            counts["sent"] += 1
            logging.info("printer alert %s %s delivered via %s (activity %s)", event["event"], event["printer"],
                         result.get("via", "unknown"), result.get("activity_id", "none"))
        except Exception as exc:  # noqa: BLE001
            counts["failed"] += 1
            logging.warning("printer alert %s %s not delivered: %s", event["event"], event["printer"],
                            type(exc).__name__)
    return counts


def deliver_pending(relay, store, catalog: dict, page_url: str = "") -> dict[str, int]:
    """Acknowledge only confirmed sends of the exact pending version that was read."""
    counts = {"sent": 0, "skipped": 0, "failed": 0}
    for pid, record in store.records().items():
        pending = record.get("delivery_pending")
        if not pending:
            continue
        result = deliver(relay, [pending["event"]], catalog, page_url)
        for key, value in result.items():
            counts[key] += value
        if result["sent"]:
            try:
                if not store.ack_delivery(pid, pending["id"]):
                    logging.warning("printer alert delivery acknowledgement deferred")
            except Exception as exc:  # noqa: BLE001
                logging.warning("printer alert delivery acknowledgement failed: %s", type(exc).__name__)
    return counts
