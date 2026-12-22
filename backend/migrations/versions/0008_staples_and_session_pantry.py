"""Pantry as staples plus a per-recipe check: keep only names, store today's answers on the
session so only what you confirmed for this recipe is subtracted."""

import sqlalchemy as sa
from alembic import op

revision = "0008_staples_and_session_pantry"
down_revision = "0007_agent_runs_and_events"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("shopping_sessions", sa.Column("pantry", sa.JSON(), nullable=True))
    with op.batch_alter_table("pantry_items") as batch:
        batch.alter_column("quantity", existing_type=sa.Numeric(12, 3), nullable=True)


def downgrade() -> None:
    op.execute("UPDATE pantry_items SET quantity = 0 WHERE quantity IS NULL")
    with op.batch_alter_table("pantry_items") as batch:
        batch.alter_column("quantity", existing_type=sa.Numeric(12, 3), nullable=False)
    op.drop_column("shopping_sessions", "pantry")
