"""Typed events for the live "Under the hood" view.

One user action in the side panel is one *run*. While a run is in progress, everything the
backend does for it (tool calls, model calls, state changes, approvals, refusals) becomes a
typed event. Each event is published straight away to anyone watching the session, and the
run and its events are stored when the request ends, so a finished session can be replayed.

Payloads are masked before they leave this module: addresses, phone numbers, tokens and
payment references never reach the live view or the event table.
"""

import asyncio
import contextvars
import re
import time
from collections import defaultdict, deque
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field

EventKind = Literal[
    "run_start",
    "run_end",
    "tool_start",
    "tool_end",
    "tool_refused",
    "model_call",
    "agent_step",
    "state_change",
    "approval",
    "fallback",
    "tool_list",
]

# Which swimlane in the view an event belongs to.
Lane = Literal["user", "api", "harness", "model", "retailer"]


class AgentEvent(BaseModel):
    id: str = Field(default_factory=lambda: uuid4().hex)
    run_id: str
    session_id: str | None
    seq: int
    ts_ms: int = Field(default_factory=lambda: int(time.time() * 1000))
    kind: EventKind
    lane: Lane
    name: str
    status: str | None = None
    state: str | None = None
    duration_ms: int | None = None
    detail: dict[str, Any] = Field(default_factory=dict)


# ---- masking ------------------------------------------------------------------------------

_SECRET_KEYS = re.compile(
    r"(address|phone|mobile|(access|refresh|bearer|api|id)_?token|^token$|secret|password|"
    r"otp|vpa|card|paas|transaction|email|(^|_)(lat|lng|latitude|longitude)($|_)|location|"
    r"intent_url|bridge_url|approval_id|approval_hash|code_verifier)",
    re.IGNORECASE,
)
_LONG_DIGITS = re.compile(r"\d{7,}")
MASK = "[masked]"


def mask(value: Any, depth: int = 0) -> Any:
    """Return a copy that is safe to show: secrets masked, long values shortened."""
    if depth > 5:
        return "..."
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for key, item in list(value.items())[:40]:
            if _SECRET_KEYS.search(str(key)) and item not in (None, "", [], {}):
                result[str(key)] = MASK
            else:
                result[str(key)] = mask(item, depth + 1)
        return result
    if isinstance(value, (list, tuple)):
        items = [mask(item, depth + 1) for item in list(value)[:8]]
        if len(value) > 8:
            items.append(f"... {len(value) - 8} more")
        return items
    if isinstance(value, str):
        text = _LONG_DIGITS.sub(MASK, value)
        return text if len(text) <= 200 else text[:200] + "..."
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return mask(str(value), depth + 1)


# ---- live hub -----------------------------------------------------------------------------


class EventHub:
    """In-process fan-out to live viewers, plus a short memory of recent events.

    The memory lets a viewer that connects in the middle of a run see what already happened
    in it, before the run is stored.
    """

    def __init__(self, keep: int = 400) -> None:
        self._subscribers: dict[str, set[asyncio.Queue[AgentEvent]]] = defaultdict(set)
        self._recent: deque[AgentEvent] = deque(maxlen=keep)

    def publish(self, event: AgentEvent) -> None:
        self._recent.append(event)
        for key in (event.session_id or "", "*"):
            for queue in list(self._subscribers.get(key, ())):
                if queue.qsize() < 500:  # a stalled viewer loses events, never blocks a run
                    queue.put_nowait(event)

    def recent(self, session_id: str | None) -> list[AgentEvent]:
        return [e for e in self._recent if session_id is None or e.session_id == session_id]

    def subscribe(self, session_id: str | None) -> asyncio.Queue[AgentEvent]:
        queue: asyncio.Queue[AgentEvent] = asyncio.Queue()
        self._subscribers[session_id or "*"].add(queue)
        return queue

    def unsubscribe(self, session_id: str | None, queue: asyncio.Queue[AgentEvent]) -> None:
        self._subscribers[session_id or "*"].discard(queue)


hub = EventHub()


# ---- recorder for one run -----------------------------------------------------------------


class Recorder:
    """Collects the events of one run (one API request) and publishes each one live."""

    def __init__(self, label: str, session_id: str | None, mode: str = "fixed") -> None:
        self.run_id = uuid4().hex
        self.label = label
        self.session_id = session_id
        self.mode = mode
        self.model: str | None = None
        self.started_ms = int(time.time() * 1000)
        self.events: list[AgentEvent] = []
        self.exchanges: list[dict[str, Any]] = []  # full model queries, for the LLM log
        self.bind: Any = None  # the request's database engine, set by the first user of it
        self.tool_calls = 0
        self.model_calls = 0

    def emit(self, kind: EventKind, lane: Lane, name: str, **fields: Any) -> AgentEvent:
        if "detail" in fields:
            fields["detail"] = mask(fields["detail"])
        event = AgentEvent(
            run_id=self.run_id,
            session_id=self.session_id,
            seq=len(self.events),
            kind=kind,
            lane=lane,
            name=name,
            **fields,
        )
        self.events.append(event)
        if kind == "tool_start":
            self.tool_calls += 1
        if kind == "model_call":
            self.model_calls += 1
        hub.publish(event)
        return event

    def adopt_session(self, session_id: str) -> None:
        """A run that created its session learns the id once the row exists."""
        if self.session_id is None:
            self.session_id = session_id
            for event in self.events:
                event.session_id = session_id


_current: contextvars.ContextVar[Recorder | None] = contextvars.ContextVar(
    "agent_recorder", default=None
)


def current() -> Recorder | None:
    return _current.get()


def start(recorder: Recorder) -> contextvars.Token:
    return _current.set(recorder)


def stop(token: contextvars.Token) -> None:
    _current.reset(token)


def log_query(title: str, model: str, query: str) -> dict[str, Any]:
    """Keep one full model query for the LLM log. The caller adds the reply and the result.

    Unlike events, this text is not shortened. It is only written to the local log file, never
    to the live view or the event table.
    """
    exchange: dict[str, Any] = {"title": title, "model": model, "query": query}
    recorder = _current.get()
    if recorder is not None:
        recorder.exchanges.append(exchange)
    return exchange


def emit(kind: EventKind, lane: Lane, name: str, **fields: Any) -> None:
    """Emit on the current run, if there is one. Code outside a run records nothing."""
    recorder = _current.get()
    if recorder is not None:
        recorder.emit(kind, lane, name, **fields)
