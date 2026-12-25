from datetime import timedelta

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Request
from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, joinedload

from ..config import get_settings
from ..db import get_db
from ..models import KINDS, ActivityLog, Category, Event, Organiser, Participant, Registration, User
from ..security import TOKEN_LIFETIME, admin_only, client_ip, end_all_sessions, issue_token
from ..services.accounts import absorb, record
from ..services.analytics import summary
from ..services.mailer import queue
from ..web import go, make_slug, page, pages, parse_local
from .auth import clean_email, clean_name

router = APIRouter(prefix="/admin", dependencies=[Depends(admin_only)])


@router.get("")
def dashboard(request: Request, db: Session = Depends(get_db)):
    count = lambda model, *where: db.scalar(select(func.count()).select_from(model).where(*where))
    live = Event.archived_at.is_(None)
    stats = [("Upcoming events", count(Event, live, Event.status == "published", Event.starts_at > func.now())),
             ("Drafts", count(Event, live, Event.status == "draft")),
             ("Registrations", count(Registration, Registration.status == "confirmed")),
             ("On a waitlist", count(Registration, Registration.status == "waitlisted")),
             ("Accounts", count(User, User.password_hash.is_not(None)))]
    unfinished = db.scalars(select(Event).where(live, Event.status == "published", Event.ends_at < func.now())
                            .order_by(Event.ends_at).limit(5)).all()
    activity = db.scalars(select(ActivityLog).options(joinedload(ActivityLog.user))
                          .order_by(ActivityLog.id.desc()).limit(8)).all()
    return page(request, "admin/dashboard.html", stats=stats, activity=activity, unfinished=unfinished)


@router.get("/activity")
def activity(request: Request, q: str = "", p: int = 1, db: Session = Depends(get_db)):
    where = []
    if q := q.strip()[:80]:
        where.append(or_(ActivityLog.action.icontains(q, autoescape=True), ActivityLog.detail.icontains(q, autoescape=True),
                         User.full_name.icontains(q, autoescape=True)))
    base = select(ActivityLog).outerjoin(ActivityLog.user).where(*where)
    paging = pages(db.scalar(select(func.count()).select_from(base.subquery())), p, 50)
    rows = db.scalars(base.options(joinedload(ActivityLog.user)).order_by(ActivityLog.id.desc())
                      .limit(50).offset(paging["offset"])).all()
    return page(request, "admin/activity.html", activity=rows, q=q, paging=paging, seen_as=client_ip(request),
                forwarded=request.headers.get("x-forwarded-for", ""))


@router.get("/analytics")
def analytics(request: Request, start: str = "", end: str = "", category: str = "", organiser: str = "",
              db: Session = Depends(get_db)):
    number = lambda text: int(text) if text.isascii() and text.isdigit() and len(text) < 8 else None
    first, last = parse_local(start), parse_local(end)
    data = summary(db, first, last + timedelta(days=1) if last else None, number(category), number(organiser))
    return page(request, "admin/analytics.html", data=data, start=start if first else "", end=end if last else "",
                category=number(category), organiser=number(organiser),
                categories=db.scalars(select(Category).order_by(Category.name)).all(),
                organisers=db.scalars(select(Organiser).order_by(Organiser.name)).all())


# --- Accounts -------------------------------------------------------------------
def people_page(request: Request, db: Session, *, q="", p=1, status=200, error=None, name="", email="",
                link=None):
    where = []
    if q := q.strip()[:80]:
        where.append(or_(User.full_name.icontains(q, autoescape=True), User.email.icontains(q, autoescape=True)))
    paging = pages(db.scalar(select(func.count()).select_from(User).where(*where)), p, 50)
    people = db.execute(select(User, Participant).outerjoin(Participant, Participant.user_id == User.id)
                        .where(*where).order_by(User.role, User.id.desc()).limit(50).offset(paging["offset"])).all()
    return page(request, "admin/people.html", status=status, people=people, error=error, q=q, paging=paging,
                name=name, email=email, new_link=link)


def password_link(db: Session, person: User) -> dict:
    """For a site without email: the admin passes this link on. It works once."""
    kind = "verify" if person.password_hash else "invite"
    return {"name": person.full_name, "days": TOKEN_LIFETIME[kind].days,
            "url": f"{get_settings().base_url}/set-password/{issue_token(db, person, kind)}"}


@router.get("/people")
def people(request: Request, q: str = "", p: int = 1, db: Session = Depends(get_db)):
    return people_page(request, db, q=q, p=p)


