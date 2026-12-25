"""Ledgine provider. Reads the flat item feed (GET /items/feed) with a bearer token.

The site config selects it with ``provider = "ledgine"``. ``url`` is the API origin, with or
without ``/api/v1``. The ``[inventory.fields]`` table holds the provider's options: ``domain``
(the Ledgine inventory domain, default ``its``) and ``device_id_fields``, the management ids a
device's certificate carries, named by their Ledgine source (``intune``, ``entra``). The Snipe-IT
custom-field labels ``Intune ID`` and ``Entra ID`` are accepted for the same two, so a site can
move between inventories by changing ``provider`` and ``url``. Options the Snipe-IT provider
takes for custom-field names (hostname, platform, fleet, catalog) are ignored: the feed has
those as fields of their own.
"""

import json
import urllib.parse
import urllib.request
from typing import Callable, Iterable

from .base import Device
from .snipeit import PLATFORMS

# Status groups and stages that mean a device has left service; Snipe-IT's default list leaves
# these out too. The group decides, because an imported status takes its stage from its own words:
# Storage lands in stock and Stolen is lost, though both are archived. Without a group the stage does.
RETIRED_GROUPS = frozenset({"Archived", "Storage"})
SERVICE_GROUPS = frozenset({"Active", "New", "Processing", "Damaged", "Missing"})
RETIRED_STAGES = frozenset({"retired", "disposed"})

# The Snipe-IT custom-field labels a site config may still name, as Ledgine reference sources.
SOURCE_OF_LABEL = {
    "intune id": "intune",
    "entra id": "entra",
    "object id": "entra_object",
    "micro id": "micromdm",
}


def out_of_service(row: dict) -> bool:
    """Whether a feed row has left service."""
    group = row.get("status_group")
    if group in SERVICE_GROUPS:
        return False
    return group in RETIRED_GROUPS or row.get("status_stage") in RETIRED_STAGES


Fetch = Callable[[str, dict], "tuple[list, int | None]"]


def _http_get(url: str, headers: dict) -> "tuple[list, int | None]":
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as resp:
        total = resp.headers.get("X-Total-Count")
        return json.load(resp), int(total) if total is not None else None


class LedgineProvider:
    name = "ledgine"

    def __init__(
        self,
        base_url: str,
        token: str,
        domain: str = "its",
        device_id_fields: Iterable[str] = (),
        page_size: int = 500,
        fetch: Fetch = _http_get,
        **_snipeit_field_names,
    ):
        base = base_url.rstrip("/")
        self.base_url = base[: -len("/api/v1")] if base.endswith("/api/v1") else base
        self.headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        self.domain = domain
        self.device_id_sources = tuple(
            SOURCE_OF_LABEL.get(f.strip().lower(), f.strip().lower()) for f in device_id_fields
        )
        self.page_size = page_size
        self.fetch = fetch

    def _rows(self) -> Iterable[dict]:
        offset, seen, total = 0, 0, None
        while True:
            query = urllib.parse.urlencode(
                {"domain": self.domain, "deleted": "exclude", "limit": self.page_size, "offset": offset}
            )
            rows, header_total = self.fetch(f"{self.base_url}/api/v1/items/feed?{query}", self.headers)
            if not isinstance(rows, list):
                raise RuntimeError("inventory returned an error instead of a list")
            total = header_total if header_total is not None else total
            yield from rows
            seen += len(rows)
            offset += len(rows)
            if not rows or (total is not None and offset >= total) or (total is None and len(rows) < self.page_size):
                break
        if total is not None and seen != total:
            raise RuntimeError(f"inventory gave {seen} of {total} items")

    def devices(self) -> Iterable[Device]:
        for row in self._rows():
            hostname = (row.get("hostname") or "").strip()
            if not hostname or out_of_service(row):
                continue
            references = row.get("references") or {}
            yield Device(
                hostname=hostname.upper(),
                asset_tag=row.get("asset_tag") or "",
                serial=row.get("serial") or "",
                platform=PLATFORMS.get((row.get("platform") or "").strip().lower(), "other"),
                category=row.get("class_name") or "",
                location=row.get("location") or "",
                group=(row.get("fleet") or "").strip(),
                catalog=(row.get("catalog") or "").strip(),
                # Checking a device out leaves its status as it was, so a device on a stock
                # status is in service while it is out, as Snipe-IT reports it.
                deployed=bool(row.get("checked_out")) or row.get("status_stage") == "in_use",
                name=(row.get("name") or "").strip(),
                device_ids=tuple(
                    v.lower() for v in (references.get(s) for s in self.device_id_sources) if v
                ),
            )
