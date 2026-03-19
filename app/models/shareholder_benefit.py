"""Shareholder benefit event models for event-driven strategies."""

from __future__ import annotations

from datetime import date
from enum import Enum

from pydantic import BaseModel, ConfigDict, NonNegativeFloat, PositiveInt, field_validator


class MarketRegime(str, Enum):
    """Simplified market regime used by demand-driven strategies."""

    CORRECTION = "correction"
    NEUTRAL = "neutral"
    RISK_ON = "risk_on"


class PreExRightsPricePoint(BaseModel):
    """Historical price point used around ex-rights demand analysis."""

    model_config = ConfigDict(frozen=True)

    trade_date: date
    close: NonNegativeFloat


class HistoricalBenefitRecord(BaseModel):
    """Historical shareholder benefit record."""

    model_config = ConfigDict(frozen=True)

    ex_rights_date: date
    benefit_details: str
    minimum_shares: PositiveInt

    @field_validator("benefit_details")
    @classmethod
    def validate_benefit_details(cls, value: str) -> str:
        """Reject blank benefit descriptions."""
        normalized = value.strip()
        if not normalized:
            raise ValueError("benefit_details must not be empty")
        return normalized


class ShareholderBenefitEvent(BaseModel):
    """Structured shareholder benefit event payload."""

    model_config = ConfigDict(frozen=True)

    symbol: str
    ex_rights_date: date
    benefit_details: str
    minimum_shares: PositiveInt
    historical_benefit_records: list[HistoricalBenefitRecord]
    pre_ex_rights_price_history: list[PreExRightsPricePoint]

    @field_validator("symbol")
    @classmethod
    def validate_symbol(cls, value: str) -> str:
        """Normalize the symbol format."""
        normalized = value.strip().upper()
        if not normalized:
            raise ValueError("symbol must not be empty")
        return normalized

    @field_validator("benefit_details")
    @classmethod
    def validate_benefit_details(cls, value: str) -> str:
        """Reject blank benefit descriptions."""
        normalized = value.strip()
        if not normalized:
            raise ValueError("benefit_details must not be empty")
        return normalized

    @field_validator("historical_benefit_records", "pre_ex_rights_price_history")
    @classmethod
    def validate_non_empty_lists(cls, value: list[object]) -> list[object]:
        """Ensure lists are not empty for local verification."""
        if not value:
            raise ValueError("event history lists must not be empty")
        return value
