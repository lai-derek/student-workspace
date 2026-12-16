"""SmartRecruiters public postings adapter.

Public endpoint (no credentials):
    https://api.smartrecruiters.com/v1/companies/{org}/postings?limit=100&q=&offset=N
"""

from __future__ import annotations

import json
from typing import Any

from ..extraction import description_location, extract_description, extract_work_excerpt
from ..models import AdapterResult, RawOpportunity
from .base import bounded_excerpt, outcome_to_result, parse_json_body, register_adapter

_PAGE_SIZE = 100
_MAX_PAGES = 10


@register_adapter("smartrecruiters")
class SmartRecruitersAdapter:
    name = "smartrecruiters"

    def run(self, ctx) -> AdapterResult:  # type: ignore[no-untyped-def]
        company = ctx.source.endpoint_config.get("company") or ctx.source.endpoint_config.get("org")
        if not company:
            return AdapterResult(
                ok=False,
                state="check-failed",
                detail="smartrecruiters adapter requires endpoint_config.company",
            )
        records: list[RawOpportunity] = []
        offset = 0
        total: int | None = None
        status: int | None = None
        pages_fetched = 0
        complete = False
        for _page in range(_MAX_PAGES):
            url = (
                f"https://api.smartrecruiters.com/v1/companies/{company}/postings"
                f"?limit={_PAGE_SIZE}&offset={offset}"
            )
            out = ctx.fetcher.fetch(url)
            status = out.status or status
            if not out.ok:
                if out.not_modified and not out.text:
                    return AdapterResult(ok=True, empty_ok=True, http_status=304, detail="not modified")
                failed = outcome_to_result(out)
                failed.pages_fetched = pages_fetched
                failed.reported_total = total
                failed.truncated = True
                return failed
            pages_fetched += 1
            try:
                data = parse_json_body(out.text)
            except (ValueError, json.JSONDecodeError) as exc:
                return AdapterResult(
                    ok=False,
                    state="format-changed",
                    detail=f"bad JSON: {exc}",
                    http_status=out.status,
                    pages_fetched=pages_fetched,
                    reported_total=total,
                    truncated=True,
                )
            postings = data.get("content")
            if postings is None:
                return AdapterResult(
                    ok=False,
                    state="format-changed",
                    detail="missing 'content' array",
                    http_status=out.status,
                    pages_fetched=pages_fetched,
                    reported_total=total,
                    truncated=True,
                )
            for posting in postings:
                records.append(self._record(posting, company, ctx.excerpt_chars))
            total = int(data.get("totalFound") or 0)
            offset += _PAGE_SIZE
            if offset >= total or not postings:
                complete = True
                break
        return AdapterResult(
            ok=True,
            records=records,
            empty_ok=True,
            http_status=status,
            pages_fetched=pages_fetched,
            reported_total=total,
            truncated=not complete,
        )

    def _record(self, posting: dict[str, Any], company: str, excerpt_chars: int) -> RawOpportunity:
        location = posting.get("location") or {}
        city = location.get("city")
        country = location.get("country")
        region = location.get("region")
        parts = [p for p in (city, region, country) if p]
        loc_text = ", ".join(parts) or None
        released = posting.get("releasedDate") or ""
        comp = posting.get("compensation") or {}
        comp_text = None
        if isinstance(comp, dict) and comp.get("description"):
            comp_text = str(comp["description"])
        name = posting.get("name") or ""
        sections = (posting.get("jobAd") or {}).get("sections") or {}
        qualification = (sections.get("qualifications") or {}).get("text") or ""
        content = "\n".join(
            [
                posting.get("mission") or "",
                *[
                    str(section.get("text") or "")
                    for section in sections.values()
                    if isinstance(section, dict)
                ],
            ]
        )
        facts = extract_description(content, qualification_sections=qualification)
        facts["compensation_text"] = comp_text or facts["compensation_text"]
        loc_text = loc_text or description_location(content)
        job_description = (sections.get("jobDescription") or {}).get("text") or ""
        work = extract_work_excerpt(content, responsibility_sections=job_description, limit=excerpt_chars)
        return RawOpportunity(
            title=name.strip(),
            canonical_url=(
                f"https://careers.smartrecruiters.com/{company}/{posting.get('id')}"
                if posting.get("id")
                else ""
            ),
            organization=company.replace("-", " ").title(),
            provider="smartrecruiters",
            provider_req_id=posting.get("id"),
            location_text=loc_text,
            remote_signal=(
                "remote" if "remote" in name.lower() or "remote" in (loc_text or "").lower() else None
            ),
            posted_date=released[:10] or None,
            employment_type=None,
            description_excerpt=work or bounded_excerpt(facts["requirements_text"] or content, excerpt_chars),
            extra={"requirements_extracted": True},
            **facts,
        )
