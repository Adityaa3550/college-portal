"""Seats and the waitlist. Every change first locks the event row, so two people can never
be given the same last seat."""
import secrets

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from ..models import Event, Participant, Registration

_CODE = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def new_code() -> str:
    return "UDX-" + "".join(secrets.choice(_CODE) for _ in range(9))


def lock(db: Session, event_id: int) -> Event:
    return db.scalar(select(Event).where(Event.id == event_id).with_for_update(of=Event)
                     .execution_options(populate_existing=True))


def confirmed(db: Session, event_id: int) -> int:
    return db.scalar(select(func.count()).select_from(Registration).where(
        Registration.event_id == event_id, Registration.status == "confirmed"))


def register(db: Session, event_id: int, participant: Participant) -> tuple[Registration, bool]:
    """Returns the registration and whether it is new. Full events go to the waitlist."""
    event = lock(db, event_id)
    found = db.scalar(select(Registration).where(Registration.event_id == event.id,
                                                 Registration.participant_id == participant.id))
    if found and found.status != "cancelled":
        return found, False
    waiting = db.scalar(select(Registration.id).where(
        Registration.event_id == event.id, Registration.status == "waitlisted").limit(1))
    status = "waitlisted" if waiting or confirmed(db, event.id) >= event.capacity else "confirmed"
    if found:
        found.status, found.queued_at, found.attended = status, func.now(), None
    else:
        found = Registration(code=new_code(), event_id=event.id, participant_id=participant.id, status=status)
        db.add(found)
    db.flush()
    return found, True


def fill_seats(db: Session, event: Event) -> list[Registration]:
    """Moves people off the waitlist while there are seats. Call with the event locked."""
    ended = event.ends_at <= db.scalar(select(func.now()))
    free = event.capacity - confirmed(db, event.id)
    if event.status != "published" or ended or free <= 0:
        return []
    moved = db.scalars(select(Registration).options(joinedload(Registration.participant)).where(
        Registration.event_id == event.id, Registration.status == "waitlisted")
        .order_by(Registration.queued_at, Registration.id).limit(free)).all()
    for registration in moved:
        registration.status = "confirmed"
    db.flush()
    return list(moved)


def cancel(db: Session, registration: Registration) -> list[Registration]:
    """Cancels, then gives the seat to the next person waiting. Returns who moved up."""
    event = lock(db, registration.event_id)
    db.refresh(registration)
    if registration.status == "cancelled":
        return []
    registration.status, registration.attended = "cancelled", None
    db.flush()
    return fill_seats(db, event)
