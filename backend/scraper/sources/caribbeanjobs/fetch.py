"""Reading caribbeanjobs.com: the search pages, one query per keyword alternative, then one
job page per new job. The board answers many networks with a Cloudflare challenge."""

import logging

import httpx

from backend.models.db import Search
from backend.scraper._shared.bot_wall import is_bot_wall
from backend.scraper.ingest.http import get_with_retry
from backend.scraper.ingest.source import BoardError, DetailHalt, PageGone
from backend.scraper.sources.caribbeanjobs.parse import (
    BASE,
    _parse_card,
    _parse_detail,
    finish,
    listing_row,
    query_plan,
)

logger = logging.getLogger("jobnavigator.caribbeanjobs")

LIST_URL = f"{BASE}/ShowResults.aspx"
_MAX_PAGES = 50  # defensive cap: 1250 listing rows / scrape
# Detail pages: two at a time, about a second apart with a little jitter, to stay gentle on a
# small board (a 100-job run takes about a minute, fine for a scheduled scrape).
_DETAIL_CONCURRENCY = 2
_DETAIL_DELAY = (0.75, 1.25)
_UA = "JobNavigator/1.0 (+https://github.com/vesaias/JobNavigator)"
# A job page that answers with one of these is gone; its job is skipped without a warning.
_GONE = (404, 410)

# The run error, Test error and health reason when the board answers with a Cloudflare
# challenge (seen from our install on every request, with any User-Agent). The scraper does
# not try to pass the challenge. The editor shows the same block in
# frontend/src/sourceBlocks.js (`MODE_BLOCKS.caribbeanjobs`); change both places together.
CLOUDFLARE_BLOCKED = (
    "CaribbeanJobs is behind a Cloudflare challenge from this network; "
    "the scraper cannot pass it (HTTP {status})"
)


class CloudflareChallenge(BoardError):
    """The board answered with a Cloudflare challenge page instead of content."""

    def __init__(self, status: int):
        super().__init__(CLOUDFLARE_BLOCKED.format(status=status))
        self.status = status


def _is_cloudflare_challenge(resp) -> bool:
    """True if a response is a Cloudflare challenge rather than the page. A 403/503 counts on
    the `cf-mitigated: challenge` header, a challenge marker in the body, or `server:
    cloudflare`; any status counts when the body is the challenge interstitial itself."""
    headers = getattr(resp, "headers", None) or {}
    if (headers.get("cf-mitigated") or "").strip().lower() == "challenge":
        return True
    body = getattr(resp, "text", "") or ""
    if is_bot_wall(body):
        return True
    if resp.status_code in (403, 503):
        low = body.lower()
        if "cf-chl" in low or "challenge-platform" in low:
            return True
        if "cloudflare" in (headers.get("server") or "").lower():
            return True
    return False


async def _get(client: httpx.AsyncClient, url: str, params: dict | None = None):
    """GET with a bounded backoff on 429, so a throttling board slows us down instead of failing
    the run. The last response is returned either way; the caller raises for non-200."""
    return await get_with_retry(
        client, url, params, label="caribbeanjobs", headers={"User-Agent": _UA}
    )


async def _fetch_keyword(
    client: httpx.AsyncClient, base: dict, keyword: str, wanted: int
) -> list[dict]:
    """Paginate one keyword query up to `wanted` rows."""
    from bs4 import BeautifulSoup

    out: list[dict] = []
    for page in range(1, _MAX_PAGES + 1):
        if wanted <= 0 or len(out) >= wanted:
            break
        params = dict(base, Page=page)
        if keyword:
            params["Keywords"] = keyword
        resp = await _get(client, LIST_URL, params=params)
        if _is_cloudflare_challenge(resp):
            raise CloudflareChallenge(resp.status_code)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
        cards = soup.select("div.job-result")
        if not cards:
            break
        out.extend(_parse_card(c) for c in cards)
        if not soup.select_one('link[rel="next"]'):
            break
    return out[:wanted] if wanted > 0 else []


async def _fetch_listings(
    client: httpx.AsyncClient, base: dict, keywords: list[str], wanted: int
) -> list[dict]:
    """Run each keyword query (an OR of comma-separated alternatives — the board ANDs bare words
    and has no reliable OR) and merge them, keeping one row per canonical job URL. An empty
    `keywords` is a single URL-filters-only query."""
    out: list[dict] = []
    seen: set[str] = set()
    for keyword in keywords or [None]:
        if len(out) >= wanted:
            break
        for job in await _fetch_keyword(client, base, keyword, wanted - len(out)):
            url = job["url"]
            if not url or url in seen:
                continue
            seen.add(url)
            out.append(job)
    return out


async def listing(client: httpx.AsyncClient, search: Search, limit: int) -> list:
    """The search's query plan, merged and cut to `limit` rows."""
    base, keywords = query_plan(search)
    return [
        listing_row(c) for c in await _fetch_listings(client, base, keywords, limit)
    ]


async def read_page(client: httpx.AsyncClient, row: dict) -> None:
    """Fill `row` from its job page. Only a page that answered 200 counts: any other answer
    raises, and the job waits for a later run rather than being stored with the listing's
    blurb. A page still answering 429 after its retries, or a Cloudflare challenge, stops
    the board's other pages this run."""
    resp = await _get(client, row["url"])
    if resp.status_code == 429:
        raise DetailHalt("still rate-limited (429) after retries")
    if _is_cloudflare_challenge(resp):
        raise DetailHalt("behind a Cloudflare challenge")
    if resp.status_code in _GONE:
        raise PageGone(f"HTTP {resp.status_code}")
    if resp.status_code != 200:
        raise BoardError(f"HTTP {resp.status_code}")
    row.update(finish(_parse_detail(resp.text, row["card"])))
