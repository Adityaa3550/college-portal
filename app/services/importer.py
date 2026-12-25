"""Excel import: read -> preview -> confirm -> undo.

Accepts a plain table (one row per student, with an event column) and section-style sheets,
where a school name and an event name stand alone above each list of students."""
import hashlib
import io
import re
import zipfile
from datetime import datetime, timedelta

import pandas as pd
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..models import (Category, DataImport, Event, Feedback, ImportRow, Organiser, Participant, Photo,
                      Registration, Result, User)
from .accounts import trusted_email
from .registrations import new_code

MAX_BYTES, MAX_UNZIPPED, MAX_ROWS = 5 * 1024 * 1024, 60 * 1024 * 1024, 10_000
COLUMNS = {
    "name": ("name", "full name", "student name", "participant name", "name of the student"),
    "roll": ("roll number", "roll no", "student id", "usn", "reg no", "registration number", "id", "roll"),
    "email": ("email", "email id", "email address", "e mail", "mail id"),
    "phone": ("phone", "phone number", "contact", "contact number", "contact no", "mobile", "mobile number"),
    "department": ("department", "dept", "programme", "program", "course", "branch"),
    "year": ("year", "year of study", "semester", "sem"),
    "event": ("event", "event name", "event title"),
    "school": ("school", "school name", "hosting school", "organiser", "organizer"),
}
_LOOKUP = {label: field for field, labels in COLUMNS.items() for label in labels}
_LIMITS = {"name": 120, "roll": 40, "email": 254, "phone": 30, "department": 80, "year": 10,
           "event": 160, "school": 160}
_EMAIL = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")


class BadWorkbook(ValueError):
    pass


def _text(value) -> str:
    if value is None or value != value:
        return ""
    text = " ".join(str(value).split())
    return text[:-2] if re.fullmatch(r"\d+\.0", text) else text


def _label(value: str) -> str:
    return " ".join(re.sub(r"[^a-z ]", " ", value.lower()).split())


def read_rows(data: bytes) -> list[tuple[str, dict[str, str]]]:
    if len(data) > MAX_BYTES:
        raise BadWorkbook("Workbooks can be up to 5 MB.")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if sum(i.file_size for i in z.infolist()) > MAX_UNZIPPED:
                raise BadWorkbook("That workbook is too large once opened.")
        sheets = pd.read_excel(io.BytesIO(data), sheet_name=None, header=None, dtype=object,
                               engine="openpyxl", nrows=MAX_ROWS + 1)
    except BadWorkbook:
        raise
    except Exception:  # openpyxl raises many kinds of error for damaged files
        raise BadWorkbook("That isn't an Excel .xlsx workbook we can read.") from None
    rows, has_header = [], False
    for sheet, frame in sheets.items():
        school = event = ""
        header: dict[int, str] = {}
        for number, values in enumerate(frame.itertuples(index=False, name=None), start=1):
            cells = {i: t for i, v in enumerate(values) if (t := _text(v))}
            if not cells:
                continue
            fields = {i: _LOOKUP[_label(t)] for i, t in cells.items() if _label(t) in _LOOKUP}
            if "name" in fields.values() and len(fields) >= 2:
                header, has_header = fields, True
                continue
            if len(cells) == 1:  # a heading that stands alone: a school, or an event
                title = next(iter(cells.values()))
                named = re.match(r"(?i)(school|hosting school|event)( name)?\s*[:\-]\s*(.+)", title)
                is_school = (named and "school" in named[1].lower()) or (not named and "school" in title.lower())
                title = named[3] if named else title
                if is_school:
                    school, event = title, ""
                else:
                    event = title
                continue
            if not header:
                continue
            row = {f: cells.get(i, "") for i, f in header.items()}
            row["event"] = row.get("event") or event
            row["school"] = row.get("school") or school
            rows.append((f"{sheet[:40]}, row {number}", row))
    if not has_header:
        raise BadWorkbook("We couldn't find a heading row. It needs a Name column and at least one "
                          "more, such as Roll number or Email.")
    if not rows:
        raise BadWorkbook("There are no student rows in that workbook.")
    if len(rows) > MAX_ROWS:
        raise BadWorkbook(f"Import up to {MAX_ROWS:,} rows at a time.")
    return rows


class _People:
    """Finds existing participants by roll number, or by email when exactly one person has it."""

    def __init__(self, db: Session):
        self.by_roll: dict[str, Participant] = {}
        self.by_email: dict[str, list[Participant]] = {}
        trusted = set(db.scalars(select(Participant.id).where(trusted_email())))
        for p in db.scalars(select(Participant)):
            self.add(p, p.id in trusted)

    def add(self, p: Participant, by_email: bool = True) -> None:
        if p.roll_number:
            self.by_roll[p.roll_number.upper()] = p
        if p.email and by_email:
            self.by_email.setdefault(p.email.lower(), []).append(p)

    def find(self, row: dict) -> Participant | None:
        if row.get("roll"):
            return self.by_roll.get(row["roll"])
        same = self.by_email.get(row.get("email") or "", [])
        return same[0] if len(same) == 1 else None


def _events(db: Session) -> dict[str, Event]:
    # When a title repeats, the most recent event wins.
    return {e.title.lower(): e for e in db.scalars(
        select(Event).where(Event.archived_at.is_(None)).order_by(Event.starts_at))}


