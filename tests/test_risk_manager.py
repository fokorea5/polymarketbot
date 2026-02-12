"""Tests for the Risk Manager — the most critical module."""

import pytest
from unittest.mock import MagicMock

from config.settings import Settings
from src.models import (
    BotState,
    Market,
    Outcome,
    Side,
    Signal,
    SignalStrength,
)
from src.risk_manager import RiskManager


def make_settings(**overrides) -> Settings:
    """Create settings with test defaults."""
    defaults = {
        "polymarket_api_key": "test",
        "polymarket_api_secret": "test",
        "polymarket_api_passphrase": "test",
        "private_key": "0x" + "a" * 64,
        "starting_balance": 100.0,
        "min_balance": 1.0,
        "max_bet_fraction": 0.05,
        "max_positions": 10,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def make_signal(
    price: float = 0.50,
    estimated_prob: float = 0.65,
    strength: SignalStrength = SignalStrength.MEDIUM,
) -> Signal:
    """Create a test signal."""
    market = Market(
        id="test-market",
        condition_id="test-cond",
        question="Test market?",
        slug="test-market",
        yes_token_id="token-yes",
        no_token_id="token-no",
        yes_price=price,
        no_price=1 - price,
        volume_24h=10000,
        liquidity=5000,
        end_date="2025-12-31",
        active=True,
    )
    return Signal(
        market=market,
        outcome=Outcome.YES,
        side=Side.BUY,
        estimated_probability=estimated_prob,
        market_price=price,
        edge=estimated_prob - price,
        strength=strength,
        reason="Test signal",
    )


class TestBotState:
    """Test bot state transitions based on balance."""

    def test_running_state_normal_balance(self):
        rm = RiskManager(make_settings())
        state = rm.update_state(100.0, 0)
        assert state == BotState.RUNNING

    def test_cautious_at_30_percent_drawdown(self):
        rm = RiskManager(make_settings(starting_balance=100.0))
        state = rm.update_state(70.0, 0)  # 30% loss
        assert state == BotState.CAUTIOUS

    def test_stopped_at_50_percent_drawdown(self):
        rm = RiskManager(make_settings(starting_balance=100.0))
        state = rm.update_state(50.0, 0)  # 50% loss
        assert state == BotState.STOPPED

    def test_emergency_at_80_percent_drawdown(self):
        rm = RiskManager(make_settings(starting_balance=100.0))
        state = rm.update_state(20.0, 0)  # 80% loss
        assert state == BotState.EMERGENCY

    def test_dead_at_min_balance(self):
        rm = RiskManager(make_settings(starting_balance=100.0, min_balance=1.0))
        state = rm.update_state(0.50, 0)
        assert state == BotState.DEAD

    def test_can_trade_in_running(self):
        rm = RiskManager(make_settings())
        rm.update_state(100.0, 0)
        assert rm.can_trade() is True

    def test_can_trade_in_cautious(self):
        rm = RiskManager(make_settings())
        rm.update_state(70.0, 0)
        assert rm.can_trade() is True

    def test_cannot_trade_when_stopped(self):
        rm = RiskManager(make_settings())
        rm.update_state(50.0, 0)
        assert rm.can_trade() is False

    def test_should_liquidate_in_emergency(self):
        rm = RiskManager(make_settings())
        rm.update_state(20.0, 0)
        assert rm.should_liquidate() is True

    def test_recovery_from_cautious(self):
        rm = RiskManager(make_settings())
        rm.update_state(70.0, 0)  # Go cautious
        assert rm.state == BotState.CAUTIOUS
        rm.update_state(100.0, 0)  # Recover
        assert rm.state == BotState.RUNNING


class TestBetSizing:
    """Test Kelly Criterion bet sizing."""

    def test_basic_bet_sizing(self):
        rm = RiskManager(make_settings())
        signal = make_signal(price=0.50, estimated_prob=0.65)
        bet = rm.calculate_bet_size(signal, 100.0, 0)
        # Should be positive but less than max (5% of $100 = $5)
        assert 0 < bet <= 5.0

    def test_no_edge_no_bet(self):
        rm = RiskManager(make_settings())
        signal = make_signal(price=0.50, estimated_prob=0.50)
        bet = rm.calculate_bet_size(signal, 100.0, 0)
        assert bet == 0.0

    def test_negative_edge_no_bet(self):
        rm = RiskManager(make_settings())
        signal = make_signal(price=0.70, estimated_prob=0.50)
        bet = rm.calculate_bet_size(signal, 100.0, 0)
        assert bet == 0.0

    def test_max_positions_reached(self):
        rm = RiskManager(make_settings(max_positions=5))
        signal = make_signal(price=0.50, estimated_prob=0.65)
        bet = rm.calculate_bet_size(signal, 100.0, 5)
        assert bet == 0.0

    def test_cautious_reduces_bet(self):
        rm = RiskManager(make_settings())
        signal = make_signal(price=0.50, estimated_prob=0.65)
        # Normal bet
        normal_bet = rm.calculate_bet_size(signal, 100.0, 0)
        # Cautious bet (30% drawdown)
        rm.update_state(70.0, 0)
        cautious_bet = rm.calculate_bet_size(signal, 70.0, 0)
        # Cautious should be smaller
        assert cautious_bet < normal_bet

    def test_stopped_no_bet(self):
        rm = RiskManager(make_settings())
        rm.update_state(50.0, 0)  # STOPPED state
        signal = make_signal(price=0.50, estimated_prob=0.65)
        bet = rm.calculate_bet_size(signal, 50.0, 0)
        assert bet == 0.0

    def test_strong_signal_bigger_bet(self):
        rm = RiskManager(make_settings())
        weak = make_signal(price=0.50, estimated_prob=0.65, strength=SignalStrength.WEAK)
        strong = make_signal(price=0.50, estimated_prob=0.65, strength=SignalStrength.STRONG)
        weak_bet = rm.calculate_bet_size(weak, 100.0, 0)
        strong_bet = rm.calculate_bet_size(strong, 100.0, 0)
        assert strong_bet > weak_bet

    def test_bet_never_exceeds_max_fraction(self):
        rm = RiskManager(make_settings(max_bet_fraction=0.05))
        # Very strong edge — Kelly would suggest a large bet
        signal = make_signal(price=0.10, estimated_prob=0.90)
        bet = rm.calculate_bet_size(signal, 100.0, 0)
        assert bet <= 100.0 * 0.05  # Never more than 5%

    def test_minimum_bet_threshold(self):
        rm = RiskManager(make_settings())
        # Very small balance — bet would be < $0.50
        signal = make_signal(price=0.50, estimated_prob=0.55)
        bet = rm.calculate_bet_size(signal, 2.0, 0)
        # Either 0 (too small) or >= 0.50
        assert bet == 0.0 or bet >= 0.50


class TestWinRate:
    """Test win rate tracking."""

    def test_initial_win_rate(self):
        rm = RiskManager(make_settings())
        assert rm.win_rate == 0.0

    def test_win_rate_after_trades(self):
        rm = RiskManager(make_settings())
        rm.record_trade_result(won=True)
        rm.record_trade_result(won=True)
        rm.record_trade_result(won=False)
        assert rm.win_rate == pytest.approx(2/3, rel=0.01)

    def test_all_wins(self):
        rm = RiskManager(make_settings())
        for _ in range(10):
            rm.record_trade_result(won=True)
        assert rm.win_rate == 1.0

    def test_all_losses(self):
        rm = RiskManager(make_settings())
        for _ in range(5):
            rm.record_trade_result(won=False)
        assert rm.win_rate == 0.0
