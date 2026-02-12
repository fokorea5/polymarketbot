"""
Database module — stores all trade history and positions.

Uses SQLite because:
- Zero configuration needed
- Perfect for a single-bot setup
- Data persists across restarts
- Easy to inspect with any SQLite browser
"""

import json
import logging
import uuid
from datetime import datetime

import aiosqlite

from src.models import Outcome, Position, Side, Trade, TradeStatus

logger = logging.getLogger(__name__)

DB_PATH = "data/bot.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS trades (
    id TEXT PRIMARY KEY,
    market_id TEXT NOT NULL,
    market_question TEXT NOT NULL,
    token_id TEXT NOT NULL,
    outcome TEXT NOT NULL,
    side TEXT NOT NULL,
    price REAL NOT NULL,
    size REAL NOT NULL,
    cost REAL NOT NULL,
    status TEXT NOT NULL,
    order_id TEXT DEFAULT '',
    signal_reason TEXT DEFAULT '',
    timestamp TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS positions (
    id TEXT PRIMARY KEY,
    market_id TEXT NOT NULL,
    market_question TEXT NOT NULL,
    token_id TEXT NOT NULL,
    outcome TEXT NOT NULL,
    entry_price REAL NOT NULL,
    size REAL NOT NULL,
    cost_basis REAL NOT NULL,
    current_price REAL DEFAULT 0,
    unrealized_pnl REAL DEFAULT 0,
    opened_at TEXT NOT NULL,
    closed_at TEXT DEFAULT NULL,
    is_open INTEGER DEFAULT 1
);

CREATE TABLE IF NOT EXISTS balance_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    balance REAL NOT NULL,
    total_pnl REAL NOT NULL,
    open_positions INTEGER NOT NULL,
    timestamp TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS bot_state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_trades_market ON trades(market_id);
