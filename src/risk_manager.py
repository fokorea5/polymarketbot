"""
Risk Manager — the guardian that keeps the bot alive.

This is the MOST IMPORTANT module. A bot without risk management
is just a fancy way to lose money.

Key concepts:
- Kelly Criterion: mathematically optimal bet sizing
- Drawdown tracking: how much we've lost from our peak
- Auto-adjustment: shrink bets when losing, grow when winning
- Death Switch: kill the bot before we hit zero
"""

import logging
import math
from datetime import datetime

from config.settings import Settings
from src.models import BotState, BotStatus, Signal, SignalStrength

logger = logging.getLogger(__name__)


class RiskManager:
    """Controls position sizing and bot state based on risk."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.starting_balance = settings.starting_balance
        self.peak_balance = settings.starting_balance
        self.state = BotState.RUNNING
        self.total_trades = 0
        self.winning_trades = 0
        self.max_drawdown = 0.0
        self._start_time = datetime.utcnow()

    def update_state(self, current_balance: float, open_positions: int) -> BotState:
        """
        Update bot state based on current balance.
        This is called every cycle to check if we should
        change our operating mode.

        State transitions:
        RUNNING → CAUTIOUS → STOPPED → EMERGENCY → DEAD

        Each state reduces what the bot is allowed to do.
        """
        # Update peak balance (for drawdown calculation)
        if current_balance > self.peak_balance:
            self.peak_balance = current_balance

        # Calculate drawdown from starting balance
        drawdown = 0.0
        if self.starting_balance > 0:
            drawdown = 1.0 - (current_balance / self.starting_balance)

        # Track max drawdown
        self.max_drawdown = max(self.max_drawdown, drawdown)

        # Death Switch — game over
        if current_balance <= self.settings.min_balance:
            self.state = BotState.DEAD
            logger.critical(
                "DEATH SWITCH ACTIVATED — Balance: $%.2f (min: $%.2f)",
                current_balance, self.settings.min_balance,
            )
            return self.state

        # Emergency — liquidate everything
        if drawdown >= self.settings.drawdown_emergency_threshold:
            if self.state != BotState.EMERGENCY:
                logger.warning(
                    "EMERGENCY MODE — Drawdown %.1f%% >= %.1f%% threshold",
                    drawdown * 100,
                    self.settings.drawdown_emergency_threshold * 100,
                )
            self.state = BotState.EMERGENCY
            return self.state

        # Stopped — no new trades
        if drawdown >= self.settings.drawdown_stop_threshold:
            if self.state not in (BotState.STOPPED, BotState.EMERGENCY):
                logger.warning(
                    "STOPPED MODE — Drawdown %.1f%% >= %.1f%% threshold",
                    drawdown * 100,
                    self.settings.drawdown_stop_threshold * 100,
                )
            self.state = BotState.STOPPED
            return self.state

        # Cautious — reduced bet sizing
        if drawdown >= self.settings.drawdown_reduce_threshold:
            if self.state not in (BotState.CAUTIOUS, BotState.STOPPED, BotState.EMERGENCY):
                logger.info(
                    "CAUTIOUS MODE — Drawdown %.1f%% >= %.1f%% threshold",
                    drawdown * 100,
                    self.settings.drawdown_reduce_threshold * 100,
                )
            self.state = BotState.CAUTIOUS
            return self.state

        # All good — running normally
        self.state = BotState.RUNNING
        return self.state

    def can_trade(self) -> bool:
        """Check if the bot is allowed to open new positions."""
        return self.state in (BotState.RUNNING, BotState.CAUTIOUS)

    def should_liquidate(self) -> bool:
        """Check if we should close all positions."""
        return self.state in (BotState.EMERGENCY, BotState.DEAD)

    def calculate_bet_size(
        self,
        signal: Signal,
        current_balance: float,
        open_positions: int,
    ) -> float:
        """
        Calculate how much to bet using the Kelly Criterion.

        Kelly Formula: f* = (bp - q) / b
        where:
          f* = fraction of bankroll to bet
          b  = odds (payout ratio)
          p  = probability of winning
          q  = 1 - p (probability of losing)

        We use "fractional Kelly" (typically half-Kelly) because:
        1. Full Kelly is too aggressive for imperfect probability estimates
        2. Half-Kelly gives ~75% of the returns with much less risk
        3. Our probability estimates aren't perfect

        Then we apply additional constraints:
        - Never exceed max_bet_fraction of balance
        - Reduce in CAUTIOUS mode
        - Check we have room for more positions
        """
        if not self.can_trade():
            return 0.0

        if open_positions >= self.settings.max_positions:
            logger.info("Max positions (%d) reached", self.settings.max_positions)
            return 0.0

        # Kelly Criterion calculation
        p = signal.estimated_probability
        q = 1.0 - p
        price = signal.market_price

        if price <= 0 or price >= 1:
            return 0.0

        # Odds: if you buy at price, you get 1.0 if you win
        b = (1.0 / price) - 1.0  # net odds

        if b <= 0:
            return 0.0

        kelly_fraction = (b * p - q) / b

        # Skip negative Kelly (no edge)
        if kelly_fraction <= 0:
            return 0.0

        # Half-Kelly for safety
        kelly_fraction *= 0.5

        # Cap at max bet fraction
        bet_fraction = min(kelly_fraction, self.settings.max_bet_fraction)

        # Apply state-based multiplier
        multiplier = self._get_bet_multiplier(current_balance)
        bet_fraction *= multiplier

        # Signal strength adjustment
        strength_factor = {
            SignalStrength.STRONG: 1.0,
            SignalStrength.MEDIUM: 0.7,
            SignalStrength.WEAK: 0.4,
        }
        bet_fraction *= strength_factor[signal.strength]

        # Calculate actual bet amount
        bet_amount = current_balance * bet_fraction

        # Minimum bet ($0.50 to avoid dust trades)
        if bet_amount < 0.50:
            return 0.0

        # Round down to 2 decimals
        bet_amount = math.floor(bet_amount * 100) / 100

        logger.info(
            "Bet sizing: Kelly=%.3f, Multiplier=%.2f, Amount=$%.2f (%.1f%% of $%.2f)",
            kelly_fraction * 2,  # Show full Kelly
            multiplier,
            bet_amount,
            (bet_amount / current_balance) * 100,
            current_balance,
        )

        return bet_amount

    def _get_bet_multiplier(self, current_balance: float) -> float:
        """
        Get the bet size multiplier based on current balance vs starting.

        - Losing → shrink bets (survive longer, recover slower but safer)
        - Winning → grow bets (compound gains)
        - Auto-adjusts smoothly, no sudden jumps
        """
        if self.starting_balance <= 0:
            return 1.0

        balance_ratio = current_balance / self.starting_balance

        if self.state == BotState.CAUTIOUS:
            # In cautious mode: cut to 50% sizing
            return 0.5

        if balance_ratio < 0.7:
            # Losing: linear reduction (at 50% balance → 50% sizing)
            return max(0.3, balance_ratio)

        if balance_ratio > 1.0 + self.settings.profit_increase_threshold:
            # Winning big: gradually increase (cap at 1.5x)
            excess = balance_ratio - 1.0
            return min(1.5, 1.0 + excess * 0.3)

        return 1.0

    def record_trade_result(self, won: bool):
        """Record a trade result for win rate tracking."""
        self.total_trades += 1
        if won:
            self.winning_trades += 1

    @property
    def win_rate(self) -> float:
        if self.total_trades == 0:
            return 0.0
        return self.winning_trades / self.total_trades

    def get_status(
        self, current_balance: float, open_positions: int
    ) -> BotStatus:
        """Get a complete status snapshot."""
        total_pnl = current_balance - self.starting_balance
        pnl_percent = (
            (total_pnl / self.starting_balance) * 100
            if self.starting_balance > 0
            else 0.0
        )
        drawdown = (
            1.0 - (current_balance / self.starting_balance)
            if self.starting_balance > 0
            else 0.0
        )

        return BotStatus(
            state=self.state,
            balance=current_balance,
            starting_balance=self.starting_balance,
            total_pnl=total_pnl,
            total_pnl_percent=pnl_percent,
            open_positions=open_positions,
            total_trades=self.total_trades,
            win_rate=self.win_rate,
            current_drawdown=max(0, drawdown),
            max_drawdown=self.max_drawdown,
            bet_size_multiplier=self._get_bet_multiplier(current_balance),
            uptime_seconds=(datetime.utcnow() - self._start_time).total_seconds(),
            last_scan=None,
        )
