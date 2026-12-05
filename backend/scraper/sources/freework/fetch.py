"""Reading the Free-Work search API, newest first, page by page."""

import httpx

from backend.models.db import Search
from backend.scraper.ingest.source import BoardError, term_of, too_old
from backend.scraper.sources.freework.parse import _row

_SEARCH = "https://www.free-work.com/api/job_postings"
_PAGE = 100
_MAX_PAGES = 10
# The API rejects `contracts[]=`. Several values go comma-separated.
_CONTRACTS = {"contract": "contractor", "fulltime": "permanent,fixed-term"}
# The API filters postings by request locale and answers en-US with zero results.
_HEADERS = {"Accept": "application/ld+json", "Accept-Language": "fr"}


async def _list(client: httpx.AsyncClient, search: Search, limit: int) -> list:
    """Results come newest first, so paging stops at the first job older than Hours old."""
    params = {"searchKeywords": term_of(search), "order": "date", "itemsPerPage": _PAGE}
    contracts = _CONTRACTS.get(search.job_type or "")
    if contracts:
        params["contracts"] = contracts
    if search.is_remote:
        params["remoteMode"] = "full"
    rows = []
    for page in range(1, _MAX_PAGES + 1):
        resp = await client.get(
            _SEARCH,
            params=dict(params, page=page),
            headers=_HEADERS,
        )
        if resp.status_code >= 400:
            raise BoardError(f"HTTP {resp.status_code} from the Free-Work API")
        jobs = resp.json().get("hydra:member") or []
        batch = [r for r in (_row(j) for j in jobs) if r["url"]]
        fresh = [r for r in batch if not too_old(r, search.hours_old)]
        rows += fresh
        if len(jobs) < _PAGE or len(fresh) < len(batch) or len(rows) >= limit:
            break
    return rows[:limit]
