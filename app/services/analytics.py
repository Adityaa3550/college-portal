import statistics
from datetime import datetime

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Category, Event, Feedback, Organiser, Participant, Registration, Result


def _spread(name: str, unit: str, values: list) -> dict:
    values = [float(v) for v in values if v is not None]
    if not values:
        return {"name": name, "unit": unit, "n": 0}
    return {"name": name, "unit": unit, "n": len(values), "mean": round(statistics.mean(values), 1),
            "median": round(statistics.median(values), 1),
            # The population formula: these are all the events selected, not a sample of them.
            "deviation": round(statistics.pstdev(values), 1), "low": round(min(values), 1), "high": round(max(values), 1)}


def summary(db: Session, start: datetime | None = None, end: datetime | None = None,
            category_id: int | None = None, organiser_id: int | None = None) -> dict:
    """Published, cancelled and finished events only; drafts and archived events are left out."""
    where = [Event.status != "draft", Event.archived_at.is_(None)]
    if start:
        where.append(Event.starts_at >= start)
    if end:
        where.append(Event.starts_at < end)
    if category_id:
        where.append(Event.category_id == category_id)
    if organiser_id:
        where.append(Event.organiser_id == organiser_id)
    taken = Registration.status == "confirmed"
    school = func.coalesce(Organiser.name, "No organiser set")

    def per(label, value, *, order=None):
        query = (select(label, value).select_from(Event).join(Category)
                 .outerjoin(Organiser, Organiser.id == Event.organiser_id)
                 .outerjoin(Registration, (Registration.event_id == Event.id) & taken)
                 .outerjoin(Result, Result.registration_id == Registration.id)
                 .outerjoin(Participant, Participant.id == Registration.participant_id)
                 .where(*where).group_by(label))
        return [list(r) for r in db.execute(query.order_by(order if order is not None else value.desc(), label))]

    # A registration has at most one result, so only events and people can repeat in these joins.
    regs, people = func.count(Registration.id), func.count(Registration.participant_id.distinct())
    events, awards = func.count(Event.id.distinct()), func.count(Result.id)
    month = func.to_char(func.date_trunc("month", func.timezone(get_settings().timezone, Event.starts_at)), "YYYY-MM")
    department = func.coalesce(func.nullif(Participant.department, ""), "Not recorded")
    totals = db.execute(select(events, regs, people, awards,
                               func.count(case((Registration.attended.is_(True), 1))),
                               func.count(case((Registration.attended.is_not(None), 1))))
                        .select_from(Event).outerjoin(Registration, (Registration.event_id == Event.id) & taken)
                        .outerjoin(Result, Result.registration_id == Registration.id).where(*where)).one()
    seats = db.execute(select(Event.title, regs, Event.capacity)
                       .outerjoin(Registration, (Registration.event_id == Event.id) & taken)
                       .where(*where).group_by(Event.id).order_by((regs * 1.0 / Event.capacity).desc(), Event.id.desc()).limit(10)).all()

    rows = db.execute(select(school, events, people, awards).select_from(Event)
                      .outerjoin(Organiser, Organiser.id == Event.organiser_id)
                      .outerjoin(Registration, (Registration.event_id == Event.id) & taken)
                      .outerjoin(Result, Result.registration_id == Registration.id)
                      .where(*where).group_by(school)).all()
    # One row per event that wasn't cancelled, for the averages and spread.
    came, marked = (func.count(case((c, 1))) for c in (Registration.attended.is_(True), Registration.attended.is_not(None)))
    events_seen = db.execute(select(regs, Event.capacity, came, marked, func.avg(Feedback.rating))
                             .select_from(Event).outerjoin(Registration, (Registration.event_id == Event.id) & taken)
                             .outerjoin(Feedback, Feedback.registration_id == Registration.id)
                             .where(*where, Event.status != "cancelled").group_by(Event.id)).all()
    ratings = dict(db.execute(select(Feedback.rating, func.count()).join(Registration, Registration.id == Feedback.registration_id)
                              .join(Event, Event.id == Registration.event_id).where(*where).group_by(Feedback.rating)).all())
    rated = sum(ratings.values())
    top = [max((r[i] for r in rows), default=0) or 1 for i in (1, 2, 3)]
    # The project report's formula: 40% events, 40% different people, 20% awards.
    engagement = sorted(({"name": r[0], "events": r[1], "people": r[2], "awards": r[3],
                          "score": round(40 * r[1] / top[0] + 40 * r[2] / top[1] + 20 * r[3] / top[2], 1)}
                         for r in rows), key=lambda r: (-r["score"], r["name"]))
    return {
        "totals": {"events": totals[0], "registrations": totals[1], "people": totals[2], "awards": totals[3],
                   "attendance": round(100 * totals[4] / totals[5]) if totals[5] else None,
                   "rating": round(sum(k * n for k, n in ratings.items()) / rated, 1) if rated else None},
        "charts": {
            "schools": per(school, events), "categories": per(Category.name, regs),
            "departments": [r for r in per(department, regs) if r[1]][:12],
            "months": per(month, regs, order=month),
            "ratings": [[f"{n} out of 5", ratings.get(n, 0)] for n in (5, 4, 3, 2, 1)] if rated else [],
            "seats": [[t, round(100 * n / c)] for t, n, c in seats],
        },
        "engagement": engagement,
        "spread": [_spread("Registrations", "", [r[0] for r in events_seen]),
                   _spread("Seats filled", "%", [100 * r[0] / r[1] for r in events_seen]),
                   _spread("Attendance", "%", [100 * r[2] / r[3] for r in events_seen if r[3]]),
                   _spread("Feedback rating", "", [r[4] for r in events_seen])],
    }
