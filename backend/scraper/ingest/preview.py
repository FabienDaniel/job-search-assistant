"""The Test button: the pipeline without the save."""

import re
import time
from collections import Counter

from backend.analyzer.h1b_checker import load_exclusion_phrases
from backend.models.db import Search, get_global_title_exclude
from backend.scraper.ingest.details import (
    _collect,
    _defer_over_budget,
    _fill_details,
)
from backend.scraper.ingest.filters import (
    build_search_exclude_sets,
    search_title_filters,
)
from backend.scraper.ingest.http import http_client
from backend.scraper.ingest.pipeline import _all_failed
from backend.scraper.ingest.reject import _rejection
from backend.scraper.ingest.source import (
    BoardError,
    _error_text,
    clamp_results,
    pause_text,
)

PREVIEW_LIMIT = 20  # listing rows per board on Test
PREVIEW_DETAIL_LIMIT = 20  # detail queries per Test, all boards together


async def preview(search: Search, db, boards: dict, mounts=None) -> dict:
    """Dry run: PREVIEW_LIMIT listing rows per board, details for the first kept rows, nothing saved."""
    start = time.time()
    config = {
        "mode": search.search_mode,
        "search_term": search.search_term or "",
        "location": search.location or "",
        "direct_url": search.direct_url or "",
        "sources": list(boards),
        # A roster board lists everything: its cap is the search's new jobs per run.
        "results_wanted": (
            clamp_results(search.results_wanted)
            if any(b.cap_new for b in boards.values())
            else PREVIEW_LIMIT
        ),
        "hours_old": search.hours_old,
        "is_remote": search.is_remote,
        "job_type": search.job_type,
    }
    try:
        include_kw, exclude_kw = search_title_filters(search, db)
        global_ex, search_ex = build_search_exclude_sets(db, search)

        def rejected(r):
            return _rejection(
                r, search, boards, include_kw, exclude_kw, global_ex, search_ex
            )

        # The global title-exclude list is its own layer in the report: a row only it drops
        # is not "excluded by this search's filters".
        own_exclude = search.title_exclude_keywords or []
        global_kw = [k for k in get_global_title_exclude(db) or [] if str(k).strip()]

        def search_rejected(r):
            return _rejection(
                r, search, boards, include_kw, own_exclude, global_ex, search_ex
            )

        def global_hits(title):
            return [
                kw
                for kw in global_kw
                if re.search(r"\b" + re.escape(str(kw)) + r"\b", title, re.IGNORECASE)
            ]

        async with http_client(mounts) as client:
            rows, breakdown = await _collect(client, search, boards, PREVIEW_LIMIT)
            # As on a run: when no board answered, that is the Test's error, not an empty list.
            failed = _all_failed(breakdown, boards)
            if failed:
                raise BoardError(failed)
            reasons = [rejected(r) for r in rows]
            survivors = [
                r
                for r, why in zip(rows, reasons)
                if why is None and boards[r["source"]].preview_details
            ]
            sampled = _defer_over_budget(survivors, breakdown, boards)[
                :PREVIEW_DETAIL_LIMIT
            ]
            await _fill_details(client, sampled, boards)
        sampled_ids = {id(r) for r in sampled}
        phrases = load_exclusion_phrases(db)

        from backend.analyzer.h1b_checker import scan_jd_for_h1b_flags

        results = []
        passed_search = 0
        for r, reason in zip(rows, reasons):
            if reason is None and id(r) in sampled_ids:
                reason = rejected(r)
            global_by, body_by = [], None
            if reason is not None and search_rejected(r) is None:
                global_by = global_hits(r["title"])
                if global_by:
                    reason = f"[Global] Excluded by: {', '.join(global_by)}"
            if reason is None or global_by:
                passed_search += 1
            if reason is None and phrases and r.get("description"):
                hit = scan_jd_for_h1b_flags(r["description"], phrases)
                if hit["jd_flag"]:
                    body_by = hit["matched_phrase"] or "matched"
                    reason = f"Body exclusion: {(hit['jd_snippet'] or 'matched')[:80]}"
            # Without USD figures, the salary as the posting wrote it (€65K - €105K).
            salary = r.get("salary_text") or None
            if r.get("salary_min"):
                salary = f"{r['salary_min']:,}"
                if r.get("salary_max") and r["salary_max"] != r["salary_min"]:
                    salary += f" – {r['salary_max']:,}"
            desc = r.get("description") or ""
            board = boards.get(r["source"])
            # Kept on the listing's text alone: its job page, where a phrase may sit, was not read.
            unread = (
                board is not None
                and board.detail is not None
                and (id(r) not in sampled_ids or r.get("detail_error"))
            )
            results.append(
                {
                    **(
                        {"body_checked": False}
                        if (unread or not desc) and reason is None and phrases
                        else {}
                    ),
                    "title": r["title"],
                    "company": r.get("company", ""),
                    "url": r["url"],
                    "source": r["source"],
                    "location": r.get("location", ""),
                    "salary": salary,
                    "has_description": len(desc) > 50,
                    "desc_length": len(desc),
                    "kept": reason is None,
                    "reason": reason,
                    "posted": r.get("posted"),
                    "global_excluded_by": global_by,
                    "body_excluded_by": body_by,
                }
            )
        preview_note = None
        if len(survivors) > len(sampled):
            caps = "".join(
                f", and {b.label} {b.max_details} per run"
                for b in boards.values()
                if b.max_details
            )
            preview_note = (
                f"Details sampled: the job pages of {len(sampled)} of {len(survivors)} jobs "
                f"that passed the filters were read (at most {PREVIEW_DETAIL_LIMIT}{caps}). "
                f"The rest show the listing's text; a run reads each new job's page."
            )
        return {
            "search_name": search.name,
            "duration": round(time.time() - start, 1),
            "details_sampled": len(sampled),
            "detail_limit": PREVIEW_DETAIL_LIMIT,
            "preview_note": preview_note,
            "body_phrase_count": len(phrases),
            # Footer arithmetic: the rows that passed this search's own filters, then how many
            # of those the global title list and the body phrases dropped.
            "after_search_filter": passed_search,
            "global_excluded_count": sum(1 for x in results if x["global_excluded_by"]),
            "global_exclude_keyword_count": len(global_kw),
            "body_excluded_count": sum(1 for x in results if x["body_excluded_by"]),
            "body_unchecked_count": sum(
                1 for x in results if x.get("body_checked") is False
            ),
            "raw_count": len(rows),
            "after_filter": sum(1 for x in results if x["kept"]),
            "source_breakdown": {
                k: v.get("returned", 0)
                for k, v in breakdown.items()
                if not (v.get("error") or v.get("paused"))
            },
            "source_errors": {
                **{k: v["error"] for k, v in breakdown.items() if v.get("error")},
                **{
                    k: pause_text(v["paused"])
                    for k, v in breakdown.items()
                    if v.get("paused")
                },
            },
            "company_breakdown": dict(
                Counter(r["company"] for r in rows if r.get("company")).most_common(20)
            ),
            "include_keywords": include_kw,
            "exclude_keywords": exclude_kw,
            "company_filter": search.company_filter or [],
            "company_exclude": list(global_ex | search_ex),
            "jobs": results,
            "config": config,
        }
    except Exception as e:
        return {
            "search_name": search.name,
            "error": _error_text(e),
            "duration": round(time.time() - start, 1),
            "config": config,
        }
