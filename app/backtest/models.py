"""Structured models for backtest configuration, trades, and performance."""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel, ConfigDict, Field, NonNegativeFloat, PositiveFloat, PositiveInt

from app.models import TradingSignal


class BacktestTrade(BaseModel):
    """One completed backtest trade."""

    model_config = ConfigDict(frozen=True)

    symbol: str
    entry_signal_date: date
    entry_fill_date: date
    entry_price: PositiveFloat
    exit_signal_date: date
    exit_fill_date: date
    exit_price: PositiveFloat
    quantity: PositiveFloat
    holding_days: PositiveInt
    gross_profit: float
    return_pct: float
    entry_reason: str
    exit_reason: str
    forced_exit: bool = False


class EquityPoint(BaseModel):
    """One point on the backtest equity curve."""

    model_config = ConfigDict(frozen=True)

    trade_date: date
    cash: NonNegativeFloat
    market_value: NonNegativeFloat
    total_equity: NonNegativeFloat
    drawdown: NonNegativeFloat


class BacktestPerformance(BaseModel):
    """Aggregated backtest performance metrics."""

    model_config = ConfigDict(frozen=True)

    starting_capital: PositiveFloat
    ending_capital: NonNegativeFloat
    total_return: float
    win_rate: float = Field(ge=0.0, le=1.0)
    profit_factor: float
    average_gain: float
    average_loss: float
    max_drawdown: float = Field(ge=0.0, le=1.0)
    cagr: float
    total_trades: int = Field(ge=0)
    winning_trades: int = Field(ge=0)
    losing_trades: int = Field(ge=0)


class BacktestRunResult(BaseModel):
    """Structured backtest output for future UI rendering."""

    model_config = ConfigDict(frozen=True)

    strategy_id: str
    start_date: date
    end_date: date
    evaluated_dates: list[date]
    signals: list[TradingSignal] = Field(default_factory=list)
    trades: list[BacktestTrade] = Field(default_factory=list)
    equity_curve: list[EquityPoint] = Field(default_factory=list)
    performance: BacktestPerformance
    evaluation_count: PositiveInt
