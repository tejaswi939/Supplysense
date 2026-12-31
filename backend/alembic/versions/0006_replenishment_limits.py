"""replenishment limits"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None

NAME = 'ck_replenishment_recommendations_status_allowed'
TABLE = 'replenishment_recommendations'


def upgrade() -> None:
    op.add_column('companies', sa.Column('replenishment', postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.drop_constraint(op.f(NAME), TABLE, type_='check')
    op.create_check_constraint(op.f(NAME), TABLE, "status IN ('open', 'postponed', 'accepted', 'rejected', 'expired')")


def downgrade() -> None:
    op.execute(f"UPDATE {TABLE} SET status = 'expired' WHERE status = 'postponed'")
    op.drop_constraint(op.f(NAME), TABLE, type_='check')
    op.create_check_constraint(op.f(NAME), TABLE, "status IN ('open', 'accepted', 'rejected', 'expired')")
    op.drop_column('companies', 'replenishment')
