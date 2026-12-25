"""Pages anyone can open."""
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import KINDS, Category, Event, Organiser, Photo, PhotoFile
from ..security import public
from ..services import listing
from ..services.listing import STARTED, UPCOMING, VISIBLE, cards, count_cards
from ..web import page, pages, today

router = APIRouter(dependencies=[Depends(public)])
PER_PAGE = 12


@router.get("/")
def home(request: Request, db: Session = Depends(get_db)):
    ahead = (Event.ends_at > func.now(), Event.status == "published")
    week = listing.by_day(db, today(), today() + timedelta(days=6))
    upcoming = cards(db, *ahead)
    topics = db.execute(select(Category, func.count(Event.id)).join(Event).where(*VISIBLE)
                        .group_by(Category.id).order_by(func.count(Event.id).desc(), Category.name)).all()
    clubs = db.scalar(select(func.count(Event.organiser_id.distinct())).where(*VISIBLE))
    return page(request, "home.html", featured=listing.featured(db), week=week if any(week.values()) else None,
                next_event=upcoming[0][0] if upcoming else None, upcoming=upcoming, topics=topics,
                photos=listing.latest_photos(db),
                totals=(sum(n for _, n in topics), clubs, len(topics)),
                recent=cards(db, (Event.ends_at <= func.now()) | (Event.status == "completed"), newest_first=True))


@router.get("/photo/{name}")
def photo_file(name: str, db: Session = Depends(get_db)):
    """A picture kept in the database, on a site without separate photo storage."""
    found = db.get(PhotoFile, name[:100])
    if not found:
        raise HTTPException(404)
    return Response(found.data, media_type="image/webp")


def find_event(db: Session, slug: str) -> Event:
    event = db.scalar(listing.visible_events().where(Event.slug == slug))
    if not event:
        raise HTTPException(404)
    return event


def month_from(value: str) -> date:
    try:
        chosen = date.fromisoformat(f"{value}-01")
        return chosen if 2000 <= chosen.year <= 2100 else today().replace(day=1)
    except ValueError:
        return today().replace(day=1)


@router.get("/events")
def events(request: Request, tab: str = "", view: str = "list", q: str = "", school: str = "", club: str = "",
           category: str = "", series: str = "", month: str = "", p: int = 1, db: Session = Depends(get_db)):
    where = listing.matching(q, (school, club), category, series)
    chosen = {k: v for k, v in dict(q=q.strip()[:80], school=school, club=club, category=category,
                                    series=series).items() if v}
    organisers = db.scalars(select(Organiser).order_by(Organiser.name)).all()
    context = dict(chosen=chosen, schools=[o for o in organisers if o.kind == "school"],
                   clubs=[o for o in organisers if o.kind != "school"],
                   categories=db.scalars(select(Category).order_by(Category.name)).all())
    if view == "calendar":
        first = month_from(month)
        return page(request, "events.html", view=view, tab="", month=first, today=today(),
                    before=(first - timedelta(days=1)).strftime("%Y-%m"),
                    after=(first + timedelta(days=32)).strftime("%Y-%m"),
                    weeks=listing.month_weeks(db, first, *where), **context)
    group = not series
    counts = {"upcoming": count_cards(db, UPCOMING, *where, group=group),
              "past": count_cards(db, STARTED, *where, group=group)}
    if tab not in counts:  # open the tab that has something in it
        tab = "upcoming" if counts["upcoming"] or not counts["past"] else "past"
    paging = pages(counts[tab], p, PER_PAGE)
    rows = cards(db, UPCOMING if tab == "upcoming" else STARTED, *where, newest_first=tab == "past", group=group,
                 limit=PER_PAGE, offset=paging["offset"])
    return page(request, "events.html", view="list", tab=tab, counts=counts, rows=rows, paging=paging, **context)


@router.get("/events/{slug}")
def event_detail(request: Request, slug: str, db: Session = Depends(get_db)):
    return page(request, "event.html", **listing.event_details(db, find_event(db, slug), request.state.user))


@router.get("/events/{slug}/calendar.ics")
def event_calendar(slug: str, db: Session = Depends(get_db)):
    event = find_event(db, slug)
    return Response(listing.calendar_file(event), media_type="text/calendar; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{event.slug}.ics"'})


@router.get("/community")
def community(request: Request, db: Session = Depends(get_db)):
    total = select(func.count()).select_from(Event).where(*VISIBLE, Event.organiser_id == Organiser.id)
    rows = db.execute(select(Organiser, total.scalar_subquery(), total.where(UPCOMING).scalar_subquery())
                      .order_by(Organiser.name)).all()
    # Each card shows the poster of that organiser's newest event.
    posters = {o: p for o, p in db.execute(
        select(Event.organiser_id, Photo).join(Photo, (Photo.event_id == Event.id) & (Photo.kind == "poster"))
        .where(*VISIBLE, Event.organiser_id.is_not(None)).ext(distinct_on(Event.organiser_id))
        .order_by(Event.organiser_id, Event.starts_at.desc()))}
    return page(request, "community.html", posters=posters, groups=[(kind, [r for r in rows if r[0].kind == kind]) for kind in KINDS])


@router.get("/community/{slug}")
def organiser(request: Request, slug: str, db: Session = Depends(get_db)):
    found = db.scalar(select(Organiser).where(Organiser.slug == slug))
    if not found:
        raise HTTPException(404)
    mine = Event.organiser_id == found.id
    return page(request, "organiser.html", organiser=found, kind=KINDS[found.kind], upcoming=cards(db, UPCOMING, mine, limit=12),
                past=cards(db, STARTED, mine, newest_first=True, limit=12))


@router.get("/gallery")
def galleries(request: Request, p: int = 1, db: Session = Depends(get_db)):
    has_photos = Event.cover.has()
    paging = pages(count_cards(db, has_photos, group=False), p, PER_PAGE)
    rows = cards(db, has_photos, newest_first=True, group=False, limit=PER_PAGE, offset=paging["offset"])
    return page(request, "gallery.html", paging=paging, rows=rows,
                counts=listing.photo_counts(db, [e.id for e, _ in rows]))


@router.get("/healthz")
def health(db: Session = Depends(get_db)):
    db.execute(text("select 1"))
    return {"ok": True}
