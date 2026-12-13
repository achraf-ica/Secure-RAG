"""Shared fakes so unit tests never touch Azure."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from common.config import Ablation, get_settings
from common.embeddings import EmbeddingResult


@pytest.fixture
def settings_a():
    return replace(get_settings(), ablation=Ablation.from_name("A"), embedding_dimensions=8)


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
