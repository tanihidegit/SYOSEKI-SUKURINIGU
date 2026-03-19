"""Fundamentals models for long-term candidate extraction strategies."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, NonNegativeFloat, PositiveFloat, field_validator


class LongTermFundamentals(BaseModel):
    """Structured fundamentals payload for long-term strategy evaluation."""

    model_config = ConfigDict(frozen=True, populate_by_name=True)

    symbol: str
    market_cap: NonNegativeFloat
    years_since_listing: NonNegativeFloat
    per: PositiveFloat | None = Field(default=None, alias="PER", serialization_alias="PER")
    sales_growth: float
    profit_growth: float
    theme_tags: list[str]
    ir_activity: bool = Field(alias="IR_activity", serialization_alias="IR_activity")
    exhibit_presence: bool
    company_quarterly_report_score: float

    @field_validator("symbol")
    @classmethod
    def validate_symbol(cls, value: str) -> str:
        """Normalize the symbol format."""
        normalized = value.strip().upper()
        if not normalized:
            raise ValueError("symbol must not be empty")
        return normalized

    @field_validator("theme_tags")
    @classmethod
    def validate_theme_tags(cls, value: list[str]) -> list[str]:
        """Normalize and deduplicate theme tags."""
        normalized: list[str] = []
        seen: set[str] = set()
        for tag in value:
            cleaned = tag.strip()
            if not cleaned or cleaned in seen:
                continue
            seen.add(cleaned)
            normalized.append(cleaned)
        return normalized

    @field_validator("company_quarterly_report_score")
    @classmethod
    def validate_report_score(cls, value: float) -> float:
        """Validate the report score range.

        Assumption: report score is normalized to a 0-100 scale so it can be tuned later without
        binding the strategy to one external scoring vendor.
        """
        if not 0.0 <= value <= 100.0:
            raise ValueError("company_quarterly_report_score must be between 0 and 100")
        return value
