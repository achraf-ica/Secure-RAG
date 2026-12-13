"""Start local Keycloak and set the test users' passwords from Azure Key Vault.

    uv run python -m scripts.keycloak_bootstrap up      # start + set passwords + verify
    uv run python -m scripts.keycloak_bootstrap verify  # just check tokens/claims
    uv run python -m scripts.keycloak_bootstrap down
    uv run python -m scripts.keycloak_bootstrap reset   # down + delete Keycloak's data volume

Passwords are never printed, written to disk or passed on a command line.
Missing secrets are generated once and stored in Key Vault (needs Key Vault Secrets Officer).
"""

from __future__ import annotations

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

COMPOSE_FILE = REPO_ROOT / "infra" / "keycloak" / "docker-compose.yml"
ADMIN_KV_SECRET_NAME = "keycloak-admin-password"  # noqa: S105 (a Key Vault secret *name*)
# username -> Key Vault secret name
TEST_USERS = {
    "tech.engineer": "kc-user-tech-engineer",
    "hr.officer": "kc-user-hr-officer",
    "ceo": "kc-user-ceo",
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
        set_user_passwords(base, realm, admin_token(base, admin_pw))
    verify()


if __name__ == "__main__":
    main()
