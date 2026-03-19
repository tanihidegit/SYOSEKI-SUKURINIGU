"""New high breakout strategy implementation."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

import pandas as pd

from app.config import AppSettings, StopRuleMode, TakeProfitRuleMode, get_settings
from app.models import SignalAction, StockPriceSeries, TradingSignal
from app.strategies.base import BaseStrategy, StrategyContext, StrategyId


@dataclass(slots=True)
class PositionState:
    """Position state reconstructed from historical bars."""

    entry_date: date
    entry_price: float
    breakout_level: float
    highest_close: float
    highest_high: float
    trailing_stop_price: float | None
    holding_days: int = 0


@dataclass(slots=True)
class ExitDecision:
    """Structured exit decision."""

    triggered: bool
    rule_name: str
    reason: str


class NewHighBreakoutStrategy(BaseStrategy):
    """Detect 52-week high breakouts with configurable entry and exit rules."""

    strategy_id = StrategyId.NEW_HIGH_BREAKOUT
    display_name = "New High Breakout"
    description = "Detects 52-week high breakouts and evaluates configurable entry and exit rules."

    def __init__(self, settings: AppSettings | None = None) -> None:
        self.settings = settings or get_settings()
        self.required_lookback_days = self.settings.new_high_breakout.lookback_days_52w + 1

    def _generate_signals(
        self,
        market_data: Sequence[StockPriceSeries],
        context: StrategyContext,
    ) -> list[TradingSignal]:
        """Evaluate breakout conditions for each symbol."""
        return [self._build_breakout_signal(series=series, as_of=context.as_of) for series in market_data]

    def _build_breakout_signal(self, series: StockPriceSeries, as_of: date) -> TradingSignal:
        """Build a structured signal for one symbol."""
        scoped_series = series.slice_until(as_of)
        metrics_frame = self._build_metrics_frame(scoped_series)
        latest_row = metrics_frame.iloc[-1]
        action, reason, position_state = self._resolve_latest_signal(metrics_frame)
        latest_bar = scoped_series.latest_bar()

        return TradingSignal(
            strategy_id=self.strategy_id.value,
            symbol=series.symbol,
            action=action,
            as_of=latest_bar.trade_date,
            price=float(latest_bar.close),
            confidence=self._calculate_confidence(action=action, latest_row=latest_row),
            reason=reason,
            metadata={
                "ticker": series.symbol,
                "close": round(float(latest_row["close"]), 2),
                "high_52w": round(float(latest_row["high_52w"]), 2),
                "ytd_high": round(float(latest_row["ytd_high"]), 2),
                "breakout_52w": bool(latest_row["breakout_52w"]),
                "breakout_ytd": bool(latest_row["breakout_ytd"]),
                "volume": int(latest_row["volume"]),
                "volume_avg_20": round(float(latest_row["volume_avg_20"]), 2),
                "volume_spike": bool(latest_row["volume_spike"]),
                "entry_signal": bool(latest_row["entry_signal"]),
                "stop_rule": self._describe_stop_rule(),
                "take_profit_rule": self._describe_take_profit_rule(),
                "trailing_stop": self._serialize_trailing_stop(position_state),
                "signal": action.value,
            },
        )

    def _build_metrics_frame(self, series: StockPriceSeries) -> pd.DataFrame:
        """Calculate per-bar breakout metrics without using future data."""
        frame = series.to_frame().reset_index()
        if len(frame) < self.required_lookback_days:
            raise ValueError(
                f"{self.strategy_id.value} requires at least {self.required_lookback_days} bars for {series.symbol}"
            )

        frame["high_52w"] = (
            frame["high"]
            .shift(1)
            .rolling(window=self.settings.new_high_breakout.lookback_days_52w, min_periods=self.settings.new_high_breakout.lookback_days_52w)
            .max()
        )
        frame["ytd_high"] = frame.groupby(frame["trade_date"].dt.year)["high"].cummax().shift(1)
        frame["volume_avg_20"] = (
            frame["volume"]
            .shift(1)
            .rolling(
                window=self.settings.new_high_breakout.volume_average_window,
                min_periods=self.settings.new_high_breakout.volume_average_window,
            )
            .mean()
        )
        frame["breakout_52w"] = frame["close"] > frame["high_52w"]
        frame["breakout_ytd"] = frame["close"] > frame["ytd_high"]
        frame["volume_spike"] = frame["volume"] >= (
            frame["volume_avg_20"] * self.settings.new_high_breakout.entry_rule.volume_spike_multiplier
        )
        frame["entry_signal"] = frame.apply(self._evaluate_entry_signal, axis=1)
        metrics_frame = frame.iloc[self.required_lookback_days - 1 :].reset_index(drop=True)
        return metrics_frame

    def _resolve_latest_signal(self, metrics_frame: pd.DataFrame) -> tuple[SignalAction, str, PositionState | None]:
        """Replay entry and exit rules up to the latest bar."""
        position_state: PositionState | None = None
        latest_action = SignalAction.HOLD
        latest_reason = "No active position and no actionable breakout setup."

        for _, row in metrics_frame.iterrows():
            current_close = float(row["close"])
            current_high = float(row["high"])
            current_date = row["trade_date"].date()

            if position_state is None:
                if bool(row["entry_signal"]):
                    position_state = PositionState(
                        entry_date=current_date,
                        entry_price=current_close,
                        breakout_level=float(row["high_52w"]),
                        highest_close=current_close,
                        highest_high=current_high,
                        trailing_stop_price=None,
                        holding_days=0,
                    )
                    self._update_trailing_stop(position_state)
                    latest_action = SignalAction.BUY
                    latest_reason = self._build_buy_reason(row)
                    continue

                if bool(row["breakout_52w"]) or bool(row["breakout_ytd"]):
                    latest_action = SignalAction.WATCH
                    latest_reason = self._build_watch_reason(row)
                else:
                    latest_action = SignalAction.HOLD
                    latest_reason = "No active position and no actionable breakout setup."
                continue

            position_state.holding_days += 1
            position_state.highest_close = max(position_state.highest_close, current_close)
            position_state.highest_high = max(position_state.highest_high, current_high)
            self._update_trailing_stop(position_state)

            stop_decision = self._evaluate_stop_rule(row=row, position_state=position_state)
            take_profit_decision = self._evaluate_take_profit_rule(row=row, position_state=position_state)

            if stop_decision.triggered:
                latest_action = SignalAction.SELL
                latest_reason = stop_decision.reason
                position_state = None
                continue

            if take_profit_decision.triggered:
                latest_action = SignalAction.SELL
                latest_reason = take_profit_decision.reason
                position_state = None
                continue

            latest_action = SignalAction.HOLD
            latest_reason = self._build_hold_reason(position_state=position_state)

        return latest_action, latest_reason, position_state

    def _evaluate_entry_signal(self, row: pd.Series) -> bool:
        """Evaluate whether the row qualifies as a fresh entry signal."""
        if pd.isna(row["high_52w"]) or pd.isna(row["volume_avg_20"]):
            return False

        if not bool(row["breakout_52w"]):
            return False

        if self.settings.new_high_breakout.entry_rule.require_ytd_confirmation and not bool(row["breakout_ytd"]):
            return False

        if self.settings.new_high_breakout.entry_rule.use_volume_spike_filter and not bool(row["volume_spike"]):
            return False

        return True

    def _evaluate_stop_rule(self, row: pd.Series, position_state: PositionState) -> ExitDecision:
        """Evaluate the configured stop-loss rule."""
        current_close = float(row["close"])
        stop_rule = self.settings.new_high_breakout.stop_rule

        if stop_rule.mode is StopRuleMode.PERCENT:
            stop_price = position_state.entry_price * (1.0 - stop_rule.stop_loss_pct)
            if current_close <= stop_price:
                return ExitDecision(
                    triggered=True,
                    rule_name="stop_loss_percent",
                    reason=(
                        f"SELL triggered by stop_rule={stop_rule.mode.value}: "
                        f"close {current_close:.2f} <= stop {stop_price:.2f}"
                    ),
                )

        return ExitDecision(triggered=False, rule_name=stop_rule.mode.value, reason="")

    def _evaluate_take_profit_rule(self, row: pd.Series, position_state: PositionState) -> ExitDecision:
        """Evaluate the configured take-profit rule."""
        current_close = float(row["close"])
        take_profit_rule = self.settings.new_high_breakout.take_profit_rule

        if take_profit_rule.mode is TakeProfitRuleMode.FIXED:
            target_price = position_state.entry_price * (1.0 + take_profit_rule.fixed_profit_pct)
            if current_close >= target_price:
                return ExitDecision(
                    triggered=True,
                    rule_name="fixed_profit",
                    reason=(
                        f"SELL triggered by take_profit_rule={take_profit_rule.mode.value}: "
                        f"close {current_close:.2f} >= target {target_price:.2f}"
                    ),
                )

        if take_profit_rule.mode is TakeProfitRuleMode.TRAILING:
            trailing_stop_price = position_state.trailing_stop_price
            if trailing_stop_price is not None and current_close <= trailing_stop_price:
                return ExitDecision(
                    triggered=True,
                    rule_name="trailing_take_profit",
                    reason=(
                        f"SELL triggered by take_profit_rule={take_profit_rule.mode.value}: "
                        f"close {current_close:.2f} <= trailing_stop {trailing_stop_price:.2f}"
                    ),
                )

        if take_profit_rule.mode is TakeProfitRuleMode.FAILED_BREAKOUT:
            if position_state.holding_days >= take_profit_rule.failed_breakout_grace_days:
                # Assumption: failed breakout is defined as the close falling back below the original
                # breakout reference after the grace period, which is easier to tune than discretionary exits.
                if current_close < position_state.breakout_level:
                    return ExitDecision(
                        triggered=True,
                        rule_name="failed_breakout",
                        reason=(
                            f"SELL triggered by take_profit_rule={take_profit_rule.mode.value}: "
                            f"close {current_close:.2f} < breakout_level {position_state.breakout_level:.2f}"
                        ),
                    )

        return ExitDecision(triggered=False, rule_name=take_profit_rule.mode.value, reason="")

    def _update_trailing_stop(self, position_state: PositionState) -> None:
        """Update trailing stop price in-place based on the configured rule."""
        trailing_settings = self.settings.new_high_breakout.take_profit_rule.trailing
        if not trailing_settings.enabled:
            position_state.trailing_stop_price = None
            return

        activation_price = position_state.entry_price * (1.0 + trailing_settings.activation_profit_pct)
        if position_state.highest_close < activation_price:
            position_state.trailing_stop_price = None
            return

        position_state.trailing_stop_price = position_state.highest_close * (1.0 - trailing_settings.trailing_stop_pct)

    def _build_buy_reason(self, row: pd.Series) -> str:
        """Build a reason string for a BUY signal."""
        return (
            f"BUY triggered: breakout_52w={bool(row['breakout_52w'])}, "
            f"breakout_ytd={bool(row['breakout_ytd'])}, volume_spike={bool(row['volume_spike'])}"
        )

    def _build_watch_reason(self, row: pd.Series) -> str:
        """Build a reason string for a WATCH signal."""
        if bool(row["breakout_52w"]) and self.settings.new_high_breakout.entry_rule.use_volume_spike_filter:
            return (
                f"WATCH triggered: breakout detected but volume_spike={bool(row['volume_spike'])} "
                f"did not satisfy entry filter"
            )
        return (
            f"WATCH triggered: breakout_52w={bool(row['breakout_52w'])}, "
            f"breakout_ytd={bool(row['breakout_ytd'])}, entry_signal={bool(row['entry_signal'])}"
        )

    def _build_hold_reason(self, position_state: PositionState) -> str:
        """Build a reason string for a HOLD signal."""
        trailing_stop_price = self._serialize_trailing_stop(position_state)
        return (
            f"HOLD with open position: entry_price={position_state.entry_price:.2f}, "
            f"highest_close={position_state.highest_close:.2f}, trailing_stop={trailing_stop_price}"
        )

    def _calculate_confidence(self, action: SignalAction, latest_row: pd.Series) -> float:
        """Return a simple confidence score for UI display."""
        if action is SignalAction.BUY:
            confidence = 0.7
            if bool(latest_row["breakout_ytd"]):
                confidence += 0.15
            if bool(latest_row["volume_spike"]):
                confidence += 0.15
            return min(confidence, 1.0)

        if action is SignalAction.WATCH:
            return 0.4

        if action is SignalAction.SELL:
            return 0.8

        if action is SignalAction.HOLD:
            return 0.5

        return 0.0

    def _describe_stop_rule(self) -> str:
        """Return a readable stop-rule summary."""
        stop_rule = self.settings.new_high_breakout.stop_rule
        return f"{stop_rule.mode.value}:{stop_rule.stop_loss_pct:.2%}"

    def _describe_take_profit_rule(self) -> str:
        """Return a readable take-profit summary."""
        take_profit_rule = self.settings.new_high_breakout.take_profit_rule
        if take_profit_rule.mode is TakeProfitRuleMode.FIXED:
            return f"{take_profit_rule.mode.value}:{take_profit_rule.fixed_profit_pct:.2%}"
        if take_profit_rule.mode is TakeProfitRuleMode.TRAILING:
            trailing = take_profit_rule.trailing
            return (
                f"{take_profit_rule.mode.value}:"
                f"{trailing.trailing_stop_pct:.2%}/activation={trailing.activation_profit_pct:.2%}"
            )
        return f"{take_profit_rule.mode.value}:grace_days={take_profit_rule.failed_breakout_grace_days}"

    def _serialize_trailing_stop(self, position_state: PositionState | None) -> float | None:
        """Serialize the active trailing stop level."""
        if position_state is None or position_state.trailing_stop_price is None:
            return None
        return round(position_state.trailing_stop_price, 2)
