
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session, joinedload

from ..db import get_db
from ..models import Category, Event, Organiser, Photo, Registration
from ..security import admin_only
from ..services import images
from ..services.accounts import record
from ..services.listing import event_details, gallery
from ..services.mailer import notify_seats
from ..services.registrations import confirmed, fill_seats, lock
from ..web import go, local, make_slug, page, pages, parse_local

router = APIRouter(prefix="/admin", dependencies=[Depends(admin_only)])

# What each button does: (statuses it works from, new status)
ACTIONS = {"publish": (("draft", "cancelled"), "published"), "unpublish": (("published",), "draft"),
           "cancel": (("published",), "cancelled"), "complete": (("published",), "completed"),
           "reopen": (("completed",), "published")}


def find(db: Session, event_id: int) -> Event:
    event = db.scalar(select(Event).options(joinedload(Event.category), joinedload(Event.organiser),
                                            joinedload(Event.poster)).where(Event.id == event_id))
    if not event:
        raise HTTPException(404)
    return event


@router.get("/events")
def events(request: Request, q: str = "", status: str = "", p: int = 1, db: Session = Depends(get_db)):
    where = [Event.archived_at.is_not(None) if status == "archived" else Event.archived_at.is_(None)]
    if status in ("draft", "published", "cancelled", "completed"):
        where.append(Event.status == status)
    if q := q.strip()[:80]:
        where.append(or_(Event.title.icontains(q, autoescape=True), Event.venue.icontains(q, autoescape=True)))
    paging = pages(db.scalar(select(func.count()).select_from(Event).where(*where)), p, 25)
    taken = (select(func.count()).select_from(Registration).where(
        Registration.event_id == Event.id, Registration.status == "confirmed").scalar_subquery())
    rows = db.execute(select(Event, taken).options(joinedload(Event.category), joinedload(Event.poster))
                      .where(*where).order_by(Event.starts_at.desc(), Event.id.desc())
                      .limit(25).offset(paging["offset"])).all()
    return page(request, "admin/events.html", rows=rows, q=q, chosen=status, paging=paging)


def form_page(request: Request, db: Session, event: Event | None, values: dict, errors=(), status=200):
    return page(request, "admin/event_form.html", status=status, event=event, v=values, errors=errors,
                series=db.scalars(select(Event.series).where(Event.series != "").distinct().order_by(Event.series)).all(),
                categories=db.scalars(select(Category).order_by(Category.name)).all(),
                organisers=db.scalars(select(Organiser).order_by(Organiser.kind, Organiser.name)).all())


def as_form(event: Event) -> dict:
    stamp = lambda d: local(d).strftime("%Y-%m-%dT%H:%M") if d else ""
    return {"title": event.title, "description": event.description, "category_id": event.category_id,
            "organiser_id": event.organiser_id, "venue": event.venue, "starts_at": stamp(event.starts_at),
            "ends_at": stamp(event.ends_at), "registration_deadline": stamp(event.registration_deadline),
            "capacity": event.capacity, "is_competition": event.is_competition, "date_only": not event.time_known,
            "series": event.series, "is_featured": event.is_featured}


def event_form(title: str = Form(""), description: str = Form(""), category_id: str = Form(""),
               organiser_id: str = Form(""), venue: str = Form(""), starts_at: str = Form(""),
               ends_at: str = Form(""), registration_deadline: str = Form(""), capacity: str = Form(""),
               is_competition: bool = Form(False), date_only: bool = Form(False),
               series: str = Form(""), is_featured: bool = Form(False)) -> dict:
    return dict(title=" ".join(title.split()), description=description.strip(), category_id=category_id,
                organiser_id=organiser_id, venue=" ".join(venue.split()), starts_at=starts_at, ends_at=ends_at,
                registration_deadline=registration_deadline, capacity=capacity,
                is_competition=is_competition, date_only=date_only, series=" ".join(series.split()),
                is_featured=is_featured)


