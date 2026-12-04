"""Reading caribbeanjobs.com pages into rows: the search page's cards, the job page's
schema.org JobPosting, and the salary rules. No I/O."""

import json
import re
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urljoin, urlparse

from backend.analyzer import salary_extractor
from backend.models.db import Search
from backend.scraper.ingest.source import make_row

BASE = "https://www.caribbeanjobs.com"

_DROP_PARAMS = {"page"}


def _strip_html(html_str: str) -> str:
    """The board's descriptions are HTML; flatten to plaintext, inserting newlines only at block
    boundaries (</p>, </li>, <br>, …) so inline markup (<b>, <a>) doesn't split words."""
    if not html_str:
        return ""
    try:
        from bs4 import BeautifulSoup

        s = re.sub(r"(?i)<br\s*/?>", "\n", html_str)
        s = re.sub(r"(?i)</(p|div|li|h[1-6]|tr|ul|ol)>", "\n", s)
        text = BeautifulSoup(
            s, "html.parser"
        ).get_text()  # no separator → inline words stay joined
        return re.sub(r"\n{3,}", "\n\n", text).strip()
    except Exception:
        import html as _html

        return _html.unescape(re.sub(r"<[^>]+>", " ", html_str)).strip()


def _text(node) -> str:
    return node.get_text(" ", strip=True) if node else ""


def query_plan(search: Search) -> tuple[dict, list[str]]:
    """(base filters, keyword queries) for a search. The URL's own filters are forwarded; its
    Keywords is the fallback query. A non-empty `search_term` overrides it and is split on commas
    — one board query per alternative, merged by the caller, because the board ANDs bare words
    and has no reliable OR of its own. An empty keyword list means the URL's filters alone."""
    base: dict = {}
    url_keywords = ""
    du = (getattr(search, "direct_url", None) or "").strip()
    if du and "caribbeanjobs" in du:
        for k, v in parse_qsl(urlparse(du).query, keep_blank_values=False):
            key = k.lower()
            if key in _DROP_PARAMS:
                continue
            if key == "keywords":
                url_keywords = v.strip()
            else:
                base[k] = v
    term = (getattr(search, "search_term", None) or "").strip()
    if term:
        keywords = [t.strip() for t in term.split(",") if t.strip()]
    else:
        # The URL's own Keywords is a fallback query; split it on commas too, so the same
        # OR-alternatives rule applies whether the phrases came from the term or the URL.
        keywords = [t.strip() for t in url_keywords.split(",") if t.strip()]
    return base, keywords


def _clean_url(href: str) -> str:
    """The listing's job href carries a `?p=…` tracking query; keep only scheme/host/path."""
    if not href:
        return ""
    parsed = urlparse(urljoin(BASE + "/", href))
    if not parsed.path:
        return ""
    return f"{BASE}{parsed.path}"


def _parse_salary(text: str) -> tuple[int | None, int | None]:
    """Pull the first one or two integers out of a salary string like `85000 - 95000`."""
    if not text:
        return None, None
    nums = [int(n.replace(",", "")) for n in re.findall(r"\d[\d,]*", text)]
    nums = [n for n in nums if n >= 1000]  # ignore stray small numbers in prose
    if not nums:
        return None, None
    if len(nums) == 1:
        return nums[0], None
    return min(nums[0], nums[1]), max(nums[0], nums[1])


# The board's salaries are in the local currency of each island (TTD, JMD, BBD, KYD, …) or
# in USD, and a bare "$" is usually local dollars. `Job` has no currency column, so only a
# salary that is explicitly USD and annual becomes salary_min/max; any other is kept as text.
# Currency and period are read by the shared helpers in analyzer/salary_extractor.


def _currency_of(text: str) -> str:
    """The ISO code a salary string names (`TT$ 8,000` → TTD), or "" when it names none."""
    return salary_extractor.currency_code(text or "")


def _unit_of(text: str) -> str:
    """The period a salary string names (`8,000 a month` → MONTH), or "" when it names none."""
    return salary_extractor.salary_period(text or "")


