"""Persist the retailer address selected for a shopping session."""

import sqlalchemy as sa
from alembic import op

revision = "0005_swiggy_address"
down_revision = "0004_cart_checkout_state"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("shopping_sessions", sa.Column("retailer_address_id", sa.String(160)))


def downgrade() -> None:
    op.drop_column("shopping_sessions", "retailer_address_id")
