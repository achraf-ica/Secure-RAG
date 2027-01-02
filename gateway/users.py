"""User administration through Keycloak's Admin API (gateway /admin/users routes).

The gateway signs in as the service account of the `secure-rag-gateway` client, which may
manage users of this realm and nothing else (no realm settings, no clients). Its secret lives
in Key Vault and is fetched at runtime. Only the app roles of `secure-rag-api` are ever
assigned. Passwords are returned once to the caller and never stored or logged.
"""

from __future__ import annotations

import secrets
import threading
import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime

import httpx

from common import azure_clients
from common.config import Settings
from common.roles import KNOWN_ROLES
from gateway.audit import AuditLog

GATEWAY_CLIENT = "secure-rag-gateway"
GATEWAY_KV_NAME = "kc-gateway-client"
API_CLIENT = "secure-rag-api"
MAX_USERS = 500


class UserNotFound(LookupError):
    pass


class UserConflict(ValueError):
    """Username or email already in use."""


class UserInvalid(ValueError):
    """Keycloak refused the profile."""


@dataclass(frozen=True)
class Account:
    id: str
    username: str
    first_name: str
    last_name: str
    email: str
    enabled: bool
    roles: list[str]


class SessionRevocations:
    """Makes tokens that were already issued stop working at once.

    Access tokens are checked offline and live 5 minutes, so disabling an account in Keycloak
    would leave a stolen token usable until it expires. Tokens issued up to the revocation are
    refused; a later sign-in works if the account still can. Held in memory (one gateway
    process) and rebuilt from the audit log at startup.
    """

    KEEP_SECONDS = 3600  # far longer than any access token lives
    EVENTS = frozenset({"quarantined", "restored", "updated", "deleted"})

    def __init__(self, clock=time.time):
        self._clock = clock
        self._revoked: dict[str, float] = {}
        self._lock = threading.Lock()

    def revoke(self, sub: str, at: float | None = None) -> None:
        now = self._clock()
        at = now if at is None else at
        with self._lock:
            self._revoked = {s: t for s, t in self._revoked.items() if now - t < self.KEEP_SECONDS}
            self._revoked[sub] = max(at, self._revoked.get(sub, 0.0))

    def is_revoked(self, sub: str, issued_at: float) -> bool:
        return issued_at <= self._revoked.get(sub, -1.0)

    def load(self, audit: AuditLog) -> None:
        for event in audit.read(limit=1000, action="users"):
            at = datetime.fromisoformat(event["ts"]).timestamp()
            if self._clock() - at >= self.KEEP_SECONDS:
                break  # newest first
            if event.get("status") in self.EVENTS and event.get("target_id"):
                self.revoke(event["target_id"], at)


