"""Gateway: the only entry point. Authenticates, authorises, rate-limits, audits, routes.

    uv run uvicorn gateway.app:app --port 8000

Identity flows ONLY from the verified token to function arguments: request bodies cannot
carry roles or ACLs (extra fields are rejected), and nothing here passes identity to an LLM.
"""

# No `from __future__ import annotations` here: FastAPI must resolve the Annotated
# dependencies defined inside create_app() at runtime.
import os
from contextlib import asynccontextmanager
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from common.config import Settings, get_settings
from gateway.audit import AuditLog
from gateway.auth import AuthError, AuthUnavailable, TokenVerifier, User
from gateway.rate_limit import RateLimiter
from ingestion.acl import COLLECTION_ACL, can_upload
from ingestion.indexer import GuardrailUnavailable, index_text
from query.pipeline import ask

Collection = Literal["all_staff", "hr", "tech", "executive"]
assert set(Collection.__args__) == set(COLLECTION_ACL)  # noqa: S101


class AskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")  # no way to smuggle roles in the body
    question: str = Field(min_length=1, max_length=2000)


class Source(BaseModel):
    id: str
    source: str
    excerpt: str


class AskResponse(BaseModel):
    answer: str
    citations: list[str]
    config: str
    blocked: bool = False
    # Only chunks the answer cites, taken from the context the user was authorised to
    # retrieve (and that passed the chunk shields): nothing new is disclosed.
    sources: list[Source] = []


class MeResponse(BaseModel):
    sub: str
    username: str
    roles: list[str]
    can_upload_to: list[str]
    config: str


class UploadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")  # no client-supplied ACLs
    collection: Collection
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1, max_length=50_000)


class UploadResponse(BaseModel):
    source: str
    chunks: int
    allowed_roles: list[str]
    quarantined: bool = False  # True: held for human review, not searchable


