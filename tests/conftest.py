import json
from datetime import datetime
from pathlib import Path

import pytest

from market_sentiment.store import Store

ROOT = Path(__file__).resolve().parents[1]
DAY1 = datetime.fromisoformat("2026-11-09T23:00:00+00:00")
DAY2 = datetime.fromisoformat("2026-11-10T23:00:00+00:00")


def load(name: str) -> list[dict]:
    return [json.loads(line) for line in (ROOT / "examples" / name).read_text().splitlines()]


def doc(document_id="a", **kwargs) -> dict:
    return {
        "document_id": document_id,
        "text": "Apple reported strong revenue growth. Shares rose.",
        "source": "synthetic-wire",
        "source_type": "news",
        "published_at": "2026-11-09T15:00:00Z",
        "observed_at": "2026-11-09T15:01:00Z",
        "symbols": ["AAPL"],
    } | kwargs


@pytest.fixture
def store():
    s = Store(":memory:")
    yield s
    s.close()
