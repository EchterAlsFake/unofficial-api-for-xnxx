from base_api.modules.errors import (
    ScraperException,
    RegionBlocked,
    NotFound,
    NetworkError,
    BotDetection,
    ProxyError,
    UnknownNetworkError,
    DownloadFailed,
)


__all__ = [
    "BrowserListUnavailable",
    "RegionBlocked",
    "NotFound",
    "NetworkError",
    "BotDetection",
    "ProxyError",
    "UnknownNetworkError",
    "DownloadFailed",
]


class BrowserListUnavailable(ScraperException):
    """XNXX browser list data is unavailable or invalid."""
