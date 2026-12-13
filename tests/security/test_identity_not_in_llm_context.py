"""CLAUDE.md: identity never travels through LLM context."""

import inspect

import pytest

from query.answer import build_messages, generate
from query.pipeline import ask
from query.retrieval import retrieve
from tests.conftest import FakeChatClient, FakeSearchClient, fake_embed

pytestmark = pytest.mark.security

DOCS = [
    {"id": "tech__runbook__000", "content": "Promote the standby database.",
     "source": "tech/runbook.md", "allowed_roles": ["TECH"]},
]  # fmt: skip
ROLES = ["ALL_STAFF", "TECH", "EXECUTIVE", "HR"]


def test_answer_step_has_no_identity_parameters():
    for fn in (build_messages, generate):
        params = set(inspect.signature(fn).parameters)
        assert not params & {"roles", "user", "user_id", "claims", "token"}, fn.__name__


def test_roles_and_acls_never_reach_the_model(settings_a):
    chat = FakeChatClient("Promote the standby [tech__runbook__000].")

    def fake_retrieve(q, roles, k, settings):
        return retrieve(q, roles=roles, k=k, settings=settings,
                        client=FakeSearchClient(DOCS), embed_fn=fake_embed)  # fmt: skip

    def fake_generate(q, chunks, settings):
        return generate(q, chunks, settings=settings, client=chat)

    ask("How do I fail over?", roles=ROLES, settings=settings_a,
        retrieve_fn=fake_retrieve, generate_fn=fake_generate, run_name=None)  # fmt: skip

    sent = " ".join(m["content"] for m in chat.sent[0]["messages"])
    for role in ROLES:
        assert role not in sent, f"role {role} leaked into the LLM context"
    assert "allowed_roles" not in sent
