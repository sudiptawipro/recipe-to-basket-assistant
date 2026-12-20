"""Persist retailer choice and mock product candidates."""
from alembic import op
import sqlalchemy as sa

revision = "0002_mock_product_search"
down_revision = "0001_sessions_pantry"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("shopping_sessions", sa.Column("selected_retailer", sa.String(32), nullable=True))
    op.create_table(
        "product_matches",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("session_id", sa.String(36), sa.ForeignKey("shopping_sessions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ingredient_name", sa.String(160), nullable=False),
        sa.Column("candidate", sa.JSON(), nullable=False),
    )
    op.create_index("ix_product_matches_session_id", "product_matches", ["session_id"])
    op.create_index("ix_product_matches_ingredient_name", "product_matches", ["ingredient_name"])


def downgrade() -> None:
    op.drop_index("ix_product_matches_ingredient_name", table_name="product_matches")
    op.drop_index("ix_product_matches_session_id", table_name="product_matches")
    op.drop_table("product_matches")
    op.drop_column("shopping_sessions", "selected_retailer")
