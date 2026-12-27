"""The browser sign-in flow (authorization code + PKCE) against the live Keycloak.

Simulates what keycloak-js does in the browser, then calls the gateway with the token.
Needs Keycloak running:  uv run python -m scripts.keycloak_bootstrap up
"""

import base64
import hashlib
import re
import secrets
from html import unescape
from urllib.parse import parse_qs, urlencode, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient

from common.config import get_settings
from scripts.keycloak_bootstrap import TEST_USERS, get_or_create_secret

pytestmark = [pytest.mark.azure, pytest.mark.security]

CLIENT = "secure-rag-web"
REDIRECT = "http://localhost:5173/"


@pytest.fixture(scope="module")
def issuer():
    s = get_settings()
    try:
        httpx.get(f"{s.oidc_issuer}/.well-known/openid-configuration", timeout=3).raise_for_status()
    except httpx.HTTPError:
        pytest.skip("Keycloak not running")
    return s.oidc_issuer


def pkce_pair():
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode()).digest()
    return verifier, base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def authorize(http, issuer, **params):
    q = {"client_id": CLIENT, "redirect_uri": REDIRECT, "response_type": "code",
         "scope": "openid", "state": secrets.token_urlsafe(8), **params}  # fmt: skip
    return http.get(f"{issuer}/protocol/openid-connect/auth?{urlencode(q)}")


def browser_login(issuer, username):
    verifier, challenge = pkce_pair()
    with httpx.Client(follow_redirects=False, timeout=10) as http:
        page = authorize(http, issuer, code_challenge=challenge, code_challenge_method="S256")
        assert page.status_code == 200, page.text[:300]
        action = unescape(re.search(r'<form[^>]+action="([^"]+)"', page.text).group(1))
        password = get_or_create_secret(TEST_USERS[username])
        # Keycloak marks its login cookies Secure. Browsers still send them to
        # http://localhost (a secure context); httpx does not, so forward them as a browser would.
        cookie = "; ".join(f"{k}={v}" for k, v in page.cookies.items())
        r = http.post(action, data={"username": username, "password": password},
                      headers={"Cookie": cookie})  # fmt: skip
        assert r.status_code == 302, "login should redirect back to the frontend"
        location = r.headers["location"]
        assert location.startswith(REDIRECT), location
        code = parse_qs(urlparse(location).query)["code"][0]
        tokens = http.post(f"{issuer}/protocol/openid-connect/token", data={
            "grant_type": "authorization_code", "client_id": CLIENT, "code": code,
            "redirect_uri": REDIRECT, "code_verifier": verifier,
        })  # fmt: skip
        tokens.raise_for_status()
        return tokens.json()["access_token"]


def test_pkce_login_gives_a_token_the_gateway_accepts(issuer, tmp_path):
    from gateway.app import create_app
    from gateway.audit import AuditLog

    token = browser_login(issuer, "hr.officer")
    client = TestClient(create_app(audit=AuditLog(tmp_path)))
    me = client.get("/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200, me.text
    assert me.json()["roles"] == ["ALL_STAFF", "HR", "UPLOADER"]
    assert me.json()["can_upload_to"] == ["all_staff", "hr"]


def test_login_without_pkce_is_refused(issuer):
    with httpx.Client(follow_redirects=False, timeout=10) as http:
        r = authorize(http, issuer)  # no code_challenge
    # Keycloak redirects back with an error instead of showing the login page
    assert r.status_code == 302 and "error=" in r.headers["location"], r.status_code


def test_redirect_to_a_foreign_site_is_refused(issuer):
    _, challenge = pkce_pair()
    with httpx.Client(follow_redirects=False, timeout=10) as http:
        r = authorize(http, issuer, redirect_uri="https://evil.example/callback",
                      code_challenge=challenge, code_challenge_method="S256")  # fmt: skip
    assert r.status_code == 400, "invalid redirect_uri must not redirect anywhere"
    assert "evil.example" not in r.headers.get("location", "")


def test_password_grant_is_disabled_for_the_web_client(issuer):
    r = httpx.post(f"{issuer}/protocol/openid-connect/token", data={
        "grant_type": "password", "client_id": CLIENT, "username": "hr.officer",
        "password": get_or_create_secret(TEST_USERS["hr.officer"]),
    }, timeout=10)  # fmt: skip
    assert r.status_code in (400, 401) and "access_token" not in r.text
