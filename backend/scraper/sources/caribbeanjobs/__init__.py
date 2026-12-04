"""caribbeanjobs.com source — plain-HTML job board (no auth). The search page lists 25 jobs per
page with title, company, location, salary and a short blurb; the full description, posting
date and structured salary come from each job's own page, where the board embeds a
schema.org JobPosting (JSON-LD) block.

Configured via the Search's `direct_url` (a ShowResults.aspx URL whose query params — Keywords,
Location, Category, Recruiter, rbet, SortBy — are forwarded verbatim, `Page` ignored since we
paginate) and/or `search_term` (used as `Keywords`, overriding any Keywords in direct_url); at
least one must be set.

Every caribbeanjobs search with the same query shares one listing fetch, and each job page is
read once per shared fetch (targets.py, `SharedFetch.memo`).
"""

from backend.analyzer.salary_extractor import extract_salary
from backend.models.db import Search
from backend.scraper.ingest import pipeline
from backend.scraper.ingest import preview as ingest_preview
from backend.scraper.ingest.source import Board
from backend.scraper.sources.caribbeanjobs.fetch import (
    _DETAIL_CONCURRENCY,
    _DETAIL_DELAY,
    listing,
    read_page,
)


def _live_and_named(row: dict, search: Search):
    """The job page's verdicts: an expired posting, or no company even on the page. A card
    without a company still gets its page read, as the page may name one."""
    if row.get("expired"):
        return "Expired posting"
    if row.get("page_read") and not row.get("company"):
        return "No company"
    return None


def _explicit_usd_only(job, row: dict) -> None:
    """The JD extractor reads a bare "$" as USD, but on this board it is usually the island's
    own dollar: keep only a figure the description names as USD."""
    if not row.get("salary_min") and job.salary_source == "posting":
        found = extract_salary(
            job.description or "",
            getattr(job, "_h1b_median", None),
            explicit_usd=True,
        )
        job.salary_min, job.salary_max = found["salary_min"], found["salary_max"]
        job.salary_source = found["salary_source"]


BOARDS = {
    "caribbeanjobs": Board(
        "caribbeanjobs.com",
        listing,
        read_page,
        check=_live_and_named,
        detail_concurrency=_DETAIL_CONCURRENCY,
        detail_delay=_DETAIL_DELAY,
        detail_required=True,
        age_filter=False,
        after_analysis=_explicit_usd_only,
    )
}


async def run(search: Search, shared=None) -> dict:
    return await pipeline.run(search, BOARDS, shared=shared)


async def preview(search: Search, db) -> dict:
    return await ingest_preview.preview(search, db, BOARDS)
