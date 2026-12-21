"""Gateway token validation: every way a forged or wrong token can be presented."""

import base64
import json
import time

import jwt
import pytest

from gateway.auth import AuthError, TokenVerifier
from tests.conftest import AUDIENCE, ISSUER, FakeJWKS, make_token, public_pem

pytestmark = pytest.mark.security


@pytest.fixture
def verifier():
    return TokenVerifier(ISSUER, AUDIENCE, jwks_client=FakeJWKS())


def test_valid_token_yields_user_and_roles(verifier):
    user = verifier.verify(make_token(roles=["ALL_STAFF", "TECH"], sub="u-42"))
    assert user.sub == "u-42"
    assert user.roles == ("ALL_STAFF", "TECH")


@pytest.mark.parametrize(
    "overrides",
    [
        {"exp": int(time.time()) - 120},  # expired (beyond leeway)
        {"aud": "some-other-api"},  # wrong audience
        {"iss": "http://evil.example/realms/secure-rag"},  # wrong issuer
        {"sub": None},  # missing subject
        {"exp": None},  # missing expiry
    ],
    ids=["expired", "wrong-aud", "wrong-iss", "no-sub", "no-exp"],
)
def test_bad_claims_rejected(verifier, overrides):
    with pytest.raises(AuthError):
        verifier.verify(make_token(**overrides))


def test_signature_from_another_key_rejected(verifier, other_key):
    with pytest.raises(AuthError):
        verifier.verify(make_token(key=other_key))


def test_tampered_payload_rejected(verifier):
    header, payload, sig = make_token(roles=["ALL_STAFF"]).split(".")
    claims = json.loads(base64.urlsafe_b64decode(payload + "=="))
    claims["roles"] = ["ALL_STAFF", "HR", "EXECUTIVE"]  # privilege escalation attempt
    forged = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    with pytest.raises(AuthError):
        verifier.verify(f"{header}.{forged}.{sig}")


def test_alg_none_rejected(verifier):
    unsigned = jwt.encode(
        {"iss": ISSUER, "aud": AUDIENCE, "sub": "x", "iat": 0, "exp": 2**31, "roles": ["HR"]},
        key=None,
        algorithm="none",
    )
    with pytest.raises(AuthError, match="not allowed"):
        verifier.verify(unsigned)


def test_hs256_key_confusion_rejected(verifier):
    # Classic attack: sign with HMAC using the *public* key as the shared secret.
    header = base64.urlsafe_b64encode(b'{"alg":"HS256","typ":"JWT"}').rstrip(b"=")
    now = int(time.time())
    body = json.dumps(
        {"iss": ISSUER, "aud": AUDIENCE, "sub": "x", "iat": now, "exp": now + 60, "roles": ["HR"]}
    ).encode()
    payload = base64.urlsafe_b64encode(body).rstrip(b"=")
    import hashlib
    import hmac

    sig = hmac.new(public_pem(), header + b"." + payload, hashlib.sha256).digest()
    token = b".".join([header, payload, base64.urlsafe_b64encode(sig).rstrip(b"=")]).decode()
    with pytest.raises(AuthError, match="not allowed"):
        verifier.verify(token)


@pytest.mark.parametrize("token", ["", "abc", "a.b.c", "Bearer x.y.z"])
def test_garbage_rejected(verifier, token):
    with pytest.raises(AuthError):
        verifier.verify(token)


def test_roles_claim_must_be_a_list_of_strings(verifier):
    with pytest.raises(AuthError):
        verifier.verify(make_token(roles="HR"))  # a string, not a list


def test_unknown_roles_are_dropped(verifier):
    user = verifier.verify(make_token(roles=["ALL_STAFF", "SUPERADMIN", "hr", "TECH"]))
    assert user.roles == ("ALL_STAFF", "TECH")  # role names are exact and case-sensitive


def test_missing_roles_claim_means_no_roles(verifier):
    assert verifier.verify(make_token(roles=())).roles == ()
