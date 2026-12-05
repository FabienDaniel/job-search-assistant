"""Reading the Himalayas search API, newest first, page by page."""

import httpx

from backend.models.db import Search
from backend.scraper.ingest.source import BoardError, country_name, term_of, too_old
from backend.scraper.sources.himalayas.parse import _row

_SEARCH = "https://himalayas.app/jobs/api/search"
_PAGE = 20  # fixed by the API
_MAX_PAGES = 25


async def _list(client: httpx.AsyncClient, search: Search, limit: int) -> list:
    """Country keeps the jobs open to that country (the API takes the English name). Results
    come newest first, so paging stops at the first job older than Hours old."""
    params = {"q": term_of(search), "sort": "recent"}
    country = country_name(search)
    if country:
        params["country"] = country
    rows = []
    for page in range(1, _MAX_PAGES + 1):
        resp = await client.get(_SEARCH, params=dict(params, page=page))
        if resp.status_code >= 400:
            raise BoardError(f"HTTP {resp.status_code} from the Himalayas API")
        jobs = resp.json().get("jobs") or []
        batch = [_row(j) for j in jobs]
        fresh = [r for r in batch if not too_old(r, search.hours_old)]
        rows += fresh
        if len(jobs) < _PAGE or len(fresh) < len(batch) or len(rows) >= limit:
            break
    return rows[:limit]
