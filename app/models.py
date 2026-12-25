from datetime import datetime
from typing import Any

from sqlalchemy import (Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, LargeBinary, String,
                        Text, UniqueConstraint, func, text)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base

ROLES = ("viewer", "admin")
KINDS = {"school": "School", "club": "Club", "student_affairs": "Student affairs"}
PUBLIC_STATUSES = ("published", "cancelled", "completed")


def _now():
    return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class User(Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint("role in ('viewer','admin')", name="ck_users_role"),
                      CheckConstraint("email = lower(email)", name="ck_users_email_lower"))
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    full_name: Mapped[str] = mapped_column(String(120))
    role: Mapped[str] = mapped_column(String(10), server_default="viewer")
    # Null until an invited admin chooses a password.
    password_hash: Mapped[str | None] = mapped_column(String(255))
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _now()
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class UserSession(Base):
    __tablename__ = "user_sessions"
    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = _now()
    last_seen_at: Mapped[datetime] = _now()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    user: Mapped[User] = relationship()


class UserToken(Base):
    """Single-use emailed links. Only a hash is stored."""
    __tablename__ = "user_tokens"
    __table_args__ = (CheckConstraint("purpose in ('verify','reset','invite')",
                                      name="ck_user_tokens_purpose"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    purpose: Mapped[str] = mapped_column(String(10))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = _now()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RateLimitHit(Base):
    __tablename__ = "rate_limit_hits"
    __table_args__ = (Index("ix_rate_limit_key_at", "key", "at"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(64))
    at: Mapped[datetime] = _now()


class ActivityLog(Base):
    __tablename__ = "activity_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = _now()
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    action: Mapped[str] = mapped_column(String(60), index=True)
    detail: Mapped[str] = mapped_column(Text, server_default="")
    user: Mapped[User | None] = relationship()


class Organiser(Base):
    __tablename__ = "organisers"
    __table_args__ = (CheckConstraint("kind in ('school','club','student_affairs')",
                                      name="ck_organisers_kind"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(80), unique=True)
    name: Mapped[str] = mapped_column(String(160), unique=True)
    kind: Mapped[str] = mapped_column(String(20))
    description: Mapped[str] = mapped_column(Text, server_default="")


class Category(Base):
    __tablename__ = "categories"
    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(60), unique=True)
    name: Mapped[str] = mapped_column(String(60), unique=True)


class Event(Base):
    __tablename__ = "events"
    __table_args__ = (
        CheckConstraint("status in ('draft','published','cancelled','completed')",
                        name="ck_events_status"),
        CheckConstraint("capacity > 0", name="ck_events_capacity"),
        CheckConstraint("ends_at > starts_at", name="ck_events_times"),
        Index("ix_events_status_starts", "status", "starts_at"))
    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(160), unique=True)
    title: Mapped[str] = mapped_column(String(160))
    description: Mapped[str] = mapped_column(Text, server_default="")
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.id"), index=True)
    organiser_id: Mapped[int | None] = mapped_column(ForeignKey("organisers.id"), index=True)
    venue: Mapped[str] = mapped_column(String(160), server_default="")
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # The old data has dates but no times; the site then shows the date alone.
    time_known: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    registration_deadline: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    capacity: Mapped[int] = mapped_column(Integer)
    is_competition: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # Events that share a series name are shown as one card.
    series: Mapped[str] = mapped_column(String(120), server_default="")
    is_featured: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    status: Mapped[str] = mapped_column(String(12), server_default="draft")
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())
    import_id: Mapped[int | None] = mapped_column(ForeignKey("data_imports.id"), index=True)
    category: Mapped[Category] = relationship()
    organiser: Mapped[Organiser | None] = relationship()
    poster: Mapped["Photo | None"] = relationship(
        primaryjoin="and_(Photo.event_id == Event.id, Photo.kind == 'poster')", viewonly=True)
    cover: Mapped["Photo | None"] = relationship(
        primaryjoin="and_(Photo.event_id == Event.id, Photo.is_cover)", viewonly=True, uselist=False)


class Participant(Base):
    """A person in the event records. Linked to an account only once ownership is proven."""
    __tablename__ = "participants"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"),
                                                unique=True)
    roll_number: Mapped[str | None] = mapped_column(String(40), unique=True)
    full_name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str | None] = mapped_column(String(254), index=True)
    phone: Mapped[str | None] = mapped_column(String(30))
    department: Mapped[str] = mapped_column(String(80), server_default="")
    year_of_study: Mapped[str] = mapped_column(String(10), server_default="")
    import_id: Mapped[int | None] = mapped_column(ForeignKey("data_imports.id"), index=True)
    created_at: Mapped[datetime] = _now()


