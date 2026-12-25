"""Template setup and page helpers shared by the routers."""
import itertools
import unicodedata
from datetime import date, datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select

from .config import get_settings
from .models import User
from .security import csrf_token, save_csrf_cookie, utcnow

HERE = Path(__file__).parent
templates = Jinja2Templates(directory=HERE / "templates")
_zone = ZoneInfo(get_settings().timezone)

# Pages pass a code in the address, never text, so nobody can craft a fake message.
MESSAGES = {
    "signed-out": "You're signed out.",
    "welcome": "You're signed in. Welcome!",
    "invited": "Invitation sent.",
    "saved": "Saved.",
    "posted": "Photos posted.",
    "created": "Draft created. Add a poster, preview it, then publish.",
    "copied": "Copy created as a draft. Check the dates before you publish.",
    "removed": "Removed.",
    "status": "Event updated.",
    "added": "Added to the event.",
    "waitlisted": "The event is full, so they were added to the waitlist.",
    "already": "They are already registered for this event.",
    "imported": "Import finished. New events are saved as drafts.",
    "you-registered": "You're registered. Your seat is confirmed.",
    "you-waitlisted": "The event is full, so you're on the waitlist. "
                      + ("We'll email you if a seat opens." if get_settings().emails
                         else "Look at My Events later to see if a seat opened."),
    "you-cancelled": "Your registration is cancelled.",
    "you-saved": "Saved to My events.",
    "you-unsaved": "Removed from your saved events.",
    "you-reviewed": "Thanks for your feedback.",
    "linked": "Past records linked to this account.",
}


def local(value: datetime) -> datetime:
    return value.astimezone(_zone)


def local_midnight(day: date) -> datetime:
    return datetime.combine(day, time.min, _zone)


def today() -> date:
    return local(utcnow()).date()


def is_live(event) -> bool:
    return event.status == "published" and event.starts_at <= utcnow() < event.ends_at


def event_url(event) -> str:
    return f"{get_settings().base_url}/events/{event.slug}"


def parse_local(value: str) -> datetime | None:
    """Reads a date and time from a form as campus time."""
    try:
        return datetime.fromisoformat(value).replace(tzinfo=_zone) if value else None
    except ValueError:
        return None


def slugify(value: str) -> str:
    plain = unicodedata.normalize("NFKD", value.lower())
    return "-".join("".join(c if c.isascii() and c.isalnum() else "" if unicodedata.combining(c) else " "
                            for c in plain).split())


def make_slug(db, model, title: str) -> str:
    size = model.slug.type.length - 6
    base = slugify(title)[:size].strip("-") or model.__tablename__
    taken = set(db.scalars(select(model.slug).where(model.slug.startswith(base, autoescape=True))))
    return next(s for n in itertools.count(1) if (s := base if n == 1 else f"{base}-{n}") not in taken)


def clock(value: datetime) -> str:
    return f"{local(value):%I:%M %p}".lstrip("0").replace(" ", "\u00a0")


def event_when(event) -> str:
    start, end = local(event.starts_at), local(event.ends_at)
    day = f"{start:%a} {start.day} {start:%b %Y}"
    if not event.time_known:
        return day
    if start.date() == end.date():
        return f"{day}, {clock(start)} to {clock(end)}"
    return f"{day}, {clock(start)} to {end:%a} {end.day} {end:%b}, {clock(end)}"


def asset(path: str) -> str:
    """Adds the file's modified time, so browsers can cache for long and still get updates."""
    return f"/static/{path}?v={int((HERE / 'static' / path).stat().st_mtime)}"


templates.env.filters.update(local=local, event_when=event_when, clock=clock)
templates.env.globals.update(asset=asset, site=get_settings(), is_live=is_live, event_url=event_url)


def page(request: Request, template: str, *, status: int = 200, **context):
    user = getattr(request.state, "user", None)
    context |= {"user": user, "csrf": csrf_token(request),
                "message": MESSAGES.get(request.query_params.get("m", ""))}
    response = templates.TemplateResponse(request, template, context, status_code=status)
    save_csrf_cookie(request, response)
    return response


def pages(total: int, number: int, size: int) -> dict:
    last = max(1, -(-total // size))
    number = min(max(1, number), last)
    return {"page": number, "last": last, "total": total, "offset": (number - 1) * size}


def go(path: str) -> RedirectResponse:
    return RedirectResponse(path, status_code=303)


def landing(user: User) -> str:
    return "/admin" if user.role == "admin" else "/"
