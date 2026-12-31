from alembic import context
from sqlalchemy import create_engine, pool

from app.core.config import settings
from app.models import Base

url = context.config.attributes.get("url") or settings.database_url.get_secret_value()
engine = create_engine(url, poolclass=pool.NullPool)
with engine.connect() as connection:
    context.configure(connection=connection, target_metadata=Base.metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()
