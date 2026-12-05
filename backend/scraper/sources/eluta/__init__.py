"""eluta.ca source: Canadian jobs from employer career sites, read from the RSS search.

Location is a city with a 50 km radius; without one the search covers Canada. Eluta has no remote
filter. The search is full text over the posting, so the title filter does the narrowing. The
job page names no employer link, so the job stays a Board link.

Eluta refuses with a one-item feed: "Too Many Requests" after a burst, and "Too Many Feeds" once an
address checks more than 10 RSS feeds a day ("You may only check a maximum of 10 RSS feeds each
day", 2026-10-26). So one run reads one feed page and at most 6 job pages, one request every
_GAP seconds, and an Eluta search should run once a day.
"""

from backend.models.db import Search
from backend.scraper.ingest import pipeline
from backend.scraper.ingest import preview as ingest_preview
from backend.scraper.ingest.source import Board
from backend.scraper.sources.eluta.fetch import _MAX_DETAILS, _detail, _list, _mounts

BOARDS = {"eluta": Board("Eluta", _list, _detail, max_details=_MAX_DETAILS)}


async def run(search: Search) -> dict:
    return await pipeline.run(search, BOARDS, _mounts())


async def preview(search: Search, db) -> dict:
    return await ingest_preview.preview(search, db, BOARDS, _mounts())
