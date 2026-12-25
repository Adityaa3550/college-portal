import csv
import io
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pandas as pd
import pytest
from PIL import Image
from sqlalchemy import func, select

from app.db import SessionLocal
from app.models import (ActivityLog, Category, DataImport, Event, Organiser, Participant, Photo, PhotoFile, Registration,
                        Result, User)
from app.security import utcnow
from app.services import images
from app.services.registrations import cancel, register


@pytest.fixture
def admin(browser, make_user):
    make_user("admin")
    browser.sign_in("admin")
    return browser


def act(browser, path, **fields):
    return browser.post_form(path, page="/admin/setup", **fields)


def count(db, model, *where):
    db.expire_all()
    return db.scalar(select(func.count()).select_from(model).where(*where))


def person(db, n, **extra):
    p = Participant(full_name=f"Person {n}", roll_number=f"R{n}", email=f"p{n}@example.test", **extra)
    db.add(p); db.commit()
    return p


FORM = dict(title="Robotics Night", starts_at="2030-01-05T18:00", ends_at="2030-01-05T20:00", capacity="50")


# --- Events --------------------------------------------------------------------
def test_event_life_cycle(admin, db):
    db.add(Category(slug="tech", name="Tech")); db.commit()
    form = FORM | {"category_id": str(db.scalar(select(Category.id)))}
    assert act(admin, "/admin/events/new", **form).status_code == 303
    event = db.scalar(select(Event))
    url = f"/admin/events/{event.id}"
    assert (event.status, event.starts_at.astimezone(utcnow().tzinfo).hour) == ("draft", 12)  # 18:00 in India
    assert admin.get("/events/robotics-night").status_code == 404
    assert admin.get(f"{url}/preview").status_code == 200
    for action, status, public in [("publish", "published", 200), ("cancel", "cancelled", 200),
                                   ("publish", "published", 200), ("unpublish", "draft", 404)]:
        assert act(admin, f"{url}/status", action=action).status_code == 303
        db.expire_all()
        assert event.status == status and admin.get("/events/robotics-night").status_code == public
    assert act(admin, f"{url}/status", action="complete").status_code == 409
    act(admin, f"{url}/status", action="publish")
    assert act(admin, f"{url}/status", action="complete").status_code == 409  # hasn't started
    act(admin, f"{url}/status", action="archive")
    assert admin.get("/events/robotics-night").status_code == 404
    act(admin, f"{url}/duplicate")
    copy = db.scalar(select(Event).where(Event.id != event.id))
    assert (copy.status, copy.slug, copy.archived_at) == ("draft", "robotics-night-2", None)
    actions = set(db.scalars(select(ActivityLog.action)))
    assert {"event.created", "event.publish", "event.cancel", "event.archive", "event.duplicated"} <= actions


@pytest.mark.parametrize("bad", [{"title": ""}, {"capacity": "0"}, {"capacity": "x"}, {"ends_at": "2030-01-05T17:00"},
                                 {"starts_at": "soon"}, {"category_id": "999"}, {"registration_deadline": "2031-01-01T00:00"}])
def test_bad_event_details_are_refused(admin, db, bad):
    db.add(Category(slug="tech", name="Tech")); db.commit()
    form = FORM | {"category_id": str(db.scalar(select(Category.id)))} | bad
    assert act(admin, "/admin/events/new", **form).status_code == 422
    assert count(db, Event) == 0


def test_event_with_registrations_cannot_be_hidden(admin, db, make_event):
    event = make_event("talk")
    register(db, event.id, person(db, 1)); db.commit()
    assert act(admin, f"/admin/events/{event.id}/status", action="unpublish").status_code == 409


def test_list_search_treats_wildcards_as_text(admin, make_event):
    make_event("alpha"); make_event("beta", title="100% beta")
    text = admin.get("/admin/events?q=%25").text
    assert "100% beta" in text and "alpha" not in text


# --- Seats and waitlist ------------------------------------------------------------
def test_simultaneous_registrations_never_oversell(db, make_event):
    event = make_event("tiny", capacity=3)
    ids = [person(db, n).id for n in range(12)]

    def go(pid):
        with SessionLocal() as s:
            row, _ = register(s, event.id, s.get(Participant, pid)); s.commit()
            return row.status

    with ThreadPoolExecutor(8) as pool:
        states = list(pool.map(go, ids))
    assert (states.count("confirmed"), states.count("waitlisted")) == (3, 9)


