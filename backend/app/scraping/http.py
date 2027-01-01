import re
import time
from collections.abc import Callable
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from app.scraping.errors import CrawlHalted, RequestFailed, RetryableError

USER_AGENT = "catalog-ingest/0.1"
CAPTCHA = re.compile(
    r"g-recaptcha|h-captcha|cf-turnstile|cf-challenge|challenge-platform|captcha-delivery"
    r"|px-captcha|awswaf",
    re.IGNORECASE,
)


class RateLimiter:
    """Leaves at least `interval` seconds between the starts of two requests."""

    def __init__(
        self,
        interval: float,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.interval = interval
        self._clock = clock
        self._sleep = sleep
        self._next = clock()

    def wait(self) -> None:
        delay = self._next - self._clock()
        if delay > 0:
            self._sleep(delay)
        self._next = max(self._next, self._clock()) + self.interval


def parse_retry_after(value: str | None) -> float | None:
    """Seconds to wait, from either form the header allows."""
    if not value:
        return None
    if value.strip().isdigit():
        return float(value)
    try:
        when = parsedate_to_datetime(value)
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max(0.0, (when - datetime.now(UTC)).total_seconds())


class PoliteClient:
    """The only way the scraper reaches the network.

    It limits the rate, contacts approved hosts only, never follows redirects to
    other hosts, and turns every response into either a success or a typed error.
    """

    def __init__(self, http: httpx.Client, limiter: RateLimiter, allowed_hosts: set[str]) -> None:
        self._http = http
        self._limiter = limiter
        self.allowed_hosts = allowed_hosts
        self._robots: RobotFileParser | None = None

    def load_robots(self, base_url: str) -> None:
        response = self._send("GET", f"{base_url}/robots.txt")
        robots = RobotFileParser()
        if response.status_code == 404:
            robots.parse([])
        elif response.status_code == 200:
            robots.parse(response.text.splitlines())
        else:
            raise CrawlHalted("robots.txt could not be read", response.status_code)
        self._robots = robots

    def get(self, url: str) -> httpx.Response:
        """Fetch a site page, if robots.txt allows it."""
        if self._robots is None:
            raise CrawlHalted("robots.txt has not been loaded")
        if not self._robots.can_fetch(USER_AGENT, url):
            raise CrawlHalted(f"robots.txt disallows {urlsplit(url).path}")
        return self._checked(self._send("GET", url))

    def post_json(self, url: str, body: Any, headers: dict[str, str]) -> httpx.Response:
        return self._checked(self._send("POST", url, json=body, headers=headers))

    def _send(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.hostname not in self.allowed_hosts:
            raise CrawlHalted(f"Host is not approved: {parts.hostname}")
        self._limiter.wait()
        try:
            return self._http.request(method, url, follow_redirects=False, **kwargs)
        except httpx.TransportError as error:
            raise RetryableError(f"{type(error).__name__} from {parts.hostname}") from error

    @staticmethod
    def _checked(response: httpx.Response) -> httpx.Response:
        code = response.status_code
        if code in (401, 403):
            raise CrawlHalted(f"Access refused with HTTP {code}", code)
        is_html = "html" in response.headers.get("content-type", "")
        if is_html and CAPTCHA.search(response.text):
            raise CrawlHalted("The site returned a CAPTCHA or bot check", code)
        if code == 429 or code >= 500:
            raise RetryableError(
                f"HTTP {code}", code, parse_retry_after(response.headers.get("retry-after"))
            )
        if code != 200:
            raise RequestFailed(f"HTTP {code}", code)
        return response


def build_http_client() -> httpx.Client:
    return httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=httpx.Timeout(30, connect=10))
