import csv
import io

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload

from ..db import get_db
from ..models import Feedback, Participant, Registration, Result
from ..security import admin_only
from ..services.accounts import record, trusted_email
from ..services.mailer import notify_seats
from ..services.registrations import cancel, lock, register
from ..web import go, local, page
from .admin_events import find
from .auth import clean_email, clean_name

router = APIRouter(prefix="/admin", dependencies=[Depends(admin_only)])


def registration(db: Session, registration_id: int) -> Registration:
    found = db.scalar(select(Registration).options(joinedload(Registration.event), joinedload(Registration.participant))
                      .where(Registration.id == registration_id))
    if not found:
        raise HTTPException(404)
    return found


def people_page(request: Request, db: Session, event_id: int, *, q="", status=200, error=None, form=None):
    event = find(db, event_id)
    where = [Registration.event_id == event_id]
    if q := q.strip()[:80]:
        where.append(or_(*(c.icontains(q, autoescape=True) for c in (
            Participant.full_name, Participant.roll_number, Participant.email, Registration.code))))
    order = func.array_position(["confirmed", "waitlisted", "cancelled"], Registration.status)
    rows = db.execute(select(Registration, Result).join(Registration.participant)
                      .outerjoin(Result, Result.registration_id == Registration.id)
                      .options(joinedload(Registration.participant)).where(*where)
                      .order_by(order, Registration.queued_at, Registration.id).limit(500)).all()
    counts = dict(db.execute(select(Registration.status, func.count()).where(
        Registration.event_id == event_id).group_by(Registration.status)).all())
    # Ordered by rating and without names, because viewers are told their name isn't shown.
    feedback = db.execute(select(Feedback.rating, Feedback.comment).join(
        Registration, Registration.id == Feedback.registration_id).where(Registration.event_id == event_id)
        .order_by(Feedback.rating.desc(), Feedback.comment)).all()
    return page(request, "admin/event_people.html", feedback=feedback, status=status, event=event, rows=rows, counts=counts, q=q,
                error=error, form=form or {}, started=event.starts_at <= db.scalar(select(func.now())))


@router.get("/events/{event_id}/people")
def event_people(request: Request, event_id: int, q: str = "", db: Session = Depends(get_db)):
    return people_page(request, db, event_id, q=q)


@router.post("/events/{event_id}/people")
def add_person(request: Request, event_id: int, full_name: str = Form(""), roll_number: str = Form(""),
               email: str = Form(""), phone: str = Form(""), department: str = Form(""),
               db: Session = Depends(get_db)):
    event = find(db, event_id)
    form = dict(full_name=clean_name(full_name), roll_number=clean_name(roll_number).upper()[:40], email=email.strip()[:254],
                phone=clean_name(phone)[:30], department=clean_name(department)[:80])
    address = clean_email(email)
    person = db.scalar(select(Participant).where(Participant.roll_number == form["roll_number"])) \
        if form["roll_number"] else None
    error = None
    if event.status == "cancelled" or event.archived_at:
        error = "This event is cancelled or archived, so nobody can be added."
    elif email.strip() and not address:
        error = "The email address doesn't look right."
    elif not person and len(form["full_name"]) < 2:
        error = "Enter a name. For someone already on record, the roll number is enough."
    elif not person and not (form["roll_number"] or address):
        error = "Enter a roll number or an email, so this person can be recognised later."
    if error:
        return people_page(request, db, event_id, status=422, error=error, form=form)
    if not person:
        if not form["roll_number"]:
            same = db.scalars(select(Participant).where(
                func.lower(Participant.email) == address, trusted_email()).limit(2)).all()
            person = same[0] if len(same) == 1 else None
        if not person:
            person = Participant(full_name=form["full_name"], roll_number=form["roll_number"] or None, email=address,
                                 phone=form["phone"] or None, department=form["department"])
            db.add(person)
            db.flush()
    added, new = register(db, event_id, person)
    if new:
        record(db, request.state.user, "registration.added", f"{event.title}: {added.code}")
    db.commit()
    message = "already" if not new else "waitlisted" if added.status == "waitlisted" else "added"
    return go(f"/admin/events/{event_id}/people?m={message}")


@router.post("/registrations/{registration_id}")
def update_registration(request: Request, background: BackgroundTasks, registration_id: int,
                        action: str = Form(""), rank: str = Form(""), award: str = Form(""),
                        db: Session = Depends(get_db)):
    row = registration(db, registration_id)
    event = row.event
    now = db.scalar(select(func.now()))
    if action == "cancel":
        if db.scalar(select(Result.id).where(Result.registration_id == row.id)):
            raise HTTPException(409, "This person has a result. Clear the result first.")
        notify_seats(background, event, cancel(db, row))
    elif action in ("present", "absent", "unmark", "result"):
        lock(db, event.id)
        db.refresh(row)
        if row.status != "confirmed":
            raise HTTPException(409, "Only people with a confirmed seat can have attendance or results.")
        if action == "result":
            text = " ".join(award.split())[:120]
            if rank and not (rank.isascii() and rank.isdigit() and 0 < int(rank[:6]) < 10_000):
                raise HTTPException(422, "Rank must be a whole number, such as 1.")
            result = db.scalar(select(Result).where(Result.registration_id == row.id))
            if not rank and not text:
                if result:
                    db.delete(result)
            else:
                if not event.is_competition:
                    raise HTTPException(409, "Turn on 'This is a competition' for this event first.")
                if event.starts_at > now:
                    raise HTTPException(409, "Results can be added once the event has started.")
                result = result or Result(registration_id=row.id)
                result.rank, result.award = int(rank) if rank else None, text
                db.add(result)
        else:
            if event.starts_at > now and action != "unmark":
                raise HTTPException(409, "Attendance can be taken once the event has started.")
            row.attended = {"present": True, "absent": False, "unmark": None}[action]
    else:
        raise HTTPException(422, "Choose an action.")
    record(db, request.state.user, f"registration.{action}", f"{event.title}: {row.code}")
    db.commit()
    return go(f"/admin/events/{event.id}/people?m=saved#r{row.id}")


def safe_cell(value) -> str:
    """Stops spreadsheet programs from running text that starts like a formula."""
    text = "" if value is None else str(value)
    return "'" + text if text.lstrip()[:1] in ("=", "+", "-", "@") or text[:1] in ("\t", "\r", "\n") else text


@router.get("/events/{event_id}/people.csv")
def export(request: Request, event_id: int, db: Session = Depends(get_db)):
    event = find(db, event_id)
    rows = db.execute(select(Registration, Result).outerjoin(Result, Result.registration_id == Registration.id)
                      .options(joinedload(Registration.participant)).where(Registration.event_id == event_id)
                      .order_by(Registration.id)).all()
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["Code", "Name", "Roll number", "Email", "Phone", "Department", "Year", "Status",
                     "Attended", "Rank", "Award", "Registered"])
    for r, result in rows:
        p = r.participant
        writer.writerow([safe_cell(c) for c in (
            r.code, p.full_name, p.roll_number, p.email, p.phone, p.department, p.year_of_study, r.status,
            {True: "yes", False: "no", None: ""}[r.attended], result.rank if result else "",
            result.award if result else "", local(r.created_at).strftime("%Y-%m-%d %H:%M"))])
    record(db, request.state.user, "registrations.exported", f"{event.title}: {len(rows)} rows")
    db.commit()
    # The byte order mark makes Excel read names in every script correctly.
    return Response("\ufeff" + out.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{event.slug}.csv"'})