def _usd_annual(j: dict) -> tuple[int | None, int | None]:
    """(min, max) to store as a structured salary: only an explicit-USD, annual amount (or one
    with no period from salary_extractor.UNSTATED_PERIOD_FLOOR up: an unlabelled USD 4,000 on
    this board is monthly pay). Anything else is not comparable with the US salaries the app shows."""
    return salary_extractor.yearly_usd(
        j.get("salary_min"),
        j.get("salary_max"),
        j.get("salary_currency") or "",
        j.get("salary_unit") or "",
    )


def _salary_display(j: dict) -> str | None:
    """A readable salary as posted (`TTD 8,000 – 10,000 / month`), or None without one."""
    lo, hi = j.get("salary_min"), j.get("salary_max")
    if not lo:
        return None
    out = f"{j['salary_currency']} " if j.get("salary_currency") else ""
    out += f"{lo:,}"
    if hi and hi != lo:
        out += f" – {hi:,}"
    unit = (j.get("salary_unit") or "").lower()
    if unit:
        out += f" / {unit}"
    return out


def _parse_listing_date(text: str) -> str | None:
    """`Updated 18/09/2026` → `2026-09-18`."""
    m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})", text or "")
    if not m:
        return None
    day, month, year = m.groups()
    return f"{year}-{int(month):02d}-{int(day):02d}"


def _parse_card(card) -> dict:
    """One `div.job-result` from the search page."""
    title_a = card.select_one("div.job-result-title h2 a")
    company_a = card.select_one("div.job-result-title h3 a")
    loc = card.select_one("ul.job-overview li.location")
    sal = card.select_one("ul.job-overview li.salary")
    upd = card.select_one("ul.job-overview li.updated-time")
    desc = card.select_one('p[itemprop="description"]')
    sal_text = _text(sal)
    sal_min, sal_max = _parse_salary(sal_text)
    return {
        "title": _text(title_a),
        "company": _text(company_a),
        "url": _clean_url(title_a.get("href") if title_a else ""),
        "location": _text(loc),
        "description": _strip_html(str(desc)) if desc else "",
        "salary_min": sal_min,
        "salary_max": sal_max,
        "salary_currency": _currency_of(sal_text),
        "salary_unit": _unit_of(sal_text),
        "posted": _parse_listing_date(_text(upd)),
        "employment_type": "",
        "expired": False,
    }


def _job_posting_ld(soup) -> dict:
    """The schema.org JobPosting the detail page embeds, keyed by `#jobPostingSchema` (with a
    fallback to any ld+json JobPosting block)."""
    tag = soup.find("script", id="jobPostingSchema")
    blocks = [tag] if tag else soup.find_all("script", type="application/ld+json")
    for block in blocks:
        try:
            data = json.loads(block.string or "")
        except (ValueError, TypeError):
            continue
        if isinstance(data, dict) and data.get("@type") == "JobPosting":
            return data
    return {}


def _ld_location(ld: dict) -> str:
    addr = ((ld.get("jobLocation") or {}).get("address")) or {}
    parts = [
        addr.get("addressLocality"),
        addr.get("addressRegion"),
        addr.get("addressCountry"),
    ]
    return ", ".join(p.strip() for p in parts if isinstance(p, str) and p.strip())


