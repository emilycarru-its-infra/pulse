"""POST /api/embedded: the service list for a page on another site, such as a SharePoint web part.

That page cannot use this site's sign-in: browsers withhold the cookies of a site shown inside
another. It sends an Entra access token for this site's own application instead, as the whole
request body, because Static Web Apps replaces the Authorization header and a plain-text POST
needs no CORS preflight. The route is open in staticwebapp.config.json; this check is its sign-in.
"""

import logging
import os

import azure.functions as func

from services import answer, config

from .token import allowed


def main(req: func.HttpRequest) -> func.HttpResponse:
    site = config()
    embed = site.get("embed") or {}
    origin = req.headers.get("Origin", "")
    if origin not in embed.get("origins", []):
        return func.HttpResponse(status_code=403)
    headers = {"Access-Control-Allow-Origin": origin, "Vary": "Origin", "Cache-Control": "no-store"}
    try:
        token = req.get_body()[:16_000].decode("ascii").strip()
        allowed(token, site["tenant"], os.environ["AZURE_CLIENT_ID"], embed)
    except Exception as error:
        logging.warning("An embedded request was refused: %s", type(error).__name__)
        return func.HttpResponse(status_code=401, headers=headers)
    return answer(headers)
