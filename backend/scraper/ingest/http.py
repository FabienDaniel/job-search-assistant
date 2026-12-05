"""The HTTP client the pipeline gives each board, and a GET that waits out a 429."""

import asyncio
import logging

import httpx

logger = logging.getLogger("jobnavigator.ingest")

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/130.0 Safari/537.36"
)


def http_client(mounts=None) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=httpx.Timeout(30),
        follow_redirects=True,
        mounts=mounts,
        headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"},
    )


def retry_after(resp) -> float:
    """Seconds a 429 asks to wait, at most a minute; 0 when it names none."""
    try:
        return min(float(resp.headers.get("Retry-After", "")), 60.0)
    except (TypeError, ValueError):
        return 0.0


async def get_with_retry(
    client: httpx.AsyncClient,
    url: str,
    params=None,
    label: str = "",
    tries: int = 3,
    **request,
) -> httpx.Response:
    """GET with a bounded backoff on 429, so a throttling board slows a run down instead of
    failing it. The last answer comes back as is, 429 included, for the caller to decide.
    `request` goes to every attempt (a board's own headers)."""
    resp = await client.get(url, params=params, **request)
    for attempt in range(tries - 1):
        if resp.status_code != 429:
            return resp
        wait = retry_after(resp) or 5.0 * (2**attempt)
        logger.warning(f"{label or url} rate-limited (429); waiting {wait:.0f}s")
        await asyncio.sleep(wait)
        resp = await client.get(url, params=params, **request)
    return resp
