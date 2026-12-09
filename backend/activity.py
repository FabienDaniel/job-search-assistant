"""Activity log helper — logs system events to the activity_log_v2 table."""

import logging

from backend.models.db import ActivityLog, SessionLocal

logger = logging.getLogger("jobnavigator.activity")


def log_activity(
    type: str, message: str, company: str = None, details: dict = None, db=None
):
    """Log an activity event. Creates own session if db not provided."""
    own_session = db is None
    if own_session:
        db = SessionLocal()
    try:
        entry = ActivityLog(
            type=type,
            message=message,
            company=company,
            details=details,
        )
        db.add(entry)
        if own_session:
            db.commit()
        else:
            db.flush()
    except Exception as e:
        logger.warning(f"Failed to log activity: {e}")
        if own_session:
            db.rollback()
    finally:
        if own_session:
            db.close()


def job_refs(db, by_outcome: dict) -> list:
    """Job ids for a scrape's activity entry, from external_ids grouped by outcome
    ("new", "known", "filtered"). Ids that match no stored job are dropped. A job listed
    under two outcomes keeps the first one."""
    from backend.models.db import Job

    wanted = {e for ids in by_outcome.values() for e in ids if e}
    if not wanted:
        return []
    found = {
        ext: str(jid)
        for jid, ext in db.query(Job.id, Job.external_id).filter(
            Job.external_id.in_(wanted)
        )
    }
    refs, seen = [], set()
    for outcome, ids in by_outcome.items():
        for e in ids:
            jid = found.get(e)
            if jid and jid not in seen:
                seen.add(jid)
                refs.append({"id": jid, "outcome": outcome})
    return refs
