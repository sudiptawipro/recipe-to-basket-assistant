"""Agent runs, their masked events and approval events, for the live internals view."""

import sqlalchemy as sa
from alembic import op

revision = "0007_agent_runs_and_events"
down_revision = "0006_payment_ref"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "agent_runs",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column(
            "session_id",
            sa.String(36),
            sa.ForeignKey("shopping_sessions.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("label", sa.String(80), nullable=False),
        sa.Column("mode", sa.String(16), nullable=False),
        sa.Column("model", sa.String(80), nullable=True),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("tool_calls", sa.Integer(), nullable=False),
        sa.Column("model_calls", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_agent_runs_session_id", "agent_runs", ["session_id"])
    op.create_table(
        "agent_events",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column(
            "run_id",
            sa.String(32),
            sa.ForeignKey("agent_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("session_id", sa.String(36), nullable=True),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("ts_ms", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("lane", sa.String(16), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("status", sa.String(24), nullable=True),
        sa.Column("state", sa.String(48), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("detail", sa.JSON(), nullable=False),
    )
    op.create_index("ix_agent_events_run_id", "agent_events", ["run_id"])
    op.create_index("ix_agent_events_session_id", "agent_events", ["session_id"])
    op.create_table(
        "approval_events",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "session_id",
            sa.String(36),
            sa.ForeignKey("shopping_sessions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("run_id", sa.String(32), nullable=True),
        sa.Column("action", sa.String(40), nullable=False),
        sa.Column("version", sa.String(64), nullable=True),
        sa.Column("decision", sa.String(16), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_approval_events_session_id", "approval_events", ["session_id"])
    op.add_column("tool_invocations", sa.Column("run_id", sa.String(32), nullable=True))
    op.create_index("ix_tool_invocations_run_id", "tool_invocations", ["run_id"])


def downgrade() -> None:
    op.drop_index("ix_tool_invocations_run_id", "tool_invocations")
    op.drop_column("tool_invocations", "run_id")
    op.drop_index("ix_approval_events_session_id", "approval_events")
    op.drop_table("approval_events")
    op.drop_index("ix_agent_events_session_id", "agent_events")
    op.drop_index("ix_agent_events_run_id", "agent_events")
    op.drop_table("agent_events")
    op.drop_index("ix_agent_runs_session_id", "agent_runs")
    op.drop_table("agent_runs")
