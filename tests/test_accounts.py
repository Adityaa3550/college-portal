import json
import re
import threading
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from fastapi import FastAPI
from fastapi.routing import iter_route_contexts
from sqlalchemy import func, select, update

from app import main, security
from app.config import Settings
from app.models import Participant, Registration, User, UserSession, UserToken
from app.security import route_access, safe_next
from app.services import importer, mailer

from .conftest import PASSWORD

ROUTES = [(c.path, sorted(c.methods)[0], route_access(c)[0])
          for c in iter_route_contexts(main.app.routes) if c.path not in ("/static", "/media")]


# --- Who can open what -------------------------------------------------------
def fill(path):
    return re.sub(r"{\w+_id}", "1", path).replace("{token}", "sample").replace("{slug}", "sample")


@pytest.mark.parametrize("path,method,level", ROUTES)
@pytest.mark.parametrize("who", ["visitor", "viewer", "admin"])
def test_every_route_enforces_its_rule(browser, make_user, path, method, level, who):
    if who != "visitor":
        make_user(who)
        browser.sign_in(who)
    # Valid CSRF token, so a refusal can only come from the access rule.
    r = browser.request(method, fill(path), headers={"x-csrf-token": browser.token(), "accept": "application/json"})
    if level == "public" or who == "admin" or (level == "signed_in" and who == "viewer"):
        # An empty sign-in form is itself answered with 401.
        assert r.status_code not in ((403,) if path == "/login" else (401, 403))
    else:
        assert r.status_code == (401 if who == "visitor" else 403)


def test_expected_access_list():
    """Changing who can open a page must be a deliberate edit here too."""
    assert {p for p, _, lvl in ROUTES if lvl == "admin"} == {p for p, _, _ in ROUTES if p.startswith("/admin")}
    assert {(p, lvl) for p, _, lvl in ROUTES if lvl == "signed_in"} == {
        (p, "signed_in") for p in ("/my-events", "/events/{slug}", "/my-events/{registration_id}/feedback",
                                   "/my-events/{registration_id}/certificate")}


def test_route_without_a_rule_is_reported():
    app = FastAPI()
    app.get("/oops")(lambda: 1)
    assert "/oops" in main.undeclared_routes(app)


def test_visitor_is_sent_to_login_and_back(browser, make_user):
    make_user("viewer")
    r = browser.get("/my-events")
    assert r.headers["location"] == "/login?next=%2Fmy-events"
    assert browser.sign_in("viewer", next="/my-events").headers["location"] == "/my-events"


# --- Signing in --------------------------------------------------------------
@pytest.mark.parametrize("role,lands", [("viewer", "/"), ("admin", "/admin")])
def test_role_comes_from_database_not_the_form(browser, make_user, role, lands):
    make_user(role)
    other = "admin" if role == "viewer" else "viewer"
    r = browser.sign_in(role, role=other, tab=other)
    assert r.status_code == 303 and r.headers["location"] == lands


def test_role_change_and_disabling_apply_at_once(browser, make_user, db):
    user = make_user("admin")
    browser.sign_in("admin")
    assert browser.get("/admin").status_code == 200
    db.execute(update(User).values(role="viewer")); db.commit()
    assert browser.get("/admin").status_code == 403
    db.execute(update(User).where(User.id == user.id).values(is_active=False)); db.commit()
    assert browser.get("/my-events").status_code == 303


def test_wrong_password_and_unknown_email_look_the_same(browser, make_user):
    make_user("viewer")
    a = browser.post_form("/login", email="viewer@example.test", password="wrong-password")
    b = browser.post_form("/login", email="nobody@example.test", password="wrong-password")
    assert a.status_code == b.status_code == 401
    assert a.text.replace("viewer@", "x@") == b.text.replace("nobody@", "x@")


def test_login_is_limited_even_with_the_right_password(browser, make_user):
    make_user("viewer")
    for _ in range(5):
        assert browser.post_form("/login", email="viewer@example.test", password="nope").status_code == 401
    assert browser.sign_in("viewer").status_code == 429


def test_forwarded_address_is_ignored_without_a_proxy(browser, make_user):
    make_user("viewer")
    codes = [browser.post_form("/login", headers={"x-forwarded-for": f"9.9.9.{i}"},
                               email="viewer@example.test", password="nope").status_code for i in range(6)]
    assert codes[-1] == 429


def test_sign_out_ends_the_session_on_the_server(browser, make_user, db):
    make_user("viewer")
    browser.sign_in("viewer")
    old = browser.cookies["session"]
    browser.post_form("/logout", page="/my-events")
    assert db.scalar(select(func.count()).select_from(UserSession)) == 0
    browser.cookies.set("session", old)
    assert browser.get("/my-events").status_code == 303


