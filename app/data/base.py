"""Abstract provider interfaces for replaceable market data sources."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from datetime import date

from app.models import EarningsEvent, LongTermFundamentals, MarketRegime, ShareholderBenefitEvent, StockPriceSeries


class ProviderSupport:
    """Shared helpers for provider implementations."""

    @staticmethod
    def normalize_symbols(symbols: Sequence[str]) -> list[str]:
        """Normalize and deduplicate the symbol list while preserving order."""
        normalized: list[str] = []
        seen: set[str] = set()
        for raw_symbol in symbols:
            symbol = raw_symbol.strip().upper()
            if not symbol:
                continue
            if symbol in seen:
                continue
            seen.add(symbol)
            normalized.append(symbol)
        if not normalized:
            raise ValueError("symbols must contain at least one non-empty value")
        return normalized

    @staticmethod
    def validate_date_range(start_date: date, end_date: date) -> None:
        """Validate date ordering."""
        if start_date > end_date:
            raise ValueError("start_date must be earlier than or equal to end_date")


class PriceDataProvider(ProviderSupport, ABC):
    """Interface for price data providers."""

    @abstractmethod
    def fetch_default_universe(self) -> list[str]:
        """Return a default list of symbols exposed by the provider."""

    @abstractmethod
    def fetch_price_series(
        self,
        symbols: Sequence[str],
        start_date: date,
        end_date: date,
    ) -> list[StockPriceSeries]:
        """Fetch daily bars for the requested symbols."""


class FundamentalsProvider(ProviderSupport, ABC):
    """Interface for fundamentals providers."""

    @abstractmethod
    def fetch_fundamentals(
        self,
        symbols: Sequence[str],
        as_of: date,
    ) -> dict[str, LongTermFundamentals]:
        """Fetch long-term fundamentals for the requested symbols."""


class EarningsEventsProvider(ProviderSupport, ABC):
    """Interface for earnings event providers."""

    @abstractmethod
    def fetch_earnings_events(
        self,
        symbols: Sequence[str],
        start_date: date,
        end_date: date,
    ) -> dict[str, list[EarningsEvent]]:
        """Fetch earnings event payloads for the requested symbols."""


class ShareholderBenefitEventsProvider(ProviderSupport, ABC):
    """Interface for shareholder benefit event providers."""

    @abstractmethod
    def fetch_shareholder_benefit_events(
        self,
        symbols: Sequence[str],
        start_date: date,
        end_date: date,
    ) -> dict[str, list[ShareholderBenefitEvent]]:
        """Fetch shareholder benefit event payloads for the requested symbols."""


class MarketRegimeProvider(ProviderSupport, ABC):
    """Interface for market regime providers."""

    @abstractmethod
    def fetch_market_regime(self, as_of: date) -> MarketRegime:
        """Fetch the market regime for the given date."""


class MarketDataProvider(
    PriceDataProvider,
    FundamentalsProvider,
    EarningsEventsProvider,
    ShareholderBenefitEventsProvider,
    MarketRegimeProvider,
    ABC,
):
    """Composite interface used by the application layer."""
