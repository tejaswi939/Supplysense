"""festivals and promotions"""
import sqlalchemy as sa
from alembic import op

revision = '0007'
down_revision = '0006'
branch_labels = None
depends_on = None

T = 'demand_events'


def upgrade() -> None:
    op.create_table(
        T,
        sa.Column('kind', sa.String(length=10), nullable=False), sa.Column('name', sa.String(length=200), nullable=False),
        sa.Column('starts', sa.Date(), nullable=False), sa.Column('ends', sa.Date(), nullable=False),
        sa.Column('category_id', sa.BigInteger(), nullable=True), sa.Column('product_id', sa.BigInteger(), nullable=True),
        sa.Column('expected_change', sa.Numeric(precision=7, scale=4), nullable=True),
        sa.Column('company_id', sa.BigInteger(), nullable=False),
        sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("kind IN ('festival', 'promotion')", name=op.f('ck_demand_events_kind_allowed')),
        sa.CheckConstraint('ends >= starts AND ends - starts <= 92', name=op.f('ck_demand_events_dates')),
        sa.CheckConstraint('category_id IS NULL OR product_id IS NULL', name=op.f('ck_demand_events_one_scope')),
        sa.CheckConstraint('expected_change >= -1 AND expected_change <= 10', name=op.f('ck_demand_events_change_range')),
        sa.ForeignKeyConstraint(['company_id'], ['companies.id'], name=op.f('fk_demand_events_company_id')),
        sa.ForeignKeyConstraint(['company_id', 'category_id'], ['categories.company_id', 'categories.id'], name=op.f('fk_demand_events_company_id_category_id')),
        sa.ForeignKeyConstraint(['company_id', 'product_id'], ['products.company_id', 'products.id'], name=op.f('fk_demand_events_company_id_product_id')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_demand_events')),
        sa.UniqueConstraint('company_id', 'id', name=op.f('uq_demand_events_company_id_id')))
    op.create_index(op.f('ix_demand_events_company_id'), T, ['company_id'])
    op.create_index('ix_demand_events_dates', T, ['company_id', 'starts'])


def downgrade() -> None:
    op.drop_table(T)
