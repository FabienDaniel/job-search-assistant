"""JobSpy-backed keyword search source — searches LinkedIn, Indeed, ZipRecruiter, Google Jobs.

Each board is a pipeline `Board` whose listing is one scrape_jobs() call for that board, run
side by side. The boards keep JobSpy's ways: title-rejected rows are stored as ignored, the
breakdown is keyed by site while jobs are stored as jobspy_<site>, and LinkedIn rows get their
description from LinkedIn's public job page (not on Test)."""

from datetime import datetime, timedelta, timezone

from backend.accounts.settings import get_setting
from backend.models.db import Search
from backend.scraper._shared.employer_text import MAX_MISSES
from backend.scraper.ingest import pipeline
from backend.scraper.ingest import preview as ingest_preview
from backend.scraper.ingest.source import Board
from backend.scraper.sources.jobspy.fetch import (
    jobspy_kwargs,
    listing_for,
    read_linkedin_text,
)

_LABELS = {
    "linkedin": "LinkedIn",
    "indeed": "Indeed",
    "zip_recruiter": "ZipRecruiter",
    "google": "Google",
}


def _sources(search: Search) -> list:
    """The JobSpy boards of a search ('direct' is the Playwright scraper, not JobSpy's)."""
    return [s for s in (search.sources or []) if s != "direct"]


def _within_own_hours(row: dict, search: Search):
    """A shared fetch asked for the largest Hours old among its subscribers: drop the rows older
    than this search's own window. JobSpy dates are day-granular, so the cut is too (a row
    posted on the cutoff day stays), and a row without a date stays, as JobSpy returned it."""
    fetched, own = row.get("fetched_hours"), search.hours_old or 24
    if not (fetched and own < fetched and row.get("date_posted")):
        return None
    try:
        posted = datetime.fromisoformat(str(row["date_posted"])[:10]).date()
    except ValueError:
        return None
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=own)).date()
    return f"Older than {own} h" if posted < cutoff else None


def _keep_html(job, row: dict) -> None:
    job.description_html = row.get("description_html")


def _boards(search: Search, proxy_url: str = None) -> dict:
    boards = {}
    for site in _sources(search):
        linkedin = site == "linkedin"
        boards[site] = Board(
            _LABELS.get(site, site),
            listing_for(site, proxy_url),
            read_linkedin_text if linkedin else None,
            check=_within_own_hours,
            detail_concurrency=1,
            detail_delay=(1.5, 1.5) if linkedin else None,
            detail_misses=MAX_MISSES,
            preview_details=False,
            age_filter=False,
            keep_rejected=True,
            job_source=f"jobspy_{site}",
            after_analysis=_keep_html,
        )
    return boards


async def run(search, proxy_url: str = None, shared=None) -> dict:
    """`shared` (a `backend.scraper.targets.SharedFetch`, MT-8): searches of several accounts
    with the same target key share one fetch per board, made at the largest results_wanted /
    hours_old; this search then cuts its copy to its own values and runs its own filters,
    dedup and checks under the current account."""
    if not _sources(search):
        return {
            "jobs_found": 0,
            "new_jobs": 0,
            "ignored_jobs": 0,
            "error": "No JobSpy sources configured",
            "source_breakdown": {},
        }
    try:
        jobspy_kwargs(search, proxy_url)
    except ValueError as e:
        return {
            "jobs_found": 0,
            "new_jobs": 0,
            "ignored_jobs": 0,
            "error": str(e),
            "source_breakdown": {},
        }
    return await pipeline.run(search, _boards(search, proxy_url), shared=shared)


async def preview(search: Search, db) -> dict:
    """The Test button. Raises ValueError when the search cannot run."""
    if not _sources(search):
        raise ValueError("No JobSpy sources configured")
    proxy_url = get_setting(db, "proxy_url") or None
    jobspy_kwargs(search, proxy_url)
    out = await ingest_preview.preview(search, db, _boards(search, proxy_url))
    out["config"]["proxy"] = bool(proxy_url)
    return out
