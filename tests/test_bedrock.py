import pytest
from pydantic import ValidationError

from market_sentiment.models import Document
from market_sentiment.scorers import BedrockScorer


class Client:
    def __init__(self, text='{"score": 0.4}', stop="end_turn"):
        self.text, self.stop = text, stop
        self.calls = []

    def converse(self, **kwargs):
        self.calls.append(kwargs)
        return {
            "stopReason": self.stop,
            "output": {
                "message": {
                    "content": [{"reasoningContent": {}}, {"text": self.text}],
                }
            },
        }


def document():
    return Document.model_validate(
        {
            "document_id": "test",
            "source": "test",
            "text": "Strong profits",
            "symbols": ["SPY"],
            "published_at": "2026-11-09T15:00:00Z",
            "observed_at": "2026-11-09T15:01:00Z",
        }
    )


@pytest.mark.parametrize("family", ["kimi", "claude", "gpt-oss"])
def test_configured_models_and_validated_output(monkeypatch, family):
    monkeypatch.setenv(BedrockScorer.MODEL_ENV[family], "configured-model-id")
    client = Client()
    scorer = BedrockScorer(family=family, client=client)
    assert scorer.score(document(), "SPY").score == 0.4
    request = client.calls[0]
    assert request["modelId"] == "configured-model-id"
    assert '"asset": "SPY"' in request["messages"][0]["content"][0]["text"]
    assert scorer.name == "bedrock:configured-model-id:prompt-v1"
    assert "temperature" not in request["inferenceConfig"]


def test_kimi_default_and_explicit_model_override(monkeypatch):
    monkeypatch.setenv("BEDROCK_KIMI_MODEL_ID", "kimi-profile")
    assert BedrockScorer(client=Client()).model_id == "kimi-profile"
    assert BedrockScorer(model_id="override", client=Client()).model_id == "override"


def test_missing_model_fails_before_aws_calls(monkeypatch):
    monkeypatch.delenv("BEDROCK_KIMI_MODEL_ID", raising=False)
    with pytest.raises(ValueError, match="BEDROCK_KIMI_MODEL_ID"):
        BedrockScorer(client=Client())


@pytest.mark.parametrize("text", ['{"score":2}', "neutral", '{"score":0,"extra":1}'])
def test_bad_model_output_fails(text):
    with pytest.raises(ValidationError):
        BedrockScorer(model_id="test", client=Client(text)).score(document(), "SPY")


@pytest.mark.parametrize("reason", ["max_tokens", "guardrail_intervened", "content_filtered"])
def test_incomplete_response_fails(reason):
    with pytest.raises(ValueError, match="did not complete"):
        BedrockScorer(model_id="test", client=Client(stop=reason)).score(document(), "SPY")


def test_provider_errors_propagate():
    class FailingClient:
        def converse(self, **kwargs):
            raise RuntimeError("AccessDenied")

    with pytest.raises(RuntimeError, match="AccessDenied"):
        BedrockScorer(model_id="test", client=FailingClient()).score(document(), "SPY")
