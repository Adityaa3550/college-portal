"""Finds the events the public may see, and everything the event page shows."""
import calendar
from datetime import date, datetime, time, timedelta, timezone
from urllib.parse import urlencode

from sqlalchemy import String, and_, case, cast, func, or_, select, tuple_
from sqlalchemy.orm import Session, joinedload

from ..config import get_settings
from ..models import (PUBLIC_STATUSES, Category, Event, Organiser, Participant, Photo, Registration, Result,
                      SavedEvent, User)
from ..security import utcnow
from ..web import event_url, local, local_midnight

VISIBLE = (Event.status.in_(PUBLIC_STATUSES), Event.archived_at.is_(None))
UPCOMING = and_(Event.starts_at > func.now(), Event.status != "completed")
STARTED = or_(Event.starts_at <= func.now(), Event.status == "completed")
CARD = (joinedload(Event.category), joinedload(Event.organiser), joinedload(Event.poster), joinedload(Event.cover))


def visible_events():
    return select(Event).options(*CARD).where(*VISIBLE)


def matching(q: str = "", organisers=(), category: str = "", series: str = "") -> list:
    where = []
    if q := q.strip()[:80]:
        found = lambda column: column.icontains(q, autoescape=True)
        where.append(or_(found(Event.title), found(Event.description), found(Event.venue), found(Event.series),
                         Event.organiser.has(found(Organiser.name))))
    if organisers := [o for o in organisers if o]:
        where.append(Event.organiser.has(Organiser.slug.in_(organisers)))
    if category:
        where.append(Event.category.has(Category.slug == category))
    if series:
        where.append(func.lower(Event.series) == series.strip().lower())
    return where


def _grouped(where, newest_first: bool, group: bool):
    order = Event.starts_at.desc() if newest_first else Event.starts_at
    alone = "id:" + cast(Event.id, String)
    key = case((Event.series == "", alone), else_="series:" + func.lower(Event.series)) if group else alone
    ranked = select(Event.id, func.row_number().over(partition_by=key, order_by=(order, Event.id)).label("n"),
                    func.count().over(partition_by=key).label("dates")).where(*VISIBLE, *where).subquery()
    return ranked, order


def count_cards(db: Session, *where, group: bool = True) -> int:
    ranked, _ = _grouped(where, False, group)
    return db.scalar(select(func.count()).select_from(ranked).where(ranked.c.n == 1))


def cards(db: Session, *where, newest_first: bool = False, group: bool = True, limit: int = 8, offset: int = 0):
    """Events with how many dates each stands for: a series appears once, as its nearest date."""
    ranked, order = _grouped(where, newest_first, group)
    return db.execute(select(Event, ranked.c.dates).join(ranked, ranked.c.id == Event.id).options(*CARD)
                      .where(ranked.c.n == 1).order_by(order, Event.id).limit(limit).offset(offset)).all()


def featured(db: Session) -> list[Event]:
    """Chosen by an admin; otherwise the soonest events, or the latest ones when nothing is planned."""
    ahead = (Event.ends_at > func.now(), Event.status == "published")
    chosen = db.scalars(visible_events().where(*ahead, Event.is_featured).order_by(Event.starts_at).limit(6)).all()
    return list(chosen) or [e for e, _ in cards(db, *ahead, limit=5)] or \
        [e for e, _ in cards(db, STARTED, newest_first=True, limit=3)]


def by_day(db: Session, first: date, last: date, *where) -> dict[date, list[Event]]:
    """Every day in the range with its events. Events over several days appear on each."""
    found = db.scalars(visible_events().where(
        Event.ends_at > local_midnight(first), Event.starts_at < local_midnight(last + timedelta(days=1)), *where)
        .order_by(Event.starts_at, Event.id)).all()
    days = {first + timedelta(days=n): [] for n in range((last - first).days + 1)}
    for event in found:
        day = max(first, local(event.starts_at).date())
        end = min(last, local(event.ends_at - timedelta(microseconds=1)).date())
        while day <= end:
            days[day].append(event)
            day += timedelta(days=1)
    return days


def month_weeks(db: Session, month: date, *where) -> list[list[tuple[date, list[Event]]]]:
    weeks = calendar.Calendar().monthdatescalendar(month.year, month.month)
    days = by_day(db, weeks[0][0], weeks[-1][-1], *where)
    return [[(day, days[day]) for day in week] for week in weeks]


def closes_at(event: Event) -> datetime:
    return event.registration_deadline or (event.starts_at if event.time_known else event.ends_at)


def is_open(event: Event) -> bool:
    now = utcnow()
    return event.status == "published" and not event.archived_at and now < closes_at(event) and now < event.ends_at


def is_over(event: Event) -> bool:
    return event.status == "completed" or event.ends_at <= utcnow()


