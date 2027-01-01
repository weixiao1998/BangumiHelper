"""add bangumi start_date/source_updated_at/is_gray for gray and unaired status

Revision ID: 015
Revises: 014
Create Date: 2027-01-01

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = '015'
down_revision: Union[str, None] = '014'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 全部允许为空：既有数据升级后为 NULL，API 输出 is_gray=null，前端不会把它们误判成灰卡；
    # 之后刷新蜜柑 API 时会写入真实值。不修改既有 bangumi.status 语义。
    op.add_column('bangumi', sa.Column('start_date', sa.DateTime(), nullable=True))
    op.add_column('bangumi', sa.Column('source_updated_at', sa.DateTime(), nullable=True))
    op.add_column('bangumi', sa.Column('is_gray', sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column('bangumi', 'is_gray')
    op.drop_column('bangumi', 'source_updated_at')
    op.drop_column('bangumi', 'start_date')
