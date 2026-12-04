"""LinkedIn salary text. No I/O."""

import re


def _parse_salary_text(text: str) -> dict:
    """Parse salary string like '$120K/yr - $180K/yr' or '$120,000/yr - $180,000/yr' into min/max ints."""
    result = {"salary_min": None, "salary_max": None, "salary_text": None}
    if not text:
        return result

    text = text.strip()
    # "$45/hr" or "$8K/mo" is not a yearly figure (the bare-number rule below would read
    # $45 as $45K); keep it as text only.
    from backend.analyzer.salary_extractor import is_non_annual

    if is_non_annual(text):
        result["salary_text"] = text
        return result
    # Match $120K, $120,000, $120000, $120.5K etc.
    amounts = []
    for m in re.finditer(r"\$([\d,]+(?:\.\d+)?)\s*([Kk])?", text):
        num = float(m.group(1).replace(",", ""))
        if m.group(2):  # K suffix
            num *= 1000
        elif num < 1000:
            # Bare number under 1000 is likely in thousands (e.g. "$120" meaning $120K)
            num *= 1000
        amounts.append(int(num))

    if amounts:
        result["salary_text"] = text
        result["salary_min"] = amounts[0]
        if len(amounts) >= 2:
            result["salary_max"] = amounts[-1]
    return result