def test_cancelled_seat_goes_to_the_longest_waiting(admin, db, make_event, outbox):
    event = make_event("tiny", capacity=1)
    rows = []
    for n in (1, 2, 3):
        rows.append(register(db, event.id, person(db, n))[0]); db.commit()
    assert act(admin, f"/admin/registrations/{rows[0].id}", action="cancel").status_code == 303
    db.expire_all()
    assert [r.status for r in rows] == ["cancelled", "confirmed", "waitlisted"]
    assert outbox() == ["/events/tiny"]
    register(db, event.id, rows[0].participant); db.commit()  # comes back: joins the end of the queue
    cancel(db, rows[1]); db.commit()
    db.expire_all()
    assert [r.status for r in rows] == ["waitlisted", "cancelled", "confirmed"]


def test_more_capacity_seats_the_waitlist_and_less_is_refused(admin, db, make_event):
    event = make_event("tiny", capacity=1)
    for n in (1, 2, 3):
        register(db, event.id, person(db, n)); db.commit()
    form = FORM | {"category_id": str(event.category_id)}
    assert act(admin, f"/admin/events/{event.id}", **form | {"capacity": "2"}).status_code == 303
    assert count(db, Registration, Registration.status == "confirmed") == 2
    assert act(admin, f"/admin/events/{event.id}", **form | {"capacity": "1"}).status_code == 422


def test_finished_events_do_not_promote(db, make_event):
    event = make_event("old", capacity=1, starts_at=utcnow() - timedelta(days=2), ends_at=utcnow() - timedelta(days=1))
    first = register(db, event.id, person(db, 1))[0]; register(db, event.id, person(db, 2)); db.commit()
    assert cancel(db, first) == []


def test_adding_people_reuses_records(admin, db, make_event):
    event = make_event("talk")
    person(db, 1)
    url = f"/admin/events/{event.id}/people"
    assert act(admin, url, roll_number="r1").headers["location"].endswith("m=added")
    assert act(admin, url, roll_number="R1").headers["location"].endswith("m=already")
    assert act(admin, url, full_name="No Identity").status_code == 422
    assert act(admin, url, full_name="New", email="new@example.test").status_code == 303
    assert count(db, Participant) == 2


def test_attendance_and_results(admin, db, make_event):
    started = dict(starts_at=utcnow() - timedelta(hours=1), ends_at=utcnow() + timedelta(hours=1))
    event, later = make_event("final", is_competition=True, **started), make_event("later")
    row, early = register(db, event.id, person(db, 1))[0], register(db, later.id, person(db, 2))[0]; db.commit()
    url = f"/admin/registrations/{row.id}"
    assert act(admin, url, action="present").status_code == 303
    assert act(admin, url, action="result", rank="1", award="Winner").status_code == 303
    db.expire_all()
    assert row.attended is True and db.scalar(select(Result.rank)) == 1
    assert act(admin, url, action="cancel").status_code == 409
    assert act(admin, url, action="result", rank="-1").status_code == 422
    assert act(admin, url, action="result").status_code == 303 and count(db, Result) == 0
    assert act(admin, f"/admin/registrations/{early.id}", action="present").status_code == 409


def test_csv_export_defuses_formulas(admin, db, make_event):
    event = make_event("talk")
    p = person(db, 1); p.full_name, p.phone = '=HYPERLINK("x")', "+91 99"
    register(db, event.id, p); db.commit()
    r = admin.get(f"/admin/events/{event.id}/people.csv")
    row = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))[1]
    assert row[1] == "'=HYPERLINK(\"x\")" and row[4] == "'+91 99"


# --- Photos -----------------------------------------------------------------------
@pytest.fixture(autouse=True)
def media(tmp_path, monkeypatch):
    monkeypatch.setattr(images, "MEDIA", tmp_path / "media")
    return tmp_path / "media"


def picture(fmt="JPEG", size=(2000, 1000), **save):
    out = io.BytesIO()
    Image.new("RGB", size, "teal").save(out, fmt, **save)
    return out.getvalue()


