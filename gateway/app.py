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
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, field_validator

from common.config import Settings, get_settings
from common.roles import ADMIN, KNOWN_ROLES
from gateway.audit import AuditLog
from gateway.auth import AuthError, AuthUnavailable, TokenVerifier, User
from gateway.rate_limit import RateLimiter
from gateway.users import (
    Account,
    KeycloakUsers,
    SessionRevocations,
    UserConflict,
    UserInvalid,
    UserNotFound,
)
from ingestion.acl import COLLECTION_ACL, can_upload
from ingestion.indexer import GuardrailUnavailable, index_text
from ingestion.review import NotQuarantined, ReviewStore, SelfReview, VersionChanged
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


class DocumentItem(BaseModel):
    source: str
    uploaded_by: str  # username when the audit log knows it, otherwise the subject id
    ingested_at: str
    allowed_roles: list[str]
    chunks: int


class QuarantineItem(DocumentItem):
    flagged_by: str | None = None
    score: float | None = None
    reason: str | None = None


class QuarantineDetail(QuarantineItem):
    version: str
    content: list[str]


class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")  # the reviewer comes from the token
    source: str = Field(min_length=1, max_length=300)
    version: str = Field(min_length=64, max_length=64)
    decision: Literal["release", "reject"]


class DecisionResponse(BaseModel):
    source: str
    status: Literal["released", "rejected"]


Role = Literal["ALL_STAFF", "HR", "TECH", "EXECUTIVE", "UPLOADER", "ADMIN"]
assert set(Role.__args__) == KNOWN_ROLES  # noqa: S101
PersonName = Annotated[str, Field(min_length=1, max_length=60, pattern=r"^[^<>\x00-\x1f]+$")]


class UserUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    first_name: PersonName
    last_name: PersonName
    email: str = Field(max_length=120, pattern=r"^[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+$")
    roles: list[Role] = Field(min_length=1, max_length=len(KNOWN_ROLES))

    @field_validator("roles")
    @classmethod
    def admin_stands_alone(cls, roles: list[str]) -> list[str]:
        # Separation of duties: whoever reviews uploads neither uploads nor searches.
        if ADMIN in roles and len(set(roles)) > 1:
            raise ValueError("ADMIN cannot be combined with other roles")
        return sorted(set(roles))


class UserCreate(UserUpdate):
    username: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]{2,39}$")


class UserWithPassword(BaseModel):
    user: Account
    temporary_password: str  # shown once; must be changed at the next sign-in


