"""Safe, one-way SQLite -> PostgreSQL migration for StockVista.

The source database is opened read-only and is never modified or deleted.
Rows are copied with their primary keys intact so foreign keys and user
relationships survive. Legacy user-owned activity is deliberately reassigned
to an unassigned owner because the old SQLite file was publicly exposed.

Usage:
  python backend/scripts/migrate_sqlite_to_postgres.py --dry-run
  TARGET_DATABASE_URL='postgresql+asyncpg://...' \
    python backend/scripts/migrate_sqlite_to_postgres.py
  TARGET_DATABASE_URL='postgresql+asyncpg://...' \
    python backend/scripts/migrate_sqlite_to_postgres.py --verify-only

Set TARGET_DATABASE_SSL=1 when the target requires TLS (for example, when
migrating from a local machine to Render's external Postgres hostname).
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Tuple

from sqlalchemy import Boolean, Column, DateTime, Float, Integer, text
from sqlalchemy.ext.asyncio import create_async_engine

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.database import Base  # noqa: E402
from app.models import entities  # noqa: E402,F401  (registers tables with Base)


MIGRATION_VERSION = "2026-11-29_owner_scoped_persistence_v1"
LEGACY_OWNER = "legacy_unassigned"


def _engine_kwargs() -> dict:
    """Return driver options for targets that require an explicit TLS flag."""
    if os.getenv("TARGET_DATABASE_SSL", "").strip().lower() in {"1", "true", "yes", "require"}:
        return {"connect_args": {"ssl": True}}
    return {}

# User-scoped source rows are not safe to expose to a real account because the
# old SQLite file was public. Users themselves keep their IDs so passwords can
# be reset deliberately after the JWT secret is rotated.
USER_OWNED_TABLES = {
    "user_activities",
    "paper_accounts",
    "paper_positions",
    "paper_trades",
    "paper_books",
    "broker_accounts",
    "unified_trades",
    "alert_rules",
    "alert_events",
}

# paper_books has a UNIQUE(user_id) constraint. Give each legacy book a
# non-loginable owner so all source rows and their IDs can still be copied.
UNIQUE_USER_TABLES = {"paper_books"}

# Columns added after the legacy SQLite file was created.
LEGACY_DEFAULTS: Dict[Tuple[str, str], Any] = {
    ("broker_accounts", "user_id"): LEGACY_OWNER,
    ("broker_accounts", "account_ref"): "__legacy__",
    ("broker_accounts", "status"): "EXPIRED",
    ("unified_trades", "user_id"): LEGACY_OWNER,
    ("unified_trades", "source_trade_id"): "__legacy__",
    ("unified_trades", "product"): "CNC",
    ("alert_rules", "user_id"): LEGACY_OWNER,
    ("alert_rules", "armed"): True,
    ("alert_rules", "trigger_count"): 0,
    ("alert_rules", "cooldown_seconds"): 300,
    ("alert_events", "user_id"): LEGACY_OWNER,
    ("alert_events", "channels"): "in_app",
    ("paper_accounts", "user_id"): LEGACY_OWNER,
    ("paper_positions", "user_id"): LEGACY_OWNER,
    ("paper_positions", "product"): "CNC",
    ("paper_trades", "user_id"): LEGACY_OWNER,
    ("paper_trades", "product"): "CNC",
    ("paper_books", "user_id"): LEGACY_OWNER,
    ("user_activities", "user_id"): LEGACY_OWNER,
}

# Legacy prediction scores are not calibrated. Never carry them into the new
# database as if they were measured confidence.
UNVERIFIED_ML_FIELDS = {
    "confidence_pct": None,
    "mae": None,
    "rmse": None,
    "r2_score": None,
    "directional_accuracy": None,
    "accuracy_metrics": None,
    "data_source": None,
    "validation_status": "LEGACY_UNVERIFIED",
    "as_of": None,
}


def _parse_datetime(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    raw = value.strip().replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                return datetime.strptime(raw, fmt)
            except ValueError:
                continue
    return value


def _convert_value(column: Column, value: Any) -> Any:
    if value is None:
        return None
    if isinstance(column.type, DateTime):
        return _parse_datetime(value)
    if isinstance(column.type, Boolean) or getattr(column.type, "python_type", None) is bool:
        if isinstance(value, str):
            return value.strip().lower() in {"1", "true", "yes", "y"}
        return bool(value)
    if getattr(column.type, "python_type", None) is int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return value
    if getattr(column.type, "python_type", None) is float:
        try:
            return float(value)
        except (TypeError, ValueError):
            return value
    return value


def _default_for(table_name: str, column: Column, row_id: Any) -> Any:
    key = (table_name, column.name)
    if key in LEGACY_DEFAULTS:
        value = LEGACY_DEFAULTS[key]
        if value == "__legacy__":
            return f"legacy_{row_id}"
        return value
    if column.default is not None:
        arg = column.default.arg
        if not callable(arg):
            return arg
    if column.nullable:
        return None
    raise ValueError(
        f"Cannot migrate {table_name}.{column.name}: legacy source lacks this "
        "required column and no safe default is defined."
    )


def _transform_row(table_name: str, source_row: Dict[str, Any],
                   target_table: Any) -> Dict[str, Any]:
    row_id = source_row.get("id") or source_row.get("activity_id") or source_row.get("user_id")
    result: Dict[str, Any] = {}
    for column in target_table.columns:
        if column.name in source_row:
            value = source_row[column.name]
        else:
            value = _default_for(table_name, column, row_id)
        result[column.name] = _convert_value(column, value)

    if table_name in USER_OWNED_TABLES:
        owner = LEGACY_OWNER
        if table_name in UNIQUE_USER_TABLES:
            owner = f"{LEGACY_OWNER}_{row_id}"
        result["user_id"] = owner

    if table_name == "ml_predictions":
        for name, value in UNVERIFIED_ML_FIELDS.items():
            result[name] = value
    if table_name == "alert_rules":
        result["condition_type"] = str(result.get("condition_type") or "").upper()
        if result["condition_type"] not in {"PRICE_CROSSES_ABOVE", "PRICE_CROSSES_BELOW"}:
            result["active"] = False
    return result


def _source_rows(conn: sqlite3.Connection, table_name: str) -> List[Dict[str, Any]]:
    present = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table_name,)
    ).fetchone()
    if not present:
        return []
    cursor = conn.execute(f'SELECT * FROM "{table_name}"')
    columns = [description[0] for description in cursor.description]
    return [dict(zip(columns, values)) for values in cursor.fetchall()]


def _source_counts(conn: sqlite3.Connection) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for table_name in Base.metadata.tables:
        counts[table_name] = len(_source_rows(conn, table_name))
    return counts


async def _target_counts(conn: Any) -> Dict[str, int]:
    from sqlalchemy import func, select

    counts: Dict[str, int] = {}
    for table_name, table in Base.metadata.tables.items():
        counts[table_name] = int(
            (await conn.execute(select(func.count()).select_from(table))).scalar_one()
        )
    return counts


async def _target_ids(conn: Any, table_name: str, table: Any) -> set:
    pk_columns = list(table.primary_key.columns)
    if len(pk_columns) != 1:
        return set()
    pk = pk_columns[0]
    result = await conn.execute(text(f'SELECT "{pk.name}" FROM "{table_name}"'))
    return {row[0] for row in result.all()}


def _source_ids(rows: List[Dict[str, Any]], table_name: str, table: Any) -> set:
    pk_columns = list(table.primary_key.columns)
    if len(pk_columns) != 1:
        return set()
    pk = pk_columns[0].name
    return {row[pk] for row in rows if pk in row}


async def _ensure_version_table(conn: Any) -> None:
    await conn.execute(text(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        "version VARCHAR(100) PRIMARY KEY, "
        "applied_at TIMESTAMP NOT NULL, "
        "details TEXT)"
    ))


async def _applied_versions(conn: Any) -> set:
    await _ensure_version_table(conn)
    result = await conn.execute(text("SELECT version FROM schema_migrations"))
    return {row[0] for row in result.all()}


async def _reset_sequences(conn: Any, dialect_name: str) -> None:
    if dialect_name != "postgresql":
        return
    for table_name, table in Base.metadata.tables.items():
        pks = list(table.primary_key.columns)
        if len(pks) != 1 or pks[0].type.python_type not in (int,):
            continue
        max_id = (await conn.execute(
            text(f'SELECT COALESCE(MAX("{pks[0].name}"), 0) FROM "{table_name}"')
        )).scalar_one()
        await conn.execute(text(
            "SELECT setval(pg_get_serial_sequence(:table_name, :column_name), :max_id, "
            ":has_rows)"
        ), {
            "table_name": table_name,
            "column_name": pks[0].name,
            "max_id": max(1, int(max_id)),
            "has_rows": bool(int(max_id)),
        })


async def migrate(source_path: Path, target_url: str, allow_sqlite_target: bool) -> Dict[str, Any]:
    if not source_path.is_file():
        raise FileNotFoundError(f"SQLite source not found: {source_path}")
    if target_url.startswith("sqlite") and not allow_sqlite_target:
        raise ValueError("Refusing to migrate into SQLite; provide a PostgreSQL target URL.")

    source_uri = f"file:{source_path.resolve()}?mode=ro"
    source = sqlite3.connect(source_uri, uri=True)
    source.row_factory = sqlite3.Row
    target_url = target_url.replace("postgresql://", "postgresql+asyncpg://", 1)
    engine = create_async_engine(target_url, future=True, **_engine_kwargs())
    try:
        counts = _source_counts(source)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            applied = await _applied_versions(conn)
            if MIGRATION_VERSION in applied:
                return {"status": "already_applied", "version": MIGRATION_VERSION,
                        "counts": counts}
            existing = await _target_counts(conn)
            if any(existing.values()):
                raise RuntimeError(
                    "Target database is not empty and has no matching migration version. "
                    "Use an empty database; this tool never overwrites or deletes rows."
                )

            for table in Base.metadata.sorted_tables:
                table_name = table.name
                rows = [_transform_row(table_name, dict(row), table)
                        for row in _source_rows(source, table_name)]
                if rows:
                    await conn.execute(table.insert(), rows)

            await _reset_sequences(conn, engine.dialect.name)
            await conn.execute(text(
                "INSERT INTO schema_migrations (version, applied_at, details) "
                "VALUES (:version, :applied_at, :details)"
            ), {
                "version": MIGRATION_VERSION,
                "applied_at": datetime.utcnow(),
                "details": "SQLite source preserved; legacy owners unassigned.",
            })

        verification = await verify(source_path, target_url, allow_sqlite_target=True,
                                    engine=engine)
        return {"status": "migrated", "version": MIGRATION_VERSION,
                "counts": counts, "verification": verification}
    finally:
        source.close()
        await engine.dispose()


async def verify(source_path: Path, target_url: str, allow_sqlite_target: bool = False,
                 engine: Any = None) -> Dict[str, Any]:
    if not source_path.is_file():
        raise FileNotFoundError(f"SQLite source not found: {source_path}")
    source = sqlite3.connect(f"file:{source_path.resolve()}?mode=ro", uri=True)
    source.row_factory = sqlite3.Row
    owns_engine = engine is None
    if engine is None:
        target_url = target_url.replace("postgresql://", "postgresql+asyncpg://", 1)
        if target_url.startswith("sqlite") and not allow_sqlite_target:
            raise ValueError("Refusing to verify against SQLite target without explicit opt-in.")
        engine = create_async_engine(target_url, future=True, **_engine_kwargs())
    try:
        async with engine.connect() as conn:
            applied = await _applied_versions(conn)
            if MIGRATION_VERSION not in applied:
                raise RuntimeError(f"Migration version {MIGRATION_VERSION} is not applied.")

            source_counts = _source_counts(source)
            target_counts = await _target_counts(conn)
            if source_counts != target_counts:
                raise RuntimeError(
                    f"Row counts differ: source={source_counts} target={target_counts}"
                )

            for table_name, table in Base.metadata.tables.items():
                source_rows = _source_rows(source, table_name)
                if _source_ids(source_rows, table_name, table) != await _target_ids(conn, table_name, table):
                    raise RuntimeError(f"Primary keys differ for table {table_name}")

            rule_ids = await _target_ids(conn, "alert_rules", Base.metadata.tables["alert_rules"])
            events = await conn.execute(text("SELECT rule_id FROM alert_events"))
            orphans = [row[0] for row in events.all() if row[0] is not None and row[0] not in rule_ids]
            if orphans:
                raise RuntimeError(f"alert_events references missing rules: {orphans[:10]}")

            return {"status": "verified", "version": MIGRATION_VERSION,
                    "counts": target_counts}
    finally:
        source.close()
        if owns_engine:
            await engine.dispose()


def _print_plan(source_path: Path) -> None:
    if not source_path.is_file():
        raise FileNotFoundError(f"SQLite source not found: {source_path}")
    conn = sqlite3.connect(f"file:{source_path.resolve()}?mode=ro", uri=True)
    try:
        counts = _source_counts(conn)
    finally:
        conn.close()
    print(f"Migration version: {MIGRATION_VERSION}")
    for name, count in counts.items():
        print(f"  {name}: {count} row(s)")
    print("Source file will remain untouched.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default=os.getenv("SOURCE_SQLITE_PATH", "backend/investors_eye.db"),
                        help="Read-only SQLite source file")
    parser.add_argument("--target", default=os.getenv("TARGET_DATABASE_URL") or os.getenv("DATABASE_URL", ""),
                        help="PostgreSQL SQLAlchemy URL; secrets should come from the environment")
    parser.add_argument("--dry-run", action="store_true", help="Inspect source only")
    parser.add_argument("--verify-only", action="store_true", help="Verify an applied migration")
    parser.add_argument("--allow-sqlite-target", action="store_true",
                        help="Testing only: permit a SQLite target")
    args = parser.parse_args()

    source_path = Path(args.source)
    if args.dry_run:
        _print_plan(source_path)
        return 0
    if not args.target:
        parser.error("--target or TARGET_DATABASE_URL is required unless --dry-run is used")

    if args.verify_only:
        result = asyncio.run(verify(source_path, args.target, args.allow_sqlite_target))
    else:
        result = asyncio.run(migrate(source_path, args.target, args.allow_sqlite_target))
    print(f"{result['status']}: version {result['version']}")
    if "verification" in result:
        print(f"verification: {result['verification']['status']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
