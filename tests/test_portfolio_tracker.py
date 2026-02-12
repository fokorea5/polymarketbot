"""Tests for the database and portfolio tracking."""

import pytest
import pytest_asyncio
import os
from datetime import datetime

from src.database import Database
from src.models import Outcome, Position, Side, Trade, TradeStatus


@pytest_asyncio.fixture
async def db(tmp_path):
    """Create a temporary database for testing."""
    db_path = str(tmp_path / "test.db")
    database = Database(db_path=db_path)
    await database.connect()
    yield database
    await database.close()


def make_trade(**overrides) -> Trade:
    defaults = {
        "id": "t001",
        "market_id": "market-1",
        "market_question": "Will it rain?",
        "token_id": "token-yes",
        "outcome": Outcome.YES,
        "side": Side.BUY,
        "price": 0.50,
        "size": 10.0,
        "cost": 5.0,
        "status": TradeStatus.FILLED,
        "order_id": "ord-001",
        "signal_reason": "Test signal",
        "timestamp": datetime.utcnow(),
    }
    defaults.update(overrides)
    return Trade(**defaults)


def make_position(**overrides) -> Position:
    defaults = {
        "id": "p001",
        "market_id": "market-1",
        "market_question": "Will it rain?",
        "token_id": "token-yes",
        "outcome": Outcome.YES,
        "entry_price": 0.50,
        "size": 10.0,
        "cost_basis": 5.0,
        "current_price": 0.50,
        "unrealized_pnl": 0.0,
        "opened_at": datetime.utcnow(),
    }
    defaults.update(overrides)
    return Position(**defaults)


class TestTradeRecording:
    """Test trade storage and retrieval."""

    @pytest.mark.asyncio
    async def test_record_and_retrieve_trade(self, db):
        trade = make_trade()
        await db.record_trade(trade)

        trades = await db.get_trades()
        assert len(trades) == 1
        assert trades[0].id == "t001"
        assert trades[0].outcome == Outcome.YES
        assert trades[0].price == 0.50

    @pytest.mark.asyncio
    async def test_multiple_trades(self, db):
        for i in range(5):
            trade = make_trade(id=f"t{i:03d}")
            await db.record_trade(trade)

        trades = await db.get_trades()
        assert len(trades) == 5

    @pytest.mark.asyncio
    async def test_trade_stats(self, db):
        await db.record_trade(make_trade(id="t001", status=TradeStatus.FILLED))
        await db.record_trade(make_trade(id="t002", status=TradeStatus.FILLED))
        await db.record_trade(make_trade(id="t003", status=TradeStatus.FAILED))

        stats = await db.get_trade_stats()
        assert stats["total"] == 3
        assert stats["filled"] == 2


class TestPositionTracking:
    """Test position management."""

    @pytest.mark.asyncio
    async def test_open_and_get_position(self, db):
        pos = make_position()
        await db.open_position(pos)

        positions = await db.get_open_positions()
        assert len(positions) == 1
        assert positions[0].id == "p001"

    @pytest.mark.asyncio
    async def test_close_position(self, db):
        pos = make_position()
        await db.open_position(pos)

        await db.close_position("p001", final_pnl=2.50)

        open_positions = await db.get_open_positions()
        assert len(open_positions) == 0

    @pytest.mark.asyncio
    async def test_update_position_price(self, db):
        pos = make_position()
        await db.open_position(pos)

        await db.update_position_price("p001", 0.60, 1.0)

        positions = await db.get_open_positions()
        assert positions[0].current_price == 0.60
        assert positions[0].unrealized_pnl == 1.0

    @pytest.mark.asyncio
    async def test_position_by_market(self, db):
        pos = make_position(market_id="market-123")
        await db.open_position(pos)

        found = await db.get_position_by_market("market-123")
        assert found is not None
        assert found.market_id == "market-123"

        not_found = await db.get_position_by_market("market-999")
        assert not_found is None


class TestBalanceSnapshots:
    """Test balance history tracking."""

    @pytest.mark.asyncio
    async def test_record_snapshots(self, db):
        await db.record_balance_snapshot(100.0, 0.0, 0)
        await db.record_balance_snapshot(105.0, 5.0, 2)

        history = await db.get_balance_history()
        assert len(history) == 2

    @pytest.mark.asyncio
    async def test_snapshot_ordering(self, db):
        await db.record_balance_snapshot(100.0, 0.0, 0)
        await db.record_balance_snapshot(110.0, 10.0, 1)

        history = await db.get_balance_history()
        # Most recent first
        assert history[0]["balance"] == 110.0


class TestBotState:
    """Test persistent bot state."""

    @pytest.mark.asyncio
    async def test_save_and_get_state(self, db):
        await db.save_state("last_cycle", "2025-01-01T00:00:00")

        value = await db.get_state("last_cycle")
        assert value == "2025-01-01T00:00:00"

    @pytest.mark.asyncio
    async def test_overwrite_state(self, db):
        await db.save_state("mode", "running")
        await db.save_state("mode", "cautious")

        value = await db.get_state("mode")
        assert value == "cautious"

    @pytest.mark.asyncio
    async def test_missing_state(self, db):
        value = await db.get_state("nonexistent")
        assert value is None
