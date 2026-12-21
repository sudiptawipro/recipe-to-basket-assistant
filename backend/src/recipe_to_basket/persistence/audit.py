import logging
from collections.abc import Callable

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from recipe_to_basket.agent import events
from recipe_to_basket.agent.tools import ToolAuditEvent
from recipe_to_basket.persistence.models import ToolInvocationRow

logger = logging.getLogger(__name__)


def make_tool_audit_sink(
    db: Session, session_id: str | None = None
) -> Callable[[ToolAuditEvent], None]:
    """Return a sink that records only the safe outcome fields of a harness event.

    On PostgreSQL each row is written and committed through its own database session, so
    the audit never commits the request's half-finished work, and a failed tool call is
    still recorded when the request later rolls back.

    SQLite allows one writer at a time: a second connection would wait for the request's
    own write lock until it timed out. There the row joins the request's session instead and
    is saved when the request commits, so calls in a request that rolls back are not kept.
    """
    bind = db.get_bind()
    separate = bind.dialect.name != "sqlite"

    def store(event: ToolAuditEvent) -> None:
        row = ToolInvocationRow(
            session_id=session_id,
            tool_name=event.tool_name,
            status=event.status,
            duration_ms=event.duration_ms,
            error_code=event.error_code,
            run_id=run.run_id if (run := events.current()) else None,
        )
        if not separate:
            db.add(row)
            return
        try:
            with Session(bind=bind) as audit_db:
                audit_db.add(row)
                audit_db.commit()
        except SQLAlchemyError as error:  # the audit must never break the request
            logger.error("Tool audit write failed (%s)", type(error).__name__)

    return store
