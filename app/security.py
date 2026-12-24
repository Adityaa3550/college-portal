"""Passwords, sessions, emailed tokens, CSRF, rate limits and per-route access rules."""
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from threading import BoundedSemaphore
from urllib.parse import quote, urlsplit

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session, joinedload

from .config import get_settings
from .db import get_db
from .models import RateLimitHit, User, UserSession, UserToken

SESSION_LIFETIME = {"viewer": timedelta(days=14), "admin": timedelta(hours=12)}
TOKEN_LIFETIME = {"verify": timedelta(hours=24), "reset": timedelta(minutes=30),
                  "invite": timedelta(days=3)}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


# --- Passwords -------------------------------------------------------------
# OWASP's low-memory Argon2id setting; the semaphore caps memory use on a small server.
_hasher = PasswordHasher(memory_cost=19456, time_cost=2, parallelism=1)
_hash_slots = BoundedSemaphore(4)
MIN_PASSWORD, MAX_PASSWORD = 10, 128
_COMMON = {"password12", "password123", "password1234", "1234567890", "0123456789", "qwertyuiop",
           "qwerty12345", "admin@12345", "administrator", "iloveyou123", "welcome123", "abcd123456"}


def hash_password(password: str) -> str:
    with _hash_slots:
        return _hasher.hash(password)


_DUMMY_HASH = hash_password(secrets.token_hex(16))


def verify_password(password_hash: str | None, password: str) -> bool:
    """Always does the work, so response time does not reveal whether an account exists."""
    try:
        with _hash_slots:
            ok = _hasher.verify(password_hash or _DUMMY_HASH, password[:MAX_PASSWORD])
        return ok and password_hash is not None
    except (VerificationError, InvalidHashError):
        return False


def password_problem(password: str, *, email: str = "", name: str = "") -> str | None:
    low = password.lower()
    if len(password) < MIN_PASSWORD:
        return f"Use at least {MIN_PASSWORD} characters."
    if len(password) > MAX_PASSWORD:
        return f"Use at most {MAX_PASSWORD} characters."
    if low in _COMMON or len(set(low)) < 4:
        return "That password is too easy to guess."
    if low in {email.lower(), name.lower().replace(" ", "")}:
        return "Don't use your name or email as your password."
    return None


# --- Sessions --------------------------------------------------------------
def _cookie_name(name: str) -> str:
    return f"__Host-{name}" if get_settings().production else name


def _set_cookie(response: Response, name: str, value: str, max_age: int | None) -> None:
    response.set_cookie(_cookie_name(name), value, max_age=max_age, httponly=True, samesite="lax",
                        secure=get_settings().production, path="/")


def start_session(db: Session, response: Response, user: User) -> None:
    token = secrets.token_urlsafe(32)
    lifetime = SESSION_LIFETIME[user.role]
    db.execute(delete(UserSession).where(UserSession.expires_at < utcnow()))
    db.add(UserSession(token_hash=digest(token), user_id=user.id, expires_at=utcnow() + lifetime))
    user.last_login_at = utcnow()
    _set_cookie(response, "session", token, int(lifetime.total_seconds()))


def end_session(db: Session, request: Request, response: Response) -> None:
    if token := request.cookies.get(_cookie_name("session")):
        db.execute(delete(UserSession).where(UserSession.token_hash == digest(token)))
    response.delete_cookie(_cookie_name("session"), path="/", httponly=True, samesite="lax",
                           secure=get_settings().production)


def end_all_sessions(db: Session, user_id: int) -> None:
    db.execute(delete(UserSession).where(UserSession.user_id == user_id))


def current_user(request: Request, db: Session = Depends(get_db)) -> User | None:
    """The role is read from the database on every request, never from the cookie or a form."""
    user = None
    if token := request.cookies.get(_cookie_name("session")):
        session = db.scalar(select(UserSession).options(joinedload(UserSession.user)).where(
            UserSession.token_hash == digest(token), UserSession.expires_at > utcnow()))
        if session and session.user.is_active:
            # An account promoted to admin mid-session still gets the shorter admin limit.
            if utcnow() - session.created_at < SESSION_LIFETIME[session.user.role]:
                user = session.user
    request.state.user = user
    return user


# --- Access rules: every route must carry exactly one -----------------------
class Access:
    def __init__(self, level: str):
        self.level = level

    def __call__(self, request: Request, user: User | None = Depends(current_user)) -> User | None:
        if self.level == "public":
            return user
        if user is None:
            if request.method == "GET" and "text/html" in request.headers.get("accept", ""):
                target = request.url.path + (f"?{request.url.query}" if request.url.query else "")
                raise HTTPException(303, headers={"Location": f"/login?next={quote(target, safe='')}"})
            raise HTTPException(401, "Please sign in.")
        if self.level == "admin" and user.role != "admin":
            raise HTTPException(403, "This page is for admins.")
        return user


