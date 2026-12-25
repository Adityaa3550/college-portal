import re
from datetime import timedelta

from fastapi import APIRouter, BackgroundTasks, Depends, Form, Request
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..models import User
from ..security import (allow, clear_limit, client_ip, end_session, issue_token, password_problem,
                        public, safe_next, start_session, token_user, use_token, verify_password)
from ..services.accounts import record, set_password
from ..services.mailer import queue
from ..web import go, landing, page

router = APIRouter(dependencies=[Depends(public)])
EMAIL = re.compile(r"[^\s@<>\"',;:]+@[^\s@<>\"',;:]+\.[^\s@<>\"',;:.]+")
TOO_MANY = "Too many attempts. Please wait 15 minutes and try again."
SET_PASSWORD = ("verify", "invite", "reset")


def clean_email(value: str) -> str | None:
    value = value.strip().lower()
    return value if len(value) <= 254 and EMAIL.fullmatch(value) else None


def clean_name(value: str) -> str:
    return " ".join("".join(c for c in value if c.isprintable()).split())[:120]


@router.get("/login")
def login_page(request: Request, next: str = ""):
    if request.state.user:
        return go(safe_next(next) or landing(request.state.user))
    return page(request, "auth/login.html", next=safe_next(next) or "", email="", error=None)


@router.post("/login")
def login(request: Request, email: str = Form(""), password: str = Form(""), next: str = Form(""),
          db: Session = Depends(get_db)):
    address = email.strip().lower()[:254]
    pair = f"{address}|{client_ip(request)}"
    window = timedelta(minutes=15)
    # The per-address limit is high, because a whole campus can share one internet address.
    allowed = [allow(db, "login-pair", pair, 5, window),
               allow(db, "login-email", address, 30, window),
               allow(db, "login-ip", client_ip(request), 300, window)]

    def fail(error: str, status: int):
        return page(request, "auth/login.html", status=status, next=safe_next(next) or "",
                    email=address, error=error)

    if not all(allowed):
        return fail(TOO_MANY, 429)
    user = db.scalar(select(User).where(User.email == address))
    ok = verify_password(user.password_hash if user else None, password)
    if not (ok and user.is_active):
        return fail("That email and password don't match.", 401)
    clear_limit(db, "login-pair", pair)
    # Where you land depends on the stored role, not on the tab that was open.
    response = go(safe_next(next) or landing(user))
    end_session(db, request, response)
    start_session(db, response, user)
    record(db, user, "account.signed_in")
    db.commit()
    return response


@router.post("/logout")
def logout(request: Request, db: Session = Depends(get_db)):
    response = go("/login?m=signed-out")
    end_session(db, request, response)
    db.commit()
    return response


@router.get("/signup")
def signup_page(request: Request):
    if request.state.user:
        return go(landing(request.state.user))
    return page(request, "auth/signup.html", name="", email="", error=None)


@router.post("/signup")
def signup(request: Request, background: BackgroundTasks, full_name: str = Form(""),
           email: str = Form(""), password: str = Form(""), db: Session = Depends(get_db)):
    name, address = clean_name(full_name), clean_email(email)
    if len(name) < 2 or not address:
        return page(request, "auth/signup.html", status=422, name=name, email=email[:254],
                    error="Please enter your name and a valid email address.")
    if not all([allow(db, "signup-ip", client_ip(request), 100, timedelta(hours=1)),
                allow(db, "mail-to", address, 5, timedelta(hours=1))]):
        return page(request, "auth/signup.html", status=429, name=name, email=address,
                    error=TOO_MANY)
    if not get_settings().emails:
        return signup_now(request, db, name, address, password)
    db.execute(insert(User).values(email=address, full_name=name)
               .on_conflict_do_nothing(index_elements=["email"]))
    user = db.scalar(select(User).where(User.email == address))
    # The page says the same thing either way, so it never reveals who has an account.
    if user.password_hash:
        queue(background, user, "exists", "/login")
    elif user.is_active:
        kind = "invite" if user.role == "admin" else "verify"
        queue(background, user, kind, f"/set-password/{issue_token(db, user, kind)}")
    db.commit()
    return page(request, "auth/check_email.html", email=address)


def signup_now(request: Request, db: Session, name: str, address: str, password: str):
    """Sign-up on a site that can't send email: the password is chosen here and the address stays unproven."""
    def fail(status: int, error: str):
        return page(request, "auth/signup.html", status=status, name=name, email=address, error=error)

    if error := password_problem(password, email=address, name=name):
        return fail(422, error)
    user_id = db.scalar(insert(User).values(email=address, full_name=name)
                        .on_conflict_do_nothing(index_elements=["email"]).returning(User.id))
    if not user_id:  # never touch an existing account here: it could be an invited admin's
        return fail(409, "That email already has an account. Sign in instead, or ask an admin for a new password link.")
    user = db.get(User, user_id)
    set_password(db, user, password, proven=False)
    response = go("/?m=welcome")
    end_session(db, request, response)
    start_session(db, response, user)
    db.commit()
    return response


@router.get("/forgot-password")
def forgot_page(request: Request):
    return page(request, "auth/forgot.html", email="", error=None)


@router.post("/forgot-password")
def forgot(request: Request, background: BackgroundTasks, email: str = Form(""),
           db: Session = Depends(get_db)):
    if not get_settings().emails:
        return forgot_page(request)
    address = clean_email(email)
    if not address:
        return page(request, "auth/forgot.html", status=422, email=email[:254],
                    error="Please enter a valid email address.")
    if not all([allow(db, "forgot-ip", client_ip(request), 100, timedelta(hours=1)),
                allow(db, "mail-to", address, 5, timedelta(hours=1))]):
        return page(request, "auth/forgot.html", status=429, email=address, error=TOO_MANY)
    user = db.scalar(select(User).where(User.email == address, User.is_active))
    if user:
        kind = "reset" if user.password_hash else "invite" if user.role == "admin" else "verify"
        queue(background, user, kind, f"/set-password/{issue_token(db, user, kind)}")
    db.commit()
    return page(request, "auth/check_email.html", email=address)


@router.get("/set-password/{token}")
def set_password_page(request: Request, token: str, db: Session = Depends(get_db)):
    account = token_user(db, token, *SET_PASSWORD)
    return page(request, "auth/set_password.html", status=200 if account else 410,
                account=account, error=None)


@router.post("/set-password/{token}")
def set_password_submit(request: Request, token: str, password: str = Form(""),
                        full_name: str = Form(""), db: Session = Depends(get_db)):
    account = token_user(db, token, *SET_PASSWORD)
    if not account:
        return page(request, "auth/set_password.html", status=410, account=None, error=None)
    if error := password_problem(password, email=account.email, name=account.full_name):
        return page(request, "auth/set_password.html", status=422, account=account, error=error)
    account = use_token(db, token, *SET_PASSWORD)
    if not account:
        return page(request, "auth/set_password.html", status=410, account=None, error=None)
    if account.email_verified_at is None and len(name := clean_name(full_name)) >= 2:
        account.full_name = name
    set_password(db, account, password, proven=get_settings().emails)  # otherwise an admin passed the link on
    response = go(landing(account) + "?m=welcome")
    start_session(db, response, account)
    db.commit()
    return response
