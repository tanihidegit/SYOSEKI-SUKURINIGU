"""Base strategy abstractions."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from datetime import date
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, PositiveInt

from app.models import (
    EarningsEvent,
    LongTermFundamentals,
    MarketRegime,
    ShareholderBenefitEvent,
    SignalAction,
    StockPriceSeries,
    TradingSignal,
)


class StrategyId(str, Enum):
    """Supported strategy identifiers."""

    NEW_HIGH_BREAKOUT = "new_high_breakout"
    SHAREHOLDER_BENEFIT_DEMAND = "shareholder_benefit_demand"
    EARNINGS_MOMENTUM = "earnings_momentum"
    LONG_TERM = "long_term"


class StrategyContext(BaseModel):
    """Execution context shared across strategies."""

    model_config = ConfigDict(frozen=True)

    as_of: date
    earnings_events: dict[str, list[EarningsEvent]] = Field(default_factory=dict)
    shareholder_benefit_events: dict[str, list[ShareholderBenefitEvent]] = Field(default_factory=dict)
    fundamentals: dict[str, LongTermFundamentals] = Field(default_factory=dict)
    fundamentals_as_of: date | None = None
    market_regime: MarketRegime = MarketRegime.NEUTRAL


class StrategyDefinition(BaseModel):
    """Metadata used by the UI and application layer."""

    model_config = ConfigDict(frozen=True)

    strategy_id: StrategyId
    display_name: str
    description: str
    required_lookback_days: PositiveInt = Field(default=1)


class BaseStrategy(ABC):
    """Base class for strategy engines."""

    strategy_id: StrategyId
    display_name: str
    description: str
    required_lookback_days: int = 1

    def get_definition(self) -> StrategyDefinition:
        """Return strategy metadata."""
        return StrategyDefinition(
            strategy_id=self.strategy_id,
            display_name=self.display_name,
            description=self.description,
            required_lookback_days=self.required_lookback_days,
        )

    def generate_signals(
        self,
        market_data: Sequence[StockPriceSeries],
        context: StrategyContext,
    ) -> list[TradingSignal]:
        """Validate inputs and delegate signal generation to the concrete strategy."""
        self._validate_market_data(market_data=market_data, context=context)
        return self._generate_signals(market_data=market_data, context=context)

    @abstractmethod
    def _generate_signals(
        self,
        market_data: Sequence[StockPriceSeries],
        context: StrategyContext,
    ) -> list[TradingSignal]:
        """Generate structured signals."""

    def _validate_market_data(
        self,
        market_data: Sequence[StockPriceSeries],
        context: StrategyContext,
    ) -> None:
        """Validate strategy inputs."""
        if not market_data:
            raise ValueError("market_data must not be empty")

        for series in market_data:
            if len(series.bars) < self.required_lookback_days:
                raise ValueError(
                    f"{self.strategy_id.value} requires at least {self.required_lookback_days} bars for {series.symbol}"
                )
            series.slice_until(context.as_of)

    def _build_placeholder_signal(
        self,
        series: StockPriceSeries,
        context: StrategyContext,
        reason: str,
    ) -> TradingSignal:
        """Build a structured HOLD signal for scaffold verification."""
        latest_bar = series.slice_until(context.as_of).latest_bar()
        return TradingSignal(
            strategy_id=self.strategy_id.value,
            symbol=series.symbol,
            action=SignalAction.HOLD,
            as_of=latest_bar.trade_date,
            price=latest_bar.close,
            confidence=0.0,
            reason=reason,
            metadata={
                "placeholder": True,
                "bar_count": len(series.bars),
                "assumption": "Strategy-specific rules are intentionally omitted in this scaffold phase.",
            },
        )
