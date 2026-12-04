"""Run a JobSpy search from a sync test."""

import asyncio


def run_jobspy(search, proxy_url=None, shared=None) -> dict:
    from backend.scraper.sources import jobspy

    return asyncio.run(jobspy.run(search, proxy_url, shared))
