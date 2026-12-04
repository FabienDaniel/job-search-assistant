"""Eluta RSS items to pipeline rows, and its refusals as errors. No I/O."""

import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

from backend.scraper._shared.html_text import html_to_text
from backend.scraper.ingest.source import BoardError, make_row


def _items(xml_text: bytes) -> list:
    """The feed's items; a refusal comes as one item titled "Too Many …" that links to /contact."""
    items = ET.fromstring(xml_text).findall("./channel/item")
    if len(items) == 1:
        title = (items[0].findtext("title") or "").strip()
        if title.startswith("Too Many") or (items[0].findtext("link") or "").rstrip(
            "/"
        ).endswith("/contact"):
            reason = " ".join((items[0].findtext("description") or "").split())[:160]
            raise BoardError(
                f"Eluta answered {title}" + (f": {reason}" if reason else "")
            )
    return items


def _row(it) -> dict:
    try:
        posted = parsedate_to_datetime(it.findtext("pubDate") or "").isoformat()
    except (TypeError, ValueError):
        posted = None
    return make_row(
        title=it.findtext("title"),
        company=(it.findtext("employer") or "").strip(),
        url=(it.findtext("link") or "").split("?")[0],
        location=(it.findtext("location") or "").strip(),
        description=html_to_text(
            it.findtext("description") or ""
        ),  # a snippet until the detail fills it
        posted=posted,
    )
