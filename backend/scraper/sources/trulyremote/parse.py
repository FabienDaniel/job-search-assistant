"""TrulyRemoteWork pages to the pipeline's rows: the `llms-full.txt` roster, each job's `.md`
twin, and the salary rule (only explicit dollars per year are stored as USD figures)."""

import re
from datetime import datetime

from backend.analyzer import salary_extractor
from backend.analyzer.work_arrangement import REMOTE
from backend.scraper.ingest.source import make_row


def _get_url(url: str) -> str:
    """The board publishes a `.md` twin for every page; use it for structured content."""
    return url.rstrip("/") + ".md"


def _md_text(value: str) -> str:
    """Strip markdown emphasis/links from a field value: `[Name](url)` → `Name`."""
    value = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", value or "")
    return re.sub(r"[*_`]+", "", value).strip()


def _parse_salary(text: str) -> tuple[int | None, int | None]:
    """The first one or two amounts in a salary string (`$152k - $205k`, `€100K - €125K`)."""
    if not text:
        return None, None
    nums: list[float] = []
    for amount, suffix in re.findall(r"(\d[\d,]*(?:\.\d+)?)\s*([kK])?", text):
        try:
            value = float(amount.replace(",", ""))
        except ValueError:
            continue
        nums.append(value * 1000 if suffix else value)
    nums = [n for n in nums if n >= 1000]
    if not nums:
        return None, None
    if len(nums) == 1:
        return int(nums[0]), None
    return int(min(nums[0], nums[1])), int(max(nums[0], nums[1]))


# The board posts mostly US salaries in bare dollars, so a "$" here is USD; a few postings name
# another currency or a shorter period. `Job` has no currency column, so only an amount that
# says dollars ("$" or "USD") and is annual becomes salary_min/max; anything else is kept as
# text in the description. Other dollars (A$, C$, NZ$, HK$, …), other ISO codes and any other
# currency symbol (€ £ ¥ ₹ …) are not USD; neither is a bare figure with no currency at all.
# A period shorter than a year ("a month", "/m", "pcm", "per wk") is not yearly, and a figure
# with no period under salary_extractor.UNSTATED_PERIOD_FLOOR is taken as monthly.
def _is_usd_annual(text: str, low: int | None = None, high: int | None = None) -> bool:
    """True when a salary string names US dollars and a yearly (or unstated) period."""
    currency = "USD" if salary_extractor.is_usd(text) else "other"
    if low is None:
        low, high = _parse_salary(text)
    return (
        salary_extractor.yearly_usd(
            low, high, currency, salary_extractor.salary_period(text)
        )[0]
        is not None
    )


def _salary_fields(text: str) -> dict:
    """Structured salary fields for a roster/`.md` salary string. `salary_usd_annual` gates what
    the run stores as numbers; anything else is kept as `salary_text` for display."""
    text = (text or "").strip()
    lo, hi = _parse_salary(text)
    eligible = lo is not None and _is_usd_annual(text, lo, hi)
    return {
        "salary_min": lo,
        "salary_max": hi,
        "salary_text": text,
        "salary_usd_annual": eligible,
    }


def _block_description(block: str) -> str:
    """Everything after the `- Field:` lines in a roster block."""
    lines = []
    for line in block.splitlines():
        if line.startswith("## "):
            continue
        if re.match(r"^-\s+[A-Za-z][\w /]*:", line):
            continue
        lines.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _parse_roster(text: str) -> list[dict]:
    """The `## <title> at <company>` blocks of `llms-full.txt` (or a category `.md` page)."""
    out = []
    for block in re.split(r"^---\s*$", text, flags=re.M):
        m = re.search(r"^##\s+(.*)\s+at\s+(.*?)\s*$", block, flags=re.M)
        if not m:
            continue
        fields = dict(re.findall(r"^-\s+([A-Za-z][\w /]*):\s*(.*)$", block, flags=re.M))
        out.append(
            {
                "title": _md_text(m.group(1)),
                "company": _md_text(m.group(2)),
                "url": (fields.get("URL") or "").strip(),
                "location": (fields.get("Location") or "").strip(),
                "description": _block_description(block),
                "employment_type": (fields.get("Type") or "").strip(),
                "posted": (fields.get("Posted") or "").strip(),
                **_salary_fields(fields.get("Salary", "")),
            }
        )
    return out