public = Access("public")
signed_in = Access("signed_in")
admin_only = Access("admin")


def route_access(route) -> list[str]:
    dependant = getattr(route, "dependant", None)
    return [d.call.level for d in dependant.dependencies if isinstance(d.call, Access)] if dependant else []


def safe_next(target: str | None) -> str | None:
    """Only allow redirects to a path on this site."""
    if not target or not target.startswith("/") or target.startswith("//") or "\\" in target \
            or any(ord(c) < 32 for c in target):
        return None
    parts = urlsplit(target)
    return None if parts.scheme or parts.netloc else target


# --- CSRF ------------------------------------------------------------------
def csrf_token(request: Request) -> str:
    """Tied to a random browser cookie and to the session, so it changes at sign-in."""
    seed = request.cookies.get(_cookie_name("csrf")) or getattr(request.state, "csrf_seed", None)
    if not seed:
        seed = request.state.csrf_seed = secrets.token_urlsafe(24)
    session = request.cookies.get(_cookie_name("session"), "")
    return hmac.new(get_settings().secret_key.encode(), f"csrf|{seed}|{session}".encode(),
                    hashlib.sha256).hexdigest()


def save_csrf_cookie(request: Request, response: Response) -> None:
    if seed := getattr(request.state, "csrf_seed", None):
        _set_cookie(response, "csrf", seed, None)


async def csrf_protect(request: Request) -> None:
    if request.method in SAFE_METHODS:
        return
    origin = request.headers.get("origin")
    if origin and urlsplit(origin).netloc != request.headers.get("host"):
        raise HTTPException(403, "This request came from another site.")
    sent = request.headers.get("x-csrf-token") or (await request.form()).get("csrf_token")
    has_seed = request.cookies.get(_cookie_name("csrf"))
    if not has_seed or not isinstance(sent, str) \
            or not hmac.compare_digest(sent.encode(), csrf_token(request).encode()):
        raise HTTPException(403, "This form has expired. Go back, refresh the page and try again.")


# --- Rate limits, stored in the database so every server process shares them --
def client_ip(request: Request) -> str:
    hops = get_settings().trusted_proxy_count
    if hops:
        # Count from the right: entries further left are supplied by the client.
        chain = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
        if len(chain) >= hops:
            return chain[-hops]
    return request.client.host if request.client else "unknown"


def allow(db: Session, name: str, subject: str, limit: int, window: timedelta) -> bool:
    """Records the attempt before counting, so parallel attempts cannot slip past the limit."""
    key = digest(f"{name}|{subject}")
    db.add(RateLimitHit(key=key))
    db.execute(delete(RateLimitHit).where(RateLimitHit.at < func.now() - timedelta(days=1)))
    db.commit()
    count = db.scalar(select(func.count()).select_from(RateLimitHit).where(
        RateLimitHit.key == key, RateLimitHit.at > func.now() - window))
    return count <= limit


def clear_limit(db: Session, name: str, subject: str) -> None:
    db.execute(delete(RateLimitHit).where(RateLimitHit.key == digest(f"{name}|{subject}")))


# --- Emailed single-use links ------------------------------------------------
def issue_token(db: Session, user: User, purpose: str) -> str:
    token = secrets.token_urlsafe(32)
    db.execute(update(UserToken).where(UserToken.user_id == user.id, UserToken.purpose == purpose,
                                       UserToken.used_at.is_(None)).values(used_at=func.now()))
    db.add(UserToken(token_hash=digest(token), purpose=purpose, user_id=user.id,
                     expires_at=utcnow() + TOKEN_LIFETIME[purpose]))
    return token


def _live_token(token: str, purposes: tuple[str, ...]):
    return (UserToken.token_hash == digest(token), UserToken.purpose.in_(purposes),
            UserToken.used_at.is_(None), UserToken.expires_at > func.now())


def token_user(db: Session, token: str, *purposes: str) -> User | None:
    return db.scalar(select(User).join(UserToken, UserToken.user_id == User.id).where(
        *_live_token(token, purposes), User.is_active))


def use_token(db: Session, token: str, *purposes: str) -> User | None:
    """One UPDATE claims the token, so two simultaneous requests cannot both use it."""
    user_id = db.scalar(update(UserToken).where(*_live_token(token, purposes))
                        .values(used_at=func.now()).returning(UserToken.user_id))
    user = db.get(User, user_id) if user_id else None
    return user if user and user.is_active else None
