"""Store a finished run and its events, and read them back for replay."""

import logging
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from recipe_to_basket.agent.events import AgentEvent, Recorder
from recipe_to_basket.persistence.database import engine as default_engine
from recipe_to_basket.persistence.models import AgentEventRow, AgentRunRow, ShoppingSessionRow

logger = logging.getLogger(__name__)


def _when(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000, tz=UTC)


def store_run(recorder: Recorder, status: str) -> None:
    """Write the run and its events in a session of their own.

    It runs after the request has committed or rolled back, so it never commits half-done
    request work, and a failed run is still kept. A storage error is logged, never raised.
    """
    if not recorder.events:
        return
    bind = recorder.bind or default_engine
    try:
        with Session(bind=bind) as db:
            session_id = recorder.session_id
            if session_id and db.get(ShoppingSessionRow, session_id) is None:
                session_id = None  # e.g. a request for a session that does not exist
            ended = recorder.events[-1].ts_ms
            db.add(
                AgentRunRow(
                    id=recorder.run_id,
                    session_id=session_id,
                    label=recorder.label,
                    mode=recorder.mode,
                    model=recorder.model,
                    status=status,
                    tool_calls=recorder.tool_calls,
                    model_calls=recorder.model_calls,
                    started_at=_when(recorder.started_ms),
                    ended_at=_when(ended),
                )
            )
            db.flush()
            for event in recorder.events:
                db.add(
                    AgentEventRow(
                        id=event.id,
                        run_id=event.run_id,
                        session_id=session_id,
                        seq=event.seq,
                        ts_ms=event.ts_ms,
                        kind=event.kind,
                        lane=event.lane,
                        name=event.name[:80],
                        status=event.status,
                        state=event.state,
                        duration_ms=event.duration_ms,
                        detail=event.detail,
                    )
                )
            db.commit()
    except SQLAlchemyError as error:  # the live view must never break the request
        logger.error("Agent run write failed (%s)", type(error).__name__)


def stored_events(db: Session, session_id: str | None, limit: int = 2000) -> list[AgentEvent]:
    """The newest ``limit`` events, oldest first."""
    query = (
        select(AgentEventRow)
        .order_by(AgentEventRow.ts_ms.desc(), AgentEventRow.seq.desc())
        .limit(limit)
    )
    if session_id:
        query = query.where(AgentEventRow.session_id == session_id)
    rows = list(db.scalars(query))[::-1]
    return [
        AgentEvent(
            id=row.id,
            run_id=row.run_id,
            session_id=row.session_id,
            seq=row.seq,
            ts_ms=row.ts_ms,
            kind=row.kind,  # type: ignore[arg-type]
            lane=row.lane,  # type: ignore[arg-type]
            name=row.name,
            status=row.status,
            state=row.state,
            duration_ms=row.duration_ms,
            detail=row.detail or {},
        )
        for row in rows
    ]
