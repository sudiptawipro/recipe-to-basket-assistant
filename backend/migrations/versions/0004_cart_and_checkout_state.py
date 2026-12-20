"""Store cart snapshot and one-time mock order approval state."""
from alembic import op
import sqlalchemy as sa

revision = "0004_cart_checkout_state"
down_revision = "0003_tool_audit"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("shopping_sessions", sa.Column("cart_snapshot", sa.JSON(), nullable=True))
    op.add_column("shopping_sessions", sa.Column("cart_version", sa.String(64), nullable=True))
    op.add_column("shopping_sessions", sa.Column("order_id", sa.String(80), nullable=True))
    op.add_column("shopping_sessions", sa.Column("order_status", sa.String(32), nullable=True))
    op.add_column("shopping_sessions", sa.Column("approval_hash", sa.String(64), nullable=True))


def downgrade() -> None:
    op.drop_column("shopping_sessions", "approval_hash")
    op.drop_column("shopping_sessions", "order_status")
    op.drop_column("shopping_sessions", "order_id")
    op.drop_column("shopping_sessions", "cart_version")
    op.drop_column("shopping_sessions", "cart_snapshot")
