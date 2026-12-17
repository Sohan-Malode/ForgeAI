from contextlib import contextmanager
from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

class Base(DeclarativeBase):
    pass

_engine = None
_Session = None

def init_db(db_url: str):
    global _engine, _Session
    _engine = create_engine(db_url, connect_args={"check_same_thread": False})
    _Session = sessionmaker(bind=_engine, expire_on_commit=False)
    from . import models  # noqa: F401  (register tables)
    Base.metadata.create_all(_engine)

def get_session():
    """FastAPI dependency for ordinary request/response endpoints."""
    with _Session() as s:
        yield s

@contextmanager
def session_scope():
    """Own session + commit, for code that outlives the request (streaming)."""
    s = _Session()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()
