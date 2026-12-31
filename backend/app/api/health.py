from functools import lru_cache
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text

from .deps import Db

router = APIRouter(prefix="/health", tags=["health"])


@lru_cache
def expected_revision() -> str:
    cfg = Config()
    cfg.set_main_option("script_location", str(Path(__file__).resolve().parents[2] / "alembic"))
    return ScriptDirectory.from_config(cfg).get_current_head()


@router.get("/live")
def live():
    """The process is running."""
    return {"status": "ok"}


@router.get("/ready")
def ready(db: Db):
    """The database answers and has the schema this code expects."""
    revision = db.scalar(text("SELECT version_num FROM alembic_version"))
    ok = revision == expected_revision()
    body = {"status": "ok" if ok else "migration_needed", "database": "ok", "schema_revision": revision}
    return body if ok else JSONResponse(body, 503)
