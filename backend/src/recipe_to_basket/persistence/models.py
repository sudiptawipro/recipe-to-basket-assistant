from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column

from recipe_to_basket.persistence.database import Base


class ShoppingSessionRow(Base):
    __tablename__ = "shopping_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(80), index=True, default="local-user")
    state: Mapped[str] = mapped_column(String(48), index=True)
    selected_retailer: Mapped[str | None] = mapped_column(String(32), nullable=True)
    retailer_address_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    cart_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    cart_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    order_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    order_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    approval_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Retailer payment references for a pending UPI payment (no card or account data).
    payment_ref: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    recipe: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )


class PantryItemRow(Base):
    __tablename__ = "pantry_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(String(80), index=True, default="local-user")
    canonical_name: Mapped[str] = mapped_column(String(160), index=True)
    quantity: Mapped[Decimal] = mapped_column(Numeric(12, 3))
    unit: Mapped[str | None] = mapped_column(String(32), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class ProductMatchRow(Base):
    __tablename__ = "product_matches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(
        ForeignKey("shopping_sessions.id", ondelete="CASCADE"), index=True
    )
    ingredient_name: Mapped[str] = mapped_column(String(160), index=True)
    candidate: Mapped[dict] = mapped_column(JSON)


class ToolInvocationRow(Base):
    __tablename__ = "tool_invocations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str | None] = mapped_column(
        ForeignKey("shopping_sessions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    tool_name: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(24))
    duration_ms: Mapped[int] = mapped_column(Integer)
    error_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