def gallery(db: Session, event_id: int) -> list[Photo]:
    return db.scalars(select(Photo).where(Photo.event_id == event_id, Photo.kind == "gallery")
                      .order_by(Photo.position, Photo.id)).all()


def latest_photos(db: Session, limit: int = 9, per_event: int = 2) -> list[Photo]:
    """The newest gallery photos the public may see, with only a few from each event."""
    ranked = (select(Photo.id, func.row_number().over(partition_by=Photo.event_id, order_by=(
        Photo.is_cover.desc(), Photo.created_at.desc(), Photo.id.desc())).label("n"))
        .join(Event, Event.id == Photo.event_id).where(*VISIBLE, Photo.kind == "gallery").subquery())
    return db.scalars(select(Photo).join(ranked, ranked.c.id == Photo.id).where(ranked.c.n <= per_event)
                      .options(joinedload(Photo.event)).order_by(Photo.created_at.desc(), Photo.id.desc()).limit(limit)).all()


def photo_counts(db: Session, event_ids) -> dict[int, tuple[int, bool]]:
    """For each event: how many gallery photos it has, and whether any were posted in the last 7 days."""
    return {e: (n, new) for e, n, new in db.execute(
        select(Photo.event_id, func.count(), func.max(Photo.created_at) > func.now() - timedelta(days=7))
        .where(Photo.event_id.in_(list(event_ids)), Photo.kind == "gallery").group_by(Photo.event_id))}


def event_details(db: Session, event: Event, user: User | None) -> dict:
    taken = db.scalar(select(func.count()).select_from(Registration).where(
        Registration.event_id == event.id, Registration.status == "confirmed"))
    # Names and awards only: never contact details or roll numbers.
    results = db.execute(select(Participant.full_name, Result.rank, Result.award)
                         .select_from(Result).join(Registration, Registration.id == Result.registration_id)
                         .join(Participant).where(Registration.event_id == event.id, Registration.status == "confirmed")
                         .order_by(Result.rank.nulls_last(), Participant.full_name)).all()
    mine = place = None
    saved = False
    if user:
        saved = db.get(SavedEvent, (user.id, event.id)) is not None
        mine = db.scalar(select(Registration).join(Participant).where(
            Registration.event_id == event.id, Participant.user_id == user.id, Registration.status != "cancelled"))
        if mine and mine.status == "waitlisted":
            place = db.scalar(select(func.count()).select_from(Registration).where(
                Registration.event_id == event.id, Registration.status == "waitlisted",
                tuple_(Registration.queued_at, Registration.id) <= (mine.queued_at, mine.id)))
    dates = db.scalars(visible_events().where(*matching(series=event.series), Event.id != event.id, UPCOMING)
                       .order_by(Event.starts_at).limit(6)).all() if event.series else []
    return dict(event=event, seats_left=max(0, event.capacity - taken), results=results, mine=mine, place=place,
                saved=saved, dates=dates, gallery=gallery(db, event.id), is_past=is_over(event), open=is_open(event),
                closes=closes_at(event), google=google_link(event))


# --- Calendars ------------------------------------------------------------------
def _span(event: Event) -> tuple[str, str]:
    if event.time_known:
        return tuple(d.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ") for d in (event.starts_at, event.ends_at))
    last = local(event.ends_at)
    after = last.date() if last.time() == time.min else last.date() + timedelta(days=1)
    return local(event.starts_at).strftime("%Y%m%d"), after.strftime("%Y%m%d")


def google_link(event: Event) -> str:
    return "https://calendar.google.com/calendar/render?" + urlencode({
        "action": "TEMPLATE", "text": event.title, "dates": "/".join(_span(event)), "location": event.venue,
        "details": event_url(event)})


def calendar_file(event: Event) -> bytes:
    def text(value: str) -> str:
        value = value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
        return "\\n".join(value.splitlines())

    kind = "" if event.time_known else ";VALUE=DATE"
    start, end = _span(event)
    stamp = event.updated_at.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", f"PRODID:-//{text(get_settings().portal_name)}//Events//EN",
             "BEGIN:VEVENT", f"UID:event-{event.id}@campus-events", f"DTSTAMP:{stamp}",
             f"DTSTART{kind}:{start}", f"DTEND{kind}:{end}", f"SUMMARY:{text(event.title)}",
             f"LOCATION:{text(event.venue)}", f"DESCRIPTION:{text(event.description)}", f"URL:{event_url(event)}",
             f"STATUS:{'CANCELLED' if event.status == 'cancelled' else 'CONFIRMED'}", "END:VEVENT", "END:VCALENDAR"]
    out = []
    for line in lines:  # the format allows 75 bytes a line, never splitting a character
        part = ""
        for char in line:
            if len((part + char).encode()) > 74:
                out.append(part)
                part = " "
            part += char
        out.append(part)
    return ("\r\n".join(out) + "\r\n").encode()
