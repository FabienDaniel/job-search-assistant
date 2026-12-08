"""Calling JobSpy: the scrape_jobs() arguments of a search, one call per board, and the
LinkedIn descriptions JobSpy leaves out."""

import asyncio
import logging
import time
from datetime import datetime, timezone

from backend.countries import DEFAULT_COUNTRY, compose_location
from backend.scraper.ingest.source import (
    BoardError,
    BoardPaused,
    DetailHalt,
    PageGone,
)
from backend.scraper.sources.jobspy.errors import _board_errors, _errors_of
from backend.scraper.sources.jobspy.parse import listing_row

logger = logging.getLogger("jobnavigator.scraper.sources.jobspy")

# LinkedIn throttles by IP, not by account, and a block seen in practice lifts after a few
# hours. After a 429 every LinkedIn request waits this long. Kept in memory: a restart of
# the backend lifts the pause.
LINKEDIN_PAUSE = 3 * 3600
_linkedin_paused_since = _linkedin_paused_until = 0.0


def _pause_linkedin() -> None:
    global _linkedin_paused_since, _linkedin_paused_until
    _linkedin_paused_since = time.time()
    _linkedin_paused_until = _linkedin_paused_since + LINKEDIN_PAUSE
    logger.warning(
        f"LinkedIn answered 429; no LinkedIn request for {LINKEDIN_PAUSE // 3600} h"
    )


def _linkedin_pause_error():
    """The BoardPaused a paused LinkedIn raises, or None when it may be asked."""
    if time.time() >= _linkedin_paused_until:
        return None

    def utc(ts):
        return datetime.fromtimestamp(ts, timezone.utc)

    return BoardPaused("429", utc(_linkedin_paused_since), utc(_linkedin_paused_until))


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

        if site == "linkedin" and (paused := _linkedin_pause_error()):
            raise paused
        kwargs = jobspy_kwargs(search, proxy_url)
        kwargs["site_name"] = [site]
        kwargs["results_wanted"] = limit
        logger.info(
            f"Running JobSpy search: {search.name} — term='{search.search_term}', "
            f"board={site}, results={limit}, hours={kwargs['hours_old']}"
        )
        jobs_df = await asyncio.to_thread(scrape_jobs, **kwargs)
        error = _board_errors(_errors_of(jobs_df), jobs_df, [site]).get(site)
        if site == "linkedin" and error == "429":
            _pause_linkedin()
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
    from LinkedIn's public job page (no account). A 429 halts the board's other pages and
    pauses LinkedIn. A page that gives no text raises, so the board stops after MAX_MISSES of
    them in a row."""
    from backend.scraper.ats._descriptions import _page_text
    from backend.scraper.web.browser import _USER_AGENT
    from backend.scraper.web.employer_text import MIN_CHARS
    from backend.scraper.web.url_safety import safe_get

    if row.get("description"):
        return
    if paused := _linkedin_pause_error():
        raise DetailHalt(str(paused))
    resp = await safe_get(row["url"], timeout=15, headers={"User-Agent": _USER_AGENT})
    if resp.status_code == 429:
        _pause_linkedin()
        raise DetailHalt("429")
    if resp.status_code in (404, 410):
        raise PageGone(str(resp.status_code))
    resp.raise_for_status()
    text = _page_text(row["url"], resp.text, row)
    if not text or len(text.strip()) < MIN_CHARS:
        raise BoardError("LinkedIn gave no description")
    row["description"] = text