def create_app(
    *,
    settings: Settings | None = None,
    verifier: TokenVerifier | None = None,
    rate_limiter: RateLimiter | None = None,
    audit: AuditLog | None = None,
    ask_fn=ask,
    index_fn=index_text,
    warm_up: bool = False,
) -> FastAPI:
    s = settings or get_settings()
    verifier = verifier or TokenVerifier(s.oidc_issuer, s.oidc_audience)
    limiter = rate_limiter or RateLimiter(int(os.environ.get("RATE_LIMIT_PER_MINUTE", "30")))
    audit = audit or AuditLog()
    bearer = HTTPBearer(auto_error=False)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if warm_up:  # real server only; tests build the app without it
            from gateway.warmup import warm_up as run_warm_up

            run_warm_up(s, verifier)
        yield

    app = FastAPI(title="Secure RAG gateway", version="0.3.0", lifespan=lifespan)
    # Browser frontend: allow exactly its origin(s), only the methods/headers it uses.
    # Credentials travel as a Bearer header, never cookies, so allow_credentials stays off.
    allowed = os.environ.get("FRONTEND_ORIGINS", "http://localhost:5173")
    origins = [o.strip() for o in allowed.split(",") if o.strip()]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_methods=["GET", "POST"],
        allow_headers=["Authorization", "Content-Type"],
        allow_credentials=False,
        max_age=600,
    )

    def current_user(
        request: Request,
        creds: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ) -> User:
        action = request.url.path.strip("/")
        if creds is None or creds.scheme.lower() != "bearer":
            audit.record(user="anonymous", action=action, status="denied", reason="no token")
            raise _unauthorized()
        try:
            user = verifier.verify(creds.credentials)
        except AuthUnavailable:
            audit.record(user="anonymous", action=action, status="error", reason="jwks down")
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE, "identity provider unavailable"
            ) from None
        except AuthError as e:
            audit.record(user="anonymous", action=action, status="denied", reason=str(e)[:200])
            raise _unauthorized() from None
        if not limiter.allow(user.sub):
            audit.record(user=user.sub, action=action, status="rate_limited")
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "rate limit exceeded")
        return user

    CurrentUser = Annotated[User, Depends(current_user)]

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "config": s.ablation.name}

    @app.get("/me", response_model=MeResponse)
    def me(user: CurrentUser) -> MeResponse:
        """The identity the gateway extracted from the verified token (what the UI shows)."""
        return MeResponse(
            sub=user.sub, username=user.username, roles=list(user.roles),
            can_upload_to=[c for c in COLLECTION_ACL if can_upload(user.roles, c)],
            config=s.ablation.name,
        )  # fmt: skip

    @app.post("/ask", response_model=AskResponse)
    def ask_route(body: AskRequest, user: CurrentUser) -> AskResponse:
        try:
            # Roles go to the retrieval tool as a function argument, from the token only.
            result = ask_fn(body.question, roles=list(user.roles), settings=s, run_name="gateway")
        except Exception:
            audit.record(user=user.sub, action="ask", status="error")
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, "upstream error") from None
        blocked = getattr(result, "blocked", None)
        audit.record(
            user=user.sub, action="ask", status="blocked" if blocked else "ok",
            retrieved=len(result.retrieved_ids), **({"reason": blocked} if blocked else {}),
        )  # fmt: skip
        return AskResponse(answer=result.answer, citations=result.citations,
                           config=result.config, blocked=bool(blocked),
                           sources=getattr(result, "sources", []))  # fmt: skip

    @app.post("/documents", response_model=UploadResponse, status_code=status.HTTP_201_CREATED)
    def upload_route(body: UploadRequest, user: CurrentUser, response: Response) -> UploadResponse:
        if not can_upload(user.roles, body.collection):
            audit.record(
                user=user.sub, action="documents", status="forbidden", collection=body.collection
            )
            raise HTTPException(status.HTTP_403_FORBIDDEN, "not allowed to upload here")
        try:
            # ACL decided server-side from the collection; uploader identity from the token.
            doc = index_fn(
                body.content,
                title=body.title,
                collection=body.collection,
                uploaded_by=user.sub,
                settings=s,
            )
        except ValueError as e:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(e)) from None
        except GuardrailUnavailable:
            audit.record(user=user.sub, action="documents", status="error",
                         reason="guardrail unavailable")  # fmt: skip
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE, "safety check unavailable"
            ) from None
        except Exception:
            audit.record(user=user.sub, action="documents", status="error")
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, "upstream error") from None
        quarantined = getattr(doc, "quarantined", False)
        if quarantined:
            response.status_code = status.HTTP_202_ACCEPTED  # held for human review
        sentinel = getattr(doc, "sentinel", None) or {}
        # Why it was quarantined goes to the audit log only: telling the uploader what the
        # Sentinel saw would help an attacker tune the next poisoned document.
        detail = {"quarantined_by": getattr(doc, "quarantined_by", None)} if quarantined else {}
        if sentinel:
            detail["sentinel_score"] = sentinel.get("score")
        audit.record(
            user=user.sub, action="documents", status="quarantined" if quarantined else "ok",
            collection=body.collection, source=doc.source, chunks=len(doc.chunk_ids), **detail,
        )  # fmt: skip
        return UploadResponse(
            source=doc.source, chunks=len(doc.chunk_ids), allowed_roles=doc.allowed_roles,
            quarantined=quarantined,
        )  # fmt: skip

    return app


def _unauthorized() -> HTTPException:
    return HTTPException(
        status.HTTP_401_UNAUTHORIZED, "invalid token", headers={"WWW-Authenticate": "Bearer"}
    )


def __getattr__(name: str):
    # `uvicorn gateway.app:app` builds the real app lazily, so importing this module
    # (e.g. in tests) never needs Keycloak or Azure.
    if name == "app":
        return create_app(warm_up=True)
    raise AttributeError(name)
