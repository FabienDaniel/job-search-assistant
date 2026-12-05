"""freehire.me source: an open aggregator REST API, no login. The search response carries the
employer's own apply URL, a full HTML description, the location and a structured salary, so no
job page is read.

A search is configured by its `direct_url` (a freehire URL whose query parameters are forwarded
as is, pagination dropped) and/or its `search_term` (sent as `q=`, over any q in the URL). At
least one must be set. Posting age comes from the URL, so the search's Hours old does not apply.

`url` holds the employer's link, so a freehire job is a Direct link.
"""

from backend.models.db import Search
from backend.scraper.ingest import pipeline
from backend.scraper.ingest import preview as ingest_preview
from backend.scraper.ingest.source import Board
from backend.scraper.sources.freehire.fetch import listing
from backend.scraper.sources.freehire.parse import query_params

__all__ = ["BOARDS", "preview", "query_params", "run"]

BOARDS = {"freehire": Board("freehire.me", listing, age_filter=False)}


async def run(search: Search, shared=None) -> dict:
    """`shared`: one API fetch at the largest results_wanted among the subscribers (targets.py),
    cut to this search's own."""
    return await pipeline.run(search, BOARDS, shared=shared)


async def preview(search: Search, db) -> dict:
    return await ingest_preview.preview(search, db, BOARDS)
