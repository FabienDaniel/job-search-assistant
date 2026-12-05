"""Paging the freehire search API."""

import httpx

from backend.models.db import Search
from backend.scraper.ingest.source import BoardError
from backend.scraper.sources.freehire.parse import parse_job, query_params

API_URL = "https://freehire.me/api/v1/jobs/search"
PAGE_SIZE = 100
_MAX_PAGES = 50  # 5000 jobs per run at most
_HEADERS = {"User-Agent": "JobNavigator/1.0 (+freehire source)"}


async def listing(client: httpx.AsyncClient, search: Search, limit: int) -> list:
    """Up to `limit` jobs, paged by limit/offset."""
    base = query_params(search)
    raw: list = []
    offset = 0
    for _ in range(_MAX_PAGES):
        if len(raw) >= limit:
            break
        resp = await client.get(
            API_URL,
            params=dict(base, limit=PAGE_SIZE, offset=offset),
            headers=_HEADERS,
        )
        if resp.status_code >= 400:
            raise BoardError(f"HTTP {resp.status_code} from the freehire API")
        payload = resp.json()
        batch = payload.get("data") or []
        if not batch:
            break
        raw.extend(batch)
        offset += PAGE_SIZE
        if offset >= (payload.get("meta") or {}).get("total", 0):
            break
    return [parse_job(r) for r in raw[:limit]]
