"""Himalayas collector — remote job board, via its public JSON search API.

Plain HTTP GET + JSON (https://himalayas.app/jobs/api/search), no browser
rendering, same reliability tier as remoteok.py. Added 2026-09-30.

Verified live 2026-09-30 against the API docs
(https://himalayas.app/docs/remote-jobs-api):
- ``country=France`` returns postings open to applicants in France plus
  worldwide ones (an empty ``locationRestrictions`` list means worldwide),
  which is exactly the candidate's eligibility.
- ``q`` is a loose full-text match: "data analyst" also returned "Board
  Certified Behavior Analyst" and "Behavioral Scientist". So, like
  remoteok.py, the collector searches a few broad terms (default "analyst",
  "analytics") and keeps only titles that match a configured query via
  query_matches.
- Pages hold at most 20 jobs; ``page`` is 1-based. The API is rate limited
  (HTTP 429) and its data is refreshed once a day, so the collector reads a
  few pages per term with the usual request delay and no more.
- A page can hold fewer than 20 jobs in the middle of the results (seen
  2026-10-06: Canonical's pages 1-3 held 2, 17 and 15 of 308), so
  ``totalCount``, not a short page, says whether more pages follow.

Eligibility (``locationRestrictions``, the countries candidates may live in)
goes to ``eligible_countries``, in full; ``city_region`` stays blank, since
a remote posting here names no place of work (T7, 2026-11-29; before, a
list shortened to six countries was stored in ``city_region``). The list
can change after collection, so --check-availability refreshes it from the
company listing it reads anyway (``refresh_eligible_countries``).

Salary is structured (``minSalary``/``maxSalary``/``currency``/
``salaryPeriod``) on part of the postings. The docs ask anyone displaying
the data to link back to himalayas.app; records keep the Himalayas posting
URL and name the source in ``note``.
"""

from __future__ import annotations

import asyncio
import html
import random
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlencode

from bs4 import BeautifulSoup
from playwright.async_api import BrowserContext

from collectors.base import BaseCollector, CollectorResult, HttpStatusError, get_with_retry, setting
from core.ids import build_job_id, normalize_url
from core.metadata import query_matches
from core.models import JobRecord


HIMALAYAS_SEARCH_URL = "https://himalayas.app/jobs/api/search"
DEFAULT_TERMS = ("analyst", "analytics")
DEFAULT_COUNTRY = "France"
DEFAULT_MAX_PAGES = 5
PAGE_SIZE = 20
# Availability check: pages read per company before giving up (1,000
# postings). The largest seen on 2026-10-06 were Canonical (308) and micro1
# (284), 16 and 15 pages.
COMPANY_MAX_PAGES = 50
PERIOD_SUFFIX = {"annual": "/year", "yearly": "/year", "monthly": "/month", "hourly": "/hour", "weekly": "/week", "daily": "/day"}


def clean_text(value: Any) -> str:
    if value is None:
        return ""
    text = html.unescape(str(value))
    if "<" in text and ">" in text:
        text = BeautifulSoup(text, "html.parser").get_text("\n", strip=True)
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def build_search_url(term: str, country: str = DEFAULT_COUNTRY, page: int = 1) -> str:
    params = {"q": term, "sort": "recent", "page": page}
    if country:
        params["country"] = country
    return f"{HIMALAYAS_SEARCH_URL}?{urlencode(params)}"


