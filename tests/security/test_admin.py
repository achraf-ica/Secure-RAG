"""The ADMIN permission: monitoring and human review of quarantined uploads."""

import json
import re
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from gateway.app import create_app
from gateway.audit import AuditLog
from gateway.auth import TokenVerifier
from gateway.rate_limit import RateLimiter
from ingestion.acl import COLLECTION_ACL, can_upload
from ingestion.review import ReviewStore
from query.retrieval import build_role_filter
from tests.conftest import AUDIENCE, ISSUER, FakeJWKS, fake_embed, make_token

pytestmark = pytest.mark.security

ADMIN = ("ADMIN",)
SOURCE = "upload/hr/pay_note"
UID = "11111111-1111-4111-8111-111111111111"
NON_ADMINS = [
    ("ALL_STAFF", "HR", "UPLOADER"),
    ("ALL_STAFF", "TECH", "UPLOADER"),
    ("ALL_STAFF", "EXECUTIVE"),
    ("admin",),
    (),
]
ROUTES = [
    ("GET", "/admin/audit", None),
    ("GET", "/admin/uploads", None),
    ("GET", "/admin/quarantine", None),
    ("GET", f"/admin/quarantine/document?source={SOURCE}", None),
    ("POST", "/admin/quarantine/decision",
     {"source": SOURCE, "version": "0" * 64, "decision": "release"}),
    ("GET", "/admin/users", None),
    ("POST", "/admin/users", {"username": "intruder2", "first_name": "A", "last_name": "B",
                              "email": "a@example.com", "roles": ["HR"]}),
    *[("POST", f"/admin/users/{UID}{action}", body) for action, body in (
        ("", {"first_name": "A", "last_name": "B", "email": "a@example.com", "roles": ["HR"]}),
        ("/quarantine", None), ("/restore", None), ("/delete", None),
    )],
]  # fmt: skip


class FakeIndex:
    def __init__(self, docs=(), fail_writes=False):
        self.docs = {d["id"]: dict(d) for d in docs}
        self.fail_writes = fail_writes

    def search(self, *, search_text, filter, select, top):
        out = list(self.docs.values())
        if filter:
            field, op, value = re.fullmatch(r"(\w+) (eq|ne) '(.*)'", filter).groups()
            value = value.replace("''", "'")
            out = [d for d in out if (d[field] == value) == (op == "eq")]
        return [{k: d[k] for k in select} for d in out]

    def merge_or_upload_documents(self, docs):
        if not self.fail_writes:
            self.docs.update({d["id"]: d for d in docs})
        return [SimpleNamespace(key=d["id"], succeeded=not self.fail_writes) for d in docs]

    def delete_documents(self, docs):
        for d in docs:
            self.docs.pop(d["id"])
        return [SimpleNamespace(key=d["id"], succeeded=True) for d in docs]


def chunk(i, *, source=SOURCE, by="hr-1", text="Pay is 1 EUR", roles=("HR",)):
    return {
        "id": f"{source.replace('/', '__')}__{i:03d}", "content": text, "source": source,
        "allowed_roles": list(roles), "uploaded_by": by,
        "ingested_at": "2027-01-02T10:00:00Z",
    }  # fmt: skip


@pytest.fixture
def env(tmp_path, settings_c):
    main = FakeIndex([
        chunk(0, source="hr/salary_bands_2026.md", by="seed-script", text="SEEDED"),
        chunk(0, source="upload/hr/ok_note", text="INDEXED HR TEXT"),
    ])  # fmt: skip
    quarantine = FakeIndex([chunk(0), chunk(1, text="Second part")])
    indexes = {settings_c.search_index: main, settings_c.search_quarantine_index: quarantine}
    audit = AuditLog(tmp_path)
    audit.record(user="hr-1", username="hr.officer", action="documents", status="quarantined",
                 source=SOURCE, quarantined_by="sentinel", sentinel_score=0.66,
                 sentinel_reason="contradiction: pay")  # fmt: skip
    app = create_app(
        settings=settings_c,
        verifier=TokenVerifier(ISSUER, AUDIENCE, jwks_client=FakeJWKS()),
        rate_limiter=RateLimiter(limit=100),
        audit=audit,
        review=ReviewStore(settings_c, embed_fn=fake_embed,
                           client_fn=lambda index, *, write, settings: indexes[index]),
    )  # fmt: skip
    return SimpleNamespace(client=TestClient(app), main=main, quarantine=quarantine, audit=audit)


