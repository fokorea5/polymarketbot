"""
Dashboard — real-time terminal display of bot status.

Uses the Rich library to create a beautiful, auto-updating
terminal dashboard that shows:
- Bot state and balance
- Open positions with P&L
- Recent trades
- Risk management status
"""

import logging
from datetime import datetime, timedelta

from rich.console import Console
from rich.layout import Layout
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from src.models import BotState, BotStatus, Position, Trade, TradeStatus

logger = logging.getLogger(__name__)

console = Console()


class Dashboard:
    """Terminal dashboard for monitoring the bot."""

    def __init__(self):
        self._live: Live | None = None

    def print_header(self):
        """Print the bot startup banner."""
        console.print()
        console.print(
            Panel(
                "[bold white]POLYMARKET TRADING BOT[/bold white]\n"
                "[dim]Automated prediction market trading[/dim]",
                border_style="cyan",
                padding=(1, 4),
            )
        )
        console.print()

    def print_status(
        self,
        status: BotStatus,
        positions: list[Position],
        recent_trades: list[Trade],
    ):
        """Print a full status update to the terminal."""
        console.clear()
        self.print_header()

        # Status panel
        console.print(self._build_status_panel(status))
        console.print()

        # Positions table
        if positions:
            console.print(self._build_positions_table(positions))
            console.print()

        # Recent trades
        if recent_trades:
            console.print(self._build_trades_table(recent_trades[:10]))
            console.print()

        # Footer
        console.print(
            f"[dim]Last scan: {status.last_scan.strftime('%H:%M:%S') if status.last_scan else 'N/A'}"
            f" | Next scan in {_format_duration(60)}[/dim]"
        )

    def _build_status_panel(self, status: BotStatus) -> Panel:
        """Build the main status panel."""
        state_colors = {
            BotState.RUNNING: "green",
            BotState.CAUTIOUS: "yellow",
            BotState.STOPPED: "red",
            BotState.EMERGENCY: "bold red",
            BotState.DEAD: "bold white on red",
        }
        state_color = state_colors.get(status.state, "white")

        pnl_color = "green" if status.total_pnl >= 0 else "red"
        pnl_sign = "+" if status.total_pnl >= 0 else ""

        lines = [
            f"State:       [{state_color}]{status.state.value}[/{state_color}]",
            f"Balance:     [bold]${status.balance:.2f}[/bold] "
            f"(started: ${status.starting_balance:.2f})",
            f"P&L:         [{pnl_color}]{pnl_sign}${status.total_pnl:.2f} "
            f"({pnl_sign}{status.total_pnl_percent:.1f}%)[/{pnl_color}]",
            f"Positions:   {status.open_positions}",
            f"Trades:      {status.total_trades} "
            f"(win rate: {status.win_rate*100:.0f}%)" if status.total_trades > 0
            else f"Trades:      {status.total_trades}",
            f"Drawdown:    {status.current_drawdown*100:.1f}% "
            f"(max: {status.max_drawdown*100:.1f}%)",
            f"Bet sizing:  {status.bet_size_multiplier:.2f}x",
            f"Uptime:      {_format_duration(status.uptime_seconds)}",
        ]

        return Panel(
            "\n".join(lines),
            title="[bold cyan]Bot Status[/bold cyan]",
            border_style="cyan",
        )

    def _build_positions_table(self, positions: list[Position]) -> Table:
        """Build the open positions table."""
        table = Table(
            title="Open Positions",
            border_style="blue",
            show_header=True,
            header_style="bold blue",
        )
        table.add_column("ID", style="dim", width=8)
        table.add_column("Market", max_width=40)
        table.add_column("Side", width=5)
        table.add_column("Entry", justify="right", width=8)
        table.add_column("Current", justify="right", width=8)
        table.add_column("Size", justify="right", width=8)
        table.add_column("P&L", justify="right", width=12)

        for pos in positions:
            pnl_color = "green" if pos.unrealized_pnl >= 0 else "red"
            pnl_sign = "+" if pos.unrealized_pnl >= 0 else ""

            table.add_row(
                pos.id,
                pos.market_question[:40],
                pos.outcome.value,
                f"${pos.entry_price:.4f}",
                f"${pos.current_price:.4f}",
                f"{pos.size:.1f}",
                f"[{pnl_color}]{pnl_sign}${pos.unrealized_pnl:.2f}[/{pnl_color}]",
            )

        return table

    def _build_trades_table(self, trades: list[Trade]) -> Table:
        """Build the recent trades table."""
        table = Table(
            title="Recent Trades",
            border_style="magenta",
            show_header=True,
            header_style="bold magenta",
        )
        table.add_column("Time", width=10)
        table.add_column("Market", max_width=35)
        table.add_column("Action", width=10)
        table.add_column("Price", justify="right", width=8)
        table.add_column("Cost", justify="right", width=8)
        table.add_column("Status", width=10)
        table.add_column("Reason", max_width=30)

        status_colors = {
            TradeStatus.FILLED: "green",
            TradeStatus.PENDING: "yellow",
            TradeStatus.PARTIAL: "yellow",
            TradeStatus.CANCELLED: "dim",
            TradeStatus.FAILED: "red",
        }

        for trade in trades:
            status_color = status_colors.get(trade.status, "white")
            table.add_row(
                trade.timestamp.strftime("%H:%M:%S"),
                trade.market_question[:35],
                f"{trade.side.value} {trade.outcome.value}",
                f"${trade.price:.4f}",
                f"${trade.cost:.2f}",
                f"[{status_color}]{trade.status.value}[/{status_color}]",
                trade.signal_reason[:30],
            )

        return table

    def print_signal(self, signal_info: str):
        """Print a trading signal notification."""
        console.print(f"  [cyan]SIGNAL[/cyan] {signal_info}")

    def print_trade(self, trade_info: str):
        """Print a trade execution notification."""
        console.print(f"  [green]TRADE[/green]  {trade_info}")

    def print_warning(self, warning: str):
        """Print a warning message."""
        console.print(f"  [yellow]WARN[/yellow]   {warning}")

    def print_error(self, error: str):
        """Print an error message."""
        console.print(f"  [red]ERROR[/red]  {error}")

    def print_info(self, info: str):
        """Print an info message."""
        console.print(f"  [dim]INFO[/dim]   {info}")


def _format_duration(seconds: float) -> str:
    """Format seconds into a human-readable duration."""
    td = timedelta(seconds=int(seconds))
    hours, remainder = divmod(td.seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    if td.days > 0:
        return f"{td.days}d {hours}h {minutes}m"
    if hours > 0:
        return f"{hours}h {minutes}m {secs}s"
    if minutes > 0:
        return f"{minutes}m {secs}s"
    return f"{secs}s"