def parse_jobs(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        return []
    jobs = payload.get("jobs")
    return [job for job in jobs if isinstance(job, dict) and job.get("title")] if isinstance(jobs, list) else []


def total_count(payload: Any) -> int | None:
    """The search's ``totalCount``, or None when the answer has none."""
    value = payload.get("totalCount") if isinstance(payload, dict) else None
    if isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def has_more_pages(payload: Any, page: int, jobs_on_page: int) -> bool:
    """Whether the results go on after ``page``.

    ``totalCount`` decides. A short page is not the end: Canonical's company
    search answered 2 jobs on page 1 and its listing ran to page 16. Only an
    answer without ``totalCount`` falls back to stopping at a short page.
    """
    total = total_count(payload)
    if total is not None:
        return page * PAGE_SIZE < total
    return jobs_on_page >= PAGE_SIZE


def format_salary(job: dict[str, Any]) -> str:
    minimum, maximum = job.get("minSalary"), job.get("maxSalary")
    if not minimum and not maximum:
        return ""
    amount = f"{minimum}-{maximum}" if minimum and maximum and minimum != maximum else f"{minimum or maximum}"
    currency = clean_text(job.get("currency"))
    period = PERIOD_SUFFIX.get(str(job.get("salaryPeriod") or "").casefold(), "")
    return f"{amount} {currency}{period}".strip() if currency else f"{amount}{period}"


def format_eligible_countries(restrictions: Any) -> tuple[str, str]:
    """Return (eligible_countries, country) from ``locationRestrictions``.

    An empty list means the posting is open worldwide. A single country is
    also the record's country. The list is kept whole: the candidate-country
    filter needs every entry, and jobs_master is not read by eye.
    """
    if not isinstance(restrictions, list):
        restrictions = []
    places = [clean_text(place) for place in restrictions if clean_text(place)]
    if not places:
        return "Worldwide", ""
    return ", ".join(places), (places[0] if len(places) == 1 else "")


def format_pub_date(value: Any) -> str:
    """Himalayas sends Unix seconds; store ISO 8601 like the other sources."""
    try:
        return datetime.fromtimestamp(int(value), tz=timezone.utc).isoformat(timespec="seconds")
    except (TypeError, ValueError, OverflowError, OSError):
        return clean_text(value)


def record_from_job(job: dict[str, Any], query: dict[str, str]) -> JobRecord:
    eligible_countries, country = format_eligible_countries(job.get("locationRestrictions"))
    description = clean_text(job.get("description"))
    record = JobRecord(
        source="Himalayas",
        date_collected=datetime.now().astimezone().isoformat(timespec="seconds"),
        date_published=format_pub_date(job.get("pubDate")),
        title=clean_text(job.get("title")),
        company=clean_text(job.get("companyName")),
        country=country,
        work_format="Remote",
        source_work_format="Remote",
        contract_type=clean_text(job.get("employmentType")),
        # Structured fields only. A text fallback (as remoteok.py has) turned a
        # "10 EUR" meal allowance and a "USD 2,000" budget line in two
        # descriptions into fake salaries on the first live run (2026-09-30).
        salary=format_salary(job),
        url=clean_text(job.get("guid") or job.get("applicationLink")),
        full_text=description,
        status="collected",
        availability_status="active",
        note="Source: Himalayas public API (himalayas.app)",
        search_query=query["query"],
        job_category=query["category"],
        eligible_countries=eligible_countries,
    )
    record.job_id = build_job_id(record)
    return record


_COMPANY_SLUG_RE = re.compile(r"himalayas\.app/companies/([^/?#]+)/jobs/")


def company_slug_from_url(url: str) -> str:
    """Company slug from a posting URL like .../companies/<slug>/jobs/<job>."""
    match = _COMPANY_SLUG_RE.search(str(url or ""))
    return match.group(1) if match else ""


def build_company_url(slug: str, page: int = 1) -> str:
    return f"{HIMALAYAS_SEARCH_URL}?{urlencode({'company': slug, 'page': page})}"


@dataclass
class CompanyListing:
    """The postings the API lists as open for one company.

    ``complete`` is True only when every page that ``totalCount`` promises was
    read. A posting missing from an incomplete listing proves nothing, so it
    is "unknown", never "closed".
    """

    urls: set[str] = field(default_factory=set)
    complete: bool = False
    error: str = ""
    rate_limited: bool = False
    # Normalized URL -> (eligible_countries, country) of each listed posting.
    eligible: dict[str, tuple[str, str]] = field(default_factory=dict)

    def status_of(self, url: str) -> str:
        if normalize_url(url) in self.urls:
            return "active"
        return "closed" if self.complete else "unknown"

    def eligible_of(self, url: str) -> tuple[str, str] | None:
        """(eligible_countries, country) the listing gives the posting, or
        None when it is not listed."""
        return self.eligible.get(normalize_url(url))


def refresh_eligible_countries(record: JobRecord, listing: CompanyListing) -> bool:
    """Update a saved posting's countries from the company listing (T7b).

    Himalayas changes a posting's ``locationRestrictions`` after it is
    collected. Only a listed posting is touched; whether it is listed says
    nothing else here. Returns True when a value changed.
    """
    values = listing.eligible_of(record.url)
    if values is None or (record.eligible_countries, record.country) == values:
        return False
    record.eligible_countries, record.country = values
    return True


async def fetch_company_job_urls(
    context: BrowserContext,
    slug: str,
    *,
    timeout_ms: int,
    retry_attempts: int = 0,
    delay_min_seconds: float = 1.0,
    delay_max_seconds: float = 1.0,
    max_pages: int = COMPANY_MAX_PAGES,
) -> CompanyListing:
    """Normalized URLs of every posting the company currently has open.

    Used by --check-availability: Himalayas job pages sit behind a
    Cloudflare challenge (HTTP 403 "Just a moment...", seen 2026-10-01), so
    opening a saved URL tells nothing, while the API's company filter lists
    what is still live - the same approach as the Greenhouse/Lever check.

    Pages are read until ``totalCount`` is covered. Reaching ``max_pages``
    first, a failed page, or an answer without ``totalCount`` leaves the
    listing incomplete. Until 2026-10-06 the walk stopped after 10 pages or
    at the first short page and its result was taken as the whole list:
    micro1 has 283 open postings and only the first 200 were read, and
    Canonical's first page held 2 of 278, so open postings were marked closed.
    """
    listing = CompanyListing()
    for page in range(1, max_pages + 1):
        # Page 1 waits too, so one-page companies checked in a row are spaced
        # like pages are (the API is rate limited, HTTP 429).
        await asyncio.sleep(random.uniform(delay_min_seconds, max(delay_min_seconds, delay_max_seconds)))
        try:
            response = await get_with_retry(
                context, build_company_url(slug, page), timeout_ms=timeout_ms, retry_attempts=retry_attempts,
                delay_min_seconds=delay_min_seconds, delay_max_seconds=delay_max_seconds,
            )
            payload = await response.json()
        except Exception as error:  # noqa: BLE001 - reported through the listing, which stays incomplete
            listing.error = f"page {page}: {error}"
            listing.rate_limited = isinstance(error, HttpStatusError) and error.status == 429
            break
        jobs = parse_jobs(payload)
        for job in jobs:
            url = normalize_url(clean_text(job.get("guid") or job.get("applicationLink")))
            if url:
                listing.urls.add(url)
                # A job object without the key says nothing about countries;
                # reading it as "Worldwide" would overwrite a real list.
                if "locationRestrictions" in job:
                    listing.eligible[url] = format_eligible_countries(job.get("locationRestrictions"))
        if not has_more_pages(payload, page, len(jobs)):
            # Without totalCount the short page is only a guess at the end.
            listing.complete = total_count(payload) is not None
            break
    listing.urls.discard("")
    return listing


class HimalayasCollector(BaseCollector):
    """Collect matching postings from Himalayas' country-filtered search API."""

    source_name = "Himalayas"

    def __init__(self, settings: dict[str, Any] | None = None) -> None:
        self.settings = settings or {}

    async def collect(self, context: BrowserContext, queries: list[dict[str, str]], limit: int) -> CollectorResult:
        result = CollectorResult(source=self.source_name, queries=[item["query"] for item in queries])
        timeout_ms = int(setting(self.settings, "request", "timeout_seconds", default=60) * 1000)
        retry_attempts = int(setting(self.settings, "request", "retry_attempts", default=0))
        delay_min = float(setting(self.settings, "request", "delay_min_seconds", default=1.0))
        delay_max = float(setting(self.settings, "request", "delay_max_seconds", default=delay_min))
        terms = setting(self.settings, "sources", "himalayas", "terms", default=list(DEFAULT_TERMS))
        country = str(setting(self.settings, "sources", "himalayas", "country", default=DEFAULT_COUNTRY) or "")
        max_pages = int(setting(self.settings, "sources", "himalayas", "max_pages", default=DEFAULT_MAX_PAGES))
        seen_urls: set[str] = set()
        first_request = True

        for term in terms:
            for page in range(1, max_pages + 1):
                if len(result.records) >= limit:
                    break
                if not first_request:
                    await asyncio.sleep(random.uniform(delay_min, max(delay_min, delay_max)))
                first_request = False
                try:
                    response = await get_with_retry(
                        context, build_search_url(term, country, page), timeout_ms=timeout_ms,
                        retry_attempts=retry_attempts, delay_min_seconds=delay_min, delay_max_seconds=delay_max,
                    )
                    payload = await response.json()
                    jobs = parse_jobs(payload)
                except Exception as error:
                    result.errors += 1
                    result.error_messages.append(f"Himalayas {term!r} page {page}: {error}")
                    break

                for job in jobs:
                    if len(result.records) >= limit:
                        break
                    title = clean_text(job.get("title"))
                    query = next((item for item in queries if query_matches(item["query"], title)), None)
                    if query is None:
                        continue
                    record = record_from_job(job, query)
                    if record.url and record.url not in seen_urls:
                        seen_urls.add(record.url)
                        result.records.append(record)
                if not has_more_pages(payload, page, len(jobs)):
                    break  # last page of results for this term

        result.found = len(result.records)
        return result