@router.post("/people/invite")
def invite_admin(request: Request, background: BackgroundTasks, full_name: str = Form(""),
                 email: str = Form(""), db: Session = Depends(get_db)):
    name, address = clean_name(full_name), clean_email(email)
    if len(name) < 2 or not address:
        return people_page(request, db, status=422, name=name, email=email[:254],
                           error="Enter a name and a valid email address.")
    user_id = db.scalar(insert(User).values(email=address, full_name=name, role="admin")
                        .on_conflict_do_nothing(index_elements=["email"]).returning(User.id))
    if not user_id:
        return people_page(request, db, status=409, name=name, email=address, q=address,
                           error="That email already has an account. Use 'Make admin' next to it instead.")
    invited = db.get(User, user_id)
    record(db, request.state.user, "admin.invited", address)
    if not get_settings().emails:
        link = password_link(db, invited)
        db.commit()
        return people_page(request, db, link=link)
    queue(background, invited, "invite", f"/set-password/{issue_token(db, invited, 'invite')}")
    db.commit()
    return go("/admin/people?m=invited")


@router.post("/people/{user_id}")
def update_person(request: Request, user_id: int, action: str = Form(""), roll_number: str = Form(""),
                  db: Session = Depends(get_db)):
    # Lock the admins in a fixed order, so two admins can't demote each other at the same moment.
    db.scalars(select(User.id).where(User.role == "admin").order_by(User.id).with_for_update()).all()
    person = db.get(User, user_id, populate_existing=True)
    if not person:
        raise HTTPException(404)
    if db.scalar(select(User.role).where(User.id == request.state.user.id)) != "admin":
        raise HTTPException(403, "This page is for admins.")
    if person.id == request.state.user.id and action in ("disable", "make_viewer"):
        raise HTTPException(409, "You can't remove your own access. Ask another admin.")
    if action == "password_link" and not get_settings().emails:
        if not person.is_active:
            raise HTTPException(409, "Enable this account first.")
        link = password_link(db, person)
        record(db, request.state.user, "account.password_link", person.email)
        db.commit()
        return people_page(request, db, q=person.email, link=link)
    detail, message = person.email, "saved"
    if action in ("disable", "enable"):
        person.is_active = action == "enable"
    elif action in ("make_admin", "make_viewer"):
        person.role = action.removeprefix("make_")
    elif action == "link":
        record_ = db.scalar(select(Participant).where(Participant.roll_number == clean_name(roll_number).upper()).with_for_update())
        if not record_ or record_.user_id:
            raise HTTPException(409, "There is no unlinked record with that roll number.")
        if current := db.scalar(select(Participant).where(Participant.user_id == person.id)):
            if problem := absorb(db, current, record_):
                raise HTTPException(409, problem)
        record_.user_id, message = person.id, "linked"
        detail += f": {record_.roll_number}"
    else:
        raise HTTPException(422, "Choose an action.")
    if action != "link" and action != "enable":
        end_all_sessions(db, person.id)
    record(db, request.state.user, f"account.{action}", detail)
    db.commit()
    return go(f"/admin/people?m={message}")


# --- Schools, clubs and categories -------------------------------------------------
def setup_page(request: Request, db: Session, *, status=200, error=None):
    used = dict(db.execute(select(Event.organiser_id, func.count()).group_by(Event.organiser_id)).all())
    used_categories = dict(db.execute(select(Event.category_id, func.count()).group_by(Event.category_id)).all())
    return page(request, "admin/setup.html", status=status, error=error, kinds=KINDS, used=used,
                used_categories=used_categories,
                organisers=db.scalars(select(Organiser).order_by(Organiser.kind, Organiser.name)).all(),
                categories=db.scalars(select(Category).order_by(Category.name)).all())


@router.get("/setup")
def setup(request: Request, db: Session = Depends(get_db)):
    return setup_page(request, db)


@router.post("/setup")
def save_setup(request: Request, what: str = Form(""), item_id: str = Form(""), action: str = Form("save"),
               name: str = Form(""), kind: str = Form("club"), description: str = Form(""),
               db: Session = Depends(get_db)):
    model = {"organiser": Organiser, "category": Category}.get(what)
    if not model or kind not in KINDS:
        raise HTTPException(422, "Choose what to change.")
    name = " ".join(name.split())
    item = db.get(model, int(item_id)) if item_id.isascii() and item_id.isdigit() and len(item_id) < 8 else None
    if item_id and not item:
        raise HTTPException(404)
    if action == "delete" and item:
        column = Event.organiser_id if model is Organiser else Event.category_id
        if db.scalar(select(Event.id).where(column == item.id).limit(1)):
            return setup_page(request, db, status=409, error=f"{item.name} has events, so it can't be deleted.")
        db.delete(item)
        record(db, request.state.user, f"{what}.deleted", item.name)
    else:
        if not 2 <= len(name) <= model.name.type.length:
            return setup_page(request, db, status=422, error="Enter a name of at least 2 characters.")
        clash = db.scalar(select(model).where(func.lower(model.name) == name.lower()))
        if clash and clash is not item:
            return setup_page(request, db, status=409, error=f"{clash.name} already exists.")
        new = item is None
        if new:
            item = model(slug=make_slug(db, model, name))
            db.add(item)
        item.name = name
        if model is Organiser:
            item.kind, item.description = kind, description.strip()[:2000]
        record(db, request.state.user, f"{what}.{'added' if new else 'edited'}", name)
    db.commit()
    return go("/admin/setup?m=" + ("removed" if action == "delete" else "saved"))
