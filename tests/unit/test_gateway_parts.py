import pytest

from gateway.rate_limit import RateLimiter
from ingestion.acl import can_upload
from ingestion.indexer import index_text, upload_slug
from tests.conftest import fake_embed


def test_rate_limiter_window_slides():
    now = [0.0]
    rl = RateLimiter(limit=2, window_seconds=10, clock=lambda: now[0])
    assert rl.allow("u") and rl.allow("u") and not rl.allow("u")
    now[0] = 10.0
    assert rl.allow("u")


@pytest.mark.parametrize(
    ("roles", "collection", "ok"),
    [
        (["ALL_STAFF", "HR", "UPLOADER"], "hr", True),
        (["ALL_STAFF", "HR", "UPLOADER"], "all_staff", True),
        (["ALL_STAFF", "HR", "UPLOADER"], "tech", False),
        (["ALL_STAFF", "HR"], "hr", False),  # no UPLOADER
        (["UPLOADER"], "hr", False),  # UPLOADER alone grants nothing
        (["ALL_STAFF", "EXECUTIVE", "UPLOADER"], "hr", False),  # no hierarchy
    ],
)
def test_can_upload(roles, collection, ok):
    assert can_upload(roles, collection) is ok


def test_upload_slug_is_search_key_safe():
    assert upload_slug("hr", "Q3 Pay/Review: Notes!") == "upload__hr__q3_pay_review_notes"
    assert upload_slug("hr", "!!!") == "upload__hr__untitled"


class FakeWriteClient:
    def __init__(self):
        self.docs = []

    def merge_or_upload_documents(self, docs):
        self.docs += docs
        from types import SimpleNamespace

        return [SimpleNamespace(key=d["id"], succeeded=True) for d in docs]


def test_index_text_sets_acl_from_collection(settings_a):
    client = FakeWriteClient()
    doc = index_text("# Pay\n\n## Bands\nL1 38k", title="Pay", collection="hr",
                     uploaded_by="hr-1", settings=settings_a, client=client,
                     embed_fn=fake_embed)  # fmt: skip
    assert doc.allowed_roles == ["HR"]
    assert all(d["allowed_roles"] == ["HR"] and d["uploaded_by"] == "hr-1" for d in client.docs)
    assert doc.source == "upload/hr/pay"


def test_index_text_rejects_empty(settings_a):
    with pytest.raises(ValueError):
        index_text("   ", title="x", collection="hr", uploaded_by="u", settings=settings_a,
                   client=FakeWriteClient(), embed_fn=fake_embed)  # fmt: skip
