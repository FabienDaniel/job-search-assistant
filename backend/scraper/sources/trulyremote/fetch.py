"""Reading TrulyRemoteWork: the roster in one request, then one `.md` page per new job."""

import copy
import logging
import re
import time

import httpx

from backend.models.db import Search
from backend.scraper.ingest.http import get_with_retry
from backend.scraper.ingest.source import BoardError, DetailHalt, PageGone
from backend.scraper.sources.trulyremote.parse import (
    _DESCRIPTION_RE,
    _get_url,
    _parse_detail,
    _parse_roster,
    finish,
    listing_row,
)

logger = logging.getLogger("jobnavigator.trulyremote")

BASE = "https://trulyremotework.com"
ROSTER_URL = f"{BASE}/llms-full.txt"
_UA = "JobNavigator/1.0 (+https://github.com/vesaias/JobNavigator)"
_DETAIL_CONCURRENCY = 2  # gentle: the board is small and invites ingestion
_DETAIL_DELAY = (0.8, 1.2)  # seconds between detail fetches (jittered)
# The parsed roster, kept for as long as the board's Cache-Control allows (at most an hour).
_ROSTER_TTL_CAP = 3600
_roster_cache: dict = {"rows": None, "expires": 0.0}
# A job page that answers with one of these is gone; its job is skipped without a warning.
_GONE = (404, 410)


async def _get(client: httpx.AsyncClient, url: str, params: dict | None = None):
    """GET with a bounded backoff on 429, so a throttling board slows us down instead of failing."""
    return await get_with_retry(
        client, url, params, label="trulyremote", headers={"User-Agent": _UA}
    )


def _cache_ttl(headers) -> int:
    """Seconds the board lets us reuse a response: `max-age`, else `s-maxage` (the corpus sends
    only `s-maxage=3600`), capped at _ROSTER_TTL_CAP; 0 for `no-store`/`no-cache` or none."""
    cc = ((headers or {}).get("Cache-Control") or "").lower()
    if "no-store" in cc or "no-cache" in cc:
        return 0
    m = re.search(r"(?<![\w-])max-age\s*=\s*(\d+)", cc) or re.search(
        r"\bs-maxage\s*=\s*(\d+)", cc
    )
    return min(int(m.group(1)), _ROSTER_TTL_CAP) if m else 0


async def _fetch_roster(client: httpx.AsyncClient) -> list[dict]:
    """One request for the whole corpus (`llms-full.txt` lists every open job), reused for as
    long as its Cache-Control allows. llms.txt asks clients to cache and respect that header,
    and the corpus has no ETag or Last-Modified, so a conditional GET is not possible. Runs and
    Tests share the cache; it holds the board's raw rows, the same for every account."""
    now = time.monotonic()
    if _roster_cache["rows"] is not None and now < _roster_cache["expires"]:
        return copy.deepcopy(_roster_cache["rows"])
    resp = await _get(client, ROSTER_URL)
    resp.raise_for_status()
    rows = _parse_roster(resp.text)
    ttl = _cache_ttl(resp.headers)
    _roster_cache.update(rows=rows if ttl else None, expires=now + ttl)
    return copy.deepcopy(rows)


async def listing(client: httpx.AsyncClient, search: Search, limit: int) -> list:
    """The whole roster. It is not query-filtered, so the title and company filters do the
    narrowing and results_wanted caps the new jobs read (the board is `cap_new`), never this
    list: a keyword search could otherwise miss its matches entirely."""
    return [listing_row(j) for j in await _fetch_roster(client)]


async def read_page(client: httpx.AsyncClient, row: dict) -> None:
    """Fill `row` from its `.md` twin. Only a page that answered 200 with a `## Description`
    section counts: a page that failed, is gone or came back in another shape raises, and the
    job waits for a later run rather than being stored with the roster's short blurb. A page
    still answering 429 after its retries stops the board's other pages this run."""
    resp = await _get(client, _get_url(row["url"]))
    if resp.status_code == 429:
        raise DetailHalt("still rate-limited (429) after retries")
    if resp.status_code in _GONE:
        raise PageGone(f"HTTP {resp.status_code}")
    if resp.status_code != 200 or not _DESCRIPTION_RE.search(resp.text or ""):
        raise BoardError(
            f"HTTP {resp.status_code}"
            + (", no Description section" if resp.status_code == 200 else "")
        )
    row.update(finish(_parse_detail(resp.text, row)))
