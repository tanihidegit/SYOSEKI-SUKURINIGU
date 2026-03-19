"""Streamlit UI for switching and configuring strategy engines."""

from __future__ import annotations

from datetime import date

import pandas as pd
import streamlit as st

from app.application import StrategyApplication, StrategyRunRequest, StrategyRunResult
from app.config import (
    AppSettings,
    EntryRuleSettings,
    NewHighBreakoutSettings,
    ShareholderBenefitDemandSettings,
    StopRuleMode,
    StopRuleSettings,
    TakeProfitRuleMode,
    TakeProfitRuleSettings,
    TrailingStopSettings,
    get_settings,
)
from app.data import create_market_data_provider
from app.models import TradingSignal
from app.strategies import StrategyDefinition, StrategyId


BASE_SETTINGS = get_settings()


def render_app() -> None:
    """Render the strategy workbench UI."""
    st.set_page_config(page_title=BASE_SETTINGS.app_name, layout="wide")
    st.title("Japanese Equity Strategy Workbench")
    st.caption("Select one strategy, adjust its configuration, and review structured signals with a swappable data provider.")

    strategy_definitions = _build_application(settings=BASE_SETTINGS).list_strategy_definitions()
    selected_definition = _render_strategy_selector(strategy_definitions=strategy_definitions)

    with st.sidebar:
        st.header("Inputs")
        selected_symbols = st.multiselect(
            label="Symbols",
            options=BASE_SETTINGS.default_symbols,
            default=list(BASE_SETTINGS.default_symbols[:4]),
            help="Default symbol universe from the active data provider settings.",
        )

        today = date.today()
        start_date = st.date_input(
            label="Start date",
            value=BASE_SETTINGS.default_start_date,
            max_value=today,
        )
        end_date = st.date_input(
            label="End date",
            value=today,
            min_value=start_date,
            max_value=today,
        )

        st.header("Strategy Config")
        active_settings = _render_strategy_settings(
            base_settings=BASE_SETTINGS,
            strategy_id=selected_definition.strategy_id,
        )

        run_clicked = st.button("Run strategy", type="primary", use_container_width=True)

    if not run_clicked:
        st.info("Select a strategy, adjust inputs, and click Run strategy.")
        return

    if not selected_symbols:
        st.error("Select at least one symbol.")
        return

    application = _build_application(settings=active_settings)
    _run_selected_strategy(
        application=application,
        strategy_id=selected_definition.strategy_id,
        selected_symbols=selected_symbols,
        start_date=start_date,
        end_date=end_date,
    )


def _build_application(settings: AppSettings) -> StrategyApplication:
    """Build an application instance with matching settings and provider."""
    return StrategyApplication(
        provider=create_market_data_provider(settings=settings),
        settings=settings,
    )


def _render_strategy_selector(strategy_definitions: list[StrategyDefinition]) -> StrategyDefinition:
    """Render the strategy select box and return the chosen definition."""
    selected_definition = st.selectbox(
        label="Strategy",
        options=strategy_definitions,
        format_func=lambda definition: f"{definition.display_name} ({definition.strategy_id.value})",
    )
    st.write(selected_definition.description)
    st.caption(f"Required lookback days: {selected_definition.required_lookback_days}")
    return selected_definition


def _render_strategy_settings(base_settings: AppSettings, strategy_id: StrategyId) -> AppSettings:
    """Render strategy-specific settings and return an updated settings object."""
    if strategy_id is StrategyId.NEW_HIGH_BREAKOUT:
        return _render_new_high_breakout_settings(base_settings)
    if strategy_id is StrategyId.EARNINGS_MOMENTUM:
        return _render_earnings_momentum_settings(base_settings)
    if strategy_id is StrategyId.SHAREHOLDER_BENEFIT_DEMAND:
        return _render_shareholder_benefit_settings(base_settings)
    return _render_long_term_settings(base_settings)


