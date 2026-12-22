"""Is the database at the same migration as this code?

A database that is behind fails only when a query touches a new column, often far from
the cause (for example, Confirm recipe failing after a pull). This names it up front.
"""

from pathlib import Path

from sqlalchemy import Engine

MIGRATE_HINT = "In backend, run: alembic upgrade head, then restart the backend."
_MIGRATIONS = Path(__file__).resolve().parents[3] / "migrations"


def schema_status(engine: Engine) -> tuple[str | None, str | None]:
    """(revision in the database, newest revision in the code). Either is None if unknown."""
    try:
        from alembic.config import Config
        from alembic.runtime.migration import MigrationContext
        from alembic.script import ScriptDirectory
    except ImportError:  # pragma: no cover - alembic is a dependency
        return None, None
    if not _MIGRATIONS.is_dir():
        return None, None
    config = Config()
    config.set_main_option("script_location", str(_MIGRATIONS))
    head = ScriptDirectory.from_config(config).get_current_head()
    try:
        with engine.connect() as connection:
            current = MigrationContext.configure(connection).get_current_revision()
    except Exception:  # noqa: BLE001 - an unreachable database is reported elsewhere
        return None, head
    return current, head


def is_missing_schema_error(error: BaseException) -> bool:
    """A query that hit a column or table the database doesn't have yet."""
    text = str(getattr(error, "orig", error)).lower()
    return any(
        marker in text
        for marker in ("does not exist", "no such column", "no such table", "undefinedcolumn")
    )
