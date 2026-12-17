import json
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
func = pytest.importorskip("azure.functions")
jwt = pytest.importorskip("jwt")
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402

import embedded  # noqa: E402
from embedded.token import allowed  # noqa: E402

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
EMBED = {"origins": ["https://pages.example"], "clients": ["pages-client"], "scope": "Status.Read"}


def token(key=KEY, **changes):
    claims = {"iss": "https://login.microsoftonline.com/t/v2.0", "aud": "app", "tid": "t", "azp": "pages-client",
              "scp": "Status.Read", "oid": "person", "exp": time.time() + 600, **changes}
    return jwt.encode({k: v for k, v in claims.items() if v is not None}, key, algorithm="RS256")


def check(value):
    return allowed(value, "t", "app", EMBED, key=KEY.public_key())


def test_a_token_for_this_application_is_accepted():
    assert check(token())["oid"] == "person"
    assert check(token(scp="Other Status.Read"))


@pytest.mark.parametrize("changes", [
    {"aud": "another-app"}, {"tid": "other"}, {"iss": "https://login.microsoftonline.com/other/v2.0"},
    {"azp": "another-client"}, {"azp": None}, {"scp": "Status.ReadWrite"}, {"scp": None}, {"oid": None},
    {"exp": time.time() - 60}, {"exp": None}])
def test_any_other_token_is_refused(changes):
    with pytest.raises((jwt.PyJWTError, PermissionError)):
        check(token(**changes))


def test_a_token_signed_by_anyone_else_or_by_nobody_is_refused():
    with pytest.raises(jwt.PyJWTError):
        check(token(key=rsa.generate_private_key(public_exponent=65537, key_size=2048)))
    with pytest.raises(jwt.PyJWTError):
        check(jwt.encode({"aud": "app"}, None, algorithm="none"))


def call(monkeypatch, origin, body, site):
    monkeypatch.setenv("AZURE_CLIENT_ID", "app")
    monkeypatch.setattr(embedded, "config", lambda: site)
    monkeypatch.setattr(embedded, "answer", lambda headers: func.HttpResponse(json.dumps({"groups": []}), headers=headers))
    return embedded.main(func.HttpRequest("POST", "/api/embedded", headers={"Origin": origin}, body=body))


def test_the_route_answers_only_a_configured_page_with_a_good_token(monkeypatch):
    site = {"tenant": "t", "embed": EMBED}
    assert call(monkeypatch, "https://elsewhere.example", b"x", site).status_code == 403
    assert call(monkeypatch, "https://pages.example", b"x", {"tenant": "t"}).status_code == 403
    assert call(monkeypatch, "https://pages.example", b"", site).status_code == 401
    assert call(monkeypatch, "https://pages.example", b"not a token", site).status_code == 401
    monkeypatch.setattr(embedded, "allowed", lambda *a: {})
    good = call(monkeypatch, "https://pages.example", b"token", site)
    assert good.status_code == 200
    assert good.headers["Access-Control-Allow-Origin"] == "https://pages.example"