def _render_new_high_breakout_settings(base_settings: AppSettings) -> AppSettings:
    """Render config inputs for the new high breakout strategy."""
    current = base_settings.new_high_breakout
    entry_rule = current.entry_rule
    stop_rule = current.stop_rule
    take_profit_rule = current.take_profit_rule
    trailing = take_profit_rule.trailing

    lookback_days_52w = st.number_input(
        "52-week lookback days",
        min_value=120,
        max_value=400,
        value=current.lookback_days_52w,
        step=1,
    )
    volume_average_window = st.number_input(
        "Volume average window",
        min_value=5,
        max_value=max(5, int(lookback_days_52w) - 1),
        value=min(current.volume_average_window, max(5, int(lookback_days_52w) - 1)),
        step=1,
    )
    require_ytd_confirmation = st.checkbox(
        "Require YTD confirmation",
        value=entry_rule.require_ytd_confirmation,
    )
    use_volume_spike_filter = st.checkbox(
        "Use volume spike filter",
        value=entry_rule.use_volume_spike_filter,
    )
    volume_spike_multiplier = st.number_input(
        "Volume spike multiplier",
        min_value=1.0,
        max_value=5.0,
        value=float(entry_rule.volume_spike_multiplier),
        step=0.1,
        format="%.2f",
    )
    stop_loss_pct = st.number_input(
        "Stop loss pct",
        min_value=0.01,
        max_value=0.50,
        value=float(stop_rule.stop_loss_pct),
        step=0.01,
        format="%.2f",
    )
    take_profit_mode = st.selectbox(
        "Take profit mode",
        options=list(TakeProfitRuleMode),
        index=list(TakeProfitRuleMode).index(take_profit_rule.mode),
        format_func=lambda mode: mode.value,
    )
    fixed_profit_pct = st.number_input(
        "Fixed profit pct",
        min_value=0.01,
        max_value=1.00,
        value=float(take_profit_rule.fixed_profit_pct),
        step=0.01,
        format="%.2f",
    )
    failed_breakout_grace_days = st.number_input(
        "Failed breakout grace days",
        min_value=1,
        max_value=60,
        value=take_profit_rule.failed_breakout_grace_days,
        step=1,
    )
    trailing_enabled = st.checkbox("Trailing stop enabled", value=trailing.enabled)
    trailing_stop_pct = st.number_input(
        "Trailing stop pct",
        min_value=0.01,
        max_value=0.50,
        value=float(trailing.trailing_stop_pct),
        step=0.01,
        format="%.2f",
    )
    activation_profit_pct = st.number_input(
        "Trailing activation profit pct",
        min_value=0.0,
        max_value=1.00,
        value=float(trailing.activation_profit_pct),
        step=0.01,
        format="%.2f",
    )

    return base_settings.model_copy(
        update={
            "new_high_breakout": NewHighBreakoutSettings(
                lookback_days_52w=int(lookback_days_52w),
                volume_average_window=int(volume_average_window),
                entry_rule=EntryRuleSettings(
                    require_ytd_confirmation=require_ytd_confirmation,
                    use_volume_spike_filter=use_volume_spike_filter,
                    volume_spike_multiplier=float(volume_spike_multiplier),
                ),
                stop_rule=StopRuleSettings(
                    mode=StopRuleMode.PERCENT,
                    stop_loss_pct=float(stop_loss_pct),
                ),
                take_profit_rule=TakeProfitRuleSettings(
                    mode=take_profit_mode,
                    fixed_profit_pct=float(fixed_profit_pct),
                    failed_breakout_grace_days=int(failed_breakout_grace_days),
                    trailing=TrailingStopSettings(
                        enabled=trailing_enabled,
                        trailing_stop_pct=float(trailing_stop_pct),
                        activation_profit_pct=float(activation_profit_pct),
                    ),
                ),
            )
        }
    )


