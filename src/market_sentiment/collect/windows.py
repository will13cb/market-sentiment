"""Event windows for the proof of concept, derived from official records.

- Earnings: the last `seasons` 8-K filings with Item 2.02 per company (SEC EDGAR), each
  giving a window from EARNINGS_BEFORE days before to EARNINGS_AFTER days after. Only the
  latest Item 2.02 filing per calendar quarter counts, so an earlier same-quarter release
  (Tesla's deliveries numbers, for example) doesn't take the place of the results.
  Filings under every CIK of the company are used (`former_ciks`: ExxonMobil re-registered
  as ExxonMobil Holdings Corp. in 2026). A company can also list `earnings_dates` in the
  universe file instead, as a transparent manual override.
- FOMC: the last `meetings` decision dates (Fed calendar), FOMC_BEFORE/AFTER around them.

The result is saved as `windows.json` in the public archive so every collector, and every
later run, works on the same windows.
"""

import json
from datetime import UTC, date, datetime, timedelta
from typing import Callable

from .edgar import SEC_SUBMISSIONS, company_ciks
from .fed import CALENDAR, parse_calendar

EARNINGS_BEFORE, EARNINGS_AFTER = 2, 5
FOMC_BEFORE, FOMC_AFTER = 1, 2


def _window(day: date, before: int, after: int) -> dict:
    return {"start": (day - timedelta(days=before)).isoformat(),
            "end": (day + timedelta(days=after)).isoformat()}


def build(universe: list[dict], sec_http, fed_http, *, seasons: int = 2, meetings: int = 4,
          now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> dict:
    earnings = {}
    for company in universe:
        ticker = company["ticker"].upper()
        if company.get("earnings_dates"):
            earnings[ticker] = [
                {"event_date": day, "accession": None, "source": "universe override"}
                | _window(date.fromisoformat(day), EARNINGS_BEFORE, EARNINGS_AFTER)
                for day in sorted(company["earnings_dates"], reverse=True)[:seasons]
            ]
            continue
        rows = []
        for cik in company_ciks(company):
            recent = json.loads(sec_http.get(f"{SEC_SUBMISSIONS}/CIK{cik:010d}.json"))
            recent = recent["filings"]["recent"]
            items = recent.get("items", [""] * len(recent["form"]))
            rows += [
                (recent["filingDate"][i], recent["accessionNumber"][i])
                for i, form in enumerate(recent["form"])
                if form == "8-K" and "2.02" in (items[i] or "")
            ]
        latest_per_quarter: dict[tuple[int, int], tuple[str, str]] = {}
        for filed, accession in sorted(rows):
            day = date.fromisoformat(filed)
            latest_per_quarter[(day.year, (day.month - 1) // 3)] = (filed, accession)
        earnings[ticker] = [
            {"event_date": filed, "accession": accession}
            | _window(date.fromisoformat(filed), EARNINGS_BEFORE, EARNINGS_AFTER)
            for filed, accession in sorted(latest_per_quarter.values(), reverse=True)[:seasons]
        ]
    calendar = parse_calendar(fed_http.get(CALENDAR).decode("utf-8", "replace"))
    today = now().date()
    fomc = [
        {"decision_date": m["decision"].isoformat()}
        | _window(m["decision"], FOMC_BEFORE, FOMC_AFTER)
        for m in calendar if m["decision"] <= today
    ][:meetings]
    return {"generated_at": now().isoformat(), "earnings": earnings, "fomc": fomc}


def ticker_ranges(windows: dict) -> dict[str, list[tuple[datetime, datetime]]]:
    """Earnings windows as UTC datetime ranges per ticker, for the collectors."""
    def day(text: str) -> datetime:
        return datetime.fromisoformat(text).replace(tzinfo=UTC)

    return {
        ticker: [(day(w["start"]), day(w["end"])) for w in rows]
        for ticker, rows in windows["earnings"].items()
    }
