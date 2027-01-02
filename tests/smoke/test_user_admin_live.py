"""User administration against the REAL Keycloak, with a throwaway user.

Needs Keycloak running:  uv run python -m scripts.keycloak_bootstrap up
    uv run pytest -m azure tests/smoke/test_user_admin_live.py -v
"""

import time

import httpx
import pytest
from fastapi.testclient import TestClient

from common.config import get_settings
from gateway.app import create_app
from gateway.audit import AuditLog
from scripts.keycloak_bootstrap import (
    ADMIN_KV_SECRET_NAME,
    TEST_CLIENT,
    admin_token,
    get_or_create_secret,
    user_token,
)

pytestmark = [pytest.mark.azure, pytest.mark.security]


def sign_in(s, username, password):
    return httpx.post(f"{s.oidc_issuer}/protocol/openid-connect/token", data={
        "grant_type": "password", "client_id": TEST_CLIENT, "username": username,
        "password": password,
    })  # fmt: skip


def as_keycloak_admin(s, method, path, body):
    """Stands in for what the user does on Keycloak's own pages."""
    master = admin_token(s.keycloak_url, get_or_create_secret(ADMIN_KV_SECRET_NAME))
    httpx.request(
        method, f"{s.keycloak_url}/admin/realms/secure-rag{path}", json=body,
        headers={"Authorization": f"Bearer {master}"},
    ).raise_for_status()  # fmt: skip


def test_account_lifecycle(tmp_path):
    s = get_settings()
    try:
        httpx.get(f"{s.oidc_issuer}/.well-known/openid-configuration", timeout=3).raise_for_status()
    except httpx.HTTPError:
        pytest.skip("Keycloak not running (python -m scripts.keycloak_bootstrap up)")
    client = TestClient(create_app(settings=s, audit=AuditLog(tmp_path)))
    admin = {"Authorization": f"Bearer {user_token('platform.admin')}"}
    name = f"live.test.{int(time.time())}"
    profile = {"first_name": "Live", "last_name": "Test", "email": f"{name}@example.com"}

    r = client.post("/admin/users", headers=admin,
                    json={**profile, "username": name, "roles": ["ALL_STAFF", "HR"]})  # fmt: skip
    assert r.status_code == 201, r.text
    uid, one_time = r.json()["user"]["id"], r.json()["temporary_password"]
    try:
        refused = sign_in(s, name, one_time)
        assert refused.status_code == 400 and "not fully set up" in refused.text, (
            "the one-time password must be replaced first"
        )
        own = "a-long-test-password-1"
        as_keycloak_admin(s, "PUT", f"/users/{uid}/reset-password",
                          {"type": "password", "value": own, "temporary": False})  # fmt: skip
        session = sign_in(s, name, own).json()
        me = {"Authorization": f"Bearer {session['access_token']}"}
        assert client.get("/me", headers=me).json()["roles"] == ["ALL_STAFF", "HR"]
        assert client.get("/admin/users", headers=me).status_code == 403

        r = client.post(f"/admin/users/{uid}", headers=admin,
                        json={**profile, "roles": ["ALL_STAFF", "TECH"]})  # fmt: skip
        assert r.status_code == 200 and r.json()["roles"] == ["ALL_STAFF", "TECH"]
        assert client.get("/me", headers=me).status_code == 401, "old roles end at once"
        time.sleep(1.1)  # token times have one-second resolution
        session = sign_in(s, name, own).json()
        me = {"Authorization": f"Bearer {session['access_token']}"}
        assert client.get("/me", headers=me).json()["roles"] == ["ALL_STAFF", "TECH"]

        r = client.post(f"/admin/users/{uid}/quarantine", headers=admin)
        assert r.status_code == 200 and r.json()["enabled"] is False
        assert client.get("/me", headers=me).status_code == 401, "stolen token is useless"
        assert sign_in(s, name, own).status_code == 400, "cannot sign in"
        refreshed = httpx.post(f"{s.oidc_issuer}/protocol/openid-connect/token", data={
            "grant_type": "refresh_token", "client_id": TEST_CLIENT,
            "refresh_token": session["refresh_token"],
        })  # fmt: skip
        assert refreshed.status_code == 400, "cannot renew the session"

        r = client.post(f"/admin/users/{uid}/restore", headers=admin)
        assert r.status_code == 200 and r.json()["user"]["enabled"] is True
        renewed = r.json()["temporary_password"]
        refused = sign_in(s, name, renewed)
        assert "not fully set up" in refused.text, "must be replaced first"
        # Lift that requirement to see which password Keycloak really accepts.
        kc_profile = {"username": name, "firstName": "Live", "lastName": "Test",
                      "email": profile["email"], "enabled": True}  # fmt: skip
        as_keycloak_admin(s, "PUT", f"/users/{uid}", {**kc_profile, "requiredActions": []})
        refused = sign_in(s, name, own)
        assert "Invalid user credentials" in refused.text, "the old password is gone"
        assert sign_in(s, name, renewed).status_code == 200, "the new one works"

        listed = client.get("/admin/users", headers=admin).json()
        assert {name, "hr.officer", "platform.admin"} <= {u["username"] for u in listed}
        assert not any(u["username"].startswith("service-account") for u in listed)
    finally:
        r = client.post(f"/admin/users/{uid}/delete", headers=admin)
    assert r.status_code == 200
    assert name not in {u["username"] for u in client.get("/admin/users", headers=admin).json()}
