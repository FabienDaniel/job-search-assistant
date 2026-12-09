"""A full run: list, filter, read details for new rows, filter again, save."""

import logging
import time
from datetime import datetime, timezone
from typing import Optional

from backend.activity import job_refs
from backend.models.db import Job, Search, SessionLocal, get_existing_external_ids
from backend.scraper.ingest.analysis import analyze_inline, prefetch_h1b
from backend.scraper.ingest.dedup import (
    make_content_hash,
    make_external_id,
    mark_ignored,
)
from backend.scraper.ingest.details import (
    _collect,
    _defer_failed_details,
    _defer_over_budget,
    _fill_details,
)
from backend.scraper.ingest.filters import (
    build_search_exclude_sets,
    search_title_filters,
    title_kept,
)
from backend.scraper.ingest.http import http_client
from backend.scraper.ingest.reject import _rejection
from backend.scraper.ingest.source import (
    _error_text,
    clamp_results,
    external_id,
    is_known,
)
from backend.scraper.ingest.store import _store
from backend.scraper.postings.link_kinds import EASY_APPLY
from backend.scraper.postings.posting_links import counts_as_new
from backend.scraper.postings.postings import resolve_short_links

logger = logging.getLogger("jobnavigator.ingest")


def _all_failed(breakdown: dict, boards: dict) -> Optional[str]:
    """The run's error when no board answered. Boards that failed the same way share one line
    ("Indeed, Greenhouse: the Apify API key is not set")."""
    if not breakdown or not all(v.get("error") for v in breakdown.values()):
        return None
    by_error = {}
    for k, v in breakdown.items():
        by_error.setdefault(v["error"], []).append(
            boards[k].label if k in boards else k
        )
    return " · ".join(f"{', '.join(labels)}: {e}" for e, labels in by_error.items())


def _trim(rows: list, breakdown: dict, boards: dict, limit: int) -> list:
    """A shared listing was read at the largest results_wanted among its subscribers: keep
    this search's own first `limit` rows of each board (a `cap_new` board caps later)."""
    out, taken = [], {}
    for r in rows:
        key = r["source"]
        board = boards[key]
        if not (board.cap_new or board.own_size) and taken.get(key, 0) >= limit:
            continue
        taken[key] = taken.get(key, 0) + 1
        out.append(r)
    for key, n in taken.items():
        breakdown[key]["returned"] = n
    return out


class _FetchView:
    """A search as its shared fetch reads it: the fetch-side values (`shared.params`, the
    largest among the subscribers) over the subscriber's own."""

    def __init__(self, search: Search, params: dict):
        self._search = search
        self._params = params

    def __getattr__(self, name):
        if name in self._params:
            return self._params[name]
        return getattr(self._search, name)


async def _listing(client, search: Search, boards: dict, shared) -> tuple[list, dict]:
    """(rows, breakdown) of every board. Under a shared fetch the listing runs once for every
    subscriber, so it reads only what the target key holds (term, place, boards), never this
    account's filters."""
    limit = clamp_results(search.results_wanted)
    if shared is None:
        return await _collect(client, search, boards, limit)
    wanted = clamp_results(shared.params.get("results_wanted", search.results_wanted))
    view = _FetchView(search, shared.params)
    rows, breakdown = await shared.get(lambda: _collect(client, view, boards, wanted))
    return _trim(rows, breakdown, boards, limit), breakdown


def _cap_new(fresh: list, boards: dict, limit: int) -> list:
    """The first `limit` new rows of each `cap_new` board; other boards' rows all stay."""
    out, taken = [], {}
    for r in fresh:
        key = r["source"]
        if boards[key].cap_new:
            if taken.get(key, 0) >= limit:
                continue
            taken[key] = taken.get(key, 0) + 1
        out.append(r)
    return out


