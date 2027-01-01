class ScrapingError(Exception):
    """Base class for crawl problems."""


class LiveScrapingDisabled(ScrapingError):
    """The live switch is off or the permission record is missing."""


class CrawlHalted(ScrapingError):
    """The whole run must stop: access was refused or the site keeps failing."""

    def __init__(self, message: str, http_status: int | None = None) -> None:
        super().__init__(message)
        self.http_status = http_status


class SiteUnavailable(CrawlHalted):
    """The site kept failing. It is reasonable to continue the crawl later."""


class ParserError(CrawlHalted):
    """The page structure changed. Stopping avoids storing wrong or empty records."""


class RetryableError(ScrapingError):
    """A temporary failure. The request goes back to the queue."""

    def __init__(
        self, message: str, http_status: int | None = None, retry_after: float | None = None
    ) -> None:
        super().__init__(message)
        self.http_status = http_status
        self.retry_after = retry_after


class RequestFailed(ScrapingError):
    """A permanent failure of one request. Other requests can continue."""

    def __init__(self, message: str, http_status: int | None = None) -> None:
        super().__init__(message)
        self.http_status = http_status
