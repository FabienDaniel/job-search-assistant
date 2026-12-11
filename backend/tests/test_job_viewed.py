"""POST /api/jobs/{id}/viewed: when a job was first opened in the feed's detail pane.

The feed greys out a job once it has been opened, so the first opening is the one kept.
"""

import uuid

import pytest

from backend.models.db import Job


@pytest.fixture(autouse=True)
def _first_run(test_db, api_client):
    """First-run mode lets the requests through the auth middleware. The app has to be up
    first: its lifespan writes the environment key into an empty `dashboard_api_key`."""
    from backend.models.db import Setting

    row = test_db.query(Setting).filter(Setting.key == "dashboard_api_key").first()
    if row is None:
        test_db.add(Setting(key="dashboard_api_key", value=""))
    else:
        row.value = ""
    test_db.commit()


@pytest.fixture
def job(test_db):
    from backend.scraper.ingest.dedup import make_external_id

    url = "https://example.com/job/viewed"
    row = Job(
        external_id=make_external_id("Acme", "Engineer", url),
        company="Acme",
        title="Engineer",
        url=url,
        status="new",
    )
    test_db.add(row)
    test_db.commit()
    return row


def _listed(api_client, job_id):
    jobs = api_client.get("/api/jobs?status=new").json()["jobs"]
    return next(j for j in jobs if j["id"] == str(job_id))


def test_a_new_job_is_not_viewed(api_client, job):
    assert _listed(api_client, job.id)["viewed_at"] is None


def test_viewing_records_the_time(api_client, job):
    resp = api_client.post(f"/api/jobs/{job.id}/viewed")
    assert resp.status_code == 200
    assert resp.json()["viewed_at"]
    assert _listed(api_client, job.id)["viewed_at"] == resp.json()["viewed_at"]


def test_the_first_opening_is_kept(api_client, job):
    first = api_client.post(f"/api/jobs/{job.id}/viewed").json()["viewed_at"]
    again = api_client.post(f"/api/jobs/{job.id}/viewed").json()["viewed_at"]
    assert again == first


@pytest.mark.parametrize("job_id", [str(uuid.uuid4()), "not-a-uuid"])
def test_an_unknown_job_is_404(api_client, job_id):
    assert api_client.post(f"/api/jobs/{job_id}/viewed").status_code == 404
