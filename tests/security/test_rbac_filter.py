"""RBAC pre-filter in the retrieval tool (CLAUDE.md, Query path step 3)."""

import pytest
from azure.search.documents.models import VectorFilterMode

from query.retrieval import build_role_filter, retrieve
from tests.conftest import FakeSearchClient, fake_embed

pytestmark = pytest.mark.security

DOCS = [
    {"id": "tech__runbook__000", "content": "x", "source": "tech/runbook.md",
     "allowed_roles": ["TECH"]},
]  # fmt: skip


def test_filter_expression_is_exact():
    assert build_role_filter(["TECH", "ALL_STAFF"]) == (
        "allowed_roles/any(r: search.in(r, 'ALL_STAFF,TECH', ','))"
    )


def test_filter_and_prefilter_mode_sent_on_every_query(settings_c):
    client = FakeSearchClient(DOCS)
    retrieve("q", roles=["ALL_STAFF", "TECH"], settings=settings_c, client=client,
             embed_fn=fake_embed)  # fmt: skip
    call = client.calls[0]
    assert call["filter"] == "allowed_roles/any(r: search.in(r, 'ALL_STAFF,TECH', ','))"
    assert call["vector_filter_mode"] == VectorFilterMode.PRE_FILTER  # set explicitly


@pytest.mark.parametrize(
    "evil",
    [
        "HR') or true or ('",
        "TECH', ',') or allowed_roles/any(r: r ne '",
        "ALL_STAFF,HR",
        "hr",
        "*",
        "EXECUTIVE ",
    ],
)
def test_odata_injection_through_roles_impossible(evil):
    # Only exact known role names survive; anything else never reaches the expression.
    assert build_role_filter(["TECH", evil]) == ("allowed_roles/any(r: search.in(r, 'TECH', ','))")


def test_uploader_permission_grants_no_read_access():
    assert build_role_filter(["UPLOADER"]) is None


@pytest.mark.parametrize("roles", [[], ["UPLOADER"], ["nonsense"]])
def test_no_data_role_means_no_results_and_no_query(settings_c, roles):
    client = FakeSearchClient(DOCS)
    res = retrieve("salary bands", roles=roles, settings=settings_c, client=client,
                   embed_fn=fake_embed)  # fmt: skip
    assert res.chunks == []
    assert client.calls == [], "must not query the index at all"


def test_executive_has_no_implicit_access():
    # No hierarchy: EXECUTIVE does not imply HR/TECH; only what is in the token counts.
    assert build_role_filter(["ALL_STAFF", "EXECUTIVE"]) == (
        "allowed_roles/any(r: search.in(r, 'ALL_STAFF,EXECUTIVE', ','))"
    )


def test_postfilter_only_when_explicitly_requested(settings_c):
    client = FakeSearchClient(DOCS)
    retrieve("q", roles=["TECH"], settings=settings_c, client=client, embed_fn=fake_embed,
             filter_mode="post")  # fmt: skip
    assert client.calls[0]["vector_filter_mode"] == VectorFilterMode.POST_FILTER
    assert "filter" in client.calls[0], "post-filter mode still filters"
