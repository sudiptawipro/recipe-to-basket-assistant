"""Persist recipe sessions and pantry inventory."""
from alembic import op
import sqlalchemy as sa

revision = "0001_sessions_pantry"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "shopping_sessions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(80), nullable=False, server_default="local-user"),
        sa.Column("state", sa.String(48), nullable=False),
        sa.Column("recipe", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_shopping_sessions_user_id", "shopping_sessions", ["user_id"])
    op.create_index("ix_shopping_sessions_state", "shopping_sessions", ["state"])
    op.create_table(
        "pantry_items",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.String(80), nullable=False, server_default="local-user"),
        sa.Column("canonical_name", sa.String(160), nullable=False),
        sa.Column("quantity", sa.Numeric(12, 3), nullable=False),
        sa.Column("unit", sa.String(32), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_pantry_items_user_id", "pantry_items", ["user_id"])
    op.create_index("ix_pantry_items_canonical_name", "pantry_items", ["canonical_name"])


def downgrade() -> None:
    op.drop_index("ix_pantry_items_canonical_name", table_name="pantry_items")
    op.drop_index("ix_pantry_items_user_id", table_name="pantry_items")
    op.drop_table("pantry_items")
    op.drop_index("ix_shopping_sessions_state", table_name="shopping_sessions")
    op.drop_index("ix_shopping_sessions_user_id", table_name="shopping_sessions")
    op.drop_table("shopping_sessions")
