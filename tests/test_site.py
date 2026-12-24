from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from app.models import (Category, Event, Feedback, Organiser, Participant, Photo, Registration, Result, SavedEvent, User)
from app.security import utcnow
from app.services import listing
from app.services.registrations import register
from app.web import local_midnight, today

from .conftest import PASSWORD

DAY = timedelta(days=1)


@pytest.fixture
def viewer(browser, make_user):
    browser.user = make_user("viewer")
    browser.sign_in("viewer")
    return browser


def act(browser, path, **fields):
    return browser.post_form(path, page="/my-events", **fields)


def past(**extra):
    return dict(starts_at=utcnow() - 2 * DAY, ends_at=utcnow() - DAY) | extra


def fill(db, event, n=1):
    for i in range(n):
        db.add(p := Participant(full_name=f"Other {i}", roll_number=f"O{event.id}-{i}", email=f"o{i}@example.test"))
        db.flush(); register(db, event.id, p)
    db.commit()


# --- Browsing ---------------------------------------------------------------------
def test_visitors_can_open_every_public_page(browser, db, make_event):
    club = Organiser(slug="robotics", name="Robotics Club", kind="club")
    make_event("talk", organiser=club); make_event("old", organiser=club, **past())
    for path in ("/", "/events", "/events?tab=past", "/events?view=calendar", "/events/talk", "/community",
                 "/community/robotics", "/gallery", "/events/talk/calendar.ics"):
        assert browser.get(path).status_code == 200, path
    assert browser.get("/community/none").status_code == 404


@pytest.mark.parametrize("query", ["p=-5", "p=99999", "p=99999999999999999999", "tab=x", "view=x", "q=%00", "q=%25", "school=%27",
                                   "view=calendar&month=x", "view=calendar&month=9999-12", "view=calendar&month=0001-01"])
def test_odd_addresses_never_crash(browser, make_event, query):
    make_event("talk")
    assert browser.get(f"/events?{query}").status_code in (200, 422)
    assert browser.get("/events/%00").status_code in (404, 422)


def test_hidden_events_stay_hidden_everywhere(browser, make_user, make_event, db):
    club = Organiser(slug="c", name="Club", kind="club")
    for slug, extra in {"secret-draft": {"status": "draft"}, "secret-old": {"archived_at": utcnow()}}.items():
        event = make_event(slug, organiser=club, series="Weekly", is_featured=True, **extra)
        db.add(Photo(event_id=event.id, kind="gallery", storage_key=slug, url="/m", thumb_url="/m", width=1, height=1,
                     alt_text="x", is_cover=True)); db.commit()
    make_event("open-one", series="Weekly", organiser=club)
    month = today().strftime("%Y-%m")
    for path in ("/", "/events", "/events?tab=past", f"/events?view=calendar&month={month}", "/community/c", "/gallery",
                 "/events/open-one", "/events?series=weekly"):
        assert "secret" not in browser.get(path).text, path
    assert "1 event," in browser.get("/community").text
    make_user("viewer"); browser.sign_in("viewer")
    for slug in ("secret-draft", "secret-old"):
        assert browser.get(f"/events/{slug}/calendar.ics").status_code == 404
        assert act(browser, f"/events/{slug}", action="register").status_code == 404


def test_tabs_search_and_filters(browser, db, make_event):
    school = Organiser(slug="eng", name="School of Engineering", kind="school")
    club = Organiser(slug="music", name="Music Club", kind="club")
    arts = Category(slug="arts", name="Arts")
    make_event("bridge", organiser=school); make_event("concert", organiser=club, category=arts, venue="Main Hall")
    make_event("live", starts_at=utcnow() - timedelta(hours=1)); make_event("done", **past())
    shown = lambda q: {s for s in ("bridge", "concert", "live", "done") if f"/events/{s}" in browser.get(f"/events?{q}").text}
    assert shown("") == {"bridge", "concert"} and shown("tab=past") == {"live", "done"}
    assert shown("school=eng") == {"bridge"} and shown("club=music") == {"concert"}
    assert shown("school=eng&club=music") == {"bridge", "concert"}
    assert shown("category=arts") == shown("q=main+hall") == shown("q=music") == {"concert"}
    assert shown("q=done") == {"done"}  # nothing upcoming matches, so the other tab opens
    assert "Happening now" in browser.get("/events?tab=past").text


def test_series_is_one_card(browser, make_event):
    for n in range(1, 4):
        make_event(f"yoga-{n}", series="Yoga" if n < 3 else "yoga", starts_at=utcnow() + n * DAY, ends_at=utcnow() + n * DAY + DAY / 24)
    text = browser.get("/events").text
    assert "/events/yoga-1" in text and "/events/yoga-2" not in text and "Series with 3 dates" in text
    assert "Upcoming (1)" in text and "Upcoming (3)" in browser.get("/events?series=Yoga").text
    assert "/events/yoga-3" in browser.get("/events/yoga-1").text