def create_app(
    *,
    settings: Settings | None = None,
    verifier: TokenVerifier | None = None,
    rate_limiter: RateLimiter | None = None,
    audit: AuditLog | None = None,
    ask_fn=ask,
    index_fn=index_text,
    review: ReviewStore | None = None,
    users: KeycloakUsers | None = None,
    warm_up: bool = False,
) -> FastAPI:
    s = settings or get_settings()
    verifier = verifier or TokenVerifier(s.oidc_issuer, s.oidc_audience)
    limiter = rate_limiter or RateLimiter(int(os.environ.get("RATE_LIMIT_PER_MINUTE", "30")))
    audit = audit or AuditLog()
    review = review or ReviewStore(s)
    users = users or KeycloakUsers(s)
    revocations = SessionRevocations()
    revocations.load(audit)  # a restart must not revive a stolen token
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
        if revocations.is_revoked(user.sub, user.issued_at):
            audit.record(user=user.sub, username=user.username, action=action, status="denied",
                         reason="session ended by an administrator")  # fmt: skip
            raise _unauthorized()
        if not limiter.allow(user.sub):
            audit.record(
                user=user.sub, username=user.username, action=action, status="rate_limited"
            )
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
            audit.record(user=user.sub, username=user.username, action="ask", status="error")
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, "upstream error") from None
        blocked = getattr(result, "blocked", None)
        audit.record(
            user=user.sub, username=user.username, action="ask",
            status="blocked" if blocked else "ok",
            retrieved=len(result.retrieved_ids), **({"reason": blocked} if blocked else {}),
        )  # fmt: skip
        return AskResponse(answer=result.answer, citations=result.citations,
                           config=result.config, blocked=bool(blocked),
                           sources=getattr(result, "sources", []))  # fmt: skip

    @app.post("/documents", response_model=UploadResponse, status_code=status.HTTP_201_CREATED)
    def upload_route(body: UploadRequest, user: CurrentUser, response: Response) -> UploadResponse:
        if not can_upload(user.roles, body.collection):
            audit.record(
                user=user.sub,
                username=user.username,
                action="documents",
                status="forbidden",
                collection=body.collection,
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
            audit.record(user=user.sub, username=user.username, action="documents", status="error",
                         reason="guardrail unavailable")  # fmt: skip
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE, "safety check unavailable"
            ) from None
        except Exception:
            audit.record(user=user.sub, username=user.username, action="documents", status="error")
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
            if quarantined:
                detail["sentinel_reason"] = sentinel.get("reason")
        audit.record(
            user=user.sub, username=user.username, action="documents",
            status="quarantined" if quarantined else "ok",
            collection=body.collection, source=doc.source, chunks=len(doc.chunk_ids), **detail,
        )  # fmt: skip
        return UploadResponse(
            source=doc.source, chunks=len(doc.chunk_ids), allowed_roles=doc.allowed_roles,
            quarantined=quarantined,
        )  # fmt: skip

    # --- administration: monitoring and human review (ADMIN permission) -------------------

    def current_admin(request: Request, user: CurrentUser) -> User:
        if ADMIN not in user.roles:
            audit.record(
                user=user.sub, username=user.username,
                action=request.url.path.strip("/"), status="forbidden",
            )  # fmt: skip
            raise HTTPException(status.HTTP_403_FORBIDDEN, "administrators only")
        return user

    Admin = Annotated[User, Depends(current_admin)]

    def upstream(action: str, user: User, fn):
        """Run a review operation; unexpected failures become an audited 502."""
        try:
            return fn()
        except (NotQuarantined, SelfReview, VersionChanged):
            raise
        except Exception:
            audit.record(user=user.sub, username=user.username, action=action, status="error")
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, "upstream error") from None

    def upload_history() -> tuple[dict[str, str], dict[str, dict]]:
        """Names by subject id, and the latest quarantine event of each source."""
        events = audit.read(limit=5000, action="documents")
        names: dict[str, str] = {}
        flagged: dict[str, dict] = {}
        for e in events:  # newest first
            if e.get("username"):
                names.setdefault(e["user"], e["username"])
            if e.get("status") == "quarantined":
                flagged.setdefault(e.get("source", ""), e)
        return names, flagged

    def describe(info, names: dict, flagged: dict | None = None) -> dict:
        item = {**vars(info), "uploaded_by": names.get(info.uploaded_by, info.uploaded_by)}
        if flagged is not None:
            event = flagged.get(info.source, {})
            item.update(flagged_by=event.get("quarantined_by"), score=event.get("sentinel_score"),
                        reason=event.get("sentinel_reason"))  # fmt: skip
        return item

    @app.get("/admin/audit")
    def audit_route(
        user: Admin,
        limit: Annotated[int, Query(ge=1, le=500)] = 200,
        action: Annotated[str | None, Query(max_length=60)] = None,
        outcome: Annotated[str | None, Query(max_length=60)] = None,
    ) -> list[dict]:
        return audit.read(limit=limit, action=action, status=outcome)

    @app.get("/admin/uploads", response_model=list[DocumentItem])
    def uploads_route(user: Admin) -> list[dict]:
        docs = upstream("admin/uploads", user, review.uploads)
        names, _ = upload_history()
        return [describe(d, names) for d in docs]

    @app.get("/admin/quarantine", response_model=list[QuarantineItem])
    def quarantine_route(user: Admin) -> list[dict]:
        docs = upstream("admin/quarantine", user, review.quarantined)
        names, flagged = upload_history()
        return [describe(d, names, flagged) for d in docs]

    @app.get("/admin/quarantine/document", response_model=QuarantineDetail)
    def inspect_route(
        user: Admin, source: Annotated[str, Query(min_length=1, max_length=300)]
    ) -> dict:
        try:
            doc = upstream("review", user, lambda: review.inspect(source))
        except NotQuarantined:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "not in quarantine") from None
        # The text may belong to any department, so every look at it is recorded.
        audit.record(user=user.sub, username=user.username, action="review", status="viewed",
                     source=source)  # fmt: skip
        names, flagged = upload_history()
        return {**describe(doc.info, names, flagged), "version": doc.version,
                "content": doc.content}  # fmt: skip

    @app.post("/admin/quarantine/decision", response_model=DecisionResponse)
    def decision_route(body: DecisionRequest, user: Admin) -> DecisionResponse:
        def refuse(outcome: str) -> None:
            audit.record(user=user.sub, username=user.username, action="review", status=outcome,
                         source=body.source)  # fmt: skip

        release = body.decision == "release"
        try:
            upstream("review", user, lambda: review.decide(
                body.source, version=body.version, reviewer=user.sub, release=release
            ))  # fmt: skip
        except NotQuarantined:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "not in quarantine") from None
        except SelfReview:
            refuse("forbidden")
            raise HTTPException(status.HTTP_403_FORBIDDEN, "own upload") from None
        except VersionChanged:
            refuse("changed")
            raise HTTPException(status.HTTP_409_CONFLICT, "document changed") from None
        outcome = "released" if release else "rejected"
        audit.record(user=user.sub, username=user.username, action="review", status=outcome,
                     source=body.source)  # fmt: skip
        return DecisionResponse(source=body.source, status=outcome)

    # --- user administration -----------------------------------------------------------

    def manage(user: User, outcome: str, fn, *, target_id: str = "", target: str = ""):
        """Run one account change: no self-service, always audited, old tokens cut off."""

        def log(result: str, name: str = target, uid: str = target_id) -> None:
            audit.record(user=user.sub, username=user.username, action="users", status=result,
                         target=name or uid, target_id=uid)  # fmt: skip

        if target_id == user.sub:  # also guarantees that one administrator always remains
            log("forbidden", user.username)
            raise HTTPException(status.HTTP_403_FORBIDDEN, "own account")
        try:
            result = fn()
        except UserNotFound:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such user") from None
        except UserConflict:
            raise HTTPException(status.HTTP_409_CONFLICT, "username or email in use") from None
        except UserInvalid:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "profile refused") from None
        except Exception:
            log("error")
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, "upstream error") from None
        finally:
            if target_id:  # even after a partial failure: signing in again is harmless
                revocations.revoke(target_id)
        account = result[0] if isinstance(result, tuple) else result
        log(outcome, account.username, account.id)
        return result

    def once(response: Response, result: tuple[Account, str]) -> UserWithPassword:
        response.headers["Cache-Control"] = "no-store"
        return UserWithPassword(user=result[0], temporary_password=result[1])

    @app.get("/admin/users", response_model=list[Account])
    def users_route(user: Admin) -> list[Account]:
        return upstream("users", user, users.list)

    @app.post("/admin/users", response_model=UserWithPassword,
              status_code=status.HTTP_201_CREATED)  # fmt: skip
    def create_user_route(body: UserCreate, user: Admin, response: Response) -> UserWithPassword:
        return once(response, manage(
            user, "created", lambda: users.create(**body.model_dump()), target=body.username
        ))  # fmt: skip

    @app.post("/admin/users/{user_id}", response_model=Account)
    def update_user_route(user_id: UUID, body: UserUpdate, user: Admin) -> Account:
        uid = str(user_id)
        return manage(user, "updated", lambda: users.update(uid, **body.model_dump()),
                      target_id=uid)  # fmt: skip

    @app.post("/admin/users/{user_id}/quarantine", response_model=Account)
    def quarantine_user_route(user_id: UUID, user: Admin) -> Account:
        uid = str(user_id)
        return manage(user, "quarantined", lambda: users.quarantine(uid), target_id=uid)

    @app.post("/admin/users/{user_id}/restore", response_model=UserWithPassword)
    def restore_user_route(user_id: UUID, user: Admin, response: Response) -> UserWithPassword:
        uid = str(user_id)
        return once(response, manage(user, "restored", lambda: users.restore(uid), target_id=uid))

    @app.post("/admin/users/{user_id}/delete", response_model=Account)
    def delete_user_route(user_id: UUID, user: Admin) -> Account:
        uid = str(user_id)
        return manage(user, "deleted", lambda: users.delete(uid), target_id=uid)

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