def send(browser, event, data, alt="A robot", name="a.jpg", **fields):
    return browser.post(f"/admin/events/{event.id}/photos", files={"file": (name, data, "image/jpeg")},
                        data={"kind": "gallery", "alt_text": alt, "csrf_token": browser.token("/admin/setup")} | fields)


def test_photo_is_resized_and_location_removed(admin, db, make_event, media):
    exif = Image.Exif()
    exif.get_ifd(0x8825)[1] = "N"
    exif[0x0112] = 6  # stored sideways
    assert send(admin, make_event("talk"), picture(exif=exif)).status_code == 303
    photo = db.scalar(select(Photo))
    assert (photo.width, photo.height) == (800, 1600)  # turned upright, then resized
    files = sorted(media.iterdir())
    assert len(files) == 2
    for f in files:
        with Image.open(f) as saved:
            assert saved.format == "WEBP" and not saved.getexif() and max(saved.size) <= 1600


@pytest.mark.parametrize("data", [b"<svg onload=alert(1)>", b"GIF89a", b"", picture("GIF"), picture("BMP"), picture()[:200]])
def test_files_that_are_not_real_photos_are_refused(admin, db, make_event, media, data):
    assert send(admin, make_event("talk"), data).status_code == 422
    assert count(db, Photo) == 0 and not media.exists()


def test_photo_limits(admin, make_event, monkeypatch):
    event = make_event("talk")
    assert send(admin, event, picture(), alt="  ").status_code == 422
    monkeypatch.setattr(images, "MAX_PIXELS", 1000)
    assert send(admin, event, picture()).status_code == 422
    assert send(admin, event, b"x" * (12 * 1024 * 1024)).status_code == 413


def test_gallery_cover_order_delete_and_poster(admin, db, make_event, media):
    event = make_event("talk")
    for n in range(3):
        send(admin, event, picture(size=(50, 50)), alt=f"P{n}")
    a, b, c = db.scalars(select(Photo).order_by(Photo.position)).all()
    assert a.is_cover and not b.is_cover
    order = f"/admin/events/{event.id}/photos/order"
    assert act(admin, order, ids=f"{c.id},{a.id},{b.id}").status_code == 200
    assert act(admin, order, ids=f"{c.id},{a.id}").status_code == 409
    act(admin, f"/admin/photos/{b.id}", action="cover")
    act(admin, f"/admin/photos/{b.id}", action="delete")
    db.expire_all()
    assert [(p.alt_text, p.is_cover) for p in db.scalars(select(Photo).order_by(Photo.position))] == [("P2", True), ("P0", False)]
    assert len(list(media.iterdir())) == 4
    for _ in range(2):  # a new poster replaces the old one
        send(admin, event, picture(size=(50, 50)), kind="poster")
    assert count(db, Photo, Photo.kind == "poster") == 1 and len(list(media.iterdir())) == 6


def test_post_photos_page(admin, db, make_event, media):
    past = dict(starts_at=utcnow() - timedelta(days=3), ends_at=utcnow() - timedelta(days=3, hours=-2))
    done, draft = make_event("robo-night", **past), make_event("secret-plan", status="draft")
    html = admin.get("/admin/photos").text
    assert "Finished events without photos" in html and f'value="{done.id}"' in html
    token = admin.token("/admin/photos")

    def post(event_id, data, alt="Two robots", **headers):
        return admin.post("/admin/photos", files={"file": ("a.jpg", data, "image/jpeg")}, headers=headers,
                          data={"event_id": event_id, "alt_text": alt, "caption": "Final lap", "csrf_token": token})

    assert post(done.id, picture()).headers["location"] == f"/admin/photos?event={done.id}&m=posted"
    assert post(draft.id, picture(), "Hidden stage", accept="application/json").json() == {"ok": True}
    assert post(done.id, b"not a photo").status_code == 422 and post(done.id, picture(), alt=" ").status_code == 422
    assert post(done.id, b"no", accept="application/json").json()["error"] and post(99999, picture()).status_code == 404
    assert count(db, Photo) == 2 and count(db, ActivityLog, ActivityLog.action == "photo.gallery_added") == 2
    assert "Finished events without photos" not in admin.get("/admin/photos").text
    assert "Everyone can see them now" in admin.get(f"/admin/photos?event={done.id}&m=posted").text
    admin.cookies.clear()  # a visitor sees the published event's photo and nothing from the draft
    page = admin.get("/events/robo-night").text
    assert "Two robots" in page and "Final lap" in page and "/admin/" not in page
    gallery = admin.get("/gallery").text
    assert "robo-night" in gallery and "New, 1 photo" in gallery and "secret-plan" not in gallery + admin.get("/").text


