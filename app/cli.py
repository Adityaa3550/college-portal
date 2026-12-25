"""Setup commands:  python -m app.cli create-admin | import-original [path] | sample-data add/remove
                  python -m app.cli test-email you@example.com
                  python -m app.cli prepare   (run by the live server at every update)"""
import argparse
import getpass
import sqlite3
import sys
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import select

from .config import ROOT, get_settings
from .db import SessionLocal, engine
from .models import Category, Event, Organiser, Participant, Registration, User
from .routers.auth import clean_email, clean_name
from .security import password_problem
from .services import mailer
from .services.accounts import record, set_password
from .web import slugify

# From the project report's engagement table.
SCHOOLS = {"sms": "School of Management Sciences",
           "sahss": "School of Arts, Humanities & Social Sciences",
           "sbs": "School of Biosciences", "slgpp": "School of Law, Governance & Public Policy",
           "smns": "School of Mathematics & Natural Sciences", "soe": "School of Engineering"}


def create_admin() -> None:
    email, name = clean_email(input("Admin email: ")), clean_name(input("Full name: "))
    if not email or len(name) < 2:
        sys.exit("Enter a valid email and name.")
    password = getpass.getpass("Password (hidden while you type): ")
    if problem := password_problem(password, email=email, name=name):
        sys.exit(problem)
    if password != getpass.getpass("Password again: "):
        sys.exit("The passwords don't match.")
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == email))
        if user and input(f"{email} already has an account ({user.role}). "
                          "Make it an admin and replace its password? [y/N] ").lower() != "y":
            sys.exit("Nothing changed.")
        if not user:
            user = User(email=email, full_name=name)
            db.add(user)
        user.role, user.is_active = "admin", True
        db.flush()
        set_password(db, user, password)
        record(db, user, "admin.created", "setup command")
        db.commit()
    print(f"Admin ready. Sign in at {get_settings().base_url}/login")


def prepare() -> None:
    """Brings the database up to date, then creates the first admin and the sample events if the settings ask for them."""
    from alembic import command
    from alembic.config import Config
    command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
    s = get_settings()
    with SessionLocal() as db:
        if not db.scalar(select(User.id).where(User.role == "admin", User.password_hash.is_not(None)).limit(1)):
            email = clean_email(s.admin_email)
            if not email:
                sys.exit("ADMIN_EMAIL is missing or isn't a valid email address.")
            if problem := password_problem(s.admin_password, email=email, name=""):
                sys.exit(f"ADMIN_PASSWORD can't be used. {problem}")
            user = db.scalar(select(User).where(User.email == email)) or User(email=email, full_name="Admin")
            db.add(user)
            user.role, user.is_active = "admin", True
            db.flush()
            set_password(db, user, s.admin_password)
            record(db, user, "admin.created", "first set-up")
            db.commit()
            print("The first admin is ready.")
    from . import sample
    with SessionLocal() as db:
        wanted, there = s.sample_data, bool(sample.find(db))
        if wanted == "yes" and not there:
            print(sample.add(db))
        elif wanted == "no" and there:
            print(sample.remove(db))
    print("The database is ready.")


def import_original(path: Path) -> None:
    """Copies events, students and registrations from the original app's SQLite file."""
    zone = ZoneInfo(get_settings().timezone)
    source = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    source.row_factory = sqlite3.Row
    with SessionLocal() as db:
        if db.scalar(select(Event.id).limit(1)) or db.scalar(select(Participant.id).limit(1)):
            sys.exit("The database already has events or participants, so nothing was imported.")
        have = set(db.scalars(select(Organiser.slug)))
        db.add_all(Organiser(slug=s, name=n, kind="school") for s, n in SCHOOLS.items() if s not in have)
        categories = {c.name: c for c in db.scalars(select(Category))}
        events, people = {}, {}
        for row in source.execute("select * from events where event_date is not null"):
            name = row["category"] or "General"
            if name not in categories:
                categories[name] = Category(slug=slugify(name), name=name)
            day = datetime.fromisoformat(row["event_date"]).date()
            start = datetime.combine(day, time.min, zone)
            end = start + timedelta(days=1)
            events[row["id"]] = Event(
                slug=slugify(f"{row['name']} {day}"), title=row["name"],
                description=row["description"] or "", category=categories[name],
                venue=row["venue"] or "", starts_at=start, ends_at=end, time_known=False,
                capacity=max(1, row["capacity"] or 100),
                status="completed" if end < datetime.now(timezone.utc) else "published",
                archived_at=None if row["is_active"] else datetime.now(timezone.utc))
        for row in source.execute("select * from students"):
            people[row["id"]] = Participant(
                roll_number=row["student_id"], full_name=row["full_name"],
                email=(row["email"] or "").lower() or None, phone=row["phone"] or None,
                department=row["department"] or "", year_of_study=row["year_of_study"] or "")
        db.add_all([*events.values(), *people.values()])
        added = skipped = 0
        for row in source.execute("select * from registrations"):
            if row["event_id"] not in events or row["student_id"] not in people:
                skipped += 1
                continue
            when = datetime.fromisoformat(row["registered_at"]).replace(tzinfo=timezone.utc)
            db.add(Registration(code=row["reg_code"], event=events[row["event_id"]],
                                participant=people[row["student_id"]], created_at=when,
                                status="waitlisted" if row["on_waitlist"] else "confirmed"))
            added += 1
        record(db, None, "import.original", f"{len(events)} events, {len(people)} people, {added} registrations")
        db.commit()
    source.close()
    print(f"Imported {len(events)} events, {len(people)} participants, {added} registrations; skipped {skipped}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("create-admin")
    commands.add_parser("prepare")
    commands.add_parser("test-email").add_argument("address")
    commands.add_parser("import-original").add_argument(
        "path", nargs="?", type=Path, default=ROOT / "var" / "legacy" / "udaanx.db")
    commands.add_parser("sample-data").add_argument("what", choices=("add", "remove"))
    args = parser.parse_args()
    # Say which database is about to change, so live and local are never mixed up.
    print(f"{get_settings().environment.capitalize()} database: {engine.url.database} on {engine.url.host}")
    if args.command == "create-admin":
        create_admin()
    elif args.command == "prepare":
        prepare()
    elif args.command == "test-email":
        if not get_settings().emails:
            sys.exit("Email isn't set up yet. See docs/deployment.md.")
        sys.exit(None if mailer.send_test(args.address) else "The test email was not sent. The reason is above.")
    elif args.command == "import-original":
        import_original(args.path)
    else:
        from . import sample
        with SessionLocal() as db:
            print(getattr(sample, args.what)(db))
