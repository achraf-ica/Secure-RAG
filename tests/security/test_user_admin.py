"""User administration: who may do it, what it can never do, and that it cuts access at once."""

import json
import time
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from gateway.app import create_app
from gateway.audit import AuditLog
from gateway.auth import TokenVerifier
from gateway.rate_limit import RateLimiter
from gateway.users import KeycloakUsers, SessionRevocations
from tests.conftest import AUDIENCE, ISSUER, FakeJWKS, make_token

pytestmark = pytest.mark.security

ADMIN_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
HR_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
ROBOT_ID = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
ROLES = ["ALL_STAFF", "HR", "TECH", "EXECUTIVE", "UPLOADER", "ADMIN"]
PROFILE = {"first_name": "New", "last_name": "Person", "email": "new@example.com"}


class FakeKeycloak:
    """Just enough of the Admin API, behind a real httpx client."""

    def __init__(self):
        self.users = {
            ADMIN_ID: self._user(ADMIN_ID, "platform.admin", ["ADMIN"]),
            HR_ID: self._user(HR_ID, "hr.officer", ["ALL_STAFF", "HR", "UPLOADER", "other-app"]),
            ROBOT_ID: {**self._user(ROBOT_ID, "service-account-x", []),
                       "serviceAccountClientId": "secure-rag-gateway"},
        }  # fmt: skip
        self.calls, self.fail = [], None

    def _user(self, uid, name, roles):
        return {"id": uid, "username": name, "firstName": "F", "lastName": "L",
                "email": f"{name}@example.com", "enabled": True, "requiredActions": [],
                 "_roles": set(roles)}  # fmt: skip

    def __call__(self, request):
        path, method = request.url.path, request.method
        if path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "t", "expires_in": 60})
        path = path.split("/realms/secure-rag")[1]
        body = json.loads(request.content) if request.content else None
        self.calls.append((method, path, body))
        if self.fail and self.fail in path and method != "GET":
            return httpx.Response(500)
        if path == "/clients":
            return httpx.Response(200, json=[{"id": "api"}])
        if path == "/users" and method == "GET":
            return httpx.Response(200, json=[self._public(u) for u in self.users.values()])
        if path == "/users":
            if body["username"] in {u["username"] for u in self.users.values()}:
                return httpx.Response(409)
            uid = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
            self.users[uid] = {**body, "id": uid, "_roles": set()}
            return httpx.Response(201, headers={"location": f"http://kc/users/{uid}"})
        uid, _, rest = path.removeprefix("/users/").partition("/")
        if uid not in self.users:
            return httpx.Response(404)
        user = self.users[uid]
        if rest.startswith("role-mappings"):
            if rest.endswith("available"):
                names = set(ROLES) - user["_roles"]
            elif method == "GET":
                names = user["_roles"]
            else:
                given = {r["name"] for r in body}
                user["_roles"] = user["_roles"] | given if method == "POST" else (
                    user["_roles"] - given)  # fmt: skip
                return httpx.Response(204)
            return httpx.Response(200, json=[{"id": n, "name": n} for n in sorted(names)])
        if rest == "reset-password":
            user["requiredActions"] = ["UPDATE_PASSWORD"] if body["temporary"] else []
            return httpx.Response(204)
        if rest == "logout":
            return httpx.Response(204)
        if method == "GET":
            return httpx.Response(200, json=self._public(user))
        if method == "DELETE":
            del self.users[uid]
        else:
            user.update(body)
        return httpx.Response(204)

    @staticmethod
    def _public(user):
        return {k: v for k, v in user.items() if k not in ("_roles", "credentials")}


@pytest.fixture
def env(tmp_path, settings_c):
    kc = FakeKeycloak()
    audit = AuditLog(tmp_path)

    def app():
        return TestClient(create_app(
            settings=settings_c,
            verifier=TokenVerifier(ISSUER, AUDIENCE, jwks_client=FakeJWKS()),
            rate_limiter=RateLimiter(limit=100), audit=audit,
            users=KeycloakUsers(settings_c, secret_fn=lambda: "s",
                                transport=httpx.MockTransport(kc)),
        ))  # fmt: skip

    return SimpleNamespace(kc=kc, audit=audit, new_app=app, client=app(), logs=tmp_path)


def auth(roles=("ADMIN",), sub=ADMIN_ID, **claims):
    return {"Authorization": f"Bearer {make_token(roles=roles, sub=sub, **claims)}"}


def post(env, path, body=None, **who):
    return env.client.post(f"/admin/users{path}", json=body, headers=auth(**who))


def test_list_hides_technical_accounts_and_foreign_roles(env):
    users = env.client.get("/admin/users", headers=auth()).json()
    assert [u["username"] for u in users] == ["hr.officer", "platform.admin"]
    assert users[0]["roles"] == ["ALL_STAFF", "HR", "UPLOADER"]


def test_created_user_gets_roles_and_a_one_time_password(env):
    r = post(env, "", {**PROFILE, "username": "new.person", "roles": ["ALL_STAFF", "TECH"]})
    assert r.status_code == 201 and r.headers["cache-control"] == "no-store"
    assert r.json()["user"]["roles"] == ["ALL_STAFF", "TECH"]
    password = r.json()["temporary_password"]
    sent = next(b for m, p, b in env.kc.calls if (m, p) == ("POST", "/users"))
    assert sent["credentials"] == [{"type": "password", "value": password, "temporary": True}]
    assert len(password) >= 20
    logs = "".join(f.read_text() for f in env.logs.glob("*.jsonl"))
    assert password not in logs and '"created"' in logs


