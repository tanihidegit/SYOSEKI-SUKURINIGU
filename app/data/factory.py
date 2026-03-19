"""Factory helpers for creating swappable market data providers."""

from __future__ import annotations

from app.config import AppSettings, get_settings
from app.data.base import MarketDataProvider
from app.data.exceptions import DataProviderConfigurationError
from app.data.jquants_client import JQuantsClientSettings
from app.data.mock_provider import MockMarketDataProvider
from app.data.production_provider import JQuantsMarketDataProvider


def create_market_data_provider(
    settings: AppSettings | None = None,
    provider_mode: str | None = None,
) -> MarketDataProvider:
    """Create a market data provider that can be swapped by configuration."""
    resolved_settings = settings or get_settings()
    client_settings = JQuantsClientSettings.from_env()
    resolved_mode = (provider_mode or client_settings.provider_mode).strip().lower()

    if resolved_mode == "mock":
        return MockMarketDataProvider(settings=resolved_settings)
    if resolved_mode == "jquants":
        return JQuantsMarketDataProvider(
            settings=resolved_settings,
            client_settings=client_settings,
        )

    raise DataProviderConfigurationError(
        "provider_mode must be either 'mock' or 'jquants'"
    )
