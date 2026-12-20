"""Errors of the meta module."""
from __future__ import annotations


class MetaError(Exception):
    """Base error of meta providers."""


class ProviderUnavailable(MetaError):
    def __init__(self, message: str = "", status: int | None = None):
        super().__init__(message)
        self.status = status


class RateLimited(ProviderUnavailable):
    def __init__(self, message: str = "rate limited", retry_after: float | None = None,
                 scope: str | None = None, reset_at: int | None = None, status: int | None = 429):
        super().__init__(message, status)
        self.retry_after = retry_after
        self.scope = scope
        self.reset_at = reset_at


class NotSupported(MetaError):
    """The provider cannot answer this kind of query."""


class ProxyError(Exception):
    """Raised by a ProxyClient. Duck-typed: any exception with code/status/scope/reset_at works."""

    def __init__(self, code: str, status: int = 0, scope: str | None = None, reset_at: int | None = None):
        super().__init__(f"{code} ({status})")
        self.code = code
        self.status = status
        self.scope = scope
        self.reset_at = reset_at
