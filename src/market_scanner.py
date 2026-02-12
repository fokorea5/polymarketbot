"""
Market Scanner — scans Polymarket for active markets.

This module talks to Polymarket's Gamma API and CLOB API to:
1. Fetch all active markets
2. Filter by liquidity and volume
3. Get order book data for analysis
4. Package everything into clean Market objects
"""

import logging
from datetime import datetime

import httpx

from config.settings import Settings
from src.models import Market, OrderBook, OrderBookLevel

logger = logging.getLogger(__name__)


class MarketScanner:
    """Scans Polymarket for tradeable markets."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.gamma_url = settings.gamma_api_url
        self.clob_url = settings.clob_api_url
        self._client: httpx.AsyncClient | None = None

    async def start(self):
        self._client = httpx.AsyncClient(timeout=30.0)
        logger.info("Market scanner started")

    async def stop(self):
        if self._client:
            await self._client.aclose()
        logger.info("Market scanner stopped")

    async def fetch_active_markets(self) -> list[Market]:
        """
        Fetch all active, tradeable markets from Polymarket.

        Uses the Gamma API which provides enriched market data
        including volume, liquidity, and pricing.
        """
        markets = []
        offset = 0
        limit = 100

        while True:
            try:
                resp = await self._client.get(
                    f"{self.gamma_url}/markets",
                    params={
                        "active": "true",
                        "closed": "false",
                        "limit": limit,
                        "offset": offset,
                    },
                )
                resp.raise_for_status()
                data = resp.json()

                if not data:
                    break

                for item in data:
                    market = self._parse_market(item)
                    if market:
                        markets.append(market)

                if len(data) < limit:
                    break
                offset += limit

            except httpx.HTTPError as e:
                logger.error("Failed to fetch markets at offset %d: %s", offset, e)
                break

        logger.info("Fetched %d active markets", len(markets))
        return markets

    async def fetch_order_book(self, token_id: str) -> OrderBook:
        """
        Fetch the order book for a specific token.

        The order book shows all buy/sell orders at different prices.
        We use this to:
        - Calculate the real mid-price
        - Detect liquidity imbalances
        - Estimate slippage for our order sizes
        """
        try:
            resp = await self._client.get(
                f"{self.clob_url}/book",
                params={"token_id": token_id},
            )
            resp.raise_for_status()
            data = resp.json()

            bids = [
                OrderBookLevel(price=float(b["price"]), size=float(b["size"]))
                for b in data.get("bids", [])
            ]
            asks = [
                OrderBookLevel(price=float(a["price"]), size=float(a["size"]))
                for a in data.get("asks", [])
            ]

            # Sort: bids highest first, asks lowest first
            bids.sort(key=lambda x: x.price, reverse=True)
            asks.sort(key=lambda x: x.price)

            return OrderBook(token_id=token_id, bids=bids, asks=asks)

        except httpx.HTTPError as e:
            logger.warning("Failed to fetch order book for %s: %s", token_id, e)
            return OrderBook(token_id=token_id)

    async def fetch_market_by_id(self, market_id: str) -> Market | None:
        """Fetch a single market by its condition ID or slug."""
        try:
            resp = await self._client.get(
                f"{self.gamma_url}/markets/{market_id}"
            )
            resp.raise_for_status()
            return self._parse_market(resp.json())
        except httpx.HTTPError as e:
            logger.error("Failed to fetch market %s: %s", market_id, e)
            return None

    def filter_markets(self, markets: list[Market]) -> list[Market]:
        """
        Filter markets to only those worth analyzing.

        We skip markets that are:
        - Too illiquid (can't get in/out easily)
        - Too low volume (nobody trading)
        - Already near 0 or 1 (no edge possible)
        - Not active
        """
        filtered = []
        for m in markets:
            if not m.active:
                continue
            if m.liquidity < self.settings.min_liquidity:
                continue
            if m.volume_24h < self.settings.min_volume:
                continue
            # Skip markets where price is already extreme (>95% or <5%)
            if m.yes_price > 0.95 or m.yes_price < 0.05:
                continue
            filtered.append(m)

        logger.info(
            "Filtered %d → %d markets (min liquidity=$%.0f, min volume=$%.0f)",
            len(markets), len(filtered),
            self.settings.min_liquidity, self.settings.min_volume,
        )
        return filtered

    def _parse_market(self, data: dict) -> Market | None:
        """Parse raw API data into a Market object."""
        try:
            # Polymarket markets have CLOB token IDs for YES and NO
            tokens = data.get("clobTokenIds", [])
            if not tokens or len(tokens) < 2:
                # Some markets are categories, not tradeable
                return None

            outcomes_prices = data.get("outcomePrices", [])
            yes_price = float(outcomes_prices[0]) if outcomes_prices else 0.5
            no_price = float(outcomes_prices[1]) if len(outcomes_prices) > 1 else 1 - yes_price

            return Market(
                id=data.get("id", ""),
                condition_id=data.get("conditionId", data.get("id", "")),
                question=data.get("question", "Unknown"),
                slug=data.get("slug", ""),
                yes_token_id=tokens[0],
                no_token_id=tokens[1],
                yes_price=yes_price,
                no_price=no_price,
                volume_24h=float(data.get("volume24hr", 0) or 0),
                liquidity=float(data.get("liquidity", 0) or 0),
                end_date=data.get("endDate", ""),
                active=data.get("active", False),
                category=data.get("category", ""),
                description=data.get("description", ""),
            )
        except (KeyError, ValueError, IndexError) as e:
            logger.debug("Failed to parse market: %s", e)
            return None
