"""WorkflowHub sign-in.

The user's PLATFORM TOKEN is the session. The browser sends it on every call as
`Authorization: Bearer <token>` (or `X-Auth-Token`), and the CRM asks the
platform's auth service who owns it — the browser never asserts an identity.
Calls forwarded by WorkflowHub on behalf of another app or an AI agent carry a
signed `X-Wfh-User` header instead.

Every failure is fail-closed: a bad, expired or unverifiable token is a 401, an
unreachable auth service is a 503, and neither ever yields a user.

Routes live at /api/auth/* (not /api/v1) because that is where the platform
looks for `platform-config` and where its sign-in helper posts.
"""

from __future__ import annotations

import logging
import threading
import time

import httpx
import jwt
from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.core import context
from app.core.config import settings
from app.core.ratelimit import RateLimiter
from app.db.session import get_db
from app.models.org import Organization, User
from app.services import audit, identity

logger = logging.getLogger("crm.auth")

CACHE_SECONDS = 60
_cache: dict[str, tuple[float, dict]] = {}
_lock = threading.Lock()


def _auth_url(path: str) -> str:
    return f"{settings.WFH_AUTH_SERVICE_URL.rstrip('/')}{path}"


def fetch_token_details(token: str) -> dict:
    """Ask the auth service who owns `token`. Raises 401 / 503; never returns falsy."""
    try:
        r = httpx.get(_auth_url("/tokens/details"), headers={"X-Auth-Token": token}, timeout=8)
    except httpx.HTTPError as exc:
        logger.warning("[auth] auth service unreachable: %s", type(exc).__name__)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Auth service unavailable") from exc
    if r.status_code != 200:
        # The body tells an expired token apart from one minted elsewhere. It is
        # an error message, not a credential; the token itself is never logged.
        logger.warning("[auth] token rejected (%s): %s", r.status_code, (r.text or "")[:200])
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired platform session")
    try:
        info = r.json() or {}
    except ValueError:
        info = {}
    if not info.get("sub"):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired platform session")
    return info


def verify_platform_token(token: str) -> dict:
    """`fetch_token_details`, cached for a minute per token."""
    now = time.monotonic()
    with _lock:
        hit = _cache.get(token)
        if hit and hit[0] > now:
            return hit[1]
    info = fetch_token_details(token)
    with _lock:
        if len(_cache) > 1000:
            _cache.clear()
        _cache[token] = (now + CACHE_SECONDS, info)
    return info


def clear_cache() -> None:
    with _lock:
        _cache.clear()


def _user_from_token(db: Session, token: str) -> User:
    info = verify_platform_token(token)
    return identity.sync_user(db, info["sub"], info.get("email"), info.get("full_name") or info.get("name"))


def _user_from_forwarded(db: Session, header: str) -> User:
    if not settings.WFH_APP_API_SECRET:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "App API is not enabled")
    try:
        claims = jwt.decode(
            header,
            settings.WFH_APP_API_SECRET,
            algorithms=["HS256"],
            audience=settings.WFH_APP_API_AUDIENCE or None,
            issuer="workflowhub",
        )
    except jwt.PyJWTError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid X-Wfh-User") from exc
    if not claims.get("sub"):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid X-Wfh-User")
    return identity.sync_user(db, claims["sub"], claims.get("email"), claims.get("name"))


def bearer(authorization: str | None) -> str:
    scheme, _, token = (authorization or "").partition(" ")
    return token.strip() if scheme.lower() == "bearer" else ""


def current_user(
    authorization: str | None = Header(default=None),
    x_auth_token: str | None = Header(default=None),
    x_wfh_user: str | None = Header(default=None),
    x_dev_user: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> User:
    """Use on every route: the signed-in user, or 401."""
    if settings.AUTH_MODE == "dev":
        user = identity.dev_user(db, x_dev_user)
    elif x_wfh_user:
        user = _user_from_forwarded(db, x_wfh_user)
    else:
        token = bearer(authorization) or (x_auth_token or "").strip()
        if not token:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not signed in")
        user = _user_from_token(db, token)
    context.user_id.set(user.id)
    if not user.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Your CRM account is disabled.")
    return user


def require_admin(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)) -> User:
    if not user.is_admin:
        # A refused attempt is worth knowing about: a curious user, or a
        # missing entry in CRM_ADMIN_EMAILS.
        audit.record(db, user.organization_id, "auth.forbidden", actor=user,
                     summary=f"Refused {request.method} {request.url.path}: admin only")
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only a CRM admin can do this.")
    return user


