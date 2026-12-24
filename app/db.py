from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import get_settings

# pre_ping: Neon closes idle connections, so check before reuse.
engine = create_engine(get_settings().database_url, pool_pre_ping=True, pool_size=5,
                       max_overflow=5, pool_recycle=300)
SessionLocal = sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_db() -> Iterator[Session]:
    with SessionLocal() as db:
        yield db