def test_expired_session_is_refused(browser, make_user, db):
    make_user("viewer")
    browser.sign_in("viewer")
    db.execute(update(UserSession).values(expires_at=func.now() - timedelta(seconds=1))); db.commit()
    assert browser.get("/my-events").status_code == 303


def test_secrets_are_not_stored_in_plain_text(browser, make_user, db):
    user = make_user("viewer")
    browser.sign_in("viewer")
    assert user.password_hash.startswith("$argon2id$")
    assert db.scalar(select(UserSession.token_hash)) != browser.cookies["session"]


@pytest.mark.parametrize("target", ["https://evil.test", "//evil.test", "/\\evil.test", "javascript:x", "/a\nb", ""])
def test_unsafe_redirects_are_dropped(target):
    assert safe_next(target) is None


# --- CSRF --------------------------------------------------------------------
def test_forms_need_a_token_from_this_site(browser, make_user):
    make_user("admin")
    browser.sign_in("admin")
    data = {"full_name": "New Admin", "email": "new@example.test"}
    assert browser.post("/admin/people/invite", data=data).status_code == 403
    assert browser.post("/admin/people/invite", data=data | {"csrf_token": "0" * 64}).status_code == 403
    r = browser.post_form("/admin/people/invite", page="/admin/people", headers={"origin": "http://evil.test"}, **data)
    assert r.status_code == 403


def test_token_from_before_sign_in_stops_working(browser, make_user):
    make_user("viewer")
    early = browser.token()
    browser.sign_in("viewer")
    assert browser.post("/logout", data={"csrf_token": early}).status_code == 403


# --- Sign-up, invitations and password reset -----------------------------------
def test_sign_up_is_always_a_viewer_and_links_own_history(browser, db, outbox):
    db.add(Participant(roll_number="R1", full_name="Old Me", email="me@example.test")); db.commit()
    browser.post_form("/signup", page="/signup", full_name="Me", email="ME@example.test", role="admin")
    assert db.scalar(select(Participant.user_id)) is None  # nothing is linked until the email is proven
    link = outbox()[-1]
    r = browser.post_form(link, page=link, password=PASSWORD, full_name="Me Too")
    assert r.headers["location"] == "/?m=welcome"
    user = db.scalar(select(User))
    assert (user.role, user.full_name) == ("viewer", "Me Too")
    assert db.scalar(select(Participant.user_id)) == user.id
    assert browser.get(link).status_code == 410  # works once


def test_shared_email_is_not_linked_automatically(browser, db, outbox):
    db.add_all(Participant(roll_number=f"R{i}", full_name="X", email="me@example.test") for i in (1, 2)); db.commit()
    browser.post_form("/signup", page="/signup", full_name="Me", email="me@example.test")
    link = outbox()[-1]
    browser.post_form(link, page=link, password=PASSWORD)
    assert db.scalars(select(Participant.user_id)).all() == [None, None]


def test_sign_up_does_not_reveal_existing_accounts(browser, make_user, outbox):
    make_user("viewer")
    a = browser.post_form("/signup", page="/signup", full_name="Someone", email="viewer@example.test")
    b = browser.post_form("/signup", page="/signup", full_name="Someone", email="fresh@example.test")
    assert a.status_code == b.status_code == 200
    assert a.text.replace("viewer@", "x@") == b.text.replace("fresh@", "x@")
    assert outbox()[0] == "/login"  # the existing person gets a sign-in link, not a password link


def test_reset_signs_out_other_devices(browser, make_user, db, outbox):
    make_user("viewer")
    browser.sign_in("viewer")
    old = browser.cookies["session"]
    browser.cookies.clear()
    browser.post_form("/forgot-password", page="/forgot-password", email="viewer@example.test")
    link = outbox()[-1]
    assert browser.post_form(link, page=link, password="short").status_code == 422
    assert browser.post_form(link, page=link, password="a brand new secret").status_code == 303
    browser.cookies.clear()
    browser.cookies.set("session", old)
    assert browser.get("/my-events").status_code == 303


def test_newer_or_expired_links_replace_old_ones(browser, make_user, db, outbox):
    make_user("viewer")
    for _ in range(2):
        browser.post_form("/forgot-password", page="/forgot-password", email="viewer@example.test")
    first, second = outbox()
    assert (browser.get(first).status_code, browser.get(second).status_code) == (410, 200)
    db.execute(update(UserToken).values(expires_at=func.now() - timedelta(seconds=1))); db.commit()
    assert browser.get(second).status_code == 410


