"""The salary figures every source reads out of a board's salary text."""

import pytest

from backend.scraper.ingest.salary import amount_range, dollar_range


@pytest.mark.parametrize(
    "text,expected",
    [
        ("$152k - $205k", (152000, 205000)),
        ("$123,840—$209,520", (123840, 209520)),
        ("€100K - €125K", (100000, 125000)),
        ("$178.5K", (178500, None)),
        ("85000 - 95000", (85000, 95000)),
        ("TTD 120,000", (120000, None)),
        ("Competitive", (None, None)),
        ("", (None, None)),
    ],
)
def test_amount_range(text, expected):
    assert amount_range(text) == expected


@pytest.mark.parametrize(
    "text,expected",
    [
        ("$120K - $180K/yr", (120000, 180000)),
        ("$180,000 - $120,000", (120000, 180000)),
        ("$120.5k", (120500, None)),
        ("$120 - $150", (120000, 150000)),
        ("$45/hr - $60/hr", (None, None)),
        ("$8K/mo", (None, None)),
        ("120K", (None, None)),
        ("", (None, None)),
    ],
)
def test_dollar_range(text, expected):
    assert dollar_range(text) == expected
