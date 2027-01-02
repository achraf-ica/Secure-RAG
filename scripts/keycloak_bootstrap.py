"""Start local Keycloak and set the test users' passwords from Azure Key Vault.

    uv run python -m scripts.keycloak_bootstrap up      # start + set passwords + verify
    uv run python -m scripts.keycloak_bootstrap verify  # just check tokens/claims
    uv run python -m scripts.keycloak_bootstrap password hr.officer  # copy to the clipboard
    uv run python -m scripts.keycloak_bootstrap down
    uv run python -m scripts.keycloak_bootstrap reset   # down + delete Keycloak's data volume

Passwords are never printed, written to disk or passed on a command line.
Missing secrets are generated once and stored in Key Vault (needs Key Vault Secrets Officer).
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import subprocess
import sys
import time

import httpx
import jwt
from azure.core.exceptions import ResourceNotFoundError

from common.azure_clients import key_vault_client
from common.config import REPO_ROOT, get_settings
from gateway.users import API_CLIENT, GATEWAY_CLIENT, GATEWAY_KV_NAME

COMPOSE_FILE = REPO_ROOT / "infra" / "keycloak" / "docker-compose.yml"
REALM_FILE = REPO_ROOT / "infra" / "keycloak" / "realm-secure-rag.json"
# All the gateway may do in Keycloak: manage this realm's users (and find the API client).
GATEWAY_RIGHTS = ("manage-users", "view-users", "view-clients")
ADMIN_API_SCOPE = "kc-admin-api"
ADMIN_KV_SECRET_NAME = "keycloak-admin-password"  # noqa: S105 (a Key Vault secret *name*)
# username -> Key Vault secret name
TEST_USERS = {
    "tech.engineer": "kc-user-tech-engineer",
    "hr.officer": "kc-user-hr-officer",
    "ceo": "kc-user-ceo",
    "platform.admin": "kc-user-platform-admin",
}
TEST_CLIENT = "secure-rag-cli"


def get_or_create_secret(name: str) -> str:
    kv = key_vault_client()
    try:
        return kv.get_secret(name).value
    except ResourceNotFoundError:
        value = secrets.token_urlsafe(24)
        kv.set_secret(name, value)
        print(f"created Key Vault secret {name}")
        return value


def copy_password(username: str) -> None:
    """Put a test user's password on the clipboard without showing it."""
    if username not in TEST_USERS:
        sys.exit(f"unknown user {username!r}; choose one of: {', '.join(TEST_USERS)}")
    clip = shutil.which("clip.exe")
    if not clip:
        sys.exit("clip.exe not found: this command needs WSL on Windows")
    password = key_vault_client().get_secret(TEST_USERS[username]).value
    subprocess.run([clip], input=password, text=True, check=True)  # noqa: S603
    print(f"password for {username} copied to the clipboard")


def compose(*args: str, env: dict[str, str] | None = None, capture: bool = False) -> str:
    docker = shutil.which("docker")
    if not docker:
        sys.exit("docker not found: enable Docker Desktop's WSL integration for this distro")
    cmd = [docker, "compose", "-f", str(COMPOSE_FILE), *args]
    # The compose file requires the admin password, even for ps/down/logs. Those commands
    # never create a container, so a placeholder is safe; `up` always passes the real one.
    full_env = {
        "KC_BOOTSTRAP_ADMIN_PASSWORD": "unused-by-this-command",
        **os.environ,
        **(env or {}),
    }
    result = subprocess.run(  # noqa: S603
        cmd, check=True, env=full_env, capture_output=capture, text=True
    )
    return result.stdout if capture else ""


def wait_ready(base: str, realm: str, timeout: float = 180) -> None:
    url = f"{base}/realms/{realm}/.well-known/openid-configuration"
    deadline = time.monotonic() + timeout
    print("waiting for Keycloak", end="", flush=True)
    while time.monotonic() < deadline:
        try:
            if httpx.get(url, timeout=5).status_code == 200:
                print(" ready")
                return
        except httpx.TransportError:
            pass
        if compose("ps", "--status", "exited", "--quiet", capture=True).strip():
            print()
            sys.exit(
                "Keycloak container exited; see: "
                f"docker compose -f {COMPOSE_FILE.relative_to(REPO_ROOT)} logs keycloak"
            )
        print(".", end="", flush=True)
        time.sleep(3)
    print()
    sys.exit(f"Keycloak not ready after {timeout:.0f}s ({url})")


def admin_token(base: str, admin_password: str) -> str:
    r = httpx.post(
        f"{base}/realms/master/protocol/openid-connect/token",
        data={
            "grant_type": "password",
            "client_id": "admin-cli",
            "username": "admin",
            "password": admin_password,
        },
    )
    r.raise_for_status()
    return r.json()["access_token"]


