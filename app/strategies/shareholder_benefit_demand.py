"""Shareholder benefit demand strategy implementation."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date

from app.config import AppSettings, get_settings
from app.models import MarketRegime, ShareholderBenefitEvent, SignalAction, StockPriceSeries, TradingSignal
from app.strategies.base import BaseStrategy, StrategyContext, StrategyId


class ShareholderBenefitDemandStrategy(BaseStrategy):
    """Event-driven strategy targeting pre ex-rights demand."""

    strategy_id = StrategyId.SHAREHOLDER_BENEFIT_DEMAND
    display_name = "Shareholder Benefit Demand"
    description = "Event-driven engine that monitors pre ex-rights demand and exits before the record date."
    required_lookback_days = 30

    def __init__(self, settings: AppSettings | None = None) -> None:
        self.settings = settings or get_settings()

    def _generate_signals(
        self,
        market_data: Sequence[StockPriceSeries],
        context: StrategyContext,
    ) -> list[TradingSignal]:
        """Generate event-driven signals for each symbol."""
        return [
            self._build_benefit_signal(
                series=series,
                benefit_events=context.shareholder_benefit_events.get(series.symbol, []),
                market_regime=context.market_regime,
                as_of=context.as_of,
            )
            for series in market_data
        ]

    def _build_benefit_signal(
        self,
        series: StockPriceSeries,
        benefit_events: list[ShareholderBenefitEvent],
        market_regime: MarketRegime,
        as_of: date,
    ) -> TradingSignal:
        """Build a structured signal for one symbol."""
        scoped_series = series.slice_until(as_of)
        latest_bar = scoped_series.latest_bar()
        event = self._select_upcoming_event(benefit_events=benefit_events, as_of=as_of)

        if event is None:
            return self._build_signal(
                series=series,
                action=SignalAction.HOLD,
                reason="No upcoming ex-rights event is available.",
                current_close=float(latest_bar.close),
                market_regime=market_regime,
            )

        days_until_ex_rights = (event.ex_rights_date - as_of).days
        pullback_signal = self._is_pullback_buy_setup(current_close=float(latest_bar.close), event=event)
        early_sell_signal = self._is_early_sell_signal(current_close=float(latest_bar.close), event=event)
        in_watch_window = self._is_watch_window(days_until_ex_rights=days_until_ex_rights)
        in_sell_window = self._is_sell_window(days_until_ex_rights=days_until_ex_rights)

        if in_sell_window:
            return self._build_signal(
                series=series,
                action=SignalAction.SELL,
                reason=(
                    f"Ex-rights date is {days_until_ex_rights} days away, which is inside the planned "
                    "pre-event exit window."
                ),
                current_close=float(latest_bar.close),
                event=event,
                market_regime=market_regime,
                days_until_ex_rights=days_until_ex_rights,
                pullback_signal=pullback_signal,
                early_sell_signal=early_sell_signal,
            )

        if days_until_ex_rights > self.settings.shareholder_benefit_demand.sell_window_max_days_before_ex_rights and early_sell_signal:
            return self._build_signal(
                series=series,
                action=SignalAction.SELL,
                reason="Price has risen sharply ahead of the planned exit window, so the strategy flags an early sell.",
                current_close=float(latest_bar.close),
                event=event,
                market_regime=market_regime,
                days_until_ex_rights=days_until_ex_rights,
                pullback_signal=pullback_signal,
                early_sell_signal=early_sell_signal,
            )

        if in_watch_window:
            if self._can_buy(market_regime=market_regime, pullback_signal=pullback_signal):
                return self._build_signal(
                    series=series,
                    action=SignalAction.BUY_CANDIDATE,
                    reason=(
                        f"Ex-rights date is {days_until_ex_rights} days away, the market regime is {market_regime.value}, "
                        "and the stock is in a pullback zone."
                    ),
                    current_close=float(latest_bar.close),
                    event=event,
                    market_regime=market_regime,
                    days_until_ex_rights=days_until_ex_rights,
                    pullback_signal=True,
                    early_sell_signal=early_sell_signal,
                )

            return self._build_signal(
                series=series,
                action=SignalAction.WATCH,
                reason=(
                    f"Ex-rights date is {days_until_ex_rights} days away, so the stock is in the monitoring window "
                    "but not yet a buy setup."
                ),
                current_close=float(latest_bar.close),
                event=event,
                market_regime=market_regime,
                days_until_ex_rights=days_until_ex_rights,
                pullback_signal=pullback_signal,
                early_sell_signal=early_sell_signal,
            )

        return self._build_signal(
            series=series,
            action=SignalAction.HOLD,
            reason="The upcoming ex-rights event is outside the current watch and sell windows.",
            current_close=float(latest_bar.close),
            event=event,
            market_regime=market_regime,
            days_until_ex_rights=days_until_ex_rights,
            pullback_signal=pullback_signal,
            early_sell_signal=early_sell_signal,
        )

    def _select_upcoming_event(
        self,
        benefit_events: list[ShareholderBenefitEvent],
        as_of: date,
    ) -> ShareholderBenefitEvent | None:
        """Return the nearest upcoming ex-rights event."""
        candidates = [event for event in benefit_events if event.ex_rights_date >= as_of]
        if not candidates:
            return None
        return min(candidates, key=lambda event: event.ex_rights_date)

    def _is_watch_window(self, days_until_ex_rights: int) -> bool:
        """Return whether the event is inside the monitoring window."""
        settings = self.settings.shareholder_benefit_demand
        return settings.watch_window_min_days_before_ex_rights <= days_until_ex_rights <= settings.watch_window_max_days_before_ex_rights

    def _is_sell_window(self, days_until_ex_rights: int) -> bool:
        """Return whether the event is inside the planned exit window."""
        settings = self.settings.shareholder_benefit_demand
        return settings.sell_window_min_days_before_ex_rights <= days_until_ex_rights <= settings.sell_window_max_days_before_ex_rights

    def _is_pullback_buy_setup(self, current_close: float, event: ShareholderBenefitEvent) -> bool:
        """Return whether price is sufficiently below the pre ex-rights history peak."""
        history_peak = max(price_point.close for price_point in event.pre_ex_rights_price_history)
        threshold_price = history_peak * (1.0 - self.settings.shareholder_benefit_demand.price_pullback_threshold_pct)
        return current_close <= threshold_price

    def _is_early_sell_signal(self, current_close: float, event: ShareholderBenefitEvent) -> bool:
        """Return whether price has already risen enough to justify an early exit."""
        history_average = sum(price_point.close for price_point in event.pre_ex_rights_price_history) / len(
            event.pre_ex_rights_price_history
        )
        threshold_price = history_average * (1.0 + self.settings.shareholder_benefit_demand.early_sell_rise_threshold_pct)
        return current_close >= threshold_price

    def _can_buy(self, market_regime: MarketRegime, pullback_signal: bool) -> bool:
        """Return whether current market conditions allow a buy candidate."""
        settings = self.settings.shareholder_benefit_demand
        if settings.correction_regime_required_for_buy and market_regime is not MarketRegime.CORRECTION:
            return False
        return pullback_signal

    def _build_signal(
        self,
        series: StockPriceSeries,
        action: SignalAction,
        reason: str,
        current_close: float,
        market_regime: MarketRegime,
        event: ShareholderBenefitEvent | None = None,
        days_until_ex_rights: int | None = None,
        pullback_signal: bool | None = None,
        early_sell_signal: bool | None = None,
    ) -> TradingSignal:
        """Build a structured trading signal."""
        metadata = {
            "ticker": series.symbol,
            "ex_rights_date": None if event is None else event.ex_rights_date.isoformat(),
            "benefit_details": None if event is None else event.benefit_details,
            "minimum_shares": None if event is None else event.minimum_shares,
            "days_until_ex_rights": days_until_ex_rights,
            "market_regime": market_regime.value,
            "pullback_signal": pullback_signal,
            "early_sell_signal": early_sell_signal,
            "historical_benefit_records": None if event is None else len(event.historical_benefit_records),
            "pre_ex_rights_price_points": None if event is None else len(event.pre_ex_rights_price_history),
            "signal": action.value,
        }

        return TradingSignal(
            strategy_id=self.strategy_id.value,
            symbol=series.symbol,
            action=action,
            as_of=series.latest_bar().trade_date,
            reason=reason,
            confidence=self._calculate_confidence(action=action, pullback_signal=pullback_signal, early_sell_signal=early_sell_signal),
            price=current_close,
            metadata=metadata,
        )

    def _calculate_confidence(
        self,
        action: SignalAction,
        pullback_signal: bool | None,
        early_sell_signal: bool | None,
    ) -> float:
        """Return a simple confidence score for UI display."""
        if action is SignalAction.BUY_CANDIDATE:
            return 0.8 if pullback_signal else 0.65
        if action is SignalAction.SELL:
            return 0.85 if early_sell_signal else 0.75
        if action is SignalAction.WATCH:
            return 0.45
        if action is SignalAction.HOLD:
            return 0.2
        return 0.0