def test_admin_invitation(browser, make_user, db, outbox):
    make_user("admin")
    browser.sign_in("admin")
    form = dict(page="/admin/people", full_name="New Admin", email="new@example.test")
    assert browser.post_form("/admin/people/invite", **form).status_code == 303
    assert browser.post_form("/admin/people/invite", **form).status_code == 409
    link = outbox()[-1]
    browser.cookies.clear()
    assert browser.post_form(link, page=link, password=PASSWORD).headers["location"] == "/admin?m=welcome"


# --- What visitors and viewers see ----------------------------------------------
def test_only_public_events_are_shown(browser, make_event):
    for status in ("draft", "published", "cancelled", "completed"):
        make_event(status, status=status)
    make_event("archived", status="published", archived_at=security.utcnow())
    codes = {s: browser.get(f"/events/{s}").status_code
             for s in ("draft", "archived", "published", "cancelled", "completed")}
    assert codes == {"draft": 404, "archived": 404, "published": 200, "cancelled": 200, "completed": 200}
    home = browser.get("/").text
    assert "/events/draft" not in home and "/events/archived" not in home and "/events/published" in home


def test_viewer_sees_only_their_own_history_and_no_personal_details(browser, make_user, make_event, db):
    user, event = make_user("viewer"), make_event("talk")
    mine = Participant(user_id=user.id, roll_number="MINE1", full_name="Me")
    other = Participant(roll_number="OTHER1", full_name="Other Person", email="other@example.test", phone="999000111")
    db.add_all([Registration(code="C-MINE", event_id=event.id, participant=mine),
                Registration(code="C-OTHER", event_id=event.id, participant=other)]); db.commit()
    browser.sign_in("viewer")
    pages = "".join(browser.get(p).text for p in ("/", "/events/talk", "/my-events"))
    assert "C-MINE" in pages
    for private in ("C-OTHER", "OTHER1", "Other Person", "other@example.test", "999000111"):
        assert private not in pages


def test_event_text_is_escaped(browser, make_event):
    make_event("x", title="<img src=x onerror=alert(1) ")
    assert "<img src=x" not in browser.get("/").text


def test_security_headers(browser):
    h = browser.get("/").headers
    assert "default-src 'self'" in h["content-security-policy"] and h["x-frame-options"] == "DENY"


# --- Configuration ---------------------------------------------------------------
BASE = dict(secret_key="k" * 40, _env_file=None)


@pytest.mark.parametrize("url", ["postgresql://u:p@ep-x.neon.tech/db", "postgresql://u:p@localhost/db?host=ep-x.neon.tech"])
def test_development_refuses_a_remote_database(url):
    with pytest.raises(ValueError, match="on this computer"):
        Settings(environment="development", database_url=url, **BASE)


def test_production_needs_https_and_email():
    ok = dict(environment="production", database_url="postgresql://u:p@ep-x.neon.tech/db",
              base_url="https://x.test", smtp_host="smtp.x.test", mail_from="a@x.test",
              cloudinary_url="cloudinary://k:s@demo")
    assert Settings(**ok, **BASE).production
    script = {"smtp_host": "", "mail_from": "", "gmail_script_url": "https://script.google.com/macros/s/x/exec"}
    assert Settings(**(ok | script | {"gmail_script_key": "k" * 40}), **BASE).production
    for bad in ({"base_url": "http://x.test"}, {"mail_from": ""}, script | {"gmail_script_key": "short"},
                {"cloudinary_url": "https://x.test"}):
        with pytest.raises(ValueError):
            Settings(**(ok | bad), **BASE)


@pytest.mark.parametrize("answer, works", [("sent", True), ("wrong key", False), ("<html>Sign in</html>", False)])
def test_email_through_google_script(monkeypatch, tmp_path, answer, works):
    """A stand-in for Google, which takes the message and then redirects to the answer."""
    got = []

    class Google(BaseHTTPRequestHandler):
        def do_POST(self):
            got.append(json.loads(self.rfile.read(int(self.headers["content-length"]))))
            self.send_response(302)
            self.send_header("Location", "/answer")
            self.end_headers()

        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(answer.encode())

        log_message = lambda *a: None

    server = HTTPServer(("127.0.0.1", 0), Google)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(mailer.get_settings(), "gmail_script_url", f"http://127.0.0.1:{server.server_port}/exec")
    monkeypatch.setattr(mailer.get_settings(), "gmail_script_key", "k" * 40)
    monkeypatch.setattr(mailer, "OUTBOX", tmp_path / "none")
    try:
        assert mailer.send_test("asha@example.test") is works
        mailer.send_account_email("Asha", "asha@example.test", "reset", "/set-password/abc")  # never raises
    finally:
        server.shutdown()
        server.server_close()
    assert len(got) == 2 and got[1]["key"] == "k" * 40 and got[1]["to"] == "asha@example.test"
    assert "/set-password/abc" in got[1]["body"] and not (tmp_path / "none").exists()


