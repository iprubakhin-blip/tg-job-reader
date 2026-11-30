"""Add history checkpoint for truncated sync continuation."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("channels", sa.Column("history_checkpoint_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column("channels", "history_checkpoint_at")
