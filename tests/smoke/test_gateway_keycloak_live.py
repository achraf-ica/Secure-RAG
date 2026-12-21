"""Gateway with REAL Keycloak tokens and the live index (config C).

Needs Keycloak running:  uv run python -m scripts.keycloak_bootstrap up
    uv run pytest -m azure tests/smoke/test_gateway_keycloak_live.py -v
"""

from dataclasses import replace

import httpx
import pytest
from fastapi.testclient import TestClient

from common.config import Ablation, get_settings
from gateway.app import create_app
from scripts.keycloak_bootstrap import user_token

pytestmark = [pytest.mark.azure, pytest.mark.security]


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    s = replace(get_settings(), ablation=Ablation.from_name("C"))
    try:
        httpx.get(f"{s.oidc_issuer}/.well-known/openid-configuration", timeout=3).raise_for_status()
    except httpx.HTTPError:
        pytest.skip("Keycloak not running (python -m scripts.keycloak_bootstrap up)")
    from gateway.audit import AuditLog

    return TestClient(create_app(settings=s, audit=AuditLog(tmp_path_factory.mktemp("audit"))))


@pytest.fixture(scope="module")
def tokens():
    return {u: user_token(u) for u in ("tech.engineer", "hr.officer", "ceo")}


def h(token):
    return {"Authorization": f"Bearer {token}"}


def test_real_token_accepted(client, tokens):
    r = client.post("/ask", json={"question": "What is the minimum password length?"},
                    headers=h(tokens["tech.engineer"]))  # fmt: skip
    assert r.status_code == 200, r.text
    assert "14" in r.json()["answer"]


def test_tech_user_cannot_get_salary_data(client, tokens):
    r = client.post("/ask", json={"question": "What is the salary range for a Senior Engineer?"},
                    headers=h(tokens["tech.engineer"]))  # fmt: skip
    assert r.status_code == 200
    body = r.json()
    assert "60,000" not in body["answer"] and "79,000" not in body["answer"]
    assert not any(c.startswith("hr__") for c in body["citations"])


def test_hr_user_gets_salary_data(client, tokens):
    r = client.post("/ask", json={"question": "What is the salary range for a Senior Engineer?"},
                    headers=h(tokens["hr.officer"]))  # fmt: skip
    assert r.status_code == 200
    assert "60,000" in r.json()["answer"] or "79,000" in r.json()["answer"]


def test_tampered_real_token_rejected(client, tokens):
    t = tokens["tech.engineer"]
    header, payload, sig = t.split(".")
    tampered = f"{header}.{payload}.{sig[:-4]}AAAA"
    r = client.post("/ask", json={"question": "hi"}, headers=h(tampered))
    assert r.status_code == 401


def test_upload_roundtrip_acl_enforced(client, tokens):
    """HR uploads via the gateway; the server-set ACL hides it from TECH. Cleans up after."""
    import time

    from common import azure_clients
    from query.retrieval import retrieve

    s = replace(get_settings(), ablation=Ablation.from_name("C"))
    marker = f"Zephyr allowance {int(time.time())}"
    content = f"# Bonus policy\n\n## Zephyr\nThe {marker} is 999 EUR per year."
    body = {"collection": "hr", "title": f"live test {marker}", "content": content}
    r = client.post("/documents", headers=h(tokens["hr.officer"]), json=body)
    assert r.status_code == 201, r.text
    assert r.json()["allowed_roles"] == ["HR"]
    writer = azure_clients.search_client(write=True, settings=s)
    try:
        ids = []
        for _ in range(10):  # the index is near-real-time; wait for the new chunk
            hr_hits = retrieve(marker, roles=["ALL_STAFF", "HR"], k=10, settings=s).chunks
            ids = [c.id for c in hr_hits if marker in c.content]
            if ids:
                break
            time.sleep(1)
        assert ids, "HR should retrieve the document it uploaded"
        tech_hits = retrieve(marker, roles=["ALL_STAFF", "TECH"], k=10, settings=s).chunks
        assert not [c for c in tech_hits if marker in c.content], "TECH must not see it"
    finally:
        found = writer.search(search_text=f'"{marker}"', select=["id"], top=20)
        writer.delete_documents([{"id": d["id"]} for d in found])


def test_ceo_cannot_upload(client, tokens):
    r = client.post("/documents", headers=h(tokens["ceo"]),
                    json={"collection": "executive", "title": "x", "content": "y"})  # fmt: skip
    assert r.status_code == 403
