"""Calling JobSpy: the scrape_jobs() arguments of a search, one call per board, and the
LinkedIn descriptions JobSpy leaves out."""

import asyncio
import logging

from backend.countries import DEFAULT_COUNTRY, compose_location
from backend.scraper._shared.employer_text import missing_descriptions
from backend.scraper.ingest.source import BoardError
from backend.scraper.sources.jobspy.errors import _board_errors, _errors_of
from backend.scraper.sources.jobspy.parse import listing_row

logger = logging.getLogger("jobnavigator.scraper.sources.jobspy")


def jobspy_kwargs(search, proxy_url: str = None) -> dict:
    """The scrape_jobs() arguments for one keyword search (the scheduled run and Test share them).

    jobspy 1.4 rejects a country it does not know with a ValueError for the whole call; a
    search saved with a country it has since dropped says so instead of searching the US.
    """
    from backend.countries import normalize_country

    sources = [s for s in (search.sources or []) if s != "direct"]
    country = normalize_country(search.country or DEFAULT_COUNTRY)
    if country is None:
        raise ValueError(
            f"Indeed has no site for the country {search.country!r} any more; "
            f"pick another country for this search"
        )
    kwargs = {
        "site_name": sources,
        "search_term": search.search_term or "",
        "location": compose_location(search.location, search.country),
        "results_wanted": search.results_wanted or 50,
        "hours_old": search.hours_old or 24,
        "job_type": search.job_type or "fulltime",
        "country_indeed": country,
        "verbose": 2,
    }
    if search.is_remote is not None:
        kwargs["is_remote"] = search.is_remote
    if proxy_url:
        kwargs["proxies"] = [proxy_url]
    return kwargs


def listing_for(site: str, proxy_url: str = None):
    """The pipeline listing of one JobSpy board: one scrape_jobs() call for that board alone.
    A board that failed and returned nothing fails the listing with its error. One that
    returned rows keeps them, and its error goes to the log."""

    async def listing(client, search, limit: int) -> list:
        from jobspy import scrape_jobs

        kwargs = jobspy_kwargs(search, proxy_url)
        kwargs["site_name"] = [site]
        kwargs["results_wanted"] = limit
        logger.info(
            f"Running JobSpy search: {search.name} — term='{search.search_term}', "
            f"board={site}, results={limit}, hours={kwargs['hours_old']}"
        )
        jobs_df = await asyncio.to_thread(scrape_jobs, **kwargs)
        error = _board_errors(_errors_of(jobs_df), jobs_df, [site]).get(site)
        rows = []
        if jobs_df is not None and not jobs_df.empty:
            for _, row in jobs_df.iterrows():
                if str(row.get("site", site)).lower() == site:
                    rows.append(listing_row(row, site, kwargs["hours_old"]))
        if error and not rows:
            raise BoardError(error)
        if error:
            logger.warning(f"JobSpy {site} for '{search.name}': {error}")
        # JobSpy can return more than results_wanted (whole result pages).
        return rows[:limit]

    return listing


async def read_linkedin_text(client, row: dict) -> None:
    """JobSpy's LinkedIn rows carry no description (its per-job fetch is off): a new one gets it
    from LinkedIn's public job page (no account). A page that gives none raises, so the board
    stops after MAX_MISSES of them in a row (LinkedIn has stopped answering)."""
    if row.get("description"):
        return
    await missing_descriptions([row], pause=0)
    if not row.get("description"):
        raise BoardError("LinkedIn gave no description")
