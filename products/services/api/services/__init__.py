"""GET /api/services: every service and its current status, read from the site's workbook.

Runs as a Static Web Apps managed function, which has no managed identity, so it signs in to
Graph with the site's own sign-in application. Sign-in to this route is the site's
staticwebapp.config.json, not this function.
"""

import json
import logging
from pathlib import Path

import azure.functions as func

from .source import Source

CONFIG = Path(__file__).resolve().parent.parent / "services.json"
_source = None


def config() -> dict:
    return json.loads(CONFIG.read_text(encoding="utf-8"))


def answer(headers: dict | None = None) -> func.HttpResponse:
    """The current list, or a 503 when it has never been read."""
    global _source
    try:
        if _source is None:
            _source = Source(config())
        body, code = _source.read(), 200
    except Exception:
        # The reason can name the workbook, so it goes to the log and not to the page.
        logging.exception("The service list could not be read")
        body, code = {"error": "unavailable"}, 503
    return func.HttpResponse(json.dumps(body, ensure_ascii=False), status_code=code,
                             mimetype="application/json", headers={"Cache-Control": "no-store", **(headers or {})})


def main(req: func.HttpRequest) -> func.HttpResponse:
    return answer()
