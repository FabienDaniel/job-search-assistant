"""Dribbble: the keyword RSS feed, then each new job's page and its apply redirect."""

import re
import xml.etree.ElementTree as ET

import httpx

from backend.analyzer.work_arrangement import REMOTE
from backend.models.db import Search
from backend.scraper.ingest.source import (
    BoardError,
    employer_apply,
    make_row,
    term_of,
)
from backend.scraper.sources.creative.common import _REMOTE_WORDS, _rss_date
from backend.scraper.sources.creative.jsonld import _ld_detail

_DRIBBBLE_RSS = "https://dribbble.com/jobs.rss"
_DRIBBBLE_TITLE = re.compile(
    r"^(?P<company>.*?) is hiring for a position of (?P<title>.*?)(?: in (?P<place>.*))?$"
)


async def _dribbble_list(client: httpx.AsyncClient, search: Search, limit: int) -> list:
    """The keyword feed (about 50 newest). The feed item has no text; the job page's JSON-LD has it."""
    resp = await client.get(_DRIBBBLE_RSS, params={"keyword": term_of(search)})
    if resp.status_code >= 400:
        raise BoardError(f"HTTP {resp.status_code} from the Dribbble feed")
    rows = []
    for it in ET.fromstring(resp.content).findall("./channel/item"):
        m = _DRIBBBLE_TITLE.match(" ".join((it.findtext("title") or "").split()))
        title, place = (
            (m.group("title"), m.group("place") or "")
            if m
            else (it.findtext("title"), "")
        )
        rows.append(
            make_row(
                title=title,
                company=it.findtext("{http://purl.org/dc/elements/1.1/}creator")
                or (m.group("company") if m else ""),
                url=(it.findtext("link") or "").split("?")[0],
                location=place,
                arrangement=REMOTE if _REMOTE_WORDS.search(place) else None,
                posted=_rss_date(it.findtext("pubDate")),
            )
        )
    return rows[:limit]


async def _dribbble_detail(client: httpx.AsyncClient, row: dict) -> None:
    """The JSON-LD names no apply link; the page's Apply button, /apply_now, redirects to it."""
    await _ld_detail(client, row)
    resp = await client.get(f"{row['url']}/apply_now", follow_redirects=False)
    row["apply_url"] = employer_apply(resp.headers.get("location"))
