"""Behance: the GraphQL job list behind its cookie challenge, one query per new job, and the
country check of remote jobs."""

import re
import uuid
from typing import Optional

import httpx

from backend.models.db import Search
from backend.scraper._shared.html_text import html_to_text
from backend.scraper._shared.urls import host_matches
from backend.scraper.ingest.source import (
    BoardError,
    annual_usd,
    country_name,
    employer_apply,
    iso_from_ts,
    make_row,
    term_of,
)
from backend.scraper.sources.creative.common import _ARRANGEMENT, _gql

_BEHANCE = "https://www.behance.net"
_BEHANCE_PAGE = 50  # the API returns at most 50 nodes per page
_BEHANCE_LIST = """query L($query: query, $first: Int, $page: Int, $filter: CombinedJobListingFilter) {
  combinedJobListings(query: $query, first: $first, page: $page, filter: $filter) {
    nodes { id oid jobType title companyName url remoteStatus isRemote location locations { displayName } }
    pageInfo { hasNextPage }
  }
}"""
_BEHANCE_DETAIL = """query D($oid: JobOID, $briefId: Int!, $isBrief: Boolean!) {
  job(oid: $oid) @skip(if: $isBrief) {
    description postedOn applicationUrl company { name } salaryMin salaryMax salaryTimeframe salaryCurrency
  }
  freelanceBriefPublicInfo(id: $briefId) @include(if: $isBrief) {
    description deliverables candidateInfo additionalDetails company isClosed
  }
}"""


async def _behance_headers(client: httpx.AsyncClient) -> dict:
    """Pass the cookie challenge once per client and return the GraphQL headers."""
    resp = await client.get(f"{_BEHANCE}/joblist")
    m = re.search(r"js_challenge_value=([0-9a-f]+)", resp.text)
    if m:
        client.cookies.set("js_challenge_value", m.group(1), domain="www.behance.net")
        resp = await client.get(f"{_BEHANCE}/joblist")
    if resp.status_code >= 400:
        raise BoardError(f"HTTP {resp.status_code}: Behance refused the job list page")
    token = str(uuid.uuid4())
    client.cookies.set("bcp", token, domain=".behance.net")
    return {
        "X-BCP": token,
        "X-Requested-With": "XMLHttpRequest",
        "Origin": _BEHANCE,
        "Referer": f"{_BEHANCE}/joblist",
    }


async def _behance_list(client: httpx.AsyncClient, search: Search, limit: int) -> list:
    headers = await _behance_headers(client)
    variables = {"query": term_of(search), "first": _BEHANCE_PAGE}
    if search.is_remote:
        variables["filter"] = {"remoteStatus": "REMOTE"}
    rows, page = [], 1
    while len(rows) < limit:
        data = await _gql(
            client,
            f"{_BEHANCE}/v3/graphql",
            _BEHANCE_LIST,
            dict(variables, page=page),
            headers,
        )
        conn = data.get("combinedJobListings") or {}
        for n in conn.get("nodes") or []:
            places = [
                l.get("displayName")
                for l in n.get("locations") or []
                if l.get("displayName")
            ]
            status = str(
                n.get("remoteStatus") or ("REMOTE" if n.get("isRemote") else "")
            ).upper()
            rows.append(
                make_row(
                    title=n.get("title"),
                    company=n.get("companyName") or "",
                    url=n.get("url") or "",
                    location="; ".join(places)
                    or n.get("location")
                    or ("Remote" if status == "REMOTE" else ""),
                    arrangement=_ARRANGEMENT.get(status),
                    ref={
                        "headers": headers,
                        "oid": n.get("oid"),
                        "id": n.get("id"),
                        "brief": n.get("jobType") == "FREELANCE",
                    },
                )
            )
        if not (conn.get("pageInfo") or {}).get("hasNextPage"):
            break
        page += 1
    return rows[:limit]


def _behance_text(*parts) -> str:
    """Brief fields that the API masks for visitors come back as "####"."""
    return "\n\n".join(html_to_text(p) for p in parts if p and p.strip("# \n"))


async def _behance_detail(client: httpx.AsyncClient, row: dict) -> None:
    ref = row["ref"]
    data = await _gql(
        client,
        f"{_BEHANCE}/v3/graphql",
        _BEHANCE_DETAIL,
        {
            "oid": None if ref["brief"] else ref["oid"],
            "briefId": ref["id"] if ref["brief"] else 0,
            "isBrief": ref["brief"],
        },
        ref["headers"],
    )
    if ref["brief"]:
        b = data.get("freelanceBriefPublicInfo") or {}
        row["description"] = _behance_text(
            b.get("description"),
            b.get("deliverables"),
            b.get("candidateInfo"),
            b.get("additionalDetails"),
        )
        row["company"] = row["company"] or (b.get("company") or "")
        row["easy_apply"] = True  # a brief is answered on Behance
        return
    j = data.get("job") or {}
    row["description"] = html_to_text(j.get("description") or "")
    row["company"] = row["company"] or ((j.get("company") or {}).get("name") or "")
    row["posted"] = iso_from_ts(j.get("postedOn"))
    link = j.get("applicationUrl")
    row["apply_url"] = employer_apply(link)
    row["easy_apply"] = bool(link) and host_matches(link, "behance.net")
    row["salary_min"], row["salary_max"] = annual_usd(
        j.get("salaryMin"),
        j.get("salaryMax"),
        j.get("salaryTimeframe"),
        j.get("salaryCurrency"),
    )


_OPEN_EVERYWHERE = re.compile(r"\b(anywhere|worldwide)\b", re.I)
_BEHANCE_COUNTRY_NAMES = {
    "United States": ("united states", "usa")
}  # Behance writes "CA, USA"


def _behance_not_open_to(r: dict, country: str) -> Optional[str]:
    """A remote Behance job lists the countries it hires from ("Spain; Portugal; Italy").
    It is open to `country` when the list is empty or says Anywhere / Worldwide, or names
    the country in full: "CA" alone is California in "CA, USA"."""
    loc = (r.get("location") or "").lower()
    names = _BEHANCE_COUNTRY_NAMES.get(country, (country.lower(),))
    if (
        not country
        or loc in ("", "remote")
        or _OPEN_EVERYWHERE.search(loc)
        or any(n in loc for n in names)
    ):
        return None
    return f"Not open to {country}"


def _behance_check(r: dict, search: Search) -> Optional[str]:
    return _behance_not_open_to(r, country_name(search)) if search.is_remote else None
