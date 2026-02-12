"""
Strategy Engine — the brain that decides what to trade.

This module analyzes markets and generates trading signals.
It looks for "mispriced" markets where the actual probability
differs significantly from the market price.

Strategies implemented:
1. Liquidity Imbalance — order book is lopsided
2. Near-Expiry Value — market close to resolution but price hasn't caught up
3. Price Dislocation — sudden price move creating a reversion opportunity
4. Cross-Market Arbitrage — related markets with inconsistent pricing
"""

import logging
import math
from datetime import datetime, timezone

from config.settings import Settings
from src.models import (
    Market,
    OrderBook,
    Outcome,
    Side,
    Signal,
    SignalStrength,
)

logger = logging.getLogger(__name__)


class StrategyEngine:
    """Analyzes markets and generates trading signals."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.min_edge = settings.min_edge

    async def analyze_market(
        self,
        market: Market,
        yes_book: OrderBook,
        no_book: OrderBook,
    ) -> list[Signal]:
        """
        Run all strategies on a single market.
        Returns a list of signals (could be empty if no opportunity found).
        """
        signals: list[Signal] = []

        # Strategy 1: Liquidity imbalance
        sig = self._check_liquidity_imbalance(market, yes_book, no_book)
        if sig:
            signals.append(sig)

        # Strategy 2: Near-expiry value
        sig = self._check_near_expiry(market)
        if sig:
            signals.append(sig)

        # Strategy 3: Price dislocation (spread-based)
        sig = self._check_price_dislocation(market, yes_book, no_book)
        if sig:
            signals.append(sig)

        # Strategy 4: Probability bound check (YES + NO should = ~1.00)
        sig = self._check_probability_bounds(market)
        if sig:
            signals.append(sig)

        return signals

    def _check_liquidity_imbalance(
        self,
        market: Market,
        yes_book: OrderBook,
        no_book: OrderBook,
    ) -> Signal | None:
        """
        Strategy: Liquidity Imbalance Detection

        If the buy-side (bids) is much heavier than the sell-side (asks),
        it suggests buying pressure that hasn't moved the price yet.
        This means the "true" price is likely higher than current.

        Example:
        - YES bids total: $5000, YES asks total: $1000
        - Ratio: 5:1 → strong buying pressure → YES is underpriced
        """
        if not yes_book.bids or not yes_book.asks:
            return None

        bid_depth = sum(b.size * b.price for b in yes_book.bids[:5])
        ask_depth = sum(a.size * a.price for a in yes_book.asks[:5])

        if ask_depth == 0 or bid_depth == 0:
            return None

        imbalance_ratio = bid_depth / ask_depth

        # Strong buy pressure on YES side
        if imbalance_ratio > 2.5:
            edge = min(0.15, (imbalance_ratio - 2.5) * 0.03)
            if edge >= self.min_edge:
                estimated_prob = min(0.95, market.yes_price + edge)
                strength = (
                    SignalStrength.STRONG if imbalance_ratio > 4
                    else SignalStrength.MEDIUM
                )
                return Signal(
                    market=market,
                    outcome=Outcome.YES,
                    side=Side.BUY,
                    estimated_probability=estimated_prob,
                    market_price=market.yes_price,
                    edge=edge,
                    strength=strength,
                    reason=f"Liquidity imbalance: bid/ask ratio {imbalance_ratio:.1f}:1",
                )

        # Strong buy pressure on NO side (inverse)
        inverse_ratio = ask_depth / bid_depth
        if inverse_ratio > 2.5:
            edge = min(0.15, (inverse_ratio - 2.5) * 0.03)
            if edge >= self.min_edge:
                estimated_prob = min(0.95, market.no_price + edge)
                strength = (
                    SignalStrength.STRONG if inverse_ratio > 4
                    else SignalStrength.MEDIUM
                )
                return Signal(
                    market=market,
                    outcome=Outcome.NO,
                    side=Side.BUY,
                    estimated_probability=estimated_prob,
                    market_price=market.no_price,
                    edge=edge,
                    strength=strength,
                    reason=f"Inverse liquidity imbalance: ask/bid ratio {inverse_ratio:.1f}:1",
                )

        return None

    def _check_near_expiry(self, market: Market) -> Signal | None:
        """
        Strategy: Near-Expiry Value

        Markets about to resolve often have prices that haven't fully
        converged to 0 or 1. If a market ends in < 24 hours and the
        price is "almost there but not quite", there's free money.

        Example:
        - Market: "Will BTC be above $50k on Jan 1?" ends in 2 hours
        - BTC is at $52k, but YES is only $0.88
        - Very likely to resolve YES → buy at $0.88, get $1.00
        """
        if not market.end_date:
            return None

        try:
            end_dt = datetime.fromisoformat(market.end_date.replace("Z", "+00:00"))
            now = datetime.now(timezone.utc)
            hours_remaining = (end_dt - now).total_seconds() / 3600

            if hours_remaining <= 0 or hours_remaining > 48:
                return None
        except (ValueError, TypeError):
            return None

        # Look for prices that are "almost resolved" but not quite
        # The closer to expiry, the more confident we can be
        time_factor = max(0.5, 1.0 - (hours_remaining / 48))

        # Check YES side: price is high but not 1.0
        if market.yes_price > 0.80 and market.yes_price < 0.95:
            edge = (1.0 - market.yes_price) * time_factor * 0.6
            if edge >= self.min_edge:
                return Signal(
                    market=market,
                    outcome=Outcome.YES,
                    side=Side.BUY,
                    estimated_probability=min(0.98, market.yes_price + edge),
                    market_price=market.yes_price,
                    edge=edge,
                    strength=SignalStrength.MEDIUM,
                    reason=f"Near expiry ({hours_remaining:.0f}h left), YES at {market.yes_price:.2f}",
                )

        # Check NO side: same logic
        if market.no_price > 0.80 and market.no_price < 0.95:
            edge = (1.0 - market.no_price) * time_factor * 0.6
            if edge >= self.min_edge:
                return Signal(
                    market=market,
                    outcome=Outcome.NO,
                    side=Side.BUY,
                    estimated_probability=min(0.98, market.no_price + edge),
                    market_price=market.no_price,
                    edge=edge,
                    strength=SignalStrength.MEDIUM,
                    reason=f"Near expiry ({hours_remaining:.0f}h left), NO at {market.no_price:.2f}",
                )

        return None

    def _check_price_dislocation(
        self,
        market: Market,
        yes_book: OrderBook,
        no_book: OrderBook,
    ) -> Signal | None:
        """
        Strategy: Price Dislocation (Wide Spread)

        When the bid-ask spread is unusually wide, it means the market
        is temporarily dislocated. We can buy at the bid side (cheaper)
        and expect the spread to tighten back to normal.

        Example:
        - YES bid: $0.45, YES ask: $0.55 → spread = $0.10
        - Normal spread for this market: $0.02
        - Buy at $0.46 → expect price to settle around $0.50
        """
        if not yes_book.bids or not yes_book.asks:
            return None

        spread = yes_book.spread

        # Wide spread = opportunity (but also risk)
        if spread > 0.08:
            mid = yes_book.mid_price
            # If we can buy below mid, that's edge
            best_ask = yes_book.asks[0].price
            edge = mid - best_ask + (spread * 0.2)

            if edge >= self.min_edge and edge > 0:
                return Signal(
                    market=market,
                    outcome=Outcome.YES,
                    side=Side.BUY,
                    estimated_probability=mid + (spread * 0.1),
                    market_price=best_ask,
                    edge=edge,
                    strength=SignalStrength.WEAK,
                    reason=f"Wide spread dislocation: spread={spread:.3f}, mid={mid:.3f}",
                )

        return None

    def _check_probability_bounds(self, market: Market) -> Signal | None:
        """
        Strategy: Probability Bound Violation

        In a binary market, YES + NO should equal ~1.00 (accounting for fees).
        If YES + NO < 0.97, both are "cheap" — buy the underpriced side.
        If YES + NO > 1.03, both are "expensive" — this is rare and usually
        means data lag.

        Example:
        - YES = $0.45, NO = $0.48 → Total = $0.93
        - Gap of $0.07 → one or both sides are underpriced
        """
        total = market.yes_price + market.no_price

        # Both sides underpriced — the cheaper side has more upside
        if total < 0.95:
            gap = 1.0 - total
            # Buy the side that's more likely (higher priced)
            if market.yes_price >= market.no_price:
                outcome = Outcome.YES
                price = market.yes_price
            else:
                outcome = Outcome.NO
                price = market.no_price

            edge = gap * 0.5  # Conservative: assume we capture half the gap
            if edge >= self.min_edge:
                return Signal(
                    market=market,
                    outcome=outcome,
                    side=Side.BUY,
                    estimated_probability=price + edge,
                    market_price=price,
                    edge=edge,
                    strength=SignalStrength.MEDIUM,
                    reason=f"Probability bound violation: YES+NO={total:.3f} (gap={gap:.3f})",
                )

        return None

    def rank_signals(self, signals: list[Signal]) -> list[Signal]:
        """
        Rank signals by expected value and strength.
        Best opportunities first.
        """
        def score(s: Signal) -> float:
            strength_multiplier = {
                SignalStrength.STRONG: 3.0,
                SignalStrength.MEDIUM: 2.0,
                SignalStrength.WEAK: 1.0,
            }
            return s.edge * strength_multiplier[s.strength]

        return sorted(signals, key=score, reverse=True)
