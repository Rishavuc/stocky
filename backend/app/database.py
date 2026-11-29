from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import declarative_base
from sqlalchemy.pool import StaticPool

from app.config import settings


def _engine_options(url: str) -> dict:
    options = {"echo": False, "future": True}
    if url.startswith("sqlite"):
        # aiosqlite cannot share a connection across event-loop threads unless
        # this is disabled. In-memory SQLite (tests) also needs one connection.
        options["connect_args"] = {"check_same_thread": False}
        if ":memory:" in url:
            options["poolclass"] = StaticPool
        return options
    # Managed PostgreSQL: recycle connections before Render/NAT timeouts and
    # verify checkout health so a stale pooled connection cannot break a user
    # request.
    options.update(
        pool_pre_ping=True,
        pool_recycle=1800,
        pool_size=5,
        max_overflow=5,
    )
    return options


engine = create_async_engine(settings.DATABASE_URL, **_engine_options(settings.DATABASE_URL))

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)

Base = declarative_base()


async def get_db():
    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()


_SQLITE_COLUMN_MIGRATIONS = {
    # Legacy rows are deliberately unassigned: the old SQLite file was exposed,
    # so no seeded/demo activity should become visible to a real account.
    "broker_accounts": [
        ("user_id", "VARCHAR(50) DEFAULT 'legacy_unassigned'"),
        ("account_ref", "VARCHAR(100) DEFAULT ''"),
        ("status", "VARCHAR(20) DEFAULT 'CONNECTED'"),
        ("last_synced_at", "DATETIME"),
    ],
    "unified_trades": [
        ("user_id", "VARCHAR(50) DEFAULT 'legacy_unassigned'"),
        ("source_trade_id", "VARCHAR(100)"),
        ("product", "VARCHAR(10) DEFAULT 'CNC'"),
        ("traded_at", "DATETIME"),
    ],
    "alert_rules": [
        ("user_id", "VARCHAR(50) DEFAULT 'legacy_unassigned'"),
        ("last_price", "FLOAT"),
        ("armed", "BOOLEAN DEFAULT 1"),
        ("last_triggered_at", "DATETIME"),
        ("trigger_count", "INTEGER DEFAULT 0"),
        ("cooldown_seconds", "INTEGER DEFAULT 300"),
    ],
    "alert_events": [
        ("user_id", "VARCHAR(50) DEFAULT 'legacy_unassigned'"),
        ("rule_id", "INTEGER"),
        ("channels", "VARCHAR(100)"),
        ("trigger_price", "FLOAT"),
        ("error", "TEXT"),
    ],
    "ml_predictions": [
        ("confidence_pct", "FLOAT"),
        ("mae", "FLOAT"),
        ("rmse", "FLOAT"),
        ("r2_score", "FLOAT"),
        ("directional_accuracy", "FLOAT"),
        ("accuracy_metrics", "TEXT"),
        ("data_source", "VARCHAR(100)"),
        ("validation_status", "VARCHAR(50)"),
        ("as_of", "DATETIME"),
    ],
}


async def _ensure_legacy_sqlite_columns(conn) -> None:
    """Add columns introduced after the old SQLite file was created.

    This is additive-only: no existing row or id is deleted or rewritten.
    """
    for table, columns in _SQLITE_COLUMN_MIGRATIONS.items():
        exists = await conn.exec_driver_sql(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        )
        if exists.first() is None:
            continue
        result = await conn.exec_driver_sql(f"PRAGMA table_info({table})")
        present = {row[1] for row in result.fetchall()}
        for name, definition in columns:
            if name not in present:
                await conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
                if name == "user_id":
                    await conn.exec_driver_sql(
                        f"UPDATE {table} SET user_id='legacy_unassigned' WHERE user_id IS NULL",
                    )


async def init_db():
    """Create missing tables. Fail loudly: never silently run without storage."""
    async with engine.begin() as conn:
        if settings.DATABASE_URL.startswith("sqlite"):
            await _ensure_legacy_sqlite_columns(conn)
        await conn.run_sync(Base.metadata.create_all)
