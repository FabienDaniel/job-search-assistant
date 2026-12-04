"""Reading Jobright with the account's own login: the session, the recommendations and the
search page, then the employer's text of each new job."""

import asyncio
import json
import logging
import re

import httpx

from backend.accounts.settings import get_setting, set_setting
from backend.models.db import Search, SessionLocal
from backend.scraper._shared.employer_text import employer_descriptions
from backend.scraper.ingest.source import BoardError
from backend.scraper.postings.postings import resolve_short_links
from backend.scraper.sources.jobright.parse import SITE_BASE, listing_row

logger = logging.getLogger("jobnavigator.jobright")


class SessionExpiredError(Exception):
    """Raised when Jobright session is invalid/expired mid-scrape."""

    pass


API_BASE = "https://swan-api.jobright.ai"
# Delay between pagination requests (seconds) — Jobright does bot/fingerprint checks
DELAY_BETWEEN_PAGES = 7.0
# Retry config for 403/429
MAX_RETRIES = 3
RETRY_BACKOFF = [15, 45, 90]  # seconds to wait on each retry


def _get_setting(db, key, default=""):
    return get_setting(db, key, default)


def _save_setting(db, key, value):
    set_setting(db, key, value)
    db.commit()


async def _login(email: str, password: str) -> str:
    """Log in to Jobright.ai and return SESSION_ID cookie."""
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(
            f"{API_BASE}/swan/auth/login/pwd",
            json={"email": email, "password": password},
        )
        resp.raise_for_status()
        data = resp.json()
        if not data.get("success"):
            raise RuntimeError(f"Jobright login failed: {data}")

        session_id = None
        for cookie in resp.cookies.jar:
            if cookie.name == "SESSION_ID":
                session_id = cookie.value
                break

        if not session_id:
            # Fallback: parse from raw header
            for val in resp.headers.get_list("set-cookie"):
                if "SESSION_ID=" in val:
                    session_id = val.split("SESSION_ID=")[1].split(";")[0]
                    break

        if not session_id:
            raise RuntimeError("Login succeeded but no SESSION_ID cookie returned")

        logger.info("Jobright login successful")
        return session_id


async def _ensure_session(force_relogin: bool = False) -> str:
    """Get a valid session ID, logging in if needed; force_relogin skips validation and re-logs in when the API returns 200+empty despite a seemingly valid session."""
    db = SessionLocal()
    try:
        session_id = _get_setting(db, "jobright_session_id")

        # Validate existing session (auth only). Empty jobList with success=true is
        # normal (cache depleted) — refresh=true on the first fetch handles it.
        if session_id and not force_relogin:
            try:
                async with httpx.AsyncClient(timeout=15) as client:
                    resp = await client.get(
                        f"{API_BASE}/swan/recommend/list/jobs?position=0&count=1",
                        cookies={"SESSION_ID": session_id},
                    )
                    if resp.status_code in (401, 403):
                        logger.info(
                            f"Jobright session returned {resp.status_code}, re-logging in"
                        )
                    else:
                        data = resp.json()
                        if data.get("success"):
                            return session_id
                        logger.info(
                            f"Jobright session invalid (success=false): {data.get('message', '')}"
                        )
            except Exception as e:
                logger.info(f"Jobright session validation failed: {e}")
        elif force_relogin:
            logger.info("Jobright: forced re-login requested")

        email = _get_setting(db, "jobright_email")
        password = _get_setting(db, "jobright_password")
        if not email or not password:
            # T7-11 / QA F5: a member on its own Jobright section with nothing set reads ""
            # here (never the owner's credentials), so its copied search fails with this.
            raise RuntimeError(
                "Jobright is not set up for this account: set your Jobright "
                "email and password in Settings › Jobright.ai"
            )

        session_id = await _login(email, password)

        # Persist session for reuse across restarts, stamping when it was obtained —
        # the cookie is redacted on GET /settings, so age is the only signal left.
        from datetime import datetime as _dt
        from datetime import timezone as _tz

        _save_setting(db, "jobright_session_id", session_id)
        _save_setting(db, "jobright_session_obtained_at", _dt.now(_tz.utc).isoformat())
        return session_id
    finally:
        db.close()