def test_pages_cover_every_event_once(browser, make_event):
    same = utcnow() + DAY
    for n in range(14):
        make_event(f"e{n:02}x", starts_at=same, ends_at=same + DAY)
    text = browser.get("/events?p=1").text + browser.get("/events?p=2").text
    assert all(text.count(f'href="/events/e{n:02}x"') == 1 for n in range(14))


def test_week_strip_or_next_event(browser, make_event):
    make_event("far", starts_at=utcnow() + 30 * DAY, ends_at=utcnow() + 31 * DAY)
    text = browser.get("/").text
    assert "Nothing in the next 7 days" in text and "Next 7 days</h2>" not in text
    make_event("near")
    assert "Next 7 days</h2>" in browser.get("/").text


def test_calendar_days_follow_campus_time(db, make_event):
    first = date(2030, 1, 10)
    make_event("late", starts_at=local_midnight(first) + timedelta(hours=23), ends_at=local_midnight(first + DAY))
    make_event("camp", starts_at=local_midnight(first), ends_at=local_midnight(first + 3 * DAY), time_known=False)
    days = listing.by_day(db, first - DAY, first + 4 * DAY)
    assert [[e.slug for e in d] for d in days.values()] == [[], ["camp", "late"], ["camp"], ["camp"], [], []]


def test_featured_choice(db, make_event):
    make_event("old", **past())
    assert [e.slug for e in listing.featured(db)] == ["old"]
    make_event("soon")
    assert [e.slug for e in listing.featured(db)] == ["soon"]
    make_event("star", is_featured=True, starts_at=utcnow() + 9 * DAY, ends_at=utcnow() + 10 * DAY)
    assert [e.slug for e in listing.featured(db)] == ["star"]


def test_calendar_file(db, make_event):
    start = datetime(2030, 1, 5, 12, 30, tzinfo=timezone.utc)
    timed = make_event("a", title="Talk; one, two\\" + "é" * 80, description="Line\nEND:VEVENT", starts_at=start, ends_at=start + DAY / 24)
    raw = listing.calendar_file(timed)
    assert all(len(line) <= 75 for line in raw.split(b"\r\n"))
    text = raw.decode().replace("\r\n ", "")
    assert "DTSTART:20300105T123000Z" in text and "Talk\\; one\\, two\\\\" + "é" * 80 in text
    assert text.count("\r\nEND:VEVENT") == 1 and "DESCRIPTION:Line\\nEND:VEVENT" in text
    day = make_event("b", time_known=False, starts_at=local_midnight(date(2030, 1, 5)), ends_at=local_midnight(date(2030, 1, 6)))
    assert b"DTSTART;VALUE=DATE:20300105\r\nDTEND;VALUE=DATE:20300106" in listing.calendar_file(day)


# --- Registering ------------------------------------------------------------------
def test_register_cancel_and_return(viewer, db, make_event):
    event = make_event("talk")
    for _ in range(2):  # a double click changes nothing
        assert act(viewer, "/events/talk", action="register").headers["location"] == "/events/talk?m=you-registered"
    row = db.scalar(select(Registration))
    assert (row.status, row.participant.user_id, row.participant.roll_number) == ("confirmed", viewer.user.id, None)
    assert row.code in viewer.get("/my-events").text and row.code in viewer.get("/events/talk").text
    act(viewer, "/events/talk", action="cancel"); act(viewer, "/events/talk", action="register")
    db.expire_all()
    assert row.status == "confirmed" and db.scalar(select(func.count()).select_from(Registration)) == 1


def test_waitlist_and_promotion_email(viewer, db, make_event, outbox):
    event = make_event("talk", capacity=1)
    act(viewer, "/events/talk", action="register"); fill(db, event, 2)
    act(viewer, "/events/talk", action="cancel")
    assert outbox() == ["/events/talk"]
    assert act(viewer, "/events/talk", action="register").headers["location"].endswith("you-waitlisted")
    assert "number 2 on the waitlist" in viewer.get("/events/talk").text


@pytest.mark.parametrize("extra", [{"registration_deadline": utcnow() - DAY}, {"status": "cancelled"}, {"status": "completed"},
                                   {"starts_at": utcnow() - DAY / 24}, past()])
def test_closed_events_refuse_registration(viewer, db, make_event, extra):
    make_event("talk", **extra)
    assert ">Register<" not in viewer.get("/events/talk").text
    assert act(viewer, "/events/talk", action="register").status_code == 409
    assert db.scalar(select(func.count()).select_from(Registration)) == 0


def test_cannot_cancel_after_the_start(viewer, db, make_event):
    event = make_event("talk")
    act(viewer, "/events/talk", action="register")
    event.starts_at = utcnow() - DAY / 24; db.commit()
    assert act(viewer, "/events/talk", action="cancel").status_code == 409


