"""Inserting one job."""

import logging

from sqlalchemy.exc import IntegrityError

from backend.models.db import Job

logger = logging.getLogger("jobnavigator.ingest")


def _store(db, job: Job, ext_id: str, existing_ids: set, r: dict) -> bool:
    """Insert one job; True when it was written."""
    try:
        with db.begin_nested():
            db.add(job)
            db.flush()
    except IntegrityError:
        logger.debug(
            f"Duplicate external_id for '{r['title']}' @ {r.get('company')}, skipping"
        )
        return False
    except Exception as e:
        logger.warning(
            f"Insert failed for '{r['title']}' @ {r.get('company')} ({r['url']}): {e}"
        )
        return False
    existing_ids.add(ext_id)
    return True
