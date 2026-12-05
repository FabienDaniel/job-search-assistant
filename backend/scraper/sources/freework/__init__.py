"""free-work.com source: French tech and IT jobs and freelance missions, read from the public
API that the site's own pages call (API Platform, JSON-LD collections).

Each listing carries the full posting, so no job page is read. The stored URL is the Free-Work
page, a Board link. `applicationUrl` is rarely set and goes to `apply_url` when it leaves the
board. Salaries and daily rates are in euros, so they stay in the description as text, as on
caribbeanjobs.

Job type picks the contracts: Contract is freelance missions, Full-time is CDI and CDD, Part-time
sends no filter. Remote asks for fully remote jobs. Location is a city matched on the client.
"""

from backend.models.db import Search
from backend.scraper.ingest import pipeline
from backend.scraper.ingest import preview as ingest_preview
from backend.scraper.ingest.source import Board
from backend.scraper.sources.freework.fetch import _list

BOARDS = {"freework": Board("Free-Work", _list, local_city=True)}


async def run(search: Search) -> dict:
    return await pipeline.run(search, BOARDS)


async def preview(search: Search, db) -> dict:
    return await ingest_preview.preview(search, db, BOARDS)