class Registration(Base):
    __tablename__ = "registrations"
    __table_args__ = (
        UniqueConstraint("event_id", "participant_id", name="uq_registration_once"),
        CheckConstraint("status in ('confirmed','waitlisted','cancelled')",
                        name="ck_registrations_status"))
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id"))
    participant_id: Mapped[int] = mapped_column(ForeignKey("participants.id"), index=True)
    status: Mapped[str] = mapped_column(String(12), server_default="confirmed")
    # Null until attendance is taken.
    attended: Mapped[bool | None] = mapped_column(Boolean)
    # Who waits longest: reset when someone cancels and registers again.
    queued_at: Mapped[datetime] = _now()
    import_id: Mapped[int | None] = mapped_column(ForeignKey("data_imports.id"), index=True)
    created_at: Mapped[datetime] = _now()
    event: Mapped[Event] = relationship()
    participant: Mapped[Participant] = relationship()


class Result(Base):
    __tablename__ = "results"
    __table_args__ = (CheckConstraint("rank is null or rank > 0", name="ck_results_rank"),
                      CheckConstraint("rank is not null or award <> ''", name="ck_results_content"))
    id: Mapped[int] = mapped_column(primary_key=True)
    registration_id: Mapped[int] = mapped_column(
        ForeignKey("registrations.id", ondelete="CASCADE"), unique=True)
    rank: Mapped[int | None] = mapped_column(Integer)
    award: Mapped[str] = mapped_column(String(120), server_default="")
    created_at: Mapped[datetime] = _now()
    registration: Mapped[Registration] = relationship()


class Feedback(Base):
    __tablename__ = "feedback"
    __table_args__ = (CheckConstraint("rating between 1 and 5", name="ck_feedback_rating"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    registration_id: Mapped[int] = mapped_column(
        ForeignKey("registrations.id", ondelete="CASCADE"), unique=True)
    rating: Mapped[int] = mapped_column(Integer)
    comment: Mapped[str] = mapped_column(Text, server_default="")
    created_at: Mapped[datetime] = _now()


class SavedEvent(Base):
    __tablename__ = "saved_events"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), primary_key=True, index=True)
    created_at: Mapped[datetime] = _now()


class Photo(Base):
    __tablename__ = "photos"
    __table_args__ = (
        CheckConstraint("kind in ('poster','gallery')", name="ck_photos_kind"),
        CheckConstraint("alt_text <> ''", name="ck_photos_alt"),
        Index("uq_photos_one_poster", "event_id", unique=True, postgresql_where=text("kind = 'poster'")),
        Index("uq_photos_one_cover", "event_id", unique=True, postgresql_where=text("is_cover")))
    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id"), index=True)
    kind: Mapped[str] = mapped_column(String(10))
    storage_key: Mapped[str] = mapped_column(String(80), unique=True)
    url: Mapped[str] = mapped_column(String(300))
    thumb_url: Mapped[str] = mapped_column(String(300))
    width: Mapped[int] = mapped_column(Integer)
    height: Mapped[int] = mapped_column(Integer)
    alt_text: Mapped[str] = mapped_column(String(250))
    caption: Mapped[str] = mapped_column(String(300), server_default="")
    position: Mapped[int] = mapped_column(Integer, server_default="0")
    is_cover: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    created_at: Mapped[datetime] = _now()
    event: Mapped[Event] = relationship(viewonly=True)


class DataImport(Base):
    __tablename__ = "data_imports"
    __table_args__ = (CheckConstraint("status in ('preview','confirmed','undone')",
                                      name="ck_data_imports_status"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    filename: Mapped[str] = mapped_column(String(200))
    file_hash: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(10), server_default="preview")
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = _now()
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[User | None] = relationship()


class ImportRow(Base):
    __tablename__ = "import_rows"
    __table_args__ = (CheckConstraint("status in ('ok','duplicate','error')", name="ck_import_rows_status"),
                      Index("ix_import_rows_import_status", "import_id", "status"))
    id: Mapped[int] = mapped_column(primary_key=True)
    import_id: Mapped[int] = mapped_column(ForeignKey("data_imports.id", ondelete="CASCADE"))
    location: Mapped[str] = mapped_column(String(80))
    data: Mapped[dict[str, Any]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(10))
    message: Mapped[str] = mapped_column(String(300), server_default="")


class PhotoFile(Base):
    """The pictures themselves, on a site without separate photo storage."""
    __tablename__ = "photo_files"
    name: Mapped[str] = mapped_column(String(100), primary_key=True)
    data: Mapped[bytes] = mapped_column(LargeBinary)
