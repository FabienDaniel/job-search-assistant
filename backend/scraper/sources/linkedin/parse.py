"""LinkedIn salary text. No I/O."""

from backend.analyzer.salary_extractor import is_non_annual
from backend.scraper.ingest.salary import dollar_range


def _parse_salary_text(text: str) -> dict:
    """Parse salary string like '$120K/yr - $180K/yr' or '$120,000/yr - $180,000/yr' into min/max ints."""
    result = {"salary_min": None, "salary_max": None, "salary_text": None}
    if not text:
        return result

    text = text.strip()
    low, high = dollar_range(text)
    # "$45/hr" or "$8K/mo" has no yearly figure but is still shown as text.
    if low is not None or is_non_annual(text):
        result["salary_text"] = text
    result["salary_min"], result["salary_max"] = low, high
    return result
