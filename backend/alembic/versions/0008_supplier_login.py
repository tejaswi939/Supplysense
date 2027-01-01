"""sign-in for suppliers"""
import sqlalchemy as sa
from alembic import op

revision = '0008'
down_revision = '0007'
branch_labels = None
depends_on = None

CODE = 'supplier:portal'


def upgrade() -> None:
    op.add_column('users', sa.Column('supplier_id', sa.BigInteger(), nullable=True))
    op.create_foreign_key(op.f('fk_users_company_id_supplier_id'), 'users', 'suppliers', ['company_id', 'supplier_id'], ['company_id', 'id'])
    op.add_column('purchase_orders', sa.Column('promised_date', sa.Date(), nullable=True))
    op.add_column('purchase_orders', sa.Column('confirmed_at', sa.DateTime(timezone=True), nullable=True))
    op.execute(f"INSERT INTO permissions (code, description) VALUES ('{CODE}', 'See and confirm the orders of one supplier')")
    op.execute("INSERT INTO roles (company_id, name, is_system) SELECT id, 'Supplier', true FROM companies")
    op.execute(f"INSERT INTO role_permissions (role_id, permission_code) SELECT id, '{CODE}' FROM roles WHERE name = 'Supplier'")


def downgrade() -> None:
    # the accounts stay for the audit log, but nobody can sign in with them
    op.execute("UPDATE users u SET is_active = false, role_id = v.id FROM roles s, roles v WHERE s.id = u.role_id AND s.name = 'Supplier' "
               "AND v.company_id = u.company_id AND v.name = 'Viewer'")
    op.execute("DELETE FROM roles WHERE name = 'Supplier'")
    op.execute(f"DELETE FROM permissions WHERE code = '{CODE}'")
    op.drop_column('purchase_orders', 'confirmed_at')
    op.drop_column('purchase_orders', 'promised_date')
    op.drop_constraint(op.f('fk_users_company_id_supplier_id'), 'users', type_='foreignkey')
    op.drop_column('users', 'supplier_id')