def test_imported_history_is_found_by_proven_email(viewer, db, make_event):
    old = Participant(full_name="V", roll_number="V1", email="VIEWER@example.test"); db.add(old); db.commit()
    make_event("talk"); act(viewer, "/events/talk", action="register")
    db.expire_all()
    assert old.user_id == viewer.user.id and db.scalar(select(func.count()).select_from(Participant)) == 1


def test_admin_link_merges_online_registrations(viewer, db, make_event, make_user):
    a, b = make_event("a"), make_event("b")
    old = Participant(full_name="V", roll_number="V1"); db.add(old); db.flush()
    register(db, a.id, old); db.commit()
    for slug in "ab":
        act(viewer, f"/events/{slug}", action="register")
    make_user("admin"); viewer.sign_in("admin")
    link = lambda: act(viewer, f"/admin/people/{viewer.user.id}", action="link", roll_number="V1").status_code
    assert link() == 409  # both are registered for A
    db.scalar(select(Registration).where(Registration.participant_id == old.id)).status = "cancelled"; db.commit()
    assert link() == 303
    db.expire_all()
    assert old.user_id == viewer.user.id and db.scalar(select(func.count()).select_from(Participant)) == 1
    assert sorted(db.execute(select(Registration.event_id, Registration.status, Registration.participant_id))) == \
        sorted([(a.id, "confirmed", old.id), (b.id, "confirmed", old.id)])


def test_saving(viewer, db, make_event):
    make_event("talk")
    act(viewer, "/events/talk", action="save"); act(viewer, "/events/talk", action="save")
    assert "Saved events" in viewer.get("/my-events").text
    assert act(viewer, "/events/talk", action="unsave", back="my-events").headers["location"] == "/my-events?m=you-unsaved"
    assert db.scalar(select(func.count()).select_from(SavedEvent)) == 0


# --- Afterwards ---------------------------------------------------------------------
@pytest.fixture
def attended(viewer, db, make_event):
    event = make_event("final", is_competition=True, **past())
    db.add(me := Participant(user_id=viewer.user.id, full_name="Vee Winner")); db.flush()
    row = register(db, event.id, me)[0]; row.attended = True; db.commit()
    return row


def test_certificate_only_for_the_person_who_attended(viewer, attended, db, make_user):
    url = f"/my-events/{attended.id}/certificate"
    assert "Participation" in viewer.get(url).text
    db.add(Result(registration_id=attended.id, rank=1, award="Winner")); db.commit()
    text = viewer.get(url).text
    assert "Achievement" in text and "Vee Winner" in text and "Winner" in text
    db.query(Result).delete(); attended.attended = False; db.commit()
    assert viewer.get(url).status_code == 404
    attended.attended = True; db.commit()
    make_user("admin"); viewer.sign_in("admin")
    assert viewer.get(url).status_code == 404 and act(viewer, url.replace("certificate", "feedback"), rating="1").status_code == 404


def test_feedback(viewer, attended, db, make_user):
    url = f"/my-events/{attended.id}/feedback"
    for bad in ("0", "6", "x", ""):
        assert act(viewer, url, rating=bad).status_code == 422
    act(viewer, url, rating="2"); act(viewer, url, rating="4", comment="<b>Great")
    assert db.execute(select(Feedback.rating, Feedback.comment)).all() == [(4, "<b>Great")]
    make_user("admin"); viewer.sign_in("admin")
    text = viewer.get(f"/admin/events/{attended.event_id}/people").text
    assert "Average 4.0 of 5" in text and "&lt;b&gt;Great" in text
    attended.attended = False; db.commit(); viewer.sign_in("viewer")
    assert act(viewer, url, rating="1").status_code == 409


def test_public_results_show_names_only(browser, db, make_event):
    event = make_event("final", is_competition=True, **past()); fill(db, event, 2)
    row = db.scalar(select(Registration).join(Participant).where(Participant.full_name == "Other 0"))
    row.participant.phone = "999000"; db.add(Result(registration_id=row.id, rank=1, award="Gold")); db.commit()
    text = browser.get("/events/final").text
    assert "Other 0" in text and "Gold" in text
    for private in ("Other 1", row.participant.roll_number, "o0@example.test", "999000", row.code):
        assert private not in text


def test_admin_sets_series_and_featured(browser, db, make_user, make_event):
    event = make_event("talk"); make_user("admin"); browser.sign_in("admin")
    form = dict(title="Talk", starts_at="2030-01-05T18:00", ends_at="2030-01-05T20:00", capacity="5", category_id=str(event.category_id),
                series=" Weekly   talks ", is_featured="true")
    assert act(browser, f"/admin/events/{event.id}", **form).status_code == 303
    db.expire_all()
    assert (event.series, event.is_featured) == ("Weekly talks", True)
    act(browser, f"/admin/events/{event.id}/duplicate")
    assert db.scalar(select(Event.is_featured).where(Event.id != event.id, Event.series == "Weekly talks")) is False
