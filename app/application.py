"""Application service layer."""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.backtest import BacktestEngine, BacktestRunResult, WalkForwardBacktestEngine
from app.config import AppSettings, BacktestSettings, get_settings
from app.data import MarketDataProvider
from app.models import EarningsEvent, LongTermFundamentals, ShareholderBenefitEvent, StockPriceSeries, TradingSignal
from app.strategies import (
    StrategyContext,
    StrategyDefinition,
    StrategyId,
    create_strategy_with_settings,
    list_strategy_definitions,
)


class StrategyRunRequest(BaseModel):
    """Validated strategy execution input."""

    model_config = ConfigDict(frozen=True)

    strategy_id: StrategyId
    symbols: list[str]
    start_date: date
    end_date: date

    @field_validator("symbols")
    @classmethod
    def validate_symbols(cls, value: list[str]) -> list[str]:
        """Normalize symbols while preserving order."""
        normalized: list[str] = []
        seen: set[str] = set()
        for raw_symbol in value:
            symbol = raw_symbol.strip().upper()
            if not symbol:
                continue
            if symbol in seen:
                continue
            normalized.append(symbol)
            seen.add(symbol)
        if not normalized:
            raise ValueError("symbols must contain at least one symbol")
        return normalized

    @model_validator(mode="after")
    def validate_date_order(self) -> "StrategyRunRequest":
        """Reject invalid date ranges."""
        if self.start_date > self.end_date:
            raise ValueError("start_date must be earlier than or equal to end_date")
        return self


class StrategyRunResult(BaseModel):
    """Structured strategy execution output."""

    model_config = ConfigDict(frozen=True)

    strategy: StrategyDefinition
    symbols: list[str]
    start_date: date
    end_date: date
    as_of: date
    market_data: list[StockPriceSeries] = Field(default_factory=list)
    signals: list[TradingSignal] = Field(default_factory=list)


class StrategyApplication:
    """Use-case layer coordinating providers, strategies, and backtesting."""

    def __init__(
        self,
        provider: MarketDataProvider,
        settings: AppSettings | None = None,
        backtest_engine: BacktestEngine | None = None,
    ) -> None:
        self.provider = provider
        self.settings = settings or get_settings()
        self.backtest_engine = backtest_engine or WalkForwardBacktestEngine()

    def list_strategy_definitions(self) -> list[StrategyDefinition]:
        """Return all supported strategy definitions."""
        return list_strategy_definitions()

    def get_default_symbols(self) -> list[str]:
        """Return the provider-backed default symbol universe."""
        return self.provider.fetch_default_universe()

    def execute(self, request: StrategyRunRequest) -> StrategyRunResult:
        """Load market data and execute the selected strategy."""
        strategy = create_strategy_with_settings(request.strategy_id, settings=self.settings)
        market_data = self.provider.fetch_price_series(
            symbols=request.symbols,
            start_date=request.start_date,
            end_date=request.end_date,
        )
        as_of = self._resolve_as_of_date(market_data=market_data, requested_end_date=request.end_date)
        context = StrategyContext(
            as_of=as_of,
            earnings_events=self._load_earnings_events(request=request),
            shareholder_benefit_events=self._load_shareholder_benefit_events(request=request),
            fundamentals=self._load_fundamentals(request=request, as_of=as_of),
            fundamentals_as_of=as_of if request.strategy_id is StrategyId.LONG_TERM else None,
            market_regime=self.provider.fetch_market_regime(as_of=as_of),
        )
        signals = strategy.generate_signals(market_data=market_data, context=context)

        return StrategyRunResult(
            strategy=strategy.get_definition(),
            symbols=[series.symbol for series in market_data],
            start_date=request.start_date,
            end_date=request.end_date,
            as_of=as_of,
            market_data=market_data,
            signals=signals,
        )

    def execute_backtest(
        self,
        request: StrategyRunRequest,
        config: BacktestSettings | None = None,
    ) -> BacktestRunResult:
        """Run a walk-forward backtest for the selected strategy."""
        strategy = create_strategy_with_settings(request.strategy_id, settings=self.settings)
        market_data = self.provider.fetch_price_series(
            symbols=request.symbols,
            start_date=request.start_date,
            end_date=request.end_date,
        )
        earnings_events = self._load_earnings_events(request=request)
        shareholder_benefit_events = self._load_shareholder_benefit_events(request=request)

        def build_context(as_of: date) -> StrategyContext:
            """Build a point-in-time context for one backtest date."""
            fundamentals = self._load_fundamentals(request=request, as_of=as_of)
            return StrategyContext(
                as_of=as_of,
                earnings_events=earnings_events,
                shareholder_benefit_events=shareholder_benefit_events,
                fundamentals=fundamentals,
                fundamentals_as_of=as_of if request.strategy_id is StrategyId.LONG_TERM else None,
                market_regime=self.provider.fetch_market_regime(as_of=as_of),
            )

        return self.backtest_engine.run(
            strategy=strategy,
            market_data=market_data,
            config=config or self.settings.backtest,
            context_builder=build_context,
        )

    @staticmethod
    def _resolve_as_of_date(market_data: list[StockPriceSeries], requested_end_date: date) -> date:
        """Resolve the effective as-of date from available bars.

        Assumption: if the requested end date is a non-trading day, strategies should
        evaluate on the latest available bar that does not exceed the requested end date.
        """
        latest_available_dates = [series.latest_bar().trade_date for series in market_data]
        resolved_as_of = min(latest_available_dates)
        if resolved_as_of > requested_end_date:
            raise ValueError("resolved as_of date must not exceed requested_end_date")
        return resolved_as_of

    def _load_earnings_events(self, request: StrategyRunRequest) -> dict[str, list[EarningsEvent]]:
        """Load earnings events only for event-driven strategies that need them."""
        if request.strategy_id is not StrategyId.EARNINGS_MOMENTUM:
            return {}
        return self.provider.fetch_earnings_events(
            symbols=request.symbols,
            start_date=request.start_date,
            end_date=request.end_date,
        )

    def _load_shareholder_benefit_events(
        self,
        request: StrategyRunRequest,
    ) -> dict[str, list[ShareholderBenefitEvent]]:
        """Load shareholder benefit events only for event-driven strategies that need them."""
        if request.strategy_id is not StrategyId.SHAREHOLDER_BENEFIT_DEMAND:
            return {}
        return self.provider.fetch_shareholder_benefit_events(
            symbols=request.symbols,
            start_date=request.start_date,
            end_date=request.end_date,
        )

    def _load_fundamentals(
        self,
        request: StrategyRunRequest,
        as_of: date,
    ) -> dict[str, LongTermFundamentals]:
        """Load fundamentals only for long-term strategies that need them."""
        if request.strategy_id is not StrategyId.LONG_TERM:
            return {}
        return self.provider.fetch_fundamentals(symbols=request.symbols, as_of=as_of)
