import json
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path

import httpx
import pytest

from app.core.config import get_settings
from app.scraping import cli
from app.scraping.errors import (
    CrawlHalted,
    LiveScrapingDisabled,
    ParserError,
    RequestFailed,
    RetryableError,
)
from app.scraping.guard import ensure_live_scraping_allowed
from app.scraping.http import PoliteClient, RateLimiter, parse_retry_after
from app.scraping.parsers.listing import parse_listing
from app.scraping.parsers.search_config import parse_script_url, parse_search_config
from app.scraping.records import stable_hash
from app.scraping.scope import load_scope
from app.scraping.search import filter_text
from tests.fake_site import FIXTURES, FakeSite, document

SITE = "https://topdawg.com"


def client_for(response: httpx.Response | Exception) -> PoliteClient:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        if isinstance(response, Exception):
            raise response
        return response

    http = httpx.Client(transport=httpx.MockTransport(handle))
    client = PoliteClient(http, RateLimiter(0), {"topdawg.com"})
    client.load_robots(SITE)
    return client


# Live switch


def test_live_scraping_needs_the_switch(tmp_path: Path) -> None:
    record = tmp_path / "permission.txt"
    record.write_text("recorded")
    settings = get_settings().model_copy(
        update={"topdawg_live_scraping": False, "topdawg_permission_file": record}
    )
    with pytest.raises(LiveScrapingDisabled, match="is false"):
        ensure_live_scraping_allowed(settings)
    ensure_live_scraping_allowed(settings.model_copy(update={"topdawg_live_scraping": True}))


def test_live_scraping_needs_a_permission_record(tmp_path: Path) -> None:
    settings = get_settings().model_copy(
        update={"topdawg_live_scraping": True, "topdawg_permission_file": tmp_path / "none.txt"}
    )
    with pytest.raises(LiveScrapingDisabled, match="permission record"):
        ensure_live_scraping_allowed(settings)


