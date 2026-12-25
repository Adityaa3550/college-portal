"""What a signed-in person can do. Everything here is limited to their own records."""
from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Request
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, joinedload

from ..db import get_db
from ..models import Event, Feedback, Participant, Registration, Result, SavedEvent, User
from ..security import signed_in, utcnow
from ..services import registrations
from ..services.accounts import link_past_records, record
from ..services.listing import CARD, VISIBLE, is_open, is_over, photo_counts
from ..services.mailer import notify_seats
from ..web import go, page
from .site import find_event

router = APIRouter()


def own_participant(db: Session, user: User) -> Participant:
    db.scalar(select(User.id).where(User.id == user.id).with_for_update())  # two clicks must not make two records
    link_past_records(db, user)
    db.flush()
    found = db.scalar(select(Participant).where(Participant.user_id == user.id))
    if not found:
        found = Participant(user_id=user.id, full_name=user.full_name, email=user.email)
        db.add(found)
        db.flush()
    return found


@router.post("/events/{slug}")
def act_on_event(request: Request, slug: str, background: BackgroundTasks, action: str = Form(""),
                 back: str = Form(""), user: User = Depends(signed_in), db: Session = Depends(get_db)):
    event = find_event(db, slug)
    if action == "register":
        person = own_participant(db, user)
        registrations.lock(db, event.id)
        if not is_open(event):
            raise HTTPException(409, "Registration for this event is closed.")
        row, new = registrations.register(db, event.id, person)
        message = "you-waitlisted" if row.status == "waitlisted" else "you-registered"
        if new:
            record(db, user, f"registration.{row.status}", event.title)
    elif action == "cancel":
        registrations.lock(db, event.id)
        row = db.scalar(select(Registration).join(Participant).where(
            Registration.event_id == event.id, Participant.user_id == user.id))
        if not row:
            raise HTTPException(404)
        if event.starts_at <= utcnow() or event.status == "completed":
            raise HTTPException(409, "This event has started, so you can't cancel any more.")
        if row.status != "cancelled":
            notify_seats(background, event, registrations.cancel(db, row))
            record(db, user, "registration.cancelled", event.title)
        message = "you-cancelled"
    elif action == "save":
        db.execute(insert(SavedEvent).values(user_id=user.id, event_id=event.id).on_conflict_do_nothing())
        message = "you-saved"
    elif action == "unsave":
        db.execute(delete(SavedEvent).where(SavedEvent.user_id == user.id, SavedEvent.event_id == event.id))
        message = "you-unsaved"
    else:
        raise HTTPException(422, "Choose an action.")
    db.commit()
    return go(f"/my-events?m={message}" if back == "my-events" else f"/events/{event.slug}?m={message}")


def own_rows(user: User):
    return (select(Registration, Result, Feedback).join(Registration.participant).join(Registration.event)
            .outerjoin(Result, Result.registration_id == Registration.id)
            .outerjoin(Feedback, Feedback.registration_id == Registration.id)
            .options(joinedload(Registration.event).options(*CARD), joinedload(Registration.participant))
            .where(Participant.user_id == user.id))


def earned_certificate(row: Registration, result: Result | None) -> bool:
    return (row.status == "confirmed" and row.event.status in ("published", "completed") and is_over(row.event)
            and (row.attended is True or result is not None))


def can_review(row: Registration) -> bool:
    return row.status == "confirmed" and row.event.status != "cancelled" and is_over(row.event) and row.attended is not False


@router.get("/my-events")
def my_events(request: Request, user: User = Depends(signed_in), db: Session = Depends(get_db)):
    link_past_records(db, user)  # records may have been imported after they signed up
    db.commit()
    coming, history = [], []
    for row, result, feedback in db.execute(own_rows(user).order_by(Event.starts_at.desc(), Registration.id)):
        if row.status != "cancelled" and not is_over(row.event):
            coming.insert(0, row)
        else:
            history.append((row, result, feedback, earned_certificate(row, result), can_review(row)))
    saved = db.scalars(select(Event).join(SavedEvent, SavedEvent.event_id == Event.id).options(*CARD)
                       .where(SavedEvent.user_id == user.id, *VISIBLE).order_by(Event.starts_at)).all()
    return page(request, "my_events.html", coming=coming, history=history, saved=saved, now=utcnow(),
                photos=photo_counts(db, [row[0].event_id for row in history]))


def own_row(db: Session, user: User, registration_id: int):
    found = db.execute(own_rows(user).where(Registration.id == registration_id)).first()
    if not found:
        raise HTTPException(404)  # the same answer for someone else's record as for none
    return found


@router.post("/my-events/{registration_id}/feedback")
def give_feedback(registration_id: int, rating: str = Form(""), comment: str = Form(""),
                  user: User = Depends(signed_in), db: Session = Depends(get_db)):
    row = own_row(db, user, registration_id)[0]
    if not can_review(row):
        raise HTTPException(409, "You can give feedback after an event you attended.")
    if rating not in ("1", "2", "3", "4", "5"):
        raise HTTPException(422, "Choose a rating from 1 to 5.")
    values = {"rating": int(rating), "comment": comment.strip()[:1000]}
    db.execute(insert(Feedback).values(registration_id=row.id, **values)
               .on_conflict_do_update(index_elements=["registration_id"], set_=values | {"created_at": func.now()}))
    db.commit()
    return go("/my-events?m=you-reviewed")


@router.get("/my-events/{registration_id}/certificate")
def certificate(request: Request, registration_id: int, user: User = Depends(signed_in), db: Session = Depends(get_db)):
    row, result, _ = own_row(db, user, registration_id)
    if not earned_certificate(row, result):
        raise HTTPException(404)
    return page(request, "certificate.html", r=row, result=result)
