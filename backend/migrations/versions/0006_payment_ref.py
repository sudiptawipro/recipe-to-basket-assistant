"""Store the retailer's payment references for a pending UPI payment."""

import sqlalchemy as sa
from alembic import op

revision = "0006_payment_ref"
down_revision = "0005_swiggy_address"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("shopping_sessions", sa.Column("payment_ref", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("shopping_sessions", "payment_ref")