def test_viewers_cannot_post_photos(browser, db, make_user, make_event, media):
    make_user("viewer")
    event = make_event("talk")
    browser.sign_in("viewer")
    for path in ("/admin/photos", f"/admin/events/{event.id}/photos"):
        answer = browser.post(path, files={"file": ("a.jpg", picture(), "image/jpeg")},
                              data={"event_id": event.id, "alt_text": "x", "csrf_token": browser.token("/")})
        assert answer.status_code == 403
    assert browser.get("/admin/photos").status_code == 403 and count(db, Photo) == 0 and not media.exists()


# --- Excel import --------------------------------------------------------------------
def workbook(rows):
    out = io.BytesIO()
    pd.DataFrame(rows).to_excel(out, index=False, header=False)
    return out.getvalue()


def upload(browser, data):
    return browser.post("/admin/imports", files={"file": ("list.xlsx", data)}, data={"csrf_token": browser.token("/admin/setup")})


SECTIONS = [["School of Engineering", None, None, None], ["Robo Race", None, None, None],
            ["Sl No", "Name of the Student", "USN", "Email ID"], [1, "Asha", "u1", "ASHA@example.test"],
            [2, "Ravi", "U2", "bad-email"], [3, "Asha", "U1", None],
            ["Quiz", None, None, None], [1, "Asha", "U1", None], [2, None, "U9", None], [3, "Existing", "R1", None]]


def test_sectioned_import_preview_confirm_undo(admin, db):
    known = person(db, 1)
    db.add(Category(slug="tech", name="Tech")); db.commit()
    data = workbook(SECTIONS)
    url = upload(admin, data).headers["location"]
    text = admin.get(url + "?show=error").text
    assert "email address doesn&#39;t look right" in text and "name is missing" in text
    assert "Repeated in this workbook" in admin.get(url + "?show=duplicate").text
    assert count(db, Event) == count(db, Registration) == 0  # a preview adds nothing
    assert act(admin, url + "/confirm").status_code == 422
    ok = dict(event_date="2026-03-01", category_id=str(db.scalar(select(Category.id))))
    assert act(admin, url + "/confirm", **ok).status_code == 303
    assert act(admin, url + "/confirm", **ok).status_code == 409
    assert set(db.execute(select(Event.title, Event.status))) == {("Robo Race", "draft"), ("Quiz", "draft")}
    assert count(db, Registration) == 3 and count(db, Participant) == 2
    assert db.scalar(select(Organiser.name)) == "School of Engineering"
    again = upload(admin, data).headers["location"]
    assert "already imported" in admin.get(again).text and "Ready (0)" in admin.get(again).text
    row = db.scalar(select(Registration).join(Participant).where(Participant.roll_number == "U1")); row.attended = True; db.commit()
    assert "Kept 1 registrations" in act(admin, url + "/undo").text
    assert count(db, Registration) == 1 and count(db, Event) == 1
    assert count(db, Participant, Participant.id == known.id) == 1


def test_undo_leaves_nothing_behind_and_allows_reimport(admin, db):
    db.add(Category(slug="tech", name="Tech")); db.commit()
    data = workbook([["Name", "Roll number", "Event"], ["A", 101, "Quiz"], ["B", 102, "Quiz"]])
    ok = dict(event_date="2026-03-01", category_id=str(db.scalar(select(Category.id))))
    for _ in range(2):
        url = upload(admin, data).headers["location"]
        act(admin, url + "/confirm", **ok)
        assert set(db.scalars(select(Participant.roll_number))) == {"101", "102"}
        act(admin, url + "/undo")
        assert count(db, Event) == count(db, Registration) == count(db, Participant) == 0


