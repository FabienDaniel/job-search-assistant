"""Jobright API jobs to pipeline rows. No I/O."""

import re

SITE_BASE = "https://jobright.ai"


def _parse_salary(salary_desc: str) -> tuple:
    """Parse salary string like '$120K - $180K/yr' into (min, max) integers."""
    if not salary_desc:
        return None, None
    # "$45/hr" or "$8K/mo" is not a yearly figure (the bare-number rule below would read
    # $45 as $45K); the text stays in salary_text.
    from backend.analyzer.salary_extractor import is_non_annual

    if is_non_annual(salary_desc):
        return None, None

    # Match patterns like $120K, $120,000, $120000
    amounts = re.findall(r"\$[\d,]+(?:\.\d+)?[Kk]?", salary_desc)
    parsed = []
    for a in amounts:
        num_str = a.replace("$", "").replace(",", "")
        if num_str.upper().endswith("K"):
            parsed.append(int(float(num_str[:-1]) * 1000))
        else:
            val = int(float(num_str))
            # If value is small (< 1000), it's probably in K already
            if val < 1000:
                parsed.append(val * 1000)
            else:
                parsed.append(val)

    if len(parsed) >= 2:
        return min(parsed[0], parsed[1]), max(parsed[0], parsed[1])
    elif len(parsed) == 1:
        return parsed[0], parsed[0]
    return None, None


def _build_description(jr: dict) -> str:
    """Assemble description from Jobright's text fields (summary, responsibilities, requirements, skills)."""
    parts = []

    summary = jr.get("jobSummary") or jr.get("jobDescription") or ""
    if summary:
        parts.append(summary)

    responsibilities = jr.get("coreResponsibilities") or []
    if responsibilities:
        if isinstance(responsibilities, list):
            parts.append(
                "Responsibilities:\n" + "\n".join(f"- {r}" for r in responsibilities)
            )
        elif isinstance(responsibilities, str):
            parts.append("Responsibilities:\n" + responsibilities)

    requirements = jr.get("requirements") or []
    if requirements:
        if isinstance(requirements, list):
            parts.append("Requirements:\n" + "\n".join(f"- {r}" for r in requirements))
        elif isinstance(requirements, str):
            parts.append("Requirements:\n" + requirements)

    skills = jr.get("skillSummaries") or []
    if skills:
        if isinstance(skills, list):
            parts.append("Skills:\n" + "\n".join(f"- {s}" for s in skills))
        elif isinstance(skills, str):
            parts.append("Skills:\n" + skills)

    return "\n\n".join(parts)


def _parse_job(raw: dict) -> dict:
    """Parse a Jobright API job result into our standard format."""
    jr = raw.get("jobResult", {}) or {}
    cr = raw.get("companyResult", {}) or {}

    job_id = jr.get("jobId", "")
    apply_link = jr.get("applyLink") or ""
    jobright_url = f"{SITE_BASE}/jobs/info/{job_id}" if job_id else ""

    salary_desc = jr.get("salaryDesc") or ""
    salary_min, salary_max = _parse_salary(salary_desc)

    grating = cr.get("grating") or {}
    glassdoor_rating = grating.get("rating") if isinstance(grating, dict) else None

    return {
        "title": jr.get("jobTitle", ""),
        "company": cr.get("companyName", ""),
        "url": apply_link or jobright_url,
        "jobright_url": jobright_url,
        "location": jr.get("jobLocation", ""),
        "description": _build_description(jr),
        "salary_text": salary_desc,
        "salary_min": salary_min,
        "salary_max": salary_max,
        "h1b_status": jr.get("h1BStatus"),
        "seniority": jr.get("jobSeniority"),
        "work_model": jr.get("workModel"),
        "applicants": jr.get("applicantsCount"),
        "posted": jr.get("publishTimeDesc"),
        "company_size": cr.get("companySize"),
        "company_funding": cr.get("fundraisingCurrentStage"),
        "glassdoor_rating": glassdoor_rating,
        "display_score": raw.get("displayScore"),
        "job_id": job_id,
    }


def listing_row(raw: dict) -> dict:
    """A Jobright job as a pipeline row. workModel is Jobright's own arrangement field, and the
    job may already be stored under its Jobright page when `url` is the employer's link."""
    row = _parse_job(raw)
    row["arrangement"] = row["work_model"]
    if row["jobright_url"] and row["jobright_url"] != row["url"]:
        row["alt_url"] = row["jobright_url"]
    return row
