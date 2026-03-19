"""Domain models shared across strategies, data providers, and UI."""

from __future__ import annotations

from datetime import date
from enum import Enum
from typing import TypeAlias

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, PositiveFloat, field_validator, model_validator


ScalarValue: TypeAlias = str | int | float | bool | None


class SignalAction(str, Enum):
    """Supported trading signal actions."""

    BUY = "BUY"
    BUY_CANDIDATE = "BUY_CANDIDATE"
    EXCLUDE = "EXCLUDE"
    SELL = "SELL"
    SELL_REVIEW = "SELL_REVIEW"
    HOLD = "HOLD"
    WATCH = "WATCH"


class StockMeta(BaseModel):
    """Basic security metadata."""

    model_config = ConfigDict(frozen=True)

    symbol: str
    name: str
    market: str = "TSE"
    currency: str = "JPY"

    @field_validator("symbol")
    @classmethod
    def validate_symbol(cls, value: str) -> str:
        """Normalize the symbol format."""
        normalized = value.strip().upper()
        if not normalized:
            raise ValueError("symbol must not be empty")
        return normalized

    @field_validator("name", "market", "currency")
    @classmethod
    def validate_non_empty_text(cls, value: str) -> str:
        """Reject blank text values."""
        normalized = value.strip()
        if not normalized:
            raise ValueError("text fields must not be empty")
        return normalized


class PriceBar(BaseModel):
    """One daily OHLCV bar."""

    model_config = ConfigDict(frozen=True)

    trade_date: date
    open: PositiveFloat
    high: PositiveFloat
    low: PositiveFloat
    close: PositiveFloat
    volume: NonNegativeInt

    @model_validator(mode="after")
    def validate_price_range(self) -> "PriceBar":
        """Ensure OHLC values are internally consistent."""
        if self.high < max(self.open, self.close):
            raise ValueError("high must be greater than or equal to open/close")
        if self.low > min(self.open, self.close):
            raise ValueError("low must be less than or equal to open/close")
        if self.low > self.high:
            raise ValueError("low must not exceed high")
        return self


class StockPriceSeries(BaseModel):
    """Chronological daily price series for a single security."""

    model_config = ConfigDict(frozen=True)

    meta: StockMeta
    bars: list[PriceBar]

    @field_validator("bars")
    @classmethod
    def validate_bars_present(cls, value: list[PriceBar]) -> list[PriceBar]:
        """Reject empty time series."""
        if not value:
            raise ValueError("bars must not be empty")
        return value

    @model_validator(mode="after")
    def validate_chronological_order(self) -> "StockPriceSeries":
        """Ensure dates are sorted and unique."""
        dates = [bar.trade_date for bar in self.bars]
        if dates != sorted(dates):
            raise ValueError("bars must be sorted by trade_date")
        if len(dates) != len(set(dates)):
            raise ValueError("bars must not contain duplicate trade_date values")
        return self

    @property
    def symbol(self) -> str:
        """Convenience access to the symbol."""
        return self.meta.symbol

    def latest_bar(self) -> PriceBar:
        """Return the most recent bar."""
        return self.bars[-1]

    def slice_until(self, as_of: date) -> "StockPriceSeries":
        """Return a new series containing bars up to and including the given date."""
        sliced_bars = [bar for bar in self.bars if bar.trade_date <= as_of]
        if not sliced_bars:
            raise ValueError(f"no bars available for {self.symbol} on or before {as_of.isoformat()}")
        return self.model_copy(update={"bars": sliced_bars})

    def to_frame(self) -> pd.DataFrame:
        """Convert the series to a pandas DataFrame indexed by trade date."""
        frame = pd.DataFrame(
            [
                {
                    "trade_date": bar.trade_date,
                    "open": bar.open,
                    "high": bar.high,
                    "low": bar.low,
                    "close": bar.close,
                    "volume": bar.volume,
                }
                for bar in self.bars
            ]
        )
        frame["trade_date"] = pd.to_datetime(frame["trade_date"])
        return frame.set_index("trade_date")


class TradingSignal(BaseModel):
    """Structured strategy output."""

    model_config = ConfigDict(frozen=True)

    strategy_id: str
    symbol: str
    action: SignalAction
    as_of: date
    reason: str
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    price: PositiveFloat | None = None
    metadata: dict[str, ScalarValue] = Field(default_factory=dict)

    @field_validator("strategy_id", "symbol", "reason")
    @classmethod
    def validate_non_empty_fields(cls, value: str) -> str:
        """Reject blank signal fields."""
        normalized = value.strip()
        if not normalized:
            raise ValueError("signal text fields must not be empty")
        return normalized
