from types import SimpleNamespace

from fastapi.testclient import TestClient

from gateway import warmup
from gateway.app import create_app
from gateway.auth import TokenVerifier
from tests.conftest import AUDIENCE, ISSUER


def test_warm_up_failures_never_raise(monkeypatch, settings_a):
    def boom(*a, **k):
        raise RuntimeError("azure down")

    monkeypatch.setattr(warmup, "embed", boom)
    monkeypatch.setattr(warmup.azure_clients, "search_client", boom)
    verifier = SimpleNamespace(jwks=SimpleNamespace(get_signing_keys=boom))
    timings = warmup.warm_up(settings_a, verifier)
    assert set(timings) == {
        "keycloak signing keys",
        "model token + embedding connection",
        "key vault + search connection",
    }


def test_warm_up_runs_at_startup_only_when_enabled(monkeypatch, settings_a, tmp_path):
    calls = []
    monkeypatch.setattr(warmup, "warm_up", lambda s, v: calls.append(1))
    verifier = TokenVerifier(ISSUER, AUDIENCE, jwks_client=SimpleNamespace())
    from gateway.audit import AuditLog

    for enabled, expected in ((False, 0), (True, 1)):
        calls.clear()
        app = create_app(settings=settings_a, verifier=verifier, audit=AuditLog(tmp_path),
                         warm_up=enabled)  # fmt: skip
        with TestClient(app):  # entering the client runs the lifespan (startup)
            pass
        assert len(calls) == expected
