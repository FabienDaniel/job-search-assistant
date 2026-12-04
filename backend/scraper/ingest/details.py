"""Listing every board, then the detail queries for the rows a run will save."""

import asyncio
import logging

import httpx

from backend.models.db import Search
from backend.scraper.ingest.source import BoardError, _error_text

logger = logging.getLogger("jobnavigator.ingest")

_DETAIL_CONCURRENCY = 3


def _defer_over_budget(fresh: list, breakdown: dict, boards: dict) -> list:
    """The new rows this run reads, with each board's max_details respected; the rest are
    counted as `deferred` in the board's breakdown row and left for a later run."""
    out, used = [], {}
    for r in fresh:
        cap = boards[r["source"]].max_details
        if cap is not None and used.get(r["source"], 0) >= cap:
            breakdown[r["source"]]["deferred"] = (
                breakdown[r["source"]].get("deferred", 0) + 1
            )
            continue
        used[r["source"]] = used.get(r["source"], 0) + 1
        out.append(r)
    return out


def _defer_failed_details(fresh: list, breakdown: dict) -> list:
    """Drop the rows whose detail query failed and left them with no description: saved
    empty, scoring would fall back to reading the board's page, which these boards draw by
    script (Behance), so the text would be the page chrome. They are counted as `deferred`
    and read again on the next run. A row that kept a listing text (Eluta's feed snippet) stays."""
    out = []
    for r in fresh:
        if r.get("detail_error") and not (r.get("description") or "").strip():
            breakdown[r["source"]]["deferred"] = (
                breakdown[r["source"]].get("deferred", 0) + 1
            )
            continue
        out.append(r)
    return out


async def _collect(
    client: httpx.AsyncClient, search: Search, boards: dict, limit: int
) -> tuple[list, dict]:
    """Every board concurrently: (unique rows, breakdown). A failed board writes `error` into
    its breakdown row and the others still count."""
    if not boards:
        raise BoardError("no board selected")
    keys = list(boards)
    outcomes = await asyncio.gather(
        *(boards[k].listing(client, search, limit) for k in keys),
        return_exceptions=True,
    )
    breakdown, rows, seen = {}, [], set()
    for key, outcome in zip(keys, outcomes):
        if isinstance(outcome, BaseException):
            breakdown[key] = {"seen": 0, "new": 0, "error": _error_text(outcome)}
            logger.warning(
                f"{key} for '{search.name}' failed: {breakdown[key]['error']}"
            )
            continue
        breakdown[key] = {"seen": 0, "new": 0, "returned": len(outcome)}
        for r in outcome:
            r["source"] = key
            if r["url"] and r["title"] and r["url"] not in seen:
                seen.add(r["url"])
                rows.append(r)
    return rows, breakdown


async def _fill_details(client: httpx.AsyncClient, rows: list, boards: dict) -> None:
    """Run the board's detail query for each row that needs one. A row whose query fails
    keeps its listing fields and gets `detail_error`."""
    sem = asyncio.Semaphore(_DETAIL_CONCURRENCY)

    async def one(r):
        detail = boards[r["source"]].detail
        if detail is None:
            return
        async with sem:
            try:
                await detail(client, r)
            except Exception as e:
                r["detail_error"] = _error_text(e)
                logger.warning(
                    f"{r['source']} detail failed for {r['url']}: {r['detail_error']}"
                )

    await asyncio.gather(*(one(r) for r in rows))
