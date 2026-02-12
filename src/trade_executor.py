"""
Trade Executor — places and manages orders on Polymarket.

This module handles the actual interaction with Polymarket's
CLOB (Central Limit Order Book) API to:
1. Place buy/sell orders
2. Check order status
3. Cancel orders
4. Get wallet balance

Uses the py-clob-client SDK for authenticated operations.
"""

import logging
import uuid
from datetime import datetime

from py_clob_client.client import ClobClient
from py_clob_client.clob_types import OrderArgs, OrderType
from py_clob_client.order_builder.constants import BUY, SELL

from config.settings import Settings
from src.models import (
    Outcome,
    Position,
    Side,
    Signal,
    Trade,
    TradeStatus,
)

logger = logging.getLogger(__name__)


class TradeExecutor:
    """Executes trades on Polymarket via the CLOB API."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self._client: ClobClient | None = None

    async def start(self):
        """Initialize the CLOB client with credentials."""
        self._client = ClobClient(
            self.settings.clob_api_url,
            key=self.settings.polymarket_api_key,
            chain_id=137,  # Polygon mainnet
            funder=self.settings.private_key,
            signature_type=2,  # POLY_GNOSIS_SAFE
            creds={
                "apiKey": self.settings.polymarket_api_key,
                "secret": self.settings.polymarket_api_secret,
                "passphrase": self.settings.polymarket_api_passphrase,
            },
        )
        logger.info("Trade executor started (Polygon mainnet)")

    async def stop(self):
        logger.info("Trade executor stopped")

    async def get_balance(self) -> float:
        """Get current USDC balance on Polymarket."""
        try:
            # The CLOB client provides a method to check allowances/balance
            # For actual balance, we query the contract
            balance_info = self._client.get_balance_allowance(
                # USDC contract on Polygon
                asset_type=0  # Collateral (USDC)
            )
            # Balance is in USDC with 6 decimals
            balance = float(balance_info.get("balance", "0")) / 1e6
            return balance
        except Exception as e:
            logger.error("Failed to get balance: %s", e)
            return 0.0

    async def execute_signal(
        self,
        signal: Signal,
        bet_amount: float,
    ) -> Trade | None:
        """
        Execute a trading signal by placing an order.

        This is a LIMIT order at the current market price.
        We use limit orders (not market orders) because:
        1. We control the exact price we pay
        2. No slippage surprises
        3. If the price moves against us before fill, order just doesn't fill
        """
        try:
            # Determine which token to buy
            if signal.outcome == Outcome.YES:
                token_id = signal.market.yes_token_id
            else:
                token_id = signal.market.no_token_id

            # Calculate size (number of shares)
            price = signal.market_price
            if price <= 0:
                logger.warning("Invalid price %.4f for %s", price, signal.market.question)
                return None

            size = bet_amount / price

            # Map our Side to CLOB side
            clob_side = BUY if signal.side == Side.BUY else SELL

            # Build and place the order
            order_args = OrderArgs(
                price=round(price, 2),
                size=round(size, 2),
                side=clob_side,
                token_id=token_id,
            )

            logger.info(
                "Placing order: %s %s %.2f shares @ $%.4f ($%.2f) — %s",
                signal.side.value,
                signal.outcome.value,
                size,
                price,
                bet_amount,
                signal.market.question[:50],
            )

            signed_order = self._client.create_order(order_args)
            result = self._client.post_order(signed_order, OrderType.GTC)

            order_id = result.get("orderID", "")
            success = result.get("success", False)

            trade = Trade(
                id=str(uuid.uuid4())[:8],
                market_id=signal.market.id,
                market_question=signal.market.question,
                token_id=token_id,
                outcome=signal.outcome,
                side=signal.side,
                price=price,
                size=size,
                cost=bet_amount,
                status=TradeStatus.PENDING if success else TradeStatus.FAILED,
                order_id=order_id,
                signal_reason=signal.reason,
                timestamp=datetime.utcnow(),
            )

            if success:
                logger.info("Order placed: %s (order_id=%s)", trade.id, order_id)
            else:
                logger.warning(
                    "Order failed: %s — %s",
                    trade.id,
                    result.get("errorMsg", "unknown error"),
                )

            return trade

        except Exception as e:
            logger.error("Trade execution error: %s", e)
            return Trade(
                id=str(uuid.uuid4())[:8],
                market_id=signal.market.id,
                market_question=signal.market.question,
                token_id="",
                outcome=signal.outcome,
                side=signal.side,
                price=signal.market_price,
                size=0,
                cost=0,
                status=TradeStatus.FAILED,
                signal_reason=f"Error: {e}",
                timestamp=datetime.utcnow(),
            )

    async def check_order_status(self, order_id: str) -> dict:
        """Check the fill status of an order."""
        try:
            order = self._client.get_order(order_id)
            return {
                "order_id": order_id,
                "status": order.get("status", "UNKNOWN"),
                "filled_size": float(order.get("size_matched", 0)),
                "original_size": float(order.get("original_size", 0)),
            }
        except Exception as e:
            logger.error("Failed to check order %s: %s", order_id, e)
            return {"order_id": order_id, "status": "ERROR"}

    async def cancel_order(self, order_id: str) -> bool:
        """Cancel an open order."""
        try:
            result = self._client.cancel(order_id)
            cancelled = result.get("canceled", False) if isinstance(result, dict) else False
            if cancelled:
                logger.info("Order cancelled: %s", order_id)
            return cancelled
        except Exception as e:
            logger.error("Failed to cancel order %s: %s", order_id, e)
            return False

    async def cancel_all_orders(self) -> int:
        """Cancel all open orders. Used in emergency mode."""
        try:
            result = self._client.cancel_all()
            count = len(result) if isinstance(result, list) else 0
            logger.warning("Cancelled all orders (%d)", count)
            return count
        except Exception as e:
            logger.error("Failed to cancel all orders: %s", e)
            return 0

    async def get_open_orders(self) -> list[dict]:
        """Get all currently open (unfilled) orders."""
        try:
            orders = self._client.get_orders()
            return orders if isinstance(orders, list) else []
        except Exception as e:
            logger.error("Failed to get open orders: %s", e)
            return []
