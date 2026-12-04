"""JobSpy keyword searches through the ingest pipeline: the filters and the body exclusion
the other boards already had."""

import json
import sys
import types

import pytest

from backend.models.db import Job, Search, Setting
from backend.tests.jobspy_support import run_jobspy

PHRASE = "sponsorship is not available"


@pytest.fixture
def frame(monkeypatch):
    """`frame.rows` is what every scrape_jobs() call returns."""
    import jobspy.model  # noqa: F401  keep the real Country enum importable (backend.countries)
    import pandas as pd

    class Frame:
        rows: list = []

    mod = types.ModuleType("jobspy")
    mod.scrape_jobs = lambda **kw: pd.DataFrame(Frame.rows)
    mod.model = sys.modules["jobspy.model"]
    monkeypatch.setitem(sys.modules, "jobspy", mod)
    return Frame


def _row(title, url, description="An ordinary job description. " * 5):
    return {
        "site": "indeed",
        "title": title,
        "company": "Acme",
        "job_url": url,
        "description": description,
        "location": "Remote",
    }


def _search(db, **kw):
    base = dict(
        name="kw",
        search_mode="keyword",
        sources=["indeed"],
        search_term="developer",
        title_include_keywords=[],
        title_exclude_keywords=[],
        company_filter=[],
        company_exclude=[],
    )
    search = Search(**{**base, **kw})
    db.add(search)
    db.commit()
    return search


def test_an_include_keyword_is_plain_text(frame, test_db):
    frame.rows = [
        _row("C++ Developer", "https://indeed.test/1"),
        _row("Accounts Developer", "https://indeed.test/2"),
    ]

    res = run_jobspy(_search(test_db, title_include_keywords=["C++"]))
    assert (res["error"], res["new_jobs"]) == (None, 1)
    kept = test_db.query(Job).filter(Job.status == "new").one()
    assert kept.title == "C++ Developer"


def test_an_unclosed_parenthesis_does_not_fail_the_run(frame, test_db):
    frame.rows = [_row("Developer (Senior", "https://indeed.test/1")]

    res = run_jobspy(_search(test_db, title_include_keywords=["(senior"]))
    assert (res["error"], res["new_jobs"]) == (None, 1)


def test_a_body_excluded_job_is_kept_as_ignored(frame, test_db):
    test_db.add(Setting(key="body_exclusion_phrases", value=json.dumps([PHRASE])))
    test_db.commit()
    frame.rows = [
        _row("Developer", "https://indeed.test/1"),
        _row(
            "Cleared Developer",
            "https://indeed.test/2",
            f"A great team. {PHRASE.capitalize()} for this role. " * 3,
        ),
    ]
    search = _search(test_db)

    res = run_jobspy(search)
    assert (res["new_jobs"], res["ignored_jobs"]) == (1, 1)
    assert {(j.title, j.status, j.source) for j in test_db.query(Job).all()} == {
        ("Developer", "new", "jobspy_indeed"),
        ("Cleared Developer", "ignored", "jobspy_indeed"),
    }
    res = run_jobspy(search)
    assert (res["new_jobs"], res["ignored_jobs"]) == (0, 0)
