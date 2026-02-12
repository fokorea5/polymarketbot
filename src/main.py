"""
Main Bot Loop — the entry point that ties everything together.

This is the "heart" of the bot. It runs continuously:
1. Scan markets for opportunities
2. Generate trading signals
3. Check risk limits
4. Execute trades
5. Monitor positions
6. Update dashboard
7. Sleep, then repeat

Usage:
    python -m src.main
"""

import asyncio
import logging
import signal
import sys
from datetime import datetime
from pathlib import Path

from config.settings import load_settings, Settings
from src.dashboard import Dashboard
from src.database import Database
from src.market_scanner import MarketScanner
from src.models import BotState, TradeStatus
from src.portfolio_tracker import PortfolioTracker
from src.risk_manager import RiskManager
from src.strategy_engine import StrategyEngine
from src.trade_executor import TradeExecutor

# ─── Logging Setup ───────────────────────────────────────
LOG_DIR = Path("logs")
LOG_DIR.mkdir(exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s │ %(levelname)-8s │ %(name)-20s │ %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[
        logging.FileHandler(LOG_DIR / "bot.log"),
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger("polybot")


class PolymarketBot:
    """The main bot orchestrator."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.running = False

        # Initialize all modules
        self.db = Database()
        self.scanner = MarketScanner(settings)
        self.strategy = StrategyEngine(settings)
        self.risk = RiskManager(settings)
        self.executor = TradeExecutor(settings)
        self.portfolio: PortfolioTracker | None = None
        self.dashboard = Dashboard()

    async def start(self):
        """Start all bot components."""
        logger.info("=" * 60)
        logger.info("POLYMARKET BOT STARTING")
        logger.info("=" * 60)
        logger.info("Starting balance: $%.2f", self.settings.starting_balance)
        logger.info("Max bet fraction: %.1f%%", self.settings.max_bet_fraction * 100)
        logger.info("Max positions: %d", self.settings.max_positions)
        logger.info("Scan interval: %ds", self.settings.scan_interval)
        logger.info("=" * 60)

        await self.db.connect()
        await self.scanner.start()
        await self.executor.start()

        self.portfolio = PortfolioTracker(self.settings, self.db, self.scanner)
        self.running = True

        self.dashboard.print_header()
        self.dashboard.print_info("All systems initialized")

    async def stop(self):
        """Gracefully shut down the bot."""
        logger.info("Shutting down bot...")
        self.running = False

        await self.scanner.stop()
        await self.executor.stop()
        await self.db.close()

        logger.info("Bot stopped cleanly")

    async def run(self):
        """Main bot loop."""
        await self.start()

        try:
            while self.running:
                await self._cycle()
                await asyncio.sleep(self.settings.scan_interval)
        except KeyboardInterrupt:
            logger.info("Interrupted by user")
        except Exception as e:
            logger.critical("Fatal error: %s", e, exc_info=True)
        finally:
            await self.stop()

    async def _cycle(self):
        """One complete bot cycle: scan → analyze → trade → monitor."""
        cycle_start = datetime.utcnow()
        logger.info("─── Cycle start ───")

        try:
            # Step 1: Get current balance
            balance = await self.executor.get_balance()
            if balance <= 0:
                # If we can't fetch balance, use starting balance
                # (might be first run or API issue)
                logger.warning("Could not fetch balance, using starting value")
                balance = self.settings.starting_balance

            # Step 2: Update positions
            positions = await self.portfolio.update_positions()
            open_count = len(positions)

            # Step 3: Check risk state
            state = self.risk.update_state(balance, open_count)

            # Step 4: Handle special states
            if state == BotState.DEAD:
                self.dashboard.print_error("DEATH SWITCH — Balance too low. Stopping bot.")
                self.running = False
                return

            if self.risk.should_liquidate():
                self.dashboard.print_warning("EMERGENCY — Cancelling all orders")
                await self.executor.cancel_all_orders()
                # Don't scan for new trades in emergency
                await self._update_dashboard(balance, positions)
                return

            # Step 5: Check for resolved markets
            resolved = await self.portfolio.check_resolved_markets()
            for pos_id in resolved:
                self.dashboard.print_info(f"Market resolved: position {pos_id}")

            # Step 6: Scan for new opportunities (only if allowed)
            if self.risk.can_trade():
                await self._scan_and_trade(balance, open_count)

            # Step 7: Record balance snapshot
            portfolio_summary = await self.portfolio.get_portfolio_summary()
            await self.db.record_balance_snapshot(
                balance=balance,
                total_pnl=portfolio_summary["total_pnl"],
                open_positions=open_count,
            )

            # Step 8: Update dashboard
            positions = await self.portfolio.update_positions()
            await self._update_dashboard(balance, positions)

        except Exception as e:
            logger.error("Cycle error: %s", e, exc_info=True)
            self.dashboard.print_error(f"Cycle error: {e}")

        elapsed = (datetime.utcnow() - cycle_start).total_seconds()
        logger.info("─── Cycle complete (%.1fs) ───", elapsed)

    async def _scan_and_trade(self, balance: float, open_count: int):
        """Scan markets and execute any good trades found."""
        # Fetch all active markets
        markets = await self.scanner.fetch_active_markets()
        markets = self.scanner.filter_markets(markets)

        if not markets:
            self.dashboard.print_info("No markets passed filters")
            return

        self.dashboard.print_info(f"Analyzing {len(markets)} markets...")

        all_signals = []

        for market in markets:
            # Skip if we already have a position in this market
            existing = await self.db.get_position_by_market(market.id)
            if existing:
                continue

            # Fetch order books
            yes_book = await self.scanner.fetch_order_book(market.yes_token_id)
            no_book = await self.scanner.fetch_order_book(market.no_token_id)

            # Generate signals
            signals = await self.strategy.analyze_market(market, yes_book, no_book)
            all_signals.extend(signals)

        if not all_signals:
            self.dashboard.print_info("No trading signals found")
            return

        # Rank signals — best opportunities first
        ranked = self.strategy.rank_signals(all_signals)

        self.dashboard.print_info(
            f"Found {len(ranked)} signals, processing top opportunities..."
        )

        # Execute top signals (limited by risk manager)
        trades_made = 0
        for sig in ranked:
            if not self.risk.can_trade():
                break

            # Recalculate how many positions we have
            current_positions = len(await self.db.get_open_positions())

            # Get bet size from risk manager
            bet_size = self.risk.calculate_bet_size(sig, balance, current_positions)
            if bet_size <= 0:
                continue

            self.dashboard.print_signal(
                f"{sig.outcome.value} on '{sig.market.question[:40]}' "
                f"— edge: {sig.edge:.1%}, bet: ${bet_size:.2f}"
            )

            # Execute the trade
            trade = await self.executor.execute_signal(sig, bet_size)
            if trade and trade.status != TradeStatus.FAILED:
                await self.db.record_trade(trade)
                await self.portfolio.open_position_from_trade(trade, sig)
                balance -= trade.cost
                trades_made += 1

                self.dashboard.print_trade(
                    f"Placed ${trade.cost:.2f} on {trade.outcome.value} "
                    f"@ ${trade.price:.4f}"
                )
            elif trade:
                await self.db.record_trade(trade)
                self.dashboard.print_warning(f"Trade failed: {trade.signal_reason}")

            # Don't spam the API
            await asyncio.sleep(1)

        if trades_made > 0:
            self.dashboard.print_info(f"Made {trades_made} new trades this cycle")

    async def _update_dashboard(
        self,
        balance: float,
        positions: list,
    ):
        """Refresh the terminal dashboard."""
        status = self.risk.get_status(balance, len(positions))
        status.last_scan = datetime.utcnow()

        recent_trades = await self.db.get_trades(limit=10)

        self.dashboard.print_status(status, positions, recent_trades)


# ─── Entry Point ──────────────────────────────────────────

async def main():
    """Entry point for the bot."""
    try:
        settings = load_settings()
    except Exception as e:
        print(f"\nConfiguration error: {e}")
        print("Make sure you have a .env file with all required settings.")
        print("Copy .env.example to .env and fill in your values.\n")
        sys.exit(1)

    bot = PolymarketBot(settings)

    # Handle Ctrl+C gracefully
    loop = asyncio.get_event_loop()

    def shutdown(sig, frame):
        logger.info("Received signal %s, shutting down...", sig)
        bot.running = False

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)

    await bot.run()


if __name__ == "__main__":
    asyncio.run(main())