def test_failed_creation_leaves_no_account_behind(env):
    env.kc.fail = "role-mappings"
    r = post(env, "", {**PROFILE, "username": "new.person", "roles": ["HR"]})
    assert r.status_code == 502 and len(env.kc.users) == 3


@pytest.mark.parametrize("bad", [
    {"roles": ["ADMIN", "HR"]},
    {"roles": ["ADMIN", "UPLOADER"]},
    {"roles": ["realm-admin"]},
    {"roles": []},
    {"username": "../clients"},
    {"username": "Ab"},
    {"email": "not-an-email"},
    {"first_name": "<b>x</b>"},
    {"enabled": True},
    {"password": "chosen-by-admin"},
])  # fmt: skip
def test_invalid_accounts_are_refused_before_keycloak(env, bad):
    body = {**PROFILE, "username": "new.person", "roles": ["ALL_STAFF"], **bad}
    assert post(env, "", body).status_code == 422
    assert env.kc.calls == []


def test_username_in_use_is_a_conflict(env):
    body = {**PROFILE, "username": "hr.officer", "roles": ["ALL_STAFF"]}
    assert post(env, "", body).status_code == 409


def test_update_changes_profile_and_app_roles_only(env):
    r = post(env, f"/{HR_ID}", {**PROFILE, "roles": ["ALL_STAFF", "TECH"]})
    assert r.status_code == 200 and r.json()["email"] == "new@example.com"
    assert env.kc.users[HR_ID]["_roles"] == {"ALL_STAFF", "TECH", "other-app"}


@pytest.mark.parametrize("action", ["", "/quarantine", "/restore", "/delete"])
def test_admin_cannot_act_on_their_own_account(env, action):
    body = {**PROFILE, "roles": ["ALL_STAFF", "HR"]} if action == "" else None
    assert post(env, f"/{ADMIN_ID}{action}", body).status_code == 403
    assert env.kc.calls == [], "one administrator always remains"


@pytest.mark.parametrize("action", ["/quarantine", "/restore", "/delete"])
def test_technical_and_unknown_accounts_are_not_found(env, action):
    for uid in (ROBOT_ID, "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"):
        assert post(env, f"/{uid}{action}").status_code == 404
    assert ROBOT_ID in env.kc.users and env.kc.users[ROBOT_ID]["enabled"]


def test_user_id_cannot_address_other_keycloak_paths(env):
    r = post(env, "/..%2Fclients/delete")
    assert r.status_code in (404, 422) and env.kc.calls == []


@pytest.mark.parametrize("action", ["", "/quarantine", "/delete"])
def test_existing_tokens_stop_working_at_once(env, action):
    hr = auth(roles=("ALL_STAFF", "HR", "UPLOADER"), sub=HR_ID)
    assert env.client.get("/me", headers=hr).status_code == 200
    body = {**PROFILE, "roles": ["ALL_STAFF"]} if action == "" else None
    assert post(env, f"/{HR_ID}{action}", body).status_code == 200
    assert env.client.get("/me", headers=hr).status_code == 401
    assert env.new_app().get("/me", headers=hr).status_code == 401, "also after a restart"
    later = auth(roles=("ALL_STAFF",), sub=HR_ID, iat=int(time.time()) + 5)
    assert env.client.get("/me", headers=later).status_code == 200, "a new sign-in works"
    assert env.client.get("/me", headers=auth()).status_code == 200, "others are unaffected"


def test_quarantine_disables_ends_sessions_and_keeps_the_account(env):
    assert post(env, f"/{HR_ID}/quarantine").json()["enabled"] is False
    assert ("POST", f"/users/{HR_ID}/logout", None) in env.kc.calls
    assert env.kc.users[HR_ID]["_roles"] >= {"HR"}
    event = env.audit.read(limit=1)[0]
    assert (event["action"], event["status"], event["target"]) == (
        "users", "quarantined", "hr.officer")  # fmt: skip


def test_tokens_are_cut_even_if_ending_the_session_fails(env):
    hr = auth(roles=("ALL_STAFF", "HR"), sub=HR_ID)
    env.kc.fail = "logout"
    assert post(env, f"/{HR_ID}/quarantine").status_code == 502
    assert env.kc.users[HR_ID]["enabled"] is False
    assert env.client.get("/me", headers=hr).status_code == 401


def test_restore_always_replaces_the_password(env):
    post(env, f"/{HR_ID}/quarantine")
    r = post(env, f"/{HR_ID}/restore")
    assert r.json()["user"]["enabled"] is True and r.headers["cache-control"] == "no-store"
    paths = [p for m, p, _ in env.kc.calls if m == "PUT"]
    reset = [b for _, p, b in env.kc.calls if p.endswith("reset-password")]
    assert reset == [{"type": "password", "value": r.json()["temporary_password"],
                      "temporary": True}]  # fmt: skip
    assert paths[-2].endswith("reset-password"), "password replaced before access returns"
    assert env.kc.users[HR_ID]["requiredActions"] == ["UPDATE_PASSWORD"], "one-time password"


def test_delete_removes_the_account(env):
    assert post(env, f"/{HR_ID}/delete").json()["username"] == "hr.officer"
    assert HR_ID not in env.kc.users


def test_old_revocations_are_forgotten():
    now = [1000.0]
    r = SessionRevocations(clock=lambda: now[0])
    r.revoke("a")
    assert r.is_revoked("a", 1000) and not r.is_revoked("a", 1001)
    now[0] += r.KEEP_SECONDS
    r.revoke("b")
    assert not r.is_revoked("a", 0) and r.is_revoked("b", 0)
