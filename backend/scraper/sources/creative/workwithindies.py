"""Work With Indies: the RSS of its 100 newest jobs, then each new job's page and Apply button."""

import html
import re
import xml.etree.ElementTree as ET

import httpx

from backend.analyzer.work_arrangement import REMOTE
from backend.models.db import Search
from backend.scraper._shared.html_text import html_to_text
from backend.scraper.ingest.source import (
    BoardError,
    employer_apply,
    make_row,
)
from backend.scraper.sources.creative.common import _REMOTE_WORDS, _rss_date
from backend.scraper.sources.creative.jsonld import _ld_detail

_WWI_RSS = "https://www.workwithindies.com/careers/rss.xml"
_WWI_TITLE = re.compile(
    r"^(?P<company>.*?) is hiring an? (?P<title>.*?)(?: to work (?P<place>.*))?$"
)


async def _wwi_list(client: httpx.AsyncClient, search: Search, limit: int) -> list:
    """The 100 newest indie game jobs; the feed takes no search, so the title filter narrows it."""
    resp = await client.get(_WWI_RSS)
    if resp.status_code >= 400:
        raise BoardError(f"HTTP {resp.status_code} from the Work With Indies feed")
    rows = []
    for it in ET.fromstring(resp.content).findall("./channel/item"):
        m = _WWI_TITLE.match(" ".join((it.findtext("title") or "").split()))
        place = (m.group("place") or "") if m else ""
        rows.append(
            make_row(
                title=m.group("title") if m else it.findtext("title"),
                company=m.group("company") if m else "",
                url=it.findtext("link") or "",
                location=place,
                description=html_to_text(it.findtext("description") or ""),
                # "to work from CET ± 3 hours": a time-zone band is a remote job
                arrangement=REMOTE
                if _REMOTE_WORDS.search(place) or place.lower().startswith("from ")
                else None,
                posted=_rss_date(it.findtext("pubDate")),
            )
        )
    return rows[:limit]


async def _wwi_detail(client: httpx.AsyncClient, row: dict) -> None:
    """The JSON-LD names no apply link; the page's Apply button holds a link or a mailto:."""
    page = await _ld_detail(client, row)
    button = re.search(r'<a\b[^>]*\bid="apply-top"[^>]*>', page)
    href = re.search(r'\bhref="([^"]*)"', button.group(0)) if button else None
    row["apply_url"] = employer_apply(html.unescape(href.group(1))) if href else None