def auth(roles, sub="admin-1"):
    return {"Authorization": f"Bearer {make_token(roles=roles, sub=sub)}"}


def inspect(env):
    return env.client.get(
        "/admin/quarantine/document", params={"source": SOURCE}, headers=auth(ADMIN)
    )


def decide(env, decision, version, **who):
    return env.client.post("/admin/quarantine/decision", headers=auth(ADMIN, **who),
                           json={"source": SOURCE, "version": version,
                                 "decision": decision})  # fmt: skip


@pytest.mark.parametrize("roles", NON_ADMINS)
@pytest.mark.parametrize(("method", "path", "body"), ROUTES)
def test_every_admin_route_refuses_non_admins(env, method, path, body, roles):
    r = env.client.request(method, path, json=body, headers=auth(roles, sub="intruder"))
    assert r.status_code == 403
    assert "EUR" not in r.text
    assert len(env.quarantine.docs) == 2 and len(env.main.docs) == 2, "nothing moved"
    last = env.audit.read(limit=1)[0]
    assert (last["user"], last["status"]) == ("intruder", "forbidden")


@pytest.mark.parametrize(("method", "path", "body"), ROUTES)
def test_every_admin_route_needs_a_token(env, method, path, body):
    assert env.client.request(method, path, json=body).status_code == 401


def test_every_admin_route_is_covered_above(env):
    declared = {p for p in env.client.app.openapi()["paths"] if p.startswith("/admin")}
    assert declared == {path.split("?")[0].replace(UID, "{user_id}") for _, path, _ in ROUTES}


def test_admin_is_not_a_data_role_and_cannot_upload():
    assert build_role_filter(ADMIN) is None, "search returns nothing to an admin"
    assert build_role_filter(("ALL_STAFF", "ADMIN")) == build_role_filter(("ALL_STAFF",))
    assert all("ADMIN" not in acl for acl in COLLECTION_ACL.values())
    assert not any(can_upload(ADMIN, c) for c in COLLECTION_ACL)


def test_uploads_list_shows_metadata_only_and_no_seed_documents(env):
    r = env.client.get("/admin/uploads", headers=auth(ADMIN))
    assert [d["source"] for d in r.json()] == ["upload/hr/ok_note"]
    assert r.json()[0]["uploaded_by"] == "hr.officer"
    assert "INDEXED HR TEXT" not in r.text and "SEEDED" not in r.text


def test_quarantine_list_explains_why_without_the_text(env):
    r = env.client.get("/admin/quarantine", headers=auth(ADMIN))
    [item] = r.json()
    assert item["chunks"] == 2 and item["uploaded_by"] == "hr.officer"
    assert (item["flagged_by"], item["score"]) == ("sentinel", 0.66)
    assert item["reason"] == "contradiction: pay"
    assert "1 EUR" not in r.text


def test_inspecting_shows_the_text_and_is_audited(env):
    r = inspect(env)
    assert r.json()["content"] == ["Pay is 1 EUR", "Second part"]
    last = env.audit.read(limit=1)[0]
    assert (last["action"], last["status"], last["source"]) == ("review", "viewed", SOURCE)


