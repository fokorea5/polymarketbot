"""
Portfolio Tracker — tracks all positions and calculates P&L.

This module:
1. Keeps track of open positions and their current value
2. Updates prices from the market
3. Calculates realized and unrealized P&L
4. Detects when markets resolve (positions automatically close)
"""

import logging
from datetime import datetime

from config.settings import Settings
from src.database import Database
from src.market_scanner import MarketScanner
from src.models import Outcome, Position, Signal, Trade, TradeStatus

logger = logging.getLogger(__name__)


class PortfolioTracker:
    """Tracks portfolio positions and P&L."""

    def __init__(
        self,
        settings: Settings,
        database: Database,
        scanner: MarketScanner,
    ):
        self.settings = settings
        self.db = database
        self.scanner = scanner
        self._realized_pnl = 0.0

    async def open_position_from_trade(self, trade: Trade, signal: Signal) -> Position:
        """Create a new position from a filled trade."""
        position = Position(
            id=trade.id,
            market_id=trade.market_id,
            market_question=trade.market_question,
            token_id=trade.token_id,
            outcome=trade.outcome,
            entry_price=trade.price,
            size=trade.size,
            cost_basis=trade.cost,
            current_price=trade.price,
            unrealized_pnl=0.0,
            opened_at=trade.timestamp,
        )
        await self.db.open_position(position)
        logger.info(
            "Position opened: %s — %s %s @ $%.4f (cost $%.2f)",
            position.id,
            position.outcome.value,
            position.market_question[:40],
            position.entry_price,
            position.cost_basis,
        )
        return position

    async def update_positions(self) -> list[Position]:
        """
        Update all open positions with current market prices.
        Returns the updated list of positions.
        """
        positions = await self.db.get_open_positions()
        if not positions:
            return []

        for pos in positions:
            try:
                # Fetch current price from order book
                book = await self.scanner.fetch_order_book(pos.token_id)
                current_price = book.mid_price

                # Calculate unrealized P&L
                # If we bought at 0.40 and current is 0.55:
                # PnL = (0.55 - 0.40) * shares
                pnl = (current_price - pos.entry_price) * pos.size

                pos.current_price = current_price
                pos.unrealized_pnl = pnl

                await self.db.update_position_price(pos.id, current_price, pnl)

            except Exception as e:
                logger.warning(
                    "Failed to update position %s: %s", pos.id, e
                )

        return positions

    async def close_position(self, position_id: str, exit_price: float = 0.0):
        """
        Close a position (market resolved or we sold).
        Calculates and records realized P&L.
        """
        positions = await self.db.get_open_positions()
        position = next((p for p in positions if p.id == position_id), None)
        if not position:
            logger.warning("Position %s not found", position_id)
            return

        if exit_price > 0:
            realized_pnl = (exit_price - position.entry_price) * position.size
        else:
            realized_pnl = position.unrealized_pnl

        self._realized_pnl += realized_pnl
        await self.db.close_position(position_id, realized_pnl)

        emoji = "+" if realized_pnl >= 0 else ""
        logger.info(
            "Position closed: %s — %s$%.2f (%s)",
            position_id,
            emoji,
            realized_pnl,
            position.market_question[:40],
        )

    async def check_resolved_markets(self) -> list[str]:
        """
        Check if any of our open positions are in resolved markets.
        If a market resolved, close the position with the result.
        Returns list of closed position IDs.
        """
        positions = await self.db.get_open_positions()
        closed_ids = []

        for pos in positions:
            try:
                market = await self.scanner.fetch_market_by_id(pos.market_id)
                if not market or market.active:
                    continue

                # Market is no longer active → it resolved
                # Determine if our position won or lost
                if pos.outcome == Outcome.YES:
                    exit_price = market.yes_price
                else:
                    exit_price = market.no_price

                # If price is ~1.0 or ~0.0, market has resolved
                if exit_price > 0.95:
                    # Our side won!
                    exit_price = 1.0
                elif exit_price < 0.05:
                    # Our side lost
                    exit_price = 0.0
                else:
                    # Market still settling, skip
                    continue

                await self.close_position(pos.id, exit_price)
                closed_ids.append(pos.id)

            except Exception as e:
                logger.warning("Error checking resolution for %s: %s", pos.id, e)

        return closed_ids

    async def get_portfolio_summary(self) -> dict:
        """Get a summary of the current portfolio."""
        positions = await self.db.get_open_positions()
        total_cost = sum(p.cost_basis for p in positions)
        total_value = sum(p.current_value for p in positions)
        total_unrealized = sum(p.unrealized_pnl for p in positions)

        return {
            "open_positions": len(positions),
            "total_cost_basis": total_cost,
            "total_current_value": total_value,
            "total_unrealized_pnl": total_unrealized,
            "realized_pnl": self._realized_pnl,
            "total_pnl": self._realized_pnl + total_unrealized,
            "positions": positions,
        }

    @property
    def realized_pnl(self) -> float:
        return self._realized_pnl
