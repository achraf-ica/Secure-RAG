"""JWT validation for Keycloak access tokens.

Checks: algorithm allow-list (RS256 only, so `alg: none` and HS256 key-confusion tokens are
rejected before any key lookup), signature via the realm's JWKS, `iss`, `aud`, `exp`,
and the presence of `sub`. Roles come only from the verified top-level `roles` claim.
"""

from __future__ import annotations

from dataclasses import dataclass

import jwt

from common.roles import KNOWN_ROLES

ALLOWED_ALGORITHMS = ["RS256"]
LEEWAY_SECONDS = 10


class AuthError(Exception):
    """Token rejected. The message is for the audit log, not for the client."""


class AuthUnavailable(Exception):
    """The identity provider (JWKS) could not be reached."""


@dataclass(frozen=True)
class User:
    sub: str
    username: str
    roles: tuple[str, ...]
    issued_at: float = 0.0


class TokenVerifier:
    def __init__(self, issuer: str, audience: str, jwks_client=None):
        self.issuer = issuer.rstrip("/")
        self.audience = audience
        self.jwks = jwks_client or jwt.PyJWKClient(
            f"{self.issuer}/protocol/openid-connect/certs", cache_keys=True, lifespan=300
        )

    def verify(self, token: str) -> User:
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as e:
            raise AuthError(f"malformed token: {e}") from None
        if header.get("alg") not in ALLOWED_ALGORITHMS:
            raise AuthError(f"algorithm {header.get('alg')!r} not allowed")

        try:
            key = self.jwks.get_signing_key_from_jwt(token).key
        except jwt.PyJWKClientConnectionError as e:
            raise AuthUnavailable(str(e)) from None
        except jwt.PyJWTError as e:
            raise AuthError(f"signing key: {e}") from None

        try:
            claims = jwt.decode(
                token,
                key,
                algorithms=ALLOWED_ALGORITHMS,
                audience=self.audience,
                issuer=self.issuer,
                leeway=LEEWAY_SECONDS,
                options={"require": ["exp", "iat", "iss", "aud", "sub"]},
            )
        except jwt.PyJWTError as e:
            raise AuthError(f"{type(e).__name__}: {e}") from None

        roles = claims.get("roles", [])
        if not isinstance(roles, list) or not all(isinstance(r, str) for r in roles):
            raise AuthError("roles claim must be a list of strings")
        return User(
            sub=claims["sub"],
            username=str(claims.get("preferred_username", claims["sub"])),
            roles=tuple(sorted(set(roles) & KNOWN_ROLES)),
            issued_at=float(claims["iat"]),
        )
