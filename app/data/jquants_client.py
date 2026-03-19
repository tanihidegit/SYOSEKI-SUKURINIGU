"""HTTP client and environment-backed settings for J-Quants integration."""

from __future__ import annotations

import os
import time
from datetime import datetime, timedelta
from typing import Any

import requests
from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, PositiveFloat, PositiveInt, ValidationError, field_validator

from app.data.exceptions import DataProviderAuthError, DataProviderConfigurationError, DataProviderRequestError


load_dotenv()


class JQuantsClientSettings(BaseModel):
    """Environment-backed settings for the J-Quants client."""

    model_config = ConfigDict(frozen=True)

    base_url: str = "https://api.jquants.com/v1"
    mail_address: str | None = None
    password: str | None = None
    refresh_token: str | None = None
    timeout_seconds: PositiveFloat = 15.0
    max_retries: PositiveInt = 3
    retry_backoff_seconds: PositiveFloat = 1.0
    shareholder_benefit_path: str | None = None
    provider_mode: str = "mock"
    market_regime_default: str = "neutral"

    @field_validator("base_url")
    @classmethod
    def validate_base_url(cls, value: str) -> str:
        """Normalize the API base URL."""
        normalized = value.strip().rstrip("/")
        if not normalized:
            raise ValueError("base_url must not be empty")
        return normalized

    @field_validator("provider_mode")
    @classmethod
    def validate_provider_mode(cls, value: str) -> str:
        """Normalize provider mode."""
        normalized = value.strip().lower()
        if normalized not in {"mock", "jquants"}:
            raise ValueError("provider_mode must be either 'mock' or 'jquants'")
        return normalized

    @field_validator("market_regime_default")
    @classmethod
    def validate_market_regime_default(cls, value: str) -> str:
        """Normalize market regime default."""
        normalized = value.strip().lower()
        if normalized not in {"correction", "neutral", "risk_on"}:
            raise ValueError("market_regime_default must be one of correction, neutral, risk_on")
        return normalized

    @classmethod
    def from_env(cls) -> "JQuantsClientSettings":
        """Build settings from environment variables loaded from .env."""
        raw_values = {
            "base_url": os.getenv("JQUANTS_BASE_URL", "https://api.jquants.com/v1"),
            "mail_address": os.getenv("JQUANTS_MAIL_ADDRESS") or os.getenv("JQUANTS_EMAIL"),
            "password": os.getenv("JQUANTS_PASSWORD"),
            "refresh_token": os.getenv("JQUANTS_REFRESH_TOKEN"),
            "timeout_seconds": os.getenv("JQUANTS_TIMEOUT_SECONDS", "15"),
            "max_retries": os.getenv("JQUANTS_MAX_RETRIES", "3"),
            "retry_backoff_seconds": os.getenv("JQUANTS_RETRY_BACKOFF_SECONDS", "1"),
            "shareholder_benefit_path": os.getenv("SHAREHOLDER_BENEFIT_DATA_PATH"),
            "provider_mode": os.getenv("APP_DATA_PROVIDER", os.getenv("MARKET_DATA_PROVIDER", "mock")),
            "market_regime_default": os.getenv("MARKET_REGIME_DEFAULT", "neutral"),
        }
        try:
            return cls(**raw_values)
        except ValidationError as error:
            raise DataProviderConfigurationError(str(error)) from error


