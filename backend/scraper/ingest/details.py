"""Listing every board, then the detail queries for the rows a run will save."""

import asyncio
import copy
import logging
import random
from typing import Optional

import httpx

from backend.models.db import Search
from backend.scraper.ingest.source import (
    BoardError,
    BoardPaused,
    DetailHalt,
    PageGone,
    _error_text,
)

logger = logging.getLogger("jobnavigator.ingest")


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


def _defer_failed_details(
    fresh: list, breakdown: dict, boards: Optional[dict] = None
) -> list:
    """Drop the rows whose detail query failed and left them with no description: saved
    empty, scoring would fall back to reading the board's page, which these boards draw by
    script (Behance), so the text would be the page chrome. They are counted as `deferred`
    and read again on the next run. A row that kept a listing text (Eluta's feed snippet)
    stays, unless its board says that text is only a blurb (`detail_required`)."""
    out = []
    for r in fresh:
        board = (boards or {}).get(r["source"])
        if r.get("detail_error") and (
            (board is not None and board.detail_required)
            or not (r.get("description") or "").strip()
        ):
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
    its breakdown row, a paused one `paused`, and the others still count."""
    if not boards:
        raise BoardError("no board selected")
    keys = list(boards)
    outcomes = await asyncio.gather(
        *(boards[k].listing(client, search, limit) for k in keys),
        return_exceptions=True,
    )
    breakdown, rows, seen = {}, [], set()
    for key, outcome in zip(keys, outcomes):
        if isinstance(outcome, BoardPaused):
            breakdown[key] = {"seen": 0, "new": 0, "paused": outcome.as_dict()}
            logger.info(f"{key} for '{search.name}': {outcome}")
            continue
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


async def _fill_details(
    client: httpx.AsyncClient, rows: list, boards: dict, memo: Optional[dict] = None
) -> None:
    """Run the board's detail query for each row that needs one. A row whose query fails
    keeps its listing fields and gets `detail_error`.

    `memo` is a shared fetch's scratch space. A job page an earlier subscriber already read is
    taken from `<board>_details` rather than requested again, and once a detail query raised
    DetailHalt, `<board>_halt` stops every later query of that board for all subscribers.
    Only what the page said goes in it, never what a filter decided."""
    memo = {} if memo is None else memo
    sems = {k: asyncio.Semaphore(b.detail_concurrency) for k, b in boards.items()}

    async def one(r):
        key = r["source"]
        board = boards[key]
        if board.detail is None:
            return
        cache = memo.setdefault(f"{key}_details", {})
        halt = memo.setdefault(f"{key}_halt", {})
        misses = memo.setdefault(f"{key}_misses", {"n": 0})
        url = r["url"]
        if url in cache:
            r.update(copy.deepcopy(cache[url]))
            return
        async with sems[key]:
            if halt.get("reason"):
                r["detail_error"] = halt["reason"]
                return
            try:
                await board.detail(client, r)
                cache[url] = copy.deepcopy(r)
                misses["n"] = 0
            except DetailHalt as e:
                if not halt.get("reason"):
                    logger.warning(
                        f"{key}: {e}; the remaining job pages wait for the next run"
                    )
                halt["reason"] = r["detail_error"] = _error_text(e)
                return
            except PageGone as e:
                r["detail_error"] = _error_text(e)
                logger.debug(f"{key} job page gone: {url} ({e})")
            except Exception as e:
                r["detail_error"] = _error_text(e)
                logger.warning(f"{key} detail failed for {url}: {r['detail_error']}")
                misses["n"] += 1
                if board.detail_misses and misses["n"] >= board.detail_misses:
                    halt["reason"] = (
                        f"{misses['n']} job pages failed in a row; the rest wait for the next run"
                    )
                    logger.warning(f"{key}: {halt['reason']}")
            if board.detail_delay:
                await asyncio.sleep(random.uniform(*board.detail_delay))

    await asyncio.gather(*(one(r) for r in rows))
