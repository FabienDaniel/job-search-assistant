"""Company career-pages source: each company's scrape_urls through the handler `ats.registry`
picks for each URL, or the generic Playwright reader.

- `fetch`: the ATS dispatch and the fetch half of a scrape, shareable across accounts.
- `company`: one company's scrape and its ScrapeLog row.
- `batch`: the scheduled pass over every due company.
- `dry_run`: the Test button."""

from backend.scraper.sources.company_pages.batch import (
    _row_still_there,
    scrape_career_pages,
)
from backend.scraper.sources.company_pages.company import (
    record_company_scrape_log,
    scrape_single_career_page,
)
from backend.scraper.sources.company_pages.dry_run import preview

__all__ = [
    "_row_still_there",
    "preview",
    "record_company_scrape_log",
    "scrape_career_pages",
    "scrape_single_career_page",
]
