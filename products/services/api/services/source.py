"""Fetch the workbook from Microsoft Graph and keep the last good copy.

The application needs only Files.SelectedOperations.Selected and a read grant on the one file.
"""

import json
import logging
import os
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from .outages import read_outages, visible_outages
from .workbook import banners, services

GRAPH = "https://graph.microsoft.com/v1.0"


def _open(request, limit=30_000_000) -> bytes:
    with urllib.request.urlopen(request, timeout=20) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError("The response is too large")
    return data


class Source:
    def __init__(self, config: dict, fetch=_open, clock=time.time):
        self.config, self.fetch, self.clock = config, fetch, clock
        self.lock = threading.Lock()
        self.token, self.token_until = None, 0.0
        self.version, self.groups, self.banners = None, None, {}
        self.outages = []
        outage_config = config.get("outages", {})
        self.outage_sheet = outage_config.get("sheet")
        self.outage_zone = ZoneInfo(outage_config.get("timeZone", "UTC"))
        until = config.get("upcomingUntil")
        self.upcoming_until = datetime.fromisoformat(until).timestamp() if until else None
        self.modified, self.checked, self.tried = None, 0.0, 0.0

    def _token(self) -> str:
        if self.token and self.clock() < self.token_until:
            return self.token
        body = urllib.parse.urlencode({
            "grant_type": "client_credentials", "scope": "https://graph.microsoft.com/.default",
            "client_id": os.environ["AZURE_CLIENT_ID"],
            "client_secret": os.environ["AZURE_CLIENT_SECRET"]}).encode()
        url = f"https://login.microsoftonline.com/{self.config['tenant']}/oauth2/v2.0/token"
        answer = json.loads(self.fetch(urllib.request.Request(url, data=body)))
        self.token = answer["access_token"]
        self.token_until = self.clock() + int(answer.get("expires_in", 3600)) - 300
        return self.token

    def _refresh(self) -> None:
        drive, item = (urllib.parse.quote(self.config[k], safe="!") for k in ("drive", "item"))
        meta = json.loads(self.fetch(urllib.request.Request(
            f"{GRAPH}/drives/{drive}/items/{item}", headers={"Authorization": f"Bearer {self._token()}"})))
        version = meta.get("cTag") or meta.get("eTag")
        if self.groups is None or not version or version != self.version:
            # The download address carries its own short-lived permission and refuses a bearer token.
            data = self.fetch(urllib.request.Request(meta["@microsoft.graph.downloadUrl"]))
            groups = services(data, self.config)
            notes = banners(data, self.config)
            outages = read_outages(data, self.outage_sheet, self.outage_zone) if self.outage_sheet else []
            self.groups, self.banners, self.outages = groups, notes, outages
            self.version = version
        self.modified = meta.get("lastModifiedDateTime")
        self.checked = self.clock()

    def _groups(self) -> list[dict]:
        """The services, without their upcoming statuses once the planned time has come."""
        if self.upcoming_until is None or self.clock() < self.upcoming_until:
            return self.groups
        return [{**group, "services": [{k: v for k, v in service.items() if k != "upcoming"}
                                       for service in group["services"]]} for group in self.groups]

    def read(self) -> dict:
        with self.lock:
            if self.clock() - self.tried >= self.config.get("cacheSeconds", 10):
                self.tried = self.clock()
                try:
                    self._refresh()
                except Exception:
                    self.token = None
                    if self.groups is None:
                        # Nothing to fall back on, so the next request tries again.
                        self.tried = 0.0
                        raise
                    logging.exception("The workbook could not be read; serving the last good copy")
            return {
                "groups": self._groups(),
                "statuses": [{k: s[k] for k in ("label", "level", "about") if k in s}
                             for s in self.config["statuses"]],
                "modified": self.modified,
                "checked": datetime.fromtimestamp(self.checked, timezone.utc).isoformat(),
                "stale": self.clock() - self.checked > self.config.get("staleSeconds", 600),
                **self.banners,
                **({"outages": visible_outages(self.outages, datetime.fromtimestamp(self.clock(), timezone.utc)),
                    "outageTimeZone": self.outage_zone.key} if self.outage_sheet else {}),
                **({"note": self.config["note"]} if self.config.get("note") else {}),
            }
