from sqlalchemy.orm import Session

from recipe_to_basket.agent.tools import ToolAuditEvent
from recipe_to_basket.persistence.models import ToolInvocationRow


def make_tool_audit_sink(db: Session, session_id: str | None = None):
    """Return a sink that writes only the safe outcome fields from a harness event."""

    def store(event: ToolAuditEvent) -> None:
        db.add(
            ToolInvocationRow(
                session_id=session_id,
                tool_name=event.tool_name,
                status=event.status,
                duration_ms=event.duration_ms,
                error_code=event.error_code,
            )
        )
        db.commit()

    return store
