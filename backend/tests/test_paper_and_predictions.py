from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from conftest import auth, create_user
from app.schemas.schemas import PredictionResponse, PaperOrderRequest, QuoteResponse
from app.services import paper_trading
from app.services.alert_engine import alert_engine
from app.services.ml_service import ml_service


def _quote(symbol: str, price: float, synthetic: bool = False):
    return QuoteResponse(
        symbol=symbol, name="Test", price=price, change=0.0, change_pct=0.0,
        high_24h=price, low_24h=price, volume=100.0, timestamp=datetime.utcnow(),
        source="test", is_synthetic=synthetic,
    )


def test_limit_order_history_preserves_id_limit_price_and_timestamps(monkeypatch):
    monkeypatch.setattr(paper_trading.market_ingest, "get_quote",
                        lambda symbol: _quote(symbol, 100.0))
    engine = paper_trading.PaperTradingEngine()

    placed = engine.execute_order(PaperOrderRequest(
        symbol="RELIANCE", side="BUY", product="CNC", order_type="LIMIT",
        qty=1, price=90.0,
    ))
    assert placed["status"] == "PENDING"
    assert len(engine.pending_orders) == 1
    order_id = engine.pending_orders[0]["id"]

    monkeypatch.setattr(paper_trading.market_ingest, "get_quote",
                        lambda symbol: _quote(symbol, 89.0))
    changed = engine._process_pending()
    assert changed is True
    assert engine.pending_orders == []
    record = engine.orders[0]
    assert record["id"] == order_id
    assert record["status"] == "EXECUTED"
    assert record["order_type"] == "LIMIT"
    assert record["limit_price"] == 90.0
    # Price improvement: BUY fills at the lower verified market price.
    assert record["price"] == 89.0
    assert record["placed_at"] and record["filled_at"]


def test_marketable_limit_records_limit_and_execution_prices(monkeypatch):
    monkeypatch.setattr(paper_trading.market_ingest, "get_quote",
                        lambda symbol: _quote(symbol, 100.0))
    engine = paper_trading.PaperTradingEngine()
    result = engine.execute_order(PaperOrderRequest(
        symbol="RELIANCE", side="BUY", order_type="LIMIT", qty=1, price=105.0,
    ))
    assert result["status"] == "EXECUTED"
    assert result["price"] == 100.0
    assert engine.orders[0]["limit_price"] == 105.0


def test_crypto_orders_require_live_fx(monkeypatch):
    monkeypatch.setattr(paper_trading.market_ingest, "get_quote",
                        lambda symbol: _quote(symbol, 100.0))
    monkeypatch.setattr(paper_trading, "_usd_inr", lambda: None)
    engine = paper_trading.PaperTradingEngine()
    with pytest.raises(ValueError, match="USD/INR"):
        engine.execute_order(PaperOrderRequest(
            symbol="BTCUSDT", side="BUY", order_type="MARKET", qty=0.01,
        ))


def test_synthetic_quotes_are_not_used_for_paper_prices(monkeypatch):
    monkeypatch.setattr(paper_trading.market_ingest, "get_quote",
                        lambda symbol: _quote(symbol, 100.0, synthetic=True))
    engine = paper_trading.PaperTradingEngine()
    with pytest.raises(ValueError, match="verified"):
        engine.execute_order(PaperOrderRequest(symbol="RELIANCE", side="BUY", qty=1))


def test_prediction_confidence_is_absent():
    response = PredictionResponse(
        symbol="RELIANCE", current_price=100.0, predicted_target=110.0,
        expected_return_pct=10.0, lower_bound=95.0, upper_bound=120.0,
        accuracy_metrics={"directional_accuracy_pct": 70.0},
        forecast_points=[], disclaimer="test",
    )
    assert "confidence_score" not in response.model_dump()
    assert "confidence_score" not in PredictionResponse.model_fields


def test_backtest_scorecard_has_no_fabricated_metrics(monkeypatch):
    monkeypatch.setattr(ml_service, "predict_symbol",
                        lambda symbol, horizon, model="lstm": PredictionResponse(
                            symbol=symbol, current_price=100.0, predicted_target=100.0,
                            expected_return_pct=0.0, lower_bound=99.0, upper_bound=101.0,
                            accuracy_metrics={}, forecast_points=[], disclaimer="test",
                        ))
    card = ml_service.get_backtest_scorecard("RELIANCE")
    assert card["status"] == "INSUFFICIENT_VALIDATION_HISTORY"
    for key in ("historical_runs", "profitable_directional_calls_pct", "win_loss_ratio",
                "max_drawdown_observed", "sharpe_ratio_of_strategy"):
        assert card[key] is None