def _render_earnings_momentum_settings(base_settings: AppSettings) -> AppSettings:
    """Render config inputs for the earnings momentum strategy."""
    current = base_settings.earnings_momentum

    max_entry_business_days_after_event = st.number_input(
        "Entry window business days",
        min_value=1,
        max_value=10,
        value=current.max_entry_business_days_after_event,
        step=1,
    )
    sales_surprise_threshold_pct = st.number_input(
        "Sales surprise threshold",
        min_value=0.0,
        max_value=1.0,
        value=float(current.sales_surprise_threshold_pct),
        step=0.01,
        format="%.2f",
    )
    profit_surprise_threshold_pct = st.number_input(
        "Profit surprise threshold",
        min_value=0.0,
        max_value=1.0,
        value=float(current.profit_surprise_threshold_pct),
        step=0.01,
        format="%.2f",
    )
    year_over_year_growth_threshold_pct = st.number_input(
        "YoY growth threshold",
        min_value=0.0,
        max_value=1.0,
        value=float(current.year_over_year_growth_threshold_pct),
        step=0.01,
        format="%.2f",
    )
    buy_candidate_min_conditions = st.number_input(
        "BUY_CANDIDATE min conditions",
        min_value=1,
        max_value=4,
        value=current.buy_candidate_min_conditions,
        step=1,
    )
    watch_min_conditions = st.number_input(
        "WATCH min conditions",
        min_value=1,
        max_value=int(buy_candidate_min_conditions),
        value=min(current.watch_min_conditions, int(buy_candidate_min_conditions)),
        step=1,
    )
    exclude_price_jump_pct = st.number_input(
        "Exclude price jump pct",
        min_value=0.01,
        max_value=1.0,
        value=float(current.exclude_price_jump_pct),
        step=0.01,
        format="%.2f",
    )
    price_take_profit_pct = st.number_input(
        "Price take profit pct",
        min_value=0.01,
        max_value=1.0,
        value=float(current.price_take_profit_pct),
        step=0.01,
        format="%.2f",
    )
    time_exit_business_days = st.number_input(
        "Time exit business days",
        min_value=5,
        max_value=120,
        value=current.time_exit_business_days,
        step=1,
    )
    review_day_offsets = st.text_input(
        "Review day offsets",
        value=", ".join(str(offset) for offset in current.review_day_offsets),
        help="Comma separated business day offsets.",
    )

    return base_settings.model_copy(
        update={
            "earnings_momentum": current.model_copy(
                update={
                    "max_entry_business_days_after_event": int(max_entry_business_days_after_event),
                    "sales_surprise_threshold_pct": float(sales_surprise_threshold_pct),
                    "profit_surprise_threshold_pct": float(profit_surprise_threshold_pct),
                    "year_over_year_growth_threshold_pct": float(year_over_year_growth_threshold_pct),
                    "buy_candidate_min_conditions": int(buy_candidate_min_conditions),
                    "watch_min_conditions": int(watch_min_conditions),
                    "exclude_price_jump_pct": float(exclude_price_jump_pct),
                    "price_take_profit_pct": float(price_take_profit_pct),
                    "time_exit_business_days": int(time_exit_business_days),
                    "review_day_offsets": _parse_int_tuple(review_day_offsets, fallback=current.review_day_offsets),
                }
            )
        }
    )


def _render_shareholder_benefit_settings(base_settings: AppSettings) -> AppSettings:
    """Render config inputs for the shareholder benefit demand strategy."""
    current = base_settings.shareholder_benefit_demand

    watch_window_min_days = st.number_input(
        "Watch window min days",
        min_value=30,
        max_value=240,
        value=current.watch_window_min_days_before_ex_rights,
        step=1,
    )
    watch_window_max_days = st.number_input(
        "Watch window max days",
        min_value=int(watch_window_min_days) + 1,
        max_value=365,
        value=max(current.watch_window_max_days_before_ex_rights, int(watch_window_min_days) + 1),
        step=1,
    )
    sell_window_max_default = min(current.sell_window_max_days_before_ex_rights, int(watch_window_min_days) - 1)
    sell_window_min_days = st.number_input(
        "Sell window min days",
        min_value=1,
        max_value=max(1, min(60, sell_window_max_default - 1)),
        value=min(current.sell_window_min_days_before_ex_rights, max(1, sell_window_max_default - 1)),
        step=1,
    )
    sell_window_max_days = st.number_input(
        "Sell window max days",
        min_value=int(sell_window_min_days) + 1,
        max_value=max(int(sell_window_min_days) + 1, int(watch_window_min_days) - 1),
        value=max(
            min(current.sell_window_max_days_before_ex_rights, int(watch_window_min_days) - 1),
            int(sell_window_min_days) + 1,
        ),
        step=1,
    )
    price_pullback_threshold_pct = st.number_input(
        "Pullback threshold pct",
        min_value=0.01,
        max_value=0.50,
        value=float(current.price_pullback_threshold_pct),
        step=0.01,
        format="%.2f",
    )
    early_sell_rise_threshold_pct = st.number_input(
        "Early sell rise threshold pct",
        min_value=0.01,
        max_value=1.0,
        value=float(current.early_sell_rise_threshold_pct),
        step=0.01,
        format="%.2f",
    )
    correction_regime_required_for_buy = st.checkbox(
        "Require correction regime for buy",
        value=current.correction_regime_required_for_buy,
    )

    return base_settings.model_copy(
        update={
            "shareholder_benefit_demand": ShareholderBenefitDemandSettings(
                watch_window_min_days_before_ex_rights=int(watch_window_min_days),
                watch_window_max_days_before_ex_rights=int(watch_window_max_days),
                sell_window_min_days_before_ex_rights=int(sell_window_min_days),
                sell_window_max_days_before_ex_rights=int(sell_window_max_days),
                price_pullback_threshold_pct=float(price_pullback_threshold_pct),
                early_sell_rise_threshold_pct=float(early_sell_rise_threshold_pct),
                correction_regime_required_for_buy=correction_regime_required_for_buy,
            )
        }
    )


