"""Custom exceptions for provider and transport errors."""

from __future__ import annotations


class DataProviderError(Exception):
    """Base error for provider failures."""


class DataProviderAuthError(DataProviderError):
    """Raised when provider authentication fails."""


class DataProviderRequestError(DataProviderError):
    """Raised when a provider request fails after retries."""


class DataProviderConfigurationError(DataProviderError):
    """Raised when provider configuration is invalid."""
