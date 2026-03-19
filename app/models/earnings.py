"""Earnings event models for event-driven strategies."""

from __future__ import annotations

from datetime import date
from enum import Enum

from pydantic import BaseModel, ConfigDict, NonNegativeFloat, field_validator


class GuidanceRevision(str, Enum):
    """Supported guidance revision directions."""

    UPWARD = "upward"
    DOWNWARD = "downward"
    UNCHANGED = "unchanged"


class FinancialSnapshot(BaseModel):
    """Financial metrics snapshot used for forecasts and expectations."""

    model_config = ConfigDict(frozen=True)

    sales: NonNegativeFloat | None = None
    operating_profit: float | None = None
    ordinary_profit: float | None = None
    net_profit: float | None = None


class EarningsEvent(BaseModel):
    """Structured earnings event payload."""

    model_config = ConfigDict(frozen=True)

    symbol: str
    earnings_date: date
    sales: NonNegativeFloat
    operating_profit: float
    ordinary_profit: float
    net_profit: float
    full_year_guidance_revision: GuidanceRevision
    company_forecast: FinancialSnapshot | None = None
    market_expectation: FinancialSnapshot | None = None
    prior_year_actual: FinancialSnapshot | None = None

    @field_validator("symbol")
    @classmethod
    def validate_symbol(cls, value: str) -> str:
        """Normalize the symbol format."""
        normalized = value.strip().upper()
        if not normalized:
            raise ValueError("symbol must not be empty")
        return normalized