def preview(db: Session, user: User, filename: str, data: bytes) -> DataImport:
    parsed = read_rows(data)
    people, events, seen = _People(db), _events(db), set()
    already = set(db.execute(select(Registration.event_id, Registration.participant_id)))
    batch = DataImport(filename=filename[:200] or "workbook.xlsx", created_by_id=user.id,
                       file_hash=hashlib.sha256(data).hexdigest())
    db.add(batch)
    db.flush()
    for where, row in parsed:
        row["roll"], row["email"] = row.get("roll", "").upper(), row.get("email", "").lower()
        status, message = "ok", ""
        long = [f for f, limit in _LIMITS.items() if len(row.get(f, "")) > limit]
        if not row.get("name"):
            status, message = "error", "The name is missing."
        elif not row["event"]:
            status, message = "error", "No event was found for this row."
        elif row["email"] and not _EMAIL.fullmatch(row["email"]):
            status, message = "error", "The email address doesn't look right."
        elif long:
            status, message = "error", f"Too long: {', '.join(long)}."
        else:
            person = row["roll"] or row["email"] or f"{row['name'].lower()}|{row.get('phone', '')}"
            key = (row["event"].lower(), person)
            known, event = people.find(row), events.get(row["event"].lower())
            if key in seen:
                status, message = "duplicate", "Repeated in this workbook."
            elif known and event and (event.id, known.id) in already:
                status, message = "duplicate", "Already registered for this event."
            seen.add(key)
        db.add(ImportRow(import_id=batch.id, location=where, data=row, status=status, message=message))
    db.flush()
    return batch


def new_event_titles(db: Session, batch: DataImport) -> list[str]:
    known, found = _events(db), {}
    for row in db.scalars(select(ImportRow).where(ImportRow.import_id == batch.id, ImportRow.status == "ok")
                          .order_by(ImportRow.id)):
        if row.data["event"].lower() not in known:
            found.setdefault(row.data["event"].lower(), row.data["event"])
    return list(found.values())


def confirm(db: Session, batch: DataImport, user: User, start: datetime | None, category: Category | None,
            make_slug) -> int:
    """Adds the good rows. New events become drafts, for an admin to complete and publish."""
    people, events = _People(db), _events(db)
    organisers = {o.name.lower(): o for o in db.scalars(select(Organiser))}
    already = set(db.execute(select(Registration.event_id, Registration.participant_id)))
    rows = db.scalars(select(ImportRow).where(ImportRow.import_id == batch.id, ImportRow.status == "ok")
                      .order_by(ImportRow.id)).all()
    sizes: dict[str, int] = {}
    for row in rows:
        sizes[row.data["event"].lower()] = sizes.get(row.data["event"].lower(), 0) + 1
    added = 0
    for row in rows:
        d, key = row.data, row.data["event"].lower()
        if key not in events:
            school = organisers.get(d["school"].lower())
            if d["school"] and not school:
                school = organisers[d["school"].lower()] = Organiser(
                    slug=make_slug(Organiser, d["school"]), name=d["school"], kind="school")
            events[key] = Event(slug=make_slug(Event, d["event"]), title=d["event"], category=category,
                                organiser=school, starts_at=start, ends_at=start + timedelta(days=1),
                                time_known=False, capacity=max(100, sizes[key]), status="draft",
                                created_by_id=user.id, import_id=batch.id)
            db.add(events[key])
            db.flush()
        person = people.find(d)
        if not person:
            person = Participant(roll_number=d["roll"] or None, full_name=d["name"], email=d["email"] or None,
                                 phone=d.get("phone") or None, department=d.get("department", ""),
                                 year_of_study=d.get("year", ""), import_id=batch.id)
            db.add(person)
            db.flush()
            people.add(person)
        if (events[key].id, person.id) in already:  # registered since the preview was made
            row.status, row.message = "duplicate", "Already registered for this event."
            continue
        already.add((events[key].id, person.id))
        db.add(Registration(code=new_code(), event_id=events[key].id, participant_id=person.id,
                            import_id=batch.id))
        added += 1
    batch.status, batch.confirmed_at = "confirmed", func.now()
    db.flush()
    return added


def undo(db: Session, batch: DataImport) -> dict[str, int]:
    """Removes what the import added, and keeps anything people have worked on since."""
    used = select(Result.registration_id).union(select(Feedback.registration_id))
    removed = db.execute(delete(Registration).where(
        Registration.import_id == batch.id, Registration.attended.is_(None),
        Registration.id.not_in(used))).rowcount
    people = db.execute(delete(Participant).where(
        Participant.import_id == batch.id, Participant.user_id.is_(None),
        Participant.id.not_in(select(Registration.participant_id)))).rowcount
    events = db.execute(delete(Event).where(
        Event.import_id == batch.id, Event.status == "draft",
        Event.id.not_in(select(Registration.event_id)), Event.id.not_in(select(Photo.event_id)))).rowcount
    kept = db.scalar(select(func.count()).select_from(Registration).where(Registration.import_id == batch.id))
    batch.status = "undone"
    return {"registrations": removed, "people": people, "events": events, "kept": kept}


def template_file() -> bytes:
    out = io.BytesIO()
    pd.DataFrame([["Sample Student", "24UG00001", "student@example.edu", "", "CSE", "2", "Tech Fest",
                   "School of Engineering"]],
                 columns=["Name", "Roll number", "Email", "Phone", "Department", "Year", "Event", "School"]
                 ).to_excel(out, index=False, sheet_name="Participants")
    return out.getvalue()