def _parse_detail(html: str, fallback: dict) -> dict:
    """Enrich a listing row with the detail page: full description, posting date, salary and
    employment type. JSON-LD first, HTML selectors as the fallback."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    ld = _job_posting_ld(soup)
    out = dict(fallback)
    # NB: the board renders the "This job is expired" banner in the DOM on every page (CSS hides
    # it until it applies), so its presence says nothing; only validThrough below marks expiry.
    out["expired"] = False

    if ld:
        if ld.get("title"):
            out["title"] = str(ld["title"]).strip()
        org = (ld.get("hiringOrganization") or {}).get("name")
        if org:
            out["company"] = str(org).strip()
        desc = _strip_html(ld.get("description") or "")
        if desc:
            out["description"] = desc
        if ld.get("datePosted"):
            out["posted"] = str(ld["datePosted"])[:10]
        loc = _ld_location(ld)
        if loc:
            out["location"] = loc
        et = ld.get("employmentType")
        if et and str(et).lower() != "default":
            out["employment_type"] = str(et)
        base_salary = ld.get("baseSalary") or {}
        value = (
            base_salary.get("value") if isinstance(base_salary, dict) else None
        ) or {}
        if not isinstance(value, dict):
            value = {"minValue": value}
        sal_min, sal_max = _parse_salary(str(value.get("minValue") or ""))
        if sal_min is None:
            sal_min, sal_max = _parse_salary(str(value.get("maxValue") or ""))
        elif sal_max is None:
            # schema.org proper: minValue and maxValue as two separate amounts
            top, _ = _parse_salary(str(value.get("maxValue") or ""))
            if top and top > sal_min:
                sal_max = top
        if sal_min:
            out["salary_min"], out["salary_max"] = sal_min, sal_max
            raw = f"{value.get('minValue') or ''} {value.get('maxValue') or ''}"
            currency = (
                str(base_salary.get("currency") or value.get("currency") or "")
                .strip()
                .upper()
            )
            out["salary_currency"] = (
                currency or _currency_of(raw) or fallback.get("salary_currency") or ""
            )
            unit_text = str(
                value.get("unitText") or base_salary.get("unitText") or ""
            ).strip()
            out["salary_unit"] = (
                (_unit_of(unit_text) or unit_text.upper())
                or _unit_of(raw)
                or fallback.get("salary_unit")
                or ""
            )
        valid = ld.get("validThrough")
        if valid:
            try:
                if datetime.fromisoformat(
                    str(valid).replace("Z", "+00:00")
                ) < datetime.now(timezone.utc):
                    out["expired"] = True
            except ValueError:
                pass

    if not out.get("description"):
        jd = soup.select_one(".job-details")
        if jd:
            out["description"] = _strip_html(str(jd))
    if not out.get("employment_type"):
        et_node = soup.select_one("ul.job-overview li.employment-type")
        if et_node:
            out["employment_type"] = _text(et_node)
    if not out.get("location"):
        loc_node = soup.select_one("ul.job-overview li.location")
        if loc_node:
            out["location"] = _text(loc_node)
    if out.get("salary_min") is None:
        sal_node = soup.select_one("ul.job-overview li.salary")
        if sal_node:
            sal_text = _text(sal_node)
            out["salary_min"], out["salary_max"] = _parse_salary(sal_text)
            out["salary_currency"] = _currency_of(sal_text)
            out["salary_unit"] = _unit_of(sal_text)
    return out


def _salary_fields(j: dict) -> dict:
    """The pipeline's salary fields: figures only for USD per year, else the salary as posted."""
    lo, hi = _usd_annual(j)
    return {
        "salary_min": lo,
        "salary_max": hi,
        "salary_text": None if lo else _salary_display(j),
    }


def listing_row(card: dict) -> dict:
    """A search-page card as a pipeline row. The card rides along as `card`, so the job page
    is parsed over the listing's own salary, not the row's USD-only one."""
    return make_row(
        title=card["title"],
        company=card["company"],
        url=card["url"],
        location=card["location"],
        description=card["description"],
        posted=card["posted"],
        employment_type=card["employment_type"],
        expired=False,
        card=card,
        **_salary_fields(card),
    )


def finish(page: dict) -> dict:
    """The row fields a parsed job page gives. `Job` has no currency column, so a salary that
    is not USD per year goes at the end of the description as posted."""
    out = {
        k: page.get(k)
        for k in (
            "title",
            "company",
            "location",
            "description",
            "posted",
            "employment_type",
            "expired",
        )
    }
    out.update(_salary_fields(page))
    if out["salary_text"]:
        out["description"] = (
            f"{out['description'] or ''}\n\nSalary (as posted): {out['salary_text']}"
        ).strip()
    out["page_read"] = True
    return out
