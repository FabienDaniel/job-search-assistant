"""What several creative boards share: the GraphQL call, the arrangement and remote words, the
RSS date."""

import re
from email.utils import parsedate_to_datetime
from typing import Optional

import httpx

from backend.analyzer.work_arrangement import HYBRID, ONSITE, REMOTE
from backend.scraper.ingest.source import (
    BoardError,
)

_ARRANGEMENT = {"REMOTE": REMOTE, "HYBRID": HYBRID, "ONSITE": ONSITE}


async def _gql(
    client: httpx.AsyncClient, url: str, query: str, variables: dict, headers=None
) -> dict:
    resp = await client.post(
        url, json={"query": query, "variables": variables}, headers=headers
    )
    if resp.status_code >= 400:
        raise BoardError(f"HTTP {resp.status_code} from {url}")
    body = resp.json()
    if body.get("errors"):
        raise BoardError(
            "GraphQL: "
            + "; ".join(str(e.get("message"))[:160] for e in body["errors"][:2])
        )
    return body.get("data") or {}


_REMOTE_WORDS = re.compile(r"\b(remote|anywhere|worldwide)\b", re.I)


def _rss_date(text) -> Optional[str]:
    try:
        return parsedate_to_datetime(text or "").isoformat()
    except (TypeError, ValueError):
        return None