def _render_long_term_settings(base_settings: AppSettings) -> AppSettings:
    """Render config inputs for the long-term investment strategy."""
    current = base_settings.long_term_investment

    target_market_cap_min = st.number_input(
        "Target market cap min",
        min_value=1_000_000_000.0,
        max_value=100_000_000_000.0,
        value=float(current.target_market_cap_min),
        step=1_000_000_000.0,
        format="%.0f",
    )
    target_market_cap_max = st.number_input(
        "Target market cap max",
        min_value=float(target_market_cap_min) + 1_000_000_000.0,
        max_value=300_000_000_000.0,
        value=max(float(current.target_market_cap_max), float(target_market_cap_min) + 1_000_000_000.0),
        step=1_000_000_000.0,
        format="%.0f",
    )
    target_listing_years_min = st.number_input(
        "Listing years min",
        min_value=0.5,
        max_value=10.0,
        value=float(current.target_listing_years_min),
        step=0.5,
        format="%.1f",
    )
    target_listing_years_max = st.number_input(
        "Listing years max",
        min_value=float(target_listing_years_min) + 0.5,
        max_value=15.0,
        value=max(float(current.target_listing_years_max), float(target_listing_years_min) + 0.5),
        step=0.5,
        format="%.1f",
    )
    target_per_min = st.number_input(
        "PER min",
        min_value=1.0,
        max_value=50.0,
        value=float(current.target_per_min),
        step=1.0,
        format="%.1f",
    )
    target_per_max = st.number_input(
        "PER max",
        min_value=float(target_per_min) + 1.0,
        max_value=80.0,
        value=max(float(current.target_per_max), float(target_per_min) + 1.0),
        step=1.0,
        format="%.1f",
    )
    minimum_sales_growth = st.number_input(
        "Minimum sales growth",
        min_value=-0.50,
        max_value=1.00,
        value=float(current.minimum_sales_growth),
        step=0.01,
        format="%.2f",
    )
    minimum_profit_growth = st.number_input(
        "Minimum profit growth",
        min_value=-0.50,
        max_value=1.00,
        value=float(current.minimum_profit_growth),
        step=0.01,
        format="%.2f",
    )
    quarterly_report_score_min = st.number_input(
        "Quarterly report score min",
        min_value=0.0,
        max_value=100.0,
        value=float(current.quarterly_report_score_min),
        step=1.0,
        format="%.1f",
    )
    buy_candidate_min_score = st.number_input(
        "BUY_CANDIDATE min score",
        min_value=1,
        max_value=10,
        value=current.buy_candidate_min_score,
        step=1,
    )
    watch_min_score = st.number_input(
        "WATCH min score",
        min_value=1,
        max_value=int(buy_candidate_min_score),
        value=min(current.watch_min_score, int(buy_candidate_min_score)),
        step=1,
    )
    hold_min_score = st.number_input(
        "HOLD min score",
        min_value=1,
        max_value=int(watch_min_score),
        value=min(current.hold_min_score, int(watch_min_score)),
        step=1,
    )
    sell_review_per_threshold = st.number_input(
        "SELL_REVIEW PER threshold",
        min_value=5.0,
        max_value=100.0,
        value=float(current.sell_review_per_threshold),
        step=1.0,
        format="%.1f",
    )
    sell_review_growth_floor = st.number_input(
        "SELL_REVIEW growth floor",
        min_value=-1.0,
        max_value=0.50,
        value=float(current.sell_review_growth_floor),
        step=0.01,
        format="%.2f",
    )
    sell_review_quarterly_report_score_threshold = st.number_input(
        "SELL_REVIEW quarterly score threshold",
        min_value=0.0,
        max_value=float(quarterly_report_score_min),
        value=min(float(current.sell_review_quarterly_report_score_threshold), float(quarterly_report_score_min)),
        step=1.0,
        format="%.1f",
    )

    return base_settings.model_copy(
        update={
            "long_term_investment": current.model_copy(
                update={
                    "target_market_cap_min": float(target_market_cap_min),
                    "target_market_cap_max": float(target_market_cap_max),
                    "target_listing_years_min": float(target_listing_years_min),
                    "target_listing_years_max": float(target_listing_years_max),
                    "target_per_min": float(target_per_min),
                    "target_per_max": float(target_per_max),
                    "minimum_sales_growth": float(minimum_sales_growth),
                    "minimum_profit_growth": float(minimum_profit_growth),
                    "quarterly_report_score_min": float(quarterly_report_score_min),
                    "buy_candidate_min_score": int(buy_candidate_min_score),
                    "watch_min_score": int(watch_min_score),
                    "hold_min_score": int(hold_min_score),
                    "sell_review_per_threshold": float(sell_review_per_threshold),
                    "sell_review_growth_floor": float(sell_review_growth_floor),
                    "sell_review_quarterly_report_score_threshold": float(
                        sell_review_quarterly_report_score_threshold
                    ),
                }
            )
        }
    )


