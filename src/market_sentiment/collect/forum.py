"""Forum collector (optional): Reddit posts from Arctic Shift, for the retail-vs-news lens.

Posts in r/stocks and r/wallstreetbets inside each earnings window that mention the
ticker or its cashtag. Reddit content: archived to the private S3 bucket only. Deleted
posts are missing from any archive, so this is a biased sample of what was said.
"""

import json
import urllib.parse
from datetime import UTC, datetime
from typing import Callable

from ..models import Document
from .storage import Batch

ARCTIC_SHIFT = "https://arctic-shift.photon-reddit.com/api/posts/search"
SUBREDDITS = ("stocks", "wallstreetbets")


def collect(windows: dict[str, list[tuple[datetime, datetime]]], archive, http, *,
            per_window: int = 10, now: Callable[[], datetime] = lambda: datetime.now(UTC),
            log: Callable[[str], None] = print) -> dict[str, int]:
    seen = archive.seen("forum")
    counts = {"posts": 0}
    for ticker, ranges in sorted(windows.items()):
        for start, end in ranges:
            for subreddit in SUBREDDITS:
                query = urllib.parse.urlencode({
                    "subreddit": subreddit, "query": ticker, "limit": 100,
                    "after": start.date().isoformat(), "before": end.date().isoformat(),
                })
                posts = json.loads(http.get(f"{ARCTIC_SHIFT}?{query}")).get("data", [])
                posts = [p for p in posts
                         if ticker in f"{p.get('title', '')} {p.get('selftext', '')}".upper()]
                posts.sort(key=lambda p: (-int(p.get("score") or 0), p.get("id", "")))
                for post in posts[:per_window]:
                    source_id = f"reddit:{post['id']}"
                    text = "\n\n".join(t for t in (post.get("title"), post.get("selftext"))
                                       if t and t not in {"[removed]", "[deleted]"})
                    if source_id in seen or not text.strip():
                        continue
                    published = datetime.fromtimestamp(int(post["created_utc"]), UTC)
                    fetched_at = now()
                    archive.write("forum", Batch(
                        raw=[{"source_id": source_id, "subreddit": subreddit,
                              "fetched_at": fetched_at.isoformat(),
                              "score": post.get("score"), "num_comments": post.get("num_comments")}],
                        documents=[Document(
                            document_id=source_id, text=text, source=f"reddit-{subreddit}",
                            source_type="social", published_at=published, observed_at=published,
                            symbols=[ticker], engagement=max(0, int(post.get("score") or 0)),
                            url=f"https://www.reddit.com{post.get('permalink', '')}",
                            collection="replay",
                        )],
                        ids=[source_id],
                    ), fetched_at)
                    seen.add(source_id)
                    counts["posts"] += 1
            log(f"{ticker} {start.date()}..{end.date()}: forum posts so far {counts['posts']}")
    return counts