def check(db: Session, raw: dict) -> tuple[dict, list[str]]:
    errors = []
    whole = lambda text: int(text) if text.isascii() and text.isdigit() and len(text) < 8 else None
    category, organiser, capacity = whole(raw["category_id"]), whole(raw["organiser_id"]), whole(raw["capacity"])
    start, end = parse_local(raw["starts_at"]), parse_local(raw["ends_at"])
    deadline = parse_local(raw["registration_deadline"])
    if not 3 <= len(raw["title"]) <= 150:
        errors.append("Give the event a title of 3 to 150 characters.")
    if len(raw["description"]) > 10_000 or len(raw["venue"]) > 160 or len(raw["series"]) > 120:
        errors.append("The description, venue or series name is too long.")
    if not (category and db.get(Category, category)):
        errors.append("Choose a category.")
    if raw["organiser_id"] and not (organiser and db.get(Organiser, organiser)):
        errors.append("Choose an organiser from the list.")
    if not start or not end:
        errors.append("Enter a start and an end.")
    elif end <= start:
        errors.append("The end must be after the start.")
    if raw["registration_deadline"] and not deadline:
        errors.append("The registration deadline isn't a valid date and time.")
    elif deadline and end and deadline > end:
        errors.append("The registration deadline can't be after the event ends.")
    if not capacity or capacity > 100_000:
        errors.append("Capacity must be a whole number from 1 to 100,000.")
    return dict(title=raw["title"], description=raw["description"], venue=raw["venue"], category_id=category,
                organiser_id=organiser, starts_at=start, ends_at=end, registration_deadline=deadline,
                capacity=capacity, is_competition=raw["is_competition"], time_known=not raw["date_only"],
                series=raw["series"], is_featured=raw["is_featured"]), errors


@router.get("/events/new")
def new_event(request: Request, db: Session = Depends(get_db)):
    return form_page(request, db, None, {"capacity": 100})


@router.post("/events/new")
def create_event(request: Request, raw: dict = Depends(event_form), db: Session = Depends(get_db)):
    values, errors = check(db, raw)
    if errors:
        return form_page(request, db, None, raw, errors, 422)
    event = Event(**values, slug=make_slug(db, Event, values["title"]), created_by_id=request.state.user.id)
    db.add(event)
    db.flush()
    record(db, request.state.user, "event.created", event.title)
    db.commit()
    return go(f"/admin/events/{event.id}/photos?m=created")


@router.get("/events/{event_id}")
def edit_event(request: Request, event_id: int, db: Session = Depends(get_db)):
    event = find(db, event_id)
    return form_page(request, db, event, as_form(event))


@router.post("/events/{event_id}")
def save_event(request: Request, background: BackgroundTasks, event_id: int, raw: dict = Depends(event_form),
               db: Session = Depends(get_db)):
    event = find(db, event_id)
    values, errors = check(db, raw)
    if not errors:
        lock(db, event_id)
        if values["capacity"] < event.capacity and values["capacity"] < (taken := confirmed(db, event_id)):
            errors.append(f"{taken} people already have a seat, so capacity can't go below that.")
    if errors:
        return form_page(request, db, event, raw, errors, 422)
    changed = [k for k, value in values.items() if getattr(event, k) != value]
    for key in changed:
        setattr(event, key, values[key])
    if changed:
        db.flush()
        notify_seats(background, event, fill_seats(db, event))  # more capacity may free seats
        record(db, request.state.user, "event.edited",
               f"{event.title}: {', '.join(c.removesuffix('_id').replace('_', ' ') for c in changed)}")
    db.commit()
    return go(f"/admin/events/{event.id}?m=saved")


@router.post("/events/{event_id}/duplicate")
def duplicate(request: Request, event_id: int, db: Session = Depends(get_db)):
    old = find(db, event_id)
    title = f"{old.title[:142]} (copy)"
    copy = Event(slug=make_slug(db, Event, old.title), title=title, created_by_id=request.state.user.id,
                 **{k: getattr(old, k) for k in ("description", "category_id", "organiser_id", "venue", "starts_at",
                                                 "ends_at", "time_known", "registration_deadline", "capacity",
                                                 "is_competition", "series")})
    db.add(copy)
    db.flush()
    record(db, request.state.user, "event.duplicated", old.title)
    db.commit()
    return go(f"/admin/events/{copy.id}?m=copied")