CREATE INDEX IF NOT EXISTS idx_trades_timestamp ON trades(timestamp);
CREATE INDEX IF NOT EXISTS idx_positions_open ON positions(is_open);
CREATE INDEX IF NOT EXISTS idx_positions_market ON positions(market_id);
CREATE INDEX IF NOT EXISTS idx_snapshots_time ON balance_snapshots(timestamp);
"""


class Database:
    """Async SQLite database for the bot."""

    def __init__(self, db_path: str = DB_PATH):
        self.db_path = db_path
        self._db: aiosqlite.Connection | None = None

    async def connect(self):
        """Connect and initialize the database."""
        import os
        os.makedirs(os.path.dirname(self.db_path) or ".", exist_ok=True)

        self._db = await aiosqlite.connect(self.db_path)
        self._db.row_factory = aiosqlite.Row
        await self._db.executescript(SCHEMA)
        await self._db.commit()
        logger.info("Database connected: %s", self.db_path)

    async def close(self):
        if self._db:
            await self._db.close()
            logger.info("Database closed")

    # --- Trades ---

    async def record_trade(self, trade: Trade) -> str:
        """Save a trade to the database."""
        if not trade.id:
            trade.id = str(uuid.uuid4())[:8]

        await self._db.execute(
            """INSERT INTO trades (id, market_id, market_question, token_id,
               outcome, side, price, size, cost, status, order_id,
               signal_reason, timestamp)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                trade.id, trade.market_id, trade.market_question,
                trade.token_id, trade.outcome.value, trade.side.value,
                trade.price, trade.size, trade.cost, trade.status.value,
                trade.order_id, trade.signal_reason,
                trade.timestamp.isoformat(),
            ),
        )
        await self._db.commit()
        return trade.id

    async def get_trades(self, limit: int = 50) -> list[Trade]:
        """Get recent trades."""
        cursor = await self._db.execute(
            "SELECT * FROM trades ORDER BY timestamp DESC LIMIT ?", (limit,)
        )
        rows = await cursor.fetchall()
        return [self._row_to_trade(row) for row in rows]

    async def get_trade_stats(self) -> dict:
        """Get overall trade statistics."""
        cursor = await self._db.execute(
            "SELECT COUNT(*) as total, "
            "SUM(CASE WHEN status = 'FILLED' THEN 1 ELSE 0 END) as filled "
            "FROM trades"
        )
        row = await cursor.fetchone()
        total = row["total"] or 0
        filled = row["filled"] or 0
        return {"total": total, "filled": filled}

    # --- Positions ---

    async def open_position(self, position: Position) -> str:
        """Record a new open position."""
        if not position.id:
            position.id = str(uuid.uuid4())[:8]

        await self._db.execute(
            """INSERT INTO positions (id, market_id, market_question, token_id,
               outcome, entry_price, size, cost_basis, current_price,
               unrealized_pnl, opened_at, is_open)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)""",
            (
                position.id, position.market_id, position.market_question,
                position.token_id, position.outcome.value,
                position.entry_price, position.size, position.cost_basis,
                position.current_price, position.unrealized_pnl,
                position.opened_at.isoformat(),
            ),
        )
        await self._db.commit()
        return position.id

    async def close_position(self, position_id: str, final_pnl: float = 0.0):
        """Mark a position as closed."""
        await self._db.execute(
            """UPDATE positions SET is_open = 0, closed_at = ?,
               unrealized_pnl = ? WHERE id = ?""",
            (datetime.utcnow().isoformat(), final_pnl, position_id),
        )
        await self._db.commit()

    async def get_open_positions(self) -> list[Position]:
        """Get all currently open positions."""
        cursor = await self._db.execute(
            "SELECT * FROM positions WHERE is_open = 1 ORDER BY opened_at DESC"
        )
        rows = await cursor.fetchall()
        return [self._row_to_position(row) for row in rows]

    async def update_position_price(
        self, position_id: str, current_price: float, unrealized_pnl: float
    ):
        """Update a position's current price and PnL."""
        await self._db.execute(
            "UPDATE positions SET current_price = ?, unrealized_pnl = ? WHERE id = ?",
            (current_price, unrealized_pnl, position_id),
        )
        await self._db.commit()

    async def get_position_by_market(self, market_id: str) -> Position | None:
        """Check if we already have an open position in a market."""
        cursor = await self._db.execute(
            "SELECT * FROM positions WHERE market_id = ? AND is_open = 1",
            (market_id,),
        )
        row = await cursor.fetchone()
        return self._row_to_position(row) if row else None

    # --- Balance Snapshots ---

    async def record_balance_snapshot(
        self, balance: float, total_pnl: float, open_positions: int
    ):
        """Record a balance snapshot for tracking over time."""
        await self._db.execute(
            "INSERT INTO balance_snapshots (balance, total_pnl, open_positions, timestamp) "
            "VALUES (?, ?, ?, ?)",
            (balance, total_pnl, open_positions, datetime.utcnow().isoformat()),
        )
        await self._db.commit()

    async def get_balance_history(self, limit: int = 100) -> list[dict]:
        """Get balance history for charting."""
        cursor = await self._db.execute(
            "SELECT * FROM balance_snapshots ORDER BY timestamp DESC LIMIT ?",
            (limit,),
        )
        rows = await cursor.fetchall()
        return [dict(row) for row in rows]

    # --- Bot State ---

    async def save_state(self, key: str, value: str):
        """Save a bot state key-value pair."""
        await self._db.execute(
            "INSERT OR REPLACE INTO bot_state (key, value, updated_at) VALUES (?, ?, ?)",
            (key, value, datetime.utcnow().isoformat()),
        )
        await self._db.commit()

    async def get_state(self, key: str) -> str | None:
        """Get a bot state value."""
        cursor = await self._db.execute(
            "SELECT value FROM bot_state WHERE key = ?", (key,)
        )
        row = await cursor.fetchone()
        return row["value"] if row else None

    # --- Helpers ---

    @staticmethod
    def _row_to_trade(row) -> Trade:
        return Trade(
            id=row["id"],
            market_id=row["market_id"],
            market_question=row["market_question"],
            token_id=row["token_id"],
            outcome=Outcome(row["outcome"]),
            side=Side(row["side"]),
            price=row["price"],
            size=row["size"],
            cost=row["cost"],
            status=TradeStatus(row["status"]),
            order_id=row["order_id"],
            signal_reason=row["signal_reason"],
            timestamp=datetime.fromisoformat(row["timestamp"]),
        )

    @staticmethod
    def _row_to_position(row) -> Position:
        return Position(
            id=row["id"],
            market_id=row["market_id"],
            market_question=row["market_question"],
            token_id=row["token_id"],
            outcome=Outcome(row["outcome"]),
            entry_price=row["entry_price"],
            size=row["size"],
            cost_basis=row["cost_basis"],
            current_price=row["current_price"],
            unrealized_pnl=row["unrealized_pnl"],
            opened_at=datetime.fromisoformat(row["opened_at"]),
        )
