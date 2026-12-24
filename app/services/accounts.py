from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from ..models import ActivityLog, Participant, Registration, User, UserToken
from ..security import end_all_sessions, hash_password, utcnow


def record(db: Session, user: User | None, action: str, detail: str = "") -> None:
    db.add(ActivityLog(user_id=user.id if user else None, action=action, detail=detail[:500]))


def link_past_records(db: Session, user: User) -> None:
    """Attach imported history only when the proven email matches exactly one person.
    A typed roll number is never enough: anyone could type someone else's."""
    matches = db.scalars(select(Participant).where(
        func.lower(Participant.email) == user.email, Participant.user_id.is_(None))).all()
    already = db.scalar(select(Participant.id).where(Participant.user_id == user.id))
    if len(matches) == 1 and not already:
        matches[0].user_id = user.id
        record(db, user, "records.linked", f"participant {matches[0].id}")


def absorb(db: Session, current: Participant, older: Participant) -> str | None:
    """Merges the record made when someone registered online into their older one.
    Returns why not, if it can't."""
    if current.roll_number:
        return "This account already has records linked to it."
    theirs = {r.event_id: r for r in db.scalars(select(Registration).where(Registration.participant_id == older.id))}
    for row in db.scalars(select(Registration).where(Registration.participant_id == current.id)).all():
        if twin := theirs.get(row.event_id):
            if row.status != "cancelled" and twin.status != "cancelled":
                return "Both records are registered for the same event. Cancel one of them first."
            db.execute(delete(Registration).where(Registration.id == (row if row.status == "cancelled" else twin).id))
            if row.status == "cancelled":
                continue
        db.execute(update(Registration).where(Registration.id == row.id).values(participant_id=older.id))
    db.execute(delete(Participant).where(Participant.id == current.id))
    return None


def set_password(db: Session, user: User, password: str) -> None:
    """Called only after an emailed link was used, so the address is proven."""
    user.password_hash = hash_password(password)
    first_time = user.email_verified_at is None
    user.email_verified_at = user.email_verified_at or utcnow()
    end_all_sessions(db, user.id)
    db.execute(update(UserToken).where(UserToken.user_id == user.id, UserToken.used_at.is_(None))
               .values(used_at=func.now()))
    if first_time:
        link_past_records(db, user)
    record(db, user, "account.activated" if first_time else "account.password_reset")
