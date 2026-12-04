"""Job pages that carry a schema.org JobPosting in JSON-LD (Dribbble, Work With Indies)."""

import html
import json
import re

import httpx

from backend.analyzer.work_arrangement import REMOTE
from backend.scraper._shared.html_text import html_to_text
from backend.scraper.ingest.source import (
    BoardError,
)


def _fix_escapes(text: str) -> str:
    """Double every backslash that does not start a valid JSON escape, reading pairs left to
    right so an escaped backslash (\\\\) stays one escape."""
    return re.sub(
        r"\\(.)",
        lambda m: m.group(0) if m.group(1) in '"\\/bfnrtu' else "\\\\" + m.group(1),
        text,
        flags=re.S,
    )


def _jobposting_ld(html_text: str) -> dict:
    """The first schema.org JobPosting in the page's JSON-LD blocks, or {}. Work With Indies
    writes invalid escapes such as `\\_blank`; a block that fails is parsed again with those
    backslashes doubled."""
    for block in re.findall(
        r"<script[^>]*application/ld\+json[^>]*>(.*?)</script>", html_text, re.S
    ):
        try:
            data = json.loads(block, strict=False)
        except ValueError:
            try:
                data = json.loads(_fix_escapes(block), strict=False)
            except ValueError:
                continue
        for item in data if isinstance(data, list) else [data]:
            if isinstance(item, dict) and "JobPosting" in str(item.get("@type")):
                return item
    return {}


def _ld_place(ld: dict) -> str:
    places = ld.get("jobLocation") or []
    out = []
    for p in places if isinstance(places, list) else [places]:
        addr = (p or {}).get("address") or {}
        parts = [
            addr.get(k) for k in ("addressLocality", "addressRegion", "addressCountry")
        ]
        out.append(", ".join(dict.fromkeys(x for x in parts if x and x != "null")))
    return "; ".join(x for x in out if x)


def _apply_ld(row: dict, ld: dict) -> None:
    """Description, place and remote flag from a JobPosting; a field the page lacks keeps the feed's value."""
    text = html_to_text(html.unescape(ld.get("description") or ""))
    if text:
        row["description"] = text
    if str(ld.get("jobLocationType") or "").upper() == "TELECOMMUTE":
        row["arrangement"] = REMOTE
        where = ld.get("applicantLocationRequirements") or {}
        where = where.get("name") if isinstance(where, dict) else ""
        row["location"] = f"Remote: {where}" if where else (row["location"] or "Remote")
    elif _ld_place(ld):
        row["location"] = _ld_place(ld)
    row["company"] = row["company"] or (
        (ld.get("hiringOrganization") or {}).get("name") or ""
    )


async def _ld_detail(client: httpx.AsyncClient, row: dict) -> str:
    """Fill `row` from the job page and return the page."""
    resp = await client.get(row["url"])
    if resp.status_code >= 400:
        raise BoardError(f"HTTP {resp.status_code} from {row['url']}")
    _apply_ld(row, _jobposting_ld(resp.text))
    return resp.text