class JQuantsClient:
    """Small authenticated HTTP client with retry support for J-Quants."""

    def __init__(
        self,
        settings: JQuantsClientSettings | None = None,
        session: requests.Session | None = None,
    ) -> None:
        self.settings = settings or JQuantsClientSettings.from_env()
        self.session = session or requests.Session()
        self._id_token: str | None = None
        self._id_token_expiry: datetime | None = None
        self._refresh_token: str | None = self.settings.refresh_token

    def get_json(
        self,
        path: str,
        params: dict[str, str] | None = None,
        authenticated: bool = True,
    ) -> dict[str, Any]:
        """Perform a GET request and return decoded JSON."""
        headers: dict[str, str] = {}
        if authenticated:
            headers["Authorization"] = f"Bearer {self._get_id_token()}"
        return self._request_json(
            method="GET",
            path=path,
            params=params,
            headers=headers,
            authenticated=authenticated,
        )

    def post_json(
        self,
        path: str,
        params: dict[str, str] | None = None,
        payload: dict[str, Any] | None = None,
        authenticated: bool = False,
    ) -> dict[str, Any]:
        """Perform a POST request and return decoded JSON."""
        headers: dict[str, str] = {}
        if authenticated:
            headers["Authorization"] = f"Bearer {self._get_id_token()}"
        return self._request_json(
            method="POST",
            path=path,
            params=params,
            payload=payload,
            headers=headers,
            authenticated=authenticated,
        )

    def paginate(
        self,
        path: str,
        result_key: str,
        params: dict[str, str] | None = None,
        authenticated: bool = True,
    ) -> list[dict[str, Any]]:
        """Collect paginated JSON results using the J-Quants pagination key."""
        current_params = {} if params is None else dict(params)
        rows: list[dict[str, Any]] = []
        pagination_key: str | None = None

        while True:
            if pagination_key:
                current_params["pagination_key"] = pagination_key
            response = self.get_json(path=path, params=current_params, authenticated=authenticated)
            rows.extend(response.get(result_key, []))
            pagination_key = response.get("pagination_key")
            if not pagination_key:
                break

        return rows

    def _request_json(
        self,
        method: str,
        path: str,
        params: dict[str, str] | None = None,
        payload: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        authenticated: bool = False,
    ) -> dict[str, Any]:
        """Execute an HTTP request with retries and structured error handling."""
        last_error: Exception | None = None
        url = f"{self.settings.base_url}/{path.lstrip('/')}"

        for attempt in range(self.settings.max_retries):
            try:
                response = self.session.request(
                    method=method,
                    url=url,
                    params=params,
                    json=payload,
                    headers=headers,
                    timeout=self.settings.timeout_seconds,
                )

                if response.status_code == 401 and authenticated:
                    self._id_token = None
                    self._id_token_expiry = None
                    if headers is not None:
                        headers["Authorization"] = f"Bearer {self._get_id_token(force_refresh=True)}"
                    if attempt < self.settings.max_retries - 1:
                        continue

                if response.status_code >= 500:
                    raise DataProviderRequestError(
                        f"server error from J-Quants: status={response.status_code}, body={response.text}"
                    )

                response.raise_for_status()
                body = response.json()
                if not isinstance(body, dict):
                    raise DataProviderRequestError("unexpected non-dict response from J-Quants")
                return body
            except (requests.RequestException, ValueError, DataProviderRequestError) as error:
                last_error = error
                if attempt == self.settings.max_retries - 1:
                    break
                time.sleep(self.settings.retry_backoff_seconds * (2**attempt))

        raise DataProviderRequestError(str(last_error)) from last_error

    def _get_id_token(self, force_refresh: bool = False) -> str:
        """Return a valid ID token, refreshing it when needed."""
        if not force_refresh and self._id_token and self._id_token_expiry and datetime.utcnow() < self._id_token_expiry:
            return self._id_token

        if not self._refresh_token:
            self._refresh_token = self._authenticate_user()

        response = self.post_json(
            path="/token/auth_refresh",
            params={"refreshtoken": self._refresh_token},
            authenticated=False,
        )
        id_token = response.get("idToken")
        if not id_token:
            raise DataProviderAuthError("J-Quants auth_refresh did not return idToken")
        self._id_token = str(id_token)
        self._id_token_expiry = datetime.utcnow() + timedelta(hours=23)
        return self._id_token

    def _authenticate_user(self) -> str:
        """Authenticate with mail address and password when a refresh token is not preloaded."""
        if not self.settings.mail_address or not self.settings.password:
            raise DataProviderAuthError(
                "J-Quants credentials are missing. Set JQUANTS_MAIL_ADDRESS and JQUANTS_PASSWORD "
                "or JQUANTS_REFRESH_TOKEN in .env."
            )

        response = self.post_json(
            path="/token/auth_user",
            payload={"mailaddress": self.settings.mail_address, "password": self.settings.password},
            authenticated=False,
        )
        refresh_token = response.get("refreshToken")
        if not refresh_token:
            raise DataProviderAuthError("J-Quants auth_user did not return refreshToken")
        return str(refresh_token)
