"""Tests run against their own local database, whose name must end in _test."""
import os
import re
from datetime import timedelta

from app.config import Settings, is_local_database

_url = Settings().test_database_url
assert _url.rsplit("/", 1)[-1].endswith("_test") and is_local_database(_url), "Set a local TEST_DATABASE_URL"
os.environ["DATABASE_URL"] = _url
os.environ["ENVIRONMENT"] = "development"

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.config import ROOT  # noqa: E402
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Category, Event, User  # noqa: E402
from app.security import hash_password, utcnow  # noqa: E402
from app.services import mailer  # noqa: E402

PASSWORD = "correct horse battery"


@pytest.fixture(scope="session", autouse=True)
def schema():
    assert engine.url.database.endswith("_test")
    with engine.begin() as c:
        c.execute(text("drop schema public cascade")); c.execute(text("create schema public"))
    command.upgrade(Config(str(ROOT / "alembic.ini")), "head")


@pytest.fixture(autouse=True)
def clean(schema):
    # DELETE is much faster than TRUNCATE on nearly empty tables.
    with engine.begin() as c:
        for table in reversed(Base.metadata.sorted_tables):
            c.execute(table.delete())


@pytest.fixture
def db():
    with SessionLocal() as session:
        yield session


@pytest.fixture(scope="session")
def password_hash():
    return hash_password(PASSWORD)


@pytest.fixture
def make_user(db, password_hash):
    def make(role):
        user = User(email=f"{role}@example.test", full_name=f"Test {role}", role=role,
                    password_hash=password_hash, email_verified_at=utcnow())
        db.add(user); db.commit()
        return user
    return make


@pytest.fixture
def make_event(db):
    def make(slug, **values):
        category = db.query(Category).first() or Category(slug="tech", name="Tech")
        start = utcnow() + timedelta(days=2)
        event = Event(**({"slug": slug, "title": slug, "category": category, "capacity": 10, "status": "published",
                          "starts_at": start, "ends_at": start + timedelta(hours=2)} | values))
        db.add(event); db.commit()
        return event
    return make


@pytest.fixture
def outbox(tmp_path, monkeypatch):
    """Returns the links from the emails sent so far, oldest first."""
    monkeypatch.setattr(mailer, "OUTBOX", tmp_path)
    return lambda: [re.search(r"http://[^/\s]+(/\S+)", f.read_text("utf-8").replace("=\n", ""))[1]
                    for f in sorted(tmp_path.iterdir())]


class Browser(TestClient):
    def token(self, page="/login"):
        found = re.search(r'name="csrf_token" value="(\w+)"', self.get(page, follow_redirects=True).text)
        return found[1]

    def post_form(self, path, *, page="/login", headers=None, **fields):
        return self.post(path, data=fields | {"csrf_token": self.token(page)}, headers=headers)

    def sign_in(self, who, /, **extra):
        return self.post_form("/login", email=f"{who}@example.test", password=PASSWORD, **extra)


@pytest.fixture
def browser():
    client = Browser(app, follow_redirects=False)
    client.headers["accept"] = "text/html"
    return client