_DETAIL_FIELD_RE = re.compile(
    r"^\*\*(Company|Location|Category|Posted|Page|Apply|Tags|Salary):\*\*\s*(.*)$", re.M
)
_DESCRIPTION_RE = re.compile(r"^##\s+Description\s*$", re.M)
_POSTED_FORMATS = ("%a %b %d %Y", "%b %d %Y", "%B %d %Y", "%d %b %Y", "%d %B %Y")


def _iso_date(value: str) -> str | None:
    """`2026-10-16` or the `.md`'s `Fri Oct 16 2026` as `2026-10-16`; None if it doesn't parse."""
    value = (value or "").strip()
    m = re.match(r"(\d{4}-\d{2}-\d{2})\b", value)
    if m:
        return m.group(1)
    value = " ".join(value.replace(",", " ").split())
    for fmt in _POSTED_FORMATS:
        try:
            return datetime.strptime(value, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _parse_detail(text: str, fallback: dict) -> dict:
    """Enrich a roster row with its `.md` twin: full description, apply URL, salary. The
    `**Field:**` lines are read from the header only (the text before the first `## `
    section), so a `**Location:**` or `**Salary:**` line inside the description can't win."""
    out = dict(fallback)
    head = re.split(r"^##\s", text, maxsplit=1, flags=re.M)[0]
    m = re.search(r"^#\s+(.*)$", head, flags=re.M)
    if m:
        out["title"] = _md_text(m.group(1))
    fields = {k: v for k, v in _DETAIL_FIELD_RE.findall(head)}
    if fields.get("Company"):
        out["company"] = _md_text(fields["Company"])
    if fields.get("Location"):
        out["location"] = _md_text(fields["Location"])
    # The roster's ISO date is kept unless the page's own date parses.
    posted = _iso_date(fields.get("Posted"))
    if posted:
        out["posted"] = posted
    if fields.get("Apply"):
        out["apply_url"] = fields["Apply"].strip()
    desc = re.search(r"^##\s+Description\s*$(.*)", text, flags=re.M | re.S)
    if desc:
        out["description"] = desc.group(1).strip()
    if fields.get("Salary"):
        out.update(_salary_fields(fields["Salary"]))
    return out


def listing_row(j: dict) -> dict:
    """A roster row as a pipeline row. Every listing on the board is remote, so the remote flag
    is the source's own fact, not left to the location text ("Worldwide (no restrictions)")."""
    usd = bool(j.get("salary_usd_annual"))
    return make_row(
        title=j["title"],
        company=j["company"],
        url=j["url"],
        location=j.get("location") or "",
        description=j.get("description") or "",
        posted=j.get("posted") or None,
        arrangement=REMOTE,
        salary_min=j.get("salary_min") if usd else None,
        salary_max=j.get("salary_max") if usd else None,
        salary_text=j.get("salary_text") or "",
        salary_usd_annual=usd,
        employment_type=j.get("employment_type") or "",
    )


def finish(j: dict) -> dict:
    """A row whose `.md` page was read, as it is stored.

    `url` becomes the employer's apply link, but the id keeps hashing the board's job URL
    (`dedup_url`): that is the only id known before the page is read, so dedup can skip a known
    job without fetching it. backend/scripts/backfill_external_id.py skips this source for that
    reason (recomputing from `url` would break the dedup).

    Only an explicit-USD annual salary stays as numbers. Any other is kept as text at the end
    of the description."""
    out = dict(j)
    usd = bool(out.get("salary_usd_annual"))
    if not usd:
        out["salary_min"] = out["salary_max"] = None
    local_salary = None if usd else (out.get("salary_text") or None)
    if local_salary:
        out["description"] = (
            f"{out.get('description') or ''}\n\nSalary (as posted): {local_salary}".strip()
        )
    out["dedup_url"] = j["url"]
    out["url"] = j.get("apply_url") or j["url"]
    out["apply_url"] = None
    out["location"] = j.get("location") or "Worldwide"
    return out
