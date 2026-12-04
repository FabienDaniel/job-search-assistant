"""Pin that Playwright-based ATS scrapers (Google, Meta) honour max_pages. The scrapers need a real browser, so their own caps are checked by signature and source. The dispatch is checked with fakes."""

import inspect
import re

import pytest

from backend.scraper.ats import google as google_ats
from backend.scraper.ats import meta as meta_ats
from backend.scraper.sources import company_pages


def _signature_accepts(fn, kwarg: str) -> bool:
    return kwarg in inspect.signature(fn).parameters


def test_google_scrape_accepts_max_pages():
    assert _signature_accepts(google_ats.scrape, "max_pages")


def test_meta_scrape_accepts_max_pages():
    assert _signature_accepts(meta_ats.scrape, "max_pages")


def test_dispatch_ats_accepts_max_pages():
    assert _signature_accepts(company_pages.fetch._dispatch_ats, "max_pages")


def test_google_pagination_uses_max_pages_not_hardcoded_50():
    """Source must reference page_cap or max_pages in the while-guard, not literal 50."""
    src = inspect.getsource(google_ats.scrape)
    assert "while page_num < 50" not in src, (
        "google.scrape still has the hardcoded 50-page cap — max_pages plumbing missing"
    )
    assert re.search(r"while\s+page_num\s*<\s*page_cap", src), (
        "google.scrape should guard pagination with `page_cap` derived from max_pages"
    )


def test_meta_pagination_uses_max_pages_not_hardcoded_20():
    """Source must reference page_cap or max_pages in the while-guard, not literal 20."""
    src = inspect.getsource(meta_ats.scrape)
    assert "while page_num < 20" not in src, (
        "meta.scrape still has the hardcoded 20-page cap — max_pages plumbing missing"
    )
    assert re.search(r"while\s+page_num\s*<\s*page_cap", src), (
        "meta.scrape should guard pagination with `page_cap` derived from max_pages"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "module, url",
    [
        (
            google_ats,
            "https://www.google.com/about/careers/applications/jobs/results/?q=pm",
        ),
        (meta_ats, "https://www.metacareers.com/jobs?q=pm"),
    ],
)
async def test_dispatch_ats_forwards_max_pages_and_browser(monkeypatch, module, url):
    seen = {}

    async def fake_scrape(u, browser=None, max_pages=None, debug=False):
        seen.update(url=u, browser=browser, max_pages=max_pages)
        return []

    monkeypatch.setattr(module, "scrape", fake_scrape)
    browser = object()

    await company_pages.fetch._dispatch_ats(url, shared_browser=browser, max_pages=3)

    assert seen == {"url": url, "browser": browser, "max_pages": 3}


@pytest.mark.asyncio
async def test_the_company_test_forwards_max_pages(monkeypatch, test_db):
    """Test reads as many pages as the run: the company's Max pages reaches the handler."""
    import backend.scraper._shared.browser as browser_mod
    from backend.models.db import Company

    class _Closeable:
        async def close(self):
            return None

        async def stop(self):
            return None

    async def fake_get_browser():
        return _Closeable(), _Closeable()

    seen = {}

    async def fake_scrape(u, browser=None, max_pages=None, debug=False):
        seen["max_pages"] = max_pages
        return [], []

    monkeypatch.setattr(browser_mod, "_get_browser", fake_get_browser)
    monkeypatch.setattr(meta_ats, "scrape", fake_scrape)
    company = Company(
        name="Meta",
        scrape_urls=["https://www.metacareers.com/jobs?q=pm"],
        max_pages=3,
    )

    await company_pages.preview(company, test_db)

    assert seen == {"max_pages": 3}
