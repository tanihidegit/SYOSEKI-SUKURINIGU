"""Application settings."""

from __future__ import annotations

from datetime import date, timedelta
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, NonNegativeFloat, PositiveFloat, PositiveInt, field_validator, model_validator


class StopRuleMode(str, Enum):
    """Supported stop-loss rule modes."""

    PERCENT = "percent"


class TakeProfitRuleMode(str, Enum):
    """Supported take-profit rule modes."""

    FIXED = "fixed"
    TRAILING = "trailing"
    FAILED_BREAKOUT = "failed_breakout"


class EntryRuleSettings(BaseModel):
    """Configurable thresholds for entry filtering."""

    model_config = ConfigDict(frozen=True)

    require_ytd_confirmation: bool = False
    use_volume_spike_filter: bool = False
    volume_spike_multiplier: PositiveFloat = 1.2


class StopRuleSettings(BaseModel):
    """Parameterized stop-loss configuration."""

    model_config = ConfigDict(frozen=True)

    mode: StopRuleMode = StopRuleMode.PERCENT
    stop_loss_pct: PositiveFloat = 0.08


class TrailingStopSettings(BaseModel):
    """Trailing stop configuration."""

    model_config = ConfigDict(frozen=True)

    enabled: bool = True
    trailing_stop_pct: PositiveFloat = 0.1
    activation_profit_pct: NonNegativeFloat = 0.0


class TakeProfitRuleSettings(BaseModel):
    """Configurable take-profit behavior."""

    model_config = ConfigDict(frozen=True)

    mode: TakeProfitRuleMode = TakeProfitRuleMode.TRAILING
    fixed_profit_pct: PositiveFloat = 0.2
    failed_breakout_grace_days: PositiveInt = 10
    trailing: TrailingStopSettings = Field(default_factory=TrailingStopSettings)


class NewHighBreakoutSettings(BaseModel):
    """Configurable thresholds for the new high breakout strategy."""

    model_config = ConfigDict(frozen=True)

    lookback_days_52w: PositiveInt = 252
    volume_average_window: PositiveInt = 20
    entry_rule: EntryRuleSettings = Field(default_factory=EntryRuleSettings)
    stop_rule: StopRuleSettings = Field(default_factory=StopRuleSettings)
    take_profit_rule: TakeProfitRuleSettings = Field(default_factory=TakeProfitRuleSettings)

    @model_validator(mode="after")
    def validate_windows(self) -> "NewHighBreakoutSettings":
        """Ensure configured windows are internally consistent."""
        if self.volume_average_window >= self.lookback_days_52w:
            raise ValueError("volume_average_window must be smaller than lookback_days_52w")
        return self


class EarningsMomentumSettings(BaseModel):
    """Configurable thresholds for the earnings momentum strategy."""

    model_config = ConfigDict(frozen=True)

    max_entry_business_days_after_event: PositiveInt = 3
    sales_surprise_threshold_pct: NonNegativeFloat = 0.05
    profit_surprise_threshold_pct: NonNegativeFloat = 0.1
    year_over_year_growth_threshold_pct: NonNegativeFloat = 0.05
    buy_candidate_min_conditions: PositiveInt = 2
    watch_min_conditions: PositiveInt = 1
    exclude_price_jump_pct: PositiveFloat = 0.12
    price_take_profit_pct: PositiveFloat = 0.15
    time_exit_business_days: PositiveInt = 20
    review_day_offsets: tuple[int, ...] = (20, 63, 126, 189, 252)

    @model_validator(mode="after")
    def validate_condition_thresholds(self) -> "EarningsMomentumSettings":
        """Ensure condition thresholds are internally consistent."""
        if self.watch_min_conditions > self.buy_candidate_min_conditions:
            raise ValueError("watch_min_conditions must be less than or equal to buy_candidate_min_conditions")
        if any(offset <= 0 for offset in self.review_day_offsets):
            raise ValueError("review_day_offsets must contain positive integers")
        if tuple(sorted(self.review_day_offsets)) != self.review_day_offsets:
            raise ValueError("review_day_offsets must be sorted in ascending order")
        return self


class ShareholderBenefitDemandSettings(BaseModel):
    """Configurable thresholds for the shareholder benefit demand strategy."""

    model_config = ConfigDict(frozen=True)

    watch_window_min_days_before_ex_rights: PositiveInt = 90
    watch_window_max_days_before_ex_rights: PositiveInt = 180
    sell_window_min_days_before_ex_rights: PositiveInt = 14
    sell_window_max_days_before_ex_rights: PositiveInt = 30
    price_pullback_threshold_pct: PositiveFloat = 0.08
    early_sell_rise_threshold_pct: PositiveFloat = 0.15
    correction_regime_required_for_buy: bool = True

    @model_validator(mode="after")
    def validate_windows(self) -> "ShareholderBenefitDemandSettings":
        """Ensure configured windows are internally consistent."""
        if self.watch_window_min_days_before_ex_rights >= self.watch_window_max_days_before_ex_rights:
            raise ValueError("watch window min must be smaller than watch window max")
        if self.sell_window_min_days_before_ex_rights >= self.sell_window_max_days_before_ex_rights:
            raise ValueError("sell window min must be smaller than sell window max")
        if self.sell_window_max_days_before_ex_rights >= self.watch_window_min_days_before_ex_rights:
            raise ValueError("sell window must end before the watch window begins")
        return self