async def run(search: Search, boards: dict, mounts=None, shared=None) -> dict:
    """Full scrape: list → filter → details for new rows → filter by date again → save.
    `boards` is the boards to read by key; `mounts` is what http_client takes. `shared` is
    the SharedFetch of a target several accounts subscribe to (targets.py): the listing and
    the job pages are read once for all of them, and everything after is per account."""
    start = time.time()
    breakdown = {}
    mode = search.search_mode
    try:
        db = SessionLocal()
        new_jobs = kept = ignored_jobs = 0
        outcomes = {"new": [], "known": [], "filtered": []}
        refs = []
        try:
            include_kw, exclude_kw = search_title_filters(search, db)
            global_ex, search_ex = build_search_exclude_sets(db, search)
            existing_ids = get_existing_external_ids(db)

            def rejected(r):
                return _rejection(
                    r, search, boards, include_kw, exclude_kw, global_ex, search_ex
                )

            async with http_client(mounts) as client:
                rows, breakdown = await _listing(client, search, boards, shared)

                def bump(r, field):
                    breakdown[r["source"]][field] = (
                        breakdown[r["source"]].get(field, 0) + 1
                    )

                fresh, title_rejected = [], []
                for r in rows:
                    if rejected(r):
                        if not boards[r["source"]].keep_rejected:
                            bump(r, "filtered")
                        elif not (
                            title_kept(r["title"], include_kw, exclude_kw)[0]
                            or is_known(r, existing_ids)
                        ):
                            title_rejected.append(r)
                        continue
                    kept += 1
                    bump(r, "seen")
                    if not is_known(r, existing_ids):
                        fresh.append(r)
                    else:
                        outcomes["known"].append(external_id(r))
                        if r.get("alt_url"):
                            outcomes["known"].append(
                                make_external_id(r["company"], r["title"], r["alt_url"])
                            )
                fresh = _cap_new(fresh, boards, clamp_results(search.results_wanted))
                fresh = _defer_over_budget(fresh, breakdown, boards)
                await _fill_details(
                    client, fresh, boards, shared.memo if shared else None
                )
                fresh = _defer_failed_details(fresh, breakdown, boards)
            # Behance dates and company names arrive with the detail query.
            late = [r for r in fresh if rejected(r)]
            for r in late:
                kept -= 1
                breakdown[r["source"]]["seen"] -= 1
                bump(r, "filtered")
            late_ids = {id(r) for r in late}
            await prefetch_h1b(
                [r.get("company") for r in fresh if id(r) not in late_ids]
            )
            landed = await resolve_short_links(
                [r.get("apply_url") for r in fresh if id(r) not in late_ids]
            )

            for r in fresh:
                ext_id = external_id(r)
                if ext_id in existing_ids:
                    continue
                job = Job(
                    external_id=ext_id,
                    content_hash=make_content_hash(r["company"], r["title"]),
                    company=r["company"],
                    title=r["title"],
                    url=r["url"],
                    apply_url=landed.get(r.get("apply_url"), r.get("apply_url")),
                    source=boards[r["source"]].job_source or r["source"],
                    search_id=search.id,
                    location=r.get("location") or None,
                    description=r.get("description") or None,
                    status="new",
                    seen=False,
                    saved=False,
                )
                if r.get("easy_apply"):
                    job.link_kind = EASY_APPLY  # kept on insert: link_kinds.classify
                if id(r) in late_ids:
                    # Dropped after its job page was read (Behance dates arrive there): kept as
                    # "ignored", so the next run's dedup skips it before reading the page again.
                    mark_ignored(job)
                    if _store(db, job, ext_id, existing_ids, r):
                        ignored_jobs += 1
                        outcomes["filtered"].append(ext_id)
                    continue
                if r.get("salary_min"):
                    job.salary_min = r["salary_min"]
                    job.salary_max = r.get("salary_max") or r["salary_min"]
                    job.salary_source = "posting"
                try:
                    await analyze_inline(job, db=db, arrangement=r.get("arrangement"))
                except Exception as e:
                    logger.warning(
                        f"{mode} inline analysis failed for {r['title']}: {e}"
                    )
                after = boards[r["source"]].after_analysis
                if after is not None:
                    after(job, r)
                if job.h1b_jd_flag:
                    # Kept as "ignored" (as company scrapes do), so its page is read once.
                    logger.info(
                        f"Ignored (body exclusion): {r['title']} @ {r.get('company') or '?'}"
                    )
                    mark_ignored(job)
                if not _store(db, job, ext_id, existing_ids, r):
                    continue
                outcomes["filtered" if job.status == "ignored" else "new"].append(
                    ext_id
                )
                if job.status == "ignored":
                    ignored_jobs += 1
                elif counts_as_new(job):
                    new_jobs += 1
                    breakdown[r["source"]]["new"] += 1

            for r in title_rejected:
                ext_id = external_id(r)
                job = Job(
                    external_id=ext_id,
                    company=r["company"],
                    title=r["title"],
                    url=r["url"],
                    source=boards[r["source"]].job_source or r["source"],
                    search_id=search.id,
                    location=r.get("location") or None,
                    description=r.get("description") or None,
                    status="new",
                    seen=False,
                    saved=False,
                )
                mark_ignored(job)
                if _store(db, job, ext_id, existing_ids, r):
                    ignored_jobs += 1
                    outcomes["filtered"].append(ext_id)
                    breakdown[r["source"]]["filtered"] = (
                        breakdown[r["source"]].get("filtered", 0) + 1
                    )

            search_obj = db.query(Search).filter(Search.id == search.id).first()
            if search_obj:
                search_obj.last_run_at = datetime.now(timezone.utc)
            db.commit()
            refs = job_refs(db, outcomes)
        finally:
            db.close()

        duration = time.time() - start
        from backend.activity import log_activity

        log_activity(
            "scrape",
            f"{mode} '{search.name}': {new_jobs} new / {kept} kept in {duration:.1f}s"
            + (
                f" ({ignored_jobs} filtered out after the job page)"
                if ignored_jobs
                else ""
            ),
            details={"jobs": refs} if refs else None,
        )
        return {
            "jobs_found": kept,
            "new_jobs": new_jobs,
            "ignored_jobs": ignored_jobs,
            "error": _all_failed(breakdown, boards),
            "duration": duration,
            "source_breakdown": breakdown,
        }
    except Exception as e:
        duration = time.time() - start
        msg = _error_text(e)
        logger.error(f"{mode} scrape failed for '{search.name}': {msg}")
        from backend.activity import log_activity

        log_activity("scrape", f"{mode} '{search.name}' failed: {msg}")
        return {
            "jobs_found": 0,
            "new_jobs": 0,
            "error": msg,
            "duration": duration,
            "source_breakdown": breakdown,
        }
