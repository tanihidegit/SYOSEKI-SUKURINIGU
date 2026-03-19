"""Earnings momentum strategy implementation."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from app.config import AppSettings, get_settings
from app.models import EarningsEvent, FinancialSnapshot, GuidanceRevision, SignalAction, StockPriceSeries, TradingSignal
from app.strategies.base import BaseStrategy, StrategyContext, StrategyId


@dataclass(slots=True)
class SurpriseEvaluation:
    """Structured earnings surprise evaluation."""

    sales_surprise_pct: float
    profit_surprise_pct: float
    year_over_year_sales_growth_pct: float | None
    year_over_year_profit_growth_pct: float | None
    sales_surprise_met: bool
    profit_surprise_met: bool
    upward_guidance_revision_met: bool
    year_over_year_growth_met: bool


@dataclass(slots=True)
class EntryContext:
    """Assumed entry details used by exit logic."""

    entry_date: date
    entry_price: float
    entry_day_index: int
    entry_price_jump_pct: float


class EarningsMomentumStrategy(BaseStrategy):
    """Event-driven strategy that reacts to post-earnings momentum."""

    strategy_id = StrategyId.EARNINGS_MOMENTUM
    display_name = "Earnings Momentum"
    description = "Event-driven engine that evaluates earnings surprises and short entry windows after announcements."
    required_lookback_days = 5

    def __init__(self, settings: AppSettings | None = None) -> None:
        self.settings = settings or get_settings()

    def _generate_signals(
        self,
        market_data: Sequence[StockPriceSeries],
        context: StrategyContext,
    ) -> list[TradingSignal]:
        """Generate event-driven signals for each symbol."""
        return [
            self._build_earnings_signal(
                series=series,
                earnings_events=context.earnings_events.get(series.symbol, []),
                context=context,
            )
            for series in market_data
        ]

    def _build_earnings_signal(
        self,
        series: StockPriceSeries,
        earnings_events: list[EarningsEvent],
        context: StrategyContext,
    ) -> TradingSignal:
        """Build a structured signal for one symbol."""
        scoped_series = series.slice_until(context.as_of)
        latest_bar = scoped_series.latest_bar()
        latest_event = self._select_latest_event(earnings_events=earnings_events, as_of=context.as_of)

        if latest_event is None:
            return self._build_signal(
                series=series,
                latest_bar_close=float(latest_bar.close),
                action=SignalAction.HOLD,
                reason="No earnings event available on or before the as_of date.",
            )

        trading_dates = [bar.trade_date for bar in scoped_series.bars]
        days_since_event = self._calculate_event_day_index(
            earnings_date=latest_event.earnings_date,
            trading_dates=trading_dates,
        )
        surprise = self._evaluate_surprise(latest_event)
        surprise_score = self._calculate_surprise_score(surprise=surprise)
        entry_window_valid = self._is_entry_window_valid(days_since_event=days_since_event)
        pre_event_close = self._resolve_pre_event_close(scoped_series=scoped_series, earnings_date=latest_event.earnings_date)
        current_price_jump_pct = (float(latest_bar.close) / pre_event_close) - 1.0
        entry_context = self._resolve_entry_context(scoped_series=scoped_series, earnings_date=latest_event.earnings_date)

        if days_since_event < 1:
            return self._build_signal(
                series=series,
                latest_bar_close=float(latest_bar.close),
                action=SignalAction.HOLD,
                reason="Earnings event is not yet tradable because the next business day has not started.",
                latest_event=latest_event,
                days_since_event=days_since_event,
                surprise_score=surprise_score,
                entry_window_valid=entry_window_valid,
                exit_time_signal=False,
                exit_price_signal=False,
                surprise=surprise,
                price_jump_pct=current_price_jump_pct,
            )

        if entry_context is None:
            return self._build_signal(
                series=series,
                latest_bar_close=float(latest_bar.close),
                action=SignalAction.HOLD,
                reason="No post-event trading session is available yet for entry evaluation.",
                latest_event=latest_event,
                days_since_event=days_since_event,
                surprise_score=surprise_score,
                entry_window_valid=entry_window_valid,
                exit_time_signal=False,
                exit_price_signal=False,
                surprise=surprise,
                price_jump_pct=current_price_jump_pct,
            )

        if entry_window_valid:
            return self._build_entry_phase_signal(
                series=series,
                latest_event=latest_event,
                latest_bar_close=float(latest_bar.close),
                days_since_event=days_since_event,
                surprise=surprise,
                surprise_score=surprise_score,
                current_price_jump_pct=current_price_jump_pct,
            )

        return self._build_post_entry_signal(
            series=series,
            latest_event=latest_event,
            latest_bar_close=float(latest_bar.close),
            days_since_event=days_since_event,
            surprise=surprise,
            surprise_score=surprise_score,
            current_price_jump_pct=current_price_jump_pct,
            entry_context=entry_context,
        )

    def _build_entry_phase_signal(
        self,
        series: StockPriceSeries,
        latest_event: EarningsEvent,
        latest_bar_close: float,
        days_since_event: int,
        surprise: SurpriseEvaluation,
        surprise_score: int,
        current_price_jump_pct: float,
    ) -> TradingSignal:
        """Build a signal while the entry window is still open."""
        if current_price_jump_pct >= self.settings.earnings_momentum.exclude_price_jump_pct:
            return self._build_signal(
                series=series,
                latest_bar_close=latest_bar_close,
                action=SignalAction.EXCLUDE,
                reason=(
                    f"Post-earnings move is already extended by {current_price_jump_pct:.2%}, "
                    f"which exceeds the exclude threshold."
                ),
                latest_event=latest_event,
                days_since_event=days_since_event,
                surprise_score=surprise_score,
                entry_window_valid=True,
                exit_time_signal=False,
                exit_price_signal=False,
                surprise=surprise,
                price_jump_pct=current_price_jump_pct,
            )

        if surprise_score >= self.settings.earnings_momentum.buy_candidate_min_conditions:
            return self._build_signal(
                series=series,
                latest_bar_close=latest_bar_close,
                action=SignalAction.BUY_CANDIDATE,
                reason=(
                    f"Earnings surprise is strong with score={surprise_score} "
                    f"inside the {days_since_event}-day entry window."
                ),
                latest_event=latest_event,
                days_since_event=days_since_event,
                surprise_score=surprise_score,
                entry_window_valid=True,
                exit_time_signal=False,
                exit_price_signal=False,
                surprise=surprise,
                price_jump_pct=current_price_jump_pct,
            )

        if surprise_score >= self.settings.earnings_momentum.watch_min_conditions:
            return self._build_signal(
                series=series,
                latest_bar_close=latest_bar_close,
                action=SignalAction.WATCH,
                reason=(
                    f"Earnings surprise is mixed with score={surprise_score} "
                    f"inside the {days_since_event}-day entry window."
                ),
                latest_event=latest_event,
                days_since_event=days_since_event,
                surprise_score=surprise_score,
                entry_window_valid=True,
                exit_time_signal=False,
                exit_price_signal=False,
                surprise=surprise,
                price_jump_pct=current_price_jump_pct,
            )

        return self._build_signal(
            series=series,
            latest_bar_close=latest_bar_close,
            action=SignalAction.HOLD,
            reason="Recent earnings event does not meet the minimum surprise conditions.",
            latest_event=latest_event,
            days_since_event=days_since_event,
            surprise_score=surprise_score,
            entry_window_valid=True,
            exit_time_signal=False,
            exit_price_signal=False,
            surprise=surprise,
            price_jump_pct=current_price_jump_pct,
        )

    def _build_post_entry_signal(
        self,
        series: StockPriceSeries,
        latest_event: EarningsEvent,
        latest_bar_close: float,
        days_since_event: int,
        surprise: SurpriseEvaluation,
        surprise_score: int,
        current_price_jump_pct: float,
        entry_context: EntryContext,
    ) -> TradingSignal:
        """Build a signal after the entry window has closed."""
        if surprise_score < self.settings.earnings_momentum.buy_candidate_min_conditions:
            return self._build_signal(
                series=series,
                latest_bar_close=latest_bar_close,
                action=SignalAction.HOLD,
                reason="Entry window has closed and the surprise score was not strong enough to justify holding.",
                latest_event=latest_event,
                days_since_event=days_since_event,
                surprise_score=surprise_score,
                entry_window_valid=False,
                exit_time_signal=False,
                exit_price_signal=False,
                surprise=surprise,
                price_jump_pct=current_price_jump_pct,
                entry_context=entry_context,
            )

        if entry_context.entry_price_jump_pct >= self.settings.earnings_momentum.exclude_price_jump_pct:
            return self._build_signal(
                series=series,
                latest_bar_close=latest_bar_close,
                action=SignalAction.EXCLUDE,
                reason=(
                    f"Initial post-event move at assumed entry was already extended by "
                    f"{entry_context.entry_price_jump_pct:.2%}, so the trade stays excluded."
                ),
                latest_event=latest_event,
                days_since_event=days_since_event,
                surprise_score=surprise_score,
                entry_window_valid=False,
                exit_time_signal=False,
                exit_price_signal=False,
                surprise=surprise,
                price_jump_pct=current_price_jump_pct,
                entry_context=entry_context,
            )

        exit_price_signal = self._evaluate_price_exit(
            current_close=latest_bar_close,
            entry_price=entry_context.entry_price,
        )
        exit_time_signal = self._evaluate_time_exit(days_since_event=days_since_event)
        review_day_hit = days_since_event in self.settings.earnings_momentum.review_day_offsets

        if exit_price_signal:
            return self._build_signal(
                series=series,
                latest_bar_close=latest_bar_close,
                action=SignalAction.SELL,
                reason=(
                    f"SELL triggered by price target: close {latest_bar_close:.2f} reached "
                    f"{self.settings.earnings_momentum.price_take_profit_pct:.2%} over assumed entry."
                ),
                latest_event=latest_event,
                days_since_event=days_since_event,
                surprise_score=surprise_score,
                entry_window_valid=False,
                exit_time_signal=False,
                exit_price_signal=True,
                surprise=surprise,
                price_jump_pct=current_price_jump_pct,
                entry_context=entry_context,
                review_day_hit=review_day_hit,
            )

        if exit_time_signal:
            return self._build_signal(
                series=series,
                latest_bar_close=latest_bar_close,
                action=SignalAction.SELL,
                reason=(
                    f"SELL triggered by time exit at {days_since_event} business days after the event. "
                    f"Configured review days are {self.settings.earnings_momentum.review_day_offsets}."
                ),
                latest_event=latest_event,
                days_since_event=days_since_event,
                surprise_score=surprise_score,
                entry_window_valid=False,
                exit_time_signal=True,
                exit_price_signal=False,
                surprise=surprise,
                price_jump_pct=current_price_jump_pct,
                entry_context=entry_context,
                review_day_hit=review_day_hit,
            )

        return self._build_signal(
            series=series,
            latest_bar_close=latest_bar_close,
            action=SignalAction.HOLD,
            reason=(
                f"Holding post-earnings position. Next review days are "
                f"{self.settings.earnings_momentum.review_day_offsets}."
            ),
            latest_event=latest_event,
            days_since_event=days_since_event,
            surprise_score=surprise_score,
            entry_window_valid=False,
            exit_time_signal=False,
            exit_price_signal=False,
            surprise=surprise,
            price_jump_pct=current_price_jump_pct,
            entry_context=entry_context,
            review_day_hit=review_day_hit,
        )

    def _select_latest_event(self, earnings_events: list[EarningsEvent], as_of: date) -> EarningsEvent | None:
        """Return the most recent earnings event that is known by the as_of date."""
        filtered_events = [event for event in earnings_events if event.earnings_date <= as_of]
        if not filtered_events:
            return None
        return max(filtered_events, key=lambda event: event.earnings_date)

    def _calculate_event_day_index(self, earnings_date: date, trading_dates: list[date]) -> int:
        """Return the count of trading sessions since the earnings date."""
        return len([trade_date for trade_date in trading_dates if trade_date > earnings_date])

    def _is_entry_window_valid(self, days_since_event: int) -> bool:
        """Return whether the current day is still inside the entry window."""
        return 1 <= days_since_event <= self.settings.earnings_momentum.max_entry_business_days_after_event

    def _resolve_entry_context(self, scoped_series: StockPriceSeries, earnings_date: date) -> EntryContext | None:
        """Resolve the assumed entry date and price for backtest-friendly exit logic.

        Assumption: the initial entry is modeled at the close of the first trading day after the earnings event.
        This keeps the event strategy deterministic and reusable in backtests without intraday fill assumptions.
        """
        post_event_bars = [bar for bar in scoped_series.bars if bar.trade_date > earnings_date]
        if not post_event_bars:
            return None

        entry_bar = post_event_bars[0]
        pre_event_close = self._resolve_pre_event_close(scoped_series=scoped_series, earnings_date=earnings_date)
        entry_price_jump_pct = (float(entry_bar.close) / pre_event_close) - 1.0

        return EntryContext(
            entry_date=entry_bar.trade_date,
            entry_price=float(entry_bar.close),
            entry_day_index=1,
            entry_price_jump_pct=entry_price_jump_pct,
        )

    def _evaluate_surprise(self, event: EarningsEvent) -> SurpriseEvaluation:
        """Evaluate configured surprise conditions for one earnings event."""
        sales_reference = self._resolve_reference_value(
            market_expectation=event.market_expectation,
            company_forecast=event.company_forecast,
            field_name="sales",
        )
        profit_reference = self._resolve_profit_reference(event)

        sales_surprise_pct = self._calculate_change_ratio(actual=event.sales, reference=sales_reference)
        profit_surprise_pct = self._calculate_change_ratio(
            actual=self._resolve_actual_profit(event),
            reference=profit_reference,
        )
        yoy_sales_growth_pct = self._calculate_year_over_year_growth(
            current_value=event.sales,
            prior_year_value=None if event.prior_year_actual is None else event.prior_year_actual.sales,
        )
        yoy_profit_growth_pct = self._calculate_year_over_year_growth(
            current_value=event.operating_profit,
            prior_year_value=None if event.prior_year_actual is None else event.prior_year_actual.operating_profit,
        )
        year_over_year_growth_met = (
            yoy_sales_growth_pct is not None
            and yoy_profit_growth_pct is not None
            and yoy_sales_growth_pct >= self.settings.earnings_momentum.year_over_year_growth_threshold_pct
            and yoy_profit_growth_pct >= self.settings.earnings_momentum.year_over_year_growth_threshold_pct
        )

        return SurpriseEvaluation(
            sales_surprise_pct=sales_surprise_pct,
            profit_surprise_pct=profit_surprise_pct,
            year_over_year_sales_growth_pct=yoy_sales_growth_pct,
            year_over_year_profit_growth_pct=yoy_profit_growth_pct,
            sales_surprise_met=sales_surprise_pct >= self.settings.earnings_momentum.sales_surprise_threshold_pct,
            profit_surprise_met=profit_surprise_pct >= self.settings.earnings_momentum.profit_surprise_threshold_pct,
            upward_guidance_revision_met=event.full_year_guidance_revision is GuidanceRevision.UPWARD,
            year_over_year_growth_met=year_over_year_growth_met,
        )

    def _resolve_reference_value(
        self,
        market_expectation: FinancialSnapshot | None,
        company_forecast: FinancialSnapshot | None,
        field_name: str,
    ) -> float | None:
        """Resolve reference values with market expectation preferred over company forecast."""
        market_value = None if market_expectation is None else getattr(market_expectation, field_name)
        if market_value is not None:
            return float(market_value)
        company_value = None if company_forecast is None else getattr(company_forecast, field_name)
        if company_value is not None:
            return float(company_value)
        return None

    def _resolve_actual_profit(self, event: EarningsEvent) -> float:
        """Resolve the primary actual profit metric for surprise evaluation."""
        return float(event.operating_profit)

    def _resolve_profit_reference(self, event: EarningsEvent) -> float | None:
        """Resolve the primary expected profit metric for surprise evaluation."""
        return self._resolve_reference_value(
            market_expectation=event.market_expectation,
            company_forecast=event.company_forecast,
            field_name="operating_profit",
        )

    def _calculate_change_ratio(self, actual: float, reference: float | None) -> float:
        """Return the relative difference between actual and reference values."""
        if reference is None or reference == 0:
            return 0.0
        return (float(actual) / float(reference)) - 1.0

    def _calculate_year_over_year_growth(self, current_value: float, prior_year_value: float | None) -> float | None:
        """Return the year-over-year growth ratio when prior-year data is available."""
        if prior_year_value is None or prior_year_value == 0:
            return None
        return (float(current_value) / float(prior_year_value)) - 1.0

    def _resolve_pre_event_close(self, scoped_series: StockPriceSeries, earnings_date: date) -> float:
        """Return the latest close on or before the earnings date.

        Assumption: earnings announcements are treated as after-market events, so the close on the
        earnings date acts as the pre-event reference level for deciding whether the stock has jumped too far.
        """
        eligible_bars = [bar for bar in scoped_series.bars if bar.trade_date <= earnings_date]
        if not eligible_bars:
            raise ValueError(f"no pre-event close is available for {scoped_series.symbol} on {earnings_date.isoformat()}")
        return float(eligible_bars[-1].close)

    def _calculate_surprise_score(self, surprise: SurpriseEvaluation) -> int:
        """Count positive surprise conditions."""
        return sum(
            [
                surprise.sales_surprise_met,
                surprise.profit_surprise_met,
                surprise.upward_guidance_revision_met,
                surprise.year_over_year_growth_met,
            ]
        )

    def _evaluate_price_exit(self, current_close: float, entry_price: float) -> bool:
        """Return whether the price-based take-profit condition is met."""
        target_price = entry_price * (1.0 + self.settings.earnings_momentum.price_take_profit_pct)
        return current_close >= target_price

    def _evaluate_time_exit(self, days_since_event: int) -> bool:
        """Return whether the time-based hand-closing condition is met."""
        return days_since_event >= self.settings.earnings_momentum.time_exit_business_days

    def _build_signal(
        self,
        series: StockPriceSeries,
        latest_bar_close: float,
        action: SignalAction,
        reason: str,
        latest_event: EarningsEvent | None = None,
        days_since_event: int | None = None,
        surprise_score: int | None = None,
        entry_window_valid: bool | None = None,
        exit_time_signal: bool | None = None,
        exit_price_signal: bool | None = None,
        surprise: SurpriseEvaluation | None = None,
        price_jump_pct: float | None = None,
        entry_context: EntryContext | None = None,
        review_day_hit: bool | None = None,
    ) -> TradingSignal:
        """Build a structured trading signal."""
        metadata = {
            "ticker": series.symbol,
            "event_date": None if latest_event is None else latest_event.earnings_date.isoformat(),
            "event_day_index": days_since_event,
            "days_since_event": days_since_event,
            "surprise_score": surprise_score,
            "entry_window_valid": entry_window_valid,
            "exit_time_signal": exit_time_signal,
            "exit_price_signal": exit_price_signal,
            "signal": action.value,
            "sales": None if latest_event is None else round(float(latest_event.sales), 2),
            "operating_profit": None if latest_event is None else round(float(latest_event.operating_profit), 2),
            "ordinary_profit": None if latest_event is None else round(float(latest_event.ordinary_profit), 2),
            "net_profit": None if latest_event is None else round(float(latest_event.net_profit), 2),
            "full_year_guidance_revision": None if latest_event is None else latest_event.full_year_guidance_revision.value,
            "sales_surprise": None if surprise is None else round(surprise.sales_surprise_pct, 4),
            "profit_surprise": None if surprise is None else round(surprise.profit_surprise_pct, 4),
            "upward_guidance_revision": None if surprise is None else surprise.upward_guidance_revision_met,
            "year_over_year_growth": None if surprise is None else surprise.year_over_year_growth_met,
            "price_jump_pct": None if price_jump_pct is None else round(price_jump_pct, 4),
            "entry_date": None if entry_context is None else entry_context.entry_date.isoformat(),
            "entry_price": None if entry_context is None else round(entry_context.entry_price, 2),
            "review_day_hit": review_day_hit,
        }

        return TradingSignal(
            strategy_id=self.strategy_id.value,
            symbol=series.symbol,
            action=action,
            as_of=series.latest_bar().trade_date,
            reason=reason,
            confidence=self._calculate_confidence(action=action, surprise_score=surprise_score),
            price=latest_bar_close,
            metadata=metadata,
        )

    def _calculate_confidence(self, action: SignalAction, surprise_score: int | None) -> float:
        """Return a simple confidence score for UI display."""
        if action is SignalAction.EXCLUDE:
            return 0.95
        if action is SignalAction.SELL:
            return 0.85
        if action is SignalAction.BUY_CANDIDATE and surprise_score is not None:
            return min(0.55 + (0.1 * surprise_score), 0.95)
        if action is SignalAction.WATCH and surprise_score is not None:
            return min(0.3 + (0.08 * surprise_score), 0.7)
        if action is SignalAction.HOLD:
            return 0.2
        return 0.0