def sync_realm(base: str, realm: str, token: str) -> None:
    """Add what the realm file has and a running Keycloak lacks (clients, roles, users).

    Keycloak imports the file only when the realm does not exist yet. This adds what is
    missing and never changes or removes anything, so no `reset` is needed.
    """
    wanted = json.loads(REALM_FILE.read_text(encoding="utf-8"))
    with httpx.Client(
        base_url=f"{base}/admin/realms/{realm}", headers={"Authorization": f"Bearer {token}"}
    ) as kc:

        def get(path: str, **params):
            r = kc.get(path, params=params)
            r.raise_for_status()
            return r.json()

        client_id = get("/clients", clientId=API_CLIENT)[0]["id"]
        existing = {r["name"] for r in get(f"/clients/{client_id}/roles")}
        for role in wanted["roles"]["client"][API_CLIENT]:
            if role["name"] not in existing:
                kc.post(f"/clients/{client_id}/roles", json=role).raise_for_status()
                print(f"added role {role['name']}")
        roles = {r["name"]: r for r in get(f"/clients/{client_id}/roles")}
        for user in wanted["users"]:
            if get("/users", username=user["username"], exact="true"):
                continue
            profile = {k: v for k, v in user.items() if k != "clientRoles"}
            kc.post("/users", json=profile).raise_for_status()
            user_id = get("/users", username=user["username"], exact="true")[0]["id"]
            kc.post(
                f"/users/{user_id}/role-mappings/clients/{client_id}",
                json=[roles[name] for name in user["clientRoles"][API_CLIENT]],
            ).raise_for_status()
            print(f"added user {user['username']}")

        if not get("").get("passwordPolicy"):
            kc.put("", json={"passwordPolicy": wanted["passwordPolicy"]}).raise_for_status()
            print("added password policy")
        for client in wanted["clients"]:
            if not get("/clients", clientId=client["clientId"]):
                kc.post("/clients", json=client).raise_for_status()
                print(f"added client {client['clientId']}")
        connect_gateway(kc, get)


def connect_gateway(kc: httpx.Client, get) -> None:
    """Give the gateway's service account its secret (from Key Vault) and its few rights."""
    client = get("/clients", clientId=GATEWAY_CLIENT)[0]
    client["secret"] = get_or_create_secret(GATEWAY_KV_NAME)
    kc.put(f"/clients/{client['id']}", json=client).raise_for_status()
    account = get(f"/clients/{client['id']}/service-account-user")["id"]
    management = get("/clients", clientId="realm-management")[0]["id"]
    rights = [r for r in get(f"/clients/{management}/roles") if r["name"] in GATEWAY_RIGHTS]
    path = f"/users/{account}/role-mappings/clients/{management}"
    kc.post(path, json=rights).raise_for_status()
    # Recent Keycloak versions accept Admin API calls only from tokens made for that API.
    for scope in get("/client-scopes"):
        if scope["name"] == ADMIN_API_SCOPE:
            kc.put(
                f"/clients/{client['id']}/default-client-scopes/{scope['id']}"
            ).raise_for_status()


def set_user_passwords(base: str, realm: str, token: str) -> None:
    headers = {"Authorization": f"Bearer {token}"}
    for username, secret_name in TEST_USERS.items():
        users = httpx.get(
            f"{base}/admin/realms/{realm}/users",
            params={"username": username, "exact": "true"},
            headers=headers,
        ).json()
        if not users:
            sys.exit(f"user {username} missing from realm {realm}")
        r = httpx.put(
            f"{base}/admin/realms/{realm}/users/{users[0]['id']}/reset-password",
            json={
                "type": "password",
                "value": get_or_create_secret(secret_name),
                "temporary": False,
            },
            headers=headers,
        )
        r.raise_for_status()
        print(f"password set for {username}")


def user_token(username: str) -> str:
    """Access token for a test user (evaluation only)."""
    s = get_settings()
    r = httpx.post(
        f"{s.oidc_issuer}/protocol/openid-connect/token",
        data={
            "grant_type": "password",
            "client_id": TEST_CLIENT,
            "username": username,
            "password": get_or_create_secret(TEST_USERS[username]),
        },
    )
    r.raise_for_status()
    return r.json()["access_token"]


def verify() -> None:
    s = get_settings()
    for username in TEST_USERS:
        claims = jwt.decode(user_token(username), options={"verify_signature": False})
        aud = claims.get("aud")
        aud = aud if isinstance(aud, list) else [aud]
        ok = s.oidc_audience in aud and claims.get("iss") == s.oidc_issuer
        print(f"{username:14} roles={sorted(claims.get('roles', []))} aud_ok={ok}")
        if not ok:
            sys.exit("token audience/issuer mismatch: check the realm mappers and .env")


def main() -> None:
    action = sys.argv[1] if len(sys.argv) > 1 else "up"
    if action == "password":
        copy_password(sys.argv[2] if len(sys.argv) > 2 else "")
        return
    s = get_settings()
    base, realm = s.keycloak_url, s.oidc_issuer.rstrip("/").rsplit("/", 1)[-1]
    if action == "down":
        compose("down")
        return
    if action == "reset":  # also deletes Keycloak's database volume
        compose("down", "-v")
        return
    if action == "up":
        admin_pw = get_or_create_secret(ADMIN_KV_SECRET_NAME)
        compose("up", "-d", env={"KC_BOOTSTRAP_ADMIN_PASSWORD": admin_pw})
        wait_ready(base, realm)
        token = admin_token(base, admin_pw)
        sync_realm(base, realm, token)
        set_user_passwords(base, realm, token)
    verify()


if __name__ == "__main__":
    main()
