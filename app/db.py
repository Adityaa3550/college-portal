from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import get_settings

# pre_ping: Neon closes idle connections, so check before reuse.
# Neon's pooled address shares connections, which prepared statements don't survive.
_url = get_settings().database_url
engine = create_engine(_url, pool_pre_ping=True, pool_size=5, max_overflow=5, pool_recycle=300,
                       connect_args={"prepare_threshold": None} if "-pooler." in _url else {})
SessionLocal = sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_db() -> Iterator[Session]:
    with SessionLocal() as db:
        yield db
