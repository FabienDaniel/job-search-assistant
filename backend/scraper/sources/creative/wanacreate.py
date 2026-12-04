"""Wana Create: its Typesense search, with the search key its own config call hands out."""

import time

import httpx

from backend.models.db import Search
from backend.scraper._shared.html_text import html_to_text
from backend.scraper.ingest.source import (
    BoardError,
    annual_usd,
    city_of,
    make_row,
    term_of,
)
from backend.scraper.sources.creative.common import _ARRANGEMENT

_WANA_CONFIG = "https://wana-api-server-prod.onrender.com/api/v1/typesense/config"
_WANA_PAGE = 100
_WANA_JOB = "https://www.wanacreate.art/jobs/"


def _wana_filter(search: Search) -> str:
    parts = []
    if search.is_remote:
        parts.append("workType:=REMOTE")
    city = city_of(search)
    if city and not search.is_remote:
        parts.append(f"location.city:=`{city.replace('`', '')}`")
    if search.hours_old:
        parts.append(f"createdAt_ts:>{int(time.time()) - int(search.hours_old) * 3600}")
    return " && ".join(parts)


def _wana_row(doc: dict) -> dict:
    sal = doc.get("salary") or {}
    sal_min, sal_max = annual_usd(
        sal.get("min"), sal.get("max"), sal.get("period"), sal.get("currency")
    )
    loc = doc.get("location") or {}
    link = doc.get("jobLink") or ""
    return make_row(
        title=doc.get("title"),
        company=(doc.get("company") or {}).get("name") or "",
        # The original posting when Wana Create copied it from another board, so it dedups with that board's row.
        url=link if link.startswith("http") else f"{_WANA_JOB}{doc.get('id')}",
        location=loc.get("name") or loc.get("city") or "",
        description=html_to_text(doc.get("description") or ""),
        salary_min=sal_min,
        salary_max=sal_max,
        arrangement=_ARRANGEMENT.get(str(doc.get("workType") or "").upper()),
        posted=doc.get("createdAt"),
        easy_apply=not link,
    )


async def _wana_list(client: httpx.AsyncClient, search: Search, limit: int) -> list:
    # The site's own config call hands every visitor this search-only key; the API host
    # sleeps when idle, so the first answer can take most of a minute.
    cfg = (await client.get(_WANA_CONFIG, timeout=90)).json()
    key, endpoint = cfg.get("api_key"), (cfg.get("endpoint") or "").rstrip("/")
    if not key or not endpoint.startswith("https://"):
        raise BoardError("Wana Create sent no search key")
    params = {
        "q": term_of(search) or "*",
        "query_by": "title,keywords",
        "sort_by": "createdAt_ts:desc",
        "per_page": _WANA_PAGE,
        "prefix": "false",
    }
    filt = _wana_filter(search)
    if filt:
        params["filter_by"] = filt
    rows, page = [], 1
    while len(rows) < limit:
        resp = await client.get(
            f"{endpoint}/collections/jobs/documents/search",
            params=dict(params, page=page),
            headers={"X-TYPESENSE-API-KEY": key},
        )
        if resp.status_code >= 400:
            raise BoardError(f"HTTP {resp.status_code} from the Wana Create search")
        body = resp.json()
        hits = body.get("hits") or []
        rows += [_wana_row(h.get("document") or {}) for h in hits]
        if not hits or page * _WANA_PAGE >= (body.get("found") or 0):
            break
        page += 1
    return rows[:limit]
