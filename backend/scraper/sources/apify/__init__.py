"""Apify source: runs Apify Store actors as job boards, billed to the API key in Settings.

Each PRESETS entry is one board: the actor to run, how a Search becomes that
actor's input, and how one dataset item becomes a job. A search picks presets in
`sources`, the way a keyword search picks JobSpy boards, and every preset writes
its own row into `source_breakdown`. GET /api/searches/apify-boards serves the
list to both UIs, so a new board is one entry here and no frontend change.

| preset           | actor                                       | why it is here                                  |
| ---------------- | ------------------------------------------- | ----------------------------------------------- |
| apify_indeed     | misceres/indeed-scraper, fed one search URL | JobSpy's direct Indeed requests get blocked     |
| apify_linkedin   | valig/linkedin-jobs-scraper                 | JobSpy gets rate-limited on LinkedIn            |
| apify_glassdoor  | valig/glassdoor-jobs-scraper                | JobSpy's Glassdoor path is not offered at all   |
| apify_behance    | piotrv1001/behance-jobs-scraper             | fallback for the creative mode's own clients    |
| apify_hollylist  | datawatcher/hollylist-scraper               | (same)                                          |
| apify_greenhouse | fantastic-jobs/career-site-job-listing-api  | keyword search across every company on that     |
| apify_lever      | with ats=[<that ATS>]                       | ATS; the built-in ATS handlers need a known     |
| apify_ashby      |                                             | company                                         |
| apify_workday    |                                             |                                                 |

The keys carry the `apify_` prefix so they can never collide with a JobSpy board
("indeed", "linkedin", "glassdoor"): a search whose `sources` still holds JobSpy
boards cannot run a paid board by accident. A key is also the stored Job.source.

Apify charges per result. Every run is bounded three ways: `maxItems` (results_wanted,
clamped to MAX_RESULTS; the Test button reads the ingest preview's PREVIEW_LIMIT), a spend cap
`maxTotalChargeUsd` (charge_cap_usd) and a platform-side `timeout` equal to our own
_MAX_WAIT, so the platform stops the run even when this process dies mid-poll.
"""

from backend.analyzer.work_arrangement import (
    HYBRID,
    ONSITE,
    REMOTE,
    extract_arrangement,
)
from backend.models.db import Search
from backend.scraper.ingest import pipeline
from backend.scraper.ingest import preview as ingest_preview
from backend.scraper.ingest.source import Board
from backend.scraper.sources.apify.fetch import listing_for
from backend.scraper.sources.apify.presets import PRESETS, configured_presets

# Boards that return on-site rows to a Remote-only search (see _linkedin_input,
# _behance_input; the Hollylist actor's workType filter let an on-site Boston row through).
_REMOTE_IGNORED = {"apify_linkedin", "apify_behance", "apify_hollylist"}


def _not_remote(j: dict) -> str | None:
    """The reason to drop a row that the work-arrangement cascade reads as hybrid or on-site
    only. A row that the cascade cannot read stays: the cascade never guesses, and a
    remote posting often says "remote" in words that no pattern matches."""
    found = extract_arrangement(
        j.get("location"), j.get("title"), j.get("description"), j.get("arrangement")
    )["arrangements"]
    if not found or REMOTE in found:
        return None
    return "Not remote: " + ", ".join(v for v in (HYBRID, ONSITE) if v in found)


def _remote_check(row: dict, search: Search):
    return _not_remote(row) if search.is_remote is True else None


# The actors apply Hours old themselves, rounded as each board's hint says, so the pipeline
# does not filter on it again.
BOARDS = {
    key: Board(
        preset.label,
        listing_for(key),
        check=_remote_check if key in _REMOTE_IGNORED else None,
        age_filter=False,
    )
    for key, preset in PRESETS.items()
}


def _picked(search: Search) -> dict:
    return {key: BOARDS[key] for key in configured_presets(search)}


async def run(search: Search) -> dict:
    return await pipeline.run(search, _picked(search))


async def preview(search: Search, db) -> dict:
    return await ingest_preview.preview(search, db, _picked(search))
