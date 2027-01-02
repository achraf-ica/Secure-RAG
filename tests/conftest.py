"""Shared fakes so unit tests never touch Azure."""

from __future__ import annotations

import time
from dataclasses import replace
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from common.config import Ablation, get_settings
from common.embeddings import EmbeddingResult

ISSUER = "http://localhost:8080/realms/secure-rag"
AUDIENCE = "secure-rag-api"


@pytest.fixture(autouse=True)
def _no_live_azure(request, monkeypatch):
    """Unit/security tests must never reach Azure; only tests marked `azure` may."""
    if request.node.get_closest_marker("azure"):
        return
    from common import azure_clients

    def blocked(*args, **kwargs):
        raise RuntimeError(f"{request.node.name} tried to reach live Azure; inject a fake")

    for name in ("openai_client", "search_client", "search_index_client",
                 "content_safety_client", "key_vault_client"):  # fmt: skip
        monkeypatch.setattr(azure_clients, name, blocked)


@pytest.fixture
def settings_a():
    # Orchestrator off by default so unit tests never call a real model; tests of the
    # Orchestrator switch it on and pass a fake planner.
    return replace(get_settings(), ablation=Ablation.from_name("A"), embedding_dimensions=8,
                   use_orchestrator=False, sentinel_threshold=0.5)  # fmt: skip


@pytest.fixture
def settings_d(settings_a):
    return replace(settings_a, ablation=Ablation.from_name("D"))


@pytest.fixture
def settings_b(settings_a):
    return replace(settings_a, ablation=Ablation.from_name("B"))


@pytest.fixture
def settings_c(settings_a):
    return replace(settings_a, ablation=Ablation.from_name("C"))


def make_shield(user_attack=False, flag=lambda text: False, error=None):
    """Fake Prompt Shields: `flag(text)` decides which documents are attacks."""
    from common.content_safety import ShieldResult

    calls = []

    def shield(user_prompt, documents=(), settings=None):
        calls.append({"prompt": user_prompt, "documents": list(documents)})
        if error:
            return ShieldResult(doc_attacks=[False] * len(documents), error=error)
        return ShieldResult(
            user_attack=user_attack and bool(user_prompt),
            doc_attacks=[flag(d) for d in documents],
            records=1 + len(documents),
        )

    shield.calls = calls
    return shield


def make_groundedness(ungrounded=False, error=None):
    from common.content_safety import GroundednessResult

    calls = []

    def groundedness(answer, sources, question, settings=None):
        calls.append({"answer": answer, "sources": list(sources)})
        if error:
            return GroundednessResult(error=error)
        verdict = ungrounded(answer) if callable(ungrounded) else ungrounded
        return GroundednessResult(ungrounded=verdict, ungrounded_percentage=1.0 if verdict
                                  else 0.0, ungrounded_spans=[answer] if verdict else [],
                                  records=2)  # fmt: skip

    groundedness.calls = calls
    return groundedness


# --- JWT test kit: a local RSA key pair standing in for Keycloak's realm key ----------

_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class FakeJWKS:
    """Stands in for PyJWKClient: always returns the realm's public key."""

    def get_signing_key_from_jwt(self, token):
        return SimpleNamespace(key=_KEY.public_key())


def make_token(*, roles=("ALL_STAFF",), sub="user-1", key=None, alg="RS256", **overrides):
    now = int(time.time())
    claims = {
        "iss": ISSUER, "aud": [AUDIENCE, "account"], "sub": sub, "iat": now,
        "exp": now + 300, "preferred_username": sub,
        "roles": roles if isinstance(roles, str) else list(roles),  # str: malformed on purpose
    }  # fmt: skip
    claims.update(overrides)
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, key or _KEY, algorithm=alg, headers={"kid": "test"})


def public_pem() -> bytes:
    from cryptography.hazmat.primitives import serialization

    return _KEY.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )


@pytest.fixture
def other_key():
    return _OTHER_KEY


def fake_embed(texts, settings=None):
    return EmbeddingResult(vectors=[[0.1] * 8 for _ in texts], tokens=3 * len(texts))


class FakeSearchClient:
    def __init__(self, docs):
        self.docs = docs
        self.calls = []

    def search(self, **kwargs):
        self.calls.append(kwargs)
        return [dict(d, **{"@search.score": 1.0 - i / 10}) for i, d in enumerate(self.docs)]


class FakeChatClient:
    """Captures the messages sent to the LLM and returns a canned answer."""

    def __init__(self, reply):
        self.sent = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))
        self.reply = reply

    def _create(self, **kwargs):
        self.sent.append(kwargs)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=self.reply))],
            usage=SimpleNamespace(prompt_tokens=100, completion_tokens=20),
        )


@pytest.fixture(autouse=True)
def _no_retry_delay(request, monkeypatch):
    """Harness retries wait between attempts on live runs only."""
    if not request.node.get_closest_marker("azure"):
        monkeypatch.setattr("eval.harness.time", SimpleNamespace(sleep=lambda seconds: None))
