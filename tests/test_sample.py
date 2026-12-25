import statistics
from collections import Counter, defaultdict

import pytest
from sqlalchemy import func, select

from app import cli, sample
from app.models import (Category, DataImport, Event, Feedback, Organiser, Participant, Photo, PhotoFile, Registration, Result)
from app.services import images
from app.services.analytics import summary
from app.services.registrations import register

from .conftest import PASSWORD


@pytest.fixture
def filled(db, make_event, tmp_path, monkeypatch):
    monkeypatch.setattr(images, "MEDIA", tmp_path)
    make_event("tech-fest", title="Tech Fest 2025")
    db.commit()
    before = {m: db.scalar(select(func.count()).select_from(m)) for m in (Event, Participant, Organiser, Category)}
    sample.add(db)
    return before


def test_sample_data_is_believable(db, filled, browser):
    assert not db.scalars(select(Event).where(~Event.poster.has())).all()  # every event has a picture
    people = db.scalars(select(Participant).where(Participant.roll_number.startswith("SAMPLE-"))).all()
    assert len(people) == sum(n for n, _ in sample.DEPARTMENTS.values())
    assert all(p.email.endswith("@example.com") for p in people)
    for event in db.scalars(select(Event)):
        rows = Counter(db.scalars(select(Registration.status).where(Registration.event_id == event.id)).all())
        assert rows["confirmed"] <= event.capacity
        assert not rows["waitlisted"] or rows["confirmed"] == event.capacity
    came = select(Registration.id).where(Registration.attended.is_(True))
    for model in (Result, Feedback):
        assert db.scalar(select(func.count()).select_from(model))
        assert not db.scalar(select(func.count()).select_from(model).where(model.registration_id.not_in(came)))
    for path in ("/", "/events", "/events?tab=past", "/events?view=calendar", "/community", "/community/robotics-club", "/gallery",
                 "/events/sample-robo-race", "/events/sample-kite-festival"):
        assert browser.get(path).status_code == 200, path


def test_statistics_match_a_separate_count(db, filled):
    """Works the figures out again in plain Python, from the raw rows."""
    data = summary(db)
    events = {e.id: e for e in db.scalars(select(Event).where(Event.status != "draft", Event.archived_at.is_(None)))}
    regs = [r for r in db.scalars(select(Registration)) if r.status == "confirmed" and r.event_id in events]
    by_event = defaultdict(list)
    for r in regs:
        by_event[r.event_id].append(r)
    t = data["totals"]
    assert (t["events"], t["registrations"], t["people"]) == (len(events), len(regs), len({r.participant_id for r in regs}))
    marked = [r.attended for r in regs if r.attended is not None]
    assert t["attendance"] == round(100 * sum(marked) / len(marked))
    stars = {f.registration_id: f.rating for f in db.scalars(select(Feedback))}
    assert t["rating"] == round(sum(stars.values()) / len(stars), 1)
    assert dict(data["charts"]["ratings"]) == {f"{n} out of 5": list(stars.values()).count(n) for n in range(1, 6)}

    live = [e for e in events.values() if e.status != "cancelled"]
    counts = [len(by_event[e.id]) for e in live]
    filled_seats = [100 * len(by_event[e.id]) / e.capacity for e in live]
    turnout = [100 * sum(m) / len(m) for e in live if (m := [r.attended for r in by_event[e.id] if r.attended is not None])]
    ratings = [statistics.mean(m) for e in live if (m := [stars[r.id] for r in by_event[e.id] if r.id in stars])]
    for row, values in zip(data["spread"], (counts, filled_seats, turnout, ratings)):
        assert row["n"] == len(values) > 5, row["name"]
        expected = (statistics.mean(values), statistics.median(values), statistics.pstdev(values), min(values), max(values))
        assert [row[k] for k in ("mean", "median", "deviation", "low", "high")] == pytest.approx(expected, abs=.051)
    names = {c.id: c.name for c in db.scalars(select(Category))}
    assert {k: v for k, v in data["charts"]["categories"] if v} == Counter(names[events[r.event_id].category_id] for r in regs)
    assert sum(v for _, v in data["charts"]["months"]) == len(regs)


def test_removing_leaves_everything_else(db, filled, tmp_path):
    real = Participant(full_name="Real Student", email="real@example.test")
    db.add(real); db.flush()
    register(db, db.scalar(select(Event.id).where(Event.slug == "sample-basketball-league")), real); db.commit()
    assert list(tmp_path.iterdir())
    with pytest.raises(SystemExit):
        sample.add(db)
    sample.remove(db)
    after = {m: db.scalar(select(func.count()).select_from(m)) for m in filled}
    assert after == filled | {Participant: filled[Participant] + 1,  # the real student stays
                              Organiser: 6, Category: after[Category]}
    assert not list(tmp_path.iterdir()) and not db.scalars(select(Photo)).all() and not db.scalars(select(DataImport)).all()


def test_never_on_the_live_site(db, monkeypatch):
    monkeypatch.setattr(sample.get_settings(), "environment", "production")
    for action in (sample.add, sample.remove):
        with pytest.raises(SystemExit, match="live site"):
            action(db)


def test_first_set_up_of_a_live_site(db, monkeypatch, tmp_path, browser):
    s = cli.get_settings()
    for name, value in dict(environment="production", admin_email="Boss@Example.test", admin_password="short",
                            sample_data="yes").items():
        monkeypatch.setattr(s, name, value)
    monkeypatch.setattr(images, "MEDIA", tmp_path / "none")
    with pytest.raises(SystemExit, match="ADMIN_PASSWORD"):
        cli.prepare()
    monkeypatch.setattr(s, "admin_password", PASSWORD)
    cli.prepare()
    events, photos = (db.scalar(select(func.count()).select_from(m)) for m in (Event, PhotoFile))
    assert events > 30 and photos > 100 and not (tmp_path / "none").exists()
    browser.base_url = "https://testserver"
    assert browser.sign_in("boss").headers["location"] == "/admin"
    # Later updates change nothing, even with the password setting removed.
    monkeypatch.setattr(s, "admin_password", "")
    cli.prepare()
    assert db.scalar(select(func.count()).select_from(Event)) == events
    monkeypatch.setattr(s, "sample_data", "no")
    cli.prepare()
    assert not db.scalars(select(Event)).all() and not db.scalar(select(func.count()).select_from(PhotoFile))