class LongTermInvestmentSettings(BaseModel):
    """Configurable thresholds for the long-term investment strategy."""

    model_config = ConfigDict(frozen=True)

    target_market_cap_min: PositiveFloat = 5_000_000_000.0
    target_market_cap_max: PositiveFloat = 30_000_000_000.0
    target_listing_years_min: PositiveFloat = 1.0
    target_listing_years_max: PositiveFloat = 5.0
    target_per_min: PositiveFloat = 10.0
    target_per_max: PositiveFloat = 39.9
    minimum_sales_growth: float = 0.10
    minimum_profit_growth: float = 0.12
    buy_candidate_min_score: PositiveInt = 6
    watch_min_score: PositiveInt = 4
    hold_min_score: PositiveInt = 3
    quarterly_report_score_min: float = 60.0
    double_candidate_sales_growth: float = 0.18
    double_candidate_profit_growth: float = 0.20
    sell_review_per_threshold: PositiveFloat = 45.0
    sell_review_market_cap_threshold: PositiveFloat = 50_000_000_000.0
    sell_review_growth_floor: float = -0.05
    sell_review_quarterly_report_score_threshold: float = 45.0

    @model_validator(mode="after")
    def validate_thresholds(self) -> "LongTermInvestmentSettings":
        """Ensure configured thresholds are internally consistent."""
        if self.target_market_cap_min >= self.target_market_cap_max:
            raise ValueError("target_market_cap_min must be smaller than target_market_cap_max")
        if self.target_listing_years_min >= self.target_listing_years_max:
            raise ValueError("target_listing_years_min must be smaller than target_listing_years_max")
        if self.target_per_min >= self.target_per_max:
            raise ValueError("target_per_min must be smaller than target_per_max")
        if self.hold_min_score > self.watch_min_score or self.watch_min_score > self.buy_candidate_min_score:
            raise ValueError("score thresholds must satisfy hold <= watch <= buy_candidate")
        if not 0.0 <= self.quarterly_report_score_min <= 100.0:
            raise ValueError("quarterly_report_score_min must be between 0 and 100")
        if not 0.0 <= self.sell_review_quarterly_report_score_threshold <= 100.0:
            raise ValueError("sell_review_quarterly_report_score_threshold must be between 0 and 100")
        if self.sell_review_quarterly_report_score_threshold > self.quarterly_report_score_min:
            raise ValueError(
                "sell_review_quarterly_report_score_threshold must not exceed quarterly_report_score_min"
            )
        return self


class BacktestSettings(BaseModel):
    """Configurable settings for single-strategy backtests."""

    model_config = ConfigDict(frozen=True)

    initial_capital: PositiveFloat = 1_000_000.0
    position_size: PositiveFloat = 0.2
    max_positions: PositiveInt = 5
    stop_loss: PositiveFloat | None = 0.08
    take_profit: PositiveFloat | None = 0.20

    @model_validator(mode="after")
    def validate_thresholds(self) -> "BacktestSettings":
        """Ensure backtest settings are internally consistent."""
        if self.position_size > 1.0:
            raise ValueError("position_size must be less than or equal to 1.0")
        return self


class AppSettings(BaseModel):
    """Static application settings for the scaffold implementation."""

    model_config = ConfigDict(frozen=True)

    app_name: str = "Japanese Equity Strategy Workbench"
    default_symbols: tuple[str, ...] = ("7203", "6758", "9432", "8591")
    default_lookback_days: PositiveInt = 252
    default_start_date: date = Field(default_factory=lambda: date.today() - timedelta(days=400))
    new_high_breakout: NewHighBreakoutSettings = Field(default_factory=NewHighBreakoutSettings)
    earnings_momentum: EarningsMomentumSettings = Field(default_factory=EarningsMomentumSettings)
    shareholder_benefit_demand: ShareholderBenefitDemandSettings = Field(default_factory=ShareholderBenefitDemandSettings)
    long_term_investment: LongTermInvestmentSettings = Field(default_factory=LongTermInvestmentSettings)
    backtest: BacktestSettings = Field(default_factory=BacktestSettings)

    @field_validator("default_symbols")
    @classmethod
    def validate_default_symbols(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        """Ensure the default universe is non-empty and normalized."""
        normalized = tuple(symbol.strip() for symbol in value if symbol.strip())
        if not normalized:
            raise ValueError("default_symbols must contain at least one symbol")
        return normalized


def get_settings() -> AppSettings:
    """Return immutable application settings."""
    return AppSettings()
