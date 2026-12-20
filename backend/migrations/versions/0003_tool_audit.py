"""Store redacted tool invocation outcome metadata."""
from alembic import op
import sqlalchemy as sa

revision = "0003_tool_audit"
down_revision = "0002_mock_product_search"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tool_invocations",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("session_id", sa.String(36), sa.ForeignKey("shopping_sessions.id", ondelete="CASCADE"), nullable=True),
        sa.Column("tool_name", sa.String(80), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("error_code", sa.String(80), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_tool_invocations_session_id", "tool_invocations", ["session_id"])


def downgrade() -> None:
    op.drop_index("ix_tool_invocations_session_id", table_name="tool_invocations")
    op.drop_table("tool_invocations")
