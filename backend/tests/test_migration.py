import asyncio
import sqlite3
from pathlib import Path

import pytest

from app.database import Base
from app.models import entities  # noqa: F401
from scripts.migrate_sqlite_to_postgres import (
    MIGRATION_VERSION, migrate, verify, _transform_row,
)


def _legacy_source(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE users (
            id INTEGER PRIMARY KEY, user_id VARCHAR(50) NOT NULL,
            name VARCHAR(100) NOT NULL, email VARCHAR(150) NOT NULL,
            hashed_password VARCHAR(255) NOT NULL, salt VARCHAR(64) NOT NULL,
            plan VARCHAR(50), avatar VARCHAR(10), trading_interest VARCHAR(50),
            virtual_balance FLOAT, created_at DATETIME, last_login_at DATETIME
        );
        CREATE TABLE alert_rules (
            id INTEGER PRIMARY KEY, symbol VARCHAR(50) NOT NULL,
            condition_type VARCHAR(50) NOT NULL, target_value FLOAT NOT NULL,
            channels VARCHAR(100), active BOOLEAN, created_at DATETIME
        );
        CREATE TABLE ml_predictions (
            id INTEGER PRIMARY KEY, symbol VARCHAR(50) NOT NULL,
            timeframe VARCHAR(10), forecast_horizon VARCHAR(20),
            current_price FLOAT NOT NULL, predicted_price FLOAT NOT NULL,
            lower_band FLOAT NOT NULL, upper_band FLOAT NOT NULL,
            confidence_pct FLOAT, generated_at DATETIME
        );
    """)
    conn.execute(
        "INSERT INTO users (id,user_id,name,email,hashed_password,salt) "
        "VALUES (7,'usr_legacy','Legacy','legacy@example.test','hash','salt')"
    )
    conn.execute(
        "INSERT INTO alert_rules (id,symbol,condition_type,target_value,channels,active) "
        "VALUES (12,'RELIANCE','UNSUPPORTED',100,'in_app',1)"
    )
    conn.execute(
        "INSERT INTO ml_predictions (id,symbol,current_price,predicted_price,lower_band,"
        "upper_band,confidence_pct) VALUES (4,'RELIANCE',100,110,90,120,99)"
    )
    conn.commit()
    conn.close()


def test_transform_preserves_ids_and_removes_untrusted_owners_and_scores():
    rule_table = Base.metadata.tables["alert_rules"]
    transformed = _transform_row("alert_rules", {
        "id": 12, "symbol": "RELIANCE", "condition_type": "UNSUPPORTED",
        "target_value": 100.0, "channels": "in_app", "active": 1,
        "created_at": "2026-01-01 10:00:00",
    }, rule_table)
    assert transformed["id"] == 12
    assert transformed["user_id"] == "legacy_unassigned"
    assert transformed["armed"] is True
    assert transformed["active"] is False  # unsupported legacy condition is disabled

    prediction_table = Base.metadata.tables["ml_predictions"]
    prediction = _transform_row("ml_predictions", {
        "id": 4, "symbol": "RELIANCE", "current_price": 100.0,
        "predicted_price": 110.0, "lower_band": 90.0, "upper_band": 120.0,
        "confidence_pct": 99.0,
    }, prediction_table)
    assert prediction["id"] == 4
    assert prediction["confidence_pct"] is None
    assert prediction["validation_status"] == "LEGACY_UNVERIFIED"


def test_sqlite_to_sqlite_migration_round_trip_for_helpers(tmp_path):
    source = tmp_path / "legacy.db"
    target = tmp_path / "target.db"
    _legacy_source(source)
    original_bytes = source.read_bytes()

    result = asyncio.run(migrate(source, f"sqlite+aiosqlite:///{target}", True))
    assert result["status"] == "migrated"
    assert source.read_bytes() == original_bytes  # source is never modified

    verification = asyncio.run(verify(source, f"sqlite+aiosqlite:///{target}", True))
    assert verification["status"] == "verified"
    assert verification["counts"]["users"] == 1
    assert verification["counts"]["alert_rules"] == 1

    conn = sqlite3.connect(target)
    assert conn.execute("SELECT id,user_id FROM users").fetchall() == [(7, "usr_legacy")]
    assert conn.execute("SELECT id,user_id FROM alert_rules").fetchall() == [
        (12, "legacy_unassigned")
    ]
    assert conn.execute(
        "SELECT confidence_pct,validation_status FROM ml_predictions WHERE id=4"
    ).fetchone() == (None, "LEGACY_UNVERIFIED")
    assert conn.execute(
        "SELECT version FROM schema_migrations"
    ).fetchall() == [(MIGRATION_VERSION,)]
    conn.close()

    # A second run is a no-op, never an overwrite.
    again = asyncio.run(migrate(source, f"sqlite+aiosqlite:///{target}", True))
    assert again["status"] == "already_applied"


def test_migration_rejects_sqlite_target_by_default(tmp_path):
    source = tmp_path / "legacy.db"
    target = tmp_path / "target.db"
    _legacy_source(source)
    with pytest.raises(ValueError, match="Refusing to migrate into SQLite"):
        asyncio.run(migrate(source, f"sqlite+aiosqlite:///{target}", False))
    assert not target.exists()