@router.post("/events/{event_id}/status")
def change_status(request: Request, background: BackgroundTasks, event_id: int, action: str = Form(""),
                  db: Session = Depends(get_db)):
    event = find(db, event_id)
    lock(db, event_id)
    now = db.scalar(select(func.now()))
    if action in ("archive", "restore"):
        event.archived_at = now if action == "archive" else None
    elif action in ACTIONS and event.status in ACTIONS[action][0]:
        if action == "unpublish" and db.scalar(select(Registration.id).where(
                Registration.event_id == event.id, Registration.status != "cancelled").limit(1)):
            raise HTTPException(409, "People have registered, so cancel the event instead of hiding it.")
        if action == "complete" and event.starts_at > now:
            raise HTTPException(409, "This event hasn't started yet.")
        event.status = ACTIONS[action][1]
        db.flush()
        notify_seats(background, event, fill_seats(db, event))
    else:
        raise HTTPException(409, "That can't be done with the event as it is now.")
    record(db, request.state.user, f"event.{action}", event.title)
    db.commit()
    return go(f"/admin/events/{event.id}?m=status")


@router.get("/events/{event_id}/preview")
def preview(request: Request, event_id: int, db: Session = Depends(get_db)):
    event = find(db, event_id)
    return page(request, "event.html", preview=True, **event_details(db, event, None))


# --- Photos -------------------------------------------------------------------
def find_photo(db: Session, photo_id: int) -> Photo:
    photo = db.get(Photo, photo_id)
    if not photo:
        raise HTTPException(404)
    return photo


@router.get("/events/{event_id}/photos")
def photos(request: Request, event_id: int, db: Session = Depends(get_db)):
    return page(request, "admin/event_photos.html", event=find(db, event_id), gallery=gallery(db, event_id))


def add_photo(db: Session, user, background: BackgroundTasks, event: Event, file: UploadFile, kind: str,
              alt_text: str, caption: str) -> None:
    """Checks and saves one photo. Raises BadImage with a message for the admin."""
    alt = " ".join(alt_text.split())[:250]
    if kind not in ("poster", "gallery"):
        raise images.BadImage("Choose poster or gallery.")
    if not alt:
        raise images.BadImage("Describe the photo for people who can't see it.")
    full, thumb, width, height = images.prepare(file.file.read(images.MAX_BYTES + 1))
    key, url, thumb_url = images.store(full, thumb)
    try:
        lock(db, event.id)  # so two uploads can't both become the poster or the cover
        if kind == "poster" and event.poster:
            background.add_task(images.remove, event.poster.storage_key)
            db.delete(event.poster)
            db.flush()
        last = db.execute(select(func.count(), func.coalesce(func.max(Photo.position), 0)).where(
            Photo.event_id == event.id, Photo.kind == "gallery")).one()
        db.add(Photo(event_id=event.id, kind=kind, storage_key=key, url=url, thumb_url=thumb_url, width=width,
                     height=height, alt_text=alt, caption=" ".join(caption.split())[:300],
                     position=last[1] + 1, is_cover=kind == "gallery" and last[0] == 0))
        record(db, user, f"photo.{kind}_added", event.title)
        db.commit()
    except Exception:
        images.remove(key)
        raise


def wants_json(request: Request) -> bool:
    return "text/html" not in request.headers.get("accept", "")


@router.post("/events/{event_id}/photos")
def upload(request: Request, event_id: int, background: BackgroundTasks, file: UploadFile = File(),
           kind: str = Form("gallery"), alt_text: str = Form(""), caption: str = Form(""),
           db: Session = Depends(get_db)):
    """One photo per request. The page sends several in turn, so one bad file doesn't lose the rest."""
    event = find(db, event_id)
    try:
        add_photo(db, request.state.user, background, event, file, kind, alt_text, caption)
    except images.BadImage as problem:
        if wants_json(request):
            return JSONResponse({"error": str(problem)}, 422)
        return page(request, "admin/event_photos.html", status=422, event=event,
                    gallery=gallery(db, event_id), error=str(problem))
    return JSONResponse({"ok": True}) if wants_json(request) else go(f"/admin/events/{event_id}/photos?m=saved")