@pytest.mark.parametrize("data", [b"not a workbook", b"PK\x03\x04broken", workbook([["just", "words"], ["a", "b"]])])
def test_unreadable_workbooks_are_explained(admin, db, data):
    assert upload(admin, data).status_code == 422
    assert count(db, DataImport) == 0


def test_template_can_be_imported(admin):
    data = admin.get("/admin/imports/template.xlsx").content
    assert "Ready (1)" in admin.get(upload(admin, data).headers["location"]).text


# --- People, setup and analytics ----------------------------------------------------------
def test_account_controls(admin, db, make_user):
    viewer = make_user("viewer")
    me = db.scalar(select(User).where(User.role == "admin"))
    url = f"/admin/people/{viewer.id}"
    for action in ("disable", "make_viewer"):
        assert act(admin, f"/admin/people/{me.id}", action=action).status_code == 409
    act(admin, url, action="make_admin"); act(admin, url, action="disable")
    db.expire_all()
    assert (viewer.role, viewer.is_active) == ("admin", False)
    record = person(db, 1)
    assert act(admin, url, action="link", roll_number="r1").status_code == 303
    db.expire_all()
    assert record.user_id == viewer.id
    assert act(admin, f"/admin/people/{me.id}", action="link", roll_number="r1").status_code == 409


def test_setup_protects_things_in_use(admin, db, make_event):
    event = make_event("talk")
    assert act(admin, "/admin/setup", what="organiser", name="Robotics Club", kind="club").status_code == 303
    assert act(admin, "/admin/setup", what="organiser", name="robotics club", kind="club").status_code == 409
    assert act(admin, "/admin/setup", what="category", item_id=str(event.category_id), action="delete").status_code == 409
    club = db.scalar(select(Organiser))
    assert act(admin, "/admin/setup", what="organiser", item_id=str(club.id), action="delete").status_code == 303


def test_analytics_numbers(admin, db, make_event):
    from app.services.analytics import summary
    club = Organiser(slug="c", name="Club", kind="club"); db.add(club); db.flush()
    a, b = make_event("a", organiser=club, capacity=4), make_event("b", organiser=club)
    make_event("hidden", status="draft")
    p, q = person(db, 1, department="CSE"), person(db, 2)
    one = register(db, a.id, p)[0]; register(db, a.id, q); register(db, b.id, p)
    gone = register(db, b.id, q)[0]; gone.status = "cancelled"
    one.attended = True; db.add(Result(registration_id=one.id, rank=1)); db.commit()
    data = summary(db)
    assert data["totals"] == {"events": 2, "registrations": 3, "people": 2, "awards": 1, "rating": None, "attendance": 100}
    assert data["charts"]["schools"] == [["Club", 2]] and data["charts"]["seats"][0] == ["a", 50]
    assert data["charts"]["departments"] == [["CSE", 2], ["Not recorded", 1]]
    assert data["engagement"][0]["score"] == 100.0
    assert summary(db, start=utcnow() + timedelta(days=30))["totals"]["events"] == 0
    assert admin.get("/admin/analytics?start=junk&category=x").status_code == 200


def test_photos_kept_in_the_database(admin, browser, db, make_event, monkeypatch, tmp_path):
    monkeypatch.setattr(images, "MEDIA", tmp_path / "none")
    monkeypatch.setattr(type(images.get_settings()), "photos_in_database", True)
    event = make_event("fair")
    send = lambda: admin.post(f"/admin/events/{event.id}/photos", files={"file": ("a.png", picture())},
                              data={"kind": "gallery", "alt_text": "A crowd", "csrf_token": admin.token()})
    assert send().status_code == 303
    photo = db.scalar(select(Photo))
    for url in (photo.url, photo.thumb_url):
        r = browser.get(url)
        assert r.status_code == 200 and r.headers["content-type"] == "image/webp" and "immutable" in r.headers["cache-control"]
        assert r.content[8:12] == b"WEBP"
    assert browser.get("/photo/unknown").headers["cache-control"] == "no-store"
    assert not (tmp_path / "none").exists()
    monkeypatch.setattr(images, "DATABASE_LIMIT", 0)
    assert send().status_code == 422 and count(db, Photo) == 1
    assert admin.post_form(f"/admin/photos/{photo.id}", action="delete").status_code == 303
    assert count(db, PhotoFile) == 0
