"""Example companies for an empty install, and the hardcoded H-1B slug overrides."""

from backend.models.db import Company

SEED_COMPANIES = [
    # Example companies — one per ATS type. All inactive by default.
    # Greenhouse
    {
        "name": "Cloudflare",
        "tier": 2,
        "scrape_urls": ["https://boards.greenhouse.io/cloudflare"],
    },
    # Greenhouse
    {
        "name": "Anthropic",
        "tier": 1,
        "scrape_urls": ["https://job-boards.greenhouse.io/anthropic"],
    },
    # Ashby
    {"name": "OpenAI", "tier": 1, "scrape_urls": ["https://jobs.ashbyhq.com/openai/"]},
    # Workday
    {
        "name": "Salesforce",
        "tier": 1,
        "scrape_urls": [
            "https://salesforce.wd12.myworkdayjobs.com/en-US/External_Career_Site?CF_-_REC_-_LRV_-_Job_Posting_Anchor_-_Country_from_Job_Posting_Location_Extended=bc33aa3152ec42d4995f4791a106ed09"
        ],
    },
    # Lever
    {"name": "Plaid", "tier": 2, "scrape_urls": ["https://jobs.lever.co/plaid"]},
    # Rippling
    {
        "name": "Rippling",
        "tier": 3,
        "scrape_urls": [
            "http://ats.rippling.com/rippling/jobs?workLocation=United+States"
        ],
    },
    # Meta Careers (Playwright DOM)
    {
        "name": "Meta",
        "tier": 2,
        "scrape_urls": [
            "https://www.metacareers.com/jobsearch?offices[0]=Menlo%20Park%2C%20CA&teams[0]=Technical%20Program%20Management&teams[1]=Product%20Management&sort_by_new=true"
        ],
    },
    # Google Careers (Playwright DOM)
    {
        "name": "Google",
        "tier": 2,
        "scrape_urls": [
            "https://www.google.com/about/careers/applications/jobs/results?location=United%20States"
        ],
    },
    # Apple (API)
    {
        "name": "Apple",
        "tier": 2,
        "scrape_urls": [
            "https://jobs.apple.com/en-us/search?sort=relevance&location=united-states-USA"
        ],
    },
    # Oracle HCM
    {
        "name": "Oracle",
        "tier": 3,
        "scrape_urls": [
            "https://careers.oracle.com/en/sites/jobsearch/jobs?lastSelectedFacet=LOCATIONS&selectedLocationsFacet=300000000149325"
        ],
    },
    # Phenom People
    {
        "name": "Cisco",
        "tier": 3,
        "scrape_urls": [
            'POST|https://careers.cisco.com/widgets|{"sortBy":"","subsearch":"","jobs":true,"counts":true,"all_fields":["category","raasJobRequisitionType","country","state","city","type","RemoteType"],"pageName":"search-results","clearAll":false,"jdsource":"facets","isSliderEnable":false,"pageId":"page4","siteType":"external","keywords":"","global":true,"selected_fields":{"raasJobRequisitionType":["Professional"],"country":["United States of America"]},"lang":"en_global","deviceType":"desktop","country":"global","refNum":"CISCISGLOBAL"}'
        ],
    },
    # TalentBrew
    {
        "name": "Intuit",
        "tier": 2,
        "scrape_urls": [
            "https://jobs.intuit.com/search-jobs/results?ActiveFacetID=6252001-5332921&CurrentPage=1&RecordsPerPage=15&TotalContentResults=&Distance=50&RadiusUnitType=0&Keywords=&Location=United+States&ShowRadius=False&IsPagination=False&CustomFacetName=&FacetTerm=&FacetType=0&FacetFilters%5B0%5D.ID=6252001-5332921&FacetFilters%5B0%5D.FacetType=3&FacetFilters%5B0%5D.Count=435&FacetFilters%5B0%5D.Display=California%2C+United+States&FacetFilters%5B0%5D.IsApplied=true&FacetFilters%5B0%5D.FieldName=&SearchResultsModuleName=Search+Results&SearchFiltersModuleName=Search+Filters&SortCriteria=0&SortDirection=0&SearchType=1&OrganizationIds=27595&PostalCode=&ResultsType=0&fc=&fl=&fcf=&afc=&afl=&afcf=&TotalContentPages=NaN"
        ],
    },
]


def seed_companies(db):
    """Insert seed companies if table is empty."""
    if db.query(Company).count() > 0:
        return
    for c in SEED_COMPANIES:
        db.add(
            Company(
                name=c["name"],
                tier=c.get("tier"),
                scrape_urls=c["scrape_urls"],
                active=False,
                playwright_enabled=True,
            )
        )
    db.commit()


H1B_SLUG_OVERRIDES = {
    # Add H-1B slug overrides for MyVisaJobs.com lookups. Example:
    # "Acme Corp": "acme-corporation",
}


def seed_h1b_slugs(db):
    """Migrate hardcoded H-1B slug overrides into Company records."""
    for name, slug in H1B_SLUG_OVERRIDES.items():
        # Runs unscoped: the name is unique per account only (MT-4), so set every account's row.
        for company in db.query(Company).filter(Company.name == name).all():
            if not company.h1b_slug:
                company.h1b_slug = slug
    db.commit()