class KeycloakUsers:
    def __init__(self, settings: Settings, *, secret_fn=None, transport=None):
        realm = settings.oidc_issuer.rstrip("/").rsplit("/", 1)[-1]
        self._token_url = f"{settings.oidc_issuer}/protocol/openid-connect/token"
        self._secret_fn = secret_fn or (
            lambda: azure_clients.key_vault_client(settings).get_secret(GATEWAY_KV_NAME).value
        )
        self._http = httpx.Client(
            base_url=f"{settings.keycloak_url}/admin/realms/{realm}", timeout=10,
            transport=transport,
        )  # fmt: skip
        self._lock = threading.Lock()
        self._secret: str | None = None
        self._token, self._token_until = "", 0.0
        self._client_id: str | None = None

    # --- Keycloak calls ---------------------------------------------------------------

    def _bearer(self) -> str:
        with self._lock:
            if time.monotonic() >= self._token_until:
                self._secret = self._secret or self._secret_fn()
                r = self._http.post(self._token_url, data={
                    "grant_type": "client_credentials", "client_id": GATEWAY_CLIENT,
                    "client_secret": self._secret,
                })  # fmt: skip
                r.raise_for_status()
                body = r.json()
                self._token = body["access_token"]
                self._token_until = time.monotonic() + max(0, body["expires_in"] - 15)
            return self._token

    def _call(self, method: str, path: str, **kwargs) -> httpx.Response:
        r = self._http.request(
            method, path, headers={"Authorization": f"Bearer {self._bearer()}"}, **kwargs
        )
        if r.status_code == 404:
            raise UserNotFound(path)
        if r.status_code == 409:
            raise UserConflict("username or email already in use")
        if r.status_code == 400:
            raise UserInvalid("profile refused")
        r.raise_for_status()
        return r

    def _roles_path(self, user_id: str) -> str:
        if self._client_id is None:
            found = self._call("GET", "/clients", params={"clientId": API_CLIENT}).json()
            self._client_id = found[0]["id"]
        return f"/users/{user_id}/role-mappings/clients/{self._client_id}"

    def _profile(self, user_id: str) -> dict:
        user = self._call("GET", f"/users/{user_id}").json()
        if user.get("serviceAccountClientId"):  # never touch technical accounts
            raise UserNotFound(user_id)
        return user

    def _account(self, user: dict) -> Account:
        roles = self._call("GET", self._roles_path(user["id"])).json()
        return Account(
            id=user["id"], username=user["username"], first_name=user.get("firstName", ""),
            last_name=user.get("lastName", ""), email=user.get("email", ""),
            enabled=user.get("enabled", False),
            roles=sorted({r["name"] for r in roles} & KNOWN_ROLES),
        )  # fmt: skip

    def _set_roles(self, user_id: str, roles: Sequence[str]) -> None:
        wanted = set(roles)
        if not wanted <= KNOWN_ROLES:
            raise UserInvalid("unknown role")
        path = self._roles_path(user_id)
        current = self._call("GET", path).json()
        remove = [r for r in current if r["name"] in KNOWN_ROLES - wanted]
        missing = wanted - {r["name"] for r in current}
        add = [r for r in self._call("GET", f"{path}/available").json() if r["name"] in missing]
        if {r["name"] for r in add} != missing:
            raise RuntimeError("role missing in Keycloak: run scripts.keycloak_bootstrap up")
        if remove:  # take access away before giving any
            self._call("DELETE", path, json=remove)
        if add:
            self._call("POST", path, json=add)

    # --- operations -------------------------------------------------------------------

    def list(self) -> list[Account]:
        users = self._call(
            "GET", "/users", params={"max": MAX_USERS, "briefRepresentation": "false"}
        ).json()
        users = [u for u in users if not u.get("serviceAccountClientId")]
        if not users:
            return []
        self._roles_path(users[0]["id"])  # resolve the client once, before the threads
        with ThreadPoolExecutor(max_workers=8) as pool:
            return sorted(pool.map(self._account, users), key=lambda a: a.username)

    def get(self, user_id: str) -> Account:
        return self._account(self._profile(user_id))

    def create(
        self, *, username: str, first_name: str, last_name: str, email: str, roles: Sequence[str]
    ) -> tuple[Account, str]:
        password = secrets.token_urlsafe(15)
        r = self._call("POST", "/users", json={
            "username": username, "firstName": first_name, "lastName": last_name,
            "email": email, "enabled": True,
            "credentials": [{"type": "password", "value": password, "temporary": True}],
        })  # fmt: skip
        user_id = r.headers["location"].rsplit("/", 1)[-1]
        try:
            self._set_roles(user_id, roles)
            return self.get(user_id), password
        except Exception:
            self._call("DELETE", f"/users/{user_id}")  # no half-made accounts
            raise

    def update(
        self, user_id: str, *, first_name: str, last_name: str, email: str, roles: Sequence[str]
    ) -> Account:
        user = self._profile(user_id)
        user.update(firstName=first_name, lastName=last_name, email=email)
        self._call("PUT", f"/users/{user_id}", json=user)
        self._set_roles(user_id, roles)
        return self.get(user_id)

    def quarantine(self, user_id: str) -> Account:
        """Disable the account and end its sessions. Nothing is deleted."""
        user = self._profile(user_id)
        self._call("PUT", f"/users/{user_id}", json={**user, "enabled": False})
        self._call("POST", f"/users/{user_id}/logout")
        return self.get(user_id)

    def restore(self, user_id: str) -> tuple[Account, str]:
        """Enable the account with a new password: the old one may be known to an attacker."""
        self._profile(user_id)
        password = secrets.token_urlsafe(15)
        self._call("PUT", f"/users/{user_id}/reset-password",
                   json={"type": "password", "value": password, "temporary": True})  # fmt: skip
        # Read again: the reset added the "must change password" flag, and writing back an
        # older copy would erase it.
        user = self._profile(user_id)
        self._call("PUT", f"/users/{user_id}", json={**user, "enabled": True})
        return self.get(user_id), password

    def delete(self, user_id: str) -> Account:
        account = self.get(user_id)
        self._call("DELETE", f"/users/{user_id}")
        return account
