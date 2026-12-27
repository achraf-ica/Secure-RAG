"""Gateway surface used by the browser frontend: CORS, /me, cited sources."""

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from gateway.app import create_app
from gateway.audit import AuditLog
from gateway.auth import TokenVerifier
from gateway.rate_limit import RateLimiter
from query.pipeline import cited_sources
from query.retrieval import RetrievedChunk
from tests.conftest import AUDIENCE, ISSUER, FakeJWKS, make_token

pytestmark = pytest.mark.security
FRONTEND = "http://localhost:5173"


@pytest.fixture
def client(tmp_path, settings_c):
    def ask(question, *, roles, settings, run_name):
        return SimpleNamespace(
            answer="27 days [all_staff__h__001].", citations=["all_staff__h__001"], config="C",
            retrieved_ids=["all_staff__h__001"], blocked=None,
            sources=[{"id": "all_staff__h__001", "source": "all_staff/h.md", "excerpt": "27"}],
        )  # fmt: skip

    app = create_app(
        settings=settings_c,
        verifier=TokenVerifier(ISSUER, AUDIENCE, FakeJWKS()),
        rate_limiter=RateLimiter(50),
        audit=AuditLog(tmp_path),
        ask_fn=ask,
    )
    return TestClient(app)


def auth(roles):
    return {"Authorization": f"Bearer {make_token(roles=roles, sub='u1')}"}


def test_cors_allows_the_frontend_origin(client):
    r = client.options("/ask", headers={"Origin": FRONTEND, "Access-Control-Request-Method":
                                        "POST", "Access-Control-Request-Headers":
                                        "authorization,content-type"})  # fmt: skip
    assert r.status_code == 200
    assert r.headers["access-control-allow-origin"] == FRONTEND
    assert "access-control-allow-credentials" not in r.headers, "bearer tokens, not cookies"


def test_cors_rejects_other_origins(client):
    r = client.options("/ask", headers={"Origin": "https://evil.example",
                                        "Access-Control-Request-Method": "POST"})  # fmt: skip
    assert "access-control-allow-origin" not in r.headers


def test_me_reports_verified_identity_and_upload_rights(client):
    r = client.get("/me", headers=auth(["ALL_STAFF", "HR", "UPLOADER", "MADE_UP"]))
    body = r.json()
    assert r.status_code == 200
    assert body["roles"] == ["ALL_STAFF", "HR", "UPLOADER"], "unknown roles dropped"
    assert body["can_upload_to"] == ["all_staff", "hr"]


def test_me_requires_a_token(client):
    assert client.get("/me").status_code == 401


def test_ask_returns_cited_sources(client):
    r = client.post("/ask", json={"question": "leave?"}, headers=auth(["ALL_STAFF"]))
    assert r.json()["sources"][0]["id"] == "all_staff__h__001"


def test_sources_only_come_from_the_authorised_context():
    ctx = [RetrievedChunk("all_staff__h__001", "Handbook > Leave\n\n27 days of leave.",
                          "all_staff/h.md", ("ALL_STAFF",), 1.0)]  # fmt: skip
    out = cited_sources(["all_staff__h__001", "hr__salary_bands_2026__000"], ctx)
    assert [s["id"] for s in out] == ["all_staff__h__001"], "forged citation never surfaced"
    assert out[0]["excerpt"] == "27 days of leave.", "title prefix dropped"
