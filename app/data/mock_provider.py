"""Deterministic mock provider for local development and UI verification."""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import date

import pandas as pd

from app.config import AppSettings, get_settings
from app.data.base import MarketDataProvider
from app.models import (
    EarningsEvent,
    FinancialSnapshot,
    GuidanceRevision,
    HistoricalBenefitRecord,
    LongTermFundamentals,
    MarketRegime,
    PreExRightsPricePoint,
    PriceBar,
    ShareholderBenefitEvent,
    StockMeta,
    StockPriceSeries,
)


class MockMarketDataProvider(MarketDataProvider):
    """Provide deterministic daily bars without external dependencies."""

    def __init__(self, settings: AppSettings | None = None) -> None:
        self.settings = settings or get_settings()

    def fetch_default_universe(self) -> list[str]:
        """Expose the configured mock symbol universe."""
        return list(self.settings.default_symbols)

    def fetch_price_series(
        self,
        symbols: Sequence[str],
        start_date: date,
        end_date: date,
    ) -> list[StockPriceSeries]:
        """Return deterministic OHLCV series for each requested symbol."""
        self.validate_date_range(start_date, end_date)
        normalized_symbols = self.normalize_symbols(symbols)

        trading_days = pd.date_range(start=start_date, end=end_date, freq="B")
        if trading_days.empty:
            raise ValueError("the requested date range does not contain any business days")

        return [self._build_series(symbol=symbol, trading_days=trading_days) for symbol in normalized_symbols]

    def fetch_earnings_events(
        self,
        symbols: Sequence[str],
        start_date: date,
        end_date: date,
    ) -> dict[str, list[EarningsEvent]]:
        """Return deterministic earnings events for event-driven strategy verification."""
        self.validate_date_range(start_date, end_date)
        normalized_symbols = self.normalize_symbols(symbols)
        trading_days = pd.date_range(start=start_date, end=end_date, freq="B")
        if trading_days.empty:
            raise ValueError("the requested date range does not contain any business days")

        return {
            symbol: self._build_earnings_events(symbol=symbol, trading_days=trading_days)
            for symbol in normalized_symbols
        }

    def fetch_shareholder_benefit_events(
        self,
        symbols: Sequence[str],
        start_date: date,
        end_date: date,
    ) -> dict[str, list[ShareholderBenefitEvent]]:
        """Return deterministic shareholder benefit events for demand strategy verification."""
        self.validate_date_range(start_date, end_date)
        normalized_symbols = self.normalize_symbols(symbols)
        trading_days = pd.date_range(start=start_date, end=end_date, freq="B")
        if trading_days.empty:
            raise ValueError("the requested date range does not contain any business days")

        return {
            symbol: self._build_shareholder_benefit_events(symbol=symbol, trading_days=trading_days)
            for symbol in normalized_symbols
        }

    def fetch_market_regime(self, as_of: date) -> MarketRegime:
        """Return a deterministic market regime for local strategy verification."""
        return MarketRegime.CORRECTION

    def fetch_fundamentals(
        self,
        symbols: Sequence[str],
        as_of: date,
    ) -> dict[str, LongTermFundamentals]:
        """Return deterministic fundamentals for long-term strategy verification."""
        normalized_symbols = self.normalize_symbols(symbols)
        return {
            symbol: self._build_fundamentals(symbol=symbol, as_of=as_of)
            for symbol in normalized_symbols
        }

    def _build_series(self, symbol: str, trading_days: pd.DatetimeIndex) -> StockPriceSeries:
        """Create a deterministic mock series for one symbol."""
        symbol_offset = (sum(ord(char) for char in symbol) % 11) + 1
        base_price = 1000.0 + (symbol_offset * 55.0)
        last_index = len(trading_days) - 1

        bars: list[PriceBar] = []
        for index, trading_day in enumerate(trading_days):
            wave = math.sin((index + symbol_offset) / 4.0) * 18.0
            drift = index * 1.8
            close_price = round(base_price + drift + wave, 2)
            open_price = round(close_price - math.cos((index + symbol_offset) / 3.0) * 4.0, 2)
            high_price = round(max(open_price, close_price) + 6.0 + (symbol_offset % 3), 2)
            low_price = round(max(1.0, min(open_price, close_price) - 6.5 - (symbol_offset % 2)), 2)
            volume = 150_000 + (((index + symbol_offset) % 12) * 7_500)

            if index == last_index and symbol_offset % 2 == 0:
                # Assumption: mock data should include at least one visible breakout case so the
                # scaffold can be validated locally before a real provider such as J-Quants is wired in.
                close_price = round(close_price + 35.0, 2)
                open_price = round(open_price + 20.0, 2)
                high_price = round(max(high_price, close_price + 8.0), 2)
                low_price = round(min(low_price, open_price - 6.0), 2)
                volume = int(volume * 1.6)

            if symbol == "9432" and index >= last_index - 1:
                # Assumption: one mock symbol should demonstrate an overextended post-earnings move
                # so EXCLUDE can be verified in the event-driven earnings strategy.
                close_price = round(close_price + (90.0 if index == last_index - 1 else 180.0), 2)
                open_price = round(open_price + (70.0 if index == last_index - 1 else 150.0), 2)
                high_price = round(max(high_price, close_price + 10.0), 2)
                low_price = round(min(low_price, open_price - 8.0), 2)
                volume = int(volume * 1.8)

            bars.append(
                PriceBar(
                    trade_date=trading_day.date(),
                    open=open_price,
                    high=high_price,
                    low=low_price,
                    close=close_price,
                    volume=volume,
                )
            )

        return StockPriceSeries(
            meta=StockMeta(symbol=symbol, name=f"Mock {symbol}"),
            bars=bars,
        )

    def _build_earnings_events(self, symbol: str, trading_days: pd.DatetimeIndex) -> list[EarningsEvent]:
        """Create deterministic earnings event scenarios for each symbol."""
        if len(trading_days) < 6:
            raise ValueError("mock earnings events require at least 6 business days")

        if symbol == "6758":
            event_date = trading_days[-3].date()
            return [
                EarningsEvent(
                    symbol=symbol,
                    earnings_date=event_date,
                    sales=1350.0,
                    operating_profit=210.0,
                    ordinary_profit=205.0,
                    net_profit=160.0,
                    full_year_guidance_revision=GuidanceRevision.UPWARD,
                    company_forecast=FinancialSnapshot(
                        sales=1280.0,
                        operating_profit=185.0,
                        ordinary_profit=180.0,
                        net_profit=145.0,
                    ),
                    market_expectation=FinancialSnapshot(
                        sales=1275.0,
                        operating_profit=178.0,
                        ordinary_profit=176.0,
                        net_profit=142.0,
                    ),
                    prior_year_actual=FinancialSnapshot(
                        sales=1200.0,
                        operating_profit=170.0,
                        ordinary_profit=166.0,
                        net_profit=132.0,
                    ),
                )
            ]

        if symbol == "7203":
            event_date = trading_days[-2].date()
            return [
                EarningsEvent(
                    symbol=symbol,
                    earnings_date=event_date,
                    sales=1055.0,
                    operating_profit=112.0,
                    ordinary_profit=109.0,
                    net_profit=85.0,
                    full_year_guidance_revision=GuidanceRevision.UNCHANGED,
                    company_forecast=FinancialSnapshot(
                        sales=1005.0,
                        operating_profit=111.0,
                        ordinary_profit=108.0,
                        net_profit=84.0,
                    ),
                    market_expectation=FinancialSnapshot(
                        sales=1000.0,
                        operating_profit=108.0,
                        ordinary_profit=106.0,
                        net_profit=82.0,
                    ),
                    prior_year_actual=FinancialSnapshot(
                        sales=1040.0,
                        operating_profit=107.0,
                        ordinary_profit=105.0,
                        net_profit=81.0,
                    ),
                )
            ]

        if symbol == "9432":
            event_date = trading_days[-3].date()
            return [
                EarningsEvent(
                    symbol=symbol,
                    earnings_date=event_date,
                    sales=890.0,
                    operating_profit=155.0,
                    ordinary_profit=149.0,
                    net_profit=118.0,
                    full_year_guidance_revision=GuidanceRevision.UPWARD,
                    company_forecast=FinancialSnapshot(
                        sales=840.0,
                        operating_profit=132.0,
                        ordinary_profit=128.0,
                        net_profit=104.0,
                    ),
                    market_expectation=FinancialSnapshot(
                        sales=835.0,
                        operating_profit=130.0,
                        ordinary_profit=126.0,
                        net_profit=101.0,
                    ),
                    prior_year_actual=FinancialSnapshot(
                        sales=790.0,
                        operating_profit=120.0,
                        ordinary_profit=117.0,
                        net_profit=93.0,
                    ),
                )
            ]

        default_event_index = -30 if len(trading_days) >= 30 else -5
        event_date = trading_days[default_event_index].date()
        return [
            EarningsEvent(
                symbol=symbol,
                earnings_date=event_date,
                sales=910.0,
                operating_profit=118.0,
                ordinary_profit=113.0,
                net_profit=86.0,
                full_year_guidance_revision=GuidanceRevision.UPWARD,
                company_forecast=FinancialSnapshot(
                    sales=860.0,
                    operating_profit=102.0,
                    ordinary_profit=99.0,
                    net_profit=74.0,
                ),
                market_expectation=FinancialSnapshot(
                    sales=855.0,
                    operating_profit=100.0,
                    ordinary_profit=97.0,
                    net_profit=72.0,
                ),
                prior_year_actual=FinancialSnapshot(
                    sales=820.0,
                    operating_profit=95.0,
                    ordinary_profit=92.0,
                    net_profit=69.0,
                ),
            )
        ]

    def _build_fundamentals(
        self,
        symbol: str,
        as_of: date,
    ) -> LongTermFundamentals:
        """Create one deterministic fundamentals snapshot.

        Assumption: mock fundamentals are treated as point-in-time snapshots on the requested as_of
        date so the strategy can be validated locally before a real provider is introduced.
        """
        if symbol == "7203":
            return LongTermFundamentals(
                symbol=symbol,
                market_cap=18_500_000_000.0,
                years_since_listing=3.2,
                PER=18.5,
                sales_growth=0.22,
                profit_growth=0.31,
                theme_tags=["automation", "domestic expansion"],
                IR_activity=True,
                exhibit_presence=True,
                company_quarterly_report_score=84.0,
            )

        if symbol == "6758":
            return LongTermFundamentals(
                symbol=symbol,
                market_cap=27_000_000_000.0,
                years_since_listing=4.8,
                PER=28.2,
                sales_growth=0.11,
                profit_growth=0.09,
                theme_tags=["healthcare", "niche devices"],
                IR_activity=True,
                exhibit_presence=False,
                company_quarterly_report_score=67.0,
            )

        if symbol == "9432":
            return LongTermFundamentals(
                symbol=symbol,
                market_cap=62_000_000_000.0,
                years_since_listing=7.1,
                PER=51.0,
                sales_growth=-0.08,
                profit_growth=-0.12,
                theme_tags=["legacy telecom"],
                IR_activity=False,
                exhibit_presence=False,
                company_quarterly_report_score=38.0,
            )

        # Assumption: one mock symbol should remain investable but not ideal so HOLD can be
        # distinguished from BUY_CANDIDATE and WATCH during local verification.
        return LongTermFundamentals(
            symbol=symbol,
            market_cap=24_000_000_000.0,
            years_since_listing=5.8,
            PER=24.0,
            sales_growth=0.08,
            profit_growth=0.07,
            theme_tags=["regional housing"],
            IR_activity=True,
            exhibit_presence=False,
            company_quarterly_report_score=58.0,
        )

    def _build_shareholder_benefit_events(
        self,
        symbol: str,
        trading_days: pd.DatetimeIndex,
    ) -> list[ShareholderBenefitEvent]:
        """Create deterministic shareholder benefit event scenarios for each symbol."""
        if len(trading_days) < 40:
            raise ValueError("mock shareholder benefit events require at least 40 business days")

        base_date = trading_days[-1].date()
        if symbol == "7203":
            ex_rights_date = base_date.replace(month=7, day=31) if base_date.month <= 7 else base_date.replace(year=base_date.year + 1, month=3, day=31)
            return [self._create_benefit_event(symbol=symbol, ex_rights_date=ex_rights_date, price_levels=[2100, 2050, 1980, 1920, 1880])]
        if symbol == "6758":
            ex_rights_date = base_date.replace(month=8, day=31) if base_date.month <= 8 else base_date.replace(year=base_date.year + 1, month=3, day=31)
            return [self._create_benefit_event(symbol=symbol, ex_rights_date=ex_rights_date, price_levels=[2025, 2040, 2050, 2060, 2070])]
        if symbol == "9432":
            ex_rights_date = base_date.replace(month=4, day=15) if base_date.month <= 4 else base_date.replace(year=base_date.year + 1, month=4, day=15)
            return [self._create_benefit_event(symbol=symbol, ex_rights_date=ex_rights_date, price_levels=[1500, 1530, 1580, 1610, 1660])]

        ex_rights_date = base_date.replace(month=6, day=30) if base_date.month <= 6 else base_date.replace(year=base_date.year + 1, month=6, day=30)
        return [self._create_benefit_event(symbol=symbol, ex_rights_date=ex_rights_date, price_levels=[1540, 1580, 1605, 1625, 1640])]

    def _create_benefit_event(
        self,
        symbol: str,
        ex_rights_date: date,
        price_levels: list[float],
    ) -> ShareholderBenefitEvent:
        """Create one deterministic shareholder benefit event."""
        historical_records = [
            HistoricalBenefitRecord(
                ex_rights_date=date(ex_rights_date.year - 1, ex_rights_date.month, ex_rights_date.day),
                benefit_details="QUO card equivalent",
                minimum_shares=100,
            ),
            HistoricalBenefitRecord(
                ex_rights_date=date(ex_rights_date.year - 2, ex_rights_date.month, ex_rights_date.day),
                benefit_details="Local product gift set",
                minimum_shares=100,
            ),
        ]
        price_history = [
            PreExRightsPricePoint(trade_date=date(ex_rights_date.year - 1, 9, 1), close=price_levels[0]),
            PreExRightsPricePoint(trade_date=date(ex_rights_date.year - 1, 10, 1), close=price_levels[1]),
            PreExRightsPricePoint(trade_date=date(ex_rights_date.year - 1, 11, 1), close=price_levels[2]),
            PreExRightsPricePoint(trade_date=date(ex_rights_date.year - 1, 12, 1), close=price_levels[3]),
            PreExRightsPricePoint(trade_date=date(ex_rights_date.year, 1, 15), close=price_levels[4]),
        ]
        return ShareholderBenefitEvent(
            symbol=symbol,
            ex_rights_date=ex_rights_date,
            benefit_details="Annual shareholder benefit program",
            minimum_shares=100,
            historical_benefit_records=historical_records,
            pre_ex_rights_price_history=price_history,
        )
