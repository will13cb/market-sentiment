"""News collector: Finnhub company news, with the full article text where it can be fetched.

Independent of the scoring pipeline: it only fetches and archives. Licensed text, so the
archive target is the private S3 bucket (ADR 0016), never the public repository.

For each ticker and window: Finnhub `/company-news`, keep items whose `related` field
names the ticker, deduplicate by Finnhub ID and by headline, keep at most `per_window`.
Then fetch each article page and extract the main text (trafilatura). If that fails
(paywall, JavaScript-only page, blocked), store headline + summary with
`text_kind="summary"`.
"""

import hashlib
from datetime import UTC, datetime
from typing import Callable

from ..models import Document
from .edgar import html_to_text
from .storage import Batch

FINNHUB = "https://finnhub.io/api/v1/company-news"
MIN_ARTICLE_CHARS = 400  # below this, extraction is treated as failed


def extract_article(html: str) -> str:
    """Main article text; trafilatura if installed, else a plain HTML-to-text fallback."""
    try:
        import trafilatura  # optional dependency: pip install '.[collect]'
    except ImportError:
        return html_to_text(html)
    return trafilatura.extract(html, include_comments=False, include_tables=False) or ""


def pick_items(items: list[dict], ticker: str, per_window: int) -> list[dict]:
    """Items about this ticker, deduplicated, oldest first, at most `per_window`."""
    seen_ids, seen_headlines, kept = set(), set(), []
    for item in sorted(items, key=lambda i: (i.get("datetime", 0), i.get("id", 0))):
        related = {r.strip().upper() for r in str(item.get("related", "")).split(",")}
        headline = " ".join(str(item.get("headline", "")).lower().split())
        if ticker not in related or item.get("id") in seen_ids or headline in seen_headlines:
            continue
        if not headline or not item.get("url"):
            continue
        seen_ids.add(item.get("id"))
        seen_headlines.add(headline)
        kept.append(item)
    if len(kept) <= per_window:
        return kept
    step = len(kept) / per_window  # spread across the window instead of the first N
    return [kept[int(i * step)] for i in range(per_window)]


def collect(windows: dict[str, list[tuple[datetime, datetime]]], archive, api, web, *,
            per_window: int = 15, replay: bool = True,
            now: Callable[[], datetime] = lambda: datetime.now(UTC),
            log: Callable[[str], None] = print) -> dict[str, int]:
    """`api` fetches Finnhub (with the key header); `web` fetches article pages."""
    import json

    seen = archive.seen("news")
    counts = {"articles": 0, "full_text": 0, "summary_only": 0}
    for ticker, ranges in sorted(windows.items()):
        for start, end in ranges:
            url = (f"{FINNHUB}?symbol={ticker}&from={start.date().isoformat()}"
                   f"&to={end.date().isoformat()}")
            items = pick_items(json.loads(api.get(url)), ticker, per_window)
            for item in items:
                source_id = f"finnhub:{item['id']}"
                if source_id in seen:
                    continue
                published = datetime.fromtimestamp(int(item["datetime"]), UTC)
                fetched_at = now()
                text, kind, status, digest = "", "summary", "not fetched", None
                try:
                    body = web.get(item["url"])
                    digest = hashlib.sha256(body).hexdigest()
                    text = extract_article(body.decode("utf-8", "replace")).strip()
                    status = "ok" if len(text) >= MIN_ARTICLE_CHARS else "too short"
                except Exception as exc:  # paywall, 403, timeout: fall back to the summary
                    status = type(exc).__name__
                if status == "ok":
                    kind = "full"
                    text = f"{item['headline'].strip()}\n\n{text}"
                else:
                    text = "\n\n".join(
                        part.strip() for part in (item.get("headline"), item.get("summary"))
                        if part and part.strip()
                    )
                document = Document(
                    document_id=source_id,
                    text=text,
                    source=str(item.get("source") or "finnhub").strip().lower().replace(" ", "-"),
                    source_type="news",
                    published_at=published,
                    observed_at=published if replay else fetched_at,
                    symbols=[ticker],
                    url=item["url"],
                    collection="replay" if replay else "live",
                    text_kind=kind,
                )
                archive.write("news", Batch(
                    raw=[{"source_id": source_id, "finnhub": {k: v for k, v in item.items()
                                                              if k != "image"},
                          "fetched_at": fetched_at.isoformat(), "article_status": status,
                          "article_sha256": digest, "chars": len(text)}],
                    documents=[document], ids=[source_id],
                ), fetched_at)
                seen.add(source_id)
                counts["articles"] += 1
                counts["full_text" if kind == "full" else "summary_only"] += 1
                log(f"{ticker} {published.date()} {kind:7} {item['headline'][:70]}")
    return counts
