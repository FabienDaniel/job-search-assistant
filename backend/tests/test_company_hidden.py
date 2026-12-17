"""Hidden companies: hiding pauses the scrape, and a hidden company is never active."""

import pytest

from backend.models.db import Company
from backend.tests.r4_support import (  # noqa: F401
    _no_outbound,
    assert_clean,
    client,
    make_company,
)


def _patch(client, company, body, status=200):
    r = client.patch(f"/api/companies/{company.id}", json=body)
    return assert_clean(r, status).json()


def test_a_new_company_is_shown(client):
    r = assert_clean(client.post("/api/companies", json={"name": "Acme"}), 200)
    assert r.json()["hidden"] is False
    assert client.get("/api/companies").json()[0]["hidden"] is False


@pytest.mark.parametrize(
    "start, body, hidden, active",
    [
        ((False, True), {"hidden": True}, True, False),
        ((False, True), {"hidden": True, "active": True}, True, False),
        ((True, False), {"hidden": False}, False, False),
        ((True, False), {"active": True}, False, True),
        ((True, False), {"hidden": False, "active": True}, False, True),
        ((True, False), {"active": False}, True, False),
        ((False, True), {"active": False}, False, False),
        ((True, False), {"notes": "x"}, True, False),
    ],
)
def test_hidden_and_active_stay_consistent(
    client, test_db, start, body, hidden, active
):
    co = make_company(test_db, name="Acme", hidden=start[0], active=start[1])
    got = _patch(client, co, body)
    assert (got["hidden"], got["active"]) == (hidden, active)


@pytest.mark.parametrize("bad", [None, "yes", 1, []])
def test_hidden_must_be_a_boolean(client, test_db, bad):
    co = make_company(test_db, name="Acme", active=True)
    _patch(client, co, {"hidden": bad, "notes": "x"}, 422)
    test_db.expire_all()
    assert (co.hidden, co.active, co.notes) == (False, True, None)


def test_bulk_activate_leaves_hidden_companies_alone(client, test_db):
    make_company(test_db, name="Shown", hidden=False, active=False)
    make_company(test_db, name="Hidden", hidden=True, active=False)
    r = assert_clean(
        client.post("/api/companies/bulk-activate", json={"active": True}), 200
    )
    assert r.json()["updated"] == 1
    test_db.expire_all()
    assert {c.name: c.active for c in test_db.query(Company).all()} == {
        "Shown": True,
        "Hidden": False,
    }
