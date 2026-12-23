"""Save the full conversation with the model, one Markdown file per basket.

The event table keeps short, masked records for the live view. This keeps every query, reply
and tool result whole, so a run can be read or shared afterwards. The prompts hold recipes,
pantry names and shop products; no address or sign-in detail is ever put in one. Emails, phone
numbers and API keys are removed as well, in case a recipe page or a typed dish contains them.
"""

import logging
import re
from datetime import datetime
from pathlib import Path

from recipe_to_basket.agent.events import Recorder
from recipe_to_basket.config import REPOSITORY_ROOT, settings

logger = logging.getLogger(__name__)

_PRIVATE = [
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "[email removed]"),
    (re.compile(r"(?<![\w-])(?:\+?91[ -]?)?[6-9]\d{4}[ -]?\d{5}(?![\w-])"), "[phone removed]"),
    (re.compile(r"\b(?:AIza|AQ\.)[\w-]{20,}"), "[key removed]"),
]


def redact(text: str) -> str:
    for pattern, label in _PRIVATE:
        text = pattern.sub(label, text)
    return text


def _block(text: str) -> str:
    return f"~~~~text\n{redact(text).strip()}\n~~~~\n"


def render(recorder: Recorder) -> str:
    when = datetime.fromtimestamp(recorder.started_ms / 1000).strftime("%Y-%m-%d %H:%M")
    parts = [f"## {recorder.label} ({when})\n"]
    tools = [e["tool"] for e in recorder.exchanges if e.get("tool")]
    if tools:
        parts.append(f"Tools the agent asked for, in order: {', '.join(f'`{t}`' for t in tools)}\n")
    for exchange in recorder.exchanges:
        parts.append(f"### {exchange['title']}\n")
        parts.append(f"Sent to {exchange['model']}:\n\n{_block(exchange['query'])}")
        if "reply" in exchange:
            parts.append(f"LLM response:\n\n{_block(exchange['reply'])}")
        if "result" in exchange:
            parts.append(f"Result:\n\n{_block(exchange['result'])}")
    return "\n".join(parts) + "\n"


def write_llm_log(recorder: Recorder) -> Path | None:
    """Add this run's conversation to its basket's file. A disk error never breaks the app."""
    if not recorder.exchanges or not settings.llm_log_dir.strip():
        return None
    day = datetime.fromtimestamp(recorder.started_ms / 1000).strftime("%Y-%m-%d")
    name = re.sub(r"[^\w-]", "", recorder.session_id or recorder.run_id)[:8]
    path = REPOSITORY_ROOT / settings.llm_log_dir.strip() / f"{day}-{name}.md"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        new = not path.exists()
        with path.open("a", encoding="utf-8") as file:
            if new:
                file.write("# LLM log\n\n")
            file.write(render(recorder))
    except OSError as error:
        logger.error("LLM log write failed (%s)", type(error).__name__)
        return None
    return path
