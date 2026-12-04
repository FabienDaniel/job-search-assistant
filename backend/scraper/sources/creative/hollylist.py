"""Hollylist: the GraphQL job list of its US and Europe markets, one query per new job."""

import asyncio

import httpx

from backend.analyzer.work_arrangement import REMOTE
from backend.models.db import Search
from backend.scraper._shared.html_text import html_to_text
from backend.scraper._shared.urls import host_matches
from backend.scraper.ingest.source import (
    city_of,
    employer_apply,
    make_row,
    term_of,
)
from backend.scraper.sources.creative.common import (
    _gql,
)

_HOLLYLIST = "https://www.hollylist.com"
_HOLLYLIST_PAGE = 100
_HOLLYLIST_MARKETS = (None, "europe")  # None is the US listing (hollylist.com/jobs)
_HOLLYLIST_LIST = """query($skip: Int, $limit: Int, $term: String, $loc: String, $market: String, $remote: Boolean) {
  getJobs(searchTerm: $term, location: $loc, radius: 20, isRemote: $remote, market: $market, skip: $skip, limit: $limit) {
    jobs { _id slugUrl title organization isPublic dateAdded location { name } }
  }
}"""
_HOLLYLIST_DETAIL = """query($slug: String) {
  getJob(slug: $slug) { descMark isRemote applyAt }
}"""


async def _hollylist_market(
    client: httpx.AsyncClient, search: Search, market, limit: int
) -> list:
    variables = {
        "term": term_of(search) or None,
        "loc": city_of(search) or None,
        "market": market,
        "remote": True if search.is_remote else None,
        "limit": _HOLLYLIST_PAGE,
    }
    rows, skip = [], 0
    while len(rows) < limit:
        data = await _gql(
            client, f"{_HOLLYLIST}/graphql", _HOLLYLIST_LIST, dict(variables, skip=skip)
        )
        jobs = (data.get("getJobs") or {}).get("jobs") or []
        for j in jobs:
            if not j.get("isPublic") or not j.get("slugUrl"):
                continue  # members-only: no company, no text, no apply link
            rows.append(
                make_row(
                    title=j.get("title"),
                    company=j.get("organization") or "",
                    url=f"{_HOLLYLIST}/job/{j['slugUrl']}",  # redirects to the market's own path
                    location=(j.get("location") or {}).get("name") or "",
                    posted=j.get("dateAdded"),
                    ref={"slug": j["slugUrl"]},
                )
            )
        if len(jobs) < _HOLLYLIST_PAGE:
            break
        skip += _HOLLYLIST_PAGE
    return rows[:limit]


async def _hollylist_list(
    client: httpx.AsyncClient, search: Search, limit: int
) -> list:
    """Both markets, newest first. A Location belongs to one market; the other returns nothing."""
    found = await asyncio.gather(
        *(_hollylist_market(client, search, m, limit) for m in _HOLLYLIST_MARKETS)
    )
    rows = sorted(
        (r for market in found for r in market),
        key=lambda r: r["posted"] or "",
        reverse=True,
    )
    return rows[:limit]


async def _hollylist_detail(client: httpx.AsyncClient, row: dict) -> None:
    j = (
        await _gql(
            client,
            f"{_HOLLYLIST}/graphql",
            _HOLLYLIST_DETAIL,
            {"slug": row["ref"]["slug"]},
        )
    ).get("getJob") or {}
    # Pay is a bare rate without a currency across two markets; the JD extractor reads the text.
    row["description"] = html_to_text(j.get("descMark") or "")
    if j.get("isRemote"):
        row["arrangement"] = REMOTE
    link = j.get("applyAt") or ""
    row["apply_url"] = employer_apply(link)
    row["easy_apply"] = bool(j) and (not link or host_matches(link, "hollylist.com"))