# ------------------------------------------------------------------ routes
router = APIRouter(prefix="/auth", tags=["auth"])


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    email: str | None
    full_name: str
    role: str
    organization_id: int


class OrganizationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    slug: str


class SessionOut(BaseModel):
    user: UserOut
    organization: OrganizationOut
    auth_mode: str
    #: False when CRM_ADMIN_EMAILS is empty — nobody can assign or delete.
    admin_configured: bool


def _session(db: Session, user: User) -> SessionOut:
    return SessionOut(
        user=user,
        organization=db.get(Organization, user.organization_id),
        auth_mode=settings.AUTH_MODE,
        admin_configured=bool(settings.admin_emails) or settings.AUTH_MODE == "dev",
    )


@router.get("/platform-config")
def platform_config():
    """Public. `sso_enabled: true` tells WorkflowHub to put its sign-in gate in front."""
    return {"sso_enabled": settings.AUTH_MODE == "platform", "auth_mode": settings.AUTH_MODE}


class TokenIn(BaseModel):
    token: str


@router.post("/platform-session")
def platform_session(body: TokenIn, db: Session = Depends(get_db)):
    """Auto-login: verify the platform token the browser hands over."""
    if settings.AUTH_MODE != "platform":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Platform sign-in is not enabled")
    user = _user_from_token(db, body.token.strip())
    context.user_id.set(user.id)
    if not user.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Your CRM account is disabled.")
    logger.info("[auth] signed in", extra={"fields": {"user": user.id, "role": user.role}})
    audit.record(db, user.organization_id, "auth.sign_in", actor=user, target_type="user", target_id=user.id,
                 summary=f"Signed in as {user.role}")
    return {"access_token": body.token.strip(), **_session(db, user).model_dump()}


class LoginIn(BaseModel):
    email: str
    password: str


#: Failed sign-ins per email address (15 min), and across everyone (per minute).
#: Keyed on the account being tried, not the IP: behind the platform's gateway
#: the address we see is not the caller's.
login_failures = RateLimiter(limit=max(1, settings.LOGIN_FAILURES_PER_15_MIN), window_seconds=15 * 60)
login_failures_all = RateLimiter(limit=100, window_seconds=60)


def _too_many_logins(wait: int) -> HTTPException:
    return HTTPException(status.HTTP_429_TOO_MANY_REQUESTS,
                         f"Too many failed sign-ins. Try again in {max(1, wait // 60) if wait >= 60 else wait} "
                         f"{'min' if wait >= 60 else 's'}.", headers={"Retry-After": str(wait)})


@router.post("/login")
def login(body: LoginIn, db: Session = Depends(get_db)):
    """Fallback form when opened outside the platform: the PLATFORM email + password."""
    if settings.AUTH_MODE != "platform":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Platform sign-in is not enabled")
    account = body.email.strip().lower()[:320]
    if wait := max(login_failures.retry_after(account), login_failures_all.retry_after("all")):
        raise _too_many_logins(wait)
    try:
        r = httpx.post(
            _auth_url("/users/login"),
            json={"email": body.email, "password": body.password},
            timeout=10,
        )
    except httpx.HTTPError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Auth service unavailable") from exc
    try:
        data = r.json() or {}
    except ValueError:
        data = {}
    if r.status_code != 200 or not data.get("access_token"):
        login_failures.hit(account)
        login_failures_all.hit("all")
        logger.warning("[auth] password sign-in refused", extra={"fields": {"status": r.status_code}})
        detail = data.get("detail")
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            detail if isinstance(detail, str) and detail else "Wrong email or password",
        )
    login_failures.reset(account)
    return platform_session(TokenIn(token=data["access_token"]), db)


@router.get("/me", response_model=SessionOut)
def me(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _session(db, user)