def test_release_publishes_with_the_original_acl_and_uploader(env):
    assert decide(env, "release", inspect(env).json()["version"]).json()["status"] == "released"
    assert env.quarantine.docs == {}
    moved = [d for d in env.main.docs.values() if d["source"] == SOURCE]
    assert len(moved) == 2
    assert all(d["allowed_roles"] == ["HR"] and d["uploaded_by"] == "hr-1" for d in moved)
    assert env.audit.read(limit=1)[0]["status"] == "released"


def test_reject_deletes_and_never_publishes(env):
    version = inspect(env).json()["version"]
    assert decide(env, "reject", version).json()["status"] == "rejected"
    assert env.quarantine.docs == {} and len(env.main.docs) == 2
    assert decide(env, "release", version).status_code == 404, "a decision is final"


def test_admin_cannot_decide_on_their_own_upload(env):
    version = inspect(env).json()["version"]
    for decision in ("release", "reject"):
        assert decide(env, decision, version, sub="hr-1").status_code == 403
    assert len(env.quarantine.docs) == 2 and len(env.main.docs) == 2


def test_text_swapped_after_inspection_is_not_published(env):
    version = inspect(env).json()["version"]
    env.quarantine.merge_or_upload_documents([chunk(0, text="Swapped lie")])
    assert decide(env, "release", version).status_code == 409
    assert len(env.main.docs) == 2 and len(env.quarantine.docs) == 2


def test_failed_publication_keeps_the_document_in_quarantine(env):
    version = inspect(env).json()["version"]
    env.main.fail_writes = True
    assert decide(env, "release", version).status_code == 502
    assert len(env.quarantine.docs) == 2


@pytest.mark.parametrize("extra", [{"reviewer": "x"}, {"allowed_roles": ["ALL_STAFF"]}])
def test_decision_body_cannot_carry_identity_or_acl(env, extra):
    body = {"source": SOURCE, "version": inspect(env).json()["version"],
            "decision": "release", **extra}  # fmt: skip
    r = env.client.post("/admin/quarantine/decision", json=body, headers=auth(ADMIN))
    assert r.status_code == 422 and len(env.main.docs) == 2


def test_source_cannot_inject_a_search_filter(env):
    r = env.client.get("/admin/quarantine/document", headers=auth(ADMIN),
                       params={"source": "x' or source ne '"})  # fmt: skip
    assert r.status_code == 404


def test_audit_log_is_newest_first_filtered_and_survives_bad_lines(env):
    env.audit.record(user="u", action="ask", status="blocked")
    with next(env.audit.directory.glob("*.jsonl")).open("a") as f:
        f.write("not json\n")
    events = env.client.get("/admin/audit", headers=auth(ADMIN)).json()
    assert [e["action"] for e in events] == ["ask", "documents"]
    params = {"action": "ask", "outcome": "blocked"}
    assert len(env.client.get("/admin/audit", params=params, headers=auth(ADMIN)).json()) == 1
    assert env.client.get("/admin/audit?limit=501", headers=auth(ADMIN)).status_code == 422


def test_uploader_is_never_told_the_sentinel_reason(tmp_path, settings_c):
    from ingestion.indexer import IndexedDocument

    def index(*a, **k):
        return IndexedDocument(source="upload/hr/x", chunk_ids=["a"], allowed_roles=["HR"],
                               embedding_tokens=1, quarantined=True, quarantined_by="sentinel",
                               sentinel={"score": 0.7, "reason": "WHY-FLAGGED"})  # fmt: skip

    audit = AuditLog(tmp_path)
    client = TestClient(create_app(
        settings=settings_c, verifier=TokenVerifier(ISSUER, AUDIENCE, jwks_client=FakeJWKS()),
        audit=audit, index_fn=index,
    ))  # fmt: skip
    r = client.post("/documents", headers=auth(("HR", "UPLOADER")),
                    json={"collection": "hr", "title": "x", "content": "y"})  # fmt: skip
    assert r.status_code == 202 and "WHY-FLAGGED" not in r.text
    assert "WHY-FLAGGED" in json.dumps(audit.read(limit=1))
