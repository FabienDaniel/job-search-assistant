"""A scrape's activity entry lists the jobs it found, and the activity-log API serves them."""

import pytest

from backend.activity import job_refs
from backend.models.db import ActivityLog, Job, Search
from backend.scraper.ingest import pipeline
from backend.scraper.sources import trulyremote
from backend.tests.test_trulyremote_pipeline import _job, _patch_fetch


def _stored(db, ext, title="Role", company="Acme", status="new"):
    job = Job(
        external_id=ext,
        company=company,
        title=title,
        url=f"https://x/{ext}",
        source="test",
        status=status,
    )
    db.add(job)
    db.commit()
    return job


def test_job_refs_resolves_stored_ids_and_drops_the_rest(test_db):
    a = _stored(test_db, "ext-a")
    b = _stored(test_db, "ext-b")

    refs = job_refs(
        test_db,
        {"new": ["ext-a", "ext-missing"], "known": ["ext-b", "ext-a"], "filtered": []},
    )

    assert refs == [
        {"id": str(a.id), "outcome": "new"},
        {"id": str(b.id), "outcome": "known"},
    ]


def test_job_refs_of_nothing_is_empty(test_db):
    assert job_refs(test_db, {"new": [], "known": []}) == []


def test_list_counts_jobs_and_the_entry_serves_them(api_client, test_db):
    new = _stored(test_db, "ext-new", title="Data Scientist", company="Acme")
    known = _stored(test_db, "ext-known", title="ML Engineer", company="Beta")
    gone_id = "00000000-0000-0000-0000-000000000001"
    log = ActivityLog(
        type="scrape",
        message="keyword 'x': 1 new / 2 kept",
        details={
            "jobs": [
                {"id": str(new.id), "outcome": "new"},
                {"id": gone_id, "outcome": "known"},
                {"id": str(known.id), "outcome": "known"},
            ]
        },
    )
    test_db.add(log)
    test_db.commit()

    row = api_client.get("/api/activity-log").json()[0]
    assert row["job_count"] == 3
    assert "jobs" not in (row["details"] or {})

    jobs = api_client.get(f"/api/activity-log/{log.id}/jobs").json()
    assert jobs == [
        {
            "id": str(new.id),
            "title": "Data Scientist",
            "company": "Acme",
            "outcome": "new",
        },
        {
            "id": str(known.id),
            "title": "ML Engineer",
            "company": "Beta",
            "outcome": "known",
        },
    ]


def test_an_entry_without_jobs_counts_zero(api_client, test_db):
    test_db.add(ActivityLog(type="cv_score", message="done"))
    test_db.commit()

    row = api_client.get("/api/activity-log").json()[0]
    assert row["job_count"] == 0
    assert api_client.get(f"/api/activity-log/{row['id']}/jobs").json() == []


def test_unknown_entry_is_404(api_client):
    assert api_client.get("/api/activity-log/not-a-uuid/jobs").status_code == 404


@pytest.mark.asyncio
async def test_pipeline_run_logs_new_then_known_jobs(monkeypatch, test_db):
    search = Search(
        name="t",
        search_mode="trulyremote",
        results_wanted=10,
        title_exclude_keywords=[],
        company_exclude=[],
    )
    test_db.add(search)
    test_db.commit()
    _patch_fetch(monkeypatch, [_job("Backend Engineer", "Acme", "https://trw/1")])

    async def noop(job, db=None, h1b_median=None, arrangement=None):
        pass

    logged = []
    monkeypatch.setattr(pipeline, "analyze_inline", noop)
    monkeypatch.setattr(
        "backend.activity.log_activity",
        lambda *a, **k: logged.append(k.get("details")),
    )

    await trulyremote.run(search)
    await trulyremote.run(search)

    job_id = str(test_db.query(Job.id).scalar())
    assert logged == [
        {"jobs": [{"id": job_id, "outcome": "new"}]},
        {"jobs": [{"id": job_id, "outcome": "known"}]},
    ]
