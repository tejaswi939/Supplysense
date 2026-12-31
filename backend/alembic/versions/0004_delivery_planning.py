"""delivery planning"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('companies', sa.Column('routing', postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.add_column('delivery_routes', sa.Column('number', sa.String(length=50), nullable=False))
    op.add_column('delivery_routes', sa.Column('start_at', sa.DateTime(timezone=True), nullable=False))
    op.add_column('delivery_routes', sa.Column('return_at', sa.DateTime(timezone=True), nullable=False))
    op.add_column('delivery_routes', sa.Column('speed_kmh', sa.Numeric(precision=7, scale=4), nullable=False))
    op.add_column('delivery_routes', sa.Column('service_min', sa.BigInteger(), nullable=False))
    op.add_column('delivery_routes', sa.Column('fuel_price', sa.Numeric(precision=14, scale=2), nullable=False))
    op.create_unique_constraint(op.f('uq_delivery_routes_company_id_number'), 'delivery_routes', ['company_id', 'number'])
    op.create_check_constraint(op.f('ck_delivery_routes_plan'), 'delivery_routes', 'speed_kmh > 0 AND service_min >= 0 AND fuel_price >= 0')
    op.add_column('delivery_orders', sa.Column('settled', sa.Boolean(), server_default=sa.text('false'), nullable=False))
    op.create_table(
        'delivery_items',
        sa.Column('delivery_id', sa.BigInteger(), nullable=False),
        sa.Column('product_id', sa.BigInteger(), nullable=False),
        sa.Column('quantity', sa.Numeric(precision=14, scale=3), nullable=False),
        sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('company_id', sa.BigInteger(), nullable=False),
        sa.CheckConstraint('quantity > 0', name=op.f('ck_delivery_items_quantity')),
        sa.ForeignKeyConstraint(['company_id'], ['companies.id'], name=op.f('fk_delivery_items_company_id')),
        sa.ForeignKeyConstraint(['company_id', 'delivery_id'], ['delivery_orders.company_id', 'delivery_orders.id'], name=op.f('fk_delivery_items_company_id_delivery_id')),
        sa.ForeignKeyConstraint(['company_id', 'product_id'], ['products.company_id', 'products.id'], name=op.f('fk_delivery_items_company_id_product_id')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_delivery_items')),
        sa.UniqueConstraint('company_id', 'id', name=op.f('uq_delivery_items_company_id_id')),
        sa.UniqueConstraint('delivery_id', 'product_id', name=op.f('uq_delivery_items_delivery_id_product_id')))
    op.create_index(op.f('ix_delivery_items_company_id'), 'delivery_items', ['company_id'])


def downgrade() -> None:
    op.drop_table('delivery_items')
    op.drop_column('delivery_orders', 'settled')
    op.drop_constraint(op.f('ck_delivery_routes_plan'), 'delivery_routes', type_='check')
    op.drop_constraint(op.f('uq_delivery_routes_company_id_number'), 'delivery_routes', type_='unique')
    for column in ('fuel_price', 'service_min', 'speed_kmh', 'return_at', 'start_at', 'number'):
        op.drop_column('delivery_routes', column)
    op.drop_column('companies', 'routing')
