"""Ask the employer's job site about the roles Find is about to read: posted when, and still open?

Search results rarely say either, and both decide whether a role is worth an application. Only
the job sites' public endpoints are asked, through `Fetcher`, all within a few seconds. A role
that isn't answered in time keeps what it had.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import date
from pathlib import Path
from typing import Any

from .posting_dates import age_days
from .single import JobAnswer, PostingLink, job_answer, parse_link

SECONDS = 15.0
WORKERS = 6
# Each site's own field for the day the posting went up.
_POSTED = {"greenhouse": "first_published", "ashby": "publishedAt", "smartrecruiters": "releasedDate"}
Ask = Callable[[PostingLink, str], JobAnswer]


def _asker(root: Path) -> Ask:
    from .config import load_workspace_config
    from .http_client import Fetcher

    cfg, errors = load_workspace_config(root)
    if errors:
        raise ValueError("; ".join(errors))
    cfg.fetch.max_retries = 0
    cfg.fetch.timeout_seconds = min(cfg.fetch.timeout_seconds, 8)
    cfg.fetch.per_domain_min_interval_seconds = min(cfg.fetch.per_domain_min_interval_seconds, 0.2)
    fetcher = Fetcher(cfg)
    return lambda link, url: job_answer(fetcher, link, url)


def check(
    root: Path, roles: list[dict[str, Any]], *, ask: Ask | None = None, seconds: float = SECONDS
) -> int:
    """Fill in posting dates and mark listings that are gone. Returns how many were answered."""
    asked = []
    for role in roles:
        url = str(role.get("official_url") or "")
        link = parse_link(url)
        if role.get("posted_date") or link.provider not in _POSTED or not link.org or not link.req_id:
            continue
        asked.append((role, link, url))
    if not asked:
        return 0
    ask = ask or _asker(root)
    pool = ThreadPoolExecutor(max_workers=WORKERS)
    jobs = {pool.submit(ask, link, url): (role, link) for role, link, url in asked}
    deadline = time.monotonic() + seconds
    done, _late = wait(jobs, timeout=max(0.0, deadline - time.monotonic()))
    pool.shutdown(wait=False, cancel_futures=True)
    answered = 0
    for job in done:
        role, link = jobs[job]
        if job.exception() is not None:
            continue
        answer = job.result()
        facts = role.setdefault("facts", {})
        if answer.gone:
            role["opening"] = facts["opening"] = "closed"
        elif answer.job is not None:
            posted = str(answer.job.get(_POSTED[str(link.provider)]) or "")[:10]
            age = age_days(posted, date.today())
            if age is None or posted > date.today().isoformat():
                continue
            role["posted_date"] = facts["posted"] = posted
            facts["age_days"] = age
        else:
            continue
        answered += 1
    return answered
