"""add episode sync pending marker and historical backfill cursor to bangumi

Revision ID: 016
Revises: 015
Create Date: 2027-01-02

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = '016'
down_revision: Union[str, None] = '015'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 全部 nullable：既有数据升级后为 NULL（无待同步/无回填任务），不需要数据回填。
    with op.batch_alter_table('bangumi', schema=None) as batch_op:
        batch_op.add_column(sa.Column('episode_sync_pending_at', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('episode_backfill_next_page', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('episode_backfill_capped_total', sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('bangumi', schema=None) as batch_op:
        batch_op.drop_column('episode_backfill_capped_total')
        batch_op.drop_column('episode_backfill_next_page')
        batch_op.drop_column('episode_sync_pending_at')