def post_page(request: Request, db: Session, chosen: int | None, status: int = 200, error: str | None = None):
    live, now = Event.archived_at.is_(None), func.now()
    started = Event.starts_at <= now
    # Events that have started come first, newest first: those are the ones people have photos of.
    events = [(e, past) for e, past in db.execute(
        select(Event, started).where(live).order_by(started.desc(), func.abs(func.extract("epoch", Event.starts_at - now)))
        .limit(300))]
    picked = db.get(Event, chosen) if chosen else None
    if picked and not any(e.id == picked.id for e, _ in events):
        events.insert(0, (picked, picked.starts_at <= db.scalar(select(now))))
    waiting = db.scalars(select(Event).options(joinedload(Event.poster), joinedload(Event.category)).where(
        live, Event.status.in_(("published", "completed")), Event.ends_at <= now,
        ~select(Photo.id).where(Photo.event_id == Event.id, Photo.kind == "gallery").exists())
        .order_by(Event.starts_at.desc()).limit(6)).all()
    recent = db.scalars(select(Photo).join(Event, Event.id == Photo.event_id).options(joinedload(Photo.event))
                        .where(live, Photo.kind == "gallery").order_by(Photo.created_at.desc(), Photo.id.desc()).limit(12)).all()
    return page(request, "admin/photos.html", status=status, error=error, events=events, picked=picked,
                waiting=waiting, recent=recent, posted=request.query_params.get("m") == "posted")


@router.get("/photos")
def post_photos(request: Request, event: str = "", db: Session = Depends(get_db)):
    return post_page(request, db, int(event) if event.isascii() and event.isdigit() and len(event) < 9 else None)


@router.post("/photos")
def send_photo(request: Request, background: BackgroundTasks, event_id: int = Form(), file: UploadFile = File(),
               alt_text: str = Form(""), caption: str = Form(""), db: Session = Depends(get_db)):
    event = find(db, event_id)
    try:
        add_photo(db, request.state.user, background, event, file, "gallery", alt_text, caption)
    except images.BadImage as problem:
        if wants_json(request):
            return JSONResponse({"error": str(problem)}, 422)
        return post_page(request, db, event_id, 422, str(problem))
    return JSONResponse({"ok": True}) if wants_json(request) else go(f"/admin/photos?event={event_id}&m=posted")


@router.post("/events/{event_id}/photos/order")
def order_photos(event_id: int, ids: str = Form(""), db: Session = Depends(get_db)):
    lock(db, event_id)
    current = {p.id: p for p in gallery(db, event_id)}
    wanted = [int(i) for i in ids.split(",") if i.isascii() and i.isdigit()]
    if len(wanted) != len(current) or set(wanted) != set(current):
        raise HTTPException(409, "The gallery changed. Refresh the page and try again.")
    for position, photo_id in enumerate(wanted, 1):
        current[photo_id].position = position
    db.commit()
    return {"ok": True}


@router.post("/photos/{photo_id}")
def edit_photo(request: Request, photo_id: int, background: BackgroundTasks, action: str = Form("save"),
               alt_text: str = Form(""), caption: str = Form(""), db: Session = Depends(get_db)):
    photo = find_photo(db, photo_id)
    event = lock(db, photo.event_id)
    back = f"/admin/events/{event.id}/photos"
    if action == "delete":
        background.add_task(images.remove, photo.storage_key)
        db.delete(photo)
        db.flush()
        rest = gallery(db, event.id)
        if photo.is_cover and rest:
            rest[0].is_cover = True
        record(db, request.state.user, "photo.deleted", event.title)
        db.commit()
        return go(back + "?m=removed")
    if action in ("up", "down"):
        row = gallery(db, event.id)
        i = next((n for n, p in enumerate(row) if p.id == photo.id), None)
        j = None if i is None else i + (1 if action == "down" else -1)
        if j is not None and 0 <= j < len(row):
            row[i], row[j] = row[j], row[i]
        for position, item in enumerate(row, 1):
            item.position = position
    elif action == "cover" and photo.kind == "gallery":
        db.execute(update(Photo).where(Photo.event_id == event.id).values(is_cover=False))
        db.flush()
        db.execute(update(Photo).where(Photo.id == photo.id).values(is_cover=True))
    else:
        alt = " ".join(alt_text.split())[:250]
        if not alt:
            raise HTTPException(422, "Describe the photo for people who can't see it.")
        photo.alt_text, photo.caption = alt, " ".join(caption.split())[:300]
    db.commit()
    return go(back + "?m=saved")
