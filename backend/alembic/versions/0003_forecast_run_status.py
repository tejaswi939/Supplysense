"""forecast run status"""
import sqlalchemy as sa
from alembic import op


revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('forecast_runs', sa.Column('status', sa.String(length=10), server_default='done', nullable=False))
    op.add_column('forecast_runs', sa.Column('message', sa.String(length=300), nullable=True))
    op.add_column('forecast_runs', sa.Column('created_by', sa.BigInteger(), nullable=True))
    op.add_column('forecast_runs', sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(op.f('ck_forecast_runs_status_allowed'), 'forecast_runs', "status IN ('running', 'done', 'failed')")
    op.create_foreign_key(op.f('fk_forecast_runs_company_id_created_by'), 'forecast_runs', 'users', ['company_id', 'created_by'],
                          ['company_id', 'id'])
    op.create_index('ix_forecast_runs_latest', 'forecast_runs', ['company_id', 'grain', 'id'])
    op.create_index('uq_forecast_runs_one_running', 'forecast_runs', ['company_id', 'grain'], unique=True,
                    postgresql_where=sa.text("status = 'running'"))


def downgrade() -> None:
    op.drop_index('uq_forecast_runs_one_running', table_name='forecast_runs')
    op.drop_index('ix_forecast_runs_latest', table_name='forecast_runs')
    op.drop_constraint(op.f('fk_forecast_runs_company_id_created_by'), 'forecast_runs', type_='foreignkey')
    op.drop_constraint(op.f('ck_forecast_runs_status_allowed'), 'forecast_runs', type_='check')
    for column in ('finished_at', 'created_by', 'message', 'status'):
        op.drop_column('forecast_runs', column)
