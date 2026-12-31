from collections.abc import Iterator

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from .config import settings

engine = create_engine(settings.database_url.get_secret_value(), pool_pre_ping=True, pool_size=5, max_overflow=5,
                       pool_timeout=10, connect_args={"timeout": 5})
SessionLocal = sessionmaker(engine, expire_on_commit=False)

QUERY_SECONDS = 60


@event.listens_for(engine, "connect")
def _query_limit(dbapi_connection, _) -> None:
    """pg8000 uses its connect timeout for every later read as well. Keep it short for connecting only: the server ends
    slow queries itself, and the socket limit is a little longer, for a server that has gone silent."""
    cursor = dbapi_connection.cursor()
    cursor.execute(f"SET statement_timeout = '{QUERY_SECONDS}s'")
    cursor.execute("SET jit = off")             # compiling costs more than it saves on queries of this size
    dbapi_connection.commit()
    dbapi_connection._usock.settimeout(QUERY_SECONDS + 5)


def sqlstate(original: BaseException | None) -> str | None:
    """PostgreSQL's five-character error code, when the server sent one."""
    args = getattr(original, "args", ())
    return args[0].get("C") if args and isinstance(args[0], dict) else None


@event.listens_for(Engine, "handle_error")
def _classify(context) -> None:
    """pg8000 reports CHECK and trigger violations (class 23) as ProgrammingError; make them IntegrityError."""
    e = context.original_exception
    if (sqlstate(e) or "").startswith("23") and not isinstance(context.sqlalchemy_exception, IntegrityError):
        raise IntegrityError(context.statement, context.parameters, e) from e


def session_factory():
    """For work that goes on after the response, which needs sessions of its own."""
    return SessionLocal


def get_db() -> Iterator[Session]:
    """One transaction per request: commits when the endpoint succeeds, rolls back on any error."""
    with SessionLocal() as db:
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
