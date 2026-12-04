"""himalayas.app source: remote jobs from every field, read from the documented public API.

Every job is remote, so a search has no Remote or Location: Country keeps the jobs open to that
country, worldwide ones included. The API terms ask to send applicants through `applicationLink`,
so that is the stored URL. It is a Himalayas page (136 of 136 sampled on 2026-10-31), so the job is
a Board link; a link that leaves Himalayas needs no `apply_url` to be Direct, as `url` holds it.
"""

from backend.models.db import Search
from backend.scraper.ingest import pipeline
from backend.scraper.ingest import preview as ingest_preview
from backend.scraper.ingest.source import Board
from backend.scraper.sources.himalayas.fetch import _list

BOARDS = {"himalayas": Board("Himalayas", _list)}


async def run(search: Search) -> dict:
    return await pipeline.run(search, BOARDS)


async def preview(search: Search, db) -> dict:
    return await ingest_preview.preview(search, db, BOARDS)
