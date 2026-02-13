"""
Bot configuration loaded from environment variables.

All settings are loaded from .env file or environment variables.
Pydantic validates the values automatically — if something's wrong,
you get a clear error message instead of a silent failure.
"""

from pydantic_settings import BaseSettings
from pydantic import Field, field_validator


class Settings(BaseSettings):
    """All bot configuration in one place."""

    # --- Polymarket API ---
    polymarket_api_key: str = Field(description="Polymarket API key")
    polymarket_api_secret: str = Field(description="Polymarket API secret")
    polymarket_api_passphrase: str = Field(description="Polymarket API passphrase")

    # --- Wallet ---
    private_key: str = Field(description="Polygon wallet private key")

    @field_validator("polymarket_api_key", "polymarket_api_secret", "polymarket_api_passphrase")
    @classmethod
    def reject_placeholder_creds(cls, v: str, info) -> str:
        """Reject placeholder values that ship with .env.example."""
        placeholders = {"your_api_key_here", "your_api_secret_here", "your_passphrase_here"}
        cleaned = v.strip().strip("'\"").strip()
        if cleaned in placeholders or not cleaned:
            name = info.field_name.upper()
            raise ValueError(
                f"{name} is still set to a placeholder. "
                f"Please update it in .env with your real Polymarket credentials."
            )
        return cleaned

    @field_validator("private_key")
    @classmethod
    def clean_private_key(cls, v: str) -> str:
        """Strip BOM, quotes, whitespace and validate hex format."""
        # Remove BOM (Windows Notepad UTF-8 with BOM)
        v = v.lstrip("\ufeff")
        # Remove surrounding quotes and whitespace
        v = v.strip().strip("'\"").strip()
        # Ensure 0x prefix
        raw = v.removeprefix("0x").removeprefix("0X")
        if not raw:
            raise ValueError(
                "PRIVATE_KEY is empty. Please set your wallet private key in .env"
            )
        # Validate hex characters
        try:
            int(raw, 16)
        except ValueError:
            raise ValueError(
                f"PRIVATE_KEY contains non-hex characters. "
                f"It must be a 64-character hex string (with optional 0x prefix). "
                f"Check .env for hidden characters, quotes, or BOM encoding."
            )
        if len(raw) != 64:
            raise ValueError(
                f"PRIVATE_KEY must be 64 hex characters (got {len(raw)}). "
                f"Check that you copied the full key."
            )
        return "0x" + raw

    # --- Bot Settings ---
    starting_balance: float = Field(default=100.0, description="Starting balance in USDC")
    min_balance: float = Field(default=1.0, description="Death switch threshold in USDC")
    scan_interval: int = Field(default=60, description="Market scan interval in seconds")

    # --- Risk Management ---
    max_bet_fraction: float = Field(
        default=0.05,
        ge=0.001,
        le=0.25,
        description="Max fraction of balance per bet (0.05 = 5%)",
    )
    max_positions: int = Field(
        default=10,
        ge=1,
        le=50,
        description="Maximum simultaneous open positions",
    )

    # --- Strategy Thresholds ---
    min_edge: float = Field(
        default=0.05,
        description="Minimum edge (probability difference) to enter a trade",
    )
    min_liquidity: float = Field(
        default=500.0,
        description="Minimum market liquidity in USDC to consider",
    )
    min_volume: float = Field(
        default=1000.0,
        description="Minimum 24h volume to consider a market",
    )

    # --- Auto-Adjust Thresholds ---
    drawdown_reduce_threshold: float = Field(
        default=0.30,
        description="Balance drawdown % to reduce bet size (0.30 = 30%)",
    )
    drawdown_stop_threshold: float = Field(
        default=0.50,
        description="Balance drawdown % to stop new bets (0.50 = 50%)",
    )
    drawdown_emergency_threshold: float = Field(
        default=0.80,
        description="Balance drawdown % to liquidate all (0.80 = 80%)",
    )
    profit_increase_threshold: float = Field(
        default=0.50,
        description="Balance profit % to increase bet size (0.50 = 50%)",
    )

    # --- Environment ---
    environment: str = Field(default="mainnet", description="mainnet or testnet")
    log_level: str = Field(default="INFO", description="Logging level")

    # --- Polymarket Endpoints ---
    @property
    def clob_api_url(self) -> str:
        return "https://clob.polymarket.com"

    @property
    def gamma_api_url(self) -> str:
        """Gamma API for market data."""
        return "https://gamma-api.polymarket.com"

    model_config = {
        "env_file": ".env",
        "env_file_encoding": "utf-8",
        "case_sensitive": False,
    }


def load_settings() -> Settings:
    """Load and validate settings from environment."""
    return Settings()
