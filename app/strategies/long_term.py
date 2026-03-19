"""Long-term investment strategy implementation."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from app.config import AppSettings, get_settings
from app.models import LongTermFundamentals, SignalAction, StockPriceSeries, TradingSignal
from app.strategies.base import BaseStrategy, StrategyContext, StrategyId


@dataclass(slots=True)
class LongTermScorecard:
    """Structured score breakdown for long-term candidate extraction."""

    total_score: int
    market_cap_fit: bool
    listing_years_fit: bool
    per_fit: bool
    sales_growth_fit: bool
    profit_growth_fit: bool
    theme_fit: bool
    ir_activity_fit: bool
    exhibit_presence_fit: bool
    quarterly_report_fit: bool
    double_candidate_fit: bool


class LongTermStrategy(BaseStrategy):
    """Fundamentals-driven strategy for medium- to long-term candidate review."""

    strategy_id = StrategyId.LONG_TERM
    display_name = "Long-Term Investing"
    description = "Scores underfollowed growth candidates for medium- to long-term review."
    required_lookback_days = 1

    def __init__(self, settings: AppSettings | None = None) -> None:
        self.settings = settings or get_settings()

    def _generate_signals(
        self,
        market_data: Sequence[StockPriceSeries],
        context: StrategyContext,
    ) -> list[TradingSignal]:
        """Generate long-term review signals from point-in-time fundamentals."""
        return [self._build_long_term_signal(series=series, context=context) for series in market_data]

    def _build_long_term_signal(
        self,
        series: StockPriceSeries,
        context: StrategyContext,
    ) -> TradingSignal:
        """Build a structured signal for one symbol."""
        latest_bar = series.slice_until(context.as_of).latest_bar()
        fundamentals = self._resolve_fundamentals(symbol=series.symbol, context=context)
        if fundamentals is None:
            return TradingSignal(
                strategy_id=self.strategy_id.value,
                symbol=series.symbol,
                action=SignalAction.HOLD,
                as_of=latest_bar.trade_date,
                price=latest_bar.close,
                confidence=0.0,
                reason="No point-in-time fundamentals are available for this review date.",
                metadata={
                    "ticker": series.symbol,
                    "signal": SignalAction.HOLD.value,
                    "fundamentals_available": False,
                },
            )

        scorecard = self._score_fundamentals(fundamentals)
        sell_review_reasons = self._build_sell_review_reasons(fundamentals)
        action, reason = self._resolve_signal(fundamentals=fundamentals, scorecard=scorecard, sell_review_reasons=sell_review_reasons)

        return TradingSignal(
            strategy_id=self.strategy_id.value,
            symbol=series.symbol,
            action=action,
            as_of=latest_bar.trade_date,
            price=latest_bar.close,
            confidence=self._calculate_confidence(action=action, total_score=scorecard.total_score),
            reason=reason,
            metadata=self._build_metadata(
                symbol=series.symbol,
                fundamentals=fundamentals,
                scorecard=scorecard,
                action=action,
                sell_review_reasons=sell_review_reasons,
            ),
        )

    def _resolve_fundamentals(
        self,
        symbol: str,
        context: StrategyContext,
    ) -> LongTermFundamentals | None:
        """Return point-in-time fundamentals when they are safe to use."""
        if context.fundamentals_as_of is None:
            return None
        if context.fundamentals_as_of > context.as_of:
            return None
        return context.fundamentals.get(symbol)

    def _score_fundamentals(self, fundamentals: LongTermFundamentals) -> LongTermScorecard:
        """Score the long-term profile using configurable thresholds."""
        settings = self.settings.long_term_investment
        market_cap_fit = settings.target_market_cap_min <= fundamentals.market_cap <= settings.target_market_cap_max
        listing_years_fit = (
            settings.target_listing_years_min
            <= fundamentals.years_since_listing
            <= settings.target_listing_years_max
        )
        per_fit = fundamentals.per is not None and settings.target_per_min <= fundamentals.per <= settings.target_per_max
        sales_growth_fit = fundamentals.sales_growth >= settings.minimum_sales_growth
        profit_growth_fit = fundamentals.profit_growth >= settings.minimum_profit_growth
        theme_fit = len(fundamentals.theme_tags) > 0
        ir_activity_fit = fundamentals.ir_activity
        exhibit_presence_fit = fundamentals.exhibit_presence
        quarterly_report_fit = fundamentals.company_quarterly_report_score >= settings.quarterly_report_score_min
        # Assumption: "can envision the stock doubling in 3 years" is approximated in the first
        # version by requiring clearly stronger growth than the base hurdle plus some communication quality.
        double_candidate_fit = (
            fundamentals.sales_growth >= settings.double_candidate_sales_growth
            and fundamentals.profit_growth >= settings.double_candidate_profit_growth
            and quarterly_report_fit
            and (ir_activity_fit or exhibit_presence_fit)
        )

        total_score = sum(
            [
                market_cap_fit,
                listing_years_fit,
                per_fit,
                sales_growth_fit,
                profit_growth_fit,
                theme_fit,
                ir_activity_fit,
                exhibit_presence_fit,
                quarterly_report_fit,
                double_candidate_fit,
            ]
        )

        return LongTermScorecard(
            total_score=total_score,
            market_cap_fit=market_cap_fit,
            listing_years_fit=listing_years_fit,
            per_fit=per_fit,
            sales_growth_fit=sales_growth_fit,
            profit_growth_fit=profit_growth_fit,
            theme_fit=theme_fit,
            ir_activity_fit=ir_activity_fit,
            exhibit_presence_fit=exhibit_presence_fit,
            quarterly_report_fit=quarterly_report_fit,
            double_candidate_fit=double_candidate_fit,
        )

    def _build_sell_review_reasons(self, fundamentals: LongTermFundamentals) -> list[str]:
        """Return sell-review reasons when the original long-term scenario weakens."""
        settings = self.settings.long_term_investment
        reasons: list[str] = []

        if fundamentals.market_cap >= settings.sell_review_market_cap_threshold:
            reasons.append("market_cap stretched beyond target range")
        if fundamentals.per is not None and fundamentals.per >= settings.sell_review_per_threshold:
            reasons.append("valuation expanded materially")
        if fundamentals.sales_growth <= settings.sell_review_growth_floor:
            reasons.append("sales growth scenario weakened")
        if fundamentals.profit_growth <= settings.sell_review_growth_floor:
            reasons.append("profit growth scenario weakened")
        if fundamentals.company_quarterly_report_score <= settings.sell_review_quarterly_report_score_threshold:
            reasons.append("quarterly disclosure quality deteriorated")

        return reasons

    def _resolve_signal(
        self,
        fundamentals: LongTermFundamentals,
        scorecard: LongTermScorecard,
        sell_review_reasons: list[str],
    ) -> tuple[SignalAction, str]:
        """Resolve the review signal from the scorecard."""
        settings = self.settings.long_term_investment
        core_profile_fit = scorecard.market_cap_fit and scorecard.listing_years_fit and scorecard.per_fit
        growth_profile_fit = scorecard.sales_growth_fit and scorecard.profit_growth_fit

        if sell_review_reasons:
            return (
                SignalAction.SELL_REVIEW,
                "SELL_REVIEW triggered because " + ", ".join(sell_review_reasons) + ".",
            )

        if core_profile_fit and growth_profile_fit and scorecard.double_candidate_fit and scorecard.total_score >= settings.buy_candidate_min_score:
            return (
                SignalAction.BUY_CANDIDATE,
                "BUY_CANDIDATE because valuation, growth, and communication quality fit the long-term target profile.",
            )

        if core_profile_fit and scorecard.total_score >= settings.watch_min_score:
            return (
                SignalAction.WATCH,
                "WATCH because the company fits the target universe but the growth narrative still needs review.",
            )

        if scorecard.total_score >= settings.hold_min_score:
            return (
                SignalAction.HOLD,
                "HOLD because the company remains reviewable but is not strong enough for a fresh long-term candidate.",
            )

        return (
            SignalAction.HOLD,
            "HOLD because the company does not currently fit the target long-term profile.",
        )

    def _build_metadata(
        self,
        symbol: str,
        fundamentals: LongTermFundamentals,
        scorecard: LongTermScorecard,
        action: SignalAction,
        sell_review_reasons: list[str],
    ) -> dict[str, str | int | float | bool | None]:
        """Return flattened metadata for UI rendering and later backtest reuse."""
        return {
            "ticker": symbol,
            "market_cap": round(fundamentals.market_cap, 2),
            "years_since_listing": round(fundamentals.years_since_listing, 2),
            "PER": None if fundamentals.per is None else round(fundamentals.per, 2),
            "sales_growth": round(fundamentals.sales_growth, 4),
            "profit_growth": round(fundamentals.profit_growth, 4),
            "theme_tags": ", ".join(fundamentals.theme_tags),
            "theme_tag_count": len(fundamentals.theme_tags),
            "IR_activity": fundamentals.ir_activity,
            "exhibit_presence": fundamentals.exhibit_presence,
            "company_quarterly_report_score": round(fundamentals.company_quarterly_report_score, 2),
            "total_score": scorecard.total_score,
            "market_cap_fit": scorecard.market_cap_fit,
            "listing_years_fit": scorecard.listing_years_fit,
            "per_fit": scorecard.per_fit,
            "sales_growth_fit": scorecard.sales_growth_fit,
            "profit_growth_fit": scorecard.profit_growth_fit,
            "quarterly_report_fit": scorecard.quarterly_report_fit,
            "double_candidate_fit": scorecard.double_candidate_fit,
            "sell_review_flags": "; ".join(sell_review_reasons),
            "signal": action.value,
        }

    def _calculate_confidence(self, action: SignalAction, total_score: int) -> float:
        """Return a simple confidence score for UI display."""
        if action is SignalAction.BUY_CANDIDATE:
            return min(0.55 + (0.04 * total_score), 0.95)
        if action is SignalAction.WATCH:
            return min(0.35 + (0.03 * total_score), 0.75)
        if action is SignalAction.SELL_REVIEW:
            return 0.85
        if action is SignalAction.HOLD:
            return 0.25
        return 0.0
