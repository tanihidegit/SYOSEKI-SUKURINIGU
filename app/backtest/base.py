"""Shared backtest interfaces and single-strategy simulation engine."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date

from app.backtest.models import BacktestPerformance, BacktestRunResult, BacktestTrade, EquityPoint
from app.config import BacktestSettings
from app.models import PriceBar, SignalAction, StockPriceSeries, TradingSignal
from app.strategies import BaseStrategy, StrategyContext


@dataclass(slots=True)
class OpenPosition:
    """Internal open position state."""

    symbol: str
    entry_signal_date: date
    entry_fill_date: date
    entry_price: float
    quantity: float
    entry_reason: str


@dataclass(slots=True)
class PendingOrder:
    """Internal next-session order generated from a signal."""

    symbol: str
    side: str
    signal_date: date
    execute_date: date
    reason: str
    signal_action: SignalAction
    notional: float | None = None
    forced_exit: bool = False


class BacktestEngine(ABC):
    """Interface for strategy backtest execution."""

    @abstractmethod
    def run(
        self,
        strategy: BaseStrategy,
        market_data: Sequence[StockPriceSeries],
        config: BacktestSettings,
        base_context: StrategyContext | None = None,
        context_builder: Callable[[date], StrategyContext] | None = None,
    ) -> BacktestRunResult:
        """Run a backtest for the provided strategy and market data."""


class WalkForwardBacktestEngine(BacktestEngine):
    """Walk-forward engine that evaluates signals and executes on the next session open."""

    def run(
        self,
        strategy: BaseStrategy,
        market_data: Sequence[StockPriceSeries],
        config: BacktestSettings,
        base_context: StrategyContext | None = None,
        context_builder: Callable[[date], StrategyContext] | None = None,
    ) -> BacktestRunResult:
        """Evaluate one strategy with deterministic next-session execution."""
        if not market_data:
            raise ValueError("market_data must not be empty")

        common_dates = self._build_common_trading_dates(market_data)
        if len(common_dates) < strategy.required_lookback_days + 1:
            raise ValueError(
                f"backtest requires at least {strategy.required_lookback_days + 1} common trading days for {strategy.strategy_id.value}"
            )

        series_by_symbol = {series.symbol: series for series in market_data}
        bars_by_symbol = {series.symbol: self._build_bar_map(series) for series in market_data}
        evaluated_dates = common_dates[strategy.required_lookback_days - 1 : -1]
        pending_orders: list[PendingOrder] = []
        open_positions: dict[str, OpenPosition] = {}
        signals: list[TradingSignal] = []
        trades: list[BacktestTrade] = []
        equity_curve: list[EquityPoint] = []
        cash = float(config.initial_capital)

        for index, as_of in enumerate(evaluated_dates):
            current_context = self._build_context(
                as_of=as_of,
                base_context=base_context,
                context_builder=context_builder,
            )
            next_trade_date = common_dates[common_dates.index(as_of) + 1]
            cash = self._execute_pending_orders(
                cash=cash,
                trade_date=as_of,
                pending_orders=pending_orders,
                open_positions=open_positions,
                bars_by_symbol=bars_by_symbol,
                trades=trades,
            )

            day_market_data = [series_by_symbol[symbol].slice_until(as_of) for symbol in series_by_symbol]
            day_signals = strategy.generate_signals(market_data=day_market_data, context=current_context)
            signals.extend(day_signals)

            self._schedule_risk_exits(
                as_of=as_of,
                next_trade_date=next_trade_date,
                config=config,
                open_positions=open_positions,
                pending_orders=pending_orders,
                bars_by_symbol=bars_by_symbol,
            )
            self._schedule_signal_orders(
                as_of=as_of,
                next_trade_date=next_trade_date,
                day_signals=day_signals,
                config=config,
                cash=cash,
                open_positions=open_positions,
                pending_orders=pending_orders,
                bars_by_symbol=bars_by_symbol,
            )

            equity_curve.append(
                self._build_equity_point(
                    trade_date=as_of,
                    cash=cash,
                    open_positions=open_positions,
                    bars_by_symbol=bars_by_symbol,
                )
            )

        final_date = common_dates[-1]
        cash = self._execute_pending_orders(
            cash=cash,
            trade_date=final_date,
            pending_orders=pending_orders,
            open_positions=open_positions,
            bars_by_symbol=bars_by_symbol,
            trades=trades,
        )
        final_cash_ref = {"cash": cash}
        self._force_close_positions(
            final_date=final_date,
            open_positions=open_positions,
            bars_by_symbol=bars_by_symbol,
            trades=trades,
            cash_ref=final_cash_ref,
        )
        cash = final_cash_ref["cash"]
        equity_curve.append(
            self._build_equity_point(
                trade_date=final_date,
                cash=cash,
                open_positions={},
                bars_by_symbol=bars_by_symbol,
            )
        )
        equity_curve = self._with_drawdowns(equity_curve)

        performance = self._build_performance(
            starting_capital=float(config.initial_capital),
            trades=trades,
            equity_curve=equity_curve,
        )

        return BacktestRunResult(
            strategy_id=strategy.strategy_id.value,
            start_date=evaluated_dates[0],
            end_date=final_date,
            evaluated_dates=evaluated_dates,
            signals=signals,
            trades=trades,
            equity_curve=equity_curve,
            performance=performance,
            evaluation_count=len(evaluated_dates),
        )

    def _build_context(
        self,
        as_of: date,
        base_context: StrategyContext | None,
        context_builder: Callable[[date], StrategyContext] | None,
    ) -> StrategyContext:
        """Resolve the execution context for one backtest date."""
        if context_builder is not None:
            return context_builder(as_of)
        if base_context is None:
            return StrategyContext(as_of=as_of)
        return base_context.model_copy(update={"as_of": as_of})

    def _execute_pending_orders(
        self,
        cash: float,
        trade_date: date,
        pending_orders: list[PendingOrder],
        open_positions: dict[str, OpenPosition],
        bars_by_symbol: dict[str, dict[date, PriceBar]],
        trades: list[BacktestTrade],
    ) -> float:
        """Execute orders scheduled for the current trade date at the session open."""
        todays_orders = [order for order in pending_orders if order.execute_date == trade_date]
        remaining_orders: list[PendingOrder] = []
        for order in pending_orders:
            if order.execute_date != trade_date:
                remaining_orders.append(order)

        for order in sorted(todays_orders, key=lambda current: 0 if current.side == "sell" else 1):
            bar = bars_by_symbol[order.symbol][trade_date]
            open_price = float(bar.open)

            if order.side == "sell":
                position = open_positions.pop(order.symbol, None)
                if position is None:
                    continue
                proceeds = position.quantity * open_price
                cash += proceeds
                holding_days = max((trade_date - position.entry_fill_date).days, 1)
                gross_profit = proceeds - (position.entry_price * position.quantity)
                return_pct = (open_price / position.entry_price) - 1.0
                trades.append(
                    BacktestTrade(
                        symbol=order.symbol,
                        entry_signal_date=position.entry_signal_date,
                        entry_fill_date=position.entry_fill_date,
                        entry_price=position.entry_price,
                        exit_signal_date=order.signal_date,
                        exit_fill_date=trade_date,
                        exit_price=open_price,
                        quantity=position.quantity,
                        holding_days=holding_days,
                        gross_profit=gross_profit,
                        return_pct=return_pct,
                        entry_reason=position.entry_reason,
                        exit_reason=order.reason,
                        forced_exit=order.forced_exit,
                    )
                )
                continue

            if order.side == "buy":
                if order.symbol in open_positions:
                    continue
                target_notional = 0.0 if order.notional is None else min(order.notional, cash)
                quantity = target_notional / open_price if open_price > 0 else 0.0
                if quantity <= 0:
                    continue
                # Assumption: the backtest uses fractional position sizing so the engine can stay
                # strategy-focused without hardcoding lot-size rules that belong in brokerage logic.
                cash -= target_notional
                open_positions[order.symbol] = OpenPosition(
                    symbol=order.symbol,
                    entry_signal_date=order.signal_date,
                    entry_fill_date=trade_date,
                    entry_price=open_price,
                    quantity=quantity,
                    entry_reason=order.reason,
                )
                continue

        pending_orders[:] = remaining_orders
        return cash

    def _schedule_risk_exits(
        self,
        as_of: date,
        next_trade_date: date,
        config: BacktestSettings,
        open_positions: dict[str, OpenPosition],
        pending_orders: list[PendingOrder],
        bars_by_symbol: dict[str, dict[date, PriceBar]],
    ) -> None:
        """Schedule stop-loss and take-profit exits using close-based end-of-day checks.

        Assumption: risk controls are evaluated after the close and executed at the next session open
        so the engine does not depend on intraday fill assumptions that could leak future information.
        """
        for symbol, position in open_positions.items():
            if self._has_pending_order(symbol=symbol, side="sell", pending_orders=pending_orders):
                continue

            close_price = float(bars_by_symbol[symbol][as_of].close)
            stop_triggered = config.stop_loss is not None and close_price <= position.entry_price * (1.0 - config.stop_loss)
            take_profit_triggered = config.take_profit is not None and close_price >= position.entry_price * (1.0 + config.take_profit)

            if stop_triggered:
                pending_orders.append(
                    PendingOrder(
                        symbol=symbol,
                        side="sell",
                        signal_date=as_of,
                        execute_date=next_trade_date,
                        reason=f"Engine stop_loss triggered at close {close_price:.2f}",
                        signal_action=SignalAction.SELL,
                    )
                )
                continue

            if take_profit_triggered:
                pending_orders.append(
                    PendingOrder(
                        symbol=symbol,
                        side="sell",
                        signal_date=as_of,
                        execute_date=next_trade_date,
                        reason=f"Engine take_profit triggered at close {close_price:.2f}",
                        signal_action=SignalAction.SELL,
                    )
                )

    def _schedule_signal_orders(
        self,
        as_of: date,
        next_trade_date: date,
        day_signals: list[TradingSignal],
        config: BacktestSettings,
        cash: float,
        open_positions: dict[str, OpenPosition],
        pending_orders: list[PendingOrder],
        bars_by_symbol: dict[str, dict[date, PriceBar]],
    ) -> None:
        """Schedule next-session entry and exit orders from the strategy signals."""
        available_cash = cash
        for signal in sorted(day_signals, key=self._signal_priority):
            symbol = signal.symbol

            if signal.action in {SignalAction.SELL, SignalAction.SELL_REVIEW, SignalAction.EXCLUDE}:
                if symbol not in open_positions:
                    continue
                if self._has_pending_order(symbol=symbol, side="sell", pending_orders=pending_orders):
                    continue
                pending_orders.append(
                    PendingOrder(
                        symbol=symbol,
                        side="sell",
                        signal_date=as_of,
                        execute_date=next_trade_date,
                        reason=signal.reason,
                        signal_action=signal.action,
                    )
                )
                continue

            if signal.action not in {SignalAction.BUY, SignalAction.BUY_CANDIDATE}:
                continue
            if symbol in open_positions:
                continue
            if self._has_pending_order(symbol=symbol, side="buy", pending_orders=pending_orders):
                continue
            if len(open_positions) + self._count_pending_orders(side="buy", pending_orders=pending_orders) >= config.max_positions:
                continue

            next_open = float(bars_by_symbol[symbol][next_trade_date].open)
            target_notional = min(
                available_cash,
                self._estimate_total_equity(cash=cash, open_positions=open_positions, bars_by_symbol=bars_by_symbol, as_of=as_of)
                * config.position_size,
            )
            if target_notional <= 0 or next_open <= 0:
                continue

            pending_orders.append(
                PendingOrder(
                    symbol=symbol,
                    side="buy",
                    signal_date=as_of,
                    execute_date=next_trade_date,
                    reason=signal.reason,
                    signal_action=signal.action,
                    notional=target_notional,
                )
            )
            available_cash -= target_notional

    def _build_equity_point(
        self,
        trade_date: date,
        cash: float,
        open_positions: dict[str, OpenPosition],
        bars_by_symbol: dict[str, dict[date, PriceBar]],
    ) -> EquityPoint:
        """Build one end-of-day equity curve point."""
        market_value = sum(
            position.quantity * float(bars_by_symbol[symbol][trade_date].close)
            for symbol, position in open_positions.items()
        )
        total_equity = cash + market_value
        return EquityPoint(
            trade_date=trade_date,
            cash=max(cash, 0.0),
            market_value=max(market_value, 0.0),
            total_equity=max(total_equity, 0.0),
            drawdown=0.0,
        )

    def _with_drawdowns(self, equity_curve: list[EquityPoint]) -> list[EquityPoint]:
        """Return equity points with drawdown values filled in."""
        if not equity_curve:
            return []

        peak = equity_curve[0].total_equity
        points: list[EquityPoint] = []
        for point in equity_curve:
            peak = max(peak, point.total_equity)
            drawdown = 0.0 if peak <= 0 else (peak - point.total_equity) / peak
            points.append(point.model_copy(update={"drawdown": drawdown}))
        return points

    def _force_close_positions(
        self,
        final_date: date,
        open_positions: dict[str, OpenPosition],
        bars_by_symbol: dict[str, dict[date, PriceBar]],
        trades: list[BacktestTrade],
        cash_ref: dict[str, float],
    ) -> None:
        """Force close remaining positions at the end of the test horizon.

        Assumption: positions still open at the backtest horizon are marked and closed at the final
        session close so summary metrics can be computed from completed trades.
        """
        for symbol, position in list(open_positions.items()):
            exit_price = float(bars_by_symbol[symbol][final_date].close)
            proceeds = position.quantity * exit_price
            cash_ref["cash"] += proceeds
            holding_days = max((final_date - position.entry_fill_date).days, 1)
            gross_profit = proceeds - (position.entry_price * position.quantity)
            return_pct = (exit_price / position.entry_price) - 1.0
            trades.append(
                BacktestTrade(
                    symbol=symbol,
                    entry_signal_date=position.entry_signal_date,
                    entry_fill_date=position.entry_fill_date,
                    entry_price=position.entry_price,
                    exit_signal_date=final_date,
                    exit_fill_date=final_date,
                    exit_price=exit_price,
                    quantity=position.quantity,
                    holding_days=holding_days,
                    gross_profit=gross_profit,
                    return_pct=return_pct,
                    entry_reason=position.entry_reason,
                    exit_reason="Forced exit at backtest horizon",
                    forced_exit=True,
                )
            )
            del open_positions[symbol]

    def _build_performance(
        self,
        starting_capital: float,
        trades: list[BacktestTrade],
        equity_curve: list[EquityPoint],
    ) -> BacktestPerformance:
        """Aggregate trade and equity curve metrics."""
        winning_trades = [trade for trade in trades if trade.gross_profit > 0]
        losing_trades = [trade for trade in trades if trade.gross_profit < 0]
        gross_profit = sum(trade.gross_profit for trade in winning_trades)
        gross_loss = abs(sum(trade.gross_profit for trade in losing_trades))
        ending_capital = equity_curve[-1].total_equity if equity_curve else starting_capital
        win_rate = len(winning_trades) / len(trades) if trades else 0.0
        profit_factor = gross_profit / gross_loss if gross_loss > 0 else (float("inf") if gross_profit > 0 else 0.0)
        average_gain = sum(trade.return_pct for trade in winning_trades) / len(winning_trades) if winning_trades else 0.0
        average_loss = sum(trade.return_pct for trade in losing_trades) / len(losing_trades) if losing_trades else 0.0
        max_drawdown = self._calculate_max_drawdown(equity_curve)
        cagr = self._calculate_cagr(
            starting_capital=starting_capital,
            ending_capital=ending_capital,
            equity_curve=equity_curve,
        )

        return BacktestPerformance(
            starting_capital=starting_capital,
            ending_capital=ending_capital,
            total_return=(ending_capital / starting_capital) - 1.0,
            win_rate=win_rate,
            profit_factor=profit_factor,
            average_gain=average_gain,
            average_loss=average_loss,
            max_drawdown=max_drawdown,
            cagr=cagr,
            total_trades=len(trades),
            winning_trades=len(winning_trades),
            losing_trades=len(losing_trades),
        )

    @staticmethod
    def _calculate_max_drawdown(equity_curve: list[EquityPoint]) -> float:
        """Return the maximum drawdown from the equity curve."""
        if not equity_curve:
            return 0.0

        peak = equity_curve[0].total_equity
        max_drawdown = 0.0
        for point in equity_curve:
            peak = max(peak, point.total_equity)
            if peak <= 0:
                continue
            max_drawdown = max(max_drawdown, (peak - point.total_equity) / peak)
        return max_drawdown

    @staticmethod
    def _calculate_cagr(
        starting_capital: float,
        ending_capital: float,
        equity_curve: list[EquityPoint],
    ) -> float:
        """Return CAGR across the backtest period."""
        if not equity_curve or starting_capital <= 0 or ending_capital <= 0:
            return 0.0

        days = (equity_curve[-1].trade_date - equity_curve[0].trade_date).days
        if days <= 0:
            return 0.0
        years = days / 365.25
        return (ending_capital / starting_capital) ** (1.0 / years) - 1.0

    @staticmethod
    def _build_bar_map(series: StockPriceSeries) -> dict[date, PriceBar]:
        """Return a trade-date to bar mapping for fast lookup."""
        return {bar.trade_date: bar for bar in series.bars}

    @staticmethod
    def _build_common_trading_dates(market_data: Sequence[StockPriceSeries]) -> list[date]:
        """Return sorted trading dates shared across all series."""
        common_dates: set[date] | None = None
        for series in market_data:
            series_dates = {bar.trade_date for bar in series.bars}
            common_dates = series_dates if common_dates is None else common_dates & series_dates

        if not common_dates:
            raise ValueError("market_data does not contain overlapping trading dates")

        return sorted(common_dates)

    @staticmethod
    def _signal_priority(signal: TradingSignal) -> tuple[int, float, str]:
        """Return a deterministic priority for same-day orders."""
        action_priority = {
            SignalAction.BUY: 0,
            SignalAction.BUY_CANDIDATE: 1,
            SignalAction.SELL: 2,
            SignalAction.SELL_REVIEW: 3,
            SignalAction.EXCLUDE: 4,
            SignalAction.WATCH: 5,
            SignalAction.HOLD: 6,
        }
        return (action_priority.get(signal.action, 99), -signal.confidence, signal.symbol)

    @staticmethod
    def _has_pending_order(symbol: str, side: str, pending_orders: list[PendingOrder]) -> bool:
        """Return whether an order for the symbol and side is already queued."""
        return any(order.symbol == symbol and order.side == side for order in pending_orders)

    @staticmethod
    def _count_pending_orders(side: str, pending_orders: list[PendingOrder]) -> int:
        """Count pending orders for one side."""
        return sum(1 for order in pending_orders if order.side == side)

    @staticmethod
    def _estimate_total_equity(
        cash: float,
        open_positions: dict[str, OpenPosition],
        bars_by_symbol: dict[str, dict[date, PriceBar]],
        as_of: date,
    ) -> float:
        """Estimate total equity at the current close."""
        market_value = sum(
            position.quantity * float(bars_by_symbol[symbol][as_of].close)
            for symbol, position in open_positions.items()
        )
        return cash + market_value
