"""Salary figures read out of a board's salary text. No I/O.

These only find the amounts. The currency and the period are read by
analyzer/salary_extractor, which decides what is stored as a yearly USD figure.
"""

import re

from backend.analyzer.salary_extractor import is_non_annual

_AMOUNT = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*([kK])?")
_DOLLARS = re.compile(r"\$(\d[\d,]*(?:\.\d+)?)\s*([kK])?")


def _low_high(nums: list[float]) -> tuple[int | None, int | None]:
    """(min, max) of the first two amounts, or (amount, None) for one."""
    if not nums:
        return None, None
    if len(nums) == 1:
        return int(nums[0]), None
    return int(min(nums[0], nums[1])), int(max(nums[0], nums[1]))


def amount_range(text: str) -> tuple[int | None, int | None]:
    """The first one or two amounts in any currency: `85000 - 95000`, `€100K - €125K`, `$178.5K`.
    Figures under 1000 are dropped as stray numbers in prose."""
    if not text:
        return None, None
    nums = []
    for amount, k in _AMOUNT.findall(text):
        value = float(amount.replace(",", ""))
        nums.append(value * 1000 if k else value)
    return _low_high([n for n in nums if n >= 1000])


def dollar_range(text: str) -> tuple[int | None, int | None]:
    """The first one or two dollar amounts of a US board: `$120K - $180K`, `$120,000`, `$120.5k`.
    A bare figure under 1000 is in thousands, as US boards write `$120` for $120K.
    An hourly or monthly salary gives (None, None). Read that way, $45/hr would be $45K a year."""
    if not text or is_non_annual(text):
        return None, None
    nums = []
    for amount, k in _DOLLARS.findall(text):
        value = float(amount.replace(",", ""))
        nums.append(value * 1000 if k or value < 1000 else value)
    return _low_high(nums)