def test_cli_refuses_to_crawl_when_disabled(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    disabled = get_settings().model_copy(update={"topdawg_live_scraping": False})
    monkeypatch.setattr(cli, "get_settings", lambda: disabled)

    def unexpected() -> None:
        raise AssertionError("no client may be built")

    monkeypatch.setattr(cli, "build_http_client", unexpected)
    monkeypatch.setattr(cli, "get_engine", unexpected)
    assert cli.main(["run"]) == 1
    assert "TOPDAWG_LIVE_SCRAPING is false" in capsys.readouterr().err


# Request policy


def test_rate_limiter_spaces_requests() -> None:
    now, sleeps = [100.0], []

    def sleep(duration: float) -> None:
        sleeps.append(duration)
        now[0] += duration

    limiter = RateLimiter(1.0, clock=lambda: now[0], sleep=sleep)
    limiter.wait()
    limiter.wait()
    now[0] += 0.25
    limiter.wait()
    now[0] += 5
    limiter.wait()  # Idle time is not saved up for a burst.
    limiter.wait()
    assert sleeps == [1.0, 0.75, 1.0]


def test_retry_after_formats() -> None:
    assert parse_retry_after("120") == 120
    later = format_datetime(datetime.now(UTC) + timedelta(seconds=60), usegmt=True)
    assert 55 < parse_retry_after(later) <= 60
    assert parse_retry_after("soon") is None
    assert parse_retry_after(None) is None


@pytest.mark.parametrize("status", [401, 403])
def test_refused_access_halts(status: int) -> None:
    with pytest.raises(CrawlHalted) as caught:
        client_for(httpx.Response(status)).get(f"{SITE}/x")
    assert caught.value.http_status == status


@pytest.mark.parametrize("status", [200, 503])
def test_captcha_halts(status: int) -> None:
    page = httpx.Response(status, html='<div class="cf-turnstile"></div>')
    with pytest.raises(CrawlHalted, match="CAPTCHA"):
        client_for(page).get(f"{SITE}/x")


def test_temporary_errors_are_retryable() -> None:
    with pytest.raises(RetryableError) as caught:
        client_for(httpx.Response(429, headers={"retry-after": "7"})).get(f"{SITE}/x")
    assert caught.value.retry_after == 7
    for response in (httpx.Response(502), httpx.ReadTimeout("slow")):
        with pytest.raises(RetryableError):
            client_for(response).get(f"{SITE}/x")


@pytest.mark.parametrize("status", [404, 301])
def test_other_statuses_fail_one_request(status: int) -> None:
    with pytest.raises(RequestFailed):
        client_for(httpx.Response(status)).get(f"{SITE}/x")


def test_unapproved_hosts_are_blocked() -> None:
    client = client_for(httpx.Response(200))
    for url in ("https://example.com/", "http://topdawg.com/"):
        with pytest.raises(CrawlHalted, match="not approved"):
            client.get(url)


def test_robots_rules_are_followed() -> None:
    client = PoliteClient(FakeSite([]).client(), RateLimiter(0), {"topdawg.com"})
    with pytest.raises(CrawlHalted, match="not been loaded"):
        client.get(f"{SITE}/dropshipping-products")
    client.load_robots(SITE)
    assert client.get(f"{SITE}/dropshipping-products").status_code == 200
    with pytest.raises(CrawlHalted, match="disallows"):
        client.get(f"{SITE}/private/page")


def test_unreadable_robots_halts() -> None:
    site = FakeSite([])
    site.robots = httpx.Response(500)
    with pytest.raises(CrawlHalted, match="robots"):
        PoliteClient(site.client(), RateLimiter(0), {"topdawg.com"}).load_robots(SITE)


# Parsers


def test_search_settings_are_found() -> None:
    url = parse_script_url((FIXTURES / "catalog_page.html").read_text(), SITE)
    assert url.startswith(f"{SITE}/_next/static/chunks/pages/dropshipping-products-")
    config = parse_search_config((FIXTURES / "catalog_script.js").read_text())
    assert config.host.endswith(".typesense.net")
    assert config.api_key.get_secret_value() == "fake-key-for-tests"
    assert "fake-key" not in repr(config)


def test_changed_page_is_reported() -> None:
    with pytest.raises(ParserError):
        parse_script_url("<html></html>", SITE)
    with pytest.raises(ParserError):
        parse_search_config("let a = 1")


def test_real_listing_sample() -> None:
    """The sample is a trimmed copy of a real result, with long descriptions cut."""
    result = json.loads((FIXTURES / "listing_result.json").read_text())
    page = parse_listing({"results": [result]})
    assert page.found == 325309
    assert len(page.records) == 4 and not page.rejected
    first = page.records[0]
    assert first.source_record_id == "564284"
    assert first.source_group_id == "2362"
    assert first.source_url.startswith(f"{SITE}/dropshipping-products/bags-packs")
    assert first.raw == result["grouped_hits"][0]["hits"][0]["document"]
    assert page.facets["department"]["Home & Garden"] == 328024
    assert "2362" in page.truncated_groups


def listing(*documents: dict) -> dict:
    return {"results": [{"found": 9, "hits": [{"document": d} for d in documents]}]}


def test_one_bad_record_is_rejected_with_reasons() -> None:
    bad = document(3, title="")
    del bad["sku"]
    page = parse_listing(listing(document(1), document(2), bad))
    assert [r.source_record_id for r in page.records] == ["1", "2"]
    assert page.rejected[0].reasons == ["missing key: sku", "empty value: title"]
    assert page.rejected[0].raw == bad


@pytest.mark.parametrize(
    "payload",
    [{}, {"results": []}, {"results": [{"hits": []}]}, listing({"name": "x"}, {"name": "y"})],
)
def test_changed_response_halts(payload: dict) -> None:
    with pytest.raises(ParserError):
        parse_listing(payload)


@pytest.mark.parametrize(
    ("code", "error"),
    [(401, CrawlHalted), (403, CrawlHalted), (429, RetryableError), (400, RequestFailed)],
)
def test_errors_inside_a_200_response(code: int, error: type[Exception]) -> None:
    with pytest.raises(error):
        parse_listing({"results": [{"code": code, "error": "x"}]})


# Requests and scope


def test_filter_text() -> None:
    assert (
        filter_text(
            [
                {"field": "department", "op": "in", "values": ["Kids, Babies & Toys"]},
                {"field": "section", "op": "not_in", "values": ["A", "B"]},
            ]
        )
        == "department:=[`Kids, Babies & Toys`] && section:!=[`A`,`B`]"
    )
    with pytest.raises(ValueError):
        filter_text([{"field": "brand", "op": "in", "values": ["a`] || x:=[`b"]}])


def test_hash_ignores_key_order() -> None:
    assert stable_hash({"a": 1, "b": 2}) == stable_hash({"b": 2, "a": 1})
    assert stable_hash({"a": 1}) != stable_hash({"a": 2})


def test_scope_file() -> None:
    scope = load_scope()
    assert scope.target_records == 200_000
    assert len(scope.slices) == 11
    assert [s.name for s in scope.slices if s.partial] == ["kitchen-dining"]
    assert len(scope.select(["pets"]).slices) == 1
    with pytest.raises(ValueError, match="unknown"):
        scope.select(["nope"])