def _run_selected_strategy(
    application: StrategyApplication,
    strategy_id: StrategyId,
    selected_symbols: list[str],
    start_date: date,
    end_date: date,
) -> None:
    """Execute the application service and display results."""
    try:
        result = application.execute(
            StrategyRunRequest(
                strategy_id=strategy_id,
                symbols=selected_symbols,
                start_date=start_date,
                end_date=end_date,
            )
        )
    except ValueError as error:
        st.error(str(error))
        return

    signals_frame = _signals_to_frame(result.signals)
    st.success(f"Executed {result.strategy.display_name} on {result.as_of.isoformat()}")
    _render_signal_summary(signals_frame=signals_frame)
    _render_signal_table(signals_frame=signals_frame)
    _render_csv_export(signals_frame=signals_frame, strategy_id=strategy_id, as_of=result.as_of)
    _render_price_preview(result=result)


def _render_signal_summary(signals_frame: pd.DataFrame) -> None:
    """Render summary metrics for signal counts."""
    st.subheader("Signal Summary")
    if signals_frame.empty:
        st.info("No signals returned.")
        return

    counts = signals_frame["signal"].value_counts().sort_index()
    columns = st.columns(len(counts))
    for index, (signal_name, signal_count) in enumerate(counts.items()):
        columns[index].metric(label=signal_name, value=int(signal_count))


def _render_signal_table(signals_frame: pd.DataFrame) -> None:
    """Render the main signal table."""
    st.subheader("Signals")
    if signals_frame.empty:
        st.info("No rows to display.")
        return

    ordered_columns = [
        column
        for column in [
            "ticker",
            "signal",
            "price",
            "confidence",
            "reason",
            "as_of",
            "strategy_id",
        ]
        if column in signals_frame.columns
    ]
    remaining_columns = [column for column in signals_frame.columns if column not in ordered_columns]
    st.dataframe(signals_frame[ordered_columns + remaining_columns], use_container_width=True)


def _render_csv_export(signals_frame: pd.DataFrame, strategy_id: StrategyId, as_of: date) -> None:
    """Render the CSV export button."""
    if signals_frame.empty:
        return

    csv_bytes = signals_frame.to_csv(index=False).encode("utf-8-sig")
    st.download_button(
        label="Export CSV",
        data=csv_bytes,
        file_name=f"{strategy_id.value}_signals_{as_of.isoformat()}.csv",
        mime="text/csv",
    )


def _render_price_preview(result: StrategyRunResult) -> None:
    """Render compact price previews for the selected symbols."""
    with st.expander("Price Preview", expanded=False):
        for series in result.market_data:
            st.markdown(f"**{series.meta.symbol} - {series.meta.name}**")
            preview_frame = series.to_frame()[["close", "volume"]].copy()
            st.line_chart(preview_frame[["close"]], use_container_width=True)


def _signals_to_frame(signals: list[TradingSignal]) -> pd.DataFrame:
    """Convert structured signals to a display DataFrame."""
    rows: list[dict[str, object]] = []
    for signal in signals:
        row: dict[str, object] = {
            "strategy_id": signal.strategy_id,
            "ticker": signal.symbol,
            "signal": signal.action.value,
            "as_of": signal.as_of.isoformat(),
            "price": signal.price,
            "confidence": signal.confidence,
            "reason": signal.reason,
        }
        row.update(signal.metadata)
        rows.append(row)
    return pd.DataFrame(rows)


def _parse_int_tuple(value: str, fallback: tuple[int, ...]) -> tuple[int, ...]:
    """Parse comma-separated integers with fallback on invalid input."""
    try:
        parsed = tuple(int(item.strip()) for item in value.split(",") if item.strip())
    except ValueError:
        return fallback
    return parsed or fallback