async def _fetch_recommendations(
    session_id: str, position: int, count: int = 20, refresh: bool = False
) -> list[dict] | None:
    """Fetch a page of recommendations; refresh=True (position=0 only) forces Jobright to regenerate its pool. Returns None when rate-limit retries are exhausted (caller should stop), or raises SessionExpiredError on 401."""
    params = {"position": position, "count": count}
    if refresh:
        params["refresh"] = "true"
    for attempt in range(MAX_RETRIES + 1):
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.get(
                f"{API_BASE}/swan/recommend/list/jobs",
                params=params,
                cookies={"SESSION_ID": session_id},
            )
            if resp.status_code == 401:
                raise SessionExpiredError("Jobright returned 401 — session expired")
            if resp.status_code in (403, 429):
                if attempt < MAX_RETRIES:
                    wait = RETRY_BACKOFF[attempt]
                    logger.warning(
                        f"Jobright {resp.status_code} at position={position}, waiting {wait}s (retry {attempt + 1}/{MAX_RETRIES})"
                    )
                    await asyncio.sleep(wait)
                    continue
                else:
                    logger.error(
                        f"Jobright {resp.status_code} at position={position}, retries exhausted — stopping pagination"
                    )
                    return None  # signal caller to stop
            resp.raise_for_status()
            data = resp.json()
            if not data.get("success"):
                msg = data.get("message", "")
                # Some auth failures come as success=false with a message
                if (
                    "login" in msg.lower()
                    or "auth" in msg.lower()
                    or "session" in msg.lower()
                ):
                    raise SessionExpiredError(f"Jobright API auth error: {msg}")
                raise RuntimeError(f"Jobright recommendations API error: {data}")
            return data.get("result", {}).get("jobList", [])
    return None


async def _fetch_search_ssr(keyword: str, location: str = "") -> tuple[list[dict], int]:
    """Fetch jobs via SSR search page (__NEXT_DATA__). Returns (jobs, total_count)."""
    params = {"titleKeyword": keyword, "visit": "search"}
    # A jobright search has no location input: neither form shows the field for
    # this mode. So a stored row carries "United States" only as the old column
    # default or as a leftover from a mode change, and a new row carries "".
    # The two populations send different requests, and that is accepted: they
    # get the same answer. Measured with "program manager", no location gave
    # totalJobs=2026 and "United States" gave 2027, and the one extra job was
    # posted between the two requests. The stored text is sent as it is, so a
    # location that an API client sets on purpose still reaches jobright.
    if location:
        params["location"] = location

    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.get(f"{SITE_BASE}/jobs/search", params=params)
        resp.raise_for_status()

        match = re.search(
            r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', resp.text, re.DOTALL
        )
        if not match:
            logger.warning("Jobright SSR: __NEXT_DATA__ not found")
            return [], 0

        next_data = json.loads(match.group(1))
        page_props = next_data.get("props", {}).get("pageProps", {})
        job_list = page_props.get("jobList", [])
        total = page_props.get("totalJobs", len(job_list))
        return job_list, total


async def _recommendations(session_id: str, limit: int) -> list:
    """Up to `limit` recommendations, a page every DELAY_BETWEEN_PAGES seconds. refresh=true on
    the first page forces Jobright to regenerate its pool, which empties after earlier
    scrapes. A 401 re-logs in once. When the rate-limit retries run out, the pages stop with
    what came."""
    rows = []
    reauth_attempted = False
    position = 0
    page_size = 20
    empty_pages = 0
    while len(rows) < limit:
        if position > 0:
            await asyncio.sleep(DELAY_BETWEEN_PAGES)
        try:
            raw_list = await _fetch_recommendations(
                session_id,
                position,
                page_size,
                refresh=(position == 0),
            )
        except SessionExpiredError:
            if reauth_attempted:
                logger.error("Jobright: session expired again after re-auth — aborting")
                break
            logger.warning(
                "Jobright: session expired mid-scrape (401), re-authenticating..."
            )
            reauth_attempted = True
            session_id = await _ensure_session(force_relogin=True)
            continue  # retry same position with new session

        if raw_list is None:
            logger.warning(
                f"Jobright: stopping pagination at position={position} due to rate limit"
            )
            break
        if not raw_list:
            empty_pages += 1
            if empty_pages >= 2:
                break
            position += page_size
            continue
        empty_pages = 0
        rows += raw_list
        position += page_size
    return rows[:limit]


async def listing(client: httpx.AsyncClient, search: Search, limit: int) -> list:
    """The search page's first 20 jobs for a search term, else the account's recommendations.
    Jobright reads through its own clients with the session cookie, not the pipeline's."""
    try:
        session_id = await _ensure_session()
        if (search.search_term or "").strip():
            raw_list, total = await _fetch_search_ssr(
                search.search_term, search.location or ""
            )
            logger.info(
                f"Jobright search '{search.search_term}': {len(raw_list)} jobs (total: {total})"
            )
        else:
            raw_list = await _recommendations(session_id, limit)
    except BoardError:
        raise
    except Exception as e:
        # The run history has always shown Jobright's own message as is.
        raise BoardError(str(e)) from e
    return [listing_row(r) for r in raw_list]


async def read_employer_text(client: httpx.AsyncClient, row: dict) -> None:
    """Jobright's description is its own AI summary, so a new job gets the employer's text from
    its own link, and copies of one role can be proven (employer_text.py). The summary stays
    when the link is a board or its text cannot be read."""
    landed = await resolve_short_links([row["url"]])
    row["apply_url"] = landed.get(row["url"])
    await employer_descriptions([row], landed)
