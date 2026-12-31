"""alert checks and order cost"""
import sqlalchemy as sa
from alembic import op

revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('companies', sa.Column('order_cost', sa.Numeric(precision=14, scale=2), nullable=True))
    op.add_column('companies', sa.Column('alerts_checked_at', sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(op.f('ck_companies_order_cost_positive'), 'companies', 'order_cost > 0')


def downgrade() -> None:
    op.drop_constraint(op.f('ck_companies_order_cost_positive'), 'companies', type_='check')
    op.drop_column('companies', 'alerts_checked_at')
    op.drop_column('companies', 'order_cost')
