"""Production-oriented providers that can be swapped with the mock implementation."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import date, datetime
from pathlib import Path
from typing import Any

from app.config import AppSettings, get_settings
from app.data.base import (
    EarningsEventsProvider,
    FundamentalsProvider,
    MarketDataProvider,
    MarketRegimeProvider,
    PriceDataProvider,
    ShareholderBenefitEventsProvider,
)
from app.data.exceptions import DataProviderConfigurationError, DataProviderRequestError
from app.data.jquants_client import JQuantsClient, JQuantsClientSettings
from app.models import (
    EarningsEvent,
    FinancialSnapshot,
    GuidanceRevision,
    LongTermFundamentals,
    MarketRegime,
    PriceBar,
    ShareholderBenefitEvent,
    StockMeta,
    StockPriceSeries,
)


class JQuantsPriceDataProvider(PriceDataProvider):
    """Price data provider backed by J-Quants daily quotes."""

    def __init__(
        self,
        client: JQuantsClient,
        default_universe: Sequence[str] | None = None,
    ) -> None:
        self.client = client
        self.default_universe = list(default_universe or [])

    def fetch_default_universe(self) -> list[str]:
        """Return the configured default universe."""
        return list(self.default_universe)

    def fetch_price_series(
        self,
        symbols: Sequence[str],
        start_date: date,
        end_date: date,
    ) -> list[StockPriceSeries]:
        """Fetch daily bars from J-Quants and map them to domain models."""
        self.validate_date_range(start_date, end_date)
        normalized_symbols = self.normalize_symbols(symbols)
        listed_info = self.fetch_listed_info_by_symbol(normalized_symbols)

        series_list: list[StockPriceSeries] = []
        for symbol in normalized_symbols:
            rows = self.client.paginate(
                path="/prices/daily_quotes",
                result_key="daily_quotes",
                params={
                    "code": symbol,
                    "from": start_date.isoformat(),
                    "to": end_date.isoformat(),
                },
            )
            bars = self._rows_to_bars(rows=rows)
            if not bars:
                raise ValueError(f"no valid price bars were returned for {symbol}")
            meta_row = listed_info.get(symbol, {})
            series_list.append(
                StockPriceSeries(
                    meta=StockMeta(
                        symbol=symbol,
                        name=str(meta_row.get("CompanyName") or f"J-Quants {symbol}"),
                    ),
                    bars=bars,
                )
            )

        return series_list

    def fetch_listed_info_by_symbol(self, symbols: list[str]) -> dict[str, dict[str, Any]]:
        """Return listed issue information for the requested symbols."""
        rows = self.client.paginate(
            path="/listed/info",
            result_key="info",
        )
        info_by_symbol: dict[str, dict[str, Any]] = {}
        for row in rows:
            code = str(row.get("Code", "")).strip()[:4]
            if code in symbols:
                info_by_symbol[code] = row
        return info_by_symbol

    def _rows_to_bars(self, rows: list[dict[str, Any]]) -> list[PriceBar]:
        """Map J-Quants quote rows to validated bars."""
        bars: list[PriceBar] = []
        for row in rows:
            trade_date = self._parse_date(row.get("Date"))
            open_price = self._pick_price(row, adjusted_key="AdjustmentOpen", raw_key="Open")
            high_price = self._pick_price(row, adjusted_key="AdjustmentHigh", raw_key="High")
            low_price = self._pick_price(row, adjusted_key="AdjustmentLow", raw_key="Low")
            close_price = self._pick_price(row, adjusted_key="AdjustmentClose", raw_key="Close")
            volume = self._pick_volume(row, adjusted_key="AdjustmentVolume", raw_key="Volume")

            if trade_date is None or open_price is None or high_price is None or low_price is None or close_price is None:
                continue

            bars.append(
                PriceBar(
                    trade_date=trade_date,
                    open=open_price,
                    high=high_price,
                    low=low_price,
                    close=close_price,
                    volume=volume,
                )
            )
        return bars

    @staticmethod
    def _pick_price(row: dict[str, Any], adjusted_key: str, raw_key: str) -> float | None:
        """Return the best available positive price."""
        value = row.get(adjusted_key)
        if value is None:
            value = row.get(raw_key)
        if value is None:
            return None
        try:
            numeric_value = float(value)
        except (TypeError, ValueError):
            return None
        return numeric_value if numeric_value > 0 else None

    @staticmethod
    def _pick_volume(row: dict[str, Any], adjusted_key: str, raw_key: str) -> int:
        """Return the best available non-negative volume."""
        value = row.get(adjusted_key)
        if value is None:
            value = row.get(raw_key, 0)
        try:
            return max(int(float(value or 0)), 0)
        except (TypeError, ValueError):
            return 0

    @staticmethod
    def _parse_date(raw_value: Any) -> date | None:
        """Parse ISO-like date values."""
        if raw_value is None:
            return None
        normalized = str(raw_value).strip()
        for fmt in ("%Y-%m-%d", "%Y%m%d", "%Y/%m/%d"):
            try:
                return datetime.strptime(normalized, fmt).date()
            except ValueError:
                continue
        return None


class JQuantsEarningsEventsProvider(EarningsEventsProvider):
    """Earnings event provider backed by J-Quants financial statements."""

    def __init__(self, client: JQuantsClient) -> None:
        self.client = client

    def fetch_earnings_events(
        self,
        symbols: Sequence[str],
        start_date: date,
        end_date: date,
    ) -> dict[str, list[EarningsEvent]]:
        """Fetch and map statement history into earnings event models."""
        self.validate_date_range(start_date, end_date)
        normalized_symbols = self.normalize_symbols(symbols)
        results: dict[str, list[EarningsEvent]] = {}

        for symbol in normalized_symbols:
            statements = self.fetch_statement_history(symbol=symbol)
            filtered = [
                statement
                for statement in statements
                if start_date <= self.statement_date(statement) <= end_date
            ]
            results[symbol] = self._map_earnings_events(symbol=symbol, statements=filtered, full_history=statements)

        return results

    def fetch_statement_history(self, symbol: str) -> list[dict[str, Any]]:
        """Fetch all available statements for one symbol."""
        rows = self.client.paginate(
            path="/fins/statements",
            result_key="statements",
            params={"code": symbol},
        )
        return sorted(rows, key=self.statement_date)

    def _map_earnings_events(
        self,
        symbol: str,
        statements: list[dict[str, Any]],
        full_history: list[dict[str, Any]],
    ) -> list[EarningsEvent]:
        """Map J-Quants statement rows to earnings events."""
        full_history_by_date = {self.statement_date(row): row for row in full_history}
        events: list[EarningsEvent] = []
        for statement in statements:
            earnings_date = self.statement_date(statement)
            previous_statement = self._find_previous_statement(
                current_date=earnings_date,
                full_history_by_date=full_history_by_date,
            )
            previous_forecast_source = previous_statement or statement
            events.append(
                EarningsEvent(
                    symbol=symbol,
                    earnings_date=earnings_date,
                    sales=max(self.to_float(statement.get("NetSales")) or 0.0, 0.0),
                    operating_profit=self.to_float(statement.get("OperatingProfit")) or 0.0,
                    ordinary_profit=self.to_float(statement.get("OrdinaryProfit")) or 0.0,
                    net_profit=self.to_float(statement.get("Profit")) or 0.0,
                    full_year_guidance_revision=self._infer_guidance_revision(
                        statement=statement,
                        previous_statement=previous_forecast_source,
                    ),
                    company_forecast=FinancialSnapshot(
                        sales=self.to_non_negative_float(statement.get("ForecastNetSales")),
                        operating_profit=self.to_float(statement.get("ForecastOperatingProfit")),
                        ordinary_profit=self.to_float(statement.get("ForecastOrdinaryProfit")),
                        net_profit=self.to_float(statement.get("ForecastProfit")),
                    ),
                    market_expectation=None,
                    prior_year_actual=None if previous_statement is None else FinancialSnapshot(
                        sales=self.to_non_negative_float(previous_statement.get("NetSales")),
                        operating_profit=self.to_float(previous_statement.get("OperatingProfit")),
                        ordinary_profit=self.to_float(previous_statement.get("OrdinaryProfit")),
                        net_profit=self.to_float(previous_statement.get("Profit")),
                    ),
                )
            )
        return events

    def _find_previous_statement(
        self,
        current_date: date,
        full_history_by_date: dict[date, dict[str, Any]],
    ) -> dict[str, Any] | None:
        """Return the closest previous statement before the current one."""
        candidate_dates = [trade_date for trade_date in full_history_by_date if trade_date < current_date]
        if not candidate_dates:
            return None
        return full_history_by_date[max(candidate_dates)]

    def _infer_guidance_revision(
        self,
        statement: dict[str, Any],
        previous_statement: dict[str, Any],
    ) -> GuidanceRevision:
        """Infer guidance revision direction from forecast deltas."""
        current_forecast = self.to_float(statement.get("ForecastOperatingProfit"))
        previous_forecast = self.to_float(previous_statement.get("ForecastOperatingProfit"))
        if current_forecast is None or previous_forecast is None:
            return GuidanceRevision.UNCHANGED
        if current_forecast > previous_forecast:
            return GuidanceRevision.UPWARD
        if current_forecast < previous_forecast:
            return GuidanceRevision.DOWNWARD
        return GuidanceRevision.UNCHANGED

    @staticmethod
    def statement_date(statement: dict[str, Any]) -> date:
        """Return the statement disclosure date."""
        raw_value = statement.get("DisclosedDate") or statement.get("Date")
        normalized = str(raw_value).strip()
        for fmt in ("%Y-%m-%d", "%Y%m%d", "%Y/%m/%d"):
            try:
                return datetime.strptime(normalized, fmt).date()
            except ValueError:
                continue
        raise DataProviderRequestError(f"unsupported statement date format: {raw_value}")

    @staticmethod
    def to_float(value: Any) -> float | None:
        """Convert optional numeric values to float."""
        if value in (None, ""):
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def to_non_negative_float(value: Any) -> float | None:
        """Convert optional numeric values to non-negative float."""
        numeric_value = JQuantsEarningsEventsProvider.to_float(value)
        if numeric_value is None:
            return None
        return max(numeric_value, 0.0)


class JQuantsFundamentalsProvider(FundamentalsProvider):
    """Fundamentals provider derived from J-Quants listed info, prices, and statements."""

    def __init__(
        self,
        price_provider: JQuantsPriceDataProvider,
        earnings_provider: JQuantsEarningsEventsProvider,
    ) -> None:
        self.price_provider = price_provider
        self.earnings_provider = earnings_provider

    def fetch_fundamentals(
        self,
        symbols: Sequence[str],
        as_of: date,
    ) -> dict[str, LongTermFundamentals]:
        """Fetch long-term fundamentals for the requested symbols."""
        normalized_symbols = self.normalize_symbols(symbols)
        listed_info = self.price_provider.fetch_listed_info_by_symbol(normalized_symbols)
        results: dict[str, LongTermFundamentals] = {}

        for symbol in normalized_symbols:
            price_series = self.price_provider.fetch_price_series(
                symbols=[symbol],
                start_date=date(as_of.year - 10, 1, 1),
                end_date=as_of,
            )[0]
            statement_history = self.earnings_provider.fetch_statement_history(symbol)
            latest_statement = self._latest_statement_before(statement_history, as_of)
            previous_statement = self._previous_statement_before(statement_history, latest_statement)
            listed_row = listed_info.get(symbol, {})
            latest_close = float(price_series.latest_bar().close)
            shares_outstanding = self._resolve_shares_outstanding(latest_statement)
            market_cap = latest_close * shares_outstanding if shares_outstanding is not None else 0.0
            years_since_listing = self._estimate_years_since_listing(price_series=price_series, as_of=as_of)

            sales_growth = self._calculate_growth(
                current=self.earnings_provider.to_float(latest_statement.get("NetSales")) if latest_statement is not None else None,
                previous=self.earnings_provider.to_float(previous_statement.get("NetSales")) if previous_statement is not None else None,
            )
            profit_growth = self._calculate_growth(
                current=self.earnings_provider.to_float(latest_statement.get("OperatingProfit")) if latest_statement is not None else None,
                previous=self.earnings_provider.to_float(previous_statement.get("OperatingProfit")) if previous_statement is not None else None,
            )
            per = self._calculate_per(latest_close=latest_close, latest_statement=latest_statement)

            results[symbol] = LongTermFundamentals(
                symbol=symbol,
                market_cap=max(market_cap, 0.0),
                years_since_listing=max(years_since_listing, 0.0),
                PER=per,
                sales_growth=sales_growth,
                profit_growth=profit_growth,
                theme_tags=self._build_theme_tags(listed_row),
                IR_activity=False,
                exhibit_presence=False,
                company_quarterly_report_score=self._build_quarterly_report_score(latest_statement),
            )

        return results

    def _latest_statement_before(self, history: list[dict[str, Any]], as_of: date) -> dict[str, Any] | None:
        """Return the latest statement whose disclosure date is on or before as_of."""
        eligible = [row for row in history if self.earnings_provider.statement_date(row) <= as_of]
        if not eligible:
            return None
        return max(eligible, key=self.earnings_provider.statement_date)

    def _previous_statement_before(
        self,
        history: list[dict[str, Any]],
        latest_statement: dict[str, Any] | None,
    ) -> dict[str, Any] | None:
        """Return the statement immediately before the latest statement."""
        if latest_statement is None:
            return None
        latest_date = self.earnings_provider.statement_date(latest_statement)
        candidates = [row for row in history if self.earnings_provider.statement_date(row) < latest_date]
        if not candidates:
            return None
        return max(candidates, key=self.earnings_provider.statement_date)

    @staticmethod
    def _estimate_years_since_listing(price_series: StockPriceSeries, as_of: date) -> float:
        """Estimate years since listing from the first available quote.

        Assumption: when an explicit listing date is not exposed by the upstream data source,
        the earliest available price history is used as an approximation.
        """
        first_trade_date = price_series.bars[0].trade_date
        return max((as_of - first_trade_date).days / 365.25, 0.0)

    @staticmethod
    def _resolve_shares_outstanding(statement: dict[str, Any] | None) -> float | None:
        """Resolve a shares outstanding figure from the latest statement."""
        if statement is None:
            return None
        for key in (
            "NumberOfIssuedAndOutstandingSharesAtTheEndOfFiscalYearIncludingTreasuryStock",
            "NumberOfIssuedAndOutstandingSharesAtTheEndOfFiscalYearIncludingTreasuryStockSummaryOfBusinessResults",
        ):
            value = statement.get(key)
            if value in (None, ""):
                continue
            return float(value)
        return None

    @staticmethod
    def _calculate_growth(current: float | None, previous: float | None) -> float:
        """Calculate growth ratio from two values."""
        if current is None or previous in (None, 0):
            return 0.0
        return (current / previous) - 1.0

    @staticmethod
    def _calculate_per(latest_close: float, latest_statement: dict[str, Any] | None) -> float | None:
        """Calculate PER from price and EPS when available."""
        if latest_statement is None:
            return None
        eps = latest_statement.get("EarningsPerShare") or latest_statement.get("ForecastEarningsPerShare")
        if eps in (None, "", 0):
            return None
        numeric_eps = float(eps)
        if numeric_eps <= 0:
            return None
        return latest_close / numeric_eps

    @staticmethod
    def _build_theme_tags(listed_row: dict[str, Any]) -> list[str]:
        """Build basic theme tags from sector information."""
        return [
            str(value)
            for value in (
                listed_row.get("Sector17CodeName"),
                listed_row.get("Sector33CodeName"),
                listed_row.get("MarketCodeName"),
            )
            if value
        ]

    @staticmethod
    def _build_quarterly_report_score(latest_statement: dict[str, Any] | None) -> float:
        """Build a lightweight disclosure completeness score.

        Assumption: statement field completeness is used as a practical proxy for disclosure
        quality until a richer IR activity source is connected.
        """
        if latest_statement is None:
            return 0.0

        fields = [
            "NetSales",
            "OperatingProfit",
            "OrdinaryProfit",
            "Profit",
            "ForecastNetSales",
            "ForecastOperatingProfit",
            "ForecastOrdinaryProfit",
            "ForecastProfit",
            "EarningsPerShare",
        ]
        present = sum(1 for field in fields if latest_statement.get(field) not in (None, ""))
        return round((present / len(fields)) * 100.0, 2)


class FileShareholderBenefitEventsProvider(ShareholderBenefitEventsProvider):
    """Shareholder benefit provider backed by a local JSON file."""

    def __init__(self, json_path: str | None) -> None:
        self.json_path = None if not json_path else Path(json_path)

    def fetch_shareholder_benefit_events(
        self,
        symbols: Sequence[str],
        start_date: date,
        end_date: date,
    ) -> dict[str, list[ShareholderBenefitEvent]]:
        """Load shareholder benefit events from a local JSON file."""
        self.validate_date_range(start_date, end_date)
        normalized_symbols = self.normalize_symbols(symbols)
        if self.json_path is None:
            return {symbol: [] for symbol in normalized_symbols}
        if not self.json_path.exists():
            raise DataProviderConfigurationError(f"shareholder benefit data file not found: {self.json_path}")

        try:
            raw_data = json.loads(self.json_path.read_text(encoding="utf-8"))
        except OSError as error:
            raise DataProviderConfigurationError(
                f"failed to read shareholder benefit data file: {self.json_path}"
            ) from error
        except json.JSONDecodeError as error:
            raise DataProviderConfigurationError(
                f"shareholder benefit data file is not valid JSON: {self.json_path}"
            ) from error
        if not isinstance(raw_data, list):
            raise DataProviderConfigurationError("shareholder benefit data file must contain a JSON list")

        grouped_events: dict[str, list[ShareholderBenefitEvent]] = {symbol: [] for symbol in normalized_symbols}
        for item in raw_data:
            event = ShareholderBenefitEvent.model_validate(item)
            if event.symbol not in grouped_events:
                continue
            if start_date <= event.ex_rights_date <= end_date:
                grouped_events[event.symbol].append(event)

        return grouped_events


class StaticMarketRegimeProvider(MarketRegimeProvider):
    """Simple market regime provider for production provider composition."""

    def __init__(self, default_regime: MarketRegime = MarketRegime.NEUTRAL) -> None:
        self.default_regime = default_regime

    def fetch_market_regime(self, as_of: date) -> MarketRegime:
        """Return a static default market regime."""
        return self.default_regime


class CompositeMarketDataProvider(MarketDataProvider):
    """Composite provider that delegates to domain-specific providers."""

    def __init__(
        self,
        price_provider: PriceDataProvider,
        fundamentals_provider: FundamentalsProvider,
        earnings_provider: EarningsEventsProvider,
        shareholder_benefit_provider: ShareholderBenefitEventsProvider,
        market_regime_provider: MarketRegimeProvider,
    ) -> None:
        self.price_provider = price_provider
        self.fundamentals_provider = fundamentals_provider
        self.earnings_provider = earnings_provider
        self.shareholder_benefit_provider = shareholder_benefit_provider
        self.market_regime_provider = market_regime_provider

    def fetch_default_universe(self) -> list[str]:
        """Delegate default universe fetch to the price provider."""
        return self.price_provider.fetch_default_universe()

    def fetch_price_series(
        self,
        symbols: Sequence[str],
        start_date: date,
        end_date: date,
    ) -> list[StockPriceSeries]:
        """Delegate price series fetch."""
        return self.price_provider.fetch_price_series(symbols=symbols, start_date=start_date, end_date=end_date)

    def fetch_fundamentals(
        self,
        symbols: Sequence[str],
        as_of: date,
    ) -> dict[str, LongTermFundamentals]:
        """Delegate fundamentals fetch."""
        return self.fundamentals_provider.fetch_fundamentals(symbols=symbols, as_of=as_of)

    def fetch_earnings_events(
        self,
        symbols: Sequence[str],
        start_date: date,
        end_date: date,
    ) -> dict[str, list[EarningsEvent]]:
        """Delegate earnings event fetch."""
        return self.earnings_provider.fetch_earnings_events(symbols=symbols, start_date=start_date, end_date=end_date)

    def fetch_shareholder_benefit_events(
        self,
        symbols: Sequence[str],
        start_date: date,
        end_date: date,
    ) -> dict[str, list[ShareholderBenefitEvent]]:
        """Delegate shareholder benefit event fetch."""
        return self.shareholder_benefit_provider.fetch_shareholder_benefit_events(
            symbols=symbols,
            start_date=start_date,
            end_date=end_date,
        )

    def fetch_market_regime(self, as_of: date) -> MarketRegime:
        """Delegate market regime fetch."""
        return self.market_regime_provider.fetch_market_regime(as_of)


class JQuantsMarketDataProvider(CompositeMarketDataProvider):
    """Composite production provider wired for J-Quants plus a separate benefit source."""

    def __init__(
        self,
        settings: AppSettings | None = None,
        client_settings: JQuantsClientSettings | None = None,
    ) -> None:
        resolved_settings = settings or get_settings()
        resolved_client_settings = client_settings or JQuantsClientSettings.from_env()
        client = JQuantsClient(settings=resolved_client_settings)
        price_provider = JQuantsPriceDataProvider(
            client=client,
            default_universe=resolved_settings.default_symbols,
        )
        earnings_provider = JQuantsEarningsEventsProvider(client=client)
        fundamentals_provider = JQuantsFundamentalsProvider(
            price_provider=price_provider,
            earnings_provider=earnings_provider,
        )
        shareholder_benefit_provider = FileShareholderBenefitEventsProvider(
            json_path=resolved_client_settings.shareholder_benefit_path,
        )
        market_regime_provider = StaticMarketRegimeProvider(
            default_regime=MarketRegime(resolved_client_settings.market_regime_default),
        )
        super().__init__(
            price_provider=price_provider,
            fundamentals_provider=fundamentals_provider,
            earnings_provider=earnings_provider,
            shareholder_benefit_provider=shareholder_benefit_provider,
            market_regime_provider=market_regime_provider,
        )
