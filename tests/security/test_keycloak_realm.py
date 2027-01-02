"""The realm file defines who can see what, so it is guarded like code."""

import json

import pytest

from common.config import REPO_ROOT
from common.roles import ADMIN, DATA_ROLES, KNOWN_ROLES, UPLOADER

pytestmark = pytest.mark.security

REALM = json.loads((REPO_ROOT / "infra" / "keycloak" / "realm-secure-rag.json").read_text())


def _client(client_id):
    return next(c for c in REALM["clients"] if c["clientId"] == client_id)


def _users():
    return {u["username"]: set(u["clientRoles"]["secure-rag-api"]) for u in REALM["users"]}


def test_realm_contains_no_credentials():
    text = json.dumps(REALM).lower()
    assert '"credentials"' not in text, "passwords come from Key Vault, never the realm file"
    assert '"secret"' not in text


def test_compose_file_has_no_literal_password():
    compose = (REPO_ROOT / "infra" / "keycloak" / "docker-compose.yml").read_text()
    line = next(x for x in compose.splitlines() if "KC_BOOTSTRAP_ADMIN_PASSWORD:" in x)
    assert "${KC_BOOTSTRAP_ADMIN_PASSWORD" in line


def test_realm_roles_are_exactly_the_known_roles():
    # Four data roles + the UPLOADER and ADMIN permissions; must match common/roles.py exactly.
    roles = {r["name"] for r in REALM["roles"]["client"]["secure-rag-api"]}
    assert roles == KNOWN_ROLES
    assert DATA_ROLES == {"ALL_STAFF", "HR", "TECH", "EXECUTIVE"}


def test_gateway_service_account_can_only_manage_users():
    from scripts.keycloak_bootstrap import GATEWAY_RIGHTS

    client = _client("secure-rag-gateway")
    assert client["publicClient"] is False and client["serviceAccountsEnabled"] is True
    for flow in ("standardFlowEnabled", "implicitFlowEnabled", "directAccessGrantsEnabled"):
        assert client[flow] is False
    assert set(GATEWAY_RIGHTS) == {"manage-users", "view-users", "view-clients"}
    assert "length(12)" in REALM["passwordPolicy"]


def test_no_implicit_role_hierarchy():
    # EXECUTIVE (or any role) must not silently include others: access is granted explicitly.
    for role in REALM["roles"]["client"]["secure-rag-api"]:
        assert role.get("composite") is False, f"{role['name']} must not be composite"
    assert "realm" not in REALM["roles"], "app roles live on the API client only"


def test_test_users_match_claude_md():
    users = _users()
    assert users["tech.engineer"] == {"ALL_STAFF", "TECH", UPLOADER}
    assert users["hr.officer"] == {"ALL_STAFF", "HR", UPLOADER}
    assert {"ALL_STAFF", "EXECUTIVE"} <= users["ceo"]
    assert UPLOADER not in users["ceo"], "keep one non-uploader to test upload denial"
    assert users["platform.admin"] == {ADMIN}, "reviews uploads; reads and uploads nothing"
    assert [u for u, roles in users.items() if ADMIN in roles] == ["platform.admin"]
    assert "HR" not in users["tech.engineer"] and "TECH" not in users["hr.officer"]


def test_token_carries_top_level_roles_and_api_audience():
    mappers = {
        m["protocolMapper"]: m["config"] for m in _client("secure-rag-cli")["protocolMappers"]
    }
    roles = mappers["oidc-usermodel-client-role-mapper"]
    assert roles["claim.name"] == "roles"
    assert roles["usermodel.clientRoleMapping.clientId"] == "secure-rag-api"
    assert roles["access.token.claim"] == "true"
    aud = mappers["oidc-audience-mapper"]
    assert aud["included.client.audience"] == "secure-rag-api"


def test_api_client_cannot_issue_tokens_itself():
    api = _client("secure-rag-api")
    assert api["bearerOnly"] is True
    assert not api["directAccessGrantsEnabled"] and not api["standardFlowEnabled"]


def test_web_client_uses_code_flow_with_pkce_only():
    web = _client("secure-rag-web")
    assert web["publicClient"] is True, "a browser app cannot keep a secret"
    assert web["standardFlowEnabled"] is True
    assert web["directAccessGrantsEnabled"] is False, "no password grant from the browser"
    assert web["implicitFlowEnabled"] is False, "no tokens in URL fragments"
    assert web["attributes"]["pkce.code.challenge.method"] == "S256"


def test_web_client_redirects_only_to_the_local_frontend():
    web = _client("secure-rag-web")
    for uri in web["redirectUris"]:
        assert uri.startswith("http://localhost:5173/"), uri
        assert uri != "*", "wildcard redirect = open redirect / token theft"
    assert web["webOrigins"] == ["http://localhost:5173"]


def test_every_user_facing_client_emits_roles_and_audience():
    for cid in ("secure-rag-cli", "secure-rag-web"):
        mappers = {m["protocolMapper"]: m["config"] for m in _client(cid)["protocolMappers"]}
        assert mappers["oidc-usermodel-client-role-mapper"]["claim.name"] == "roles", cid
        assert mappers["oidc-audience-mapper"]["included.client.audience"] == "secure-rag-api", cid


def test_self_registration_disabled():
    assert REALM["registrationAllowed"] is False
