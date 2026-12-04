"""The scheduled pass over every due company, one shared fetch per target and one ingest per
subscribing company under its own account."""

import asyncio
import logging
from datetime import datetime, timezone

from backend.models.db import (
    Company,
    SessionLocal,
    get_existing_external_ids,
)
from backend.scraper._shared.browser import _get_browser
from backend.scraper.ats import registry
from backend.scraper.sources.company_pages.company import (
    record_company_scrape_log,
    scrape_single_career_page,
)

logger = logging.getLogger("jobnavigator.scraper.sources.company_pages")


def _row_still_there(db, row) -> bool:
    """False when `row` was deleted since it was loaded (refreshing an expired row then
    raises ObjectDeletedError). Rolls back a session left in a failed state first."""
    from sqlalchemy.exc import PendingRollbackError
    from sqlalchemy.orm.exc import ObjectDeletedError

    try:
        row.id  # an expired row reloads here (a column load, not account-filtered)
        return True
    except ObjectDeletedError:
        return False
    except PendingRollbackError:
        db.rollback()
        try:
            row.id
            return True
        except ObjectDeletedError:
            return False


async def scrape_career_pages(
    force: bool = False, account_ids=None, skip_company_ids=None
) -> dict:
    """Scrape career pages for every active company with a scrape URL (gated only on `active` and having a URL, deliberately not `playwright_enabled`), honoring per-company or global scrape_interval_minutes unless force=True skips interval checks; one company's failure is logged to its own ScrapeLog row without ending the batch, and one shared Playwright browser serves all companies that need it.

    MT-8: the companies of every account (`account_ids=None`) or of the listed accounts are
    grouped into targets (`backend.scraper.targets.company_key`). A due target is fetched
    once and ingested per subscribing company under its own account (`acting_as`), with
    that account's dedup set; each ingest writes its own ScrapeLog row, and the rows of one
    fetch share a `run_id`. One subscriber failing does not stop the others.

    QA F6: `skip_company_ids` are left out (a manual scrape of that company is in flight);
    a company deleted mid-run is skipped (T5-01/T5-04); errors that are not the company's
    own scrape result (an ingest crash, a scoring sweep) are returned in `errors` as
    {"account", "where", "error"} for the run summary."""
    import uuid

    from backend.accounts.background import account_session, acting_as
    from backend.accounts.settings import get_setting
    from backend.scraper.targets import (
        company_due,
        company_key,
        company_target_due,
        group_targets,
        load_active,
        reusable_key,
        shared_fetch_for,
    )

    db = SessionLocal()
    shared_pw = None
    shared_browser = None
    skipped: list[dict] = []
    errors: list[dict] = []
    scraped = 0
    failed = 0
    skip_ids = {str(i) for i in (skip_company_ids or ())}
    try:
        global_interval = int(get_setting(db, "scrape_interval_minutes", "60"))

        active = load_active(db, Company, account_ids)
        # Plain (id, name, account) per row, taken now: later commits expire the rows, and
        # a row deleted meanwhile raises on any attribute access (T5-01).
        ident = {id(c): (c.id, c.name, c.account_id) for c in active}

        companies = []
        for c in active:
            if str(c.id) in skip_ids:
                skipped.append({"name": c.name, "reason": "manual scrape in progress"})
                continue
            if c.scrape_urls and any((u or "").strip() for u in c.scrape_urls):
                companies.append(c)
            else:
                skipped.append({"name": c.name, "reason": "no scrape URLs"})

        logger.info(
            f"Playwright: {len(companies)} companies with scrape URLs"
            + (f", {len(skipped)} active without URLs" if skipped else "")
        )

        any_needs_browser = any(
            registry.needs_browser(c.scrape_urls or []) for c in companies
        )
        if any_needs_browser:
            shared_pw, shared_browser = await _get_browser()
            logger.info("Playwright: launched shared browser for batch scrape")

        # Dedup set per account, loaded once for the whole batch (avoids re-materializing ~14k
        # external_ids per company); mutated in place so later companies of the same account
        # dedup against earlier inserts. Loaded lazily under that account's context.
        external_ids_by_account: dict = {}

        now = datetime.now(timezone.utc)
        sweep_accounts: list = []  # accounts that need the post-batch scoring sweep
        for target in group_targets(companies, company_key):
            # T5-01: the rows were loaded before earlier targets committed; drop subscribers
            # deleted since then before anything reads their attributes.
            alive = []
            for company in target.subscribers:
                if _row_still_there(db, company):
                    alive.append(company)
                else:
                    skipped.append(
                        {
                            "name": ident[id(company)][1],
                            "reason": "deleted during the run",
                        }
                    )
            if not alive:
                continue
            target.subscribers = alive
            # Interval check; a manual run (force=True) runs every active company with URLs —
            # the interval only paces the scheduler. A shared target is due when any
            # subscriber is (effective interval = the shortest), and then feeds them all.
            if not force:
                due, _effective = company_target_due(target, now, global_interval)
                if not due:
                    for company in target.subscribers:
                        _, elapsed, interval = company_due(
                            company, now, global_interval
                        )
                        logger.debug(
                            f"Skipping {company.name}: scraped {elapsed:.0f}m ago (interval={interval}m)"
                        )
                        skipped.append(
                            {
                                "name": company.name,
                                "reason": f"not due ({elapsed:.1f}m of {interval}m)",
                            }
                        )
                    continue

            run_id = uuid.uuid4()
            # Every target gets one (cross-run reuse, `shared_fetch_for`), not only shared ones.
            shared = shared_fetch_for(target.key) if reusable_key(target.key) else None
            for company in target.subscribers:
                cid, cname, account = ident[id(company)]
                # One company's failure must never take the batch down: the scraper's own errors come
                # back as a result dict, and anything else (browser death, a DB error while logging,
                # the company deleted mid-run) is handled here so the loop carries on.
                # QA F10 / R1-05: each subscriber works in a fresh session of its own
                # account, never in the batch session that loaded every account's rows
                # (its identity map and lazy loads would ignore the context switch).
                with account_session(account, SessionLocal) as sdb:
                    try:
                        # QA F6 / T5-01: re-read the row (fresh, under its account). A company
                        # or account deleted since the batch loaded is skipped, never touched.
                        fresh = sdb.query(Company).filter(Company.id == cid).first()
                        if fresh is None:
                            skipped.append(
                                {"name": cname, "reason": "deleted during the run"}
                            )
                            continue
                        company = fresh
                        if account not in external_ids_by_account:
                            external_ids_by_account[account] = (
                                get_existing_external_ids(sdb)
                            )
                        kwargs = {"shared_fetch": shared} if shared is not None else {}
                        result = await scrape_single_career_page(
                            company,
                            shared_browser=shared_browser,
                            known_external_ids=external_ids_by_account[account],
                            **kwargs,
                        )
                        if result.get("deleted"):
                            skipped.append(
                                {"name": cname, "reason": "deleted during the run"}
                            )
                            continue
                        auto_depth = company.auto_scoring_depth
                        record_company_scrape_log(
                            cid, cname, result, db=sdb, run_id=run_id, scraped_at=now
                        )
                        scraped += 1
                        if result.get("error"):
                            failed += 1

                        logger.info(
                            f"Playwright {cname}: found={result['jobs_found']}, new={result['new_jobs']}"
                            + (
                                f" (shared fetch, {len(target.subscribers)} subscribers)"
                                if target.shared
                                else ""
                            )
                        )

                        # Mark for one pool sweep per account at batch end rather than per company — the
                        # sweep picks up all unscored auto-score jobs (including retries), so per-company
                        # would re-walk it N times.
                        if (
                            auto_depth in ("light", "full")
                            and result.get("new_jobs", 0) > 0
                            and account not in sweep_accounts
                        ):
                            sweep_accounts.append(account)
                    except Exception as e:
                        # Roll back first: after a failed flush every ORM attribute access
                        # raises PendingRollbackError (T5-01), so nothing below reads `company`.
                        try:
                            sdb.rollback()
                        except Exception:
                            logger.exception("Rollback failed")
                        try:
                            gone = (
                                sdb.query(Company.id).filter(Company.id == cid).first()
                                is None
                            )
                        except Exception:
                            gone = False
                        if gone:
                            logger.info(
                                f"Company '{cname}' was deleted during the run, skipped: {e}"
                            )
                            skipped.append(
                                {"name": cname, "reason": "deleted during the run"}
                            )
                            continue
                        failed += 1
                        logger.exception(
                            f"Company '{cname}' failed, batch continues: {e}"
                        )
                        errors.append(
                            {
                                "account": account,
                                "where": f"company {cname}",
                                "error": f"{type(e).__name__}: {e}",
                            }
                        )
                        try:
                            record_company_scrape_log(
                                cid,
                                cname,
                                {
                                    "jobs_found": 0,
                                    "new_jobs": 0,
                                    "error": f"{type(e).__name__}: {e}",
                                    "duration": 0,
                                },
                                run_id=run_id,
                                scraped_at=now,
                            )
                        except Exception:
                            logger.exception(
                                f"Could not record the failure of '{cname}'"
                            )

            # End the batch session's read transaction and expire its rows, so the next
            # target's due/deleted checks read fresh values.
            db.commit()
            await asyncio.sleep(2)

        for account in sweep_accounts:
            with acting_as(account):
                try:
                    from backend.analyzer.cv_scorer import analyze_unscored_jobs

                    await analyze_unscored_jobs(status="new")
                except Exception as e:
                    logger.exception(
                        f"Post-batch scoring sweep failed (scrape results are saved): {e}"
                    )
                    errors.append(
                        {
                            "account": account,
                            "where": "company scoring sweep",
                            "error": f"{type(e).__name__}: {e}",
                        }
                    )

        if skipped:
            logger.info(
                "Company scrapes skipped: "
                + ", ".join(f"{s['name']} ({s['reason']})" for s in skipped)
            )
        return {
            "scraped": scraped,
            "failed": failed,
            "skipped": skipped,
            "errors": errors,
        }
    finally:
        if shared_browser:
            await shared_browser.close()
        if shared_pw:
            await shared_pw.stop()
        db.close()