def test_live_site_needs_only_a_database(monkeypatch):
    s = Settings(environment="production", base_url="https://x.test", **BASE | {
        "database_url": "psql 'postgresql://u:p@ep-x.neon.tech/db?sslmode=require'"})
    assert s.database_url == "postgresql+psycopg://u:p@ep-x.neon.tech/db?sslmode=require"
    assert s.photos_in_database and not s.emails
    with pytest.raises(ValueError) as problem:
        Settings(environment="production", base_url="http://x.test", **BASE | {"database_url": "postgresql://u:hidden@h/db"})
    assert "hidden" not in str(problem.value)  # the message ends up in a log


# --- A live site without email ---------------------------------------------------
@pytest.fixture
def no_email(monkeypatch, tmp_path):
    monkeypatch.setattr(security.get_settings(), "environment", "production")
    monkeypatch.setattr(mailer, "OUTBOX", tmp_path / "none")
    yield
    assert not (tmp_path / "none").exists()


@pytest.fixture
def live(browser, no_email):
    browser.base_url = "https://testserver"
    return browser


def test_sign_up_without_email(live, db):
    db.add(Participant(roll_number="R1", full_name="Real Owner", email="me@example.test")); db.commit()
    form = dict(page="/signup", full_name="Me", email="me@example.test")
    assert "Email me a link" not in live.get("/signup").text
    assert live.post_form("/signup", password="short", **form).status_code == 422
    assert live.post_form("/signup", password=PASSWORD, role="admin", **form).headers["location"] == "/?m=welcome"
    user = db.scalar(select(User))
    assert user.role == "viewer" and user.email_verified_at is None
    assert live.get("/my-events").status_code == 200
    live.cookies.clear()
    assert live.sign_in("me").headers["location"] == "/"
    assert live.post_form("/signup", password="another password 1", **form).status_code == 409
    assert live.sign_in("me").status_code == 303  # the password is still the first one


def test_unproven_email_never_receives_history(live, db, make_event):
    make_event("talk"); make_event("old")
    db.add(Participant(roll_number="R1", full_name="Real Owner", email="me@example.test")); db.commit()
    live.post_form("/signup", page="/signup", full_name="Me", email="me@example.test", password=PASSWORD)
    assert live.post_form("/events/talk", action="register").status_code == 303
    owner, mine = db.scalars(select(Participant).order_by(Participant.id)).all()
    assert owner.user_id is None and mine.user_id
    db.delete(owner); db.commit()
    assert importer._People(db).find({"email": "me@example.test"}) is None
    db.execute(update(User).values(email_verified_at=security.utcnow())); db.commit()
    assert importer._People(db).find({"email": "me@example.test"}).id == mine.id


def test_admin_passes_on_password_links(live, make_user, db):
    make_user("admin"); viewer = make_user("viewer")
    live.sign_in("admin")
    link = lambda r: re.search(r'value="[^"]*(/set-password/[^"]+)"', r.text)[1]
    new = link(live.post_form("/admin/people/invite", page="/admin/people", full_name="New Admin", email="new@example.test"))
    reset = link(live.post_form(f"/admin/people/{viewer.id}", page="/admin/people", action="password_link"))
    assert "/set-password/" not in live.get("/admin/people").text
    live.cookies.clear()
    assert "Ask one of the event admins" in live.get("/forgot-password").text
    # An invited address can't be claimed by signing up with it.
    assert live.post_form("/signup", page="/signup", full_name="Thief", email="new@example.test", password=PASSWORD).status_code == 409
    assert live.post_form(new, page=new, password=PASSWORD).headers["location"] == "/admin?m=welcome"
    live.cookies.clear()
    assert live.post_form(reset, page=reset, password="a different password").headers["location"] == "/?m=welcome"
    assert live.get(reset).status_code == 410
    assert live.post_form(f"/admin/people/{viewer.id}", action="password_link").status_code == 403


def test_password_links_are_only_for_sites_without_email(browser, make_user):
    make_user("admin"); viewer = make_user("viewer")
    browser.sign_in("admin")
    assert browser.post_form(f"/admin/people/{viewer.id}", page="/admin/people", action="password_link").status_code == 422


def test_production_cookies_are_secure(browser, make_user, monkeypatch):
    make_user("viewer")
    monkeypatch.setattr(security.get_settings(), "environment", "production")
    browser.base_url = "https://testserver"
    r = browser.sign_in("viewer")
    cookie = next(c for c in r.headers.get_list("set-cookie") if c.startswith("__Host-session=") and "Max-Age=0" not in c)
    assert all(flag in cookie for flag in ("Secure", "HttpOnly", "SameSite=lax"))
