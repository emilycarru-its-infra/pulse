"""Pull governed measurements with an explicitly selected managed identity.

No local-user credential fallback, source connections, redirects or health writes.
Configuration is server-owned. Missing URL leaves the reader disabled.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from . import consumables, live


class ReaderRefused(RuntimeError):
    pass


@dataclass(frozen=True)
class Config:
    url: str
    scope: str
    client_id: str
    purpose: str
    purpose_header: str

    @classmethod
    def from_environment(cls):
        url = os.environ.get("PULSE_CONSUMABLES_URL", "").strip()
        if not url:
            return None
        scope = os.environ.get("PULSE_CONSUMABLES_SCOPE", "").strip()
        client = os.environ.get("PULSE_CONSUMABLES_CLIENT_ID", "").strip()
        purpose = os.environ.get("PULSE_CONSUMABLES_PURPOSE", "").strip()
        header = os.environ.get(
            "PULSE_CONSUMABLES_PURPOSE_HEADER", "X-Data-Purpose"
        ).strip()
        parsed = urlsplit(url)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or not scope.endswith("/.default")
            or len(scope) > 300
            or not re.fullmatch(r"[0-9a-fA-F-]{36}", client)
            or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,160}", purpose)
            or not re.fullmatch(r"[a-zA-Z0-9-]{1,80}", header)
            or header.lower() in {"authorization", "host", "accept", "content-length"}
        ):
            raise ReaderRefused("invalid consumables reader configuration")
        return cls(url, scope, client, purpose, header)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ReaderRefused("consumables endpoint redirected")


def fetch(config: Config, *, credential=None, opener=None, now=None):
    owned = credential is None
    if owned:
        from azure.identity import ManagedIdentityCredential

        credential = ManagedIdentityCredential(client_id=config.client_id)
    try:
        token = credential.get_token(config.scope).token
        request = Request(
            config.url,
            headers={
                "Authorization": "Bearer " + token,
                "Accept": "application/vnd.pulse.printer-consumables+json",
                config.purpose_header: config.purpose,
            },
        )
        with (opener or build_opener(NoRedirect())).open(
            request, timeout=20
        ) as response:
            if response.headers.get_content_type() != "application/json":
                raise ReaderRefused("invalid consumables response type")
            data = response.read(live.MAX_BODY + 1)
        if len(data) > live.MAX_BODY:
            raise ReaderRefused("consumables response exceeds bound")
        return consumables.parse_push(json.loads(data), now)
    finally:
        if owned:
            credential.close()


def refresh(store, matcher, config: Config, **transport):
    # Validate the complete response before any write. An API failure preserves
    # previous groups and their source clocks; it cannot clear them or renew them.
    entries = fetch(config, **transport)
    return consumables.record_push(store, matcher, entries)
