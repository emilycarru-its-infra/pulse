"""Check an Entra access token for this site's application."""

import functools

import jwt

LOGIN = "https://login.microsoftonline.com"


@functools.lru_cache(maxsize=1)
def _keys(tenant: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(f"{LOGIN}/{tenant}/discovery/v2.0/keys", lifespan=3600, timeout=10)


def allowed(token: str, tenant: str, audience: str, embed: dict, key=None) -> dict:
    """The token's claims. Raises unless Entra signed it for this tenant and application, for a
    person (the scope), through one of the configured clients, and it has not expired. Who may get
    such a token is the application's user assignment in Entra."""
    if key is None:
        key = _keys(tenant).get_signing_key_from_jwt(token).key
    claims = jwt.decode(token, key, algorithms=["RS256"], audience=audience, issuer=f"{LOGIN}/{tenant}/v2.0",
                        options={"require": ["exp", "iss", "aud", "tid", "azp", "scp", "oid"]})
    if claims["tid"] != tenant or claims["azp"] not in embed["clients"] or embed["scope"] not in claims["scp"].split():
        raise PermissionError("The token is not for this use")
    return claims
