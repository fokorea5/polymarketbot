"""Tests for the Strategy Engine — signal generation."""

import pytest
from datetime import datetime, timezone, timedelta

from config.settings import Settings
from src.models import (
    Market,
    OrderBook,
    OrderBookLevel,
    Outcome,
    Side,
    SignalStrength,
)
from src.strategy_engine import StrategyEngine


def make_settings(**overrides) -> Settings:
    defaults = {
        "polymarket_api_key": "test",
        "polymarket_api_secret": "test",
        "polymarket_api_passphrase": "test",
        "private_key": "0x" + "a" * 64,
        "min_edge": 0.05,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def make_market(**overrides) -> Market:
    defaults = {
        "id": "test-market",
        "condition_id": "test-cond",
        "question": "Will it rain tomorrow?",
        "slug": "will-it-rain",
        "yes_token_id": "yes-token",
        "no_token_id": "no-token",
        "yes_price": 0.50,
        "no_price": 0.50,
        "volume_24h": 10000,
        "liquidity": 5000,
        "end_date": "",
        "active": True,
    }
    defaults.update(overrides)
    return Market(**defaults)


def make_book(bids: list[tuple], asks: list[tuple], token_id: str = "test") -> OrderBook:
    """Create an order book from (price, size) tuples."""
    return OrderBook(
        token_id=token_id,
        bids=[OrderBookLevel(price=p, size=s) for p, s in bids],
        asks=[OrderBookLevel(price=p, size=s) for p, s in asks],
    )


class TestLiquidityImbalance:
    """Test the liquidity imbalance strategy."""

    @pytest.mark.asyncio
    async def test_strong_buy_pressure(self):
        engine = StrategyEngine(make_settings())
        market = make_market(yes_price=0.50)

        # Heavy bids, light asks → buy pressure
        yes_book = make_book(
            bids=[(0.49, 100), (0.48, 100), (0.47, 100), (0.46, 100), (0.45, 100)],
            asks=[(0.51, 10), (0.52, 10), (0.53, 10), (0.54, 10), (0.55, 10)],
        )
        no_book = make_book(bids=[(0.49, 50)], asks=[(0.51, 50)])

        signals = await engine.analyze_market(market, yes_book, no_book)
        # Should detect YES imbalance
        imbalance_signals = [s for s in signals if "imbalance" in s.reason.lower()]
        assert len(imbalance_signals) > 0
        assert imbalance_signals[0].outcome == Outcome.YES

    @pytest.mark.asyncio
    async def test_balanced_book_no_signal(self):
        engine = StrategyEngine(make_settings())
        market = make_market(yes_price=0.50)

        # Balanced book
        yes_book = make_book(
            bids=[(0.49, 50), (0.48, 50)],
            asks=[(0.51, 50), (0.52, 50)],
        )
        no_book = make_book(bids=[(0.49, 50)], asks=[(0.51, 50)])

        signals = await engine.analyze_market(market, yes_book, no_book)
        imbalance_signals = [s for s in signals if "imbalance" in s.reason.lower()]
        assert len(imbalance_signals) == 0

    @pytest.mark.asyncio
    async def test_empty_book_no_signal(self):
        engine = StrategyEngine(make_settings())
        market = make_market()
        empty_book = OrderBook(token_id="test")

        signals = await engine.analyze_market(market, empty_book, empty_book)
        assert len(signals) == 0


class TestNearExpiry:
    """Test the near-expiry strategy."""

    @pytest.mark.asyncio
    async def test_near_expiry_high_yes(self):
        engine = StrategyEngine(make_settings(min_edge=0.03))
        # Market ending in 6 hours with YES at 0.88
        end_time = (datetime.now(timezone.utc) + timedelta(hours=6)).isoformat()
        market = make_market(yes_price=0.88, no_price=0.12, end_date=end_time)

        empty_book = OrderBook(token_id="test")
        signals = await engine.analyze_market(market, empty_book, empty_book)

        expiry_signals = [s for s in signals if "expiry" in s.reason.lower()]
        assert len(expiry_signals) > 0
        assert expiry_signals[0].outcome == Outcome.YES

    @pytest.mark.asyncio
    async def test_far_expiry_no_signal(self):
        engine = StrategyEngine(make_settings())
        # Market ending in 30 days
        end_time = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()
        market = make_market(yes_price=0.88, no_price=0.12, end_date=end_time)

        empty_book = OrderBook(token_id="test")
        signals = await engine.analyze_market(market, empty_book, empty_book)

        expiry_signals = [s for s in signals if "expiry" in s.reason.lower()]
        assert len(expiry_signals) == 0


class TestProbabilityBounds:
    """Test probability bound violation detection."""

    @pytest.mark.asyncio
    async def test_underpriced_market(self):
        engine = StrategyEngine(make_settings())
        # YES + NO = 0.85 → both underpriced (gap = 0.15, edge = 0.075)
        market = make_market(yes_price=0.50, no_price=0.35)

        empty_book = OrderBook(token_id="test")
        signals = await engine.analyze_market(market, empty_book, empty_book)

        bound_signals = [s for s in signals if "bound" in s.reason.lower()]
        assert len(bound_signals) > 0
        # Should buy the higher-priced side (YES at 0.50)
        assert bound_signals[0].outcome == Outcome.YES

    @pytest.mark.asyncio
    async def test_normal_pricing_no_signal(self):
        engine = StrategyEngine(make_settings())
        # YES + NO = 1.00 → normal
        market = make_market(yes_price=0.50, no_price=0.50)

        empty_book = OrderBook(token_id="test")
        signals = await engine.analyze_market(market, empty_book, empty_book)

        bound_signals = [s for s in signals if "bound" in s.reason.lower()]
        assert len(bound_signals) == 0


class TestSignalRanking:
    """Test signal ranking."""

    def test_strong_signals_ranked_first(self):
        engine = StrategyEngine(make_settings())
        market = make_market()

        from src.models import Signal

        weak = Signal(
            market=market, outcome=Outcome.YES, side=Side.BUY,
            estimated_probability=0.60, market_price=0.50,
            edge=0.10, strength=SignalStrength.WEAK, reason="weak",
        )
        strong = Signal(
            market=market, outcome=Outcome.YES, side=Side.BUY,
            estimated_probability=0.60, market_price=0.50,
            edge=0.10, strength=SignalStrength.STRONG, reason="strong",
        )

        ranked = engine.rank_signals([weak, strong])
        assert ranked[0].strength == SignalStrength.STRONG

    def test_higher_edge_ranked_first(self):
        engine = StrategyEngine(make_settings())
        market = make_market()

        from src.models import Signal

        small_edge = Signal(
            market=market, outcome=Outcome.YES, side=Side.BUY,
            estimated_probability=0.55, market_price=0.50,
            edge=0.05, strength=SignalStrength.MEDIUM, reason="small",
        )
        big_edge = Signal(
            market=market, outcome=Outcome.YES, side=Side.BUY,
            estimated_probability=0.70, market_price=0.50,
            edge=0.20, strength=SignalStrength.MEDIUM, reason="big",
        )

        ranked = engine.rank_signals([small_edge, big_edge])
        assert ranked[0].edge == 0.20
